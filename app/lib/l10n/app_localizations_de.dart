// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for German (`de`).
class AppLocalizationsDe extends AppLocalizations {
  AppLocalizationsDe([String locale = 'de']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Berichte zur Aufnahmezuverlässigkeit teilen';

  @override
  String get chunkTimelineSharingDescription =>
      'Sende Aufnahmezeiten, Uploadstatus und Gerätezustand an den Omi-Support, damit er fehlende Aufnahmen untersuchen kann. Die Berichte enthalten weder Audio noch Transkripte.';

  @override
  String get sessionExpiredSignInAgain => 'Deine Sitzung ist abgelaufen — melde dich erneut an.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Gespräch';

  @override
  String get transcriptTab => 'Transkript';

  @override
  String get actionItemsTab => 'Aufgaben';

  @override
  String get deleteConversationTitle => 'Gespräch löschen?';

  @override
  String get conversationDeleteCloudWarning =>
      'Cloud-Kopien werden aus deinem Konto und von allen synchronisierten Geräten gelöscht. Sobald „Rückgängig“ verschwindet, ist die Löschung endgültig.';

  @override
  String get deleteConversationMessage =>
      'Dadurch werden auch zugehörige Erinnerungen, Aufgaben und Audiodateien gelöscht.';

  @override
  String get confirm => 'Bestätigen';

  @override
  String get cancel => 'Abbrechen';

  @override
  String get ok => 'OK';

  @override
  String get delete => 'Löschen';

  @override
  String get add => 'Hinzufügen';

  @override
  String get update => 'Aktualisieren';

  @override
  String get save => 'Speichern';

  @override
  String get edit => 'Bearbeiten';

  @override
  String get close => 'Schließen';

  @override
  String get clear => 'Löschen';

  @override
  String get copyTranscript => 'Transkript kopieren';

  @override
  String get copySummary => 'Zusammenfassung kopieren';

  @override
  String get copyConversationId => 'Gesprächs-ID kopieren';

  @override
  String get conversationIdCopied => 'Konversations-ID in Zwischenablage kopiert';

  @override
  String get testPrompt => 'Prompt testen';

  @override
  String get reprocessConversation => 'Gespräch neu verarbeiten';

  @override
  String get deleteConversation => 'Gespräch löschen';

  @override
  String get contentCopied => 'Inhalt in die Zwischenablage kopiert';

  @override
  String get failedToUpdateStarred => 'Favoriten-Status konnte nicht aktualisiert werden.';

  @override
  String get conversationUrlNotShared => 'Gesprächs-URL konnte nicht geteilt werden.';

  @override
  String get errorProcessingConversation => 'Fehler beim Verarbeiten des Gesprächs. Bitte versuche es später erneut.';

  @override
  String get noInternetConnection => 'Keine Internetverbindung';

  @override
  String get unableToDeleteConversation => 'Gespräch konnte nicht gelöscht werden';

  @override
  String get somethingWentWrong => 'Etwas ist schiefgelaufen! Bitte versuche es später erneut.';

  @override
  String get copyErrorMessage => 'Fehlermeldung kopieren';

  @override
  String get errorCopied => 'Fehlermeldung in die Zwischenablage kopiert';

  @override
  String get remaining => 'Verbleibend';

  @override
  String get loading => 'Laden…';

  @override
  String get loadingDuration => 'Lade Dauer…';

  @override
  String secondsCount(int count) {
    return '$count Sekunden';
  }

  @override
  String get people => 'Personen';

  @override
  String get addNewPerson => 'Neue Person hinzufügen';

  @override
  String get editPerson => 'Person bearbeiten';

  @override
  String get createPersonHint => 'Lege eine neue Person an und bring Omi bei, auch ihre Stimme zu erkennen!';

  @override
  String get speechProfile => 'Stimmprofil';

  @override
  String sampleNumber(int number) {
    return 'Beispiel $number';
  }

  @override
  String get settings => 'Einstellungen';

  @override
  String get language => 'Sprache';

  @override
  String get selectLanguage => 'Sprache auswählen';

  @override
  String get deleting => 'Löschen…';

  @override
  String get pleaseCompleteAuthentication =>
      'Bitte schließen Sie die Authentifizierung in Ihrem Browser ab. Kehren Sie danach zur App zurück.';

  @override
  String get failedToStartAuthentication => 'Authentifizierung konnte nicht gestartet werden';

  @override
  String get importStarted => 'Import gestartet! Du wirst benachrichtigt, wenn er abgeschlossen ist.';

  @override
  String get failedToStartImport => 'Import konnte nicht gestartet werden. Bitte versuche es erneut.';

  @override
  String get couldNotAccessFile => 'Die ausgewählte Datei konnte nicht geöffnet werden';

  @override
  String get askOmi => 'Omi fragen';

  @override
  String get done => 'Fertig';

  @override
  String get disconnected => 'Getrennt';

  @override
  String get searching => 'Suche läuft';

  @override
  String get connectDevice => 'Gerät verbinden';

  @override
  String get monthlyLimitReached => 'Sie haben Ihr monatliches Limit erreicht.';

  @override
  String get checkUsage => 'Nutzung prüfen';

  @override
  String get syncingRecordings => 'Synchronisiere Aufnahmen';

  @override
  String get recordingsToSync => 'Aufnahmen zu synchronisieren';

  @override
  String get allCaughtUp => 'Alles auf dem neuesten Stand';

  @override
  String get sync => 'Synchronisieren';

  @override
  String get pendantUpToDate => 'Pendant ist aktuell';

  @override
  String get allRecordingsSynced => 'Alle Aufnahmen sind synchronisiert';

  @override
  String get syncingInProgress => 'Synchronisierung läuft';

  @override
  String get readyToSync => 'Bereit zum Synchronisieren';

  @override
  String get tapSyncToStart => 'Tippen Sie auf Sync zum Starten';

  @override
  String get pendantStopQuestionTitle => 'Warum trägst du deinen Anhänger nicht mehr?';

  @override
  String get pendantStopReasonUncomfortable => 'Unangenehm zu tragen';

  @override
  String get pendantStopReasonHabit => 'Ich habe es vergessen oder mir nie angewöhnt';

  @override
  String get pendantStopReasonCharging => 'Aufladen ist umständlich';

  @override
  String get pendantStopReasonValue => 'Nicht nützlich genug';

  @override
  String get pendantStopReasonDevice => 'Ein Problem mit dem Gerät';

  @override
  String get pendantStopReasonOther => 'Sonstiges';

  @override
  String get pendantStopOptionalNote => 'Notiz hinzufügen (optional)';

  @override
  String get pendantStopSendNote => 'Notiz senden';

  @override
  String get pendantStopQuestionThanks => 'Danke für dein Feedback';

  @override
  String get pendantNotConnected => 'Pendant nicht verbunden. Zum Synchronisieren verbinden.';

  @override
  String get everythingSynced => 'Alles ist bereits synchronisiert.';

  @override
  String get recordingsNotSynced => 'Du hast Aufnahmen, die noch nicht synchronisiert sind.';

  @override
  String get syncingBackground => 'Wir synchronisieren Ihre Aufnahmen im Hintergrund weiter.';

  @override
  String get noConversationsYet => 'Noch keine Gespräche';

  @override
  String get noStarredConversations => 'Keine favorisierten Gespräche';

  @override
  String get starConversationHint => 'Um ein Gespräch zu favorisieren, öffne es und tippe oben auf das Sternsymbol.';

  @override
  String get searchConversations => 'Gespräche durchsuchen';

  @override
  String selectedCount(int count) {
    return '$count ausgewählt';
  }

  @override
  String get merge => 'Zusammenführen';

  @override
  String get mergeConversations => 'Gespräche zusammenführen';

  @override
  String mergeConversationsMessage(int count) {
    return '$count Gespräche werden zu einem zusammengeführt. Die ursprünglichen Gespräche werden gelöscht und können nicht wiederhergestellt werden.';
  }

  @override
  String get mergingInBackground => 'Zusammenführung im Hintergrund. Dies kann einen Moment dauern.';

  @override
  String get failedToStartMerge => 'Zusammenführung konnte nicht gestartet werden';

  @override
  String get askAnything => 'Frag, was du willst';

  @override
  String get noMessagesYet => 'Noch keine Nachrichten!\nWarum starten Sie keine Unterhaltung?';

  @override
  String get deletingMessages => 'Deine Nachrichten werden aus Omis Gedächtnis gelöscht…';

  @override
  String get messageCopied => '✨ Nachricht in Zwischenablage kopiert';

  @override
  String get cannotReportOwnMessage => 'Sie können Ihre eigenen Nachrichten nicht melden.';

  @override
  String get reportMessage => 'Nachricht melden';

  @override
  String get reportMessageConfirm => 'Diese Nachricht melden?';

  @override
  String get messageReported => 'Nachricht erfolgreich gemeldet.';

  @override
  String get thankYouFeedback => 'Danke für Ihr Feedback!';

  @override
  String get clearChat => 'Chat löschen';

  @override
  String get clearChatConfirm =>
      'Alle Nachrichten in diesem Chat werden gelöscht. Dies kann nicht rückgängig gemacht werden.';

  @override
  String get maxFilesLimit => 'Du kannst nur 4 Dateien gleichzeitig hochladen';

  @override
  String get chatWithOmi => 'Chat mit Omi';

  @override
  String get apps => 'Apps';

  @override
  String get noAppsFound => 'Keine Apps gefunden';

  @override
  String get tryAdjustingSearch => 'Passe deine Suche oder die Filter an';

  @override
  String get createYourOwnApp => 'Eigene App erstellen';

  @override
  String get searchApps => 'Apps suchen';

  @override
  String get myApps => 'Von mir erstellt';

  @override
  String get installedApps => 'Installierte Apps';

  @override
  String get unableToFetchApps =>
      'Apps konnten nicht geladen werden :(\n\nBitte überprüfe deine Internetverbindung und versuche es erneut.';

  @override
  String get aboutOmi => 'Über Omi';

  @override
  String get privacyPolicy => 'Datenschutzrichtlinie';

  @override
  String get visitWebsite => 'Website besuchen';

  @override
  String get helpOrInquiries => 'Hilfe oder Anfragen?';

  @override
  String get joinCommunity => 'Treten Sie der Community bei!';

  @override
  String get deleteAccountTitle => 'Konto löschen';

  @override
  String get deleteAccountConfirm => 'Sind Sie sicher, dass Sie Ihr Konto löschen möchten?';

  @override
  String get cannotBeUndone => 'Dies kann nicht rückgängig gemacht werden.';

  @override
  String get allDataErased => 'Deine Erinnerungen und Gespräche werden gelöscht.';

  @override
  String get appsDisconnected => 'Deine Apps und Integrationen werden getrennt.';

  @override
  String get exportBeforeDelete =>
      'Sie können Ihre Daten exportieren, bevor Sie Ihr Konto löschen. Einmal gelöscht, können sie nicht wiederhergestellt werden.';

  @override
  String get deleteAccountCheckbox =>
      'Ich verstehe, dass das Löschen meines Kontos dauerhaft ist und alle Daten, einschließlich Erinnerungen und Unterhaltungen, verloren gehen und nicht wiederhergestellt werden können.';

  @override
  String get areYouSure => 'Sind Sie sicher?';

  @override
  String get deleteAccountFinal =>
      'Diese Aktion ist unwiderruflich und wird Ihr Konto und alle zugehörigen Daten dauerhaft löschen. Sind Sie sicher, dass Sie fortfahren möchten?';

  @override
  String get deleteNow => 'Jetzt löschen';

  @override
  String get goBack => 'Zurück';

  @override
  String get checkBoxToConfirm =>
      'Aktivieren Sie das Kontrollkästchen, um zu bestätigen, dass Sie verstehen, dass das Löschen Ihres Kontos dauerhaft und unwiderruflich ist.';

  @override
  String get profile => 'Profil';

  @override
  String get name => 'Name';

  @override
  String get email => 'E-Mail';

  @override
  String get customVocabulary => 'Eigenes Vokabular';

  @override
  String get identifyingOthers => 'Andere erkennen';

  @override
  String get paymentMethods => 'Zahlungsmethoden';

  @override
  String get conversationDisplay => 'Gesprächsanzeige';

  @override
  String get dataPrivacy => 'Datenschutz';

  @override
  String get userId => 'Benutzer-ID';

  @override
  String get notSet => 'Nicht festgelegt';

  @override
  String get userIdCopied => 'Benutzer-ID in die Zwischenablage kopiert';

  @override
  String get systemDefault => 'Systemstandard';

  @override
  String get planAndUsage => 'Abonnement & Nutzung';

  @override
  String get offlineSync => 'Offline-Synchronisierung';

  @override
  String get autoSync => 'Automatische Synchronisierung';

  @override
  String get autoSyncDescription => 'Offline-Aufnahmen automatisch synchronisieren, wenn dein Gerät verbunden wird';

  @override
  String get omiButtonActions => 'Omi-Tastenaktionen';

  @override
  String get deviceSettings => 'Geräteeinstellungen';

  @override
  String get integrations => 'Integrationen';

  @override
  String get suggestFeature => 'Funktion vorschlagen';

  @override
  String get helpCenter => 'Hilfe-Center';

  @override
  String get developerSettings => 'Entwicklereinstellungen';

  @override
  String get getOmiForMac => 'Omi für Mac holen';

  @override
  String get referralProgram => 'Empfehlungsprogramm';

  @override
  String get signOut => 'Abmelden';

  @override
  String get appAndDeviceCopied => 'App- und Gerätedetails kopiert';

  @override
  String get wrapped2025 => 'Jahresrückblick 2025';

  @override
  String get yourPrivacyYourControl => 'Ihre Privatsphäre, Ihre Kontrolle';

  @override
  String get learnMore => 'Mehr erfahren…';

  @override
  String get dataProtectionLevel => 'Datenschutzniveau';

  @override
  String get appAccess => 'App-Zugriff';

  @override
  String get appAccessDesc =>
      'Die folgenden Apps können auf Ihre Daten zugreifen. Tippen Sie auf eine App, um deren Berechtigungen zu verwalten.';

  @override
  String get noAppsExternalAccess => 'Keine installierten Apps haben externen Zugriff auf Ihre Daten.';

  @override
  String get deviceName => 'Gerätename';

  @override
  String get deviceId => 'Geräte-ID';

  @override
  String get firmware => 'Firmware';

  @override
  String get sdCardSync => 'SD-Karten-Synchronisierung';

  @override
  String get hardwareRevision => 'Hardware-Revision';

  @override
  String get modelNumber => 'Modellnummer';

  @override
  String get manufacturer => 'Hersteller';

  @override
  String get doubleTap => 'Doppeltippen';

  @override
  String get ledBrightness => 'LED-Helligkeit';

  @override
  String get micGain => 'Mikrofonverstärkung';

  @override
  String get disconnect => 'Trennen';

  @override
  String get forgetDevice => 'Gerät entfernen';

  @override
  String get chargingIssues => 'Ladeprobleme';

  @override
  String get disconnectDevice => 'Gerät trennen';

  @override
  String get unpairDevice => 'Gerät entkoppeln';

  @override
  String get unpairAndForget => 'Gerät entkoppeln und entfernen';

  @override
  String get deviceDisconnectedMessage => 'Ihr Omi wurde getrennt 😔';

  @override
  String get deviceUnpairedMessage =>
      'Gerät entkoppelt. Öffne Einstellungen > Bluetooth und entferne das Gerät dort, um die Entkopplung abzuschließen.';

  @override
  String get unpairDialogTitle => 'Gerät entkoppeln';

  @override
  String get unpairDialogMessage =>
      'Dadurch wird das Gerät entkoppelt und kann mit einem anderen Telefon verbunden werden. Zum Abschließen musst du es unter Einstellungen > Bluetooth entfernen.';

  @override
  String get deviceNotConnected => 'Gerät nicht verbunden';

  @override
  String get connectDeviceMessage => 'Verbinde dein Omi-Gerät, um auf\nGeräteeinstellungen und Anpassungen zuzugreifen';

  @override
  String get deviceInfoSection => 'Geräteinformationen';

  @override
  String get customizationSection => 'Anpassung';

  @override
  String get hardwareSection => 'Hardware';

  @override
  String get v2Undetected => 'Offline-Synchronisierung nicht verfügbar';

  @override
  String get v2UndetectedMessage =>
      'Für die Offline-Synchronisierung ist ein verbundenes Omi-Gerät mit SD-Kartenspeicher erforderlich. Dein aktuelles Gerät unterstützt dies nicht.';

  @override
  String get endConversation => 'Gespräch beenden';

  @override
  String get pauseResume => 'Pause/Fortsetzen';

  @override
  String get starConversation => 'Gespräch favorisieren';

  @override
  String get doubleTapAction => 'Doppeltippen-Aktion';

  @override
  String get endAndProcess => 'Beenden & Verarbeiten';

  @override
  String get pauseResumeRecording => 'Aufnahme pausieren/fortsetzen';

  @override
  String get starOngoing => 'Laufendes Gespräch favorisieren';

  @override
  String get off => 'Aus';

  @override
  String get max => 'Max';

  @override
  String get mute => 'Stumm';

  @override
  String get quiet => 'Leise';

  @override
  String get normal => 'Normal';

  @override
  String get high => 'Hoch';

  @override
  String get micGainDescMuted => 'Mikrofon ist stummgeschaltet';

  @override
  String get micGainDescLow => 'Sehr leise - für laute Umgebungen';

  @override
  String get micGainDescModerate => 'Leise - für mäßigen Lärm';

  @override
  String get micGainDescNeutral => 'Neutral - ausgewogene Aufnahme';

  @override
  String get micGainDescSlightlyBoosted => 'Leicht verstärkt - normale Nutzung';

  @override
  String get micGainDescBoosted => 'Verstärkt - für ruhige Umgebungen';

  @override
  String get micGainDescHigh => 'Hoch - für entfernte oder leise Stimmen';

  @override
  String get micGainDescVeryHigh => 'Sehr hoch - für sehr leise Quellen';

  @override
  String get micGainDescMax => 'Maximum - mit Vorsicht verwenden';

  @override
  String get developerSettingsTitle => 'Entwicklereinstellungen';

  @override
  String get saving => 'Wird gespeichert…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'Transkription';

  @override
  String get conversationTimeout => 'Gesprächs-Timeout';

  @override
  String get conversationTimeoutConfig => 'Wie lange Omi bei Stille wartet, bevor ein Gespräch endet';

  @override
  String get importData => 'Daten importieren';

  @override
  String get debugDiagnostics => 'Debug & Diagnose';

  @override
  String get endpointUrl => 'Endpunkt-URL';

  @override
  String get noApiKeys => 'Noch keine API-Schlüssel';

  @override
  String get createKeyToStart => 'Erstellen Sie einen Schlüssel, um zu beginnen';

  @override
  String get createKey => 'Schlüssel erstellen';

  @override
  String get docs => 'Dokumentation';

  @override
  String get yourOmiInsights => 'Ihre Omi-Erkenntnisse';

  @override
  String get today => 'Heute';

  @override
  String get thisMonth => 'Diesen Monat';

  @override
  String get thisYear => 'Dieses Jahr';

  @override
  String get allTime => 'Gesamte Zeit';

  @override
  String get noActivityYet => 'Noch keine Aktivität';

  @override
  String get startConversationToSeeInsights => 'Starte ein Gespräch mit Omi,\num hier deine Nutzung zu sehen.';

  @override
  String get listening => 'Zuhören';

  @override
  String get listeningSubtitle => 'Gesamtzeit, die Omi aktiv zugehört hat.';

  @override
  String get understanding => 'Verstehen';

  @override
  String get providing => 'Bereitstellen';

  @override
  String get providingSubtitle => 'Aufgaben und Notizen, automatisch erfasst.';

  @override
  String get remembering => 'Erinnern';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Plan verwalten';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Ihr Plan endet am $date.';
  }

  @override
  String get basicPlan => 'Kostenloser Plan';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used von $limit Minuten verbraucht';
  }

  @override
  String get upgrade => 'Upgrade';

  @override
  String get upgradeToUnlimited => 'Auf Omi Pro upgraden';

  @override
  String basicPlanDesc(int limit) {
    return 'Dein Plan enthält $limit kostenlose Minuten pro Monat. Upgrade für unbegrenzte Nutzung.';
  }

  @override
  String get shareStatsMessage => 'Ich teile meine Omi-Statistiken! (omi.me - mein Always-On KI-Assistent)';

  @override
  String get sharePeriodToday => 'Heute hat Omi:';

  @override
  String get sharePeriodMonth => 'Diesen Monat hat Omi:';

  @override
  String get sharePeriodYear => 'Dieses Jahr hat Omi:';

  @override
  String get sharePeriodAllTime => 'Bisher hat Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 $minutes Minuten zugehört';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 $words Wörter verstanden';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ $count Erkenntnisse geliefert';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 $count Erinnerungen gespeichert';
  }

  @override
  String get debugLogs => 'Debug-Protokolle';

  @override
  String get debugLogsAutoDelete => 'Wird nach 3 Tagen automatisch gelöscht.';

  @override
  String get noLogFilesFound => 'Keine Protokolldateien gefunden.';

  @override
  String get omiDebugLog => 'Omi Debug-Protokoll';

  @override
  String get logShared => 'Protokoll geteilt';

  @override
  String get selectLogFile => 'Protokolldatei auswählen';

  @override
  String get shareLogs => 'Protokolle teilen';

  @override
  String get debugLogCleared => 'Debug-Protokoll gelöscht';

  @override
  String get exportStarted => 'Export gestartet. Dies kann einige Sekunden dauern…';

  @override
  String get exportAllData => 'Alle Daten exportieren';

  @override
  String get exportDataDesc => 'Unterhaltungen in eine JSON-Datei exportieren';

  @override
  String get exportedConversations => 'Exportierte Unterhaltungen von Omi';

  @override
  String get exportShared => 'Export geteilt';

  @override
  String get deleteKnowledgeGraphTitle => 'Wissensgraph löschen?';

  @override
  String get knowledgeGraphDeleted => 'Wissensgraph gelöscht';

  @override
  String deleteGraphFailed(String error) {
    return 'Löschen des Graphen fehlgeschlagen: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Wissensgraph löschen';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP-Server';

  @override
  String get mcpServerDesc => 'KI-Assistenten mit Ihren Daten verbinden';

  @override
  String get serverUrl => 'Server-URL';

  @override
  String get urlCopied => 'URL kopiert';

  @override
  String get apiKeyAuth => 'API-Schlüssel-Authentifizierung';

  @override
  String get header => 'Header';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'Client ID';

  @override
  String get clientSecret => 'Client Secret';

  @override
  String get useMcpApiKey => 'Verwenden Sie Ihren MCP-API-Schlüssel';

  @override
  String get webhooks => 'Webhooks';

  @override
  String get conversationEvents => 'Gesprächsereignisse';

  @override
  String get newConversationCreated => 'Neues Gespräch erstellt';

  @override
  String get realtimeTranscript => 'Echtzeit-Transkript';

  @override
  String get transcriptReceived => 'Transkript empfangen';

  @override
  String get audioBytes => 'Audio-Bytes';

  @override
  String get audioDataReceived => 'Audiodaten empfangen';

  @override
  String get intervalSeconds => 'Intervall (Sekunden)';

  @override
  String get daySummary => 'Tageszusammenfassung';

  @override
  String get summaryGenerated => 'Zusammenfassung generiert';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Konfiguration kopieren';

  @override
  String get configCopied => 'Konfiguration in die Zwischenablage kopiert';

  @override
  String get listeningMins => 'Zuhören (Min)';

  @override
  String get understandingWords => 'Verstehen (Wörter)';

  @override
  String get insights => 'Erkenntnisse';

  @override
  String get memories => 'Erinnerungen';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used von $limit Min. diesen Monat genutzt';
  }

  @override
  String get visibility => 'Sichtbarkeit';

  @override
  String get visibilitySubtitle => 'Lege fest, welche Gespräche in deiner Liste erscheinen';

  @override
  String get showShortConversations => 'Kurze Gespräche anzeigen';

  @override
  String get showShortConversationsDesc => 'Unterhaltungen anzeigen, die kürzer als der Schwellenwert sind';

  @override
  String get showDiscardedConversations => 'Gefilterte Gespräche anzeigen';

  @override
  String get showDiscardedConversationsDesc =>
      'Gefilterte Gespräche und solche mit Hintergrundgeräuschen auf der Startseite anzeigen';

  @override
  String get shortConversationThreshold => 'Schwellenwert für kurze Unterhaltungen';

  @override
  String get shortConversationThresholdSubtitle =>
      'Unterhaltungen, die kürzer als dies sind, werden ausgeblendet, sofern oben nicht aktiviert';

  @override
  String get durationThreshold => 'Dauerschwellenwert';

  @override
  String get durationThresholdDesc => 'Unterhaltungen ausblenden, die kürzer als dies sind';

  @override
  String minLabel(int count) {
    return '$count Min';
  }

  @override
  String get customVocabularyTitle => 'Eigenes Vokabular';

  @override
  String get addWords => 'Wörter hinzufügen';

  @override
  String get addWordsDesc => 'Namen, Begriffe oder ungewöhnliche Wörter';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Verbinden';

  @override
  String get comingSoon => 'Demnächst';

  @override
  String get integrationsFooter => 'Verbinden Sie Ihre Apps, um Daten und Metriken im Chat anzuzeigen.';

  @override
  String get completeAuthInBrowser =>
      'Bitte schließe die Authentifizierung in deinem Browser ab. Kehre danach zur App zurück.';

  @override
  String failedToStartAuth(String appName) {
    return 'Authentifizierung für $appName fehlgeschlagen';
  }

  @override
  String disconnectAppTitle(String appName) {
    return '$appName trennen?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Du kannst $appName jederzeit erneut verbinden.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Von $appName getrennt';
  }

  @override
  String get failedToDisconnect => 'Trennen fehlgeschlagen';

  @override
  String connectTo(String appName) {
    return 'Verbinden mit $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Du musst Omi den Zugriff auf deine $appName-Daten erlauben. Dafür wird dein Browser geöffnet.';
  }

  @override
  String get continueAction => 'Weiter';

  @override
  String get languageTitle => 'Sprache';

  @override
  String get primaryLanguage => 'Hauptsprache';

  @override
  String get automaticTranslation => 'Automatische Übersetzung';

  @override
  String get detectLanguages => '10+ Sprachen erkennen';

  @override
  String get authorizeSavingRecordings => 'Speichern von Aufnahmen autorisieren';

  @override
  String get thanksForAuthorizing => 'Danke für die Autorisierung!';

  @override
  String get needYourPermission => 'Wir benötigen Ihre Erlaubnis';

  @override
  String get alreadyGavePermission =>
      'Sie haben uns bereits die Erlaubnis gegeben, Ihre Aufnahmen zu speichern. Hier ist eine Erinnerung, warum wir sie brauchen:';

  @override
  String get wouldLikePermission =>
      'Wir möchten Ihre Erlaubnis, Ihre Sprachaufnahmen zu speichern. Hier ist der Grund:';

  @override
  String get improveSpeechProfile => 'Ihr Sprachprofil verbessern';

  @override
  String get improveSpeechProfileDesc =>
      'Wir verwenden Aufnahmen, um Ihr persönliches Sprachprofil weiter zu trainieren und zu verbessern.';

  @override
  String get trainFamilyProfiles => 'Profile für Freunde und Familie trainieren';

  @override
  String get trainFamilyProfilesDesc =>
      'Ihre Aufnahmen helfen uns, Profile für Ihre Freunde und Familie zu erkennen und zu erstellen.';

  @override
  String get enhanceTranscriptAccuracy => 'Transkriptionsgenauigkeit verbessern';

  @override
  String get legalNotice =>
      'Rechtlicher Hinweis: Die Rechtmäßigkeit der Aufnahme und Speicherung von Sprachdaten kann je nach Ihrem Standort und der Art und Weise, wie Sie diese Funktion nutzen, variieren. Es liegt in Ihrer Verantwortung, die Einhaltung der örtlichen Gesetze und Vorschriften sicherzustellen.';

  @override
  String get alreadyAuthorized => 'Bereits autorisiert';

  @override
  String get authorize => 'Autorisieren';

  @override
  String get revokeAuthorization => 'Autorisierung widerrufen';

  @override
  String get authorizationSuccessful => 'Autorisierung erfolgreich!';

  @override
  String get failedToAuthorize => 'Autorisierung fehlgeschlagen. Bitte versuchen Sie es erneut.';

  @override
  String get authorizationRevoked => 'Autorisierung widerrufen.';

  @override
  String get recordingsDeleted => 'Aufnahmen gelöscht.';

  @override
  String get failedToRevoke => 'Autorisierung konnte nicht widerrufen werden. Bitte versuchen Sie es erneut.';

  @override
  String get permissionRevokedTitle => 'Berechtigung widerrufen';

  @override
  String get permissionRevokedMessage => 'Möchten Sie, dass wir auch alle Ihre vorhandenen Aufnahmen löschen?';

  @override
  String get yes => 'Ja';

  @override
  String get editName => 'Name bearbeiten';

  @override
  String get howShouldOmiCallYou => 'Wie soll Omi dich nennen?';

  @override
  String get enterYourName => 'Gib deinen Namen ein';

  @override
  String get nameCannotBeEmpty => 'Name darf nicht leer sein';

  @override
  String get nameUpdatedSuccessfully => 'Name erfolgreich aktualisiert!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Liest die ausgewählten Kalender. Neue Termine landen in $calendar.';
  }

  @override
  String get calendarSettings => 'Kalendereinstellungen';

  @override
  String get calendarProviders => 'Kalenderanbieter';

  @override
  String get macOsCalendar => 'macOS Kalender';

  @override
  String get connectMacOsCalendar => 'Verbinden Sie Ihren lokalen macOS-Kalender';

  @override
  String get googleCalendar => 'Google Kalender';

  @override
  String get syncGoogleAccount => 'Mit Ihrem Google-Konto synchronisieren';

  @override
  String get showMeetingsMenuBar => 'Anstehende Meetings in der Menüleiste anzeigen';

  @override
  String get showMeetingsMenuBarDesc =>
      'Anzeige Ihres nächsten Meetings und der Zeit bis zum Beginn in der macOS-Menüleiste';

  @override
  String get showEventsNoParticipants => 'Ereignisse ohne Teilnehmer anzeigen';

  @override
  String get showEventsNoParticipantsDesc =>
      'Wenn aktiviert, zeigt \'Demnächst\' Ereignisse ohne Teilnehmer oder Video-Link an.';

  @override
  String get yourMeetings => 'Ihre Meetings';

  @override
  String get refresh => 'Aktualisieren';

  @override
  String get noUpcomingMeetings => 'Keine bevorstehenden Termine';

  @override
  String get checkingNextDays => 'Prüfe die nächsten 30 Tage';

  @override
  String get tomorrow => 'Morgen';

  @override
  String get googleCalendarComingSoon => 'Google Kalender Integration kommt bald!';

  @override
  String connectedAsUser(String userId) {
    return 'Verbunden als Benutzer: $userId';
  }

  @override
  String get defaultWorkspace => 'Standard-Arbeitsbereich';

  @override
  String get tasksCreatedInWorkspace => 'Aufgaben werden in diesem Arbeitsbereich erstellt';

  @override
  String get defaultProjectOptional => 'Standardprojekt (Optional)';

  @override
  String get leaveUnselectedTasks => 'Unmarkiert lassen, um Aufgaben ohne Projekt zu erstellen';

  @override
  String get noProjectsInWorkspace => 'Keine Projekte in diesem Arbeitsbereich gefunden';

  @override
  String get conversationTimeoutDesc => 'Wähle, nach wie viel Stille ein Gespräch automatisch beendet wird:';

  @override
  String get timeout2Minutes => '2 Minuten';

  @override
  String get timeout2MinutesDesc => 'Gespräch nach 2 Minuten Stille beenden';

  @override
  String get timeout5Minutes => '5 Minuten';

  @override
  String get timeout5MinutesDesc => 'Gespräch nach 5 Minuten Stille beenden';

  @override
  String get timeout10Minutes => '10 Minuten';

  @override
  String get timeout10MinutesDesc => 'Gespräch nach 10 Minuten Stille beenden';

  @override
  String get timeout30Minutes => '30 Minuten';

  @override
  String get timeout30MinutesDesc => 'Gespräch nach 30 Minuten Stille beenden';

  @override
  String get timeout4Hours => '4 Stunden';

  @override
  String get timeout4HoursDesc => 'Gespräch nach 4 Stunden Stille beenden';

  @override
  String get conversationEndAfterHours => 'Gespräche enden nun nach 4 Stunden Stille';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Gespräche enden nun nach $minutes Minute(n) Stille';
  }

  @override
  String get tellUsPrimaryLanguage => 'Nenne uns deine Hauptsprache';

  @override
  String get languageForTranscription =>
      'Omi verwendet diese Sprache für Transkriptionen, Zusammenfassungen und Erinnerungen.';

  @override
  String get singleLanguageModeInfo =>
      'Einzelsprachenmodus ist aktiviert. Die Übersetzung ist für höhere Genauigkeit deaktiviert.';

  @override
  String get searchLanguageHint => 'Sprache nach Name oder Code suchen';

  @override
  String get noLanguagesFound => 'Keine Sprachen gefunden';

  @override
  String get skip => 'Überspringen';

  @override
  String languageSetTo(String language) {
    return 'Sprache auf $language eingestellt';
  }

  @override
  String get failedToSetLanguage => 'Sprache konnte nicht eingestellt werden';

  @override
  String appSettings(String appName) {
    return '$appName-Einstellungen';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Von $appName trennen?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Dies entfernt deine $appName-Authentifizierung. Du musst dich neu verbinden, um es wieder zu verwenden.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Verbunden mit $appName';
  }

  @override
  String get account => 'Konto';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Deine Aufgaben werden mit deinem $appName-Konto synchronisiert';
  }

  @override
  String get defaultSpace => 'Standard-Space';

  @override
  String get selectSpaceInWorkspace => 'Wähle einen Space in deinem Arbeitsbereich';

  @override
  String get noSpacesInWorkspace => 'Keine Spaces in diesem Arbeitsbereich gefunden';

  @override
  String get defaultList => 'Standardliste';

  @override
  String get tasksAddedToList => 'Aufgaben werden zu dieser Liste hinzugefügt';

  @override
  String get noListsInSpace => 'Keine Listen in diesem Space gefunden';

  @override
  String failedToLoadRepos(String error) {
    return 'Repositories konnten nicht geladen werden: $error';
  }

  @override
  String get defaultRepoSaved => 'Standard-Repository gespeichert';

  @override
  String get failedToSaveDefaultRepo => 'Standard-Repository konnte nicht gespeichert werden';

  @override
  String get defaultRepository => 'Standard-Repository';

  @override
  String get selectDefaultRepoDesc =>
      'Wählen Sie ein Standard-Repository für das Erstellen von Issues. Sie können beim Erstellen von Issues immer noch ein anderes Repository angeben.';

  @override
  String get noReposFound => 'Keine Repositories gefunden';

  @override
  String get private => 'Privat';

  @override
  String updatedDate(String date) {
    return 'Aktualisiert am $date';
  }

  @override
  String get yesterday => 'Gestern';

  @override
  String daysAgo(int count) {
    return 'vor $count Tagen';
  }

  @override
  String get oneWeekAgo => 'vor 1 Woche';

  @override
  String weeksAgo(int count) {
    return 'vor $count Wochen';
  }

  @override
  String get oneMonthAgo => 'vor 1 Monat';

  @override
  String monthsAgo(int count) {
    return 'vor $count Monaten';
  }

  @override
  String get issuesCreatedInRepo => 'Issues werden in Ihrem Standard-Repository erstellt';

  @override
  String get taskIntegrations => 'Aufgaben-Integrationen';

  @override
  String get configureSettings => 'Einstellungen konfigurieren';

  @override
  String get completeAuthBrowser =>
      'Bitte schließe die Authentifizierung in deinem Browser ab. Kehre danach zur App zurück.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Authentifizierung für $appName konnte nicht gestartet werden';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Mit $appName verbinden';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Du musst Omi erlauben, Aufgaben in deinem $appName-Konto zu erstellen. Dafür wird dein Browser geöffnet.';
  }

  @override
  String get continueButton => 'Weiter';

  @override
  String appIntegration(String appName) {
    return '$appName-Integration';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName wird noch nicht unterstützt.';
  }

  @override
  String get gotIt => 'Verstanden';

  @override
  String get tasksExportedOneApp => 'Aufgaben können jeweils nur in eine App exportiert werden.';

  @override
  String get completeYourUpgrade => 'Schließe dein Upgrade ab';

  @override
  String get importConfiguration => 'Konfiguration importieren';

  @override
  String get exportConfiguration => 'Konfiguration exportieren';

  @override
  String get bringYourOwn => 'Bring Your Own';

  @override
  String get payYourSttProvider => 'Kostenlos in Omi. Du zahlst deinen Transkriptionsanbieter direkt.';

  @override
  String get omiUnlimited => 'Omi Unbegrenzt';

  @override
  String get hostRequired => 'Host ist erforderlich';

  @override
  String get validPortRequired => 'Gültiger Port ist erforderlich';

  @override
  String get validWebsocketUrlRequired => 'Gültige WebSocket-URL ist erforderlich (wss://)';

  @override
  String get apiUrlRequired => 'API-URL ist erforderlich';

  @override
  String get apiKeyRequired => 'API-Schlüssel ist erforderlich';

  @override
  String get invalidJsonConfig => 'Ungültige JSON-Konfiguration';

  @override
  String errorSaving(String error) {
    return 'Fehler beim Speichern: $error';
  }

  @override
  String get configCopiedToClipboard => 'Konfiguration in die Zwischenablage kopiert';

  @override
  String get pasteJsonConfig => 'Füge deine JSON-Konfiguration unten ein:';

  @override
  String get addApiKeyAfterImport => 'Du musst deinen eigenen API-Schlüssel nach dem Importieren hinzufügen';

  @override
  String get paste => 'Einfügen';

  @override
  String get import => 'Importieren';

  @override
  String get invalidProviderInConfig => 'Ungültiger Anbieter in der Konfiguration';

  @override
  String importedConfig(String providerName) {
    return '$providerName-Konfiguration importiert';
  }

  @override
  String invalidJson(String error) {
    return 'Ungültiges JSON: $error';
  }

  @override
  String get provider => 'Anbieter';

  @override
  String get live => 'Live';

  @override
  String get onDevice => 'Auf dem Gerät';

  @override
  String get apiUrl => 'API-URL';

  @override
  String get enterSttHttpEndpoint => 'Gib deinen STT-HTTP-Endpunkt ein';

  @override
  String get websocketUrl => 'WebSocket-URL';

  @override
  String get enterLiveSttWebsocket => 'Gib deinen Live-STT-WebSocket-Endpunkt ein';

  @override
  String get apiKey => 'API-Schlüssel';

  @override
  String get enterApiKey => 'Gib deinen API-Schlüssel ein';

  @override
  String get storedLocallyNeverShared =>
      'Auf diesem Telefon gespeichert. Wird nur an deinen Transkriptionsanbieter gesendet.';

  @override
  String get host => 'Host';

  @override
  String get port => 'Port';

  @override
  String get advanced => 'Erweitert';

  @override
  String get configuration => 'Konfiguration';

  @override
  String get requestConfiguration => 'Anfragekonfiguration';

  @override
  String get responseSchema => 'Antwortschema';

  @override
  String get modified => 'Geändert';

  @override
  String get resetRequestConfig => 'Anfragekonfiguration auf Standard zurücksetzen';

  @override
  String get logs => 'Protokolle';

  @override
  String get logsCopied => 'Protokolle kopiert';

  @override
  String get noLogsYet =>
      'Noch keine Protokolle. Nimm etwas auf, um Anfragen an deinen Transkriptionsanbieter zu sehen.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device nimmt in einem Format auf, das dieser Anbieter nicht lesen kann ($reason), daher wird stattdessen die Transkription von Omi verwendet.';
  }

  @override
  String get omiTranscription => 'Omi Transkription';

  @override
  String get instantSpeakerLabels => 'Sofortige Sprecherkennzeichnung';

  @override
  String get languageTranslation => 'Übersetzung in 100+ Sprachen';

  @override
  String get autoLanguageDetection => 'Automatische Spracherkennung';

  @override
  String get saveChanges => 'Änderungen speichern';

  @override
  String get resetToDefault => 'Auf Standard zurücksetzen';

  @override
  String get viewTemplate => 'Vorlage anzeigen';

  @override
  String get trySomethingLike => 'Probier zum Beispiel …';

  @override
  String get tryIt => 'Ausprobieren';

  @override
  String get creatingPlan => 'Erstelle Plan';

  @override
  String get developingLogic => 'Entwickle Logik';

  @override
  String get designingApp => 'Gestalte App';

  @override
  String get generatingIconStep => 'Generiere Icon';

  @override
  String get finalTouches => 'Letzte Schliffe';

  @override
  String get processing => 'Wird verarbeitet';

  @override
  String get features => 'Funktionen';

  @override
  String get creatingYourApp => 'Deine App wird erstellt…';

  @override
  String get generatingIcon => 'Generiere Icon…';

  @override
  String get whatShouldWeMake => 'Was sollen wir bauen?';

  @override
  String get appName => 'App-Name';

  @override
  String get description => 'Beschreibung';

  @override
  String get publicLabel => 'Öffentlich';

  @override
  String get privateLabel => 'Privat';

  @override
  String get free => 'Kostenlos';

  @override
  String get perMonth => '/ Monat';

  @override
  String get tailoredConversationSummaries => 'Maßgeschneiderte Gesprächszusammenfassungen';

  @override
  String get customChatbotPersonality => 'Benutzerdefinierte Chatbot-Persönlichkeit';

  @override
  String get makePublic => 'Öffentlich machen';

  @override
  String get anyoneCanDiscover => 'Jeder kann deine App entdecken';

  @override
  String get onlyYouCanUse => 'Nur du kannst diese App verwenden';

  @override
  String get paidApp => 'Kostenpflichtige App';

  @override
  String get usersPayToUse => 'Benutzer zahlen für die Nutzung deiner App';

  @override
  String get freeForEveryone => 'Kostenlos für alle';

  @override
  String get perMonthLabel => '/ Monat';

  @override
  String get creating => 'Erstellen…';

  @override
  String get createApp => 'App erstellen';

  @override
  String get searchingForDevices => 'Suche nach Geräten';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'GERÄTE',
      one: 'GERÄT',
    );
    return '$count $_temp0 IN DER NÄHE GEFUNDEN';
  }

  @override
  String get pairingSuccessful => 'Kopplung erfolgreich';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Fehler beim Verbinden mit Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Nicht erneut anzeigen';

  @override
  String get iUnderstand => 'Ich verstehe';

  @override
  String get enableBluetooth => 'Bluetooth aktivieren';

  @override
  String get bluetoothNeeded =>
      'Omi benötigt Bluetooth, um sich mit deinem Wearable zu verbinden. Bitte aktiviere Bluetooth und versuche es erneut.';

  @override
  String get contactSupport => 'Support kontaktieren?';

  @override
  String get connectLater => 'Später verbinden';

  @override
  String get grantPermissions => 'Berechtigungen erteilen';

  @override
  String get backgroundActivity => 'Hintergrundaktivität';

  @override
  String get backgroundActivityDesc =>
      'Damit Omi weiter aufnimmt, wenn der Bildschirm aus ist oder du die App wechselst.';

  @override
  String get locationAccess => 'Standortzugriff';

  @override
  String get locationAccessDesc => 'Damit Omi festhalten kann, wo deine Gespräche stattgefunden haben.';

  @override
  String get notifications => 'Benachrichtigungen';

  @override
  String get notificationsDesc =>
      'Damit Omi dir Gesprächszusammenfassungen, Aufgabenerinnerungen und Antworten deiner Apps senden kann.';

  @override
  String get locationServiceDisabled => 'Standortdienst deaktiviert';

  @override
  String get locationServiceDisabledDesc =>
      'Ortungsdienste sind auf diesem Gerät deaktiviert. Aktiviere sie in den Einstellungen.';

  @override
  String get backgroundLocationDenied => 'Hintergrundstandortzugriff verweigert';

  @override
  String get backgroundLocationDeniedDesc =>
      'Bitte gehen Sie zu den Geräteeinstellungen und setzen Sie die Standortberechtigung auf \'Immer zulassen\'';

  @override
  String get lovingOmi => 'Gefällt Ihnen Omi?';

  @override
  String get maybeLater => 'Vielleicht später';

  @override
  String get speechProfileIntro => 'Omi muss Ihre Ziele und Ihre Stimme lernen. Sie können es später ändern.';

  @override
  String get getStarted => 'Loslegen';

  @override
  String get allDone => 'Alles erledigt!';

  @override
  String get skipThisQuestion => 'Diese Frage überspringen';

  @override
  String get skipForNow => 'Vorerst überspringen';

  @override
  String get connectionError => 'Verbindungsfehler';

  @override
  String get connectionErrorDesc =>
      'Verbindung zum Server fehlgeschlagen. Bitte überprüfe deine Internetverbindung und versuche es erneut.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Ungültige Aufnahme erkannt';

  @override
  String get multipleSpeakersDesc =>
      'Es scheint, dass mehrere Sprecher in der Aufnahme sind. Bitte stellen Sie sicher, dass Sie sich an einem ruhigen Ort befinden, und versuchen Sie es erneut.';

  @override
  String get discardedOnlyRecording => 'Diese Aufnahme war zu kurz oder leer und wurde nicht behalten.';

  @override
  String get tooShortDesc => 'Zu wenig Sprache für ein Gespräch. Sprich mindestens 30 Sekunden lang.';

  @override
  String get invalidRecordingDesc =>
      'Bitte stellen Sie sicher, dass Sie mindestens 5 Sekunden und nicht mehr als 90 Sekunden sprechen.';

  @override
  String get areYouThere => 'Sind Sie da?';

  @override
  String get noSpeechDesc =>
      'Wir konnten keine Sprache erkennen. Bitte stellen Sie sicher, dass Sie mindestens 10 Sekunden und nicht mehr als 3 Minuten sprechen.';

  @override
  String get connectionLost => 'Verbindung unterbrochen';

  @override
  String get connectionLostDesc =>
      'Die Verbindung wurde unterbrochen. Bitte überprüfen Sie Ihre Internetverbindung und versuchen Sie es erneut.';

  @override
  String get tryAgain => 'Erneut versuchen';

  @override
  String get connectOmiOmiGlass => 'Omi / OmiGlass verbinden';

  @override
  String get continueWithoutDevice => 'Ohne Gerät fortfahren';

  @override
  String get permissionsRequired => 'Berechtigungen erforderlich';

  @override
  String get permissionsRequiredDesc =>
      'Diese App braucht Zugriff auf Bluetooth und Standort, um richtig zu funktionieren. Bitte aktiviere beides in den Einstellungen.';

  @override
  String get openSettings => 'Einstellungen öffnen';

  @override
  String get whatsYourName => 'Wie heißt du?';

  @override
  String get speakTranscribeSummarize => 'Sprechen. Transkribieren. Zusammenfassen.';

  @override
  String get signInWithApple => 'Mit Apple anmelden';

  @override
  String get signInWithGoogle => 'Mit Google anmelden';

  @override
  String get byContinuingAgree => 'Wenn Sie fortfahren, stimmen Sie unseren ';

  @override
  String get termsOfUse => 'Nutzungsbedingungen';

  @override
  String get omiYourAiCompanion => 'Omi – Ihr KI-Begleiter';

  @override
  String get captureEveryMoment => 'Omi zeichnet deine Gespräche auf und schreibt\ndir die Zusammenfassung und To-dos.';

  @override
  String get appleWatchSetup => 'Apple Watch einrichten';

  @override
  String get permissionRequestedExclaim => 'Berechtigung angefordert!';

  @override
  String get microphonePermission => 'Mikrofonberechtigung';

  @override
  String get permissionGrantedNow =>
      'Berechtigung erteilt! Jetzt:\n\nÖffne die Omi-App auf deiner Uhr und tippe unten auf „Weiter“';

  @override
  String get needMicrophonePermission =>
      'Wir brauchen Zugriff auf das Mikrofon.\n\n1. Tippe auf „Berechtigung erteilen“\n2. Erlaube den Zugriff auf deinem iPhone\n3. Die Uhr-App wird geschlossen\n4. Öffne sie erneut und tippe auf „Weiter“';

  @override
  String get grantPermissionButton => 'Berechtigung erteilen';

  @override
  String get needHelp => 'Brauchst du Hilfe?';

  @override
  String get troubleshootingSteps =>
      'Fehlerbehebung:\n\n1. Stelle sicher, dass Omi auf deiner Uhr installiert ist\n2. Öffne die Omi-App auf deiner Uhr\n3. Achte auf die Berechtigungsabfrage\n4. Tippe bei Aufforderung auf „Zulassen“\n5. Die App auf deiner Uhr wird geschlossen – öffne sie erneut\n6. Komm zurück und tippe auf deinem iPhone auf „Weiter“';

  @override
  String get recordingStartedSuccessfully => 'Aufnahme erfolgreich gestartet!';

  @override
  String get permissionNotGrantedYet =>
      'Berechtigung noch nicht erteilt. Bitte prüfe, ob du den Mikrofonzugriff erlaubt und die App auf deiner Uhr erneut geöffnet hast.';

  @override
  String errorRequestingPermission(String error) {
    return 'Fehler beim Anfordern der Berechtigung: $error';
  }

  @override
  String errorStartingRecording(String error) {
    return 'Fehler beim Starten der Aufnahme: $error';
  }

  @override
  String get selectPrimaryLanguage => 'Wähle deine Hauptsprache';

  @override
  String get languageBenefits => 'Omi verwendet diese Sprache für Transkriptionen, Zusammenfassungen und Erinnerungen.';

  @override
  String get whatsYourPrimaryLanguage => 'Was ist deine Hauptsprache?';

  @override
  String get selectYourLanguage => 'Wähle deine Sprache';

  @override
  String get actionItemsTitle => 'Aufgaben';

  @override
  String get actionItemsDescription => 'Tippen zum Bearbeiten • Lang drücken zum Auswählen • Wischen für Aktionen';

  @override
  String get tabToDo => 'Zu erledigen';

  @override
  String get tabDone => 'Erledigt';

  @override
  String get tabOld => 'Alt';

  @override
  String get emptyTodoMessage => '🎉 Alles erledigt!\nKeine ausstehenden Aufgaben';

  @override
  String get emptyDoneMessage => 'Noch keine erledigten Elemente';

  @override
  String get emptyOldMessage => '✅ Keine alten Aufgaben';

  @override
  String get noItems => 'Keine Elemente';

  @override
  String get actionItemMarkedIncomplete => 'Aufgabe als unvollständig markiert';

  @override
  String get actionItemCompleted => 'Aufgabe erledigt';

  @override
  String get deleteActionItemTitle => 'Aufgabe löschen';

  @override
  String get deleteActionItemMessage => 'Diese Aufgabe löschen?';

  @override
  String get deleteSelectedItemsTitle => 'Ausgewählte Elemente löschen';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return '$count ausgewählte Aufgaben$s löschen?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Aufgabe \"$description\" gelöscht';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count Aufgaben$s gelöscht';
  }

  @override
  String get failedToDeleteItem => 'Löschen der Aufgabe fehlgeschlagen';

  @override
  String get failedToDeleteItems => 'Löschen der Elemente fehlgeschlagen';

  @override
  String get failedToDeleteSomeItems => 'Löschen einiger Elemente fehlgeschlagen';

  @override
  String get welcomeActionItemsTitle => 'Bereit für Aufgaben';

  @override
  String get welcomeActionItemsDescription =>
      'Ihre KI extrahiert automatisch Aufgaben aus Ihren Unterhaltungen. Sie erscheinen hier, wenn sie erstellt wurden.';

  @override
  String get autoExtractionFeature => 'Automatisch aus Unterhaltungen extrahiert';

  @override
  String get editSwipeFeature => 'Tippen zum Bearbeiten, Wischen zum Erledigen oder Löschen';

  @override
  String itemsSelected(int count) {
    return '$count ausgewählt';
  }

  @override
  String get selectAll => 'Alle auswählen';

  @override
  String get deleteSelected => 'Ausgewählte löschen';

  @override
  String get searchMemories => 'Erinnerungen durchsuchen';

  @override
  String get memoryDeleted => 'Erinnerung gelöscht';

  @override
  String get memoryHistoryPartial =>
      'Ein Teil des Erinnerungsverlaufs ist nicht verfügbar. Der bisher empfangene Verlauf wird angezeigt.';

  @override
  String get memoryHistory => 'Verlauf';

  @override
  String get recordingWithYourPhone => 'Aufnahme mit deinem Handy';

  @override
  String get wrapUp => 'Abschließen';

  @override
  String get recordingDiscarded => 'Aufnahme verworfen';

  @override
  String get undo => 'Rückgängig';

  @override
  String get noMemoriesYet => 'Noch keine Erinnerungen';

  @override
  String get noAutoMemories => 'Noch keine automatischen Erinnerungen';

  @override
  String get noManualMemories => 'Noch keine manuellen Erinnerungen';

  @override
  String get noMemoriesInCategories => 'Keine Erinnerungen in diesen Kategorien';

  @override
  String get noMemoriesFound => 'Keine Erinnerungen gefunden';

  @override
  String get addFirstMemory => 'Erste Erinnerung hinzufügen';

  @override
  String get clearMemoryTitle => 'Omis Gedächtnis löschen';

  @override
  String get clearMemoryMessage =>
      'Alle deine Erinnerungen werden gelöscht. Dies kann nicht rückgängig gemacht werden.';

  @override
  String get clearMemoryButton => 'Gedächtnis löschen';

  @override
  String get memoryClearedSuccess => 'Omis Gedächtnis über dich wurde gelöscht';

  @override
  String get noMemoriesToDelete => 'Keine Erinnerungen zum Löschen';

  @override
  String get createMemoryTooltip => 'Neue Erinnerung erstellen';

  @override
  String get createActionItemTooltip => 'Neue Aufgabe erstellen';

  @override
  String get memoryManagement => 'Erinnerungsverwaltung';

  @override
  String get filterMemories => 'Erinnerungen filtern';

  @override
  String totalMemoriesCount(int count) {
    return 'Du hast insgesamt $count Erinnerungen';
  }

  @override
  String get publicMemories => 'Öffentliche Erinnerungen';

  @override
  String get privateMemories => 'Private Erinnerungen';

  @override
  String get makeAllPrivate => 'Alle Erinnerungen privat machen';

  @override
  String get makeAllPublic => 'Alle Erinnerungen öffentlich machen';

  @override
  String get deleteAllMemories => 'Alle Erinnerungen löschen';

  @override
  String get allMemoriesPrivateResult => 'Alle Erinnerungen sind jetzt privat';

  @override
  String get allMemoriesPublicResult => 'Alle Erinnerungen sind jetzt öffentlich';

  @override
  String get newMemory => '✨ Neue Erinnerung';

  @override
  String get editMemory => '✏️ Erinnerung bearbeiten';

  @override
  String get pinAsBaseline => 'Als Basis anheften';

  @override
  String get unpinAsBaseline => 'Von Basis lösen';

  @override
  String get baselineMemory => 'Basis-Erinnerung';

  @override
  String get memoryContentHint => 'Ich bevorzuge Besprechungen am Vormittag.';

  @override
  String get failedToSaveMemory => 'Speichern fehlgeschlagen. Bitte überprüfe deine Verbindung.';

  @override
  String get saveMemory => 'Erinnerung speichern';

  @override
  String get retry => 'Erneut versuchen';

  @override
  String get createActionItem => 'Aufgabe erstellen';

  @override
  String get editActionItem => 'Aufgabe bearbeiten';

  @override
  String get actionItemDescriptionHint => 'Was muss getan werden?';

  @override
  String get actionItemDescriptionEmpty => 'Aufgabenbeschreibung darf nicht leer sein.';

  @override
  String get actionItemUpdated => 'Aufgabe aktualisiert';

  @override
  String get failedToUpdateActionItem => 'Aufgabe konnte nicht aktualisiert werden';

  @override
  String get actionItemCreated => 'Aufgabe erstellt';

  @override
  String get failedToCreateActionItem => 'Aufgabe konnte nicht erstellt werden';

  @override
  String get dueDate => 'Fälligkeitsdatum';

  @override
  String get time => 'Zeit';

  @override
  String get addDueDate => 'Fälligkeitsdatum hinzufügen';

  @override
  String get pressDoneToSave => 'Drücken Sie Fertig zum Speichern';

  @override
  String get pressDoneToCreate => 'Drücken Sie Fertig zum Erstellen';

  @override
  String get filterAll => 'Alle';

  @override
  String get filterSystem => 'Über dich';

  @override
  String get filterInteresting => 'Erkenntnisse';

  @override
  String get filterManual => 'Manuell';

  @override
  String get completed => 'Abgeschlossen';

  @override
  String get markComplete => 'Als erledigt markieren';

  @override
  String get actionItemDeleted => 'Aufgabe gelöscht';

  @override
  String get failedToDeleteActionItem => 'Aufgabe konnte nicht gelöscht werden';

  @override
  String get deleteActionItemConfirmTitle => 'Aufgabe löschen';

  @override
  String get deleteActionItemConfirmMessage => 'Diese Aufgabe löschen?';

  @override
  String get appLanguage => 'App-Sprache';

  @override
  String get appInterfaceSectionTitle => 'App-Oberfläche';

  @override
  String get speechTranscriptionSectionTitle => 'Sprache und Transkription';

  @override
  String get languageSettingsHelperText =>
      'Die App-Sprache ändert Menüs und Schaltflächen. Die Hauptsprache beeinflusst, wie deine Aufnahmen transkribiert werden.';

  @override
  String get translationNotice => 'Übersetzungshinweis';

  @override
  String get translationNoticeMessage =>
      'Omi übersetzt Gespräche in deine Hauptsprache. Du kannst sie jederzeit unter Einstellungen → Profile ändern.';

  @override
  String get pleaseCheckInternetConnection => 'Bitte überprüfe deine Internetverbindung und versuche es erneut';

  @override
  String get pleaseSelectReason => 'Bitte wählen Sie einen Grund aus';

  @override
  String get tellUsMoreWhatWentWrong => 'Erzähl uns mehr darüber, was schiefgelaufen ist…';

  @override
  String get selectText => 'Text auswählen';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Maximal $count Ziele erlaubt';
  }

  @override
  String get conversationCannotBeMerged =>
      'Dieses Gespräch kann nicht zusammengeführt werden (gesperrt oder wird bereits zusammengeführt)';

  @override
  String get pleaseEnterFolderName => 'Bitte gib einen Ordnernamen ein';

  @override
  String get failedToCreateFolder => 'Ordner konnte nicht erstellt werden';

  @override
  String get failedToUpdateFolder => 'Ordner konnte nicht aktualisiert werden';

  @override
  String get folderName => 'Ordnername';

  @override
  String get descriptionOptional => 'Beschreibung (optional)';

  @override
  String get failedToDeleteFolder => 'Ordner konnte nicht gelöscht werden';

  @override
  String get editFolder => 'Ordner bearbeiten';

  @override
  String get deleteFolder => 'Ordner löschen';

  @override
  String get transcriptCopiedToClipboard => 'Transkript in Zwischenablage kopiert';

  @override
  String get summaryCopiedToClipboard => 'Zusammenfassung in Zwischenablage kopiert';

  @override
  String get conversationUrlCouldNotBeShared => 'Konversations-URL konnte nicht geteilt werden.';

  @override
  String get urlCopiedToClipboard => 'URL in Zwischenablage kopiert';

  @override
  String get exportTranscript => 'Transkript exportieren';

  @override
  String get exportSummary => 'Zusammenfassung exportieren';

  @override
  String get exportButton => 'Exportieren';

  @override
  String get actionItemsCopiedToClipboard => 'Aufgaben in Zwischenablage kopiert';

  @override
  String get summarize => 'Zusammenfassen';

  @override
  String get generateSummary => 'Zusammenfassung erstellen';

  @override
  String get conversationNotFoundOrDeleted => 'Das Gespräch wurde nicht gefunden oder gelöscht';

  @override
  String get deleteMemory => 'Erinnerung löschen';

  @override
  String get thisActionCannotBeUndone => 'Dies kann nicht rückgängig gemacht werden.';

  @override
  String memoriesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Erinnerungen',
      one: '1 Erinnerung',
      zero: '0 Erinnerungen',
    );
    return '$_temp0';
  }

  @override
  String get noMemoriesInCategory => 'Noch keine Erinnerungen in dieser Kategorie';

  @override
  String get addYourFirstMemory => 'Füge deine erste Erinnerung hinzu';

  @override
  String get firmwareDisconnectUsb => 'USB trennen';

  @override
  String get firmwareUsbWarning => 'Eine USB-Verbindung während des Updates kann dein Gerät beschädigen.';

  @override
  String get firmwareBatteryRequirement => 'Akku über 30 %';

  @override
  String get firmwareEnsureBattery => 'Achte darauf, dass der Akku deines Geräts zu mindestens 30 % geladen ist.';

  @override
  String get firmwareStableConnection => 'Stabile Verbindung';

  @override
  String get firmwareConnectWifi => 'Verbinde dich mit WLAN oder Mobilfunk.';

  @override
  String failedToStartUpdate(String error) {
    return 'Update konnte nicht gestartet werden: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Vor dem Update beachten:';

  @override
  String get confirmed => 'Bestätigt!';

  @override
  String get release => 'Loslassen';

  @override
  String get slideToUpdate => 'Zum Aktualisieren wischen';

  @override
  String copiedToClipboard(String title) {
    return '$title in Zwischenablage kopiert';
  }

  @override
  String get batteryLevel => 'Akkustand';

  @override
  String get charging => 'Wird geladen';

  @override
  String get productUpdate => 'Produktaktualisierung';

  @override
  String get offline => 'Offline';

  @override
  String get available => 'Verfügbar';

  @override
  String get unpairDeviceDialogTitle => 'Gerät entkoppeln';

  @override
  String get unpairDeviceDialogMessage =>
      'Dies entkoppelt das Gerät, damit es mit einem anderen Telefon verbunden werden kann. Sie müssen zu Einstellungen > Bluetooth gehen und das Gerät vergessen, um den Vorgang abzuschließen.';

  @override
  String get unpair => 'Entkoppeln';

  @override
  String get unpairAndForgetDevice => 'Gerät entkoppeln und vergessen';

  @override
  String get unknownDevice => 'Unbekannt';

  @override
  String get unknown => 'Unbekannt';

  @override
  String get productName => 'Produktname';

  @override
  String get serialNumber => 'Seriennummer';

  @override
  String get connected => 'Verbunden';

  @override
  String get privacyPolicyTitle => 'Datenschutzrichtlinie';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label kopiert';
  }

  @override
  String get noApiKeysYet => 'Noch keine API-Schlüssel';

  @override
  String get createKeyToGetStarted => 'Erstelle einen Schlüssel, um zu beginnen';

  @override
  String get setWhenConversationsAutoEnd => 'Wie lange Omi bei Stille wartet, bevor ein Gespräch endet';

  @override
  String get importDataFromOtherSources => 'Daten aus anderen Quellen importieren';

  @override
  String get debugAndDiagnostics => 'Debug & Diagnose';

  @override
  String get autoDeletesAfter3Days => 'Wird nach 3 Tagen automatisch gelöscht';

  @override
  String get helpsDiagnoseIssues => 'Hilft bei der Diagnose von Problemen';

  @override
  String get exportStartedMessage => 'Export gestartet. Dies kann einige Sekunden dauern…';

  @override
  String get exportConversationsToJson => 'Gespräche in eine JSON-Datei exportieren';

  @override
  String get knowledgeGraphDeletedSuccess => 'Wissensgraph erfolgreich gelöscht';

  @override
  String failedToDeleteGraph(String error) {
    return 'Graph konnte nicht gelöscht werden: $error';
  }

  @override
  String get connectAiAssistantsToData => 'KI-Assistenten mit Ihren Daten verbinden';

  @override
  String get realTimeTranscript => 'Echtzeit-Transkript';

  @override
  String get experimental => 'Experimentell';

  @override
  String get transcriptionDiagnostics => 'Transkriptions-Diagnose';

  @override
  String get detailedDiagnosticMessages => 'Detaillierte Diagnosemeldungen';

  @override
  String get followUpQuestions => 'Folgefragen';

  @override
  String get suggestQuestionsAfterConversations => 'Fragen nach Gesprächen vorschlagen';

  @override
  String get goalTracker => 'Ziel-Tracker';

  @override
  String get trackPersonalGoalsOnHomepage => 'Verfolgen Sie Ihre persönlichen Ziele auf der Startseite';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Aufgabenbeschreibung darf nicht leer sein';

  @override
  String get saved => 'Gespeichert';

  @override
  String get overdue => 'Überfällig';

  @override
  String get failedToUpdateDueDate => 'Aktualisierung des Fälligkeitsdatums fehlgeschlagen';

  @override
  String get markIncomplete => 'Als unerledigt markieren';

  @override
  String get editDueDate => 'Fälligkeitsdatum bearbeiten';

  @override
  String get setDueDate => 'Fälligkeitsdatum festlegen';

  @override
  String get clearDueDate => 'Fälligkeitsdatum löschen';

  @override
  String get failedToClearDueDate => 'Löschen des Fälligkeitsdatums fehlgeschlagen';

  @override
  String get mondayAbbr => 'Mo';

  @override
  String get tuesdayAbbr => 'Di';

  @override
  String get wednesdayAbbr => 'Mi';

  @override
  String get thursdayAbbr => 'Do';

  @override
  String get fridayAbbr => 'Fr';

  @override
  String get saturdayAbbr => 'Sa';

  @override
  String get sundayAbbr => 'So';

  @override
  String get howDoesItWork => 'Wie funktioniert es?';

  @override
  String get sdCardSyncDescription =>
      'SD-Karten-Synchronisierung importiert Ihre Erinnerungen von der SD-Karte in die App';

  @override
  String get checksForAudioFiles => 'Prüft auf Audiodateien auf der SD-Karte';

  @override
  String get omiSyncsAudioFiles => 'Omi synchronisiert dann die Audiodateien mit dem Server';

  @override
  String get serverProcessesAudio => 'Der Server verarbeitet die Audiodateien und erstellt Erinnerungen';

  @override
  String get youreAllSet => 'Alles bereit!';

  @override
  String get startUsingOmi => 'Omi verwenden';

  @override
  String get back => 'Zurück';

  @override
  String get keyboardShortcuts => 'Tastaturkürzel';

  @override
  String get toggleControlBar => 'Steuerleiste umschalten';

  @override
  String get pressKeys => 'Tasten drücken…';

  @override
  String get cmdRequired => '⌘ erforderlich';

  @override
  String get invalidKey => 'Ungültige Taste';

  @override
  String get space => 'Leertaste';

  @override
  String get search => 'Suchen';

  @override
  String get searchPlaceholder => 'Suchen';

  @override
  String get untitledConversation => 'Unbenanntes Gespräch';

  @override
  String countRemaining(String count) {
    return '$count verbleibend';
  }

  @override
  String get addGoal => 'Ziel hinzufügen';

  @override
  String get editGoal => 'Ziel bearbeiten';

  @override
  String get icon => 'Symbol';

  @override
  String get goalTitle => 'Zieltitel';

  @override
  String get current => 'Aktuell';

  @override
  String get target => 'Ziel';

  @override
  String get saveGoal => 'Speichern';

  @override
  String get goals => 'Ziele';

  @override
  String get tapToAddGoal => 'Tippen, um ein Ziel hinzuzufügen';

  @override
  String welcomeBack(String name) {
    return 'Willkommen zurück, $name';
  }

  @override
  String get yourConversations => 'Deine Unterhaltungen';

  @override
  String get reviewAndManageConversations => 'Überprüfe und verwalte deine aufgenommenen Unterhaltungen';

  @override
  String get useMobileAppToCapture => 'Verwende deine mobile App, um Audio aufzunehmen';

  @override
  String get showAll => 'Alle anzeigen';

  @override
  String get noTasksForToday => 'Keine Aufgaben für heute.\nFrage Omi nach mehr Aufgaben oder erstelle sie manuell.';

  @override
  String get dailyScore => 'TAGES-SCORE';

  @override
  String get searchResults => 'Suchergebnisse';

  @override
  String get actionItems => 'Aufgaben';

  @override
  String get tasksToday => 'Heute';

  @override
  String get tasksTomorrow => 'Morgen';

  @override
  String get tasksNoDeadline => 'Keine Frist';

  @override
  String get tasksLater => 'Später';

  @override
  String get loadingTasks => 'Aufgaben werden geladen…';

  @override
  String get tasks => 'Aufgaben';

  @override
  String get swipeTasksToIndent => 'Wischen Sie Aufgaben zum Einrücken, ziehen Sie zwischen Kategorien';

  @override
  String get create => 'Erstellen';

  @override
  String get noTasksYet => 'Noch keine Aufgaben';

  @override
  String get tasksFromConversationsWillAppear =>
      'Aufgaben aus Ihren Gesprächen werden hier angezeigt.\nKlicken Sie auf Erstellen, um eine manuell hinzuzufügen.';

  @override
  String get monthJan => 'Jan';

  @override
  String get monthFeb => 'Feb';

  @override
  String get monthMar => 'Mär';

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
  String get monthDec => 'Dez';

  @override
  String get timePM => 'PM';

  @override
  String get timeAM => 'AM';

  @override
  String get actionItemUpdatedSuccessfully => 'Aufgabe erfolgreich aktualisiert';

  @override
  String get actionItemCreatedSuccessfully => 'Aufgabe erfolgreich erstellt';

  @override
  String get actionItemDeletedSuccessfully => 'Aufgabe erfolgreich gelöscht';

  @override
  String get deleteActionItem => 'Aufgabe löschen';

  @override
  String get deleteActionItemConfirmation => 'Diese Aufgabe löschen? Dies kann nicht rückgängig gemacht werden.';

  @override
  String get enterActionItemDescription => 'Aufgabenbeschreibung eingeben';

  @override
  String get markAsCompleted => 'Als erledigt markieren';

  @override
  String get setDueDateAndTime => 'Fälligkeitsdatum und Uhrzeit festlegen';

  @override
  String get reloadingApps => 'Apps werden neu geladen…';

  @override
  String get loadingApps => 'Apps werden geladen…';

  @override
  String get browseInstallCreateApps => 'Apps durchsuchen, installieren und erstellen';

  @override
  String get all => 'Alle';

  @override
  String get open => 'Öffnen';

  @override
  String get install => 'Installieren';

  @override
  String get noAppsAvailable => 'Keine Apps verfügbar';

  @override
  String get unableToLoadApps => 'Apps können nicht geladen werden';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Versuchen Sie, Ihre Suchbegriffe oder Filter anzupassen';

  @override
  String get checkBackLaterForNewApps => 'Schau später nach neuen Apps';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain =>
      'Bitte überprüfe deine Internetverbindung und versuche es erneut';

  @override
  String get createNewApp => 'Neue App erstellen';

  @override
  String get buildSubmitCustomOmiApp => 'Erstellen und senden Sie Ihre benutzerdefinierte Omi-App';

  @override
  String get submittingYourApp => 'Deine App wird eingereicht…';

  @override
  String get preparingFormForYou => 'Das Formular wird für Sie vorbereitet…';

  @override
  String get appDetails => 'App-Details';

  @override
  String get paymentDetails => 'Zahlungsdetails';

  @override
  String get previewAndScreenshots => 'Vorschau und Screenshots';

  @override
  String get appCapabilities => 'App-Funktionen';

  @override
  String get aiPrompts => 'KI-Eingabeaufforderungen';

  @override
  String get chatPrompt => 'Chat-Prompt';

  @override
  String get chatPromptPlaceholder =>
      'Du bist eine großartige App. Deine Aufgabe ist es, auf Anfragen zu antworten und den Leuten ein gutes Gefühl zu geben…';

  @override
  String get conversationPrompt => 'Gesprächs-Prompt';

  @override
  String get conversationPromptPlaceholder =>
      'Du bist eine großartige App. Du erhältst das Transkript und die Zusammenfassung eines Gesprächs…';

  @override
  String get notificationScopes => 'Benachrichtigungsbereiche';

  @override
  String get appPrivacyAndTerms => 'App-Datenschutz und -Bedingungen';

  @override
  String get makeMyAppPublic => 'Meine App öffentlich machen';

  @override
  String get submitAppTermsAgreement =>
      'Mit der Einreichung dieser App stimme ich den Nutzungsbedingungen und der Datenschutzrichtlinie von Omi AI zu';

  @override
  String get submitApp => 'App einreichen';

  @override
  String get needHelpGettingStarted => 'Benötigen Sie Hilfe beim Einstieg?';

  @override
  String get clickHereForAppBuildingGuides => 'Klicken Sie hier für App-Erstellungsanleitungen und Dokumentation';

  @override
  String get submitAppQuestion => 'App einreichen?';

  @override
  String get submitAppPublicDescription =>
      'Deine App wird überprüft und veröffentlicht. Du kannst sie sofort verwenden, auch während der Überprüfung!';

  @override
  String get submitAppPrivateDescription =>
      'Deine App wird überprüft und nur für dich freigegeben. Du kannst sie sofort verwenden, auch während der Überprüfung!';

  @override
  String get startEarning => 'Verdiene Geld! 💰';

  @override
  String get connectStripeOrPayPal => 'Verbinde Stripe oder PayPal, um Zahlungen für deine App zu erhalten.';

  @override
  String get connectNow => 'Jetzt verbinden';

  @override
  String get installsCount => 'Installationen';

  @override
  String get uninstallApp => 'App deinstallieren';

  @override
  String get subscribe => 'Abonnieren';

  @override
  String get dataAccessNotice => 'Datenzugriffshinweis';

  @override
  String get dataAccessWarning =>
      'Diese App greift auf Ihre Daten zu. Omi AI ist nicht verantwortlich dafür, wie Ihre Daten von dieser App verwendet, geändert oder gelöscht werden';

  @override
  String get installApp => 'App installieren';

  @override
  String get betaTesterNotice =>
      'Sie sind Beta-Tester für diese App. Sie ist noch nicht öffentlich. Sie wird öffentlich, sobald sie genehmigt wurde.';

  @override
  String get appUnderReviewOwner =>
      'Ihre App wird überprüft und ist nur für Sie sichtbar. Sie wird öffentlich, sobald sie genehmigt wurde.';

  @override
  String get appRejectedNotice =>
      'Ihre App wurde abgelehnt. Bitte aktualisieren Sie die App-Details und reichen Sie sie erneut zur Überprüfung ein.';

  @override
  String get setupSteps => 'Einrichtungsschritte';

  @override
  String get setupInstructions => 'Einrichtungsanweisungen';

  @override
  String get integrationInstructions => 'Integrationsanleitung';

  @override
  String get preview => 'Vorschau';

  @override
  String get aboutTheApp => 'Über die App';

  @override
  String get chatPersonality => 'Chat-Persönlichkeit';

  @override
  String get ratingsAndReviews => 'Bewertungen & Rezensionen';

  @override
  String get noRatings => 'keine Bewertungen';

  @override
  String ratingsCount(String count) {
    return '$count+ Bewertungen';
  }

  @override
  String get errorActivatingApp => 'Fehler beim Aktivieren der App';

  @override
  String get integrationSetupRequired =>
      'Wenn dies eine Integrations-App ist, stellen Sie sicher, dass die Einrichtung abgeschlossen ist.';

  @override
  String get installed => 'Installiert';

  @override
  String get appIdLabel => 'App-ID';

  @override
  String get appNameLabel => 'App-Name';

  @override
  String get appNamePlaceholder => 'Meine fantastische App';

  @override
  String get pleaseEnterAppName => 'Bitte gib einen App-Namen ein';

  @override
  String get categoryLabel => 'Kategorie';

  @override
  String get selectCategory => 'Kategorie auswählen';

  @override
  String get descriptionLabel => 'Beschreibung';

  @override
  String get appDescriptionPlaceholder =>
      'Meine fantastische App ist eine großartige App, die erstaunliche Dinge tut. Sie ist die beste App aller Zeiten!';

  @override
  String get pleaseProvideValidDescription => 'Bitte gib eine gültige Beschreibung an';

  @override
  String get appPricingLabel => 'App-Preis';

  @override
  String get noneSelected => 'Keine ausgewählt';

  @override
  String get appIdCopiedToClipboard => 'App-ID in Zwischenablage kopiert';

  @override
  String get appCategoryModalTitle => 'App-Kategorie';

  @override
  String get pricingFree => 'Kostenlos';

  @override
  String get pricingPaid => 'Kostenpflichtig';

  @override
  String get loadingCapabilities => 'Funktionen werden geladen…';

  @override
  String get filterInstalled => 'Installiert';

  @override
  String get filterMyApps => 'Meine Apps';

  @override
  String get clearSelection => 'Auswahl löschen';

  @override
  String get filterCategory => 'Kategorie';

  @override
  String get rating4PlusStars => '4+ Sterne';

  @override
  String get rating3PlusStars => '3+ Sterne';

  @override
  String get rating2PlusStars => '2+ Sterne';

  @override
  String get rating1PlusStars => '1+ Sterne';

  @override
  String get filterRating => 'Bewertung';

  @override
  String get filterCapabilities => 'Funktionen';

  @override
  String get noNotificationScopesAvailable => 'Keine Benachrichtigungsbereiche verfügbar';

  @override
  String get popularApps => 'Beliebte Apps';

  @override
  String get pleaseProvidePrompt => 'Bitte gib einen Prompt ein';

  @override
  String chatWithAppName(String appName) {
    return 'Chat mit $appName';
  }

  @override
  String get defaultAiAssistant => 'Standard-KI-Assistent';

  @override
  String get readyToChat => '✨ Bereit zum Chatten!';

  @override
  String get connectionNeeded => '🌐 Verbindung erforderlich';

  @override
  String get checkInternetConnection => 'Bitte überprüfen Sie Ihre Internetverbindung';

  @override
  String get wasThisHelpful => 'War das hilfreich?';

  @override
  String get thankYouForFeedback => 'Vielen Dank für Ihr Feedback!';

  @override
  String get maxFilesUploadError => 'Sie können nur 4 Dateien gleichzeitig hochladen';

  @override
  String get attachedFiles => '📎 Angehängte Dateien';

  @override
  String get takePhoto => 'Foto aufnehmen';

  @override
  String get captureWithCamera => 'Mit Kamera aufnehmen';

  @override
  String get selectImages => 'Bilder auswählen';

  @override
  String get chooseFromGallery => 'Aus Galerie wählen';

  @override
  String get selectFile => 'Datei auswählen';

  @override
  String get chooseAnyFileType => 'Beliebigen Dateityp wählen';

  @override
  String get cannotReportOwnMessages => 'Sie können Ihre eigenen Nachrichten nicht melden';

  @override
  String get messageReportedSuccessfully => '✅ Nachricht erfolgreich gemeldet';

  @override
  String get confirmReportMessage => 'Diese Nachricht melden?';

  @override
  String get selectChatAssistant => 'Chat-Assistenten auswählen';

  @override
  String get enableMoreApps => 'Weitere Apps aktivieren';

  @override
  String get chatCleared => 'Chat gelöscht';

  @override
  String get clearChatTitle => 'Chat löschen?';

  @override
  String get confirmClearChat => 'Diesen Chat leeren? Dies kann nicht rückgängig gemacht werden.';

  @override
  String get copy => 'Kopieren';

  @override
  String get share => 'Teilen';

  @override
  String get report => 'Melden';

  @override
  String get microphonePermissionRequired => 'Mikrofonberechtigung ist für Sprachaufnahmen erforderlich.';

  @override
  String get microphonePermissionDenied =>
      'Mikrofonberechtigung verweigert. Bitte erteilen Sie die Berechtigung in Systemeinstellungen > Datenschutz & Sicherheit > Mikrofon.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Mikrofonberechtigung konnte nicht überprüft werden: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Audio konnte nicht transkribiert werden';

  @override
  String get transcribing => 'Transkribieren…';

  @override
  String get discardedConversation => 'Verworfenes Gespräch';

  @override
  String get at => 'um';

  @override
  String get from => 'von';

  @override
  String get copied => 'Kopiert';

  @override
  String get copyLink => 'Link kopieren';

  @override
  String get hideTranscript => 'Transkript ausblenden';

  @override
  String get viewTranscript => 'Transkript anzeigen';

  @override
  String get conversationDetails => 'Gesprächsdetails';

  @override
  String get transcript => 'Transkript';

  @override
  String segmentsCount(int count) {
    return '$count Segmente';
  }

  @override
  String get noTranscriptAvailable => 'Kein Transkript verfügbar';

  @override
  String get noTranscriptMessage => 'Dieses Gespräch hat kein Transkript.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'Gesprächs-URL konnte nicht generiert werden.';

  @override
  String get failedToGenerateConversationLink => 'Fehler beim Generieren des Gesprächslinks';

  @override
  String get failedToGenerateShareLink => 'Fehler beim Generieren des Freigabe-Links';

  @override
  String get reloadingConversations => 'Gespräche werden neu geladen…';

  @override
  String get user => 'Benutzer';

  @override
  String get starred => 'Favoriten';

  @override
  String get date => 'Datum';

  @override
  String get noResultsFound => 'Keine Ergebnisse gefunden';

  @override
  String get tryAdjustingSearchTerms => 'Versuchen Sie, Ihre Suchbegriffe anzupassen';

  @override
  String get starConversationsToFindQuickly => 'Markieren Sie Gespräche, um sie hier schnell zu finden';

  @override
  String noConversationsOnDate(String date) {
    return 'Keine Gespräche am $date';
  }

  @override
  String get trySelectingDifferentDate => 'Wähle ein anderes Datum';

  @override
  String get conversations => 'Gespräche';

  @override
  String get chat => 'Chat';

  @override
  String get actions => 'Aktionen';

  @override
  String get syncAvailable => 'Synchronisierung verfügbar';

  @override
  String get referAFriend => 'Einen Freund empfehlen';

  @override
  String get help => 'Hilfe';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Auf Omi Pro upgraden';

  @override
  String get getOmiDevice => 'Omi-Gerät holen';

  @override
  String get loadingMemories => 'Erinnerungen werden geladen…';

  @override
  String get allMemories => 'Alle Erinnerungen';

  @override
  String get aboutYou => 'Über dich';

  @override
  String get manual => 'Manuell';

  @override
  String get loadingYourMemories => 'Deine Erinnerungen werden geladen…';

  @override
  String get createYourFirstMemory => 'Erstelle deine erste Erinnerung, um zu beginnen';

  @override
  String get tryAdjustingFilter => 'Versuche, deine Suche oder den Filter anzupassen';

  @override
  String get whatWouldYouLikeToRemember => 'Woran möchten Sie sich erinnern?';

  @override
  String get category => 'Kategorie';

  @override
  String get public => 'Öffentlich';

  @override
  String get failedToSaveCheckConnection => 'Speichern fehlgeschlagen. Bitte Verbindung überprüfen.';

  @override
  String get createMemory => 'Erinnerung erstellen';

  @override
  String get deleteMemoryConfirmation => 'Diese Erinnerung löschen? Dies kann nicht rückgängig gemacht werden.';

  @override
  String get makePrivate => 'Privat machen';

  @override
  String get total => 'Gesamt';

  @override
  String get makeAllMemoriesPrivate => 'Alle Erinnerungen privat machen';

  @override
  String get makeAllMemoriesPublic => 'Alle Erinnerungen öffentlich machen';

  @override
  String get permanentlyRemoveAllMemories => 'Alle Erinnerungen dauerhaft aus Omi entfernen';

  @override
  String get allMemoriesAreNowPrivate => 'Alle Erinnerungen sind jetzt privat';

  @override
  String get allMemoriesAreNowPublic => 'Alle Erinnerungen sind jetzt öffentlich';

  @override
  String get clearOmisMemory => 'Omis Erinnerung löschen';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Alle $count Erinnerungen werden gelöscht. Dies kann nicht rückgängig gemacht werden.';
  }

  @override
  String get omisMemoryCleared => 'Omis Erinnerung an Sie wurde gelöscht';

  @override
  String get welcomeToOmi => 'Willkommen bei Omi';

  @override
  String get continueWithApple => 'Mit Apple fortfahren';

  @override
  String get continueWithGoogle => 'Mit Google fortfahren';

  @override
  String get byContinuingYouAgree => 'Indem Sie fortfahren, stimmen Sie unseren ';

  @override
  String get termsOfService => 'Nutzungsbedingungen';

  @override
  String get and => ' und ';

  @override
  String get dataAndPrivacy => 'Daten & Datenschutz';

  @override
  String get secureAuthViaAppleId => 'Sichere Authentifizierung über Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Sichere Authentifizierung über Google-Konto';

  @override
  String get whatWeCollect => 'Was wir sammeln';

  @override
  String get dataCollectionMessage =>
      'Durch Fortfahren werden Ihre Gespräche, Aufnahmen und persönlichen Informationen sicher auf unseren Servern gespeichert, um KI-gestützte Einblicke zu bieten und alle App-Funktionen zu ermöglichen.';

  @override
  String get dataProtection => 'Datenschutz';

  @override
  String get yourDataIsProtected => 'Ihre Daten sind geschützt und unterliegen unserer ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Bitte wählen Sie Ihre Hauptsprache';

  @override
  String get chooseYourLanguage => 'Wählen Sie Ihre Sprache';

  @override
  String get searchLanguages => 'Sprachen suchen';

  @override
  String get selectALanguage => 'Wählen Sie eine Sprache';

  @override
  String get tryDifferentSearchTerm => 'Versuche es mit einem anderen Suchbegriff';

  @override
  String get pleaseEnterYourName => 'Bitte geben Sie Ihren Namen ein';

  @override
  String get nameMustBeAtLeast2Characters => 'Der Name muss mindestens 2 Zeichen lang sein';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Sagen Sie uns, wie Sie angesprochen werden möchten. Dies hilft, Ihr Omi-Erlebnis zu personalisieren.';

  @override
  String charactersCount(int count) {
    return '$count Zeichen';
  }

  @override
  String get microphoneAccess => 'Mikrofonzugriff';

  @override
  String get recordAudioConversations => 'Audio-Gespräche aufzeichnen';

  @override
  String get screenRecording => 'Bildschirmaufzeichnung';

  @override
  String get captureSystemAudioFromMeetings => 'System-Audio von Besprechungen erfassen';

  @override
  String get screenRecordingDescription =>
      'Omi benötigt die Berechtigung zur Bildschirmaufzeichnung, um System-Audio von Ihren browserbasierten Besprechungen zu erfassen.';

  @override
  String get accessibility => 'Barrierefreiheit';

  @override
  String get detectBrowserBasedMeetings => 'Browserbasierte Besprechungen erkennen';

  @override
  String get accessibilityDescription =>
      'Omi benötigt die Berechtigung für Barrierefreiheit, um zu erkennen, wann Sie Zoom-, Meet- oder Teams-Besprechungen in Ihrem Browser beitreten.';

  @override
  String get pleaseWait => 'Bitte warten…';

  @override
  String get joinTheCommunity => 'Treten Sie der Community bei!';

  @override
  String get loadingProfile => 'Profil wird geladen…';

  @override
  String get profileSettings => 'Profileinstellungen';

  @override
  String get noEmailSet => 'Keine E-Mail festgelegt';

  @override
  String get userIdCopiedToClipboard => 'Benutzer-ID kopiert';

  @override
  String get yourInformation => 'Ihre Informationen';

  @override
  String get setYourName => 'Namen festlegen';

  @override
  String get changeYourName => 'Namen ändern';

  @override
  String get voiceAndPeople => 'Stimme & Personen';

  @override
  String get teachOmiYourVoice => 'Bring Omi deine Stimme bei';

  @override
  String get tellOmiWhoSaidIt => 'Sagen Sie Omi, wer es gesagt hat 🗣️';

  @override
  String get payment => 'Zahlung';

  @override
  String get addOrChangeYourPaymentMethod => 'Zahlungsmethode hinzufügen oder ändern';

  @override
  String get preferences => 'Einstellungen';

  @override
  String get helpImproveOmiBySharing => 'Helfen Sie, Omi zu verbessern, indem Sie anonymisierte Analysedaten teilen';

  @override
  String get deleteAccount => 'Konto löschen';

  @override
  String get deleteYourAccountAndAllData => 'Löschen Sie Ihr Konto und alle Daten';

  @override
  String get clearLogs => 'Protokolle löschen';

  @override
  String get debugLogsCleared => 'Debug-Protokolle gelöscht';

  @override
  String get exportConversations => 'Unterhaltungen exportieren';

  @override
  String get exportAllConversationsToJson => 'Exportieren Sie alle Ihre Unterhaltungen in eine JSON-Datei.';

  @override
  String get conversationsExportStarted =>
      'Export der Unterhaltungen gestartet. Dies kann einige Sekunden dauern, bitte warten.';

  @override
  String get mcpDescription =>
      'Um Omi mit anderen Anwendungen zu verbinden, um Ihre Erinnerungen und Unterhaltungen zu lesen, zu durchsuchen und zu verwalten. Erstellen Sie einen Schlüssel, um loszulegen.';

  @override
  String get apiKeys => 'API-Schlüssel';

  @override
  String errorLabel(String error) {
    return 'Fehler: $error';
  }

  @override
  String get noApiKeysFound => 'Keine API-Schlüssel gefunden. Erstellen Sie einen, um loszulegen.';

  @override
  String get advancedSettings => 'Erweiterte Einstellungen';

  @override
  String get triggersWhenNewConversationCreated => 'Wird ausgelöst, wenn eine neue Unterhaltung erstellt wird.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Wird ausgelöst, wenn ein neues Transkript empfangen wird.';

  @override
  String get realtimeAudioBytes => 'Echtzeit-Audio-Bytes';

  @override
  String get triggersWhenAudioBytesReceived => 'Wird ausgelöst, wenn Audio-Bytes empfangen werden.';

  @override
  String get everyXSeconds => 'Alle x Sekunden';

  @override
  String get triggersWhenDaySummaryGenerated => 'Wird ausgelöst, wenn die Tageszusammenfassung generiert wird.';

  @override
  String get tryLatestExperimentalFeatures => 'Probieren Sie die neuesten experimentellen Funktionen vom Omi-Team aus.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Diagnosestatus des Transkriptionsdienstes';

  @override
  String get enableDetailedDiagnosticMessages => 'Detaillierte Diagnosemeldungen vom Transkriptionsdienst aktivieren';

  @override
  String get autoCreateAndTagNewSpeakers => 'Neue Sprecher automatisch erstellen und kennzeichnen';

  @override
  String get automaticallyCreateNewPerson =>
      'Automatisch eine neue Person erstellen, wenn ein Name im Transkript erkannt wird.';

  @override
  String get pilotFeatures => 'Pilotfunktionen';

  @override
  String get pilotFeaturesDescription => 'Diese Funktionen sind Tests und es wird keine Unterstützung garantiert.';

  @override
  String get suggestFollowUpQuestion => 'Folgefrage vorschlagen';

  @override
  String get saveSettings => 'Einstellungen speichern';

  @override
  String get syncingDeveloperSettings => 'Entwicklereinstellungen synchronisieren…';

  @override
  String get summary => 'Zusammenfassung';

  @override
  String get auto => 'Automatisch';

  @override
  String get noSummaryForApp =>
      'Keine Zusammenfassung für diese App verfügbar. Probiere eine andere App für bessere Ergebnisse.';

  @override
  String get tryAnotherApp => 'Andere App ausprobieren';

  @override
  String generatedBy(String appName) {
    return 'Generiert von $appName';
  }

  @override
  String get overview => 'Übersicht';

  @override
  String get otherAppResults => 'Andere App-Ergebnisse';

  @override
  String get unknownApp => 'Unbekannte App';

  @override
  String get noSummaryAvailable => 'Keine Zusammenfassung verfügbar';

  @override
  String get conversationNoSummaryYet => 'Dieses Gespräch hat noch keine Zusammenfassung.';

  @override
  String get chooseSummarizationApp => 'Zusammenfassungs-App auswählen';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName als Standard-Zusammenfassungs-App festgelegt';
  }

  @override
  String get letOmiChooseAutomatically => 'Lassen Sie Omi automatisch die beste App auswählen';

  @override
  String get deleteConversationConfirmation => 'Dieses Gespräch löschen? Dies kann nicht rückgängig gemacht werden.';

  @override
  String get conversationDeleted => 'Gespräch gelöscht';

  @override
  String get generatingLink => 'Link wird generiert…';

  @override
  String get editConversation => 'Gespräch bearbeiten';

  @override
  String get conversationLinkCopiedToClipboard => 'Gesprächslink in Zwischenablage kopiert';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Gesprächstranskript in Zwischenablage kopiert';

  @override
  String get editConversationDialogTitle => 'Gespräch bearbeiten';

  @override
  String get changeTheConversationTitle => 'Gesprächstitel ändern';

  @override
  String get conversationTitle => 'Gesprächstitel';

  @override
  String get enterConversationTitle => 'Gesprächstitel eingeben…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Gesprächstitel erfolgreich aktualisiert';

  @override
  String get failedToUpdateConversationTitle => 'Fehler beim Aktualisieren des Gesprächstitels';

  @override
  String get errorUpdatingConversationTitle => 'Fehler beim Aktualisieren des Gesprächstitels';

  @override
  String get settingUp => 'Einrichten…';

  @override
  String get startYourFirstRecording => 'Starten Sie Ihre erste Aufnahme';

  @override
  String get preparingSystemAudioCapture => 'Systemtonaufnahme wird vorbereitet';

  @override
  String get reconnecting => 'Verbinde neu…';

  @override
  String get recordingActive => 'Aufnahme aktiv';

  @override
  String get startRecording => 'Aufnahme starten';

  @override
  String resumingInCountdown(String countdown) {
    return 'Fortsetzung in ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Tippen Sie auf Abspielen, um fortzufahren';

  @override
  String get listeningForAudio => 'Auf Audio hören…';

  @override
  String get preparingAudioCapture => 'Audioaufnahme wird vorbereitet';

  @override
  String get clickToBeginRecording => 'Klicken Sie, um die Aufnahme zu starten';

  @override
  String get translated => 'übersetzt';

  @override
  String get liveTranscript => 'Live-Transkript';

  @override
  String segmentsSingular(String count) {
    return '$count Segment';
  }

  @override
  String segmentsPlural(String count) {
    return '$count Segmente';
  }

  @override
  String get paused => 'Pausiert';

  @override
  String get initializing => 'Initialisierung…';

  @override
  String get recording => 'Aufnahme';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Mikrofon geändert. Fortsetzung in ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Klicken Sie auf Abspielen zum Fortsetzen oder Stopp zum Beenden';

  @override
  String get settingUpSystemAudioCapture => 'Systemtonaufnahme wird eingerichtet';

  @override
  String get clickToBeginRecordingSystemAudio => 'Klicken Sie, um die Systemtonaufnahme zu starten';

  @override
  String get you => 'Du';

  @override
  String speakerWithId(String speakerId) {
    return 'Sprecher $speakerId';
  }

  @override
  String get translatedByOmi => 'übersetzt von Omi';

  @override
  String get backToConversations => 'Zurück zu Gesprächen';

  @override
  String get systemAudio => 'Systemaudio';

  @override
  String get mic => 'Mikrofon';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Audioeingang auf $deviceName gesetzt';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Fehler beim Wechseln des Audiogeräts: $error';
  }

  @override
  String get selectAudioInput => 'Audioeingang auswählen';

  @override
  String get loadingDevices => 'Geräte werden geladen…';

  @override
  String get settingsHeader => 'EINSTELLUNGEN';

  @override
  String get plansAndBilling => 'Pläne & Abrechnung';

  @override
  String get calendarIntegration => 'Kalenderintegration';

  @override
  String get dailySummary => 'Tägliche Zusammenfassung';

  @override
  String get developer => 'Entwickler';

  @override
  String get about => 'Über';

  @override
  String get selectTime => 'Zeit auswählen';

  @override
  String get accountGroup => 'Konto';

  @override
  String get signOutQuestion => 'Abmelden?';

  @override
  String get signOutConfirmation =>
      'Du musst dich erneut anmelden, um deine Gespräche zu sehen. Dein gekoppeltes Gerät und deine App-Einstellungen bleiben auf diesem Telefon.';

  @override
  String get customVocabularyHeader => 'BENUTZERDEFINIERTES VOKABULAR';

  @override
  String get addWordsDescription => 'Fügen Sie Wörter hinzu, die Omi während der Transkription erkennen soll.';

  @override
  String get enterWordsHint => 'Wörter eingeben (durch Kommas getrennt)';

  @override
  String get dailySummaryHeader => 'TÄGLICHE ZUSAMMENFASSUNG';

  @override
  String get dailySummaryTitle => 'Tägliche Zusammenfassung';

  @override
  String get dailySummaryDescription =>
      'Erhalten Sie eine personalisierte Zusammenfassung Ihrer Tagesgespräche als Benachrichtigung.';

  @override
  String get deliveryTime => 'Uhrzeit';

  @override
  String get subscription => 'Abonnement';

  @override
  String get viewPlansAndUsage => 'Pläne & Nutzung Anzeigen';

  @override
  String get viewPlansDescription => 'Verwalten Sie Ihr Abonnement und sehen Sie Nutzungsstatistiken';

  @override
  String get addOrChangePaymentMethod => 'Zahlungsmethode hinzufügen oder ändern';

  @override
  String get displayOptions => 'Anzeigeoptionen';

  @override
  String get showMeetingsInMenuBar => 'Meetings in Menüleiste anzeigen';

  @override
  String get displayUpcomingMeetingsDescription => 'Anstehende Meetings in der Menüleiste anzeigen';

  @override
  String get showEventsWithoutParticipants => 'Ereignisse ohne Teilnehmer anzeigen';

  @override
  String get includePersonalEventsDescription => 'Persönliche Ereignisse ohne Teilnehmer einbeziehen';

  @override
  String get upcomingMeetings => 'Bevorstehende Termine';

  @override
  String get checkingNext7Days => 'Überprüfung der nächsten 7 Tage';

  @override
  String get shortcuts => 'Tastenkombinationen';

  @override
  String get shortcutChangeInstruction =>
      'Klicken Sie auf eine Tastenkombination, um sie zu ändern. Drücken Sie Escape, um abzubrechen.';

  @override
  String get importDataDescription => 'Daten aus anderen Quellen importieren';

  @override
  String get exportConversationsDescription => 'Gespräche als JSON exportieren';

  @override
  String get exportingConversations => 'Konversationen werden exportiert…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Wissensgraph löschen?';

  @override
  String get connectOmiWithAI => 'Verbinden Sie Omi mit KI-Assistenten';

  @override
  String get noAPIKeys => 'Keine API-Schlüssel. Erstellen Sie einen, um loszulegen.';

  @override
  String get autoCreateWhenDetected => 'Automatisch erstellen, wenn Name erkannt wird';

  @override
  String get trackPersonalGoals => 'Persönliche Ziele auf der Startseite verfolgen';

  @override
  String get endpointURL => 'Endpunkt-URL';

  @override
  String get links => 'Links';

  @override
  String get discordMemberCount => 'Über 8000 Mitglieder auf Discord';

  @override
  String get userInformation => 'Benutzerinformationen';

  @override
  String get capabilities => 'Funktionen';

  @override
  String get previewScreenshots => 'Vorschau-Screenshots';

  @override
  String get holdOnPreparingForm => 'Einen Moment, wir bereiten das Formular für dich vor';

  @override
  String get bySubmittingYouAgreeToOmi => 'Mit dem Absenden stimmen Sie Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Nutzungsbedingungen & Datenschutz';

  @override
  String get helpsDiagnoseIssuesAutoDeletes =>
      'Hilft bei der Diagnose von Problemen. Wird nach 3 Tagen automatisch gelöscht.';

  @override
  String get manageYourApp => 'App verwalten';

  @override
  String get updatingYourApp => 'App wird aktualisiert';

  @override
  String get fetchingYourAppDetails => 'App-Details werden abgerufen';

  @override
  String get updateAppQuestion => 'App aktualisieren?';

  @override
  String get updateAppConfirmation => 'Die Änderungen werden nach Überprüfung durch unser Team übernommen.';

  @override
  String get updateApp => 'App aktualisieren';

  @override
  String get createAndSubmitNewApp => 'Neue App erstellen und einreichen';

  @override
  String appsCount(String count) {
    return '$count Apps';
  }

  @override
  String privateAppsCount(String count) {
    return '$count private Apps';
  }

  @override
  String publicAppsCount(String count) {
    return 'Öffentliche Apps ($count)';
  }

  @override
  String get no => 'Nein';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Abonnement erfolgreich gekündigt. Es bleibt bis zum Ende des aktuellen Abrechnungszeitraums aktiv.';

  @override
  String get failedToCancelSubscription => 'Das Abonnement konnte nicht gekündigt werden. Bitte versuche es erneut.';

  @override
  String get invalidPaymentUrl => 'Ungültige Zahlungs-URL';

  @override
  String get permissionsAndTriggers => 'Berechtigungen & Auslöser';

  @override
  String get chatFeatures => 'Chat-Funktionen';

  @override
  String get uninstall => 'Deinstallieren';

  @override
  String get installs => 'INSTALLATIONEN';

  @override
  String get priceLabel => 'PREIS';

  @override
  String get updatedLabel => 'AKTUALISIERT';

  @override
  String get createdLabel => 'ERSTELLT';

  @override
  String get featuredLabel => 'EMPFOHLEN';

  @override
  String get cancelSubscriptionQuestion => 'Abonnement kündigen?';

  @override
  String get cancelSubscriptionConfirmation =>
      'Sie haben weiterhin Zugang bis zum Ende Ihres aktuellen Abrechnungszeitraums.';

  @override
  String get cancelSubscriptionButton => 'Abonnement kündigen';

  @override
  String get cancelling => 'Wird gekündigt…';

  @override
  String get betaTesterMessage =>
      'Du bist Beta-Tester für diese App. Sie ist noch nicht öffentlich. Nach der Freigabe wird sie öffentlich.';

  @override
  String get appUnderReviewMessage =>
      'Deine App wird überprüft und ist nur für dich sichtbar. Nach der Freigabe wird sie öffentlich.';

  @override
  String get appRejectedMessage =>
      'Deine App wurde abgelehnt. Bitte aktualisiere die App-Details und reiche sie erneut ein.';

  @override
  String get invalidIntegrationUrl => 'Ungültige Integrations-URL';

  @override
  String get tapToComplete => 'Tippen zum Abschließen';

  @override
  String get invalidSetupInstructionsUrl => 'Ungültige URL für Einrichtungsanweisungen';

  @override
  String get pushToTalk => 'Push-to-Talk';

  @override
  String get summaryPrompt => 'Zusammenfassungs-Prompt';

  @override
  String get pleaseSelectARating => 'Bitte wählen Sie eine Bewertung';

  @override
  String get reviewAddedSuccessfully => 'Bewertung erfolgreich hinzugefügt 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Bewertung erfolgreich aktualisiert 🚀';

  @override
  String get failedToSubmitReview => 'Bewertung konnte nicht gesendet werden. Bitte versuche es erneut.';

  @override
  String get addYourReview => 'Bewertung hinzufügen';

  @override
  String get editYourReview => 'Bewertung bearbeiten';

  @override
  String get writeAReviewOptional => 'Bewertung schreiben (optional)';

  @override
  String get submitReview => 'Bewertung absenden';

  @override
  String get updateReview => 'Bewertung aktualisieren';

  @override
  String get yourReview => 'Deine Bewertung';

  @override
  String get anonymousUser => 'Anonymer Benutzer';

  @override
  String get issueActivatingApp =>
      'Bei der Aktivierung dieser App ist ein Problem aufgetreten. Bitte versuche es erneut.';

  @override
  String get dataAccessNoticeDescription =>
      'Diese App wird auf Ihre Daten zugreifen. Omi AI ist nicht verantwortlich für die Verwendung, Änderung oder Löschung Ihrer Daten durch diese App';

  @override
  String get copyUrl => 'URL kopieren';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Mo';

  @override
  String get weekdayTue => 'Di';

  @override
  String get weekdayWed => 'Mi';

  @override
  String get weekdayThu => 'Do';

  @override
  String get weekdayFri => 'Fr';

  @override
  String get weekdaySat => 'Sa';

  @override
  String get weekdaySun => 'So';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return '$serviceName-Integration kommt bald';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Bereits nach $platform exportiert';
  }

  @override
  String get anotherPlatform => 'eine andere Plattform';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Bitte authentifizieren Sie sich mit $serviceName unter Einstellungen > Aufgabenintegrationen';
  }

  @override
  String addingToService(String serviceName) {
    return 'Wird zu $serviceName hinzugefügt…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Zu $serviceName hinzugefügt';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Fehler beim Hinzufügen zu $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Berechtigung für Apple Erinnerungen verweigert';

  @override
  String failedToCreateApiKey(String error) {
    return 'Fehler beim Erstellen des Anbieter-API-Schlüssels: $error';
  }

  @override
  String get createAKey => 'Schlüssel erstellen';

  @override
  String get apiKeyRevokedSuccessfully => 'API-Schlüssel erfolgreich widerrufen';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Fehler beim Widerrufen des API-Schlüssels: $error';
  }

  @override
  String get omiApiKeys => 'Omi API-Schlüssel';

  @override
  String get apiKeysDescription =>
      'API-Schlüssel werden zur Authentifizierung verwendet, wenn deine App mit dem Omi-Server kommuniziert. Sie ermöglichen deiner Anwendung, Erinnerungen zu erstellen und sicher auf andere Omi-Dienste zuzugreifen.';

  @override
  String get aboutOmiApiKeys => 'Über Omi API-Schlüssel';

  @override
  String get yourNewKey => 'Dein neuer Schlüssel:';

  @override
  String get copyToClipboard => 'In Zwischenablage kopieren';

  @override
  String get pleaseCopyKeyNow => 'Bitte kopiere ihn jetzt und notiere ihn an einem sicheren Ort. ';

  @override
  String get willNotSeeAgain => 'Du kannst ihn danach nicht mehr sehen.';

  @override
  String get revokeKey => 'Schlüssel widerrufen';

  @override
  String get revokeApiKeyQuestion => 'API-Schlüssel widerrufen?';

  @override
  String get revokeApiKeyWarning =>
      'Apps, die diesen Schlüssel verwenden, verlieren den API-Zugriff. Dies kann nicht rückgängig gemacht werden.';

  @override
  String get revoke => 'Widerrufen';

  @override
  String get whatWouldYouLikeToCreate => 'Was möchten Sie erstellen?';

  @override
  String get createAnApp => 'Eine App erstellen';

  @override
  String get itemApp => 'App';

  @override
  String keepItemPublic(String item) {
    return '$item öffentlich lassen';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return '$item öffentlich machen?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return '$item privat machen?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Wenn du $item öffentlich machst, kann es von allen genutzt werden';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Wenn du $item jetzt privat machst, funktioniert es für niemanden mehr und ist nur für dich sichtbar';
  }

  @override
  String get manageApp => 'App verwalten';

  @override
  String deleteItemTitle(String item) {
    return '$item löschen';
  }

  @override
  String deleteItemQuestion(String item) {
    return '$item löschen?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item wird gelöscht. Dies kann nicht rückgängig gemacht werden.';
  }

  @override
  String get revokeKeyQuestion => 'Schlüssel widerrufen?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Alles, was \"$keyName\" verwendet, verliert den Zugriff. Dies kann nicht rückgängig gemacht werden.';
  }

  @override
  String get createNewKey => 'Neuen Schlüssel erstellen';

  @override
  String get keyNameHint => 'z.B. Claude Desktop';

  @override
  String get pleaseEnterAName => 'Bitte gib einen Namen ein.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Schlüssel konnte nicht erstellt werden: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Schlüssel konnte nicht erstellt werden. Bitte versuche es erneut.';

  @override
  String get keyCreated => 'Schlüssel erstellt';

  @override
  String get keyCreatedMessage =>
      'Dein neuer Schlüssel wurde erstellt. Bitte kopiere ihn jetzt. Du kannst ihn danach nicht mehr sehen.';

  @override
  String get keyWord => 'Schlüssel';

  @override
  String get externalAppAccess => 'Externer App-Zugriff';

  @override
  String get externalAppAccessDescription =>
      'Die folgenden installierten Apps haben externe Integrationen und können auf Ihre Daten zugreifen, wie Gespräche und Erinnerungen.';

  @override
  String get noExternalAppsHaveAccess => 'Keine externen Apps haben Zugriff auf Ihre Daten.';

  @override
  String get maximumSecurityE2ee => 'Maximale Sicherheit (E2EE)';

  @override
  String get importantTradeoffs => 'Wichtige Kompromisse:';

  @override
  String get e2eeTradeoff1 => '• Einige Funktionen wie externe App-Integrationen können deaktiviert sein.';

  @override
  String get e2eeTradeoff2 => '• Wenn Sie Ihr Passwort verlieren, können Ihre Daten nicht wiederhergestellt werden.';

  @override
  String get featureComingSoon => 'Diese Funktion kommt bald!';

  @override
  String get migrationInProgressMessage =>
      'Migration läuft. Sie können das Schutzniveau nicht ändern, bis sie abgeschlossen ist.';

  @override
  String get migrationFailed => 'Migration fehlgeschlagen';

  @override
  String migratingFromTo(String source, String target) {
    return 'Migration von $source nach $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total Objekte';
  }

  @override
  String get secureEncryption => 'Sichere Verschlüsselung';

  @override
  String get endToEndEncryption => 'End-to-End-Verschlüsselung';

  @override
  String get dataAlwaysEncrypted =>
      'Unabhängig vom Level sind Ihre Daten immer im Ruhezustand und während der Übertragung verschlüsselt.';

  @override
  String get readOnlyScope => 'Nur lesen';

  @override
  String get fullAccessScope => 'Vollzugriff';

  @override
  String get readScope => 'Lesen';

  @override
  String get writeScope => 'Schreiben';

  @override
  String get apiKeyCreated => 'API-Schlüssel erstellt!';

  @override
  String get saveKeyWarning => 'Speichere diesen Schlüssel jetzt! Du kannst ihn danach nicht mehr sehen.';

  @override
  String get yourApiKey => 'IHR API-SCHLÜSSEL';

  @override
  String get tapToCopy => 'Zum Kopieren tippen';

  @override
  String get copyKey => 'Schlüssel kopieren';

  @override
  String get createApiKey => 'API-Schlüssel erstellen';

  @override
  String get accessDataProgrammatically => 'Greife programmgesteuert auf deine Daten zu';

  @override
  String get keyNameLabel => 'SCHLÜSSELNAME';

  @override
  String get keyNamePlaceholder => 'z.B. Meine App-Integration';

  @override
  String get permissionsLabel => 'BERECHTIGUNGEN';

  @override
  String get permissionsInfoNote => 'R = Lesen, W = Schreiben. Ohne Auswahl ist nur Lesen erlaubt.';

  @override
  String get developerApi => 'Entwickler-API';

  @override
  String get createAKeyToGetStarted => 'Erstelle einen Schlüssel, um loszulegen';

  @override
  String errorWithMessage(String error) {
    return 'Fehler: $error';
  }

  @override
  String get omiTraining => 'Omi-Training';

  @override
  String get trainingDataProgram => 'Trainingsdatenprogramm';

  @override
  String get getOmiUnlimitedFree =>
      'Erhalten Sie Omi Pro kostenlos, indem Sie Ihre Daten zum Training von KI-Modellen beitragen.';

  @override
  String get trainingDataBullets =>
      '• Deine Daten helfen, KI-Modelle zu verbessern\n• Nur nicht sensible Daten werden geteilt';

  @override
  String get learnMoreAtOmiTraining => 'Erfahre mehr unter omi.me/training';

  @override
  String get agreeToContributeData => 'Ich verstehe und stimme zu, meine Daten für das KI-Training beizutragen';

  @override
  String get submitRequest => 'Anfrage senden';

  @override
  String get thankYouRequestUnderReview =>
      'Vielen Dank! Deine Anfrage wird geprüft. Wir benachrichtigen dich nach der Genehmigung.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Ihr Plan bleibt bis $date aktiv. Danach verlieren Sie den Zugang zu Ihren unbegrenzten Funktionen.';
  }

  @override
  String get confirmCancellation => 'Kündigung bestätigen';

  @override
  String get keepMyPlan => 'Meinen Plan behalten';

  @override
  String get subscriptionSetToCancel => 'Ihr Abonnement wird zum Ende des Zeitraums gekündigt.';

  @override
  String get switchedToOnDevice => 'Auf Geräte-Transkription umgeschaltet';

  @override
  String get couldNotSwitchToFreePlan =>
      'Der Wechsel zum kostenlosen Plan ist fehlgeschlagen. Bitte versuche es erneut.';

  @override
  String get couldNotLoadPlans => 'Verfügbare Pläne konnten nicht geladen werden. Bitte versuche es erneut.';

  @override
  String get selectedPlanNotAvailable => 'Der ausgewählte Plan ist nicht verfügbar. Bitte versuche es erneut.';

  @override
  String get upgradeToAnnualPlan => 'Auf Jahresplan upgraden';

  @override
  String get importantBillingInfo => 'Wichtige Abrechnungsinformationen:';

  @override
  String get monthlyPlanContinues => 'Ihr aktueller Monatsplan läuft bis zum Ende Ihres Abrechnungszeitraums weiter';

  @override
  String get paymentMethodCharged =>
      'Ihre bestehende Zahlungsmethode wird automatisch belastet, wenn Ihr Monatsplan endet';

  @override
  String get annualSubscriptionStarts => 'Ihr 12-monatiges Jahresabonnement beginnt automatisch nach der Abbuchung';

  @override
  String get thirteenMonthsCoverage =>
      'Sie erhalten insgesamt 13 Monate Abdeckung (aktueller Monat + 12 Monate jährlich)';

  @override
  String get confirmUpgrade => 'Upgrade bestätigen';

  @override
  String get confirmPlanChange => 'Planänderung bestätigen';

  @override
  String get confirmAndProceed => 'Bestätigen und fortfahren';

  @override
  String get upgradeScheduled => 'Upgrade geplant';

  @override
  String get changePlan => 'Plan ändern';

  @override
  String get upgradeAlreadyScheduled => 'Dein Upgrade auf den Jahresplan ist bereits geplant';

  @override
  String get youAreOnUnlimitedPlan => 'Sie haben den Unlimited-Plan.';

  @override
  String planEndedOn(String date) {
    return 'Ihr Plan endete am $date.\nAbonnieren Sie jetzt erneut - Ihnen wird sofort für einen neuen Abrechnungszeitraum berechnet.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Ihr $plan-Plan endet am $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Abonnieren Sie jetzt erneut, um Ihre Vorteile zu behalten - keine Gebühr bis $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Ihr Plan wird am $date gekündigt.\nAbonnieren Sie jetzt erneut, um Ihre Vorteile zu behalten - keine Gebühr bis $date.';
  }

  @override
  String get annualPlanStartsAutomatically => 'Ihr Jahresplan beginnt automatisch, wenn Ihr Monatsplan endet.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Ihr $plan-Plan verlängert sich am $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Ihr Plan verlängert sich am $date.';
  }

  @override
  String get unlimitedConversations => 'Unbegrenzte Gespräche';

  @override
  String get askOmiAnything => 'Frag Omi alles über dein Leben';

  @override
  String get unlockOmiInfiniteMemory => 'Unbegrenzte Erinnerungen';

  @override
  String get youreOnAnnualPlan => 'Du hast den Jahresplan';

  @override
  String get alreadyBestValuePlan =>
      'Du hast bereits den Plan mit dem besten Preis-Leistungs-Verhältnis. Keine Änderung nötig.';

  @override
  String get unableToLoadPlans => 'Pläne konnten nicht geladen werden';

  @override
  String get checkConnectionTryAgain => 'Überprüfe deine Verbindung und versuche es erneut.';

  @override
  String get useFreePlan => 'Kostenlosen Plan nutzen';

  @override
  String get continueText => 'Fortfahren';

  @override
  String get checkoutExistingSubscription =>
      'Du hast bereits ein Abonnement. Verwalte dein bestehendes Abonnement, statt ein neues abzuschließen.';

  @override
  String get resubscribeFirstToChangePlans => 'Schließe dein Abo zuerst wieder ab, um den Plan zu wechseln.';

  @override
  String get resubscribe => 'Erneut abonnieren';

  @override
  String get couldNotOpenPaymentSettings =>
      'Zahlungseinstellungen konnten nicht geöffnet werden. Bitte versuche es erneut.';

  @override
  String get managePaymentMethod => 'Zahlungsmethode verwalten';

  @override
  String get cancelSubscription => 'Abonnement kündigen';

  @override
  String endsOnDate(String date) {
    return 'Endet am $date';
  }

  @override
  String get active => 'Aktiv';

  @override
  String get freePlan => 'Kostenloser Plan';

  @override
  String get configure => 'Konfigurieren';

  @override
  String get privacyInformation => 'Datenschutzinformationen';

  @override
  String get yourPrivacyMattersToUs => 'Ihre Privatsphäre ist uns wichtig';

  @override
  String get whatWeTrack => 'Was wir erfassen';

  @override
  String get anonymityAndPrivacy => 'Anonymität und Datenschutz';

  @override
  String get optInAndOptOutOptions => 'Opt-In und Opt-Out Optionen';

  @override
  String get ourCommitment => 'Unser Engagement';

  @override
  String get password => 'Passwort';

  @override
  String get saveCredentials => 'Anmeldedaten speichern';

  @override
  String get clearCredentials => 'Anmeldedaten löschen';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Zusammenfassung erstellt für $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Zusammenfassung konnte nicht erstellt werden. Stellen Sie sicher, dass Sie Gespräche für diesen Tag haben.';

  @override
  String get summaryNotFound => 'Zusammenfassung nicht gefunden';

  @override
  String get yourDaysJourney => 'Dein Tag im Überblick';

  @override
  String get highlights => 'Höhepunkte';

  @override
  String get unresolvedQuestions => 'Offene Fragen';

  @override
  String get decisions => 'Entscheidungen';

  @override
  String get learnings => 'Erkenntnisse';

  @override
  String get autoDeletesAfterThreeDays => 'Wird nach 3 Tagen automatisch gelöscht.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Wissensgraph erfolgreich gelöscht';

  @override
  String get exportStartedMayTakeFewSeconds => 'Export gestartet. Dies kann einige Sekunden dauern…';

  @override
  String get configureDailySummaryDigest => 'Konfigurieren Sie Ihre tägliche Aufgabenübersicht';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Greift auf $dataTypes zu';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'ausgelöst durch $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription und wird $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Wird $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Kein spezifischer Datenzugriff konfiguriert.';

  @override
  String get minutes => 'Minuten';

  @override
  String get omiHas => 'Omi hat:';

  @override
  String get premiumMinutesUsed => 'Premium-Minuten aufgebraucht.';

  @override
  String get setupOnDevice => 'Auf dem Gerät einrichten';

  @override
  String get forUnlimitedFreeTranscription => 'für unbegrenzte kostenlose Transkription.';

  @override
  String premiumMinsLeft(int count) {
    return '$count Premium-Minuten übrig.';
  }

  @override
  String get alwaysAvailable => 'immer verfügbar.';

  @override
  String get importHistory => 'Importverlauf';

  @override
  String get noImportsYet => 'Noch keine Importe';

  @override
  String get selectZipFileToImport => 'Wähle die .zip-Datei für den Import!';

  @override
  String get otherDevicesComingSoon => 'Weitere Geräte demnächst';

  @override
  String get deleteAllLimitlessConversations => 'Alle Limitless-Gespräche löschen?';

  @override
  String get deleteAllLimitlessWarning =>
      'Alle aus Limitless importierten Gespräche werden gelöscht. Dies kann nicht rückgängig gemacht werden.';

  @override
  String deletedLimitlessConversations(int count) {
    return '$count Limitless-Gespräche gelöscht';
  }

  @override
  String get failedToDeleteConversations => 'Gespräche konnten nicht gelöscht werden';

  @override
  String get deleteImportedData => 'Importierte Daten löschen';

  @override
  String get statusPending => 'Ausstehend';

  @override
  String get statusProcessing => 'Wird verarbeitet';

  @override
  String get statusCompleted => 'Abgeschlossen';

  @override
  String get statusFailed => 'Fehlgeschlagen';

  @override
  String nConversations(int count) {
    return '$count Gespräche';
  }

  @override
  String get pleaseEnterName => 'Bitte gib einen Namen ein';

  @override
  String get nameMustBeBetweenCharacters => 'Der Name muss zwischen 2 und 40 Zeichen lang sein';

  @override
  String get deleteSampleQuestion => 'Probe löschen?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Die Stimmprobe von $name wird entfernt. Dies kann nicht rückgängig gemacht werden.';
  }

  @override
  String get confirmDeletion => 'Löschen bestätigen';

  @override
  String deletePersonConfirmation(String name) {
    return 'Dadurch werden die Stimmproben von $name entfernt. Das lässt sich nicht rückgängig machen. Die Beiträge in früheren Gesprächen werden zu unbenannten Sprechern.';
  }

  @override
  String get howItWorksTitle => 'Wie funktioniert es?';

  @override
  String get tapToDelete => 'Tippen zum Löschen';

  @override
  String get newTag => 'NEU';

  @override
  String get needHelpChatWithUs => 'Hilfe benötigt? Schreiben Sie uns';

  @override
  String get localStorageEnabled => 'Lokaler Speicher aktiviert';

  @override
  String get localStorageDisabled => 'Lokaler Speicher deaktiviert';

  @override
  String failedToUpdateSettings(String error) {
    return 'Einstellungen konnten nicht aktualisiert werden: $error';
  }

  @override
  String get privacyNotice => 'Datenschutzhinweis';

  @override
  String get recordingsMayCaptureOthers =>
      'Aufnahmen können die Stimmen anderer erfassen. Stellen Sie sicher, dass Sie die Zustimmung aller Teilnehmer haben, bevor Sie aktivieren.';

  @override
  String get enable => 'Aktivieren';

  @override
  String get storeAudioOnPhone => 'Audio auf dem Telefon behalten';

  @override
  String get on => 'An';

  @override
  String get storeAudioDescription =>
      'Neuere Gespräche werden sofort von deinem Telefon abgespielt. Omi behält die letzten 7 Tage mit bis zu 2 GB und speichert Audio, das noch nicht hochgeladen wurde, immer. Wähle „Immer“, um alles zu behalten.';

  @override
  String get cloudStorageEnabled => 'Cloud-Speicher aktiviert';

  @override
  String get cloudStorageDisabled => 'Cloud-Speicher deaktiviert';

  @override
  String get enableCloudStorage => 'Cloud-Speicher aktivieren';

  @override
  String get storeAudioOnCloud => 'Audio in der Cloud speichern';

  @override
  String get cloudStorageDialogMessage =>
      'Ihre Echtzeit-Aufnahmen werden während des Sprechens in einem privaten Cloud-Speicher gespeichert.';

  @override
  String get storeAudioCloudDescription =>
      'Lädt deine Aufnahmen während des Sprechens hoch, damit du sie später wieder abspielen kannst.';

  @override
  String get downloadingFirmware => 'Firmware wird heruntergeladen';

  @override
  String get installingFirmware => 'Firmware wird installiert';

  @override
  String get firmwareUpdateWarning =>
      'Schließe die App nicht und schalte das Gerät nicht aus. Das könnte dein Gerät beschädigen.';

  @override
  String get firmwareUpdated => 'Firmware aktualisiert';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Bitte starten Sie Ihr $deviceName neu, um das Update abzuschließen.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Dein Gerät ist auf dem neuesten Stand';

  @override
  String get currentVersion => 'Aktuelle Version';

  @override
  String get latestVersion => 'Neueste Version';

  @override
  String get whatsNew => 'Was ist neu';

  @override
  String get installUpdate => 'Update installieren';

  @override
  String get updateNow => 'Jetzt aktualisieren';

  @override
  String get updateGuide => 'Update-Anleitung';

  @override
  String get checkingForUpdates => 'Suche nach Updates';

  @override
  String get checkingFirmwareVersion => 'Firmware-Version wird überprüft…';

  @override
  String get firmwareUpdate => 'Firmware-Update';

  @override
  String get payments => 'Zahlungen';

  @override
  String get connectPaymentMethodInfo =>
      'Verbinde unten eine Zahlungsmethode, um Auszahlungen für deine Apps zu erhalten.';

  @override
  String get selectedPaymentMethod => 'Ausgewählte Zahlungsmethode';

  @override
  String get availablePaymentMethods => 'Verfügbare Zahlungsmethoden';

  @override
  String get activeStatus => 'Aktiv';

  @override
  String get connectedStatus => 'Verbunden';

  @override
  String get notConnectedStatus => 'Nicht verbunden';

  @override
  String get setActive => 'Als aktiv festlegen';

  @override
  String get getPaidThroughStripe => 'Erhalte Zahlungen für deine App-Verkäufe über Stripe';

  @override
  String get monthlyPayouts => 'Monatliche Auszahlungen';

  @override
  String get monthlyPayoutsDescription =>
      'Erhalten Sie monatliche Zahlungen direkt auf Ihr Konto, wenn Sie 10 \$ Einnahmen erreichen';

  @override
  String get secureAndReliable => 'Sicher und zuverlässig';

  @override
  String get stripeSecureDescription =>
      'Stripe gewährleistet sichere und pünktliche Überweisungen deiner App-Einnahmen';

  @override
  String get selectYourCountry => 'Wähle dein Land';

  @override
  String get countrySelectionPermanent => 'Deine Länderauswahl ist endgültig und kann später nicht geändert werden.';

  @override
  String get byClickingConnectNow => 'Durch Klicken auf \"Jetzt verbinden\" stimmen Sie zu';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe Connected Account-Vereinbarung';

  @override
  String get errorConnectingToStripe => 'Fehler beim Verbinden mit Stripe! Bitte versuche es später erneut.';

  @override
  String get connectingYourStripeAccount => 'Dein Stripe-Konto wird verbunden';

  @override
  String get stripeOnboardingInstructions =>
      'Bitte schließe die Stripe-Registrierung in deinem Browser ab. Diese Seite wird danach automatisch aktualisiert.';

  @override
  String get failedTryAgain => 'Fehlgeschlagen? Erneut versuchen';

  @override
  String get illDoItLater => 'Ich mache es später';

  @override
  String get successfullyConnected => 'Erfolgreich verbunden!';

  @override
  String get stripeReadyForPayments =>
      'Dein Stripe-Konto kann jetzt Zahlungen empfangen. Du kannst ab sofort mit deinen App-Verkäufen Geld verdienen.';

  @override
  String get updateStripeDetails => 'Stripe-Details aktualisieren';

  @override
  String get errorUpdatingStripeDetails =>
      'Fehler beim Aktualisieren der Stripe-Details! Bitte versuche es später erneut.';

  @override
  String get updatePayPal => 'PayPal aktualisieren';

  @override
  String get setUpPayPal => 'PayPal einrichten';

  @override
  String get updatePayPalAccountDetails => 'Aktualisieren Sie Ihre PayPal-Kontodaten';

  @override
  String get connectPayPalToReceivePayments => 'Verbinden Sie Ihr PayPal-Konto, um Zahlungen für Ihre Apps zu erhalten';

  @override
  String get paypalEmail => 'PayPal-E-Mail';

  @override
  String get paypalMeLink => 'PayPal.me-Link';

  @override
  String get stripeRecommendation =>
      'Wenn Stripe in Ihrem Land verfügbar ist, empfehlen wir dringend, es für schnellere und einfachere Auszahlungen zu verwenden.';

  @override
  String get updatePayPalDetails => 'PayPal-Details aktualisieren';

  @override
  String get savePayPalDetails => 'PayPal-Details speichern';

  @override
  String get pleaseEnterPayPalEmail => 'Bitte geben Sie Ihre PayPal-E-Mail ein';

  @override
  String get pleaseEnterPayPalMeLink => 'Bitte geben Sie Ihren PayPal.me-Link ein';

  @override
  String get doNotIncludeHttpInLink => 'Fügen Sie http, https oder www nicht in den Link ein';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Bitte geben Sie einen gültigen PayPal.me-Link ein';

  @override
  String get pleaseEnterValidEmail => 'Bitte geben Sie eine gültige E-Mail-Adresse ein';

  @override
  String get syncingYourRecordings => 'Synchronisiere deine Aufnahmen';

  @override
  String get syncYourRecordings => 'Synchronisiere deine Aufnahmen';

  @override
  String get syncNow => 'Jetzt synchronisieren';

  @override
  String get error => 'Fehler';

  @override
  String get speechSamples => 'Sprachproben';

  @override
  String additionalSampleIndex(String index) {
    return 'Zusätzliche Probe $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Dauer: $seconds Sekunden';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Zusätzliche Sprachprobe entfernt';

  @override
  String get consentDataMessage =>
      'Durch Fortfahren werden Ihre Gespräche, Aufnahmen und persönlichen Daten sicher auf unseren Servern gespeichert. Ihre Audioaufnahmen und Transkripte werden von KI-Diensten Dritter verarbeitet (einschließlich Deepgram für die Transkription und OpenAI für die Analyse), um Ihnen KI-gestützte Erkenntnisse zu liefern und alle App-Funktionen zu ermöglichen.';

  @override
  String get tasksEmptyStateMessage => 'Starte ein Gespräch, um eine Aufgabe zu erstellen.';

  @override
  String get clearChatAction => 'Chat löschen';

  @override
  String get enableApps => 'Apps aktivieren';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'mehr anzeigen ↓';

  @override
  String get showLess => 'weniger anzeigen ↑';

  @override
  String get loadingYourRecording => 'Aufnahme wird geladen…';

  @override
  String get photoDiscardedMessage => 'Dieses Foto wurde verworfen, da es nicht bedeutsam war.';

  @override
  String get analyzing => 'Analysiere…';

  @override
  String get searchCountries => 'Länder suchen...';

  @override
  String get checkingAppleWatch => 'Apple Watch wird überprüft…';

  @override
  String get installOmiOnAppleWatch => 'Installiere Omi auf deiner\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Um deine Apple Watch mit Omi zu verwenden, musst du zuerst die Omi-App auf deiner Uhr installieren.';

  @override
  String get openOmiOnAppleWatch => 'Öffne Omi auf deiner\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Die Omi-App ist auf deiner Apple Watch installiert. Öffne sie und tippe auf Start.';

  @override
  String get openWatchApp => 'Watch-App öffnen';

  @override
  String get iveInstalledAndOpenedTheApp => 'Ich habe die App installiert und geöffnet';

  @override
  String get unableToOpenWatchApp =>
      'Apple Watch-App konnte nicht geöffnet werden. Öffne die Watch-App manuell auf deiner Apple Watch und installiere Omi aus dem Bereich „Verfügbare Apps“.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch erfolgreich verbunden!';

  @override
  String get appleWatchNotReachable =>
      'Apple Watch ist noch nicht erreichbar. Stelle sicher, dass die Omi-App auf deiner Uhr geöffnet ist.';

  @override
  String errorCheckingConnection(String error) {
    return 'Fehler beim Überprüfen der Verbindung: $error';
  }

  @override
  String get muted => 'Stummgeschaltet';

  @override
  String get processNow => 'Jetzt verarbeiten';

  @override
  String get finishedConversation => 'Gespräch beendet?';

  @override
  String get stopRecordingConfirmation => 'Aufnahme beenden und das Gespräch jetzt zusammenfassen?';

  @override
  String get conversationEndsManually => 'Das Gespräch endet nur manuell.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Das Gespräch wird nach $minutes Minute$suffix ohne Sprache zusammengefasst.';
  }

  @override
  String get dontAskAgain => 'Nicht erneut fragen';

  @override
  String get waitingForTranscriptOrPhotos => 'Warte auf Transkript oder Fotos…';

  @override
  String get noSummaryYet => 'Noch keine Zusammenfassung';

  @override
  String hints(String text) {
    return 'Hinweise: $text';
  }

  @override
  String get testConversationPrompt => 'Gesprächs-Prompt testen';

  @override
  String get prompt => 'Prompt';

  @override
  String get result => 'Ergebnis:';

  @override
  String get compareTranscripts => 'Transkripte vergleichen';

  @override
  String get notHelpful => 'Nicht hilfreich';

  @override
  String get exportTasksWithOneTap => 'Aufgaben mit einem Tippen exportieren!';

  @override
  String get inProgress => 'In Bearbeitung';

  @override
  String get photos => 'Fotos';

  @override
  String get rawData => 'Rohdaten';

  @override
  String get content => 'Inhalt';

  @override
  String get noSummary => 'Keine Zusammenfassung';

  @override
  String get updateOmiFirmware => 'Omi-Firmware aktualisieren';

  @override
  String get anErrorOccurredTryAgain => 'Ein Fehler ist aufgetreten. Bitte versuche es erneut.';

  @override
  String get welcomeBackSimple => 'Willkommen zurück';

  @override
  String get addVocabularyDescription => 'Fügen Sie Wörter hinzu, die Omi bei der Transkription erkennen soll.';

  @override
  String get enterWordsCommaSeparated => 'Wörter eingeben (durch Komma getrennt)';

  @override
  String get whenToReceiveDailySummary => 'Wann Sie Ihre tägliche Zusammenfassung erhalten';

  @override
  String get checkingNextSevenDays => 'Überprüfe die nächsten 7 Tage';

  @override
  String failedToDeleteError(String error) {
    return 'Löschen fehlgeschlagen: $error';
  }

  @override
  String get developerApiKeys => 'Entwickler-API-Schlüssel';

  @override
  String get noApiKeysCreateOne => 'Keine API-Schlüssel. Erstellen Sie einen, um zu beginnen.';

  @override
  String get commandRequired => '⌘ erforderlich';

  @override
  String get spaceKey => 'Leertaste';

  @override
  String loadMoreRemaining(String count) {
    return 'Mehr laden ($count übrig)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Unter den Top $percentile %';
  }

  @override
  String get wrappedMinutes => 'Minuten';

  @override
  String get wrappedConversations => 'Gespräche';

  @override
  String get wrappedDaysActive => 'aktive Tage';

  @override
  String get wrappedYouTalkedAbout => 'Darüber hast du gesprochen';

  @override
  String get wrappedActionItems => 'Aufgaben';

  @override
  String get wrappedTasksCreated => 'erstellte Aufgaben';

  @override
  String get wrappedCompleted => 'abgeschlossen';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% Abschlussrate';
  }

  @override
  String get wrappedYourTopDays => 'Deine besten Tage';

  @override
  String get wrappedBestMoments => 'Beste Momente';

  @override
  String get wrappedMyBuddies => 'Meine Freunde';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Konnte nicht aufhören zu reden über';

  @override
  String get wrappedShow => 'SERIE';

  @override
  String get wrappedMovie => 'FILM';

  @override
  String get wrappedBook => 'BUCH';

  @override
  String get wrappedCelebrity => 'PROMI';

  @override
  String get wrappedFood => 'ESSEN';

  @override
  String get wrappedMovieRecs => 'Filmempfehlungen für Freunde';

  @override
  String get wrappedBiggest => 'Größter';

  @override
  String get wrappedStruggle => 'Kampf';

  @override
  String get wrappedButYouPushedThrough => 'Aber du hast es geschafft 💪';

  @override
  String get wrappedWin => 'Sieg';

  @override
  String get wrappedYouDidIt => 'Du hast es geschafft! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 Phrasen';

  @override
  String get wrappedMins => 'Min';

  @override
  String get wrappedConvos => 'Gespräche';

  @override
  String get wrappedDays => 'Tage';

  @override
  String get wrappedMyBuddiesLabel => 'MEINE FREUNDE';

  @override
  String get wrappedObsessionsLabel => 'OBSESSIONEN';

  @override
  String get wrappedStruggleLabel => 'KAMPF';

  @override
  String get wrappedWinLabel => 'SIEG';

  @override
  String get wrappedTopPhrasesLabel => 'TOP PHRASEN';

  @override
  String get wrappedLetsHitRewind => 'Lass uns dein Jahr zurückspulen';

  @override
  String get wrappedGenerateMyWrapped => 'Mein Wrapped erstellen';

  @override
  String get wrappedProcessingDefault => 'Verarbeitung…';

  @override
  String get wrappedCreatingYourStory => 'Erstelle deine\nGeschichte 2025…';

  @override
  String get wrappedSomethingWentWrong => 'Etwas ist\nschiefgelaufen';

  @override
  String get wrappedAnErrorOccurred => 'Ein Fehler ist aufgetreten';

  @override
  String get wrappedTryAgain => 'Erneut versuchen';

  @override
  String get wrappedNoDataAvailable => 'Keine Daten verfügbar';

  @override
  String get wrappedOmiLifeRecap => 'Omi Lebensrückblick';

  @override
  String get wrappedSwipeUpToBegin => 'Nach oben wischen zum Starten';

  @override
  String get wrappedShareText => 'Mein 2025, festgehalten von Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Teilen fehlgeschlagen. Bitte erneut versuchen.';

  @override
  String get wrappedFailedToStartGeneration => 'Generierung konnte nicht gestartet werden. Bitte erneut versuchen.';

  @override
  String get wrappedStarting => 'Starte…';

  @override
  String get wrappedShare => 'Teilen';

  @override
  String get wrappedShareYourWrapped => 'Teile deinen Wrapped';

  @override
  String get wrappedMy2025 => 'Mein 2025';

  @override
  String get wrappedRememberedByOmi => 'festgehalten von Omi';

  @override
  String get wrappedMostFunDay => 'Am lustigsten';

  @override
  String get wrappedMostProductiveDay => 'Am produktivsten';

  @override
  String get wrappedMostIntenseDay => 'Am intensivsten';

  @override
  String get wrappedFunniestMoment => 'Lustigster';

  @override
  String get wrappedMostCringeMoment => 'Peinlichster';

  @override
  String get wrappedMinutesLabel => 'Minuten';

  @override
  String get wrappedConversationsLabel => 'Gespräche';

  @override
  String get wrappedDaysActiveLabel => 'aktive Tage';

  @override
  String get wrappedTasksGenerated => 'Aufgaben erstellt';

  @override
  String get wrappedTasksCompleted => 'Aufgaben erledigt';

  @override
  String get wrappedTopFivePhrases => 'Top 5 Phrasen';

  @override
  String get wrappedAGreatDay => 'Ein toller Tag';

  @override
  String get wrappedGettingItDone => 'Alles geschafft';

  @override
  String get wrappedAChallenge => 'Eine Herausforderung';

  @override
  String get wrappedAHilariousMoment => 'Ein lustiger Moment';

  @override
  String get wrappedThatAwkwardMoment => 'Dieser peinliche Moment';

  @override
  String get wrappedYouHadFunnyMoments => 'Du hattest dieses Jahr ein paar lustige Momente!';

  @override
  String get wrappedWeveAllBeenThere => 'Das kennen wir alle!';

  @override
  String get wrappedFriend => 'Freund';

  @override
  String get wrappedYourBuddy => 'Dein Kumpel!';

  @override
  String get wrappedNotMentioned => 'Nicht erwähnt';

  @override
  String get wrappedTheHardPart => 'Der schwere Teil';

  @override
  String get wrappedPersonalGrowth => 'Persönliches Wachstum';

  @override
  String get wrappedFunDay => 'Spaß';

  @override
  String get wrappedProductiveDay => 'Produktiv';

  @override
  String get wrappedIntenseDay => 'Intensiv';

  @override
  String get wrappedFunnyMomentTitle => 'Lustiger Moment';

  @override
  String get wrappedCringeMomentTitle => 'Peinlicher Moment';

  @override
  String get wrappedYouTalkedAboutBadge => 'Du hast über gesprochen';

  @override
  String get wrappedCompletedLabel => 'Abgeschlossen';

  @override
  String get wrappedMyBuddiesCard => 'Meine Freunde';

  @override
  String get wrappedBuddiesLabel => 'FREUNDE';

  @override
  String get wrappedObsessionsLabelUpper => 'LEIDENSCHAFTEN';

  @override
  String get wrappedStruggleLabelUpper => 'KAMPF';

  @override
  String get wrappedWinLabelUpper => 'SIEG';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP PHRASEN';

  @override
  String get wrappedYourHeader => 'Deine';

  @override
  String get wrappedTopDaysHeader => 'Top-Tage';

  @override
  String get wrappedYourTopDaysBadge => 'Deine Top-Tage';

  @override
  String get wrappedBestHeader => 'Beste';

  @override
  String get wrappedMomentsHeader => 'Momente';

  @override
  String get wrappedBestMomentsBadge => 'Beste Momente';

  @override
  String get wrappedBiggestHeader => 'Größter';

  @override
  String get wrappedStruggleHeader => 'Kampf';

  @override
  String get wrappedWinHeader => 'Sieg';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Aber du hast es geschafft 💪';

  @override
  String get wrappedYouDidItEmoji => 'Du hast es geschafft! 🎉';

  @override
  String get wrappedHours => 'Stunden';

  @override
  String get wrappedActions => 'Aktionen';

  @override
  String get multipleSpeakersDetected => 'Mehrere Sprecher erkannt';

  @override
  String get multipleSpeakersDescription =>
      'Es scheint, dass mehrere Sprecher in der Aufnahme sind. Stellen Sie sicher, dass Sie an einem ruhigen Ort sind, und versuchen Sie es erneut.';

  @override
  String get invalidRecordingDetected => 'Ungültige Aufnahme erkannt';

  @override
  String get notEnoughSpeechDescription =>
      'Es wurde nicht genug Sprache erkannt. Bitte sprechen Sie mehr und versuchen Sie es erneut.';

  @override
  String get speechDurationDescription =>
      'Stellen Sie sicher, dass Sie mindestens 5 Sekunden und nicht mehr als 90 sprechen.';

  @override
  String get connectionLostDescription =>
      'Die Verbindung wurde unterbrochen. Bitte überprüfen Sie Ihre Internetverbindung und versuchen Sie es erneut.';

  @override
  String get howToTakeGoodSample => 'Wie macht man eine gute Probe?';

  @override
  String get goodSampleInstructions =>
      '1. Stellen Sie sicher, dass Sie an einem ruhigen Ort sind.\n2. Sprechen Sie klar und natürlich.\n3. Stellen Sie sicher, dass Ihr Gerät in seiner natürlichen Position an Ihrem Hals ist.\n\nSobald es erstellt ist, können Sie es jederzeit verbessern oder erneut machen.';

  @override
  String get noDeviceConnectedUseMic => 'Kein Gerät verbunden. Das Telefonmikrofon wird verwendet.';

  @override
  String get doItAgain => 'Erneut machen';

  @override
  String get listenToSpeechProfile => 'Mein Stimmprofil anhören ➡️';

  @override
  String get recognizingOthers => 'Andere erkennen 👀';

  @override
  String get keepGoingGreat => 'Weiter so, du machst das großartig';

  @override
  String get somethingWentWrongTryAgain => 'Etwas ist schiefgelaufen! Bitte versuche es später erneut.';

  @override
  String get uploadingVoiceProfile => 'Ihr Stimmprofil wird hochgeladen….';

  @override
  String get memorizingYourVoice => 'Ihre Stimme wird gespeichert…';

  @override
  String get personalizingExperience => 'Ihre Erfahrung wird personalisiert…';

  @override
  String get keepSpeakingUntil100 => 'Sprechen Sie weiter, bis Sie 100% erreichen.';

  @override
  String get greatJobAlmostThere => 'Toll gemacht, Sie sind fast fertig';

  @override
  String get soCloseJustLittleMore => 'So nah dran, nur noch ein bisschen';

  @override
  String get notificationFrequency => 'Benachrichtigungshäufigkeit';

  @override
  String get controlNotificationFrequency => 'Steuern Sie, wie oft Omi Ihnen proaktive Benachrichtigungen sendet.';

  @override
  String get yourScore => 'Ihr Score';

  @override
  String get dailyScoreBreakdown => 'Tages-Score Aufschlüsselung';

  @override
  String get todaysScore => 'Heutiger Score';

  @override
  String get tasksCompleted => 'Aufgaben erledigt';

  @override
  String get completionRate => 'Abschlussrate';

  @override
  String get howItWorks => 'So funktioniert es';

  @override
  String get dailyScoreExplanation =>
      'Ihr täglicher Score basiert auf der Aufgabenerledigung. Erledigen Sie Ihre Aufgaben, um Ihren Score zu verbessern!';

  @override
  String get notificationFrequencyDescription =>
      'Steuere, wie oft Omi dir proaktive Benachrichtigungen und Erinnerungen sendet.';

  @override
  String get sliderOff => 'Aus';

  @override
  String get sliderMax => 'Max.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Zusammenfassung erstellt für $date';
  }

  @override
  String get failedToGenerateSummary =>
      'Zusammenfassung konnte nicht erstellt werden. Stellen Sie sicher, dass Sie Gespräche für diesen Tag haben.';

  @override
  String get recap => 'Rückblick';

  @override
  String deleteQuoted(String name) {
    return '„$name“ löschen';
  }

  @override
  String moveConversationsTo(int count) {
    return '$count Gespräche verschieben nach:';
  }

  @override
  String get noFolder => 'Kein Ordner';

  @override
  String get removeFromAllFolders => 'Aus allen Ordnern entfernen';

  @override
  String get searchAppsPlaceholder => 'Suche in 1500+ Apps';

  @override
  String get filters => 'Filter';

  @override
  String get frequencyOff => 'Aus';

  @override
  String get frequencyMinimal => 'Minimal';

  @override
  String get frequencyLow => 'Niedrig';

  @override
  String get frequencyBalanced => 'Ausgewogen';

  @override
  String get frequencyHigh => 'Hoch';

  @override
  String get frequencyMaximum => 'Maximal';

  @override
  String get frequencyDescOff => 'Keine proaktiven Benachrichtigungen';

  @override
  String get frequencyDescMinimal => 'Nur Dringendes, etwa 1–3 pro Tag';

  @override
  String get frequencyDescLow => 'Nur Wichtiges, etwa 3–5 pro Tag';

  @override
  String get frequencyDescBalanced => 'Nützliche Vorschläge, etwa 5–8 pro Tag';

  @override
  String get frequencyDescHigh => 'Mehr Vorschläge, etwa 6–9 pro Tag';

  @override
  String get frequencyDescMaximum => 'Jede nützliche Verbindung, bis zu 9 pro Tag';

  @override
  String get clearChatQuestion => 'Chat löschen?';

  @override
  String get syncingMessages => 'Nachrichten werden mit dem Server synchronisiert…';

  @override
  String get chatAppsTitle => 'Chat-Apps';

  @override
  String get selectApp => 'App auswählen';

  @override
  String get noChatAppsEnabled =>
      'Keine Chat-Apps aktiviert.\nTippen Sie auf \"Apps aktivieren\" um welche hinzuzufügen.';

  @override
  String get disable => 'Deaktivieren';

  @override
  String get photoLibrary => 'Fotomediathek';

  @override
  String get chooseFile => 'Datei auswählen';

  @override
  String get connectAiAssistantsToYourData => 'KI-Assistenten mit deinen Daten verbinden';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Verfolge deine Ziele auf der Startseite';

  @override
  String get deleteRecording => 'Aufnahme löschen';

  @override
  String get thisCannotBeUndone => 'Dies kann nicht rückgängig gemacht werden.';

  @override
  String get sdCard => 'SD-Karte';

  @override
  String get fromSd => 'Von SD-Karte';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Synchronisierung';

  @override
  String get failedStatus => 'Fehlgeschlagen';

  @override
  String etaLabel(String time) {
    return 'Restzeit: $time';
  }

  @override
  String get phone => 'Telefon';

  @override
  String get cancelSync => 'Synchronisierung abbrechen';

  @override
  String get cancelSyncMessage => 'Bereits heruntergeladene Daten bleiben gespeichert. Du kannst später fortfahren.';

  @override
  String get syncCancelled => 'Synchronisierung abgebrochen';

  @override
  String get deleteProcessedFiles => 'Verarbeitete Dateien löschen';

  @override
  String get processedFilesDeleted => 'Verarbeitete Dateien gelöscht';

  @override
  String get deviceNotResponding => 'Das Gerät hat nicht reagiert. Bitte versuche es erneut.';

  @override
  String get sdCardProcessing => 'SD-Karten-Verarbeitung';

  @override
  String sdCardProcessingMessage(int count) {
    return '$count Aufnahme(n) werden verarbeitet. Die Dateien werden danach von der SD-Karte entfernt.';
  }

  @override
  String get process => 'Verarbeiten';

  @override
  String get processingFailed => 'Verarbeitung fehlgeschlagen';

  @override
  String get downloadingFromSdCard => 'Wird von SD-Karte heruntergeladen';

  @override
  String conversationsCreated(int count) {
    return '$count Gespräche erstellt';
  }

  @override
  String get internetRequired => 'Internet erforderlich';

  @override
  String get processAudio => 'Audio verarbeiten';

  @override
  String get start => 'Starten';

  @override
  String get noRecordings => 'Keine Aufnahmen';

  @override
  String get audioFromOmiWillAppearHere => 'Audio von deinem Omi-Gerät erscheint hier';

  @override
  String get deleteProcessed => 'Verarbeitete löschen';

  @override
  String get tryDifferentFilter => 'Versuche einen anderen Filter';

  @override
  String get recordings => 'Aufnahmen';

  @override
  String get enableRemindersAccess =>
      'Bitte aktiviere in den Einstellungen den Zugriff auf Erinnerungen, um Apple Erinnerungen zu verwenden';

  @override
  String todayAtTime(String time) {
    return 'Heute um $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Gestern um $time';
  }

  @override
  String get lessThanAMinute => 'Weniger als eine Minute';

  @override
  String estimatedMinutes(int count) {
    return '~$count Minute(n)';
  }

  @override
  String estimatedHours(int count) {
    return '~$count Stunde(n)';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Geschätzt: $time verbleibend';
  }

  @override
  String get summarizingConversation => 'Gespräch wird zusammengefasst…\nDies kann einige Sekunden dauern';

  @override
  String get resummarizingConversation => 'Gespräch wird erneut zusammengefasst…\nDies kann einige Sekunden dauern';

  @override
  String get nothingInterestingRetry => 'Nichts Interessantes gefunden.\nMöchtest du es erneut versuchen?';

  @override
  String get noSummaryForConversation => 'Keine Zusammenfassung\nfür dieses Gespräch verfügbar.';

  @override
  String get unknownLocation => 'Unbekannter Standort';

  @override
  String get couldNotLoadMap => 'Karte konnte nicht geladen werden';

  @override
  String get triggerConversationIntegration => 'Unterhaltungs-Integration auslösen';

  @override
  String get webhookUrlNotSet => 'Webhook-URL nicht festgelegt';

  @override
  String get setWebhookUrlInSettings => 'Bitte legen Sie die Webhook-URL in den Entwicklereinstellungen fest.';

  @override
  String get sendWebUrl => 'Web-URL senden';

  @override
  String get sendTranscript => 'Transkript senden';

  @override
  String get sendSummary => 'Zusammenfassung senden';

  @override
  String get debugModeDetected => 'Debug-Modus erkannt';

  @override
  String get performanceReduced => 'Leistung um das 5- bis 10-Fache reduziert. Verwende den Release-Modus.';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Schließt automatisch in ${seconds}s';
  }

  @override
  String get modelRequired => 'Modell erforderlich';

  @override
  String get downloadWhisperModel => 'Bitte lade vor dem Speichern ein Whisper-Modell herunter.';

  @override
  String get deviceNotCompatible => 'Gerät nicht kompatibel';

  @override
  String get deviceRequirements => 'Ihr Gerät erfüllt nicht die Anforderungen für On-Device-Transkription.';

  @override
  String get willLikelyCrash => 'Das Aktivieren wird wahrscheinlich zum Absturz oder Einfrieren der App führen.';

  @override
  String get transcriptionSlowerLessAccurate => 'Die Transkription wird deutlich langsamer und weniger genau sein.';

  @override
  String get proceedAnyway => 'Trotzdem fortfahren';

  @override
  String get olderDeviceDetected => 'Älteres Gerät erkannt';

  @override
  String get onDeviceSlower => 'On-Device-Transkription kann langsamer sein.';

  @override
  String get batteryUsageHigher => 'Der Akkuverbrauch ist höher als bei der Cloud-Transkription.';

  @override
  String get considerOmiCloud => 'Für bessere Leistung empfehlen wir Omi Cloud.';

  @override
  String get highResourceUsage => 'Hohe Ressourcennutzung';

  @override
  String get onDeviceIntensive => 'On-Device-Transkription ist rechenintensiv.';

  @override
  String get batteryDrainIncrease => 'Der Batterieverbrauch wird deutlich steigen.';

  @override
  String get deviceMayWarmUp => 'Das Gerät kann sich bei längerer Nutzung erwärmen.';

  @override
  String get speedAccuracyLower => 'Geschwindigkeit und Genauigkeit können niedriger sein als bei Cloud-Modellen.';

  @override
  String get cloudProvider => 'Cloud-Anbieter';

  @override
  String get viewUsage => 'Nutzung anzeigen';

  @override
  String get localProcessingInfo =>
      'Audio wird lokal verarbeitet. Funktioniert offline, privater, verbraucht aber mehr Akku.';

  @override
  String get model => 'Modell';

  @override
  String get performanceWarning => 'Leistungswarnung';

  @override
  String get largeModelWarning =>
      'Dieses Modell ist groß und kann die App zum Absturz bringen oder sehr langsam laufen.\n\nsmall oder base wird empfohlen.';

  @override
  String get usingNativeIosSpeech => 'Verwende native iOS-Spracherkennung';

  @override
  String get noModelDownloadRequired =>
      'Die native Sprach-Engine Ihres Geräts wird verwendet. Kein Modell-Download erforderlich.';

  @override
  String get modelReady => 'Modell bereit';

  @override
  String get redownload => 'Erneut herunterladen';

  @override
  String get doNotCloseApp => 'Bitte schließe die App nicht.';

  @override
  String get downloading => 'Wird heruntergeladen…';

  @override
  String get downloadModel => 'Modell herunterladen';

  @override
  String estimatedSize(String size) {
    return 'Geschätzte Größe: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Verfügbarer Speicher: $space';
  }

  @override
  String get notEnoughSpace => 'Warnung: Nicht genug Speicherplatz!';

  @override
  String get download => 'Herunterladen';

  @override
  String downloadError(String error) {
    return 'Download-Fehler: $error';
  }

  @override
  String get cancelled => 'Abgebrochen';

  @override
  String get deviceNotCompatibleTitle => 'Gerät nicht kompatibel';

  @override
  String get deviceNotMeetRequirements =>
      'Dein Gerät erfüllt nicht die Anforderungen für die Transkription auf dem Gerät.';

  @override
  String get transcriptionSlowerOnDevice => 'Die lokale Transkription kann auf diesem Gerät langsamer sein.';

  @override
  String get computationallyIntensive => 'Die Transkription auf dem Gerät ist rechenintensiv.';

  @override
  String get batteryDrainSignificantly => 'Der Akkuverbrauch steigt deutlich.';

  @override
  String get audioProcessedLocally =>
      'Audio wird lokal verarbeitet. Funktioniert offline, privater, verbraucht aber mehr Batterie.';

  @override
  String get languageLabel => 'Sprache';

  @override
  String get modelLabel => 'Modell';

  @override
  String get modelTooLargeWarning =>
      'Dieses Modell ist groß und kann die App zum Absturz bringen oder auf Mobilgeräten sehr langsam laufen.\n\n„small“ oder „base“ wird empfohlen.';

  @override
  String get nativeEngineNoDownload =>
      'Die native Sprach-Engine Ihres Geräts wird verwendet. Kein Modell-Download erforderlich.';

  @override
  String modelReadyWithName(String model) {
    return 'Modell bereit ($model)';
  }

  @override
  String get reDownload => 'Erneut herunterladen';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Lade $model herunter: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Bereite $model vor…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Download-Fehler: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Geschätzte Größe: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Verfügbarer Speicher: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Die Live-Transkription von Omi ist für Echtzeitgespräche gemacht und zeigt, wer was gesagt hat.';

  @override
  String get reset => 'Zurücksetzen';

  @override
  String get useTemplateFrom => 'Vorlage übernehmen von';

  @override
  String get selectProviderTemplate => 'Anbietervorlage auswählen…';

  @override
  String get quicklyPopulateResponse => 'Schnell mit bekanntem Anbieter-Antwortformat ausfüllen';

  @override
  String get quicklyPopulateRequest => 'Schnell mit bekanntem Anbieter-Anforderungsformat ausfüllen';

  @override
  String get invalidJsonError => 'Ungültiges JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Modell herunterladen ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Modell: $model';
  }

  @override
  String get device => 'Gerät';

  @override
  String get chatAssistantsTitle => 'Chat-Assistenten';

  @override
  String get permissionReadConversations => 'Gespräche lesen';

  @override
  String get permissionReadMemories => 'Erinnerungen lesen';

  @override
  String get permissionReadTasks => 'Aufgaben lesen';

  @override
  String get permissionCreateConversations => 'Gespräche erstellen';

  @override
  String get permissionCreateMemories => 'Erinnerungen erstellen';

  @override
  String get permissionTypeAccess => 'Zugriff';

  @override
  String get permissionTypeCreate => 'Erstellen';

  @override
  String get permissionTypeTrigger => 'Auslöser';

  @override
  String get permissionDescReadConversations => 'Diese App kann auf deine Gespräche zugreifen.';

  @override
  String get permissionDescReadMemories => 'Diese App kann auf deine Erinnerungen zugreifen.';

  @override
  String get permissionDescReadTasks => 'Diese App kann auf deine Aufgaben zugreifen.';

  @override
  String get permissionDescCreateConversations => 'Diese App kann neue Gespräche erstellen.';

  @override
  String get permissionDescCreateMemories => 'Diese App kann neue Erinnerungen erstellen.';

  @override
  String get realtimeListening => 'Zuhören in Echtzeit';

  @override
  String get setupCompleted => 'Abgeschlossen';

  @override
  String get pleaseSelectRating => 'Bitte wähle eine Bewertung';

  @override
  String get writeReviewOptional => 'Bewertung schreiben (optional)';

  @override
  String get setupQuestionsIntro => 'Hilf uns, Omi zu verbessern, indem du ein paar Fragen beantwortest. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. Was machst du beruflich?';

  @override
  String get setupQuestionUsage => '2. Wo planst du, dein Omi zu verwenden?';

  @override
  String get setupQuestionAge => '3. In welcher Altersgruppe bist du?';

  @override
  String get setupAnswerAllQuestions => 'Du hast noch nicht alle Fragen beantwortet! 🥺';

  @override
  String get setupSkipHelp => 'Überspringen, ich möchte nicht helfen :C';

  @override
  String get professionEntrepreneur => 'Unternehmer';

  @override
  String get professionSoftwareEngineer => 'Softwareentwickler';

  @override
  String get professionProductManager => 'Produktmanager';

  @override
  String get professionExecutive => 'Führungskraft';

  @override
  String get professionSales => 'Vertrieb';

  @override
  String get professionStudent => 'Student';

  @override
  String get usageAtWork => 'Bei der Arbeit';

  @override
  String get usageIrlEvents => 'Bei Veranstaltungen';

  @override
  String get usageOnline => 'Online-Nutzung';

  @override
  String get usageSocialSettings => 'In sozialen Umgebungen';

  @override
  String get usageEverywhere => 'Überall';

  @override
  String get customBackendUrlTitle => 'Benutzerdefinierte Backend-URL';

  @override
  String get backendUrlLabel => 'Backend-URL';

  @override
  String get saveUrlButton => 'URL speichern';

  @override
  String get enterBackendUrlError => 'Bitte geben Sie die Backend-URL ein';

  @override
  String get urlMustEndWithSlashError => 'URL muss mit \"/\" enden';

  @override
  String get invalidUrlError => 'Bitte gib eine gültige URL ein';

  @override
  String get backendUrlSavedSuccess => 'Backend-URL erfolgreich gespeichert!';

  @override
  String get signInTitle => 'Anmelden';

  @override
  String get signInButton => 'Anmelden';

  @override
  String get enterEmailError => 'Bitte geben Sie Ihre E-Mail ein';

  @override
  String get invalidEmailError => 'Bitte geben Sie eine gültige E-Mail ein';

  @override
  String get enterPasswordError => 'Bitte geben Sie Ihr Passwort ein';

  @override
  String get passwordMinLengthError => 'Das Passwort muss mindestens 8 Zeichen lang sein';

  @override
  String get signInSuccess => 'Anmeldung erfolgreich!';

  @override
  String get alreadyHaveAccountLogin => 'Haben Sie bereits ein Konto? Anmelden';

  @override
  String get emailLabel => 'E-Mail';

  @override
  String get passwordLabel => 'Passwort';

  @override
  String get createAccountTitle => 'Konto erstellen';

  @override
  String get nameLabel => 'Name';

  @override
  String get repeatPasswordLabel => 'Passwort wiederholen';

  @override
  String get signUpButton => 'Registrieren';

  @override
  String get enterNameError => 'Bitte geben Sie Ihren Namen ein';

  @override
  String get passwordsDoNotMatch => 'Passwörter stimmen nicht überein';

  @override
  String get signUpSuccess => 'Registrierung erfolgreich!';

  @override
  String get loadingKnowledgeGraph => 'Wissensgraph wird geladen…';

  @override
  String get noKnowledgeGraphYet => 'Noch kein Wissensgraph vorhanden';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Wissensgraph wird aus Erinnerungen erstellt…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Dein Wissensgraph wird automatisch erstellt, wenn du neue Erinnerungen anlegst.';

  @override
  String get buildGraphButton => 'Graph erstellen';

  @override
  String get checkOutMyMemoryGraph => 'Schau dir meinen Erinnerungsgraphen an!';

  @override
  String get getButton => 'Laden';

  @override
  String openingApp(String appName) {
    return 'Öffne $appName…';
  }

  @override
  String get writeSomething => 'Schreiben Sie etwas';

  @override
  String get submitReply => 'Antwort senden';

  @override
  String get editYourReply => 'Antwort bearbeiten';

  @override
  String get replyToReview => 'Auf Bewertung antworten';

  @override
  String get rateAndReviewThisApp => 'Bewerte und rezensiere diese App';

  @override
  String get noChangesInReview => 'Keine Änderungen in der Bewertung zu aktualisieren.';

  @override
  String get cantRateWithoutInternet => 'Kann App ohne Internetverbindung nicht bewerten.';

  @override
  String get appAnalytics => 'App-Analytik';

  @override
  String get learnMoreLink => 'mehr erfahren';

  @override
  String get moneyEarned => 'Verdient';

  @override
  String get writeYourReply => 'Schreibe deine Antwort…';

  @override
  String get replySentSuccessfully => 'Antwort erfolgreich gesendet';

  @override
  String failedToSendReply(String error) {
    return 'Antwort konnte nicht gesendet werden: $error';
  }

  @override
  String get send => 'Senden';

  @override
  String starFilter(int count) {
    return '$count Stern';
  }

  @override
  String get noReviewsFound => 'Keine Bewertungen gefunden';

  @override
  String get editReply => 'Antwort bearbeiten';

  @override
  String get reply => 'Antworten';

  @override
  String starFilterLabel(int count) {
    return '$count ★';
  }

  @override
  String get sharePublicLink => 'Öffentlichen Link teilen';

  @override
  String get connectedKnowledgeData => 'Verbundene Wissensdaten';

  @override
  String get enterName => 'Name eingeben';

  @override
  String get goal => 'ZIEL';

  @override
  String get tapToTrackThisGoal => 'Tippen, um dieses Ziel zu verfolgen';

  @override
  String get tapToSetAGoal => 'Tippen, um ein Ziel zu setzen';

  @override
  String get processedConversations => 'Verarbeitete Gespräche';

  @override
  String get updatedConversations => 'Aktualisierte Gespräche';

  @override
  String get newConversations => 'Neue Gespräche';

  @override
  String get summaryTemplate => 'Zusammenfassungsvorlage';

  @override
  String get suggestedTemplates => 'Vorgeschlagene Vorlagen';

  @override
  String get otherTemplates => 'Andere Vorlagen';

  @override
  String get availableTemplates => 'Verfügbare Vorlagen';

  @override
  String get getCreative => 'Werde kreativ';

  @override
  String get defaultLabel => 'Standard';

  @override
  String get lastUsedLabel => 'Zuletzt verwendet';

  @override
  String get setDefaultApp => 'Standard-App festlegen';

  @override
  String setDefaultAppContent(String appName) {
    return '$appName als Standard-App für Zusammenfassungen festlegen?\n\nDiese App wird automatisch für alle zukünftigen Gesprächszusammenfassungen verwendet.';
  }

  @override
  String get setDefaultButton => 'Als Standard festlegen';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName als Standard-App für Zusammenfassungen festgelegt';
  }

  @override
  String get createCustomTemplate => 'Benutzerdefinierte Vorlage erstellen';

  @override
  String get allTemplates => 'Alle Vorlagen';

  @override
  String failedToInstallApp(String appName) {
    return 'Installation von $appName fehlgeschlagen. Bitte erneut versuchen.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Fehler bei der Installation von $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Sprecher $speakerId markieren';
  }

  @override
  String get personNameAlreadyExists => 'Es gibt bereits eine Person mit diesem Namen.';

  @override
  String get selectYouFromList => 'Um dich selbst zu markieren, wähle „Du“ aus der Liste.';

  @override
  String get enterPersonsName => 'Namen der Person eingeben';

  @override
  String get addPerson => 'Person hinzufügen';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Andere Segmente von diesem Sprecher markieren ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Andere Segmente markieren';

  @override
  String get managePeople => 'Personen verwalten';

  @override
  String get shareViaSms => 'Per SMS teilen';

  @override
  String get selectContactsToShareSummary => 'Kontakte auswählen, um deine Gesprächszusammenfassung zu teilen';

  @override
  String get searchContactsHint => 'Kontakte suchen';

  @override
  String contactsSelectedCount(int count) {
    return '$count ausgewählt';
  }

  @override
  String get clearAllSelection => 'Auswahl aufheben';

  @override
  String get selectContactsToShare => 'Kontakte zum Teilen auswählen';

  @override
  String shareWithContactCount(int count) {
    return 'Mit $count Kontakt teilen';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Mit $count Kontakten teilen';
  }

  @override
  String get contactsPermissionRequired => 'Kontaktberechtigung erforderlich';

  @override
  String get contactsPermissionRequiredForSms => 'Kontaktberechtigung ist erforderlich, um per SMS zu teilen';

  @override
  String get grantContactsPermissionForSms => 'Bitte erlaube den Zugriff auf deine Kontakte, um per SMS zu teilen';

  @override
  String get noContactsWithPhoneNumbers => 'Keine Kontakte mit Telefonnummern gefunden';

  @override
  String get noContactsMatchSearch => 'Keine Kontakte entsprechen deiner Suche';

  @override
  String get failedToLoadContacts => 'Kontakte konnten nicht geladen werden';

  @override
  String get failedToPrepareConversationForSharing =>
      'Gespräch konnte nicht zum Teilen vorbereitet werden. Bitte versuche es erneut.';

  @override
  String get couldNotOpenSmsApp => 'SMS-App konnte nicht geöffnet werden. Bitte versuche es erneut.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Hier ist, worüber wir gerade gesprochen haben: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item in Zwischenablage kopiert';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Verbindung mit $deviceName wird hergestellt...';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Mit $deviceName verbinden';
  }

  @override
  String get recordingDetails => 'Aufnahmedetails';

  @override
  String get storageLocationSdCard => 'SD-Karte';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Telefon';

  @override
  String get storageLocationPhoneMemory => 'Telefon (Arbeitsspeicher)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Speicherort: $deviceName';
  }

  @override
  String get transferring => 'Übertragung…';

  @override
  String get transferRequired => 'Übertragung erforderlich';

  @override
  String get downloadingAudioFromSdCard => 'Audio von der SD-Karte deines Geräts wird heruntergeladen';

  @override
  String get transferRequiredDescription =>
      'Diese Aufnahme liegt auf der SD-Karte deines Geräts. Übertrage sie auf dein Telefon, um sie abzuspielen oder zu teilen.';

  @override
  String get cancelTransfer => 'Übertragung abbrechen';

  @override
  String get transferToPhone => 'Auf Telefon übertragen';

  @override
  String get privateAndSecureOnDevice => 'Auf diesem Telefon gespeichert';

  @override
  String get recordingInfo => 'Aufnahmeinfo';

  @override
  String get transferInProgress => 'Übertragung läuft…';

  @override
  String get shareRecording => 'Aufnahme teilen';

  @override
  String get deleteRecordingConfirmation => 'Dies kann nicht rückgängig gemacht werden.';

  @override
  String get recordingIdLabel => 'Aufnahme-ID';

  @override
  String get dateTimeLabel => 'Datum & Uhrzeit';

  @override
  String get durationLabel => 'Dauer';

  @override
  String get audioFormatLabel => 'Audioformat';

  @override
  String get storageLocationLabel => 'Speicherort';

  @override
  String get estimatedSizeLabel => 'Geschätzte Größe';

  @override
  String get deviceModelLabel => 'Gerätemodell';

  @override
  String get deviceIdLabel => 'Geräte-ID';

  @override
  String get statusLabel => 'Status';

  @override
  String get statusProcessed => 'Verarbeitet';

  @override
  String get statusUnprocessed => 'Unverarbeitet';

  @override
  String get transferCompleteMessage => 'Übertragung abgeschlossen! Du kannst diese Aufnahme jetzt abspielen.';

  @override
  String transferFailedMessage(String error) {
    return 'Übertragung fehlgeschlagen: $error';
  }

  @override
  String get transferCancelled => 'Übertragung abgebrochen';

  @override
  String get bluetoothSyncEnabled => 'Bluetooth-Synchronisierung aktiviert';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s über BLE';

  @override
  String get bluetoothMethodDescription =>
      'Verwendet Standard-Bluetooth-Low-Energy-Verbindung. Langsamer, beeinträchtigt aber nicht Ihre WLAN-Verbindung.';

  @override
  String get selected => 'Ausgewählt';

  @override
  String get selectOption => 'Auswählen';

  @override
  String get lowBatteryAlertTitle => 'Warnung: Niedriger Akkustand';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Dein Akku ist bei $level%. Zeit zum Aufladen! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi ist vollständig geladen';

  @override
  String get batteryFullyChargedBody => 'Dein Omi-Gerät ist vollständig geladen. Du kannst es jetzt ausstecken!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Ihr Omi-Gerät wurde getrennt';

  @override
  String get deviceDisconnectedNotificationBody => 'Bitte verbinden Sie sich erneut, um Ihr Omi weiter zu nutzen.';

  @override
  String get firmwareUpdateAvailable => 'Firmware-Update verfügbar';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Ein neues Firmware-Update ($version) ist für dein Omi-Gerät verfügbar. Möchtest du jetzt aktualisieren?';
  }

  @override
  String get later => 'Später';

  @override
  String get appDeletedSuccessfully => 'App erfolgreich gelöscht';

  @override
  String get appDeleteFailed => 'App konnte nicht gelöscht werden. Bitte versuche es später erneut.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'App-Sichtbarkeit erfolgreich geändert. Es kann einige Minuten dauern, bis die Änderung wirksam wird.';

  @override
  String get errorActivatingAppIntegration =>
      'Fehler beim Aktivieren der App. Falls es sich um eine Integrations-App handelt, stelle sicher, dass die Einrichtung abgeschlossen ist.';

  @override
  String get errorUpdatingAppStatus => 'Beim Aktualisieren des App-Status ist ein Fehler aufgetreten.';

  @override
  String get calculatingETA => 'Berechne…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Etwa $minutes Minuten verbleibend';
  }

  @override
  String get aboutAMinuteRemaining => 'Etwa eine Minute verbleibend';

  @override
  String get almostDone => 'Fast fertig…';

  @override
  String get omiSays => 'Omi sagt';

  @override
  String get analyzingYourData => 'Deine Daten werden analysiert…';

  @override
  String migratingToProtection(String level) {
    return 'Migration zum $level-Schutz…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Keine Daten zu migrieren. Abschließen…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Migration von $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Alle Objekte migriert. Abschließen…';

  @override
  String get migrationErrorOccurred => 'Ein Fehler ist während der Migration aufgetreten. Bitte versuche es erneut.';

  @override
  String get migrationComplete => 'Migration abgeschlossen!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Deine Daten sind jetzt mit den neuen $level-Einstellungen geschützt.';
  }

  @override
  String get chatsLowercase => 'Chats';

  @override
  String get dataLowercase => 'Daten';

  @override
  String get fallNotificationTitle => 'Autsch';

  @override
  String get fallNotificationBody => 'Bist du gestürzt?';

  @override
  String get importantConversationTitle => 'Wichtiges Gespräch';

  @override
  String get importantConversationBody =>
      'Du hattest gerade ein wichtiges Gespräch. Tippe, um die Zusammenfassung zu teilen.';

  @override
  String get templateName => 'Vorlagenname';

  @override
  String get templateNameHint => 'z.B. Meeting-Aufgaben-Extraktor';

  @override
  String get nameMustBeAtLeast3Characters => 'Der Name muss mindestens 3 Zeichen haben';

  @override
  String get conversationPromptHint =>
      'z. B. Extrahiere Aufgaben, getroffene Entscheidungen und wichtige Erkenntnisse aus dem Gespräch.';

  @override
  String get pleaseEnterAppPrompt => 'Bitte gib einen Prompt für deine App ein';

  @override
  String get promptMustBeAtLeast10Characters => 'Der Prompt muss mindestens 10 Zeichen haben';

  @override
  String get anyoneCanDiscoverTemplate => 'Jeder kann deine Vorlage entdecken';

  @override
  String get onlyYouCanUseTemplate => 'Nur du kannst diese Vorlage verwenden';

  @override
  String get generatingDescription => 'Beschreibung wird generiert…';

  @override
  String get creatingAppIcon => 'App-Symbol wird erstellt…';

  @override
  String get installingApp => 'App wird installiert…';

  @override
  String get appCreatedAndInstalled => 'App erstellt und installiert!';

  @override
  String get appCreatedSuccessfully => 'App erfolgreich erstellt!';

  @override
  String get failedToCreateApp => 'App konnte nicht erstellt werden. Bitte versuche es erneut.';

  @override
  String get addAppSelectCoreCapability => 'Bitte wähle eine weitere Kernfähigkeit für deine App aus, um fortzufahren';

  @override
  String get addAppSelectPaymentPlan => 'Bitte wähle ein Zahlungsmodell und gib einen Preis für deine App ein';

  @override
  String get addAppSelectCapability => 'Bitte wähle mindestens eine Fähigkeit für deine App aus';

  @override
  String get addAppSelectLogo => 'Bitte wähle ein Logo für deine App aus';

  @override
  String get addAppEnterChatPrompt => 'Bitte gib einen Chat-Prompt für deine App ein';

  @override
  String get addAppEnterConversationPrompt => 'Bitte gib einen Gesprächs-Prompt für deine App ein';

  @override
  String get addAppSelectTriggerEvent => 'Bitte wähle ein Auslöseereignis für deine App aus';

  @override
  String get addAppEnterWebhookUrl => 'Bitte gib eine Webhook-URL für deine App ein';

  @override
  String get addAppSelectCategory => 'Bitte wähle eine Kategorie für deine App aus';

  @override
  String get addAppFillRequiredFields => 'Bitte fülle alle erforderlichen Felder korrekt aus';

  @override
  String get addAppUpdatedSuccess => 'App erfolgreich aktualisiert 🚀';

  @override
  String get addAppUpdateFailed => 'App-Aktualisierung fehlgeschlagen. Bitte versuche es später erneut';

  @override
  String get addAppSubmittedSuccess => 'App erfolgreich eingereicht 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Fehler beim Öffnen der Dateiauswahl: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Fehler bei der Bildauswahl: $error';
  }

  @override
  String get addAppPhotosPermissionDenied =>
      'Kein Zugriff auf Fotos. Bitte erlaube den Zugriff, um ein Bild auszuwählen';

  @override
  String get addAppErrorSelectingImageRetry => 'Fehler bei der Bildauswahl. Bitte versuche es erneut.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Fehler bei der Miniaturbildauswahl: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Fehler bei der Miniaturbildauswahl. Bitte versuche es erneut.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Andere Fähigkeiten können nicht mit Persona ausgewählt werden';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona kann nicht mit anderen Fähigkeiten ausgewählt werden';

  @override
  String get paymentFailedToFetchCountries =>
      'Unterstützte Länder konnten nicht abgerufen werden. Bitte versuche es später erneut.';

  @override
  String get paymentFailedToSetDefault =>
      'Standard-Zahlungsmethode konnte nicht festgelegt werden. Bitte versuche es später erneut.';

  @override
  String get paymentFailedToSavePaypal =>
      'PayPal-Details konnten nicht gespeichert werden. Bitte versuche es später erneut.';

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
  String get paymentStatusConnected => 'Verbunden';

  @override
  String get paymentStatusNotConnected => 'Nicht verbunden';

  @override
  String get paymentAppCost => 'App-Preis';

  @override
  String get paymentEnterValidAmount => 'Bitte gib einen gültigen Betrag ein';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Bitte gib einen Betrag größer als 0 ein';

  @override
  String get paymentPlan => 'Zahlungsmodell';

  @override
  String get paymentNoneSelected => 'Keine Auswahl';

  @override
  String get aiGenPleaseEnterDescription => 'Bitte gib eine Beschreibung für deine App ein';

  @override
  String get aiGenCreatingAppIcon => 'App-Symbol wird erstellt…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Ein Fehler ist aufgetreten: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'App erfolgreich erstellt!';

  @override
  String get aiGenFailedToCreateApp => 'App konnte nicht erstellt werden';

  @override
  String get aiGenErrorWhileCreatingApp => 'Beim Erstellen der App ist ein Fehler aufgetreten';

  @override
  String get aiGenFailedToGenerateApp => 'App konnte nicht generiert werden. Bitte versuche es erneut.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Symbol konnte nicht neu generiert werden';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Bitte generiere zuerst eine App';

  @override
  String get nextButton => 'Weiter';

  @override
  String get connectOmiDevice => 'Omi-Gerät verbinden';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Dein $title-Plan wird nach deinem aktuellen Abrechnungszeitraum aktiviert';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Upgrade geplant! Dein Monatsplan läuft bis zum Ende deines Abrechnungszeitraums weiter und wechselt dann automatisch zum Jahresplan.';

  @override
  String get couldNotSchedulePlanChange => 'Die Planänderung konnte nicht geplant werden. Bitte versuche es erneut.';

  @override
  String get subscriptionReactivatedDefault => 'Dein Abonnement wurde reaktiviert.';

  @override
  String get subscriptionSuccessfulCharged => 'Abonnement erfolgreich belastet';

  @override
  String get couldNotProcessSubscription => 'Das Abonnement konnte nicht verarbeitet werden. Bitte versuche es erneut.';

  @override
  String get couldNotLaunchUpgradePage => 'Die Upgrade-Seite konnte nicht geöffnet werden. Bitte versuche es erneut.';

  @override
  String get transcriptionJsonPlaceholder => 'Füge hier deine JSON-Konfiguration ein…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Fehler beim Öffnen der Dateiauswahl: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Fehler: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Gespräche erfolgreich zusammengeführt';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count Gespräche wurden erfolgreich zusammengeführt';
  }

  @override
  String get actionItemReminderTitle => 'Omi-Erinnerung';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName getrennt';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Bitte erneut verbinden, um Ihr $deviceName weiter zu verwenden.';
  }

  @override
  String get onboardingSignIn => 'Anmelden';

  @override
  String get onboardingYourName => 'Dein Name';

  @override
  String get onboardingLanguage => 'Sprache';

  @override
  String get onboardingPermissions => 'Berechtigungen';

  @override
  String get onboardingComplete => 'Fertig';

  @override
  String get onboardingWelcomeToOmi => 'Willkommen bei Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Erzähl uns von dir';

  @override
  String get onboardingYoureAllSet => 'Du bist startklar';

  @override
  String get searchTranscriptOrSummary => 'Transkript oder Zusammenfassung durchsuchen';

  @override
  String get appNotAvailable => 'Hoppla! Die App, die du suchst, ist anscheinend nicht verfügbar.';

  @override
  String get failedToConnectTodoist => 'Verbindung zu Todoist fehlgeschlagen';

  @override
  String get failedToConnectAsana => 'Verbindung zu Asana fehlgeschlagen';

  @override
  String get failedToConnectGoogleTasks => 'Verbindung zu Google Tasks fehlgeschlagen';

  @override
  String get failedToConnectClickUp => 'Verbindung zu ClickUp fehlgeschlagen';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Verbindung zu $serviceName fehlgeschlagen: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Erfolgreich mit Todoist verbunden!';

  @override
  String get failedToConnectTodoistRetry => 'Verbindung zu Todoist fehlgeschlagen. Bitte versuche es erneut.';

  @override
  String get successfullyConnectedAsana => 'Erfolgreich mit Asana verbunden!';

  @override
  String get failedToConnectAsanaRetry => 'Verbindung zu Asana fehlgeschlagen. Bitte versuche es erneut.';

  @override
  String get successfullyConnectedGoogleTasks => 'Erfolgreich mit Google Tasks verbunden!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Verbindung zu Google Tasks fehlgeschlagen. Bitte versuche es erneut.';

  @override
  String get successfullyConnectedClickUp => 'Erfolgreich mit ClickUp verbunden!';

  @override
  String get failedToConnectClickUpRetry => 'Verbindung zu ClickUp fehlgeschlagen. Bitte versuche es erneut.';

  @override
  String get successfullyConnectedNotion => 'Erfolgreich mit Notion verbunden!';

  @override
  String get failedToRefreshNotionStatus => 'Notion-Verbindungsstatus konnte nicht aktualisiert werden.';

  @override
  String get successfullyConnectedGoogle => 'Erfolgreich mit Google verbunden!';

  @override
  String get failedToRefreshGoogleStatus => 'Google-Verbindungsstatus konnte nicht aktualisiert werden.';

  @override
  String get successfullyConnectedWhoop => 'Erfolgreich mit Whoop verbunden!';

  @override
  String get failedToRefreshWhoopStatus => 'Whoop-Verbindungsstatus konnte nicht aktualisiert werden.';

  @override
  String get successfullyConnectedGitHub => 'Erfolgreich mit GitHub verbunden!';

  @override
  String get failedToRefreshGitHubStatus => 'GitHub-Verbindungsstatus konnte nicht aktualisiert werden.';

  @override
  String get authFailedToSignInWithGoogle => 'Anmeldung mit Google fehlgeschlagen, bitte versuche es erneut.';

  @override
  String get authenticationFailed => 'Authentifizierung fehlgeschlagen. Bitte versuche es erneut.';

  @override
  String get authFailedToSignInWithApple => 'Anmeldung mit Apple fehlgeschlagen, bitte versuche es erneut.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Die Anmeldung mit Apple hat nicht geklappt. Versuche es erneut oder fahre mit Google fort.';

  @override
  String get authFailedToRetrieveToken => 'Firebase-Token konnte nicht abgerufen werden, bitte versuche es erneut.';

  @override
  String get authUnexpectedErrorFirebase =>
      'Unerwarteter Fehler bei der Anmeldung, Firebase-Fehler, bitte versuche es erneut.';

  @override
  String get authUnexpectedError => 'Unerwarteter Fehler bei der Anmeldung, bitte versuche es erneut';

  @override
  String get accountSignInMethods => 'Anmeldemethoden';

  @override
  String get accountAddSignInMethod => 'Anmeldemethode hinzufügen';

  @override
  String get accountAddSignInMethodDetails =>
      'Füge eine Anmeldemethode für dieses Omi-Konto hinzu. Dein Plan, deine Aufnahmen und deine Integrationen bleiben bei diesem Konto.';

  @override
  String get accountSignInConflictTitle => 'Diese Anmeldemethode ist mit einem anderen Konto verknüpft';

  @override
  String get accountSignInConflictDetails =>
      'Du bist weiterhin bei diesem Konto angemeldet. Jedes Omi-Konto behält seinen Plan, seine Aufnahmen und seine Integrationen.';

  @override
  String get accountSignInMethodAdded => 'Anmeldemethode hinzugefügt';

  @override
  String get authFailedToLinkGoogle => 'Verknüpfung mit Google fehlgeschlagen, bitte versuche es erneut.';

  @override
  String get authFailedToLinkApple => 'Verknüpfung mit Apple fehlgeschlagen, bitte versuche es erneut.';

  @override
  String get onboardingBluetoothRequired => 'Die Bluetooth-Berechtigung ist erforderlich, um dein Gerät zu verbinden.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Bluetooth-Berechtigung verweigert. Bitte erteilen Sie die Berechtigung in den Systemeinstellungen.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Bluetooth-Berechtigungsstatus: $status. Bitte überprüfen Sie die Systemeinstellungen.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Bluetooth-Berechtigung konnte nicht überprüft werden: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Benachrichtigungsberechtigung verweigert. Bitte erteilen Sie die Berechtigung in den Systemeinstellungen.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Benachrichtigungsberechtigung verweigert. Bitte erteilen Sie die Berechtigung in Systemeinstellungen > Mitteilungen.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Benachrichtigungsberechtigungsstatus: $status. Bitte überprüfen Sie die Systemeinstellungen.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Benachrichtigungsberechtigung konnte nicht überprüft werden: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Bitte erteilen Sie die Standortberechtigung in Einstellungen > Datenschutz & Sicherheit > Ortungsdienste';

  @override
  String get onboardingMicrophoneRequired => 'Mikrofonberechtigung ist für die Aufnahme erforderlich.';

  @override
  String get onboardingMicrophoneDenied =>
      'Mikrofonberechtigung verweigert. Bitte erteilen Sie die Berechtigung in Systemeinstellungen > Datenschutz & Sicherheit > Mikrofon.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Mikrofonberechtigungsstatus: $status. Bitte überprüfen Sie die Systemeinstellungen.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Mikrofonberechtigung konnte nicht überprüft werden: $error';
  }

  @override
  String get onboardingScreenCaptureRequired =>
      'Bildschirmaufnahme-Berechtigung ist für die Systemtonaufnahme erforderlich.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Bildschirmaufnahme-Berechtigung verweigert. Bitte erteilen Sie die Berechtigung in Systemeinstellungen > Datenschutz & Sicherheit > Bildschirmaufnahme.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Bildschirmaufnahme-Berechtigungsstatus: $status. Bitte überprüfen Sie die Systemeinstellungen.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Bildschirmaufnahme-Berechtigung konnte nicht überprüft werden: $error';
  }

  @override
  String get onboardingAccessibilityRequired =>
      'Bedienungshilfen-Berechtigung ist erforderlich, um Browser-Meetings zu erkennen.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Bedienungshilfen-Berechtigungsstatus: $status. Bitte überprüfen Sie die Systemeinstellungen.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Bedienungshilfen-Berechtigung konnte nicht überprüft werden: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Kameraaufnahme ist auf dieser Plattform nicht verfügbar';

  @override
  String get msgCameraPermissionDenied => 'Kameraberechtigung verweigert. Bitte erlaube den Zugriff auf die Kamera';

  @override
  String msgCameraAccessError(String error) {
    return 'Fehler beim Zugriff auf die Kamera: $error';
  }

  @override
  String get msgPhotoError => 'Fehler beim Aufnehmen des Fotos. Bitte versuche es erneut.';

  @override
  String get msgMaxImagesLimit => 'Du kannst nur bis zu 4 Bilder auswählen';

  @override
  String msgFilePickerError(String error) {
    return 'Fehler beim Öffnen der Dateiauswahl: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Fehler beim Auswählen von Bildern: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Fotos-Berechtigung verweigert. Bitte erlaube den Zugriff auf Fotos, um Bilder auszuwählen';

  @override
  String get msgSelectImagesGenericError => 'Fehler beim Auswählen von Bildern. Bitte versuche es erneut.';

  @override
  String get msgMaxFilesLimit => 'Du kannst nur bis zu 4 Dateien auswählen';

  @override
  String msgSelectFilesError(String error) {
    return 'Fehler beim Auswählen von Dateien: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Fehler beim Auswählen von Dateien. Bitte versuche es erneut.';

  @override
  String get msgUploadFileFailed => 'Datei-Upload fehlgeschlagen, bitte versuche es später erneut';

  @override
  String get msgReadingMemories => 'Lese deine Erinnerungen…';

  @override
  String get msgLearningMemories => 'Lerne aus deinen Erinnerungen…';

  @override
  String get msgUploadAttachedFileFailed => 'Hochladen der angehängten Datei fehlgeschlagen.';

  @override
  String captureRecordingError(String error) {
    return 'Bei der Aufnahme ist ein Fehler aufgetreten: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Aufnahme gestoppt: $reason. Möglicherweise müssen Sie externe Bildschirme erneut anschließen oder die Aufnahme neu starten.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Mikrofonberechtigung erforderlich';

  @override
  String get captureMicrophonePermissionInSystemPreferences =>
      'Mikrofonberechtigung in den Systemeinstellungen erteilen';

  @override
  String get captureScreenRecordingPermissionRequired => 'Bildschirmaufnahme-Berechtigung erforderlich';

  @override
  String get captureDisplayDetectionFailed => 'Bildschirmerkennung fehlgeschlagen. Aufnahme gestoppt.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Ungültige Webhook-URL für Audio-Bytes';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Ungültige Webhook-URL für Echtzeit-Transkripte';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Ungültige Webhook-URL für erstellte Gespräche';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Ungültige Webhook-URL für Tageszusammenfassung';

  @override
  String get devModeSettingsSaved => 'Einstellungen gespeichert!';

  @override
  String get voiceFailedToTranscribe => 'Audiotranskription fehlgeschlagen';

  @override
  String get pdfTranscriptExport => 'Transkript-Export';

  @override
  String get pdfConversationExport => 'Gesprächs-Export';

  @override
  String pdfTitleLabel(String title) {
    return 'Titel: $title';
  }

  @override
  String get conversationNewIndicator => 'Neu';

  @override
  String conversationPhotosCount(int count) {
    return '$count Fotos';
  }

  @override
  String get mergingStatus => 'Zusammenführen…';

  @override
  String timeSecsSingular(int count) {
    return '$count Sek';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count Sek';
  }

  @override
  String timeMinSingular(int count) {
    return '$count Min';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count Min';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins Min $secs Sek';
  }

  @override
  String timeHourSingular(int count) {
    return '$count Stunde';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count Stunden';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours Std. $mins Min.';
  }

  @override
  String timeDaySingular(int count) {
    return '$count Tag';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count Tage';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days T. $hours Std.';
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
  String get moveToFolder => 'In Ordner verschieben';

  @override
  String get noFoldersAvailable => 'Keine Ordner verfügbar';

  @override
  String get newFolder => 'Neuer Ordner';

  @override
  String get color => 'Farbe';

  @override
  String get waitingForDevice => 'Warte auf Gerät…';

  @override
  String get saySomething => 'Sag etwas…';

  @override
  String get initialisingSystemAudio => 'Initialisiere Systemaudio';

  @override
  String get stopRecording => 'Aufnahme stoppen';

  @override
  String get continueRecording => 'Aufnahme fortsetzen';

  @override
  String get initialisingRecorder => 'Initialisiere Aufnahmegerät';

  @override
  String get pauseRecording => 'Aufnahme pausieren';

  @override
  String get resumeRecording => 'Aufnahme fortsetzen';

  @override
  String get noDailyRecapsYet => 'Noch keine täglichen Zusammenfassungen';

  @override
  String get dailyRecapsDescription => 'Deine täglichen Zusammenfassungen erscheinen hier, sobald sie erstellt wurden';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Große Zeitlücke erkannt ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Große Zeitlücken erkannt ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health ist auf diesem Gerät nicht verfügbar';

  @override
  String get downloadAudio => 'Audio herunterladen';

  @override
  String get audioDownloadSuccess => 'Audio erfolgreich heruntergeladen';

  @override
  String get audioDownloadFailed => 'Audio-Download fehlgeschlagen';

  @override
  String get downloadingAudio => 'Lade Audio herunter…';

  @override
  String get shareAudio => 'Audio teilen';

  @override
  String get preparingAudio => 'Bereite Audio vor';

  @override
  String get gettingAudioFiles => 'Hole Audiodateien…';

  @override
  String get downloadingAudioProgress => 'Lade Audio herunter';

  @override
  String get processingAudio => 'Verarbeite Audio';

  @override
  String get combiningAudioFiles => 'Kombiniere Audiodateien…';

  @override
  String get audioReady => 'Audio bereit';

  @override
  String get openingShareSheet => 'Öffne Freigabeblatt…';

  @override
  String get audioShareFailed => 'Teilen fehlgeschlagen';

  @override
  String get dailyRecaps => 'Tägliche Zusammenfassungen';

  @override
  String get removeFilter => 'Filter entfernen';

  @override
  String get categoryConversationAnalysis => 'Gesprächsanalyse';

  @override
  String get categoryHealth => 'Gesundheit';

  @override
  String get categoryEducation => 'Bildung';

  @override
  String get categoryCommunication => 'Kommunikation';

  @override
  String get categoryEmotionalSupport => 'Emotionale Unterstützung';

  @override
  String get categoryProductivity => 'Produktivität';

  @override
  String get categoryEntertainment => 'Unterhaltung';

  @override
  String get categoryFinancial => 'Finanzen';

  @override
  String get categoryTravel => 'Reisen';

  @override
  String get categorySafety => 'Sicherheit';

  @override
  String get categoryShopping => 'Einkaufen';

  @override
  String get categorySocial => 'Soziales';

  @override
  String get categoryNews => 'Nachrichten';

  @override
  String get categoryUtilities => 'Werkzeuge';

  @override
  String get categoryOther => 'Sonstiges';

  @override
  String get capabilityChat => 'Chat';

  @override
  String get capabilityConversations => 'Gespräche';

  @override
  String get capabilityExternalIntegration => 'Externe Integration';

  @override
  String get capabilityNotification => 'Intelligente Benachrichtigungen';

  @override
  String get triggerAudioBytes => 'Audio-Bytes';

  @override
  String get triggerConversationCreation => 'Gesprächserstellung';

  @override
  String get triggerTranscriptProcessed => 'Transkript verarbeitet';

  @override
  String get actionCreateConversations => 'Gespräche erstellen';

  @override
  String get actionCreateMemories => 'Erinnerungen erstellen';

  @override
  String get actionReadConversations => 'Gespräche lesen';

  @override
  String get actionReadMemories => 'Erinnerungen lesen';

  @override
  String get actionReadTasks => 'Aufgaben lesen';

  @override
  String get scopeUserName => 'Benutzername';

  @override
  String get scopeUserFacts => 'Benutzerfakten';

  @override
  String get scopeUserConversations => 'Benutzergespräche';

  @override
  String get scopeUserChat => 'Benutzer-Chat';

  @override
  String get capabilitySummary => 'Zusammenfassung';

  @override
  String get capabilityFeatured => 'Empfohlen';

  @override
  String get capabilityTasks => 'Aufgaben';

  @override
  String get capabilityIntegrations => 'Integrationen';

  @override
  String get categoryProductivityLifestyle => 'Produktivität & Lebensstil';

  @override
  String get categorySocialEntertainment => 'Soziales & Unterhaltung';

  @override
  String get categoryProductivityTools => 'Produktivitätswerkzeuge';

  @override
  String get categoryPersonalWellness => 'Persönliches & Lifestyle';

  @override
  String get rating => 'Bewertung';

  @override
  String get categories => 'Kategorien';

  @override
  String get sortBy => 'Sortieren';

  @override
  String get highestRating => 'Höchste Bewertung';

  @override
  String get lowestRating => 'Niedrigste Bewertung';

  @override
  String get resetFilters => 'Filter zurücksetzen';

  @override
  String get applyFilters => 'Filter anwenden';

  @override
  String get mostInstalls => 'Meiste Installationen';

  @override
  String get couldNotOpenUrl => 'Die URL konnte nicht geöffnet werden. Bitte versuche es erneut.';

  @override
  String get newTask => 'Neue Aufgabe';

  @override
  String get viewAll => 'Alle anzeigen';

  @override
  String get expand => 'Erweitern';

  @override
  String get addTask => 'Aufgabe hinzufügen';

  @override
  String get addMcpServer => 'MCP-Server hinzufügen';

  @override
  String get connectExternalAiTools => 'Externe KI-Tools verbinden';

  @override
  String get mcpServerUrl => 'MCP-Server-URL';

  @override
  String mcpServerConnected(int count) {
    return '$count Tools erfolgreich verbunden';
  }

  @override
  String get mcpSignInNeeded => 'Für diese Verbindung ist eine neue Anmeldung nötig.';

  @override
  String get mcpConnectionFailed => 'Verbindung zum MCP-Server fehlgeschlagen';

  @override
  String get authorizingMcpServer => 'Autorisierung…';

  @override
  String get whereDidYouHearAboutOmi => 'Wie hast du uns gefunden?';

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
  String get friendWordOfMouth => 'Freund';

  @override
  String get otherSource => 'Sonstiges';

  @override
  String get pleaseSpecify => 'Bitte angeben';

  @override
  String get event => 'Veranstaltung';

  @override
  String get coworker => 'Kollege';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google-Suche';

  @override
  String get audioPlaybackUnavailable => 'Audiodatei ist nicht zur Wiedergabe verfügbar';

  @override
  String get audioPlaybackFailed =>
      'Audio kann nicht abgespielt werden. Die Datei ist möglicherweise beschädigt oder fehlt.';

  @override
  String get connectionGuide => 'Verbindungsanleitung';

  @override
  String get iveDoneThis => 'Erledigt';

  @override
  String get pairNewDevice => 'Neues Gerät koppeln';

  @override
  String get dontSeeYourDevice => 'Gerät nicht sichtbar?';

  @override
  String get reportAnIssue => 'Problem melden';

  @override
  String get pairingTitleOmi => 'Omi einschalten';

  @override
  String get pairingDescOmi =>
      'Drücke die Taste, bis Omi vibriert. Ein rotes Licht bedeutet, dass das Gerät eingeschaltet und bereit zum Koppeln ist.';

  @override
  String get pairingTitleOmiDevkit => 'Omi DevKit in den Kopplungsmodus versetzen';

  @override
  String get pairingDescOmiDevkit => 'Drücke die Taste einmal zum Einschalten. Die LED blinkt lila im Kopplungsmodus.';

  @override
  String get pairingTitleOmiGlass => 'Omi Glass einschalten';

  @override
  String get pairingDescOmiGlass => 'Halte zum Einschalten die Seitentaste 3 Sekunden lang gedrückt.';

  @override
  String get pairingTitlePlaudNote => 'Plaud Note in den Kopplungsmodus versetzen';

  @override
  String get pairingDescPlaudNote =>
      'Halte die Seitentaste 2 Sekunden gedrückt. Die rote LED blinkt, wenn das Gerät kopplungsbereit ist.';

  @override
  String get pairingTitleBee => 'Bee in den Kopplungsmodus versetzen';

  @override
  String get pairingDescBee => 'Drücke die Taste 5 Mal hintereinander. Das Licht blinkt dann blau und grün.';

  @override
  String get pairingTitleLimitless => 'Limitless in den Kopplungsmodus versetzen';

  @override
  String get pairingDescLimitless =>
      'Sobald ein Licht leuchtet, drücke einmal kurz und halte dann gedrückt, bis das Gerät rosa leuchtet. Dann loslassen.';

  @override
  String get pairingTitleFriendPendant => 'Friend Pendant in den Kopplungsmodus versetzen';

  @override
  String get pairingDescFriendPendant =>
      'Drücke die Taste am Anhänger, um ihn einzuschalten. Er wechselt automatisch in den Kopplungsmodus.';

  @override
  String get pairingTitleFieldy => 'Fieldy in den Kopplungsmodus versetzen';

  @override
  String get pairingDescFieldy => 'Halte das Gerät gedrückt, bis das Licht erscheint, um es einzuschalten.';

  @override
  String get pairingTitleAppleWatch => 'Apple Watch verbinden';

  @override
  String get pairingDescAppleWatch =>
      'Installiere und öffne die Omi-App auf deiner Apple Watch und tippe dann in der App auf „Verbinden“.';

  @override
  String get pairingTitleNeoOne => 'Neo One in den Kopplungsmodus versetzen';

  @override
  String get pairingDescNeoOne =>
      'Halte die Ein-/Aus-Taste gedrückt, bis die LED blinkt. Danach kann das Gerät gefunden werden.';

  @override
  String get downloadingFromDevice => 'Wird vom Gerät heruntergeladen';

  @override
  String get reconnectingToInternet => 'Verbindung zum Internet wird wiederhergestellt…';

  @override
  String uploadingToCloud(int current, int total) {
    return '$current von $total wird hochgeladen';
  }

  @override
  String get processingOnServer => 'Verarbeitung auf dem Server…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Verarbeitung… $current/$total Segmente';
  }

  @override
  String get processedStatus => 'Verarbeitet';

  @override
  String get corruptedStatus => 'Beschädigt';

  @override
  String nPending(int count) {
    return '$count ausstehend';
  }

  @override
  String nProcessed(int count) {
    return '$count verarbeitet';
  }

  @override
  String get synced => 'Synchronisiert';

  @override
  String get noPendingRecordings => 'Keine ausstehenden Aufnahmen';

  @override
  String get noProcessedRecordings => 'Noch keine verarbeiteten Aufnahmen';

  @override
  String get pending => 'Ausstehend';

  @override
  String whatsNewInVersion(String version) {
    return 'Neuigkeiten in $version';
  }

  @override
  String get addToYourTaskList => 'Zur Aufgabenliste hinzufügen?';

  @override
  String get failedToCreateShareLink => 'Freigabelink konnte nicht erstellt werden';

  @override
  String get deleteGoal => 'Ziel löschen';

  @override
  String get deviceUpToDate => 'Dein Gerät ist auf dem neuesten Stand';

  @override
  String get wifiConfiguration => 'WLAN-Konfiguration';

  @override
  String get wifiConfigurationSubtitle =>
      'Gib deine WLAN-Zugangsdaten ein, damit das Gerät die Firmware herunterladen kann.';

  @override
  String get networkNameSsid => 'Netzwerkname (SSID)';

  @override
  String get enterWifiNetworkName => 'WLAN-Netzwerknamen eingeben';

  @override
  String get enterWifiPassword => 'WLAN-Passwort eingeben';

  @override
  String get appIconLabel => 'App-Symbol';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Das weiß ich über dich';

  @override
  String get onboardingWhatIKnowAboutYouDescription =>
      'Diese Karte wird aktualisiert, wenn Omi aus Ihren Gesprächen lernt.';

  @override
  String get apiEnvironment => 'API-Umgebung';

  @override
  String get production => 'Produktion';

  @override
  String get staging => 'Testumgebung';

  @override
  String get switchRequiresRestart => 'Wechsel erfordert Neustart der App';

  @override
  String get switchApiConfirmTitle => 'API-Umgebung wechseln';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Zu $environment wechseln? Sie müssen die App schließen und erneut öffnen, damit die Änderungen wirksam werden.';
  }

  @override
  String get switchAndRestart => 'Wechseln';

  @override
  String get stagingDisclaimer =>
      'Die Testumgebung kann instabil sein, inkonsistente Leistung aufweisen und Daten können verloren gehen. Nur zum Testen.';

  @override
  String get apiEnvSavedRestartRequired =>
      'Gespeichert. Schließen und öffnen Sie die App erneut, um die Änderungen anzuwenden.';

  @override
  String get shared => 'Geteilt';

  @override
  String get onlyYouCanSeeConversation => 'Nur du kannst dieses Gespräch sehen';

  @override
  String get anyoneWithLinkCanView => 'Für alle mit dem Link sichtbar';

  @override
  String get tasksCleanTodayTitle => 'Heutige Aufgaben bereinigen?';

  @override
  String get tasksCleanTodayMessage => 'Dadurch werden nur Fristen entfernt';

  @override
  String get tasksOverdue => 'Überfällig';

  @override
  String get phoneCallsWithOmi => 'Telefonate mit Omi';

  @override
  String get phoneCallsSubtitle => 'Telefonieren mit Echtzeit-Transkription';

  @override
  String get phoneSetupStep1Title => 'Verifiziere deine Telefonnummer';

  @override
  String get phoneSetupStep1Subtitle => 'Wir rufen dich an, um die Nummer zu bestätigen';

  @override
  String get phoneSetupStep2Title => 'Gib einen Verifizierungscode ein';

  @override
  String get phoneSetupStep2Subtitle => 'Ein kurzer Code, den du beim Anruf eintippst';

  @override
  String get phoneSetupStep3Title => 'Ruf deine Kontakte an';

  @override
  String get phoneSetupStep3Subtitle => 'Mit integrierter Live-Transkription';

  @override
  String get phoneGetStarted => 'Loslegen';

  @override
  String get callRecordingConsentDisclaimer =>
      'Anrufaufzeichnung kann in Ihrer Gerichtsbarkeit eine Einwilligung erfordern';

  @override
  String get enterYourNumber => 'Gib deine Nummer ein';

  @override
  String get phoneNumberCallerIdHint => 'Nach der Verifizierung wird diese Nummer bei deinen Anrufen angezeigt';

  @override
  String get phoneNumberHint => 'Telefonnummer';

  @override
  String get failedToStartVerification => 'Verifizierung konnte nicht gestartet werden';

  @override
  String get phoneContinue => 'Weiter';

  @override
  String get verifyYourNumber => 'Verifiziere deine Nummer';

  @override
  String get answerTheCallFrom => 'Nimm den Anruf an von';

  @override
  String get onTheCallEnterThisCode => 'Gib diesen Code während des Anrufs ein';

  @override
  String get followTheVoiceInstructions => 'Folge den Sprachanweisungen';

  @override
  String get statusCalling => 'Wir rufen an…';

  @override
  String get statusCallInProgress => 'Anruf aktiv';

  @override
  String get statusVerifiedLabel => 'Verifiziert';

  @override
  String get statusCallMissed => 'Anruf verpasst';

  @override
  String get statusTimedOut => 'Zeit abgelaufen';

  @override
  String get phoneTryAgain => 'Erneut versuchen';

  @override
  String get phonePageTitle => 'Telefon';

  @override
  String get phoneContactsTab => 'Kontakte';

  @override
  String get phoneKeypadTab => 'Tastenfeld';

  @override
  String get grantContactsAccess => 'Zugriff auf deine Kontakte erlauben';

  @override
  String get phoneAllow => 'Erlauben';

  @override
  String get phoneSearchHint => 'Suchen';

  @override
  String get phoneNoContactsFound => 'Keine Kontakte gefunden';

  @override
  String get phoneEnterNumber => 'Nummer eingeben';

  @override
  String get failedToStartCall => 'Anruf konnte nicht gestartet werden';

  @override
  String get callStateConnecting => 'Verbinden…';

  @override
  String get callStateRinging => 'Klingelt…';

  @override
  String get callStateEnded => 'Anruf beendet';

  @override
  String get callStateFailed => 'Anruf fehlgeschlagen';

  @override
  String get transcriptPlaceholder => 'Das Transkript erscheint hier…';

  @override
  String get phoneUnmute => 'Stummschaltung aufheben';

  @override
  String get phoneMute => 'Stumm';

  @override
  String get phoneSpeaker => 'Lautsprecher';

  @override
  String get phoneEndCall => 'Beenden';

  @override
  String get phoneCallSettingsTitle => 'Anrufeinstellungen';

  @override
  String get showPhoneCallButtonTitle => 'Anruf-Schaltfläche anzeigen';

  @override
  String get showPhoneCallButtonDesc => 'Anruf-Schaltfläche auf dem Startbildschirm anzeigen';

  @override
  String get yourVerifiedNumbers => 'Deine verifizierten Nummern';

  @override
  String get verifiedNumbersDescription => 'Wenn du jemanden anrufst, wird diese Nummer angezeigt';

  @override
  String get noVerifiedNumbers => 'Keine verifizierten Nummern';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return '$phoneNumber löschen?';
  }

  @override
  String get deletePhoneNumberWarning => 'Du musst die Nummer erneut verifizieren, um zu telefonieren';

  @override
  String get phoneDeleteButton => 'Löschen';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Vor $minutes Min. verifiziert';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Vor $hours Std. verifiziert';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Vor $days T. verifiziert';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Verifiziert am $date';
  }

  @override
  String get verifiedFallback => 'Verifiziert';

  @override
  String get callAlreadyInProgress => 'Ein Anruf ist bereits aktiv';

  @override
  String get failedToGetCallToken => 'Token konnte nicht abgerufen werden. Verifizieren Sie zuerst Ihre Nummer.';

  @override
  String get failedToInitializeCallService => 'Anrufdienst konnte nicht initialisiert werden';

  @override
  String get speakerLabelYou => 'Sie';

  @override
  String get speakerLabelUnknown => 'Unbekannt';

  @override
  String get showDailyScoreOnHomepage => 'Tagespunktzahl auf der Startseite anzeigen';

  @override
  String get showTasksOnHomepage => 'Aufgaben auf der Startseite anzeigen';

  @override
  String get phoneCallsUnlimitedOnly => 'Telefonanrufe über Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Telefoniere über Omi und erhalte Echtzeit-Transkription, automatische Zusammenfassungen und mehr.';

  @override
  String get phoneCallsUpsellFeature1 => 'Echtzeit-Transkription jedes Anrufs';

  @override
  String get phoneCallsUpsellFeature2 => 'Automatische Anrufzusammenfassungen und Aufgaben';

  @override
  String get phoneCallsUpsellFeature3 => 'Empfänger sehen deine echte Nummer, keine zufällige';

  @override
  String get phoneCallsUpgradeButton => 'Auf Unlimited upgraden';

  @override
  String get phoneCallsMaybeLater => 'Vielleicht später';

  @override
  String get deleteSynced => 'Synchronisierte löschen';

  @override
  String get deletePending => 'Ausstehende löschen';

  @override
  String get deleteAll => 'Alle löschen';

  @override
  String nFiles(int count) {
    return '$count Aufnahmen';
  }

  @override
  String get manageStorage => 'Speicher verwalten';

  @override
  String get phoneKeypad => 'Tastenfeld';

  @override
  String get phoneHideKeypad => 'Tastenfeld ausblenden';

  @override
  String get fairUsePolicy => 'Faire Nutzung';

  @override
  String get fairUseLoadError => 'Der Status der fairen Nutzung konnte nicht geladen werden. Bitte versuche es erneut.';

  @override
  String get fairUseStatusNormal => 'Ihre Nutzung liegt im normalen Bereich.';

  @override
  String get fairUseStageNormal => 'Normal';

  @override
  String get fairUseStageWarning => 'Warnung';

  @override
  String get fairUseStageThrottle => 'Gedrosselt';

  @override
  String get fairUseStageRestrict => 'Eingeschränkt';

  @override
  String get fairUseSpeechUsage => 'Gesprochene Zeit';

  @override
  String get fairUseToday => 'Heute';

  @override
  String get fairUse3Day => 'Letzte 3 Tage';

  @override
  String get fairUseWeekly => 'Letzte 7 Tage';

  @override
  String get fairUseAboutTitle => 'Über faire Nutzung';

  @override
  String get fairUseAboutBody =>
      'Omi ist für persönliche Gespräche, Meetings und Live-Interaktionen gemacht. Die Nutzung wird an der Sprechzeit gemessen, nicht an der Verbindungszeit. Liegt deine Nutzung weit über dem normalen persönlichen Gebrauch, erhältst du zuerst eine Warnung. Anhaltend starke Nutzung kann die Transkription verlangsamen oder einschränken.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef kopiert';
  }

  @override
  String get fairUseDailyTranscription => 'Tägliche Transkription';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '${used}m / ${limit}m';
  }

  @override
  String get fairUseBudgetExhausted => 'Tägliches Transkriptionslimit erreicht';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'Zurücksetzung $time';
  }

  @override
  String get transcriptionPaused => 'Aufnahme läuft, verbinde neu';

  @override
  String get transcriptionPausedReconnecting =>
      'Nimmt weiterhin auf — Verbindung zur Transkription wird wiederhergestellt…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Faire Nutzung: $status';
  }

  @override
  String get improveConnectionTitle => 'Verbindung verbessern';

  @override
  String get improveConnectionContent =>
      'Omi bleibt jetzt zuverlässiger mit deinem Gerät verbunden. Um das zu aktivieren, öffne die Seite „Geräteinformationen“, tippe auf „Gerät trennen“ und kopple dein Gerät dann erneut.';

  @override
  String get improveConnectionAction => 'Verstanden';

  @override
  String clockSkewWarning(int minutes) {
    return 'Die Uhr deines Geräts weicht um ~$minutes Min. ab. Überprüfe deine Datums- und Uhrzeiteinstellungen.';
  }

  @override
  String get omisStorage => 'Omis Speicher';

  @override
  String get phoneStorage => 'Telefonspeicher';

  @override
  String get cloudStorage => 'Cloud-Speicher';

  @override
  String get howSyncingWorks => 'So funktioniert die Synchronisierung';

  @override
  String get noSyncedRecordings => 'Noch keine synchronisierten Aufnahmen';

  @override
  String get recordingsSyncAutomatically => 'Aufnahmen werden automatisch synchronisiert — kein Handeln erforderlich.';

  @override
  String get filesDownloadedUploadedNextTime =>
      'Bereits heruntergeladene Dateien werden beim nächsten Mal hochgeladen.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Gespräche erstellt',
      one: '1 Gespräch erstellt',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Tippen zum Anzeigen';

  @override
  String get syncFailed => 'Synchronisierung fehlgeschlagen';

  @override
  String get keepSyncing => 'Weiter synchronisieren';

  @override
  String get cancelSyncQuestion => 'Synchronisierung abbrechen?';

  @override
  String get phoneStorageDesc =>
      'Wenn Omi sich wieder verbindet, werden Aufnahmen automatisch auf Ihr Telefon übertragen, bevor sie hochgeladen werden.';

  @override
  String get cloudStorageDesc =>
      'Nach dem Hochladen werden Ihre Aufnahmen verarbeitet und transkribiert. Gespräche sind innerhalb einer Minute verfügbar.';

  @override
  String get tipKeepPhoneNearby => 'Halten Sie Ihr Telefon in der Nähe für schnellere Synchronisierung';

  @override
  String get tipStableInternet => 'Stabiles Internet beschleunigt Cloud-Uploads';

  @override
  String get tipAutoSync => 'Aufnahmen werden automatisch synchronisiert';

  @override
  String get storageSection => 'Speicher';

  @override
  String get permissions => 'Berechtigungen';

  @override
  String get permissionEnabled => 'Aktiviert';

  @override
  String get permissionEnable => 'Aktivieren';

  @override
  String get permissionsPageDescription =>
      'Omi nutzt diese Berechtigungen, um sich mit deinem Gerät zu verbinden, Audio aufzunehmen, im Hintergrund zu laufen, Erinnerungen zu senden und festzuhalten, wo Gespräche stattgefunden haben.';

  @override
  String get permissionsRequiredDescription =>
      'Omi benötigt einige Berechtigungen, um richtig zu funktionieren. Bitte erteile sie, um fortzufahren.';

  @override
  String get permissionsSetupTitle => 'Hol dir das beste Erlebnis';

  @override
  String get permissionsChangeAnytime => 'Du kannst diese jederzeit unter Einstellungen > Berechtigungen ändern';

  @override
  String get location => 'Standort';

  @override
  String get microphone => 'Mikrofon';

  @override
  String get whyAreYouCanceling => 'Warum kündigst du?';

  @override
  String get cancelReasonSubtitle => 'Kannst du uns sagen, warum du gehst?';

  @override
  String get cancelReasonTooExpensive => 'Zu teuer';

  @override
  String get cancelReasonNotUsing => 'Nutze es nicht genug';

  @override
  String get cancelReasonMissingFeatures => 'Fehlende Funktionen';

  @override
  String get cancelReasonAudioQuality => 'Audio-/Transkriptionsqualität';

  @override
  String get cancelReasonBatteryDrain => 'Hoher Akkuverbrauch';

  @override
  String get cancelReasonFoundAlternative => 'Alternative gefunden';

  @override
  String get cancelReasonOther => 'Sonstiges';

  @override
  String get tellUsMore => 'Erzähl uns mehr (optional)';

  @override
  String get cancelReasonDetailHint => 'Wir schätzen jedes Feedback…';

  @override
  String get justAMoment => 'Einen Moment bitte';

  @override
  String get cancelConsequencesSubtitle =>
      'Schau dir am besten erst deine anderen Möglichkeiten an, bevor du kündigst.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Dein Plan bleibt bis zum $date aktiv. Danach wirst du auf die kostenlose Version mit eingeschränkten Funktionen umgestellt.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Deine kostenlose Testphase läuft bis zum $date. Bis dahin zahlst du nichts.';
  }

  @override
  String get keepMyTrial => 'Testphase behalten';

  @override
  String get ifYouCancel => 'Wenn du kündigst:';

  @override
  String get cancelConsequenceNoAccess =>
      'Die Cloud-Transkription ist auf die monatlichen Stunden des kostenlosen Plans begrenzt.';

  @override
  String get cancelConsequenceBattery =>
      'Nach deinen kostenlosen Cloud-Stunden kannst du auf einem unterstützten Telefon transkribieren.';

  @override
  String get cancelConsequenceSpeakers => 'Omi kann andere Personen nicht an der Stimme erkennen.';

  @override
  String get confirmAndCancel => 'Bestätigen und kündigen';

  @override
  String get cancelConsequencePhoneCalls => 'Keine Echtzeit-Transkription von Telefonaten';

  @override
  String get feedbackTitleTooExpensive => 'Welcher Preis wäre passend für dich?';

  @override
  String get feedbackTitleMissingFeatures => 'Welche Funktionen fehlen dir?';

  @override
  String get feedbackTitleAudioQuality => 'Welche Probleme hast du erlebt?';

  @override
  String get feedbackTitleBatteryDrain => 'Erzähl uns von den Akkuproblemen';

  @override
  String get feedbackTitleFoundAlternative => 'Wohin wechselst du?';

  @override
  String get feedbackTitleNotUsing => 'Was würde dich dazu bringen, Omi mehr zu nutzen?';

  @override
  String get feedbackSubtitleTooExpensive => 'Dein Feedback hilft uns, die richtige Balance zu finden.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Wir entwickeln Omi ständig weiter – das hilft uns beim Priorisieren.';

  @override
  String get feedbackSubtitleAudioQuality => 'Wir würden gerne verstehen, was schiefgelaufen ist.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Das hilft unserem Hardware-Team, besser zu werden.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Wir würden gerne erfahren, was dein Interesse geweckt hat.';

  @override
  String get feedbackSubtitleNotUsing => 'Wir möchten Omi nützlicher für dich machen.';

  @override
  String get deviceDiagnostics => 'Gerätediagnose';

  @override
  String get signalStrength => 'Signalstärke';

  @override
  String get connectionUptime => 'Betriebszeit';

  @override
  String get reconnections => 'Neuverbindungen';

  @override
  String get disconnectHistory => 'Trennungsverlauf';

  @override
  String get noDisconnectsRecorded => 'Keine Trennungen aufgezeichnet';

  @override
  String get diagnostics => 'Diagnose';

  @override
  String get waitingForData => 'Warte auf Daten…';

  @override
  String get liveRssiOverTime => 'Live-RSSI im Zeitverlauf';

  @override
  String get noRssiDataYet => 'Noch keine RSSI-Daten';

  @override
  String get collectingData => 'Daten werden gesammelt…';

  @override
  String get cleanDisconnect => 'Reguläre Trennung';

  @override
  String get connectionTimeout => 'Verbindungszeitüberschreitung';

  @override
  String get remoteDeviceTerminated => 'Entferntes Gerät hat die Verbindung beendet';

  @override
  String get pairedToAnotherPhone => 'Mit einem anderen Telefon gekoppelt';

  @override
  String get linkKeyMismatch => 'Verbindungsschlüssel stimmt nicht überein';

  @override
  String get connectionFailed => 'Verbindung fehlgeschlagen';

  @override
  String get appClosed => 'App geschlossen';

  @override
  String get manualDisconnect => 'Manuelle Trennung';

  @override
  String lastNEvents(int count) {
    return 'Letzte $count Ereignisse';
  }

  @override
  String get signal => 'Signal';

  @override
  String get battery => 'Akku';

  @override
  String get excellent => 'Ausgezeichnet';

  @override
  String get good => 'Gut';

  @override
  String get fair => 'Mittel';

  @override
  String get weak => 'Schwach';

  @override
  String gattError(String code) {
    return 'GATT-Fehler ($code)';
  }

  @override
  String get batteryHistory => 'Akku';

  @override
  String get noBatteryDataYet => 'Noch keine Akkudaten';

  @override
  String get day => 'Tag';

  @override
  String get week => 'Woche';

  @override
  String get rollbackToStableFirmware => 'Auf stabile Firmware zurücksetzen';

  @override
  String get rollbackConfirmTitle => 'Firmware zurücksetzen?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Dadurch wird deine aktuelle Firmware durch die neueste stabile Version ($version) ersetzt. Dein Gerät wird nach dem Update neu gestartet.';
  }

  @override
  String get stableFirmware => 'Stabile Firmware';

  @override
  String get fetchingStableFirmware => 'Neueste stabile Firmware wird abgerufen…';

  @override
  String get noStableFirmwareFound => 'Es konnte keine stabile Firmware-Version für dein Gerät gefunden werden.';

  @override
  String get installStableFirmware => 'Stabile Firmware installieren';

  @override
  String get alreadyOnStableFirmware => 'Du verwendest bereits die neueste stabile Version.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration Audio lokal gespeichert';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return '$duration Audio wird zur Transkription hochgeladen…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Upload wird wiederholt… $duration Audio auf deinem Telefon gespeichert';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Upload fehlgeschlagen — $duration Audio auf deinem Telefon gespeichert. Tippe, um es erneut zu versuchen.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Upload fehlgeschlagen — $duration Audio auf deinem Telefon gespeichert.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Hört zu… hier erscheint ein Transkript.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Offline-Aufnahme — das Transkript wird nachgeholt, sobald du wieder online bist.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Transkription nicht verfügbar — die Aufnahme läuft weiter und dein Audio wird gespeichert.';

  @override
  String get captureNoAudioFromPendant => 'Kein Ton vom Anhänger';

  @override
  String get capturing => 'Aufnahme läuft';

  @override
  String get capturingPhotos => 'Fotos werden aufgenommen';

  @override
  String get willSyncAutomatically => 'wird automatisch synchronisiert';

  @override
  String get enableLocationTitle => 'Standort aktivieren';

  @override
  String get enableLocationDescription =>
      'Standortberechtigung wird benötigt, um Bluetooth-Geräte in der Nähe zu finden.';

  @override
  String get voiceRecordingFound => 'Aufnahme gefunden';

  @override
  String get transcriptionConnecting => 'Transkription wird verbunden…';

  @override
  String get transcriptionReconnecting => 'Transkription wird wiederverbunden…';

  @override
  String get transcriptionUnavailable => 'Transkription nicht verfügbar';

  @override
  String get audioOutput => 'Audioausgabe';

  @override
  String get firmwareWarningTitle => 'Wichtig: Vor dem Update lesen';

  @override
  String get firmwareFormatWarning =>
      'Diese Firmware formatiert die SD-Karte. Bitte stelle sicher, dass vor dem Update alle Offline-Daten synchronisiert sind.\n\nWenn nach der Installation ein rotes Licht blinkt, ist das kein Problem. Verbinde das Gerät einfach mit der App, dann sollte es blau werden. Das rote Licht bedeutet, dass die Uhr des Geräts noch nicht synchronisiert wurde.';

  @override
  String get continueAnyway => 'Fortfahren';

  @override
  String get tasksClearCompleted => 'Erledigte löschen';

  @override
  String get tasksSelectAll => 'Alle auswählen';

  @override
  String tasksDeleteSelected(int count) {
    return '$count Aufgabe(n) löschen';
  }

  @override
  String get tasksMarkComplete => 'Als erledigt markiert';

  @override
  String get appleHealthManageNote =>
      'Omi greift über Apples HealthKit-Framework auf Apple Health zu. Du kannst den Zugriff jederzeit in den iOS-Einstellungen widerrufen.';

  @override
  String get appleHealthConnectCta => 'Mit Apple Health verbinden';

  @override
  String get appleHealthDisconnectCta => 'Verbindung zu Apple Health trennen';

  @override
  String get appleHealthConnectedBadge => 'Verbunden';

  @override
  String get appleHealthFeatureChatTitle => 'Chatte über deine Gesundheit';

  @override
  String get appleHealthFeatureChatDesc =>
      'Frage Omi nach deinen Schritten, deinem Schlaf, deiner Herzfrequenz und deinen Workouts.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Nur Lesezugriff';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi schreibt nie in Apple Health und ändert deine Daten nicht.';

  @override
  String get appleHealthFeatureSecureTitle => 'Sichere Synchronisierung';

  @override
  String get appleHealthFeatureSecureDesc =>
      'Deine Apple Health-Daten werden privat mit deinem Omi-Konto synchronisiert.';

  @override
  String get appleHealthDeniedTitle => 'Apple Health-Zugriff verweigert';

  @override
  String get appleHealthDeniedBody =>
      'Omi hat keine Berechtigung, deine Apple Health-Daten zu lesen. Aktiviere sie unter iOS Einstellungen → Datenschutz & Sicherheit → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Warum verlässt du uns?';

  @override
  String get deleteFlowReasonSubtitle => 'Dein Feedback hilft uns, Omi für alle zu verbessern.';

  @override
  String get deleteReasonPrivacy => 'Datenschutzbedenken';

  @override
  String get deleteReasonNotUsing => 'Ich nutze es nicht oft genug';

  @override
  String get deleteReasonMissingFeatures => 'Funktionen, die ich brauche, fehlen';

  @override
  String get deleteReasonTechnicalIssues => 'Zu viele technische Probleme';

  @override
  String get deleteReasonFoundAlternative => 'Ich nutze etwas anderes';

  @override
  String get deleteReasonTakingBreak => 'Ich mache nur eine Pause';

  @override
  String get deleteReasonOther => 'Sonstiges';

  @override
  String get deletePauseInsteadTitle => 'Omi stattdessen pausieren?';

  @override
  String get deletePauseInsteadSubtitle => 'Beende die Aufnahme und behalte alles. Du kannst jederzeit zurückkommen.';

  @override
  String get deletePauseRecordingLine =>
      'Die Aufnahme wird beendet. Während deiner Abwesenheit wird nichts Neues aufgezeichnet.';

  @override
  String get deletePauseKeepLine => 'Deine Erinnerungen, Gespräche und Apps bleiben genau so, wie sie sind.';

  @override
  String get deletePauseReturnLine =>
      'Du bleibst angemeldet. Du kannst die Aufnahme jederzeit fortsetzen. Dein Abo läuft unverändert weiter.';

  @override
  String get pauseOmiButton => 'Omi pausieren';

  @override
  String get continueDeletingButton => 'Löschen fortsetzen';

  @override
  String get deleteFlowFeedbackTitle => 'Erzähl uns mehr';

  @override
  String get deleteFlowFeedbackSubtitle => 'Was hätte Omi für dich besser gemacht?';

  @override
  String get deleteFlowFeedbackHint => 'Optional — deine Gedanken helfen uns, ein besseres Produkt zu bauen.';

  @override
  String get deleteFlowConfirmTitle => 'Konto löschen?';

  @override
  String get deleteFlowConfirmSubtitle => 'Das kann nicht rückgängig gemacht werden, auch nicht vom Support.';

  @override
  String get deleteConsequenceSubscription => 'Alle aktiven Abonnements werden gekündigt.';

  @override
  String get deleteConsequenceNoRecovery => 'Dein Konto kann nicht wiederhergestellt werden — auch nicht vom Support.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen werden noch verarbeitet. Wenn du sie jetzt löschst, gehen sie verloren.',
      one: '1 Aufnahme wird noch verarbeitet. Wenn du sie jetzt löschst, geht sie verloren.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Melde dich innerhalb von $days Tagen wieder an, um dein Konto wiederherzustellen.',
      one: 'Melde dich innerhalb von 1 Tag wieder an, um dein Konto wiederherzustellen.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Gib zur Bestätigung DELETE ein';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Konto endgültig löschen';

  @override
  String get keepMyAccount => 'Mein Konto behalten';

  @override
  String get deleteAccountFailed => 'Dein Konto konnte nicht gelöscht werden. Bitte versuche es erneut.';

  @override
  String get planUpdate => 'Plan-Aktualisierung';

  @override
  String get upgradeYourPlan => 'Upgrade deinen Plan';

  @override
  String get youAreOnAPaidPlan => 'Du hast einen kostenpflichtigen Plan.';

  @override
  String get chatTitle => 'Chat';

  @override
  String get chatMessages => 'Nachrichten';

  @override
  String get unlimitedChatThisMonth => 'Unbegrenzte Chatnachrichten diesen Monat';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used von $limit Rechenbudget verwendet';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used von $limit Nachrichten diesen Monat verwendet';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit verwendet';
  }

  @override
  String get chatLimitReachedUpgrade => 'Chat-Limit erreicht. Mach ein Upgrade für mehr Nachrichten.';

  @override
  String get chatLimitReachedTitle => 'Chatlimit erreicht';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Sie haben $used von $limitDisplay im $plan-Plan verwendet.';
  }

  @override
  String resetsInDays(int count) {
    return 'Wird in $count Tagen zurückgesetzt';
  }

  @override
  String resetsInHours(int count) {
    return 'Wird in $count Stunden zurückgesetzt';
  }

  @override
  String get resetsSoon => 'Wird bald zurückgesetzt';

  @override
  String get upgradePlan => 'Plan upgraden';

  @override
  String get billingMonthly => 'Monatlich';

  @override
  String get billingYearly => 'Jährlich';

  @override
  String savePercent(int percent) {
    return '~$percent% sparen';
  }

  @override
  String get popular => 'Beliebt';

  @override
  String get currentPlan => 'Aktuell';

  @override
  String neoSubtitle(int count) {
    return '$count Fragen pro Monat';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count Fragen pro Monat';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Chat: $used / $limit diesen Monat verbraucht';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Chat: $used diesen Monat verbraucht';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Chat: $used / $limit Nachrichten diesen Monat';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Chat: $used Nachrichten diesen Monat';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Du hast dein monatliches Limit erreicht. Upgrade, um ohne Einschränkungen mit Omi weiterzuchatten.';

  @override
  String get voiceResponseAudio => 'Omis Antwort laut vorlesen';

  @override
  String get voiceResponseMode => 'Sprachantwort';

  @override
  String get voiceResponseModeTitle => 'Wann Antworten vorgelesen werden';

  @override
  String get voiceResponseOff => 'Aus';

  @override
  String get voiceResponseHeadphonesOnly => 'Nur mit Kopfhörern';

  @override
  String get voiceResponseAlways => 'Immer';

  @override
  String get agreeAndContinue => 'Zustimmen und fortfahren';

  @override
  String get startVoiceRecording => 'Sprachaufnahme starten';

  @override
  String get startCallRecording => 'Anrufaufnahme starten';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Sprachmodus';

  @override
  String get quickActionAskOmi => 'Frag Omi, was du willst';

  @override
  String get record => 'Aufnehmen';

  @override
  String get stop => 'Stopp';

  @override
  String get recordWithPhoneMic => 'Mit Telefonmikrofon aufnehmen';

  @override
  String get recordWithPhoneMicSubtitle => 'Mit dem Mikrofon dieses Telefons aufnehmen und transkribieren';

  @override
  String get phoneCall => 'Anruf';

  @override
  String get phoneCallSubtitle => 'Anruf mit Live-Transkription aufnehmen';

  @override
  String get searchActionItems => 'Aufgaben durchsuchen';

  @override
  String get selectActionItems => 'Mehrere auswählen';

  @override
  String chooseExportDestination(int count) {
    return '$count Element(e) exportieren nach…';
  }

  @override
  String get bulkExportInProgress => 'Exportieren…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return '$count nach $platform exportiert';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return '$success von $total nach $platform exportiert';
  }

  @override
  String get showCompletedTasks => 'Erledigte anzeigen';

  @override
  String get hideCompletedTasks => 'Erledigte ausblenden';

  @override
  String get selectAllTasksMenu => 'Alle auswählen';

  @override
  String get connectTaskAppToExport => 'Verbinde eine Aufgaben-App in den Einstellungen zum Exportieren';

  @override
  String get connectAction => 'Verbinden';

  @override
  String get deselectAllTasksMenu => 'Alle abwählen';

  @override
  String get bulkExportAlreadyExported => 'Alle ausgewählten Aufgaben wurden bereits exportiert';

  @override
  String get bulkDeleteFailed => 'Aufgaben konnten nicht gelöscht werden. Bitte erneut versuchen.';

  @override
  String get deleteRecap => 'Zusammenfassung löschen';

  @override
  String get deleteRecapConfirmTitle => 'Diese Zusammenfassung löschen?';

  @override
  String get deleteRecapConfirmBody =>
      'Diese Zusammenfassung wird dauerhaft entfernt. Die ursprünglichen Gespräche dieses Tages bleiben erhalten.';

  @override
  String get deleteRecapAction => 'Löschen';

  @override
  String get recapDeletedSnackbar => 'Zusammenfassung gelöscht';

  @override
  String get recapDeleteFailed => 'Zusammenfassung konnte nicht gelöscht werden. Versuche es später erneut.';

  @override
  String get syncStatusBackedUp => 'Gesichert';

  @override
  String get syncStatusBackingUp => 'Wird synchronisiert…';

  @override
  String get syncStatusWaiting => 'Wartet auf Synchronisierung';

  @override
  String get syncStatusAutoUploadOff => 'Automatischer Upload aus';

  @override
  String get autoUploadOffCustomStt =>
      'Der automatische Upload ist aus, weil du einen eigenen Transkriptionsanbieter verwendest. „Synchronisieren“ sendet diese Aufnahmen an Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Der automatische Upload ist aus, weil „Automatische Synchronisierung“ ausgeschaltet ist. „Synchronisieren“ sendet diese Aufnahmen an Omi.';

  @override
  String get syncStatusRetrying => 'Verarbeitung fehlgeschlagen — wird wiederholt';

  @override
  String get syncStatusFailed => 'Upload fehlgeschlagen';

  @override
  String get syncStatusFileUnavailable => 'Datei nicht verfügbar';

  @override
  String get noRecordingsYet => 'Noch keine Aufnahmen';

  @override
  String get syncInProgress => 'Synchronisierung läuft';

  @override
  String get syncStatusUploaded => 'Hochgeladen · wird auf Omi verarbeitet';

  @override
  String get deleteWhileProcessingTitle => 'Wird noch verarbeitet';

  @override
  String get deleteWhileProcessingMessage =>
      'Diese Aufnahme ist bereits hochgeladen und wird von Omi verarbeitet. Löschen entfernt hier die Kopie auf dem Telefon. Wenn die Verarbeitung fehlschlägt, kann Omi es von diesem Telefon aus nicht erneut versuchen.';

  @override
  String get syncCardAllBackedUp => 'Alle Aufnahmen synchronisiert';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen bereit zur Synchronisierung',
      one: '1 Aufnahme bereit zur Synchronisierung',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Wird in Omi verarbeitet…';

  @override
  String get syncCardWaitingInternet => 'Warten auf Internet';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen benötigen Aufmerksamkeit',
      one: '1 Aufnahme benötigt Aufmerksamkeit',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Aufnahmen werden von deinem Gerät auf dieses Telefon übertragen und lokal gespeichert und dann auf Omis Server hochgeladen, wo sie transkribiert und in Gespräche umgewandelt werden.';

  @override
  String get syncStepUpload => 'Synchronisieren';

  @override
  String get syncStepUploadDesc => 'Deine Aufnahme wird an Omis Server gesendet';

  @override
  String get syncStepProcess => 'Transkribieren';

  @override
  String get syncStepProcessDesc => 'Omi macht aus dem Audio ein Gespräch';

  @override
  String get syncStepBackedUp => 'Gespräch fertig';

  @override
  String get syncStepBackedUpDesc => 'Du findest es unter Gespräche';

  @override
  String get syncFailureFootnote =>
      'Schlägt die Verarbeitung fehl, wird die Aufnahme bei der nächsten Synchronisierung automatisch erneut versucht.';

  @override
  String get syncStatusConversationCreated => 'Gespräch erstellt';

  @override
  String get syncCardUploadingTitle => 'Wird zu Omi hochgeladen';

  @override
  String get syncCardDownloadingTitle => 'Wird von deinem Gerät heruntergeladen';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'Auf deinem Gerät';

  @override
  String get syncStatusDownloadingFromDevice => 'Wird von deinem Gerät heruntergeladen';

  @override
  String get noSyncedRecordingsYet => 'Noch keine synchronisierten Aufnahmen';

  @override
  String get morePaymentMethodsComingSoon => 'Weitere Zahlungsmethoden in Kürze';

  @override
  String get syncProcessingBackgroundHint => 'Das läuft im Hintergrund weiter — du kannst diesen Bildschirm verlassen.';

  @override
  String get syncCardRateLimited => 'Nutzungslimit erreicht — die Synchronisierung wird automatisch fortgesetzt';

  @override
  String get syncCardThrottlePaused => 'Synchronisierung kurz pausiert — sie wird automatisch fortgesetzt';

  @override
  String get syncCardBackendBusy => 'Uploads vorerst pausiert';

  @override
  String get syncCardPausedOnPhone => 'Deine Audiodaten sind auf diesem Telefon gespeichert.';

  @override
  String get unableToDetermineFirmwareVersion => 'Aktuelle Firmware-Version konnte nicht ermittelt werden';

  @override
  String get applyCodeToCurrentPlan => 'Auf aktuellen Plan anwenden';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Code auf deinen aktuellen Plan angewendet.',
        'refused': 'Dieser Code kann nicht angewendet werden. Prüfe den Code und den erforderlichen Plan.',
        'conflict': 'Code bereits verwendet oder dein Plan hat bereits einen Rabatt.',
        'rateLimited': 'Zu viele Versuche. Bitte warte und versuche es später erneut.',
        'other': 'Code konnte nicht angewendet werden. Bitte versuche es erneut.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Aktionscode';

  @override
  String get enterPromoCode => 'Aktionscode eingeben';

  @override
  String get invalidPromotionCode => 'Ungültiger Aktionscode.';

  @override
  String get backgroundModeTitle => 'Hintergrundmodus';

  @override
  String get backgroundModeDescription =>
      'Lass dein Omi weiter aufnehmen, auch wenn die App vollständig geschlossen ist.';

  @override
  String get backgroundModeUnavailable =>
      'Der Hintergrundmodus ist nicht verfügbar, weil kein kompatibles Gerät verbunden ist. Verbinde ein Omi-, OpenGlass- oder Friend Pendant-Gerät, um diese Funktion zu nutzen.';

  @override
  String get regenerateRecap => 'Zusammenfassung neu erstellen';

  @override
  String get recapRegeneratedSnackbar => 'Zusammenfassung neu erstellt';

  @override
  String get recapRegenerateFailed =>
      'Zusammenfassung konnte nicht neu erstellt werden. Bitte später erneut versuchen.';

  @override
  String get recapRegenerateCooldown => 'Bitte warte ein paar Sekunden, bevor du es erneut versuchst.';

  @override
  String get recapRegenerateNoConversations => 'Für diesen Tag gibt es keine Gespräche zum Zusammenfassen.';

  @override
  String get syncCustomSttWarningTitle => 'Synchronisierung nutzt Omi-Transkription';

  @override
  String get syncCustomSttWarningMessage =>
      'Du verwendest einen eigenen Transkriptionsanbieter. Beim Synchronisieren werden diese Aufnahmen stattdessen auf den Servern von Omi transkribiert und auf das Transkriptionslimit deines Plans angerechnet.';

  @override
  String get transcribeLaterTitle => 'Später transkribieren';

  @override
  String get transcribeLaterDescription =>
      'Jetzt aufnehmen, später transkribieren. Bis dahin bleibt das Audio auf deinem Telefon.';

  @override
  String get transcribeLaterNote =>
      'Funktioniert mit dem Telefonmikrofon sowie Omi- und Limitless-Geräten. Das Audio bleibt auf deinem Smartphone, bis du es hochladen möchtest.';

  @override
  String get transcribeLaterStorageFull =>
      'Auf deinem Smartphone wird der Speicher knapp, daher ist die Aufnahme pausiert. Gib Speicher frei oder lade deine Aufnahmen hoch – danach wird sie automatisch fortgesetzt.';

  @override
  String get recordingMode => 'Aufnahmemodus';

  @override
  String get captureModeLater => 'Später';

  @override
  String get captureModeLiveDescription => 'Transkribiere in Echtzeit, während du sprichst.';

  @override
  String get captureModeLaterDescription => 'Audio jetzt speichern und transkribieren, wann du willst.';

  @override
  String get unmute => 'Mikrofon an';

  @override
  String get newRecording => 'Neue Aufnahme';

  @override
  String get transcribeLaterPaused => 'Pausiert – Audio wird nicht aufgenommen';

  @override
  String get memoryThisDevice => 'Dieses Gerät';

  @override
  String get memoryThisIphone => 'Dieses iPhone';

  @override
  String get memoryThisPhone => 'Dieses Telefon';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'So verwendest du Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Stell Omi eine Frage';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Drücke einmal die Taste, stelle deine Frage und drücke erneut, wenn du fertig bist';

  @override
  String get deviceOnboardingProcessingQuestion => 'Deine Frage wird verarbeitet…';

  @override
  String get deviceOnboardingListening => 'Hört zu…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Ausschalten';

  @override
  String get deviceOnboardingTurnOnTitle => 'Einschalten';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Halte die Taste 3 Sekunden lang gedrückt';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Drücke die Taste, um es wieder einzuschalten';

  @override
  String get deviceOnboardingHoldButtonHint => 'Halte die Taste fest gedrückt, bis das Licht ausgeht';

  @override
  String get deviceOnboardingStatusConnected => 'Verbunden';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Verbunden!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Getrennt';

  @override
  String get deviceOnboardingStatusTurningOff => 'Wird ausgeschaltet…';

  @override
  String get deviceRecordingAfterSetup => 'Nach der Einrichtung zweimal auf Omi drücken, um aufzunehmen.';

  @override
  String get deviceRecordingAutomatic => 'Immer an';

  @override
  String get deviceRecordingAutomaticHint => 'Omi nimmt automatisch auf.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Aufnahmestatus konnte nicht bestätigt werden. Prüfe die Verbindung und versuche es erneut.';

  @override
  String get deviceRecordingChoiceTitle => 'Wann soll Omi aufnehmen?';

  @override
  String get deviceRecordingOnDemand => 'Bei Bedarf';

  @override
  String get deviceRecordingOnDemandHint =>
      'Wenn dein Telefon verbunden ist, drücke zweimal die Taste am Omi, um die Aufnahme zu starten oder zu pausieren.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Doppeltippen anpassen';

  @override
  String get deviceOnboardingEndConversation => 'Gespräch beenden';

  @override
  String get deviceOnboardingEndConversationDesc => 'Speichert dieses Gespräch und startet ein neues';

  @override
  String get deviceOnboardingMuteUnmute => 'Mikrofon aus / an';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Mikrofon ein- oder ausschalten';

  @override
  String get deviceOnboardingStarConversation => 'Laufendes Gespräch favorisieren';

  @override
  String get deviceOnboardingStarConversationDesc => 'Gespräch als wichtig markieren';

  @override
  String get deviceOnboardingSingleTapHint => 'Das war ein einzelnes Tippen – versuche, zweimal schnell zu tippen!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Probier es jetzt aus! Tippe zweimal auf dein Omi';

  @override
  String get deviceOnboardingContinue => 'Weiter';

  @override
  String get deviceOnboardingFinish => 'Fertig';

  @override
  String get deviceOnboardingIntroTitle => 'Lerne dein Omi kennen';

  @override
  String get deviceOnboardingIntroSubtitle => 'Ein kurzer Rundgang zum Ausprobieren.';

  @override
  String get deviceOnboardingIntroDuration => 'Etwa 2 Minuten';

  @override
  String quoteJumpToTime(String duration) {
    return 'Zu $duration springen';
  }

  @override
  String get quoteShowSources => 'Quellen anzeigen';

  @override
  String get jumpToLatestMessage => 'Zur neuesten Nachricht springen';

  @override
  String get latest => 'Neueste';

  @override
  String get flashFirmware => 'Firmware flashen';

  @override
  String get pendantRecordingTitle => 'Aufnahme auf dem Pendant';

  @override
  String get pendantRecordingNote =>
      'Dein Pendant nimmt selbstständig auf. Aufnahmen werden mit deinem Smartphone synchronisiert, solange die App geöffnet ist.';

  @override
  String get pendantSyncingRecordings => 'Aufnahmen vom Pendant werden synchronisiert…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes Min. gespeichert';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Der Speicher deines Anhängers ist fast voll — lass die App zum Synchronisieren geöffnet.';

  @override
  String get connectRayBanMeta => 'Ray-Ban Meta verbinden';

  @override
  String get raybanMetaSetupDescription =>
      'Verwende deine Ray-Ban Meta-Brille als Omi-Aufnahmegerät für Gespräche und visuellen Kontext. Omi öffnet die Meta AI-App, um deine Brille zu verknüpfen.';

  @override
  String get raybanMetaOpenMetaAI => 'Über Meta AI verbinden';

  @override
  String get raybanMetaWaitingForMetaAI =>
      'Schließe die Verbindung in der Meta AI-App ab und komm dann hierher zurück.';

  @override
  String get raybanMetaCheckAgain => 'Erneut prüfen';

  @override
  String get raybanMetaAllowCamera => 'Kamera der Brille erlauben';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi verwendet die Kamera deiner Brille, um Fotos zu deinen Gesprächen hinzuzufügen. Du kannst dies überspringen und nur Audio verwenden.';

  @override
  String get raybanMetaSkipForNow => 'Vorerst überspringen';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta im Nur-Audio-Modus';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Diese Version von Omi kann das Mikrofon deiner Brille über Bluetooth verwenden. Die Fotoaufnahme erfordert den Meta-Entwickler-Build von Omi.';

  @override
  String get raybanMetaMusicPauseNote =>
      'Die Musik auf deinem Telefon pausiert, während das Mikrofon der Brille verwendet wird.';

  @override
  String get raybanMetaContinue => 'Fortfahren';

  @override
  String get raybanMetaCapturePhoto => 'Foto aufnehmen';

  @override
  String get raybanMetaPhotoRequested => 'Foto angefordert – es wird in deinem Gespräch erscheinen.';

  @override
  String get raybanMetaMicrophoneReady => 'Mikrofon bereit';

  @override
  String get raybanMetaImageCaptureReady => 'Bildaufnahme bereit';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Im Nur-Audio-Modus nicht verfügbar';

  @override
  String get raybanMetaCamera => 'Kamera';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Fehler beim Verbinden mit Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Gerätespeicher';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% belegt';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used von $total belegt';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free frei';
  }

  @override
  String get deviceStorageNearlyFull => 'Gerät fast voll — synchronisieren, um Speicher freizugeben.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Keine Verbindung – Aufnahme erfolgt lokal. Sie wird transkribiert, sobald du wieder online bist.';

  @override
  String get dataEncryptedBanner =>
      'Deine Daten sind standardmäßig durch starke Verschlüsselung geschützt, und du behältst die Kontrolle darüber, wie sie gespeichert und verwendet werden.';

  @override
  String get sttModelAccuracy => 'Genauigkeit';

  @override
  String get whisperModelSizeBase => 'Basis';

  @override
  String get cloudTranscription => 'Cloud-Transkription';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Modell löschen';

  @override
  String get deleteOnDeviceModelConfirm => 'Dieses Modell löschen?';

  @override
  String get onDeviceModelDownloaded => 'Heruntergeladen';

  @override
  String get sttModelFaster => 'Schneller';

  @override
  String get sttFilterAuto => 'Automatisch';

  @override
  String get sttModelHigher => 'Höher';

  @override
  String get whisperModelSizeLarge => 'Groß';

  @override
  String get sttModelLower => 'Niedriger';

  @override
  String get whisperModelSizeMedium => 'Mittel';

  @override
  String get onDeviceModelDeleted => 'Modell gelöscht';

  @override
  String get onDeviceModelDownloadFailed => 'Modell-Download fehlgeschlagen';

  @override
  String get onDeviceModelDownloadFailedDesc =>
      'Whisper-Modell konnte nicht heruntergeladen werden. Bitte versuchen Sie es erneut.';

  @override
  String get onDeviceModelDownloadSuccess => 'Modell heruntergeladen';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Whisper-Modell erfolgreich heruntergeladen';

  @override
  String get onDeviceModelSize => 'Modellgröße';

  @override
  String get sttNone => 'Keine';

  @override
  String get onDeviceTranscription => 'Transkription auf dem Gerät';

  @override
  String get onDeviceTranscriptionDesc => 'Die Transkription wird lokal auf Ihrem Gerät verarbeitet';

  @override
  String get sttModelSlower => 'Langsamer';

  @override
  String get whisperModelSizeSmall => 'Klein';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Sprache-zu-Text-Anbieter';

  @override
  String get speechToTextProviderDesc => 'Wählen Sie den Dienst für die Transkription';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Geschwindigkeit';

  @override
  String get whisperModelSizeTiny => 'Winzig';

  @override
  String get transcriptionLanguage => 'Transkriptionssprache';

  @override
  String get transcriptionLanguageDesc => 'Wählen Sie die Sprache für die Sprachtranskription';

  @override
  String get whisperModel => 'Whisper-Modell';

  @override
  String get whisperModelDesc => 'Wählen Sie das Modell für die Transkription auf dem Gerät';

  @override
  String get downgradeToFreemiumTitle => 'Auf Gratisversion wechseln?';

  @override
  String get downgradeLimitationsHeading => 'Damit gelten diese Einschränkungen:';

  @override
  String get downgradeLimitBattery => '7-facher Akkuverbrauch';

  @override
  String get downgradeLimitQuality => '30 % geringere Transkriptionsqualität';

  @override
  String get downgradeLimitDelay => '5–7 Sekunden Verzögerung';

  @override
  String get downgradeLimitSpeakers => 'Sprecher können nicht erkannt werden';

  @override
  String get downgradeAnyway => 'Trotzdem wechseln';

  @override
  String get googleCalendarNotConnected => 'Google Kalender nicht verbunden';

  @override
  String get googleCalendarConnectPrompt => 'Verbinde deinen Google Kalender, um Gespräche mit Terminen zu verknüpfen.';

  @override
  String linkedToEvent(String title) {
    return 'Verknüpft mit „$title“';
  }

  @override
  String get failedToLinkCalendarEvent => 'Kalendertermin konnte nicht verknüpft werden';

  @override
  String get thanksForYourFeedback => 'Danke für dein Feedback!';

  @override
  String get copyMessage => 'Nachricht kopieren';

  @override
  String get searchSettings => 'Einstellungen durchsuchen';

  @override
  String get errorLoadingAudio => 'Fehler beim Laden der Audiodatei';

  @override
  String get rayBanMetaMicPickerTitle => 'Ray-Ban Meta-Mikrofon auswählen';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Wähle das Bluetooth-Mikrofon deiner Brille. Musik wird pausiert, während Omi es verwendet.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Keine Bluetooth-Mikrofone gefunden. Verbinde deine Brille in den iPhone-Einstellungen und versuche es erneut.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth-Mikrofone konnten nicht geladen werden. Prüfe, ob Bluetooth aktiviert ist, und versuche es erneut.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Verbindung mit diesem Mikrofon fehlgeschlagen. Stelle sicher, dass es in den iPhone-Einstellungen verbunden ist.';

  @override
  String get syncStatusTooOld => 'Zu alt für die Synchronisierung — Omi kann sie nicht annehmen';

  @override
  String get planSheetChooseYourPlan => 'Wähle den Plan, der zu dir passt.';

  @override
  String get availableOnMacMobileWeb => 'Verfügbar auf Mac, Mobilgerät und im Web';

  @override
  String get popularBadge => 'BELIEBT';

  @override
  String get worksOnDesktop => 'Funktioniert auf dem Desktop';

  @override
  String get noDesktopAccess => 'Funktioniert nicht auf dem Desktop';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months Monate / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Monate gratis',
      one: '1 Monat gratis',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi ist kostenlos, aber die Gratisversion hat Grenzen, die dein Erlebnis beeinflussen:';

  @override
  String get downgradeLimitDelayNotRealTime => '5–7 Sekunden Verzögerung (nicht in Echtzeit)';

  @override
  String get downgradeToFreemiumAction => 'Auf Gratisversion wechseln';

  @override
  String get getFreeUnlimitedAccess => 'Omi Pro kostenlos erhalten';

  @override
  String get shareDataForTraining => 'Daten für das Training teilen';

  @override
  String get yourRequestUnderReview => 'Deine Anfrage wird geprüft';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Update erforderlich';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Installiere die neueste Omi-App, um nach der Kontomigration fortzufahren.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Migration läuft';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Dein Konto wird migriert. Produktfunktionen sind pausiert, bis die Migration abgeschlossen ist.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Dein Konto ist nach einem Migrations-Rollback in Wartung. Neuere Daten können isoliert sein.';

  @override
  String get accountCutoverOpenStore => 'Store öffnen';

  @override
  String chatScopeAbout(String title) {
    return 'Über: $title';
  }

  @override
  String get askAboutThisConversation => 'Dazu fragen';

  @override
  String get sendRawAudioToOmi => 'Roh-Audio an Omi senden';

  @override
  String get sendRawAudioToOmiDescription =>
      'Deaktivieren, damit kein Roh-Audio an Omi gesendet wird. Transkripte und für Cloud-Funktionen benötigte Daten können weiterhin an Omi gesendet werden.';

  @override
  String get findDevice => 'Finden';

  @override
  String get diagnosticsShareFailed => 'Diagnose konnte nicht geteilt werden. Bitte versuche es erneut.';

  @override
  String get appDisabledTitle => 'Diese App ist deaktiviert und kann nicht installiert werden.';

  @override
  String get appDisabledWebhookFailures =>
      'Der Endpunkt der App war 72 Stunden lang nicht erreichbar, daher wird nichts mehr zugestellt.';

  @override
  String get appDisabledGeneric => 'Sie wurde von Omi deaktiviert.';

  @override
  String get appDisabledOwnerHint =>
      'Behebe zuerst den Endpunkt – beim Reaktivieren wird jede konfigurierte URL erneut geprüft.';

  @override
  String get appReEnable => 'Reaktivieren';

  @override
  String get appReEnableFailedTitle => 'Reaktivieren fehlgeschlagen';

  @override
  String get appReEnableFailedBody => 'Diese App konnte nicht reaktiviert werden. Bitte versuche es erneut.';

  @override
  String appDisabledOn(String date) {
    return 'Deaktiviert am $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Letzter Fehler: $error.';
  }

  @override
  String get prerecordedTranscript => 'Voraufgezeichnet';

  @override
  String get pendantRecordingSyncBlocked =>
      'Dein Anhänger nimmt noch auf, daher kann das gespeicherte Audio nicht übertragen werden. Drücke die Taste am Anhänger, um die Aufnahme zu stoppen, und synchronisiere dann erneut.';

  @override
  String get pendantFullSyncBlocked =>
      'Der Speicher deines Anhängers ist voll und er befindet sich noch im Aufnahmemodus, daher kann das gespeicherte Audio nicht übertragen werden. Drücke die Taste am Anhänger, um die Aufnahme zu stoppen, und synchronisiere dann erneut.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Stimmprofil von $name';
  }

  @override
  String get play => 'Abspielen';

  @override
  String get redo => 'Neu aufnehmen';

  @override
  String get answerWithYourVoice => 'Antworte mit deiner Stimme:';

  @override
  String get speechProfileTopicLocation => 'Wo wohnst du?';

  @override
  String get speechProfileTopicWork => 'Was machst du beruflich?';

  @override
  String get speechProfileTopicGoal => 'Was ist dein langfristiges Ziel?';

  @override
  String get transcriptionNoAudio => 'Transkription empfängt kein Audio';

  @override
  String get tapPlusToStartRecording => 'Tippe auf die Aufnahmetaste, um die Aufnahme zu starten';

  @override
  String get chatBlockTask => 'Aufgabe';

  @override
  String get chatBlockGoal => 'Ziel';

  @override
  String get chatBlockConversation => 'Gespräch';

  @override
  String get chatBlockMemory => 'Erinnerung';

  @override
  String get chatBlockPerson => 'Person';

  @override
  String get chatBlockUndone => 'Rückgängig gemacht';

  @override
  String get chatBlockUndoFailed => 'Diese Änderung konnte nicht rückgängig gemacht werden';

  @override
  String get chatBlockQuestion => 'Frage';

  @override
  String get chatBlockOpenInGoals => 'In Zielen öffnen';

  @override
  String get chatBlockOpenConversation => 'Gespräch öffnen';

  @override
  String get chatBlockOpenInMemories => 'In Erinnerungen öffnen';

  @override
  String get chatBlockUnavailable => 'Nicht mehr verfügbar';

  @override
  String get chatBlockRecommendedNextSteps => 'Empfohlene nächste Schritte';

  @override
  String get couldNotLoadMemories => 'Erinnerungen konnten nicht geladen werden';

  @override
  String get couldNotLoadKnowledgeGraph => 'Wissensgraph konnte nicht geladen werden';

  @override
  String get speechToTextUnavailableDesc =>
      'Die Spracherkennung ist derzeit nicht verfügbar. Prüfe deine Internetverbindung und die Einstellungen zur Spracherkennung auf deinem Gerät und versuche es erneut.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Damit Omi weiß, welche Stimme deine ist — sprich etwa 5 Sekunden über irgendetwas.';

  @override
  String get home => 'Start';

  @override
  String get failedToUpdateBaselineStatus => 'Diese Erinnerung konnte nicht aktualisiert werden. Versuche es erneut.';

  @override
  String get unstarConversation => 'Gespräch aus Favoriten entfernen';

  @override
  String get moreOptions => 'Weitere Optionen';

  @override
  String get filterByDate => 'Nach Datum filtern';

  @override
  String get memoryGraph => 'Erinnerungsgraph';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Stimme zur Erkennung bereit',
        'saved_sample_awaiting_embedding': 'Aufnahme gespeichert, Sprachverarbeitung ausstehend',
        'not_learned': 'Stimme nicht gelernt',
        'other': 'Stimmstatus unbekannt',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Auch spätere Beiträge dieses Sprechers markieren';

  @override
  String get updateSummaryWithNewNames => 'Zusammenfassung mit neuen Namen aktualisieren';

  @override
  String get syncStatusUnsupportedAudio => 'Audio nicht lesbar — Synchronisierung nicht möglich';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Was kannst du für mich tun?',
        'goal': 'Hilf mir, ein Ziel zu setzen',
        'activity': 'Fasse meine letzten Aktivitäten zusammen',
        'improve': 'Wie kann ich mich verbessern?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Nächste Woche';

  @override
  String get clearSearch => 'Suche löschen';

  @override
  String get filterBySpeaker => 'Nach Sprecher filtern';

  @override
  String get notNow => 'Nicht jetzt';

  @override
  String get discard => 'Verwerfen';

  @override
  String get keepEditing => 'Weiter bearbeiten';

  @override
  String get discardChangesTitle => 'Änderungen verwerfen?';

  @override
  String get discardChangesMessage => 'Deine nicht gespeicherten Änderungen gehen verloren.';

  @override
  String get pause => 'Pause';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Gespräche löschen?',
      one: '1 Gespräch löschen?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage => 'Dadurch werden auch ihre Erinnerungen, Aufgaben und Audiodateien gelöscht.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Gespräche gelöscht',
      one: '1 Gespräch gelöscht',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Gespräche verschoben',
      one: '1 Gespräch verschoben',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Gespräche konnten nicht verschoben werden';

  @override
  String discardedConversationTitle(String duration) {
    return 'Verworfen · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Aufgenommene Unterhaltungen erscheinen hier. Tippe auf der Startseite auf die Aufnahmetaste, um deine erste aufzunehmen.';

  @override
  String get conversationMap => 'Gesprächskarte';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Gespräche',
      one: '1 Gespräch',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufgaben',
      one: '1 Aufgabe',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => '10 Sekunden zurück';

  @override
  String get skipForward10Seconds => '10 Sekunden vor';

  @override
  String get failedToShareRecap => 'Zusammenfassung konnte nicht geteilt werden';

  @override
  String get captureOfflineBuffering => 'Offline, wird zwischengespeichert';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Offline, wird zwischengespeichert · $minutes Min.';
  }

  @override
  String get memoryDetailsTitle => 'Erinnerung';

  @override
  String get editMemoryTitle => 'Erinnerung bearbeiten';

  @override
  String get newMemoryTitle => 'Neue Erinnerung';

  @override
  String get memoryReadOnlyHint => 'Diese Erinnerung wird als Verlauf aufbewahrt und kann nicht bearbeitet werden.';

  @override
  String get openConversation => 'Gespräch öffnen';

  @override
  String get memoryGraphTitle => 'Erinnerungsgraph';

  @override
  String get memoryReviewTitle => 'Was ich heute gelernt habe';

  @override
  String get memoryReviewRight => 'Stimmt';

  @override
  String get memoryReviewWrong => 'Falsch';

  @override
  String get memoryReviewFix => 'Korrigieren';

  @override
  String get memoryReviewConfirmed => 'Bestätigt.';

  @override
  String get memoryReviewDropped => 'Aus deinen Erinnerungen entfernt.';

  @override
  String get memoryReviewUpdated => 'Aktualisiert.';

  @override
  String get memoryReviewSaveFailed => 'Speichern fehlgeschlagen, bitte erneut versuchen';

  @override
  String get indentTask => 'Einrücken';

  @override
  String get outdentTask => 'Ausrücken';

  @override
  String get goalDeleted => 'Ziel gelöscht';

  @override
  String get sharedTasksAcceptFailed =>
      'Diese Aufgaben konnten nicht übernommen werden. Vielleicht hast du diese Freigabe bereits angenommen.';

  @override
  String get pausePlayback => 'Pause';

  @override
  String get deleteSample => 'Probe löschen';

  @override
  String get deletePersonTitle => 'Person löschen?';

  @override
  String get deletePersonLabel => 'Person löschen';

  @override
  String get noPeopleYet => 'Noch keine Personen';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufgaben löschen?',
      one: '1 Aufgabe löschen?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufgaben',
      one: '1 Aufgabe',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Du hast $count offene Aufgaben',
      one: 'Du hast 1 offene Aufgabe',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufgaben zu deiner Liste hinzugefügt',
      one: '1 Aufgabe zu deiner Liste hinzugefügt',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufgaben hinzufügen',
      one: '1 Aufgabe hinzufügen',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufgaben geteilt',
      one: '1 Aufgabe geteilt',
    );
    return '$name hat $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Nach $platform exportiert';
  }

  @override
  String taskDueDate(String date) {
    return 'Fällig am $date';
  }

  @override
  String get linkEvent => 'Termin verknüpfen';

  @override
  String get noCalendarEventsNearby => 'Um diese Zeit wurden keine Kalendertermine gefunden.';

  @override
  String get suggestedEvent => 'Vorgeschlagen';

  @override
  String get openInGoogleCalendar => 'In Google Kalender öffnen';

  @override
  String get shareWithAttendees => 'Mit Teilnehmern teilen';

  @override
  String get unlinkCalendarEvent => 'Termin-Verknüpfung aufheben';

  @override
  String meetingNotesSubject(String title) {
    return 'Notizen: $title';
  }

  @override
  String get previousResult => 'Vorheriges Ergebnis';

  @override
  String get nextResult => 'Nächstes Ergebnis';

  @override
  String get playFromHere => 'Ab hier abspielen';

  @override
  String get shareConversationQuestion => 'Gespräch teilen?';

  @override
  String get conversationTasksEmptyMessage => 'Aufgaben aus dieser Unterhaltung erscheinen hier.';

  @override
  String get noPendingTasks => 'Keine offenen Aufgaben';

  @override
  String nCompleted(int count) {
    return '$count erledigt';
  }

  @override
  String get identifySpeaker => 'Sprecher zuordnen';

  @override
  String get couldNotLoadCheckout =>
      'Die Bezahlseite konnte nicht geladen werden. Prüfe deine Verbindung und versuche es erneut.';

  @override
  String get phoneFreeCallLimitReached =>
      'Monatliches Limit für kostenlose Anrufe erreicht. Es wird nächsten Monat zurückgesetzt.';

  @override
  String get couldNotLoadImportHistory => 'Importverlauf konnte nicht geladen werden';

  @override
  String get phoneCallButton => 'Anrufen';

  @override
  String get searchContacts => 'Kontakte durchsuchen';

  @override
  String get phoneContactsAccessTitle => 'Zugriff auf Kontakte erlauben';

  @override
  String get phoneSelectCountryTitle => 'Land auswählen';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Keine bestätigten Nummern';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Bestätige deine Nummer, um über Omi zu telefonieren.';

  @override
  String get phoneDeleteNumberFailed => 'Diese Nummer konnte nicht gelöscht werden';

  @override
  String get forgetDeviceConfirmTitle => 'Gerät entfernen?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi verbindet sich nicht mehr mit diesem Gerät.';

  @override
  String get deviceForgottenMessage => 'Gerät entfernt';

  @override
  String get unpairDeviceConfirmTitle => 'Gerät entkoppeln?';

  @override
  String get rollBack => 'Zurücksetzen';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbit/s';
  }

  @override
  String get diagnosticsExportTitle => 'Omi-Gerätediagnose';

  @override
  String get diagnosticsFailBadge => 'Fehlgeschlagen';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'nach $duration wieder verbunden';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}T';
  }

  @override
  String durationAgo(String duration) {
    return 'vor $duration';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Folgt deiner Hauptsprache';

  @override
  String get creatorPayouts => 'Auszahlungen für Entwickler';

  @override
  String get sttLanguageOverride => 'Ändern';

  @override
  String get sttUsePrimaryLanguage => 'Hauptsprache verwenden';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Dieser Anbieter unterstützt $language nicht und verwendet daher $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Erkannter RAM: $ram GB. Empfohlenes Minimum: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Erkanntes Modell: $model (älter als iPhone XS). Die Erkennung auf dem Gerät kann langsamer sein.';
  }

  @override
  String get copyLogs => 'Protokolle kopieren';

  @override
  String get openProviderDocs => 'Dokumentation öffnen';

  @override
  String get getApiKey => 'API-Schlüssel holen';

  @override
  String get showApiKey => 'API-Schlüssel anzeigen';

  @override
  String get hideApiKey => 'API-Schlüssel ausblenden';

  @override
  String removeVocabularyWord(String word) {
    return '$word entfernen';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Wörter',
      one: '1 Wort',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return '$remaining von $limit kostenlosen Anrufen in diesem Monat übrig';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return '$remaining von $limit kostenlosen Anrufen in diesem Monat übrig · bis zu $minutes Min. pro Anruf';
  }

  @override
  String get appCreators => 'App-Entwickler';

  @override
  String get homeScreen => 'Startbildschirm';

  @override
  String get phoneCalls => 'Telefonanrufe';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Überspringt stille Audioabschnitte vor der Transkription, um Kosten zu senken.';

  @override
  String get flashCustomFirmware => 'Eigene Firmware flashen';

  @override
  String get flashCustomFirmwareDescription => 'Eigene Firmware-Builds flashen';

  @override
  String get selectFirmwareZip => 'Firmware-ZIP-Datei auswählen';

  @override
  String get customFirmwareWarning =>
      'Eigene Firmware kann dein Gerät unbrauchbar machen. Stelle sicher, dass es ein gültiger Omi-Firmware-Build ist, und trenne das Gerät während des Updates nicht.';

  @override
  String get firmwareFlashed => 'Firmware geflasht';

  @override
  String get deviceWillRestart => 'Dein Gerät wird neu gestartet.';

  @override
  String get exportFailedTryAgain => 'Export fehlgeschlagen. Bitte versuche es erneut.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Gerät: $deviceName';
  }

  @override
  String get keepSubscription => 'Abo behalten';

  @override
  String get couldNotLoadPage =>
      'Die Seite konnte nicht geladen werden. Prüfe deine Verbindung und versuche es erneut.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Schritt $current von $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Diese geteilten Aufgaben wurden nicht gefunden oder der Link ist abgelaufen.';

  @override
  String get sharedTasksUnknownSender => 'Jemand';

  @override
  String get allow => 'Erlauben';

  @override
  String get permissionAllowed => 'Erlaubt';

  @override
  String get permissionBlockedHint => 'In den Einstellungen deaktiviert. Erlaube es dort, um diese Funktion zu nutzen.';

  @override
  String get useDifferentAccount => 'Anderes Konto verwenden';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Schritt $current von $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Lass Omi ein paar Tage laufen. Deine Gespräche, Erinnerungen und To-dos füllen sich dann nach und nach.';

  @override
  String get cantFindDeviceHint =>
      'Gerät nicht gefunden? Achte darauf, dass es eingeschaltet und in der Nähe deines Telefons ist, und suche erneut.';

  @override
  String get scanAgain => 'Erneut suchen';

  @override
  String get howToPair => 'So funktioniert das Koppeln';

  @override
  String get contactSupportAction => 'Support kontaktieren';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName ist offline. Drücke die Taste, um es aufzuwecken, und versuche es erneut.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Akku $level %';
  }

  @override
  String get updateOmiGlassFirmware => 'OmiGlass-Firmware aktualisieren';

  @override
  String get deviceConnecting => 'Verbindung wird hergestellt…';

  @override
  String get recordOptionsTip => 'Tipp: Tippe auf den Pfeil an der Aufnahmetaste, um ein Telefonat aufzunehmen.';

  @override
  String get firmwareUpdateFailedTitle => 'Update fehlgeschlagen';

  @override
  String get firmwareUpdateFailedMessage =>
      'Das Update wurde nicht abgeschlossen. Dein Gerät läuft weiter mit der aktuellen Firmware und kann sicher genutzt werden. Lade es auf, halte es in der Nähe deines Telefons und versuche es erneut.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Das Update konnte nicht geladen werden, dein Gerät wurde nicht verändert. Prüfe deine Internetverbindung und versuche es erneut.';

  @override
  String get firmwareBatteryUnavailable =>
      'Der Akkustand ist noch nicht verfügbar. Warte einen Moment und verbinde das Gerät erneut, falls es so bleibt.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Der Akku steht bei $level %. Lade dein Gerät vor dem Update auf mindestens 30 %.';
  }

  @override
  String get startUpdate => 'Update starten';

  @override
  String get otaNotSupported => 'Diese Firmware kann nicht über WLAN aktualisiert werden.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Keine Verbindung zu $deviceName. Lass es eingeschaltet und in der Nähe und versuche es erneut.';
  }

  @override
  String get otaUpdateUnavailable => 'Dieses Update ist gerade nicht verfügbar. Versuche es später erneut.';

  @override
  String get otaStarting => 'Update wird gestartet…';

  @override
  String get otaStartFailed =>
      'Das Update konnte nicht gestartet werden. Prüfe WLAN-Name und Passwort und versuche es erneut.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName startet mit der neuen Firmware neu.';
  }

  @override
  String get otaUpdateCancelled => 'Update abgebrochen';

  @override
  String get cancelUpdate => 'Update abbrechen';

  @override
  String get otaKeepNearby =>
      'Lass dein Gerät während des Updates eingeschaltet und in der Nähe und schließe die App nicht.';

  @override
  String get otaWifiConnecting => 'Verbindung mit WLAN wird hergestellt…';

  @override
  String get otaWifiConnected => 'Mit WLAN verbunden';

  @override
  String get otaWifiFailed => 'WLAN-Verbindung fehlgeschlagen. Prüfe Netzwerkname und Passwort.';

  @override
  String get otaDownloadFailed => 'Firmware-Download fehlgeschlagen. Prüfe die WLAN-Verbindung und versuche es erneut.';

  @override
  String get otaInstallFailed => 'Installation fehlgeschlagen. Dein Gerät läuft weiter mit der aktuellen Firmware.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName ist aktualisiert und startet von selbst neu.';
  }

  @override
  String get showPassword => 'Passwort anzeigen';

  @override
  String get hidePassword => 'Passwort ausblenden';

  @override
  String get appNotFoundOrRemoved => 'Diese App ist nicht mehr verfügbar';

  @override
  String get startupFailedTitle => 'Omi konnte nicht starten';

  @override
  String get startupFailedMessage =>
      'Beim Starten von Omi ist ein Fehler aufgetreten. Überprüfe deine Verbindung und versuche es dann erneut.';

  @override
  String get startupFailedConfigMessage =>
      'Diese Version von Omi hat ein Konfigurationsproblem. Es liegt nicht an deinem Gerät. Kontaktiere den Support und gib die Details unten an.';

  @override
  String get discardRecordingTitle => 'Aufnahme verwerfen?';

  @override
  String get discardRecordingMessage =>
      'Deine Sprachprobe ist noch nicht gespeichert. Wenn du jetzt gehst, wird sie verworfen.';

  @override
  String get keepRecording => 'Weiter aufnehmen';

  @override
  String get view => 'Ansehen';

  @override
  String appDataAccessTitle(String appName) {
    return '$appName den Zugriff erlauben?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName erhält deine Gespräche, Erinnerungen und Aufnahmen auf dem Server seines Entwicklers. Omi ist nicht dafür verantwortlich, wie diese Daten dort verwendet werden.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName deaktiviert';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Bewertungen',
      one: '1 Bewertung',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Screenshot $index von $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Mit $appName chatten';
  }

  @override
  String appSettingsLabel(String appName) {
    return '$appName-Einstellungen';
  }

  @override
  String get appOptions => 'App-Optionen';

  @override
  String get cancelSubscriptionKeepAccessMessage =>
      'Du behältst den Zugriff bis zum Ende des aktuellen Abrechnungszeitraums.';

  @override
  String get chatSendMessage => 'Nachricht senden';

  @override
  String get chatAddAttachment => 'Anhang hinzufügen';

  @override
  String get removeAttachment => 'Anhang entfernen';

  @override
  String get chatRemoveSelectedText => 'Zitierten Text entfernen';

  @override
  String get chatOfflineHint => 'Du bist offline. Stelle die Verbindung wieder her, um Nachrichten zu senden.';

  @override
  String get chatReplyFailed => 'Omi konnte nicht antworten. Prüfe deine Verbindung und versuche es erneut.';

  @override
  String disableAppNamed(String appName) {
    return '$appName deaktivieren';
  }

  @override
  String get whatWentWrong => 'Was lief schief?';

  @override
  String get selectAReason => 'Wähle einen Grund';

  @override
  String get submit => 'Senden';

  @override
  String get feedbackReasonTooVerbose => 'Zu ausführlich';

  @override
  String get feedbackReasonIncorrect => 'Falsch oder erfunden';

  @override
  String get feedbackReasonNotHelpful => 'Nicht hilfreich oder irrelevant';

  @override
  String get feedbackReasonIgnoredInstructions => 'Anweisungen nicht befolgt';

  @override
  String get additionalFeedbackOptional => 'Weiteres Feedback (optional)';

  @override
  String get helpful => 'Hilfreich';

  @override
  String daySummaryForDate(String date) {
    return 'Tageszusammenfassung · $date';
  }

  @override
  String get chatStarterYesterday => 'Was habe ich gestern gemacht?';

  @override
  String get chatStarterDoDifferently => 'Was könnte ich heute anders machen?';

  @override
  String get chatStarterTeachMe => 'Kannst du mir etwas Neues beibringen?';

  @override
  String get thinking => 'Denke nach';

  @override
  String get couldNotLoadWhatsNew => 'Neuigkeiten konnten nicht geladen werden';

  @override
  String get githubRepositoryUrl => 'GitHub-Repository-URL';

  @override
  String get githubRepositoryUrlHint => 'Link zum Quellcode-Repository deiner App';

  @override
  String get triggerEvents => 'Auslösende Ereignisse';

  @override
  String get noAppsInCategoryYet => 'Noch keine Apps in dieser Kategorie';

  @override
  String get scopes => 'Berechtigungen';

  @override
  String get aiAppGeneratorBannerTitle => 'Erstelle mit einem Tippen eine App mit KI';

  @override
  String get refreshManifest => 'Manifest aktualisieren';

  @override
  String versionLabel(String version) {
    return 'Version $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ Nutzer';
  }

  @override
  String get discovery => 'Entdeckung';

  @override
  String get chatBlockShowMore => 'Mehr anzeigen';

  @override
  String get chatBlockShowLess => 'Weniger anzeigen';

  @override
  String get triggerEvent => 'Auslöseereignis';

  @override
  String get webhookUrl => 'Webhook-URL';

  @override
  String get appHomeUrl => 'App-Startseiten-URL';

  @override
  String get authUrl => 'Authentifizierungs-URL';

  @override
  String get setupCompletedUrl => 'URL für abgeschlossene Einrichtung';

  @override
  String get chatToolsManifestUrl => 'URL des Chat-Tools-Manifests';

  @override
  String get invalidWebhookUrlError => 'Bitte gib eine gültige Webhook-URL ein';

  @override
  String get githubRepositoryUrlRequired => 'GitHub-Repository-URL ist erforderlich';

  @override
  String get removeScreenshot => 'Screenshot entfernen';

  @override
  String get addScreenshot => 'Screenshot hinzufügen';

  @override
  String get aiGenRegenerateIcon => 'Symbol neu generieren';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Apps',
      one: '1 App',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Beschreibung generieren';

  @override
  String get selectImageFileTitle => 'Bilddatei auswählen';

  @override
  String get selectThumbnailImageTitle => 'Vorschaubild auswählen';

  @override
  String get appIdNotFoundError => 'App-ID nicht gefunden';

  @override
  String get manifestRefreshedSuccess => 'Manifest erfolgreich aktualisiert';

  @override
  String get manifestRefreshFailed => 'Manifest konnte nicht aktualisiert werden';

  @override
  String get captureRecordingsSheetTitle => 'Aufnahmen dieses Gesprächs';

  @override
  String get captureRecordingSeparate => 'Trennen…';

  @override
  String get captureRecordingSeparateTitle => 'Diese Aufnahme trennen?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording wird als eigenes Gespräch angezeigt und nicht erneut mit diesem Ereignis gruppiert.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Trennen';

  @override
  String get captureRecordingSeparateFailed => 'Trennen fehlgeschlagen. Versuche es erneut.';

  @override
  String get captureRecordingOpenFailed => 'Diese Aufnahme konnte nicht geöffnet werden.';

  @override
  String get captureRecordingViewing => 'Du siehst dir diese Aufnahme gerade an';

  @override
  String captureRecordedBy(String devices) {
    return 'Aufgenommen von $devices';
  }

  @override
  String get captureSourceDesktop => 'Desktop';

  @override
  String get renameConversation => 'Umbenennen';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen',
      one: '1 Aufnahme',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Anhänger';

  @override
  String get conversationDeveloperTools => 'Entwicklertools in Gesprächen';

  @override
  String get conversationDeveloperToolsDescription =>
      '„Gesprächs-ID kopieren“ und „Prompt testen“ im Gesprächsmenü anzeigen';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count weitere',
      many: '$count weitere',
      few: '$count weitere',
      one: '1 weitere Person',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Aufnahme & Transkription';

  @override
  String get notificationsAndDisplay => 'Benachrichtigungen & Anzeige';

  @override
  String get helpAndAbout => 'Hilfe & Info';

  @override
  String get speakerTagPromptTitle => 'Hilf Omi, Stimmen zu erkennen';

  @override
  String get speakerTagPromptIsThisYou => 'Warst du das?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Ist das $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Wer ist das?';

  @override
  String get speakerTagPromptThatsMe => 'Das bin ich';

  @override
  String get speakerTagPromptNotMe => 'Nicht ich';

  @override
  String get speakerTagPromptSomeoneNew => 'Jemand Neues';

  @override
  String get speakerTagPromptDontKnow => 'Jemand, den ich nicht kenne';

  @override
  String get speakerTagPromptNotSure => 'Nicht sicher';

  @override
  String get speakerTagPromptPlayClip => 'Clip abspielen';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Stimmen der Personen merken, die du benennst';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi speichert eine kurze Stimmprobe, um sie beim nächsten Mal zu erkennen. Du kannst das jederzeit in den Einstellungen ändern.';

  @override
  String get speakerTagPromptThanks => 'Danke! Omi wird Stimmen immer besser erkennen.';

  @override
  String get speakerTagPromptNameHint => 'Name der Person';

  @override
  String get speakerTagPromptClipUnavailable => 'Dieser Clip konnte nicht abgespielt werden';

  @override
  String get speakerTagPromptAnswerFailed => 'Speichern fehlgeschlagen. Bitte versuche es erneut.';

  @override
  String get voiceSettingsAskToTag => 'Mich bitten, Stimmen zuzuordnen';

  @override
  String get voiceSettingsAskToTagSubtitle => 'Ab und zu fragt Omi, wer in deinen letzten Gesprächen gesprochen hat';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Wenn du jemanden benennst, speichert Omi eine kurze Stimmprobe, um die Person beim nächsten Mal zu erkennen';

  @override
  String get leaveBlank => 'Leer lassen';

  @override
  String get mcpOAuthSetup =>
      'Füge auf claude.ai einen benutzerdefinierten Konnektor hinzu und füge die Server-URL ein. Wenn Claude nach einer erweiterten OAuth-Client-ID fragt, verwende den Wert unten und lass das Secret leer — verwende niemals deinen MCP-API-Schlüssel als OAuth-Secret.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Zu ~/.claude.json hinzufügen';

  @override
  String get claudeDesktopConnectorSetup =>
      'Füge in Claude Desktop → Settings → Connectors einen benutzerdefinierten Konnektor hinzu und füge die Server-URL ein. Wenn Claude nach einer erweiterten OAuth-Client-ID fragt, verwende den Wert unten und lass das Secret leer — verwende niemals deinen MCP-API-Schlüssel als OAuth-Secret.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Transkriptionen sind nicht verfügbar, die Aufnahme läuft auf dem Gerät weiter und wird später verarbeitet';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Offene Transkriptionen $pending/$total';
  }

  @override
  String get captureSourceCall => 'Anruf';

  @override
  String get captureSourcePhoneMic => 'Telefonmikrofon';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Fortsetzen';

  @override
  String get finish => 'Beenden';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Anhänger pausiert · läuft weiter, wenn du fertig bist';

  @override
  String get pendantIsListeningTitle => 'Dein Anhänger hört zu';

  @override
  String get oneSourceAtATime => 'Omi nimmt immer nur aus einer Quelle auf.';

  @override
  String get recordWithPhoneInstead => 'Stattdessen mit Telefon aufnehmen';

  @override
  String get pendantPausesUntilYouFinish => 'Anhänger pausiert, bis du fertig bist';

  @override
  String get pendantPausesDuringCall => 'Anhänger pausiert während des Anrufs';

  @override
  String get keepUsingPendant => 'Anhänger weiter nutzen';

  @override
  String get recordWith => 'Aufnehmen mit';

  @override
  String get moreWaysToRecord => 'Weitere Aufnahmeoptionen';

  @override
  String get openCall => 'Anruf öffnen';

  @override
  String get captureRecoveryBannerTitle => 'Omi sendet keinen Ton';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Beende Transcribe Later auf deinem Anhänger, bevor du mit dem Telefon aufnimmst.';

  @override
  String get captureNotTranscribing => 'Keine Transkription';

  @override
  String get captureAudioSavedTranscribesLater => 'Audio gespeichert, wird später transkribiert';

  @override
  String get captureBannerTryReconnect => 'Erneut verbinden versuchen';

  @override
  String get captureBannerRetrySync => 'Synchronisierung erneut versuchen';

  @override
  String get captureWedgeBleExplanation =>
      'Die Bluetooth-Verbindung zu deinem Omi ist ins Stocken geraten, deshalb erreicht das Audio die App nicht. Omi nimmt auf dem Gerät weiter auf und synchronisiert, sobald die Verbindung wiederhergestellt ist. Erneut versuchen stellt die Verbindung wieder her; wenn es weiter fehlschlägt, prüfe dein Gerät unter Einstellungen > Gerät.';

  @override
  String get captureConnecting => 'Verbindung wird hergestellt…';

  @override
  String get captureNoAudioDetail => 'Der Anhänger ist verbunden, aber kein Ton erreicht dein Telefon';

  @override
  String get captureIngressNeedsReconnect => 'Audio erreicht die App nicht — verbinde Omi erneut';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Die App kann keinen Ton mehr vom Omi-Gerät empfangen und konnte die Verbindung nicht automatisch wiederherstellen. Trenne das Gerät und verbinde es erneut — in den Geräteeinstellungen oder durch Aus- und Einschalten. Auf dem Gerät gespeicherter Ton wird später synchronisiert.';

  @override
  String get captureStillRecording => 'Nimmt weiter auf';

  @override
  String get captureMicInUseElsewhere => 'Mikrofon von anderer App belegt';

  @override
  String get captureMicInterruptedDetail =>
      'Ein Anruf oder eine andere App nutzt das Mikrofon, daher kann Omi gerade nicht zuhören. Omi macht von selbst weiter, sobald das Mikrofon frei ist. Alles bisher Aufgenommene ist sicher.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Dein eigener Sprache-zu-Text-Dienst ist nicht erreichbar. Omi behält das Audio auf diesem Telefon und sendet es, sobald der Dienst wieder da ist. Nichts geht verloren.';

  @override
  String get captureStarting => 'Startet…';

  @override
  String get capturePhoneStorageFull => 'Telefonspeicher voll';

  @override
  String get captureStorageAlmostFull => 'Speicher fast voll';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name und weitere';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Omis Antworten anhören';

  @override
  String get deviceOnboardingVoiceReplySample => 'Alles klar. Dein nächstes Meeting beginnt in zwanzig Minuten.';

  @override
  String get deviceOnboardingAllSetTitle => 'Alles ist eingerichtet';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Tippe auf eine Zeile, um sie zu prüfen oder zu ändern.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'Wenn du per Taste fragst, kann Omi die Antwort laut vorlesen.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Letzte Antwort anhören';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Deine letzte Antwort wird abgespielt...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Über $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Über den Telefonlautsprecher';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Über die aktuelle Audioausgabe';

  @override
  String get deviceOnboardingVoiceReplyOffDescription =>
      'Die Antworten bleiben auf dem Bildschirm. Es wird nichts gesprochen.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Privat. Spricht nur über AirPods, Bluetooth oder kabelgebundene Kopfhörer.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Verwendet den Telefonlautsprecher, wenn keine Kopfhörer angeschlossen sind.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi bleibt stumm. Antworten erscheinen weiterhin in der App.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device verbunden. Omi spricht darüber.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Keine Kopfhörer verbunden. Omi bleibt stumm, bis du welche verbindest.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Wiedergabe über $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Wird laut über den Telefonlautsprecher abgespielt.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Du kannst das jederzeit unter $settings › $voiceResponse ändern';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Du kannst diese Tour jederzeit unter $settings › $deviceSettings › $deviceTutorial wiederholen';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Kopfhörer';

  @override
  String get usageListened => 'Zugehört';

  @override
  String get usageWordsHeard => 'Gehörte Wörter';

  @override
  String get usageTasksNotes => 'Aufgaben & Notizen';

  @override
  String get usagePeakHour => 'Aktivste Stunde';

  @override
  String get usageBestDay => 'Bester Tag';

  @override
  String get usageBestMonth => 'Bester Monat';

  @override
  String get usageBestYear => 'Bestes Jahr';

  @override
  String get usageMinutes => 'Minuten';

  @override
  String get usageWords => 'Wörter';

  @override
  String get usageTasks => 'Aufgaben';

  @override
  String get usageMonth => 'Monat';

  @override
  String get usageYear => 'Jahr';

  @override
  String get usageAll => 'Gesamt';

  @override
  String get usageNow => 'jetzt';

  @override
  String get usageChatThisMonth => 'Chat diesen Monat';

  @override
  String get appearance => 'Darstellung';

  @override
  String get appearanceSystem => 'System';

  @override
  String get appearanceLight => 'Hell';

  @override
  String get appearanceDark => 'Dunkel';

  @override
  String get chatDiscardRecording => 'Verwerfen';

  @override
  String get voiceQuestionNoSpeech => 'Das habe ich nicht verstanden — versuche es erneut';

  @override
  String get siriIndexSetting => 'Omi mit Siri & Apple Intelligence verwenden';

  @override
  String get siriIndexSettingDescription =>
      'Allow Siri to find your conversations, memories, and tasks on this device. Turning this off removes them from Apple search.';

  @override
  String get sendToSupport => 'An Support senden';

  @override
  String get deviceDiagnosticsUploadDescription =>
      'Prüfe die Diagnosedaten im JSON unten. Sie enthalten Gerätekennung, Verbindungen, Akkuwerte, Firmwarediagnose und Bluetooth-Ereignisse. Audio und Transkripte sind nicht enthalten.';

  @override
  String get deviceDiagnosticsTicket => 'Support-Ticketcode';

  @override
  String get deviceDiagnosticsUploadFailed => 'Diagnosedaten konnten nicht gesendet werden. Bitte erneut versuchen.';

  @override
  String get feedbackGiveFeedback => 'Feedback geben';

  @override
  String get feedbackAllGood => 'Alles gut';

  @override
  String get feedbackChatWithUs => 'Mehr Details? Schreib uns';

  @override
  String get feedbackReasonSummaryInaccurate => 'Nicht korrekt';

  @override
  String get feedbackReasonSummaryIncomplete => 'Unvollständig';

  @override
  String get feedbackReasonSummaryIrrelevant => 'Nicht relevant';

  @override
  String get feedbackReasonSummaryWrongContext => 'Falscher Kontext';

  @override
  String get feedbackReasonSummaryOther => 'Etwas anderes';

  @override
  String get feedbackReasonRecordingMissingAudio => 'Audio fehlt';

  @override
  String get feedbackReasonRecordingPoorTranscription => 'Schlechte Transkription';

  @override
  String get feedbackReasonRecordingWrongSpeaker => 'Falscher Sprecher';

  @override
  String get feedbackReasonRecordingDelayedOrStuck => 'Verzögert oder hängengeblieben';

  @override
  String get feedbackReasonRecordingFragmentedOrDuplicated => 'Fragmentiert oder dupliziert';

  @override
  String get feedbackReasonRecordingOther => 'Etwas anderes';

  @override
  String get searchPeople => 'Personen suchen';

  @override
  String addQueryAsNewPerson(String query) {
    return '„$query“ als neue Person hinzufügen';
  }

  @override
  String showAllPeople(int count) {
    return 'Alle $count Personen anzeigen';
  }

  @override
  String chatGreeting(String name) {
    return 'Hallo $name, frag mich alles';
  }

  @override
  String get activity => 'Aktivität';

  @override
  String get places => 'Orte';

  @override
  String get recaps => 'Rückblicke';

  @override
  String get recent => 'Zuletzt';

  @override
  String get searchPartialFailure => 'Einige Ergebnisse konnten nicht geladen werden';

  @override
  String get peopleSearchPlaceholder => 'Personen suchen';

  @override
  String get peopleNotHeardYet => 'Noch nicht gehört';

  @override
  String get peopleRecent => 'Kürzlich';

  @override
  String get deletePeopleMessage =>
      'Dadurch werden die Stimmproben entfernt. Das lässt sich nicht rückgängig machen. Ihre Beiträge in früheren Gesprächen werden zu unbenannten Sprechern.';

  @override
  String get personTalkTime => 'Sprechzeit';

  @override
  String get personLastHeard => 'Zuletzt gehört';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Personen löschen?',
      one: '1 Person löschen?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Stimme fehlt';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Personen',
      one: '1 Person',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Keine passenden Personen';

  @override
  String get deselectAll => 'Alle abwählen';

  @override
  String get voiceRecognitionSettings => 'Stimmerkennung';

  @override
  String get greetingMorning => 'Guten Morgen';

  @override
  String get greetingAfternoon => 'Guten Tag';

  @override
  String get greetingEvening => 'Guten Abend';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Was möchtest du wissen?';

  @override
  String get askSuggestDecide => 'Was habe ich heute entschieden?';

  @override
  String get askSuggestOwe => 'Was bin ich anderen noch schuldig?';

  @override
  String get askSuggestNotice => 'Was ist Omi aufgefallen?';

  @override
  String get pastChats => 'Frühere Chats';

  @override
  String get newChat => 'Neuer Chat';

  @override
  String get startFresh => 'Neu anfangen';

  @override
  String get noPastChats => 'Deine Chats mit Omi erscheinen hier.';

  @override
  String get deleteChatQuestion => 'Diesen Chat löschen?';

  @override
  String get deleteChatMessage => 'Er verschwindet endgültig aus den früheren Chats.';

  @override
  String get deleteChat => 'Chat löschen';

  @override
  String get appsAskWith => 'Omi fragen mit';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Gespräche heute.',
      one: '1 Gespräch heute.',
      zero: 'Heute keine Gespräche.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Was auf dem Bildschirm war';

  @override
  String get meetingScreenshotFallbackCaption => 'Screenshot aus diesem Meeting';

  @override
  String get deleteMeetingScreenshotTitle => 'Screenshot löschen?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Der Screenshot wird aus der Notiz zu diesem Meeting entfernt. Das kann nicht rückgängig gemacht werden.';

  @override
  String get conversationSummaryFailed => 'Zusammenfassung fehlgeschlagen';

  @override
  String get reconnectionsRecent => 'Wiederverbindungen (letzte 7 Tage)';

  @override
  String get failedConnections => 'Fehlgeschlagene Verbindungen';

  @override
  String get failedConnectionsRecent => 'Fehlgeschlagene Verbindungen (letzte 7 Tage)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count seit Kopplung';
  }

  @override
  String get peopleFilterLowConfidence => 'Geringe Sicherheit';

  @override
  String get peopleFilterPinned => 'Angeheftet';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count angeheftet',
      one: '1 angeheftet',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Bestätigt';

  @override
  String get confidenceLikely => 'Wahrscheinlich';

  @override
  String get confidenceUnverified => 'Unbestätigt';

  @override
  String confidenceMeterLabel(String level) {
    return 'Sicherheit: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count-mal von dir zugeordnet',
      one: 'Einmal von dir zugeordnet',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'In $count Vorschlägen ausgewählt',
      one: 'In 1 Vorschlag ausgewählt',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Du hast $count automatische Markierungen bestätigt',
      one: 'Du hast 1 automatische Markierung bestätigt',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Automatisch markiert, noch nicht bestätigt';

  @override
  String get confidenceReasonNeverConfirmed => 'Nie bestätigt';

  @override
  String get confidenceReasonCorrected => 'Du hast die Zuordnung korrigiert';

  @override
  String get confidenceReasonVoiceReady => 'Stimme gespeichert';

  @override
  String get confidenceReasonNeedsVoice => 'noch keine Stimmprobe';

  @override
  String get confidenceReasonNotHeard => 'noch nicht gehört';

  @override
  String get confidenceSheetTitle => 'Sicherheit';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi erkennt die Stimme von $name, und du hast das bestätigt.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi erkennt die Stimme von $name meist, aber du hast sie erst wenige Male bestätigt.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Du hast $name noch nicht markiert oder bestätigt, daher ist Omi nicht sicher, ob es die Stimme kennt.';
  }

  @override
  String get confidenceEvidenceHeader => 'Grundlage';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Von dir in $count Gesprächen zugeordnet',
      one: 'Von dir in 1 Gespräch zugeordnet',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ja bei $count Vorschlägen',
      one: 'Ja bei 1 Vorschlag',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'In $count Vorschlägen ausgewählt',
      one: 'In 1 Vorschlag ausgewählt',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Du hast $count automatische Markierungen bestätigt',
      one: 'Du hast 1 automatische Markierung bestätigt',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Du hast $count automatische Markierungen anderen Personen zugeordnet',
      one: 'Du hast 1 automatische Markierung einer anderen Person zugeordnet',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count automatische Markierungen noch nicht bestätigt',
      one: '1 automatische Markierung noch nicht bestätigt',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Stimmprobe bereit';

  @override
  String get evidenceNoVoice => 'Noch keine Stimmprobe';

  @override
  String get evidenceNotHeard => 'Noch in keinem Gespräch gehört';

  @override
  String get evidenceNothing => 'Du hast sie noch nicht zugeordnet oder bestätigt';

  @override
  String get effectCountsALot => 'Hilft viel';

  @override
  String get effectCounts => 'Hilft';

  @override
  String get effectCountsALittle => 'Hilft etwas';

  @override
  String get effectBarelyCounts => 'Hilft kaum';

  @override
  String get effectCountsAgainst => 'Schadet';

  @override
  String get effectNeeded => 'Nötig für „Bestätigt“';

  @override
  String get confidenceToReachConfirmed => 'So erreichst du „Bestätigt“';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi braucht außerdem eine Stimmprobe von $name. Ordne die Person zu, während „Stimmen merken“ aktiviert ist.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name ist „Bestätigt“. Du musst nichts weiter tun.';
  }

  @override
  String get confidenceFootnote =>
      'Deine Markierungen und Bestätigungen zählen am meisten. Automatische Markierungen zählen wenig, bis du sie bestätigst.';

  @override
  String get personWhyConfidence => 'Warum?';

  @override
  String pinPersonTitle(String name) {
    return '$name anheften';
  }

  @override
  String get pinAction => 'Anheften';

  @override
  String get unpinAction => 'Lösen';

  @override
  String personPinnedToast(String name) {
    return '$name angeheftet';
  }

  @override
  String personUnpinnedToast(String name) {
    return '$name nicht mehr angeheftet';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Warum $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return '$name löschen?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name ist angeheftet. Die Stimmproben werden entfernt, Omi erkennt die Person nicht mehr, und frühere Transkripte zeigen sie als unbenannten Sprecher. Das lässt sich nicht rückgängig machen.';
  }

  @override
  String deleteNamedPerson(String name) {
    return '$name löschen';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Personen, bei denen Omi unsicher ist',
      one: '1 Person, bei der Omi unsicher ist',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody =>
      'Meist falsch verstandene Namen. Sieh sie dir an und entferne die, die es nicht wirklich gibt.';

  @override
  String get reviewAction => 'Prüfen';

  @override
  String get cleanUpTitle => 'Aufräumen';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi ist bei diesen $count Personen unsicher. Meist sind es Namen, die in Transkripten falsch verstanden wurden. Entferne das Häkchen bei allen, die du behalten möchtest.',
      one: 'Omi ist bei dieser Person unsicher. Entferne das Häkchen, um sie zu behalten.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Angeheftete Personen werden nie ins Aufräumen einbezogen.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Personen löschen',
      one: '1 Person löschen',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Personen gelöscht',
      one: '1 Person gelöscht',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Nichts aufzuräumen';

  @override
  String get cleanUpNothingMessage => 'Omi ist gerade bei niemandem unsicher.';

  @override
  String get selectAllSkipsPinned =>
      '„Alle auswählen“ überspringt angeheftete Personen. Lösche sie einzeln auf ihrer Seite.';

  @override
  String get pinnedNotSelectable => 'Angeheftet, nicht auswählbar';

  @override
  String get ignoredVoicesTitle => 'Ignorierte Stimmen';

  @override
  String get ignoredVoicesSubtitle => 'TV, Podcasts und andere Stimmen, die du als „Keine Person“ markiert hast';

  @override
  String get ignoredVoicesEmpty => 'Keine ignorierten Stimmen';

  @override
  String get restoreAction => 'Wiederherstellen';

  @override
  String get voiceRestoredToast => 'Omi fragt eventuell wieder nach dieser Stimme';

  @override
  String get speakerTagPromptSomeoneElse => 'Jemand anderes…';

  @override
  String get speakerTagPromptNotAPerson => 'Keine Person';

  @override
  String get speakerTagPromptNotSureAction => 'Nicht sicher';

  @override
  String get speakerTagPromptThatsMeAction => 'Das bin ich';

  @override
  String get speakerTagPromptClosestVoices => 'Ähnlichste Stimmen';

  @override
  String get speakerTagPromptRecentPeople => 'Personen, mit denen du zuletzt gesprochen hast';

  @override
  String get voiceMatchClose => 'Enge Übereinstimmung';

  @override
  String get voiceMatchPossible => 'Mögliche Übereinstimmung';

  @override
  String get voiceMatchWeak => 'Schwache Übereinstimmung';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Stimmübereinstimmung: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Deine Antwort hilft Omi, diese Stimme beim nächsten Mal zu erkennen.';

  @override
  String get speakerTagPromptHintOwner => 'Deine Antwort kennzeichnet nur den abgespielten Ausschnitt.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Gespeichert als $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Als deine Stimme gespeichert';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi fragt nicht mehr nach dieser Stimme';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Als $name zugeordnet';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Als du zugeordnet';

  @override
  String get speakerTagPromptNotAPersonToast => 'Als keine Person markiert';

  @override
  String get speakerTagPromptRejectedToast => 'Zuordnung entfernt';

  @override
  String get whoIsItTitle => 'Wer ist das?';

  @override
  String get newPersonEllipsis => 'Neue Person…';

  @override
  String addNamedPersonAction(String name) {
    return '„$name“ hinzufügen';
  }

  @override
  String get everyoneHeader => 'Alle';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Gilt für jede Zeile dieses Sprechers';

  @override
  String get collapseAction => 'Einklappen';

  @override
  String get speakerTagPromptNotMeAction => 'Nicht ich';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Markiere die Person in $count weiteren Gesprächen.',
      one: 'Markiere die Person in 1 weiteren Gespräch.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Aktiviere Omi unter Kurzbefehle → Siri. Sage „$askPhrase“ oder „$questionPhrase“ und stelle dann deine Frage.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Du kannst außerdem „$searchPhrase for what I did today“ sagen.';
  }

  @override
  String get updateOmi => 'Omi aktualisieren';

  @override
  String updateVersionReady(String version) {
    return 'Version $version ist bereit';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version ist bereit';
  }

  @override
  String get updateAvailableTitle => 'Update verfügbar';

  @override
  String get updateAvailableMessage => 'Eine neue Version von Omi ist bereit, mit Fehlerbehebungen und Verbesserungen.';

  @override
  String get updateRequiredTitle => 'Update erforderlich';

  @override
  String get updateRequiredMessage =>
      'Diese Version von Omi wird nicht mehr unterstützt. Aktualisiere die App, um weiter aufzunehmen und zu synchronisieren.';

  @override
  String get exportingAllData =>
      'Deine Daten werden exportiert… Lass Omi geöffnet; bei großen Konten kann das mehrere Minuten dauern.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Sprecher',
      one: '1 Sprecher',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Synchronisierte Kopien automatisch entfernen';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Synchronisierte Kopien werden nach $days Tagen gelöscht';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Löscht lokale Kopien $days Tage nach der Synchronisierung. Cloud-Kopien bleiben erhalten.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Zeilen zugeordnet',
      one: '1 Zeile zugeordnet',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Stimme gelernt',
        'pending': 'Stimme wird gelernt…',
        'disabled': 'Stimmspeicherung ist aus',
        'other': 'Stimme noch nicht gelernt',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi erkennt $name beim nächsten Mal.',
        'pending': 'Das dauert ein paar Sekunden.',
        'disabled': 'Aktiviere in den Einstellungen das Speichern von Stimmen, damit Omi $name erkennen kann.',
        'other': 'Omi braucht mehr klare Sprache von $name und versucht es weiter.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'In $count früheren Gesprächen gefunden',
      one: 'In 1 früheren Gespräch gefunden',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Wahrscheinlich',
        'soundsLike': 'Klingt wie $name',
        'notPerson': 'Nicht $name',
        'alsoTitle': 'Ist das auch $name?',
        'alsoBody': 'Omi hat dieselbe Stimme in früheren Gesprächen gefunden.',
        'confirmed': 'Du hast diese Zuordnung bestätigt',
        'other': 'Prüfen',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration dieser Stimme';
  }

  @override
  String get findDeviceNoneTitle => 'Kein Omi gefunden';

  @override
  String get findDeviceNoneMessage => 'Schalte es ein und halte es nah an dein Telefon.';

  @override
  String get startupFailedDetails => 'Details';

  @override
  String get couldNotLoadApiKeys => 'API-Schlüssel konnten nicht geladen werden.';

  @override
  String get speakerTagPromptNoAction => 'Nein…';

  @override
  String get diagnosticsRightNow => 'Aktuell';

  @override
  String get diagnosticsLast7Days => 'Letzte 7 Tage';

  @override
  String get diagnosticsConnectedFor => 'Verbindungsdauer';

  @override
  String get diagnosticsVerdictReconnects => 'Verbindet sich selbst wieder';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Kurze Abbrüche, jedes Mal nach etwa $duration wieder da';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Diese Woche keine Abbrüche';

  @override
  String get diagnosticsVerdictTrouble => 'Probleme beim Verbinden';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Fehlgeschlagene Verbindungen in den letzten 24 Stunden: $count';
  }

  @override
  String get diagnosticsDrops => 'Abbrüche';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'etwa $count pro Stunde';
  }

  @override
  String get diagnosticsLongestGap => 'Längste Lücke';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Seit der Kopplung: $drops Wiederverbindungen, $failed fehlgeschlagene Verbindungen.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Letzte $duration';
  }

  @override
  String get chatReplyOffline => 'Verbindung nicht möglich. Prüfe deine Verbindung und versuche es erneut.';

  @override
  String get chatReplyServerError => 'Auf unserer Seite ist etwas schiefgelaufen. Bitte versuche es erneut.';

  @override
  String get chatReplyTimeout => 'Die Antwort hat zu lange gedauert. Bitte versuche es erneut.';

  @override
  String get chatReplyNotSignedIn => 'Du bist nicht angemeldet. Melde dich an und versuche es erneut.';

  @override
  String get chatAppsLoadFailed => 'Chat-Apps konnten nicht geladen werden. Bitte versuche es erneut.';

  @override
  String get assistantVoiceSettingsTitle => 'Stimme';

  @override
  String get assistantVoice => 'Assistentenstimme';

  @override
  String get voiceSharedAcrossDevices => 'Deine Stimmauswahl wird auf Mobilgerät und Desktop geteilt.';

  @override
  String get readChatRepliesAloud => 'Chat-Antworten laut vorlesen';

  @override
  String get readChatRepliesAloudDescription => 'Spricht nur, wenn die Sprachantwort es zulässt.';

  @override
  String get voicePreviewSample => 'Hallo, ich bin Omi. Das ist meine Stimme.';

  @override
  String get peopleStatsIncomplete => 'Die Angaben können unvollständig sein.';

  @override
  String get previousDay => 'Vorheriger Tag';

  @override
  String get nextDay => 'Nächster Tag';

  @override
  String noTasksOnDate(Object date) {
    return 'Keine Aufgaben am $date';
  }

  @override
  String get reprocessingConversationProgress => 'Gespräch wird neu verarbeitet…';

  @override
  String get conversationReprocessed => 'Gespräch aktualisiert';

  @override
  String get loadingTranscript => 'Transkript wird geladen…';

  @override
  String get transcriptLoadFailed => 'Das Transkript konnte nicht geladen werden.';

  @override
  String get processingConversationProgress => 'Gespräch wird verarbeitet…';

  @override
  String get conversationProcessingFailedMessage => 'Dieses Gespräch konnte nicht verarbeitet werden.';

  @override
  String get waitForReprocessing => 'Warte, bis die Neuverarbeitung abgeschlossen ist.';

  @override
  String get unnamedSpeakerLabel => 'Sprecher';

  @override
  String get unresolvedSpeakersNotice =>
      'Die Sprecher-Bezeichnungen stimmen zwischen den Aufnahmen dieses Gesprächs möglicherweise nicht überein.';

  @override
  String get unresolvedSpeakersTitle => 'Über Sprecher-Bezeichnungen';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi konnte die anderen Stimmen aufnahmeübergreifend nicht unterscheiden. Tippe auf eine Sprecher-Bezeichnung, um zu benennen, wer spricht.';

  @override
  String get nameSpeakerTitle => 'Sprecher benennen';

  @override
  String get playbackPreparingAudio => 'Audio wird vorbereitet…';

  @override
  String get playbackBackToCurrent => 'Zur aktuellen Stelle';

  @override
  String get playbackAudioUnavailable => 'Audio nicht verfügbar';

  @override
  String get playbackAudioLoadFailed => 'Audio konnte nicht geladen werden';

  @override
  String get playbackAudioNetworkFailed => 'Verbindung prüfen';

  @override
  String get dismiss => 'Ausblenden';

  @override
  String get showOnLockScreen => 'Auf dem Sperrbildschirm anzeigen';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Dieses Konto wird gerade gelöscht. Melde dich mit einem anderen Konto an oder warte ein paar Minuten und versuche es erneut.';

  @override
  String get onboardingSetupTitle => 'Dein Omi wird eingerichtet';

  @override
  String get onboardingSetupSubtitle => 'Gib Omi einen Moment zum Personalisieren';

  @override
  String get onboardingSetupStepWorkspace => 'Dein Arbeitsbereich wird vorbereitet';

  @override
  String get onboardingSetupStepLanguage => 'Transkription wird auf deine Sprache abgestimmt';

  @override
  String get onboardingSetupStepMemory => 'Dein Gedächtnis wird eingerichtet';

  @override
  String get onboardingSetupStepDevices => 'Deine Geräte werden verbunden';

  @override
  String get onboardingSetupStepPersonalize => 'Dein Erlebnis wird personalisiert';

  @override
  String get onboardingRatingPromptTitle => 'Gefällt dir Omi?';

  @override
  String get onboardingRatingPromptYes => 'Ja';

  @override
  String get onboardingRatingPromptNo => 'Nein';

  @override
  String get partialRecording => 'Unvollständige Aufnahme';

  @override
  String get importTranscriptFiles => 'Transkriptdateien';

  @override
  String get importTranscriptFilesDescription => 'Wähle SRT-, VTT- oder TXT-Transkripte oder ein ZIP mit ihnen aus';

  @override
  String get importTooManyAttempts => 'Gerade zu viele Importe. Versuche es später erneut.';

  @override
  String get importFileTooLarge => 'Diese Datei ist zu groß für den Import.';

  @override
  String get importUnsupportedFileType => 'Dieser Dateityp kann nicht importiert werden.';

  @override
  String get reviewTitle => 'Überprüfen';

  @override
  String get reviewEntryTitle => 'Fragen an dich';

  @override
  String reviewRemaining(int count) {
    return 'Noch $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Wer hat das gesagt?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Dieselbe Person wie „$name“?';
  }

  @override
  String get reviewSpellingContext => 'Gesprächskontext';

  @override
  String get reviewQuestionSpelling => 'Wie wird das geschrieben?';

  @override
  String get reviewPlayClip => 'Clip abspielen';

  @override
  String get reviewStopClip => 'Clip stoppen';

  @override
  String get reviewOpenDetailsHint => 'Öffnet Details';

  @override
  String get reviewAnswerMe => 'Ich';

  @override
  String get reviewAnswerOther => 'Andere';

  @override
  String get reviewAddTask => 'Aufgabe hinzufügen';

  @override
  String get reviewAnswerFailed => 'Deine Antwort konnte nicht gespeichert werden. Versuche es erneut.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Diese Antwort kennzeichnet $count Gespräche';
  }

  @override
  String get reviewUnknownSpeaker => 'Unbekannter Sprecher';

  @override
  String get reviewNewPersonName => 'Name der Person';

  @override
  String get reviewSomeoneElse => 'Jemand anderes…';

  @override
  String get reviewConfirm => 'Bestätigen';

  @override
  String reviewConfirmPerson(String name) {
    return '$name bestätigen';
  }

  @override
  String get reviewNotSure => 'Weiß nicht';

  @override
  String get reviewOpenConversation => 'Gespräch';

  @override
  String get reviewTaskField => 'Aufgabe';

  @override
  String get reviewDue => 'Fällig';

  @override
  String get reviewNoDate => 'Kein Datum';

  @override
  String get reviewProject => 'Projekt';

  @override
  String get reviewReasonAlreadyDone => 'Schon erledigt';

  @override
  String get reviewReasonNotMine => 'Nicht meine';

  @override
  String get reviewReasonNotUseful => 'Nicht nützlich';

  @override
  String get reviewYesMerge => 'Ja, zusammenführen';

  @override
  String reviewConversationCount(int count) {
    return 'Gespräche: $count';
  }

  @override
  String get reviewSpellingCustom => 'Selbst eingeben';

  @override
  String get reviewLoadFailed => 'Deine Fragen konnten nicht geladen werden.';

  @override
  String get reviewCaughtUpTitle => 'Nichts zu beantworten';

  @override
  String get reviewCaughtUpBody => 'Omi fragt hier nur, wenn es dich braucht.';

  @override
  String get reviewRecentChanges => 'Letzte Änderungen';

  @override
  String get reviewChangeAfter => 'Nachher';

  @override
  String get reviewChangeBefore => 'Vorher';

  @override
  String get reviewChangeRemoved => 'Aus der aktiven Liste entfernt';

  @override
  String get reviewChangesIntro =>
      'Was Omi in den letzten 30 Tagen von sich aus geändert hat. Mach alles rückgängig, was falsch aussieht.';

  @override
  String get reviewChangeUndone => 'Rückgängig gemacht. Omi wiederholt das nicht von selbst.';

  @override
  String get reviewChangeFailed => 'Diese Änderung konnte nicht aktualisiert werden. Versuche es erneut.';

  @override
  String get reviewChangesLoadFailed => 'Letzte Änderungen konnten nicht geladen werden.';

  @override
  String get reviewNoChangesTitle => 'Noch keine Änderungen';

  @override
  String get reviewNoChangesBody => 'Wenn Omi deine Notizen aufräumt, erscheinen die Änderungen hier.';

  @override
  String get reviewChangesSectionTerms => 'Namen und Begriffe';

  @override
  String get reviewChangesSectionTitles => 'Titel und Zusammenfassungen';

  @override
  String get reviewChangesSectionOther => 'Weitere Änderungen';

  @override
  String get reviewChangeUndoAll => 'Alle rückgängig machen';

  @override
  String get reviewChangeViewConversation => 'Gespräch ansehen';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return '$failed von $total konnten nicht rückgängig gemacht werden. Versuche es erneut.';
  }

  @override
  String get reviewShowMore => 'Mehr anzeigen';

  @override
  String get entityKeptCurrent => 'Von Omi aktuell gehalten';

  @override
  String get entityNotRight => 'Stimmt nicht?';

  @override
  String get entityCorrectionTitle => 'Was stimmt nicht?';

  @override
  String get entityCorrectionHint => 'Sag Omi, was korrigiert werden soll';

  @override
  String get entityCorrectionSaved => 'Danke. Omi korrigiert das.';

  @override
  String get entityCorrectionFailed => 'Deine Korrektur konnte nicht gesendet werden. Versuche es erneut.';

  @override
  String get entityLoadFailed => 'Diese Seite konnte nicht geladen werden.';

  @override
  String get entityProject => 'Projekt';

  @override
  String get entityProjects => 'Projekte';

  @override
  String get entityDecisions => 'Entscheidungen';

  @override
  String get entityOpenTasks => 'Offene Aufgaben';

  @override
  String get entityOpenThreads => 'Offene Themen';

  @override
  String entityWaitingOn(String name) {
    return 'Warten auf $name';
  }

  @override
  String entityDue(String date) {
    return 'Fällig $date';
  }

  @override
  String get entityWhatOmiKnows => 'Was Omi weiß';

  @override
  String get entityRecentConversations => 'Letzte Gespräche';

  @override
  String get tasksNoProject => 'Kein Projekt';

  @override
  String get tasksGroupByProject => 'Nach Projekt gruppieren';

  @override
  String get tasksGroupByDate => 'Nach Datum gruppieren';

  @override
  String get dreamReportTitle => 'Dream-Bericht';

  @override
  String get dreamReportLiveBanner =>
      'Dream wendet diese Änderungen selbstständig an. Unter „Letzte Änderungen“ kannst du jede davon rückgängig machen.';

  @override
  String get dreamReportRunNow => 'Jetzt ausführen';

  @override
  String get dreamReportRunLimit => 'Heute keine manuellen Durchläufe mehr';

  @override
  String get dreamReportRunInProgress => 'Ein Durchlauf läuft bereits. Versuche es in einer Minute erneut.';

  @override
  String get dreamReportRunFailed => 'Dream konnte nicht gestartet werden. Versuche es erneut.';

  @override
  String get dreamReportIdle => 'Noch nichts Neues zu prüfen.';

  @override
  String get dreamReportLoadFailed => 'Der Dream-Bericht konnte nicht geladen werden.';

  @override
  String get dreamReportEmptyTitle => 'Noch keine Durchläufe';

  @override
  String get dreamReportEmptyBody =>
      'Dream startet im Hintergrund einen Durchlauf, sobald sich genug neue Aktivität angesammelt hat oder wenn du auf „Jetzt ausführen“ tippst.';

  @override
  String get dreamReportScheduled => 'Geplant';

  @override
  String get dreamReportManual => 'Manuell';

  @override
  String dreamReportFailed(String error) {
    return 'Fehlgeschlagen ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Beim Zeitlimit gestoppt';

  @override
  String get dreamReportNothingFound => 'Nichts zu beheben';

  @override
  String get dreamReportWouldFix => 'Würde korrigieren';

  @override
  String get dreamReportFixed => 'Korrigiert';

  @override
  String get dreamReportWouldAsk => 'Würde dich fragen';

  @override
  String get dreamReportWouldSuggestTasks => 'Würde Aufgaben vorschlagen';

  @override
  String get dreamReportLearnedWords => 'Gelernte Wörter';

  @override
  String get dreamReportDeletedItem => 'Gelöschtes Element';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Heute noch $count manuelle Durchläufe',
      one: 'Heute noch 1 manueller Durchlauf',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes Korrekturen',
      one: '1 Korrektur',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks Vorschläge',
      one: '1 Vorschlag',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Antwort für diesen Ausschnitt gespeichert.';

  @override
  String get pinPersonDescription =>
      'Angeheftete Personen bleiben oben in deiner Personenliste und werden beim Aufräumen nicht entfernt.';

  @override
  String get chatAppsProblemFailed => 'Etwas ist schiefgelaufen. Versuche es erneut.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app ist verbunden';
  }

  @override
  String get chatAppsRefreshFailed => 'Aktualisierung fehlgeschlagen. Es wird der letzte bekannte Stand angezeigt.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Nur lesen. Antworte Omi in $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Danke. WhatsApp erscheint hier, sobald es fertig ist.';

  @override
  String get chatAppsUseTelegramForNow => 'Vorerst Telegram nutzen';

  @override
  String chatAppsCouldNotOpen(String app) {
    return '$app konnte nicht geöffnet werden. Stelle sicher, dass die App installiert ist, und versuche es erneut.';
  }

  @override
  String get chatAppsTryPromise => 'Was habe ich Sam gestern versprochen?';

  @override
  String get chatAppsDoesSave => 'Speichert Erinnerungen und verwaltet deine Aufgaben';

  @override
  String get chatAppsOnTheList => 'Auf der Liste';

  @override
  String get chatAppsNoChatsTitle => 'Noch keine Chats';

  @override
  String chatAppsInChannel(String app) {
    return 'In $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi öffnet Telegram mit einem privaten Link, der nur für dich ist.';

  @override
  String get chatAppsOpenMessages => 'Nachrichten öffnen';

  @override
  String chatAppsDisconnectTitle(String app) {
    return '$app trennen?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Gesundheit, Geld und alles, was du als privat markiert hast, bleibt aus Chat-Apps heraus.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Sende Omi eine Nachricht von der Nummer, die du nutzen möchtest. Der Code darin verknüpft diese Nummer mit deinem Konto.';

  @override
  String get chatAppsWhatsAppMessage =>
      'Wir arbeiten daran, Omi auch auf WhatsApp zu bringen. Es erscheint hier, sobald es fertig ist.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Chats, die du mit Omi in $app führst, erscheinen hier.';
  }

  @override
  String get chatAppsViewChats => 'Chats ansehen';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi antwortet nicht mehr in $app und löscht den Chatverlauf, den es dafür speichert. Nachrichten, die bereits in $app sind, bleiben dort.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Diese Chats kannst du hier nur lesen. Antworte in $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Omi zu Kontakten hinzufügen';

  @override
  String get chatAppsProPerkContext => 'Omi behält den Kontext über alle Apps hinweg';

  @override
  String get chatAppsWhatsAppMeantime =>
      'Telegram und iMessage funktionieren schon heute, mit denselben Erinnerungen und Aufgaben.';

  @override
  String get chatAppsComingLater => 'Kommt später';

  @override
  String get chatAppsProblemRateLimited => 'Zu viele Versuche. Warte eine Minute und versuche es erneut.';

  @override
  String get chatAppsMessage => 'Nachricht';

  @override
  String chatAppsOpenApp(String app) {
    return '$app öffnen';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Mit zweimal Tippen eingerichtet';

  @override
  String get chatAppsLoadFailedTitle => 'Chat-Apps konnten nicht geladen werden';

  @override
  String get chatAppsInsights => 'Erkenntnisse von Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Aus: Du siehst sie nur in $app.';
  }

  @override
  String get chatAppsProPerkText => 'Schreib Omi über Telegram und iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Sende eine Sprachnachricht und Omi antwortet darauf.';

  @override
  String get chatAppsPartOfPro => 'Chat-Apps gehören zu Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Nachrichten';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram auf einem anderen Gerät?';

  @override
  String get chatAppsHeroMessage =>
      'Frag nach deinem Tag, speichere Erinnerungen und verwalte Aufgaben über Telegram oder iMessage. Deine Chats bleiben in der App, die du nutzt, und Omi weiß überall, worüber ihr gesprochen habt.';

  @override
  String get chatAppsTryRemind => 'Erinnere mich daran, am Sonntag Mama anzurufen';

  @override
  String get chatAppsChannelsTitle => 'Chat-Apps';

  @override
  String get chatAppsDoesAnswer => 'Beantwortet Fragen zu deinen Gesprächen und Erinnerungen';

  @override
  String chatAppsChannelChats(String app) {
    return '$app-Chats';
  }

  @override
  String get chatAppsIncludedWithPro => 'IN OMI PRO ENTHALTEN';

  @override
  String get chatAppsLink => 'Link';

  @override
  String get chatAppsNeverMessagesOthers => 'Schreibt nie in deinem Namen anderen Leuten';

  @override
  String get chatAppsNotConnectedTitle => 'Nicht verbunden';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Deine Chats mit Omi werden auch von Telegram gespeichert. Omi antwortet nur dir, nie anderen Leuten, und du kannst die Verbindung jederzeit trennen.';

  @override
  String get chatAppsProblemOffline => 'Du bist offline. Prüfe deine Verbindung und versuche es erneut.';

  @override
  String get chatAppsIMessageSubtitle => 'Schreib Omi von deiner Telefonnummer';

  @override
  String get chatAppsPrivateMemories => 'Private Erinnerungen in der App behalten';

  @override
  String get chatAppsConnectTelegramTitle => 'Telegram verbinden';

  @override
  String get chatAppsInsightsSubtitle => 'Lass Omi dir hier eine Zusammenfassung oder eine Erkenntnis senden.';

  @override
  String get chatAppsTelegramWaiting => 'Warte darauf, dass du in Telegram auf „Starten“ tippst …';

  @override
  String get chatAppsEntrySubtitle => 'Sprich mit Omi in den Apps, die du jeden Tag nutzt.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Verbunden als $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Speichere Erinnerungen und verwalte Aufgaben direkt im Chat';

  @override
  String get chatAppsConnectIMessageTitle => 'Schreib Omi zum Verbinden';

  @override
  String get chatAppsWaitingMessage =>
      'Sende die Nachricht in der App „Nachrichten“. Dieser Bildschirm aktualisiert sich, sobald Omi sie erhält.';

  @override
  String get chatAppsShowInApp => 'Diese Chats in der Omi-App anzeigen';

  @override
  String get chatAppsCodeExpiredMessage => 'Hol dir einen neuen Code und sende ihn in der App „Nachrichten“.';

  @override
  String get chatAppsNoMessages => 'Keine Nachrichten';

  @override
  String get chatAppsHeroTitle => 'Chatte mit Omi, wo du sowieso chattest';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage und mehr';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Code läuft ab in $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Diese Chat-App wurde getrennt.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi antwortet nur dir. Omi schreibt nie zuerst.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Beim Trennen wird der Verlauf gelöscht, den Omi für $app speichert.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Schreib Omi jederzeit in $app.';
  }

  @override
  String get chatAppsTryAsking => 'Frag zum Beispiel';

  @override
  String get chatAppsTelegramStepReturn => 'Komm hierher zurück. Wir bestätigen, dass es geklappt hat.';

  @override
  String get chatAppsDoesFiles => 'Sendet und empfängt Dateien, Fotos und Sprachnachrichten';

  @override
  String get chatAppsTryWeek => 'Fasse meine Woche in drei Zeilen zusammen';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Deine $app-Chats bleiben in $app. Omi weiß trotzdem, worüber ihr in der App und in deinen anderen Chat-Apps gesprochen habt.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp kommt bald';

  @override
  String get chatAppsCodeExpiredTitle => 'Dieser Code ist abgelaufen';

  @override
  String get chatAppsProblemUnavailable => 'Chat-Apps sind für dein Konto noch nicht verfügbar.';

  @override
  String get chatAppsWhatOmiDoes => 'Was Omi in Chat-Apps macht';

  @override
  String get chatAppsVoiceNotes => 'Sprachnachrichten';

  @override
  String get chatAppsNotAvailableYet => 'Noch nicht verfügbar';

  @override
  String get chatAppsOpenMessagesAgain => 'Nachrichten erneut öffnen';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Verbunden am $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Warte auf deine Nachricht';

  @override
  String get chatAppsEntryTitle => 'Mit Omi chatten';

  @override
  String get chatAppsTelegramStepOpen => 'Tippe unten auf „Telegram öffnen“';

  @override
  String get chatAppsShowInAppOn => 'Ein: Sie erscheinen in der Omi-App als Chats, die du nur lesen kannst.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return '$app trennen';
  }

  @override
  String get chatAppsTelegramStepStart => 'Tippe in deinem Chat mit Omi auf „Starten“';

  @override
  String get chatAppsLocked => 'Erfordert Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Hallo Omi, Verknüpfungscode $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Chat in $app';
  }

  @override
  String get chatAppsContactsApp => 'Kontakte';

  @override
  String get chatAppsCodeNote => 'Der Code funktioniert nur einmal und läuft in 10 Minuten ab.';

  @override
  String get chatAppsMoreComing => 'Weitere Apps folgen.';

  @override
  String get chatAppsInTheMeantime => 'In der Zwischenzeit';

  @override
  String get chatAppsGetNewCode => 'Neuen Code holen';

  @override
  String get chatAppsNotifyMe => 'Benachrichtige mich';

  @override
  String get chatAppsPrefilled => 'Vorausgefüllt';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Hat sich nichts geöffnet? Schreib das an $address';
  }

  @override
  String get chatAppsLinkExpired => 'Der Link ist abgelaufen. Tippe auf „Telegram öffnen“, um einen neuen zu erhalten.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'An: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return '„$task“ als erledigt markieren?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Aufgabe „$task“ entfernen?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Ist „$name“ dieselbe Person wie „$other“?';
  }

  @override
  String get reviewProposalMergeMemories => 'Zwei doppelte Erinnerungen zusammenführen?';

  @override
  String get reviewProposalMemory => 'Diese Erinnerung aktualisieren?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Zusammenfassung für „$name“ aktualisieren?';
  }

  @override
  String get reviewProposalGeneric => 'Diese vorgeschlagene Korrektur übernehmen?';

  @override
  String get reviewProposalApply => 'Übernehmen';

  @override
  String get reviewProposalSuggested => 'Vorschlag';

  @override
  String get reviewQuestionOutOfDate => 'Diese Frage ist nicht mehr aktuell, daher wurde nichts geändert.';

  @override
  String get reviewProposalConflict =>
      'Das hat sich geändert, seit Dream es vorgeschlagen hat. Es wurde nichts übernommen.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Einträge',
      one: '1 Eintrag',
      zero: 'Keine Einträge',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Empfohlen';

  @override
  String get paywallNoPlans => 'Pläne sind gerade nicht verfügbar. Versuche es in einer Minute erneut.';

  @override
  String get paywallOtherPlans => 'Alle Pläne anzeigen';

  @override
  String get paywallComparePlans => 'Pläne ansehen';

  @override
  String get paywallYourPlan => 'Dein Plan';

  @override
  String get paywallNotNow => 'Nicht jetzt';

  @override
  String get paywallTryAgain => 'Erneut versuchen';

  @override
  String get paywallManageBilling => 'Abrechnung verwalten';

  @override
  String get paywallLoadError => 'Pläne konnten nicht geladen werden. Prüfe deine Verbindung und versuche es erneut.';

  @override
  String get paywallPlans => 'Pläne';

  @override
  String get firstCaptureTitle => 'How will you capture?';

  @override
  String get firstCaptureDescription => 'Choose how you want to capture your first conversation.';

  @override
  String get firstCaptureOmi => 'I Have an Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Verbinde dein Omi';

  @override
  String get firstCaptureConnectDescription =>
      'Kopple dein Omi und es zeichnet deine Gespräche den ganzen Tag auf, ohne dass du etwas tun musst.';

  @override
  String get firstCaptureConnect => 'Mein Omi verbinden';

  @override
  String get firstCaptureNoDevice => 'Ich habe noch kein Omi';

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
  String get pairingBluetoothOff => 'Schalte Bluetooth auf deinem Telefon ein und versuche es erneut.';

  @override
  String get pairingBluetoothPermission =>
      'Erlaube Omi in den Einstellungen den Zugriff auf Bluetooth und versuche es erneut.';

  @override
  String get pairingNearbyPermission =>
      'Erlaube Omi in den Einstellungen den Zugriff auf Geräte in der Nähe und versuche es erneut.';

  @override
  String get pairingLocationPermission =>
      'Erlaube Omi in den Einstellungen den Standortzugriff, damit dieses Telefon dein Gerät finden kann, und versuche es erneut.';

  @override
  String get pairingNotFoundOrDropped =>
      'Dein Omi ist nicht erreichbar. Achte darauf, dass es geladen ist, nah an deinem Telefon liegt und sein Licht blinkt, und versuche es erneut.';

  @override
  String get pairingBondRecovery =>
      'Entferne Omi in den Bluetooth-Einstellungen deines Telefons und versuche dann erneut, es zu koppeln.';

  @override
  String get pairingHowTo => 'So funktioniert das Koppeln';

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
  String get paywallOutlineHeadline => 'Verpasse nie wieder ein Wort.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/Jahr',
        'other': '/Monat',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/Jahr',
        'other': '/Monat',
      },
    );
    return '$days Tage kostenlos, danach $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallTrialHeadline => 'So funktioniert deine kostenlose Testphase.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Unbegrenzte Zusammenfassungen, für immer gespeichert';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Jedes Gespräch wird zu einer übersichtlichen Zusammenfassung mit nächsten Schritten, damit nichts vergessen wird.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Erstklassige Transkription';

  @override
  String get paywallTrialChipDetails => 'Erfasst mehr Details';

  @override
  String get paywallTrialChipSpeakers => 'Unterscheidet Sprecher';

  @override
  String get paywallTrialChipNoise => 'Funktioniert in lauten Umgebungen';

  @override
  String get paywallTrialChipAccents => 'Versteht Akzente';

  @override
  String get paywallTrialChipJargon => 'Kennt deine Fachbegriffe und Namen';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Sprechernamen, automatisch erkannt';

  @override
  String get paywallTrialSlideAskTitle => 'Unbegrenzt Fragen stellen, über alle Gespräche hinweg';

  @override
  String get paywallTrialBubbleFollowUp => 'Entwirf eine Follow-up-E-Mail zu diesem Meeting.';

  @override
  String get paywallTrialBubbleConflicts => 'Widerspricht das etwas, das John am Dienstag gesagt hat?';

  @override
  String get paywallTrialBubbleBlockers => 'Finde alles, was uns ausbremsen könnte.';

  @override
  String get paywallTrialSlideAppsTitle => 'Funktioniert mit deinen Lieblings-Apps';

  @override
  String get paywallTrialTodayTitle => 'Heute';

  @override
  String get paywallTrialTodayBody => 'Alles in Pro ist freigeschaltet.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days Tage kostenlos';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days Tage Omi Pro, auf uns.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'In $days Tagen';
  }

  @override
  String get paywallTrialEndsBody => 'Testphase endet. Ihnen wird der Betrag berechnet, wenn Sie nicht kündigen.';

  @override
  String get paywallTrialFeatureModels => 'Die neuesten KI-Modelle';

  @override
  String get paywallTrialProofLabel => 'Das sagen andere';

  @override
  String get paywallTrialFeatureAsk => 'Omi unbegrenzt fragen';

  @override
  String get paywallTrialBilledMonthly => 'Monatlich abgerechnet';

  @override
  String get paywallTrialBilledYearly => 'Jährlich abgerechnet';

  @override
  String paywallTrialCta(String price) {
    return 'Starten für $price';
  }

  @override
  String get paywallTrialCodeHint => 'Du hast einen Omi Pro-Code? Gib ihn auf dem nächsten Bildschirm ein.';

  @override
  String get paywallTrialCancelNote => 'Jederzeit kündbar. Keine Gebühren, keine Strafen.';

  @override
  String get paywallMonthlyFallbackTitle => 'Noch nicht bereit für ein ganzes Jahr?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Starte stattdessen monatlich. Dieselben $days Tage kostenlos, danach $price pro Monat. Jederzeit kündbar.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Monatlich kostenlos testen';

  @override
  String paywallTrialStarted(int days) {
    return 'Deine $days-tägige kostenlose Testphase von Omi Pro hat begonnen.';
  }

  @override
  String get paywallCancelAnytime => 'Jederzeit kündbar.';

  @override
  String get connectAnAgent => 'Agent verbinden';

  @override
  String syncCardSyncingAmount(String amount) {
    return '$amount Audio werden synchronisiert';
  }

  @override
  String get syncCardSyncingTitle => 'Aufnahmen werden synchronisiert';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Herunterladen von deinem Omi · $done von $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Hochladen · $done von $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount bereit zur Synchronisierung';
  }

  @override
  String get syncDetailsTitle => 'Sync-Details';

  @override
  String get syncDetailsRightNow => 'Aktuell';

  @override
  String get syncDetailsYourOmi => 'Dein Omi';

  @override
  String get syncDetailsTransferSpeed => 'Übertragungsgeschwindigkeit';

  @override
  String get syncDetailsWaitingOnOmi => 'Wartet auf dein Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Wartet auf dieses Handy';

  @override
  String get syncDetailsTranscribing => 'Wird transkribiert';

  @override
  String get syncDetailsAudioFiles => 'Audiodateien';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Hochgeladene Dateien mit ausstehenden Ergebnissen';

  @override
  String get syncDetailsCopy => 'Details für den Support kopieren';

  @override
  String get chatAppsChannelPlanRequired => 'Verfügbar mit Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app ist ausgelastet';
  }

  @override
  String get chatAppsJoinWaitlist => 'Auf die Warteliste';

  @override
  String get chatAppsOnWaitlist => 'Du stehst auf der Warteliste';

  @override
  String get chatAppsWaitlistJoined => 'Du stehst auf der Warteliste. Wir melden uns, sobald ein Platz frei ist.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Alles bereit, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Mittagessen mit Sam, der im Juni nach Lissabon zieht. Du willst die Präsentation bis Freitag ans Team schicken und auf dem Heimweg Milch holen.';

  @override
  String get onboardingActDemoTask1 => 'Präsentation bis Freitag ans Team schicken';

  @override
  String get onboardingActDemoTask2 => 'Auf dem Heimweg Milch holen';

  @override
  String get onboardingActDemoTitle => 'Mittagessen mit Sam';

  @override
  String get onboardingActDictateBody => 'Sag es auf deine Art. Omi erledigt den Rest.';

  @override
  String get onboardingActDictateBodyOmi => 'Sprich einfach. Dein Omi hört zu.';

  @override
  String get onboardingActDictateExample =>
      'Hatte gerade Mittagessen mit Sam, sie zieht im Juni nach Lissabon! Erinnere mich, die Präsentation bis Freitag ans Team zu schicken und auf dem Heimweg Milch zu holen.';

  @override
  String get onboardingActDictateHint => 'Tippe auf den Haken, wenn du fertig bist';

  @override
  String get onboardingActDictateTitle => 'Erzähl Omi von deinem Tag';

  @override
  String get onboardingActIntro => 'Probier Omi aus.';

  @override
  String get onboardingActJustNow => 'Gerade eben';

  @override
  String get onboardingActMicAllow => 'Mikrofon erlauben';

  @override
  String get onboardingActMicBody => 'Damit Omi dich hört, wenn du mit ihm sprichst.';

  @override
  String get onboardingActMicFallbackBody => 'Dein Omi sendet noch keinen Ton. Nutze vorerst dein Handy.';

  @override
  String get onboardingActMicTitle => 'Omi braucht dein Mikrofon';

  @override
  String get onboardingActNoAudioOmi => 'Dein Omi ist nicht zu hören. Ist es an und in der Nähe?';

  @override
  String get onboardingActNoAudioPhone => 'Wir hören dich noch nicht. Sprich etwas lauter.';

  @override
  String get onboardingActNotesLabel => 'Dein Tag, zusammengefasst';

  @override
  String get onboardingActPhoneMic => 'Handymikrofon';

  @override
  String get onboardingActRateTitle => 'Gefällt dir Omi bisher?';

  @override
  String get onboardingActRemembers => 'Omi merkt es sich, damit du es nicht musst';

  @override
  String get onboardingActSavedToTasks => 'In deinen Aufgaben gespeichert';

  @override
  String get onboardingActTasksLabel => 'Omi hat deine To-dos erkannt';

  @override
  String get onboardingActWriting => 'Wird zusammengefasst…';

  @override
  String get onboardingActYourWords => 'Das hast du gesagt';

  @override
  String get onboardingConnectOmi => 'Omi verbinden';

  @override
  String get onboardingConnectTapToConnect => 'Tippe auf dein Omi, um es zu verbinden.';

  @override
  String get onboardingNoOmiYet => 'Hast du dein Omi noch nicht?';

  @override
  String get onboardingOmiNotOrdered => 'Noch nicht bestellt';

  @override
  String get onboardingOmiOrdered => 'Ich habe es bestellt';

  @override
  String get onboardingPermissionTapToFix => 'Zum Beheben tippen';

  @override
  String get onTheWayTitle => 'In Arbeit';

  @override
  String get onTheWayAlmostReady => 'Fast fertig';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen',
      one: '1 Aufnahme',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Noch keine Aktivität';

  @override
  String get activityNewSemantics => 'Aktivität, neue Einträge';

  @override
  String get activityLoadFailed => 'Nicht alle Aktivitäten konnten geladen werden';

  @override
  String get activityNewItem => 'Neu';

  @override
  String get activityNeedsAttention => 'Braucht Aufmerksamkeit';

  @override
  String get activityRetryAll => 'Alle erneut versuchen';

  @override
  String get activityAttentionStorageUnknownTitle => 'Speicher kann nicht geprüft werden';

  @override
  String get activityAttentionStorageSubtitle => 'Aufnahmen pausiert';

  @override
  String get activityAttentionUploadStalledTitle => 'Upload hängt fest';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen warten',
      one: '1 Aufnahme wartet',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Notizen erneut erstellen';

  @override
  String get attentionSummaryFailed => 'Dieses Gespräch konnte nicht zusammengefasst werden';

  @override
  String get activityAttentionSemantics => 'Aktivität, Aufmerksamkeit erforderlich';

  @override
  String connectAgentLastUsed(String time) {
    return 'Zuletzt verwendet: $time';
  }

  @override
  String get connectAgentDevelopers => 'MCP- und API-Schlüssel für Entwickler';

  @override
  String get connectAgentLoadFailed => 'Deine Verbindungen konnten nicht geladen werden.';

  @override
  String get connectAgentActionFailed => 'Etwas ist schiefgelaufen. Versuch es noch einmal.';

  @override
  String get connectChatGptTitle => 'ChatGPT verbinden';

  @override
  String get connectChatGptStepOpen => 'Wir öffnen Omi in ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Tippe auf „Verbinden“ und melde dich dann bei Omi an';

  @override
  String get connectChatGptStepReturn => 'Kehre zu Omi zurück';

  @override
  String get openChatGpt => 'ChatGPT öffnen';

  @override
  String get chatGptConnectedEverywhere => 'Auf Telefon und Computer verbunden';

  @override
  String get tryAskingChatGpt => 'Frag ChatGPT zum Beispiel';

  @override
  String get tryAskingChatGptFooter => 'Tippe auf eine Frage, um ChatGPT damit zu öffnen.';

  @override
  String get chatGptExampleMeetings => 'Was habe ich in den gestrigen Meetings zugesagt?';

  @override
  String get chatGptExampleTasks => 'Mach aus meinen offenen Omi-Aufgaben einen Plan für diese Woche.';

  @override
  String get chatGptExampleGoals => 'Was weiß Omi über meine Ziele?';

  @override
  String get disconnectChatGpt => 'ChatGPT trennen';

  @override
  String get disconnectChatGptQuestion => 'ChatGPT trennen?';

  @override
  String get disconnectChatGptMessage =>
      'ChatGPT kann deine Omi-Erinnerungen, -Gespräche und -Aufgaben dann nicht mehr lesen.';

  @override
  String connectAgentNamed(String name) {
    return '$name verbinden';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Schlüssel „$name“ erstellt';
  }

  @override
  String get connectAgentPrepareFailed =>
      'Schlüssel konnte nicht erstellt werden. Prüfe deine Verbindung und versuch es erneut.';

  @override
  String get copyPrompt => 'Prompt kopieren';

  @override
  String connectAgentActiveTitle(String name) {
    return '$name ist verbunden';
  }

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Schlüssel von $name widerrufen?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name verliert sofort den Zugriff auf dein Omi-Gedächtnis.';
  }

  @override
  String get reconnect => 'Erneut verbinden';

  @override
  String get chatGptNeedsReconnect => 'Benötigt mehr Zugriff. Zum Beheben erneut verbinden.';

  @override
  String connectAgentWaitingTitle(String name) {
    return '$name ist noch nicht verbunden';
  }

  @override
  String get summaryNotSummarizedYet => 'Noch nicht zusammengefasst';

  @override
  String get summaryEmptyStateBody =>
      'Omi kann aus diesem Gespräch einen Überblick, Kernpunkte und Aufgaben erstellen.';

  @override
  String get summaryWithOmi => 'Mit Omi zusammenfassen';

  @override
  String summaryWithTemplate(String name) {
    return 'Mit $name zusammenfassen';
  }

  @override
  String get summaryUseDifferentTemplate => 'Andere Vorlage verwenden';

  @override
  String get summaryFromTheTranscript => 'Aus dem Transkript';

  @override
  String get summaryReadFullTranscript => 'Ganzes Transkript lesen';

  @override
  String get summarySheetTitle => 'Zusammenfassen mit';

  @override
  String get summaryOmiTemplateSubtitle => 'Überblick, Kernpunkte und Aufgaben';

  @override
  String get summaryYourTemplates => 'Deine Vorlagen';

  @override
  String get summarySuggestedTemplates => 'Vorgeschlagen für dieses Gespräch';

  @override
  String get summaryBrowseTemplates => 'Vorlagen durchsuchen';

  @override
  String get summaryCreateYourOwn => 'Eigene erstellen';

  @override
  String get summaryUseForNewConversations => 'Als meinen Standard festlegen';

  @override
  String get summaryTemplatesLoadFailed => 'Deine Vorlagen konnten nicht geladen werden. Omi funktioniert trotzdem.';

  @override
  String get summaryNoTemplatesYet =>
      'Du hast noch keine Vorlagen hinzugefügt. Sieh dir einige an oder erstelle eine eigene.';

  @override
  String summarySummarizingWith(String name) {
    return 'Wird mit $name zusammengefasst…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name ist nicht fertig geworden';
  }

  @override
  String get summaryTemplateFailedBody => 'Die Vorlage hat für dieses Gespräch keine Zusammenfassung geliefert.';

  @override
  String get summaryWithOmiInstead => 'Stattdessen mit Omi zusammenfassen';

  @override
  String get summaryBusyTitle => 'Wird noch verarbeitet';

  @override
  String get summaryBusyBody =>
      'Omi arbeitet bereits an diesem Gespräch. Die Zusammenfassung erscheint hier, sobald sie fertig ist.';

  @override
  String get summaryTranscriptionPendingTitle => 'Noch nicht transkribiert';

  @override
  String get summaryTranscriptionPendingBody => 'Die Zusammenfassung erscheint, sobald das Transkript fertig ist.';

  @override
  String get summaryCheckAgain => 'Erneut prüfen';

  @override
  String get summaryLimitTitle => 'Limit für Zusammenfassungen erreicht';

  @override
  String get summaryLimitBody =>
      'Du hast in der letzten Stunde mehrere Zusammenfassungen neu erstellt. Versuche es später erneut.';

  @override
  String get summaryFailedTitle => 'Zusammenfassung fehlgeschlagen';

  @override
  String get summaryProviderQuota => 'Lade dein Guthaben beim KI-Anbieter auf oder prüfe dein Kontingent.';

  @override
  String get summaryProviderRateLimit =>
      'Dein KI-Anbieter begrenzt die Anzahl der Anfragen pro Zeitraum. Versuche es später erneut.';

  @override
  String get summaryProviderInvalidKey => 'Aktualisiere den API-Schlüssel deines KI-Anbieters in den Einstellungen.';

  @override
  String get summaryFailedBody => 'Beim Zusammenfassen dieses Gesprächs ist ein Fehler aufgetreten.';

  @override
  String get noContentToDisplay => 'Kein Inhalt zum Anzeigen';

  @override
  String get processingTakingLonger => 'Arbeitet noch — das dauert länger als üblich.';

  @override
  String get onDeviceAtCapTitle => 'Du hast das Limit für diesen Monat erreicht';

  @override
  String get onDeviceAtCapBody => 'Omi nimmt weiter auf. Wähle, wie der Rest des Monats transkribiert wird.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Dein Kontingent wird am $date zurückgesetzt.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Auf diesem Telefon transkribieren';

  @override
  String get onDeviceIncluded => 'Inklusive';

  @override
  String get onDeviceOptionChargingBody => 'Läuft, während dein Telefon lädt.';

  @override
  String get onDeviceUpgradeBody => 'Upgrade auf Omi Pro für Sprechertrennung und höhere Genauigkeit';

  @override
  String get onDeviceAtCapFooter =>
      'So oder so geht nichts verloren. Du kannst das unter Einstellungen › Transkription ändern.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Schritt $step von $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi lädt einmalig ein Sprachmodell herunter. Danach werden deine Aufnahmen direkt hier in Text umgewandelt, ohne auf dein Kontingent angerechnet zu werden.';

  @override
  String get onDeviceSpeechModel => 'Sprachmodell';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Download über WLAN · $percent %';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Wird heruntergeladen · $percent %';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Noch etwa $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Warten auf WLAN';

  @override
  String get onDeviceDownloadFailed => 'Download nicht abgeschlossen';

  @override
  String get onDeviceModelNotDownloaded => 'Nicht heruntergeladen';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Installiert · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Auf diesem Telefon noch nicht verfügbar';

  @override
  String get onDeviceSetupKeepRecording => 'Nimm während des Downloads ruhig weiter auf. Nichts muss darauf warten.';

  @override
  String get onDeviceSetupAudioStays => 'Audio bleibt auf Ihrem Telefon, bis es transkribiert ist.';

  @override
  String get onDeviceWifiOnly => 'Nur über WLAN herunterladen';

  @override
  String get onDeviceDownloadModel => 'Sprachmodell herunterladen';

  @override
  String get onDeviceScheduleTitle => 'Transkriptionszeitpunkt';

  @override
  String get onDeviceScheduleHeadline => 'Wann soll Omi transkribieren?';

  @override
  String get onDeviceScheduleBody => 'Du kannst das jederzeit ändern.';

  @override
  String get onDeviceScheduleCharging => 'Beim Laden';

  @override
  String get onDeviceScheduleChargingBody => 'Transkripte erscheinen nach dem Anschließen, meist über Nacht.';

  @override
  String get onDeviceBatteryAlmostNone => 'Akku: kaum Verbrauch';

  @override
  String get onDeviceScheduleHours => 'Alle paar Stunden';

  @override
  String get onDeviceScheduleHoursBody =>
      'Holt im Akkubetrieb in kurzen Schüben auf, sodass Transkripte selten mehr als ein paar Stunden zurückliegen.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Akku: etwa $percent % pro Tag';
  }

  @override
  String get onDeviceScheduleLive => 'Während du sprichst';

  @override
  String get onDeviceScheduleLiveBody => 'Transkribiert regelmäßig, während Omi geöffnet ist.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Akku: etwa $percent % pro Gesprächsstunde';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration noch nicht transkribiert';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Sie sind fertig, nachdem du dein Telefon ans Ladegerät angeschlossen hast. Die Aufnahme läuft normal weiter.';

  @override
  String get onDeviceQueueHoursBody => 'Omi holt alle paar Stunden auf. Die Aufnahme läuft normal weiter.';

  @override
  String get onDeviceQueueLowBatteryBody =>
      'Wartet wegen niedrigen Akkustands auf ein Ladegerät. Die Aufnahme läuft normal weiter.';

  @override
  String get onDeviceTranscribeNow => 'Jetzt transkribieren';

  @override
  String get onDeviceUsesBattery => 'Verbraucht Akku';

  @override
  String get onDeviceTranscribing => 'Wird transkribiert…';

  @override
  String get onDeviceWaitingForCharger => 'Wartet aufs Laden';

  @override
  String get onDeviceWaitingToTranscribe => 'Wartet auf Transkription';

  @override
  String get onDeviceWaitingForSetup => 'Gespeichert, wartet auf Einrichtung';

  @override
  String get onDeviceTranscribedOnIphone => 'Auf diesem iPhone transkribiert';

  @override
  String get onDeviceTranscribedOnPhone => 'Auf diesem Telefon transkribiert';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Auf diesem iPhone transkribiert und zusammengefasst';

  @override
  String get onDeviceSummarizedByCloud => 'Zusammengefasst von Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Warum das auf deinem Telefon passiert ist';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'Du hast das Limit für diesen Monat erreicht, deshalb hat Omi das auf deinem Telefon transkribiert.';

  @override
  String get onDeviceWhySavingLiveHours =>
      'Du hast dich entschieden, auf diesem Telefon zu transkribieren, um dein Kontingent zu schonen.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Auch die Zusammenfassung wurde auf diesem iPhone erstellt.';

  @override
  String get onDeviceWhyNoSummary => 'Du behältst alles auf diesem Telefon, daher gibt es keine Zusammenfassung.';

  @override
  String get onDeviceWhyCloudTitle => 'Warum Omi Cloud diese Zusammenfassung erstellt hat';

  @override
  String get onDeviceWhyCloudIphone =>
      'Dieses iPhone kann nicht selbst zusammenfassen (dafür ist ein iPhone 15 Pro oder neuer nötig). Das Transkript wurde auf Ihrem Telefon erstellt, und nur der Text wurde zum Zusammenfassen an Omi gesendet. Es wird nicht auf Ihre Nutzung angerechnet.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Dieses Telefon kann nicht selbst zusammenfassen. Das Transkript wurde auf Ihrem Telefon erstellt, und nur der Text wurde zum Zusammenfassen an Omi gesendet. Es wird nicht auf Ihre Nutzung angerechnet.';

  @override
  String get onDeviceRedoWithCloud => 'Mit Omi Cloud neu erstellen';

  @override
  String get onDeviceRedoHint => 'Upgrade auf Omi Pro für Sprechertrennung und höhere Genauigkeit';

  @override
  String get onDeviceKeepEverything => 'Alles auf diesem Telefon behalten';

  @override
  String get onDeviceKeepEverythingSubtitle => 'Nur Transkripte, keine Zusammenfassungen';

  @override
  String get onDeviceAfterLiveHours => 'Wenn du dein Limit erreichst';

  @override
  String get onDeviceWhen => 'Wann';

  @override
  String get onDeviceSummaries => 'Zusammenfassungen';

  @override
  String get onDeviceSummariesOnIphone => 'Auf diesem iPhone';

  @override
  String get onDeviceSummariesCloud => 'Durch Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Immer auf diesem Telefon transkribieren';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Schont dein Kontingent. Keine Sprecher-Bezeichnungen.';

  @override
  String get onDeviceOnThisPhone => 'Auf diesem Telefon';

  @override
  String get onDeviceAudioWaiting => 'Wartendes Audio auf dem Telefon';

  @override
  String get onDeviceRemoveModel => 'Sprachmodell entfernen';

  @override
  String get onDeviceRemoveModelTitle => 'Sprachmodell entfernen?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Aufnahmen warten auf diesem Telefon, bis du das Modell erneut herunterlädst oder dein Kontingent zurückgesetzt wird.';

  @override
  String get onDeviceRemove => 'Entfernen';

  @override
  String get onDeviceFinishSetupTitle => 'Einrichtung abschließen, um Transkripte zu sehen';

  @override
  String get onDeviceFinishSetupBody =>
      'Du hast das Limit für diesen Monat erreicht. Omi nimmt weiter auf und speichert das Audio auf deinem Telefon. Lade das Sprachmodell herunter, dann holt Omi alles nach.';

  @override
  String onDeviceDownloadSize(String size) {
    return '$size Download';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Dieses Telefon kann das Sprachmodell noch nicht ausführen. Das Audio bleibt gespeichert, bis dein Kontingent zurückgesetzt wird oder du upgradest.';

  @override
  String get onDeviceEntrySubtitle => 'Wenn du dein Limit erreichst, auf diesem Telefon transkribieren';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% verbraucht · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% verbraucht · noch etwa $hours Stunden Aufnahme · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Mehr Nutzung holen';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Spracherkennung wird vorbereitet · $percent %';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Aufnahme, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Wartet auf Transkription';
  }

  @override
  String get heldAudioLiveTitle => 'Cloud-Transkription pausiert';

  @override
  String get heldAudioLiveBody => 'Sie haben das Limit für diesen Monat erreicht. Omi nimmt weiter auf.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes Min. seit dem Limit aufgenommen';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration warten';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration warten auf Transkription';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'und $count weitere',
      one: 'und 1 weitere',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Deine wartenden Aufnahmen werden transkribiert';

  @override
  String get processingPaused => 'Verarbeitung pausiert. Du hast das Limit für diesen Monat erreicht.';

  @override
  String get processingStored =>
      'Deine Aufnahmen und Transkripte sind gespeichert. Wartende Aufnahmen bleiben gespeichert, bis du ihre Verarbeitung auswählst.';

  @override
  String processingWaiting(String duration, String percent) {
    return '$duration in der Warteschlange · Jetzt verarbeiten verbraucht etwa $percent% dieses Monats';
  }

  @override
  String processingEstimate(String hours, String percent) {
    return 'Etwa $hours Stunden Verarbeitung · $percent% des Kontingents dieses Monats.';
  }

  @override
  String get processingNewestFirst =>
      'Wir verarbeiten zuerst die neuesten Aufnahmen, soweit das Kontingent reicht. Der Rest wartet weiter.';

  @override
  String get processingAction => 'Wartende Aufnahmen verarbeiten';

  @override
  String get processingProgress => 'Deine wartenden Aufnahmen werden verarbeitet…';

  @override
  String get waitingForTranscriptionAllowance => 'Warten auf verfügbares Transkriptionskontingent';

  @override
  String get processingDeferred => 'Wartet auf Verarbeitung';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Gespräche warten',
      one: '1 Gespräch wartet',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return '$saved von $total des Audios gespeichert';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi nimmt weiter auf';

  @override
  String get episodeNow => 'Jetzt';

  @override
  String episodeLiveFor(String duration) {
    return 'Live · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Momente',
      one: '1 Moment',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Momente';

  @override
  String get episodeFollowUps => 'Nächste Schritte';

  @override
  String get episodeOpenTranscript => 'Transkript öffnen';

  @override
  String get episodeSoFar => 'Bis jetzt';

  @override
  String get episodeUpdatedJustNow => 'Gerade aktualisiert · vollständige Notizen, sobald es endet';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Vor $minutes Min. aktualisiert · vollständige Notizen, sobald es endet';
  }

  @override
  String get episodeNotesUnavailable =>
      'Die laufenden Notizen werden nicht aktualisiert. Sieh dir vorerst das Transkript an.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Aufnahme · $duration';
  }

  @override
  String get episodePrevious => 'Vorherige Episode';

  @override
  String captureChunksPending(int pending) {
    return 'Ausstehende Abschnitte: $pending';
  }

  @override
  String get episodeNotesSoon => 'Notizen erscheinen nach den ersten Gesprächsminuten.';

  @override
  String get episodeWrapUpNow => 'Jetzt abschließen';

  @override
  String get episodeWrapsUpHint => 'Omi schließt das ab, sobald du zu etwas anderem übergehst';

  @override
  String episodeTaskCaptured(String text) {
    return 'Aufgabe erkannt: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Terminerinnerung erkannt: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Aufgabe gespeichert: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return '$duration von deinem Omi werden ergänzt';
  }

  @override
  String get episodeListeningNow => 'Omi hört gerade zu';

  @override
  String get deviceHeardToday => 'Heute gehört';

  @override
  String get deviceToSync => 'zu synchronisieren';

  @override
  String get deviceRightNow => 'Aktuell';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Live-Episode · $duration';
  }

  @override
  String get deviceCatchingUp => 'Wird nachgeholt';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done von $total Min.';
  }

  @override
  String get deviceControls => 'Steuerung';

  @override
  String homeBackgroundLine(String items) {
    return 'Außerdem: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Drücke die Taste an deinem Omi';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Einmal kurz drücken. Dann frag, was du willst.';

  @override
  String get deviceOnboardingAskNowTitle => 'Stell deine Frage';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Sprich es laut aus. Omi hört zu.';

  @override
  String get deviceOnboardingPressAgainHint => 'Fertig? Drücke die Taste erneut zum Senden.';

  @override
  String trialUpsellTitle(int days) {
    return 'Teste Omi Pro $days Tage kostenlos';
  }

  @override
  String get trialUpsellCardNote => 'Füge eine Karte hinzu, um zu starten. Heute zahlst du nichts.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Nach $days Tagen startet dein bezahltes Abo zum Preis unten, außer du kündigst vorher. Kündigen unter Einstellungen > Abonnement & Nutzung.';
  }

  @override
  String trialUpsellClaim(int days) {
    return '$days-Tage-Test sichern';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Starte deine $days-tägige Gratis-Testphase';
  }

  @override
  String get pairingPowerOnTitle => 'Schalte dein Omi ein';

  @override
  String get pairingPowerOnSubtitle => 'Drücke einmal die Taste und halte es nah an dein Telefon.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Das war\'s. Omi nimmt deine Gespräche weiter im Hintergrund auf.';

  @override
  String get noThanks => 'Nein, danke';

  @override
  String get recapInTheBackground => 'Im Hintergrund';

  @override
  String retentionOfferAccept(int percent) {
    return 'Bleiben mit $percent% Rabatt';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Bleib und zahle $price pro Monat für die nächsten $months Monate.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Erledigt. $percent% Rabatt für die nächsten $months Monate.';
  }

  @override
  String get othersSpeakerLabel => 'Andere';

  @override
  String get livePreviewListening => 'Omi hört zu… deine Worte erscheinen hier, während du sprichst.';

  @override
  String get livePreviewStarting => 'Live-Vorschau wird gestartet…';

  @override
  String get openLoopAnswerDone => 'Erledigt';

  @override
  String get openLoopAnswerRemind => 'Später erinnern';

  @override
  String get openLoopAnswerDrop => 'Verwerfen';

  @override
  String get syncRejectionInvalidDate => 'Ungültiges Aufnahmedatum';

  @override
  String get syncDeleteKeptUploading => 'Einige Teile werden noch hochgeladen und wurden behalten';

  @override
  String get syncRejectionServer => 'Vom Server abgelehnt';

  @override
  String get syncRejectionTooLarge => 'Zu groß';

  @override
  String get syncCardUploadsPaused => 'Uploads wurden kurzzeitig pausiert. Sie werden automatisch fortgesetzt.';

  @override
  String episodeContinues(Object title) {
    return 'Setzt „$title“ fort';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· seit $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Notizen beginnen, wenn das endgültige Transkript ankommt.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Endgültiges Transkript etwa $duration im Rückstand';
  }

  @override
  String get livePreviewCatchingUp => 'Endgültiges Transkript holt auf';

  @override
  String get livePreviewNoEngineBody => 'Deine Worte erscheinen hier ein bis zwei Minuten nachdem du sie gesagt hast.';

  @override
  String get livePreviewOnPhoneDivider => 'Gerade eben, auf diesem Telefon';

  @override
  String get livePreviewTurnOnLiveText => 'Live-Text aktivieren';

  @override
  String get onTheWayUploadsByItself =>
      'Wird von selbst hochgeladen. Die Gespräche entstehen, sobald die Aufnahmen ankommen.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Wird von selbst hochgeladen, sobald du wieder online bist. Die Gespräche entstehen, sobald die Aufnahmen ankommen.';

  @override
  String get onTheWayDayUploading => 'Wird hochgeladen';

  @override
  String get onTheWayDayNext => 'Als Nächstes';

  @override
  String get onTheWayDayQueued => 'In der Warteschlange';

  @override
  String get onTheWayNoDate => 'Ohne Datum';

  @override
  String get onTheWayFootnote =>
      'Fehlgeschlagene Aufnahmen werden im Hintergrund weiter versucht. Alles, was wir nicht transkribieren können, wird uns automatisch gemeldet.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count Aufnahmen wurden noch nicht hochgeladen. Wenn du sie jetzt löschst, gehen sie verloren — lass die App geöffnet, bis der Upload abgeschlossen ist.',
      one:
          '1 Aufnahme wurde noch nicht hochgeladen. Wenn du sie jetzt löschst, geht sie verloren — lass die App geöffnet, bis der Upload abgeschlossen ist.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Sieh dir an, was mit deinen Daten passiert, bevor du gehst.';

  @override
  String get deletePauseConfirmation => 'Omi ist pausiert. Du kannst die Aufnahme jederzeit fortsetzen.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen werden noch verarbeitet. Sie bleiben in Ihrem Konto noch ',
      one: '1 Aufnahme wird noch verarbeitet. Sie bleibt in Ihrem Konto noch ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days Tage gespeichert.',
      one: '1 Tag gespeichert.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Deine Erinnerungen und Gespräche werden nach $days Tagen gelöscht.',
      one: 'Deine Erinnerungen und Gespräche werden nach 1 Tag gelöscht.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Deine Apps und Integrationen werden sofort getrennt.';

  @override
  String get deleteSubscriptionImmediately => 'Dein Abo wird sofort gekündigt.';

  @override
  String get deleteRestoreTitle => 'Dein Konto ist zur Löschung vorgemerkt';

  @override
  String get deleteRestoreSubtitle =>
      'Du hast es dir anders überlegt? Stelle dein Konto wieder her, bevor es gelöscht wird.';

  @override
  String get deleteRestoreKeepData => 'Stelle deine Erinnerungen und Gespräche wieder her.';

  @override
  String get deleteRestoreBillingNotice =>
      'Dein Abo bleibt gekündigt. Verbinde Apps und Integrationen nach der Wiederherstellung erneut.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Du hast noch $days Tage, um dein Konto wiederherzustellen.',
      one: 'Du hast noch 1 Tag, um dein Konto wiederherzustellen.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Mein Konto wiederherstellen';

  @override
  String get deleteFinishButton => 'Löschung abschließen';

  @override
  String get deleteFinishNowButton => 'Mein Konto jetzt löschen';

  @override
  String get deleteFinishNowWarning =>
      'Dadurch endet der Wiederherstellungszeitraum. Dein Konto und die darin gespeicherten Aufnahmen werden endgültig gelöscht.';

  @override
  String get deleteRestoreLessThanDayRemaining =>
      'Du hast noch weniger als einen Tag, um dein Konto wiederherzustellen.';

  @override
  String get deleteFinishNowTitle => 'Dein Konto löschen?';

  @override
  String get syncHealthAlerts => 'Synchronisierungswarnungen';

  @override
  String get syncHealthAlertsDescription => 'Warne, wenn Omi länger als einen Tag keine Aufnahmen synchronisiert hat';

  @override
  String get syncStallAlertTitle => 'Omi synchronisiert nicht';

  @override
  String syncStallAlertBody(int hours) {
    return 'Seit über $hours Stunden wurden keine Aufnahmen von deinem Omi synchronisiert. Öffne Omi, um die Verbindung deines Geräts zu prüfen.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi synchronisiert nicht';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Seit über $hours Stunden keine synchronisierten Aufnahmen';
  }

  @override
  String get yearlySwitchTitle => 'Zu jährlich wechseln';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Sparen Sie $amount pro Jahr';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Sparen Sie $amount pro Jahr mit jährlicher Zahlung';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Jährlich: $monthly/Monat im ersten Jahr';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Jährliche Abrechnung: $price im ersten Jahr, danach $yearly pro Jahr';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Gleicher Plan, einmal im Jahr bezahlt';

  @override
  String get yearlySwitchPlanLabel => 'Plan';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price pro Jahr';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Erstes Jahr';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/Monat, $price jährlich';
  }

  @override
  String get yearlySwitchDueToday => 'Heute fällig';

  @override
  String get yearlySwitchRenews => 'Verlängerung';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date für $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Enthält eine Gutschrift für den Rest dieses Monats.';

  @override
  String get yearlySwitchDeclined => 'Zahlung abgelehnt. Sie zahlen weiterhin monatlich.';

  @override
  String get yearlySwitchFailed => 'Wechsel nicht möglich. Sie zahlen weiterhin monatlich.';

  @override
  String get yearlySwitchPreviewFailed => 'Preis konnte nicht geladen werden.';

  @override
  String get yearlySwitchUnavailable => 'Jährliche Zahlung ist für Ihren Plan gerade nicht verfügbar.';

  @override
  String get yearlySwitchDoneTitle => 'Sie zahlen jetzt jährlich';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Heute $amount abgebucht. Verlängerung am $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Sende die Nachricht in $app. Dieser Bildschirm aktualisiert sich, sobald Omi sie erhält.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Hol dir einen neuen Code und sende ihn in $app.';
  }

  @override
  String get episodeWritingNotes => 'Notizen werden geschrieben…';

  @override
  String get homeStepTranscribing => 'Wird transkribiert…';

  @override
  String get episodeWritingNotesDetail => 'Zuerst wird das Transkript fertiggestellt. Du kannst diese Seite verlassen.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Bis $time · vollständige Notizen zum Schluss';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Transkribiert bis $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration gespeichert';
  }

  @override
  String get liveAudioSavedDetail => 'Sprecher und endgültiges Transkript erscheinen hier beim Hochladen.';

  @override
  String get searchNoiseFilter => 'Kurze Clips';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Gespräche',
      one: '1 Gespräch',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Stellen',
      one: '1 Stelle',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Alle $count anzeigen';
  }

  @override
  String get reviewChangeSeeEvidence => 'Belege ansehen';

  @override
  String get reviewChangeViewTask => 'Aufgabe ansehen';

  @override
  String get dreamReportShadowBanner =>
      'Vorschaumodus: Dream zeigt, was es ändern würde, aber in deinem Konto ändert sich noch nichts.';

  @override
  String dreamReportStats(int records, int tokens) {
    return '$records Elemente gelesen · $tokens Tokens';
  }

  @override
  String get dreamReportFeedback => 'An das Omi-Team gemeldet';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count von $limit Durchläufen heute';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Änderungen warten',
      one: '1 Änderung wartet',
      zero: 'Keine Änderungen warten',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ältere Änderungen übersprungen',
      one: '1 ältere Änderung übersprungen',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Meldungen aus Datenschutzgründen zurückgehalten',
      one: '1 Meldung aus Datenschutzgründen zurückgehalten',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → Handy';

  @override
  String get syncStepLabelUpload => 'Upload';

  @override
  String get syncStepLabelTranscribe => 'Transkription';

  @override
  String get syncDetailsForSupport => 'Für den Support';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Auf deinem Telefon entstanden, während du sprichst. Die vollständigen Notizen kommen mit dem endgültigen Transkript.';

  @override
  String get episodeOnThisPhone => 'Auf diesem Telefon';

  @override
  String get livePreviewNoEngineTitle => 'Nimmt sicher auf';

  @override
  String get onTheWayDetailsForSupport => 'Details für den Support';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count kurze Clips ausgeblendet',
      one: '1 kurzer Clip ausgeblendet',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Anzeigen';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count kurze Clips ausblenden',
      one: '1 kurzen Clip ausblenden',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Auf die gesamte Aufnahme anwenden';

  @override
  String get speakerSelectionChanged => 'Die Sprecherzuordnung hat sich geändert. Wähle die Zeilen erneut aus.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Die Aufnahme ist zu groß. Wähle weniger Zeilen in einem Gespräch.',
        'partial': 'Einige Zeilen wurden gespeichert. Wähle die übrigen und versuche es erneut.',
        'other': 'Einige Zeilen wurden gespeichert. Wähle die übrigen und versuche es erneut.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Zeilen nur in den verfügbaren Gesprächen umbenannt.',
      one: '1 Zeile nur in den verfügbaren Gesprächen umbenannt.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Weitere Zeilen dieser Stimme (Aufnahmeumfang unbestätigt)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Wird fertiggestellt…';

  @override
  String get buildAndShareApp => 'Erstellen und teilen Sie Ihre eigene App';

  @override
  String get membersAndCounting => '8000+ Mitglieder und es werden mehr.';

  @override
  String get privacyIntro =>
      'Bei Omi verpflichten wir uns, Ihre Privatsphäre zu schützen. Auf dieser Seite können Sie steuern, wie Ihre Daten gespeichert und verwendet werden.';

  @override
  String get dataProtectionDesc =>
      'Ihre Daten sind standardmäßig durch starke Verschlüsselung gesichert. Überprüfen Sie unten Ihre Einstellungen und zukünftigen Datenschutzoptionen.';

  @override
  String get transcriptionConfig => 'STT-Anbieter konfigurieren';

  @override
  String get importDataConfig => 'Daten aus anderen Quellen importieren';

  @override
  String get understandingSubtitle => 'Verstandene Wörter aus Ihren Unterhaltungen.';

  @override
  String get rememberingSubtitle => 'Fakten und Details, die für Sie erinnert wurden.';

  @override
  String get debugLogsDesc => 'Hilft bei der Diagnose von Problemen';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Dies löscht alle abgeleiteten Daten des Wissensgraphen (Knoten und Verbindungen). Ihre ursprünglichen Erinnerungen bleiben sicher. Der Graph wird mit der Zeit oder bei der nächsten Anfrage neu erstellt.';

  @override
  String get deleteKnowledgeGraphDesc => 'Alle Knoten und Verbindungen löschen';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Wenn unser Modell besser wird, können wir bessere Transkriptionsergebnisse für Ihre Aufnahmen liefern.';

  @override
  String get bestInClassTranscription => 'Erstklassige Transkription ohne Einrichtung';

  @override
  String get optimizedForConversation => 'Für Unterhaltungen optimiert';

  @override
  String get highAccuracy => 'Hohe Genauigkeit';

  @override
  String get privacyFirst => 'Datenschutz zuerst';

  @override
  String get keepGoing => 'Weiter so, Sie machen das großartig';

  @override
  String get personalGrowthJourney => 'Ihre persönliche Wachstumsreise mit KI, die auf jedes Ihrer Worte hört.';

  @override
  String get memoryAllowUse => 'Verwendung erlauben';

  @override
  String get memoryDontUse => 'Nicht verwenden';

  @override
  String get alwaysInContext => 'Immer im Kontext';

  @override
  String get firmwareBatteryAbove15 => 'Batterie über 15%';

  @override
  String get configureSttProvider => 'STT-Anbieter konfigurieren';

  @override
  String get clearAllNodesAndConnections => 'Alle Knoten und Verbindungen löschen';

  @override
  String get welcomeToOmiDescription =>
      'Willkommen bei Omi! Ihr KI-Begleiter ist bereit, Sie bei Gesprächen, Aufgaben und mehr zu unterstützen.';

  @override
  String get conversationsProcessedAutomatically => 'Unterhaltungen werden automatisch verarbeitet';

  @override
  String get getInsightsInstantly => 'Erhalte sofort Einblicke und Zusammenfassungen';

  @override
  String get dailyScoreDescription => 'Ein Score, der Ihnen hilft,\nsich besser auf die Ausführung zu konzentrieren.';

  @override
  String get startConversation => 'Starten Sie ein Gespräch und lassen Sie die Magie beginnen';

  @override
  String get wearableAiCompanion => 'Tragbarer KI-Begleiter';

  @override
  String get organizeAndControlMemories => 'Organisieren und steuern Sie Ihre Erinnerungen';

  @override
  String get setAllMemoriesToPrivate => 'Alle Erinnerungen auf private Sichtbarkeit setzen';

  @override
  String get setAllMemoriesToPublic => 'Alle Erinnerungen auf öffentliche Sichtbarkeit setzen';

  @override
  String get selectPreferredLanguageForBestExperience =>
      'Wählen Sie Ihre bevorzugte Sprache für das beste Omi-Erlebnis';

  @override
  String get enableFeaturesForBestExperience => 'Aktivieren Sie Funktionen für das beste Omi-Erlebnis auf Ihrem Gerät.';

  @override
  String get deliveryTimeDescription => 'Wann Sie Ihre tägliche Zusammenfassung erhalten';

  @override
  String get configureSTTProvider => 'STT-Anbieter konfigurieren';

  @override
  String get setConversationEndDescription => 'Festlegen, wann Gespräche automatisch enden';

  @override
  String get clearNodesDescription => 'Alle Knoten und Verbindungen löschen';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Dadurch werden alle abgeleiteten Wissensgraph-Daten gelöscht. Ihre ursprünglichen Erinnerungen bleiben sicher.';

  @override
  String get createAndShareYourApp => 'Erstellen und teilen Sie Ihre App';

  @override
  String get e2eeDescription =>
      'End-to-End-Verschlüsselung ist der Goldstandard für Datenschutz. Wenn aktiviert, werden Ihre Daten auf Ihrem Gerät verschlüsselt, bevor sie an unsere Server gesendet werden. Das bedeutet, dass niemand, nicht einmal Omi, auf Ihre Inhalte zugreifen kann.';

  @override
  String get secureEncryptionDescription =>
      'Ihre Daten werden mit einem für Sie einzigartigen Schlüssel auf unseren Servern verschlüsselt, die bei Google Cloud gehostet werden. Das bedeutet, dass Ihre Rohdaten für niemanden zugänglich sind, einschließlich Omi-Mitarbeiter oder Google, direkt aus der Datenbank.';

  @override
  String get e2eeCardDescription =>
      'Aktivieren Sie für maximale Sicherheit, bei der nur Sie auf Ihre Daten zugreifen können. Tippen Sie, um mehr zu erfahren.';

  @override
  String get yourOmiUnleashed => 'Ihr Omi, entfesselt. Werden Sie unbegrenzt für endlose Möglichkeiten.';

  @override
  String get privacyIntroText =>
      'Bei Omi nehmen wir Ihre Privatsphäre sehr ernst. Wir möchten transparent sein über die Daten, die wir sammeln und wie wir sie verwenden, um unser Produkt zu verbessern. Hier ist, was Sie wissen müssen:';

  @override
  String get commitmentText =>
      'Wir verpflichten uns, die gesammelten Daten nur zu verwenden, um Omi zu einem besseren Produkt für Sie zu machen. Ihre Privatsphäre und Ihr Vertrauen sind uns sehr wichtig.';

  @override
  String get thankYouText =>
      'Vielen Dank, dass Sie ein geschätzter Benutzer von Omi sind. Bei Fragen oder Bedenken können Sie uns gerne unter team@basedhardware.com kontaktieren.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Dies löscht alle abgeleiteten Wissensgraph-Daten (Knoten und Verbindungen). Ihre ursprünglichen Erinnerungen bleiben sicher. Der Graph wird im Laufe der Zeit oder bei der nächsten Anfrage neu erstellt.';

  @override
  String get howPeopleWorks =>
      'Sobald eine Person erstellt wurde, können Sie zum Gesprächstranskript gehen und ihr die entsprechenden Segmente zuweisen, so kann Omi auch ihre Sprache erkennen!';

  @override
  String get buildAndShareYourCustomApp => 'Erstellen und teilen Sie Ihre benutzerdefinierte App';

  @override
  String get onboardingChooseYourPreference => 'Wähle deine Präferenz';

  @override
  String get onboardingGrantRequiredAccess => 'Erforderlichen Zugriff gewähren';

  @override
  String get apiEnvironmentDescription => 'Wählen Sie den Server zum Verbinden';

  @override
  String get phoneCallsUpsellFeature4 => 'Deine Anrufe bleiben privat und sicher';

  @override
  String get omisStorageDesc =>
      'Wenn Ihr Omi nicht mit Ihrem Telefon verbunden ist, speichert es Audio lokal im eingebauten Speicher. Sie verlieren nie eine Aufnahme.';

  @override
  String get permissionsSetupDescription => 'Aktiviere ein paar Berechtigungen, damit Omi seine Magie entfalten kann.';

  @override
  String get architectSubtitle => 'Power-User KI — tausende Chats + agentische Automatisierung';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current von $total';
  }

  @override
  String get newestFirst => 'Neueste zuerst';

  @override
  String get backgroundModeNote => 'Funktioniert vorerst nur mit Omi-Geräten und wird kontinuierlich verbessert.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Nicht erfasst ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Ein kurzer Check der Stimmen der letzten zwei Tage';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Offene Transkriptionen $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi sendet keinen Ton — zum erneuten Verbinden tippen';

  @override
  String get capturePendantDisconnectedDetail =>
      'Dein Anhänger hat die Verbindung zu diesem Telefon verloren. Omi verbindet sich von selbst neu, sobald der Anhänger eingeschaltet und in der Nähe ist. Alles bisher Aufgenommene ist sicher.';

  @override
  String get capturePendantDisconnectedShort => 'Omi verbindet sich von selbst neu';

  @override
  String pinPersonSubtitle(String name) {
    return '$name behalten und in deinen Gesprächen erwarten';
  }

  @override
  String get pinPersonHonestLine => 'Omi fragt nach, bevor ähnliche Stimmen zugeordnet werden.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Ja erhöht die Sicherheit für $name.';
  }

  @override
  String get localCopiesSection => 'Lokale Kopien';

  @override
  String get forYou => 'Für dich';

  @override
  String get stopThese => 'Diese stoppen';

  @override
  String get addToTasks => 'Zu Aufgaben hinzufügen';

  @override
  String get showInTranscript => 'Im Transkript anzeigen';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Fällig etwa $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Voraussichtlich fällig $date';
  }

  @override
  String get openTask => 'Aufgabe öffnen';

  @override
  String get completeTask => 'Aufgabe erledigen';

  @override
  String get reopenTask => 'Aufgabe wieder öffnen';

  @override
  String get addingToTasks => 'Wird zu Aufgaben hinzugefügt…';

  @override
  String get taskAddedToTasks => 'Zu Aufgaben hinzugefügt';

  @override
  String get completedStatus => 'Erledigt';

  @override
  String get notCompletedStatus => 'Nicht erledigt';

  @override
  String get referralAffiliate => 'Partnerprogramm';

  @override
  String get referralCampaignTerms =>
      'Freunde erhalten 10 % Rabatt auf Omi-Geräte. Käufe der ersten 2 verschiedenen Freunde schalten 2 Monate Pro frei, Käufe der nächsten 3 weiteren Freunde weitere 3 Monate. Maximal 5 Freunde und 5 Monate.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months Monate Pro · $count/$target Käufe';
  }

  @override
  String get referralClaim => 'Prämie einlösen';

  @override
  String referralClaimed(int months) {
    return '$months Pro-Monate eingelöst';
  }

  @override
  String get referralRewardPending => 'Deine Prämie bleibt bis zum Ende deines bezahlten Abos gespeichert.';

  @override
  String get referralCampaignTitle => 'Empfiehl Omi. Erhalte Pro kostenlos.';

  @override
  String get referralCampaignSubtitle => '10 % Rabatt auf Omi für sie. Bis zu 5 Monate Pro für dich.';

  @override
  String get referralShareInvite => 'Einladung teilen';

  @override
  String get referralYourRewards => 'Deine Prämien';

  @override
  String get referralRewardFirstTitle => '2 Monate Pro';

  @override
  String get referralRewardFirstDetail => 'Wenn 2 Freunde Omi kaufen';

  @override
  String get referralRewardSecondTitle => '3 weitere Monate';

  @override
  String get referralRewardSecondDetail => 'Wenn 3 weitere Freunde kaufen';

  @override
  String get referralClaimShort => 'Einlösen';

  @override
  String get paymentDeclinedTitle => 'Deine Karte wurde abgelehnt';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Karte aktualisieren oder $plan für $price pro Monat zurückbekommen';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Deine Jahreszahlung von $yearly ist fehlgeschlagen. Ab dem $date stellen wir dich auf das Monatsabo für $monthly pro Monat um. Aktualisiere deine Karte, um beim Jahresabo zu bleiben, oder kündige unter $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Du hast jetzt das Monatsabo';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'Am $date wurden $price abgebucht, das Abo verlängert sich monatlich. Kündige unter $settings. Für eine Erstattung schreib an $email.';
  }

  @override
  String get trialChargeDeclinedMessage =>
      'Ihr Omi-Abo wurde nicht gestartet. Aktualisieren Sie Ihre Karte, um es zu aktivieren.';

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Karte aktualisieren, um $plan zurückzubekommen';
  }

  @override
  String get hasLinkedTasksLabel => 'Hat verknüpfte Aufgaben';

  @override
  String get hasTasksFilter => 'Mit Aufgaben';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'Das Update wurde nicht installiert. Auf deinem Anhänger läuft weiterhin $version. Bitte versuche es erneut.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Das Update wurde nicht installiert. Dein Anhänger funktioniert weiter mit der aktuellen Firmware ($version). Bitte wende dich an den Support, statt das Update erneut zu versuchen.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Das Update konnte nicht bestätigt werden. Dein Anhänger hat sich noch nicht wieder verbunden. Lass ihn in der Nähe und prüfe seine Firmware-Version, bevor du es erneut versuchst.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update nicht bestätigt';

  @override
  String get firmwareVerifyingInstallation => 'Installation wird bestätigt… Das kann bis zu 3 Minuten dauern.';

  @override
  String get monthlySwitchTitle => 'Zu monatlich wechseln';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price pro Monat';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Ersetzt die offene Jahreszahlung von $yearly. Verlängert sich monatlich. Jederzeit kündbar.';
  }

  @override
  String get monthlySwitchDeclined => 'Zahlung abgelehnt. Ihr Plan wurde nicht geändert.';

  @override
  String get monthlySwitchUnavailable => 'Wechsel gerade nicht verfügbar. Aktualisieren Sie stattdessen Ihre Karte.';

  @override
  String get monthlySwitchDoneTitle => 'Sie zahlen jetzt monatlich';

  @override
  String monthlySwitchDoneBody(String price) {
    return '$price heute bezahlt. Verlängert sich monatlich.';
  }

  @override
  String get processingDeleteScopeChanged =>
      'Die Verarbeitungsliste hat sich geändert. Prüfe sie und versuche es erneut.';

  @override
  String get syncTooOldExplanation =>
      'Diese Aufnahme ist zu alt für die Synchronisierung, daher kann Omi sie nicht transkribieren. Lade das Audio herunter, um es zu behalten, und lösche es dann hier.';

  @override
  String freeMinutesUsedTitle(int used, int limit) {
    final intl.NumberFormat usedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String usedString = usedNumberFormat.format(used);
    final intl.NumberFormat limitNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String limitString = limitNumberFormat.format(limit);

    String _temp0 = intl.Intl.pluralLogic(
      limit,
      locale: localeName,
      other: '$limitString Freiminuten',
      one: '$limitString Freiminute',
    );
    return '$usedString von $_temp0 genutzt';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Wird am $date zurückgesetzt';
  }

  @override
  String get freeCapBody => 'Deine kostenlose Transkription in der Cloud pausiert.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Unbegrenzte Cloud-Transkription';

  @override
  String get freeCapProAccuracy => 'Beste Genauigkeit';

  @override
  String get freeCapProWaiting => 'Transkribiert deine wartenden Aufnahmen';

  @override
  String get planChoiceRowTitle => 'Wähle, wie du weiter transkribierst';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro oder auf diesem Telefon';

  @override
  String get freeCapPhoneSubtitle => 'Kostenlos. Bleibt aktiv, bis du zurückwechselst.';

  @override
  String get transcribingOnThisPhone => 'Transkription auf diesem Telefon';

  @override
  String get getPro => 'Pro holen';

  @override
  String get unlock => 'Freischalten';

  @override
  String get transcribeWith => 'Transkribieren mit';

  @override
  String get omiCloud => 'Omi Cloud';

  @override
  String get thisPhone => 'Dieses Telefon';

  @override
  String get onDeviceReady => 'Bereit';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return '$left von $limit Min. übrig · wird am $date zurückgesetzt';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes Cloud-Minuten verfügbar';
  }

  @override
  String get switchBack => 'Zurückwechseln';

  @override
  String get setUpThisPhone => 'Dieses Telefon einrichten';

  @override
  String get speechRecognition => 'Spracherkennung';

  @override
  String get audioStaysOnPhone => 'Audio bleibt auf deinem Telefon';

  @override
  String onDeviceModelDownloadSize(int size) {
    return '$size MB Download';
  }

  @override
  String get downloadNow => 'Jetzt laden';

  @override
  String get onWifiLater => 'Später über WLAN';

  @override
  String get conversationWritingSummary => 'Deine Zusammenfassung wird geschrieben…';

  @override
  String get onTheWayServerWork => 'Vom Server gemeldete Arbeit';

  @override
  String get finishNothingToProcess => 'Noch nichts zu verarbeiten.';

  @override
  String get finishStillProcessing => 'Wird noch verarbeitet. Es erscheint auf der Startseite.';

  @override
  String get finishBackToHome => 'Zur Startseite';

  @override
  String get conversationSummaryWhenItEnds => 'Zusammenfassung, wenn dieses Gespräch endet';

  @override
  String get deviceUploadsWaitingOnServer => 'Uploads, die auf dem Server warten';

  @override
  String get syncSectionUploaded => 'Hochgeladen';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Dein Audio ist auf deinem Gerät oder Telefon sicher';

  @override
  String conversationSummaryThrough(String time) {
    return 'Zusammenfassung bis $time';
  }

  @override
  String get conversationRecentTranscript => 'Neuestes Transkript';

  @override
  String get finishAlreadySaved => 'Bereits gespeichert. Du findest es auf der Startseite.';

  @override
  String get finishAudioNotReceived => 'Das Audio ist noch unterwegs.';

  @override
  String get finishFailedOffline => 'Das hat nicht geklappt. Dein Audio ist sicher.';

  @override
  String get finishFailed => 'Das hat nicht geklappt. Dein Audio ist sicher.';

  @override
  String get micBlockedCannotRecord => 'Erlaube den Mikrofonzugriff für Aufnahmen.';

  @override
  String get couldNotStartRecording => 'Die Aufnahme konnte nicht gestartet werden.';

  @override
  String get restorePurchasesFailed => 'Dein Plan konnte nicht überprüft werden.';

  @override
  String get firmwareCheckFailed => 'Es konnte nicht nach Updates gesucht werden.';

  @override
  String get conversationStillPublic => 'Es ist noch per Link geteilt.';

  @override
  String get goalSaveFailed => 'Dein Ziel konnte nicht gespeichert werden.';

  @override
  String get goalDeleteFailed => 'Löschen fehlgeschlagen. Dein Ziel wurde wiederhergestellt.';

  @override
  String get goalsLoadFailed => 'Deine Ziele konnten nicht geladen werden.';

  @override
  String get missingTargetEndedRecording => 'Diese Aufnahme ist beendet.';

  @override
  String get missingTargetMemory => 'Diese Erinnerung gibt es nicht mehr.';

  @override
  String get missingTargetTask => 'Diese Aufgabe gibt es nicht mehr.';

  @override
  String get missingTargetConversation => 'Dieses Gespräch konnte nicht geöffnet werden.';

  @override
  String get couldNotRefreshConversations => 'Aktualisieren fehlgeschlagen.';

  @override
  String get connectDeviceForOfflineSync => 'Verbinde dein Omi, um zu synchronisieren.';

  @override
  String get useDifferentAccountMessage =>
      'Du wirst abgemeldet, und die Omi-Einstellungen auf diesem Telefon werden zurückgesetzt.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Brille nicht gefunden. Ist sie eingeschaltet?';

  @override
  String get couldNotMoveTask => 'Die Aufgabe konnte nicht verschoben werden.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Gelöscht. $count gesperrte Aufgaben wurden beibehalten.',
      one: 'Gelöscht. 1 gesperrte Aufgabe wurde beibehalten.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Die Änderung konnte nicht gespeichert werden.';

  @override
  String get couldNotLoadNotificationSettings => 'Deine Einstellungen konnten nicht geladen werden.';

  @override
  String get waitForOmiToFinish => 'Warte, bis Omi fertig ist.';

  @override
  String get voiceNoteTooShort => 'Zu kurz. Zum Aufnehmen gedrückt halten.';

  @override
  String get submitAppMissingFields => 'Füge Name, Beschreibung, Bild, Kategorie und Fähigkeit hinzu, um einzureichen.';

  @override
  String get appSetupNotFinished => 'Die Einrichtung ist noch nicht abgeschlossen.';

  @override
  String get finishNothingKeptTitle => 'Nichts zu behalten';

  @override
  String get submitAppFinishDetails => 'Vervollständige oben die Angaben zur Fähigkeit und zum Preis, um einzureichen.';

  @override
  String get finishNothingNew => 'Noch nichts Neues.';

  @override
  String get takingLongerThanUsual => 'Dauert länger als üblich. Du findest es dann auf der Startseite.';

  @override
  String get couldNotCheckOnIt => 'Der Stand konnte nicht abgerufen werden. Versuch es erneut.';

  @override
  String get upgradeToOpenThisOne => 'Wechsle zu einem höheren Plan, um es zu öffnen.';

  @override
  String get missingTargetConversationGone => 'Dieses Gespräch wurde gelöscht.';

  @override
  String get cantConnectRightNow => 'Gerade keine Verbindung möglich.';

  @override
  String get loadOlderFailed => 'Ältere Einträge konnten nicht geladen werden. Zum Wiederholen tippen.';

  @override
  String listeningWithDuration(String duration) {
    return 'Hört zu · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Warte bis zum Ende, um es zu ändern.';

  @override
  String get finishedSummaryReady => 'Zusammenfassung bereit';

  @override
  String get writingSummaryStatus => 'Zusammenfassung wird erstellt…';

  @override
  String get stillWorkingOnIt => 'Wir arbeiten noch daran.';

  @override
  String get deviceReadyToUse => 'Einsatzbereit';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Die Firmware deines Geräts ist zu alt für dieses Update. Wende dich an den Support, um Hilfe beim Aktualisieren deines Geräts zu erhalten.';

  @override
  String get firmwareUpdateAppRequired =>
      'Dieses Firmware-Update benötigt eine neuere Version der Omi-App. Aktualisiere die App in deinem App-Store und suche dann erneut nach Updates.';

  @override
  String get quietPayerTitle => 'Seit 5 Tagen keine Aufnahmen';

  @override
  String get quietPayerMessage => 'Prüfe dein Omi.';

  @override
  String get quietPayerCheck => 'Prüfen';

  @override
  String get playManageSubscription => 'Abo verwalten';

  @override
  String get playBilledByGoogle => 'Abrechnung über Google Play';

  @override
  String get playPurchasePending => 'Deine Zahlung ist ausstehend. Omi Pro startet, sobald Google Play sie bestätigt.';

  @override
  String get playRestoreOtherSignIn =>
      'Dein Omi Pro ist mit einem anderen Konto verknüpft. Melde dich mit dem beim Kauf verwendeten Konto an oder kontaktiere den Support.';

  @override
  String get playRestoreUnavailable =>
      'Wir konnten deinen Kauf nicht bestätigen. Versuche es erneut oder kontaktiere den Support.';

  @override
  String get playRestoreSwitch => 'Konto wechseln';

  @override
  String get playRestoreSupport => 'Support kontaktieren';

  @override
  String get playPurchaseOtherAccount => 'Dieser Google-Play-Kauf gehört zu einem anderen Omi-Konto.';

  @override
  String get playPurchaseNotConfirmed =>
      'Wir konnten den Kauf noch nicht bestätigen. Wir versuchen es automatisch erneut.';

  @override
  String get playRenewalTerms =>
      'Verlängert sich automatisch zum angezeigten Preis, bis du kündigst. Verwalten oder kündigen jederzeit in Google Play.';

  @override
  String get playPaidAppUnavailable => 'Auf Android nicht verfügbar';

  @override
  String get pageNotAvailableInApp => 'Diese Seite ist in der App nicht verfügbar.';

  @override
  String get shopOrderPlacedCheckEmail => 'Bestellung aufgegeben. Die Bestätigung findest du in deinen E-Mails.';

  @override
  String get prepaidCodeOnlyEntry => 'Prepaid-Code einlösen';

  @override
  String get prepaidCodeOnlyDiscountError => 'Hier können nur vollständig vorausbezahlte Codes eingelöst werden.';

  @override
  String get prepaidCodeEntry => 'Hast du einen Code?';

  @override
  String get prepaidCodeTitle => 'Code einlösen';

  @override
  String get prepaidCodeFieldHint => 'Code eingeben';

  @override
  String get prepaidCodeRedeem => 'Einlösen';

  @override
  String get prepaidCodeRedeemed => 'Code eingelöst';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Dieser Code ist ungültig. Prüfe ihn und versuche es erneut.',
        'used': 'Dieser Code wurde bereits verwendet.',
        'expired': 'Dieser Code ist abgelaufen.',
        'hasPlan': 'Du hast bereits einen Plan. Dein Code wurde nicht verwendet. Löse ihn ein, wenn dein Plan endet.',
        'notPrepaid': 'Dieser Code kann hier nicht eingelöst werden. Verwende ihn, wenn du einen Plan wählst.',
        'notEligible': 'Dieser Code kann für dieses Konto nicht verwendet werden.',
        'rateLimited': 'Zu viele Versuche. Versuche es später erneut.',
        'other': 'Etwas ist schiefgelaufen. Bitte versuche es erneut.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Abgerechnet über omi.me. Hier jederzeit kündbar.';

  @override
  String get playStripeBilledOnWebShort => 'Abgerechnet über omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Dein $plan-Plan ist pausiert.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Dein Gerät hat bereits die neueste unterstützte Firmware-Version';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Synchronisiere zuerst deine Aufnahmen';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Einige Aufnahmen sind noch auf deinem Gerät. Warte, bis sie vollständig auf dein Telefon übertragen sind, und starte dann das Update.';

  @override
  String get deleteFromServerTitle => 'Überall löschen?';

  @override
  String get deleteFromServerMessage =>
      'Diese Aufnahme wurde hochgeladen, aber noch nicht transkribiert. Beim Löschen wird auch die Kopie auf den Omi-Servern endgültig entfernt, sodass sie nie transkribiert wird. Dies kann nicht rückgängig gemacht werden.';

  @override
  String get deletedRecordingAlreadyTranscribed =>
      'Bereits transkribiert. Lösche das zugehörige Gespräch, um sie zu entfernen.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Diese Aufnahme wird trotzdem noch verarbeitet. Du kannst das Gespräch löschen, sobald es erscheint.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Dadurch wird die Kopie auf dem Telefon gelöscht. Gespräche zu bereits transkribierten Aufnahmen bleiben erhalten.';

  @override
  String get batteryRestartToRefresh => 'Starte Omi neu, um den Wert zu aktualisieren';

  @override
  String get transcriptHoldLineHint => 'Halte eine Zeile gedrückt, um zu benennen, wer spricht.';

  @override
  String get experimentalDesign => 'Experimentelles Design';

  @override
  String get experimentalDesignDescription => 'Teste das neue Design vor der Veröffentlichung.';

  @override
  String get endConversationShort => 'Beenden';

  @override
  String get storageUploadedTitle => 'Bereits hochgeladen';

  @override
  String get storageUploadedSubtitle =>
      'Bereits transkribiert. Beim Entfernen der Kopie auf dem Telefon geht nichts verloren.';

  @override
  String get storageFreeUpSpace => 'Speicherplatz freigeben';

  @override
  String get storageNotUploadedTitle => 'Noch nicht hochgeladen';

  @override
  String get storageNotUploadedWarning => 'Beim Löschen geht dieses Audio dauerhaft verloren.';

  @override
  String get storageDeleteEverything => 'Alles löschen';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Kopien löschen ($duration)?';
  }

  @override
  String get storageFreeUpMessage =>
      'Entfernt die Kopie bereits transkribierter Audiodaten von diesem Telefon. Deine Gespräche bleiben erhalten.';

  @override
  String get storageDeletePendingMessage =>
      'Dieses Audio wurde noch nicht hochgeladen und kann nicht wiederhergestellt werden. Während des Löschens wird die Synchronisierung pausiert.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Alle Audiodaten löschen ($duration)?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Darunter sind $duration, die noch nicht hochgeladen wurden und nicht wiederhergestellt werden können. Während des Löschens wird die Synchronisierung pausiert.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Entfernt alle auf diesem Telefon gespeicherten Aufnahmen. Deine Gespräche bleiben erhalten.';

  @override
  String get storageClearStopping => 'Synchronisierung wird gestoppt…';

  @override
  String storageClearDeleting(String progress) {
    return 'Wird gelöscht… $progress';
  }

  @override
  String get storageClearVerifying => 'Es wird geprüft, was übrig ist…';

  @override
  String storageClearDone(String duration) {
    return '$duration gelöscht';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return '$deleted gelöscht. $remaining konnten nicht gelöscht werden.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration sind noch auf deinem Omi. Verbinde es und versuche es erneut.';
  }

  @override
  String get storageClearFailed => 'Löschen fehlgeschlagen. Versuche es erneut.';

  @override
  String get syncDetailsBeingChecked => 'Sicherungskopien gespeicherter Gespräche';

  @override
  String get consentPromisesTitle => 'Deine Unterhaltungen bleiben deine';

  @override
  String get consentPromiseEncrypted => 'Bei der Übertragung und Speicherung verschlüsselt.';

  @override
  String get consentPromiseOpenSource => 'Omi ist Open Source. So kann jeder überprüfen, was die App tut.';

  @override
  String get consentPromiseDeleteAnytime => 'Lösche jederzeit einzelne Unterhaltungen oder alle deine Daten.';

  @override
  String get consentPromiseNoTraining => 'Unsere KI-Partner trainieren ihre Modelle nicht mit deinen Unterhaltungen.';

  @override
  String get permissionPrimingBlocked =>
      'Diese Funktion ist in den Einstellungen ausgeschaltet. Aktiviere sie dort, um sie zu nutzen.';

  @override
  String get permissionPrimingNotificationsTitle => 'Erhalte deine nächsten Schritte, sobald sie bereit sind';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi sendet Gesprächszusammenfassungen, Aufgabenerinnerungen und Antworten aus deinen Apps. Du kannst das jederzeit in den Einstellungen ändern.';

  @override
  String get permissionPrimingNotificationsCta => 'Benachrichtigungen erlauben';

  @override
  String get permissionPrimingNotificationsSample => 'Dein Gespräch mit Sam: 3 Follow-ups zu senden';

  @override
  String get permissionPrimingLocationTitle => 'Merke dir, wo etwas passiert ist';

  @override
  String get permissionPrimingLocationBody =>
      'Omi notiert, wo jedes Gespräch stattgefunden hat, damit du es später über den Ort finden kannst. Du kannst das jederzeit in den Einstellungen ändern.';

  @override
  String get permissionPrimingLocationCta => 'Standort erlauben';

  @override
  String get permissionPrimingLocationSample => 'Kaffee mit Sam · Innenstadt';

  @override
  String get permissionPrimingBackgroundTitle => 'Omi im Hintergrund aktiv halten';

  @override
  String get pairingHavingTrouble => 'Probleme?';

  @override
  String get pairingHoldCloseTitle => 'Halte Omi nah an dein Telefon';

  @override
  String get pairingLookingForOmi => 'Omi wird gesucht…';

  @override
  String get pairingConnecting => 'Verbindung wird hergestellt…';

  @override
  String get pairingConnected => 'Verbunden';

  @override
  String get pairingClosedCheckLight => 'Kein Licht? Drücke die Taste einmal, um es einzuschalten.';

  @override
  String get pairingClosedCheckCharge => 'Immer noch kein Licht? Lade es ein paar Minuten auf.';

  @override
  String get pairingClosedCheckNear => 'Halte dein Gerät neben dein Telefon und versuche es erneut.';

  @override
  String get pairingPickerClosed => 'Das Kopplungsfenster wurde geschlossen.';

  @override
  String get pairingReadyTitle => 'Dein Omi ist bereit';

  @override
  String get firstMemoryListeningDevice => 'Hört über dein Omi';

  @override
  String get firstMemoryListeningPhone => 'Hört über dein Smartphone';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi braucht dein Mikrofon, um dich zu hören.';

  @override
  String get firstMemoryAllowMicrophone => 'Mikrofon erlauben';

  @override
  String get firstMemoryCouldNotStart =>
      'Omi konnte nicht mit dem Zuhören beginnen. Du kannst das vorerst überspringen.';

  @override
  String get firstMemoryFreeTalkTitle => 'Erzähl Omi von deiner Woche';

  @override
  String get firstMemoryFreeTalkDevice => 'Sprich einfach. Dein Omi hört bereits zu, du musst keine Tasten drücken.';

  @override
  String get firstMemoryFreeTalkPhone => 'Sprich einfach. Vorerst hört Omi über dein Smartphone zu.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Zum Beispiel: woran du gerade arbeitest, was du gern in deiner Freizeit machst oder wen du diese Woche triffst.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Deine Worte erscheinen hier, während du sprichst.';

  @override
  String get pairingAddDevice => 'Gerät hinzufügen';

  @override
  String get pairingAddDeviceHint =>
      'Schalte dein Gerät ein und halte es nah an dein Telefon. Tippe dann auf „Gerät hinzufügen“.';

  @override
  String get pairingLookingForDevice => 'Dein Gerät wird gesucht…';

  @override
  String get pairingConnectFailed =>
      'Verbindung fehlgeschlagen. Prüfe, ob das Licht rot leuchtet und das Gerät neben deinem Telefon liegt, oder wähle ein anderes Gerät aus.';

  @override
  String get pairingPickerUnavailable =>
      'Das Kopplungsfenster konnte nicht geöffnet werden. Versuche es gleich noch einmal.';

  @override
  String get pairingSetupFailed =>
      'Die Einrichtung wurde nicht abgeschlossen. Lass dein Gerät nah an deinem Telefon und versuche es erneut.';

  @override
  String get deviceOnboardingSkipStep => 'Diesen Schritt überspringen';

  @override
  String get voiceProfileNotesOnTheWay => 'Deine Notizen sind auf dem Weg zur Startseite';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi nimmt gerade ein Gespräch auf. Öffne es ganz oben auf der Startseite und tippe auf „Gespräch beenden“. Komm dann zurück, um Omi deine Stimme beizubringen.';

  @override
  String playbackSkipBack(String seconds) {
    return '$seconds Sekunden zurück';
  }

  @override
  String playbackSkipForward(String seconds) {
    return '$seconds Sekunden vor';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Sprechzeit $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Clip bei $time abspielen';
  }

  @override
  String get speakerClipStop => 'Clip stoppen';

  @override
  String playbackSpeedChange(String speed) {
    return 'Geschwindigkeit auf $speed ändern';
  }

  @override
  String get deviceCatchUpFromOmi => 'von deinem Omi';

  @override
  String get deviceNotUploading => 'Wird nicht hochgeladen';

  @override
  String get deviceSafeOnPhone => 'sicher auf diesem Telefon';

  @override
  String deviceUploadingQueue(String duration) {
    return '$duration wird hochgeladen';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Audio wird von deinem Omi auf dieses Telefon übertragen. Die Gespräche erscheinen nach und nach, sobald es angekommen ist.';

  @override
  String get uploadsNotGoingThrough => 'Uploads werden nicht übertragen';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen sind sicher auf diesem Telefon. Omi versucht es automatisch weiter.',
      one: '1 Aufnahme ist sicher auf diesem Telefon. Omi versucht es automatisch weiter.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Upload nicht möglich';

  @override
  String get localAudioKeepRecent => 'Letzte 7 Tage';

  @override
  String get localAudioKeepAlways => 'Immer';

  @override
  String get localAudioKeepRecentSubtitle => 'Neuere Gespräche werden sofort abgespielt. Bis zu 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Jede Aufnahme bleibt auf diesem Telefon.';

  @override
  String get syncCardNoNewRecordings => 'Keine neuen Aufnahmen zum Synchronisieren';

  @override
  String get deviceAlsoCatchingUp => 'werden von deinem Omi nachgeholt';

  @override
  String localAudioKeepDays(int days) {
    return '$days Tage';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Bis du es löschst';

  @override
  String get localAudioKeepCurrentSubtitle => 'Deine aktuelle Einstellung. Wähle unten eine Option, um sie zu ändern.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Nur die letzten 7 Tage behalten?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Audio, das älter als 7 Tage ist, wird von diesem Telefon entfernt. Deine Gespräche bleiben erhalten, ebenso alle Audiokopien, die Omi in der Cloud speichert.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Älteres Audio entfernen';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen warten',
      one: '1 Aufnahme wartet',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Sicher aufbewahrt · zum Lesen freischalten';

  @override
  String get homeLockedSubtitleNoPlans => 'Sicher gespeichert · Verarbeitung pausiert';

  @override
  String get homeTakingLonger => 'Dauert länger als gewöhnlich';

  @override
  String get homeFinishingOpensWhenReady => 'Öffnet sich, sobald es fertig ist';

  @override
  String get activityOnThisPhone => 'Auf diesem Telefon';

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen, nur auf diesem Telefon gespeichert',
      one: '1 Aufnahme, nur auf diesem Telefon gespeichert',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Alle transkribieren';

  @override
  String homeRowCouldNotFinish(String title) {
    return '„$title“ konnte nicht abgeschlossen werden';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Ein Gespräch konnte nicht abgeschlossen werden';

  @override
  String get homeRecordingCouldNotSend => 'Eine Aufnahme konnte nicht gesendet werden';

  @override
  String get cancelCheckMyOmi => 'Mein Omi prüfen';

  @override
  String get firstMemoryKeepTalking => 'Sprich weiter…';

  @override
  String get firstMemoryGotYourVoice => 'Stimme gelernt';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/Mon.';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Sparen Sie $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Gespeichert. Neues Gespräch gestartet.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Mikrofon aus / an';

  @override
  String get pairingWakeStepPress => 'Drücke die Taste, bis Omi vibriert.';

  @override
  String get pairingWakeStepLight =>
      'Achte auf ein rotes Licht. Es kann durchgehend leuchten oder blinken. Rot bedeutet: Das Gerät ist eingeschaltet und bereit zum Koppeln. Leuchtet es schon rot? Dann bist du startklar.';

  @override
  String get pairingWakeStepClose => 'Lass es neben deinem Telefon liegen und tippe dann auf „Weiter“.';

  @override
  String get pairingChooseDifferentDevice => 'Anderes Gerät auswählen';

  @override
  String get pairingStillConnecting =>
      'Verbindung wird noch hergestellt… Prüfe, ob das Licht rot leuchtet und das Gerät direkt neben deinem Telefon liegt.';

  @override
  String get pairingSwitchingDevice => 'Dieses Gerät wird getrennt…';

  @override
  String get pairingHelpTitle => 'Hilfe beim Koppeln';

  @override
  String get pairingHelpLightTitle => 'Was das Licht bedeutet';

  @override
  String get pairingHelpLightRed => 'Rot: eingeschaltet und bereit zum Koppeln';

  @override
  String get pairingHelpLightBlinking =>
      'Blinkt rot: eingeschaltet und wartet darauf, dass dein Telefon die Uhrzeit einstellt';

  @override
  String get pairingHelpLightBlue => 'Blau: mit deinem Telefon verbunden';

  @override
  String get pairingHelpLightOff => 'Kein Licht: ausgeschaltet oder Akku leer. Lade es ein paar Minuten auf.';

  @override
  String get pairingHelpPowerTitle => 'Ein- und ausschalten';

  @override
  String get pairingHelpTurnOn => 'Einschalten: Drücke die Taste, bis Omi vibriert.';

  @override
  String get pairingHelpTurnOff => 'Ausschalten: Halte die Taste 3 Sekunden lang gedrückt.';

  @override
  String get pairingHelpWaitAfterOff =>
      'Gerade ausgeschaltet? Warte ein paar Sekunden, bevor du es wieder einschaltest.';

  @override
  String get pairingHelpStillTitle => 'Immer noch keine Verbindung?';

  @override
  String get pairingHelpKeepClose => 'Lass Omi direkt neben deinem Telefon und schalte Bluetooth ein.';

  @override
  String get pairingHelpRestart => 'Schalte Omi aus und wieder ein. Versuche es dann erneut.';

  @override
  String get pairingHelpOtherDevices => 'Verwendest du ein anderes Gerät? Alle unterstützten Geräte ansehen';

  @override
  String get connectAgentChatApps => 'Chat-Apps';

  @override
  String get connectClaudeTitle => 'Claude verbinden';

  @override
  String get connectClaudeStepCopy => 'Wir kopieren den Omi-Serverlink';

  @override
  String get connectClaudeStepAdd => 'Füge ihn in einen benutzerdefinierten Konnektor ein';

  @override
  String get connectClaudeStepApprove => 'Tippe auf „Hinzufügen“, dann auf „Verbinden“ und melde dich bei Omi an';

  @override
  String get connectClaudeOpen => 'Link kopieren und Claude öffnen';

  @override
  String get disconnectClaude => 'Claude trennen';

  @override
  String get disconnectClaudeQuestion => 'Claude trennen?';

  @override
  String get disconnectClaudeMessage =>
      'Claude kann deine Omi-Erinnerungen, -Gespräche und -Aufgaben dann nicht mehr lesen.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Wenn Claude nach einer OAuth Client ID fragt, gib $clientId ein und lass das Client Secret leer.';
  }

  @override
  String get connectAiPromptGearHint => 'Verbinde ChatGPT, Claude oder deine Agenten jederzeit in den Einstellungen.';

  @override
  String get recapNotifyTitle => 'Deine Tageszusammenfassung ist fertig';

  @override
  String get recapNotifyBody =>
      'Omi fasst deinen Tag zusammen: die Highlights, Entscheidungen und Aufgaben. Aktiviere Benachrichtigungen, um jede Zusammenfassung zu erhalten, sobald sie fertig ist.';

  @override
  String get recapNotifyAllow => 'Benachrichtigungen aktivieren';

  @override
  String get livePreviewLiveTextReason => 'Sieh deine Worte, während du sprichst.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Wenn du heute startest, erste Abbuchung um den $date';
  }

  @override
  String get storageDeleteFromPhone => 'Von diesem Telefon löschen';

  @override
  String get storageDeleteFromOmi => 'Von deinem Omi löschen';

  @override
  String storageDeletePhoneTitle(String duration) {
    return '$duration von diesem Telefon löschen?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return '$duration von deinem Omi löschen?';
  }

  @override
  String get pairingYourDevices => 'Deine Geräte';

  @override
  String get pairingYourDevicesHint => 'Tippe auf das Gerät, das du verbinden möchtest.';

  @override
  String get pairingDeviceNearby => 'In der Nähe';

  @override
  String get pairingDeviceNotNearby => 'Nicht in der Nähe';

  @override
  String get pairingDeviceChecking => 'Wird überprüft…';

  @override
  String get pairingDeviceCurrent => 'Aktuelles Gerät';

  @override
  String get pairingDeviceCouldNotConnect => 'Verbindung fehlgeschlagen';

  @override
  String get pairingDeviceOptions => 'Geräteoptionen';

  @override
  String get pairingRemoveDevice => 'Aus Omi entfernen';

  @override
  String get pairingRemoveDeviceFailed =>
      'Dieses Gerät konnte nicht entfernt werden. Versuche es erneut oder entferne es unter Einstellungen > Omi > Zubehör.';

  @override
  String get pairingPairNewDevice => 'Neues Gerät koppeln';

  @override
  String get pairingNewDeviceHint =>
      'Bereits auf diesem Telefon eingerichtete Geräte sind oben aufgeführt und erscheinen nicht, wenn du ein neues koppelst. Nicht aufgeführt? Schalte es ein, halte es nah an dein Telefon und kopple es dann.';

  @override
  String get voiceSetupTitle => 'Bring Omi bei, Stimmen zu erkennen';

  @override
  String voiceSetupProgress(int done, int total) {
    return 'Erledigt: $done/$total';
  }

  @override
  String get voiceSetupReadyTitle => 'Stimmerkennung ist eingeschaltet';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Von Omi erkannte Stimmen: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Deine Stimme';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi kennt deine Stimme';

  @override
  String get voiceSetupOwnVoiceTodo => 'Damit Omi dich nicht mit jemand anderem verwechselt';

  @override
  String get voiceSetupCloudAudio => 'Audio in der Cloud';

  @override
  String get voiceSetupCloudAudioDone => 'Aufnahmen werden gespeichert, damit Omi daraus lernen kann';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi lernt jede Stimme anhand gespeicherter Aufnahmen';

  @override
  String get voiceSetupRemember => 'Stimmen benannter Personen merken';

  @override
  String get voiceSetupRememberDone => 'Omi speichert von jeder Person, die du benennst, eine kurze Stimmprobe';

  @override
  String get voiceSetupRememberTodo => 'Omi speichert eine kurze Stimmprobe, wenn du jemanden benennst';

  @override
  String get voiceSetupTurnOn => 'Einschalten';

  @override
  String get voiceSetupTeach => 'Stimme beibringen';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Schalte es ein, damit Omi $name beim nächsten Mal erkennt.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Audio in der Cloud ist ausgeschaltet';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi lernt Stimmen anhand gespeicherter Aufnahmen. Schalte Audio in der Cloud ein, damit Omi $name erkennt.';
  }

  @override
  String get voiceNotSaved => 'Stimme nicht gespeichert';

  @override
  String get personVoiceSection => 'Stimme';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi erkennt die Stimme von $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi lernt gerade die Stimme von $name…';
  }

  @override
  String get personVoiceNoSample => 'Noch keine Stimmprobe';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Markiere $name in einem Gespräch, dann speichert Omi eine kurze Stimmprobe.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Noch etwa $seconds s deutliche Sprache von $name reichen aus.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi braucht auch eine Stimmprobe von $name. Schließe zuerst die Stimmeinrichtung unter „Personen“ ab.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi braucht auch eine Stimmprobe von $name. Markiere die Person in einem Gespräch.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Nicht alle Personen konnten gelöscht werden: $deleted/$total gelöscht. Versuche es für den Rest erneut.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi nimmt gerade ein Gespräch auf. Beende es: Omi speichert es wie gewohnt und hört anschließend auf deine Stimme.';

  @override
  String get voiceProfileEndAndTeach => 'Gespräch beenden und Stimme beibringen';

  @override
  String get voiceProfileOmiPaused =>
      'Dein Omi ist pausiert. Setze die Aufnahme fort, um Omi deine Stimme beizubringen.';

  @override
  String get voiceProfileCouldNotResume => 'Die Aufnahme konnte nicht fortgesetzt werden. Versuche es noch einmal.';

  @override
  String get voiceProfileCouldNotEnd => 'Das Gespräch konnte nicht beendet werden. Versuche es noch einmal.';

  @override
  String get voiceSetupReadyEmpty => 'Ordne in einem Gespräch jemandem einen Namen zu, dann lernt Omi die Stimme';

  @override
  String get storageOnThisPhone => 'Auf diesem Telefon';

  @override
  String get storageOnYourOmi => 'Auf deinem Omi';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'Auf diesem Telefon $phone · Auf deinem Omi-Gerät $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return '$duration Audio löschen?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration auf deinem Telefon';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi hat das auf deinem Telefon aufbewahrt. Dein Telefon transkribiert es kostenlos, während es lädt.';

  @override
  String get phoneKeptAudioTranscribing => 'Wird auf diesem Telefon transkribiert…';

  @override
  String get phoneKeptAudioSettingUp => 'Transkription auf dem Telefon wird vorbereitet';

  @override
  String get phoneKeptAudioWaitingForWifi =>
      'Verbinde dich mit einem WLAN, um die Transkription auf dem Telefon einzurichten';

  @override
  String get phoneKeptAudioUnsupported =>
      'Dieses Telefon kann nicht selbst transkribieren. Wechsle zu Omi Pro, um in der Cloud zu transkribieren.';

  @override
  String get processOnPhoneNow => 'Auf diesem Telefon transkribieren';

  @override
  String get useThisMonthsMinutes => 'Minuten dieses Monats nutzen';

  @override
  String get phoneKeptUploadStarted => 'Wird mit den Minuten dieses Monats hochgeladen';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration wartet';
  }

  @override
  String get heldAudioWaitingTitle => 'Wartet auf Verarbeitung';

  @override
  String get heldAudioWaitingStatus => 'Wartet auf Verarbeitung';

  @override
  String get heldAudioKeptNotice => 'Auf Ihrem Telefon gespeichert. Unsere Server behalten sie 60 Tage.';

  @override
  String get heldAudioUpgradeToProcess => 'Upgraden und jetzt verarbeiten';

  @override
  String get cloudHeldAudioBody =>
      '„Jetzt verarbeiten“ nutzt die Minuten dieses Monats, beginnend mit den neuesten Aufnahmen.';

  @override
  String get cloudHeldAudioProcessing => 'Wird verarbeitet';

  @override
  String heldProcessStarted(String duration) {
    return '$duration wird verarbeitet';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return '$processed wird verarbeitet. Die Minuten dieses Monats reichen nicht für $left.';
  }

  @override
  String get heldProcessNoMinutes => 'Keine Minuten mehr für diesen Monat';

  @override
  String get heldProcessNothingWaiting => 'Nichts wartet auf die Verarbeitung';

  @override
  String get onDeviceChargingOnly => 'Nur während des Ladens herunterladen';

  @override
  String get onDeviceModelChoice => 'Modell';

  @override
  String get onDeviceModelChoiceBody =>
      'Jedes Modell unterstützt andere Sprachen. Nur das verwendete Modell wird heruntergeladen.';

  @override
  String get onDeviceModelAuto => 'Automatisch';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Automatisch ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Wählt das Modell für deine Transkriptionssprache aus. Bei dir wird $model verwendet.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 europäische Sprachen, darunter Englisch, Spanisch, Französisch, Deutsch, Italienisch, Portugiesisch, Polnisch, Niederländisch, Russisch und Ukrainisch.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Chinesisch, Kantonesisch, Japanisch, Koreanisch und Englisch.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Fast 100 Sprachen. Verwende es, wenn die anderen Modelle deine Sprache nicht unterstützen.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Fast 100 Sprachen. Kleiner und schneller, aber weniger genau.';

  @override
  String get onDeviceModelLowMemory =>
      'Dieses Telefon hat weniger als 6 GB Arbeitsspeicher und verwendet deshalb Whisper base statt der größeren Modelle.';

  @override
  String get onDeviceModelSwitchTitle => 'Sprachmodell wechseln?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Das aktuelle Modell wird von diesem Telefon gelöscht und $model ($size) wird heruntergeladen.';
  }

  @override
  String get onDeviceModelSwitch => 'Wechseln';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Lege Omi zum Aktualisieren auf das Ladegerät. Der angezeigte Akkustand ist möglicherweise veraltet.';

  @override
  String get pairingDeviceStillConnecting => 'Verbindung wird noch hergestellt · lass es neben deinem Telefon';

  @override
  String get pairingDeviceTapToRetry => 'Zum Wiederholen tippen';

  @override
  String get pairingStopConnecting => 'Verbindungsaufbau stoppen';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Nicht in der Nähe ($count)';
  }

  @override
  String get recapRecordedTitle => 'Aufgenommen';

  @override
  String get recapRecordedExplainer => 'Aufgenommene Sprache in den Gesprächen dieser Zusammenfassung.';

  @override
  String get recapScreenTimeTitle => 'Bildschirmzeit';

  @override
  String get recapScreenTimeExplainer => 'Von Omi für Mac. Pausen von mehr als 5 Minuten werden nicht mitgezählt.';

  @override
  String get recapNoMemories => 'Keine neuen Erinnerungen in dieser Zusammenfassung.';

  @override
  String get recapNoTasks => 'Keine neuen Aufgaben in dieser Zusammenfassung.';

  @override
  String get newOwnerOfferTitle => 'Bevor du gehst';

  @override
  String get newOwnerOfferSubtitle => 'Hol dir dein erstes Jahr Omi Pro zum einmaligen Neukundenpreis.';

  @override
  String get newOwnerOfferPeriod => 'im ersten Jahr';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Danach $regular/Jahr. Jederzeit kündbar.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Angebot endet am $date';
  }

  @override
  String get newOwnerOfferCta => 'Angebot sichern';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Heute werden $price abgebucht. Verlängert sich zu $regular/Jahr, außer du kündigst unter Einstellungen > Abonnement & Nutzung.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Erstes Jahr Pro für $price bis zum $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Letzter Tag für deinen Neukundenpreis';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Erstes Jahr Pro für $price nur bis zum $date';
  }

  @override
  String get connectAgentAdd => 'Agent hinzufügen';

  @override
  String get connectAgentAddTitle => 'Agent hinzufügen';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, mein Assistent…';

  @override
  String get connectAgentAddNameEmpty => 'Gib einen Namen für den Agenten ein.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Verwende $max Zeichen oder weniger.';
  }

  @override
  String get connectAgentAddNameReserved => 'Verwende einen Namen ohne „(Omi app)“.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Du hast bereits einen Agenten namens $name verbunden. Öffne ihn stattdessen aus der Liste.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Schlüssel kopiert. Füge ihn nur in den Secret-Tresor deines Agenten ein und leere danach die Zwischenablage.';

  @override
  String get connectAgentCopyKeyQuestion => 'Den Schlüssel selbst kopieren?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Jeder mit diesem Schlüssel kann deine Omi-Erinnerungen und -Gespräche lesen, bis du ihn widerrufst. Füge ihn nur in den Secret-Tresor von $name ein, niemals in einen Chat.';
  }

  @override
  String get connectAgentCopyKey => 'Schlüssel kopieren';

  @override
  String get connectAgentKeyWhat => 'Schlüssel';

  @override
  String get connectAgentYourAgents => 'Weitere Agenten';

  @override
  String disconnectAgentQuestion(String name) {
    return '$name trennen?';
  }

  @override
  String get connectMuseStepPrompt => 'Füge den Prompt in Muse ein';

  @override
  String get connectMuseStepClientId => 'Gib die Client-ID von Omi ein';

  @override
  String get connectMuseStepApprove => 'Öffne den Link und melde dich bei Omi an';

  @override
  String get connectMuseCopyClientId => 'Client-ID kopieren';

  @override
  String get connectMuseClientIdWhat => 'Client-ID';

  @override
  String get homeAgentCardTitle => 'Verbinden Sie die KI-Tools, die Sie bereits verwenden, mit Omi';

  @override
  String get onboardingAiToolsTitle => 'Welche KI verwendest du?';

  @override
  String get onboardingAiToolsOther => 'Andere';

  @override
  String get connectAgentAgents => 'Agenten';

  @override
  String get connectAgentWaitingToConnect => 'Wartet auf Verbindung';

  @override
  String get connectAgentLinkOnce => 'Der Link funktioniert einmal und läuft nach 1 Stunde ab.';

  @override
  String get connectAgentNewLinkShort => 'Neuer Link';

  @override
  String get onboardingAiToolsNone => 'Ich nutze keine KI-Tools';

  @override
  String get onboardingAiToolsPick => 'Wählen Sie eines aus, um es mit Omi zu verbinden.';

  @override
  String get deviceLinkNotConnected => 'Nicht verbunden';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Nicht verbunden seit $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device ist nicht in der Nähe';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Bring es in die Nähe oder prüfe, ob es geladen ist';

  @override
  String get yourDaysTitle => 'Deine Tage';

  @override
  String get yourDaysPreviousWeek => 'Vorherige Woche';

  @override
  String get yourDaysNextWeek => 'Nächste Woche';

  @override
  String get yourDaysPreviousMonth => 'Vorheriger Monat';

  @override
  String get yourDaysNextMonth => 'Nächster Monat';

  @override
  String get yourDaysLoadFailed => 'Deine Tage konnten nicht geladen werden';

  @override
  String get yourDaysCountsPartial => 'In diesen Zahlen fehlen möglicherweise einige Gespräche';

  @override
  String get yourDaysAskAboutWeek => 'Zu dieser Woche fragen';

  @override
  String get yourDaysTodaySoFar => 'Heute bis jetzt';

  @override
  String yourDaysRecapTonight(String time) {
    return 'Zusammenfassung heute Abend um $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Noch keine Zusammenfassung';

  @override
  String get yourDaysWriteRecap => 'Zusammenfassung schreiben';

  @override
  String get yourDaysWriting => 'Wird geschrieben…';

  @override
  String get yourDaysNothingRecorded => 'Nichts aufgezeichnet';

  @override
  String get yourDaysLight => 'Wenig';

  @override
  String get yourDaysBusy => 'Viel';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Tage',
      one: '1 Tag',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Diese Tage zusammenfassen';

  @override
  String get yourDaysAsk => 'Zu diesen Tagen fragen';

  @override
  String get yourDaysSeeConversations => 'Gespräche ansehen';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Fasse meine Tage ($range) zusammen: Was passiert ist, was ich entschieden habe und was noch offen ist.';
  }

  @override
  String get activityLogTitle => 'Aktivitätsprotokoll';

  @override
  String get activityLogChangesTitle => 'Änderungen von Omi';

  @override
  String get activityLogHistoryTitle => 'Verarbeitungsverlauf';

  @override
  String get activityLogHistoryEmpty => 'Nichts anzuzeigen';

  @override
  String get activityLogAllChanges => 'Alle Änderungen';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Personen bereinigt',
      one: '1 Person bereinigt',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Erinnerungen aktualisiert',
      one: '1 Erinnerung aktualisiert',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufgaben aktualisiert',
      one: '1 Aufgabe aktualisiert',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Schreibweisen korrigiert',
      one: '1 Schreibweise korrigiert',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Gespräche aktualisiert',
      one: '1 Gespräch aktualisiert',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Änderungen vorgenommen',
      one: '1 Änderung vorgenommen',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Aufnahme · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream hat $count Personen bereinigt',
      one: 'Dream hat 1 Person bereinigt',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream hat $count Änderungen vorgenommen',
      one: 'Dream hat 1 Änderung vorgenommen',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen nur auf diesem Telefon',
      one: '1 Aufnahme nur auf diesem Telefon',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Vor $date senden';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Zum erneuten Versuchen tippen';

  @override
  String get phoneOnlyRecordingPaused => 'Aufnahme pausiert';

  @override
  String get phoneOnlySheetTitle => 'Nur auf diesem Telefon';

  @override
  String get phoneOnlySheetBody => 'Omi kann Audio bis zu 60 Tage nach der Aufnahme transkribieren.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Noch $count Tage',
      one: 'Noch 1 Tag',
      zero: 'Letzter Tag',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Alle transkribieren';

  @override
  String get phoneOnlyTranscribeBoth => 'Beide transkribieren';

  @override
  String get phoneOnlyRemindLater => 'In 3 Tagen erinnern';

  @override
  String get phoneOnlySaveAudio => 'Audio speichern';

  @override
  String get phoneOnlySaveAll => 'Alle speichern';

  @override
  String get phoneOnlySaveFailed => 'Audio konnte nicht gespeichert werden.';

  @override
  String get phoneOnlyTooOld => 'Zu alt zum Transkribieren';

  @override
  String get yourDaysAskWeekDraft => 'Fasse diese Woche zusammen';

  @override
  String get yourDaysAskDaysDraft => 'Fasse diese Tage zusammen';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count weitere',
      one: '+1 weitere',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Verbinde Omi mit deinen KI-Agenten';

  @override
  String get onboardingAiToolsMemoryTitle => 'Gib deiner KI ein Gedächtnis';

  @override
  String get onboardingAgentExample1 => 'Priya braucht die Halvorsen-Rechnung bis Donnerstag. Einen Entwurf erstellen?';

  @override
  String get onboardingAgentExample2 => 'Marcus will Dienstag um 10 Uhr über Preise sprechen. Einladung senden?';

  @override
  String get onboardingAgentExample3 => 'Dana: Die Verlängerung hängt am Onboarding-Fix. Eine Antwort entwerfen?';

  @override
  String get onboardingAgentExample4 => 'Lena: Das Teamtreffen findet jetzt in Asheville statt. Hotel umbuchen?';

  @override
  String get onboardingAgentExample5 =>
      'Joon braucht den Sicherheitsfragebogen vor dem Acme-Anruf. Schon mal anfangen?';

  @override
  String get onboardingAgentExample6 => 'Ines: Der Vorstand will Kündigungszahlen statt Umsatz. Auswertung ändern?';

  @override
  String get onboardingAgentExample7 => 'Tom hat euer 1:1 auf Mittwoch verlegt und möchte vorher den Roadmap-Entwurf.';

  @override
  String get onboardingAgentExample8 =>
      'Kenji will bis zum 14. nur fünf Kandidaten auf der Interviewliste haben. Soll ich die Liste kürzen?';

  @override
  String get onboardingAgentExample9 =>
      'Du hast Ben eine Antwort zum Pilotpreis nach dem Anruf versprochen. Einen Entwurf erstellen?';

  @override
  String get onboardingAgentExample10 => 'Rosas Team braucht den Migrationsplan schriftlich vor der Prüfung am Montag.';

  @override
  String get onboardingAgentExample11 => 'Mia hat Samstag Geburtstag und hat eine blaue Jacke erwähnt. Danach suchen?';

  @override
  String get onboardingAgentExample12 =>
      'Oma wird im Juni 90. Soll ich dich in der Woche daran erinnern, sie anzurufen?';

  @override
  String get onboardingAgentExample13 => 'Jonah wünscht sich den roten Roboterbausatz zum Geburtstag. Danach suchen?';

  @override
  String get onboardingAgentExample14 => 'Keiko tritt Donnerstag um 18 Uhr auf. Deinen Anruf um 18 Uhr verschieben?';

  @override
  String get onboardingAgentExample15 => 'Ravis Schwester kommt Freitag zu Besuch. Ideen fürs Abendessen zu viert?';

  @override
  String get onboardingAgentExample16 =>
      'Euer Jahrestag ist am 14. Du hast gesagt, Maren wünscht sich einen Plattenspieler.';

  @override
  String get onboardingAgentExample17 =>
      'Hana hat nach deinem Rezept für den Sauerteigansatz gefragt. Soll ich es ihr schicken?';

  @override
  String get onboardingAgentExample18 =>
      'Deine Mutter wird im April 60. Soll ich schon mal eine Reise nach Kyoto planen?';

  @override
  String get onboardingAgentExample19 => 'Du hast Noor die Fotos vom Eid-Fest versprochen. Jetzt teilen?';

  @override
  String get onboardingAgentExample20 =>
      'Dev landet Freitag um 9:40 Uhr, und du wolltest ihn abholen. In den Kalender eintragen?';

  @override
  String get onboardingAgentExample21 => 'Der Klempner kommt Dienstag zwischen 8 und 12 Uhr. Vormittag blocken?';

  @override
  String get onboardingAgentExample22 => 'Bremsen bis März wechseln, sagt der Mechaniker. 640 \$. Erinnerung setzen?';

  @override
  String get onboardingAgentExample23 => 'Frau Okafor braucht das Ausflugsformular bis Montag. Erinnerung setzen?';

  @override
  String get onboardingAgentExample24 =>
      'Laut Vermieter steigt die Miete ab 1.2. auf 1.850 \$. Datum der Mitteilung prüfen?';

  @override
  String get onboardingAgentExample25 =>
      'Du hast gesagt, Eier und Hafermilch sind alle. Beides auf die Einkaufsliste setzen?';

  @override
  String get onboardingAgentExample26 => 'Laut Amt läuft dein Reisepass im Mai ab. Einen neuen beantragen?';

  @override
  String get onboardingAgentExample27 => 'Klavier ist jetzt donnerstags um 16:15 Uhr. Mayas Abholzeiten anpassen?';

  @override
  String get onboardingAgentExample28 => 'Laut Tierarzt ist Biscuits Impfung am 3. März fällig. Termin buchen?';

  @override
  String get onboardingAgentExample29 => 'Die Genehmigungsstelle schließt freitags um 16 Uhr. Lieber Donnerstag hin?';

  @override
  String get onboardingAgentExample30 => 'Deine Buchhaltung braucht die Belege bis 31. Januar. Ordner dafür anlegen?';

  @override
  String get onboardingAgentExample31 => 'Du möchtest Portugiesisch lernen. Wie wäre es mit 10 Minuten am Tag?';

  @override
  String get onboardingAgentExample32 =>
      'Du hast gesagt, das Ramenlokal an der Fifth Avenue sei das beste der Stadt. Ich habe es gespeichert.';

  @override
  String get onboardingAgentExample33 => 'Du hast diese Woche dreimal den Marathon erwähnt. Einen Trainingsplan?';

  @override
  String get onboardingAgentExample34 =>
      'Drei Leute haben dasselbe Buch über Kyoto empfohlen. Es steht auf deiner Leseliste.';

  @override
  String get onboardingAgentExample35 => 'Du wolltest deinen Vater zurückrufen. Für Sonntag 20 Minuten einplanen?';

  @override
  String get onboardingAgentExample36 => 'Deine Idee vom Heimweg ist gespeichert: eine Mini-Bibliothek fürs Foyer.';

  @override
  String get onboardingAgentExample37 => 'Du willst Maya am Donnerstag nach dem Job fragen. Stichpunkte vorbereiten?';

  @override
  String get onboardingAgentExample38 =>
      'Zur Vorlesung: drei Kernideen und deine Frage. Soll ich die Zusammenfassung zeigen?';

  @override
  String get onboardingAgentExample39 => 'Beim Essen meintest du, Lissabon war 2019, nicht 2018. Soll ich das klären?';

  @override
  String get onboardingAgentExample40 => 'Beim Spaziergang hast du Jen das Rezept versprochen. Jetzt senden?';

  @override
  String get onboardingAgentExample41 => 'Deine Tochter hat dreimal nach dem Mond gefragt. Eine kindgerechte Antwort?';

  @override
  String get onboardingAgentExample42 =>
      'Du hast den Handwerker „den Typ mit dem Lieferwagen“ genannt. Möchtest du seine Nummer?';

  @override
  String get onboardingAgentExample43 =>
      'Im Flur hast du gesagt: „Lass uns Donnerstag noch mal übers Budget reden.“ Termin eintragen?';

  @override
  String get onboardingAgentExample44 => 'Bleibt es beim 5-km-Lauf am Samstag? Soll ich dich um 6:30 Uhr erinnern?';

  @override
  String get onboardingAgentExample45 =>
      'Du hast Ana gesagt, Berlin fällt aus. Soll ich die Hotelreservierung aufheben?';

  @override
  String get onboardingAgentExample46 =>
      'Du hast gesagt, der Thai schließt um 22 Uhr. Es ist 21:40 Uhr. Vorher anrufen?';

  @override
  String get onboardingAgentExample47 => 'Du hast gesagt, das Basilikum welkt. Soll ich dich ans Gießen erinnern?';

  @override
  String get homeListeningHintMessage =>
      'Sprich ganz normal. Eine Zusammenfassung erscheint ein paar Minuten, nachdem du fertig bist.';

  @override
  String get homeSampleConversationTitle => 'Dein erster Tag mit Omi';

  @override
  String get homeSampleConversationLabel => 'Beispiel';

  @override
  String get homeSampleConversationSummary =>
      'Die Zahnarztpraxis muss deine Zahnreinigung am Donnerstag verschieben. Sie bieten Freitag um 10 an und halten den Termin, wenn du bis Mittwoch zurückrufst.';

  @override
  String get homeSampleConversationTask => 'Bis Mittwoch die Zahnarztpraxis anrufen und Freitag um 10 bestätigen';

  @override
  String get homeSampleConversationLine1 =>
      'Hallo, hier ist die Zahnarztpraxis. Wir müssen Ihre Zahnreinigung am Donnerstag verschieben.';

  @override
  String get homeSampleConversationLine2 => 'Freitag könnte passen. Ich schaue nach und rufe zurück.';

  @override
  String get homeSampleConversationLine3 =>
      'Gern. Freitag um 10 ist frei. Rufen Sie bis Mittwoch an, dann halten wir den Termin für Sie frei.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return '$doneString von $totalString werden vorbereitet';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return '$savedString von $totalString Dateien gespeichert. $failedString konnten nicht gelesen werden.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Nicht genug freier Speicher. Zum Speichern dieser Audiodateien werden etwa $gigabytesString GB benötigt.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen können deinem Konto nicht zugeordnet werden',
      one: '1 Aufnahme kann deinem Konto nicht zugeordnet werden',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Sie stammen möglicherweise von einem anderen Konto, das auf diesem Telefon verwendet wurde.',
      one: 'Sie stammt möglicherweise von einem anderen Konto, das auf diesem Telefon verwendet wurde.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Alle herunterladen';

  @override
  String get captureCheckSttKey => 'API-Schlüssel prüfen';

  @override
  String get captureSttAudioRefused => 'Teile des Audios nicht transkribiert';

  @override
  String get capturePhoneWarm => 'Telefon warm, kurze Pause';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Hol dir $days weitere Tage gratis. Deine Testphase läuft jetzt bis zum $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return '$days weitere Tage gratis holen';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Erledigt. Deine kostenlose Testphase läuft jetzt bis zum $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/Monat im ersten Jahr';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/Monat im nächsten Jahr';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Jährliche Abrechnung: $amount am $date, danach $renewal pro Jahr. Heute wird nichts berechnet.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Dein Plan wird auf jährlich umgestellt. Jährliche Abrechnung: $amount am $date, danach $renewal pro Jahr. Heute wird nichts berechnet.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Für $price/Monat bleiben';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Erledigt. Dir werden $amount am $date berechnet.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount, abgebucht am $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Das sind $price/Monat für ein Jahr, danach $renewal pro Jahr. Heute wird nichts berechnet.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Dein Plan wird auf jährlich umgestellt. Das sind $price/Monat für ein Jahr, danach $renewal pro Jahr. Heute wird nichts berechnet.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Meinen Plan behalten';

  @override
  String get deviceCalendarTitle => 'Gerätekalender';

  @override
  String get deviceCalendarConnectBody => 'Kalender von diesem Gerät für Meeting-Notizen und Chat synchronisieren.';

  @override
  String get deviceCalendarAccessOff => 'Der Kalenderzugriff ist deaktiviert. Aktiviere ihn in den Einstellungen.';

  @override
  String get deviceCalendarNoCalendars => 'Keine Kalender auf diesem Gerät.';

  @override
  String get deviceCalendarOnThisDevice => 'Auf diesem Gerät';

  @override
  String get deviceCalendarSynced => 'Kalender synchronisiert';

  @override
  String get paywallTrialMonthlyNoTrial => 'Keine kostenlose Testphase';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, wird heute abgebucht';
  }

  @override
  String get paywallPlanHeadline => 'Das bekommst du mit Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Dein Audio ist auf diesem Telefon gespeichert. Omi versucht weiter, es automatisch hochzuladen.';

  @override
  String get syncBackupChecking => 'Omi prüft, ob der Server alle live aufgenommenen Audiodaten erhalten hat.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Dadurch werden alle $count Audiodateien dieser Aufnahme gelöscht.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration auf diesem Telefon ohne bestätigte Transkription';
  }

  @override
  String get syncReviewRecordings => 'Aufnahmen prüfen';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Aufnahmen von diesem Telefon ($duration) zur Transkription an Omi senden? Dadurch werden Cloud-Minuten verbraucht.';
  }

  @override
  String get syncSendToCloud => 'In die Cloud senden';

  @override
  String get syncKeepOnPhone => 'Auf dem Telefon behalten';

  @override
  String get syncPhoneReviewFailed =>
      'Diese Aufnahmen sind derzeit nicht für die Cloud-Transkription verfügbar. Bitte versuche es später erneut.';

  @override
  String get checkingRecording => 'Aufnahme wird überprüft…';

  @override
  String get noFailedRecordings => 'Keine fehlgeschlagenen Aufnahmen';

  @override
  String get reprocessShort => 'Neu verarbeiten';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Quellen',
      one: '1 Quelle',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Projekte';

  @override
  String get taskProjectUnknown => 'Projekt nicht verfügbar';

  @override
  String get taskProjectNew => 'Neues Projekt';

  @override
  String get taskProjectRename => 'Projekt umbenennen';

  @override
  String get taskProjectArchive => 'Projekt archivieren';

  @override
  String get taskProjectRestore => 'Projekt wiederherstellen';

  @override
  String get taskProjectAnchor => 'Wähle eine nicht zugewiesene Aufgabe aus, um dieses Projekt zu starten.';

  @override
  String get taskProjectName => 'Projektname';

  @override
  String get taskProjectMove => 'In Projekt verschieben';

  @override
  String get taskProjectError => 'Projekt konnte nicht aktualisiert werden. Versuche es erneut.';

  @override
  String get taskProjectLoadError => 'Projekte konnten nicht geladen werden.';

  @override
  String get taskProjectPartial =>
      'Einige Aufgaben konnten nicht verschoben werden. Prüfe, ob Projekt und Aufgaben dasselbe Ziel haben.';

  @override
  String get taskProjectArchived => 'Archiviert';

  @override
  String get taskProjectMismatch => 'Wähle ein offenes Projekt mit demselben Ziel.';

  @override
  String taskProjectAuto(String name) {
    return 'Zu $name hinzugefügt';
  }

  @override
  String get taskProjectCreateFailed =>
      'Neues Projekt konnte nicht erstellt werden. Die Aufgabe hat möglicherweise bereits ein Projekt.';

  @override
  String get projectCreateAction => 'Projekt erstellen';

  @override
  String get projectFirstTask => 'Erste Aufgabe';

  @override
  String get projectChooseTask => 'Vorhandene Aufgabe auswählen';

  @override
  String get projectNoProjects => 'Noch keine Projekte';

  @override
  String get projectEmptyHint => 'Fasse zusammengehörige Aufgaben in einem Projekt zusammen.';

  @override
  String get projectAlreadyExists => 'Ein Projekt mit diesem Namen existiert bereits.';

  @override
  String get projectArchivedHint => 'Stelle dieses Projekt wieder her, bevor du Aufgaben hinzufügst.';

  @override
  String get projectSavedTaskRetry => 'Aufgabe gespeichert. Versuche es erneut, um das Projekt fertig zu erstellen.';

  @override
  String get projectUseTask => 'Diese Aufgabe verwenden';

  @override
  String get projectChooseTitle => 'Aufgabe auswählen';

  @override
  String get projectCreatedFeedback => 'Projekt erstellt';

  @override
  String get taskProjectPickerTitle => 'Projekt';

  @override
  String get syncDetailsWaitingToUpload => 'Wartet auf Upload';

  @override
  String get syncDetailsOnDeviceOnly => 'Nur auf dem Gerät';

  @override
  String get dreamReportExplainer =>
      'Dream räumt dein Konto im Hintergrund auf. Es korrigiert Tippfehler und falsch verstandene Namen in deinen Gesprächen, führt Duplikate zusammen und macht aus dem, worüber du sprichst, Erinnerungen und vorgeschlagene Aufgaben.';

  @override
  String get dreamReportPassExplainer =>
      'Jeder Lauf ist ein Durchlauf: eine Prüfung dessen, was sich seit dem letzten Mal in deinem Konto geändert hat. Jede Änderung von Dream kannst du unter „Letzte Änderungen“ rückgängig machen.';

  @override
  String get googleTasksDueDateOnly =>
      'Deine Aufgaben werden mit deinem Google Tasks-Konto synchronisiert. Google Tasks behält das Fälligkeitsdatum, aber nicht die Uhrzeit. Die Erinnerungen von Omi kommen trotzdem zu der Zeit, die du festgelegt hast.';

  @override
  String get phoneRecordingsPickerTitle => 'Aufnahmen auf dem Gerät';

  @override
  String get phoneRecordingsPickerHint =>
      'Wähle die Aufnahmen aus, die in der Cloud transkribiert werden sollen. Es wird nichts gesendet, bis du bestätigst.';

  @override
  String get phoneRecordingsSearch => 'Nach Tag oder Uhrzeit suchen';

  @override
  String get phoneRecordingFromOmi => 'Von Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen ausgewählt',
      one: '1 Aufnahme ausgewählt',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return '$duration an die Cloud senden';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Aufnahmen an die Cloud senden?',
      one: '1 Aufnahme an die Cloud senden?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Sicherungskopien gespeicherter Gespräche';

  @override
  String get storageSavedBackupsSubtitle =>
      'Deine Gespräche sind bereits gespeichert. Wenn du diese Kopien auf dem Telefon löschst, wird Speicherplatz frei. Kurze Lücken, die bei der Transkription auf dem Gerät entstanden sind, lassen sich dann aber nicht mehr schließen.';

  @override
  String get storageDeleteBackups => 'Sicherungskopien von diesem Telefon löschen';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Sicherungskopien von Gesprächen löschen ($duration)?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Deine gespeicherten Gespräche bleiben erhalten. Kurze Lücken, die bei der Transkription auf dem Gerät entstanden sind, lassen sich danach nicht mehr aus diesen Kopien schließen. Während des Löschens wird die Synchronisierung pausiert.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Löscht auch Sicherungskopien gespeicherter Gespräche ($duration). Kurze Lücken, die bei der Transkription auf dem Gerät entstanden sind, lassen sich danach nicht mehr schließen.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Verbindungsverlauf nicht verfügbar';

  @override
  String get beeAudioKeyTitle => 'Bee-Audioschlüssel';

  @override
  String get beeAudioKeyIntro =>
      'Bee-Firmware ab 0.6.1 verschlüsselt Audio. Omi entschlüsselt es auf diesem Telefon mit dem Schlüssel deines Armbands. Ein Armband, das bereits einen Schlüssel hat, akzeptiert keinen neuen, daher braucht Omi den Schlüssel, den es bereits verwendet. Rufe ihn mit deinem Bee-Login ab oder füge ihn ein, wenn du ihn hast. Ein Schlüssel muss nur einmal abgerufen werden und wird danach wiederverwendet.';

  @override
  String get beeAudioKeyStoredNone => 'Kein Schlüssel für dieses Armband gespeichert';

  @override
  String get beeAudioKeyStoredToken => 'Gespeichert: vollständiges Bee-Schlüsseltoken';

  @override
  String get beeAudioKeyStoredBareKey => 'Gespeichert: 16-Byte-Audioschlüssel';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Letzte Verbindung: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Schlüssel mit Bee-Login abrufen';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi sendet dieselben Anfragen wie die Bee-App. Fügen Sie Ihr Sitzungstoken (den x-bee-token-Header aus einer Anfrage der Bee-App) und Ihre Wiederherstellungsphrase ein, oder die Werte x-bee-proof und x-bee-secret aus derselben Anfrage. Sie gehen nur an die Server von Bee und werden nicht gespeichert. Nur der abgerufene Schlüssel wird aufbewahrt, im sicheren Speicher dieses Telefons.';

  @override
  String get beeAudioKeyConnectFirst => 'Verbinde zuerst das Armband, damit Omi seine Geräte-ID lesen kann.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Sitzungstoken (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Wiederherstellungsphrase';

  @override
  String get beeAudioKeyOrProofSecret => 'Oder statt der Wiederherstellungsphrase:';

  @override
  String get beeAudioKeyProofLabel => 'Nachweis (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Geheimnis (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Schlüssel abrufen';

  @override
  String get beeAudioKeyFetching => 'Wird abgerufen...';

  @override
  String get beeAudioKeyPasteTitle => 'Vorhandenen Schlüssel einfügen';

  @override
  String get beeAudioKeyPasteBody =>
      'Füge den 16-Byte-Audioschlüssel oder das vollständige 108-Byte-Bee-Schlüsseltoken als hex oder base64 ein. Ein kompletter Schlüsselinstallations-Frame funktioniert auch, das führende 18 C0 wird automatisch entfernt.';

  @override
  String get beeAudioKeyPasteLabel => 'Schlüssel oder Schlüsseltoken';

  @override
  String get beeAudioKeyInvalid =>
      'Erwartet wird ein 16-Byte-Schlüssel oder ein 108-Byte-Bee-Schlüsseltoken als hex oder base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Dieses Schlüsseltoken wurde für ein anderes Armband ausgestellt.';

  @override
  String get beeAudioKeySave => 'Schlüssel speichern';

  @override
  String get beeAudioKeyReplace => 'Schlüssel ersetzen';

  @override
  String get beeAudioKeyCopy => 'Schlüssel kopieren';

  @override
  String get beeAudioKeyRemove => 'Schlüssel entfernen';

  @override
  String get beeAudioKeyRemoveTitle => 'Bee-Audioschlüssel entfernen?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi kann Audio von diesem Armband erst wieder entschlüsseln, wenn du den Schlüssel erneut hinzufügst. Der Schlüssel auf dem Armband ändert sich nicht. Kopiere den Schlüssel vorher, wenn du ihn behalten möchtest.';

  @override
  String get beeAudioKeySaved =>
      'Schlüssel gespeichert. Trenne das Armband und verbinde es erneut, um ihn zu verwenden.';

  @override
  String get beeAudioKeyCopied => 'Schlüssel kopiert. Bewahren Sie ihn an einem privaten Ort auf.';

  @override
  String get beeAudioKeySaveFailed => 'Der Schlüssel konnte nicht gespeichert werden.';

  @override
  String get beeAudioKeyFetchFailed => 'Der Schlüssel konnte nicht abgerufen werden. Versuche es erneut.';

  @override
  String get beeFetchSessionRejected =>
      'Bee hat das Sitzungstoken nicht akzeptiert. Kopiere ein neues und versuche es erneut.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee hat für dieses Konto keinen Wiederherstellungsschlüssel zurückgegeben.';

  @override
  String get beeFetchWrongPassphrase =>
      'Die Wiederherstellungsphrase stimmt nicht. Prüfe die Wörter und versuche es erneut.';

  @override
  String get beeFetchCredentialsRejected => 'Bee hat Nachweis und Geheimnis nicht akzeptiert.';

  @override
  String get beeFetchUnreadableResponse => 'Die Antwort von Bee enthielt kein Schlüsseltoken für dieses Armband.';

  @override
  String get beeFetchNetwork =>
      'Die Server von Bee sind nicht erreichbar. Prüfe deine Verbindung und versuche es erneut.';

  @override
  String get beeFetchServerError => 'Der Server von Bee hat einen Fehler zurückgegeben. Versuche es später erneut.';

  @override
  String get beeEncryptionReady => 'Verschlüsseltes Audio funktioniert.';

  @override
  String get beeEncryptionAwaitingAudio => 'Schlüssel gesetzt. Warte auf Audio vom Armband, um ihn zu bestätigen.';

  @override
  String get beeEncryptionOpus => 'Das Armband sendet Opus-Audio, das Omi von Bee noch nicht decodiert.';

  @override
  String get beeEncryptionNoSecureIds => 'Das Armband hat nicht auf die Anfrage nach der sicheren ID geantwortet.';

  @override
  String get beeEncryptionSealedNoKey =>
      'Das Armband hat bereits einen Schlüssel. Rufe ihn hier ab oder füge ihn ein und verbinde das Armband dann erneut.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Das Armband hat noch keinen Schlüssel und benötigt das vollständige 108-Byte-Bee-Schlüsseltoken. Rufe es mit deinem Bee-Login ab.';

  @override
  String get beeEncryptionInstallNoReply => 'Das Armband hat nicht auf die Schlüsselinstallation geantwortet.';

  @override
  String get beeEncryptionInstallRejected => 'Das Armband hat das Schlüsseltoken abgelehnt.';

  @override
  String get beeEncryptionNoSessionNonce => 'Das Armband hat keine Sitzungs-Nonce gesendet.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Dieser Schlüssel ist für dieses Armband ungültig, daher kommt kein Audio an. Gib den richtigen Schlüssel ein, dann startet das Audio von selbst wieder.';

  @override
  String get beeEncryptionSetupFailed =>
      'Die Einrichtung von verschlüsseltem Audio ist fehlgeschlagen. Verbinde das Armband erneut, um es noch einmal zu versuchen.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Dein $name verwendet die Firmware v$version, die das Audio verschlüsselt.\n\nOmi kann es decodieren, sobald der Audioschlüssel des Armbands vorliegt: Öffne die Geräteeinstellungen, tippe auf „Bee-Audioschlüssel“, rufe den Schlüssel mit deinem Bee-Login ab oder füge einen vorhandenen ein und verbinde das Armband dann erneut.\n\nBis ein Schlüssel hinzugefügt ist, funktioniert die Audioaufnahme mit dieser Firmware nicht.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Schlüssel kopieren?';

  @override
  String get beeAudioKeyCopyBody =>
      'Jeder mit diesem Schlüssel kann das Audio Ihres Armbands entschlüsseln, und andere Apps können die Zwischenablage lesen. Fügen Sie ihn sofort an einem privaten Ort ein. Omi leert die Zwischenablage nach 1 Minute.';

  @override
  String get restoreNoPlanHint =>
      'Kein aktiver Plan gefunden. War Pro in deinem Kauf enthalten? In deiner Bestell-E-Mail findest du einen Link oder Code.';

  @override
  String get restoreEnterCode => 'Code eingeben';

  @override
  String get shopifyClaimUsed => 'Dieses Angebot wurde bereits eingelöst.';

  @override
  String get shopifyClaimHasPlan => 'Du hast bereits einen aktiven Plan.';

  @override
  String get shopifyClaimRevoked => 'Dieses Angebot ist nicht mehr verfügbar.';

  @override
  String get shopifyClaimInvalid =>
      'Dieser Link ist ungültig. Den ursprünglichen Link findest du in deiner Bestell-E-Mail.';

  @override
  String get shopifyClaimFailed => 'Omi Pro konnte nicht aktiviert werden. Bitte versuche es erneut.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro ist bis $date aktiv.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Wir haben dein Omi Pro gefunden';

  @override
  String get playRestoreUnavailableTitle => 'Wiederherstellung nicht abgeschlossen';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Dein kostenloser Plan transkribiert auf deinem Telefon. Mit einem Upgrade wird in der Cloud transkribiert.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Jedes Antippen macht aus einer Aufnahme ein Transkript ohne Zusammenfassung und verbraucht dafür Minuten dieses Monats.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Diese Aufnahme gehört zu gespeicherten Gesprächen, daher kann dein Telefon sie nicht transkribieren. Wechsle zu Omi Pro, um in der Cloud zu transkribieren.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Dein Telefon transkribiert $freeAmount kostenlos, während es lädt. Die übrigen $linkedAmount gehören zu gespeicherten Gesprächen und erfordern Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Auf diesem Telefon fortfahren';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Die Cloud-Transkription endet am $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Cloud-Transkription bis $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Behalte sofortige Cloud-Transkripte mit Omi Pro. Andernfalls wechselt Omi zur unbegrenzten kostenlosen Transkription auf dem Gerät — automatisch über Nacht, während dein Telefon lädt, oder jederzeit auf Abruf (verbraucht Akku).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Dieses Telefon kann nicht selbst transkribieren. Wechsle zu Omi Pro, um auch nach dem $date zu transkribieren.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Warum dieses Telefon nicht transkribieren kann';

  @override
  String get phoneHelpAndroid17Body =>
      'Die Offline-Transkription ist auf Android 17 vorübergehend pausiert, um Abstürze zu verhindern. Deine Aufnahmen bleiben sicher auf deinem Telefon — oder wechsle für sofortige Cloud-Transkription zu Omi Pro.';

  @override
  String get phoneHelpProcessorBody =>
      'Die Transkription auf dem Gerät erfordert einen unterstützten 64-Bit-Telefonprozessor. Deine Aufnahmen bleiben sicher auf deinem Telefon — oder wechsle für sofortige Cloud-Transkription zu Omi Pro.';

  @override
  String get phoneHelpUnavailableBody =>
      'Die Transkription auf dem Gerät ist für dieses Telefon oder diese Sprache noch nicht verfügbar. Deine Aufnahmen bleiben sicher auf deinem Telefon — oder wechsle für sofortige Cloud-Transkription zu Omi Pro.';

  @override
  String get phoneHelpLinkedTitle => 'Warum dein Telefon das nicht transkribieren kann';

  @override
  String get phoneHelpLinkedBody =>
      'Diese Aufnahme enthält zusätzliche Sprache zu Gesprächen, die bereits in der Cloud gespeichert sind. Eine Transkription auf deinem Telefon würde doppelte Gespräche erzeugen. Wechsle zu Omi Pro, um sie automatisch mit deinen gespeicherten Gesprächen zusammenzuführen.';

  @override
  String get phoneHelpHowTitle => 'So funktioniert die Transkription auf dem Telefon';

  @override
  String get phoneHelpChargingTitle => 'Kostenlos über Nacht beim Laden';

  @override
  String get phoneHelpChargingBody =>
      'Omi transkribiert aufbewahrte Aufnahmen automatisch, während das Telefon angeschlossen ist (benötigt einmalig WLAN, um das Sprachmodell herunterzuladen).';

  @override
  String get phoneHelpOnDemandTitle => 'Jederzeit auf Abruf';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Tippe auf $button, um sofort zu verarbeiten (verbraucht Akku).';
  }

  @override
  String get phoneHelpProTitle => 'Sofort mit Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Mit einem Upgrade bekommst du Cloud-Transkripte in Echtzeit und Sprecher-Bezeichnungen, ohne auf das Ladegerät zu warten.';

  @override
  String get leadAgentTitle => 'Hauptagent';

  @override
  String leadAgentDescription(String name) {
    return 'Tippe auf deinen Anhänger und sprich. $name erhält, was du sagst, und antwortet im eigenen Chat.';
  }

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name ist noch nicht für Sprache eingerichtet. Kopiere diesen Prompt und füge ihn bei $name ein. Alles, was du bis dahin sagst, wartet dort.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Prompt zur Spracheinrichtung kopieren';

  @override
  String get leadAgentStatusListening => 'Hauptagent · Hört zu';

  @override
  String get leadAgentStatusWebhook => 'Hauptagent · Webhook';

  @override
  String get leadAgentStatusQueuing => 'Hauptagent · Offline, Warteschlange';

  @override
  String get leadAgentStatusVoiceReady => 'Bereit für Sprache';

  @override
  String leadAgentSentTo(String name) {
    return 'An $name gesendet';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'An $name gesendet · Zugestellt';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'An $name gesendet · In Warteschlange';
  }

  @override
  String get personaSourcesTitle => 'Let Your Persona Use Private Data?';

  @override
  String get personaSourcesPublishTitle => 'Make Your Persona Public?';

  @override
  String personaSourcesPublicBody(String name) {
    return '“$name” is public. People who chat with it can learn from anything it uses.';
  }

  @override
  String get personaSourcesNow => 'Right now that can include your private memories and recent conversations.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Once “$name” is public, people who chat with it can learn from anything it uses. Choose what that is.';
  }

  @override
  String get personaSourcesPublicOnly => 'Use Public Data Only';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Only memories set to public and your connected X posts. Omi rewrites your persona and its description to match.';

  @override
  String get personaSourcesAllow => 'Allow Private Data';

  @override
  String get personaSourcesAllowDetail =>
      'Also your private memories and recent conversations. Other people may find out what\'s in them.';

  @override
  String get personaSourcesLater =>
      'Nothing changes until you choose. You can answer or change this in Settings, under Data & Privacy.';

  @override
  String get personaSourcesChangeLater => 'You can change this later in Settings, under Data & Privacy.';

  @override
  String get personaSourcesSavedPublicOnly => 'Saved. Omi is rewriting your persona.';

  @override
  String get personaSourcesSavedAllowed => 'Saved. Your persona can use private data.';

  @override
  String get personaSourcesSetting => 'Public Persona';

  @override
  String get personaSourcesSettingDetail => 'What people can learn from your persona';

  @override
  String get personaSourcesStatePublicOnly => 'Uses public memories and X posts only';

  @override
  String get personaSourcesStateAllowed => 'Can use private memories and conversations';

  @override
  String get personaSourcesStateUnanswered => 'Not chosen yet. Can use recent conversations';
}
