// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Norwegian (`no`).
class AppLocalizationsNo extends AppLocalizations {
  AppLocalizationsNo([String locale = 'no']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Del rapporter om opptakspålitelighet';

  @override
  String get chunkTimelineSharingDescription =>
      'Send opptakstidspunkter, opplastingsstatus og enhetens tilstand til Omi-brukerstøtte for å undersøke manglende opptak. Rapportene inneholder verken lyd eller transkripsjoner.';

  @override
  String get sessionExpiredSignInAgain => 'Økten er utløpt — logg på igjen.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Samtale';

  @override
  String get transcriptTab => 'Transkripsjon';

  @override
  String get actionItemsTab => 'Oppgaver';

  @override
  String get deleteConversationTitle => 'Slette samtale?';

  @override
  String get conversationDeleteCloudWarning =>
      'Kopier i skyen slettes fra kontoen din og alle synkroniserte enheter. Slettingen er permanent når angrefristen er ute.';

  @override
  String get deleteConversationMessage =>
      'Tilknyttede oppgaver, lydopptak og minner slettes også. Minner du har skrevet eller redigert, beholdes.';

  @override
  String get confirm => 'Bekreft';

  @override
  String get cancel => 'Avbryt';

  @override
  String get ok => 'OK';

  @override
  String get delete => 'Slett';

  @override
  String get add => 'Legg til';

  @override
  String get update => 'Oppdater';

  @override
  String get save => 'Lagre';

  @override
  String get edit => 'Rediger';

  @override
  String get close => 'Lukk';

  @override
  String get clear => 'Tøm';

  @override
  String get copyTranscript => 'Kopier transkripsjon';

  @override
  String get copySummary => 'Kopier oppsummering';

  @override
  String get copyConversationId => 'Kopier samtale-ID';

  @override
  String get conversationIdCopied => 'Samtale-ID kopiert til utklippstavle';

  @override
  String get testPrompt => 'Test prompt';

  @override
  String get reprocessConversation => 'Behandle samtale på nytt';

  @override
  String get deleteConversation => 'Slett samtale';

  @override
  String get contentCopied => 'Innhold kopiert til utklippstavlen';

  @override
  String get failedToUpdateStarred => 'Kunne ikke oppdatere favoritt-status.';

  @override
  String get conversationUrlNotShared => 'Samtale-URL kunne ikke deles.';

  @override
  String get errorProcessingConversation => 'Feil under behandling av samtale. Prøv igjen senere.';

  @override
  String get noInternetConnection => 'Ingen internettilkobling';

  @override
  String get unableToDeleteConversation => 'Kan ikke slette samtale';

  @override
  String get somethingWentWrong => 'Noe gikk galt! Prøv igjen senere.';

  @override
  String get copyErrorMessage => 'Kopier feilmelding';

  @override
  String get errorCopied => 'Feilmelding kopiert til utklippstavlen';

  @override
  String get remaining => 'Gjenstående';

  @override
  String get loading => 'Laster…';

  @override
  String get loadingDuration => 'Laster varighet…';

  @override
  String secondsCount(int count) {
    return '$count sekunder';
  }

  @override
  String get people => 'Personer';

  @override
  String get addNewPerson => 'Legg til ny person';

  @override
  String get editPerson => 'Rediger person';

  @override
  String get createPersonHint => 'Opprett en ny person og tren Omi til å gjenkjenne deres tale også!';

  @override
  String get speechProfile => 'Stemmeprofil';

  @override
  String sampleNumber(int number) {
    return 'Prøve $number';
  }

  @override
  String get settings => 'Innstillinger';

  @override
  String get language => 'Språk';

  @override
  String get selectLanguage => 'Velg språk';

  @override
  String get deleting => 'Sletter…';

  @override
  String get pleaseCompleteAuthentication =>
      'Fullfør autentisering i nettleseren din. Når du er ferdig, gå tilbake til appen.';

  @override
  String get failedToStartAuthentication => 'Kunne ikke starte autentisering';

  @override
  String get importStarted => 'Import startet! Du vil bli varslet når den er fullført.';

  @override
  String get failedToStartImport => 'Kunne ikke starte import. Prøv igjen.';

  @override
  String get couldNotAccessFile => 'Kunne ikke åpne den valgte filen';

  @override
  String get askOmi => 'Spør Omi';

  @override
  String get done => 'Ferdig';

  @override
  String get disconnected => 'Frakoblet';

  @override
  String get searching => 'Søker';

  @override
  String get connectDevice => 'Koble til enhet';

  @override
  String get monthlyLimitReached => 'Du har nådd din månedlige grense.';

  @override
  String get checkUsage => 'Sjekk forbruk';

  @override
  String get syncingRecordings => 'Synkroniserer opptak';

  @override
  String get recordingsToSync => 'Opptak å synkronisere';

  @override
  String get allCaughtUp => 'Alt er oppdatert';

  @override
  String get sync => 'Synkroniser';

  @override
  String get pendantUpToDate => 'Anheng er oppdatert';

  @override
  String get allRecordingsSynced => 'Alle opptak er synkronisert';

  @override
  String get syncingInProgress => 'Synkronisering pågår';

  @override
  String get readyToSync => 'Klar til synkronisering';

  @override
  String get tapSyncToStart => 'Trykk Synkroniser for å starte';

  @override
  String get pendantStopQuestionTitle => 'Hvorfor sluttet du å bruke anhenget ditt?';

  @override
  String get pendantStopReasonUncomfortable => 'Ubehagelig å ha på';

  @override
  String get pendantStopReasonHabit => 'Jeg glemte det, eller det ble aldri en vane';

  @override
  String get pendantStopReasonCharging => 'Lading er et styr';

  @override
  String get pendantStopReasonValue => 'Ikke nyttig nok';

  @override
  String get pendantStopReasonDevice => 'Et problem med enheten';

  @override
  String get pendantStopReasonOther => 'Annet';

  @override
  String get pendantStopOptionalNote => 'Legg til et notat (valgfritt)';

  @override
  String get pendantStopSendNote => 'Send notat';

  @override
  String get pendantStopQuestionThanks => 'Takk for at du deler tilbakemeldingen din';

  @override
  String get pendantNotConnected => 'Anheng ikke tilkoblet. Koble til for å synkronisere.';

  @override
  String get everythingSynced => 'Alt er allerede synkronisert.';

  @override
  String get recordingsNotSynced => 'Du har opptak som ikke er synkronisert ennå.';

  @override
  String get syncingBackground => 'Vi fortsetter å synkronisere opptakene dine i bakgrunnen.';

  @override
  String get noConversationsYet => 'Ingen samtaler ennå';

  @override
  String get noStarredConversations => 'Ingen stjernede samtaler';

  @override
  String get starConversationHint =>
      'For å favorittmarkere en samtale, åpne den og trykk på stjerneikonet i overskriften.';

  @override
  String get searchConversations => 'Søk i samtaler';

  @override
  String selectedCount(int count) {
    return '$count valgt';
  }

  @override
  String get merge => 'Slå sammen';

  @override
  String get mergeConversations => 'Slå sammen samtaler';

  @override
  String mergeConversationsMessage(int count) {
    return 'Dette vil kombinere $count samtaler til én. De opprinnelige samtalene blir slettet og kan ikke gjenopprettes.';
  }

  @override
  String get mergingInBackground => 'Slår sammen i bakgrunnen. Dette kan ta et øyeblikk.';

  @override
  String get failedToStartMerge => 'Kunne ikke starte sammenslåing';

  @override
  String get askAnything => 'Spør om hva som helst';

  @override
  String get noMessagesYet => 'Ingen meldinger ennå!\nHvorfor ikke starte en samtale?';

  @override
  String get deletingMessages => 'Sletter meldingene dine fra Omis minne…';

  @override
  String get messageCopied => '✨ Melding kopiert til utklippstavle';

  @override
  String get cannotReportOwnMessage => 'Du kan ikke rapportere dine egne meldinger.';

  @override
  String get reportMessage => 'Rapporter melding';

  @override
  String get reportMessageConfirm => 'Rapportere denne meldingen?';

  @override
  String get messageReported => 'Melding rapportert.';

  @override
  String get thankYouFeedback => 'Takk for tilbakemeldingen!';

  @override
  String get clearChat => 'Tøm chat';

  @override
  String get clearChatConfirm => 'Alle meldingene i denne chatten slettes. Dette kan ikke angres.';

  @override
  String get maxFilesLimit => 'Du kan bare laste opp 4 filer om gangen';

  @override
  String get chatWithOmi => 'Chat med Omi';

  @override
  String get apps => 'Apper';

  @override
  String get noAppsFound => 'Ingen apper funnet';

  @override
  String get tryAdjustingSearch => 'Prøv å justere søket eller filtrene dine';

  @override
  String get createYourOwnApp => 'Lag din egen app';

  @override
  String get searchApps => 'Søk apper';

  @override
  String get myApps => 'Laget av meg';

  @override
  String get installedApps => 'Installerte apper';

  @override
  String get unableToFetchApps => 'Kan ikke hente apper :(\n\nSjekk internettforbindelsen din og prøv igjen.';

  @override
  String get aboutOmi => 'Om Omi';

  @override
  String get privacyPolicy => 'Personvernserklæring';

  @override
  String get visitWebsite => 'Besøk nettstedet';

  @override
  String get helpOrInquiries => 'Hjelp eller henvendelser?';

  @override
  String get joinCommunity => 'Bli med i fellesskapet!';

  @override
  String get deleteAccountTitle => 'Slett konto';

  @override
  String get deleteAccountConfirm => 'Er du sikker på at du vil slette kontoen din?';

  @override
  String get cannotBeUndone => 'Dette kan ikke angres.';

  @override
  String get allDataErased => 'Minnene og samtalene dine blir slettet.';

  @override
  String get appsDisconnected => 'Appene og integrasjonene dine kobles fra.';

  @override
  String get exportBeforeDelete =>
      'Du kan eksportere dataene dine før du sletter kontoen, men når den er slettet, kan den ikke gjenopprettes.';

  @override
  String get deleteAccountCheckbox =>
      'Jeg forstår at sletting av kontoen min er permanent og at alle data, inkludert minner og samtaler, vil gå tapt og ikke kan gjenopprettes.';

  @override
  String get areYouSure => 'Er du sikker?';

  @override
  String get deleteAccountFinal =>
      'Denne handlingen kan ikke angres og vil permanent slette kontoen din og alle tilknyttede data. Er du sikker på at du vil fortsette?';

  @override
  String get deleteNow => 'Slett nå';

  @override
  String get goBack => 'Gå tilbake';

  @override
  String get checkBoxToConfirm =>
      'Kryss av for å bekrefte at du forstår at sletting av kontoen din er permanent og irreversibel.';

  @override
  String get profile => 'Profil';

  @override
  String get name => 'Navn';

  @override
  String get email => 'E-post';

  @override
  String get customVocabulary => 'Tilpasset Vokabular';

  @override
  String get identifyingOthers => 'Identifisering av Andre';

  @override
  String get paymentMethods => 'Betalingsmetoder';

  @override
  String get conversationDisplay => 'Samtalevisning';

  @override
  String get dataPrivacy => 'Datapersonvern';

  @override
  String get userId => 'Bruker-ID';

  @override
  String get notSet => 'Ikke angitt';

  @override
  String get userIdCopied => 'Bruker-ID kopiert til utklippstavlen';

  @override
  String get systemDefault => 'Systemstandard';

  @override
  String get planAndUsage => 'Abonnement og forbruk';

  @override
  String get offlineSync => 'Offline-synkronisering';

  @override
  String get autoSync => 'Automatisk synkronisering';

  @override
  String get autoSyncDescription => 'Synkroniser frakoblede opptak automatisk når enheten din kobles til';

  @override
  String get omiButtonActions => 'Omi-knapphandlinger';

  @override
  String get deviceSettings => 'Enhetsinnstillinger';

  @override
  String get integrations => 'Integrasjoner';

  @override
  String get suggestFeature => 'Foreslå en funksjon';

  @override
  String get helpCenter => 'Hjelpesenter';

  @override
  String get developerSettings => 'Utviklerinnstillinger';

  @override
  String get getOmiForMac => 'Få Omi for Mac';

  @override
  String get referralProgram => 'Henvisningsprogram';

  @override
  String get signOut => 'Logg Ut';

  @override
  String get appAndDeviceCopied => 'App- og enhetsdetaljer kopiert';

  @override
  String get wrapped2025 => 'Oppsummert 2025';

  @override
  String get yourPrivacyYourControl => 'Ditt personvern, din kontroll';

  @override
  String get learnMore => 'Lær mer…';

  @override
  String get dataProtectionLevel => 'Databeskyttelsesnivå';

  @override
  String get appAccess => 'Apptilgang';

  @override
  String get appAccessDesc =>
      'Følgende apper har tilgang til dataene dine. Trykk på en app for å administrere tillatelsene.';

  @override
  String get noAppsExternalAccess => 'Ingen installerte apper har ekstern tilgang til dataene dine.';

  @override
  String get deviceName => 'Enhetsnavn';

  @override
  String get deviceId => 'Enhets-ID';

  @override
  String get firmware => 'Fastvare';

  @override
  String get sdCardSync => 'SD-kort synkronisering';

  @override
  String get hardwareRevision => 'Maskinvarerevisjon';

  @override
  String get modelNumber => 'Modellnummer';

  @override
  String get manufacturer => 'Produsent';

  @override
  String get doubleTap => 'Dobbelttrykk';

  @override
  String get ledBrightness => 'LED-lysstyrke';

  @override
  String get micGain => 'Mikrofonforsterkning';

  @override
  String get disconnect => 'Koble fra';

  @override
  String get forgetDevice => 'Glem enhet';

  @override
  String get chargingIssues => 'Ladeproblemer';

  @override
  String get disconnectDevice => 'Koble fra enheten';

  @override
  String get unpairDevice => 'Opphev sammenkoblingen av enheten';

  @override
  String get unpairAndForget => 'Fjern paring og glem enhet';

  @override
  String get deviceDisconnectedMessage => 'Din Omi har blitt frakoblet 😔';

  @override
  String get deviceUnpairedMessage =>
      'Enhet frakoblet. Gå til Innstillinger > Bluetooth og glem enheten for å fullføre frakoblingen.';

  @override
  String get unpairDialogTitle => 'Fjern paring av enhet';

  @override
  String get unpairDialogMessage =>
      'Dette vil fjerne paringen av enheten slik at den kan kobles til en annen telefon. Du må gå til Innstillinger > Bluetooth og glemme enheten for å fullføre prosessen.';

  @override
  String get deviceLastKnownLocation => 'Siste kjente posisjon';

  @override
  String get deviceApproximateLocation => 'Omtrentlig siste posisjon';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Sist sett $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Sist sett akkurat nå';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Posisjon lagret $when, før den koblet fra';
  }

  @override
  String get openInMaps => 'Åpne i Kart';

  @override
  String get deviceSaveLastLocation => 'Lagre siste posisjon';

  @override
  String get deviceSaveLastLocationDesc => 'Gi tilgang til posisjon for å se hvor enheten din kobler fra neste gang.';

  @override
  String get deviceNotConnected => 'Enhet ikke tilkoblet';

  @override
  String get connectDeviceMessage =>
      'Koble til Omi-enheten din for å få tilgang til\nenhetsinnstillinger og tilpasning';

  @override
  String get deviceInfoSection => 'Enhetsinformasjon';

  @override
  String get customizationSection => 'Tilpasning';

  @override
  String get hardwareSection => 'Maskinvare';

  @override
  String get v2Undetected => 'Frakoblet synkronisering er ikke tilgjengelig';

  @override
  String get v2UndetectedMessage =>
      'Frakoblet synkronisering krever en tilkoblet Omi-enhet med SD-kortlagring. Den nåværende enheten din støtter ikke dette.';

  @override
  String get endConversation => 'Avslutt samtale';

  @override
  String get pauseResume => 'Pause/Fortsett';

  @override
  String get starConversation => 'Favorittmerk samtale';

  @override
  String get doubleTapAction => 'Dobbelttrykk-handling';

  @override
  String get endAndProcess => 'Avslutt og behandle samtale';

  @override
  String get pauseResumeRecording => 'Pause/Fortsett opptak';

  @override
  String get starOngoing => 'Favorittmerk pågående samtale';

  @override
  String get off => 'Av';

  @override
  String get max => 'Maks';

  @override
  String get mute => 'Demp';

  @override
  String get quiet => 'Stille';

  @override
  String get normal => 'Normal';

  @override
  String get high => 'Høy';

  @override
  String get micGainDescMuted => 'Mikrofon er dempet';

  @override
  String get micGainDescLow => 'Veldig stille - for høylydte omgivelser';

  @override
  String get micGainDescModerate => 'Stille - for moderat støy';

  @override
  String get micGainDescNeutral => 'Nøytral - balansert opptak';

  @override
  String get micGainDescSlightlyBoosted => 'Litt forsterket - normal bruk';

  @override
  String get micGainDescBoosted => 'Forsterket - for stille omgivelser';

  @override
  String get micGainDescHigh => 'Høy - for fjerne eller myke stemmer';

  @override
  String get micGainDescVeryHigh => 'Veldig høy - for veldig stille kilder';

  @override
  String get micGainDescMax => 'Maksimal - bruk med forsiktighet';

  @override
  String get developerSettingsTitle => 'Utviklerinnstillinger';

  @override
  String get saving => 'Lagrer…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'Transkripsjon';

  @override
  String get conversationTimeout => 'Samtale-timeout';

  @override
  String get conversationTimeoutConfig => 'Hvor lenge Omi venter i stillhet før en samtale avsluttes';

  @override
  String get importData => 'Importer data';

  @override
  String get debugDiagnostics => 'Feilsøking og diagnostikk';

  @override
  String get endpointUrl => 'Endepunkt-URL';

  @override
  String get noApiKeys => 'Ingen API-nøkler ennå';

  @override
  String get createKeyToStart => 'Opprett en nøkkel for å komme i gang';

  @override
  String get createKey => 'Opprett Nøkkel';

  @override
  String get docs => 'Dokumentasjon';

  @override
  String get yourOmiInsights => 'Dine Omi-innsikter';

  @override
  String get today => 'I dag';

  @override
  String get thisMonth => 'Denne måneden';

  @override
  String get thisYear => 'Dette året';

  @override
  String get allTime => 'All tid';

  @override
  String get noActivityYet => 'Ingen aktivitet ennå';

  @override
  String get startConversationToSeeInsights => 'Start en samtale med Omi\nfor å se forbruksinnsiktene dine her.';

  @override
  String get listening => 'Lytter';

  @override
  String get listeningSubtitle => 'Total tid Omi har lyttet aktivt.';

  @override
  String get understanding => 'Forstår';

  @override
  String get providing => 'Gir';

  @override
  String get providingSubtitle => 'Oppgaver og notater, registrert automatisk.';

  @override
  String get remembering => 'Husker';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Administrer abonnement';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Abonnementet ditt vil kanselleres $date.';
  }

  @override
  String get basicPlan => 'Gratis abonnement';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used av $limit min brukt';
  }

  @override
  String get upgrade => 'Oppgrader';

  @override
  String get upgradeToUnlimited => 'Oppgrader til Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Abonnementet ditt inkluderer $limit gratis minutter per måned. Oppgrader for ubegrenset bruk.';
  }

  @override
  String get shareStatsMessage => 'Deler mine Omi-statistikker! (omi.me - din alltid tilgjengelige AI-assistent)';

  @override
  String get sharePeriodToday => 'I dag har Omi:';

  @override
  String get sharePeriodMonth => 'Denne måneden har Omi:';

  @override
  String get sharePeriodYear => 'Dette året har Omi:';

  @override
  String get sharePeriodAllTime => 'Så langt har Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Lyttet i $minutes minutter';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Forstått $words ord';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Gitt $count innsikter';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Husket $count minner';
  }

  @override
  String get debugLogs => 'Feilsøkingslogger';

  @override
  String get debugLogsAutoDelete => 'Slettes automatisk etter 3 dager.';

  @override
  String get noLogFilesFound => 'Ingen loggfiler funnet.';

  @override
  String get omiDebugLog => 'Omi feilsøkingslogg';

  @override
  String get logShared => 'Logg delt';

  @override
  String get selectLogFile => 'Velg loggfil';

  @override
  String get shareLogs => 'Del logger';

  @override
  String get debugLogCleared => 'Feilsøkingslogg tømt';

  @override
  String get exportStarted => 'Eksport startet. Dette kan ta noen sekunder…';

  @override
  String get exportAllData => 'Eksporter alle data';

  @override
  String get exportDataDesc => 'Eksporter samtaler til en JSON-fil';

  @override
  String get exportedConversations => 'Eksporterte samtaler fra Omi';

  @override
  String get exportShared => 'Eksport delt';

  @override
  String get deleteKnowledgeGraphTitle => 'Slette kunnskapsgraf?';

  @override
  String get knowledgeGraphDeleted => 'Kunnskapsgraf slettet';

  @override
  String deleteGraphFailed(String error) {
    return 'Kunne ikke slette graf: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Slett kunnskapsgraf';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP-server';

  @override
  String get mcpServerDesc => 'Koble AI-assistenter til dataene dine';

  @override
  String get serverUrl => 'Server-URL';

  @override
  String get urlCopied => 'URL kopiert';

  @override
  String get apiKeyAuth => 'API-nøkkelautentisering';

  @override
  String get header => 'Topptekst';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'Klient-ID';

  @override
  String get clientSecret => 'Klienthemmelighet';

  @override
  String get useMcpApiKey => 'Bruk din MCP API-nøkkel';

  @override
  String get webhooks => 'Webhooker';

  @override
  String get conversationEvents => 'Samtalehendelser';

  @override
  String get newConversationCreated => 'Ny samtale opprettet';

  @override
  String get realtimeTranscript => 'Sanntidstranskript';

  @override
  String get transcriptReceived => 'Transkripsjon mottatt';

  @override
  String get audioBytes => 'Lydbytes';

  @override
  String get audioDataReceived => 'Lyddata mottatt';

  @override
  String get intervalSeconds => 'Intervall (sekunder)';

  @override
  String get daySummary => 'Dagsammendrag';

  @override
  String get summaryGenerated => 'Sammendrag generert';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Kopier konfigurasjon';

  @override
  String get configCopied => 'Konfigurasjon kopiert til utklippstavlen';

  @override
  String get listeningMins => 'Lytting (min)';

  @override
  String get understandingWords => 'Forståelse (ord)';

  @override
  String get insights => 'Innsikt';

  @override
  String get memories => 'Minner';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used av $limit min brukt denne måneden';
  }

  @override
  String get visibility => 'Synlighet';

  @override
  String get visibilitySubtitle => 'Kontroller hvilke samtaler som vises i listen din';

  @override
  String get showShortConversations => 'Vis korte samtaler';

  @override
  String get showShortConversationsDesc => 'Vis samtaler kortere enn terskelen';

  @override
  String get showDiscardedConversations => 'Vis filtrerte samtaler';

  @override
  String get showDiscardedConversationsDesc => 'Inkluder filtrerte samtaler og samtaler med bakgrunnsstøy på Hjem';

  @override
  String get shortConversationThreshold => 'Terskel for korte samtaler';

  @override
  String get shortConversationThresholdSubtitle =>
      'Samtaler kortere enn dette vil være skjult med mindre aktivert ovenfor';

  @override
  String get durationThreshold => 'Varighetsterskel';

  @override
  String get durationThresholdDesc => 'Skjul samtaler kortere enn dette';

  @override
  String minLabel(int count) {
    return '$count min';
  }

  @override
  String get customVocabularyTitle => 'Tilpasset ordforråd';

  @override
  String get addWords => 'Legg til ord';

  @override
  String get addWordsDesc => 'Navn, termer eller uvanlige ord';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Koble til';

  @override
  String get comingSoon => 'Kommer snart';

  @override
  String get integrationsFooter => 'Koble til appene dine for å se data og måledata i chat.';

  @override
  String get completeAuthInBrowser =>
      'Fullfør autentisering i nettleseren din. Når du er ferdig, gå tilbake til appen.';

  @override
  String failedToStartAuth(String appName) {
    return 'Kunne ikke starte $appName-autentisering';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Koble fra $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Du kan koble til $appName igjen når som helst.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Frakoblet fra $appName';
  }

  @override
  String get failedToDisconnect => 'Kunne ikke koble fra';

  @override
  String connectTo(String appName) {
    return 'Koble til $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Du må autorisere Omi til å få tilgang til $appName-dataene dine. Dette vil åpne nettleseren din for autentisering.';
  }

  @override
  String get continueAction => 'Fortsett';

  @override
  String get languageTitle => 'Språk';

  @override
  String get primaryLanguage => 'Primærspråk';

  @override
  String get automaticTranslation => 'Automatisk oversettelse';

  @override
  String get detectLanguages => 'Oppdage 10+ språk';

  @override
  String get authorizeSavingRecordings => 'Autoriser lagring av opptak';

  @override
  String get thanksForAuthorizing => 'Takk for at du autoriserte!';

  @override
  String get needYourPermission => 'Vi trenger din tillatelse';

  @override
  String get alreadyGavePermission =>
      'Du har allerede gitt oss tillatelse til å lagre opptakene dine. Her er en påminnelse om hvorfor vi trenger det:';

  @override
  String get wouldLikePermission => 'Vi vil gjerne ha tillatelse til å lagre stemmeopptakene dine. Her er hvorfor:';

  @override
  String get improveSpeechProfile => 'Forbedre taleprofilen din';

  @override
  String get improveSpeechProfileDesc => 'Vi bruker opptak for å videreutvikle og forbedre din personlige taleprofil.';

  @override
  String get trainFamilyProfiles => 'Tren profiler for venner og familie';

  @override
  String get trainFamilyProfilesDesc =>
      'Opptakene dine hjelper oss med å gjenkjenne og opprette profiler for venner og familie.';

  @override
  String get enhanceTranscriptAccuracy => 'Forbedre transkripsjonsnøyaktighet';

  @override
  String get legalNotice =>
      'Juridisk merknad: Lovligheten av å ta opp og lagre taledata kan variere avhengig av hvor du befinner deg og hvordan du bruker denne funksjonen. Det er ditt ansvar å sikre overholdelse av lokale lover og forskrifter.';

  @override
  String get alreadyAuthorized => 'Allerede autorisert';

  @override
  String get authorize => 'Autoriser';

  @override
  String get revokeAuthorization => 'Tilbakekall autorisasjon';

  @override
  String get authorizationSuccessful => 'Autorisasjon vellykket!';

  @override
  String get failedToAuthorize => 'Kunne ikke autorisere. Prøv igjen.';

  @override
  String get authorizationRevoked => 'Autorisasjon tilbakekalt.';

  @override
  String get recordingsDeleted => 'Opptak slettet.';

  @override
  String get failedToRevoke => 'Kunne ikke tilbakekalle autorisasjon. Prøv igjen.';

  @override
  String get permissionRevokedTitle => 'Tillatelse tilbakekalt';

  @override
  String get permissionRevokedMessage => 'Vil du at vi skal fjerne alle eksisterende opptak også?';

  @override
  String get yes => 'Ja';

  @override
  String get editName => 'Rediger navn';

  @override
  String get howShouldOmiCallYou => 'Hva skal Omi kalle deg?';

  @override
  String get enterYourName => 'Skriv inn navnet ditt';

  @override
  String get nameCannotBeEmpty => 'Navn kan ikke være tomt';

  @override
  String get nameUpdatedSuccessfully => 'Navn oppdatert!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Les valgte kalendere. Nye hendelser bruker $calendar.';
  }

  @override
  String get calendarSettings => 'Kalenderinnstillinger';

  @override
  String get calendarProviders => 'Kalenderleverandører';

  @override
  String get macOsCalendar => 'macOS-kalender';

  @override
  String get connectMacOsCalendar => 'Koble til din lokale macOS-kalender';

  @override
  String get googleCalendar => 'Google-kalender';

  @override
  String get syncGoogleAccount => 'Synkroniser med Google-kontoen din';

  @override
  String get showMeetingsMenuBar => 'Vis kommende møter i menylinje';

  @override
  String get showMeetingsMenuBarDesc => 'Vis neste møte og tid til det starter i macOS-menylinjen';

  @override
  String get showEventsNoParticipants => 'Vis hendelser uten deltakere';

  @override
  String get showEventsNoParticipantsDesc => 'Når aktivert, viser Kommende hendelser uten deltakere eller videolenke.';

  @override
  String get yourMeetings => 'Dine møter';

  @override
  String get refresh => 'Oppdater';

  @override
  String get noUpcomingMeetings => 'Ingen kommende møter';

  @override
  String get checkingNextDays => 'Sjekker neste 30 dager';

  @override
  String get tomorrow => 'I morgen';

  @override
  String get googleCalendarComingSoon => 'Google-kalenderintegrasjon kommer snart!';

  @override
  String connectedAsUser(String userId) {
    return 'Tilkoblet som bruker: $userId';
  }

  @override
  String get defaultWorkspace => 'Standard arbeidsområde';

  @override
  String get tasksCreatedInWorkspace => 'Oppgaver vil bli opprettet i dette arbeidsområdet';

  @override
  String get defaultProjectOptional => 'Standard prosjekt (valgfritt)';

  @override
  String get leaveUnselectedTasks => 'La være uvalgt for å opprette oppgaver uten prosjekt';

  @override
  String get noProjectsInWorkspace => 'Ingen prosjekter funnet i dette arbeidsområdet';

  @override
  String get conversationTimeoutDesc => 'Velg hvor lenge du vil vente i stillhet før samtalen avsluttes automatisk:';

  @override
  String get timeout2Minutes => '2 minutter';

  @override
  String get timeout2MinutesDesc => 'Avslutt samtale etter 2 minutters stillhet';

  @override
  String get timeout5Minutes => '5 minutter';

  @override
  String get timeout5MinutesDesc => 'Avslutt samtale etter 5 minutters stillhet';

  @override
  String get timeout10Minutes => '10 minutter';

  @override
  String get timeout10MinutesDesc => 'Avslutt samtale etter 10 minutters stillhet';

  @override
  String get timeout30Minutes => '30 minutter';

  @override
  String get timeout30MinutesDesc => 'Avslutt samtale etter 30 minutters stillhet';

  @override
  String get timeout4Hours => '4 timer';

  @override
  String get timeout4HoursDesc => 'Avslutt samtale etter 4 timers stillhet';

  @override
  String get conversationEndAfterHours => 'Samtaler vil nå avsluttes etter 4 timers stillhet';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Samtaler vil nå avsluttes etter $minutes minutt(er) stillhet';
  }

  @override
  String get tellUsPrimaryLanguage => 'Fortell oss ditt hovedspråk';

  @override
  String get languageForTranscription => 'Omi bruker dette språket til transkripsjon, sammendrag og minner.';

  @override
  String get singleLanguageModeInfo =>
      'Enkeltspråkmodus er aktivert. Oversettelse er deaktivert for høyere nøyaktighet.';

  @override
  String get searchLanguageHint => 'Søk etter språk med navn eller kode';

  @override
  String get noLanguagesFound => 'Ingen språk funnet';

  @override
  String get skip => 'Hopp over';

  @override
  String languageSetTo(String language) {
    return 'Språk satt til $language';
  }

  @override
  String get failedToSetLanguage => 'Kunne ikke angi språk';

  @override
  String appSettings(String appName) {
    return '$appName-innstillinger';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Koble fra $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Dette vil fjerne $appName-autentiseringen din. Du må koble til igjen for å bruke den.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Tilkoblet $appName';
  }

  @override
  String get account => 'Konto';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Oppgavene dine vil bli synkronisert til $appName-kontoen din';
  }

  @override
  String get defaultSpace => 'Standard område';

  @override
  String get selectSpaceInWorkspace => 'Velg et område i arbeidsområdet ditt';

  @override
  String get noSpacesInWorkspace => 'Ingen områder funnet i dette arbeidsområdet';

  @override
  String get defaultList => 'Standard liste';

  @override
  String get tasksAddedToList => 'Oppgaver vil bli lagt til denne listen';

  @override
  String get noListsInSpace => 'Ingen lister funnet i dette området';

  @override
  String failedToLoadRepos(String error) {
    return 'Kunne ikke laste inn repositorier: $error';
  }

  @override
  String get defaultRepoSaved => 'Standard repositorium lagret';

  @override
  String get failedToSaveDefaultRepo => 'Kunne ikke lagre standard repositorium';

  @override
  String get defaultRepository => 'Standard repositorium';

  @override
  String get selectDefaultRepoDesc =>
      'Velg et standard repositorium for å opprette problemer. Du kan fortsatt spesifisere et annet repositorium når du oppretter problemer.';

  @override
  String get noReposFound => 'Ingen repositorier funnet';

  @override
  String get private => 'Privat';

  @override
  String updatedDate(String date) {
    return 'Oppdatert $date';
  }

  @override
  String get yesterday => 'I går';

  @override
  String daysAgo(int count) {
    return '$count dager siden';
  }

  @override
  String get oneWeekAgo => '1 uke siden';

  @override
  String weeksAgo(int count) {
    return '$count uker siden';
  }

  @override
  String get oneMonthAgo => '1 måned siden';

  @override
  String monthsAgo(int count) {
    return '$count måneder siden';
  }

  @override
  String get issuesCreatedInRepo => 'Problemer vil bli opprettet i ditt standard repositorium';

  @override
  String get taskIntegrations => 'Oppgaveintegrasjoner';

  @override
  String get configureSettings => 'Konfigurer innstillinger';

  @override
  String get completeAuthBrowser => 'Fullfør autentisering i nettleseren din. Når du er ferdig, gå tilbake til appen.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Kunne ikke starte $appName-autentisering';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Koble til $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Du må autorisere Omi til å opprette oppgaver i $appName-kontoen din. Dette vil åpne nettleseren din for autentisering.';
  }

  @override
  String get continueButton => 'Fortsett';

  @override
  String appIntegration(String appName) {
    return '$appName-integrasjon';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName støttes ikke ennå.';
  }

  @override
  String get gotIt => 'Skjønner';

  @override
  String get tasksExportedOneApp => 'Oppgaver kan eksporteres til én app om gangen.';

  @override
  String get completeYourUpgrade => 'Fullfør oppgraderingen din';

  @override
  String get importConfiguration => 'Importer konfigurasjon';

  @override
  String get exportConfiguration => 'Eksporter konfigurasjon';

  @override
  String get bringYourOwn => 'Ta med din egen';

  @override
  String get payYourSttProvider => 'Gratis i Omi. Du betaler transkripsjonstjenesten direkte.';

  @override
  String get omiUnlimited => 'Omi Ubegrenset';

  @override
  String get hostRequired => 'Vert er påkrevd';

  @override
  String get validPortRequired => 'Gyldig port er påkrevd';

  @override
  String get validWebsocketUrlRequired => 'Gyldig WebSocket-URL er påkrevd (wss://)';

  @override
  String get apiUrlRequired => 'API-URL er påkrevd';

  @override
  String get apiKeyRequired => 'API-nøkkel er påkrevd';

  @override
  String get invalidJsonConfig => 'Ugyldig JSON-konfigurasjon';

  @override
  String errorSaving(String error) {
    return 'Feil ved lagring: $error';
  }

  @override
  String get configCopiedToClipboard => 'Konfigurasjon kopiert til utklippstavlen';

  @override
  String get pasteJsonConfig => 'Lim inn JSON-konfigurasjonen din nedenfor:';

  @override
  String get addApiKeyAfterImport => 'Du må legge til din egen API-nøkkel etter import';

  @override
  String get paste => 'Lim inn';

  @override
  String get import => 'Importer';

  @override
  String get invalidProviderInConfig => 'Ugyldig leverandør i konfigurasjon';

  @override
  String importedConfig(String providerName) {
    return 'Importert $providerName-konfigurasjon';
  }

  @override
  String invalidJson(String error) {
    return 'Ugyldig JSON: $error';
  }

  @override
  String get provider => 'Leverandør';

  @override
  String get live => 'Direkte';

  @override
  String get onDevice => 'På enhet';

  @override
  String get apiUrl => 'API-URL';

  @override
  String get enterSttHttpEndpoint => 'Skriv inn ditt STT HTTP-endepunkt';

  @override
  String get websocketUrl => 'WebSocket-URL';

  @override
  String get enterLiveSttWebsocket => 'Skriv inn ditt live STT WebSocket-endepunkt';

  @override
  String get apiKey => 'API-nøkkel';

  @override
  String get enterApiKey => 'Skriv inn API-nøkkelen din';

  @override
  String get storedLocallyNeverShared =>
      'API-nøkkelen lagres på denne telefonen og sendes til leverandøren av transkripsjonstjenesten din.';

  @override
  String get host => 'Vert';

  @override
  String get port => 'Port';

  @override
  String get advanced => 'Avansert';

  @override
  String get configuration => 'Konfigurasjon';

  @override
  String get requestConfiguration => 'Forespørselskonfigurasjon';

  @override
  String get responseSchema => 'Responsskjema';

  @override
  String get modified => 'Endret';

  @override
  String get resetRequestConfig => 'Tilbakestill forespørselskonfigurasjon til standard';

  @override
  String get logs => 'Logger';

  @override
  String get logsCopied => 'Logger kopiert';

  @override
  String get noLogsYet => 'Ingen logger ennå. Ta opp noe for å se forespørslene til transkripsjonstjenesten din.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device tar opp i et format denne leverandøren ikke kan lese ($reason), så Omis transkripsjon brukes i stedet.';
  }

  @override
  String get omiTranscription => 'Omi-transkripsjon';

  @override
  String get instantSpeakerLabels => 'Øyeblikkelige talermerkinger';

  @override
  String get languageTranslation => '100+ språkoversettelser';

  @override
  String get autoLanguageDetection => 'Automatisk språkdeteksjon';

  @override
  String get saveChanges => 'Lagre endringer';

  @override
  String get resetToDefault => 'Tilbakestill til standard';

  @override
  String get viewTemplate => 'Vis mal';

  @override
  String get trySomethingLike => 'Prøv noe som…';

  @override
  String get tryIt => 'Prøv det';

  @override
  String get creatingPlan => 'Oppretter plan';

  @override
  String get developingLogic => 'Utvikler logikk';

  @override
  String get designingApp => 'Designer app';

  @override
  String get generatingIconStep => 'Genererer ikon';

  @override
  String get finalTouches => 'Siste finpuss';

  @override
  String get processing => 'Behandler';

  @override
  String get features => 'Funksjoner';

  @override
  String get creatingYourApp => 'Oppretter appen din…';

  @override
  String get generatingIcon => 'Genererer ikon…';

  @override
  String get whatShouldWeMake => 'Hva skal vi lage?';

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
  String get perMonth => '/ Måned';

  @override
  String get tailoredConversationSummaries => 'Tilpassede samtalesammendrag';

  @override
  String get customChatbotPersonality => 'Tilpasset chatbot-personlighet';

  @override
  String get makePublic => 'Gjør offentlig';

  @override
  String get anyoneCanDiscover => 'Alle kan oppdage appen din';

  @override
  String get onlyYouCanUse => 'Bare du kan bruke denne appen';

  @override
  String get paidApp => 'Betalt app';

  @override
  String get usersPayToUse => 'Brukere betaler for å bruke appen din';

  @override
  String get freeForEveryone => 'Gratis for alle';

  @override
  String get perMonthLabel => '/ måned';

  @override
  String get creating => 'Oppretter…';

  @override
  String get createApp => 'Opprett App';

  @override
  String get searchingForDevices => 'Søker etter enheter';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'enheter',
      one: 'enhet',
    );
    return '$count $_temp0 i nærheten';
  }

  @override
  String get pairingSuccessful => 'Du er tilkoblet!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Feil ved tilkobling til Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Ikke vis igjen';

  @override
  String get iUnderstand => 'Jeg forstår';

  @override
  String get enableBluetooth => 'Aktiver Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi trenger Bluetooth for å koble til den bærbare enheten din. Aktiver Bluetooth og prøv igjen.';

  @override
  String get contactSupport => 'Kontakte support?';

  @override
  String get connectLater => 'Koble til senere';

  @override
  String get grantPermissions => 'Gi tillatelser';

  @override
  String get backgroundActivity => 'Bakgrunnsaktivitet';

  @override
  String get backgroundActivityDesc =>
      'Omi kan fortsette å ta opp når skjermen er av eller når du bruker en annen app.';

  @override
  String get locationAccess => 'Posisjonstilgang';

  @override
  String get locationAccessDesc => 'Slik at Omi kan notere hvor samtalene dine fant sted.';

  @override
  String get notifications => 'Varsler';

  @override
  String get notificationsDesc =>
      'Slik at Omi kan sende deg samtaleoppsummeringer, oppgavepåminnelser og svar fra appene dine.';

  @override
  String get locationServiceDisabled => 'Posisjonstjeneste deaktivert';

  @override
  String get locationServiceDisabledDesc => 'Stedstjenester er slått av på denne enheten. Slå dem på i Innstillinger.';

  @override
  String get backgroundLocationDenied => 'Bakgrunnsposisjonstilgang nektet';

  @override
  String get backgroundLocationDeniedDesc =>
      'Gå til enhetsinnstillinger og sett posisjonstillatelse til \"Alltid tillat\"';

  @override
  String get lovingOmi => 'Liker du Omi?';

  @override
  String get maybeLater => 'Kanskje senere';

  @override
  String get speechProfileIntro => 'Omi må lære dine mål og din stemme. Du kan endre det senere.';

  @override
  String get getStarted => 'Kom i gang';

  @override
  String get allDone => 'Alt ferdig!';

  @override
  String get skipThisQuestion => 'Hopp over dette spørsmålet';

  @override
  String get skipForNow => 'Hopp over for nå';

  @override
  String get connectionError => 'Tilkoblingsfeil';

  @override
  String get connectionErrorDesc => 'Kunne ikke koble til serveren. Sjekk internettforbindelsen din og prøv igjen.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Ugyldig opptak oppdaget';

  @override
  String get multipleSpeakersDesc =>
      'Det ser ut til å være flere talere i opptaket. Pass på at du er på et stille sted og prøv igjen.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Det er ikke nok tale oppdaget. Snakk mer og prøv igjen.';

  @override
  String get invalidRecordingDesc => 'Pass på at du snakker i minst 5 sekunder og ikke mer enn 90.';

  @override
  String get areYouThere => 'Er du der?';

  @override
  String get noSpeechDesc =>
      'Vi kunne ikke oppdage noen tale. Pass på å snakke i minst 10 sekunder og ikke mer enn 3 minutter.';

  @override
  String get connectionLost => 'Tilkobling tapt';

  @override
  String get connectionLostDesc => 'Tilkoblingen ble avbrutt. Sjekk internettforbindelsen din og prøv igjen.';

  @override
  String get tryAgain => 'Prøv igjen';

  @override
  String get connectOmiOmiGlass => 'Koble til Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Fortsett uten enhet';

  @override
  String get permissionsRequired => 'Tillatelser kreves';

  @override
  String get permissionsRequiredDesc =>
      'Denne appen trenger Bluetooth- og posisjonstillatelser for å fungere ordentlig. Aktiver dem i innstillingene.';

  @override
  String get openSettings => 'Åpne innstillinger';

  @override
  String get whatsYourName => 'Hva heter du?';

  @override
  String get speakTranscribeSummarize => 'Du snakker. Omi tar notater.';

  @override
  String get signInWithApple => 'Logg inn med Apple';

  @override
  String get signInWithGoogle => 'Logg inn med Google';

  @override
  String get byContinuingAgree => 'Ved å fortsette godtar du vår ';

  @override
  String get termsOfUse => 'Bruksvilkår';

  @override
  String get omiYourAiCompanion => 'Omi – Din AI-følgesvenn';

  @override
  String get captureEveryMoment => 'Omi tar opp samtalene dine og skriver\nsammendraget og oppgavene for deg.';

  @override
  String get appleWatchSetup => 'Apple Watch-oppsett';

  @override
  String get permissionRequestedExclaim => 'Tilbake til Apple Watch';

  @override
  String get microphonePermission => 'La Omi høre deg';

  @override
  String get permissionGrantedNow => 'Åpne Omi på Apple Watch, og trykk Fortsett her.';

  @override
  String get needMicrophonePermission =>
      'Omi trenger tilgang til mikrofonen for å ta opp samtaler. Trykk Fortsett, og velg deretter om du vil tillate tilgang på iPhone-en. Hvis Omi lukkes på klokken, åpner du den igjen.';

  @override
  String get grantPermissionButton => 'Fortsett';

  @override
  String get needHelp => 'Trenger du hjelp?';

  @override
  String get troubleshootingSteps =>
      'Installer og åpne Omi på klokken. Gi tilgang til mikrofonen hvis du vil ta opp. Hvis appen lukkes, åpner du den igjen. Trykk deretter Fortsett på iPhone-en.';

  @override
  String get recordingStartedSuccessfully => 'Opptak startet!';

  @override
  String get permissionNotGrantedYet =>
      'Omi trenger fortsatt tilgang til mikrofonen. Sjekk innstillingene dine, og åpne Omi på klokken igjen.';

  @override
  String get errorRequestingPermission => 'Vi klarte ikke å be om tilgang til mikrofonen. Prøv igjen.';

  @override
  String get errorStartingRecording => 'Vi klarte ikke å sjekke Apple Watch-tilkoblingen. Prøv igjen.';

  @override
  String get selectPrimaryLanguage => 'Velg hovedspråket ditt';

  @override
  String get languageBenefits => 'Omi skriver ned det du sier og lager oppsummeringer og minner på dette språket.';

  @override
  String get whatsYourPrimaryLanguage => 'Hva er ditt hovedspråk?';

  @override
  String get selectYourLanguage => 'Velg språket ditt';

  @override
  String get actionItemsTitle => 'Oppgaver';

  @override
  String get actionItemsDescription => 'Trykk for å redigere • Langt trykk for å velge • Sveip for handlinger';

  @override
  String get tabToDo => 'Å gjøre';

  @override
  String get tabDone => 'Ferdig';

  @override
  String get tabOld => 'Gamle';

  @override
  String get emptyTodoMessage => '🎉 Alt ferdig!\nIngen ventende oppgaver';

  @override
  String get emptyDoneMessage => 'Ingen fullførte elementer ennå';

  @override
  String get emptyOldMessage => '✅ Ingen gamle oppgaver';

  @override
  String get noItems => 'Ingen elementer';

  @override
  String get actionItemMarkedIncomplete => 'Oppgave merket som ufullført';

  @override
  String get actionItemCompleted => 'Oppgave fullført';

  @override
  String get deleteActionItemTitle => 'Slett oppgave';

  @override
  String get deleteActionItemMessage => 'Slette denne oppgaven?';

  @override
  String get deleteSelectedItemsTitle => 'Slette valgte elementer';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Slette $count valgte oppgave$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Oppgave \"$description\" slettet';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count oppgave$s slettet';
  }

  @override
  String get failedToDeleteItem => 'Kunne ikke slette oppgave';

  @override
  String get failedToDeleteItems => 'Kunne ikke slette elementer';

  @override
  String get failedToDeleteSomeItems => 'Kunne ikke slette noen elementer';

  @override
  String get welcomeActionItemsTitle => 'Klar for oppgaver';

  @override
  String get welcomeActionItemsDescription =>
      'AI-en din vil automatisk trekke ut oppgaver fra samtalene dine. De vil dukke opp her når de opprettes.';

  @override
  String get autoExtractionFeature => 'Automatisk trukket ut fra samtaler';

  @override
  String get editSwipeFeature => 'Trykk for å redigere, sveip for å fullføre eller slette';

  @override
  String itemsSelected(int count) {
    return '$count valgt';
  }

  @override
  String get selectAll => 'Velg alle';

  @override
  String get deleteSelected => 'Slett valgte';

  @override
  String get searchMemories => 'Søk i minner';

  @override
  String get memoryDeleted => 'Minne slettet';

  @override
  String get memoryHistoryPartial =>
      'Deler av minnehistorikken er ikke tilgjengelig. Viser historikken som er mottatt så langt.';

  @override
  String get memoryHistory => 'Historikk';

  @override
  String get recordingWithYourPhone => 'Tar opp med telefonen';

  @override
  String get wrapUp => 'Avslutt';

  @override
  String get recordingDiscarded => 'Opptaket er forkastet';

  @override
  String get undo => 'Angre';

  @override
  String get noMemoriesYet => 'Ingen minner ennå';

  @override
  String get noAutoMemories => 'Ingen automatisk uttrukne minner ennå';

  @override
  String get noManualMemories => 'Ingen manuelle minner ennå';

  @override
  String get noMemoriesInCategories => 'Ingen minner i disse kategoriene';

  @override
  String get noMemoriesFound => 'Ingen minner funnet';

  @override
  String get addFirstMemory => 'Legg til ditt første minne';

  @override
  String get clearMemoryTitle => 'Tømme Omis minne';

  @override
  String get clearMemoryMessage => 'Alle minnene dine slettes. Dette kan ikke angres.';

  @override
  String get clearMemoryButton => 'Tøm minne';

  @override
  String get memoryClearedSuccess => 'Omis minne om deg har blitt tømt';

  @override
  String get noMemoriesToDelete => 'Ingen minner å slette';

  @override
  String get createMemoryTooltip => 'Opprett nytt minne';

  @override
  String get createActionItemTooltip => 'Opprett ny oppgave';

  @override
  String get memoryManagement => 'Minnehåndtering';

  @override
  String get filterMemories => 'Filtrer minner';

  @override
  String totalMemoriesCount(int count) {
    return 'Du har $count totale minner';
  }

  @override
  String get publicMemories => 'Offentlige minner';

  @override
  String get privateMemories => 'Private minner';

  @override
  String get makeAllPrivate => 'Gjør alle minner private';

  @override
  String get makeAllPublic => 'Gjør alle minner offentlige';

  @override
  String get deleteAllMemories => 'Slett alle minner';

  @override
  String get allMemoriesPrivateResult => 'Alle minner er nå private';

  @override
  String get allMemoriesPublicResult => 'Alle minner er nå offentlige';

  @override
  String get newMemory => '✨ Nytt minne';

  @override
  String get editMemory => '✏️ Rediger minne';

  @override
  String get pinAsBaseline => 'Fest som grunnlag';

  @override
  String get unpinAsBaseline => 'Løsne fra grunnlag';

  @override
  String get baselineMemory => 'Grunnlagsminne';

  @override
  String get memoryContentHint => 'Jeg foretrekker møter om morgenen.';

  @override
  String get failedToSaveMemory => 'Kunne ikke lagre. Sjekk forbindelsen din.';

  @override
  String get saveMemory => 'Lagre minne';

  @override
  String get retry => 'Prøv igjen';

  @override
  String get createActionItem => 'Opprett oppgave';

  @override
  String get editActionItem => 'Rediger oppgave';

  @override
  String get actionItemDescriptionHint => 'Hva må gjøres?';

  @override
  String get actionItemDescriptionEmpty => 'Oppgavebeskrivelsen kan ikke være tom.';

  @override
  String get actionItemUpdated => 'Oppgave oppdatert';

  @override
  String get failedToUpdateActionItem => 'Kunne ikke oppdatere oppgave';

  @override
  String get actionItemCreated => 'Oppgave opprettet';

  @override
  String get failedToCreateActionItem => 'Kunne ikke opprette oppgave';

  @override
  String get dueDate => 'Forfallsdato';

  @override
  String get time => 'Tid';

  @override
  String get addDueDate => 'Legg til forfallsdato';

  @override
  String get pressDoneToSave => 'Trykk ferdig for å lagre';

  @override
  String get pressDoneToCreate => 'Trykk ferdig for å opprette';

  @override
  String get filterAll => 'Alle';

  @override
  String get filterSystem => 'Om deg';

  @override
  String get filterInteresting => 'Innsikter';

  @override
  String get filterManual => 'Manuell';

  @override
  String get completed => 'Fullført';

  @override
  String get markComplete => 'Marker som fullført';

  @override
  String get actionItemDeleted => 'Oppgave slettet';

  @override
  String get failedToDeleteActionItem => 'Kunne ikke slette oppgave';

  @override
  String get deleteActionItemConfirmTitle => 'Slett oppgave';

  @override
  String get deleteActionItemConfirmMessage => 'Slette denne oppgaven?';

  @override
  String get appLanguage => 'Appspråk';

  @override
  String get appInterfaceSectionTitle => 'App-grensesnitt';

  @override
  String get speechTranscriptionSectionTitle => 'Tale og transkripsjon';

  @override
  String get languageSettingsHelperText =>
      'Appspråk endrer menyer og knapper. Primærspråk påvirker hvordan opptakene dine transkriberes.';

  @override
  String get translationNotice => 'Oversettelsesvarsel';

  @override
  String get translationNoticeMessage =>
      'Omi oversetter samtaler til hovedspråket ditt. Oppdater det når som helst i Innstillinger → Profiler.';

  @override
  String get pleaseCheckInternetConnection => 'Vennligst sjekk internettforbindelsen din og prøv igjen';

  @override
  String get pleaseSelectReason => 'Vennligst velg en grunn';

  @override
  String get tellUsMoreWhatWentWrong => 'Fortell oss mer om hva som gikk galt…';

  @override
  String get selectText => 'Velg tekst';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Maksimum $count mål tillatt';
  }

  @override
  String get conversationCannotBeMerged => 'Denne samtalen kan ikke slås sammen (låst eller allerede slås sammen)';

  @override
  String get pleaseEnterFolderName => 'Vennligst skriv inn et mappenavn';

  @override
  String get failedToCreateFolder => 'Kunne ikke opprette mappe';

  @override
  String get failedToUpdateFolder => 'Kunne ikke oppdatere mappe';

  @override
  String get folderName => 'Mappenavn';

  @override
  String get descriptionOptional => 'Beskrivelse (valgfritt)';

  @override
  String get failedToDeleteFolder => 'Kunne ikke slette mappe';

  @override
  String get editFolder => 'Rediger mappe';

  @override
  String get deleteFolder => 'Slett mappe';

  @override
  String get transcriptCopiedToClipboard => 'Transkript kopiert til utklippstavlen';

  @override
  String get summaryCopiedToClipboard => 'Sammendrag kopiert til utklippstavle';

  @override
  String get conversationUrlCouldNotBeShared => 'Samtale-URL kunne ikke deles.';

  @override
  String get urlCopiedToClipboard => 'URL kopiert til utklippstavlen';

  @override
  String get exportTranscript => 'Eksporter transkript';

  @override
  String get exportSummary => 'Eksporter sammendrag';

  @override
  String get exportButton => 'Eksporter';

  @override
  String get actionItemsCopiedToClipboard => 'Oppgaver kopiert til utklippstavlen';

  @override
  String get summarize => 'Oppsummer';

  @override
  String get generateSummary => 'Generer sammendrag';

  @override
  String get conversationNotFoundOrDeleted => 'Samtale ikke funnet eller har blitt slettet';

  @override
  String get deleteMemory => 'Slett minne';

  @override
  String get thisActionCannotBeUndone => 'Dette kan ikke angres.';

  @override
  String memoriesCount(int count) {
    return '$count minner';
  }

  @override
  String get noMemoriesInCategory => 'Ingen minner i denne kategorien ennå';

  @override
  String get addYourFirstMemory => 'Legg til ditt første minne';

  @override
  String get firmwareDisconnectUsb => 'Koble fra USB';

  @override
  String get firmwareUsbWarning => 'USB-tilkobling under oppdateringer kan skade enheten din.';

  @override
  String get firmwareBatteryRequirement => 'Batteri over 30%';

  @override
  String get firmwareEnsureBattery => 'Sørg for at enheten din har 30% batteri.';

  @override
  String get firmwareStableConnection => 'Stabil tilkobling';

  @override
  String get firmwareConnectWifi => 'Koble til WiFi eller mobildata.';

  @override
  String failedToStartUpdate(String error) {
    return 'Kunne ikke starte oppdatering: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Før oppdatering, sørg for:';

  @override
  String get confirmed => 'Bekreftet!';

  @override
  String get release => 'Slipp';

  @override
  String get slideToUpdate => 'Gli for å oppdatere';

  @override
  String copiedToClipboard(String title) {
    return '$title kopiert til utklippstavlen';
  }

  @override
  String get batteryLevel => 'Batterinivå';

  @override
  String get charging => 'Lader';

  @override
  String get productUpdate => 'Produktoppdatering';

  @override
  String get offline => 'Frakoblet';

  @override
  String get available => 'Tilgjengelig';

  @override
  String get unpairDeviceDialogTitle => 'Opphev sammenkoblingen av enheten';

  @override
  String get unpairDeviceDialogMessage =>
      'Dette vil oppheve sammenkoblingen av enheten slik at den kan kobles til en annen telefon. Du må gå til Innstillinger > Bluetooth og glemme enheten for å fullføre prosessen.';

  @override
  String get unpair => 'Opphev sammenkobling';

  @override
  String get unpairAndForgetDevice => 'Opphev sammenkobling og glem enheten';

  @override
  String get unknownDevice => 'Ukjent';

  @override
  String get unknown => 'Ukjent';

  @override
  String get productName => 'Produktnavn';

  @override
  String get serialNumber => 'Serienummer';

  @override
  String get connected => 'Tilkoblet';

  @override
  String get privacyPolicyTitle => 'Personvernregler';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label kopiert';
  }

  @override
  String get noApiKeysYet => 'Ingen API-nøkler ennå. Opprett en for å integrere med appen din.';

  @override
  String get createKeyToGetStarted => 'Opprett en nøkkel for å komme i gang';

  @override
  String get setWhenConversationsAutoEnd => 'Hvor lenge Omi venter i stillhet før en samtale avsluttes';

  @override
  String get importDataFromOtherSources => 'Importer data fra andre kilder';

  @override
  String get debugAndDiagnostics => 'Feilsøking og diagnostikk';

  @override
  String get autoDeletesAfter3Days => 'Slettes automatisk etter 3 dager';

  @override
  String get helpsDiagnoseIssues => 'Hjelper med å diagnostisere problemer';

  @override
  String get exportStartedMessage => 'Eksport startet. Dette kan ta noen sekunder…';

  @override
  String get exportConversationsToJson => 'Eksporter samtaler til en JSON-fil';

  @override
  String get knowledgeGraphDeletedSuccess => 'Kunnskapsgraf slettet';

  @override
  String failedToDeleteGraph(String error) {
    return 'Kunne ikke slette graf: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Koble AI-assistenter til dataene dine';

  @override
  String get realTimeTranscript => 'Sanntidstranskript';

  @override
  String get experimental => 'Eksperimentell';

  @override
  String get transcriptionDiagnostics => 'Transkripsjon-diagnostikk';

  @override
  String get detailedDiagnosticMessages => 'Detaljerte diagnostiske meldinger';

  @override
  String get followUpQuestions => 'Oppfølgingsspørsmål';

  @override
  String get suggestQuestionsAfterConversations => 'Foreslå spørsmål etter samtaler';

  @override
  String get goalTracker => 'Målsporer';

  @override
  String get trackPersonalGoalsOnHomepage => 'Spor dine personlige mål på startsiden';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Oppgavebeskrivelsen kan ikke være tom';

  @override
  String get saved => 'Lagret';

  @override
  String get overdue => 'Forsinket';

  @override
  String get failedToUpdateDueDate => 'Kunne ikke oppdatere forfallsdato';

  @override
  String get markIncomplete => 'Marker som ufullstendig';

  @override
  String get editDueDate => 'Rediger forfallsdato';

  @override
  String get setDueDate => 'Angi forfallsdato';

  @override
  String get clearDueDate => 'Fjern forfallsdato';

  @override
  String get failedToClearDueDate => 'Kunne ikke fjerne forfallsdato';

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
  String get howDoesItWork => 'Hvordan fungerer det?';

  @override
  String get sdCardSyncDescription => 'SD-kortsynkronisering vil importere minnene dine fra SD-kortet til appen';

  @override
  String get checksForAudioFiles => 'Sjekker for lydfiler på SD-kortet';

  @override
  String get omiSyncsAudioFiles => 'Omi synkroniserer deretter lydfilene med serveren';

  @override
  String get serverProcessesAudio => 'Serveren behandler lydfilene og oppretter minner';

  @override
  String get youreAllSet => 'Du er klar!';

  @override
  String get startUsingOmi => 'Begynn å bruke Omi';

  @override
  String get back => 'Tilbake';

  @override
  String get keyboardShortcuts => 'Tastatursnarveier';

  @override
  String get toggleControlBar => 'Veksle kontrollinje';

  @override
  String get pressKeys => 'Trykk på taster…';

  @override
  String get cmdRequired => '⌘ påkrevd';

  @override
  String get invalidKey => 'Ugyldig tast';

  @override
  String get space => 'Mellomrom';

  @override
  String get search => 'Søk';

  @override
  String get searchPlaceholder => 'Søk';

  @override
  String get untitledConversation => 'Navnløs samtale';

  @override
  String countRemaining(String count) {
    return '$count gjenstående';
  }

  @override
  String get addGoal => 'Legg til mål';

  @override
  String get editGoal => 'Rediger mål';

  @override
  String get icon => 'Ikon';

  @override
  String get goalTitle => 'Måltittel';

  @override
  String get current => 'Nåværende';

  @override
  String get target => 'Mål';

  @override
  String get saveGoal => 'Lagre';

  @override
  String get goals => 'Mål';

  @override
  String get tapToAddGoal => 'Trykk for å legge til et mål';

  @override
  String welcomeBack(String name) {
    return 'Velkommen tilbake, $name';
  }

  @override
  String get yourConversations => 'Dine samtaler';

  @override
  String get reviewAndManageConversations => 'Gjennomgå og administrer dine registrerte samtaler';

  @override
  String get useMobileAppToCapture => 'Bruk mobilappen din til å ta opp lyd';

  @override
  String get showAll => 'Vis alle →';

  @override
  String get noTasksForToday => 'Ingen oppgaver for i dag.\nSpør Omi om flere oppgaver eller opprett manuelt.';

  @override
  String get dailyScore => 'DAGLIG POENGSUM';

  @override
  String get searchResults => 'Søkeresultater';

  @override
  String get actionItems => 'Oppgaver';

  @override
  String get tasksToday => 'I dag';

  @override
  String get tasksTomorrow => 'I morgen';

  @override
  String get tasksNoDeadline => 'Ingen frist';

  @override
  String get tasksLater => 'Senere';

  @override
  String get loadingTasks => 'Laster oppgaver…';

  @override
  String get tasks => 'Oppgaver';

  @override
  String get swipeTasksToIndent => 'Sveip oppgaver for innrykk, dra mellom kategorier';

  @override
  String get create => 'Opprett';

  @override
  String get noTasksYet => 'Ingen oppgaver ennå';

  @override
  String get tasksFromConversationsWillAppear =>
      'Oppgaver fra samtalene dine vises her.\nKlikk på Opprett for å legge til en manuelt.';

  @override
  String get monthJan => 'Jan';

  @override
  String get monthFeb => 'Feb';

  @override
  String get monthMar => 'Mar';

  @override
  String get monthApr => 'Apr';

  @override
  String get monthMay => 'Mai';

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
  String get monthDec => 'Des';

  @override
  String get timePM => 'PM';

  @override
  String get timeAM => 'AM';

  @override
  String get actionItemUpdatedSuccessfully => 'Oppgaven ble oppdatert';

  @override
  String get actionItemCreatedSuccessfully => 'Oppgaven ble opprettet';

  @override
  String get actionItemDeletedSuccessfully => 'Oppgaven ble slettet';

  @override
  String get deleteActionItem => 'Slett oppgave';

  @override
  String get deleteActionItemConfirmation => 'Slette denne oppgaven? Dette kan ikke angres.';

  @override
  String get enterActionItemDescription => 'Skriv inn oppgavebeskrivelse';

  @override
  String get markAsCompleted => 'Merk som fullført';

  @override
  String get setDueDateAndTime => 'Angi forfallsdato og klokkeslett';

  @override
  String get reloadingApps => 'Laster inn apper på nytt…';

  @override
  String get loadingApps => 'Laster inn apper…';

  @override
  String get browseInstallCreateApps => 'Bla gjennom, installer og opprett apper';

  @override
  String get all => 'Alle';

  @override
  String get open => 'Åpne';

  @override
  String get install => 'Installer';

  @override
  String get noAppsAvailable => 'Ingen apper tilgjengelige';

  @override
  String get unableToLoadApps => 'Kan ikke laste inn apper';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Prøv å justere søkeordene eller filtrene dine';

  @override
  String get checkBackLaterForNewApps => 'Sjekk tilbake senere for nye apper';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Vennligst sjekk internettilkoblingen din og prøv igjen';

  @override
  String get createNewApp => 'Opprett ny app';

  @override
  String get buildSubmitCustomOmiApp => 'Bygg og send inn din tilpassede Omi-app';

  @override
  String get submittingYourApp => 'Sender inn appen din…';

  @override
  String get preparingFormForYou => 'Forbereder skjemaet for deg…';

  @override
  String get appDetails => 'App-detaljer';

  @override
  String get paymentDetails => 'Betalingsdetaljer';

  @override
  String get previewAndScreenshots => 'Forhåndsvisning og skjermbilder';

  @override
  String get appCapabilities => 'App-funksjoner';

  @override
  String get aiPrompts => 'AI-instrukser';

  @override
  String get chatPrompt => 'Chat-instruksjon';

  @override
  String get chatPromptPlaceholder =>
      'Du er en fantastisk app, jobben din er å svare på brukerforespørsler og få dem til å føle seg bra…';

  @override
  String get conversationPrompt => 'Samtaleprompt';

  @override
  String get conversationPromptPlaceholder =>
      'Du er en fantastisk app, du vil få en transkripsjon og sammendrag av en samtale…';

  @override
  String get notificationScopes => 'Varslingsområder';

  @override
  String get appPrivacyAndTerms => 'App-personvern og -vilkår';

  @override
  String get makeMyAppPublic => 'Gjør appen min offentlig';

  @override
  String get submitAppTermsAgreement =>
      'Ved å sende inn denne appen godtar jeg Omi AI sine tjenestevilkår og personvernerklæring';

  @override
  String get submitApp => 'Send inn app';

  @override
  String get needHelpGettingStarted => 'Trenger du hjelp til å komme i gang?';

  @override
  String get clickHereForAppBuildingGuides => 'Klikk her for app-byggingsveiledninger og dokumentasjon';

  @override
  String get submitAppQuestion => 'Send inn app?';

  @override
  String get submitAppPublicDescription =>
      'Appen din vil bli gjennomgått og gjort offentlig. Du kan begynne å bruke den umiddelbart, selv under gjennomgangen!';

  @override
  String get submitAppPrivateDescription =>
      'Appen din vil bli gjennomgått og gjort tilgjengelig for deg privat. Du kan begynne å bruke den umiddelbart, selv under gjennomgangen!';

  @override
  String get startEarning => 'Begynn å tjene! 💰';

  @override
  String get connectStripeOrPayPal => 'Koble til Stripe eller PayPal for å motta betalinger for appen din.';

  @override
  String get connectNow => 'Koble til nå';

  @override
  String get installsCount => 'Installasjoner';

  @override
  String get uninstallApp => 'Avinstaller app';

  @override
  String get subscribe => 'Abonner';

  @override
  String get dataAccessNotice => 'Datatilgangsvarsel';

  @override
  String get dataAccessWarning =>
      'Denne appen vil få tilgang til dataene dine. Omi AI er ikke ansvarlig for hvordan dataene dine brukes, endres eller slettes av denne appen';

  @override
  String get installApp => 'Installer app';

  @override
  String get betaTesterNotice =>
      'Du er betatester for denne appen. Den er ikke offentlig ennå. Den vil bli offentlig når den er godkjent.';

  @override
  String get appUnderReviewOwner =>
      'Appen din er under vurdering og bare synlig for deg. Den vil bli offentlig når den er godkjent.';

  @override
  String get appRejectedNotice =>
      'Appen din har blitt avvist. Vennligst oppdater appdetaljene og send inn på nytt for vurdering.';

  @override
  String get setupSteps => 'Oppsettstrinn';

  @override
  String get setupInstructions => 'Oppsettsinstruksjoner';

  @override
  String get integrationInstructions => 'Integrasjonsanvisninger';

  @override
  String get preview => 'Forhåndsvisning';

  @override
  String get aboutTheApp => 'Om appen';

  @override
  String get chatPersonality => 'Chat-personlighet';

  @override
  String get ratingsAndReviews => 'Vurderinger og anmeldelser';

  @override
  String get noRatings => 'ingen vurderinger';

  @override
  String ratingsCount(String count) {
    return '$count+ vurderinger';
  }

  @override
  String get errorActivatingApp => 'Feil ved aktivering av app';

  @override
  String get integrationSetupRequired => 'Hvis dette er en integrasjonsapp, sørg for at oppsettet er fullført.';

  @override
  String get installed => 'Installert';

  @override
  String get appIdLabel => 'App-ID';

  @override
  String get appNameLabel => 'Appnavn';

  @override
  String get appNamePlaceholder => 'Min fantastiske app';

  @override
  String get pleaseEnterAppName => 'Vennligst oppgi appnavn';

  @override
  String get categoryLabel => 'Kategori';

  @override
  String get selectCategory => 'Velg kategori';

  @override
  String get descriptionLabel => 'Beskrivelse';

  @override
  String get appDescriptionPlaceholder =>
      'Min fantastiske app er en flott app som gjør fantastiske ting. Det er den beste appen!';

  @override
  String get pleaseProvideValidDescription => 'Vennligst oppgi en gyldig beskrivelse';

  @override
  String get appPricingLabel => 'App-priser';

  @override
  String get noneSelected => 'Ingen valgt';

  @override
  String get appIdCopiedToClipboard => 'App-ID kopiert til utklippstavle';

  @override
  String get appCategoryModalTitle => 'App-kategori';

  @override
  String get pricingFree => 'Gratis';

  @override
  String get pricingPaid => 'Betalt';

  @override
  String get loadingCapabilities => 'Laster inn funksjoner…';

  @override
  String get filterInstalled => 'Installert';

  @override
  String get filterMyApps => 'Mine apper';

  @override
  String get clearSelection => 'Tøm valg';

  @override
  String get filterCategory => 'Kategori';

  @override
  String get rating4PlusStars => '4+ stjerner';

  @override
  String get rating3PlusStars => '3+ stjerner';

  @override
  String get rating2PlusStars => '2+ stjerner';

  @override
  String get rating1PlusStars => '1+ stjerne';

  @override
  String get filterRating => 'Vurdering';

  @override
  String get filterCapabilities => 'Funksjoner';

  @override
  String get noNotificationScopesAvailable => 'Ingen varslingsområder tilgjengelig';

  @override
  String get popularApps => 'Populære apper';

  @override
  String get pleaseProvidePrompt => 'Vennligst oppgi en ledetekst';

  @override
  String chatWithAppName(String appName) {
    return 'Chat med $appName';
  }

  @override
  String get defaultAiAssistant => 'Standard AI-assistent';

  @override
  String get readyToChat => '✨ Klar til å chatte!';

  @override
  String get connectionNeeded => '🌐 Tilkobling kreves';

  @override
  String get checkInternetConnection => 'Vennligst sjekk internettforbindelsen din';

  @override
  String get wasThisHelpful => 'Var dette nyttig?';

  @override
  String get thankYouForFeedback => 'Takk for tilbakemeldingen!';

  @override
  String get maxFilesUploadError => 'Du kan bare laste opp 4 filer om gangen';

  @override
  String get attachedFiles => '📎 Vedlagte filer';

  @override
  String get takePhoto => 'Ta bilde';

  @override
  String get captureWithCamera => 'Ta opp med kamera';

  @override
  String get selectImages => 'Velg bilder';

  @override
  String get chooseFromGallery => 'Velg fra galleri';

  @override
  String get selectFile => 'Velg en fil';

  @override
  String get chooseAnyFileType => 'Velg hvilken som helst filtype';

  @override
  String get cannotReportOwnMessages => 'Du kan ikke rapportere dine egne meldinger';

  @override
  String get messageReportedSuccessfully => '✅ Melding rapportert';

  @override
  String get confirmReportMessage => 'Rapportere denne meldingen?';

  @override
  String get selectChatAssistant => 'Velg chat-assistent';

  @override
  String get enableMoreApps => 'Aktiver flere apper';

  @override
  String get chatCleared => 'Chat tømt';

  @override
  String get clearChatTitle => 'Tøm chat?';

  @override
  String get confirmClearChat => 'Tømme denne chatten? Dette kan ikke angres.';

  @override
  String get copy => 'Kopiér';

  @override
  String get share => 'Del';

  @override
  String get report => 'Rapporter';

  @override
  String get microphonePermissionRequired => 'Mikrofontillatelse kreves for stemmeoptak.';

  @override
  String get microphonePermissionDenied =>
      'Mikrofontillatelse nektet. Vennligst gi tillatelse i Systeminnstillinger > Personvern og sikkerhet > Mikrofon.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Kunne ikke sjekke mikrofontillatelse: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Kunne ikke transkribere lyd';

  @override
  String get transcribing => 'Transkriberer…';

  @override
  String get discardedConversation => 'Forkastet samtale';

  @override
  String get at => 'kl.';

  @override
  String get from => 'fra';

  @override
  String get copied => 'Kopiert';

  @override
  String get copyLink => 'Kopier lenke';

  @override
  String get hideTranscript => 'Skjul transkripsjon';

  @override
  String get viewTranscript => 'Vis transkripsjon';

  @override
  String get conversationDetails => 'Samtaledetaljer';

  @override
  String get transcript => 'Transkripsjon';

  @override
  String segmentsCount(int count) {
    return '$count segmenter';
  }

  @override
  String get noTranscriptAvailable => 'Ingen transkripsjon tilgjengelig';

  @override
  String get noTranscriptMessage => 'Denne samtalen har ikke en transkripsjon.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'Samtale-URL kunne ikke genereres.';

  @override
  String get failedToGenerateConversationLink => 'Kunne ikke generere samtalelenke';

  @override
  String get failedToGenerateShareLink => 'Kunne ikke generere delingslenke';

  @override
  String get reloadingConversations => 'Laster samtaler på nytt…';

  @override
  String get user => 'Bruker';

  @override
  String get starred => 'Stjernemerket';

  @override
  String get date => 'Dato';

  @override
  String get noResultsFound => 'Ingen resultater funnet';

  @override
  String get tryAdjustingSearchTerms => 'Prøv å justere søkeordene dine';

  @override
  String get starConversationsToFindQuickly => 'Merk samtaler med stjerne for å finne dem raskt her';

  @override
  String noConversationsOnDate(String date) {
    return 'Ingen samtaler $date';
  }

  @override
  String get trySelectingDifferentDate => 'Prøv å velge en annen dato';

  @override
  String get conversations => 'Samtaler';

  @override
  String get chat => 'Chat';

  @override
  String get actions => 'Handlinger';

  @override
  String get syncAvailable => 'Synkronisering tilgjengelig';

  @override
  String get referAFriend => 'Henvis en venn';

  @override
  String get help => 'Hjelp';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Oppgrader til Omi Pro';

  @override
  String get getOmiDevice => 'Skaff Omi-enhet';

  @override
  String get loadingMemories => 'Laster minner…';

  @override
  String get allMemories => 'Alle minner';

  @override
  String get aboutYou => 'Om deg';

  @override
  String get manual => 'Manuell';

  @override
  String get loadingYourMemories => 'Laster minnene dine…';

  @override
  String get createYourFirstMemory => 'Opprett ditt første minne for å komme i gang';

  @override
  String get tryAdjustingFilter => 'Prøv å justere søket eller filteret ditt';

  @override
  String get whatWouldYouLikeToRemember => 'Hva vil du huske?';

  @override
  String get category => 'Kategori';

  @override
  String get public => 'Offentlig';

  @override
  String get transcriptEditLimitReached =>
      'Denne transkripsjonen har nådd grensen for redigeringer. Endringen din ble ikke lagret.';

  @override
  String get failedToSaveCheckConnection => 'Kunne ikke lagre. Sjekk tilkoblingen din.';

  @override
  String get createMemory => 'Opprett minne';

  @override
  String get deleteMemoryConfirmation => 'Slette dette minnet? Dette kan ikke angres.';

  @override
  String get makePrivate => 'Gjør privat';

  @override
  String get total => 'Totalt';

  @override
  String get makeAllMemoriesPrivate => 'Gjør alle minner private';

  @override
  String get makeAllMemoriesPublic => 'Gjør alle minner offentlige';

  @override
  String get permanentlyRemoveAllMemories => 'Fjern permanent alle minner fra Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Alle minner er nå private';

  @override
  String get allMemoriesAreNowPublic => 'Alle minner er nå offentlige';

  @override
  String get clearOmisMemory => 'Tøm Omis minne';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Alle $count minnene slettes. Dette kan ikke angres.';
  }

  @override
  String get omisMemoryCleared => 'Omis minne om deg er tømt';

  @override
  String get welcomeToOmi => 'Velkommen til Omi';

  @override
  String get continueWithApple => 'Fortsett med Apple';

  @override
  String get continueWithGoogle => 'Fortsett med Google';

  @override
  String get byContinuingYouAgree => 'Ved å fortsette godtar du våre ';

  @override
  String get termsOfService => 'Tjenestevilkår';

  @override
  String get and => ' og ';

  @override
  String get dataAndPrivacy => 'Data og personvern';

  @override
  String get secureAuthViaAppleId => 'Sikker autentisering via Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Sikker autentisering via Google-konto';

  @override
  String get whatWeCollect => 'Hva vi samler inn';

  @override
  String get dataCollectionMessage =>
      'Ved å fortsette vil samtalene, opptakene og personlige informasjon bli sikkert lagret på våre servere for å gi AI-drevne innsikter og aktivere alle appfunksjoner.';

  @override
  String get dataProtection => 'Databeskyttelse';

  @override
  String get yourDataIsProtected => 'Dataene dine er beskyttet og styres av vår ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Vennligst velg ditt primære språk';

  @override
  String get chooseYourLanguage => 'Velg språket ditt';

  @override
  String get searchLanguages => 'Søk språk';

  @override
  String get selectALanguage => 'Velg et språk';

  @override
  String get tryDifferentSearchTerm => 'Prøv et annet søkeord';

  @override
  String get pleaseEnterYourName => 'Vennligst skriv inn navnet ditt';

  @override
  String get nameMustBeAtLeast2Characters => 'Navnet må være minst 2 tegn';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Fortell oss hvordan du vil bli tiltalt. Dette hjelper til med å personalisere Omi-opplevelsen din.';

  @override
  String charactersCount(int count) {
    return '$count tegn';
  }

  @override
  String get microphoneAccess => 'Mikrofontilgang';

  @override
  String get recordAudioConversations => 'Ta opp lydsamtaler';

  @override
  String get screenRecording => 'Skjermopptak';

  @override
  String get captureSystemAudioFromMeetings => 'Fang opp systemlyd fra møter';

  @override
  String get screenRecordingDescription =>
      'Omi trenger tillatelse til skjermopptak for å fange opp systemlyd fra nettleserbaserte møter.';

  @override
  String get accessibility => 'Tilgjengelighet';

  @override
  String get detectBrowserBasedMeetings => 'Oppdag nettleserbaserte møter';

  @override
  String get accessibilityDescription =>
      'Omi trenger tilgjengelighetstillatelse for å oppdage når du deltar i Zoom-, Meet- eller Teams-møter i nettleseren din.';

  @override
  String get pleaseWait => 'Vennligst vent…';

  @override
  String get joinTheCommunity => 'Bli med i fellesskapet!';

  @override
  String get loadingProfile => 'Laster profil…';

  @override
  String get profileSettings => 'Profilinnstillinger';

  @override
  String get noEmailSet => 'Ingen e-post angitt';

  @override
  String get userIdCopiedToClipboard => 'Bruker-ID kopiert';

  @override
  String get yourInformation => 'Din Informasjon';

  @override
  String get setYourName => 'Angi navnet ditt';

  @override
  String get changeYourName => 'Endre navnet ditt';

  @override
  String get voiceAndPeople => 'Stemme og Personer';

  @override
  String get teachOmiYourVoice => 'Lær Omi stemmen din';

  @override
  String get tellOmiWhoSaidIt => 'Fortell Omi hvem som sa det 🗣️';

  @override
  String get payment => 'Betaling';

  @override
  String get addOrChangeYourPaymentMethod => 'Legg til eller endre betalingsmetode';

  @override
  String get preferences => 'Innstillinger';

  @override
  String get helpImproveOmiBySharing => 'Hjelp til med å forbedre Omi ved å dele anonymiserte analysedata';

  @override
  String get deleteAccount => 'Slett Konto';

  @override
  String get deleteYourAccountAndAllData => 'Slett kontoen din og alle data';

  @override
  String get clearLogs => 'Tøm logger';

  @override
  String get debugLogsCleared => 'Feilsøkingslogger tømt';

  @override
  String get exportConversations => 'Eksporter samtaler';

  @override
  String get exportAllConversationsToJson => 'Eksporter alle samtalene dine til en JSON-fil.';

  @override
  String get conversationsExportStarted => 'Eksport av samtaler startet. Dette kan ta noen sekunder, vennligst vent.';

  @override
  String get mcpDescription =>
      'For å koble Omi til andre applikasjoner for å lese, søke og administrere minnene og samtalene dine. Opprett en nøkkel for å komme i gang.';

  @override
  String get apiKeys => 'API-nøkler';

  @override
  String errorLabel(String error) {
    return 'Feil: $error';
  }

  @override
  String get noApiKeysFound => 'Ingen API-nøkler funnet. Opprett en for å komme i gang.';

  @override
  String get advancedSettings => 'Avanserte innstillinger';

  @override
  String get triggersWhenNewConversationCreated => 'Utløses når en ny samtale opprettes.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Utløses når et nytt transkript mottas.';

  @override
  String get realtimeAudioBytes => 'Sanntids lydbytes';

  @override
  String get triggersWhenAudioBytesReceived => 'Utløses når lydbytes mottas.';

  @override
  String get everyXSeconds => 'Hvert x sekund';

  @override
  String get triggersWhenDaySummaryGenerated => 'Utløses når dagsammendraget genereres.';

  @override
  String get tryLatestExperimentalFeatures => 'Prøv de nyeste eksperimentelle funksjonene fra Omi-teamet.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Diagnostisk status for transkripsjonst jeneste';

  @override
  String get enableDetailedDiagnosticMessages =>
      'Aktiver detaljerte diagnostiske meldinger fra transkripsjonst jenesten';

  @override
  String get autoCreateAndTagNewSpeakers => 'Opprett og merk nye talere automatisk';

  @override
  String get automaticallyCreateNewPerson => 'Opprett automatisk en ny person når et navn oppdages i transkriptet.';

  @override
  String get pilotFeatures => 'Pilotfunksjoner';

  @override
  String get pilotFeaturesDescription => 'Disse funksjonene er tester og ingen støtte er garantert.';

  @override
  String get suggestFollowUpQuestion => 'Foreslå oppfølgingsspørsmål';

  @override
  String get saveSettings => 'Lagre Innstillinger';

  @override
  String get syncingDeveloperSettings => 'Synkroniserer utviklerinnstillinger…';

  @override
  String get summary => 'Sammendrag';

  @override
  String get auto => 'Automatisk';

  @override
  String get noSummaryForApp =>
      'Ingen oppsummering tilgjengelig for denne appen. Prøv en annen app for bedre resultater.';

  @override
  String get tryAnotherApp => 'Prøv en annen app';

  @override
  String generatedBy(String appName) {
    return 'Generert av $appName';
  }

  @override
  String get overview => 'Oversikt';

  @override
  String get otherAppResults => 'Resultater fra andre apper';

  @override
  String get unknownApp => 'Ukjent app';

  @override
  String get noSummaryAvailable => 'Ingen sammendrag tilgjengelig';

  @override
  String get conversationNoSummaryYet => 'Denne samtalen har ikke et sammendrag ennå.';

  @override
  String get chooseSummarizationApp => 'Velg sammendragsapp';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName satt som standard sammendragsapp';
  }

  @override
  String get letOmiChooseAutomatically => 'La Omi velge beste app automatisk';

  @override
  String get deleteConversationConfirmation => 'Slette denne samtalen? Dette kan ikke angres.';

  @override
  String get conversationDeleted => 'Samtale slettet';

  @override
  String get generatingLink => 'Genererer lenke…';

  @override
  String get editConversation => 'Rediger samtale';

  @override
  String get conversationLinkCopiedToClipboard => 'Samtalelenke kopiert til utklippstavle';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Samtaletranskipsjon kopiert til utklippstavle';

  @override
  String get editConversationDialogTitle => 'Rediger samtale';

  @override
  String get changeTheConversationTitle => 'Endre samtaleens tittel';

  @override
  String get conversationTitle => 'Samtaletittel';

  @override
  String get enterConversationTitle => 'Skriv inn samtaletittel…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Samtaletittel oppdatert';

  @override
  String get failedToUpdateConversationTitle => 'Kunne ikke oppdatere samtaletittel';

  @override
  String get errorUpdatingConversationTitle => 'Feil ved oppdatering av samtaletittel';

  @override
  String get settingUp => 'Setter opp…';

  @override
  String get startYourFirstRecording => 'Start ditt første opptak';

  @override
  String get preparingSystemAudioCapture => 'Forbereder systemlydopptak';

  @override
  String get reconnecting => 'Kobler til på nytt…';

  @override
  String get recordingActive => 'Opptak aktivt';

  @override
  String get startRecording => 'Start opptak';

  @override
  String resumingInCountdown(String countdown) {
    return 'Gjenopptar om ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Trykk på spill av for å fortsette';

  @override
  String get listeningForAudio => 'Lytter etter lyd…';

  @override
  String get preparingAudioCapture => 'Forbereder lydopptak';

  @override
  String get clickToBeginRecording => 'Klikk for å starte opptak';

  @override
  String get translated => 'oversatt';

  @override
  String get liveTranscript => 'Direktetranskribering';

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
  String get recording => 'Tar opp';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Mikrofon endret. Gjenopptar om ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Klikk på spill av for å fortsette eller stopp for å fullføre';

  @override
  String get settingUpSystemAudioCapture => 'Setter opp systemlydopptak';

  @override
  String get clickToBeginRecordingSystemAudio => 'Klikk for å starte systemlydopptak';

  @override
  String get you => 'Deg';

  @override
  String speakerWithId(String speakerId) {
    return 'Taler $speakerId';
  }

  @override
  String get translatedByOmi => 'oversatt av Omi';

  @override
  String get backToConversations => 'Tilbake til samtaler';

  @override
  String get systemAudio => 'System';

  @override
  String get mic => 'Mikrofon';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Lydinngang satt til $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Feil ved bytte av lydenhet: $error';
  }

  @override
  String get selectAudioInput => 'Velg lydinngang';

  @override
  String get loadingDevices => 'Laster inn enheter…';

  @override
  String get settingsHeader => 'INNSTILLINGER';

  @override
  String get plansAndBilling => 'Planer og Fakturering';

  @override
  String get calendarIntegration => 'Kalenderintegrasjon';

  @override
  String get dailySummary => 'Daglig sammendrag';

  @override
  String get developer => 'Utvikler';

  @override
  String get about => 'Om';

  @override
  String get selectTime => 'Velg tid';

  @override
  String get accountGroup => 'Konto';

  @override
  String get signOutQuestion => 'Logg ut?';

  @override
  String get signOutConfirmation =>
      'Du må logge på igjen for å se samtalene dine. Den sammenkoblede enheten og appinnstillingene blir på denne telefonen.';

  @override
  String get customVocabularyHeader => 'TILPASSET VOKABULAR';

  @override
  String get addWordsDescription => 'Legg til ord som Omi skal gjenkjenne under transkripsjon.';

  @override
  String get enterWordsHint => 'Skriv inn ord (kommaseparert)';

  @override
  String get dailySummaryHeader => 'DAGLIG SAMMENDRAG';

  @override
  String get dailySummaryTitle => 'Daglig Sammendrag';

  @override
  String get dailySummaryDescription => 'Få et personlig sammendrag av dagens samtaler levert som et varsel.';

  @override
  String get deliveryTime => 'Leveringstid';

  @override
  String get subscription => 'Abonnement';

  @override
  String get viewPlansAndUsage => 'Se Planer og Bruk';

  @override
  String get viewPlansDescription => 'Administrer abonnementet ditt og se bruksstatistikk';

  @override
  String get addOrChangePaymentMethod => 'Legg til eller endre betalingsmåten din';

  @override
  String get displayOptions => 'Visningsalternativer';

  @override
  String get showMeetingsInMenuBar => 'Vis møter i menylinjen';

  @override
  String get displayUpcomingMeetingsDescription => 'Vis kommende møter i menylinjen';

  @override
  String get showEventsWithoutParticipants => 'Vis hendelser uten deltakere';

  @override
  String get includePersonalEventsDescription => 'Inkluder personlige hendelser uten deltakere';

  @override
  String get upcomingMeetings => 'Kommende møter';

  @override
  String get checkingNext7Days => 'Sjekker de neste 7 dagene';

  @override
  String get shortcuts => 'Snarveier';

  @override
  String get shortcutChangeInstruction => 'Klikk på en snarvei for å endre den. Trykk Escape for å avbryte.';

  @override
  String get importDataDescription => 'Importer data fra andre kilder';

  @override
  String get exportConversationsDescription => 'Eksporter samtaler til JSON';

  @override
  String get exportingConversations => 'Eksporterer samtaler…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Slette kunnskapsgraf?';

  @override
  String get connectOmiWithAI => 'Koble Omi til AI-assistenter';

  @override
  String get noAPIKeys => 'Ingen API-nøkler. Opprett en for å komme i gang.';

  @override
  String get autoCreateWhenDetected => 'Opprett automatisk når navn oppdages';

  @override
  String get trackPersonalGoals => 'Spor personlige mål på startsiden';

  @override
  String get endpointURL => 'Endepunkt-URL';

  @override
  String get links => 'Lenker';

  @override
  String get discordMemberCount => 'Over 8000 medlemmer på Discord';

  @override
  String get userInformation => 'Brukerinformasjon';

  @override
  String get capabilities => 'Funksjoner';

  @override
  String get previewScreenshots => 'Forhåndsvisning av skjermbilder';

  @override
  String get holdOnPreparingForm => 'Vent litt, vi forbereder skjemaet for deg';

  @override
  String get bySubmittingYouAgreeToOmi => 'Ved å sende inn godtar du Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Vilkår og Personvernpolicy';

  @override
  String get helpsDiagnoseIssuesAutoDeletes =>
      'Hjelper med å diagnostisere problemer. Slettes automatisk etter 3 dager.';

  @override
  String get manageYourApp => 'Administrer appen din';

  @override
  String get updatingYourApp => 'Oppdaterer appen din';

  @override
  String get fetchingYourAppDetails => 'Henter app-detaljer';

  @override
  String get updateAppQuestion => 'Oppdater app?';

  @override
  String get updateAppConfirmation => 'Endringene publiseres etter at teamet vårt har gått gjennom dem.';

  @override
  String get updateApp => 'Oppdater app';

  @override
  String get createAndSubmitNewApp => 'Opprett og send inn en ny app';

  @override
  String appsCount(String count) {
    return 'Apper ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Private apper ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Offentlige apper ($count)';
  }

  @override
  String get no => 'Nei';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Abonnement kansellert. Det forblir aktivt til slutten av gjeldende faktureringsperiode.';

  @override
  String get failedToCancelSubscription => 'Kunne ikke kansellere abonnement. Prøv igjen.';

  @override
  String get invalidPaymentUrl => 'Ugyldig betalings-URL';

  @override
  String get permissionsAndTriggers => 'Tillatelser og utløsere';

  @override
  String get chatFeatures => 'Chat-funksjoner';

  @override
  String get uninstall => 'Avinstaller';

  @override
  String get installs => 'INSTALLASJONER';

  @override
  String get priceLabel => 'PRIS';

  @override
  String get updatedLabel => 'OPPDATERT';

  @override
  String get createdLabel => 'OPPRETTET';

  @override
  String get featuredLabel => 'FREMHEVET';

  @override
  String get cancelSubscriptionQuestion => 'Kanseller abonnement?';

  @override
  String get cancelSubscriptionConfirmation =>
      'Du vil fortsatt ha tilgang til slutten av gjeldende faktureringsperiode.';

  @override
  String get cancelSubscriptionButton => 'Kanseller abonnement';

  @override
  String get cancelling => 'Kansellerer…';

  @override
  String get betaTesterMessage =>
      'Du er betatester for denne appen. Den er ikke offentlig ennå. Den blir offentlig etter godkjenning.';

  @override
  String get appUnderReviewMessage =>
      'Appen din er under vurdering og bare synlig for deg. Den blir offentlig etter godkjenning.';

  @override
  String get appRejectedMessage => 'Appen din er avvist. Oppdater detaljene og send inn på nytt for vurdering.';

  @override
  String get invalidIntegrationUrl => 'Ugyldig integrasjons-URL';

  @override
  String get tapToComplete => 'Trykk for å fullføre';

  @override
  String get invalidSetupInstructionsUrl => 'Ugyldig URL for oppsettsinstruksjoner';

  @override
  String get pushToTalk => 'Trykk for å snakke';

  @override
  String get summaryPrompt => 'Sammendragsprompt';

  @override
  String get pleaseSelectARating => 'Velg en vurdering';

  @override
  String get reviewAddedSuccessfully => 'Anmeldelse lagt til 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Anmeldelse oppdatert 🚀';

  @override
  String get failedToSubmitReview => 'Kunne ikke sende anmeldelse. Prøv igjen.';

  @override
  String get addYourReview => 'Legg til din anmeldelse';

  @override
  String get editYourReview => 'Rediger din anmeldelse';

  @override
  String get writeAReviewOptional => 'Skriv en anmeldelse (valgfritt)';

  @override
  String get submitReview => 'Send anmeldelse';

  @override
  String get updateReview => 'Oppdater anmeldelse';

  @override
  String get yourReview => 'Din anmeldelse';

  @override
  String get anonymousUser => 'Anonym bruker';

  @override
  String get issueActivatingApp => 'Det oppstod et problem ved aktivering av denne appen. Prøv igjen.';

  @override
  String get dataAccessNoticeDescription =>
      'Denne appen vil få tilgang til dataene dine. Omi AI er ikke ansvarlig for hvordan dataene dine brukes, endres eller slettes av denne appen';

  @override
  String get copyUrl => 'Kopier URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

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
    return '$serviceName-integrasjon kommer snart';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Allerede eksportert til $platform';
  }

  @override
  String get anotherPlatform => 'en annen plattform';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Vennligst autentiser med $serviceName i Innstillinger > Oppgaveintegrasjoner';
  }

  @override
  String addingToService(String serviceName) {
    return 'Legger til i $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Lagt til i $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Kunne ikke legge til i $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Tillatelse avslått for Apple Påminnelser';

  @override
  String failedToCreateApiKey(String error) {
    return 'Kunne ikke opprette leverandør-API-nøkkel: $error';
  }

  @override
  String get createAKey => 'Opprett en nøkkel';

  @override
  String get apiKeyRevokedSuccessfully => 'API-nøkkel tilbakekalt';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Kunne ikke tilbakekalle API-nøkkel: $error';
  }

  @override
  String get omiApiKeys => 'Omi API-nøkler';

  @override
  String get apiKeysDescription =>
      'API-nøkler brukes til autentisering når appen din kommuniserer med Omi-serveren. De lar applikasjonen din opprette minner og få sikker tilgang til andre Omi-tjenester.';

  @override
  String get aboutOmiApiKeys => 'Om Omi API-nøkler';

  @override
  String get yourNewKey => 'Din nye nøkkel:';

  @override
  String get copyToClipboard => 'Kopier til utklippstavle';

  @override
  String get pleaseCopyKeyNow => 'Vennligst kopier den nå og skriv den ned på et trygt sted. ';

  @override
  String get willNotSeeAgain => 'Du vil ikke kunne se den igjen.';

  @override
  String get revokeKey => 'Tilbakekall nøkkel';

  @override
  String get revokeApiKeyQuestion => 'Tilbakekalle API-nøkkel?';

  @override
  String get revokeApiKeyWarning =>
      'Apper som bruker denne nøkkelen, mister tilgang til API-et. Dette kan ikke angres.';

  @override
  String get revoke => 'Tilbakekall';

  @override
  String get whatWouldYouLikeToCreate => 'Hva vil du lage?';

  @override
  String get createAnApp => 'Lag en app';

  @override
  String get itemApp => 'App';

  @override
  String keepItemPublic(String item) {
    return 'Behold $item offentlig';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Gjøre $item offentlig?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Gjøre $item privat?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Hvis du gjør $item offentlig, kan den brukes av alle';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Hvis du gjør $item privat nå, slutter den å fungere for alle og vil bare være synlig for deg';
  }

  @override
  String get manageApp => 'Administrer app';

  @override
  String deleteItemTitle(String item) {
    return 'Slett $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Slette $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item slettes. Dette kan ikke angres.';
  }

  @override
  String get revokeKeyQuestion => 'Tilbakekall nøkkel?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Alt som bruker \"$keyName\", mister tilgang. Dette kan ikke angres.';
  }

  @override
  String get createNewKey => 'Opprett ny nøkkel';

  @override
  String get keyNameHint => 'f.eks. Claude Desktop';

  @override
  String get pleaseEnterAName => 'Vennligst skriv inn et navn.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Kunne ikke opprette nøkkel: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Kunne ikke opprette nøkkel. Vennligst prøv igjen.';

  @override
  String get keyCreated => 'Nøkkel opprettet';

  @override
  String get keyCreatedMessage =>
      'Din nye nøkkel er opprettet. Vennligst kopier den nå. Du vil ikke kunne se den igjen.';

  @override
  String get keyWord => 'Nøkkel';

  @override
  String get externalAppAccess => 'Ekstern app-tilgang';

  @override
  String get externalAppAccessDescription =>
      'Følgende installerte apper har eksterne integrasjoner og kan få tilgang til dataene dine, som samtaler og minner.';

  @override
  String get noExternalAppsHaveAccess => 'Ingen eksterne apper har tilgang til dataene dine.';

  @override
  String get maximumSecurityE2ee => 'Maksimal sikkerhet (E2EE)';

  @override
  String get importantTradeoffs => 'Viktige avveininger:';

  @override
  String get e2eeTradeoff1 => '• Noen funksjoner som eksterne app-integrasjoner kan være deaktivert.';

  @override
  String get e2eeTradeoff2 => '• Hvis du mister passordet ditt, kan dataene dine ikke gjenopprettes.';

  @override
  String get featureComingSoon => 'Denne funksjonen kommer snart!';

  @override
  String get migrationInProgressMessage => 'Migrering pågår. Du kan ikke endre beskyttelsesnivået før det er fullført.';

  @override
  String get migrationFailed => 'Migrering mislyktes';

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
  String get endToEndEncryption => 'Ende-til-ende-kryptering';

  @override
  String get dataAlwaysEncrypted => 'Uavhengig av nivå er dataene dine alltid kryptert i hvile og under overføring.';

  @override
  String get readOnlyScope => 'Kun lesing';

  @override
  String get fullAccessScope => 'Full tilgang';

  @override
  String get readScope => 'Les';

  @override
  String get writeScope => 'Skriv';

  @override
  String get apiKeyCreated => 'API-nøkkel opprettet!';

  @override
  String get saveKeyWarning => 'Lagre denne nøkkelen nå! Du vil ikke kunne se den igjen.';

  @override
  String get yourApiKey => 'DIN API-NØKKEL';

  @override
  String get tapToCopy => 'Trykk for å kopiere';

  @override
  String get copyKey => 'Kopier nøkkel';

  @override
  String get createApiKey => 'Opprett API-nøkkel';

  @override
  String get accessDataProgrammatically => 'Få tilgang til dataene dine programmatisk';

  @override
  String get keyNameLabel => 'NØKKELNAVN';

  @override
  String get keyNamePlaceholder => 'f.eks., Min app-integrasjon';

  @override
  String get permissionsLabel => 'TILLATELSER';

  @override
  String get permissionsInfoNote => 'R = Les, W = Skriv. Standard kun lesing hvis ingenting er valgt.';

  @override
  String get developerApi => 'Utvikler-API';

  @override
  String get createAKeyToGetStarted => 'Opprett en nøkkel for å komme i gang';

  @override
  String errorWithMessage(String error) {
    return 'Feil: $error';
  }

  @override
  String get omiTraining => 'Omi Trening';

  @override
  String get trainingDataProgram => 'Treningsdataprogram';

  @override
  String get getOmiUnlimitedFree => 'Få Omi Pro gratis ved å bidra med dataene dine til å trene AI-modeller.';

  @override
  String get trainingDataBullets =>
      '• Dataene dine hjelper med å forbedre AI-modeller\n• Bare ikke-sensitive data deles';

  @override
  String get learnMoreAtOmiTraining => 'Lær mer på omi.me/training';

  @override
  String get agreeToContributeData => 'Jeg forstår og godtar å bidra med mine data for AI-trening';

  @override
  String get submitRequest => 'Send forespørsel';

  @override
  String get thankYouRequestUnderReview =>
      'Takk! Forespørselen din er under vurdering. Vi varsler deg når den er godkjent.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Abonnementet ditt forblir aktivt til $date. Etter det mister du tilgang til de ubegrensede funksjonene.';
  }

  @override
  String get confirmCancellation => 'Bekreft kansellering';

  @override
  String get keepMyPlan => 'Behold mitt abonnement';

  @override
  String get subscriptionSetToCancel => 'Abonnementet ditt er satt til å bli kansellert ved slutten av perioden.';

  @override
  String get switchedToOnDevice => 'Byttet til transkribering på enheten';

  @override
  String get couldNotSwitchToFreePlan => 'Kunne ikke bytte til gratis abonnement. Prøv igjen.';

  @override
  String get couldNotLoadPlans => 'Kunne ikke laste tilgjengelige abonnementer. Prøv igjen.';

  @override
  String get selectedPlanNotAvailable => 'Valgt abonnement er ikke tilgjengelig. Prøv igjen.';

  @override
  String get upgradeToAnnualPlan => 'Oppgrader til årlig abonnement';

  @override
  String get importantBillingInfo => 'Viktig faktureringsinformasjon:';

  @override
  String get monthlyPlanContinues =>
      'Ditt nåværende månedlige abonnement fortsetter til slutten av faktureringsperioden';

  @override
  String get paymentMethodCharged =>
      'Din eksisterende betalingsmetode vil automatisk bli belastet når ditt månedlige abonnement avsluttes';

  @override
  String get annualSubscriptionStarts => 'Ditt 12-måneders årlige abonnement starter automatisk etter belastningen';

  @override
  String get thirteenMonthsCoverage => 'Du får totalt 13 måneders dekning (nåværende måned + 12 måneder årlig)';

  @override
  String get confirmUpgrade => 'Bekreft oppgradering';

  @override
  String get confirmPlanChange => 'Bekreft planendring';

  @override
  String get confirmAndProceed => 'Bekreft og fortsett';

  @override
  String get upgradeScheduled => 'Oppgradering planlagt';

  @override
  String get changePlan => 'Endre abonnement';

  @override
  String get upgradeAlreadyScheduled => 'Oppgraderingen din til årsabonnementet er allerede planlagt';

  @override
  String get youAreOnUnlimitedPlan => 'Du er på det ubegrensede abonnementet.';

  @override
  String planEndedOn(String date) {
    return 'Abonnementet ditt ble avsluttet $date.\nAbonner på nytt nå - du blir belastet umiddelbart for en ny faktureringsperiode.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return '$plan-abonnementet ditt avsluttes $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Abonner på nytt nå for å beholde fordelene - ingen belastning til $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Abonnementet ditt er satt til å bli kansellert $date.\nAbonner på nytt nå for å beholde fordelene - ingen belastning til $date.';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'Ditt årlige abonnement starter automatisk når ditt månedlige abonnement avsluttes.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return '$plan-abonnementet ditt fornyes $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Abonnementet ditt fornyes $date.';
  }

  @override
  String get unlimitedConversations => 'Ubegrensede samtaler';

  @override
  String get askOmiAnything => 'Spør Omi om hva som helst om livet ditt';

  @override
  String get unlockOmiInfiniteMemory => 'Ubegrensede minner';

  @override
  String get youreOnAnnualPlan => 'Du er på årsabonnementet';

  @override
  String get alreadyBestValuePlan => 'Du har allerede det beste verdi-abonnementet. Ingen endringer nødvendig.';

  @override
  String get unableToLoadPlans => 'Kunne ikke laste planer';

  @override
  String get checkConnectionTryAgain => 'Sjekk tilkoblingen og prøv igjen.';

  @override
  String get useFreePlan => 'Bruk gratis abonnement';

  @override
  String get continueText => 'Fortsett';

  @override
  String get checkoutExistingSubscription =>
      'Du har allerede et abonnement. Administrer det nåværende abonnementet i stedet for å starte et nytt.';

  @override
  String get resubscribeFirstToChangePlans => 'Abonner på nytt først for å bytte abonnement.';

  @override
  String get resubscribe => 'Abonner på nytt';

  @override
  String get couldNotOpenPaymentSettings => 'Kunne ikke åpne betalingsinnstillinger. Prøv igjen.';

  @override
  String get managePaymentMethod => 'Administrer betalingsmetode';

  @override
  String get cancelSubscription => 'Avbryt abonnement';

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
  String get privacyInformation => 'Personverninformasjon';

  @override
  String get yourPrivacyMattersToUs => 'Ditt personvern er viktig for oss';

  @override
  String get whatWeTrack => 'Hva vi sporer';

  @override
  String get anonymityAndPrivacy => 'Anonymitet og personvern';

  @override
  String get optInAndOptOutOptions => 'Samtykke- og avmeldingsalternativer';

  @override
  String get ourCommitment => 'Vår forpliktelse';

  @override
  String get password => 'Passord';

  @override
  String get saveCredentials => 'Lagre påloggingsinformasjon';

  @override
  String get clearCredentials => 'Fjern påloggingsinformasjon';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Sammendrag generert for $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Kunne ikke generere sammendrag. Sørg for at du har samtaler for den dagen.';

  @override
  String get summaryNotFound => 'Sammendrag ikke funnet';

  @override
  String get yourDaysJourney => 'Dagens reise';

  @override
  String get highlights => 'Høydepunkter';

  @override
  String get unresolvedQuestions => 'Ubesvarte spørsmål';

  @override
  String get decisions => 'Beslutninger';

  @override
  String get learnings => 'Lærdommer';

  @override
  String get autoDeletesAfterThreeDays => 'Slettes automatisk etter 3 dager.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Kunnskapsgraf slettet';

  @override
  String get exportStartedMayTakeFewSeconds => 'Eksport startet. Dette kan ta noen sekunder…';

  @override
  String get configureDailySummaryDigest => 'Konfigurer din daglige oppgaveoversikt';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Tilgang til $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'utløst av $triggerType';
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
  String get noSpecificDataAccessConfigured => 'Ingen spesifikk datatilgang konfigurert.';

  @override
  String get minutes => 'minutter';

  @override
  String get omiHas => 'Omi har:';

  @override
  String get premiumMinutesUsed => 'Premium minutter brukt.';

  @override
  String get setupOnDevice => 'Sett opp on-device';

  @override
  String get forUnlimitedFreeTranscription => 'for ubegrenset gratis transkripsjon.';

  @override
  String premiumMinsLeft(int count) {
    return '$count premium minutter igjen.';
  }

  @override
  String get alwaysAvailable => 'alltid tilgjengelig.';

  @override
  String get importHistory => 'Importhistorikk';

  @override
  String get noImportsYet => 'Ingen importer ennå';

  @override
  String get selectZipFileToImport => 'Velg .zip-filen å importere!';

  @override
  String get otherDevicesComingSoon => 'Andre enheter kommer snart';

  @override
  String get deleteAllLimitlessConversations => 'Slett alle Limitless-samtaler?';

  @override
  String get deleteAllLimitlessWarning => 'Alle samtaler importert fra Limitless slettes. Dette kan ikke angres.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Slettet $count Limitless-samtaler';
  }

  @override
  String get failedToDeleteConversations => 'Kunne ikke slette samtaler';

  @override
  String get deleteImportedData => 'Slett importerte data';

  @override
  String get statusPending => 'Venter';

  @override
  String get statusProcessing => 'Behandler';

  @override
  String get statusCompleted => 'Fullført';

  @override
  String get statusFailed => 'Mislyktes';

  @override
  String nConversations(int count) {
    return '$count samtaler';
  }

  @override
  String get pleaseEnterName => 'Vennligst skriv inn et navn';

  @override
  String get nameMustBeBetweenCharacters => 'Navnet må være mellom 2 og 40 tegn';

  @override
  String get deleteSampleQuestion => 'Slett prøve?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Stemmeprøven til $name fjernes. Dette kan ikke angres.';
  }

  @override
  String get confirmDeletion => 'Bekreft sletting';

  @override
  String deletePersonConfirmation(String name) {
    return 'Dette fjerner stemmeprøvene til $name og kan ikke angres. Replikkene i tidligere samtaler blir til navnløse talere.';
  }

  @override
  String get howItWorksTitle => 'Hvordan fungerer det?';

  @override
  String get tapToDelete => 'Trykk for å slette';

  @override
  String get newTag => 'NY';

  @override
  String get needHelpChatWithUs => 'Trenger du hjelp? Chat med oss';

  @override
  String get localStorageEnabled => 'Lokal lagring aktivert';

  @override
  String get localStorageDisabled => 'Lokal lagring deaktivert';

  @override
  String failedToUpdateSettings(String error) {
    return 'Kunne ikke oppdatere innstillinger: $error';
  }

  @override
  String get privacyNotice => 'Personvernerklæring';

  @override
  String get recordingsMayCaptureOthers =>
      'Opptak kan fange opp andres stemmer. Sørg for at du har samtykke fra alle deltakere før du aktiverer.';

  @override
  String get enable => 'Aktiver';

  @override
  String get storeAudioOnPhone => 'Behold lyd på telefonen';

  @override
  String get on => 'På';

  @override
  String get storeAudioDescription =>
      'Nylige samtaler spilles av umiddelbart fra telefonen. Omi beholder opptak fra de siste 7 dagene, opptil 2 GB, og beholder alltid lyd som ikke er lastet opp ennå. Velg «Alltid» for å beholde alt.';

  @override
  String get cloudStorageEnabled => 'Skylagring aktivert';

  @override
  String get cloudStorageDisabled => 'Skylagring deaktivert';

  @override
  String get enableCloudStorage => 'Aktiver skylagring';

  @override
  String get storeAudioOnCloud => 'Lagre lyd i skyen';

  @override
  String get cloudStorageDialogMessage => 'Dine sanntidsopptak lagres i privat skylagring mens du snakker.';

  @override
  String get storeAudioCloudDescription =>
      'Laster opp opptakene dine mens du snakker, slik at du kan spille dem av senere.';

  @override
  String get downloadingFirmware => 'Laster ned fastvare';

  @override
  String get installingFirmware => 'Installerer fastvare';

  @override
  String get firmwareUpdateWarning => 'Ikke lukk appen eller slå av enheten. Dette kan ødelegge enheten din.';

  @override
  String get firmwareUpdated => 'Fastvare oppdatert';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Vennligst start $deviceName på nytt for å fullføre oppdateringen.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Enheten din er oppdatert';

  @override
  String get currentVersion => 'Gjeldende versjon';

  @override
  String get latestVersion => 'Nyeste versjon';

  @override
  String get whatsNew => 'Hva er nytt';

  @override
  String get installUpdate => 'Installer oppdatering';

  @override
  String get updateNow => 'Oppdater nå';

  @override
  String get updateGuide => 'Oppdateringsguide';

  @override
  String get checkingForUpdates => 'Ser etter oppdateringer';

  @override
  String get checkingFirmwareVersion => 'Kontrollerer fastvareversjon…';

  @override
  String get firmwareUpdate => 'Fastvareoppdatering';

  @override
  String get payments => 'Betalinger';

  @override
  String get connectPaymentMethodInfo =>
      'Koble til en betalingsmetode nedenfor for å begynne å motta utbetalinger for appene dine.';

  @override
  String get selectedPaymentMethod => 'Valgt betalingsmetode';

  @override
  String get availablePaymentMethods => 'Tilgjengelige betalingsmetoder';

  @override
  String get activeStatus => 'Aktiv';

  @override
  String get connectedStatus => 'Tilkoblet';

  @override
  String get notConnectedStatus => 'Ikke tilkoblet';

  @override
  String get setActive => 'Sett som aktiv';

  @override
  String get getPaidThroughStripe => 'Få betalt for appsalgene dine gjennom Stripe';

  @override
  String get monthlyPayouts => 'Månedlige utbetalinger';

  @override
  String get monthlyPayoutsDescription =>
      'Motta månedlige utbetalinger direkte til kontoen din når du når \$10 i inntekter';

  @override
  String get secureAndReliable => 'Sikkert og pålitelig';

  @override
  String get stripeSecureDescription => 'Stripe sikrer trygge og rettidige overføringer av appinntektene dine';

  @override
  String get selectYourCountry => 'Velg ditt land';

  @override
  String get countrySelectionPermanent => 'Landsvalget ditt er permanent og kan ikke endres senere.';

  @override
  String get byClickingConnectNow => 'Ved å klikke på \"Koble til nå\" godtar du';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe Connected Account-avtale';

  @override
  String get errorConnectingToStripe => 'Feil ved tilkobling til Stripe! Vennligst prøv igjen senere.';

  @override
  String get connectingYourStripeAccount => 'Kobler til Stripe-kontoen din';

  @override
  String get stripeOnboardingInstructions =>
      'Fullfør Stripe-onboardingprosessen i nettleseren din. Denne siden oppdateres automatisk når prosessen er fullført.';

  @override
  String get failedTryAgain => 'Mislyktes? Prøv igjen';

  @override
  String get illDoItLater => 'Jeg gjør det senere';

  @override
  String get successfullyConnected => 'Vellykket tilkoblet!';

  @override
  String get stripeReadyForPayments =>
      'Stripe-kontoen din er nå klar til å motta betalinger. Du kan begynne å tjene på appsalgene dine med en gang.';

  @override
  String get updateStripeDetails => 'Oppdater Stripe-detaljer';

  @override
  String get errorUpdatingStripeDetails => 'Feil ved oppdatering av Stripe-detaljer! Vennligst prøv igjen senere.';

  @override
  String get updatePayPal => 'Oppdater PayPal';

  @override
  String get setUpPayPal => 'Konfigurer PayPal';

  @override
  String get updatePayPalAccountDetails => 'Oppdater PayPal-kontoinformasjonen din';

  @override
  String get connectPayPalToReceivePayments =>
      'Koble til PayPal-kontoen din for å begynne å motta betalinger for appene dine';

  @override
  String get paypalEmail => 'PayPal e-post';

  @override
  String get paypalMeLink => 'PayPal.me-lenke';

  @override
  String get stripeRecommendation =>
      'Hvis Stripe er tilgjengelig i ditt land, anbefaler vi sterkt å bruke det for raskere og enklere utbetalinger.';

  @override
  String get updatePayPalDetails => 'Oppdater PayPal-detaljer';

  @override
  String get savePayPalDetails => 'Lagre PayPal-detaljer';

  @override
  String get pleaseEnterPayPalEmail => 'Vennligst skriv inn din PayPal e-post';

  @override
  String get pleaseEnterPayPalMeLink => 'Vennligst skriv inn din PayPal.me-lenke';

  @override
  String get doNotIncludeHttpInLink => 'Ikke inkluder http eller https eller www i lenken';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Vennligst skriv inn en gyldig PayPal.me-lenke';

  @override
  String get pleaseEnterValidEmail => 'Vennligst skriv inn en gyldig e-postadresse';

  @override
  String get syncingYourRecordings => 'Synkroniserer opptakene dine';

  @override
  String get syncYourRecordings => 'Synkroniser opptakene dine';

  @override
  String get syncNow => 'Synkroniser nå';

  @override
  String get error => 'Feil';

  @override
  String get speechSamples => 'Taleprøver';

  @override
  String additionalSampleIndex(String index) {
    return 'Ekstra prøve $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Varighet: $seconds sekunder';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Ekstra taleprøve fjernet';

  @override
  String get consentDataMessage =>
      'Ved å fortsette vil samtalene, opptakene og den personlige informasjonen din bli lagret sikkert på våre servere. Lydopptakene og transkripsjonene dine behandles av tredjeparts AI-tjenester (inkludert Deepgram for transkripsjon og OpenAI for analyse) for å gi deg AI-drevne innsikter og aktivere alle appfunksjoner.';

  @override
  String get tasksEmptyStateMessage => 'Start en samtale for å opprette en oppgave.';

  @override
  String get clearChatAction => 'Tøm chat';

  @override
  String get enableApps => 'Aktiver apper';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'vis mer ↓';

  @override
  String get showLess => 'vis mindre ↑';

  @override
  String get loadingYourRecording => 'Laster inn opptaket…';

  @override
  String get photoDiscardedMessage => 'Dette bildet ble forkastet da det ikke var betydningsfullt.';

  @override
  String get analyzing => 'Analyserer…';

  @override
  String get searchCountries => 'Søk etter land...';

  @override
  String get checkingAppleWatch => 'Sjekker Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Installer Omi på din\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'For å bruke Apple Watch med Omi, må du først installere Omi-appen på klokken din.';

  @override
  String get openOmiOnAppleWatch => 'Åpne Omi på din\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Omi-appen er installert på Apple Watch. Åpne den og trykk på Start for å begynne.';

  @override
  String get openWatchApp => 'Åpne Watch-appen';

  @override
  String get iveInstalledAndOpenedTheApp => 'Jeg har installert og åpnet appen';

  @override
  String get unableToOpenWatchApp =>
      'Åpne Watch-appen på iPhone-en. Finn Omi under Tilgjengelige apper, og trykk Installer.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch tilkoblet!';

  @override
  String get appleWatchNotReachable => 'Vi klarte ikke å koble til Apple Watch. Åpne Omi på klokken, og prøv igjen.';

  @override
  String errorCheckingConnection(String error) {
    return 'Feil ved kontroll av tilkobling: $error';
  }

  @override
  String get muted => 'Dempet';

  @override
  String get processNow => 'Behandle nå';

  @override
  String get finishedConversation => 'Samtale ferdig?';

  @override
  String get stopRecordingConfirmation => 'Stoppe opptaket og oppsummere samtalen nå?';

  @override
  String get conversationEndsManually => 'Samtalen avsluttes kun manuelt.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Samtalen oppsummeres etter $minutes minutt$suffix uten tale.';
  }

  @override
  String get dontAskAgain => 'Ikke spør igjen';

  @override
  String get waitingForTranscriptOrPhotos => 'Venter på transkripsjon eller bilder…';

  @override
  String get noSummaryYet => 'Ingen oppsummering ennå';

  @override
  String hints(String text) {
    return 'Hint: $text';
  }

  @override
  String get testConversationPrompt => 'Test en samtaleprompt';

  @override
  String get prompt => 'Ledetekst';

  @override
  String get result => 'Resultat:';

  @override
  String get compareTranscripts => 'Sammenlign transkripsjoner';

  @override
  String get notHelpful => 'Ikke nyttig';

  @override
  String get exportTasksWithOneTap => 'Eksporter oppgaver med ett trykk!';

  @override
  String get inProgress => 'Pågår';

  @override
  String get photos => 'Bilder';

  @override
  String get rawData => 'Rådata';

  @override
  String get content => 'Innhold';

  @override
  String get noSummary => 'Ingen oppsummering';

  @override
  String get updateOmiFirmware => 'Oppdater omi-fastvare';

  @override
  String get anErrorOccurredTryAgain => 'Det oppstod en feil. Vennligst prøv igjen.';

  @override
  String get welcomeBackSimple => 'Velkommen tilbake';

  @override
  String get addVocabularyDescription => 'Legg til ord som Omi skal gjenkjenne under transkripsjon.';

  @override
  String get enterWordsCommaSeparated => 'Skriv inn ord (kommaseparert)';

  @override
  String get whenToReceiveDailySummary => 'Når du vil motta din daglige oppsummering';

  @override
  String get checkingNextSevenDays => 'Sjekker de neste 7 dagene';

  @override
  String failedToDeleteError(String error) {
    return 'Kunne ikke slette: $error';
  }

  @override
  String get developerApiKeys => 'Utvikler-API-nøkler';

  @override
  String get noApiKeysCreateOne => 'Ingen API-nøkler. Opprett en for å komme i gang.';

  @override
  String get commandRequired => '⌘ påkrevd';

  @override
  String get spaceKey => 'Mellomrom';

  @override
  String loadMoreRemaining(String count) {
    return 'Last mer ($count gjenstår)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Topp $percentile% bruker';
  }

  @override
  String get wrappedMinutes => 'minutter';

  @override
  String get wrappedConversations => 'samtaler';

  @override
  String get wrappedDaysActive => 'aktive dager';

  @override
  String get wrappedYouTalkedAbout => 'Du snakket om';

  @override
  String get wrappedActionItems => 'Oppgaver';

  @override
  String get wrappedTasksCreated => 'oppgaver opprettet';

  @override
  String get wrappedCompleted => 'fullført';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% fullføringsrate';
  }

  @override
  String get wrappedYourTopDays => 'Dine beste dager';

  @override
  String get wrappedBestMoments => 'Beste øyeblikk';

  @override
  String get wrappedMyBuddies => 'Mine venner';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Kunne ikke slutte å snakke om';

  @override
  String get wrappedShow => 'SERIE';

  @override
  String get wrappedMovie => 'FILM';

  @override
  String get wrappedBook => 'BOK';

  @override
  String get wrappedCelebrity => 'KJENDIS';

  @override
  String get wrappedFood => 'MAT';

  @override
  String get wrappedMovieRecs => 'Filmanbefalinger til venner';

  @override
  String get wrappedBiggest => 'Største';

  @override
  String get wrappedStruggle => 'Utfordring';

  @override
  String get wrappedButYouPushedThrough => 'Men du klarte det 💪';

  @override
  String get wrappedWin => 'Seier';

  @override
  String get wrappedYouDidIt => 'Du klarte det! 🎉';

  @override
  String get wrappedTopPhrases => 'Topp 5 setninger';

  @override
  String get wrappedMins => 'min';

  @override
  String get wrappedConvos => 'samtaler';

  @override
  String get wrappedDays => 'dager';

  @override
  String get wrappedMyBuddiesLabel => 'MINE VENNER';

  @override
  String get wrappedObsessionsLabel => 'BESETTELSER';

  @override
  String get wrappedStruggleLabel => 'UTFORDRING';

  @override
  String get wrappedWinLabel => 'SEIER';

  @override
  String get wrappedTopPhrasesLabel => 'TOPP SETNINGER';

  @override
  String get wrappedLetsHitRewind => 'La oss spole tilbake';

  @override
  String get wrappedGenerateMyWrapped => 'Generer min Wrapped';

  @override
  String get wrappedProcessingDefault => 'Behandler…';

  @override
  String get wrappedCreatingYourStory => 'Lager din\n2025-historie…';

  @override
  String get wrappedSomethingWentWrong => 'Noe gikk\ngalt';

  @override
  String get wrappedAnErrorOccurred => 'En feil oppstod';

  @override
  String get wrappedTryAgain => 'Prøv igjen';

  @override
  String get wrappedNoDataAvailable => 'Ingen data tilgjengelig';

  @override
  String get wrappedOmiLifeRecap => 'Omi livsoppsummering';

  @override
  String get wrappedSwipeUpToBegin => 'Sveip opp for å begynne';

  @override
  String get wrappedShareText => 'Min 2025, husket av Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Deling mislyktes. Vennligst prøv igjen.';

  @override
  String get wrappedFailedToStartGeneration => 'Kunne ikke starte generering. Vennligst prøv igjen.';

  @override
  String get wrappedStarting => 'Starter…';

  @override
  String get wrappedShare => 'Del';

  @override
  String get wrappedShareYourWrapped => 'Del din Wrapped';

  @override
  String get wrappedMy2025 => 'Min 2025';

  @override
  String get wrappedRememberedByOmi => 'husket av Omi';

  @override
  String get wrappedMostFunDay => 'Morsomst';

  @override
  String get wrappedMostProductiveDay => 'Mest produktiv';

  @override
  String get wrappedMostIntenseDay => 'Mest intens';

  @override
  String get wrappedFunniestMoment => 'Morsomst';

  @override
  String get wrappedMostCringeMoment => 'Mest pinlig';

  @override
  String get wrappedMinutesLabel => 'minutter';

  @override
  String get wrappedConversationsLabel => 'samtaler';

  @override
  String get wrappedDaysActiveLabel => 'aktive dager';

  @override
  String get wrappedTasksGenerated => 'oppgaver generert';

  @override
  String get wrappedTasksCompleted => 'oppgaver fullført';

  @override
  String get wrappedTopFivePhrases => 'Topp 5 fraser';

  @override
  String get wrappedAGreatDay => 'En flott dag';

  @override
  String get wrappedGettingItDone => 'Få det gjort';

  @override
  String get wrappedAChallenge => 'En utfordring';

  @override
  String get wrappedAHilariousMoment => 'Et morsomt øyeblikk';

  @override
  String get wrappedThatAwkwardMoment => 'Det pinlige øyeblikket';

  @override
  String get wrappedYouHadFunnyMoments => 'Du hadde morsomme øyeblikk i år!';

  @override
  String get wrappedWeveAllBeenThere => 'Vi har alle vært der!';

  @override
  String get wrappedFriend => 'Venn';

  @override
  String get wrappedYourBuddy => 'Din kompis!';

  @override
  String get wrappedNotMentioned => 'Ikke nevnt';

  @override
  String get wrappedTheHardPart => 'Den vanskelige delen';

  @override
  String get wrappedPersonalGrowth => 'Personlig vekst';

  @override
  String get wrappedFunDay => 'Morsom';

  @override
  String get wrappedProductiveDay => 'Produktiv';

  @override
  String get wrappedIntenseDay => 'Intens';

  @override
  String get wrappedFunnyMomentTitle => 'Morsomt øyeblikk';

  @override
  String get wrappedCringeMomentTitle => 'Pinlig øyeblikk';

  @override
  String get wrappedYouTalkedAboutBadge => 'Du snakket om';

  @override
  String get wrappedCompletedLabel => 'Fullført';

  @override
  String get wrappedMyBuddiesCard => 'Mine venner';

  @override
  String get wrappedBuddiesLabel => 'VENNER';

  @override
  String get wrappedObsessionsLabelUpper => 'LIDENSKAPER';

  @override
  String get wrappedStruggleLabelUpper => 'KAMP';

  @override
  String get wrappedWinLabelUpper => 'SEIER';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOPP FRASER';

  @override
  String get wrappedYourHeader => 'Dine';

  @override
  String get wrappedTopDaysHeader => 'Beste dager';

  @override
  String get wrappedYourTopDaysBadge => 'Dine beste dager';

  @override
  String get wrappedBestHeader => 'Beste';

  @override
  String get wrappedMomentsHeader => 'Øyeblikk';

  @override
  String get wrappedBestMomentsBadge => 'Beste øyeblikk';

  @override
  String get wrappedBiggestHeader => 'Største';

  @override
  String get wrappedStruggleHeader => 'Kamp';

  @override
  String get wrappedWinHeader => 'Seier';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Men du klarte det 💪';

  @override
  String get wrappedYouDidItEmoji => 'Du klarte det! 🎉';

  @override
  String get wrappedHours => 'timer';

  @override
  String get wrappedActions => 'handlinger';

  @override
  String get multipleSpeakersDetected => 'Flere talere oppdaget';

  @override
  String get multipleSpeakersDescription =>
      'Det ser ut som det er flere talere i opptaket. Sørg for at du er på et stille sted og prøv igjen.';

  @override
  String get invalidRecordingDetected => 'Ugyldig opptak oppdaget';

  @override
  String get notEnoughSpeechDescription => 'Det ble ikke oppdaget nok tale. Vennligst snakk mer og prøv igjen.';

  @override
  String get speechDurationDescription => 'Sørg for at du snakker minst 5 sekunder og ikke mer enn 90.';

  @override
  String get connectionLostDescription => 'Tilkoblingen ble avbrutt. Sjekk internettforbindelsen din og prøv igjen.';

  @override
  String get howToTakeGoodSample => 'Hvordan ta et godt eksempel?';

  @override
  String get goodSampleInstructions =>
      '1. Sørg for at du er på et stille sted.\n2. Snakk tydelig og naturlig.\n3. Sørg for at enheten din er i sin naturlige posisjon på halsen.\n\nNår den er opprettet, kan du alltid forbedre den eller gjøre det på nytt.';

  @override
  String get noDeviceConnectedUseMic => 'Ingen enhet tilkoblet. Telefonmikrofonen vil bli brukt.';

  @override
  String get doItAgain => 'Gjør det igjen';

  @override
  String get listenToSpeechProfile => 'Lytt til stemmeprofilen min ➡️';

  @override
  String get recognizingOthers => 'Gjenkjenner andre 👀';

  @override
  String get keepGoingGreat => 'Fortsett, du gjør det flott';

  @override
  String get somethingWentWrongTryAgain => 'Noe gikk galt! Vennligst prøv igjen senere.';

  @override
  String get uploadingVoiceProfile => 'Laster opp stemmeprofilen din….';

  @override
  String get memorizingYourVoice => 'Husker stemmen din…';

  @override
  String get personalizingExperience => 'Tilpasser opplevelsen din…';

  @override
  String get keepSpeakingUntil100 => 'Fortsett å snakke til du når 100%.';

  @override
  String get greatJobAlmostThere => 'Flott jobbet, du er nesten der';

  @override
  String get soCloseJustLittleMore => 'Så nærme, bare litt til';

  @override
  String get notificationFrequency => 'Varslingsfrekvens';

  @override
  String get controlNotificationFrequency => 'Kontroller hvor ofte Omi sender deg proaktive varsler.';

  @override
  String get yourScore => 'Din poengsum';

  @override
  String get dailyScoreBreakdown => 'Daglig poengsum oversikt';

  @override
  String get todaysScore => 'Dagens poengsum';

  @override
  String get tasksCompleted => 'Oppgaver fullført';

  @override
  String get completionRate => 'Fullføringsgrad';

  @override
  String get howItWorks => 'Slik fungerer det';

  @override
  String get dailyScoreExplanation =>
      'Din daglige poengsum er basert på oppgavefullføring. Fullfør oppgavene dine for å forbedre poengsummen!';

  @override
  String get notificationFrequencyDescription =>
      'Kontroller hvor ofte Omi sender deg proaktive varsler og påminnelser.';

  @override
  String get sliderOff => 'Av';

  @override
  String get sliderMax => 'Maks.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Sammendrag generert for $date';
  }

  @override
  String get failedToGenerateSummary => 'Kunne ikke generere sammendrag. Sørg for at du har samtaler for den dagen.';

  @override
  String get recap => 'Oppsummering';

  @override
  String deleteQuoted(String name) {
    return 'Slett \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Flytt $count samtaler til:';
  }

  @override
  String get noFolder => 'Ingen mappe';

  @override
  String get removeFromAllFolders => 'Fjern fra alle mapper';

  @override
  String get searchAppsPlaceholder => 'Søk i 1500+ apper';

  @override
  String get filters => 'Filtre';

  @override
  String get frequencyOff => 'Av';

  @override
  String get frequencyMinimal => 'Minimal';

  @override
  String get frequencyLow => 'Lav';

  @override
  String get frequencyBalanced => 'Balansert';

  @override
  String get frequencyHigh => 'Høy';

  @override
  String get frequencyMaximum => 'Maksimal';

  @override
  String get frequencyDescOff => 'Ingen proaktive varsler';

  @override
  String get frequencyDescMinimal => 'Bare hasteting, omtrent 1–3 per dag';

  @override
  String get frequencyDescLow => 'Bare viktige ting, omtrent 3–5 per dag';

  @override
  String get frequencyDescBalanced => 'Nyttige forslag, omtrent 5–8 per dag';

  @override
  String get frequencyDescHigh => 'Flere forslag, omtrent 6–9 per dag';

  @override
  String get frequencyDescMaximum => 'Alle nyttige sammenhenger, opptil 9 per dag';

  @override
  String get clearChatQuestion => 'Tøm chat?';

  @override
  String get syncingMessages => 'Synkroniserer meldinger med serveren…';

  @override
  String get chatAppsTitle => 'Chat-apper';

  @override
  String get selectApp => 'Velg app';

  @override
  String get noChatAppsEnabled => 'Ingen chat-apper aktivert.\nTrykk på \"Aktiver apper\" for å legge til.';

  @override
  String get disable => 'Deaktiver';

  @override
  String get photoLibrary => 'Bildebibliotek';

  @override
  String get chooseFile => 'Velg fil';

  @override
  String get connectAiAssistantsToYourData => 'Koble AI-assistenter til dataene dine';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Følg med på dine personlige mål på hjemmesiden';

  @override
  String get deleteRecording => 'Slett opptak';

  @override
  String get thisCannotBeUndone => 'Dette kan ikke angres.';

  @override
  String get sdCard => 'SD Card';

  @override
  String get fromSd => 'Fra SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Synkroniserer';

  @override
  String get failedStatus => 'Mislyktes';

  @override
  String etaLabel(String time) {
    return 'ETA: $time';
  }

  @override
  String get phone => 'Telefon';

  @override
  String get cancelSync => 'Avbryt synkronisering';

  @override
  String get cancelSyncMessage => 'Data som allerede er lastet ned vil bli lagret. Du kan fortsette senere.';

  @override
  String get syncCancelled => 'Synkronisering avbrutt';

  @override
  String get deleteProcessedFiles => 'Slett behandlede filer';

  @override
  String get processedFilesDeleted => 'Behandlede filer slettet';

  @override
  String get deviceNotResponding => 'Enheten svarte ikke. Prøv igjen.';

  @override
  String get sdCardProcessing => 'SD Card Processing';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Behandler $count opptak. Filer vil bli fjernet fra SD-kortet etterpå.';
  }

  @override
  String get process => 'Behandle';

  @override
  String get processingFailed => 'Behandling mislyktes';

  @override
  String get downloadingFromSdCard => 'Laster ned fra SD-kort';

  @override
  String conversationsCreated(int count) {
    return '$count samtaler opprettet';
  }

  @override
  String get internetRequired => 'Internet required';

  @override
  String get processAudio => 'Behandle lyd';

  @override
  String get start => 'Start';

  @override
  String get noRecordings => 'Ingen opptak';

  @override
  String get audioFromOmiWillAppearHere => 'Lyd fra Omi-enheten din vil vises her';

  @override
  String get deleteProcessed => 'Slett behandlet';

  @override
  String get tryDifferentFilter => 'Prøv et annet filter';

  @override
  String get recordings => 'Opptak';

  @override
  String get enableRemindersAccess => 'Aktiver tilgang til Påminnelser i Innstillinger for å bruke Apple Påminnelser';

  @override
  String todayAtTime(String time) {
    return 'I dag kl. $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'I går kl. $time';
  }

  @override
  String get lessThanAMinute => 'Mindre enn ett minutt';

  @override
  String estimatedMinutes(int count) {
    return '~$count minutt(er)';
  }

  @override
  String estimatedHours(int count) {
    return '~$count time(r)';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Estimert: $time gjenstår';
  }

  @override
  String get summarizingConversation => 'Oppsummerer samtale…\nDette kan ta noen sekunder';

  @override
  String get resummarizingConversation => 'Oppsummerer samtale på nytt…\nDette kan ta noen sekunder';

  @override
  String get nothingInterestingRetry => 'Fant ingenting interessant,\nvil du prøve igjen?';

  @override
  String get noSummaryForConversation => 'Ingen oppsummering tilgjengelig\nfor denne samtalen.';

  @override
  String get unknownLocation => 'Ukjent plassering';

  @override
  String get couldNotLoadMap => 'Kunne ikke laste kart';

  @override
  String get triggerConversationIntegration => 'Utløs samtale opprettet-integrasjon';

  @override
  String get webhookUrlNotSet => 'Webhook URL ikke satt';

  @override
  String get setWebhookUrlInSettings =>
      'Vennligst angi webhook URL i utviklerinnstillinger for å bruke denne funksjonen.';

  @override
  String get sendWebUrl => 'Send web-URL';

  @override
  String get sendTranscript => 'Send transkripsjon';

  @override
  String get sendSummary => 'Send oppsummering';

  @override
  String get debugModeDetected => 'Feilsøkingsmodus oppdaget';

  @override
  String get performanceReduced => 'Ytelsen kan være redusert';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Lukkes automatisk om $seconds sekunder';
  }

  @override
  String get modelRequired => 'Modell kreves';

  @override
  String get downloadWhisperModel => 'Last ned en whisper-modell for å bruke transkribering på enheten';

  @override
  String get deviceNotCompatible => 'Enheten din er ikke kompatibel med transkribering på enheten';

  @override
  String get deviceRequirements => 'Enheten din oppfyller ikke kravene for transkribering på enheten.';

  @override
  String get willLikelyCrash => 'Å aktivere dette vil sannsynligvis føre til at appen krasjer eller fryser.';

  @override
  String get transcriptionSlowerLessAccurate => 'Transkribering vil være betydelig tregere og mindre nøyaktig.';

  @override
  String get proceedAnyway => 'Fortsett likevel';

  @override
  String get olderDeviceDetected => 'Eldre enhet oppdaget';

  @override
  String get onDeviceSlower => 'Transkribering på enheten kan være tregere på denne enheten.';

  @override
  String get batteryUsageHigher => 'Batteriforbruk vil være høyere enn skytranskribering.';

  @override
  String get considerOmiCloud => 'Vurder å bruke Omi Cloud for bedre ytelse.';

  @override
  String get highResourceUsage => 'Høyt ressursforbruk';

  @override
  String get onDeviceIntensive => 'Transkribering på enheten er beregningsintensivt.';

  @override
  String get batteryDrainIncrease => 'Batteriforbruket vil øke betydelig.';

  @override
  String get deviceMayWarmUp => 'Enheten kan bli varm ved lengre bruk.';

  @override
  String get speedAccuracyLower => 'Hastighet og nøyaktighet kan være lavere enn Sky-modeller.';

  @override
  String get cloudProvider => 'Skyleverandør';

  @override
  String get viewUsage => 'Se forbruk';

  @override
  String get localProcessingInfo => 'Lyd behandles lokalt. Fungerer offline, mer privat, men bruker mer batteri.';

  @override
  String get model => 'Modell';

  @override
  String get performanceWarning => 'Ytelsesadvarsel';

  @override
  String get largeModelWarning =>
      'Denne modellen er stor og kan krasje appen eller kjøre veldig sakte på mobile enheter.\n\n\"small\" eller \"base\" anbefales.';

  @override
  String get usingNativeIosSpeech => 'Bruker innebygd iOS talegjenkjenning';

  @override
  String get noModelDownloadRequired => 'Enhetens innebygde talemotor vil bli brukt. Ingen modellnedlasting nødvendig.';

  @override
  String get modelReady => 'Modell klar';

  @override
  String get redownload => 'Last ned på nytt';

  @override
  String get doNotCloseApp => 'Vennligst ikke lukk appen.';

  @override
  String get downloading => 'Laster ned…';

  @override
  String get downloadModel => 'Last ned modell';

  @override
  String estimatedSize(String size) {
    return 'Estimert størrelse: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Tilgjengelig plass: $space';
  }

  @override
  String get notEnoughSpace => 'Advarsel: Ikke nok plass!';

  @override
  String get download => 'Last ned';

  @override
  String downloadError(String error) {
    return 'Nedlastingsfeil: $error';
  }

  @override
  String get cancelled => 'Avbrutt';

  @override
  String get deviceNotCompatibleTitle => 'Enhet ikke kompatibel';

  @override
  String get deviceNotMeetRequirements => 'Enheten din oppfyller ikke kravene for transkribering på enheten.';

  @override
  String get transcriptionSlowerOnDevice => 'Transkribering på enheten kan være tregere på denne enheten.';

  @override
  String get computationallyIntensive => 'Transkribering på enheten er beregningsintensiv.';

  @override
  String get batteryDrainSignificantly => 'Batteritømming vil øke betydelig.';

  @override
  String get audioProcessedLocally => 'Lyd behandles lokalt. Fungerer offline, mer privat, men bruker mer batteri.';

  @override
  String get languageLabel => 'Språk';

  @override
  String get modelLabel => 'Modell';

  @override
  String get modelTooLargeWarning =>
      'Denne modellen er stor og kan føre til at appen krasjer eller kjører veldig sakte på mobile enheter.\n\nsmall eller base anbefales.';

  @override
  String get nativeEngineNoDownload => 'Enhetens innebygde talemotor vil bli brukt. Ingen modellnedlasting nødvendig.';

  @override
  String modelReadyWithName(String model) {
    return 'Modell klar ($model)';
  }

  @override
  String get reDownload => 'Last ned på nytt';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Laster ned $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Forbereder $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Nedlastingsfeil: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Estimert størrelse: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Tilgjengelig plass: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Omis direktetranskripsjon er laget for samtaler i sanntid og viser hvem som sa hva.';

  @override
  String get reset => 'Tilbakestill';

  @override
  String get useTemplateFrom => 'Bruk mal fra';

  @override
  String get selectProviderTemplate => 'Velg en leverandørmal…';

  @override
  String get quicklyPopulateResponse => 'Fyll raskt ut med kjent leverandørens svarformat';

  @override
  String get quicklyPopulateRequest => 'Fyll raskt ut med kjent leverandørens forespørselsformat';

  @override
  String get invalidJsonError => 'Ugyldig JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Last ned modell ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Modell: $model';
  }

  @override
  String get device => 'Enhet';

  @override
  String get chatAssistantsTitle => 'Chat-assistenter';

  @override
  String get permissionReadConversations => 'Les samtaler';

  @override
  String get permissionReadMemories => 'Les minner';

  @override
  String get permissionReadTasks => 'Les oppgaver';

  @override
  String get permissionCreateConversations => 'Opprett samtaler';

  @override
  String get permissionCreateMemories => 'Opprett minner';

  @override
  String get permissionTypeAccess => 'Tilgang';

  @override
  String get permissionTypeCreate => 'Opprett';

  @override
  String get permissionTypeTrigger => 'Utløser';

  @override
  String get permissionDescReadConversations => 'Denne appen kan få tilgang til samtalene dine.';

  @override
  String get permissionDescReadMemories => 'Denne appen kan få tilgang til minnene dine.';

  @override
  String get permissionDescReadTasks => 'Denne appen kan få tilgang til oppgavene dine.';

  @override
  String get permissionDescCreateConversations => 'Denne appen kan opprette nye samtaler.';

  @override
  String get permissionDescCreateMemories => 'Denne appen kan opprette nye minner.';

  @override
  String get realtimeListening => 'Sanntidslytting';

  @override
  String get setupCompleted => 'Fullført';

  @override
  String get pleaseSelectRating => 'Vennligst velg en vurdering';

  @override
  String get writeReviewOptional => 'Skriv en anmeldelse (valgfritt)';

  @override
  String get setupQuestionsIntro => 'Help us improve Omi by answering a few questions.  🫶 💜';

  @override
  String get setupQuestionProfession => '1. Hva gjør du?';

  @override
  String get setupQuestionUsage => '2. Hvor planlegger du å bruke Omi?';

  @override
  String get setupQuestionAge => '3. Hva er aldersgruppen din?';

  @override
  String get setupAnswerAllQuestions => 'Du har ikke svart på alle spørsmålene ennå\\! 🥺';

  @override
  String get setupSkipHelp => 'Hopp over, jeg vil ikke hjelpe :C';

  @override
  String get professionEntrepreneur => 'Gründer';

  @override
  String get professionSoftwareEngineer => 'Programvareutvikler';

  @override
  String get professionProductManager => 'Product Manager';

  @override
  String get professionExecutive => 'Leder';

  @override
  String get professionSales => 'Salg';

  @override
  String get professionStudent => 'Student';

  @override
  String get usageAtWork => 'På jobb';

  @override
  String get usageIrlEvents => 'Fysiske arrangementer';

  @override
  String get usageOnline => 'Tilkoblet';

  @override
  String get usageSocialSettings => 'I sosiale sammenhenger';

  @override
  String get usageEverywhere => 'Overalt';

  @override
  String get customBackendUrlTitle => 'Egendefinert backend-URL';

  @override
  String get backendUrlLabel => 'Backend-URL';

  @override
  String get saveUrlButton => 'Lagre URL';

  @override
  String get enterBackendUrlError => 'Vennligst skriv inn backend-URL';

  @override
  String get urlMustEndWithSlashError => 'URL må ende med \"/\"';

  @override
  String get invalidUrlError => 'Vennligst skriv inn en gyldig URL';

  @override
  String get backendUrlSavedSuccess => 'Backend-URL lagret!';

  @override
  String get signInTitle => 'Logg inn';

  @override
  String get signInButton => 'Logg inn';

  @override
  String get enterEmailError => 'Vennligst skriv inn e-posten din';

  @override
  String get invalidEmailError => 'Vennligst skriv inn en gyldig e-post';

  @override
  String get enterPasswordError => 'Vennligst skriv inn passordet ditt';

  @override
  String get passwordMinLengthError => 'Passordet må være minst 8 tegn';

  @override
  String get signInSuccess => 'Innlogging vellykket!';

  @override
  String get alreadyHaveAccountLogin => 'Har du allerede en konto? Logg inn';

  @override
  String get emailLabel => 'E-post';

  @override
  String get passwordLabel => 'Passord';

  @override
  String get createAccountTitle => 'Opprett konto';

  @override
  String get nameLabel => 'Navn';

  @override
  String get repeatPasswordLabel => 'Gjenta passord';

  @override
  String get signUpButton => 'Registrer deg';

  @override
  String get enterNameError => 'Vennligst skriv inn navnet ditt';

  @override
  String get passwordsDoNotMatch => 'Passordene samsvarer ikke';

  @override
  String get signUpSuccess => 'Registrering vellykket!';

  @override
  String get loadingKnowledgeGraph => 'Laster kunnskapsgraf…';

  @override
  String get noKnowledgeGraphYet => 'Ingen kunnskapsgraf ennå';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Bygger kunnskapsgraf fra minner…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Kunnskapsgrafen din vil bli bygget automatisk når du oppretter nye minner.';

  @override
  String get buildGraphButton => 'Bygg graf';

  @override
  String get checkOutMyMemoryGraph => 'Se på minnegrafen min!';

  @override
  String get getButton => 'Hent';

  @override
  String openingApp(String appName) {
    return 'Åpner $appName…';
  }

  @override
  String get writeSomething => 'Skriv noe';

  @override
  String get submitReply => 'Send svar';

  @override
  String get editYourReply => 'Rediger svaret ditt';

  @override
  String get replyToReview => 'Svar på anmeldelse';

  @override
  String get rateAndReviewThisApp => 'Vurder og anmeld denne appen';

  @override
  String get noChangesInReview => 'Ingen endringer i anmeldelsen å oppdatere.';

  @override
  String get cantRateWithoutInternet => 'Kan ikke vurdere appen uten internettforbindelse.';

  @override
  String get appAnalytics => 'App-analyse';

  @override
  String get learnMoreLink => 'lær mer';

  @override
  String get moneyEarned => 'Penger tjent';

  @override
  String get writeYourReply => 'Skriv ditt svar…';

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
  String get noReviewsFound => 'Ingen anmeldelser funnet';

  @override
  String get editReply => 'Rediger svar';

  @override
  String get reply => 'Svar';

  @override
  String starFilterLabel(int count) {
    return '$count stjerne';
  }

  @override
  String get sharePublicLink => 'Del offentlig lenke';

  @override
  String get connectedKnowledgeData => 'Tilkoblet kunnskapsdata';

  @override
  String get enterName => 'Skriv inn navn';

  @override
  String get goal => 'MÅL';

  @override
  String get tapToTrackThisGoal => 'Trykk for å spore dette målet';

  @override
  String get tapToSetAGoal => 'Trykk for å sette et mål';

  @override
  String get processedConversations => 'Behandlede samtaler';

  @override
  String get updatedConversations => 'Oppdaterte samtaler';

  @override
  String get newConversations => 'Nye samtaler';

  @override
  String get summaryTemplate => 'Oppsummeringsmal';

  @override
  String get suggestedTemplates => 'Foreslåtte maler';

  @override
  String get otherTemplates => 'Andre maler';

  @override
  String get availableTemplates => 'Tilgjengelige maler';

  @override
  String get getCreative => 'Vær kreativ';

  @override
  String get defaultLabel => 'Standard';

  @override
  String get lastUsedLabel => 'Sist brukt';

  @override
  String get setDefaultApp => 'Angi standardapp';

  @override
  String setDefaultAppContent(String appName) {
    return 'Angi $appName som din standardapp for oppsummeringer?\n\nDenne appen vil automatisk bli brukt for alle fremtidige samtaleoppsummeringer.';
  }

  @override
  String get setDefaultButton => 'Angi standard';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName angitt som standardapp for oppsummeringer';
  }

  @override
  String get createCustomTemplate => 'Opprett egendefinert mal';

  @override
  String get allTemplates => 'Alle maler';

  @override
  String failedToInstallApp(String appName) {
    return 'Kunne ikke installere $appName. Prøv igjen.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Feil ved installasjon av $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Merk høyttaler $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'En person med dette navnet finnes allerede.';

  @override
  String get selectYouFromList => 'For å merke deg selv, vennligst velg \"Du\" fra listen.';

  @override
  String get enterPersonsName => 'Skriv inn personens navn';

  @override
  String get addPerson => 'Legg til person';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Merk andre segmenter fra denne høyttaleren ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Merk andre segmenter';

  @override
  String get managePeople => 'Administrer personer';

  @override
  String get shareViaSms => 'Del via SMS';

  @override
  String get selectContactsToShareSummary => 'Velg kontakter for å dele samtalesammendraget';

  @override
  String get searchContactsHint => 'Søk kontakter';

  @override
  String contactsSelectedCount(int count) {
    return '$count valgt';
  }

  @override
  String get clearAllSelection => 'Fjern alle';

  @override
  String get selectContactsToShare => 'Velg kontakter å dele med';

  @override
  String shareWithContactCount(int count) {
    return 'Del med $count kontakt';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Del med $count kontakter';
  }

  @override
  String get contactsPermissionRequired => 'Kontakttillatelse kreves';

  @override
  String get contactsPermissionRequiredForSms => 'Kontakttillatelse kreves for å dele via SMS';

  @override
  String get grantContactsPermissionForSms => 'Vennligst gi kontakttillatelse for å dele via SMS';

  @override
  String get noContactsWithPhoneNumbers => 'Ingen kontakter med telefonnumre funnet';

  @override
  String get noContactsMatchSearch => 'Ingen kontakter samsvarer med søket ditt';

  @override
  String get failedToLoadContacts => 'Kunne ikke laste inn kontakter';

  @override
  String get failedToPrepareConversationForSharing => 'Kunne ikke forberede samtalen for deling. Vennligst prøv igjen.';

  @override
  String get couldNotOpenSmsApp => 'Kunne ikke åpne SMS-appen. Vennligst prøv igjen.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Her er det vi nettopp diskuterte: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item kopiert til utklippstavlen';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Kobler til $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Koble til $deviceName';
  }

  @override
  String get recordingDetails => 'Opptaksdetaljer';

  @override
  String get storageLocationSdCard => 'SD-kort';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Telefon';

  @override
  String get storageLocationPhoneMemory => 'Telefon (Minne)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Lagret på $deviceName';
  }

  @override
  String get transferring => 'Overfører…';

  @override
  String get transferRequired => 'Overføring påkrevd';

  @override
  String get downloadingAudioFromSdCard => 'Laster ned lyd fra enhetens SD-kort';

  @override
  String get transferRequiredDescription =>
      'Dette opptaket er lagret på enhetens SD-kort. Overfør det til telefonen for å spille av eller dele.';

  @override
  String get cancelTransfer => 'Avbryt overføring';

  @override
  String get transferToPhone => 'Overfør til telefon';

  @override
  String get privateAndSecureOnDevice => 'Lagret på denne telefonen';

  @override
  String get recordingInfo => 'Opptaksinformasjon';

  @override
  String get transferInProgress => 'Overføring pågår…';

  @override
  String get shareRecording => 'Del opptak';

  @override
  String get deleteRecordingConfirmation => 'Dette kan ikke angres.';

  @override
  String get recordingIdLabel => 'Opptaks-ID';

  @override
  String get dateTimeLabel => 'Dato og tid';

  @override
  String get durationLabel => 'Varighet';

  @override
  String get audioFormatLabel => 'Lydformat';

  @override
  String get storageLocationLabel => 'Lagringsplassering';

  @override
  String get estimatedSizeLabel => 'Estimert størrelse';

  @override
  String get deviceModelLabel => 'Enhetsmodell';

  @override
  String get deviceIdLabel => 'Enhets-ID';

  @override
  String get statusLabel => 'Status';

  @override
  String get statusProcessed => 'Behandlet';

  @override
  String get statusUnprocessed => 'Ubehandlet';

  @override
  String get transferCompleteMessage => 'Overføring fullført! Du kan nå spille av dette opptaket.';

  @override
  String transferFailedMessage(String error) {
    return 'Overføring mislyktes: $error';
  }

  @override
  String get transferCancelled => 'Overføring avbrutt';

  @override
  String get bluetoothSyncEnabled => 'Bluetooth-synkronisering aktivert';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s via BLE';

  @override
  String get bluetoothMethodDescription =>
      'Bruker standard Bluetooth Low Energy-tilkobling. Langsommere, men påvirker ikke WiFi-tilkoblingen.';

  @override
  String get selected => 'Valgt';

  @override
  String get selectOption => 'Velg';

  @override
  String get lowBatteryAlertTitle => 'Advarsel om lavt batteri';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Batteriet ditt er på $level%. På tide å lade! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi er fulladet';

  @override
  String get batteryFullyChargedBody => 'Omi-enheten din er fulladet. Du kan koble den fra nå!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Omi-enheten din ble frakoblet';

  @override
  String get deviceDisconnectedNotificationBody => 'Koble til igjen for å fortsette å bruke Omi.';

  @override
  String get firmwareUpdateAvailable => 'Fastvareoppdatering tilgjengelig';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'En ny fastvareoppdatering ($version) er tilgjengelig for Omi-enheten din. Vil du oppdatere nå?';
  }

  @override
  String get later => 'Senere';

  @override
  String get appDeletedSuccessfully => 'Appen ble slettet';

  @override
  String get appDeleteFailed => 'Kunne ikke slette appen. Prøv igjen senere.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Appens synlighet ble endret. Det kan ta noen minutter før endringen vises.';

  @override
  String get errorActivatingAppIntegration =>
      'Feil ved aktivering av appen. Hvis dette er en integrasjonsapp, sørg for at oppsettet er fullført.';

  @override
  String get errorUpdatingAppStatus => 'Det oppstod en feil under oppdatering av app-statusen.';

  @override
  String get calculatingETA => 'Beregner…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Omtrent $minutes minutter gjenstår';
  }

  @override
  String get aboutAMinuteRemaining => 'Omtrent ett minutt gjenstår';

  @override
  String get almostDone => 'Nesten ferdig…';

  @override
  String get omiSays => 'Omi says';

  @override
  String get analyzingYourData => 'Analyserer dataene dine…';

  @override
  String migratingToProtection(String level) {
    return 'Migrerer til $level-beskyttelse…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Ingen data å migrere. Fullfører…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Migrating $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Alle objekter migrert. Fullfører…';

  @override
  String get migrationErrorOccurred => 'Det oppstod en feil under migreringen. Prøv igjen.';

  @override
  String get migrationComplete => 'Migrering fullført\\!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Dataene dine er nå beskyttet med de nye $level-innstillingene.';
  }

  @override
  String get chatsLowercase => 'samtaler';

  @override
  String get dataLowercase => 'data';

  @override
  String get fallNotificationTitle => 'Au';

  @override
  String get fallNotificationBody => 'Falt du?';

  @override
  String get importantConversationTitle => 'Viktig samtale';

  @override
  String get importantConversationBody => 'Du hadde nettopp en viktig samtale. Trykk for å dele sammendraget.';

  @override
  String get templateName => 'Malnavn';

  @override
  String get templateNameHint => 'f.eks. Oppgaveuttrekker for møter';

  @override
  String get nameMustBeAtLeast3Characters => 'Navnet må være minst 3 tegn';

  @override
  String get conversationPromptHint => 'f.eks., Trekk ut oppgaver, beslutninger og hovedpunkter fra samtalen.';

  @override
  String get pleaseEnterAppPrompt => 'Vennligst skriv inn en prompt for appen din';

  @override
  String get promptMustBeAtLeast10Characters => 'Prompten må være minst 10 tegn';

  @override
  String get anyoneCanDiscoverTemplate => 'Hvem som helst kan oppdage malen din';

  @override
  String get onlyYouCanUseTemplate => 'Bare du kan bruke denne malen';

  @override
  String get generatingDescription => 'Genererer beskrivelse…';

  @override
  String get creatingAppIcon => 'Oppretter app-ikon…';

  @override
  String get installingApp => 'Installerer app…';

  @override
  String get appCreatedAndInstalled => 'App opprettet og installert!';

  @override
  String get appCreatedSuccessfully => 'App opprettet!';

  @override
  String get failedToCreateApp => 'Kunne ikke opprette app. Vennligst prøv igjen.';

  @override
  String get addAppSelectCoreCapability => 'Velg en kjernefunksjon til for appen din';

  @override
  String get addAppSelectPaymentPlan => 'Velg en betalingsplan og angi en pris for appen din';

  @override
  String get addAppSelectCapability => 'Velg minst én funksjon for appen din';

  @override
  String get addAppSelectLogo => 'Velg en logo for appen din';

  @override
  String get addAppEnterChatPrompt => 'Angi en chatteprompt for appen din';

  @override
  String get addAppEnterConversationPrompt => 'Angi en samtaleprompt for appen din';

  @override
  String get addAppSelectTriggerEvent => 'Velg en utløserhendelse for appen din';

  @override
  String get addAppEnterWebhookUrl => 'Angi en webhook-URL for appen din';

  @override
  String get addAppSelectCategory => 'Velg en kategori for appen din';

  @override
  String get addAppFillRequiredFields => 'Fyll ut alle obligatoriske felt korrekt';

  @override
  String get addAppUpdatedSuccess => 'App oppdatert 🚀';

  @override
  String get addAppUpdateFailed => 'Oppdatering mislyktes. Prøv igjen senere';

  @override
  String get addAppSubmittedSuccess => 'App sendt 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Feil ved åpning av filvelger: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Feil ved valg av bilde: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Fototillatelse nektet. Tillat tilgang til bilder';

  @override
  String get addAppErrorSelectingImageRetry => 'Feil ved valg av bilde. Prøv igjen.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Feil ved valg av miniatyrbilde: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Feil ved valg av miniatyrbilde. Prøv igjen.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Andre funksjoner kan ikke velges med Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona kan ikke velges med andre funksjoner';

  @override
  String get paymentFailedToFetchCountries => 'Kunne ikke hente støttede land. Prøv igjen senere.';

  @override
  String get paymentFailedToSetDefault => 'Kunne ikke angi standard betalingsmetode. Prøv igjen senere.';

  @override
  String get paymentFailedToSavePaypal => 'Kunne ikke lagre PayPal-detaljer. Prøv igjen senere.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Aktiv';

  @override
  String get paymentStatusConnected => 'Tilkoblet';

  @override
  String get paymentStatusNotConnected => 'Ikke tilkoblet';

  @override
  String get paymentAppCost => 'App-kostnad';

  @override
  String get paymentEnterValidAmount => 'Angi et gyldig beløp';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Angi et beløp større enn 0';

  @override
  String get paymentPlan => 'Betalingsplan';

  @override
  String get paymentNoneSelected => 'Ingen valgt';

  @override
  String get aiGenPleaseEnterDescription => 'Vennligst skriv inn en beskrivelse for appen din';

  @override
  String get aiGenCreatingAppIcon => 'Oppretter app-ikon…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Det oppstod en feil: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'App opprettet!';

  @override
  String get aiGenFailedToCreateApp => 'Kunne ikke opprette app';

  @override
  String get aiGenErrorWhileCreatingApp => 'Det oppstod en feil under opprettelse av appen';

  @override
  String get aiGenFailedToGenerateApp => 'Kunne ikke generere app. Vennligst prøv igjen.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Kunne ikke regenerere ikonet';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Vennligst generer en app først';

  @override
  String get nextButton => 'Neste';

  @override
  String get connectOmiDevice => 'Koble til Omi-enhet';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Du bytter Ubegrenset-abonnementet til $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Oppgradering planlagt\\! Ditt månedlige abonnement fortsetter til slutten av faktureringsperioden, og bytter deretter automatisk til årlig.';

  @override
  String get couldNotSchedulePlanChange => 'Kunne ikke planlegge abonnementsendring. Prøv igjen.';

  @override
  String get subscriptionReactivatedDefault =>
      'Abonnementet ditt har blitt reaktivert\\! Ingen belastning nå - du vil bli fakturert ved slutten av din nåværende periode.';

  @override
  String get subscriptionSuccessfulCharged =>
      'Abonnement vellykket\\! Du har blitt belastet for den nye faktureringsperioden.';

  @override
  String get couldNotProcessSubscription => 'Kunne ikke behandle abonnement. Prøv igjen.';

  @override
  String get couldNotLaunchUpgradePage => 'Kunne ikke åpne oppgraderingssiden. Prøv igjen.';

  @override
  String get transcriptionJsonPlaceholder => 'Lim inn JSON-konfigurasjonen her…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Feil ved åpning av filvelger: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Feil: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Samtaler slått sammen';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count samtaler er slått sammen';
  }

  @override
  String get actionItemReminderTitle => 'Omi-påminnelse';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName frakoblet';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Vennligst koble til igjen for å fortsette å bruke din $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Logg inn';

  @override
  String get onboardingYourName => 'Ditt navn';

  @override
  String get onboardingLanguage => 'Språk';

  @override
  String get onboardingPermissions => 'Tillatelser';

  @override
  String get onboardingComplete => 'Fullført';

  @override
  String get onboardingWelcomeToOmi => 'Velkommen til Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Fortell oss om deg selv';

  @override
  String get onboardingYoureAllSet => 'Du er klar';

  @override
  String get searchTranscriptOrSummary => 'Søk i transkripsjon eller sammendrag';

  @override
  String get appNotAvailable => 'Oops! Det ser ut til at appen du leter etter ikke er tilgjengelig.';

  @override
  String get failedToConnectTodoist => 'Kunne ikke koble til Todoist';

  @override
  String get failedToConnectAsana => 'Kunne ikke koble til Asana';

  @override
  String get failedToConnectGoogleTasks => 'Kunne ikke koble til Google Tasks';

  @override
  String get failedToConnectClickUp => 'Kunne ikke koble til ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Kunne ikke koble til $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Koblet til Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Kunne ikke koble til Todoist. Vennligst prøv igjen.';

  @override
  String get successfullyConnectedAsana => 'Koblet til Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Kunne ikke koble til Asana. Vennligst prøv igjen.';

  @override
  String get successfullyConnectedGoogleTasks => 'Koblet til Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Kunne ikke koble til Google Tasks. Vennligst prøv igjen.';

  @override
  String get successfullyConnectedClickUp => 'Koblet til ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Kunne ikke koble til ClickUp. Vennligst prøv igjen.';

  @override
  String get successfullyConnectedNotion => 'Koblet til Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Kunne ikke oppdatere Notion-tilkoblingsstatus.';

  @override
  String get successfullyConnectedGoogle => 'Koblet til Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Kunne ikke oppdatere Google-tilkoblingsstatus.';

  @override
  String get successfullyConnectedWhoop => 'Koblet til Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Kunne ikke oppdatere Whoop-tilkoblingsstatus.';

  @override
  String get successfullyConnectedGitHub => 'Koblet til GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Kunne ikke oppdatere GitHub-tilkoblingsstatus.';

  @override
  String get authFailedToSignInWithGoogle => 'Kunne ikke logge inn med Google, vennligst prøv igjen.';

  @override
  String get authenticationFailed => 'Autentisering mislyktes. Vennligst prøv igjen.';

  @override
  String get authFailedToSignInWithApple => 'Kunne ikke logge inn med Apple, vennligst prøv igjen.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Pålogging med Apple fungerte ikke. Prøv igjen, eller fortsett med Google.';

  @override
  String get authFailedToRetrieveToken => 'Kunne ikke hente Firebase-token, vennligst prøv igjen.';

  @override
  String get authUnexpectedErrorFirebase => 'Uventet feil under pålogging, Firebase-feil, vennligst prøv igjen.';

  @override
  String get authUnexpectedError => 'Uventet feil under pålogging, vennligst prøv igjen';

  @override
  String get accountSignInMethods => 'Innloggingsmetoder';

  @override
  String get accountAddSignInMethod => 'Legg til en innloggingsmetode';

  @override
  String get accountAddSignInMethodDetails =>
      'Legg til en måte å logge på denne Omi-kontoen. Abonnementet, opptakene og integrasjonene dine blir værende på denne kontoen.';

  @override
  String get accountSignInConflictTitle => 'Denne innloggingen tilhører en annen konto';

  @override
  String get accountSignInConflictDetails =>
      'Du er fortsatt logget på denne kontoen. Hver Omi-konto beholder sitt eget abonnement, sine opptak og sine integrasjoner.';

  @override
  String get accountSignInMethodAdded => 'Innloggingsmetoden er lagt til';

  @override
  String get authFailedToLinkGoogle => 'Kunne ikke koble til Google, vennligst prøv igjen.';

  @override
  String get authFailedToLinkApple => 'Kunne ikke koble til Apple, vennligst prøv igjen.';

  @override
  String get onboardingBluetoothRequired => 'Bluetooth-tillatelse kreves for å koble til enheten din.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs => 'Bluetooth-tillatelse avvist. Gi tillatelse i Systemvalg.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Bluetooth-tillatelsestatus: $status. Sjekk Systemvalg.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Kunne ikke sjekke Bluetooth-tillatelse: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs => 'Varslingstillatelse avvist. Gi tillatelse i Systemvalg.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Varslingstillatelse avvist. Gi tillatelse i Systemvalg > Varsler.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Varslingstillatelsestatus: $status. Sjekk Systemvalg.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Kunne ikke sjekke varslingstillatelse: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Gi posisjonstillatelse i Innstillinger > Personvern og sikkerhet > Posisjonstjenester';

  @override
  String get onboardingMicrophoneRequired => 'Mikrofontillatelse kreves for opptak.';

  @override
  String get onboardingMicrophoneDenied =>
      'Mikrofontillatelse avvist. Gi tillatelse i Systemvalg > Personvern og sikkerhet > Mikrofon.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Mikrofontillatelsestatus: $status. Sjekk Systemvalg.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Kunne ikke sjekke mikrofontillatelse: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Skjermopptakstillatelse kreves for opptak av systemlyd.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Skjermopptakstillatelse avvist. Gi tillatelse i Systemvalg > Personvern og sikkerhet > Skjermopptak.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Skjermopptakstillatelsestatus: $status. Sjekk Systemvalg.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Kunne ikke sjekke skjermopptakstillatelse: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'Tilgjengelighetstillatelse kreves for å oppdage nettlesermøter.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Tilgjengelighetstillatelsestatus: $status. Sjekk Systemvalg.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Kunne ikke sjekke tilgjengelighetstillatelse: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Kamerafangst er ikke tilgjengelig på denne plattformen';

  @override
  String get msgCameraPermissionDenied => 'Kameratillatelse avslått. Vennligst tillat tilgang til kameraet';

  @override
  String msgCameraAccessError(String error) {
    return 'Feil ved tilgang til kamera: $error';
  }

  @override
  String get msgPhotoError => 'Feil ved å ta bilde. Vennligst prøv igjen.';

  @override
  String get msgMaxImagesLimit => 'Du kan bare velge opptil 4 bilder';

  @override
  String msgFilePickerError(String error) {
    return 'Feil ved åpning av filvelger: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Feil ved valg av bilder: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Fototillatelse avslått. Vennligst tillat tilgang til bilder for å velge bilder';

  @override
  String get msgSelectImagesGenericError => 'Feil ved valg av bilder. Vennligst prøv igjen.';

  @override
  String get msgMaxFilesLimit => 'Du kan bare velge opptil 4 filer';

  @override
  String msgSelectFilesError(String error) {
    return 'Feil ved valg av filer: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Feil ved valg av filer. Vennligst prøv igjen.';

  @override
  String get msgUploadFileFailed => 'Kunne ikke laste opp fil, vennligst prøv igjen senere';

  @override
  String get msgReadingMemories => 'Leser minnene dine…';

  @override
  String get msgLearningMemories => 'Lærer fra minnene dine…';

  @override
  String get msgUploadAttachedFileFailed => 'Kunne ikke laste opp vedlagt fil.';

  @override
  String captureRecordingError(String error) {
    return 'Det oppstod en feil under opptaket: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Opptaket stoppet: $reason. Du må kanskje koble til eksterne skjermer på nytt eller starte opptaket på nytt.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Mikrofontillatelse kreves';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Gi mikrofontillatelse i Systemvalg';

  @override
  String get captureScreenRecordingPermissionRequired => 'Skjermopptakstillatelse kreves';

  @override
  String get captureDisplayDetectionFailed => 'Skjermgjenkjenning mislyktes. Opptak stoppet.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Ugyldig webhook-URL for lydbyter';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Ugyldig webhook-URL for sanntidstranskripsjon';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Ugyldig webhook-URL for opprettet samtale';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Ugyldig webhook-URL for daglig oppsummering';

  @override
  String get devModeSettingsSaved => 'Innstillinger lagret!';

  @override
  String get voiceFailedToTranscribe => 'Kunne ikke transkribere lyd';

  @override
  String get pdfTranscriptExport => 'Eksporter transkripsjon';

  @override
  String get pdfConversationExport => 'Eksporter samtale';

  @override
  String pdfTitleLabel(String title) {
    return 'Tittel: $title';
  }

  @override
  String get conversationNewIndicator => 'Ny';

  @override
  String conversationPhotosCount(int count) {
    return '$count bilder';
  }

  @override
  String get mergingStatus => 'Slår sammen…';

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
    return '$count dager';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days dager $hours timer';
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
  String get moveToFolder => 'Flytt til mappe';

  @override
  String get noFoldersAvailable => 'Ingen mapper tilgjengelig';

  @override
  String get newFolder => 'Ny mappe';

  @override
  String get color => 'Farge';

  @override
  String get waitingForDevice => 'Venter på enhet…';

  @override
  String get saySomething => 'Si noe…';

  @override
  String get initialisingSystemAudio => 'Initialiserer systemlyd';

  @override
  String get stopRecording => 'Stopp opptak';

  @override
  String get continueRecording => 'Fortsett opptak';

  @override
  String get initialisingRecorder => 'Initialiserer opptaker';

  @override
  String get pauseRecording => 'Pause opptak';

  @override
  String get resumeRecording => 'Gjenoppta opptak';

  @override
  String get noDailyRecapsYet => 'Ingen daglige oppsummeringer ennå';

  @override
  String get dailyRecapsDescription => 'Dine daglige oppsummeringer vil vises her når de er generert';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Stor tidsluke oppdaget ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Store tidsluker oppdaget ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health er ikke tilgjengelig på denne enheten';

  @override
  String get downloadAudio => 'Last ned lyd';

  @override
  String get audioDownloadSuccess => 'Lyd lastet ned vellykket';

  @override
  String get audioDownloadFailed => 'Nedlasting av lyd mislyktes';

  @override
  String get downloadingAudio => 'Laster ned lyd…';

  @override
  String get shareAudio => 'Del lyd';

  @override
  String get preparingAudio => 'Forbereder lyd';

  @override
  String get gettingAudioFiles => 'Henter lydfiler…';

  @override
  String get downloadingAudioProgress => 'Laster ned lyd';

  @override
  String get processingAudio => 'Behandler lyd';

  @override
  String get combiningAudioFiles => 'Kombinerer lydfiler…';

  @override
  String get audioReady => 'Lyd klar';

  @override
  String get openingShareSheet => 'Åpner delingsark…';

  @override
  String get audioShareFailed => 'Deling mislyktes';

  @override
  String get dailyRecaps => 'Daglige Oppsummeringer';

  @override
  String get removeFilter => 'Fjern Filter';

  @override
  String get categoryConversationAnalysis => 'Samtaleanalyse';

  @override
  String get categoryHealth => 'Helse';

  @override
  String get categoryEducation => 'Utdanning';

  @override
  String get categoryCommunication => 'Kommunikasjon';

  @override
  String get categoryEmotionalSupport => 'Emosjonell støtte';

  @override
  String get categoryProductivity => 'Produktivitet';

  @override
  String get categoryEntertainment => 'Underholdning';

  @override
  String get categoryFinancial => 'Økonomi';

  @override
  String get categoryTravel => 'Reise';

  @override
  String get categorySafety => 'Sikkerhet';

  @override
  String get categoryShopping => 'Handel';

  @override
  String get categorySocial => 'Sosialt';

  @override
  String get categoryNews => 'Nyheter';

  @override
  String get categoryUtilities => 'Verktøy';

  @override
  String get categoryOther => 'Annet';

  @override
  String get capabilityChat => 'Chat';

  @override
  String get capabilityConversations => 'Samtaler';

  @override
  String get capabilityExternalIntegration => 'Ekstern integrasjon';

  @override
  String get capabilityNotification => 'Varsel';

  @override
  String get triggerAudioBytes => 'Lydbytes';

  @override
  String get triggerConversationCreation => 'Samtaleoppretting';

  @override
  String get triggerTranscriptProcessed => 'Transkripsjon behandlet';

  @override
  String get actionCreateConversations => 'Opprett samtaler';

  @override
  String get actionCreateMemories => 'Opprett minner';

  @override
  String get actionReadConversations => 'Les samtaler';

  @override
  String get actionReadMemories => 'Les minner';

  @override
  String get actionReadTasks => 'Les oppgaver';

  @override
  String get scopeUserName => 'Brukernavn';

  @override
  String get scopeUserFacts => 'Brukerfakta';

  @override
  String get scopeUserConversations => 'Brukersamtaler';

  @override
  String get scopeUserChat => 'Brukerchat';

  @override
  String get capabilitySummary => 'Sammendrag';

  @override
  String get capabilityFeatured => 'Utvalgte';

  @override
  String get capabilityTasks => 'Oppgaver';

  @override
  String get capabilityIntegrations => 'Integrasjoner';

  @override
  String get categoryProductivityLifestyle => 'Produktivitet og livsstil';

  @override
  String get categorySocialEntertainment => 'Sosialt og underholdning';

  @override
  String get categoryProductivityTools => 'Produktivitetsverktøy';

  @override
  String get categoryPersonalWellness => 'Personlig velvære';

  @override
  String get rating => 'Vurdering';

  @override
  String get categories => 'Kategorier';

  @override
  String get sortBy => 'Sorter';

  @override
  String get highestRating => 'Høyeste vurdering';

  @override
  String get lowestRating => 'Laveste vurdering';

  @override
  String get resetFilters => 'Tilbakestill filtre';

  @override
  String get applyFilters => 'Bruk filtre';

  @override
  String get mostInstalls => 'Flest installasjoner';

  @override
  String get couldNotOpenUrl => 'Kunne ikke åpne URL. Vennligst prøv igjen.';

  @override
  String get newTask => 'Ny oppgave';

  @override
  String get viewAll => 'Vis alle';

  @override
  String get expand => 'Utvid';

  @override
  String get addTask => 'Legg til oppgave';

  @override
  String get addMcpServer => 'Legg til MCP-server';

  @override
  String get connectExternalAiTools => 'Koble til eksterne AI-verktøy';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return '$count verktøy koblet til';
  }

  @override
  String get mcpSignInNeeded => 'Denne tilkoblingen krever ny pålogging.';

  @override
  String get mcpConnectionFailed => 'Kunne ikke koble til MCP-server';

  @override
  String get authorizingMcpServer => 'Autoriserer…';

  @override
  String get whereDidYouHearAboutOmi => 'Hvordan fant du oss?';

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
  String get friendWordOfMouth => 'Venn';

  @override
  String get otherSource => 'Annet';

  @override
  String get pleaseSpecify => 'Vennligst spesifiser';

  @override
  String get event => 'Arrangement';

  @override
  String get coworker => 'Kollega';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Lydfilen er ikke tilgjengelig for avspilling';

  @override
  String get audioPlaybackFailed => 'Kan ikke spille av lyd. Filen kan være skadet eller mangler.';

  @override
  String get connectionGuide => 'Tilkoblingsguide';

  @override
  String get iveDoneThis => 'Jeg har gjort dette';

  @override
  String get pairNewDevice => 'Par ny enhet';

  @override
  String get dontSeeYourDevice => 'Ser du ikke enheten din?';

  @override
  String get reportAnIssue => 'Rapporter et problem';

  @override
  String get pairingTitleOmi => 'Slå på Omi';

  @override
  String get pairingDescOmi => 'Trykk på knappen til Omi vibrerer. Et rødt lys betyr at den er på og klar til paring.';

  @override
  String get pairingTitleOmiDevkit => 'Sett Omi DevKit i paringsmodus';

  @override
  String get pairingDescOmiDevkit => 'Trykk på knappen én gang for å slå på. LED-en blinker lilla i paringsmodus.';

  @override
  String get pairingTitleOmiGlass => 'Slå på Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Trykk og hold sideknappen i 3 sekunder for å slå på.';

  @override
  String get pairingTitlePlaudNote => 'Sett Plaud Note i paringsmodus';

  @override
  String get pairingDescPlaudNote =>
      'Trykk og hold sideknappen i 2 sekunder. Den røde LED-en blinker når den er klar til paring.';

  @override
  String get pairingTitleBee => 'Sett Bee i paringsmodus';

  @override
  String get pairingDescBee => 'Trykk på knappen 5 ganger etter hverandre. Lyset begynner å blinke blått og grønt.';

  @override
  String get pairingTitleLimitless => 'Sett Limitless i paringsmodus';

  @override
  String get pairingDescLimitless =>
      'Når et lys er synlig, trykk én gang og trykk deretter og hold til enheten viser et rosa lys, slipp deretter.';

  @override
  String get pairingTitleFriendPendant => 'Sett Friend Pendant i paringsmodus';

  @override
  String get pairingDescFriendPendant =>
      'Trykk på knappen på anhengeren for å slå den på. Den går automatisk i paringsmodus.';

  @override
  String get pairingTitleFieldy => 'Sett Fieldy i paringsmodus';

  @override
  String get pairingDescFieldy => 'Trykk og hold enheten til lyset vises for å slå den på.';

  @override
  String get pairingTitleAppleWatch => 'Koble til Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Installer og åpne Omi-appen på Apple Watch, trykk deretter på Koble til i appen.';

  @override
  String get pairingTitleNeoOne => 'Sett Neo One i paringsmodus';

  @override
  String get pairingDescNeoOne => 'Trykk og hold strømknappen til LED-en blinker. Enheten vil være synlig.';

  @override
  String get downloadingFromDevice => 'Laster ned fra enhet';

  @override
  String get reconnectingToInternet => 'Kobler til internett på nytt…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Laster opp $current av $total';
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
  String get corruptedStatus => 'Ødelagt';

  @override
  String nPending(int count) {
    return '$count ventende';
  }

  @override
  String nProcessed(int count) {
    return '$count behandlet';
  }

  @override
  String get synced => 'Synkronisert';

  @override
  String get noPendingRecordings => 'Ingen ventende opptak';

  @override
  String get noProcessedRecordings => 'Ingen behandlede opptak ennå';

  @override
  String get pending => 'Ventende';

  @override
  String whatsNewInVersion(String version) {
    return 'Nyheter i $version';
  }

  @override
  String get addToYourTaskList => 'Legge til i oppgavelisten din?';

  @override
  String get failedToCreateShareLink => 'Kunne ikke opprette delingslenke';

  @override
  String get deleteGoal => 'Slett mål';

  @override
  String get deviceUpToDate => 'Enheten din er oppdatert';

  @override
  String get wifiConfiguration => 'WiFi-konfigurasjon';

  @override
  String get wifiConfigurationSubtitle => 'Skriv inn WiFi-legitimasjonen din slik at enheten kan laste ned fastvaren.';

  @override
  String get networkNameSsid => 'Nettverksnavn (SSID)';

  @override
  String get enterWifiNetworkName => 'Skriv inn WiFi-nettverksnavn';

  @override
  String get enterWifiPassword => 'Skriv inn WiFi-passord';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Her er hva jeg vet om deg';

  @override
  String get onboardingWhatIKnowAboutYouDescription =>
      'Dette kartet oppdateres etter hvert som Omi lærer fra samtalene dine.';

  @override
  String get apiEnvironment => 'API-miljø';

  @override
  String get production => 'Produksjon';

  @override
  String get staging => 'Testmiljø';

  @override
  String get switchRequiresRestart => 'Bytting krever omstart av appen';

  @override
  String get switchApiConfirmTitle => 'Bytt API-miljø';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Bytte til $environment? Du må lukke og åpne appen på nytt for at endringene skal tre i kraft.';
  }

  @override
  String get switchAndRestart => 'Bytt';

  @override
  String get stagingDisclaimer =>
      'Testmiljøet kan være ustabilt, ha inkonsistent ytelse, og data kan gå tapt. Kun for testing.';

  @override
  String get apiEnvSavedRestartRequired => 'Lagret. Lukk og åpne appen på nytt for å bruke endringene.';

  @override
  String get shared => 'Delt';

  @override
  String get onlyYouCanSeeConversation => 'Bare du kan se denne samtalen';

  @override
  String get anyoneWithLinkCanView => 'Alle med lenken kan se';

  @override
  String get tasksCleanTodayTitle => 'Rydde dagens oppgaver?';

  @override
  String get tasksCleanTodayMessage => 'Dette vil kun fjerne frister';

  @override
  String get tasksOverdue => 'Forfalt';

  @override
  String get phoneCallsWithOmi => 'Samtaler med Omi';

  @override
  String get phoneCallsSubtitle => 'Ring med sanntids transkripsjon';

  @override
  String get phoneSetupStep1Title => 'Verifiser telefonnummeret ditt';

  @override
  String get phoneSetupStep1Subtitle => 'Vi ringer deg for a bekrefte';

  @override
  String get phoneSetupStep2Title => 'Skriv inn en verifiseringskode';

  @override
  String get phoneSetupStep2Subtitle => 'En kort kode du taster inn under samtalen';

  @override
  String get phoneSetupStep3Title => 'Begynn a ringe kontaktene dine';

  @override
  String get phoneSetupStep3Subtitle => 'Med innebygd live transkripsjon';

  @override
  String get phoneGetStarted => 'Kom i gang';

  @override
  String get callRecordingConsentDisclaimer => 'Samtaleopptak kan kreve samtykke i din jurisdiksjon';

  @override
  String get enterYourNumber => 'Skriv inn nummeret ditt';

  @override
  String get phoneNumberCallerIdHint => 'Etter verifisering blir dette din anrops-ID';

  @override
  String get phoneNumberHint => 'Telefonnummer';

  @override
  String get failedToStartVerification => 'Kunne ikke starte verifisering';

  @override
  String get phoneContinue => 'Fortsett';

  @override
  String get verifyYourNumber => 'Verifiser nummeret ditt';

  @override
  String get answerTheCallFrom => 'Svar pa anropet fra';

  @override
  String get onTheCallEnterThisCode => 'Under samtalen, tast inn denne koden';

  @override
  String get followTheVoiceInstructions => 'Folg taleinstruksjonene';

  @override
  String get statusCalling => 'Ringer…';

  @override
  String get statusCallInProgress => 'Samtale pagar';

  @override
  String get statusVerifiedLabel => 'Verifisert';

  @override
  String get statusCallMissed => 'Ubesvart anrop';

  @override
  String get statusTimedOut => 'Tidsavbrudd';

  @override
  String get phoneTryAgain => 'Prov igjen';

  @override
  String get phonePageTitle => 'Telefon';

  @override
  String get phoneContactsTab => 'Kontakter';

  @override
  String get phoneKeypadTab => 'Tastatur';

  @override
  String get grantContactsAccess => 'Gi tilgang til kontaktene dine';

  @override
  String get phoneAllow => 'Tillat';

  @override
  String get phoneSearchHint => 'Sok';

  @override
  String get phoneNoContactsFound => 'Ingen kontakter funnet';

  @override
  String get phoneEnterNumber => 'Skriv inn nummer';

  @override
  String get failedToStartCall => 'Kunne ikke starte samtalen';

  @override
  String get callStateConnecting => 'Kobler til…';

  @override
  String get callStateRinging => 'Ringer…';

  @override
  String get callStateEnded => 'Samtale avsluttet';

  @override
  String get callStateFailed => 'Samtale mislyktes';

  @override
  String get transcriptPlaceholder => 'Transkripsjon vises her…';

  @override
  String get phoneUnmute => 'Sla pa lyd';

  @override
  String get phoneMute => 'Demp';

  @override
  String get phoneSpeaker => 'Hoyttaler';

  @override
  String get phoneEndCall => 'Avslutt';

  @override
  String get phoneCallSettingsTitle => 'Samtaleinnstillinger';

  @override
  String get showPhoneCallButtonTitle => 'Vis anropsknapp';

  @override
  String get showPhoneCallButtonDesc => 'Vis telefonanropsknapp på startskjermen';

  @override
  String get yourVerifiedNumbers => 'Dine verifiserte numre';

  @override
  String get verifiedNumbersDescription => 'Nar du ringer noen, vil de se dette nummeret';

  @override
  String get noVerifiedNumbers => 'Ingen verifiserte numre';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Slette $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Du ma verifisere pa nytt for a ringe';

  @override
  String get phoneDeleteButton => 'Slett';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Verifisert for ${minutes}min siden';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Verifisert for ${hours}t siden';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Verifisert for ${days}d siden';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Verifisert $date';
  }

  @override
  String get verifiedFallback => 'Verifisert';

  @override
  String get callAlreadyInProgress => 'En samtale pagar allerede';

  @override
  String get failedToGetCallToken => 'Kunne ikke hente token. Verifiser nummeret ditt forst.';

  @override
  String get failedToInitializeCallService => 'Kunne ikke initialisere ringetjenesten';

  @override
  String get speakerLabelYou => 'Deg';

  @override
  String get speakerLabelUnknown => 'Ukjent';

  @override
  String get showDailyScoreOnHomepage => 'Vis daglig poengsum på hjemmesiden';

  @override
  String get showTasksOnHomepage => 'Vis oppgaver på hjemmesiden';

  @override
  String get phoneCallsUnlimitedOnly => 'Telefonsamtaler via Omi';

  @override
  String get phoneCallsUpsellSubtitle => 'Ring via Omi og få sanntids transkripsjon, automatiske sammendrag og mer.';

  @override
  String get phoneCallsUpsellFeature1 => 'Sanntids transkripsjon av hver samtale';

  @override
  String get phoneCallsUpsellFeature2 => 'Automatiske samtalesammendrag og oppgaver';

  @override
  String get phoneCallsUpsellFeature3 => 'Mottakere ser ditt ekte nummer, ikke et tilfeldig';

  @override
  String get phoneCallsUpgradeButton => 'Oppgrader til Ubegrenset';

  @override
  String get phoneCallsMaybeLater => 'Kanskje senere';

  @override
  String get deleteSynced => 'Slett synkroniserte';

  @override
  String get deletePending => 'Slett ventende';

  @override
  String get deleteAll => 'Slett alle';

  @override
  String nFiles(int count) {
    return '$count opptak';
  }

  @override
  String get manageStorage => 'Administrer lagring';

  @override
  String get phoneKeypad => 'Tastatur';

  @override
  String get phoneHideKeypad => 'Skjul tastatur';

  @override
  String get fairUsePolicy => 'Rimelig bruk';

  @override
  String get fairUseLoadError => 'Kunne ikke laste status for rimelig bruk. Vennligst prøv igjen.';

  @override
  String get fairUseStatusNormal => 'Bruken din er innenfor normale grenser.';

  @override
  String get fairUseStageNormal => 'Normal';

  @override
  String get fairUseStageWarning => 'Advarsel';

  @override
  String get fairUseStageThrottle => 'Begrenset';

  @override
  String get fairUseStageRestrict => 'Blokkert';

  @override
  String get fairUseSpeechUsage => 'Talebruk';

  @override
  String get fairUseToday => 'I dag';

  @override
  String get fairUse3Day => '3-dagers rullende';

  @override
  String get fairUseWeekly => 'Ukentlig rullende';

  @override
  String get fairUseAboutTitle => 'Om rimelig bruk';

  @override
  String get fairUseAboutBody =>
      'Omi er laget for personlige samtaler, møter og direkte samhandling. Bruken måles etter hvor mye du snakker, ikke hvor lenge du er tilkoblet. Hvis bruken din er langt over vanlig personlig bruk, får du først en advarsel. Vedvarende tung bruk kan gjøre transkripsjonen tregere eller begrense den.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef kopiert';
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
  String get transcriptionPaused => 'Tar opp, kobler til på nytt';

  @override
  String get transcriptionPausedReconnecting => 'Tar fortsatt opp — kobler til transkripsjon på nytt…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Rettferdig bruk: $status';
  }

  @override
  String get improveConnectionTitle => 'Forbedre tilkobling';

  @override
  String get improveConnectionContent =>
      'Vi har forbedret hvordan Omi holder seg tilkoblet enheten din. For å aktivere dette, gå til Enhetsinformasjon-siden, trykk på \"Koble fra enhet\", og koble til enheten din på nytt.';

  @override
  String get improveConnectionAction => 'Forstått';

  @override
  String clockSkewWarning(int minutes) {
    return 'Enhetens klokke avviker ~$minutes min. Sjekk dato- og tidsinnstillingene.';
  }

  @override
  String get omisStorage => 'Omis lagring';

  @override
  String get phoneStorage => 'Telefonlagring';

  @override
  String get cloudStorage => 'Skylagring';

  @override
  String get howSyncingWorks => 'Slik fungerer synkronisering';

  @override
  String get noSyncedRecordings => 'Ingen synkroniserte opptak ennå';

  @override
  String get recordingsSyncAutomatically => 'Opptak synkroniseres automatisk — ingen handling nødvendig.';

  @override
  String get filesDownloadedUploadedNextTime => 'Allerede nedlastede filer vil bli lastet opp neste gang.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count samtaler opprettet',
      one: '1 samtale opprettet',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Trykk for å se';

  @override
  String get syncFailed => 'Synkronisering mislyktes';

  @override
  String get keepSyncing => 'Fortsett synkronisering';

  @override
  String get cancelSyncQuestion => 'Avbryt synkronisering?';

  @override
  String get phoneStorageDesc =>
      'Når Omi kobler til igjen, overføres opptak automatisk til telefonen din før opplasting.';

  @override
  String get cloudStorageDesc =>
      'Etter opplasting behandles og transkriberes opptakene dine. Samtaler vil være tilgjengelige innen ett minutt.';

  @override
  String get tipKeepPhoneNearby => 'Hold telefonen i nærheten for raskere synkronisering';

  @override
  String get tipStableInternet => 'Stabilt internett fremskynder skyopplasting';

  @override
  String get tipAutoSync => 'Opptak synkroniseres automatisk';

  @override
  String get storageSection => 'Lagring';

  @override
  String get permissions => 'Tillatelser';

  @override
  String get permissionEnabled => 'Aktivert';

  @override
  String get permissionEnable => 'Aktiver';

  @override
  String get permissionsPageDescription =>
      'Omi bruker disse til å koble seg til enheten din, ta opp lyd, fortsette å kjøre i bakgrunnen, sende påminnelser og notere hvor samtalene fant sted.';

  @override
  String get permissionsRequiredDescription =>
      'Omi trenger noen tillatelser for å fungere riktig. Vennligst gi dem for å fortsette.';

  @override
  String get permissionsSetupTitle => 'Få den beste opplevelsen';

  @override
  String get permissionsChangeAnytime => 'Du kan endre disse når som helst i Innstillinger > Tillatelser';

  @override
  String get location => 'Posisjon';

  @override
  String get microphone => 'Mikrofon';

  @override
  String get whyAreYouCanceling => 'Hvorfor avbestiller du?';

  @override
  String get cancelReasonSubtitle => 'Kan du fortelle oss hvorfor du forlater?';

  @override
  String get cancelReasonTooExpensive => 'For dyrt';

  @override
  String get cancelReasonNotUsing => 'Bruker det ikke nok';

  @override
  String get cancelReasonMissingFeatures => 'Manglende funksjoner';

  @override
  String get cancelReasonAudioQuality => 'Lyd-/transkripsjonskvalitet';

  @override
  String get cancelReasonBatteryDrain => 'Bekymringer om batteriforbruk';

  @override
  String get cancelReasonFoundAlternative => 'Fant et alternativ';

  @override
  String get cancelReasonOther => 'Annet';

  @override
  String get tellUsMore => 'Fortell oss mer (valgfritt)';

  @override
  String get cancelReasonDetailHint => 'Vi setter pris på all tilbakemelding…';

  @override
  String get justAMoment => 'Et øyeblikk';

  @override
  String get cancelConsequencesSubtitle =>
      'Vi anbefaler sterkt at du utforsker andre alternativer i stedet for å avbestille.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Planen din forblir aktiv til $date. Etter det vil du bli flyttet til gratisversjonen med begrensede funksjoner.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Den gratis prøveperioden din varer til $date. Du betaler ingenting før da.';
  }

  @override
  String get keepMyTrial => 'Behold prøveperioden';

  @override
  String get ifYouCancel => 'Hvis du avbestiller:';

  @override
  String get cancelConsequenceNoAccess => 'Transkribering i skyen er begrenset til gratisplanens månedlige timer.';

  @override
  String get cancelConsequenceBattery =>
      'Når de gratis skytimene er brukt opp, kan du transkribere på en støttet telefon.';

  @override
  String get cancelConsequenceSpeakers => 'Kan ikke kjenne igjen andre personer på stemmen.';

  @override
  String get confirmAndCancel => 'Bekreft og avbestill';

  @override
  String get cancelConsequencePhoneCalls => 'Ingen sanntids transkripsjon av telefonsamtaler';

  @override
  String get feedbackTitleTooExpensive => 'Hvilken pris ville passet deg?';

  @override
  String get feedbackTitleMissingFeatures => 'Hvilke funksjoner savner du?';

  @override
  String get feedbackTitleAudioQuality => 'Hvilke problemer opplevde du?';

  @override
  String get feedbackTitleBatteryDrain => 'Fortell oss om batteriproblemene';

  @override
  String get feedbackTitleFoundAlternative => 'Hva bytter du til?';

  @override
  String get feedbackTitleNotUsing => 'Hva ville fått deg til å bruke Omi mer?';

  @override
  String get feedbackSubtitleTooExpensive => 'Tilbakemeldingen din hjelper oss å finne riktig balanse.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Vi bygger alltid — dette hjelper oss å prioritere.';

  @override
  String get feedbackSubtitleAudioQuality => 'Vi vil gjerne forstå hva som gikk galt.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Dette hjelper maskinvareteamet vårt med å forbedre seg.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Vi vil gjerne vite hva som fanget oppmerksomheten din.';

  @override
  String get feedbackSubtitleNotUsing => 'Vi ønsker å gjøre Omi mer nyttig for deg.';

  @override
  String get deviceDiagnostics => 'Enhetsdiagnostikk';

  @override
  String get signalStrength => 'Signalstyrke';

  @override
  String get connectionUptime => 'Oppetid';

  @override
  String get reconnections => 'Gjenoppkoblinger';

  @override
  String get disconnectHistory => 'Frakoblingshistorikk';

  @override
  String get noDisconnectsRecorded => 'Ingen frakoblinger registrert';

  @override
  String get diagnostics => 'Diagnostikk';

  @override
  String get waitingForData => 'Venter på data…';

  @override
  String get liveRssiOverTime => 'Sanntids RSSI over tid';

  @override
  String get noRssiDataYet => 'Ingen RSSI-data ennå';

  @override
  String get collectingData => 'Samler inn data…';

  @override
  String get cleanDisconnect => 'Ren frakobling';

  @override
  String get connectionTimeout => 'Tilkoblingstidsavbrudd';

  @override
  String get remoteDeviceTerminated => 'Fjernenheten avsluttet tilkoblingen';

  @override
  String get pairedToAnotherPhone => 'Paret med en annen telefon';

  @override
  String get linkKeyMismatch => 'Koblingsnøkkel stemmer ikke';

  @override
  String get connectionFailed => 'Tilkobling mislyktes';

  @override
  String get appClosed => 'Appen lukket';

  @override
  String get manualDisconnect => 'Manuell frakobling';

  @override
  String lastNEvents(int count) {
    return 'Siste $count hendelser';
  }

  @override
  String get signal => 'Signal';

  @override
  String get battery => 'Batteri';

  @override
  String get excellent => 'Utmerket';

  @override
  String get good => 'Bra';

  @override
  String get fair => 'Brukbar';

  @override
  String get weak => 'Svak';

  @override
  String gattError(String code) {
    return 'GATT-feil ($code)';
  }

  @override
  String get batteryHistory => 'Batteri';

  @override
  String get noBatteryDataYet => 'Ingen batteridata ennå';

  @override
  String get day => 'Dag';

  @override
  String get week => 'Uke';

  @override
  String get rollbackToStableFirmware => 'Rull tilbake til stabil firmware';

  @override
  String get rollbackConfirmTitle => 'Rull tilbake firmware?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Dette vil erstatte gjeldende firmware med den nyeste stabile versjonen ($version). Enheten din vil starte på nytt etter oppdateringen.';
  }

  @override
  String get stableFirmware => 'Stabil firmware';

  @override
  String get fetchingStableFirmware => 'Henter nyeste stabile firmware…';

  @override
  String get noStableFirmwareFound => 'Kunne ikke finne en stabil firmwareversjon for enheten din.';

  @override
  String get installStableFirmware => 'Installer stabil firmware';

  @override
  String get alreadyOnStableFirmware => 'Du er allerede på den nyeste stabile versjonen.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration lyd lagret lokalt';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Laster opp $duration lyd for transkripsjon…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Prøver opplasting på nytt… $duration lyd er lagret på telefonen din';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Opplasting mislyktes — $duration lyd er lagret på telefonen din. Trykk for å prøve igjen.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Opplasting mislyktes — $duration lyd er lagret på telefonen din.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Lytter… transkripsjonen vises her.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Tar opp frakoblet — transkripsjonen tar igjen når du er på nett igjen.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Transkripsjon er ikke tilgjengelig — opptaket fortsetter og lyden din lagres.';

  @override
  String get captureNoAudioFromPendant => 'Ingen lyd fra anheng';

  @override
  String get capturing => 'Tar opp';

  @override
  String get capturingPhotos => 'Tar bilder';

  @override
  String get willSyncAutomatically => 'synkroniseres automatisk';

  @override
  String get enableLocationTitle => 'Aktiver plassering';

  @override
  String get enableLocationDescription =>
      'Plasseringstillatelse er nødvendig for å finne Bluetooth-enheter i nærheten.';

  @override
  String get voiceRecordingFound => 'Opptak funnet';

  @override
  String get transcriptionConnecting => 'Kobler til transkripsjon…';

  @override
  String get transcriptionReconnecting => 'Kobler til transkripsjon på nytt…';

  @override
  String get transcriptionUnavailable => 'Transkripsjon utilgjengelig';

  @override
  String get audioOutput => 'Lydutgang';

  @override
  String get firmwareWarningTitle => 'Viktig: Les før oppdatering';

  @override
  String get firmwareFormatWarning =>
      'Denne fastvaren vil formatere SD-kortet. Sørg for at alle offline-data er synkronisert før oppgradering.\n\nHvis du ser et blinkende rødt lys etter installasjon av denne versjonen, ikke bekymre deg. Koble enheten til appen, og den skal bli blå. Det røde lyset betyr at enhetens klokke ikke er synkronisert ennå.';

  @override
  String get continueAnyway => 'Fortsett';

  @override
  String get tasksClearCompleted => 'Fjern fullførte';

  @override
  String get tasksSelectAll => 'Velg alle';

  @override
  String tasksDeleteSelected(int count) {
    return 'Slett $count oppgave(r)';
  }

  @override
  String get tasksMarkComplete => 'Merket som fullført';

  @override
  String get appleHealthManageNote =>
      'Omi får tilgang til Apple Health gjennom Apples HealthKit-rammeverk. Du kan når som helst trekke tilbake tilgangen i iOS-innstillingene.';

  @override
  String get appleHealthConnectCta => 'Koble til Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Koble fra Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Tilkoblet';

  @override
  String get appleHealthFeatureChatTitle => 'Chat om helsen din';

  @override
  String get appleHealthFeatureChatDesc => 'Spør Omi om skritt, søvn, puls og treningsøkter.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Kun lesetilgang';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi skriver aldri til Apple Health eller endrer dataene dine.';

  @override
  String get appleHealthFeatureSecureTitle => 'Sikker synkronisering';

  @override
  String get appleHealthFeatureSecureDesc => 'Apple Health-dataene dine synkroniseres privat til Omi-kontoen din.';

  @override
  String get appleHealthDeniedTitle => 'Apple Health-tilgang avvist';

  @override
  String get appleHealthDeniedBody =>
      'Omi har ikke tillatelse til å lese Apple Health-dataene dine. Slå det på i iOS-innstillinger → Personvern og sikkerhet → Helse → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Hvorfor forlater du oss?';

  @override
  String get deleteFlowReasonSubtitle => 'Tilbakemeldingen din hjelper oss å gjøre Omi bedre for alle.';

  @override
  String get deleteReasonPrivacy => 'Personvernhensyn';

  @override
  String get deleteReasonNotUsing => 'Bruker den ikke nok';

  @override
  String get deleteReasonMissingFeatures => 'Mangler funksjoner jeg trenger';

  @override
  String get deleteReasonTechnicalIssues => 'For mange tekniske problemer';

  @override
  String get deleteReasonFoundAlternative => 'Bruker noe annet';

  @override
  String get deleteReasonTakingBreak => 'Tar bare en pause';

  @override
  String get deleteReasonOther => 'Annet';

  @override
  String get deletePauseInsteadTitle => 'Sette Omi på pause i stedet?';

  @override
  String get deletePauseInsteadSubtitle => 'Stopp opptaket og behold alt. Kom tilbake når som helst.';

  @override
  String get deletePauseRecordingLine => 'Opptaket stopper. Ingenting nytt tas opp mens du er borte.';

  @override
  String get deletePauseKeepLine => 'Minnene, samtalene og appene dine beholdes akkurat som de er.';

  @override
  String get deletePauseReturnLine =>
      'Du forblir pålogget. Gjenoppta opptaket når som helst. Abonnementet ditt fortsetter uendret.';

  @override
  String get pauseOmiButton => 'Sett Omi på pause';

  @override
  String get continueDeletingButton => 'Fortsett slettingen';

  @override
  String get deleteFlowFeedbackTitle => 'Fortell oss mer';

  @override
  String get deleteFlowFeedbackSubtitle => 'Hva ville fått Omi til å fungere for deg?';

  @override
  String get deleteFlowFeedbackHint => 'Valgfritt — tankene dine hjelper oss å bygge et bedre produkt.';

  @override
  String get deleteFlowConfirmTitle => 'Slette kontoen din?';

  @override
  String get deleteFlowConfirmSubtitle => 'Dette kan ikke angres, heller ikke av kundestøtte.';

  @override
  String get deleteConsequenceSubscription => 'Aktive abonnementer vil bli kansellert.';

  @override
  String get deleteConsequenceNoRecovery => 'Kontoen din kan ikke gjenopprettes — ikke engang av kundestøtte.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak behandles fortsatt. Hvis du sletter nå, mister du dem.',
      one: '1 opptak behandles fortsatt. Hvis du sletter nå, mister du det.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Logg på igjen innen $days dager for å gjenopprette kontoen din.',
      one: 'Logg på igjen innen 1 dag for å gjenopprette kontoen din.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Skriv DELETE for å bekrefte';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Slett kontoen permanent';

  @override
  String get keepMyAccount => 'Behold kontoen min';

  @override
  String get deleteAccountFailed => 'Kunne ikke slette kontoen din. Prøv igjen.';

  @override
  String get planUpdate => 'Planoppdatering';

  @override
  String get upgradeYourPlan => 'Oppgrader planen din';

  @override
  String get youAreOnAPaidPlan => 'Du er på en betalt plan.';

  @override
  String get chatTitle => 'Chat';

  @override
  String get chatMessages => 'meldinger';

  @override
  String get unlimitedChatThisMonth => 'Ubegrenset antall chatmeldinger denne måneden';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used av $limit beregningsbudsjett brukt';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used av $limit meldinger brukt denne måneden';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit brukt';
  }

  @override
  String get chatLimitReachedUpgrade => 'Chatgrense nådd. Oppgrader for flere meldinger.';

  @override
  String get chatLimitReachedTitle => 'Chatgrense nådd';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Du har brukt $used av dine $limitDisplay på $plan-planen.';
  }

  @override
  String resetsInDays(int count) {
    return 'Tilbakestilles om $count dager';
  }

  @override
  String resetsInHours(int count) {
    return 'Tilbakestilles om $count timer';
  }

  @override
  String get resetsSoon => 'Tilbakestilles snart';

  @override
  String get upgradePlan => 'Oppgrader plan';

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
  String get currentPlan => 'Nåværende';

  @override
  String neoSubtitle(int count) {
    return '$count spørsmål per måned';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count spørsmål per måned';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Chat: $used / $limit brukt denne måneden';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Chat: $used brukt denne måneden';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Chat: $used / $limit meldinger denne måneden';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Chat: $used meldinger denne måneden';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Du har nådd din månedlige grense. Oppgrader for å fortsette å chatte med Omi uten begrensninger.';

  @override
  String get voiceResponseAudio => 'Les Omis svar høyt';

  @override
  String get voiceResponseMode => 'Stemmesvar';

  @override
  String get voiceResponseModeTitle => 'Når svar skal leses';

  @override
  String get voiceResponseOff => 'Av';

  @override
  String get voiceResponseHeadphonesOnly => 'Bare hodetelefoner';

  @override
  String get voiceResponseAlways => 'Alltid';

  @override
  String get agreeAndContinue => 'Godta og fortsett';

  @override
  String get startVoiceRecording => 'Start stemmeopptak';

  @override
  String get startCallRecording => 'Start samtaleopptak';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Stemmemodus';

  @override
  String get quickActionAskOmi => 'Spør Omi om hva som helst';

  @override
  String get record => 'Ta opp';

  @override
  String get stop => 'Stopp';

  @override
  String get recordWithPhoneMic => 'Ta opp med telefonmikrofon';

  @override
  String get recordWithPhoneMicSubtitle => 'Ta opp og transkriber med mikrofonen på denne telefonen';

  @override
  String get phoneCall => 'Telefonsamtale';

  @override
  String get phoneCallSubtitle => 'Ta opp en samtale med direkte transkripsjon';

  @override
  String get searchActionItems => 'Søk i oppgaver';

  @override
  String get selectActionItems => 'Velg flere';

  @override
  String chooseExportDestination(int count) {
    return 'Eksporter $count element(er) til…';
  }

  @override
  String get bulkExportInProgress => 'Eksporterer…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Eksporterte $count til $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Eksporterte $success av $total til $platform';
  }

  @override
  String get showCompletedTasks => 'Vis fullførte';

  @override
  String get hideCompletedTasks => 'Skjul fullførte';

  @override
  String get selectAllTasksMenu => 'Velg alle';

  @override
  String get connectTaskAppToExport => 'Koble til en oppgaveapp i Innstillinger for å eksportere';

  @override
  String get connectAction => 'Koble til';

  @override
  String get deselectAllTasksMenu => 'Fjern alle valg';

  @override
  String get bulkExportAlreadyExported => 'Alle valgte oppgaver er allerede eksportert';

  @override
  String get bulkDeleteFailed => 'Kunne ikke slette oppgavene. Prøv igjen.';

  @override
  String get deleteRecap => 'Slett oppsummering';

  @override
  String get deleteRecapConfirmTitle => 'Slette denne oppsummeringen?';

  @override
  String get deleteRecapConfirmBody =>
      'Oppsummeringen fjernes permanent. De opprinnelige samtalene fra den dagen påvirkes ikke.';

  @override
  String get deleteRecapAction => 'Slett';

  @override
  String get recapDeletedSnackbar => 'Oppsummering slettet';

  @override
  String get recapDeleteFailed => 'Kunne ikke slette oppsummeringen. Prøv igjen senere.';

  @override
  String get syncStatusBackedUp => 'Sikkerhetskopiert';

  @override
  String get syncStatusBackingUp => 'Synkroniserer…';

  @override
  String get syncStatusWaiting => 'Venter på synkronisering';

  @override
  String get syncStatusAutoUploadOff => 'Automatisk opplasting er av';

  @override
  String get autoUploadOffCustomStt =>
      'Automatisk opplasting er av fordi du bruker din egen transkripsjonsleverandør. «Synkroniser» sender disse opptakene til Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Automatisk opplasting er av fordi «Automatisk synkronisering» er slått av. «Synkroniser» sender disse opptakene til Omi.';

  @override
  String get syncStatusRetrying => 'Kunne ikke behandles — prøver igjen';

  @override
  String get syncStatusFailed => 'Opplasting mislyktes';

  @override
  String get syncStatusFileUnavailable => 'Filen er utilgjengelig';

  @override
  String get noRecordingsYet => 'Ingen opptak ennå';

  @override
  String get syncInProgress => 'Synkronisering pågår';

  @override
  String get syncStatusUploaded => 'Lastet opp · behandles på Omi';

  @override
  String get deleteWhileProcessingTitle => 'Behandles fortsatt';

  @override
  String get deleteWhileProcessingMessage =>
      'Dette opptaket er allerede lastet opp, og Omi behandler det. Sletting her fjerner kopien på telefonen. Hvis behandlingen mislykkes, kan ikke Omi prøve på nytt fra denne telefonen.';

  @override
  String get syncCardAllBackedUp => 'Alle opptak synkronisert';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak klare for synkronisering',
      one: '1 opptak klart for synkronisering',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Behandler i Omi…';

  @override
  String get syncCardWaitingInternet => 'Venter på internett';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak krever oppmerksomhet',
      one: '1 opptak krever oppmerksomhet',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Opptak overføres fra enheten din til denne telefonen og lagres lokalt, og lastes deretter opp til Omis server, der de transkriberes og blir til samtaler.';

  @override
  String get syncStepUpload => 'Synkroniser';

  @override
  String get syncStepUploadDesc => 'Opptaket ditt sendes til Omis server';

  @override
  String get syncStepProcess => 'Transkriber';

  @override
  String get syncStepProcessDesc => 'Omi gjør lyden til en samtale';

  @override
  String get syncStepBackedUp => 'Samtalen er klar';

  @override
  String get syncStepBackedUpDesc => 'Du finner den under Samtaler';

  @override
  String get syncFailureFootnote =>
      'Hvis behandlingen mislykkes, prøves opptaket automatisk på nytt ved neste synkronisering.';

  @override
  String get syncStatusConversationCreated => 'Samtale opprettet';

  @override
  String get syncCardUploadingTitle => 'Laster opp til Omi';

  @override
  String get syncCardDownloadingTitle => 'Laster ned fra enheten din';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'På enheten din';

  @override
  String get syncStatusDownloadingFromDevice => 'Laster ned fra enheten din';

  @override
  String get noSyncedRecordingsYet => 'Ingen synkroniserte opptak ennå';

  @override
  String get morePaymentMethodsComingSoon => 'Flere betalingsmåter kommer snart';

  @override
  String get syncProcessingBackgroundHint => 'Dette fortsetter i bakgrunnen — du kan forlate denne skjermen.';

  @override
  String get syncCardRateLimited => 'Grensen for rimelig bruk er nådd — synkroniseringen fortsetter automatisk';

  @override
  String get syncCardThrottlePaused => 'Synkronisering er satt kort på pause — den fortsetter automatisk';

  @override
  String get syncCardBackendBusy => 'Opplastinger er satt på pause inntil videre';

  @override
  String get syncCardPausedOnPhone => 'Lyden din er lagret på denne telefonen.';

  @override
  String get unableToDetermineFirmwareVersion => 'Kan ikke bestemme gjeldende fastvareversjon';

  @override
  String get applyCodeToCurrentPlan => 'Bruk på nåværende abonnement';

  @override
  String get monthlyProCodeOnly => 'Denne koden gjelder månedsabonnementet på Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Koden er brukt på ditt nåværende abonnement.',
        'refused': 'Koden kan ikke brukes. Sjekk koden og abonnementet som kreves.',
        'conflict': 'Koden er allerede brukt, eller abonnementet ditt har allerede rabatt.',
        'rateLimited': 'For mange forsøk. Vent og prøv igjen senere.',
        'other': 'Koden kunne ikke brukes. Prøv igjen.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Kampanjekode';

  @override
  String get enterPromoCode => 'Skriv inn kampanjekode';

  @override
  String get invalidPromotionCode => 'Ugyldig kampanjekode.';

  @override
  String get backgroundModeTitle => 'Bakgrunnsmodus';

  @override
  String get backgroundModeDescription => 'Hold Omi-en din i opptak selv når appen er helt lukket.';

  @override
  String get backgroundModeUnavailable =>
      'Bakgrunnsmodus er ikke tilgjengelig fordi ingen kompatibel enhet er tilkoblet. Koble til en Omi-, OpenGlass- eller Friend Pendant-enhet for å bruke denne funksjonen.';

  @override
  String get regenerateRecap => 'Generer sammendrag på nytt';

  @override
  String get recapRegeneratedSnackbar => 'Sammendrag generert på nytt';

  @override
  String get recapRegenerateFailed => 'Kunne ikke generere sammendraget på nytt. Prøv igjen senere.';

  @override
  String get recapRegenerateCooldown => 'Vent noen sekunder før du genererer på nytt.';

  @override
  String get recapRegenerateNoConversations => 'Ingen samtaler å oppsummere for denne dagen.';

  @override
  String get syncCustomSttWarningTitle => 'Synkronisering bruker Omi-transkripsjon';

  @override
  String get syncCustomSttWarningMessage =>
      'Du bruker din egen transkripsjonsleverandør. Synkronisering av disse opptakene transkriberer dem på Omis servere, og de teller mot transkripsjonsgrensen i abonnementet ditt.';

  @override
  String get transcribeLaterTitle => 'Transkriber senere';

  @override
  String get transcribeLaterDescription =>
      'Ta opp nå, transkriber når du vil. Frem til da blir lyden på telefonen din.';

  @override
  String get transcribeLaterNote =>
      'Fungerer med telefonens mikrofon samt Omi- og Limitless-enheter. Lyden blir værende på telefonen til du velger å laste den opp.';

  @override
  String get transcribeLaterStorageFull =>
      'Telefonen har lite lagringsplass, så opptaket er satt på pause. Frigjør plass eller last opp opptakene dine, så fortsetter det automatisk.';

  @override
  String get recordingMode => 'Opptaksmodus';

  @override
  String get captureModeLater => 'Senere';

  @override
  String get captureModeLiveDescription => 'Transkriber i sanntid mens du snakker.';

  @override
  String get captureModeLaterDescription => 'Lagre lyden nå og transkriber når du vil.';

  @override
  String get unmute => 'Slå på lyd';

  @override
  String get newRecording => 'Nytt opptak';

  @override
  String get transcribeLaterPaused => 'På pause – lyd tas ikke opp';

  @override
  String get memoryThisDevice => 'Denne enheten';

  @override
  String get memoryThisIphone => 'Denne iPhone';

  @override
  String get memoryThisPhone => 'Denne telefonen';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Slik bruker du Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Still Omi et spørsmål';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Trykk på knappen én gang, still spørsmålet ditt, og trykk igjen når du er ferdig';

  @override
  String get deviceOnboardingProcessingQuestion => 'Tenker…';

  @override
  String get deviceOnboardingListening => 'Lytter…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Slå av';

  @override
  String get deviceOnboardingTurnOnTitle => 'Slå på';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Hold knappen inne i 3 sekunder';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Trykk på knappen for å slå den på igjen';

  @override
  String get deviceOnboardingHoldButtonHint => 'Hold knappen godt inne til lyset slukker';

  @override
  String get deviceOnboardingStatusConnected => 'Tilkoblet';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Tilkoblet!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Frakoblet';

  @override
  String get deviceOnboardingStatusTurningOff => 'Slår av…';

  @override
  String get deviceRecordingAfterSetup => 'Trykk to ganger på Omi etter oppsettet for å starte opptaket.';

  @override
  String get deviceRecordingAutomatic => 'Alltid på';

  @override
  String get deviceRecordingAutomaticHint => 'Omi tar opp automatisk.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Vi klarte ikke å bekrefte om Omi tar opp. Sjekk tilkoblingen din, og prøv igjen.';

  @override
  String get deviceRecordingChoiceTitle => 'Når skal Omi ta opp?';

  @override
  String get deviceRecordingOnDemand => 'Ved behov';

  @override
  String get deviceRecordingOnDemandHint =>
      'Når telefonen er tilkoblet, trykker du to ganger på Omi-knappen for å starte eller sette opptaket på pause.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Tilpass dobbelttrykk';

  @override
  String get deviceOnboardingEndConversation => 'Avslutt samtale';

  @override
  String get deviceOnboardingEndConversationDesc => 'Lagrer samtalen og starter en ny';

  @override
  String get deviceOnboardingMuteUnmute => 'Demp / opphev demping';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Slå mikrofonen av eller på';

  @override
  String get deviceOnboardingStarConversation => 'Stjernemerk pågående samtale';

  @override
  String get deviceOnboardingStarConversationDesc => 'Merk samtalen som viktig';

  @override
  String get deviceOnboardingSingleTapHint => 'Det var ett enkelt trykk – prøv å trykke to ganger raskt!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Prøv nå! Dobbelttrykk på Omi';

  @override
  String get deviceOnboardingContinue => 'Fortsett';

  @override
  String get deviceOnboardingFinish => 'Fullfør';

  @override
  String get deviceOnboardingIntroTitle => 'Bli kjent med din Omi';

  @override
  String get deviceOnboardingIntroSubtitle => 'En rask, praktisk gjennomgang.';

  @override
  String get deviceOnboardingIntroDuration => 'Ca. 2 minutter';

  @override
  String quoteJumpToTime(String duration) {
    return 'Gå til $duration';
  }

  @override
  String get quoteShowSources => 'Vis kilder';

  @override
  String get jumpToLatestMessage => 'Gå til nyeste melding';

  @override
  String get latest => 'Nyeste';

  @override
  String get flashFirmware => 'Flash fastvare';

  @override
  String get pendantRecordingTitle => 'Tar opp på anhenget';

  @override
  String get pendantRecordingNote =>
      'Anhenget ditt tar opp på egen hånd. Opptak synkroniseres til telefonen mens appen er åpen.';

  @override
  String get pendantSyncingRecordings => 'Synkroniserer opptak fra anhenget ditt…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes min lagret';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Lagringsplassen på anhenget er nesten full — hold appen åpen for å synkronisere.';

  @override
  String get connectRayBanMeta => 'Koble til Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Bruk Ray-Ban Meta-brillene dine som Omi-opptaksenhet for samtaler og visuell kontekst. Omi åpner Meta AI-appen for å koble til brillene dine.';

  @override
  String get raybanMetaOpenMetaAI => 'Koble til via Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Fullfør tilkoblingen i Meta AI-appen, og kom deretter tilbake hit.';

  @override
  String get raybanMetaCheckAgain => 'Sjekk på nytt';

  @override
  String get raybanMetaAllowCamera => 'Tillat kamera på brillene';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi bruker kameraet på brillene dine til å legge til bilder i samtalene dine. Du kan hoppe over dette og bare bruke lyd.';

  @override
  String get raybanMetaSkipForNow => 'Hopp over for nå';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta kun lyd-modus';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Denne versjonen av Omi kan bruke mikrofonen på brillene dine via Bluetooth. Bildeopptak krever Meta-utviklerversjonen av Omi.';

  @override
  String get raybanMetaMusicPauseNote =>
      'Musikk på telefonen din settes på pause mens mikrofonen på brillene er i bruk.';

  @override
  String get raybanMetaContinue => 'Fortsett';

  @override
  String get raybanMetaCapturePhoto => 'Ta bilde';

  @override
  String get raybanMetaPhotoRequested => 'Bilde forespurt — det vises i samtalen din.';

  @override
  String get raybanMetaMicrophoneReady => 'Mikrofon klar';

  @override
  String get raybanMetaImageCaptureReady => 'Bildeopptak klart';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Utilgjengelig i kun lyd-modus';

  @override
  String get raybanMetaCamera => 'Kamera';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Feil ved tilkobling til Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Enhetslagring';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% fullt';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used av $total brukt';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free ledig';
  }

  @override
  String get deviceStorageNearlyFull => 'Enheten er nesten full — synkroniser for å frigjøre plass.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Ingen tilkobling – tar opp lokalt. Det blir transkribert når du er tilkoblet igjen.';

  @override
  String get dataEncryptedBanner =>
      'Dataene dine er som standard sikret med sterk kryptering, og du bestemmer hvordan de lagres og brukes.';

  @override
  String get sttModelAccuracy => 'Nøyaktighet';

  @override
  String get whisperModelSizeBase => 'Basis';

  @override
  String get cloudTranscription => 'Skytranskribering';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Slett modell';

  @override
  String get deleteOnDeviceModelConfirm => 'Slette denne modellen?';

  @override
  String get onDeviceModelDownloaded => 'Lastet ned';

  @override
  String get sttModelFaster => 'Raskere';

  @override
  String get sttFilterAuto => 'Automatisk';

  @override
  String get sttModelHigher => 'Høyere';

  @override
  String get whisperModelSizeLarge => 'Stor';

  @override
  String get sttModelLower => 'Lavere';

  @override
  String get whisperModelSizeMedium => 'Medium';

  @override
  String get onDeviceModelDeleted => 'Modellen er slettet';

  @override
  String get onDeviceModelDownloadFailed => 'Nedlasting av modell mislyktes';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Kunne ikke laste ned Whisper-modellen. Prøv igjen.';

  @override
  String get onDeviceModelDownloadSuccess => 'Modellen er lastet ned';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Whisper-modellen ble lastet ned';

  @override
  String get onDeviceModelSize => 'Modellstørrelse';

  @override
  String get sttNone => 'Ingen';

  @override
  String get onDeviceTranscription => 'Transkribering på enheten';

  @override
  String get onDeviceTranscriptionDesc => 'Transkribering behandles lokalt på enheten din';

  @override
  String get sttModelSlower => 'Tregere';

  @override
  String get whisperModelSizeSmall => 'Liten';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Tale-til-tekst-leverandør';

  @override
  String get speechToTextProviderDesc => 'Velg tjenesten som brukes til transkribering';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Hastighet';

  @override
  String get whisperModelSizeTiny => 'Veldig liten';

  @override
  String get transcriptionLanguage => 'Transkriberingsspråk';

  @override
  String get transcriptionLanguageDesc => 'Velg språk for taletranskribering';

  @override
  String get whisperModel => 'Whisper-modell';

  @override
  String get whisperModelDesc => 'Velg modell for transkribering på enheten';

  @override
  String get downgradeToFreemiumTitle => 'Nedgradere til gratisplanen?';

  @override
  String get downgradeLimitationsHeading => 'Du vil oppleve disse begrensningene:';

  @override
  String get downgradeLimitBattery => '7x høyere batteriforbruk';

  @override
  String get downgradeLimitQuality => '30 % dårligere transkriberingskvalitet';

  @override
  String get downgradeLimitDelay => '5–7 sekunders forsinkelse';

  @override
  String get downgradeLimitSpeakers => 'Kan ikke identifisere talere';

  @override
  String get downgradeAnyway => 'Nedgrader likevel';

  @override
  String get googleCalendarNotConnected => 'Google-kalender ikke tilkoblet';

  @override
  String get googleCalendarConnectPrompt =>
      'Koble til Google-kalenderen din for å knytte samtaler til kalenderhendelser.';

  @override
  String linkedToEvent(String title) {
    return 'Koblet til «$title»';
  }

  @override
  String get failedToLinkCalendarEvent => 'Kunne ikke koble til kalenderhendelsen';

  @override
  String get thanksForYourFeedback => 'Takk for tilbakemeldingen!';

  @override
  String get copyMessage => 'Kopier melding';

  @override
  String get searchSettings => 'Søk i innstillinger';

  @override
  String get errorLoadingAudio => 'Kunne ikke laste inn lyden';

  @override
  String get rayBanMetaMicPickerTitle => 'Velg Ray-Ban Meta-mikrofonen';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Velg Bluetooth-mikrofonen til brillene. Musikken settes på pause mens Omi bruker den.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Fant ingen Bluetooth-mikrofoner. Koble til brillene i iPhone-innstillingene, og prøv igjen.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth-mikrofonene kunne ikke lastes inn. Kontroller at Bluetooth er på, og prøv igjen.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Kunne ikke koble til mikrofonen. Sørg for at den er tilkoblet i iPhone-innstillingene.';

  @override
  String get syncStatusTooOld => 'For gammel til å synkroniseres — Omi kan ikke ta imot den';

  @override
  String get planSheetChooseYourPlan => 'Velg planen som passer deg.';

  @override
  String get availableOnMacMobileWeb => 'Tilgjengelig på Mac, mobil og nett';

  @override
  String get popularBadge => 'POPULÆR';

  @override
  String get worksOnDesktop => 'Fungerer på datamaskin';

  @override
  String get noDesktopAccess => 'Fungerer ikke på datamaskin';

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
  String get freemiumLimitsIntro =>
      'Omi er gratis, men gratisversjonen har begrensninger som påvirker opplevelsen din:';

  @override
  String get downgradeLimitDelayNotRealTime => '5–7 sekunders forsinkelse (ikke sanntid)';

  @override
  String get downgradeToFreemiumAction => 'Bytt til gratisversjonen';

  @override
  String get getFreeUnlimitedAccess => 'Få Omi Pro gratis';

  @override
  String get shareDataForTraining => 'Del data til trening';

  @override
  String get yourRequestUnderReview => 'Forespørselen din er til vurdering';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Uppdatering krävs';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Installera den senaste Omi-appen för att fortsätta efter kontomigreringen.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Migrering pågår';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Ditt konto migreras. Produktfunktioner pausas tills migreringen är klar.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Ditt konto är under underhåll efter en migreringsåterställning. Nyare data kan vara isolerad.';

  @override
  String get accountCutoverOpenStore => 'Öppna butik';

  @override
  String chatScopeAbout(String title) {
    return 'Om: $title';
  }

  @override
  String get askAboutThisConversation => 'Spør om dette';

  @override
  String get sendRawAudioToOmi => 'Send rå lyd til Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Hvis du slår av dette, sendes det ikke lenger en kopi av lyden i sanntid sammen med transkripsjonen fra leverandøren din. Talespørsmål og andre funksjoner kan fortsatt sende lyd til Omi.';

  @override
  String get findDevice => 'Finn';

  @override
  String get diagnosticsShareFailed => 'Kunne ikke dele diagnostikken. Prøv igjen.';

  @override
  String get appDisabledTitle => 'Denne appen er deaktivert og kan ikke installeres.';

  @override
  String get appDisabledWebhookFailures => 'Endepunktet feilet 72 timer på rad, så leveringene ble stoppet.';

  @override
  String get appDisabledGeneric => 'Den ble deaktivert av Omi.';

  @override
  String get appDisabledOwnerHint => 'Fiks endepunktet først — reaktivering sjekker hver konfigurerte URL på nytt.';

  @override
  String get appReEnable => 'Reaktiver';

  @override
  String get appReEnableFailedTitle => 'Kunne ikke reaktivere';

  @override
  String get appReEnableFailedBody => 'Denne appen kunne ikke reaktiveres. Prøv igjen.';

  @override
  String appDisabledOn(String date) {
    return 'Deaktivert $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Siste feil: $error.';
  }

  @override
  String get prerecordedTranscript => 'Forhåndsinnspilt';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant tar fortsatt opp, så den lagrede lyden kan ikke overføres. Trykk på knappen på Pendant for å stoppe opptaket, og synkroniser på nytt.';

  @override
  String get pendantFullSyncBlocked =>
      'Lagringen på Pendant er full, og den er fortsatt i opptaksmodus, så den lagrede lyden kan ikke overføres. Trykk på knappen på Pendant for å stoppe opptaket, og synkroniser på nytt.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Stemmeprofil for $name';
  }

  @override
  String get play => 'Spill av';

  @override
  String get redo => 'Ta opp på nytt';

  @override
  String get answerWithYourVoice => 'Svar med stemmen din:';

  @override
  String get speechProfileTopicLocation => 'Hvor bor du?';

  @override
  String get speechProfileTopicWork => 'Hva jobber du med?';

  @override
  String get speechProfileTopicGoal => 'Hva er ditt langsiktige mål?';

  @override
  String get transcriptionNoAudio => 'Transkripsjon mottar ikke lyd';

  @override
  String get tapPlusToStartRecording => 'Trykk på opptaksknappen for å starte opptaket';

  @override
  String get chatBlockTask => 'Oppgave';

  @override
  String get chatBlockGoal => 'Mål';

  @override
  String get chatBlockConversation => 'Samtale';

  @override
  String get chatBlockMemory => 'Minne';

  @override
  String get chatBlockPerson => 'Person';

  @override
  String get chatBlockUndone => 'Angret';

  @override
  String get chatBlockUndoFailed => 'Kunne ikke angre endringen';

  @override
  String get chatBlockQuestion => 'Spørsmål';

  @override
  String get chatBlockOpenInGoals => 'Åpne i Mål';

  @override
  String get chatBlockOpenConversation => 'Åpne samtale';

  @override
  String get chatBlockOpenInMemories => 'Åpne i Minner';

  @override
  String get chatBlockUnavailable => 'Ikke lenger tilgjengelig';

  @override
  String get chatBlockRecommendedNextSteps => 'Anbefalte neste trinn';

  @override
  String get couldNotLoadMemories => 'Kunne ikke laste minner';

  @override
  String get couldNotLoadKnowledgeGraph => 'Kunne ikke laste kunnskapsgrafen';

  @override
  String get speechToTextUnavailableDesc =>
      'Tale til tekst er ikke tilgjengelig akkurat nå. Kontroller internettforbindelsen og enhetens innstillinger for talegjenkjenning, og prøv igjen.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Så Omi vet hvilken stemme som er din — snakk om hva som helst i omtrent 5 sekunder.';

  @override
  String get home => 'Hjem';

  @override
  String get failedToUpdateBaselineStatus => 'Kunne ikke oppdatere dette minnet. Prøv igjen.';

  @override
  String get unstarConversation => 'Fjern stjerne fra samtale';

  @override
  String get moreOptions => 'Flere alternativer';

  @override
  String get filterByDate => 'Filtrer etter dato';

  @override
  String get memoryGraph => 'Minnegraf';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Stemmen er klar for gjenkjenning',
        'saved_sample_awaiting_embedding': 'Prøve lagret, stemmebehandling gjenstår',
        'not_learned': 'Stemmen er ikke lært',
        'other': 'Stemmestatus ukjent',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Merk også senere tale fra denne taleren';

  @override
  String get updateSummaryWithNewNames => 'Oppdater sammendraget med de nye navnene';

  @override
  String get syncStatusUnsupportedAudio => 'Lyden kunne ikke leses — kan ikke synkroniseres';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Hva kan du gjøre for meg?',
        'goal': 'Hjelp meg med å sette et mål',
        'activity': 'Oppsummer mine siste aktiviteter',
        'improve': 'Hvordan kan jeg bli bedre?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Neste uke';

  @override
  String get clearSearch => 'Tøm søk';

  @override
  String get filterBySpeaker => 'Filtrer etter taler';

  @override
  String get notNow => 'Ikke nå';

  @override
  String get discard => 'Forkast';

  @override
  String get keepEditing => 'Fortsett redigering';

  @override
  String get discardChangesTitle => 'Forkaste endringer?';

  @override
  String get discardChangesMessage => 'Endringer som ikke er lagret, går tapt.';

  @override
  String get pause => 'Pause';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Slette $count samtaler?',
      one: 'Slette 1 samtale?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Tilknyttede oppgaver, lydopptak og minner slettes også. Minner du har skrevet eller redigert, beholdes.';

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
  String get failedToMoveConversations => 'Kunne ikke flytte samtalene';

  @override
  String discardedConversationTitle(String duration) {
    return 'Forkastet · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Samtaler du tar opp vises her. Trykk på opptaksknappen på Hjem for å ta opp den første.';

  @override
  String get conversationMap => 'Samtalekart';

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
      other: '$count oppgaver',
      one: '1 oppgave',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => '10 sekunder tilbake';

  @override
  String get skipForward10Seconds => '10 sekunder frem';

  @override
  String get failedToShareRecap => 'Kunne ikke dele sammendraget';

  @override
  String get captureOfflineBuffering => 'Frakoblet, bufrer';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Frakoblet, bufrer · $minutes min';
  }

  @override
  String get memoryDetailsTitle => 'Minne';

  @override
  String get editMemoryTitle => 'Rediger minne';

  @override
  String get newMemoryTitle => 'Nytt minne';

  @override
  String get memoryReadOnlyHint => 'Dette minnet er lagret som historikk og kan ikke redigeres.';

  @override
  String get openConversation => 'Åpne samtale';

  @override
  String get memoryGraphTitle => 'Minnegraf';

  @override
  String get memoryReviewTitle => 'Dette lærte jeg i dag';

  @override
  String get memoryReviewRight => 'Riktig';

  @override
  String get memoryReviewWrong => 'Feil';

  @override
  String get memoryReviewFix => 'Rett';

  @override
  String get memoryReviewConfirmed => 'Bekreftet.';

  @override
  String get memoryReviewDropped => 'Fjernet fra minnene dine.';

  @override
  String get memoryReviewUpdated => 'Oppdatert.';

  @override
  String get memoryReviewSaveFailed => 'Kunne ikke lagre, prøv igjen';

  @override
  String get indentTask => 'Rykk inn';

  @override
  String get outdentTask => 'Rykk ut';

  @override
  String get goalDeleted => 'Mål slettet';

  @override
  String get sharedTasksAcceptFailed =>
      'Kunne ikke godta disse oppgavene. Du har kanskje allerede godtatt denne delingen.';

  @override
  String get pausePlayback => 'Pause';

  @override
  String get deleteSample => 'Slett prøve';

  @override
  String get deletePersonTitle => 'Slette person?';

  @override
  String get deletePersonLabel => 'Slett person';

  @override
  String get noPeopleYet => 'Ingen personer ennå';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Slette $count oppgaver?',
      one: 'Slette 1 oppgave?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count oppgaver',
      one: '1 oppgave',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Du har $count uferdige oppgaver',
      one: 'Du har 1 uferdig oppgave',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'La til $count oppgaver i listen din',
      one: 'La til 1 oppgave i listen din',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Legg til $count oppgaver',
      one: 'Legg til 1 oppgave',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count oppgaver',
      one: '1 oppgave',
    );
    return '$name delte $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Eksportert til $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Frist $date';
  }

  @override
  String get linkEvent => 'Koble til hendelse';

  @override
  String get noCalendarEventsNearby => 'Fant ingen kalenderhendelser rundt dette tidspunktet.';

  @override
  String get suggestedEvent => 'Foreslått';

  @override
  String get openInGoogleCalendar => 'Åpne i Google Kalender';

  @override
  String get shareWithAttendees => 'Del med deltakere';

  @override
  String get unlinkCalendarEvent => 'Fjern kobling til hendelse';

  @override
  String meetingNotesSubject(String title) {
    return 'Notater: $title';
  }

  @override
  String get previousResult => 'Forrige resultat';

  @override
  String get nextResult => 'Neste resultat';

  @override
  String get playFromHere => 'Spill av herfra';

  @override
  String get shareConversationQuestion => 'Dele samtalen?';

  @override
  String get conversationTasksEmptyMessage => 'Oppgaver fra denne samtalen vises her.';

  @override
  String get noPendingTasks => 'Ingen ventende oppgaver';

  @override
  String nCompleted(int count) {
    return '$count fullført';
  }

  @override
  String get identifySpeaker => 'Identifiser taler';

  @override
  String get couldNotLoadCheckout => 'Kunne ikke laste inn betalingssiden. Sjekk tilkoblingen og prøv igjen.';

  @override
  String get phoneFreeCallLimitReached =>
      'Den månedlige grensen for gratis samtaler er nådd. Den tilbakestilles neste måned.';

  @override
  String get couldNotLoadImportHistory => 'Kunne ikke laste inn importhistorikken';

  @override
  String get phoneCallButton => 'Ring';

  @override
  String get searchContacts => 'Søk i kontakter';

  @override
  String get phoneContactsAccessTitle => 'Tillat tilgang til kontakter';

  @override
  String get phoneSelectCountryTitle => 'Velg land';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Ingen bekreftede numre';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Bekreft nummeret ditt for å ringe via Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Kunne ikke slette dette nummeret';

  @override
  String get forgetDeviceConfirmTitle => 'Glemme enheten?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi slutter å koble til denne enheten.';

  @override
  String get deviceForgottenMessage => 'Enheten er glemt';

  @override
  String get unpairDeviceConfirmTitle => 'Oppheve paring av enheten?';

  @override
  String get rollBack => 'Rull tilbake';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Omi-enhetsdiagnostikk';

  @override
  String get diagnosticsFailBadge => 'Mislyktes';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'koblet til igjen etter $duration';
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
  String get sttLanguageFollowsPrimary => 'Følger primærspråket ditt';

  @override
  String get creatorPayouts => 'Utbetalinger til skapere';

  @override
  String get sttLanguageOverride => 'Overstyr';

  @override
  String get sttUsePrimaryLanguage => 'Bruk primærspråk';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Denne leverandøren støtter ikke $language, så den bruker $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Oppdaget RAM: $ram GB. Anbefalt minimum: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Oppdaget modell: $model (eldre enn iPhone XS). Gjenkjenning på enheten kan være tregere.';
  }

  @override
  String get copyLogs => 'Kopier logger';

  @override
  String get openProviderDocs => 'Åpne dokumentasjon';

  @override
  String get getApiKey => 'Hent API-nøkkel';

  @override
  String get showApiKey => 'Vis API-nøkkel';

  @override
  String get hideApiKey => 'Skjul API-nøkkel';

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
    return '$remaining av $limit gratis samtaler igjen denne måneden';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return '$remaining av $limit gratis samtaler igjen denne måneden · opptil $minutes min hver';
  }

  @override
  String get appCreators => 'Appskapere';

  @override
  String get homeScreen => 'Startskjerm';

  @override
  String get phoneCalls => 'Telefonsamtaler';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Hopper over stille lyder før transkripsjon for å redusere kostnadene.';

  @override
  String get flashCustomFirmware => 'Installer egendefinert fastvare';

  @override
  String get flashCustomFirmwareDescription => 'Installer egne fastvarebygg';

  @override
  String get selectFirmwareZip => 'Velg ZIP-fil med fastvare';

  @override
  String get customFirmwareWarning =>
      'Egendefinert fastvare kan gjøre enheten ubrukelig. Sørg for at dette er et gyldig Omi-fastvarebygg, og ikke koble fra under oppdateringen.';

  @override
  String get firmwareFlashed => 'Fastvare installert';

  @override
  String get deviceWillRestart => 'Enheten starter på nytt.';

  @override
  String get exportFailedTryAgain => 'Eksporten mislyktes. Prøv igjen.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Enhet: $deviceName';
  }

  @override
  String get keepSubscription => 'Behold abonnementet';

  @override
  String get couldNotLoadPage => 'Kunne ikke laste inn siden. Sjekk tilkoblingen og prøv igjen.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Trinn $current av $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Disse delte oppgavene ble ikke funnet, eller lenken har utløpt.';

  @override
  String get sharedTasksUnknownSender => 'Noen';

  @override
  String get allow => 'Tillat';

  @override
  String get permissionAllowed => 'Tillatt';

  @override
  String get permissionBlockedHint => 'Slått av i Innstillinger. Tillat det der for å bruke dette.';

  @override
  String get useDifferentAccount => 'Bruk en annen konto';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Trinn $current av $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'La Omi kjøre i noen dager. Samtalene, minnene og oppgavene dine begynner å fylles ut.';

  @override
  String get cantFindDeviceHint =>
      'Finner du ikke enheten? Sørg for at den er slått på og nær telefonen, og søk på nytt.';

  @override
  String get scanAgain => 'Søk på nytt';

  @override
  String get howToPair => 'Slik parer du';

  @override
  String get contactSupportAction => 'Kontakt kundestøtte';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName er frakoblet. Trykk på knappen for å vekke den, og prøv igjen.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Batteri $level %';
  }

  @override
  String get updateOmiGlassFirmware => 'Oppdater OmiGlass-fastvare';

  @override
  String get deviceConnecting => 'Kobler til…';

  @override
  String get recordOptionsTip => 'Tips: trykk på pilen på opptaksknappen for å ta opp en telefonsamtale.';

  @override
  String get firmwareUpdateFailedTitle => 'Oppdateringen mislyktes';

  @override
  String get firmwareUpdateFailedMessage =>
      'Oppdateringen ble ikke fullført. Enheten bruker fortsatt nåværende fastvare og er trygg å bruke. Hold den ladet og nær telefonen, og prøv igjen.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Oppdateringen kunne ikke lastes ned, og enheten er ikke endret. Sjekk internettforbindelsen og prøv igjen.';

  @override
  String get firmwareBatteryUnavailable =>
      'Batterinivået er ikke tilgjengelig ennå. Vent et øyeblikk og koble til på nytt hvis det fortsetter.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Batteriet er på $level %. Lad enheten til minst 30 % før du oppdaterer.';
  }

  @override
  String get startUpdate => 'Start oppdatering';

  @override
  String get otaNotSupported => 'Denne fastvaren kan ikke oppdateres over Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Kunne ikke koble til $deviceName. Hold den påslått og i nærheten, og prøv igjen.';
  }

  @override
  String get otaUpdateUnavailable => 'Denne oppdateringen er ikke tilgjengelig nå. Prøv igjen senere.';

  @override
  String get otaStarting => 'Starter oppdatering…';

  @override
  String get otaStartFailed => 'Kunne ikke starte oppdateringen. Sjekk Wi-Fi-navnet og passordet, og prøv igjen.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName starter på nytt med den nye fastvaren.';
  }

  @override
  String get otaUpdateCancelled => 'Oppdateringen er avbrutt';

  @override
  String get cancelUpdate => 'Avbryt oppdatering';

  @override
  String get otaKeepNearby => 'Hold enheten påslått og i nærheten under oppdateringen, og ikke lukk appen.';

  @override
  String get otaWifiConnecting => 'Kobler til Wi-Fi…';

  @override
  String get otaWifiConnected => 'Koblet til Wi-Fi';

  @override
  String get otaWifiFailed => 'Kunne ikke koble til Wi-Fi. Sjekk nettverksnavnet og passordet.';

  @override
  String get otaDownloadFailed => 'Nedlasting av fastvare mislyktes. Sjekk Wi-Fi-tilkoblingen og prøv igjen.';

  @override
  String get otaInstallFailed => 'Installasjonen mislyktes. Enheten bruker fortsatt nåværende fastvare.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName er oppdatert og starter på nytt av seg selv.';
  }

  @override
  String get showPassword => 'Vis passord';

  @override
  String get hidePassword => 'Skjul passord';

  @override
  String get appNotFoundOrRemoved => 'Denne appen er ikke lenger tilgjengelig';

  @override
  String get startupFailedTitle => 'Omi kunne ikke starte';

  @override
  String get startupFailedMessage => 'Noe gikk galt mens Omi startet. Sjekk tilkoblingen din, og prøv deretter igjen.';

  @override
  String get startupFailedConfigMessage =>
      'Denne versjonen av Omi har et konfigurasjonsproblem. Det er ikke et problem med enheten din. Kontakt kundestøtte og inkluder detaljene nedenfor.';

  @override
  String get discardRecordingTitle => 'Forkaste opptaket?';

  @override
  String get discardRecordingMessage =>
      'Stemmeprøven din er ikke lagret ennå. Hvis du forlater nå, blir den forkastet.';

  @override
  String get keepRecording => 'Fortsett opptak';

  @override
  String get view => 'Vis';

  @override
  String appDataAccessTitle(String appName) {
    return 'Gi $appName tilgang?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName mottar samtalene, minnene og opptakene dine på utviklerens server. Omi er ikke ansvarlig for hvordan dataene brukes der.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName er deaktivert';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count vurderinger',
      one: '1 vurdering',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Skjermbilde $index av $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Chat med $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Innstillinger for $appName';
  }

  @override
  String get appOptions => 'Appalternativer';

  @override
  String get cancelSubscriptionKeepAccessMessage =>
      'Du beholder tilgangen til slutten av gjeldende faktureringsperiode.';

  @override
  String get chatSendMessage => 'Send melding';

  @override
  String get chatAddAttachment => 'Legg til vedlegg';

  @override
  String get removeAttachment => 'Fjern vedlegg';

  @override
  String get chatRemoveSelectedText => 'Fjern sitert tekst';

  @override
  String get chatOfflineHint => 'Du er frakoblet. Koble til igjen for å sende meldinger.';

  @override
  String get chatReplyFailed => 'Omi kunne ikke svare. Sjekk tilkoblingen og prøv igjen.';

  @override
  String disableAppNamed(String appName) {
    return 'Deaktiver $appName';
  }

  @override
  String get whatWentWrong => 'Hva gikk galt?';

  @override
  String get selectAReason => 'Velg en årsak';

  @override
  String get submit => 'Send';

  @override
  String get feedbackReasonTooVerbose => 'For ordrikt';

  @override
  String get feedbackReasonIncorrect => 'Feil eller oppdiktet';

  @override
  String get feedbackReasonNotHelpful => 'Ikke nyttig eller irrelevant';

  @override
  String get feedbackReasonIgnoredInstructions => 'Fulgte ikke instruksjonene';

  @override
  String get additionalFeedbackOptional => 'Ytterligere tilbakemelding (valgfritt)';

  @override
  String get helpful => 'Nyttig';

  @override
  String daySummaryForDate(String date) {
    return 'Dagsoppsummering · $date';
  }

  @override
  String get chatStarterYesterday => 'Hva gjorde jeg i går?';

  @override
  String get chatStarterDoDifferently => 'Hva kan jeg gjøre annerledes i dag?';

  @override
  String get chatStarterTeachMe => 'Kan du lære meg noe nytt?';

  @override
  String get thinking => 'Tenker';

  @override
  String get couldNotLoadWhatsNew => 'Kunne ikke laste inn nyhetene';

  @override
  String get githubRepositoryUrl => 'URL til GitHub-repo';

  @override
  String get githubRepositoryUrlHint => 'Lenke til appens kildekode-repo';

  @override
  String get triggerEvents => 'Utløsende hendelser';

  @override
  String get noAppsInCategoryYet => 'Ingen apper i denne kategorien ennå';

  @override
  String get scopes => 'Omfang';

  @override
  String get aiAppGeneratorBannerTitle => 'Lag en app med KI med ett trykk';

  @override
  String get refreshManifest => 'Oppdater manifest';

  @override
  String versionLabel(String version) {
    return 'Versjon $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ brukere';
  }

  @override
  String get discovery => 'Oppdagelse';

  @override
  String get chatBlockShowMore => 'Vis mer';

  @override
  String get chatBlockShowLess => 'Vis mindre';

  @override
  String get triggerEvent => 'Utløserhendelse';

  @override
  String get webhookUrl => 'Webhook-URL';

  @override
  String get appHomeUrl => 'Appens startside-URL';

  @override
  String get authUrl => 'Autentiserings-URL';

  @override
  String get setupCompletedUrl => 'URL for fullført oppsett';

  @override
  String get chatToolsManifestUrl => 'URL til manifest for chatteverktøy';

  @override
  String get invalidWebhookUrlError => 'Skriv inn en gyldig webhook-URL';

  @override
  String get githubRepositoryUrlRequired => 'GitHub-repository-URL er påkrevd';

  @override
  String get removeScreenshot => 'Fjern skjermbilde';

  @override
  String get addScreenshot => 'Legg til skjermbilde';

  @override
  String get aiGenRegenerateIcon => 'Generer ikonet på nytt';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count apper',
      one: '1 app',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Generer beskrivelse';

  @override
  String get selectImageFileTitle => 'Velg en bildefil';

  @override
  String get selectThumbnailImageTitle => 'Velg et miniatyrbilde';

  @override
  String get appIdNotFoundError => 'Fant ikke app-ID';

  @override
  String get manifestRefreshedSuccess => 'Manifest oppdatert';

  @override
  String get manifestRefreshFailed => 'Kunne ikke oppdatere manifest';

  @override
  String get captureRecordingsSheetTitle => 'Opptak av denne samtalen';

  @override
  String get captureRecordingSeparate => 'Skill ut…';

  @override
  String get captureRecordingSeparateTitle => 'Skille ut dette opptaket?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording vises som en egen samtale og grupperes ikke med denne hendelsen igjen.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Skill ut';

  @override
  String get captureRecordingSeparateFailed => 'Kunne ikke skille ut. Prøv igjen.';

  @override
  String get captureRecordingOpenFailed => 'Kunne ikke åpne dette opptaket.';

  @override
  String get captureRecordingViewing => 'Du ser på dette opptaket';

  @override
  String captureRecordedBy(String devices) {
    return 'Tatt opp av $devices';
  }

  @override
  String get captureSourceDesktop => 'Datamaskin';

  @override
  String get renameConversation => 'Gi nytt navn';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak',
      one: '1 opptak',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Anheng';

  @override
  String get conversationDeveloperTools => 'Utviklerverktøy i samtaler';

  @override
  String get conversationDeveloperToolsDescription => 'Vis Kopier samtale-ID og Test ledetekst i samtalens meny';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count andre',
      many: '$count andre',
      few: '$count andre',
      one: '1 annen',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Opptak og transkripsjon';

  @override
  String get notificationsAndDisplay => 'Varsler og visning';

  @override
  String get helpAndAbout => 'Hjelp og om';

  @override
  String get speakerTagPromptTitle => 'Hjelp Omi med å kjenne igjen stemmer';

  @override
  String get speakerTagPromptIsThisYou => 'Var dette deg?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Er dette $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Hvem er dette?';

  @override
  String get speakerTagPromptThatsMe => 'Det er meg';

  @override
  String get speakerTagPromptNotMe => 'Ikke meg';

  @override
  String get speakerTagPromptSomeoneNew => 'En ny person';

  @override
  String get speakerTagPromptDontKnow => 'En jeg ikke kjenner';

  @override
  String get speakerTagPromptNotSure => 'Usikker';

  @override
  String get speakerTagPromptPlayClip => 'Spill av klipp';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Husk stemmene til personer du navngir';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi lagrer en kort stemmeprøve for å kjenne dem igjen neste gang. Du kan endre dette når som helst i Innstillinger.';

  @override
  String get speakerTagPromptThanks => 'Takk! Omi blir flinkere til å kjenne igjen stemmer.';

  @override
  String get speakerTagPromptNameHint => 'Navnet';

  @override
  String get speakerTagPromptClipUnavailable => 'Kunne ikke spille av dette klippet';

  @override
  String get speakerTagPromptAnswerFailed => 'Kunne ikke lagre. Prøv igjen.';

  @override
  String get voiceSettingsAskToTag => 'Be meg om å merke stemmer';

  @override
  String get voiceSettingsAskToTagSubtitle => 'Av og til spør Omi hvem som snakket i de siste samtalene dine';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Når du navngir noen, lagrer Omi en kort stemmeprøve for å kjenne dem igjen neste gang';

  @override
  String get leaveBlank => 'La stå tomt';

  @override
  String get mcpOAuthSetup =>
      'På claude.ai legger du til en egendefinert connector og limer inn server-URL-en. Hvis Claude ber om en avansert OAuth Client ID, bruker du verdien nedenfor og lar hemmeligheten stå tom — bruk aldri MCP API-nøkkelen din som OAuth-hemmelighet.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Legg til i ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'På Claude Desktop → Settings → Connectors legger du til en egendefinert connector og limer inn server-URL-en. Hvis Claude ber om en avansert OAuth Client ID, bruker du verdien nedenfor og lar hemmeligheten stå tom — bruk aldri MCP API-nøkkelen din som OAuth-hemmelighet.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Transkripsjoner er utilgjengelige, opptaket fortsetter på enheten og behandles senere';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Transkripsjoner i kø $pending/$total';
  }

  @override
  String get captureSourceCall => 'Anrop';

  @override
  String get captureSourcePhoneMic => 'Telefonmikrofon';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Fortsett';

  @override
  String get finish => 'Avslutt';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Anheng på pause · fortsetter når du er ferdig';

  @override
  String get pendantIsListeningTitle => 'Anhenget ditt lytter';

  @override
  String get oneSourceAtATime => 'Omi tar opp fra én kilde om gangen.';

  @override
  String get recordWithPhoneInstead => 'Ta opp med telefonen i stedet';

  @override
  String get pendantPausesUntilYouFinish => 'Anhenget pauser til du er ferdig';

  @override
  String get pendantPausesDuringCall => 'Anhenget pauser under anropet';

  @override
  String get keepUsingPendant => 'Fortsett med anhenget';

  @override
  String get recordWith => 'Ta opp med';

  @override
  String get moreWaysToRecord => 'Flere måter å ta opp på';

  @override
  String get openCall => 'Åpne anrop';

  @override
  String get captureRecoveryBannerTitle => 'Omi sender ikke lyd';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Stopp Transcribe Later på anhenget ditt før du tar opp med telefonen.';

  @override
  String get captureNotTranscribing => 'Transkriberer ikke';

  @override
  String get captureAudioSavedTranscribesLater => 'Lyd lagret, transkriberes senere';

  @override
  String get captureBannerTryReconnect => 'Prøv å koble til på nytt';

  @override
  String get captureBannerRetrySync => 'Prøv synkronisering igjen';

  @override
  String get captureWedgeBleExplanation =>
      'Bluetooth-koblingen til Omi-en din har stanset, så lyden når ikke fram til appen. Omi fortsetter å ta opp på enheten og synkroniseres når koblingen er tilbake. Prøv igjen kobler til igjen; hvis det fortsetter å feile, sjekk enheten din under Innstillinger > Enhet.';

  @override
  String get captureConnecting => 'Kobler til…';

  @override
  String get captureNoAudioDetail => 'Pendanten er koblet til, men ingen lyd når telefonen din';

  @override
  String get captureIngressNeedsReconnect => 'Lyden når ikke appen — koble til Omi-enheten din på nytt';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Appen kan ikke lenger motta lyd fra Omi-enheten og klarte ikke å gjenopprette forbindelsen automatisk. Koble fra og til igjen enheten — fra enhetsinnstillingene eller ved å slå den av og på. Lyd som er lagret på enheten, synkroniseres senere.';

  @override
  String get captureStillRecording => 'Tar fortsatt opp';

  @override
  String get captureMicInUseElsewhere => 'Mikrofonen brukes av en annen app';

  @override
  String get captureMicInterruptedDetail =>
      'En samtale eller en annen app tok mikrofonen, så Omi kan ikke høre akkurat nå. Omi fortsetter av seg selv når mikrofonen er ledig. Alt som ble tatt opp før dette, er trygt.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Din egen tale-til-tekst-tjeneste kan ikke nås. Omi beholder lyden på denne telefonen og sender den når tjenesten er tilbake. Ingenting går tapt.';

  @override
  String get captureStarting => 'Starter…';

  @override
  String get capturePhoneStorageFull => 'Telefonlagringen er full';

  @override
  String get captureStorageAlmostFull => 'Lagringen er nesten full';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name og andre';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Hør svarene fra Omi';

  @override
  String get deviceOnboardingVoiceReplySample => 'Skjønner. Det neste møtet ditt starter om tjue minutter.';

  @override
  String get deviceOnboardingAllSetTitle => 'Alt er klart';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Trykk på en rad for å se gjennom eller endre den.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'Når du spør med knappen, kan Omi lese svaret høyt.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Hør ditt siste svar';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Spiller det siste svaret ditt...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Gjennom $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Gjennom telefonens høyttaler';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Gjennom gjeldende lydutgang';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Svarene forblir på skjermen. Ingenting blir sagt.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Privat. Snakker bare gjennom AirPods, Bluetooth eller kablede hodetelefoner.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Bruker telefonhøyttaleren når ingen hodetelefoner er tilkoblet.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi forblir stille. Svarene vises fortsatt i appen.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device tilkoblet. Omi vil snakke her.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Ingen hodetelefoner tilkoblet. Omi forblir stille til du kobler til noen.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Spiller gjennom $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Spiller høyt gjennom telefonens høyttaler.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Du kan endre dette når som helst i $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Spill denne turen på nytt når som helst i $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Hodetelefoner';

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
  String get usageTasks => 'Oppgaver';

  @override
  String get usageMonth => 'Denne måneden';

  @override
  String get usageYear => 'Dette året';

  @override
  String get usageAll => 'All tid';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Utseende';

  @override
  String get appearanceSystem => 'System';

  @override
  String get appearanceLight => 'Lys';

  @override
  String get appearanceDark => 'Mørk';

  @override
  String get chatDiscardRecording => 'Forkast';

  @override
  String get voiceQuestionNoSpeech => 'Jeg fikk ikke med meg det — prøv igjen';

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
  String get searchPeople => 'Søk etter personer';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Legg til \"$query\" som en ny person';
  }

  @override
  String showAllPeople(int count) {
    return 'Vis alle $count personer';
  }

  @override
  String chatGreeting(String name) {
    return 'Hei $name, spør om hva som helst';
  }

  @override
  String get activity => 'Aktivitet';

  @override
  String get places => 'Steder';

  @override
  String get recaps => 'Oppsummeringer';

  @override
  String get recent => 'Nylige';

  @override
  String get searchPartialFailure => 'Noen resultater kunne ikke lastes inn';

  @override
  String get peopleSearchPlaceholder => 'Søk etter personer';

  @override
  String get peopleNotHeardYet => 'Ikke hørt ennå';

  @override
  String get peopleRecent => 'Nylige';

  @override
  String get deletePeopleMessage =>
      'Dette fjerner stemmeprøvene deres og kan ikke angres. Replikkene deres i tidligere samtaler blir til navnløse talere.';

  @override
  String get personTalkTime => 'Taletid';

  @override
  String get personLastHeard => 'Sist hørt';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Slette $count personer?',
      one: 'Slette 1 person?',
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
  String get noMatchingPeople => 'Ingen samsvarende personer';

  @override
  String get deselectAll => 'Fjern alle valg';

  @override
  String get voiceRecognitionSettings => 'Stemmegjenkjenning';

  @override
  String get greetingMorning => 'God morgen';

  @override
  String get greetingAfternoon => 'God ettermiddag';

  @override
  String get greetingEvening => 'God kveld';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Hva vil du vite?';

  @override
  String get askSuggestDecide => 'Hva bestemte jeg i dag?';

  @override
  String get askSuggestOwe => 'Hva skylder jeg fortsatt folk?';

  @override
  String get askSuggestNotice => 'Hva la Omi merke til?';

  @override
  String get pastChats => 'Tidligere chatter';

  @override
  String get newChat => 'Ny chat';

  @override
  String get startFresh => 'Start på nytt';

  @override
  String get noPastChats => 'Chattene dine med Omi vises her.';

  @override
  String get deleteChatQuestion => 'Slette denne chatten?';

  @override
  String get deleteChatMessage => 'Den forsvinner fra tidligere chatter for godt.';

  @override
  String get deleteChat => 'Slett chat';

  @override
  String get appsAskWith => 'Spør Omi med';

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
  String get meetingScreenshotsTitle => 'Hva som var på skjermen';

  @override
  String get meetingScreenshotFallbackCaption => 'Skjermbilde fra dette møtet';

  @override
  String get deleteMeetingScreenshotTitle => 'Slette skjermbildet?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Dette fjerner skjermbildet fra notatet for dette møtet. Det kan ikke angres.';

  @override
  String get conversationSummaryFailed => 'Sammendraget mislyktes';

  @override
  String get reconnectionsRecent => 'Gjenforbindelser (siste 7 dager)';

  @override
  String get failedConnections => 'Mislykkede tilkoblinger';

  @override
  String get failedConnectionsRecent => 'Mislykkede tilkoblinger (siste 7 dager)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count siden kobling';
  }

  @override
  String get peopleFilterLowConfidence => 'Lav sikkerhet';

  @override
  String get peopleFilterPinned => 'Festet';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count festet',
      one: '1 festet',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Bekreftet';

  @override
  String get confidenceLikely => 'Sannsynlig';

  @override
  String get confidenceUnverified => 'Ubekreftet';

  @override
  String confidenceMeterLabel(String level) {
    return 'Sikkerhet: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Merket av deg $count ganger',
      one: 'Merket av deg én gang',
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
      other: 'Du bekreftet $count automatiske merkinger',
      one: 'Du bekreftet 1 automatisk merking',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Merket automatisk, ikke bekreftet ennå';

  @override
  String get confidenceReasonNeverConfirmed => 'Aldri bekreftet';

  @override
  String get confidenceReasonCorrected => 'Du korrigerte treffet';

  @override
  String get confidenceReasonVoiceReady => 'stemme lagret';

  @override
  String get confidenceReasonNeedsVoice => 'ingen stemmeprøve ennå';

  @override
  String get confidenceReasonNotHeard => 'ikke hørt ennå';

  @override
  String get confidenceSheetTitle => 'Sikkerhet';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi kjenner igjen stemmen til $name, og du har bekreftet det.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi kjenner vanligvis igjen stemmen til $name, men du har bare bekreftet det noen få ganger.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Du har ikke merket eller bekreftet $name ennå, så Omi er ikke sikker på om den kjenner stemmen til vedkommende.';
  }

  @override
  String get confidenceEvidenceHeader => 'Bevis';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Merket av deg i $count samtaler',
      one: 'Merket av deg i 1 samtale',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ja på $count forslag',
      one: 'Ja på 1 forslag',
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
      other: 'Du bekreftet $count automatiske merkinger',
      one: 'Du bekreftet 1 automatisk merking',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Du endret $count automatiske merkinger til noen andre',
      one: 'Du endret 1 automatisk merking til noen andre',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count automatiske merkinger ennå ikke bekreftet',
      one: '1 automatisk merking ennå ikke bekreftet',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Stemmeprøve klar';

  @override
  String get evidenceNoVoice => 'Ingen stemmeprøve ennå';

  @override
  String get evidenceNotHeard => 'Ikke hørt i en samtale ennå';

  @override
  String get evidenceNothing => 'Du har ikke merket eller bekreftet dem ennå';

  @override
  String get effectCountsALot => 'Hjelper mye';

  @override
  String get effectCounts => 'Hjelper';

  @override
  String get effectCountsALittle => 'Hjelper litt';

  @override
  String get effectBarelyCounts => 'Hjelper knapt';

  @override
  String get effectCountsAgainst => 'Skader';

  @override
  String get effectNeeded => 'Kreves for å bli bekreftet';

  @override
  String get confidenceToReachConfirmed => 'For å nå Bekreftet';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi trenger også en stemmeprøve av $name. Merk dem med «Husk stemmer» slått på.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name er Bekreftet. Du trenger ikke gjøre noe mer.';
  }

  @override
  String get confidenceFootnote =>
      'Dine egne merkinger og bekreftelser teller mest. Automatiske merkinger teller lite før du bekrefter dem.';

  @override
  String get personWhyConfidence => 'Hvorfor?';

  @override
  String pinPersonTitle(String name) {
    return 'Fest $name';
  }

  @override
  String get pinAction => 'Fest';

  @override
  String get unpinAction => 'Løsne';

  @override
  String personPinnedToast(String name) {
    return '$name festet';
  }

  @override
  String personUnpinnedToast(String name) {
    return '$name løsnet';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Hvorfor $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Slette $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name er festet. Stemmeprøvene fjernes, Omi slutter å kjenne dem igjen, og tidligere transkripsjoner viser dem som en navnløs taler. Dette kan ikke angres.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Slett $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count personer Omi er usikker på',
      one: '1 person Omi er usikker på',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'For det meste feilhørte navn. Se gjennom dem og fjern de som ikke er ekte.';

  @override
  String get reviewAction => 'Gjennomgå';

  @override
  String get cleanUpTitle => 'Rydd opp';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi er usikker på disse $count personene. De fleste er navn som er hørt feil i transkripsjoner. Fjern haken for alle du vil beholde.',
      one: 'Omi er usikker på denne personen. Fjern haken for å beholde vedkommende.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Festede personer tas aldri med i Rydd opp.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Slett $count personer',
      one: 'Slett 1 person',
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
  String get cleanUpNothingTitle => 'Ingenting å rydde opp';

  @override
  String get cleanUpNothingMessage => 'Omi er ikke usikker på noen akkurat nå.';

  @override
  String get selectAllSkipsPinned =>
      '«Velg alle» hopper over festede personer. Slett dem én om gangen fra siden deres.';

  @override
  String get pinnedNotSelectable => 'Festet, kan ikke velges';

  @override
  String get ignoredVoicesTitle => 'Ignorerte stemmer';

  @override
  String get ignoredVoicesSubtitle => 'TV, podcaster og andre stemmer du har markert som «Ikke en person»';

  @override
  String get ignoredVoicesEmpty => 'Ingen ignorerte stemmer';

  @override
  String get restoreAction => 'Gjenopprett';

  @override
  String get voiceRestoredToast => 'Omi kan spørre om denne stemmen igjen';

  @override
  String get speakerTagPromptSomeoneElse => 'Noen andre…';

  @override
  String get speakerTagPromptNotAPerson => 'Ikke en person';

  @override
  String get speakerTagPromptNotSureAction => 'Vet ikke';

  @override
  String get speakerTagPromptThatsMeAction => 'Det er meg';

  @override
  String get speakerTagPromptClosestVoices => 'Nærmeste stemmer';

  @override
  String get speakerTagPromptRecentPeople => 'Personer du har snakket med nylig';

  @override
  String get voiceMatchClose => 'Nært treff';

  @override
  String get voiceMatchPossible => 'Mulig treff';

  @override
  String get voiceMatchWeak => 'Svakt treff';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Stemmetreff: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Svaret ditt hjelper Omi å gjenkjenne denne stemmen neste gang.';

  @override
  String get speakerTagPromptHintOwner => 'Svaret ditt merker bare det avspilte utdraget.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Lagret som $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Lagret som deg';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi spør ikke om denne stemmen igjen';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Merket som $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Merket som deg';

  @override
  String get speakerTagPromptNotAPersonToast => 'Merket som «Ikke en person»';

  @override
  String get speakerTagPromptRejectedToast => 'Merking fjernet';

  @override
  String get whoIsItTitle => 'Hvem er det?';

  @override
  String get newPersonEllipsis => 'Ny person…';

  @override
  String addNamedPersonAction(String name) {
    return 'Legg til «$name»';
  }

  @override
  String get everyoneHeader => 'Alle';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Gjelder alle replikker fra denne taleren';

  @override
  String get collapseAction => 'Skjul';

  @override
  String get speakerTagPromptNotMeAction => 'Ikke meg';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Merk dem i $count samtaler til.',
      one: 'Merk dem i 1 samtale til.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Slå på Omi i Snarveier → Siri. Si «$askPhrase» eller «$questionPhrase», og still deretter spørsmålet ditt.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Du kan også si «$searchPhrase for what I did today».';
  }

  @override
  String get updateOmi => 'Oppdater Omi';

  @override
  String updateVersionReady(String version) {
    return 'Versjon $version er klar';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version er klar';
  }

  @override
  String get updateAvailableTitle => 'Oppdatering tilgjengelig';

  @override
  String get updateAvailableMessage => 'En ny versjon av Omi er klar, med feilrettinger og forbedringer.';

  @override
  String get updateRequiredTitle => 'Oppdatering kreves';

  @override
  String get updateRequiredMessage =>
      'Denne versjonen av Omi støttes ikke lenger. Oppdater for å fortsette å ta opp og synkronisere.';

  @override
  String get exportingAllData => 'Eksporterer dataene dine… Hold Omi åpen; store kontoer kan ta flere minutter.';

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
  String get autoRemoveSyncedCopiesTitle => 'Fjern synkroniserte kopier automatisk';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Synkroniserte kopier slettes etter $days dager';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Sletter lokale kopier $days dager etter synkronisering. Skykopier beholdes.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Merket $count linjer',
      one: 'Merket 1 linje',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Stemmen er lært',
        'pending': 'Lærer stemmen…',
        'disabled': 'Lagring av stemmer er slått av',
        'other': 'Stemmen er ikke lært ennå',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi gjenkjenner $name neste gang.',
        'pending': 'Dette tar noen sekunder.',
        'disabled': 'Slå på lagring av stemmer i Innstillinger, så Omi kan gjenkjenne $name.',
        'other': 'Omi trenger mer tydelig tale fra $name og fortsetter å prøve.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Funnet i $count tidligere samtaler',
      one: 'Funnet i 1 tidligere samtale',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Sannsynlig',
        'soundsLike': 'Høres ut som $name',
        'notPerson': 'Ikke $name',
        'alsoTitle': 'Er dette også $name?',
        'alsoBody': 'Omi fant den samme stemmen i tidligere samtaler.',
        'confirmed': 'Du har bekreftet denne etiketten',
        'other': 'Gjennomgå',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration av denne stemmen';
  }

  @override
  String get findDeviceNoneTitle => 'Vi fant ikke Omi-en din';

  @override
  String get findDeviceNoneMessage => 'Slå den på og hold den nær telefonen.';

  @override
  String get startupFailedDetails => 'Detaljer';

  @override
  String get couldNotLoadApiKeys => 'Kunne ikke laste inn API-nøkler.';

  @override
  String get speakerTagPromptNoAction => 'Nei…';

  @override
  String get diagnosticsRightNow => 'Akkurat nå';

  @override
  String get diagnosticsLast7Days => 'Siste 7 dager';

  @override
  String get diagnosticsConnectedFor => 'Tilkoblet i';

  @override
  String get diagnosticsVerdictReconnects => 'Kobler seg til igjen selv';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Korte brudd, tilbake etter omtrent $duration hver gang';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Ingen brudd denne uken';

  @override
  String get diagnosticsVerdictTrouble => 'Har problemer med å koble til';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Mislykkede tilkoblinger siste 24 timer: $count';
  }

  @override
  String get diagnosticsDrops => 'Brudd';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'omtrent $count i timen';
  }

  @override
  String get diagnosticsLongestGap => 'Lengste opphold';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Siden sammenkobling: $drops gjenoppkoblinger, $failed mislykkede tilkoblinger.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Siste $duration';
  }

  @override
  String get chatReplyOffline => 'Kan ikke koble til. Sjekk tilkoblingen din og prøv igjen.';

  @override
  String get chatReplyServerError => 'Noe gikk galt på vår side. Prøv igjen.';

  @override
  String get chatReplyTimeout => 'Svaret tok for lang tid. Prøv igjen.';

  @override
  String get chatReplyNotSignedIn => 'Du er ikke logget inn. Logg inn og prøv igjen.';

  @override
  String get chatAppsLoadFailed => 'Kunne ikke laste inn chat-apper. Prøv igjen.';

  @override
  String get assistantVoiceSettingsTitle => 'Stemme';

  @override
  String get assistantVoice => 'Assistentstemme';

  @override
  String get voiceSharedAcrossDevices => 'Stemmevalget ditt deles på tvers av mobil og desktop.';

  @override
  String get readChatRepliesAloud => 'Les chatsvar høyt';

  @override
  String get readChatRepliesAloudDescription => 'Snakker bare når Stemmesvar tillater det.';

  @override
  String get voicePreviewSample => 'Hei, jeg er Omi. Dette er stemmen min.';

  @override
  String get peopleStatsIncomplete => 'Antallene kan være ufullstendige.';

  @override
  String get previousDay => 'Forrige dag';

  @override
  String get nextDay => 'Neste dag';

  @override
  String noTasksOnDate(Object date) {
    return 'Ingen oppgaver $date';
  }

  @override
  String get reprocessingConversationProgress => 'Behandler samtalen på nytt…';

  @override
  String get conversationReprocessed => 'Samtalen er oppdatert';

  @override
  String get loadingTranscript => 'Laster transkripsjon…';

  @override
  String get transcriptLoadFailed => 'Kunne ikke laste transkripsjonen.';

  @override
  String get processingConversationProgress => 'Behandler samtalen…';

  @override
  String get conversationProcessingFailedMessage => 'Denne samtalen kunne ikke behandles.';

  @override
  String get waitForReprocessing => 'Vent til den nye behandlingen er ferdig.';

  @override
  String get unnamedSpeakerLabel => 'Taler';

  @override
  String get unresolvedSpeakersNotice =>
      'Talerlabler stemmer kanskje ikke overens på tvers av opptakene i denne samtalen.';

  @override
  String get unresolvedSpeakersTitle => 'Om taleretiketter';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi klarte ikke å skille de andre stemmene på tvers av opptakene. Trykk på en taleretikett for å navngi hvem som snakker.';

  @override
  String get nameSpeakerTitle => 'Navngi taler';

  @override
  String get playbackPreparingAudio => 'Forbereder lyd…';

  @override
  String get playbackBackToCurrent => 'Tilbake til gjeldende';

  @override
  String get playbackAudioUnavailable => 'Lyd ikke tilgjengelig';

  @override
  String get playbackAudioLoadFailed => 'Kunne ikke laste lyden';

  @override
  String get playbackAudioNetworkFailed => 'Sjekk tilkoblingen';

  @override
  String get dismiss => 'Avvis';

  @override
  String get showOnLockScreen => 'Vis på låseskjermen';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Denne kontoen slettes. Logg inn med en annen konto, eller vent noen minutter og prøv igjen.';

  @override
  String get onboardingSetupTitle => 'Setter opp Omi';

  @override
  String get onboardingSetupSubtitle => 'Gi Omi et øyeblikk til å tilpasse seg';

  @override
  String get onboardingSetupStepWorkspace => 'Forbereder arbeidsområdet ditt';

  @override
  String get onboardingSetupStepLanguage => 'Tilpasser transkripsjonen til språket ditt';

  @override
  String get onboardingSetupStepMemory => 'Setter opp minnet ditt';

  @override
  String get onboardingSetupStepDevices => 'Kobler til enhetene dine';

  @override
  String get onboardingSetupStepPersonalize => 'Tilpasser opplevelsen din';

  @override
  String get onboardingRatingPromptTitle => 'Liker du Omi?';

  @override
  String get onboardingRatingPromptYes => 'Ja';

  @override
  String get onboardingRatingPromptNo => 'Nei';

  @override
  String get partialRecording => 'Delvis opptak';

  @override
  String get importTranscriptFiles => 'Transkripsjonsfiler';

  @override
  String get importTranscriptFilesDescription => 'Velg SRT-, VTT- eller TXT-transkripsjoner, eller en ZIP med dem';

  @override
  String get importTooManyAttempts => 'For mange importer akkurat nå. Prøv igjen senere.';

  @override
  String get importFileTooLarge => 'Denne filen er for stor til å importeres.';

  @override
  String get importUnsupportedFileType => 'Denne filtypen kan ikke importeres.';

  @override
  String get reviewTitle => 'Gjennomgang';

  @override
  String get reviewEntryTitle => 'Spørsmål til deg';

  @override
  String reviewRemaining(int count) {
    return '$count igjen';
  }

  @override
  String get reviewQuestionSpeaker => 'Hvem sa dette?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Samme person som «$name»?';
  }

  @override
  String get reviewSpellingContext => 'Samtalekontekst';

  @override
  String get reviewQuestionSpelling => 'Hvordan staves dette?';

  @override
  String get reviewPlayClip => 'Spill av klipp';

  @override
  String get reviewStopClip => 'Stopp klipp';

  @override
  String get reviewOpenDetailsHint => 'Åpner detaljer';

  @override
  String get reviewAnswerMe => 'Meg';

  @override
  String get reviewAnswerOther => 'Annen';

  @override
  String get reviewAddTask => 'Legg til oppgave';

  @override
  String get reviewAnswerFailed => 'Svaret ditt kunne ikke lagres. Prøv igjen.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Dette svaret merker $count samtaler';
  }

  @override
  String get reviewUnknownSpeaker => 'Ukjent taler';

  @override
  String get reviewNewPersonName => 'Navnet deres';

  @override
  String get reviewSomeoneElse => 'Noen andre…';

  @override
  String get reviewConfirm => 'Bekreft';

  @override
  String reviewConfirmPerson(String name) {
    return 'Bekreft $name';
  }

  @override
  String get reviewNotSure => 'Usikker';

  @override
  String get reviewOpenConversation => 'Samtale';

  @override
  String get reviewTaskField => 'Oppgave';

  @override
  String get reviewDue => 'Frist';

  @override
  String get reviewNoDate => 'Ingen';

  @override
  String get reviewProject => 'Prosjekt';

  @override
  String get reviewReasonAlreadyDone => 'Allerede gjort';

  @override
  String get reviewReasonNotMine => 'Ikke min';

  @override
  String get reviewReasonNotUseful => 'Ikke nyttig';

  @override
  String get reviewYesMerge => 'Ja, slå sammen';

  @override
  String reviewConversationCount(int count) {
    return 'Samtaler: $count';
  }

  @override
  String get reviewSpellingCustom => 'Skriv det inn';

  @override
  String get reviewLoadFailed => 'Spørsmålene dine kunne ikke lastes.';

  @override
  String get reviewCaughtUpTitle => 'Ingenting å svare på';

  @override
  String get reviewCaughtUpBody => 'Omi spør bare her når den trenger deg.';

  @override
  String get reviewRecentChanges => 'Nylige endringer';

  @override
  String get reviewChangeAfter => 'Etter';

  @override
  String get reviewChangeBefore => 'Før';

  @override
  String get reviewChangeRemoved => 'Fjernet fra den aktive listen';

  @override
  String get reviewChangesIntro => 'Hva Omi har endret på egen hånd de siste 30 dagene. Angre alt som ser feil ut.';

  @override
  String get reviewChangeUndone => 'Angret. Omi gjør ikke dette igjen på egen hånd.';

  @override
  String get reviewChangeFailed => 'Endringen kunne ikke oppdateres. Prøv igjen.';

  @override
  String get reviewChangesLoadFailed => 'Nylige endringer kunne ikke lastes.';

  @override
  String get reviewNoChangesTitle => 'Ingen endringer ennå';

  @override
  String get reviewNoChangesBody => 'Når Omi rydder i notatene dine, vises endringene her.';

  @override
  String get reviewChangesSectionTerms => 'Navn og begreper';

  @override
  String get reviewChangesSectionTitles => 'Titler og sammendrag';

  @override
  String get reviewChangesSectionOther => 'Andre endringer';

  @override
  String get reviewChangeUndoAll => 'Angre alle';

  @override
  String get reviewChangeViewConversation => 'Vis samtale';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Kunne ikke angre $failed av $total. Prøv igjen.';
  }

  @override
  String get reviewShowMore => 'Vis mer';

  @override
  String get entityKeptCurrent => 'Holdt oppdatert av Omi';

  @override
  String get entityNotRight => 'Stemmer ikke?';

  @override
  String get entityCorrectionTitle => 'Hva stemmer ikke?';

  @override
  String get entityCorrectionHint => 'Fortell Omi hva som skal rettes';

  @override
  String get entityCorrectionSaved => 'Takk. Omi retter det.';

  @override
  String get entityCorrectionFailed => 'Rettelsen kunne ikke sendes. Prøv igjen.';

  @override
  String get entityLoadFailed => 'Siden kunne ikke lastes.';

  @override
  String get entityProject => 'Prosjekt';

  @override
  String get entityProjects => 'Prosjekter';

  @override
  String get entityDecisions => 'Beslutninger';

  @override
  String get entityOpenTasks => 'Åpne oppgaver';

  @override
  String get entityOpenThreads => 'Åpne tråder';

  @override
  String entityWaitingOn(String name) {
    return 'Venter på $name';
  }

  @override
  String entityDue(String date) {
    return 'Frist $date';
  }

  @override
  String get entityWhatOmiKnows => 'Hva Omi vet';

  @override
  String get entityRecentConversations => 'Nylige samtaler';

  @override
  String get tasksNoProject => 'Ingen prosjekt';

  @override
  String get tasksGroupByProject => 'Grupper etter prosjekt';

  @override
  String get tasksGroupByDate => 'Grupper etter dato';

  @override
  String get dreamReportTitle => 'Dream-rapport';

  @override
  String get dreamReportLiveBanner => 'Dream bruker disse endringene selv. Angre dem under Siste endringer.';

  @override
  String get dreamReportRunNow => 'Kjør nå';

  @override
  String get dreamReportRunLimit => 'Ingen manuelle kjøringer igjen i dag';

  @override
  String get dreamReportRunInProgress => 'En kjøring pågår allerede. Prøv igjen om et øyeblikk.';

  @override
  String get dreamReportRunFailed => 'Kunne ikke kjøre Dream. Prøv igjen.';

  @override
  String get dreamReportIdle => 'Ingenting nytt å se på ennå.';

  @override
  String get dreamReportLoadFailed => 'Kunne ikke laste Dream-rapporten.';

  @override
  String get dreamReportEmptyTitle => 'Ingen kjøringer ennå';

  @override
  String get dreamReportEmptyBody =>
      'Dream kjører en gjennomgang i bakgrunnen når det har samlet seg nok ny aktivitet, eller når du trykker Kjør nå.';

  @override
  String get dreamReportScheduled => 'Planlagt';

  @override
  String get dreamReportManual => 'Manuell';

  @override
  String dreamReportFailed(String error) {
    return 'Mislyktes ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Stoppet ved tidsgrensen';

  @override
  String get dreamReportNothingFound => 'Ingenting å rette';

  @override
  String get dreamReportWouldFix => 'Ville rettet';

  @override
  String get dreamReportFixed => 'Rettet';

  @override
  String get dreamReportWouldAsk => 'Ville spurt deg';

  @override
  String get dreamReportWouldSuggestTasks => 'Ville foreslått oppgaver';

  @override
  String get dreamReportLearnedWords => 'Ord den har lært';

  @override
  String get dreamReportDeletedItem => 'Slettet element';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count manuelle kjøringer igjen i dag',
      one: '1 manuell kjøring igjen i dag',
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
  String get speakerTagPromptExcerptSaved => 'Svaret er lagret for dette utdraget.';

  @override
  String get pinPersonDescription =>
      'Festede personer blir værende øverst i Personer-listen din og fjernes ikke av Rydd opp.';

  @override
  String get chatAppsProblemFailed => 'Noe gikk galt. Prøv igjen.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app er koblet til';
  }

  @override
  String get chatAppsRefreshFailed => 'Kunne ikke oppdatere. Viser det vi sist så.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Skrivebeskyttet. Svar Omi i $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Takk. WhatsApp dukker opp her når det er klart.';

  @override
  String get chatAppsUseTelegramForNow => 'Bruk Telegram foreløpig';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Kunne ikke åpne $app. Sjekk at den er installert, og prøv igjen.';
  }

  @override
  String get chatAppsTryPromise => 'Hva lovet jeg Sam i går?';

  @override
  String get chatAppsDoesSave => 'Lagrer minner og administrerer oppgavene dine';

  @override
  String get chatAppsOnTheList => 'På listen';

  @override
  String get chatAppsNoChatsTitle => 'Ingen chatter ennå';

  @override
  String chatAppsInChannel(String app) {
    return 'I $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi åpner Telegram med en privat lenke som bare er til deg.';

  @override
  String get chatAppsOpenMessages => 'Åpne Meldinger';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Koble fra $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Helse, penger og alt du har merket som privat holdes utenfor chat-apper.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Send Omi én melding fra nummeret du vil bruke. Koden i den knytter nummeret til kontoen din.';

  @override
  String get chatAppsWhatsAppMessage => 'Vi jobber med å få Omi til WhatsApp. Det dukker opp her når det er klart.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Chatter du har med Omi i $app, vises her.';
  }

  @override
  String get chatAppsViewChats => 'Se chatter';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi slutter å svare i $app og sletter chathistorikken den har for den. Meldinger som allerede er i $app, blir værende der.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Disse chattene er skrivebeskyttet her. Svar i $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Legg Omi til i Kontakter';

  @override
  String get chatAppsProPerkContext => 'Omi husker konteksten på tvers av alle apper';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram og iMessage fungerer i dag, med de samme minnene og oppgavene.';

  @override
  String get chatAppsComingLater => 'Kommer senere';

  @override
  String get chatAppsProblemRateLimited => 'For mange forsøk. Vent et minutt og prøv igjen.';

  @override
  String get chatAppsMessage => 'Meldingen';

  @override
  String chatAppsOpenApp(String app) {
    return 'Åpne $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Sett opp med to trykk';

  @override
  String get chatAppsLoadFailedTitle => 'Kunne ikke laste chat-apper';

  @override
  String get chatAppsInsights => 'Innsikt fra Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Av: du ser dem bare i $app.';
  }

  @override
  String get chatAppsProPerkText => 'Send melding til Omi fra Telegram og iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Send en talemelding, så svarer Omi på den.';

  @override
  String get chatAppsPartOfPro => 'Chat-apper er en del av Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Meldinger';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram på en annen enhet?';

  @override
  String get chatAppsHeroMessage =>
      'Spør om dagen din, lagre minner og administrer oppgaver fra Telegram eller iMessage. Chattene dine blir i appen du bruker, og Omi husker hva dere snakket om overalt.';

  @override
  String get chatAppsTryRemind => 'Minn meg på å ringe mamma på søndag';

  @override
  String get chatAppsChannelsTitle => 'Chat-apper';

  @override
  String get chatAppsDoesAnswer => 'Svarer på spørsmål om samtalene og minnene dine';

  @override
  String chatAppsChannelChats(String app) {
    return '$app-chatter';
  }

  @override
  String get chatAppsIncludedWithPro => 'INKLUDERT I OMI PRO';

  @override
  String get chatAppsLink => 'Lenken';

  @override
  String get chatAppsNeverMessagesOthers => 'Sender aldri meldinger til andre på vegne av deg';

  @override
  String get chatAppsNotConnectedTitle => 'Ikke koblet til';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Chattene dine med Omi lagres også av Telegram. Omi svarer bare deg, aldri andre, og du kan koble fra når som helst.';

  @override
  String get chatAppsProblemOffline => 'Du er frakoblet. Sjekk tilkoblingen og prøv igjen.';

  @override
  String get chatAppsIMessageSubtitle => 'Send melding til Omi fra telefonnummeret ditt';

  @override
  String get chatAppsPrivateMemories => 'Behold private minner i appen';

  @override
  String get chatAppsConnectTelegramTitle => 'Koble til Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'La Omi sende deg en oppsummering eller innsikt her.';

  @override
  String get chatAppsTelegramWaiting => 'Venter på at du trykker Start i Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'Snakk med Omi i appene du allerede bruker hver dag.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Koblet til som $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Lagre minner og administrer oppgaver rett fra chatten';

  @override
  String get chatAppsConnectIMessageTitle => 'Send melding til Omi for å koble til';

  @override
  String get chatAppsWaitingMessage => 'Send meldingen i Meldinger. Denne skjermen oppdateres så snart Omi får den.';

  @override
  String get chatAppsShowInApp => 'Vis disse chattene i Omi-appen';

  @override
  String get chatAppsCodeExpiredMessage => 'Få en ny kode og send den fra Meldinger.';

  @override
  String get chatAppsNoMessages => 'Ingen meldinger';

  @override
  String get chatAppsHeroTitle => 'Chat med Omi der du allerede chatter';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage og mer';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Koden utløper om $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Denne chat-appen ble koblet fra.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi svarer bare deg. Den sender aldri melding først.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Når du kobler fra, slettes historikken Omi har for $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Send melding til Omi i $app når som helst.';
  }

  @override
  String get chatAppsTryAsking => 'Prøv å spørre';

  @override
  String get chatAppsTelegramStepReturn => 'Kom tilbake hit. Vi bekrefter at det virket.';

  @override
  String get chatAppsDoesFiles => 'Sender og mottar filer, bilder og talemeldinger';

  @override
  String get chatAppsTryWeek => 'Oppsummer uken min på tre linjer';

  @override
  String chatAppsChannelFooter(String app) {
    return '$app-chattene dine blir i $app. Omi vet fortsatt hva dere snakket om i appen og i de andre chat-appene dine.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp kommer';

  @override
  String get chatAppsCodeExpiredTitle => 'Denne koden har utløpt';

  @override
  String get chatAppsProblemUnavailable => 'Chat-apper er ikke tilgjengelige for kontoen din ennå.';

  @override
  String get chatAppsWhatOmiDoes => 'Hva Omi gjør i chat-apper';

  @override
  String get chatAppsVoiceNotes => 'Talemeldinger';

  @override
  String get chatAppsNotAvailableYet => 'Ikke tilgjengelig ennå';

  @override
  String get chatAppsOpenMessagesAgain => 'Åpne Meldinger igjen';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Koblet til $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Venter på meldingen din';

  @override
  String get chatAppsEntryTitle => 'Chat med Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Trykk på Åpne Telegram nedenfor';

  @override
  String get chatAppsShowInAppOn => 'På: de vises i Omi-appen som skrivebeskyttede chatter.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Koble fra $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'Trykk på Start i chatten din med Omi';

  @override
  String get chatAppsLocked => 'Krever Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Hei Omi, koblingskode $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Chat i $app';
  }

  @override
  String get chatAppsContactsApp => 'Kontakter';

  @override
  String get chatAppsCodeNote => 'Koden fungerer én gang og utløper om 10 minutter.';

  @override
  String get chatAppsMoreComing => 'Flere apper kommer.';

  @override
  String get chatAppsInTheMeantime => 'I mellomtiden';

  @override
  String get chatAppsGetNewCode => 'Få ny kode';

  @override
  String get chatAppsNotifyMe => 'Varsle meg';

  @override
  String get chatAppsPrefilled => 'Forhåndsutfylt';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Åpnet den seg ikke? Send dette til $address';
  }

  @override
  String get chatAppsLinkExpired => 'Lenken har utløpt. Trykk på Åpne Telegram for å få en ny.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Til: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Merke «$task» som fullført?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Fjerne oppgaven «$task»?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Er «$name» samme person som «$other»?';
  }

  @override
  String get reviewProposalMergeMemories => 'Slå sammen to dupliserte minner?';

  @override
  String get reviewProposalMemory => 'Oppdatere dette minnet?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Oppdatere sammendraget for «$name»?';
  }

  @override
  String get reviewProposalGeneric => 'Bruke denne foreslåtte rettelsen?';

  @override
  String get reviewProposalApply => 'Bruk';

  @override
  String get reviewProposalSuggested => 'Foreslått';

  @override
  String get reviewQuestionOutOfDate => 'Dette spørsmålet er utdatert, så ingenting ble endret.';

  @override
  String get reviewProposalConflict => 'Dette er endret siden Dream foreslo det, så ingenting ble brukt.';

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
  String get paywallRecommended => 'Anbefalt';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Se alle abonnementer';

  @override
  String get paywallComparePlans => 'Se abonnementer';

  @override
  String get paywallYourPlan => 'Ditt abonnement';

  @override
  String get paywallNotNow => 'Ikke nå';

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
  String get firstCaptureConnectTitle => 'Koble til din Omi';

  @override
  String get firstCaptureConnectDescription => 'Par Omi-en din, så tar den opp samtalene dine håndfritt, hele dagen.';

  @override
  String get firstCaptureConnect => 'Koble til min Omi';

  @override
  String get firstCaptureNoDevice => 'Jeg har ingen Omi ennå';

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
      'Kontroller at Omi-en er ladet og lyset er rødt. Hold den nær telefonen, og prøv igjen.';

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
  String get paywallOutlineHeadline => 'Gå aldri glipp av et ord igjen.';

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
    return '$days dager gratis, deretter $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Ta opp telefonsamtalene dine med Omi';

  @override
  String get paywallTrialHeadline => 'Slik fungerer din gratis prøveperiode.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Ubegrenset med sammendrag, alltid åpne med Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Hver samtale blir et oversiktlig sammendrag med neste steg, slik at ingenting glipper.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Førsteklasses transkripsjon';

  @override
  String get paywallTrialChipDetails => 'Fanger opp flere detaljer';

  @override
  String get paywallTrialChipSpeakers => 'Skiller mellom talere';

  @override
  String get paywallTrialChipNoise => 'Fungerer i støyende rom';

  @override
  String get paywallTrialChipAccents => 'Håndterer aksenter';

  @override
  String get paywallTrialChipJargon => 'Kjenner din sjargong og navn';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Talernavn, automatisk gjenkjent';

  @override
  String get paywallTrialSlideAskTitle => '1 000 spørsmål i måneden, på tvers av alle samtaler';

  @override
  String get paywallTrialBubbleFollowUp => 'Utkast til oppfølgings-e-post fra dette møtet.';

  @override
  String get paywallTrialBubbleConflicts => 'Noen konflikter med det John sa på tirsdag?';

  @override
  String get paywallTrialBubbleBlockers => 'Finn alt som kan bremse oss.';

  @override
  String get paywallTrialSlideAppsTitle => 'Fungerer med dine favorittapper';

  @override
  String get paywallTrialTodayTitle => 'I dag';

  @override
  String get paywallTrialTodayBody => 'Alt i Pro er låst opp.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days dager gratis';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days dager med Omi Pro, fra oss.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'Om $days dager';
  }

  @override
  String get paywallTrialEndsBody => 'Prøveperioden avsluttes. Du blir belastet med mindre du avbestiller.';

  @override
  String get paywallTrialFeatureModels => 'De nyeste AI-modellene';

  @override
  String get paywallTrialProofLabel => 'Dette sier folk';

  @override
  String get paywallTrialFeatureAsk => '1 000 spørsmål til Omi i måneden';

  @override
  String get paywallTrialBilledMonthly => 'Faktureres månedlig';

  @override
  String get paywallTrialBilledYearly => 'Faktureres årlig';

  @override
  String paywallTrialCta(String price) {
    return 'Start for $price';
  }

  @override
  String get paywallTrialCodeHint => 'Har du en Omi Pro-kode? Skriv den inn på neste skjerm.';

  @override
  String get paywallTrialCancelNote => 'Avbryt når som helst. Ingen gebyrer, ingen straff.';

  @override
  String get paywallMonthlyFallbackTitle => 'Ikke klar for et helt år?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Start med månedlig i stedet. De samme $days dagene gratis, deretter $price i måneden. Avbryt når som helst.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Prøv månedlig gratis';

  @override
  String paywallTrialStarted(int days) {
    return 'Din $days-dagers gratis prøveperiode av Omi Pro har startet.';
  }

  @override
  String get paywallCancelAnytime => 'Avbryt når som helst.';

  @override
  String get connectAnAgent => 'Koble til en agent';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Synkroniserer $amount lyd';
  }

  @override
  String get syncCardSyncingTitle => 'Synkroniserer opptakene dine';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Laster ned fra Omi · $done av $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Laster opp · $done av $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount klar til synkronisering';
  }

  @override
  String get syncDetailsTitle => 'Synkroniseringsdetaljer';

  @override
  String get syncDetailsRightNow => 'Akkurat nå';

  @override
  String get syncDetailsYourOmi => 'Din Omi';

  @override
  String get syncDetailsTransferSpeed => 'Overføringshastighet';

  @override
  String get syncDetailsWaitingOnOmi => 'Venter på Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Venter på denne telefonen';

  @override
  String get syncDetailsTranscribing => 'Transkriberer';

  @override
  String get syncDetailsAudioFiles => 'Lydfiler';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Opplastede filer som venter på resultater';

  @override
  String get syncDetailsCopy => 'Kopier detaljer til kundestøtte';

  @override
  String get chatAppsChannelPlanRequired => 'Tilgjengelig med Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app er fullt';
  }

  @override
  String get chatAppsJoinWaitlist => 'Sett meg på ventelisten';

  @override
  String get chatAppsOnWaitlist => 'Du står på ventelisten';

  @override
  String get chatAppsWaitlistJoined => 'Du står på ventelisten. Vi gir beskjed når det er plass.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Alt er klart, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Lunsj med Sam, som flytter til Lisboa i juni. Du vil sende presentasjonen til teamet innen fredag og kjøpe melk på vei hjem.';

  @override
  String get onboardingActDemoTask1 => 'Send presentasjonen til teamet innen fredag';

  @override
  String get onboardingActDemoTask2 => 'Kjøp melk på vei hjem';

  @override
  String get onboardingActDemoTitle => 'Lunsj med Sam';

  @override
  String get onboardingActDictateBody => 'Si det på din måte. Omi tar seg av resten.';

  @override
  String get onboardingActDictateBodyOmi => 'Bare snakk. Omi-en din lytter.';

  @override
  String get onboardingActDictateExample =>
      'Spiste nettopp lunsj med Sam, hun flytter til Lisboa i juni! Minn meg på å sende presentasjonen til teamet innen fredag og kjøpe melk på vei hjem.';

  @override
  String get onboardingActDictateHint => 'Trykk på haken når du er ferdig';

  @override
  String get onboardingActDictateTitle => 'Fortell Omi om dagen din';

  @override
  String get onboardingActIntro => 'La oss prøve Omi.';

  @override
  String get onboardingActJustNow => 'Akkurat nå';

  @override
  String get onboardingActMicAllow => 'Tillat mikrofon';

  @override
  String get onboardingActMicBody => 'Så Omi hører deg når du snakker til den.';

  @override
  String get onboardingActMicFallbackBody => 'Omi-en din sender ikke lyd ennå. Bruk telefonen inntil videre.';

  @override
  String get onboardingActMicTitle => 'Omi trenger mikrofonen din';

  @override
  String get onboardingActNoAudioOmi => 'Hører ikke Omi-en din. Sjekk at den er på og i nærheten.';

  @override
  String get onboardingActNoAudioPhone => 'Hører deg ikke ennå. Prøv å snakke litt høyere.';

  @override
  String get onboardingActNotesLabel => 'Dagen din, oppsummert';

  @override
  String get onboardingActPhoneMic => 'Telefonmikrofon';

  @override
  String get onboardingActRateTitle => 'Liker du Omi så langt?';

  @override
  String get onboardingActRemembers => 'Omi husker det, så du slipper';

  @override
  String get onboardingActSavedToTasks => 'Lagret i oppgavene dine';

  @override
  String get onboardingActTasksLabel => 'Omi fanget opp gjøremålene dine';

  @override
  String get onboardingActWriting => 'Oppsummerer…';

  @override
  String get onboardingActYourWords => 'Dette sa du';

  @override
  String get onboardingConnectOmi => 'Koble til Omi';

  @override
  String get onboardingConnectTapToConnect => 'Trykk på Omi-en din for å koble til.';

  @override
  String get waitingRoomTitle => 'Du trenger en Omi for å komme i gang';

  @override
  String get waitingRoomBody =>
      'Det er et lite anheng du har på deg. Det gjør samtalene dine om til sammendrag og oppgaver.';

  @override
  String get waitingRoomOrderedTitle => 'Din Omi er på vei';

  @override
  String get waitingRoomOrderedBody => 'Når den kommer, gå tilbake hit og koble den til. Det tar omtrent ett minutt.';

  @override
  String get waitingRoomArrived => 'Min Omi har kommet';

  @override
  String get waitingRoomStepOrdered => 'Bestilt';

  @override
  String get waitingRoomTrackOrder => 'Spor bestillingen';

  @override
  String get waitingRoomTrackOrderDetail => 'Logg inn med e-posten du bestilte med';

  @override
  String get onboardingNoOmiYet => 'Har du ikke fått Omi ennå?';

  @override
  String get onboardingOmiNotOrdered => 'Ikke bestilt ennå';

  @override
  String get onboardingOmiOrdered => 'Jeg har bestilt den';

  @override
  String get onboardingPermissionTapToFix => 'Trykk for å fikse';

  @override
  String get onTheWayTitle => 'På vei';

  @override
  String get onTheWayAlmostReady => 'Nesten klar';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak',
      one: '1 opptak',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Ingen aktivitet ennå';

  @override
  String get activityNewSemantics => 'Aktivitet, nye elementer';

  @override
  String get activityLoadFailed => 'Kunne ikke laste inn all aktiviteten din';

  @override
  String get activityNewItem => 'Ny';

  @override
  String get activityNeedsAttention => 'Trenger oppmerksomhet';

  @override
  String get activityRetryAll => 'Prøv alle på nytt';

  @override
  String get activityAttentionStorageUnknownTitle => 'Lageret kunne ikke kontrolleres';

  @override
  String get activityAttentionStorageSubtitle => 'Opptak satt på pause';

  @override
  String get activityAttentionUploadStalledTitle => 'Opplastingen har stoppet';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak venter',
      one: '1 opptak venter',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Generer notater på nytt';

  @override
  String get attentionSummaryFailed => 'Kunne ikke oppsummere denne samtalen';

  @override
  String get activityAttentionSemantics => 'Aktivitet, krever oppmerksomhet';

  @override
  String connectAgentLastUsed(String time) {
    return 'Sist brukt $time';
  }

  @override
  String get connectAgentDevelopers => 'MCP- og API-nøkler for utviklere';

  @override
  String get connectAgentLoadFailed => 'Kunne ikke laste inn tilkoblingene dine.';

  @override
  String get connectAgentActionFailed => 'Noe gikk galt. Prøv igjen.';

  @override
  String get connectChatGptTitle => 'Koble til ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Trykk på «Koble til», og logg deretter på Omi';

  @override
  String get connectChatGptStepSend => 'Send meldingen vi har skrevet for deg';

  @override
  String get openChatGpt => 'Åpne ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Tilkoblet på telefon og datamaskin';

  @override
  String get tryAskingChatGpt => 'Prøv å spørre ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Trykk på ett for å åpne ChatGPT med det utfylt.';

  @override
  String get chatGptExampleMeetings => 'Hva sa jeg ja til i gårsdagens møter?';

  @override
  String get chatGptExampleTasks => 'Gjør de åpne Omi-oppgavene mine om til en plan for denne uken.';

  @override
  String get chatGptExampleGoals => 'Hva vet Omi om målene mine?';

  @override
  String get disconnectChatGpt => 'Koble fra ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Koble fra ChatGPT?';

  @override
  String get disconnectChatGptMessage =>
      'ChatGPT vil ikke lenger kunne lese Omi-minnene, -samtalene eller -oppgavene dine.';

  @override
  String connectAgentNamed(String name) {
    return 'Koble til $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Nøkkelen «$name» er opprettet';
  }

  @override
  String get connectAgentPrepareFailed => 'Kunne ikke lage nøkkelen. Sjekk tilkoblingen og prøv igjen.';

  @override
  String get copyPrompt => 'Kopier ledetekst';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Tilbakekall nøkkelen til $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name mister tilgangen til Omi-minnet ditt med en gang.';
  }

  @override
  String get reconnect => 'Koble til på nytt';

  @override
  String get chatGptNeedsReconnect => 'Trenger mer tilgang. Koble til på nytt for å fikse det.';

  @override
  String get summaryNotSummarizedYet => 'Ikke oppsummert ennå';

  @override
  String get summaryEmptyStateBody => 'Omi kan gjøre denne samtalen om til en oversikt, hovedpunkter og oppgaver.';

  @override
  String get summaryWithOmi => 'Oppsummer med Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Oppsummer med $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Bruk en annen mal';

  @override
  String get summaryFromTheTranscript => 'Fra transkripsjonen';

  @override
  String get summaryReadFullTranscript => 'Les hele transkripsjonen';

  @override
  String get summarySheetTitle => 'Oppsummer med';

  @override
  String get summaryOmiTemplateSubtitle => 'Oversikt, hovedpunkter og oppgaver';

  @override
  String get summaryYourTemplates => 'Dine maler';

  @override
  String get summarySuggestedTemplates => 'Foreslått for denne samtalen';

  @override
  String get summaryBrowseTemplates => 'Bla gjennom maler';

  @override
  String get summaryCreateYourOwn => 'Lag din egen';

  @override
  String get summaryUseForNewConversations => 'Gjør dette til min standard';

  @override
  String get summaryTemplatesLoadFailed => 'Kunne ikke laste inn malene dine. Omi fungerer fortsatt.';

  @override
  String get summaryNoTemplatesYet => 'Du har ikke lagt til noen maler ennå. Bla gjennom noen, eller lag din egen.';

  @override
  String summarySummarizingWith(String name) {
    return 'Oppsummerer med $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name kunne ikke fullføre';
  }

  @override
  String get summaryTemplateFailedBody => 'Malen returnerte ingen oppsummering for denne samtalen.';

  @override
  String get summaryWithOmiInstead => 'Oppsummer med Omi i stedet';

  @override
  String get summaryBusyTitle => 'Behandles fortsatt';

  @override
  String get summaryBusyBody => 'Omi jobber allerede med denne samtalen. Oppsummeringen vises her når den er ferdig.';

  @override
  String get summaryTranscriptionPendingTitle => 'Ikke transkribert ennå';

  @override
  String get summaryTranscriptionPendingBody => 'Oppsummeringen vises når transkripsjonen er klar.';

  @override
  String get summaryCheckAgain => 'Sjekk igjen';

  @override
  String get summaryLimitTitle => 'Grensen for oppsummeringer er nådd';

  @override
  String get summaryLimitBody => 'Du har generert flere oppsummeringer på nytt den siste timen. Prøv igjen senere.';

  @override
  String get summaryFailedTitle => 'Kunne ikke oppsummere';

  @override
  String get summaryProviderQuota => 'Fyll på saldoen hos AI-leverandøren din eller sjekk kvoten.';

  @override
  String get summaryProviderRateLimit =>
      'AI-leverandøren din begrenser hvor ofte du kan sende forespørsler. Prøv igjen senere.';

  @override
  String get summaryProviderInvalidKey => 'Oppdater API-nøkkelen til AI-leverandøren din i innstillingene.';

  @override
  String get summaryFailedBody => 'Noe gikk galt under oppsummeringen av denne samtalen.';

  @override
  String get noContentToDisplay => 'Ingen innhold å vise';

  @override
  String get processingTakingLonger => 'Jobber fortsatt — dette tar lengre tid enn vanlig.';

  @override
  String get onDeviceAtCapTitle => 'Du har nådd grensen for denne måneden';

  @override
  String get onDeviceAtCapBody => 'Omi tar fortsatt opp. Velg hvordan resten av måneden skal transkriberes.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Bruken din nullstilles $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Transkriber på denne telefonen';

  @override
  String get onDeviceIncluded => 'Inkludert';

  @override
  String get onDeviceOptionChargingBody => 'Kjører mens telefonen lader.';

  @override
  String get onDeviceUpgradeBody => 'Oppgrader til Omi Pro for å skille talere og få høyere nøyaktighet';

  @override
  String get onDeviceAtCapFooter => 'Ingenting går tapt uansett. Du kan endre dette i Innstillinger › Transkripsjon.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Trinn $step av $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi laster ned en talemodell én gang. Etter det blir opptakene dine til tekst her, uten å telle mot bruken din.';

  @override
  String get onDeviceSpeechModel => 'Talemodell';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Laster ned via Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Laster ned · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Omtrent $time igjen';
  }

  @override
  String get onDeviceWaitingForWifi => 'Venter på Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Nedlastingen ble ikke fullført';

  @override
  String get onDeviceModelNotDownloaded => 'Ikke lastet ned';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Installert · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Ikke tilgjengelig på denne telefonen ennå';

  @override
  String get onDeviceSetupKeepRecording => 'Fortsett å ta opp mens den lastes ned. Ingenting venter på dette.';

  @override
  String get onDeviceSetupAudioStays => 'Lyden blir værende på telefonen til den er transkribert.';

  @override
  String get onDeviceWifiOnly => 'Last ned bare via Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Last ned talemodell';

  @override
  String get onDeviceScheduleTitle => 'Når skal det transkriberes';

  @override
  String get onDeviceScheduleHeadline => 'Når skal Omi transkribere?';

  @override
  String get onDeviceScheduleBody => 'Du kan endre dette når som helst.';

  @override
  String get onDeviceScheduleCharging => 'Under lading';

  @override
  String get onDeviceScheduleChargingBody =>
      'Transkripsjonene dukker opp etter at du kobler til laderen, vanligvis i løpet av natten.';

  @override
  String get onDeviceBatteryAlmostNone => 'Batteri: nesten ingenting';

  @override
  String get onDeviceScheduleHours => 'Med noen timers mellomrom';

  @override
  String get onDeviceScheduleHoursBody =>
      'Tar igjen etterslepet i korte økter på batteri, så transkripsjonene ligger sjelden mer enn noen timer etter.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Batteri: omtrent $percent% per dag';
  }

  @override
  String get onDeviceScheduleLive => 'Mens du snakker';

  @override
  String get onDeviceScheduleLiveBody => 'Transkriberer jevnlig mens Omi er åpen.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Batteri: omtrent $percent% per time samtale';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration venter på transkribering';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'De blir klare etter at du setter telefonen til lading. Opptaket fortsetter som normalt.';

  @override
  String get onDeviceQueueHoursBody =>
      'Omi tar igjen etterslepet med noen timers mellomrom. Opptaket fortsetter som normalt.';

  @override
  String get onDeviceQueueLowBatteryBody => 'Venter på lader fordi batteriet er lavt. Opptaket fortsetter som normalt.';

  @override
  String get onDeviceTranscribeNow => 'Transkriber nå';

  @override
  String get onDeviceUsesBattery => 'Bruker batteri';

  @override
  String get onDeviceTranscribing => 'Transkriberer…';

  @override
  String get onDeviceWaitingForCharger => 'Venter på lader';

  @override
  String get onDeviceWaitingToTranscribe => 'Venter på transkribering';

  @override
  String get onDeviceWaitingForSetup => 'Lagret, venter på oppsett';

  @override
  String get onDeviceTranscribedOnIphone => 'Transkribert på denne iPhonen';

  @override
  String get onDeviceTranscribedOnPhone => 'Transkribert på denne telefonen';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Transkribert og oppsummert på denne iPhonen';

  @override
  String get onDeviceSummarizedByCloud => 'Oppsummert av Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Hvorfor dette ble gjort på telefonen din';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'Du nådde grensen for denne måneden, så Omi transkriberte dette på telefonen din.';

  @override
  String get onDeviceWhySavingLiveHours => 'Du valgte å transkribere på denne telefonen for å spare bruk.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Sammendraget ble også skrevet på denne iPhonen.';

  @override
  String get onDeviceWhyNoSummary =>
      'Det finnes ikke noe sammendrag fordi sammendrag for transkripsjoner på enheten er slått av.';

  @override
  String get onDeviceWhyCloudTitle => 'Hvorfor Omi Cloud skrev dette sammendraget';

  @override
  String get onDeviceWhyCloudIphone =>
      'Denne iPhonen kan ikke lage sammendrag selv (det krever iPhone 15 Pro eller nyere). Transkripsjonen ble laget på telefonen din, og bare teksten ble sendt til Omi for å oppsummeres. Det teller ikke mot bruken din.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Denne telefonen kan ikke lage sammendrag selv. Transkripsjonen ble laget på telefonen din, og bare teksten ble sendt til Omi for å oppsummeres. Det teller ikke mot bruken din.';

  @override
  String get onDeviceRedoWithCloud => 'Gjør på nytt med Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Oppgrader til Omi Pro for å skille talere og få høyere nøyaktighet';

  @override
  String get onDeviceKeepEverything => 'Hopp over sammendrag av transkripsjoner laget på enheten';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Transkripsjoner på enheten får ikke automatisk sammendrag. Omi kan fortsatt motta lyd fra direktetranskripsjon og skysynkronisering, og tekst når du chatter, redigerer eller slår av denne innstillingen.';

  @override
  String get onDeviceAfterLiveHours => 'Når du når grensen din';

  @override
  String get onDeviceWhen => 'Når';

  @override
  String get onDeviceSummaries => 'Sammendrag';

  @override
  String get onDeviceSummariesOnIphone => 'På denne iPhonen';

  @override
  String get onDeviceSummariesCloud => 'Av Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Transkriber alltid på denne telefonen';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Sparer bruken din. Ingen talermerker.';

  @override
  String get onDeviceOnThisPhone => 'På denne telefonen';

  @override
  String get onDeviceAudioWaiting => 'Lyd som venter på telefonen';

  @override
  String get onDeviceRemoveModel => 'Fjern talemodell';

  @override
  String get onDeviceRemoveModelTitle => 'Fjerne talemodellen?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Opptak venter på denne telefonen til du laster den ned igjen eller bruken nullstilles.';

  @override
  String get onDeviceRemove => 'Fjern';

  @override
  String get onDeviceFinishSetupTitle => 'Fullfør oppsettet for å se transkripsjonene dine';

  @override
  String get onDeviceFinishSetupBody =>
      'Du har nådd grensen for denne måneden. Omi tar fortsatt opp og lagrer lyd på telefonen din. Last ned talemodellen, så tar den igjen det som mangler.';

  @override
  String onDeviceDownloadSize(String size) {
    return '$size nedlasting';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Denne telefonen kan ikke kjøre talemodellen ennå. Lyden forblir lagret til bruken nullstilles eller du oppgraderer.';

  @override
  String get onDeviceEntrySubtitle => 'Når du når grensen, transkriber på denne telefonen';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% brukt · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% brukt · omtrent $hours timer opptak igjen · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Få mer bruk';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Gjør tale klar · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Opptak, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Venter på transkripsjon';
  }

  @override
  String get heldAudioLiveTitle => 'Skytranskripsjon er satt på pause';

  @override
  String get heldAudioLiveBody => 'Du har nådd grensen for denne måneden. Omi fortsetter å ta opp.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes min tatt opp siden grensen';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration venter';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration venter på transkribering';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'og $count til',
      one: 'og 1 til',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Transkriberer opptakene dine som venter';

  @override
  String get processingPaused => 'Behandlingen er satt på pause. Du har nådd denne månedens grense.';

  @override
  String get processingStored => 'Opptakene dine er lagret for senere.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent % av denne månedens tid.';
  }

  @override
  String get processingNewestFirst =>
      'Vi behandler de nyeste opptakene først, så langt kvoten rekker. Resten vil fortsatt vente.';

  @override
  String get processingProgress => 'Behandler ventende opptak…';

  @override
  String get waitingForTranscriptionAllowance => 'Venter på ledig transkripsjonskvote';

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
    return '$saved av $total lyd lagret';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi tar fortsatt opp';

  @override
  String get episodeNow => 'Nå';

  @override
  String episodeLiveFor(String duration) {
    return 'Direkte · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count øyeblikk',
      one: '1 øyeblikk',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Øyeblikk';

  @override
  String get episodeFollowUps => 'Oppfølging';

  @override
  String get episodeOpenTranscript => 'Åpne utskrift';

  @override
  String get episodeSoFar => 'Så langt';

  @override
  String get episodeUpdatedJustNow => 'Oppdatert nå nettopp · fullstendige notater til slutt';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Oppdatert for $minutes min siden · fullstendige notater til slutt';
  }

  @override
  String get episodeNotesUnavailable => 'Løpende notater oppdateres ikke. Se transkripsjonen foreløpig.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Tar opp · $duration';
  }

  @override
  String get episodePrevious => 'Forrige episode';

  @override
  String captureChunksPending(int pending) {
    return 'Ventende deler: $pending';
  }

  @override
  String get episodeNotesSoon => 'Notatene vises etter de første minuttene av samtalen.';

  @override
  String get episodeWrapUpNow => 'Avslutt nå';

  @override
  String get episodeWrapsUpHint => 'Omi avslutter dette når du går videre';

  @override
  String episodeTaskCaptured(String text) {
    return 'Oppgave fanget opp: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Påminnelse fanget opp: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Oppgave lagret: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'legger til $duration fra Omi-en din';
  }

  @override
  String get episodeListeningNow => 'Lytter nå';

  @override
  String get deviceHeardToday => 'Hørt i dag';

  @override
  String get deviceToSync => 'å synkronisere';

  @override
  String get deviceRightNow => 'Akkurat nå';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Direkte episode · $duration';
  }

  @override
  String get deviceCatchingUp => 'Tar igjen';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done av $total min';
  }

  @override
  String get deviceControls => 'Kontroller';

  @override
  String homeBackgroundLine(String items) {
    return 'Også: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Trykk på knappen på Omi';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Ett kort trykk. Spør deretter om hva som helst.';

  @override
  String get deviceOnboardingAskNowTitle => 'Still spørsmålet ditt';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Si det høyt. Omi lytter.';

  @override
  String get deviceOnboardingPressAgainHint => 'Ferdig? Trykk på knappen igjen for å sende.';

  @override
  String trialUpsellTitle(int days) {
    return 'Prøv Omi Pro gratis i $days dager';
  }

  @override
  String get trialUpsellCardNote => 'Legg til et kort for å starte. Du betaler ingenting i dag.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Etter $days dager starter det betalte abonnementet til prisen nedenfor, med mindre du avbryter før. Avbryt under Innstillinger > Abonnement og forbruk.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Få $days dagers prøveperiode';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Start din gratis prøveperiode på $days dager';
  }

  @override
  String get pairingPowerOnTitle => 'Slå på Omi-en din';

  @override
  String get pairingPowerOnSubtitle => 'Trykk én gang på knappen og hold den nær telefonen.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Det var alt. Omi fortsetter å ta opp samtalene dine i bakgrunnen.';

  @override
  String get noThanks => 'Nei takk';

  @override
  String get recapInTheBackground => 'I bakgrunnen';

  @override
  String retentionOfferAccept(int percent) {
    return 'Bli med $percent % rabatt';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Bli og betal $price i måneden de neste $months månedene.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Ferdig. $percent % rabatt de neste $months månedene.';
  }

  @override
  String get othersSpeakerLabel => 'Andre';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Ferdig';

  @override
  String get openLoopAnswerRemind => 'Minn meg senere';

  @override
  String get openLoopAnswerDrop => 'Dropp det';

  @override
  String get syncRejectionInvalidDate => 'Ugyldig opptaksdato';

  @override
  String get syncDeleteKeptUploading => 'Noen deler lastes fortsatt opp og ble beholdt';

  @override
  String get syncRejectionServer => 'Avvist av serveren';

  @override
  String get syncRejectionTooLarge => 'For stor';

  @override
  String get syncCardUploadsPaused => 'Opplastinger er satt på pause en stund. De fortsetter automatisk.';

  @override
  String episodeContinues(Object title) {
    return 'Fortsetter «$title»';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· siden $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Notater begynner når den endelige utskriften kommer.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Endelig utskrift omtrent $duration bak';
  }

  @override
  String get livePreviewCatchingUp => 'Endelig utskrift tar igjen';

  @override
  String get livePreviewNoEngineBody => 'Ordene dine vises her ett til to minutter etter at du har sagt dem.';

  @override
  String get livePreviewOnPhoneDivider => 'Akkurat nå, på denne telefonen';

  @override
  String get livePreviewTurnOnLiveText => 'Slå på direkte tekst';

  @override
  String get onTheWayUploadsByItself => 'Laster opp av seg selv. Samtaler dukker opp etter hvert som det kommer frem.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Laster opp av seg selv når du er på nett igjen. Samtaler dukker opp etter hvert som det kommer frem.';

  @override
  String get onTheWayDayUploading => 'Laster opp';

  @override
  String get onTheWayDayNext => 'Neste';

  @override
  String get onTheWayDayQueued => 'I kø';

  @override
  String get onTheWayNoDate => 'Ingen dato';

  @override
  String get onTheWayFootnote =>
      'Opptak som feiler, prøver på nytt i bakgrunnen. Alt vi ikke får transkribert, rapporteres automatisk til oss.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count opptak er ikke lastet opp ennå. Hvis du sletter nå, mister du dem — hold appen åpen til opplastingen er fullført.',
      one:
          '1 opptak er ikke lastet opp ennå. Hvis du sletter nå, mister du det — hold appen åpen til opplastingen er fullført.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Se hva som skjer med dataene dine før du går videre.';

  @override
  String get deletePauseConfirmation => 'Omi er satt på pause. Gjenoppta opptaket når som helst.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak behandles fortsatt. De beholdes på kontoen din i ytterligere ',
      one: '1 opptak behandles fortsatt. Det beholdes på kontoen din i ytterligere ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days dager.',
      one: '1 dag.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Minnene og samtalene dine blir slettet etter $days dager.',
      one: 'Minnene og samtalene dine blir slettet etter 1 dag.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Appene og integrasjonene dine kobles fra umiddelbart.';

  @override
  String get deleteSubscriptionImmediately => 'Abonnementet ditt avsluttes umiddelbart.';

  @override
  String get deleteRestoreTitle => 'Kontoen din venter på sletting';

  @override
  String get deleteRestoreSubtitle => 'Har du ombestemt deg? Gjenopprett kontoen før den slettes.';

  @override
  String get deleteRestoreKeepData => 'Gjenopprett minnene og samtalene dine.';

  @override
  String get deleteRestoreBillingNotice =>
      'Abonnementet ditt forblir avsluttet. Koble til apper og integrasjoner på nytt etter at du har gjenopprettet kontoen.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Du har $days dager igjen for å gjenopprette kontoen din.',
      one: 'Du har 1 dag igjen for å gjenopprette kontoen din.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Gjenopprett kontoen min';

  @override
  String get deleteFinishButton => 'Fullfør slettingen';

  @override
  String get deleteFinishNowButton => 'Slett kontoen min nå';

  @override
  String get deleteFinishNowWarning =>
      'Dette avslutter perioden for kontogjenoppretting. Kontoen din og opptakene dine blir slettet permanent.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Du har mindre enn en dag igjen for å gjenopprette kontoen din.';

  @override
  String get deleteFinishNowTitle => 'Slette kontoen din?';

  @override
  String get syncHealthAlerts => 'Synkroniseringsvarsler';

  @override
  String get syncHealthAlertsDescription => 'Varsle hvis Omi ikke har synkronisert opptak på over et døgn';

  @override
  String get syncStallAlertTitle => 'Omi synkroniserer ikke';

  @override
  String syncStallAlertBody(int hours) {
    return 'Det er ikke synkronisert opptak fra Omi-en din på over $hours timer. Åpne Omi for å sjekke enhetens tilkobling.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi synkroniserer ikke';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Ingen opptak synkronisert på over $hours timer';
  }

  @override
  String get yearlySwitchTitle => 'Bytt til årlig';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Spar $amount i året';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Spar $amount i året med årlig betaling';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Årlig: $monthly/md. det første året';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Faktureres årlig: $price det første året, deretter $yearly i året';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Samme abonnement, betalt én gang i året';

  @override
  String get yearlySwitchPlanLabel => 'Abonnement';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price i året';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Første år';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/md., $price årlig';
  }

  @override
  String get yearlySwitchDueToday => 'Forfaller i dag';

  @override
  String get yearlySwitchRenews => 'Fornyes';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date til $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Inkluderer kreditt for resten av denne måneden.';

  @override
  String get yearlySwitchDeclined => 'Betalingen ble avvist. Du betaler fortsatt månedlig.';

  @override
  String get yearlySwitchFailed => 'Kunne ikke bytte. Du betaler fortsatt månedlig.';

  @override
  String get yearlySwitchPreviewFailed => 'Kunne ikke laste inn prisen.';

  @override
  String get yearlySwitchUnavailable => 'Årlig betaling er ikke tilgjengelig for abonnementet ditt akkurat nå.';

  @override
  String get yearlySwitchDoneTitle => 'Du betaler nå årlig';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return '$amount belastet i dag. Fornyes $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Send meldingen i $app. Denne skjermen oppdateres så snart Omi får den.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Få en ny kode og send den fra $app.';
  }

  @override
  String get episodeWritingNotes => 'Skriver notater…';

  @override
  String get homeStepTranscribing => 'Transkriberer…';

  @override
  String get episodeWritingNotesDetail => 'Vi gjør først ferdig transkripsjonen. Du kan forlate denne siden.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Dekker frem til $time · fullstendige notater til slutt';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Transkribert frem til $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration lagret';
  }

  @override
  String get liveAudioSavedDetail => 'Talere og den endelige transkripsjonen dukker opp her under opplasting.';

  @override
  String get searchNoiseFilter => 'Korte klipp';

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
  String get reviewChangeSeeEvidence => 'Se belegg';

  @override
  String get reviewChangeViewTask => 'Vis oppgave';

  @override
  String get dreamReportShadowBanner =>
      'Forhåndsvisning: Dream viser hva som ville blitt endret, men ingenting i kontoen din endres ennå.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Leste $records elementer · $tokens tokens';
  }

  @override
  String get dreamReportFeedback => 'Rapportert til Omi-teamet';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count av $limit kjøringer i dag';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count endringer venter',
      one: '1 endring venter',
      zero: 'Ingen endringer venter',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count eldre endringer hoppet over',
      one: '1 eldre endring hoppet over',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rapporter holdt tilbake av personvernhensyn',
      one: '1 rapport holdt tilbake av personvernhensyn',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → telefon';

  @override
  String get syncStepLabelUpload => 'Opplasting';

  @override
  String get syncStepLabelTranscribe => 'Transkriber';

  @override
  String get syncDetailsForSupport => 'Til kundestøtte';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Utarbeidet på telefonen din mens du snakker. De fullstendige notatene kommer med den endelige utskriften.';

  @override
  String get episodeOnThisPhone => 'På denne telefonen';

  @override
  String get livePreviewNoEngineTitle => 'Tar opp trygt';

  @override
  String get onTheWayDetailsForSupport => 'Detaljer for kundestøtte';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count korte klipp skjult',
      one: '1 kort klipp skjult',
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
      other: 'Skjul $count korte klipp',
      one: 'Skjul 1 kort klipp',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Bruk på hele opptaket';

  @override
  String get speakerSelectionChanged => 'Taleren er endret. Velg linjene på nytt.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Opptaket er for stort. Velg færre linjer i én samtale.',
        'partial': 'Noen linjer ble lagret. Velg de resterende og prøv igjen.',
        'other': 'Noen linjer ble lagret. Velg de resterende og prøv igjen.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Endret navn på $count linjer bare i de tilgjengelige samtalene.',
      one: 'Endret navn på 1 linjer bare i de tilgjengelige samtalene.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Andre linjer med denne stemmen (opptakets omfang er ubekreftet)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Fullfører…';

  @override
  String get buildAndShareApp => 'Bygg og del din egendefinerte app';

  @override
  String get membersAndCounting => '8000+ medlemmer og tallet øker.';

  @override
  String get privacyIntro =>
      'Hos Omi er vi opptatt av å beskytte ditt personvern. Denne siden lar deg kontrollere hvordan dataene dine lagres og brukes.';

  @override
  String get dataProtectionDesc =>
      'Dataene dine er sikret som standard med sterk kryptering. Se gjennom innstillingene dine og fremtidige personvernalternativer nedenfor.';

  @override
  String get transcriptionConfig => 'Konfigurer STT-leverandør';

  @override
  String get importDataConfig => 'Importer data fra andre kilder';

  @override
  String get understandingSubtitle => 'Ord forstått fra samtalene dine.';

  @override
  String get rememberingSubtitle => 'Fakta og detaljer husket for deg.';

  @override
  String get debugLogsDesc => 'Hjelper med å diagnostisere problemer';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Dette vil slette alle utledede kunnskapsdata (noder og forbindelser). De originale minnene dine vil forbli trygge. Grafen vil bli gjenoppbygget over tid eller ved neste forespørsel.';

  @override
  String get deleteKnowledgeGraphDesc => 'Tøm alle noder og forbindelser';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Etter hvert som modellen vår forbedres, kan vi gi bedre transkripsjon av opptakene dine.';

  @override
  String get bestInClassTranscription => 'Beste transkripsjon i sin klasse uten oppsett';

  @override
  String get optimizedForConversation => 'Optimalisert for samtaler';

  @override
  String get highAccuracy => 'Høy nøyaktighet';

  @override
  String get privacyFirst => 'Personvern først';

  @override
  String get keepGoing => 'Fortsett, du gjør det bra';

  @override
  String get personalGrowthJourney => 'Din personlige vekstreise med AI som lytter til hvert ord.';

  @override
  String get memoryAllowUse => 'Tillat bruk';

  @override
  String get memoryDontUse => 'Ikke bruk';

  @override
  String get alwaysInContext => 'Alltid i kontekst';

  @override
  String get firmwareBatteryAbove15 => 'Batteri over 15%';

  @override
  String get configureSttProvider => 'Konfigurer STT-leverandør';

  @override
  String get clearAllNodesAndConnections => 'Tøm alle noder og tilkoblinger';

  @override
  String get welcomeToOmiDescription =>
      'Velkommen til Omi! Din AI-følgesvenn er klar til å hjelpe deg med samtaler, oppgaver og mer.';

  @override
  String get conversationsProcessedAutomatically => 'Samtaler behandles automatisk';

  @override
  String get getInsightsInstantly => 'Få innsikt og sammendrag øyeblikkelig';

  @override
  String get dailyScoreDescription => 'En poengsum for å hjelpe deg\nå fokusere bedre på utførelse.';

  @override
  String get startConversation => 'Start en samtale og la magien begynne';

  @override
  String get wearableAiCompanion => 'Bærbar AI-følgesvenn';

  @override
  String get organizeAndControlMemories => 'Organiser og kontroller minnene dine';

  @override
  String get setAllMemoriesToPrivate => 'Sett alle minner til privat synlighet';

  @override
  String get setAllMemoriesToPublic => 'Sett alle minner til offentlig synlighet';

  @override
  String get selectPreferredLanguageForBestExperience => 'Velg ditt foretrukne språk for den beste Omi-opplevelsen';

  @override
  String get enableFeaturesForBestExperience => 'Aktiver funksjoner for den beste Omi-opplevelsen på enheten din.';

  @override
  String get deliveryTimeDescription => 'Når du skal motta det daglige sammendraget';

  @override
  String get configureSTTProvider => 'Konfigurer STT-leverandør';

  @override
  String get setConversationEndDescription => 'Angi når samtaler avsluttes automatisk';

  @override
  String get clearNodesDescription => 'Tøm alle noder og tilkoblinger';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Dette sletter alle avledede kunnskapsgrafdata. Dine opprinnelige minner forblir trygge.';

  @override
  String get createAndShareYourApp => 'Lag og del appen din';

  @override
  String get e2eeDescription =>
      'Ende-til-ende-kryptering er gullstandarden for personvern. Når det er aktivert, krypteres dataene dine på enheten din før de sendes til serverne våre. Dette betyr at ingen, ikke engang Omi, kan få tilgang til innholdet ditt.';

  @override
  String get secureEncryptionDescription =>
      'Dataene dine er kryptert med en nøkkel som er unik for deg på våre servere, hostet på Google Cloud. Dette betyr at råinnholdet ditt er utilgjengelig for alle, inkludert Omi-ansatte eller Google, direkte fra databasen.';

  @override
  String get e2eeCardDescription =>
      'Aktiver for maksimal sikkerhet der bare du har tilgang til dataene dine. Trykk for å lære mer.';

  @override
  String get yourOmiUnleashed => 'Din Omi, frigjort. Bli ubegrenset for uendelige muligheter.';

  @override
  String get privacyIntroText =>
      'Hos Omi tar vi ditt personvern veldig alvorlig. Vi ønsker å være transparente om dataene vi samler inn og hvordan vi bruker dem. Her er det du trenger å vite:';

  @override
  String get commitmentText =>
      'Vi er forpliktet til å bruke dataene vi samler inn kun for å gjøre Omi til et bedre produkt for deg. Ditt personvern og din tillit er av største betydning for oss.';

  @override
  String get thankYouText =>
      'Takk for at du er en verdsatt bruker av Omi. Hvis du har spørsmål eller bekymringer, ta gjerne kontakt med oss på team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Dette vil slette alle avledede kunnskapsgrafdata (noder og forbindelser). Dine originale minner vil forbli trygge. Grafen vil gjenoppbygges over tid eller ved neste forespørsel.';

  @override
  String get howPeopleWorks =>
      'Når en person er opprettet, kan du gå til en samtaletranskript og tildele dem deres tilsvarende segmenter, på den måten vil Omi også kunne gjenkjenne deres tale!';

  @override
  String get buildAndShareYourCustomApp => 'Bygg og del din tilpassede app';

  @override
  String get onboardingChooseYourPreference => 'Velg dine preferanser';

  @override
  String get onboardingGrantRequiredAccess => 'Gi nødvendig tilgang';

  @override
  String get apiEnvironmentDescription => 'Velg hvilken server du vil koble til';

  @override
  String get phoneCallsUpsellFeature4 => 'Samtalene dine forblir private og sikre';

  @override
  String get omisStorageDesc =>
      'Når din Omi ikke er koblet til telefonen, lagrer den lyd lokalt i det innebygde minnet. Du mister aldri et opptak.';

  @override
  String get permissionsSetupDescription => 'Aktiver noen tillatelser slik at Omi kan gjøre sin magi.';

  @override
  String get architectSubtitle => 'Avansert AI — tusenvis av samtaler + agentautomatisering';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current av $total';
  }

  @override
  String get newestFirst => 'Nyeste først';

  @override
  String get backgroundModeNote => 'Fungerer foreløpig bare med Omi-enheter og forbedres kontinuerlig.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Ikke fanget opp ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'En rask sjekk av stemmer fra de siste to dagene';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Transkripsjoner i kø $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi sender ikke lyd — trykk for å koble til igjen';

  @override
  String get capturePendantDisconnectedDetail =>
      'Anhenget mistet forbindelsen til denne telefonen. Omi kobler til igjen av seg selv når anhenget er på og i nærheten. Alt som ble tatt opp før dette, er trygt.';

  @override
  String get capturePendantDisconnectedShort => 'Omi kobler til igjen av seg selv';

  @override
  String pinPersonSubtitle(String name) {
    return 'Behold $name og forvent dem i samtalene dine';
  }

  @override
  String get pinPersonHonestLine => 'Omi spør før lignende stemmer matches.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Ja øker sikkerheten for $name.';
  }

  @override
  String get localCopiesSection => 'Lokale kopier';

  @override
  String get forYou => 'For deg';

  @override
  String get stopThese => 'Stopp disse';

  @override
  String get addToTasks => 'Legg til i Oppgaver';

  @override
  String get showInTranscript => 'Vis transkripsjon';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Frist omtrent $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Foreløpig frist $date';
  }

  @override
  String get openTask => 'Åpne oppgave';

  @override
  String get completeTask => 'Fullfør oppgave';

  @override
  String get reopenTask => 'Åpne oppgave på nytt';

  @override
  String get addingToTasks => 'Legger til i Oppgaver';

  @override
  String get taskAddedToTasks => 'Oppgave opprettet';

  @override
  String get completedStatus => 'Fullført';

  @override
  String get notCompletedStatus => 'Ventende';

  @override
  String get referralAffiliate => 'Partnerprogram';

  @override
  String get referralCampaignTerms =>
      'Venner får 10% rabatt på Omi-enheter. Kjøp fra de første 2 forskjellige vennene låser opp 2 måneder Pro, kjøp fra de neste 3 forskjellige vennene gir 3 til. Maksimalt 5 venner og 5 måneder totalt.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months måneder Pro · $count/$target kjøp';
  }

  @override
  String get referralClaim => 'Hent belønning';

  @override
  String referralClaimed(int months) {
    return '$months Pro-måneder hentet';
  }

  @override
  String get referralRewardPending => 'Belønningen lagres til det betalte abonnementet ditt utløper.';

  @override
  String get referralCampaignTitle => 'Anbefal Omi. Få gratis Pro.';

  @override
  String get referralCampaignSubtitle => '10 % rabatt på Omi for dem. Opptil 5 måneder Pro for deg.';

  @override
  String get referralShareInvite => 'Del invitasjon';

  @override
  String get referralYourRewards => 'Dine belønninger';

  @override
  String get referralRewardFirstTitle => '2 måneder Pro';

  @override
  String get referralRewardFirstDetail => 'Når 2 venner kjøper Omi';

  @override
  String get referralRewardSecondTitle => '3 måneder til';

  @override
  String get referralRewardSecondDetail => 'Når 3 venner til kjøper';

  @override
  String get referralClaimShort => 'Løs inn';

  @override
  String get paymentDeclinedTitle => 'Kortet ditt ble avvist';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Oppdater kortet, eller få $plan tilbake for $price i måneden';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Den årlige betalingen din på $yearly gikk ikke gjennom. Den $date eller senere flytter vi deg til månedsabonnementet til $monthly per måned. Oppdater kortet ditt for å beholde årsabonnementet, eller si opp i $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Du har nå månedsabonnementet';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date ble $price belastet, og abonnementet fornyes hver måned. Si opp i $settings. Skriv til $email for refusjon.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Omi-abonnementet ditt startet ikke. Oppdater kortet ditt for å slå det på.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Oppdater kortet for å beholde $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Oppdater kortet for å få $plan tilbake';
  }

  @override
  String get hasLinkedTasksLabel => 'Har tilknyttede oppgaver';

  @override
  String get hasTasksFilter => 'Med oppgaver';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Oppdateringen ble ikke installert. Anhenget ditt fungerer fortsatt på gjeldende fastvare ($version). Kontakt kundestøtte i stedet for å prøve oppdateringen på nytt.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Bytt til månedlig';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price i måneden';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Erstatter den ubetalte årlige betalingen på $yearly. Fornyes månedlig. Si opp når som helst.';
  }

  @override
  String get monthlySwitchDeclined => 'Betalingen ble avvist. Abonnementet ditt er ikke endret.';

  @override
  String get monthlySwitchUnavailable => 'Bytte er ikke tilgjengelig akkurat nå. Oppdater kortet i stedet.';

  @override
  String get monthlySwitchDoneTitle => 'Du betaler nå månedlig';

  @override
  String monthlySwitchDoneBody(String price) {
    return '$price betalt i dag. Fornyes månedlig.';
  }

  @override
  String get processingDeleteScopeChanged => 'Behandlingslisten er endret. Se gjennom listen og prøv igjen.';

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
      one: '$limitString gratis minutt',
    );
    return '$usedString av $_temp0 brukt';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Tilbakestilles $date';
  }

  @override
  String get freeCapBody => 'Gratis transkribering i skyen er satt på pause.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Ubegrenset transkripsjon i skyen';

  @override
  String get freeCapProAccuracy => 'Best nøyaktighet';

  @override
  String get freeCapProWaiting => 'Transkriberer ventende opptak';

  @override
  String get planChoiceRowTitle => 'Velg hvordan du vil fortsette å transkribere';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro eller på denne telefonen';

  @override
  String get freeCapPhoneSubtitle => 'Gratis. Forblir på til du bytter tilbake.';

  @override
  String get transcribingOnThisPhone => 'Transkriberer på denne telefonen';

  @override
  String get getPro => 'Få Pro';

  @override
  String get unlock => 'Lås opp';

  @override
  String get transcribeWith => 'Transkriber med';

  @override
  String get omiCloud => 'Omi-sky';

  @override
  String get thisPhone => 'Denne telefonen';

  @override
  String get onDeviceReady => 'Klar';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return '$left av $limit min igjen · tilbakestilles $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes skyminutter tilgjengelig';
  }

  @override
  String get switchBack => 'Bytt tilbake';

  @override
  String get setUpThisPhone => 'Konfigurer denne telefonen';

  @override
  String get speechRecognition => 'Talegjenkjenning';

  @override
  String get audioStaysOnPhone => 'Lyden blir på telefonen din';

  @override
  String onDeviceModelDownloadSize(int size) {
    return '$size MB nedlasting';
  }

  @override
  String get downloadNow => 'Last ned nå';

  @override
  String get onWifiLater => 'Senere på Wi-Fi';

  @override
  String get conversationWritingSummary => 'Skriver sammendraget ditt…';

  @override
  String get onTheWayServerWork => 'Arbeid rapportert av serveren';

  @override
  String get finishNothingToProcess => 'Ingenting å behandle ennå.';

  @override
  String get finishStillProcessing => 'Behandles fortsatt. Den vises på Hjem.';

  @override
  String get finishBackToHome => 'Tilbake til Hjem';

  @override
  String get conversationSummaryWhenItEnds => 'Sammendrag når denne samtalen avsluttes';

  @override
  String get deviceUploadsWaitingOnServer => 'Opplastinger som venter på serveren';

  @override
  String get syncSectionUploaded => 'Lastet opp';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Lyden din er trygg på enheten eller telefonen din';

  @override
  String conversationSummaryThrough(String time) {
    return 'Sammendrag til $time';
  }

  @override
  String get conversationRecentTranscript => 'Siste transkripsjon';

  @override
  String get finishAlreadySaved => 'Allerede lagret. Den ligger på Hjem.';

  @override
  String get finishAudioNotReceived => 'Lyden er fortsatt på vei.';

  @override
  String get finishFailedOffline => 'Det fungerte ikke. Lyden din er trygg.';

  @override
  String get finishFailed => 'Det fungerte ikke. Lyden din er trygg.';

  @override
  String get micBlockedCannotRecord => 'Tillat bruk av mikrofonen for å ta opp.';

  @override
  String get couldNotStartRecording => 'Kunne ikke starte opptak.';

  @override
  String get restorePurchasesFailed => 'Kunne ikke sjekke abonnementet ditt.';

  @override
  String get firmwareCheckFailed => 'Kunne ikke søke etter oppdateringer.';

  @override
  String get conversationStillPublic => 'Den er fortsatt delt via lenke.';

  @override
  String get goalSaveFailed => 'Kunne ikke lagre målet ditt.';

  @override
  String get goalDeleteFailed => 'Kunne ikke slette. Målet er gjenopprettet.';

  @override
  String get goalsLoadFailed => 'Kunne ikke laste inn målene dine.';

  @override
  String get missingTargetEndedRecording => 'Opptaket er avsluttet.';

  @override
  String get missingTargetMemory => 'Det minnet er borte.';

  @override
  String get missingTargetTask => 'Den oppgaven er borte.';

  @override
  String get missingTargetConversation => 'Kunne ikke åpne denne samtalen.';

  @override
  String get couldNotRefreshConversations => 'Kunne ikke oppdatere.';

  @override
  String get connectDeviceForOfflineSync => 'Koble til Omi-en din for å synkronisere.';

  @override
  String get useDifferentAccountMessage =>
      'Du blir logget ut, og Omi-innstillingene på denne telefonen blir tilbakestilt.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Fant ikke brillene. Er de på?';

  @override
  String get couldNotMoveTask => 'Kunne ikke flytte oppgaven.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Slettet. $count låste oppgaver ble beholdt.',
      one: 'Slettet. 1 låst oppgave ble beholdt.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Kunne ikke lagre endringen.';

  @override
  String get couldNotLoadNotificationSettings => 'Kunne ikke laste inn innstillingene dine.';

  @override
  String get waitForOmiToFinish => 'Vent til Omi er ferdig.';

  @override
  String get voiceNoteTooShort => 'For kort. Hold inne for å ta opp.';

  @override
  String get submitAppMissingFields => 'Legg til navn, beskrivelse, bilde, kategori og funksjon for å sende inn.';

  @override
  String get appSetupNotFinished => 'Oppsettet er ikke fullført ennå.';

  @override
  String get finishNothingKeptTitle => 'Ingenting å ta vare på';

  @override
  String get submitAppFinishDetails => 'Fullfør detaljene for funksjon og pris ovenfor for å sende inn.';

  @override
  String get finishNothingNew => 'Ingenting nytt ennå.';

  @override
  String get takingLongerThanUsual => 'Dette tar lenger tid enn vanlig. Den dukker opp på Hjem.';

  @override
  String get couldNotCheckOnIt => 'Kunne ikke sjekke status. Prøv igjen.';

  @override
  String get upgradeToOpenThisOne => 'Oppgrader for å åpne denne.';

  @override
  String get missingTargetConversationGone => 'Den samtalen er slettet.';

  @override
  String get cantConnectRightNow => 'Får ikke kontakt akkurat nå.';

  @override
  String get loadOlderFailed => 'Kunne ikke laste inn eldre. Trykk for å prøve igjen.';

  @override
  String listeningWithDuration(String duration) {
    return 'Lytter · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Vent til den er avsluttet før du endrer den.';

  @override
  String get finishedSummaryReady => 'Oppsummeringen er klar';

  @override
  String get writingSummaryStatus => 'Skriver oppsummering…';

  @override
  String get stillWorkingOnIt => 'Jobber fortsatt med det.';

  @override
  String get deviceReadyToUse => 'Klar til bruk';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Fastvaren på enheten din er for gammel for denne oppdateringen. Kontakt kundestøtte for hjelp med å oppdatere enheten.';

  @override
  String get firmwareUpdateAppRequired =>
      'Denne fastvareoppdateringen krever en nyere Omi-app. Oppdater appen fra appbutikken din, og se etter oppdateringer på nytt.';

  @override
  String get quietPayerTitle => 'Ingen opptak på 5 dager';

  @override
  String get quietPayerMessage => 'Sjekk Omi-en din.';

  @override
  String get quietPayerCheck => 'Sjekk';

  @override
  String get playManageSubscription => 'Administrer abonnement';

  @override
  String get playBilledByGoogle => 'Faktureres via Google Play';

  @override
  String get playPurchasePending => 'Betalingen venter. Omi Pro starter så snart Google Play bekrefter den.';

  @override
  String get playRestoreOtherSignIn =>
      'Omi Pro er knyttet til en annen konto. Logg på med kontoen du brukte til kjøpet, eller kontakt kundestøtte.';

  @override
  String get playRestoreUnavailable => 'Vi kunne ikke bekrefte kjøpet. Prøv igjen eller kontakt kundestøtte.';

  @override
  String get playRestoreSwitch => 'Bytt konto';

  @override
  String get playRestoreSupport => 'Kontakt kundestøtte';

  @override
  String get playPurchaseOtherAccount => 'Dette Google Play-kjøpet tilhører en annen Omi-konto.';

  @override
  String get playPurchaseNotConfirmed => 'Vi kunne ikke bekrefte kjøpet ennå. Vi prøver igjen automatisk.';

  @override
  String get playRenewalTerms =>
      'Fornyes automatisk til prisen som vises, til du sier opp. Administrer eller si opp når som helst i Google Play.';

  @override
  String get playPaidAppUnavailable => 'Ikke tilgjengelig på Android';

  @override
  String get pageNotAvailableInApp => 'Denne siden er ikke tilgjengelig i appen.';

  @override
  String get shopOrderPlacedCheckEmail => 'Bestillingen er sendt. Sjekk e-posten din for bekreftelsen.';

  @override
  String get prepaidCodeOnlyEntry => 'Løs inn en forhåndsbetalt kode';

  @override
  String get prepaidCodeOnlyDiscountError => 'Bare fullt forhåndsbetalte koder kan løses inn her.';

  @override
  String get prepaidCodeEntry => 'Har du en kode?';

  @override
  String get prepaidCodeTitle => 'Løs inn en kode';

  @override
  String get prepaidCodeFieldHint => 'Skriv inn koden din';

  @override
  String get prepaidCodeRedeem => 'Løs inn';

  @override
  String get prepaidCodeRedeemed => 'Koden er løst inn';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Denne koden er ikke gyldig. Sjekk den og prøv igjen.',
        'used': 'Denne koden er allerede brukt.',
        'expired': 'Denne koden har utløpt.',
        'hasPlan':
            'Du har allerede et abonnement. Koden din ble ikke brukt. Løs den inn når abonnementet ditt slutter.',
        'notPrepaid': 'Denne koden kan ikke løses inn her. Bruk den når du velger et abonnement.',
        'notEligible': 'Denne koden kan ikke brukes på denne kontoen.',
        'rateLimited': 'For mange forsøk. Prøv igjen senere.',
        'other': 'Noe gikk galt. Prøv igjen.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Faktureres via omi.me. Avslutt her når som helst.';

  @override
  String get playStripeBilledOnWebShort => 'Faktureres via omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return '$plan-abonnementet ditt er satt på pause.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Enheten din har allerede den nyeste støttede fastvareversjonen';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Synkroniser opptakene dine først';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Noen opptak ligger fortsatt på enheten din. La dem fullføre synkroniseringen til telefonen din, og start deretter oppdateringen.';

  @override
  String get deleteFromServerTitle => 'Slette overalt?';

  @override
  String get deleteFromServerMessage =>
      'Dette opptaket er lastet opp, men ikke transkribert ennå. Når du sletter det, slettes også kopien på Omis servere permanent, så det blir aldri transkribert. Dette kan ikke angres.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Allerede transkribert. Slett samtalen for å fjerne det.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Opptaket blir fortsatt behandlet. Du kan slette samtalen når den vises.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Hvis du sletter her, fjernes kopien fra telefonen. Samtaler fra opptak som allerede er transkribert, beholdes.';

  @override
  String get batteryRestartToRefresh => 'Start Omi på nytt for å oppdatere verdien';

  @override
  String get transcriptHoldLineHint => 'Trykk og hold på en linje for å gi navn til den som snakker.';

  @override
  String get experimentalDesign => 'Eksperimentelt design';

  @override
  String get experimentalDesignDescription => 'Prøv det nye designet før det lanseres.';

  @override
  String get endConversationShort => 'Avslutt';

  @override
  String get storageUploadedTitle => 'Allerede lastet opp';

  @override
  String get storageUploadedSubtitle => 'Transkribert. Du mister ingenting ved å fjerne kopien på telefonen.';

  @override
  String get storageFreeUpSpace => 'Frigjør plass';

  @override
  String get storageNotUploadedTitle => 'Ikke lastet opp ennå';

  @override
  String get storageNotUploadedWarning => 'Sletter du lyden, er den borte for godt.';

  @override
  String get storageDeleteEverything => 'Slett alt';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Frigjøre $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Fjerner telefonens kopi av lyd som allerede er transkribert. Samtalene dine blir værende.';

  @override
  String get storageDeletePendingMessage =>
      'Denne lyden er ikke lastet opp og kan derfor ikke gjenopprettes. Synkroniseringen settes på pause mens den slettes.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Slette alle $duration med lyd?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Inkluderer $duration som ikke er lastet opp og ikke kan gjenopprettes. Synkroniseringen settes på pause mens den slettes.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Fjerner alle opptak som er lagret på denne telefonen. Samtalene dine blir værende.';

  @override
  String get storageClearStopping => 'Stopper synkronisering…';

  @override
  String storageClearDeleting(String progress) {
    return 'Sletter… $progress';
  }

  @override
  String get storageClearVerifying => 'Sjekker hva som er igjen…';

  @override
  String storageClearDone(String duration) {
    return 'Slettet $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Slettet $deleted. $remaining kunne ikke slettes.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration er fortsatt på Omi-en din. Koble den til og prøv igjen.';
  }

  @override
  String get storageClearFailed => 'Kunne ikke slette. Prøv igjen.';

  @override
  String get syncDetailsBeingChecked => 'Sikkerhetskopier av lagrede samtaler';

  @override
  String get consentPromisesTitle => 'Samtalene dine forblir dine';

  @override
  String get consentPromiseEncrypted => 'Kryptert under overføring og lagring.';

  @override
  String get consentPromiseOpenSource => 'Omi er åpen kildekode, så alle kan sjekke hva appen gjør.';

  @override
  String get consentPromiseDeleteAnytime => 'Slett en samtale eller alle dataene dine når som helst.';

  @override
  String get consentPromiseNoTraining => 'AI-partnerne våre trener ikke modellene sine på samtalene dine.';

  @override
  String get permissionPrimingBlocked => 'Dette er slått av i Innstillinger. Slå det på der for å bruke det.';

  @override
  String get permissionPrimingNotificationsTitle => 'Få oppfølgingene dine så snart de er klare';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi sender samtaleoppsummeringer, oppgavepåminnelser og svar fra appene dine. Du kan endre dette når som helst i Innstillinger.';

  @override
  String get permissionPrimingNotificationsCta => 'Tillat varsler';

  @override
  String get permissionPrimingNotificationsSample => 'Samtalen din med Sam: 3 oppfølginger som skal sendes';

  @override
  String get permissionPrimingLocationTitle => 'Husk hvor ting skjedde';

  @override
  String get permissionPrimingLocationBody =>
      'Omi bruker posisjonen din til å notere hvor samtaler fant sted, og til å gi lokale svar i chatten (som vær og steder i nærheten) ved hjelp av AI og søk på nettet. Du kan endre dette når som helst i Innstillinger.';

  @override
  String get permissionPrimingLocationCta => 'Tillat posisjon';

  @override
  String get permissionPrimingLocationSample => 'Kaffe med Sam · Sentrum';

  @override
  String get permissionPrimingBackgroundTitle => 'La Omi kjøre i bakgrunnen';

  @override
  String get pairingHavingTrouble => 'Problemer?';

  @override
  String get pairingHoldCloseTitle => 'Hold Omi nær telefonen';

  @override
  String get pairingLookingForOmi => 'Ser etter Omi…';

  @override
  String get pairingConnecting => 'Kobler til…';

  @override
  String get pairingConnected => 'Tilkoblet';

  @override
  String get pairingClosedCheckLight => 'Ikke noe lys? Trykk én gang på knappen for å slå den på.';

  @override
  String get pairingClosedCheckCharge => 'Fortsatt ikke noe lys? Lad den i noen minutter.';

  @override
  String get pairingClosedCheckNear => 'Hold enheten ved siden av telefonen, og prøv igjen.';

  @override
  String get pairingPickerClosed => 'Ingen enhet valgt.';

  @override
  String get pairingReadyTitle => 'Omi er klar';

  @override
  String get firstMemoryListeningDevice => 'Lytter gjennom Omi';

  @override
  String get firstMemoryListeningPhone => 'Lytter gjennom telefonen';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi trenger mikrofonen din for å høre deg.';

  @override
  String get firstMemoryAllowMicrophone => 'Tillat mikrofon';

  @override
  String get firstMemoryCouldNotStart => 'Omi kunne ikke begynne å lytte. Du kan hoppe over dette foreløpig.';

  @override
  String get firstMemoryFreeTalkTitle => 'Fortell Omi om uken din';

  @override
  String get firstMemoryFreeTalkDevice => 'Bare snakk. Omi lytter allerede, du trenger ikke trykke på noen knapper.';

  @override
  String get firstMemoryFreeTalkPhone => 'Bare snakk. Foreløpig lytter Omi gjennom telefonen.';

  @override
  String get firstMemoryFreeTalkHints =>
      'For eksempel: hva du jobber med, hva du liker å gjøre på fritiden, eller hvem du skal møte denne uken.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Ordene dine vises her mens du snakker.';

  @override
  String get pairingAddDevice => 'Legg til enhet';

  @override
  String get pairingAddDeviceHint => 'Slå på enheten og hold den nær telefonen, og trykk deretter på Legg til enhet.';

  @override
  String get pairingLookingForDevice => 'Ser etter enheten din…';

  @override
  String get pairingConnectFailed =>
      'Kunne ikke koble til. Kontroller at lyset er rødt og at den er ved siden av telefonen, eller velg en annen enhet.';

  @override
  String get pairingPickerUnavailable => 'Vi klarte ikke å starte tilkoblingen. Prøv igjen om en stund.';

  @override
  String get pairingSetupFailed => 'Konfigureringen ble ikke fullført. Hold enheten nær telefonen og prøv igjen.';

  @override
  String get deviceOnboardingSkipStep => 'Hopp over dette trinnet';

  @override
  String get voiceProfileNotesOnTheWay => 'Notatene dine er på vei til Hjem';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi tar opp en samtale akkurat nå. Åpne den øverst på Hjem, trykk på «Avslutt samtale», og kom deretter tilbake for å lære Omi stemmen din.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Hopp $seconds sekunder tilbake';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Hopp $seconds sekunder fram';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Taletid $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Spill av klippet fra $time';
  }

  @override
  String get speakerClipStop => 'Stopp klippet';

  @override
  String playbackSpeedChange(String speed) {
    return 'Endre hastighet til $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'fra Omi-enheten din';

  @override
  String get deviceNotUploading => 'Laster ikke opp';

  @override
  String get deviceSafeOnPhone => 'trygt på denne telefonen';

  @override
  String deviceUploadingQueue(String duration) {
    return 'Laster opp $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Lyden flyttes fra Omi-enheten din til denne telefonen. Samtalene fylles ut etter hvert som lyden kommer fram.';

  @override
  String get uploadsNotGoingThrough => 'Opplastinger går ikke gjennom';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak er trygge på denne telefonen. Omi prøver automatisk igjen.',
      one: '1 opptak er trygt på denne telefonen. Omi prøver automatisk igjen.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Kunne ikke laste opp';

  @override
  String get localAudioKeepRecent => 'Siste 7 dager';

  @override
  String get localAudioKeepAlways => 'Alltid';

  @override
  String get localAudioKeepRecentSubtitle => 'Nylige samtaler spilles av umiddelbart. Opptil 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Alle opptak blir værende på denne telefonen.';

  @override
  String get syncCardNoNewRecordings => 'Ingen nye opptak å synkronisere';

  @override
  String get deviceAlsoCatchingUp => 'overføres også fra Omi-enheten din';

  @override
  String localAudioKeepDays(int days) {
    return '$days dager';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Til du sletter det';

  @override
  String get localAudioKeepCurrentSubtitle => 'Din nåværende innstilling. Velg et alternativ nedenfor for å endre den.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Beholde bare de siste 7 dagene?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Lyd som er eldre enn 7 dager, fjernes fra denne telefonen. Samtalene dine blir værende, og lyd Omi oppbevarer i skyen, blir også der.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Fjern eldre lyd';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak venter',
      one: '1 opptak venter',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Trygt lagret · lås opp for å lese';

  @override
  String get homeLockedSubtitleNoPlans => 'Trygt lagret · behandling satt på pause';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count eldre notater',
      one: '1 eldre notat',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Over 30 dager gammelt · ikke slettet';

  @override
  String get olderNotesTitle => 'Eldre enn 30 dager';

  @override
  String get olderNotesPlan => 'Gratisplanen viser notater fra de siste 30 dagene. Pro viser de eldre igjen.';

  @override
  String get freeHistoryNoticeTitle => 'Eldre notater vil kreve Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Fra $date viser gratisplanen notater fra de siste $days dagene. Eldre notater er skjult, ikke slettet. Pro viser alle igjen. Du kan når som helst eksportere alt i Innstillinger, under $page.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Ingenting er slettet. Du kan eksportere alt i Innstillinger, under $page.';
  }

  @override
  String get homeTakingLonger => 'Tar lenger tid enn vanlig';

  @override
  String get homeFinishingOpensWhenReady => 'Åpnes så snart den er klar';

  @override
  String get activityOnThisPhone => 'På denne telefonen';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Vi kunne ikke avgjøre hvilken konto som gjorde $count opptak på denne telefonen. De blir på telefonen.',
      many: 'Vi kunne ikke avgjøre hvilken konto som gjorde $count opptak på denne telefonen. De blir på telefonen.',
      few: 'Vi kunne ikke avgjøre hvilken konto som gjorde $count opptak på denne telefonen. De blir på telefonen.',
      one: 'Vi kunne ikke avgjøre hvilken konto som gjorde $count opptak på denne telefonen. Det blir på telefonen.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak, finnes bare på denne telefonen',
      one: '1 opptak, finnes bare på denne telefonen',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Transkriber alle';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Kunne ikke fullføre «$title»';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'En samtale kunne ikke fullføres';

  @override
  String get homeRecordingCouldNotSend => 'Et opptak kunne ikke sendes';

  @override
  String get cancelCheckMyOmi => 'Sjekk min Omi';

  @override
  String get firstMemoryKeepTalking => 'Fortsett å snakke…';

  @override
  String get firstMemoryGotYourVoice => 'Vi kjenner igjen stemmen din';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/mnd';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Spar $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Lagret. Ny samtale startet.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Demp / opphev demping';

  @override
  String get pairingWakeStepPress => 'Trykk på knappen til Omi vibrerer.';

  @override
  String get pairingWakeStepLight =>
      'Se etter et rødt lys, enten fast eller blinkende. Rødt betyr at den er på og klar til paring. Lyser det allerede rødt? Da er du klar.';

  @override
  String get pairingWakeStepClose => 'Hold den ved siden av telefonen, og trykk deretter på Fortsett.';

  @override
  String get pairingChooseDifferentDevice => 'Velg en annen enhet';

  @override
  String get pairingStillConnecting =>
      'Kobler fortsatt til… Kontroller at lyset er rødt og at den er rett ved siden av telefonen.';

  @override
  String get pairingSwitchingDevice => 'Avslutter denne tilkoblingen…';

  @override
  String get pairingHelpTitle => 'Hjelp med paring';

  @override
  String get pairingHelpLightTitle => 'Hva lyset betyr';

  @override
  String get pairingHelpLightRed => 'Rødt: på og klar til paring';

  @override
  String get pairingHelpLightBlinking => 'Blinkende rødt: på og venter på at telefonen skal stille klokken';

  @override
  String get pairingHelpLightBlue => 'Blått: koblet til telefonen';

  @override
  String get pairingHelpLightOff => 'Ingen lys: av eller batteriet er tomt. Lad den i noen minutter.';

  @override
  String get pairingHelpPowerTitle => 'Slå den av og på';

  @override
  String get pairingHelpTurnOn => 'Slå på: trykk på knappen til Omi vibrerer.';

  @override
  String get pairingHelpTurnOff => 'Slå av: hold knappen inne i 3 sekunder.';

  @override
  String get pairingHelpWaitAfterOff => 'Slått den nettopp av? Vent noen sekunder før du slår den på igjen.';

  @override
  String get pairingHelpStillTitle => 'Kobler den fortsatt ikke til?';

  @override
  String get pairingHelpKeepClose => 'Hold Omi rett ved siden av telefonen, med Bluetooth på.';

  @override
  String get pairingHelpRestart => 'Slå Omi av og på igjen, og prøv på nytt.';

  @override
  String get pairingHelpOtherDevices => 'Bruker du en annen enhet? Se alle støttede enheter';

  @override
  String get connectClaudeTitle => 'Koble til Claude';

  @override
  String get connectClaudeStepCopy => 'Vi kopierer serverlenken til Omi';

  @override
  String get connectClaudeStepAdd => 'Lim den inn i en egendefinert tilkobling';

  @override
  String get connectClaudeStepApprove => 'Trykk på Legg til, deretter Koble til, og logg inn på Omi';

  @override
  String get connectClaudeStepRoutine => 'Gi den navnet Omi, og lim inn det vi kopierte';

  @override
  String get connectClaudeStepApi => 'Trykk på API og deretter Opprett';

  @override
  String get connectClaudeStepToken => 'Kopier tokenet, kom tilbake og lim det inn';

  @override
  String get connectClaudePasteEmpty => 'Det er ingenting å lime inn. Kopier det i Claude først.';

  @override
  String get connectClaudeTokenMissing => 'Det er ikke tokenet. Kopier det i Claude, og lim det inn her.';

  @override
  String get connectClaudeRejected => 'Claude godtok ikke dette tokenet. Lag et nytt i Claude, og lim det inn.';

  @override
  String get connectClaudeStepLink => 'Trykk på Ferdig, kopier API-lenken, kom tilbake og lim den inn';

  @override
  String get connectClaudeLinkMissing => 'Det er ikke API-lenken. Kopier den i Claude, og lim den inn her.';

  @override
  String get connectClaudeOpen => 'Kopier lenken og åpne Claude';

  @override
  String get disconnectClaude => 'Koble fra Claude';

  @override
  String get disconnectClaudeQuestion => 'Koble fra Claude?';

  @override
  String get disconnectClaudeMessage =>
      'Claude får ikke lenger tilgang til Omi-minnene, samtalene eller oppgavene dine.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Hvis Claude ber om en OAuth Client ID, skriver du inn $clientId og lar klienthemmeligheten stå tom.';
  }

  @override
  String get connectAiPromptGearHint => 'Koble til ChatGPT, Claude eller agentene dine når som helst i Innstillinger.';

  @override
  String get recapNotifyTitle => 'Dagens oppsummering er klar';

  @override
  String get recapNotifyBody =>
      'Omi oppsummerer dagen din: høydepunkter, beslutninger og oppgaver. Slå på varsler for å få hver oppsummering så snart den er klar.';

  @override
  String get recapNotifyAllow => 'Slå på varsler';

  @override
  String get livePreviewLiveTextReason => 'Se ordene dine dukke opp mens du snakker.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Starter du i dag, første belastning rundt $date';
  }

  @override
  String get storageDeleteFromPhone => 'Slett fra denne telefonen';

  @override
  String get storageDeleteFromOmi => 'Slett fra Omi-en din';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Slette $duration fra denne telefonen?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Slette $duration fra Omi-en din?';
  }

  @override
  String get pairingYourDevices => 'Enhetene dine';

  @override
  String get pairingYourDevicesHint => 'Trykk på enheten du vil koble til.';

  @override
  String get pairingDeviceNearby => 'I nærheten';

  @override
  String get pairingDeviceNotNearby => 'Ikke i nærheten';

  @override
  String get pairingDeviceChecking => 'Sjekker…';

  @override
  String get pairingDeviceCurrent => 'Gjeldende enhet';

  @override
  String get pairingDeviceCouldNotConnect => 'Kunne ikke koble til';

  @override
  String get pairingDeviceOptions => 'Enhetsalternativer';

  @override
  String get pairingRemoveDevice => 'Fjern fra Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Kunne ikke fjerne denne enheten. Prøv igjen, eller fjern den under Innstillinger > Omi > Tilbehør.';

  @override
  String get pairingPairNewDevice => 'Par en ny enhet';

  @override
  String get pairingNewDeviceHint =>
      'Allerede koblet til før? Velg den ovenfor. For en ny enhet: slå den på og hold den nær telefonen.';

  @override
  String get voiceSetupTitle => 'Lær Omi å kjenne igjen stemmer';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total fullført';
  }

  @override
  String get voiceSetupReadyTitle => 'Stemmegjenkjenning er på';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Stemmer Omi gjenkjenner: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Din stemme';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi kjenner igjen stemmen din';

  @override
  String get voiceSetupOwnVoiceTodo => 'Så Omi aldri forveksler deg med noen andre';

  @override
  String get voiceSetupCloudAudio => 'Lyd i skyen';

  @override
  String get voiceSetupCloudAudioDone => 'Opptak lagres, så Omi kan lære av dem';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi lærer stemmene fra lagrede opptak';

  @override
  String get voiceSetupRemember => 'Husk stemmer du navngir';

  @override
  String get voiceSetupRememberDone => 'Omi lagrer et kort stemmeopptak av hver person du navngir';

  @override
  String get voiceSetupRememberTodo => 'Omi lagrer et kort stemmeopptak når du navngir noen';

  @override
  String get voiceSetupTurnOn => 'Slå på';

  @override
  String get voiceSetupTeach => 'Lær opp Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Slå på stemmelagring, så Omi kan kjenne igjen $name neste gang.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Lyd i skyen er av';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi lærer stemmer fra lagrede opptak. Slå på lyd i skyen, så Omi kan kjenne igjen $name.';
  }

  @override
  String get voiceNotSaved => 'Stemmen ble ikke lagret';

  @override
  String get personVoiceSection => 'Stemme';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi kjenner igjen stemmen til $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Lærer stemmen til $name…';
  }

  @override
  String get personVoiceNoSample => 'Ingen stemmeprøve ennå';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Merk $name i en samtale, så lagrer Omi et kort stemmeopptak.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Omtrent $seconds s til med tydelig tale fra $name er nok.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi trenger også en stemmeprøve av $name. Fullfør stemmeoppsettet under Personer først.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi trenger også en stemmeprøve av $name. Merk personen i en samtale.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Kunne ikke slette alle: $deleted/$total slettet. Prøv igjen for resten.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi tar opp en samtale akkurat nå. Avslutt den, så lagrer Omi den som vanlig og lytter etter stemmen din.';

  @override
  String get voiceProfileEndAndTeach => 'Avslutt samtalen og lær opp Omi';

  @override
  String get voiceProfileOmiPaused => 'Omi-en din er satt på pause. Gjenoppta opptaket for å lære Omi stemmen din.';

  @override
  String get voiceProfileCouldNotResume => 'Kunne ikke gjenoppta opptaket. Prøv igjen.';

  @override
  String get voiceProfileCouldNotEnd => 'Kunne ikke avslutte samtalen. Prøv igjen.';

  @override
  String get voiceSetupReadyEmpty => 'Nevn noen i en samtale, så lærer Omi stemmen deres';

  @override
  String get storageOnThisPhone => 'På denne telefonen';

  @override
  String get storageOnYourOmi => 'På Omi-en din';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'På denne telefonen $phone · På Omi-en din $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Slette $duration med lyd?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration på telefonen din';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi beholdt dette på telefonen din. Telefonen din transkriberer det gratis mens den lader.';

  @override
  String get phoneKeptAudioTranscribing => 'Transkriberer på denne telefonen…';

  @override
  String get phoneKeptAudioSettingUp => 'Klargjør transkribering på telefonen';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Koble til Wi-Fi for å klargjøre transkribering på telefonen';

  @override
  String get phoneKeptAudioUnsupported =>
      'Denne telefonen kan ikke transkribere på selve enheten. Oppgrader til Omi Pro for transkripsjon i skyen.';

  @override
  String get processOnPhoneNow => 'Transkriber på denne telefonen';

  @override
  String get useThisMonthsMinutes => 'Bruk månedens minutter';

  @override
  String get phoneKeptUploadStarted => 'Laster opp med månedens minutter';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration venter';
  }

  @override
  String get heldAudioWaitingTitle => 'Venter på behandling';

  @override
  String get heldAudioWaitingStatus => 'Venter på behandling';

  @override
  String get heldAudioKeptNotice => 'Lagret på telefonen din. Serverne våre beholder det i 60 dager.';

  @override
  String get heldAudioUpgradeToProcess => 'Oppgrader for å behandle nå';

  @override
  String get cloudHeldAudioBody => 'Behandle nå bruker månedens minutter, med de nyeste opptakene først.';

  @override
  String get cloudHeldAudioProcessing => 'Behandler';

  @override
  String heldProcessStarted(String duration) {
    return 'Behandler $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Behandler $processed. $left fikk ikke plass innenfor månedens minutter.';
  }

  @override
  String get heldProcessNoMinutes => 'Ingen minutter igjen denne måneden';

  @override
  String get heldProcessNothingWaiting => 'Ingenting venter på behandling';

  @override
  String get onDeviceChargingOnly => 'Last ned bare mens telefonen lader';

  @override
  String get onDeviceModelChoice => 'Modell';

  @override
  String get onDeviceModelChoiceBody => 'Hver modell støtter ulike språk. Bare modellen du bruker, lastes ned.';

  @override
  String get onDeviceModelAuto => 'Auto';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Auto ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Velger modell for transkripsjonsspråket ditt. Du bruker $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 europeiske språk, blant annet engelsk, spansk, fransk, tysk, italiensk, portugisisk, polsk, nederlandsk, russisk og ukrainsk.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Kinesisk, kantonesisk, japansk, koreansk og engelsk.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Nesten 100 språk. Bruk denne når de andre modellene ikke støtter språket ditt.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Nesten 100 språk. Mindre og raskere, men mindre nøyaktig.';

  @override
  String get onDeviceModelLowMemory =>
      'Denne telefonen har mindre enn 6 GB minne, så den bruker Whisper base i stedet for de større modellene.';

  @override
  String get onDeviceModelSwitchTitle => 'Bytte talmodell?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Den nåværende modellen slettes fra denne telefonen, og $model ($size) lastes ned.';
  }

  @override
  String get onDeviceModelSwitch => 'Bytt';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Legg Omi på laderen for å oppdatere. Batteriavlesningen kan være utdatert.';

  @override
  String get pairingDeviceStillConnecting => 'Kobler fortsatt · hold enheten nær telefonen din';

  @override
  String get pairingDeviceTapToRetry => 'Trykk for å prøve igjen';

  @override
  String get pairingStopConnecting => 'Stopp tilkoblingen';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Ikke i nærheten ($count)';
  }

  @override
  String get recapRecordedTitle => 'Opptakstid';

  @override
  String get recapRecordedExplainer => 'Tale spilt inn i samtalene i denne oppsummeringen.';

  @override
  String get recapScreenTimeTitle => 'Skjermtid';

  @override
  String get recapScreenTimeExplainer => 'Fra Omi for Mac. Pauser over 5 minutter telles ikke.';

  @override
  String get recapNoMemories => 'Ingen nye minner i denne oppsummeringen.';

  @override
  String get recapNoTasks => 'Ingen nye oppgaver i denne oppsummeringen.';

  @override
  String get newOwnerOfferTitle => 'Før du går';

  @override
  String get newOwnerOfferSubtitle => 'Få ditt første år med Omi Pro til en engangspris for nye eiere.';

  @override
  String get newOwnerOfferPeriod => 'det første året';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Deretter $regular/år. Avbryt når som helst.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Tilbudet avsluttes $date';
  }

  @override
  String get newOwnerOfferCta => 'Få tilbudet';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return '$price belastes i dag. Fornyes til $regular/år med mindre du avbryter under Innstillinger > Abonnement og forbruk.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Første år med Pro for $price frem til $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Siste dag med prisen for nye eiere';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Tilbudet på $price for første år med Pro avsluttes $date';
  }

  @override
  String get connectAgentAdd => 'Legg til en agent';

  @override
  String get connectAgentAddTitle => 'Legg til en agent';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, assistenten min…';

  @override
  String get connectAgentAddNameEmpty => 'Skriv inn et navn på agenten.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Bruk $max tegn eller færre.';
  }

  @override
  String get connectAgentAddNameReserved => 'Bruk et navn uten «(Omi app)».';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Du har allerede koblet til en agent som heter $name. Åpne den heller fra listen.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Nøkkel kopiert. Lim den bare inn i agentens hemmelige hvelv, og tøm deretter utklippstavlen.';

  @override
  String get connectAgentCopyKeyQuestion => 'Kopiere selve nøkkelen?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Alle som har denne nøkkelen kan lese Omi-minnene og samtalene dine til du tilbakekaller den. Lim den bare inn i ${name}s hemmelige hvelv, aldri i en chat.';
  }

  @override
  String get connectAgentCopyKey => 'Kopier nøkkel';

  @override
  String get connectAgentKeyWhat => 'Nøkkel';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Koble fra $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Lim inn prompten i Muse';

  @override
  String get connectMuseStepClientId => 'Skriv inn Omis klient-ID';

  @override
  String get connectMuseStepApprove => 'Åpne lenken og logg på Omi';

  @override
  String get connectMuseCopyClientId => 'Kopier klient-ID';

  @override
  String get connectMuseClientIdWhat => 'Klient-ID';

  @override
  String get homeAgentCardTitle => 'Koble AI-verktøyene du allerede bruker, til Omi';

  @override
  String get onboardingAiToolsTitle => 'Hvilken AI bruker du?';

  @override
  String get onboardingAiToolsOther => 'Annet';

  @override
  String get moreAgents => 'Flere agenter';

  @override
  String get moreApps => 'Flere apper';

  @override
  String get connectAgentAgents => 'Agenter';

  @override
  String get connectAgentWaitingToConnect => 'Venter på å koble til';

  @override
  String get connectAgentLinkOnce => 'Lenken fungerer én gang og utløper om 1 time.';

  @override
  String get connectAgentNewLinkShort => 'Ny lenke';

  @override
  String get onboardingAiToolsNone => 'Jeg bruker ikke AI-verktøy';

  @override
  String get onboardingAiToolsPick => 'Velg én for å koble den til Omi.';

  @override
  String get deviceLinkNotConnected => 'Ikke tilkoblet';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Ikke tilkoblet siden $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device er ikke i nærheten';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Hold den nær deg, eller sjekk at den er ladet';

  @override
  String get yourDaysTitle => 'Dine dager';

  @override
  String get yourDaysPreviousWeek => 'Forrige uke';

  @override
  String get yourDaysNextWeek => 'Neste uke';

  @override
  String get yourDaysPreviousMonth => 'Forrige måned';

  @override
  String get yourDaysNextMonth => 'Neste måned';

  @override
  String get yourDaysLoadFailed => 'Kunne ikke laste inn dagene dine';

  @override
  String get yourDaysCountsPartial => 'Noen samtaler kan mangle i disse tallene';

  @override
  String get yourDaysAskAboutWeek => 'Spør om denne uken';

  @override
  String get yourDaysTodaySoFar => 'Så langt i dag';

  @override
  String yourDaysRecapTonight(String time) {
    return 'oppsummering i kveld kl. $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Ingen oppsummering ennå';

  @override
  String get yourDaysWriteRecap => 'Skriv oppsummering';

  @override
  String get yourDaysWriting => 'Skriver…';

  @override
  String get yourDaysNothingRecorded => 'Ingenting tatt opp';

  @override
  String get yourDaysLight => 'Få';

  @override
  String get yourDaysBusy => 'Mange';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count dager',
      one: '1 dag',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Oppsummer disse dagene';

  @override
  String get yourDaysAsk => 'Spør om dem';

  @override
  String get yourDaysSeeConversations => 'Se samtaler';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Oppsummer dagene mine ($range): hva som skjedde, hva jeg bestemte meg for, og hva som fortsatt er uavklart.';
  }

  @override
  String get activityLogTitle => 'Aktivitetslogg';

  @override
  String get activityLogChangesTitle => 'Endringer Omi har gjort';

  @override
  String get activityLogHistoryTitle => 'Behandlingshistorikk';

  @override
  String get activityLogHistoryEmpty => 'Ingenting å vise';

  @override
  String get activityLogAllChanges => 'Alle endringer';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ryddet opp i $count personer',
      one: 'Ryddet opp i 1 person',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Oppdaterte $count minner',
      one: 'Oppdaterte 1 minne',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Oppdaterte $count oppgaver',
      one: 'Oppdaterte 1 oppgave',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Rettet $count skrivemåter',
      one: 'Rettet 1 skrivemåte',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Oppdaterte $count samtaler',
      one: 'Oppdaterte 1 samtale',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Gjorde $count endringer',
      one: 'Gjorde 1 endring',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Opptak · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream ryddet opp i $count personer',
      one: 'Dream ryddet opp i 1 person',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream gjorde $count endringer',
      one: 'Dream gjorde 1 endring',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak bare på denne telefonen',
      one: '1 opptak bare på denne telefonen',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Send før $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Trykk for å prøve igjen';

  @override
  String get phoneOnlyRecordingPaused => 'Opptak satt på pause';

  @override
  String get phoneOnlySheetTitle => 'Bare på denne telefonen';

  @override
  String get phoneOnlySheetBody => 'Omi kan transkribere lyd som er opptil 60 dager gammel.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count dager igjen',
      one: '1 dag igjen',
      zero: 'Siste dag',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Transkriber alle';

  @override
  String get phoneOnlyTranscribeBoth => 'Transkriber begge';

  @override
  String get phoneOnlyRemindLater => 'Påminn meg om 3 dager';

  @override
  String get phoneOnlySaveAudio => 'Lagre lyd';

  @override
  String get phoneOnlySaveAll => 'Lagre alle';

  @override
  String get phoneOnlySaveFailed => 'Kunne ikke lagre lyden.';

  @override
  String get phoneOnlyTooOld => 'For gammelt til å transkriberes';

  @override
  String get yourDaysAskWeekDraft => 'Oppsummer denne uken';

  @override
  String get yourDaysAskDaysDraft => 'Oppsummer disse dagene';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count til',
      one: '+1 til',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Koble Omi til KI-agentene dine';

  @override
  String get onboardingAiToolsMemoryTitle => 'Gi KI-en din hukommelse';

  @override
  String get onboardingAgentExample1 => 'Priya vil ha Halvorsen-fakturaen innen torsdag. Lage et utkast?';

  @override
  String get onboardingAgentExample2 => 'Marcus vil ta prispraten tirsdag kl. 10. Sende en invitasjon?';

  @override
  String get onboardingAgentExample3 => 'Dana sier at fornyelsen avhenger av en bedre oppstart. Lage et svarutkast?';

  @override
  String get onboardingAgentExample4 => 'Lena sa at samlingen er flyttet til Asheville. Endre hotellbookingen?';

  @override
  String get onboardingAgentExample5 => 'Joon trenger sikkerhetsskjemaet før Acme-samtalen. Begynne å fylle det ut?';

  @override
  String get onboardingAgentExample6 => 'Ines sier styret vil ha kundefrafall, ikke inntekt. Lage en ny oversikt?';

  @override
  String get onboardingAgentExample7 => 'Tom flyttet 1:1-møtet til onsdag. Han vil ha et utkast til veikartet først.';

  @override
  String get onboardingAgentExample8 => 'Kenji vil ha fem på intervjulista innen den 14. Plukke ut fem?';

  @override
  String get onboardingAgentExample9 => 'Du lovet Ben svar om pilotprisen etter samtalen. Lage et utkast?';

  @override
  String get onboardingAgentExample10 => 'Rosas team trenger en skriftlig migreringsplan før mandagens gjennomgang.';

  @override
  String get onboardingAgentExample11 => 'Mia har bursdag lørdag og nevnte en blå jakke. Skal jeg finne den?';

  @override
  String get onboardingAgentExample12 => 'Bestemor fyller 90 i juni. Minne deg på å ringe henne den uka?';

  @override
  String get onboardingAgentExample13 => 'Jonah ønsker seg det røde robotbyggesettet til bursdagen. Finne det?';

  @override
  String get onboardingAgentExample14 => 'Keiko opptrer torsdag kl. 18. Flytte samtalen din kl. 18?';

  @override
  String get onboardingAgentExample15 => 'Søsteren til Ravi kommer på fredag. Vil du ha middagsforslag for fire?';

  @override
  String get onboardingAgentExample16 => 'Dere har årsdag den 14., og du sa at Maren ønsker seg en platespiller.';

  @override
  String get onboardingAgentExample17 => 'Hana spurte etter oppskriften din på surdeigsstarter. Sende den?';

  @override
  String get onboardingAgentExample18 => 'Moren din fyller 60 i april. Begynne å planlegge en tur til Kyoto?';

  @override
  String get onboardingAgentExample19 => 'Du lovet Noor bildene fra id. Skal jeg dele dem nå?';

  @override
  String get onboardingAgentExample20 => 'Dev lander fredag kl. 9.40, og du sa du skulle hente ham. Legge det inn?';

  @override
  String get onboardingAgentExample21 => 'Rørleggeren kommer tirsdag kl. 8–12. Holde av formiddagen?';

  @override
  String get onboardingAgentExample22 =>
      'Mekanikeren sier bremsene må fikses innen mars for 640 USD. Minne deg på det?';

  @override
  String get onboardingAgentExample23 => 'Lærer Okafor sier at turskjemaet må leveres mandag. Vil du ha en påminnelse?';

  @override
  String get onboardingAgentExample24 => 'Utleier øker leien til 1 850 USD fra 1. feb. Sjekke datoen på varselet?';

  @override
  String get onboardingAgentExample25 => 'Du er tom for egg og havremelk. Legge begge deler på handlelista?';

  @override
  String get onboardingAgentExample26 => 'Du fikk beskjed om at passet går ut i mai. Starte fornyelsen?';

  @override
  String get onboardingAgentExample27 => 'Pianotimen flyttes til torsdager kl. 16.15. Endre hentetiden for Maya?';

  @override
  String get onboardingAgentExample28 => 'Veterinæren sier Biscuit skal vaksineres 3. mars. Bestille time?';

  @override
  String get onboardingAgentExample29 => 'Tillatelseskontoret stenger kl. 16 på fredager. Dra på torsdag?';

  @override
  String get onboardingAgentExample30 => 'Regnskapsføreren vil ha kvitteringene innen 31. jan. Opprette en mappe?';

  @override
  String get onboardingAgentExample31 => 'Du vil lære portugisisk. Sette av 10 minutter om dagen?';

  @override
  String get onboardingAgentExample32 => 'Du sa at ramenstedet på Fifth Avenue var byens beste. Jeg har lagret det.';

  @override
  String get onboardingAgentExample33 => 'Du har nevnt maratonet tre ganger denne uka. Vil du ha en treningsplan?';

  @override
  String get onboardingAgentExample34 => 'Tre anbefalte samme bok om Kyoto. Den ligger på leselista di.';

  @override
  String get onboardingAgentExample35 => 'Du skulle ringe pappa tilbake. Skal jeg sette av 20 minutter på søndag?';

  @override
  String get onboardingAgentExample36 => 'Jeg lagret ideen fra turen hjem om et lite bibliotek i inngangspartiet.';

  @override
  String get onboardingAgentExample37 => 'Du vil spørre Maya om jobben på torsdag. Lage noen stikkord til samtalen?';

  @override
  String get onboardingAgentExample38 => 'Jeg har tre hovedpoeng fra forelesningen og spørsmålet ditt. Vil du se dem?';

  @override
  String get onboardingAgentExample39 => 'Ved middagen sa du at Lisboa var i 2019, ikke 2018. Skal jeg sjekke?';

  @override
  String get onboardingAgentExample40 => 'På turen lovet du Jen å sende oppskriften. Sende den nå?';

  @override
  String get onboardingAgentExample41 => 'Datteren din spurte tre ganger om månen. Lage et svar hun forstår?';

  @override
  String get onboardingAgentExample42 => 'Du kalte håndverkeren «han med varebilen». Vil du ha nummeret hans?';

  @override
  String get onboardingAgentExample43 => 'I gangen sa du «la oss se på budsjettet igjen på torsdag». Legge det inn?';

  @override
  String get onboardingAgentExample44 => 'Fortsatt klar for 5 km på lørdag? Skal jeg minne deg på det kl. 6.30?';

  @override
  String get onboardingAgentExample45 => 'Du sa til Ana at Berlin-turen ble avlyst. Avbestille hotellet?';

  @override
  String get onboardingAgentExample46 => 'Thai-stedet stenger kl. 22, sa du. Klokka er 21.40. Skal jeg ringe dit?';

  @override
  String get onboardingAgentExample47 => 'Du sa at basilikumen visner. Minne deg på å vanne den?';

  @override
  String get homeListeningHintMessage => 'Snakk som vanlig. Et sammendrag vises noen minutter etter at du er ferdig.';

  @override
  String get homeSampleConversationTitle => 'Din første dag med Omi';

  @override
  String get homeSampleConversationLabel => 'Eksempel';

  @override
  String get homeSampleConversationSummary =>
      'Tannlegen må flytte tannrensen din på torsdag. De tilbød fredag kl. 10 og holder av tiden hvis du ringer tilbake innen onsdag.';

  @override
  String get homeSampleConversationTask => 'Ring tannlegen innen onsdag og bekreft fredag kl. 10';

  @override
  String get homeSampleConversationLine1 => 'Hei, det er fra tannlegen. Vi må flytte tannrensen din på torsdag.';

  @override
  String get homeSampleConversationLine2 => 'Fredag kan passe. Jeg sjekker og ringer tilbake.';

  @override
  String get homeSampleConversationLine3 => 'Greit. Fredag kl. 10 er ledig. Ring innen onsdag, så holder vi den av.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Forbereder $doneString av $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Lagret $savedString av $totalString filer. $failedString kunne ikke leses.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Ikke nok ledig plass. Å lagre denne lyden krever omtrent $gigabytesString GB ledig plass.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak kan ikke knyttes til kontoen din',
      one: '1 opptak kan ikke knyttes til kontoen din',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'De kan komme fra en annen konto som er brukt på denne telefonen.',
      one: 'Det kan komme fra en annen konto som er brukt på denne telefonen.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Last ned alle';

  @override
  String get captureCheckSttKey => 'Sjekk API-nøkkelen';

  @override
  String get captureSttAudioRefused => 'Noe lyd er ikke transkribert';

  @override
  String get capturePhoneWarm => 'Telefonen er varm, pauser';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Få $days dager til gratis. Prøveperioden din varer nå til $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Få $days dager til gratis';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Ferdig. Den gratis prøveperioden din varer nå til $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/mnd. det første året';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/mnd. det neste året';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Faktureres årlig: $amount den $date, deretter $renewal i året. Ingenting belastes i dag.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Abonnementet ditt endres til årlig. Faktureres årlig: $amount den $date, deretter $renewal i året. Ingenting belastes i dag.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Bli for $price/mnd.';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Ferdig. Du blir belastet $amount den $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount belastes den $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Det tilsvarer $price/mnd. i et år, deretter $renewal i året. Ingenting belastes i dag.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Abonnementet ditt endres til årlig. Det tilsvarer $price/mnd. i et år, deretter $renewal i året. Ingenting belastes i dag.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Behold abonnementet mitt';

  @override
  String get cancelTrialTitle30 => 'Få 30 dager gratis';

  @override
  String get cancelTrialTitle45 => 'Få 15 dager til gratis';

  @override
  String get cancelTrialSub30 => 'En uke går fort. Vi spanderer hele måneden.';

  @override
  String get cancelTrialSub45 => 'Ikke sikker ennå? Ta deg god tid, vi spanderer.';

  @override
  String get cancelTrialBadge => 'Engangstilbud';

  @override
  String get cancelTrialWas7 => '7 dager';

  @override
  String get cancelTrialWas30 => '30 dager';

  @override
  String get cancelTrialFree30 => '30 dager\ngratis';

  @override
  String get cancelTrialFree45 => '45 dager\ngratis';

  @override
  String get cancelTrialUnit => 'med Omi Pro';

  @override
  String get cancelTrialToday => '\$0 i dag';

  @override
  String get cancelTrialTodayBody => 'Alt i Pro forblir låst opp.';

  @override
  String get cancelTrialReminder => 'Ingen overraskelser';

  @override
  String get cancelTrialReminderBody => 'Vi minner deg på det 3 dager før det slutter.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Gratis til $date, deretter $price i året. Avslutt når som helst før det.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Gratis til $date, deretter $price i måneden. Avslutt når som helst før det.';
  }

  @override
  String get cancelTrialAccept30 => 'Få 30 gratis dager';

  @override
  String get cancelTrialAccept45 => 'Få 15 gratis dager til';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Neste måned for $price';
  }

  @override
  String get cancelPaidTitleYear => 'Vi betaler halvparten av neste år';

  @override
  String get cancelPaidSubtitle => 'Fortsett med Omi Pro og behold alt du har.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Få en måned for $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Få 6 måneder gratis';

  @override
  String get cancelPaidFreeYear => '6 måneder\ngratis';

  @override
  String get cancelPaidUnitYear => 'i neste abonnementsår';

  @override
  String get cancelPaidUnitMonth => 'for en hel måned med Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Du har betalt frem til $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Måneden din til $price starter $date.';
  }

  @override
  String get cancelPaidFact => 'Alt er fortsatt tilgjengelig';

  @override
  String get cancelPaidFactBody => 'Behold alle funksjonene i Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price den $date, deretter $renewal i måneden fra $renewalDate. Si opp når som helst.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price for året den $date, deretter $renewal i året fra $renewalDate. Si opp når som helst.';
  }

  @override
  String get deviceCalendarTitle => 'Enhetskalender';

  @override
  String get deviceCalendarConnectBody => 'Synkroniser kalendere fra denne enheten for møtenotater og chat.';

  @override
  String get deviceCalendarAccessOff => 'Kalendertilgang er slått av. Slå den på i Innstillinger.';

  @override
  String get deviceCalendarNoCalendars => 'Ingen kalendere på denne enheten.';

  @override
  String get deviceCalendarOnThisDevice => 'På denne enheten';

  @override
  String get deviceCalendarSynced => 'Kalenderen er synkronisert';

  @override
  String get paywallTrialMonthlyNoTrial => 'Ingen gratis prøveperiode';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, trekkes i dag';
  }

  @override
  String get paywallPlanHeadline => 'Dette får du med Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Lyden din er lagret på denne telefonen. Omi vil fortsette å prøve å laste den opp automatisk.';

  @override
  String get syncBackupChecking => 'Omi sjekker om serveren har mottatt all lyd som ble tatt opp live.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Dette sletter alle $count lydfilene i dette opptaket.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration på denne telefonen uten bekreftet transkripsjon';
  }

  @override
  String get syncReviewRecordings => 'Se gjennom opptak';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Send $duration med opptak fra denne telefonen til Omi for transkripsjon? Dette bruker skyminutter.';
  }

  @override
  String get syncSendToCloud => 'Send til skyen';

  @override
  String get syncKeepOnPhone => 'Behold på telefonen';

  @override
  String get syncPhoneReviewFailed =>
      'Disse opptakene er ikke tilgjengelige for transkripsjon i skyen akkurat nå. Prøv igjen senere.';

  @override
  String get checkingRecording => 'Sjekker opptak…';

  @override
  String get noFailedRecordings => 'Ingen mislykkede opptak';

  @override
  String get reprocessShort => 'Behandle på nytt';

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
  String get taskProjects => 'Prosjekter';

  @override
  String get taskProjectUnknown => 'Utilgjengelig prosjekt';

  @override
  String get taskProjectNew => 'Nytt prosjekt';

  @override
  String get taskProjectRename => 'Gi prosjektet nytt navn';

  @override
  String get taskProjectArchive => 'Arkiver prosjekt';

  @override
  String get taskProjectRestore => 'Gjenopprett prosjekt';

  @override
  String get taskProjectAnchor => 'Velg en oppgave uten prosjekt for å starte dette prosjektet.';

  @override
  String get taskProjectName => 'Prosjektnavn';

  @override
  String get taskProjectMove => 'Flytt til prosjekt';

  @override
  String get taskProjectError => 'Kunne ikke oppdatere prosjektet. Prøv igjen.';

  @override
  String get taskProjectLoadError => 'Kunne ikke laste inn prosjektene.';

  @override
  String get taskProjectPartial => 'Noen oppgaver kunne ikke flyttes. Sjekk at prosjektet og oppgavene har samme mål.';

  @override
  String get taskProjectArchived => 'Arkivert';

  @override
  String get taskProjectMismatch => 'Velg et åpent prosjekt med samme mål.';

  @override
  String taskProjectAuto(String name) {
    return 'Lagt til i $name';
  }

  @override
  String get taskProjectCreateFailed =>
      'Kunne ikke opprette et nytt prosjekt. Denne oppgaven kan allerede ha et prosjekt.';

  @override
  String get projectCreateAction => 'Opprett prosjekt';

  @override
  String get projectFirstTask => 'Første oppgave';

  @override
  String get projectChooseTask => 'Velg en eksisterende oppgave';

  @override
  String get projectNoProjects => 'Ingen prosjekter ennå';

  @override
  String get projectEmptyHint => 'Grupper relaterte oppgaver i et prosjekt for å holde dem samlet.';

  @override
  String get projectAlreadyExists => 'Det finnes allerede et prosjekt med dette navnet.';

  @override
  String get projectArchivedHint => 'Gjenopprett dette prosjektet før du legger til oppgaver.';

  @override
  String get projectSavedTaskRetry => 'Oppgaven er lagret. Prøv igjen for å fullføre opprettingen av prosjektet.';

  @override
  String get projectUseTask => 'Bruk denne oppgaven';

  @override
  String get projectChooseTitle => 'Velg en oppgave';

  @override
  String get projectCreatedFeedback => 'Prosjektet er opprettet';

  @override
  String get taskProjectPickerTitle => 'Prosjekt';

  @override
  String get syncDetailsWaitingToUpload => 'Venter på opplasting';

  @override
  String get syncDetailsOnDeviceOnly => 'Kun på enheten';

  @override
  String get dreamReportExplainer =>
      'Dream rydder opp i kontoen din i bakgrunnen. Det retter skrivefeil og navn som ble hørt feil i samtalene dine, slår sammen duplikater, og gjør om det du snakker om til minner og foreslåtte oppgaver.';

  @override
  String get dreamReportPassExplainer =>
      'Hver kjøring er en gjennomgang: én kontroll av det som er endret i kontoen din siden forrige gjennomgang. Du kan angre alle endringer Dream gjør i Siste endringer.';

  @override
  String get googleTasksDueDateOnly =>
      'Oppgavene dine synkroniseres til Google Tasks-kontoen din. Google Tasks beholder forfallsdatoen, men ikke klokkeslettet, så Omis egne påminnelser varsler deg fortsatt på det tidspunktet du har angitt.';

  @override
  String get phoneRecordingsPickerTitle => 'Opptak på enheten';

  @override
  String get phoneRecordingsPickerHint =>
      'Velg opptakene som skal transkriberes i skyen. Ingenting sendes før du bekrefter.';

  @override
  String get phoneRecordingsSearch => 'Søk etter dag eller tidspunkt';

  @override
  String get phoneRecordingFromOmi => 'Fra Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opptak er valgt',
      one: '1 opptak er valgt',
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
      other: 'Send $count opptak til skyen?',
      one: 'Send 1 opptak til skyen?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Lagrede samtalekopier';

  @override
  String get storageSavedBackupsSubtitle =>
      'Samtalene dine er allerede lagret. Sletter du disse kopiene på telefonen, frigjør du plass, men korte hull som transkripsjonen på enheten overså, kan ikke gjenopprettes.';

  @override
  String get storageDeleteBackups => 'Slett kopier fra denne telefonen';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Slette $duration med samtalekopier?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'De lagrede samtalene dine forblir. Korte hull som transkripsjonen på enheten overså, kan ikke gjenopprettes fra disse kopiene etterpå. Synkroniseringen pauser mens de slettes.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Sletter også $duration med lagrede samtalekopier. Korte hull som transkripsjonen på enheten overså, kan ikke gjenopprettes etterpå.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Tilkoblingshistorikk er ikke tilgjengelig';

  @override
  String get beeAudioKeyTitle => 'Bee-lydnøkkel';

  @override
  String get beeAudioKeyIntro =>
      'Bee-fastvare 0.6.1 og nyere krypterer lyd. Omi dekrypterer den på denne telefonen med armbåndets nøkkel. Et armbånd som allerede har en nøkkel, godtar ikke en ny, så Omi trenger nøkkelen armbåndet allerede bruker. Hent den med Bee-innloggingen din, eller lim den inn hvis du har den. En nøkkel må bare hentes én gang og brukes deretter på nytt.';

  @override
  String get beeAudioKeyStoredNone => 'Ingen nøkkel lagret for dette armbåndet';

  @override
  String get beeAudioKeyStoredToken => 'Lagret: fullstendig Bee-nøkkeltoken';

  @override
  String get beeAudioKeyStoredBareKey => 'Lagret: 16-byte lydnøkkel';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Siste tilkobling: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Hent nøkkelen med Bee-innloggingen din';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi sender de samme forespørslene som Bee-appen. Lim inn økttokenet ditt (x-bee-token-headeren fra en forespørsel i Bee-appen) og gjenopprettingsfrasen, eller verdiene x-bee-proof og x-bee-secret fra samme forespørsel. De sendes bare til Bees servere og lagres ikke. Bare den hentede nøkkelen beholdes, i telefonens sikre lagring.';

  @override
  String get beeAudioKeyConnectFirst => 'Koble til armbåndet først, så Omi kan lese enhets-ID-en.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Økttoken (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Gjenopprettingsfrase';

  @override
  String get beeAudioKeyOrProofSecret => 'Eller i stedet for gjenopprettingsfrasen:';

  @override
  String get beeAudioKeyProofLabel => 'Bevis (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Hemmelighet (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Hent nøkkel';

  @override
  String get beeAudioKeyFetching => 'Henter...';

  @override
  String get beeAudioKeyPasteTitle => 'Lim inn en nøkkel du allerede har';

  @override
  String get beeAudioKeyPasteBody =>
      'Lim inn den 16-byte lydnøkkelen eller hele 108-byte Bee-nøkkeltokenet som hex eller base64. En hel nøkkelinstallasjonsramme fungerer også, den innledende 18 C0 fjernes automatisk.';

  @override
  String get beeAudioKeyPasteLabel => 'Nøkkel eller nøkkeltoken';

  @override
  String get beeAudioKeyInvalid =>
      'Forventet en 16-byte nøkkel eller et 108-byte Bee-nøkkeltoken som hex eller base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Dette nøkkeltokenet ble utstedt for et annet armbånd.';

  @override
  String get beeAudioKeySave => 'Lagre nøkkel';

  @override
  String get beeAudioKeyReplace => 'Erstatt nøkkel';

  @override
  String get beeAudioKeyCopy => 'Kopier nøkkel';

  @override
  String get beeAudioKeyRemove => 'Fjern nøkkel';

  @override
  String get beeAudioKeyRemoveTitle => 'Fjerne Bee-lydnøkkelen?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi kan ikke dekryptere lyd fra dette armbåndet før du legger til nøkkelen igjen. Nøkkelen på armbåndet endres ikke. Kopier nøkkelen først hvis du vil beholde den.';

  @override
  String get beeAudioKeySaved => 'Nøkkelen er lagret. Koble armbåndet fra og til igjen for å bruke den.';

  @override
  String get beeAudioKeyCopied => 'Nøkkelen er kopiert. Oppbevar den et privat sted.';

  @override
  String get beeAudioKeySaveFailed => 'Kunne ikke lagre nøkkelen.';

  @override
  String get beeAudioKeyFetchFailed => 'Kunne ikke hente nøkkelen. Prøv igjen.';

  @override
  String get beeFetchSessionRejected => 'Bee godtok ikke økttokenet. Kopier et nytt og prøv igjen.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee returnerte ingen gjenopprettingsnøkkel for denne kontoen.';

  @override
  String get beeFetchWrongPassphrase => 'Gjenopprettingsfrasen stemte ikke. Sjekk ordene og prøv igjen.';

  @override
  String get beeFetchCredentialsRejected => 'Bee godtok ikke beviset og hemmeligheten.';

  @override
  String get beeFetchUnreadableResponse => 'Svaret fra Bee inneholdt ikke noe nøkkeltoken for dette armbåndet.';

  @override
  String get beeFetchNetwork => 'Fikk ikke kontakt med Bees servere. Sjekk tilkoblingen og prøv igjen.';

  @override
  String get beeFetchServerError => 'Bees server returnerte en feil. Prøv igjen senere.';

  @override
  String get beeEncryptionReady => 'Kryptert lyd fungerer.';

  @override
  String get beeEncryptionAwaitingAudio => 'Nøkkelen er satt. Venter på lyd fra armbåndet for å bekrefte den.';

  @override
  String get beeEncryptionOpus => 'Armbåndet sender Opus-lyd, som Omi ennå ikke dekoder fra Bee.';

  @override
  String get beeEncryptionNoSecureIds => 'Armbåndet svarte ikke på forespørselen om sikker ID.';

  @override
  String get beeEncryptionSealedNoKey =>
      'Armbåndet har allerede en nøkkel. Hent eller lim den inn her, og koble til på nytt.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Armbåndet har ingen nøkkel ennå og trenger hele 108-byte Bee-nøkkeltokenet. Hent det med Bee-innloggingen din.';

  @override
  String get beeEncryptionInstallNoReply => 'Armbåndet svarte ikke på nøkkelinstallasjonen.';

  @override
  String get beeEncryptionInstallRejected => 'Armbåndet avviste nøkkeltokenet.';

  @override
  String get beeEncryptionNoSessionNonce => 'Armbåndet sendte ingen økt-nonce.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Lyd kommer inn, men dekrypteres ikke. Den lagrede nøkkelen tilhører sannsynligvis ikke dette armbåndet.';

  @override
  String get beeEncryptionSetupFailed => 'Oppsett av kryptert lyd mislyktes. Koble til på nytt for å prøve igjen.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return '$name kjører fastvare v$version, som krypterer lyden.\n\nOmi kan dekode den når appen har armbåndets lydnøkkel: Åpne Enhetsinnstillinger, trykk på Bee-lydnøkkel, hent nøkkelen med Bee-innloggingen din eller lim inn en du allerede har, og koble til på nytt.\n\nFør en nøkkel er lagt til, fungerer ikke lydopptak med denne fastvaren.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Kopiere nøkkelen?';

  @override
  String get beeAudioKeyCopyBody =>
      'Alle som har denne nøkkelen, kan dekryptere lyden fra armbåndet ditt, og andre apper kan lese utklippstavlen. Lim den inn et privat sted med en gang. Omi tømmer utklippstavlen etter 1 minutt.';

  @override
  String get restoreNoPlanHint =>
      'Ingen aktiv plan funnet. Inkluderte kjøpet ditt Pro? Sjekk e-posten med ordren din for en lenke eller kode.';

  @override
  String get restoreEnterCode => 'Skriv inn kode';

  @override
  String get shopifyClaimUsed => 'Dette tilbudet er allerede innløst.';

  @override
  String get shopifyClaimHasPlan => 'Du har allerede en aktiv plan.';

  @override
  String get shopifyClaimRevoked => 'Dette tilbudet er ikke lenger tilgjengelig.';

  @override
  String get shopifyClaimInvalid =>
      'Denne lenken er ugyldig. Sjekk e-posten med ordren din for den opprinnelige lenken.';

  @override
  String get shopifyClaimFailed => 'Kunne ikke innløse Omi Pro. Prøv igjen.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro er aktiv til $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Vi fant Omi Pro-abonnementet ditt';

  @override
  String get playRestoreUnavailableTitle => 'Gjenopprettingen ble ikke fullført';

  @override
  String get summaryReadingTranscript => 'Leser transkripsjon…';

  @override
  String get summaryGeneratingTitle => 'Genererer tittel…';

  @override
  String get summarySafeToLeave => 'Kjører i bakgrunnen · trygt å forlate';

  @override
  String get summaryStageTranscriptReady => 'Transkripsjon klar';

  @override
  String get summaryStageTitleAndActionItems => 'Tittel og gjøremål';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Gratisplanen din transkriberer på telefonen din. Oppgrader for å transkribere i skyen.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Hvert trykk gjør ett opptak om til en transkripsjon uten oppsummering, og bruker denne månedens minutter.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Denne lyden tilhører lagrede samtaler, så telefonen din kan ikke transkribere den. Oppgrader til Omi Pro for transkripsjon i skyen.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Telefonen din transkriberer $freeAmount gratis mens den lader. De resterende $linkedAmount tilhører lagrede samtaler og krever Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Fortsett på denne telefonen';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Skybasert transkripsjon avsluttes $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Skybasert transkripsjon til og med $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Behold øyeblikkelige skytranskripter med Omi Pro. Ellers bytter Omi til ubegrenset gratis transkripsjon på selve enheten – automatisk i løpet av natten mens telefonen lader, eller når som helst på forespørsel (bruker batteri).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Denne telefonen kan ikke transkribere på selve enheten. Oppgrader til Omi Pro for å fortsette å transkribere etter $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Hvorfor denne telefonen ikke kan transkribere';

  @override
  String get phoneHelpAndroid17Body =>
      'Frakoblet transkripsjon er midlertidig satt på pause på Android 17 for å forhindre krasj. Opptakene dine ligger trygt på telefonen din – eller oppgrader til Omi Pro for øyeblikkelig skytranskripsjon.';

  @override
  String get phoneHelpProcessorBody =>
      'Transkripsjon på selve enheten krever en støttet 64-bit telefonprosessor. Opptakene dine ligger trygt på telefonen din – eller oppgrader til Omi Pro for øyeblikkelig skytranskripsjon.';

  @override
  String get phoneHelpUnavailableBody =>
      'Transkripsjon på selve enheten er ikke tilgjengelig for denne telefonen eller språket ennå. Opptakene dine ligger trygt på telefonen din – eller oppgrader til Omi Pro for øyeblikkelig skytranskripsjon.';

  @override
  String get phoneHelpLinkedTitle => 'Hvorfor telefonen din ikke kan transkribere dette';

  @override
  String get phoneHelpLinkedBody =>
      'Denne lyden er ekstra tale for samtaler som allerede er lagret i skyen. Å transkribere den på telefonen din ville opprette dupliserte samtaler. Oppgrader til Omi Pro for å slå den sammen med de lagrede samtalene dine automatisk.';

  @override
  String get phoneHelpHowTitle => 'Slik fungerer transkripsjon på telefonen';

  @override
  String get phoneHelpChargingTitle => 'Gratis over natten mens den lader';

  @override
  String get phoneHelpChargingBody =>
      'Omi transkriberer lagrede opptak automatisk mens telefonen er koblet til lader (trenger Wi-Fi én gang for å laste ned talemodellen).';

  @override
  String get phoneHelpOnDemandTitle => 'På forespørsel når som helst';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Trykk på $button for å behandle umiddelbart (bruker batteri).';
  }

  @override
  String get phoneHelpProTitle => 'Umiddelbart med Omi Pro';

  @override
  String get phoneHelpProBody => 'Oppgrader for sanntids skytranskripter og taleretiketter uten å vente på laderen.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name har ikke satt opp stemme ennå. Kopier denne prompten og lim den inn til $name, slik at den kan svare på Pendant-knappen.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Kopier prompt for stemmeoppsett';

  @override
  String leadAgentSentTo(String name) {
    return 'Sendt til $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Sendt til $name · Levert';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Sendt til $name · I kø';
  }

  @override
  String get personaSourcesTitle => 'Vil du la personaen din bruke private data?';

  @override
  String get personaSourcesPublishTitle => 'Vil du gjøre personaen din offentlig?';

  @override
  String personaSourcesPublicBody(String name) {
    return '«$name» er offentlig. Personer som chatter med den kan lære av alt den bruker.';
  }

  @override
  String get personaSourcesNow => 'Akkurat nå kan det omfatte de private minnene dine og nylige samtaler.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Når «$name» er offentlig, kan personer som chatter med den lære av alt den bruker. Velg hva det skal være.';
  }

  @override
  String get personaSourcesPublicOnly => 'Bruk bare offentlige data';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Bare minner som er satt til offentlig og dine tilkoblede X-innlegg. Omi skriver om personaen din og beskrivelsen deretter.';

  @override
  String get personaSourcesAllow => 'Tillat private data';

  @override
  String get personaSourcesAllowDetail =>
      'Også de private minnene dine og nylige samtaler. Andre personer kan finne ut hva som er i dem.';

  @override
  String get personaSourcesLater =>
      'Ingenting endres før du velger. Du kan svare eller endre dette i Innstillinger, under Data og personvern.';

  @override
  String get personaSourcesChangeLater => 'Du kan endre dette senere i Innstillinger, under Data og personvern.';

  @override
  String get personaSourcesSavedPublicOnly => 'Lagret. Omi skriver om personaen din.';

  @override
  String get personaSourcesSavedAllowed => 'Lagret. Personaen din kan bruke private data.';

  @override
  String get personaSourcesSetting => 'Offentlig persona';

  @override
  String get personaSourcesSettingDetail => 'Hva personer kan lære av personaen din';

  @override
  String get personaSourcesStatePublicOnly => 'Bruker bare offentlige minner og X-innlegg';

  @override
  String get personaSourcesStateAllowed => 'Kan bruke private minner og samtaler';

  @override
  String get personaSourcesStateUnanswered => 'Ikke valgt ennå. Kan bruke nylige samtaler';

  @override
  String get freshNoOmiGetOne => 'Har du ikke en Omi? Skaff deg en';

  @override
  String get freshKickerPrivacy => 'Personvern';

  @override
  String get freshDataEncrypted => 'Kryptert';

  @override
  String get freshDataEncryptedDetail => 'Under overføring og lagring';

  @override
  String get freshDataOpenSource => 'Åpen kildekode';

  @override
  String get freshDataOpenSourceDetail => 'Alle kan sjekke hva den gjør';

  @override
  String get freshDataDelete => 'Slett når som helst';

  @override
  String get freshDataDeleteDetail => 'En samtale eller alle dataene dine';

  @override
  String get freshKickerImportant => 'Viktig';

  @override
  String get freshPermissionsTitle => 'Slå på varsler og posisjon';

  @override
  String get freshPermissionsNoteIphone => 'iPhone spør om hver av dem.';

  @override
  String get freshPermissionsNotePhone => 'Telefonen spør om hver av dem.';

  @override
  String get freshSampleNotification => 'Prat med Sam: 3 oppfølginger';

  @override
  String get freshSamplePlace => 'Kaffe med Sam';

  @override
  String get freshSamplePlaceDetail => 'Sentrum · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Varsler er av';

  @override
  String get freshNotificationsOffBody => 'Du får ikke varsler når oppsummeringer eller oppgaver er klare.';

  @override
  String get freshLocationOffTitle => 'Posisjon er av';

  @override
  String get freshLocationOffBody => 'Samtalene viser ikke hvor de fant sted.';

  @override
  String get freshTurnOnInSettings => 'Slå på i Innstillinger';

  @override
  String get freshContinueWithout => 'Fortsett likevel';

  @override
  String get freshMoreLanguages => 'Flere språk';

  @override
  String get freshRedLightReady => 'Rødt lys betyr klar til å kobles til.';

  @override
  String get freshKickerTour => 'Omvisning';

  @override
  String get freshTourBody => 'En rask, praktisk omvisning. Omtrent 2 minutter.';

  @override
  String get freshKickerAsk => 'Spør';

  @override
  String get freshAskTitle => 'Omi kan svare på spørsmålene dine';

  @override
  String get freshOneShortPress => 'Ett kort trykk';

  @override
  String get freshAskOutLoud => 'Spør høyt om hva som helst';

  @override
  String get freshPressAgain => 'Trykk på knappen igjen når du er ferdig';

  @override
  String get freshVoiceOffDetail => 'Svarene blir på skjermen';

  @override
  String get freshVoiceHeadphonesDetail => 'Privat, bare i ørene dine';

  @override
  String get freshVoiceAlwaysDetail => 'Telefonhøyttaler når du ikke har hodetelefoner';

  @override
  String get freshKickerPower => 'Av og på';

  @override
  String get freshTurnOffTitle => 'Slå av Omi-en';

  @override
  String get freshTurnOffDetail => 'Lyset slukker og Omi slår seg av';

  @override
  String get freshTurnOnTitle => 'Slå på Omi-en igjen';

  @override
  String get freshTurnOnPress => 'Trykk på knappen én gang';

  @override
  String get freshTurnOnDetail => 'Omi vibrerer og begynner å ta opp igjen';

  @override
  String get freshLightBlue => 'Blått';

  @override
  String get freshLightRed => 'Rødt';

  @override
  String get freshLightNone => 'Ikke noe lys';

  @override
  String get freshLightReady => 'Klar til å kobles til';

  @override
  String get freshDoubleTapTitle => 'Velg hva et dobbelttrykk gjør';

  @override
  String get freshMuteDetail => 'Sett opptaket på pause når du vil ha privatliv';

  @override
  String get freshEndDetail => 'Lagre den og start en ny';

  @override
  String get freshStarDetail => 'Merk den som viktig';

  @override
  String get freshAskSummary => 'Trykk, snakk, trykk igjen';

  @override
  String get freshVoiceAnswers => 'Talesvar';

  @override
  String get freshHoldButton => 'Hold knappen inne';

  @override
  String get freshReplay => 'Ta omvisningen på nytt når som helst i Innstillinger.';

  @override
  String get freshKickerFirstRecording => 'Første opptak';

  @override
  String get freshWorkTitle => 'Hva jobber du med?';

  @override
  String get freshWorkFounder => 'Gründer';

  @override
  String get freshWorkManager => 'Leder';

  @override
  String get freshWorkEngineer => 'Ingeniør';

  @override
  String get freshWhyTitle => 'Hvorfor Omi?';

  @override
  String get freshChooseAny => 'Velg én eller flere';

  @override
  String get freshWhyMeetings => 'Møter';

  @override
  String get freshWhyStudying => 'Studier';

  @override
  String get freshKickerOneQuestion => 'Ett spørsmål';

  @override
  String get freshKickerAiTools => 'AI-verktøy';

  @override
  String get freshAiToolsTitle => 'Gi AI-en din ører';

  @override
  String freshAiToolsConnect(String app) {
    return 'Koble til $app';
  }

  @override
  String get freshKickerAlmostThere => 'Nesten ferdig';

  @override
  String get freshUseOnMac => 'Bruk Omi på Mac-en din';

  @override
  String get freshWhileYouWait => 'Mens du venter';

  @override
  String get freshTrialReminder => 'Vi minner deg på det før prøveperioden slutter.';

  @override
  String get doubleTapAskOmi => 'Spør Omi (enkelttrykk deaktivert)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Sammendraget er endret, så redigeringen din ble ikke lagret. Dobbelttrykk på sammendraget for å se teksten din.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Valget ditt er lagret, men $appName får ikke oppgavene dine ennå.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName har ikke bekreftet at oppdateringen er ferdig. Vent litt, og prøv igjen for å sjekke versjonen.';
  }

  @override
  String get omiStillPaused => 'Omi er fortsatt satt på pause';

  @override
  String get phoneCallNumberInvalid =>
      'Dette telefonnummeret ser ikke riktig ut. Sjekk det, eller legg til landskoden.';

  @override
  String get planChangedNowMessage => 'Den nye planen din er aktiv nå.';

  @override
  String get planChangedAfterTrialMessage => 'Gratisprøven din fortsetter. Den nye planen din starter når den slutter.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Endringen er planlagt! Årsplanen din fortsetter til slutten av faktureringsperioden, og bytter deretter automatisk til månedsplan.';

  @override
  String get transcriptLineChanged => 'Denne linjen ble endret mens du redigerte. Åpne den igjen for å rette den.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Appen din er klar, men ikonet feilet. Send prompten din igjen for å prøve bare ikonet på nytt.';

  @override
  String get summaryTranscriptionFailedTitle => 'Kunne ikke transkribere';

  @override
  String get tasksLoadFailed => 'Kunne ikke laste inn oppgavene dine.';

  @override
  String get couldNotLoadTask => 'Kunne ikke laste inn denne oppgaven';

  @override
  String get homeLockedProcess => 'Trykk for å behandle';

  @override
  String get processingLimitReached => 'Månedsgrense nådd';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Behandle $count opptak?',
      one: 'Behandle $count opptak?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Omtrent $count minutter',
      one: 'Omtrent $count minutt',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Omtrent $hours timer',
      one: 'Omtrent $hours time',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Venter på lyd';

  @override
  String get agentHandoffNotDelivered => 'Ikke levert';

  @override
  String get agentHandoffUnconfirmedTitle => 'Ikke bekreftet';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name har kanskje allerede fått dette. Sjekk $name før du spør igjen.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name har nådd grensen';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name er ikke koblet til';
  }

  @override
  String get agentHandoffDeclined => 'Ikke sendt. Omi kan ikke gjøre dette selv.';

  @override
  String get agentHandoffEarlierMessages => 'Nylige chatmeldinger sendes med.';

  @override
  String get agentHandoffIncluded => 'Tatt med i en senere forespørsel.';

  @override
  String get agentHandoffAsksOnce => 'Neste gang sender Omi med en gang, om nødvendig med nylige meldinger.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name svarer også på Pendant-knappen i stedet for Omi. Du kan endre dette under Integrasjoner.';
  }

  @override
  String get pendantButtonTitle => 'Pendant-knappen';

  @override
  String get pendantButtonOmiDetail => 'Svarer når du trykker på Pendant-knappen';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Trykk én gang for å snakke med $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Krever stemmeoppsett';

  @override
  String get pendantButtonSendTest => 'Send test';

  @override
  String get pendantButtonTestDelivered => 'Levert';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Levert på $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Stemmeinnboksen er ikke satt opp ennå';

  @override
  String get pendantButtonTestNotListening => 'Agenten lytter ikke akkurat nå';

  @override
  String get pendantButtonTestWakeUnavailable => 'Vekketjenesten er utilgjengelig — prøv igjen';

  @override
  String get pendantButtonTestTimeout => 'Tidsavbrudd ved venting på webhook';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook-URL-en ble avvist';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook returnerte $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'For mange tester. Vent ett minutt og prøv igjen.';

  @override
  String get pendantButtonTestFailed => 'Kunne ikke sende testen. Prøv igjen.';

  @override
  String get updatePaymentMethod => 'Oppdater betalingsmetode';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Lyd uten en bekreftet sikkerhetskopi ($duration) kan gå tapt permanent.';
  }

  @override
  String get exportIncomplete => 'Omi kunne ikke inkludere alle dataene dine. Ingen fil ble delt.';

  @override
  String get exportSaveFailed =>
      'Kunne ikke lagre eksporten på denne enheten. Sjekk tilgjengelig lagringsplass og prøv igjen.';

  @override
  String get syncInvalidFile => 'Omi kunne ikke laste opp en fil i dette formatet. Kontakt support for hjelp.';

  @override
  String get transcriptReadUnavailable => 'Vi kan ikke laste inn denne transkripsjonen akkurat nå.';

  @override
  String get connectDotStepPaste => 'Lim inn den kopierte meldingen i din Dot';

  @override
  String get connectDotSetUp => 'Konfigurer i Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Offline · Oppdatert $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Kunne ikke oppdatere · Oppdatert $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Sist oppdatert $time';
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
  String get batteryAfterFirstCharge => 'Batteriet vises etter første lading (~20–30 min)';

  @override
  String get batteryChargingFirstReading => 'Batteriet lades · avlesning om ~20–30 min';

  @override
  String get batteryFirstChargeFullLabel => 'Full lading';

  @override
  String get batteryFirstChargeFullValue => 'Rundt 45–60 minutter';

  @override
  String get batteryFirstChargeReliableLabel => 'Pålitelig avlesning';

  @override
  String get batteryFirstChargeReliableValue => 'Rundt 20–30 minutter på laderen';

  @override
  String get batteryFirstChargeSheetBody =>
      'Batteriprosenten på Omi-en din blir pålitelig etter første lading. Frem til da skjuler vi den slik at du ikke ser et unøyaktig tall.';

  @override
  String get batteryFirstChargeSheetTitle => 'Batteriavlesning';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Under lading kan avlesningen forbli skjult til du tar Omi kort av laderen.';

  @override
  String get pairingEmptyBlue => 'Blått lys? Koble Omi fra den andre telefonen din.';

  @override
  String get pairingEmptyRed => 'Konstant eller blinkende rødt lys? Hold Omi tett inntil iPhone-en din.';

  @override
  String get pairingEmptyWake => 'Ikke noe lys? Trykk én gang på Omis knapp. Fortsatt av? Lad det opp.';

  @override
  String get useLocationInChat => 'Bruk posisjon i chatten';

  @override
  String get useLocationInChatDesc =>
      'Del posisjonen din med Omi-chatten og nettsøk for å få lokale svar som vær og steder i nærheten.';

  @override
  String get pairingTurnBluetoothOn => 'Slå på Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth er av. Slå den på for å finne Omi-en din.';

  @override
  String get pairingBluetoothWaiting => 'Omi begynner å søke så snart Bluetooth er klar.';

  @override
  String get pairingBluetoothUnavailable => 'Sjekk telefonens Bluetooth-innstillinger og prøv igjen.';

  @override
  String get pairingNearbyDevices => 'Tillat enheter i nærheten';

  @override
  String get pairingNearbyReason => 'Omi trenger denne tillatelsen for å finne og koble til den bærbare enheten din.';

  @override
  String get pairingLocationReason => 'Denne versjonen av Android trenger tilgang til posisjon for å finne Omi-en din.';

  @override
  String get pairingNearbySettings =>
      'I Innstillinger trykker du på Tillatelser og gir Omi tilgang til enheter i nærheten.';

  @override
  String get pairingLocationSettings =>
      'I Innstillinger trykker du på Tillatelser og gir Omi tilgang til posisjon mens du bruker appen.';

  @override
  String get pairingBluetoothOffTitle => 'Slå på Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Venter på Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth utilgjengelig';

  @override
  String get setupGetOmiDevice => 'Skaff en Omi';

  @override
  String get pairingErrorTryAgain => 'Vi klarte ikke å koble til. La oss prøve igjen.';
}
