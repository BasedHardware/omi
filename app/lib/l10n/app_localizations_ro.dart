// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Romanian Moldavian Moldovan (`ro`).
class AppLocalizationsRo extends AppLocalizations {
  AppLocalizationsRo([String locale = 'ro']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Distribuie rapoarte despre fiabilitatea înregistrării';

  @override
  String get chunkTimelineSharingDescription =>
      'Trimite orele înregistrărilor, starea încărcării și a dispozitivului către asistența Omi pentru a investiga înregistrările lipsă. Rapoartele nu includ sunet sau transcrieri.';

  @override
  String get sessionExpiredSignInAgain => 'Sesiunea a expirat — autentifică-te din nou.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Conversație';

  @override
  String get transcriptTab => 'Transcriere';

  @override
  String get actionItemsTab => 'Sarcini';

  @override
  String get deleteConversationTitle => 'Ștergi conversația?';

  @override
  String get conversationDeleteCloudWarning =>
      'Copiile din cloud se șterg din contul tău și de pe toate dispozitivele sincronizate. Ștergerea este definitivă după expirarea perioadei de anulare.';

  @override
  String get deleteConversationMessage =>
      'Se șterg și sarcinile, înregistrările audio și amintirile asociate. Amintirile pe care le-ai scris sau editat se păstrează.';

  @override
  String get confirm => 'Confirmă';

  @override
  String get cancel => 'Anulează';

  @override
  String get ok => 'Ok';

  @override
  String get delete => 'Șterge';

  @override
  String get add => 'Adaugă';

  @override
  String get update => 'Actualizați';

  @override
  String get save => 'Salvează';

  @override
  String get edit => 'Editează';

  @override
  String get close => 'Închide';

  @override
  String get clear => 'Curăță';

  @override
  String get copyTranscript => 'Copiază transcrierea';

  @override
  String get copySummary => 'Copiază rezumatul';

  @override
  String get copyConversationId => 'Copiază ID-ul conversației';

  @override
  String get conversationIdCopied => 'ID-ul conversației a fost copiat în clipboard';

  @override
  String get testPrompt => 'Testează promptul';

  @override
  String get reprocessConversation => 'Reprocesează conversația';

  @override
  String get deleteConversation => 'Șterge conversația';

  @override
  String get contentCopied => 'Conținut copiat în clipboard';

  @override
  String get failedToUpdateStarred => 'Nu s-a putut actualiza starea de favorit.';

  @override
  String get conversationUrlNotShared => 'URL-ul conversației nu a putut fi partajat.';

  @override
  String get errorProcessingConversation =>
      'Eroare la procesarea conversației. Te rugăm să încerci din nou mai târziu.';

  @override
  String get noInternetConnection => 'Fără conexiune la internet';

  @override
  String get unableToDeleteConversation => 'Nu se poate șterge conversația';

  @override
  String get somethingWentWrong => 'Ceva nu a mers bine! Te rugăm să încerci din nou mai târziu.';

  @override
  String get copyErrorMessage => 'Copiază mesajul de eroare';

  @override
  String get errorCopied => 'Mesaj de eroare copiat în clipboard';

  @override
  String get remaining => 'Rămas';

  @override
  String get loading => 'Se încarcă…';

  @override
  String get loadingDuration => 'Se încarcă durata…';

  @override
  String secondsCount(int count) {
    return '$count secunde';
  }

  @override
  String get people => 'Persoane';

  @override
  String get addNewPerson => 'Adaugă persoană nouă';

  @override
  String get editPerson => 'Editează persoana';

  @override
  String get createPersonHint => 'Creează o persoană nouă și antrenează Omi să recunoască și vorbirea ei!';

  @override
  String get speechProfile => 'Profil vocal';

  @override
  String sampleNumber(int number) {
    return 'Eșantion $number';
  }

  @override
  String get settings => 'Setări';

  @override
  String get language => 'Limbă';

  @override
  String get selectLanguage => 'Selectează limba';

  @override
  String get deleting => 'Se șterge…';

  @override
  String get pleaseCompleteAuthentication =>
      'Te rugăm să finalizezi autentificarea în browser. După ce ai terminat, revino la aplicație.';

  @override
  String get failedToStartAuthentication => 'Nu s-a putut inițializa autentificarea';

  @override
  String get importStarted => 'Import inițiat! Vei fi notificat când se finalizează.';

  @override
  String get failedToStartImport => 'Nu s-a putut inițializa importul. Te rugăm să încerci din nou.';

  @override
  String get couldNotAccessFile => 'Nu s-a putut accesa fișierul selectat';

  @override
  String get askOmi => 'Întreabă pe Omi';

  @override
  String get done => 'Gata';

  @override
  String get disconnected => 'Deconectat';

  @override
  String get searching => 'Se caută';

  @override
  String get connectDevice => 'Conectează dispozitivul';

  @override
  String get monthlyLimitReached => 'Ai atins limita lunară.';

  @override
  String get checkUsage => 'Verifică utilizarea';

  @override
  String get syncingRecordings => 'Se sincronizează înregistrările';

  @override
  String get recordingsToSync => 'Înregistrări de sincronizat';

  @override
  String get allCaughtUp => 'Totul este actualizat';

  @override
  String get sync => 'Sincronizează';

  @override
  String get pendantUpToDate => 'Pandantivul este actualizat';

  @override
  String get allRecordingsSynced => 'Toate înregistrările sunt sincronizate';

  @override
  String get syncingInProgress => 'Sincronizare în curs';

  @override
  String get readyToSync => 'Pregătit pentru sincronizare';

  @override
  String get tapSyncToStart => 'Apasă Sincronizează pentru a începe';

  @override
  String get pendantStopQuestionTitle => 'De ce ai renunțat să porți pandantivul?';

  @override
  String get pendantStopReasonUncomfortable => 'Inconfortabil de purtat';

  @override
  String get pendantStopReasonHabit => 'Am uitat de el sau nu m-am obișnuit niciodată cu el';

  @override
  String get pendantStopReasonCharging => 'Încărcarea este deranjantă';

  @override
  String get pendantStopReasonValue => 'Nu este suficient de util';

  @override
  String get pendantStopReasonDevice => 'O problemă cu dispozitivul';

  @override
  String get pendantStopReasonOther => 'Alt motiv';

  @override
  String get pendantStopOptionalNote => 'Adaugă o notă (opțional)';

  @override
  String get pendantStopSendNote => 'Trimite nota';

  @override
  String get pendantStopQuestionThanks => 'Mulțumim pentru feedback';

  @override
  String get pendantNotConnected => 'Pandantivul nu este conectat. Conectează pentru a sincroniza.';

  @override
  String get everythingSynced => 'Totul este deja sincronizat.';

  @override
  String get recordingsNotSynced => 'Ai înregistrări care nu sunt încă sincronizate.';

  @override
  String get syncingBackground => 'Vom continua să sincronizăm înregistrările în fundal.';

  @override
  String get noConversationsYet => 'Încă nu există conversații';

  @override
  String get noStarredConversations => 'Nicio conversație cu stea';

  @override
  String get starConversationHint =>
      'Pentru a marca o conversație ca favorită, deschide-o și apasă iconița de stea din antet.';

  @override
  String get searchConversations => 'Căutare conversații';

  @override
  String selectedCount(int count) {
    return '$count selectate';
  }

  @override
  String get merge => 'Combină';

  @override
  String get mergeConversations => 'Combină conversațiile';

  @override
  String mergeConversationsMessage(int count) {
    return 'Aceasta va combina $count conversații într-una singură. Conversațiile originale vor fi șterse și nu vor putea fi restaurate.';
  }

  @override
  String get mergingInBackground => 'Se combină în fundal. Acest lucru poate dura câteva momente.';

  @override
  String get failedToStartMerge => 'Nu s-a putut inițializa combinarea';

  @override
  String get askAnything => 'Întreabă orice';

  @override
  String get noMessagesYet => 'Încă nu există mesaje!\nDe ce nu începi o conversație?';

  @override
  String get deletingMessages => 'Ștergerea mesajelor din memoria Omi…';

  @override
  String get messageCopied => '✨ Mesaj copiat în clipboard';

  @override
  String get cannotReportOwnMessage => 'Nu poți raporta propriile mesaje.';

  @override
  String get reportMessage => 'Raportați mesajul';

  @override
  String get reportMessageConfirm => 'Raportezi acest mesaj?';

  @override
  String get messageReported => 'Mesaj raportat cu succes.';

  @override
  String get thankYouFeedback => 'Mulțumim pentru feedback!';

  @override
  String get clearChat => 'Șterge conversația';

  @override
  String get clearChatConfirm => 'Toate mesajele din acest chat vor fi șterse. Această acțiune nu poate fi anulată.';

  @override
  String get maxFilesLimit => 'Poți încărca doar 4 fișiere simultan';

  @override
  String get chatWithOmi => 'Chat cu Omi';

  @override
  String get apps => 'Aplicații';

  @override
  String get noAppsFound => 'Nu s-au găsit aplicații';

  @override
  String get tryAdjustingSearch => 'Încearcă să ajustezi căutarea sau filtrele';

  @override
  String get createYourOwnApp => 'Creează-ți propria aplicație';

  @override
  String get searchApps => 'Căutați aplicații';

  @override
  String get myApps => 'Creat de mine';

  @override
  String get installedApps => 'Aplicații instalate';

  @override
  String get unableToFetchApps =>
      'Nu s-au putut prelua aplicațiile :(\n\nTe rugăm să verifici conexiunea la internet și să încerci din nou.';

  @override
  String get aboutOmi => 'Despre Omi';

  @override
  String get privacyPolicy => 'Politica de confidențialitate';

  @override
  String get visitWebsite => 'Vizitați site-ul web';

  @override
  String get helpOrInquiries => 'Ajutor sau întrebări?';

  @override
  String get joinCommunity => 'Alătură-te comunității!';

  @override
  String get deleteAccountTitle => 'Șterge contul';

  @override
  String get deleteAccountConfirm => 'Ești sigur că vrei să îți ștergi contul?';

  @override
  String get cannotBeUndone => 'Acest lucru nu poate fi anulat.';

  @override
  String get allDataErased => 'Amintirile și conversațiile tale vor fi șterse.';

  @override
  String get appsDisconnected => 'Aplicațiile și integrările tale vor fi deconectate.';

  @override
  String get exportBeforeDelete =>
      'Poți exporta datele înainte de a-ți șterge contul, dar odată șters, nu poate fi recuperat.';

  @override
  String get deleteAccountCheckbox =>
      'Înțeleg că ștergerea contului meu este permanentă și toate datele, inclusiv amintirile și conversațiile, vor fi pierdute și nu pot fi recuperate.';

  @override
  String get areYouSure => 'Ești sigur?';

  @override
  String get deleteAccountFinal =>
      'Această acțiune este ireversibilă și va șterge permanent contul tău și toate datele asociate. Ești sigur că vrei să continui?';

  @override
  String get deleteNow => 'Șterge acum';

  @override
  String get goBack => 'Înapoi';

  @override
  String get checkBoxToConfirm =>
      'Bifează caseta pentru a confirma că înțelegi că ștergerea contului este permanentă și ireversibilă.';

  @override
  String get profile => 'Profil';

  @override
  String get name => 'Nume';

  @override
  String get email => 'E-mail';

  @override
  String get customVocabulary => 'Vocabular Personalizat';

  @override
  String get identifyingOthers => 'Identificarea Altora';

  @override
  String get paymentMethods => 'Metode de Plată';

  @override
  String get conversationDisplay => 'Afișare Conversații';

  @override
  String get dataPrivacy => 'Confidențialitatea Datelor';

  @override
  String get userId => 'ID Utilizator';

  @override
  String get notSet => 'Nu este setat';

  @override
  String get userIdCopied => 'ID utilizator copiat în clipboard';

  @override
  String get systemDefault => 'Implicit sistem';

  @override
  String get planAndUsage => 'Plan și utilizare';

  @override
  String get offlineSync => 'Sincronizare offline';

  @override
  String get autoSync => 'Sincronizare automată';

  @override
  String get autoSyncDescription => 'Sincronizează automat înregistrările offline când dispozitivul tău se conectează';

  @override
  String get omiButtonActions => 'Acțiuni buton Omi';

  @override
  String get deviceSettings => 'Setări dispozitiv';

  @override
  String get integrations => 'Integrări';

  @override
  String get suggestFeature => 'Sugerează o funcție';

  @override
  String get helpCenter => 'Centru de asistență';

  @override
  String get developerSettings => 'Setări dezvoltator';

  @override
  String get getOmiForMac => 'Obține Omi pentru Mac';

  @override
  String get referralProgram => 'Program de recomandări';

  @override
  String get signOut => 'Deconectare';

  @override
  String get appAndDeviceCopied => 'Detalii aplicație și dispozitiv copiate';

  @override
  String get wrapped2025 => 'Retrospectiva 2025';

  @override
  String get yourPrivacyYourControl => 'Confidențialitatea ta, sub controlul tău';

  @override
  String get learnMore => 'Află mai multe…';

  @override
  String get dataProtectionLevel => 'Nivel de protecție a datelor';

  @override
  String get appAccess => 'Acces aplicații';

  @override
  String get appAccessDesc =>
      'Următoarele aplicații pot accesa datele tale. Apasă pe o aplicație pentru a-i gestiona permisiunile.';

  @override
  String get noAppsExternalAccess => 'Nicio aplicație instalată nu are acces extern la datele tale.';

  @override
  String get deviceName => 'Nume dispozitiv';

  @override
  String get deviceId => 'ID dispozitiv';

  @override
  String get firmware => 'Firmware';

  @override
  String get sdCardSync => 'Sincronizare card SD';

  @override
  String get hardwareRevision => 'Revizie hardware';

  @override
  String get modelNumber => 'Număr model';

  @override
  String get manufacturer => 'Producător';

  @override
  String get doubleTap => 'Dublă apăsare';

  @override
  String get ledBrightness => 'Luminozitate LED';

  @override
  String get micGain => 'Câștig microfon';

  @override
  String get disconnect => 'Deconectează';

  @override
  String get forgetDevice => 'Uită dispozitivul';

  @override
  String get chargingIssues => 'Probleme de încărcare';

  @override
  String get disconnectDevice => 'Deconectează dispozitivul';

  @override
  String get unpairDevice => 'Deconectează dispozitivul';

  @override
  String get unpairAndForget => 'Deperechează și uită dispozitivul';

  @override
  String get deviceDisconnectedMessage => 'Omi-ul tău a fost deconectat 😔';

  @override
  String get deviceUnpairedMessage =>
      'Dispozitiv deconectat. Mergeți la Setări > Bluetooth și uitați dispozitivul pentru a finaliza deconectarea.';

  @override
  String get unpairDialogTitle => 'Deperechează dispozitivul';

  @override
  String get unpairDialogMessage =>
      'Acest lucru va deperechia dispozitivul astfel încât să poată fi conectat la alt telefon. Va trebui să mergi la Setări > Bluetooth și să uiți dispozitivul pentru a finaliza procesul.';

  @override
  String get deviceLastKnownLocation => 'Ultima locație cunoscută';

  @override
  String get deviceApproximateLocation => 'Ultima locație aproximativă';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Văzut ultima dată $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Văzut ultima dată chiar acum';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Locație salvată $when, înainte de deconectare';
  }

  @override
  String get openInMaps => 'Deschide în Hărți';

  @override
  String get deviceSaveLastLocation => 'Salvează ultima locație';

  @override
  String get deviceSaveLastLocationDesc =>
      'Permite accesul la locație pentru a vedea unde se deconectează dispozitivul data viitoare.';

  @override
  String get deviceNotConnected => 'Dispozitiv neconectat';

  @override
  String get connectDeviceMessage =>
      'Conectează dispozitivul Omi pentru a accesa\nsetările și personalizarea dispozitivului';

  @override
  String get deviceInfoSection => 'Informații dispozitiv';

  @override
  String get customizationSection => 'Personalizare';

  @override
  String get hardwareSection => 'Hardware';

  @override
  String get v2Undetected => 'Sincronizarea offline nu este disponibilă';

  @override
  String get v2UndetectedMessage =>
      'Sincronizarea offline necesită un dispozitiv Omi conectat cu stocare pe card SD. Dispozitivul tău actual nu o acceptă.';

  @override
  String get endConversation => 'Încheie conversația';

  @override
  String get pauseResume => 'Pauză/Reia';

  @override
  String get starConversation => 'Marchează conversația ca favorită';

  @override
  String get doubleTapAction => 'Acțiune dublă apăsare';

  @override
  String get endAndProcess => 'Încheie și procesează conversația';

  @override
  String get pauseResumeRecording => 'Pauză/Reia înregistrarea';

  @override
  String get starOngoing => 'Marchează conversația în curs ca favorită';

  @override
  String get off => 'Oprit';

  @override
  String get max => 'Maxim';

  @override
  String get mute => 'Mut';

  @override
  String get quiet => 'Silențios';

  @override
  String get normal => 'Normal';

  @override
  String get high => 'Ridicat';

  @override
  String get micGainDescMuted => 'Microfonul este mut';

  @override
  String get micGainDescLow => 'Foarte silențios - pentru medii zgomotoase';

  @override
  String get micGainDescModerate => 'Silențios - pentru zgomot moderat';

  @override
  String get micGainDescNeutral => 'Neutru - înregistrare echilibrată';

  @override
  String get micGainDescSlightlyBoosted => 'Ușor amplificat - utilizare normală';

  @override
  String get micGainDescBoosted => 'Amplificat - pentru medii liniștite';

  @override
  String get micGainDescHigh => 'Ridicat - pentru voci distante sau line';

  @override
  String get micGainDescVeryHigh => 'Foarte ridicat - pentru surse foarte liniștite';

  @override
  String get micGainDescMax => 'Maxim - folosește cu atenție';

  @override
  String get developerSettingsTitle => 'Setări dezvoltator';

  @override
  String get saving => 'Se salvează…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'Transcriere';

  @override
  String get conversationTimeout => 'Timeout conversație';

  @override
  String get conversationTimeoutConfig => 'Cât timp așteaptă Omi în liniște înainte să încheie o conversație';

  @override
  String get importData => 'Importă date';

  @override
  String get debugDiagnostics => 'Depanare și diagnosticare';

  @override
  String get endpointUrl => 'URL punct final';

  @override
  String get noApiKeys => 'Încă nu există chei API';

  @override
  String get createKeyToStart => 'Creează o cheie pentru a începe';

  @override
  String get createKey => 'Creează Cheie';

  @override
  String get docs => 'Documentație';

  @override
  String get yourOmiInsights => 'Statisticile tale Omi';

  @override
  String get today => 'Astăzi';

  @override
  String get thisMonth => 'Luna aceasta';

  @override
  String get thisYear => 'Anul acesta';

  @override
  String get allTime => 'Toate timpurile';

  @override
  String get noActivityYet => 'Încă nu există activitate';

  @override
  String get startConversationToSeeInsights =>
      'Începe o conversație cu Omi\npentru a vedea statisticile de utilizare aici.';

  @override
  String get listening => 'Ascultare';

  @override
  String get listeningSubtitle => 'Timpul total în care Omi a ascultat activ.';

  @override
  String get understanding => 'Înțelegere';

  @override
  String get providing => 'Furnizare';

  @override
  String get providingSubtitle => 'Sarcini și notițe, capturate automat.';

  @override
  String get remembering => 'Memorare';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Gestionează planul';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Planul tău se va anula pe $date.';
  }

  @override
  String get basicPlan => 'Plan gratuit';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used din $limit minute utilizate';
  }

  @override
  String get upgrade => 'Actualizare';

  @override
  String get upgradeToUnlimited => 'Actualizează la Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Planul tău include $limit minute gratuite pe lună. Fă upgrade pentru a deveni nelimitat.';
  }

  @override
  String get shareStatsMessage => 'Împărtășesc statisticile mele Omi! (omi.me - asistentul tău AI mereu activ)';

  @override
  String get sharePeriodToday => 'Astăzi, Omi a:';

  @override
  String get sharePeriodMonth => 'Luna aceasta, Omi a:';

  @override
  String get sharePeriodYear => 'Anul acesta, Omi a:';

  @override
  String get sharePeriodAllTime => 'Până acum, Omi a:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Ascultat timp de $minutes minute';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Înțeles $words cuvinte';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Furnizat $count perspective';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Memorat $count amintiri';
  }

  @override
  String get debugLogs => 'Jurnale de depanare';

  @override
  String get debugLogsAutoDelete => 'Se șterg automat după 3 zile.';

  @override
  String get noLogFilesFound => 'Nu s-au găsit fișiere jurnal.';

  @override
  String get omiDebugLog => 'Jurnal de depanare Omi';

  @override
  String get logShared => 'Jurnal partajat';

  @override
  String get selectLogFile => 'Selectează fișier jurnal';

  @override
  String get shareLogs => 'Distribuiți jurnalele';

  @override
  String get debugLogCleared => 'Jurnal de depanare șters';

  @override
  String get exportStarted => 'Export inițiat. Acest lucru poate dura câteva secunde…';

  @override
  String get exportAllData => 'Exportă toate datele';

  @override
  String get exportDataDesc => 'Exportă conversațiile într-un fișier JSON';

  @override
  String get exportedConversations => 'Conversații exportate din Omi';

  @override
  String get exportShared => 'Export partajat';

  @override
  String get deleteKnowledgeGraphTitle => 'Ștergi graficul de cunoștințe?';

  @override
  String get knowledgeGraphDeleted => 'Graficul de cunoștințe a fost șters';

  @override
  String deleteGraphFailed(String error) {
    return 'Nu s-a putut șterge graficul: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Șterge graficul de cunoștințe';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'Server MCP';

  @override
  String get mcpServerDesc => 'Conectează asistenți AI la datele tale';

  @override
  String get serverUrl => 'URL server';

  @override
  String get urlCopied => 'URL copiat';

  @override
  String get apiKeyAuth => 'Autentificare cheie API';

  @override
  String get header => 'Antet';

  @override
  String get authorizationBearer => 'Authorization: Bearer <cheie>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'ID client';

  @override
  String get clientSecret => 'Secret client';

  @override
  String get useMcpApiKey => 'Folosește cheia ta API MCP';

  @override
  String get webhooks => 'Webhook-uri';

  @override
  String get conversationEvents => 'Evenimente conversație';

  @override
  String get newConversationCreated => 'Conversație nouă creată';

  @override
  String get realtimeTranscript => 'Transcriere în timp real';

  @override
  String get transcriptReceived => 'Transcriere primită';

  @override
  String get audioBytes => 'Bytes audio';

  @override
  String get audioDataReceived => 'Date audio primite';

  @override
  String get intervalSeconds => 'Interval (secunde)';

  @override
  String get daySummary => 'Rezumat zilnic';

  @override
  String get summaryGenerated => 'Rezumat generat';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Copiază configurația';

  @override
  String get configCopied => 'Configurație copiată în clipboard';

  @override
  String get listeningMins => 'Ascultare (minute)';

  @override
  String get understandingWords => 'Înțelegere (cuvinte)';

  @override
  String get insights => 'Perspective';

  @override
  String get memories => 'Amintiri';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used din $limit minute utilizate luna aceasta';
  }

  @override
  String get visibility => 'Vizibilitate';

  @override
  String get visibilitySubtitle => 'Controlează care conversații apar în lista ta';

  @override
  String get showShortConversations => 'Afișează conversații scurte';

  @override
  String get showShortConversationsDesc => 'Afișează conversații mai scurte decât pragul';

  @override
  String get showDiscardedConversations => 'Afișează conversațiile filtrate';

  @override
  String get showDiscardedConversationsDesc =>
      'Include conversațiile filtrate și cele cu zgomot de fundal pe ecranul principal';

  @override
  String get shortConversationThreshold => 'Prag conversații scurte';

  @override
  String get shortConversationThresholdSubtitle =>
      'Conversațiile mai scurte decât aceasta vor fi ascunse dacă nu este activată opțiunea de mai sus';

  @override
  String get durationThreshold => 'Prag durată';

  @override
  String get durationThresholdDesc => 'Ascunde conversații mai scurte decât aceasta';

  @override
  String minLabel(int count) {
    return '$count min';
  }

  @override
  String get customVocabularyTitle => 'Vocabular personalizat';

  @override
  String get addWords => 'Adaugă cuvinte';

  @override
  String get addWordsDesc => 'Nume, termeni sau cuvinte neobișnuite';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Conectare';

  @override
  String get comingSoon => 'În curând';

  @override
  String get integrationsFooter => 'Conectează aplicațiile tale pentru a vizualiza date și statistici în chat.';

  @override
  String get completeAuthInBrowser =>
      'Te rugăm să finalizezi autentificarea în browser. După ce ai terminat, revino la aplicație.';

  @override
  String failedToStartAuth(String appName) {
    return 'Nu s-a putut inițializa autentificarea $appName';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Deconectezi $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Poți reconecta $appName oricând.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Deconectat de la $appName';
  }

  @override
  String get failedToDisconnect => 'Nu s-a putut deconecta';

  @override
  String connectTo(String appName) {
    return 'Conectează-te la $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Va trebui să autorizezi Omi să acceseze datele tale $appName. Aceasta va deschide browser-ul pentru autentificare.';
  }

  @override
  String get continueAction => 'Continuă';

  @override
  String get languageTitle => 'Limbă';

  @override
  String get primaryLanguage => 'Limba principală';

  @override
  String get automaticTranslation => 'Traducere automată';

  @override
  String get detectLanguages => 'Detectează peste 10 limbi';

  @override
  String get authorizeSavingRecordings => 'Autorizează salvarea înregistrărilor';

  @override
  String get thanksForAuthorizing => 'Mulțumim pentru autorizare!';

  @override
  String get needYourPermission => 'Avem nevoie de permisiunea ta';

  @override
  String get alreadyGavePermission =>
      'Ne-ai dat deja permisiunea de a salva înregistrările tale. Iată un memento despre motivul pentru care avem nevoie:';

  @override
  String get wouldLikePermission => 'Am dori permisiunea ta de a salva înregistrările vocale. Iată de ce:';

  @override
  String get improveSpeechProfile => 'Îmbunătățește profilul tău vocal';

  @override
  String get improveSpeechProfileDesc =>
      'Folosim înregistrările pentru a antrena și îmbunătăți în continuare profilul tău vocal personal.';

  @override
  String get trainFamilyProfiles => 'Antrenează profiluri pentru prieteni și familie';

  @override
  String get trainFamilyProfilesDesc =>
      'Înregistrările tale ne ajută să recunoaștem și să creăm profiluri pentru prietenii și familia ta.';

  @override
  String get enhanceTranscriptAccuracy => 'Îmbunătățește acuratețea transcrierii';

  @override
  String get legalNotice =>
      'Notificare legală: Legalitatea înregistrării și stocării datelor vocale poate varia în funcție de locația ta și modul în care folosești această funcție. Este responsabilitatea ta să te asiguri că respecți legile și reglementările locale.';

  @override
  String get alreadyAuthorized => 'Deja autorizat';

  @override
  String get authorize => 'Autorizează';

  @override
  String get revokeAuthorization => 'Revocă autorizarea';

  @override
  String get authorizationSuccessful => 'Autorizare reușită!';

  @override
  String get failedToAuthorize => 'Nu s-a putut autoriza. Te rugăm să încerci din nou.';

  @override
  String get authorizationRevoked => 'Autorizare revocată.';

  @override
  String get recordingsDeleted => 'Înregistrări șterse.';

  @override
  String get failedToRevoke => 'Nu s-a putut revoca autorizarea. Te rugăm să încerci din nou.';

  @override
  String get permissionRevokedTitle => 'Permisiune revocată';

  @override
  String get permissionRevokedMessage => 'Vrei să ștergem toate înregistrările tale existente?';

  @override
  String get yes => 'Da';

  @override
  String get editName => 'Editează numele';

  @override
  String get howShouldOmiCallYou => 'Cum ar trebui Omi să te numească?';

  @override
  String get enterYourName => 'Introduceți numele dvs.';

  @override
  String get nameCannotBeEmpty => 'Numele nu poate fi gol';

  @override
  String get nameUpdatedSuccessfully => 'Nume actualizat cu succes!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Citește calendarele selectate. Evenimentele noi folosesc $calendar.';
  }

  @override
  String get calendarSettings => 'Setări calendar';

  @override
  String get calendarProviders => 'Furnizori calendar';

  @override
  String get macOsCalendar => 'Calendar macOS';

  @override
  String get connectMacOsCalendar => 'Conectează calendarul tău local macOS';

  @override
  String get googleCalendar => 'Google Calendar';

  @override
  String get syncGoogleAccount => 'Sincronizează cu contul tău Google';

  @override
  String get showMeetingsMenuBar => 'Afișează întâlnirile viitoare în bara de meniu';

  @override
  String get showMeetingsMenuBarDesc =>
      'Afișează următoarea întâlnire și timpul rămas până începe în bara de meniu macOS';

  @override
  String get showEventsNoParticipants => 'Afișează evenimente fără participanți';

  @override
  String get showEventsNoParticipantsDesc =>
      'Când este activat, Coming Up afișează evenimente fără participanți sau link video.';

  @override
  String get yourMeetings => 'Întâlnirile tale';

  @override
  String get refresh => 'Actualizează';

  @override
  String get noUpcomingMeetings => 'Nu există întâlniri viitoare';

  @override
  String get checkingNextDays => 'Se verifică următoarele 30 de zile';

  @override
  String get tomorrow => 'Mâine';

  @override
  String get googleCalendarComingSoon => 'Integrarea Google Calendar va fi disponibilă în curând!';

  @override
  String connectedAsUser(String userId) {
    return 'Conectat ca utilizator: $userId';
  }

  @override
  String get defaultWorkspace => 'Spațiu de lucru implicit';

  @override
  String get tasksCreatedInWorkspace => 'Sarcinile vor fi create în acest spațiu de lucru';

  @override
  String get defaultProjectOptional => 'Proiect implicit (opțional)';

  @override
  String get leaveUnselectedTasks => 'Lasă neselectat pentru a crea sarcini fără proiect';

  @override
  String get noProjectsInWorkspace => 'Nu s-au găsit proiecte în acest spațiu de lucru';

  @override
  String get conversationTimeoutDesc =>
      'Alege cât timp să aștepți în tăcere înainte de a încheia automat o conversație:';

  @override
  String get timeout2Minutes => '2 minute';

  @override
  String get timeout2MinutesDesc => 'Încheie conversația după 2 minute de tăcere';

  @override
  String get timeout5Minutes => '5 minute';

  @override
  String get timeout5MinutesDesc => 'Încheie conversația după 5 minute de tăcere';

  @override
  String get timeout10Minutes => '10 minute';

  @override
  String get timeout10MinutesDesc => 'Încheie conversația după 10 minute de tăcere';

  @override
  String get timeout30Minutes => '30 de minute';

  @override
  String get timeout30MinutesDesc => 'Încheie conversația după 30 de minute de tăcere';

  @override
  String get timeout4Hours => '4 ore';

  @override
  String get timeout4HoursDesc => 'Încheie conversația după 4 ore de tăcere';

  @override
  String get conversationEndAfterHours => 'Conversațiile se vor încheia acum după 4 ore de tăcere';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Conversațiile se vor încheia acum după $minutes minut(e) de tăcere';
  }

  @override
  String get tellUsPrimaryLanguage => 'Spune-ne limba ta principală';

  @override
  String get languageForTranscription => 'Omi folosește această limbă pentru transcriere, rezumate și amintiri.';

  @override
  String get singleLanguageModeInfo =>
      'Modul limbă unică este activat. Traducerea este dezactivată pentru o acuratețe mai mare.';

  @override
  String get searchLanguageHint => 'Caută limba după nume sau cod';

  @override
  String get noLanguagesFound => 'Nu s-au găsit limbi';

  @override
  String get skip => 'Omite';

  @override
  String languageSetTo(String language) {
    return 'Limba setată la $language';
  }

  @override
  String get failedToSetLanguage => 'Nu s-a putut seta limba';

  @override
  String appSettings(String appName) {
    return 'Setări $appName';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Deconectezi de la $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Aceasta va elimina autentificarea ta $appName. Va trebui să te reconectezi pentru a o folosi din nou.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Conectat la $appName';
  }

  @override
  String get account => 'Cont';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Sarcinile tale vor fi sincronizate cu contul tău $appName';
  }

  @override
  String get defaultSpace => 'Spațiu implicit';

  @override
  String get selectSpaceInWorkspace => 'Selectează un spațiu în spațiul tău de lucru';

  @override
  String get noSpacesInWorkspace => 'Nu s-au găsit spații în acest spațiu de lucru';

  @override
  String get defaultList => 'Listă implicită';

  @override
  String get tasksAddedToList => 'Sarcinile vor fi adăugate la această listă';

  @override
  String get noListsInSpace => 'Nu s-au găsit liste în acest spațiu';

  @override
  String failedToLoadRepos(String error) {
    return 'Nu s-au putut încărca repository-urile: $error';
  }

  @override
  String get defaultRepoSaved => 'Repository implicit salvat';

  @override
  String get failedToSaveDefaultRepo => 'Nu s-a putut salva repository-ul implicit';

  @override
  String get defaultRepository => 'Repository implicit';

  @override
  String get selectDefaultRepoDesc =>
      'Selectează un repository implicit pentru crearea de issue-uri. Poți specifica totuși un repository diferit când creezi issue-uri.';

  @override
  String get noReposFound => 'Nu s-au găsit repository-uri';

  @override
  String get private => 'Privat';

  @override
  String updatedDate(String date) {
    return 'Actualizat $date';
  }

  @override
  String get yesterday => 'Ieri';

  @override
  String daysAgo(int count) {
    return 'acum $count zile';
  }

  @override
  String get oneWeekAgo => 'acum 1 săptămână';

  @override
  String weeksAgo(int count) {
    return 'acum $count săptămâni';
  }

  @override
  String get oneMonthAgo => 'acum 1 lună';

  @override
  String monthsAgo(int count) {
    return 'acum $count luni';
  }

  @override
  String get issuesCreatedInRepo => 'Issue-urile vor fi create în repository-ul tău implicit';

  @override
  String get taskIntegrations => 'Integrări sarcini';

  @override
  String get configureSettings => 'Configurează setările';

  @override
  String get completeAuthBrowser =>
      'Te rugăm să finalizezi autentificarea în browser. După ce ai terminat, revino la aplicație.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Nu s-a putut inițializa autentificarea $appName';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Conectează-te la $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Va trebui să autorizezi Omi să creeze sarcini în contul tău $appName. Aceasta va deschide browser-ul pentru autentificare.';
  }

  @override
  String get continueButton => 'Continuați';

  @override
  String appIntegration(String appName) {
    return 'Integrare $appName';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName nu este încă acceptat.';
  }

  @override
  String get gotIt => 'Am înțeles';

  @override
  String get tasksExportedOneApp => 'Sarcinile pot fi exportate către o singură aplicație odată.';

  @override
  String get completeYourUpgrade => 'Finalizează upgrade-ul';

  @override
  String get importConfiguration => 'Importă configurația';

  @override
  String get exportConfiguration => 'Exportă configurația';

  @override
  String get bringYourOwn => 'Folosește propriul tău';

  @override
  String get payYourSttProvider => 'Gratuit în Omi. Plătești direct furnizorului de transcriere.';

  @override
  String get omiUnlimited => 'Omi Nelimitat';

  @override
  String get hostRequired => 'Host-ul este necesar';

  @override
  String get validPortRequired => 'Port valid este necesar';

  @override
  String get validWebsocketUrlRequired => 'URL WebSocket valid este necesar (wss://)';

  @override
  String get apiUrlRequired => 'URL API este necesar';

  @override
  String get apiKeyRequired => 'Cheia API este necesară';

  @override
  String get invalidJsonConfig => 'Configurație JSON invalidă';

  @override
  String errorSaving(String error) {
    return 'Eroare la salvare: $error';
  }

  @override
  String get configCopiedToClipboard => 'Configurație copiată în clipboard';

  @override
  String get pasteJsonConfig => 'Lipește configurația JSON mai jos:';

  @override
  String get addApiKeyAfterImport => 'Va trebui să adaugi propria cheie API după import';

  @override
  String get paste => 'Lipește';

  @override
  String get import => 'Importă';

  @override
  String get invalidProviderInConfig => 'Furnizor invalid în configurație';

  @override
  String importedConfig(String providerName) {
    return 'Configurație $providerName importată';
  }

  @override
  String invalidJson(String error) {
    return 'JSON invalid: $error';
  }

  @override
  String get provider => 'Furnizor';

  @override
  String get live => 'În direct';

  @override
  String get onDevice => 'Pe dispozitiv';

  @override
  String get apiUrl => 'URL API';

  @override
  String get enterSttHttpEndpoint => 'Introdu endpoint-ul HTTP STT';

  @override
  String get websocketUrl => 'URL WebSocket';

  @override
  String get enterLiveSttWebsocket => 'Introdu endpoint-ul WebSocket STT live';

  @override
  String get apiKey => 'Cheie API';

  @override
  String get enterApiKey => 'Introdu cheia API';

  @override
  String get storedLocallyNeverShared =>
      'Cheia API este stocată pe acest telefon și trimisă furnizorului tău de transcriere.';

  @override
  String get host => 'Gazdă';

  @override
  String get port => 'Port';

  @override
  String get advanced => 'Avansat';

  @override
  String get configuration => 'Configurație';

  @override
  String get requestConfiguration => 'Configurație cerere';

  @override
  String get responseSchema => 'Schemă răspuns';

  @override
  String get modified => 'Modificat';

  @override
  String get resetRequestConfig => 'Resetează configurația cererii la implicit';

  @override
  String get logs => 'Jurnale';

  @override
  String get logsCopied => 'Jurnale copiate';

  @override
  String get noLogsYet =>
      'Încă nu există jurnale. Înregistrează ceva pentru a vedea cererile către furnizorul de transcriere.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device înregistrează într-un format pe care acest furnizor nu îl poate citi ($reason), așa că va fi folosită transcrierea Omi.';
  }

  @override
  String get omiTranscription => 'Transcriere Omi';

  @override
  String get instantSpeakerLabels => 'Etichete vorbitor instant';

  @override
  String get languageTranslation => 'Traducere în peste 100 de limbi';

  @override
  String get autoLanguageDetection => 'Detectare automată a limbii';

  @override
  String get saveChanges => 'Salvează modificările';

  @override
  String get resetToDefault => 'Resetează la implicit';

  @override
  String get viewTemplate => 'Vezi șablonul';

  @override
  String get trySomethingLike => 'Încearcă ceva precum…';

  @override
  String get tryIt => 'Încearcă';

  @override
  String get creatingPlan => 'Se creează planul';

  @override
  String get developingLogic => 'Se dezvoltă logica';

  @override
  String get designingApp => 'Se proiectează aplicația';

  @override
  String get generatingIconStep => 'Se generează iconița';

  @override
  String get finalTouches => 'Retușuri finale';

  @override
  String get processing => 'Se procesează';

  @override
  String get features => 'Funcționalități';

  @override
  String get creatingYourApp => 'Se creează aplicația ta…';

  @override
  String get generatingIcon => 'Se generează iconița…';

  @override
  String get whatShouldWeMake => 'Ce ar trebui să facem?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Descriere';

  @override
  String get publicLabel => 'Public';

  @override
  String get privateLabel => 'Privat';

  @override
  String get free => 'Gratuit';

  @override
  String get perMonth => '/ Lună';

  @override
  String get tailoredConversationSummaries => 'Rezumate de conversație personalizate';

  @override
  String get customChatbotPersonality => 'Personalitate chatbot personalizată';

  @override
  String get makePublic => 'Fă public';

  @override
  String get anyoneCanDiscover => 'Oricine poate descoperi aplicația ta';

  @override
  String get onlyYouCanUse => 'Doar tu poți folosi această aplicație';

  @override
  String get paidApp => 'Aplicație plătită';

  @override
  String get usersPayToUse => 'Utilizatorii plătesc pentru a folosi aplicația ta';

  @override
  String get freeForEveryone => 'Gratuit pentru toată lumea';

  @override
  String get perMonthLabel => '/ lună';

  @override
  String get creating => 'Se creează…';

  @override
  String get createApp => 'Creează Aplicație';

  @override
  String get searchingForDevices => 'Se caută dispozitive';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'dispozitive',
      one: 'dispozitiv',
    );
    return '$count $_temp0 în apropiere';
  }

  @override
  String get pairingSuccessful => 'Conectare reușită!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Eroare la conectarea cu Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Nu mai afișa';

  @override
  String get iUnderstand => 'Înțeleg';

  @override
  String get enableBluetooth => 'Activare Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi are nevoie de Bluetooth pentru a se conecta la dispozitivul dvs. Activați Bluetooth și încercați din nou.';

  @override
  String get contactSupport => 'Contactează suportul?';

  @override
  String get connectLater => 'Conectează mai târziu';

  @override
  String get grantPermissions => 'Acordați permisiuni';

  @override
  String get backgroundActivity => 'Activitate în fundal';

  @override
  String get backgroundActivityDesc =>
      'Omi poate continua înregistrarea când ecranul este oprit sau când folosești o altă aplicație.';

  @override
  String get locationAccess => 'Acces la locație';

  @override
  String get locationAccessDesc => 'Ca Omi să poată nota unde au avut loc conversațiile tale.';

  @override
  String get notifications => 'Notificări';

  @override
  String get notificationsDesc =>
      'Ca Omi să îți poată trimite rezumate ale conversațiilor, mementouri pentru sarcini și răspunsuri din aplicații.';

  @override
  String get locationServiceDisabled => 'Serviciul de locație dezactivat';

  @override
  String get locationServiceDisabledDesc =>
      'Serviciile de localizare sunt dezactivate pe acest dispozitiv. Activează-le din Setări.';

  @override
  String get backgroundLocationDenied => 'Acces la locație în fundal refuzat';

  @override
  String get backgroundLocationDeniedDesc =>
      'Te rugăm să mergi la setările dispozitivului și să setezi permisiunea de locație la \"Permite întotdeauna\"';

  @override
  String get lovingOmi => 'Vă place Omi?';

  @override
  String get maybeLater => 'Poate mai târziu';

  @override
  String get speechProfileIntro => 'Omi trebuie să învețe obiectivele și vocea ta. Vei putea să o modifici mai târziu.';

  @override
  String get getStarted => 'Începe';

  @override
  String get allDone => 'Totul e gata!';

  @override
  String get skipThisQuestion => 'Sari peste această întrebare';

  @override
  String get skipForNow => 'Omite deocamdată';

  @override
  String get connectionError => 'Eroare de conexiune';

  @override
  String get connectionErrorDesc =>
      'Conectarea la server a eșuat. Te rugăm să verifici conexiunea la internet și să încerci din nou.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Înregistrare invalidă detectată';

  @override
  String get multipleSpeakersDesc =>
      'Se pare că sunt mai mulți vorbitori în înregistrare. Te rugăm să te asiguri că ești într-un loc liniștit și să încerci din nou.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Nu s-a detectat suficientă vorbire. Te rugăm să vorbești mai mult și să încerci din nou.';

  @override
  String get invalidRecordingDesc => 'Te rugăm să te asiguri că vorbești cel puțin 5 secunde și nu mai mult de 90.';

  @override
  String get areYouThere => 'Ești acolo?';

  @override
  String get noSpeechDesc =>
      'Nu am putut detecta nicio vorbire. Te rugăm să vorbești cel puțin 10 secunde și nu mai mult de 3 minute.';

  @override
  String get connectionLost => 'Conexiune pierdută';

  @override
  String get connectionLostDesc =>
      'Conexiunea a fost întreruptă. Te rugăm să verifici conexiunea la internet și să încerci din nou.';

  @override
  String get tryAgain => 'Încearcă din nou';

  @override
  String get connectOmiOmiGlass => 'Conectare Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Continuă fără dispozitiv';

  @override
  String get permissionsRequired => 'Permisiuni necesare';

  @override
  String get permissionsRequiredDesc =>
      'Această aplicație necesită permisiuni Bluetooth și Locație. Activați-le din setări.';

  @override
  String get openSettings => 'Deschide setările';

  @override
  String get whatsYourName => 'Cum te cheamă?';

  @override
  String get speakTranscribeSummarize => 'Tu vorbești. Omi ia notițe.';

  @override
  String get signInWithApple => 'Conectare cu Apple';

  @override
  String get signInWithGoogle => 'Conectare cu Google';

  @override
  String get byContinuingAgree => 'Prin continuare, ești de acord cu ';

  @override
  String get termsOfUse => 'Termeni de utilizare';

  @override
  String get omiYourAiCompanion => 'Omi – Companionul tău AI';

  @override
  String get captureEveryMoment => 'Omi îți înregistrează conversațiile și scrie\nrezumatul și sarcinile pentru tine.';

  @override
  String get appleWatchSetup => 'Configurare Apple Watch';

  @override
  String get permissionRequestedExclaim => 'Înapoi la Apple Watch-ul tău';

  @override
  String get microphonePermission => 'Lasă Omi să te audă';

  @override
  String get permissionGrantedNow => 'Deschide Omi pe Apple Watch-ul tău, apoi atinge Continuă aici.';

  @override
  String get needMicrophonePermission =>
      'Omi are nevoie de acces la microfon pentru a înregistra conversațiile. Atinge Continuă, apoi alege dacă acorzi accesul pe iPhone. Dacă Omi se închide pe ceas, deschide-l din nou.';

  @override
  String get grantPermissionButton => 'Continuă';

  @override
  String get needHelp => 'Ai nevoie de ajutor?';

  @override
  String get troubleshootingSteps =>
      'Instalează și deschide Omi pe ceas. Permite accesul la microfon dacă vrei să înregistrezi. Dacă aplicația se închide, deschide-o din nou. Apoi atinge Continuă pe iPhone.';

  @override
  String get recordingStartedSuccessfully => 'Înregistrarea a început cu succes!';

  @override
  String get permissionNotGrantedYet =>
      'Omi încă are nevoie de acces la microfon. Verifică setările, apoi redeschide Omi pe ceas.';

  @override
  String get errorRequestingPermission => 'Nu am putut solicita accesul la microfon. Încearcă din nou.';

  @override
  String get errorStartingRecording => 'Nu am putut verifica conexiunea cu Apple Watch-ul tău. Încearcă din nou.';

  @override
  String get selectPrimaryLanguage => 'Selectează limba principală';

  @override
  String get languageBenefits => 'Omi va nota ce spui și va crea rezumate și amintiri în această limbă.';

  @override
  String get whatsYourPrimaryLanguage => 'Care este limba ta principală?';

  @override
  String get selectYourLanguage => 'Selectează limba ta';

  @override
  String get actionItemsTitle => 'Sarcini';

  @override
  String get actionItemsDescription => 'Apasă pentru a edita • Apasă lung pentru a selecta • Glisează pentru acțiuni';

  @override
  String get tabToDo => 'De făcut';

  @override
  String get tabDone => 'Finalizate';

  @override
  String get tabOld => 'Vechi';

  @override
  String get emptyTodoMessage => '🎉 Totul e la zi!\nNicio sarcină în așteptare';

  @override
  String get emptyDoneMessage => 'Niciun element finalizat încă';

  @override
  String get emptyOldMessage => '✅ Nicio sarcină veche';

  @override
  String get noItems => 'Niciun element';

  @override
  String get actionItemMarkedIncomplete => 'Sarcină marcată ca nefinalizată';

  @override
  String get actionItemCompleted => 'Sarcină finalizată';

  @override
  String get deleteActionItemTitle => 'Șterge sarcina';

  @override
  String get deleteActionItemMessage => 'Ștergi această sarcină?';

  @override
  String get deleteSelectedItemsTitle => 'Șterge elementele selectate';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Ștergi $count sarcini$s selectate?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Sarcina \"$description\" a fost ștearsă';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count sarcini$s șterse';
  }

  @override
  String get failedToDeleteItem => 'Ștergerea sarcinii a eșuat';

  @override
  String get failedToDeleteItems => 'Ștergerea elementelor a eșuat';

  @override
  String get failedToDeleteSomeItems => 'Ștergerea unor elemente a eșuat';

  @override
  String get welcomeActionItemsTitle => 'Pregătit pentru sarcini';

  @override
  String get welcomeActionItemsDescription =>
      'AI-ul tău va extrage automat sarcini din conversațiile tale. Vor apărea aici când sunt create.';

  @override
  String get autoExtractionFeature => 'Extras automat din conversații';

  @override
  String get editSwipeFeature => 'Apasă pentru a edita, glisează pentru a finaliza sau șterge';

  @override
  String itemsSelected(int count) {
    return '$count selectat(e)';
  }

  @override
  String get selectAll => 'Selectează toate';

  @override
  String get deleteSelected => 'Șterge selecția';

  @override
  String get searchMemories => 'Caută amintiri';

  @override
  String get memoryDeleted => 'Amintire ștearsă';

  @override
  String get memoryHistoryPartial =>
      'O parte din istoricul amintirilor nu este disponibilă. Se afișează istoricul primit până acum.';

  @override
  String get memoryHistory => 'Istoric';

  @override
  String get recordingWithYourPhone => 'Se înregistrează cu telefonul';

  @override
  String get wrapUp => 'Încheie';

  @override
  String get recordingDiscarded => 'Înregistrare renunțată';

  @override
  String get undo => 'Anulează';

  @override
  String get noMemoriesYet => 'Încă nu există amintiri';

  @override
  String get noAutoMemories => 'Nicio amintire extrasă automat încă';

  @override
  String get noManualMemories => 'Nicio amintire manuală încă';

  @override
  String get noMemoriesInCategories => 'Nicio amintire în aceste categorii';

  @override
  String get noMemoriesFound => 'Nu s-au găsit amintiri';

  @override
  String get addFirstMemory => 'Adaugă prima ta amintire';

  @override
  String get clearMemoryTitle => 'Șterge memoria lui Omi';

  @override
  String get clearMemoryMessage => 'Toate amintirile tale vor fi șterse. Această acțiune nu poate fi anulată.';

  @override
  String get clearMemoryButton => 'Șterge memoria';

  @override
  String get memoryClearedSuccess => 'Memoria lui Omi despre dvs. a fost ștearsă';

  @override
  String get noMemoriesToDelete => 'Nu există amintiri de șters';

  @override
  String get createMemoryTooltip => 'Creează amintire nouă';

  @override
  String get createActionItemTooltip => 'Creează sarcină nouă';

  @override
  String get memoryManagement => 'Gestionare memorie';

  @override
  String get filterMemories => 'Filtrează amintirile';

  @override
  String totalMemoriesCount(int count) {
    return 'Ai $count amintiri în total';
  }

  @override
  String get publicMemories => 'Amintiri publice';

  @override
  String get privateMemories => 'Amintiri private';

  @override
  String get makeAllPrivate => 'Fă toate amintirile private';

  @override
  String get makeAllPublic => 'Fă toate amintirile publice';

  @override
  String get deleteAllMemories => 'Șterge toate amintirile';

  @override
  String get allMemoriesPrivateResult => 'Toate amintirile sunt acum private';

  @override
  String get allMemoriesPublicResult => 'Toate amintirile sunt acum publice';

  @override
  String get newMemory => '✨ Amintire nouă';

  @override
  String get editMemory => '✏️ Editează amintirea';

  @override
  String get pinAsBaseline => 'Fixează ca referință';

  @override
  String get unpinAsBaseline => 'Anulează fixarea ca referință';

  @override
  String get baselineMemory => 'Memorie de referință';

  @override
  String get memoryContentHint => 'Prefer întâlnirile de dimineață.';

  @override
  String get failedToSaveMemory => 'Salvarea a eșuat. Te rugăm să verifici conexiunea.';

  @override
  String get saveMemory => 'Salvează amintirea';

  @override
  String get retry => 'Reîncearcă';

  @override
  String get createActionItem => 'Creează sarcină';

  @override
  String get editActionItem => 'Editează sarcina';

  @override
  String get actionItemDescriptionHint => 'Ce trebuie făcut?';

  @override
  String get actionItemDescriptionEmpty => 'Descrierea sarcinii nu poate fi goală.';

  @override
  String get actionItemUpdated => 'Sarcină actualizată';

  @override
  String get failedToUpdateActionItem => 'Actualizarea sarcinii a eșuat';

  @override
  String get actionItemCreated => 'Sarcină creată';

  @override
  String get failedToCreateActionItem => 'Crearea sarcinii a eșuat';

  @override
  String get dueDate => 'Data scadentă';

  @override
  String get time => 'Timp';

  @override
  String get addDueDate => 'Adaugă dată limită';

  @override
  String get pressDoneToSave => 'Apasă gata pentru a salva';

  @override
  String get pressDoneToCreate => 'Apasă gata pentru a crea';

  @override
  String get filterAll => 'Toate';

  @override
  String get filterSystem => 'Despre tine';

  @override
  String get filterInteresting => 'Perspective';

  @override
  String get filterManual => 'Manual';

  @override
  String get completed => 'Finalizat';

  @override
  String get markComplete => 'Marchează ca finalizat';

  @override
  String get actionItemDeleted => 'Sarcină ștearsă';

  @override
  String get failedToDeleteActionItem => 'Ștergerea sarcinii a eșuat';

  @override
  String get deleteActionItemConfirmTitle => 'Șterge sarcina';

  @override
  String get deleteActionItemConfirmMessage => 'Ștergi această sarcină?';

  @override
  String get appLanguage => 'Limba aplicației';

  @override
  String get appInterfaceSectionTitle => 'Interfață aplicație';

  @override
  String get speechTranscriptionSectionTitle => 'Vorbire și transcriere';

  @override
  String get languageSettingsHelperText =>
      'Limba aplicației schimbă meniurile și butoanele. Limba principală afectează modul în care sunt transcrise înregistrările.';

  @override
  String get translationNotice => 'Notificare de traducere';

  @override
  String get translationNoticeMessage =>
      'Omi traduce conversațiile în limba ta principală. Actualizează-o oricând în Setări → Profiluri.';

  @override
  String get pleaseCheckInternetConnection => 'Verifică conexiunea la internet și încearcă din nou';

  @override
  String get pleaseSelectReason => 'Te rugăm să selectezi un motiv';

  @override
  String get tellUsMoreWhatWentWrong => 'Spune-ne mai multe despre ce nu a mers bine…';

  @override
  String get selectText => 'Selectează text';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Maxim $count obiective permise';
  }

  @override
  String get conversationCannotBeMerged =>
      'Această conversație nu poate fi fuzionată (blocată sau deja în curs de fuzionare)';

  @override
  String get pleaseEnterFolderName => 'Te rugăm să introduci un nume de dosar';

  @override
  String get failedToCreateFolder => 'Nu s-a putut crea dosarul';

  @override
  String get failedToUpdateFolder => 'Nu s-a putut actualiza dosarul';

  @override
  String get folderName => 'Nume dosar';

  @override
  String get descriptionOptional => 'Descriere (opțional)';

  @override
  String get failedToDeleteFolder => 'Nu s-a putut șterge dosarul';

  @override
  String get editFolder => 'Editează dosarul';

  @override
  String get deleteFolder => 'Șterge dosarul';

  @override
  String get transcriptCopiedToClipboard => 'Transcrierea a fost copiată în clipboard';

  @override
  String get summaryCopiedToClipboard => 'Rezumat copiat în clipboard';

  @override
  String get conversationUrlCouldNotBeShared => 'URL-ul conversației nu a putut fi distribuit.';

  @override
  String get urlCopiedToClipboard => 'URL copiat în clipboard';

  @override
  String get exportTranscript => 'Exportă transcrierea';

  @override
  String get exportSummary => 'Exportă rezumatul';

  @override
  String get exportButton => 'Exportă';

  @override
  String get actionItemsCopiedToClipboard => 'Sarcinile au fost copiate în clipboard';

  @override
  String get summarize => 'Rezumă';

  @override
  String get generateSummary => 'Generează rezumat';

  @override
  String get conversationNotFoundOrDeleted => 'Conversația nu a fost găsită sau a fost ștearsă';

  @override
  String get deleteMemory => 'Șterge amintirea';

  @override
  String get thisActionCannotBeUndone => 'Această acțiune nu poate fi anulată.';

  @override
  String memoriesCount(int count) {
    return '$count amintiri';
  }

  @override
  String get noMemoriesInCategory => 'Nu există încă amintiri în această categorie';

  @override
  String get addYourFirstMemory => 'Adaugă prima ta amintire';

  @override
  String get firmwareDisconnectUsb => 'Deconectați USB';

  @override
  String get firmwareUsbWarning => 'Conexiunea USB în timpul actualizărilor poate deteriora dispozitivul.';

  @override
  String get firmwareBatteryRequirement => 'Baterie peste 30%';

  @override
  String get firmwareEnsureBattery => 'Asigurați-vă că dispozitivul are 30% baterie.';

  @override
  String get firmwareStableConnection => 'Conexiune stabilă';

  @override
  String get firmwareConnectWifi => 'Conectați-vă la WiFi sau date mobile.';

  @override
  String failedToStartUpdate(String error) {
    return 'Eșec la pornirea actualizării: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Înainte de actualizare, asigurați-vă:';

  @override
  String get confirmed => 'Confirmat!';

  @override
  String get release => 'Eliberați';

  @override
  String get slideToUpdate => 'Glisați pentru a actualiza';

  @override
  String copiedToClipboard(String title) {
    return '$title copiat în clipboard';
  }

  @override
  String get batteryLevel => 'Nivel baterie';

  @override
  String get charging => 'Se încarcă';

  @override
  String get productUpdate => 'Actualizare produs';

  @override
  String get offline => 'Offline';

  @override
  String get available => 'Disponibil';

  @override
  String get unpairDeviceDialogTitle => 'Deconectează dispozitivul';

  @override
  String get unpairDeviceDialogMessage =>
      'Aceasta va deconecta dispozitivul astfel încât să poată fi conectat la un alt telefon. Va trebui să mergeți la Setări > Bluetooth și să uitați dispozitivul pentru a finaliza procesul.';

  @override
  String get unpair => 'Deconectează';

  @override
  String get unpairAndForgetDevice => 'Deconectează și uită dispozitivul';

  @override
  String get unknownDevice => 'Necunoscut';

  @override
  String get unknown => 'Necunoscut';

  @override
  String get productName => 'Nume produs';

  @override
  String get serialNumber => 'Număr de serie';

  @override
  String get connected => 'Conectat';

  @override
  String get privacyPolicyTitle => 'Politica de confidențialitate';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label copiat';
  }

  @override
  String get noApiKeysYet => 'Încă nu există chei API. Creează una pentru a integra cu aplicația ta.';

  @override
  String get createKeyToGetStarted => 'Creează o cheie pentru a începe';

  @override
  String get setWhenConversationsAutoEnd => 'Cât timp așteaptă Omi în liniște înainte să încheie o conversație';

  @override
  String get importDataFromOtherSources => 'Importă date din alte surse';

  @override
  String get debugAndDiagnostics => 'Depanare și diagnostice';

  @override
  String get autoDeletesAfter3Days => 'Ștergere automată după 3 zile';

  @override
  String get helpsDiagnoseIssues => 'Ajută la diagnosticarea problemelor';

  @override
  String get exportStartedMessage => 'Export început. Poate dura câteva secunde…';

  @override
  String get exportConversationsToJson => 'Exportă conversațiile într-un fișier JSON';

  @override
  String get knowledgeGraphDeletedSuccess => 'Graful de cunoștințe a fost șters cu succes';

  @override
  String failedToDeleteGraph(String error) {
    return 'Nu s-a putut șterge graful: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Conectează asistenții AI la datele tale';

  @override
  String get realTimeTranscript => 'Transcriere în timp real';

  @override
  String get experimental => 'Experimental';

  @override
  String get transcriptionDiagnostics => 'Diagnostice de transcriere';

  @override
  String get detailedDiagnosticMessages => 'Mesaje de diagnostic detaliate';

  @override
  String get followUpQuestions => 'Întrebări de urmărire';

  @override
  String get suggestQuestionsAfterConversations => 'Sugerați întrebări după conversații';

  @override
  String get goalTracker => 'Urmăritor de obiective';

  @override
  String get trackPersonalGoalsOnHomepage => 'Urmărește-ți obiectivele personale pe pagina principală';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Descrierea sarcinii nu poate fi goală';

  @override
  String get saved => 'Salvat';

  @override
  String get overdue => 'Întârziat';

  @override
  String get failedToUpdateDueDate => 'Actualizarea datei scadente a eșuat';

  @override
  String get markIncomplete => 'Marchează ca nefinalizat';

  @override
  String get editDueDate => 'Editează data scadentă';

  @override
  String get setDueDate => 'Setați data scadentă';

  @override
  String get clearDueDate => 'Șterge data scadentă';

  @override
  String get failedToClearDueDate => 'Ștergerea datei scadente a eșuat';

  @override
  String get mondayAbbr => 'Lun';

  @override
  String get tuesdayAbbr => 'Mar';

  @override
  String get wednesdayAbbr => 'Mie';

  @override
  String get thursdayAbbr => 'Joi';

  @override
  String get fridayAbbr => 'Vin';

  @override
  String get saturdayAbbr => 'Sâm';

  @override
  String get sundayAbbr => 'Dum';

  @override
  String get howDoesItWork => 'Cum funcționează?';

  @override
  String get sdCardSyncDescription =>
      'Sincronizarea cardului SD va importa amintirile tale de pe cardul SD în aplicație';

  @override
  String get checksForAudioFiles => 'Verifică fișierele audio de pe cardul SD';

  @override
  String get omiSyncsAudioFiles => 'Omi apoi sincronizează fișierele audio cu serverul';

  @override
  String get serverProcessesAudio => 'Serverul procesează fișierele audio și creează amintiri';

  @override
  String get youreAllSet => 'Sunteți gata!';

  @override
  String get startUsingOmi => 'Începeți să folosiți Omi';

  @override
  String get back => 'Înapoi';

  @override
  String get keyboardShortcuts => 'Comenzi Rapide';

  @override
  String get toggleControlBar => 'Comută bara de control';

  @override
  String get pressKeys => 'Apăsați tastele…';

  @override
  String get cmdRequired => '⌘ necesar';

  @override
  String get invalidKey => 'Tastă invalidă';

  @override
  String get space => 'Spațiu';

  @override
  String get search => 'Căutare';

  @override
  String get searchPlaceholder => 'Căutare';

  @override
  String get untitledConversation => 'Conversație fără titlu';

  @override
  String countRemaining(String count) {
    return '$count rămase';
  }

  @override
  String get addGoal => 'Adaugă obiectiv';

  @override
  String get editGoal => 'Editează obiectiv';

  @override
  String get icon => 'Pictogramă';

  @override
  String get goalTitle => 'Titlul obiectivului';

  @override
  String get current => 'Curent';

  @override
  String get target => 'Țintă';

  @override
  String get saveGoal => 'Salvează';

  @override
  String get goals => 'Obiective';

  @override
  String get tapToAddGoal => 'Atinge pentru a adăuga un obiectiv';

  @override
  String welcomeBack(String name) {
    return 'Bine ai revenit, $name';
  }

  @override
  String get yourConversations => 'Conversațiile tale';

  @override
  String get reviewAndManageConversations => 'Revizuiește și gestionează conversațiile înregistrate';

  @override
  String get useMobileAppToCapture => 'Folosește aplicația mobilă pentru a captura audio';

  @override
  String get showAll => 'Arată tot →';

  @override
  String get noTasksForToday =>
      'Nicio sarcină pentru astăzi.\nÎntrebați Omi pentru mai multe sarcini sau creați manual.';

  @override
  String get dailyScore => 'SCOR ZILNIC';

  @override
  String get searchResults => 'Rezultate căutare';

  @override
  String get actionItems => 'Sarcini';

  @override
  String get tasksToday => 'Azi';

  @override
  String get tasksTomorrow => 'Mâine';

  @override
  String get tasksNoDeadline => 'Fără termen limită';

  @override
  String get tasksLater => 'Mai târziu';

  @override
  String get loadingTasks => 'Se încarcă sarcinile…';

  @override
  String get tasks => 'Sarcini';

  @override
  String get swipeTasksToIndent => 'Glisați sarcinile pentru a indenta, trageți între categorii';

  @override
  String get create => 'Creați';

  @override
  String get noTasksYet => 'Încă nu există sarcini';

  @override
  String get tasksFromConversationsWillAppear =>
      'Sarcinile din conversațiile dvs. vor apărea aici.\nFaceți clic pe Creați pentru a adăuga una manual.';

  @override
  String get monthJan => 'Ian';

  @override
  String get monthFeb => 'Feb';

  @override
  String get monthMar => 'Mar';

  @override
  String get monthApr => 'Apr';

  @override
  String get monthMay => 'Mai';

  @override
  String get monthJun => 'Iun';

  @override
  String get monthJul => 'Iul';

  @override
  String get monthAug => 'Aug';

  @override
  String get monthSep => 'Sep';

  @override
  String get monthOct => 'Oct';

  @override
  String get monthNov => 'Noie';

  @override
  String get monthDec => 'Dec';

  @override
  String get timePM => 'PM';

  @override
  String get timeAM => 'AM';

  @override
  String get actionItemUpdatedSuccessfully => 'Sarcina a fost actualizată cu succes';

  @override
  String get actionItemCreatedSuccessfully => 'Sarcina a fost creată cu succes';

  @override
  String get actionItemDeletedSuccessfully => 'Sarcina a fost ștearsă cu succes';

  @override
  String get deleteActionItem => 'Șterge sarcina';

  @override
  String get deleteActionItemConfirmation => 'Ștergi această sarcină? Această acțiune nu poate fi anulată.';

  @override
  String get enterActionItemDescription => 'Introduceți descrierea sarcinii';

  @override
  String get markAsCompleted => 'Marcați ca finalizat';

  @override
  String get setDueDateAndTime => 'Setați data și ora scadentă';

  @override
  String get reloadingApps => 'Reîncărcare aplicații…';

  @override
  String get loadingApps => 'Încărcare aplicații…';

  @override
  String get browseInstallCreateApps => 'Răsfoiți, instalați și creați aplicații';

  @override
  String get all => 'Toate';

  @override
  String get open => 'Deschide';

  @override
  String get install => 'Instalează';

  @override
  String get noAppsAvailable => 'Nicio aplicație disponibilă';

  @override
  String get unableToLoadApps => 'Nu se pot încărca aplicațiile';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Încercați să ajustați termenii de căutare sau filtrele';

  @override
  String get checkBackLaterForNewApps => 'Reveniți mai târziu pentru aplicații noi';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain =>
      'Vă rugăm să verificați conexiunea la internet și să încercați din nou';

  @override
  String get createNewApp => 'Creează Aplicație Nouă';

  @override
  String get buildSubmitCustomOmiApp => 'Construiește și trimite aplicația ta Omi personalizată';

  @override
  String get submittingYourApp => 'Se trimite aplicația ta…';

  @override
  String get preparingFormForYou => 'Se pregătește formularul pentru tine…';

  @override
  String get appDetails => 'Detalii Aplicație';

  @override
  String get paymentDetails => 'Detalii Plată';

  @override
  String get previewAndScreenshots => 'Previzualizare și Capturi de Ecran';

  @override
  String get appCapabilities => 'Capacități Aplicație';

  @override
  String get aiPrompts => 'Solicitări AI';

  @override
  String get chatPrompt => 'Solicitare Chat';

  @override
  String get chatPromptPlaceholder =>
      'Ești o aplicație grozavă, treaba ta este să răspunzi la întrebările utilizatorilor și să-i faci să se simtă bine…';

  @override
  String get conversationPrompt => 'Prompt de conversație';

  @override
  String get conversationPromptPlaceholder =>
      'Ești o aplicație grozavă, vei primi o transcriere și un rezumat al unei conversații…';

  @override
  String get notificationScopes => 'Domenii de Notificare';

  @override
  String get appPrivacyAndTerms => 'Confidențialitate și Termeni Aplicație';

  @override
  String get makeMyAppPublic => 'Fă aplicația mea publică';

  @override
  String get submitAppTermsAgreement =>
      'Prin trimiterea acestei aplicații, sunt de acord cu Termenii de Serviciu și Politica de Confidențialitate Omi AI';

  @override
  String get submitApp => 'Trimite Aplicația';

  @override
  String get needHelpGettingStarted => 'Ai nevoie de ajutor pentru a începe?';

  @override
  String get clickHereForAppBuildingGuides => 'Dă clic aici pentru ghiduri de creare aplicații și documentație';

  @override
  String get submitAppQuestion => 'Trimite Aplicația?';

  @override
  String get submitAppPublicDescription =>
      'Aplicația ta va fi revizuită și făcută publică. Poți începe să o folosești imediat, chiar și în timpul reviziei!';

  @override
  String get submitAppPrivateDescription =>
      'Aplicația ta va fi revizuită și pusă la dispoziția ta în mod privat. Poți începe să o folosești imediat, chiar și în timpul reviziei!';

  @override
  String get startEarning => 'Începe să Câștigi! 💰';

  @override
  String get connectStripeOrPayPal => 'Conectează Stripe sau PayPal pentru a primi plăți pentru aplicația ta.';

  @override
  String get connectNow => 'Conectează Acum';

  @override
  String get installsCount => 'Instalări';

  @override
  String get uninstallApp => 'Dezinstalează aplicația';

  @override
  String get subscribe => 'Abonează-te';

  @override
  String get dataAccessNotice => 'Notificare acces la date';

  @override
  String get dataAccessWarning =>
      'Această aplicație va accesa datele dvs. Omi AI nu este responsabil pentru modul în care datele dvs. sunt utilizate, modificate sau șterse de această aplicație';

  @override
  String get installApp => 'Instalează aplicația';

  @override
  String get betaTesterNotice =>
      'Ești tester beta pentru această aplicație. Nu este încă publică. Va fi publică odată ce va fi aprobată.';

  @override
  String get appUnderReviewOwner =>
      'Aplicația ta este în curs de revizuire și vizibilă doar pentru tine. Va fi publică odată ce va fi aprobată.';

  @override
  String get appRejectedNotice =>
      'Aplicația ta a fost respinsă. Te rugăm să actualizezi detaliile aplicației și să o trimiți din nou pentru revizuire.';

  @override
  String get setupSteps => 'Pași de configurare';

  @override
  String get setupInstructions => 'Instrucțiuni de configurare';

  @override
  String get integrationInstructions => 'Instrucțiuni de integrare';

  @override
  String get preview => 'Previzualizare';

  @override
  String get aboutTheApp => 'Despre aplicație';

  @override
  String get chatPersonality => 'Personalitate chat';

  @override
  String get ratingsAndReviews => 'Evaluări și recenzii';

  @override
  String get noRatings => 'fără evaluări';

  @override
  String ratingsCount(String count) {
    return '$count+ evaluări';
  }

  @override
  String get errorActivatingApp => 'Eroare la activarea aplicației';

  @override
  String get integrationSetupRequired =>
      'Dacă aceasta este o aplicație de integrare, asigurați-vă că configurarea este completă.';

  @override
  String get installed => 'Instalat';

  @override
  String get appIdLabel => 'ID-ul aplicației';

  @override
  String get appNameLabel => 'Numele aplicației';

  @override
  String get appNamePlaceholder => 'Aplicația mea minunată';

  @override
  String get pleaseEnterAppName => 'Vă rugăm să introduceți numele aplicației';

  @override
  String get categoryLabel => 'Categorie';

  @override
  String get selectCategory => 'Selectați categoria';

  @override
  String get descriptionLabel => 'Descriere';

  @override
  String get appDescriptionPlaceholder =>
      'Aplicația mea minunată este o aplicație grozavă care face lucruri uimitoare. Este cea mai bună aplicație!';

  @override
  String get pleaseProvideValidDescription => 'Vă rugăm să furnizați o descriere validă';

  @override
  String get appPricingLabel => 'Prețul aplicației';

  @override
  String get noneSelected => 'Niciuna selectată';

  @override
  String get appIdCopiedToClipboard => 'ID-ul aplicației copiat în clipboard';

  @override
  String get appCategoryModalTitle => 'Categoria aplicației';

  @override
  String get pricingFree => 'Gratuit';

  @override
  String get pricingPaid => 'Cu plată';

  @override
  String get loadingCapabilities => 'Se încarcă capacitățile…';

  @override
  String get filterInstalled => 'Instalate';

  @override
  String get filterMyApps => 'Aplicațiile mele';

  @override
  String get clearSelection => 'Șterge selecția';

  @override
  String get filterCategory => 'Categorie';

  @override
  String get rating4PlusStars => '4+ stele';

  @override
  String get rating3PlusStars => '3+ stele';

  @override
  String get rating2PlusStars => '2+ stele';

  @override
  String get rating1PlusStars => '1+ stea';

  @override
  String get filterRating => 'Evaluare';

  @override
  String get filterCapabilities => 'Capacități';

  @override
  String get noNotificationScopesAvailable => 'Nu există domenii de notificare disponibile';

  @override
  String get popularApps => 'Aplicații populare';

  @override
  String get pleaseProvidePrompt => 'Vă rugăm să furnizați o solicitare';

  @override
  String chatWithAppName(String appName) {
    return 'Chat cu $appName';
  }

  @override
  String get defaultAiAssistant => 'Asistent AI implicit';

  @override
  String get readyToChat => '✨ Pregătit pentru chat!';

  @override
  String get connectionNeeded => '🌐 Conexiune necesară';

  @override
  String get checkInternetConnection => 'Vă rugăm să verificați conexiunea la internet';

  @override
  String get wasThisHelpful => 'A fost util?';

  @override
  String get thankYouForFeedback => 'Mulțumim pentru feedback!';

  @override
  String get maxFilesUploadError => 'Puteți încărca doar 4 fișiere o dată';

  @override
  String get attachedFiles => '📎 Fișiere atașate';

  @override
  String get takePhoto => 'Fă o poză';

  @override
  String get captureWithCamera => 'Capturați cu camera';

  @override
  String get selectImages => 'Selectați imagini';

  @override
  String get chooseFromGallery => 'Alegeți din galerie';

  @override
  String get selectFile => 'Selectați un fișier';

  @override
  String get chooseAnyFileType => 'Alegeți orice tip de fișier';

  @override
  String get cannotReportOwnMessages => 'Nu puteți raporta propriile mesaje';

  @override
  String get messageReportedSuccessfully => '✅ Mesaj raportat cu succes';

  @override
  String get confirmReportMessage => 'Raportezi acest mesaj?';

  @override
  String get selectChatAssistant => 'Selectați asistent de chat';

  @override
  String get enableMoreApps => 'Activați mai multe aplicații';

  @override
  String get chatCleared => 'Chat șters';

  @override
  String get clearChatTitle => 'Ștergeți chatul?';

  @override
  String get confirmClearChat => 'Golești acest chat? Această acțiune nu poate fi anulată.';

  @override
  String get copy => 'Copiază';

  @override
  String get share => 'Partajează';

  @override
  String get report => 'Raportează';

  @override
  String get microphonePermissionRequired => 'Permisiunea microfonului este necesară pentru înregistrarea vocală.';

  @override
  String get microphonePermissionDenied =>
      'Permisiunea microfonului refuzată. Vă rugăm să acordați permisiunea în Preferințe sistem > Confidențialitate și securitate > Microfon.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Verificarea permisiunii microfonului a eșuat: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Transcrierea audio a eșuat';

  @override
  String get transcribing => 'Transcriere…';

  @override
  String get discardedConversation => 'Conversație eliminată';

  @override
  String get at => 'la';

  @override
  String get from => 'de la';

  @override
  String get copied => 'Copiat';

  @override
  String get copyLink => 'Copiază link-ul';

  @override
  String get hideTranscript => 'Ascunde transcrierea';

  @override
  String get viewTranscript => 'Vizualizează transcrierea';

  @override
  String get conversationDetails => 'Detalii conversație';

  @override
  String get transcript => 'Transcriere';

  @override
  String segmentsCount(int count) {
    return '$count segmente';
  }

  @override
  String get noTranscriptAvailable => 'Nicio transcriere disponibilă';

  @override
  String get noTranscriptMessage => 'Această conversație nu are transcriere.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'URL-ul conversației nu a putut fi generat.';

  @override
  String get failedToGenerateConversationLink => 'Generarea link-ului conversației a eșuat';

  @override
  String get failedToGenerateShareLink => 'Generarea link-ului de partajare a eșuat';

  @override
  String get reloadingConversations => 'Reîncărcare conversații…';

  @override
  String get user => 'Utilizator';

  @override
  String get starred => 'Cu stea';

  @override
  String get date => 'Dată';

  @override
  String get noResultsFound => 'Nu s-au găsit rezultate';

  @override
  String get tryAdjustingSearchTerms => 'Încercați să ajustați termenii de căutare';

  @override
  String get starConversationsToFindQuickly => 'Marcați conversațiile cu stea pentru a le găsi rapid aici';

  @override
  String noConversationsOnDate(String date) {
    return 'Nicio conversație pe $date';
  }

  @override
  String get trySelectingDifferentDate => 'Încercați să selectați o altă dată';

  @override
  String get conversations => 'Conversații';

  @override
  String get chat => 'Conversație';

  @override
  String get actions => 'Acțiuni';

  @override
  String get syncAvailable => 'Sincronizare disponibilă';

  @override
  String get referAFriend => 'Recomandă un prieten';

  @override
  String get help => 'Ajutor';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Actualizează la Omi Pro';

  @override
  String get getOmiDevice => 'Obține dispozitiv Omi';

  @override
  String get loadingMemories => 'Se încarcă amintirile…';

  @override
  String get allMemories => 'Toate amintirile';

  @override
  String get aboutYou => 'Despre tine';

  @override
  String get manual => 'Manual';

  @override
  String get loadingYourMemories => 'Se încarcă amintirile tale…';

  @override
  String get createYourFirstMemory => 'Creează prima ta amintire pentru a începe';

  @override
  String get tryAdjustingFilter => 'Încearcă să ajustezi căutarea sau filtrul';

  @override
  String get whatWouldYouLikeToRemember => 'Ce ai vrea să ții minte?';

  @override
  String get category => 'Categorie';

  @override
  String get public => 'Public';

  @override
  String get transcriptEditLimitReached =>
      'Această transcriere a atins limita de editări. Modificarea ta nu a fost salvată.';

  @override
  String get failedToSaveCheckConnection => 'Salvare eșuată. Verifică conexiunea.';

  @override
  String get createMemory => 'Creează amintire';

  @override
  String get deleteMemoryConfirmation => 'Ștergi această amintire? Această acțiune nu poate fi anulată.';

  @override
  String get makePrivate => 'Fă privat';

  @override
  String get total => 'Total';

  @override
  String get makeAllMemoriesPrivate => 'Fă toate amintirile private';

  @override
  String get makeAllMemoriesPublic => 'Fă toate amintirile publice';

  @override
  String get permanentlyRemoveAllMemories => 'Elimină permanent toate amintirile din Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Toate amintirile sunt acum private';

  @override
  String get allMemoriesAreNowPublic => 'Toate amintirile sunt acum publice';

  @override
  String get clearOmisMemory => 'Șterge memoria lui Omi';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Toate amintirile ($count) vor fi șterse. Această acțiune nu poate fi anulată.';
  }

  @override
  String get omisMemoryCleared => 'Memoria lui Omi despre tine a fost ștearsă';

  @override
  String get welcomeToOmi => 'Bun venit la Omi';

  @override
  String get continueWithApple => 'Continuă cu Apple';

  @override
  String get continueWithGoogle => 'Continuă cu Google';

  @override
  String get byContinuingYouAgree => 'Continuând, ești de acord cu ';

  @override
  String get termsOfService => 'Termenii de serviciu';

  @override
  String get and => ' și ';

  @override
  String get dataAndPrivacy => 'Date și confidențialitate';

  @override
  String get secureAuthViaAppleId => 'Autentificare securizată prin Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Autentificare securizată prin cont Google';

  @override
  String get whatWeCollect => 'Ce colectăm';

  @override
  String get dataCollectionMessage =>
      'Continuând, conversațiile, înregistrările și informațiile personale vor fi stocate în siguranță pe serverele noastre pentru a oferi informații alimentate de AI și a activa toate funcțiile aplicației.';

  @override
  String get dataProtection => 'Protecția datelor';

  @override
  String get yourDataIsProtected => 'Datele tale sunt protejate și guvernate de ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Vă rugăm să selectați limba principală';

  @override
  String get chooseYourLanguage => 'Alegeți limba dvs.';

  @override
  String get searchLanguages => 'Căutați limbi';

  @override
  String get selectALanguage => 'Selectați o limbă';

  @override
  String get tryDifferentSearchTerm => 'Încercați un alt termen de căutare';

  @override
  String get pleaseEnterYourName => 'Vă rugăm să introduceți numele dvs.';

  @override
  String get nameMustBeAtLeast2Characters => 'Numele trebuie să aibă cel puțin 2 caractere';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Spuneți-ne cum doriți să fiți adresat. Acest lucru ajută la personalizarea experienței Omi.';

  @override
  String charactersCount(int count) {
    return '$count caractere';
  }

  @override
  String get microphoneAccess => 'Acces la microfon';

  @override
  String get recordAudioConversations => 'Înregistrați conversații audio';

  @override
  String get screenRecording => 'Înregistrare ecran';

  @override
  String get captureSystemAudioFromMeetings => 'Capturați audio-ul sistemului din întâlniri';

  @override
  String get screenRecordingDescription =>
      'Omi are nevoie de permisiune de înregistrare a ecranului pentru a captura audio-ul sistemului din întâlnirile dvs. bazate pe browser.';

  @override
  String get accessibility => 'Accesibilitate';

  @override
  String get detectBrowserBasedMeetings => 'Detectați întâlnirile bazate pe browser';

  @override
  String get accessibilityDescription =>
      'Omi are nevoie de permisiune de accesibilitate pentru a detecta când vă alăturați întâlnirilor Zoom, Meet sau Teams în browser-ul dvs.';

  @override
  String get pleaseWait => 'Vă rugăm așteptați…';

  @override
  String get joinTheCommunity => 'Alăturați-vă comunității!';

  @override
  String get loadingProfile => 'Se încarcă profilul…';

  @override
  String get profileSettings => 'Setări profil';

  @override
  String get noEmailSet => 'Niciun e-mail setat';

  @override
  String get userIdCopiedToClipboard => 'ID utilizator copiat';

  @override
  String get yourInformation => 'Informațiile Dvs.';

  @override
  String get setYourName => 'Setați numele';

  @override
  String get changeYourName => 'Schimbați numele';

  @override
  String get voiceAndPeople => 'Voce și Oameni';

  @override
  String get teachOmiYourVoice => 'Învățați Omi vocea dvs.';

  @override
  String get tellOmiWhoSaidIt => 'Spuneți Omi cine a spus-o 🗣️';

  @override
  String get payment => 'Plată';

  @override
  String get addOrChangeYourPaymentMethod => 'Adăugați sau schimbați metoda de plată';

  @override
  String get preferences => 'Preferințe';

  @override
  String get helpImproveOmiBySharing => 'Ajutați la îmbunătățirea Omi prin partajarea datelor de analiză anonimizate';

  @override
  String get deleteAccount => 'Șterge Contul';

  @override
  String get deleteYourAccountAndAllData => 'Ștergeți contul și toate datele';

  @override
  String get clearLogs => 'Ștergeți jurnalele';

  @override
  String get debugLogsCleared => 'Jurnalele de depanare au fost șterse';

  @override
  String get exportConversations => 'Exportați conversații';

  @override
  String get exportAllConversationsToJson => 'Exportați toate conversațiile dvs. într-un fișier JSON.';

  @override
  String get conversationsExportStarted =>
      'Export conversații pornit. Aceasta poate dura câteva secunde, vă rugăm așteptați.';

  @override
  String get mcpDescription =>
      'Pentru a conecta Omi cu alte aplicații pentru a citi, căuta și gestiona amintirile și conversațiile dvs. Creați o cheie pentru a începe.';

  @override
  String get apiKeys => 'Chei API';

  @override
  String errorLabel(String error) {
    return 'Eroare: $error';
  }

  @override
  String get noApiKeysFound => 'Nu au fost găsite chei API. Creați una pentru a începe.';

  @override
  String get advancedSettings => 'Setări avansate';

  @override
  String get triggersWhenNewConversationCreated => 'Se declanșează când este creată o nouă conversație.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Se declanșează când este primită o nouă transcriere.';

  @override
  String get realtimeAudioBytes => 'Octeți audio în timp real';

  @override
  String get triggersWhenAudioBytesReceived => 'Se declanșează când sunt primiți octeți audio.';

  @override
  String get everyXSeconds => 'La fiecare x secunde';

  @override
  String get triggersWhenDaySummaryGenerated => 'Se declanșează când este generat rezumatul zilnic.';

  @override
  String get tryLatestExperimentalFeatures => 'Încercați cele mai recente funcții experimentale de la echipa Omi.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Starea diagnostică a serviciului de transcriere';

  @override
  String get enableDetailedDiagnosticMessages =>
      'Activați mesajele de diagnostic detaliate de la serviciul de transcriere';

  @override
  String get autoCreateAndTagNewSpeakers => 'Creați și etich etați automat vorbitori noi';

  @override
  String get automaticallyCreateNewPerson =>
      'Creați automat o persoană nouă când un nume este detectat în transcriere.';

  @override
  String get pilotFeatures => 'Funcții pilot';

  @override
  String get pilotFeaturesDescription => 'Aceste funcții sunt teste și nu se garantează suportul.';

  @override
  String get suggestFollowUpQuestion => 'Sugerați întrebare de urmărire';

  @override
  String get saveSettings => 'Salvează Setările';

  @override
  String get syncingDeveloperSettings => 'Sincronizare setări dezvoltator…';

  @override
  String get summary => 'Rezumat';

  @override
  String get auto => 'Automat';

  @override
  String get noSummaryForApp =>
      'Nu există rezumat disponibil pentru această aplicație. Încearcă altă aplicație pentru rezultate mai bune.';

  @override
  String get tryAnotherApp => 'Încercați o altă aplicație';

  @override
  String generatedBy(String appName) {
    return 'Generat de $appName';
  }

  @override
  String get overview => 'Prezentare generală';

  @override
  String get otherAppResults => 'Rezultate ale altor aplicații';

  @override
  String get unknownApp => 'Aplicație necunoscută';

  @override
  String get noSummaryAvailable => 'Niciun rezumat disponibil';

  @override
  String get conversationNoSummaryYet => 'Această conversație nu are încă un rezumat.';

  @override
  String get chooseSummarizationApp => 'Alegeți aplicația de rezumat';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName setată ca aplicație de rezumat implicită';
  }

  @override
  String get letOmiChooseAutomatically => 'Lăsați Omi să aleagă automat cea mai bună aplicație';

  @override
  String get deleteConversationConfirmation => 'Ștergi această conversație? Această acțiune nu poate fi anulată.';

  @override
  String get conversationDeleted => 'Conversație ștearsă';

  @override
  String get generatingLink => 'Generare link…';

  @override
  String get editConversation => 'Editează conversația';

  @override
  String get conversationLinkCopiedToClipboard => 'Link-ul conversației a fost copiat în clipboard';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Transcrierea conversației a fost copiată în clipboard';

  @override
  String get editConversationDialogTitle => 'Editează conversația';

  @override
  String get changeTheConversationTitle => 'Schimbă titlul conversației';

  @override
  String get conversationTitle => 'Titlul conversației';

  @override
  String get enterConversationTitle => 'Introduceți titlul conversației…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Titlul conversației a fost actualizat cu succes';

  @override
  String get failedToUpdateConversationTitle => 'Actualizarea titlului conversației a eșuat';

  @override
  String get errorUpdatingConversationTitle => 'Eroare la actualizarea titlului conversației';

  @override
  String get settingUp => 'Configurare…';

  @override
  String get startYourFirstRecording => 'Începeți prima înregistrare';

  @override
  String get preparingSystemAudioCapture => 'Pregătirea capturării audio a sistemului';

  @override
  String get reconnecting => 'Reconectare…';

  @override
  String get recordingActive => 'Înregistrare activă';

  @override
  String get startRecording => 'Începeți înregistrarea';

  @override
  String resumingInCountdown(String countdown) {
    return 'Reluare în ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Atingeți redare pentru a relua';

  @override
  String get listeningForAudio => 'Ascultare audio…';

  @override
  String get preparingAudioCapture => 'Pregătirea capturării audio';

  @override
  String get clickToBeginRecording => 'Faceți clic pentru a începe înregistrarea';

  @override
  String get translated => 'tradus';

  @override
  String get liveTranscript => 'Transcriere live';

  @override
  String segmentsSingular(String count) {
    return '$count segment';
  }

  @override
  String segmentsPlural(String count) {
    return '$count segmente';
  }

  @override
  String get paused => 'Întrerupt';

  @override
  String get initializing => 'Inițializare…';

  @override
  String get recording => 'Înregistrare';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Microfon schimbat. Reluare în ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Faceți clic pe redare pentru a relua sau oprire pentru a finaliza';

  @override
  String get settingUpSystemAudioCapture => 'Configurarea capturării audio a sistemului';

  @override
  String get clickToBeginRecordingSystemAudio => 'Faceți clic pentru a începe înregistrarea audio a sistemului';

  @override
  String get you => 'Tu';

  @override
  String speakerWithId(String speakerId) {
    return 'Vorbitor $speakerId';
  }

  @override
  String get translatedByOmi => 'tradus de Omi';

  @override
  String get backToConversations => 'Înapoi la conversații';

  @override
  String get systemAudio => 'Sistem';

  @override
  String get mic => 'Microfon';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Intrare audio setată la $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Eroare la comutarea dispozitivului audio: $error';
  }

  @override
  String get selectAudioInput => 'Selectați intrarea audio';

  @override
  String get loadingDevices => 'Se încarcă dispozitivele…';

  @override
  String get settingsHeader => 'SETĂRI';

  @override
  String get plansAndBilling => 'Planuri și Facturare';

  @override
  String get calendarIntegration => 'Integrare Calendar';

  @override
  String get dailySummary => 'Rezumat zilnic';

  @override
  String get developer => 'Dezvoltator';

  @override
  String get about => 'Despre';

  @override
  String get selectTime => 'Selectează ora';

  @override
  String get accountGroup => 'Cont';

  @override
  String get signOutQuestion => 'Deconectare?';

  @override
  String get signOutConfirmation =>
      'Va trebui să te conectezi din nou pentru a vedea conversațiile. Dispozitivul asociat și preferințele aplicației rămân pe acest telefon.';

  @override
  String get customVocabularyHeader => 'VOCABULAR PERSONALIZAT';

  @override
  String get addWordsDescription => 'Adăugați cuvinte pe care Omi ar trebui să le recunoască în timpul transcrierii.';

  @override
  String get enterWordsHint => 'Introduceți cuvinte (separate prin virgulă)';

  @override
  String get dailySummaryHeader => 'REZUMAT ZILNIC';

  @override
  String get dailySummaryTitle => 'Rezumat Zilnic';

  @override
  String get dailySummaryDescription => 'Primește un rezumat personalizat al conversațiilor zilei ca notificare.';

  @override
  String get deliveryTime => 'Ora livrării';

  @override
  String get subscription => 'Abonament';

  @override
  String get viewPlansAndUsage => 'Vezi Planuri și Utilizare';

  @override
  String get viewPlansDescription => 'Gestionați abonamentul și vedeți statistici de utilizare';

  @override
  String get addOrChangePaymentMethod => 'Adăugați sau schimbați metoda de plată';

  @override
  String get displayOptions => 'Opțiuni de afișare';

  @override
  String get showMeetingsInMenuBar => 'Afișați întâlnirile în bara de meniu';

  @override
  String get displayUpcomingMeetingsDescription => 'Afișați întâlnirile viitoare în bara de meniu';

  @override
  String get showEventsWithoutParticipants => 'Afișați evenimentele fără participanți';

  @override
  String get includePersonalEventsDescription => 'Includeți evenimentele personale fără participanți';

  @override
  String get upcomingMeetings => 'Întâlniri viitoare';

  @override
  String get checkingNext7Days => 'Verificarea următoarelor 7 zile';

  @override
  String get shortcuts => 'Comenzi rapide';

  @override
  String get shortcutChangeInstruction =>
      'Faceți clic pe o comandă rapidă pentru a o modifica. Apăsați Escape pentru a anula.';

  @override
  String get importDataDescription => 'Importați date din alte surse';

  @override
  String get exportConversationsDescription => 'Exportați conversațiile în JSON';

  @override
  String get exportingConversations => 'Se exportă conversațiile…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Ștergeți graficul de cunoștințe?';

  @override
  String get connectOmiWithAI => 'Conectați Omi cu asistenți AI';

  @override
  String get noAPIKeys => 'Nicio cheie API. Creați una pentru a începe.';

  @override
  String get autoCreateWhenDetected => 'Creați automat când numele este detectat';

  @override
  String get trackPersonalGoals => 'Urmăriți obiective personale pe pagina de pornire';

  @override
  String get endpointURL => 'URL punct final';

  @override
  String get links => 'Linkuri';

  @override
  String get discordMemberCount => 'Peste 8000 de membri pe Discord';

  @override
  String get userInformation => 'Informații despre utilizator';

  @override
  String get capabilities => 'Capabilități';

  @override
  String get previewScreenshots => 'Previzualizare capturi de ecran';

  @override
  String get holdOnPreparingForm => 'Așteptați, pregătim formularul pentru dumneavoastră';

  @override
  String get bySubmittingYouAgreeToOmi => 'Prin trimitere, sunteți de acord cu ';

  @override
  String get termsAndPrivacyPolicy => 'Termeni și Politica de Confidențialitate';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'Ajută la diagnosticarea problemelor. Șters automat după 3 zile.';

  @override
  String get manageYourApp => 'Gestionează-ți aplicația';

  @override
  String get updatingYourApp => 'Se actualizează aplicația';

  @override
  String get fetchingYourAppDetails => 'Se preiau detaliile aplicației';

  @override
  String get updateAppQuestion => 'Actualizați aplicația?';

  @override
  String get updateAppConfirmation => 'Modificările vor fi vizibile după examinarea de către echipa noastră.';

  @override
  String get updateApp => 'Actualizare aplicație';

  @override
  String get createAndSubmitNewApp => 'Creați și trimiteți o aplicație nouă';

  @override
  String appsCount(String count) {
    return 'Aplicații ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Aplicații private ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Aplicații publice ($count)';
  }

  @override
  String get no => 'Nu';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Abonament anulat cu succes. Va rămâne activ până la sfârșitul perioadei curente de facturare.';

  @override
  String get failedToCancelSubscription => 'Anularea abonamentului a eșuat. Vă rugăm să încercați din nou.';

  @override
  String get invalidPaymentUrl => 'URL de plată invalid';

  @override
  String get permissionsAndTriggers => 'Permisiuni și declanșatoare';

  @override
  String get chatFeatures => 'Funcții de chat';

  @override
  String get uninstall => 'Dezinstalare';

  @override
  String get installs => 'INSTALĂRI';

  @override
  String get priceLabel => 'PREȚ';

  @override
  String get updatedLabel => 'ACTUALIZAT';

  @override
  String get createdLabel => 'CREAT';

  @override
  String get featuredLabel => 'RECOMANDAT';

  @override
  String get cancelSubscriptionQuestion => 'Anulați abonamentul?';

  @override
  String get cancelSubscriptionConfirmation =>
      'Veți avea în continuare acces până la sfârșitul perioadei curente de facturare.';

  @override
  String get cancelSubscriptionButton => 'Anulare abonament';

  @override
  String get cancelling => 'Se anulează…';

  @override
  String get betaTesterMessage =>
      'Sunteți un tester beta pentru această aplicație. Nu este încă publică. Va fi publică după aprobare.';

  @override
  String get appUnderReviewMessage =>
      'Aplicația dvs. este în curs de examinare și vizibilă doar pentru dvs. Va fi publică după aprobare.';

  @override
  String get appRejectedMessage =>
      'Aplicația dvs. a fost respinsă. Actualizați detaliile și retrimiteți pentru examinare.';

  @override
  String get invalidIntegrationUrl => 'URL de integrare invalid';

  @override
  String get tapToComplete => 'Atinge pentru a finaliza';

  @override
  String get invalidSetupInstructionsUrl => 'URL instrucțiuni de configurare invalid';

  @override
  String get pushToTalk => 'Apasă pentru a vorbi';

  @override
  String get summaryPrompt => 'Prompt rezumat';

  @override
  String get pleaseSelectARating => 'Vă rugăm să selectați o evaluare';

  @override
  String get reviewAddedSuccessfully => 'Recenzie adăugată cu succes 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Recenzie actualizată cu succes 🚀';

  @override
  String get failedToSubmitReview => 'Nu s-a putut trimite recenzia. Te rugăm să încerci din nou.';

  @override
  String get addYourReview => 'Adăugați recenzia dvs.';

  @override
  String get editYourReview => 'Editați recenzia dvs.';

  @override
  String get writeAReviewOptional => 'Scrieți o recenzie (opțional)';

  @override
  String get submitReview => 'Trimite recenzia';

  @override
  String get updateReview => 'Actualizare recenzie';

  @override
  String get yourReview => 'Recenzia dvs.';

  @override
  String get anonymousUser => 'Utilizator anonim';

  @override
  String get issueActivatingApp => 'A apărut o problemă la activarea acestei aplicații. Vă rugăm să încercați din nou.';

  @override
  String get dataAccessNoticeDescription =>
      'Datele tale sunt procesate în siguranță conform setărilor de confidențialitate';

  @override
  String get copyUrl => 'Copiază URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Lun';

  @override
  String get weekdayTue => 'Mar';

  @override
  String get weekdayWed => 'Mie';

  @override
  String get weekdayThu => 'Joi';

  @override
  String get weekdayFri => 'Vin';

  @override
  String get weekdaySat => 'Sâm';

  @override
  String get weekdaySun => 'Dum';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'Integrarea $serviceName în curând';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Deja exportat în $platform';
  }

  @override
  String get anotherPlatform => 'altă platformă';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Vă rugăm să vă autentificați cu $serviceName în Setări > Integrări sarcini';
  }

  @override
  String addingToService(String serviceName) {
    return 'Se adaugă în $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Adăugat în $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Nu s-a putut adăuga în $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Permisiune refuzată pentru Apple Reminders';

  @override
  String failedToCreateApiKey(String error) {
    return 'Nu s-a putut crea cheia API a furnizorului: $error';
  }

  @override
  String get createAKey => 'Creează o cheie';

  @override
  String get apiKeyRevokedSuccessfully => 'Cheie API revocată cu succes';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Nu s-a putut revoca cheia API: $error';
  }

  @override
  String get omiApiKeys => 'Chei API Omi';

  @override
  String get apiKeysDescription =>
      'Cheile API sunt folosite pentru autentificare atunci când aplicația ta comunică cu serverul Omi. Ele permit aplicației tale să creeze amintiri și să acceseze alte servicii Omi în siguranță.';

  @override
  String get aboutOmiApiKeys => 'Despre cheile API Omi';

  @override
  String get yourNewKey => 'Noua ta cheie:';

  @override
  String get copyToClipboard => 'Copiază în clipboard';

  @override
  String get pleaseCopyKeyNow => 'Te rugăm să o copiezi acum și să o notezi într-un loc sigur. ';

  @override
  String get willNotSeeAgain => 'Nu o vei mai putea vedea din nou.';

  @override
  String get revokeKey => 'Revocă cheia';

  @override
  String get revokeApiKeyQuestion => 'Revoci cheia API?';

  @override
  String get revokeApiKeyWarning =>
      'Aplicațiile care folosesc această cheie pierd accesul la API. Această acțiune nu poate fi anulată.';

  @override
  String get revoke => 'Revocă';

  @override
  String get whatWouldYouLikeToCreate => 'Ce ai dori să creezi?';

  @override
  String get createAnApp => 'Creează o aplicație';

  @override
  String get itemApp => 'Aplicație';

  @override
  String keepItemPublic(String item) {
    return 'Păstrează $item public';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Faci $item public?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Faci $item privat?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Dacă faci $item public, poate fi folosit de toată lumea';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Dacă faci $item privat acum, va înceta să funcționeze pentru toată lumea și va fi vizibil doar pentru tine';
  }

  @override
  String get manageApp => 'Gestionează aplicația';

  @override
  String deleteItemTitle(String item) {
    return 'Șterge $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Ștergi $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item va fi ștearsă. Această acțiune nu poate fi anulată.';
  }

  @override
  String get revokeKeyQuestion => 'Revoci cheia?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Tot ce folosește \"$keyName\" pierde accesul. Această acțiune nu poate fi anulată.';
  }

  @override
  String get createNewKey => 'Creează cheie nouă';

  @override
  String get keyNameHint => 'ex. Claude Desktop';

  @override
  String get pleaseEnterAName => 'Te rugăm să introduci un nume.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Nu s-a putut crea cheia: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Nu s-a putut crea cheia. Te rugăm să încerci din nou.';

  @override
  String get keyCreated => 'Cheie creată';

  @override
  String get keyCreatedMessage => 'Cheia ta nouă a fost creată. Te rugăm să o copiezi acum. Nu o vei mai putea vedea.';

  @override
  String get keyWord => 'Cheie';

  @override
  String get externalAppAccess => 'Acces aplicații externe';

  @override
  String get externalAppAccessDescription =>
      'Următoarele aplicații instalate au integrări externe și pot accesa datele tale, cum ar fi conversațiile și amintirile.';

  @override
  String get noExternalAppsHaveAccess => 'Nicio aplicație externă nu are acces la datele tale.';

  @override
  String get maximumSecurityE2ee => 'Securitate maximă (E2EE)';

  @override
  String get importantTradeoffs => 'Compromisuri importante:';

  @override
  String get e2eeTradeoff1 => '• Unele funcții precum integrările cu aplicații externe pot fi dezactivate.';

  @override
  String get e2eeTradeoff2 => '• Dacă pierdeți parola, datele dvs. nu pot fi recuperate.';

  @override
  String get featureComingSoon => 'Această funcție va fi disponibilă în curând!';

  @override
  String get migrationInProgressMessage =>
      'Migrație în curs. Nu puteți schimba nivelul de protecție până la finalizare.';

  @override
  String get migrationFailed => 'Migrația a eșuat';

  @override
  String migratingFromTo(String source, String target) {
    return 'Migrare de la $source la $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total obiecte';
  }

  @override
  String get secureEncryption => 'Criptare securizată';

  @override
  String get endToEndEncryption => 'Criptare end-to-end';

  @override
  String get dataAlwaysEncrypted =>
      'Indiferent de nivel, datele dvs. sunt întotdeauna criptate în repaus și în tranzit.';

  @override
  String get readOnlyScope => 'Doar citire';

  @override
  String get fullAccessScope => 'Acces complet';

  @override
  String get readScope => 'Citire';

  @override
  String get writeScope => 'Scriere';

  @override
  String get apiKeyCreated => 'Cheie API creată!';

  @override
  String get saveKeyWarning => 'Salvați această cheie acum! Nu o veți mai putea vedea.';

  @override
  String get yourApiKey => 'CHEIA DVS. API';

  @override
  String get tapToCopy => 'Atingeți pentru a copia';

  @override
  String get copyKey => 'Copiază cheia';

  @override
  String get createApiKey => 'Creați cheie API';

  @override
  String get accessDataProgrammatically => 'Accesați datele dvs. programatic';

  @override
  String get keyNameLabel => 'NUMELE CHEII';

  @override
  String get keyNamePlaceholder => 'ex., Integrarea mea';

  @override
  String get permissionsLabel => 'PERMISIUNI';

  @override
  String get permissionsInfoNote => 'R = Citire, W = Scriere. Implicit doar citire dacă nu este selectat nimic.';

  @override
  String get developerApi => 'API pentru dezvoltatori';

  @override
  String get createAKeyToGetStarted => 'Creați o cheie pentru a începe';

  @override
  String errorWithMessage(String error) {
    return 'Eroare: $error';
  }

  @override
  String get omiTraining => 'Instruire Omi';

  @override
  String get trainingDataProgram => 'Program de date de antrenament';

  @override
  String get getOmiUnlimitedFree =>
      'Obțineți Omi Pro gratuit contribuind cu datele dvs. pentru antrenarea modelelor AI.';

  @override
  String get trainingDataBullets =>
      '• Datele tale ajută la îmbunătățirea modelelor AI\n• Sunt partajate doar date nesensibile';

  @override
  String get learnMoreAtOmiTraining => 'Aflați mai multe la omi.me/training';

  @override
  String get agreeToContributeData => 'Înțeleg și sunt de acord să contribui cu datele mele pentru antrenarea AI';

  @override
  String get submitRequest => 'Trimite cererea';

  @override
  String get thankYouRequestUnderReview =>
      'Mulțumim! Cererea dvs. este în curs de examinare. Vă vom notifica după aprobare.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Planul dvs. va rămâne activ până la $date. După aceea, veți pierde accesul la funcțiile nelimitate.';
  }

  @override
  String get confirmCancellation => 'Confirmă anularea';

  @override
  String get keepMyPlan => 'Păstrează planul meu';

  @override
  String get subscriptionSetToCancel => 'Abonamentul dvs. este setat să fie anulat la sfârșitul perioadei.';

  @override
  String get switchedToOnDevice => 'Comutat la transcrierea pe dispozitiv';

  @override
  String get couldNotSwitchToFreePlan => 'Nu s-a putut comuta la planul gratuit. Vă rugăm să încercați din nou.';

  @override
  String get couldNotLoadPlans => 'Nu s-au putut încărca planurile disponibile. Vă rugăm să încercați din nou.';

  @override
  String get selectedPlanNotAvailable => 'Planul selectat nu este disponibil. Vă rugăm să încercați din nou.';

  @override
  String get upgradeToAnnualPlan => 'Treceți la planul anual';

  @override
  String get importantBillingInfo => 'Informații importante de facturare:';

  @override
  String get monthlyPlanContinues => 'Planul dvs. lunar actual va continua până la sfârșitul perioadei de facturare';

  @override
  String get paymentMethodCharged =>
      'Metoda dvs. de plată existentă va fi debitată automat când planul lunar se încheie';

  @override
  String get annualSubscriptionStarts => 'Abonamentul dvs. anual de 12 luni va începe automat după debitare';

  @override
  String get thirteenMonthsCoverage => 'Veți primi în total 13 luni de acoperire (luna curentă + 12 luni anual)';

  @override
  String get confirmUpgrade => 'Confirmă upgrade-ul';

  @override
  String get confirmPlanChange => 'Confirmă schimbarea planului';

  @override
  String get confirmAndProceed => 'Confirmă și continuă';

  @override
  String get upgradeScheduled => 'Upgrade programat';

  @override
  String get changePlan => 'Schimbă planul';

  @override
  String get upgradeAlreadyScheduled => 'Upgrade-ul dvs. la planul anual este deja programat';

  @override
  String get youAreOnUnlimitedPlan => 'Sunteți pe planul Nelimitat.';

  @override
  String planEndedOn(String date) {
    return 'Planul dvs. s-a încheiat pe $date.\nReabonați-vă acum - veți fi taxat imediat pentru o nouă perioadă de facturare.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Planul tău $plan se încheie pe $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Reabonați-vă acum pentru a vă păstra beneficiile - fără taxă până la $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Planul dvs. este setat să fie anulat pe $date.\nReabonați-vă acum pentru a vă păstra beneficiile - fără taxă până la $date.';
  }

  @override
  String get annualPlanStartsAutomatically => 'Planul dvs. anual va începe automat când planul lunar se încheie.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Planul tău $plan se va reînnoi pe $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Planul dvs. se reînnoiește pe $date.';
  }

  @override
  String get unlimitedConversations => 'Conversații nelimitate';

  @override
  String get askOmiAnything => 'Întrebați Omi orice despre viața dvs.';

  @override
  String get unlockOmiInfiniteMemory => 'Amintiri nelimitate';

  @override
  String get youreOnAnnualPlan => 'Sunteți pe planul anual';

  @override
  String get alreadyBestValuePlan => 'Aveți deja planul cu cea mai bună valoare. Nu sunt necesare modificări.';

  @override
  String get unableToLoadPlans => 'Nu s-au putut încărca planurile';

  @override
  String get checkConnectionTryAgain => 'Verifică conexiunea și încearcă din nou.';

  @override
  String get useFreePlan => 'Folosește planul gratuit';

  @override
  String get continueText => 'Continuă';

  @override
  String get checkoutExistingSubscription =>
      'Ai deja un abonament. Gestionează abonamentul actual în loc să începi unul nou.';

  @override
  String get resubscribeFirstToChangePlans => 'Reabonează-te mai întâi ca să schimbi planul.';

  @override
  String get resubscribe => 'Reabonează-te';

  @override
  String get couldNotOpenPaymentSettings => 'Nu s-au putut deschide setările de plată. Vă rugăm să încercați din nou.';

  @override
  String get managePaymentMethod => 'Gestionează metoda de plată';

  @override
  String get cancelSubscription => 'Anulează abonamentul';

  @override
  String endsOnDate(String date) {
    return 'Se termină pe $date';
  }

  @override
  String get active => 'Activ';

  @override
  String get freePlan => 'Plan gratuit';

  @override
  String get configure => 'Configurează';

  @override
  String get privacyInformation => 'Informații de confidențialitate';

  @override
  String get yourPrivacyMattersToUs => 'Confidențialitatea ta ne interesează';

  @override
  String get whatWeTrack => 'Ce urmărim';

  @override
  String get anonymityAndPrivacy => 'Anonimat și confidențialitate';

  @override
  String get optInAndOptOutOptions => 'Opțiuni de acceptare și refuz';

  @override
  String get ourCommitment => 'Angajamentul nostru';

  @override
  String get password => 'Parolă';

  @override
  String get saveCredentials => 'Salvează datele de autentificare';

  @override
  String get clearCredentials => 'Șterge datele de autentificare';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Rezumat generat pentru $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Nu s-a putut genera rezumatul. Asigură-te că ai conversații pentru acea zi.';

  @override
  String get summaryNotFound => 'Rezumatul nu a fost găsit';

  @override
  String get yourDaysJourney => 'Călătoria zilei tale';

  @override
  String get highlights => 'Evidențieri';

  @override
  String get unresolvedQuestions => 'Întrebări nerezolvate';

  @override
  String get decisions => 'Decizii';

  @override
  String get learnings => 'Învățăminte';

  @override
  String get autoDeletesAfterThreeDays => 'Se șterge automat după 3 zile.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Graficul cunoștințelor șters cu succes';

  @override
  String get exportStartedMayTakeFewSeconds => 'Export început. Poate dura câteva secunde…';

  @override
  String get configureDailySummaryDigest => 'Configurați rezumatul zilnic al sarcinilor';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Accesează $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'declanșat de $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription și este $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Este $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Niciun acces specific la date configurat.';

  @override
  String get minutes => 'minute';

  @override
  String get omiHas => 'Omi are:';

  @override
  String get premiumMinutesUsed => 'Minute premium utilizate.';

  @override
  String get setupOnDevice => 'Configurare pe dispozitiv';

  @override
  String get forUnlimitedFreeTranscription => 'pentru transcriere gratuită nelimitată.';

  @override
  String premiumMinsLeft(int count) {
    return '$count minute premium rămase.';
  }

  @override
  String get alwaysAvailable => 'întotdeauna disponibil.';

  @override
  String get importHistory => 'Istoric importuri';

  @override
  String get noImportsYet => 'Niciun import încă';

  @override
  String get selectZipFileToImport => 'Selectați fișierul .zip pentru import!';

  @override
  String get otherDevicesComingSoon => 'Alte dispozitive în curând';

  @override
  String get deleteAllLimitlessConversations => 'Ștergeți toate conversațiile Limitless?';

  @override
  String get deleteAllLimitlessWarning =>
      'Toate conversațiile importate din Limitless vor fi șterse. Această acțiune nu poate fi anulată.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Șterse $count conversații Limitless';
  }

  @override
  String get failedToDeleteConversations => 'Ștergerea conversațiilor a eșuat';

  @override
  String get deleteImportedData => 'Șterge datele importate';

  @override
  String get statusPending => 'În așteptare';

  @override
  String get statusProcessing => 'Se procesează';

  @override
  String get statusCompleted => 'Finalizat';

  @override
  String get statusFailed => 'Eșuat';

  @override
  String nConversations(int count) {
    return '$count conversații';
  }

  @override
  String get pleaseEnterName => 'Vă rugăm să introduceți un nume';

  @override
  String get nameMustBeBetweenCharacters => 'Numele trebuie să aibă între 2 și 40 de caractere';

  @override
  String get deleteSampleQuestion => 'Ștergeți eșantionul?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Mostra vocală a persoanei $name va fi eliminată. Această acțiune nu poate fi anulată.';
  }

  @override
  String get confirmDeletion => 'Confirmați ștergerea';

  @override
  String deletePersonConfirmation(String name) {
    return 'Aceasta elimină mostrele vocale ale persoanei $name și nu poate fi anulată. Replicile din conversațiile trecute devin vorbitori fără nume.';
  }

  @override
  String get howItWorksTitle => 'Cum funcționează?';

  @override
  String get tapToDelete => 'Atingeți pentru a șterge';

  @override
  String get newTag => 'NOU';

  @override
  String get needHelpChatWithUs => 'Aveți nevoie de ajutor? Discutați cu noi';

  @override
  String get localStorageEnabled => 'Stocare locală activată';

  @override
  String get localStorageDisabled => 'Stocare locală dezactivată';

  @override
  String failedToUpdateSettings(String error) {
    return 'Actualizarea setărilor a eșuat: $error';
  }

  @override
  String get privacyNotice => 'Notificare de confidențialitate';

  @override
  String get recordingsMayCaptureOthers =>
      'Înregistrările pot captura vocile altora. Asigurați-vă că aveți consimțământul tuturor participanților înainte de activare.';

  @override
  String get enable => 'Activează';

  @override
  String get storeAudioOnPhone => 'Păstrează audio pe telefon';

  @override
  String get on => 'Pornit';

  @override
  String get storeAudioDescription =>
      'Conversațiile recente se redau imediat de pe telefon. Omi păstrează înregistrările din ultimele 7 zile, până la 2 GB, și păstrează întotdeauna audio-ul care nu a fost încărcat. Alege „Întotdeauna” pentru a păstra totul.';

  @override
  String get cloudStorageEnabled => 'Stocare în cloud activată';

  @override
  String get cloudStorageDisabled => 'Stocare în cloud dezactivată';

  @override
  String get enableCloudStorage => 'Activare stocare în cloud';

  @override
  String get storeAudioOnCloud => 'Stochează audio în cloud';

  @override
  String get cloudStorageDialogMessage =>
      'Înregistrările dvs. în timp real vor fi stocate în spațiul de stocare cloud privat în timp ce vorbiți.';

  @override
  String get storeAudioCloudDescription =>
      'Încarcă înregistrările pe măsură ce vorbești, ca să le poți reda mai târziu.';

  @override
  String get downloadingFirmware => 'Se descarcă firmware-ul';

  @override
  String get installingFirmware => 'Se instalează firmware-ul';

  @override
  String get firmwareUpdateWarning =>
      'Nu închideți aplicația și nu opriți dispozitivul. Acest lucru ar putea deteriora dispozitivul.';

  @override
  String get firmwareUpdated => 'Firmware actualizat';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Vă rugăm să reporniți $deviceName pentru a finaliza actualizarea.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Dispozitivul dvs. este actualizat';

  @override
  String get currentVersion => 'Versiunea curentă';

  @override
  String get latestVersion => 'Ultima versiune';

  @override
  String get whatsNew => 'Ce este nou';

  @override
  String get installUpdate => 'Instalează actualizarea';

  @override
  String get updateNow => 'Actualizează acum';

  @override
  String get updateGuide => 'Ghid de actualizare';

  @override
  String get checkingForUpdates => 'Se verifică actualizările';

  @override
  String get checkingFirmwareVersion => 'Se verifică versiunea firmware-ului…';

  @override
  String get firmwareUpdate => 'Actualizare firmware';

  @override
  String get payments => 'Plăți';

  @override
  String get connectPaymentMethodInfo =>
      'Conectați o metodă de plată mai jos pentru a începe să primiți plăți pentru aplicațiile dvs.';

  @override
  String get selectedPaymentMethod => 'Metodă de plată selectată';

  @override
  String get availablePaymentMethods => 'Metode de plată disponibile';

  @override
  String get activeStatus => 'Activ';

  @override
  String get connectedStatus => 'Conectat';

  @override
  String get notConnectedStatus => 'Neconectat';

  @override
  String get setActive => 'Setează ca activ';

  @override
  String get getPaidThroughStripe => 'Primiți plăți pentru vânzările aplicațiilor prin Stripe';

  @override
  String get monthlyPayouts => 'Plăți lunare';

  @override
  String get monthlyPayoutsDescription => 'Primiți plăți lunare direct în cont când atingeți \$10 în câștiguri';

  @override
  String get secureAndReliable => 'Sigur și de încredere';

  @override
  String get stripeSecureDescription => 'Stripe asigură transferuri sigure și la timp ale veniturilor aplicației dvs.';

  @override
  String get selectYourCountry => 'Selectați țara dvs.';

  @override
  String get countrySelectionPermanent => 'Selecția țării este permanentă și nu poate fi modificată ulterior.';

  @override
  String get byClickingConnectNow => 'Făcând clic pe \"Conectați acum\" sunteți de acord cu';

  @override
  String get stripeConnectedAccountAgreement => 'Acordul contului conectat Stripe';

  @override
  String get errorConnectingToStripe => 'Eroare la conectarea la Stripe! Vă rugăm să încercați din nou mai târziu.';

  @override
  String get connectingYourStripeAccount => 'Conectarea contului dvs. Stripe';

  @override
  String get stripeOnboardingInstructions =>
      'Vă rugăm să finalizați procesul de integrare Stripe în browserul dvs. Această pagină se va actualiza automat după finalizare.';

  @override
  String get failedTryAgain => 'A eșuat? Încercați din nou';

  @override
  String get illDoItLater => 'Voi face mai târziu';

  @override
  String get successfullyConnected => 'Conectat cu succes!';

  @override
  String get stripeReadyForPayments =>
      'Contul dvs. Stripe este acum gata să primească plăți. Puteți începe să câștigați din vânzările aplicațiilor imediat.';

  @override
  String get updateStripeDetails => 'Actualizați detaliile Stripe';

  @override
  String get errorUpdatingStripeDetails =>
      'Eroare la actualizarea detaliilor Stripe! Vă rugăm să încercați din nou mai târziu.';

  @override
  String get updatePayPal => 'Actualizați PayPal';

  @override
  String get setUpPayPal => 'Configurați PayPal';

  @override
  String get updatePayPalAccountDetails => 'Actualizați detaliile contului dvs. PayPal';

  @override
  String get connectPayPalToReceivePayments =>
      'Conectați contul dvs. PayPal pentru a începe să primiți plăți pentru aplicațiile dvs.';

  @override
  String get paypalEmail => 'E-mail PayPal';

  @override
  String get paypalMeLink => 'Link PayPal.me';

  @override
  String get stripeRecommendation =>
      'Dacă Stripe este disponibil în țara dvs., vă recomandăm cu tărie să îl utilizați pentru plăți mai rapide și mai ușoare.';

  @override
  String get updatePayPalDetails => 'Actualizați detaliile PayPal';

  @override
  String get savePayPalDetails => 'Salvați detaliile PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'Vă rugăm să introduceți e-mailul PayPal';

  @override
  String get pleaseEnterPayPalMeLink => 'Vă rugăm să introduceți linkul PayPal.me';

  @override
  String get doNotIncludeHttpInLink => 'Nu includeți http sau https sau www în link';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Vă rugăm să introduceți un link PayPal.me valid';

  @override
  String get pleaseEnterValidEmail => 'Vă rugăm să introduceți o adresă de email validă';

  @override
  String get syncingYourRecordings => 'Sincronizarea înregistrărilor tale';

  @override
  String get syncYourRecordings => 'Sincronizează înregistrările tale';

  @override
  String get syncNow => 'Sincronizează acum';

  @override
  String get error => 'Eroare';

  @override
  String get speechSamples => 'Mostre vocale';

  @override
  String additionalSampleIndex(String index) {
    return 'Mostră suplimentară $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Durată: $seconds secunde';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Mostră vocală suplimentară eliminată';

  @override
  String get consentDataMessage =>
      'Continuând, conversațiile, înregistrările și informațiile dvs. personale vor fi stocate în siguranță pe serverele noastre. Înregistrările audio și transcrierile dvs. sunt procesate de servicii AI terțe (inclusiv Deepgram pentru transcriere și OpenAI pentru analiză) pentru a vă oferi informații bazate pe AI și a activa toate funcțiile aplicației.';

  @override
  String get tasksEmptyStateMessage => 'Începe o conversație pentru a crea o sarcină.';

  @override
  String get clearChatAction => 'Șterge conversația';

  @override
  String get enableApps => 'Activează aplicațiile';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'arată mai mult ↓';

  @override
  String get showLess => 'arată mai puțin ↑';

  @override
  String get loadingYourRecording => 'Se încarcă înregistrarea…';

  @override
  String get photoDiscardedMessage => 'Această fotografie a fost eliminată deoarece nu era semnificativă.';

  @override
  String get analyzing => 'Se analizează…';

  @override
  String get searchCountries => 'Căutați țări...';

  @override
  String get checkingAppleWatch => 'Se verifică Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Instalează Omi pe\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Pentru a utiliza Apple Watch cu Omi, trebuie să instalezi mai întâi aplicația Omi pe ceas.';

  @override
  String get openOmiOnAppleWatch => 'Deschide Omi pe\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Aplicația Omi este instalată pe Apple Watch. Deschide-o și apasă Start pentru a începe.';

  @override
  String get openWatchApp => 'Deschide aplicația Watch';

  @override
  String get iveInstalledAndOpenedTheApp => 'Am instalat și deschis aplicația';

  @override
  String get unableToOpenWatchApp =>
      'Deschide aplicația Watch pe iPhone. Găsește Omi la Aplicații disponibile și atinge Instalează.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch conectat cu succes!';

  @override
  String get appleWatchNotReachable =>
      'Nu am reușit să ne conectăm la Apple Watch-ul tău. Deschide Omi pe ceas și încearcă din nou.';

  @override
  String errorCheckingConnection(String error) {
    return 'Eroare la verificarea conexiunii: $error';
  }

  @override
  String get muted => 'Dezactivat';

  @override
  String get processNow => 'Procesează acum';

  @override
  String get finishedConversation => 'Conversație terminată?';

  @override
  String get stopRecordingConfirmation => 'Oprești înregistrarea și rezumi conversația acum?';

  @override
  String get conversationEndsManually => 'Conversația se va încheia doar manual.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Conversația este rezumată după $minutes minut$suffix de tăcere.';
  }

  @override
  String get dontAskAgain => 'Nu mai întreba';

  @override
  String get waitingForTranscriptOrPhotos => 'Se așteaptă transcriere sau fotografii…';

  @override
  String get noSummaryYet => 'Încă nu există rezumat';

  @override
  String hints(String text) {
    return 'Indicii: $text';
  }

  @override
  String get testConversationPrompt => 'Testează un prompt de conversație';

  @override
  String get prompt => 'Prompt';

  @override
  String get result => 'Rezultat:';

  @override
  String get compareTranscripts => 'Compară transcrierile';

  @override
  String get notHelpful => 'Nu a fost util';

  @override
  String get exportTasksWithOneTap => 'Exportă sarcinile cu o singură atingere!';

  @override
  String get inProgress => 'În curs';

  @override
  String get photos => 'Fotografii';

  @override
  String get rawData => 'Date brute';

  @override
  String get content => 'Conținut';

  @override
  String get noSummary => 'Fără rezumat';

  @override
  String get updateOmiFirmware => 'Actualizează firmware-ul Omi';

  @override
  String get anErrorOccurredTryAgain => 'A apărut o eroare. Vă rugăm să încercați din nou.';

  @override
  String get welcomeBackSimple => 'Bine ai revenit';

  @override
  String get addVocabularyDescription =>
      'Adăugați cuvinte pe care Omi ar trebui să le recunoască în timpul transcrierii.';

  @override
  String get enterWordsCommaSeparated => 'Introduceți cuvinte (separate prin virgulă)';

  @override
  String get whenToReceiveDailySummary => 'Când să primiți rezumatul zilnic';

  @override
  String get checkingNextSevenDays => 'Se verifică următoarele 7 zile';

  @override
  String failedToDeleteError(String error) {
    return 'Ștergerea a eșuat: $error';
  }

  @override
  String get developerApiKeys => 'Chei API dezvoltator';

  @override
  String get noApiKeysCreateOne => 'Nu există chei API. Creați una pentru a începe.';

  @override
  String get commandRequired => '⌘ necesar';

  @override
  String get spaceKey => 'Spațiu';

  @override
  String loadMoreRemaining(String count) {
    return 'Încarcă mai multe ($count rămase)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Top $percentile% utilizator';
  }

  @override
  String get wrappedMinutes => 'minute';

  @override
  String get wrappedConversations => 'conversații';

  @override
  String get wrappedDaysActive => 'zile active';

  @override
  String get wrappedYouTalkedAbout => 'Ai vorbit despre';

  @override
  String get wrappedActionItems => 'Sarcini';

  @override
  String get wrappedTasksCreated => 'sarcini create';

  @override
  String get wrappedCompleted => 'finalizate';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% rată de finalizare';
  }

  @override
  String get wrappedYourTopDays => 'Cele mai bune zile';

  @override
  String get wrappedBestMoments => 'Cele mai bune momente';

  @override
  String get wrappedMyBuddies => 'Prietenii mei';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Nu mă puteam opri să vorbesc despre';

  @override
  String get wrappedShow => 'SERIAL';

  @override
  String get wrappedMovie => 'FILM';

  @override
  String get wrappedBook => 'CARTE';

  @override
  String get wrappedCelebrity => 'CELEBRITATE';

  @override
  String get wrappedFood => 'MÂNCARE';

  @override
  String get wrappedMovieRecs => 'Recomandări de filme pentru prieteni';

  @override
  String get wrappedBiggest => 'Cea mai mare';

  @override
  String get wrappedStruggle => 'Provocare';

  @override
  String get wrappedButYouPushedThrough => 'Dar ai reușit 💪';

  @override
  String get wrappedWin => 'Victorie';

  @override
  String get wrappedYouDidIt => 'Ai reușit! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 expresii';

  @override
  String get wrappedMins => 'min';

  @override
  String get wrappedConvos => 'conversații';

  @override
  String get wrappedDays => 'zile';

  @override
  String get wrappedMyBuddiesLabel => 'PRIETENII MEI';

  @override
  String get wrappedObsessionsLabel => 'OBSESII';

  @override
  String get wrappedStruggleLabel => 'PROVOCARE';

  @override
  String get wrappedWinLabel => 'VICTORIE';

  @override
  String get wrappedTopPhrasesLabel => 'TOP EXPRESII';

  @override
  String get wrappedLetsHitRewind => 'Să derulăm înapoi';

  @override
  String get wrappedGenerateMyWrapped => 'Generează Wrapped-ul meu';

  @override
  String get wrappedProcessingDefault => 'Se procesează…';

  @override
  String get wrappedCreatingYourStory => 'Se creează\npovestea ta din 2025…';

  @override
  String get wrappedSomethingWentWrong => 'Ceva nu a\nmers bine';

  @override
  String get wrappedAnErrorOccurred => 'A apărut o eroare';

  @override
  String get wrappedTryAgain => 'Încearcă din nou';

  @override
  String get wrappedNoDataAvailable => 'Nu sunt date disponibile';

  @override
  String get wrappedOmiLifeRecap => 'Rezumatul vieții Omi';

  @override
  String get wrappedSwipeUpToBegin => 'Glisează în sus pentru a începe';

  @override
  String get wrappedShareText => '2025-ul meu, amintit de Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Partajarea a eșuat. Te rugăm să încerci din nou.';

  @override
  String get wrappedFailedToStartGeneration => 'Pornirea generării a eșuat. Te rugăm să încerci din nou.';

  @override
  String get wrappedStarting => 'Se pornește…';

  @override
  String get wrappedShare => 'Partajează';

  @override
  String get wrappedShareYourWrapped => 'Partajează Wrapped-ul tău';

  @override
  String get wrappedMy2025 => '2025-ul meu';

  @override
  String get wrappedRememberedByOmi => 'amintit de Omi';

  @override
  String get wrappedMostFunDay => 'Cea mai amuzantă';

  @override
  String get wrappedMostProductiveDay => 'Cea mai productivă';

  @override
  String get wrappedMostIntenseDay => 'Cea mai intensă';

  @override
  String get wrappedFunniestMoment => 'Cel mai amuzant';

  @override
  String get wrappedMostCringeMoment => 'Cel mai jenant';

  @override
  String get wrappedMinutesLabel => 'minute';

  @override
  String get wrappedConversationsLabel => 'conversații';

  @override
  String get wrappedDaysActiveLabel => 'zile active';

  @override
  String get wrappedTasksGenerated => 'sarcini generate';

  @override
  String get wrappedTasksCompleted => 'sarcini finalizate';

  @override
  String get wrappedTopFivePhrases => 'Top 5 expresii';

  @override
  String get wrappedAGreatDay => 'O zi grozavă';

  @override
  String get wrappedGettingItDone => 'A face treaba';

  @override
  String get wrappedAChallenge => 'O provocare';

  @override
  String get wrappedAHilariousMoment => 'Un moment amuzant';

  @override
  String get wrappedThatAwkwardMoment => 'Acel moment jenant';

  @override
  String get wrappedYouHadFunnyMoments => 'Ai avut momente amuzante anul acesta!';

  @override
  String get wrappedWeveAllBeenThere => 'Am fost cu toții acolo!';

  @override
  String get wrappedFriend => 'Prieten';

  @override
  String get wrappedYourBuddy => 'Prietenul tău!';

  @override
  String get wrappedNotMentioned => 'Nemenționat';

  @override
  String get wrappedTheHardPart => 'Partea grea';

  @override
  String get wrappedPersonalGrowth => 'Creștere personală';

  @override
  String get wrappedFunDay => 'Amuzant';

  @override
  String get wrappedProductiveDay => 'Productiv';

  @override
  String get wrappedIntenseDay => 'Intens';

  @override
  String get wrappedFunnyMomentTitle => 'Moment amuzant';

  @override
  String get wrappedCringeMomentTitle => 'Moment jenant';

  @override
  String get wrappedYouTalkedAboutBadge => 'Ai vorbit despre';

  @override
  String get wrappedCompletedLabel => 'Finalizat';

  @override
  String get wrappedMyBuddiesCard => 'Prietenii mei';

  @override
  String get wrappedBuddiesLabel => 'PRIETENI';

  @override
  String get wrappedObsessionsLabelUpper => 'OBSESII';

  @override
  String get wrappedStruggleLabelUpper => 'LUPTĂ';

  @override
  String get wrappedWinLabelUpper => 'VICTORIE';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP EXPRESII';

  @override
  String get wrappedYourHeader => 'Zilele tale';

  @override
  String get wrappedTopDaysHeader => 'de top';

  @override
  String get wrappedYourTopDaysBadge => 'Zilele tale de top';

  @override
  String get wrappedBestHeader => 'Cele mai bune';

  @override
  String get wrappedMomentsHeader => 'Momente';

  @override
  String get wrappedBestMomentsBadge => 'Cele mai bune momente';

  @override
  String get wrappedBiggestHeader => 'Cea mai mare';

  @override
  String get wrappedStruggleHeader => 'Luptă';

  @override
  String get wrappedWinHeader => 'Victorie';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Dar ai reușit 💪';

  @override
  String get wrappedYouDidItEmoji => 'Ai reușit! 🎉';

  @override
  String get wrappedHours => 'ore';

  @override
  String get wrappedActions => 'acțiuni';

  @override
  String get multipleSpeakersDetected => 'Au fost detectați mai mulți vorbitori';

  @override
  String get multipleSpeakersDescription =>
      'Se pare că în înregistrare sunt mai mulți vorbitori. Asigurați-vă că sunteți într-un loc liniștit și încercați din nou.';

  @override
  String get invalidRecordingDetected => 'Înregistrare invalidă detectată';

  @override
  String get notEnoughSpeechDescription =>
      'Nu a fost detectată suficientă vorbire. Vă rugăm să vorbiți mai mult și să încercați din nou.';

  @override
  String get speechDurationDescription => 'Asigurați-vă că vorbiți cel puțin 5 secunde și nu mai mult de 90.';

  @override
  String get connectionLostDescription =>
      'Conexiunea a fost întreruptă. Verificați conexiunea la internet și încercați din nou.';

  @override
  String get howToTakeGoodSample => 'Cum să faci o probă bună?';

  @override
  String get goodSampleInstructions =>
      '1. Asigurați-vă că sunteți într-un loc liniștit.\n2. Vorbiți clar și natural.\n3. Asigurați-vă că dispozitivul dvs. este în poziția sa naturală pe gât.\n\nOdată creat, îl puteți îmbunătăți oricând sau îl puteți face din nou.';

  @override
  String get noDeviceConnectedUseMic => 'Niciun dispozitiv conectat. Se va folosi microfonul telefonului.';

  @override
  String get doItAgain => 'Fă-o din nou';

  @override
  String get listenToSpeechProfile => 'Ascultă profilul meu vocal ➡️';

  @override
  String get recognizingOthers => 'Recunoașterea altora 👀';

  @override
  String get keepGoingGreat => 'Continuă, te descurci excelent';

  @override
  String get somethingWentWrongTryAgain => 'Ceva nu a funcționat! Vă rugăm să încercați din nou mai târziu.';

  @override
  String get uploadingVoiceProfile => 'Se încarcă profilul vocal….';

  @override
  String get memorizingYourVoice => 'Se memorează vocea ta…';

  @override
  String get personalizingExperience => 'Se personalizează experiența ta…';

  @override
  String get keepSpeakingUntil100 => 'Continuă să vorbești până ajungi la 100%.';

  @override
  String get greatJobAlmostThere => 'Treabă excelentă, ești aproape gata';

  @override
  String get soCloseJustLittleMore => 'Atât de aproape, doar puțin mai mult';

  @override
  String get notificationFrequency => 'Frecvența notificărilor';

  @override
  String get controlNotificationFrequency => 'Controlați cât de des Omi vă trimite notificări proactive.';

  @override
  String get yourScore => 'Scorul tău';

  @override
  String get dailyScoreBreakdown => 'Detalii scor zilnic';

  @override
  String get todaysScore => 'Scorul de azi';

  @override
  String get tasksCompleted => 'Sarcini finalizate';

  @override
  String get completionRate => 'Rata de finalizare';

  @override
  String get howItWorks => 'Cum funcționează';

  @override
  String get dailyScoreExplanation =>
      'Scorul tău zilnic se bazează pe finalizarea sarcinilor. Finalizează sarcinile pentru a-ți îmbunătăți scorul!';

  @override
  String get notificationFrequencyDescription =>
      'Controlează cât de des îți trimite Omi notificări proactive și mementouri.';

  @override
  String get sliderOff => 'Oprit';

  @override
  String get sliderMax => 'Max.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Rezumat generat pentru $date';
  }

  @override
  String get failedToGenerateSummary => 'Generarea rezumatului a eșuat. Asigură-te că ai conversații pentru acea zi.';

  @override
  String get recap => 'Recapitulare';

  @override
  String deleteQuoted(String name) {
    return 'Șterge \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Mută $count conversații în:';
  }

  @override
  String get noFolder => 'Fără dosar';

  @override
  String get removeFromAllFolders => 'Elimină din toate folderele';

  @override
  String get searchAppsPlaceholder => 'Caută în 1500+ aplicații';

  @override
  String get filters => 'Filtre';

  @override
  String get frequencyOff => 'Oprit';

  @override
  String get frequencyMinimal => 'Minim';

  @override
  String get frequencyLow => 'Scăzut';

  @override
  String get frequencyBalanced => 'Echilibrat';

  @override
  String get frequencyHigh => 'Ridicat';

  @override
  String get frequencyMaximum => 'Maxim';

  @override
  String get frequencyDescOff => 'Fără notificări proactive';

  @override
  String get frequencyDescMinimal => 'Doar lucruri urgente, cam 1–3 pe zi';

  @override
  String get frequencyDescLow => 'Doar lucruri importante, cam 3–5 pe zi';

  @override
  String get frequencyDescBalanced => 'Sugestii utile, cam 5–8 pe zi';

  @override
  String get frequencyDescHigh => 'Mai multe sugestii, cam 6–9 pe zi';

  @override
  String get frequencyDescMaximum => 'Orice legătură utilă, până la 9 pe zi';

  @override
  String get clearChatQuestion => 'Ștergi conversația?';

  @override
  String get syncingMessages => 'Sincronizare mesaje cu serverul…';

  @override
  String get chatAppsTitle => 'Aplicații de chat';

  @override
  String get selectApp => 'Selectează aplicația';

  @override
  String get noChatAppsEnabled =>
      'Nicio aplicație de chat activată.\nApasă pe \"Activează aplicații\" pentru a adăuga.';

  @override
  String get disable => 'Dezactivează';

  @override
  String get photoLibrary => 'Bibliotecă foto';

  @override
  String get chooseFile => 'Alege fișier';

  @override
  String get connectAiAssistantsToYourData => 'Conectează asistenții AI la datele tale';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Urmărește-ți obiectivele personale pe pagina principală';

  @override
  String get deleteRecording => 'Șterge înregistrarea';

  @override
  String get thisCannotBeUndone => 'Această acțiune nu poate fi anulată.';

  @override
  String get sdCard => 'SD Card';

  @override
  String get fromSd => 'De pe SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Se sincronizează';

  @override
  String get failedStatus => 'Eșuat';

  @override
  String etaLabel(String time) {
    return 'Timp estimat: $time';
  }

  @override
  String get phone => 'Telefon';

  @override
  String get cancelSync => 'Anulează sincronizarea';

  @override
  String get cancelSyncMessage => 'Datele deja descărcate vor fi salvate. Poți relua mai târziu.';

  @override
  String get syncCancelled => 'Sincronizare anulată';

  @override
  String get deleteProcessedFiles => 'Șterge fișierele procesate';

  @override
  String get processedFilesDeleted => 'Fișierele procesate au fost șterse';

  @override
  String get deviceNotResponding => 'Dispozitivul nu a răspuns. Te rugăm să încerci din nou.';

  @override
  String get sdCardProcessing => 'Procesare card SD';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Se procesează $count înregistrare(i). Fișierele vor fi eliminate de pe cardul SD după.';
  }

  @override
  String get process => 'Procesează';

  @override
  String get processingFailed => 'Procesare eșuată';

  @override
  String get downloadingFromSdCard => 'Se descarcă de pe cardul SD';

  @override
  String conversationsCreated(int count) {
    return '$count conversații create';
  }

  @override
  String get internetRequired => 'Este necesară conexiune la internet';

  @override
  String get processAudio => 'Procesează audio';

  @override
  String get start => 'Pornire';

  @override
  String get noRecordings => 'Nicio înregistrare';

  @override
  String get audioFromOmiWillAppearHere => 'Audio de la Omi va apărea aici';

  @override
  String get deleteProcessed => 'Șterge procesate';

  @override
  String get tryDifferentFilter => 'Încearcă un filtru diferit';

  @override
  String get recordings => 'Înregistrări';

  @override
  String get enableRemindersAccess => 'Activați accesul la Memento-uri în Setări pentru a utiliza Memento-urile Apple';

  @override
  String todayAtTime(String time) {
    return 'Astăzi la $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Ieri la $time';
  }

  @override
  String get lessThanAMinute => 'Mai puțin de un minut';

  @override
  String estimatedMinutes(int count) {
    return '~$count minut(e)';
  }

  @override
  String estimatedHours(int count) {
    return '~$count oră/ore';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Estimat: $time rămas';
  }

  @override
  String get summarizingConversation => 'Se rezumă conversația…\nAceasta poate dura câteva secunde';

  @override
  String get resummarizingConversation => 'Se rezumă din nou conversația…\nAceasta poate dura câteva secunde';

  @override
  String get nothingInterestingRetry => 'Nu s-a găsit nimic interesant,\nvrei să încerci din nou?';

  @override
  String get noSummaryForConversation => 'Nu există rezumat disponibil\npentru această conversație.';

  @override
  String get unknownLocation => 'Locație necunoscută';

  @override
  String get couldNotLoadMap => 'Nu s-a putut încărca harta';

  @override
  String get triggerConversationIntegration => 'Declanșează integrarea creării conversației';

  @override
  String get webhookUrlNotSet => 'URL-ul webhook nu este setat';

  @override
  String get setWebhookUrlInSettings =>
      'Te rugăm să setezi URL-ul webhook în setările pentru dezvoltatori pentru a folosi această funcție.';

  @override
  String get sendWebUrl => 'Trimite URL web';

  @override
  String get sendTranscript => 'Trimite transcrierea';

  @override
  String get sendSummary => 'Trimite rezumatul';

  @override
  String get debugModeDetected => 'Mod depanare detectat';

  @override
  String get performanceReduced => 'Performanța poate fi redusă';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Se închide automat în $seconds secunde';
  }

  @override
  String get modelRequired => 'Model necesar';

  @override
  String get downloadWhisperModel => 'Descărcați un model whisper pentru a utiliza transcrierea pe dispozitiv';

  @override
  String get deviceNotCompatible => 'Dispozitivul dvs. nu este compatibil cu transcrierea pe dispozitiv';

  @override
  String get deviceRequirements => 'Dispozitivul dvs. nu îndeplinește cerințele pentru transcriere pe dispozitiv.';

  @override
  String get willLikelyCrash => 'Activarea va cauza probabil blocarea sau înghețarea aplicației.';

  @override
  String get transcriptionSlowerLessAccurate => 'Transcrierea va fi semnificativ mai lentă și mai puțin precisă.';

  @override
  String get proceedAnyway => 'Continuă oricum';

  @override
  String get olderDeviceDetected => 'Dispozitiv mai vechi detectat';

  @override
  String get onDeviceSlower => 'Transcrierea pe dispozitiv poate fi mai lentă pe acest dispozitiv.';

  @override
  String get batteryUsageHigher => 'Consumul de baterie va fi mai mare decât transcrierea în cloud.';

  @override
  String get considerOmiCloud => 'Luați în considerare utilizarea Omi Cloud pentru performanță mai bună.';

  @override
  String get highResourceUsage => 'Utilizare ridicată a resurselor';

  @override
  String get onDeviceIntensive => 'Transcrierea pe dispozitiv necesită resurse intensive de calcul.';

  @override
  String get batteryDrainIncrease => 'Consumul bateriei va crește semnificativ.';

  @override
  String get deviceMayWarmUp => 'Dispozitivul se poate încălzi în timpul utilizării prelungite.';

  @override
  String get speedAccuracyLower => 'Viteza și precizia pot fi mai mici decât modelele Cloud.';

  @override
  String get cloudProvider => 'Furnizor cloud';

  @override
  String get viewUsage => 'Vizualizați utilizarea';

  @override
  String get localProcessingInfo =>
      'Audio este procesat local. Funcționează offline, mai privat, dar consumă mai multă baterie.';

  @override
  String get model => 'Model';

  @override
  String get performanceWarning => 'Avertisment de performanță';

  @override
  String get largeModelWarning =>
      'Acest model este mare și poate bloca aplicația sau poate rula foarte lent pe dispozitive mobile.\n\n\"small\" sau \"base\" este recomandat.';

  @override
  String get usingNativeIosSpeech => 'Utilizarea recunoașterii vocale native iOS';

  @override
  String get noModelDownloadRequired =>
      'Se va utiliza motorul de vorbire nativ al dispozitivului. Nu este necesară descărcarea unui model.';

  @override
  String get modelReady => 'Model pregătit';

  @override
  String get redownload => 'Descarcă din nou';

  @override
  String get doNotCloseApp => 'Vă rugăm să nu închideți aplicația.';

  @override
  String get downloading => 'Se descarcă…';

  @override
  String get downloadModel => 'Descărcare model';

  @override
  String estimatedSize(String size) {
    return 'Dimensiune estimată: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Spațiu disponibil: $space';
  }

  @override
  String get notEnoughSpace => 'Avertisment: Spațiu insuficient!';

  @override
  String get download => 'Descărcare';

  @override
  String downloadError(String error) {
    return 'Eroare de descărcare: $error';
  }

  @override
  String get cancelled => 'Anulat';

  @override
  String get deviceNotCompatibleTitle => 'Dispozitiv incompatibil';

  @override
  String get deviceNotMeetRequirements =>
      'Dispozitivul dvs. nu îndeplinește cerințele pentru transcrierea pe dispozitiv.';

  @override
  String get transcriptionSlowerOnDevice => 'Transcrierea pe dispozitiv poate fi mai lentă pe acest dispozitiv.';

  @override
  String get computationallyIntensive => 'Transcrierea pe dispozitiv este intensivă din punct de vedere computațional.';

  @override
  String get batteryDrainSignificantly => 'Descărcarea bateriei va crește semnificativ.';

  @override
  String get audioProcessedLocally =>
      'Audio este procesat local. Funcționează offline, mai privat, dar consumă mai multă baterie.';

  @override
  String get languageLabel => 'Limbă';

  @override
  String get modelLabel => 'Model';

  @override
  String get modelTooLargeWarning =>
      'Acest model este mare și poate cauza blocarea aplicației sau rulare foarte lentă pe dispozitivele mobile.\n\nsmall sau base este recomandat.';

  @override
  String get nativeEngineNoDownload =>
      'Motorul vocal nativ al dispozitivului va fi folosit. Nu este necesară descărcarea modelului.';

  @override
  String modelReadyWithName(String model) {
    return 'Model pregătit ($model)';
  }

  @override
  String get reDownload => 'Descarcă din nou';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Se descarcă $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Se pregătește $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Eroare de descărcare: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Dimensiune estimată: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Spațiu disponibil: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Transcrierea live Omi este creată pentru conversații în timp real și arată cine ce a spus.';

  @override
  String get reset => 'Resetează';

  @override
  String get useTemplateFrom => 'Folosește șablon de la';

  @override
  String get selectProviderTemplate => 'Selectați un șablon de furnizor…';

  @override
  String get quicklyPopulateResponse => 'Completați rapid cu formatul de răspuns al furnizorului cunoscut';

  @override
  String get quicklyPopulateRequest => 'Completați rapid cu formatul de cerere al furnizorului cunoscut';

  @override
  String get invalidJsonError => 'JSON invalid';

  @override
  String downloadModelWithName(String model) {
    return 'Descarcă model ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Model: $model';
  }

  @override
  String get device => 'Dispozitiv';

  @override
  String get chatAssistantsTitle => 'Asistenți de chat';

  @override
  String get permissionReadConversations => 'Citește conversații';

  @override
  String get permissionReadMemories => 'Citește amintiri';

  @override
  String get permissionReadTasks => 'Citește sarcini';

  @override
  String get permissionCreateConversations => 'Creează conversații';

  @override
  String get permissionCreateMemories => 'Creează amintiri';

  @override
  String get permissionTypeAccess => 'Acces';

  @override
  String get permissionTypeCreate => 'Creare';

  @override
  String get permissionTypeTrigger => 'Declanșator';

  @override
  String get permissionDescReadConversations => 'Această aplicație poate accesa conversațiile tale.';

  @override
  String get permissionDescReadMemories => 'Această aplicație poate accesa amintirile tale.';

  @override
  String get permissionDescReadTasks => 'Această aplicație poate accesa sarcinile tale.';

  @override
  String get permissionDescCreateConversations => 'Această aplicație poate crea conversații noi.';

  @override
  String get permissionDescCreateMemories => 'Această aplicație poate crea amintiri noi.';

  @override
  String get realtimeListening => 'Ascultare în timp real';

  @override
  String get setupCompleted => 'Finalizat';

  @override
  String get pleaseSelectRating => 'Te rugăm să selectezi o evaluare';

  @override
  String get writeReviewOptional => 'Scrie o recenzie (opțional)';

  @override
  String get setupQuestionsIntro => 'Răspunde la câteva întrebări pentru a-ți personaliza experiența';

  @override
  String get setupQuestionProfession => '1. Cu ce te ocupi?';

  @override
  String get setupQuestionUsage => '2. Unde plănuiești să folosești Omi?';

  @override
  String get setupQuestionAge => '3. Care este categoria ta de vârstă?';

  @override
  String get setupAnswerAllQuestions => 'Nu ai răspuns la toate întrebările încă! 🥺';

  @override
  String get setupSkipHelp => 'Sari peste, nu vreau să ajut :C';

  @override
  String get professionEntrepreneur => 'Antreprenor';

  @override
  String get professionSoftwareEngineer => 'Inginer software';

  @override
  String get professionProductManager => 'Manager de produs';

  @override
  String get professionExecutive => 'Executiv';

  @override
  String get professionSales => 'Vânzări';

  @override
  String get professionStudent => 'Student';

  @override
  String get usageAtWork => 'La muncă';

  @override
  String get usageIrlEvents => 'Evenimente IRL';

  @override
  String get usageOnline => 'Online';

  @override
  String get usageSocialSettings => 'În contexte sociale';

  @override
  String get usageEverywhere => 'Peste tot';

  @override
  String get customBackendUrlTitle => 'URL server personalizat';

  @override
  String get backendUrlLabel => 'URL server';

  @override
  String get saveUrlButton => 'Salvează URL';

  @override
  String get enterBackendUrlError => 'Introduceți URL-ul serverului';

  @override
  String get urlMustEndWithSlashError => 'URL-ul trebuie să se termine cu \"/\"';

  @override
  String get invalidUrlError => 'Introduceți un URL valid';

  @override
  String get backendUrlSavedSuccess => 'URL-ul serverului a fost salvat!';

  @override
  String get signInTitle => 'Autentificare';

  @override
  String get signInButton => 'Autentificare';

  @override
  String get enterEmailError => 'Introduceți adresa de e-mail';

  @override
  String get invalidEmailError => 'Introduceți o adresă de e-mail validă';

  @override
  String get enterPasswordError => 'Introduceți parola';

  @override
  String get passwordMinLengthError => 'Parola trebuie să aibă cel puțin 8 caractere';

  @override
  String get signInSuccess => 'Autentificare reușită!';

  @override
  String get alreadyHaveAccountLogin => 'Aveți deja un cont? Conectați-vă';

  @override
  String get emailLabel => 'E-mail';

  @override
  String get passwordLabel => 'Parolă';

  @override
  String get createAccountTitle => 'Creează cont';

  @override
  String get nameLabel => 'Nume';

  @override
  String get repeatPasswordLabel => 'Repetă parola';

  @override
  String get signUpButton => 'Înregistrare';

  @override
  String get enterNameError => 'Introduceți numele dvs.';

  @override
  String get passwordsDoNotMatch => 'Parolele nu se potrivesc';

  @override
  String get signUpSuccess => 'Înregistrare reușită!';

  @override
  String get loadingKnowledgeGraph => 'Se încarcă graficul cunoștințelor…';

  @override
  String get noKnowledgeGraphYet => 'Niciun grafic de cunoștințe încă';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Se construiește graficul cunoștințelor din amintiri…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Graficul cunoștințelor va fi construit automat când creați amintiri noi.';

  @override
  String get buildGraphButton => 'Construiește grafic';

  @override
  String get checkOutMyMemoryGraph => 'Vezi graficul meu de memorie!';

  @override
  String get getButton => 'Obține';

  @override
  String openingApp(String appName) {
    return 'Se deschide $appName…';
  }

  @override
  String get writeSomething => 'Scrie ceva';

  @override
  String get submitReply => 'Trimite răspuns';

  @override
  String get editYourReply => 'Editează răspunsul';

  @override
  String get replyToReview => 'Răspunde la recenzie';

  @override
  String get rateAndReviewThisApp => 'Evaluează și recenzează această aplicație';

  @override
  String get noChangesInReview => 'Nu există modificări în recenzie de actualizat.';

  @override
  String get cantRateWithoutInternet => 'Nu puteți evalua aplicația fără conexiune la internet.';

  @override
  String get appAnalytics => 'Analiză aplicație';

  @override
  String get learnMoreLink => 'află mai multe';

  @override
  String get moneyEarned => 'Bani câștigați';

  @override
  String get writeYourReply => 'Scrie răspunsul tău…';

  @override
  String get replySentSuccessfully => 'Răspuns trimis cu succes';

  @override
  String failedToSendReply(String error) {
    return 'Trimiterea răspunsului a eșuat: $error';
  }

  @override
  String get send => 'Trimite';

  @override
  String starFilter(int count) {
    return '$count stele';
  }

  @override
  String get noReviewsFound => 'Nu s-au găsit recenzii';

  @override
  String get editReply => 'Editează răspunsul';

  @override
  String get reply => 'Răspuns';

  @override
  String starFilterLabel(int count) {
    return '$count stea';
  }

  @override
  String get sharePublicLink => 'Partajează link public';

  @override
  String get connectedKnowledgeData => 'Date de cunoștințe conectate';

  @override
  String get enterName => 'Introdu numele';

  @override
  String get goal => 'OBIECTIV';

  @override
  String get tapToTrackThisGoal => 'Atingeți pentru a urmări acest obiectiv';

  @override
  String get tapToSetAGoal => 'Atingeți pentru a stabili un obiectiv';

  @override
  String get processedConversations => 'Conversații procesate';

  @override
  String get updatedConversations => 'Conversații actualizate';

  @override
  String get newConversations => 'Conversații noi';

  @override
  String get summaryTemplate => 'Șablon de rezumat';

  @override
  String get suggestedTemplates => 'Șabloane sugerate';

  @override
  String get otherTemplates => 'Alte șabloane';

  @override
  String get availableTemplates => 'Șabloane disponibile';

  @override
  String get getCreative => 'Fii creativ';

  @override
  String get defaultLabel => 'Implicit';

  @override
  String get lastUsedLabel => 'Ultima utilizare';

  @override
  String get setDefaultApp => 'Setează aplicația implicită';

  @override
  String setDefaultAppContent(String appName) {
    return 'Setați $appName ca aplicație implicită de rezumat?\n\nAceastă aplicație va fi utilizată automat pentru toate rezumatele conversațiilor viitoare.';
  }

  @override
  String get setDefaultButton => 'Setează implicit';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName setată ca aplicație implicită de rezumat';
  }

  @override
  String get createCustomTemplate => 'Creează șablon personalizat';

  @override
  String get allTemplates => 'Toate șabloanele';

  @override
  String failedToInstallApp(String appName) {
    return 'Instalarea $appName a eșuat. Vă rugăm să încercați din nou.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Eroare la instalarea $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Etichetează vorbitorul $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'O persoană cu acest nume există deja.';

  @override
  String get selectYouFromList => 'Pentru a te eticheta, te rugăm să selectezi \"Tu\" din listă.';

  @override
  String get enterPersonsName => 'Introdu numele persoanei';

  @override
  String get addPerson => 'Adaugă persoană';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Etichetează alte segmente de la acest vorbitor ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Etichetează alte segmente';

  @override
  String get managePeople => 'Gestionează persoanele';

  @override
  String get shareViaSms => 'Partajare prin SMS';

  @override
  String get selectContactsToShareSummary => 'Selectați contacte pentru a partaja rezumatul conversației';

  @override
  String get searchContactsHint => 'Căutați contacte';

  @override
  String contactsSelectedCount(int count) {
    return '$count selectate';
  }

  @override
  String get clearAllSelection => 'Șterge tot';

  @override
  String get selectContactsToShare => 'Selectați contacte pentru partajare';

  @override
  String shareWithContactCount(int count) {
    return 'Partajare cu $count contact';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Partajare cu $count contacte';
  }

  @override
  String get contactsPermissionRequired => 'Permisiunea pentru contacte este necesară';

  @override
  String get contactsPermissionRequiredForSms => 'Permisiunea pentru contacte este necesară pentru partajare prin SMS';

  @override
  String get grantContactsPermissionForSms =>
      'Vă rugăm să acordați permisiunea pentru contacte pentru a partaja prin SMS';

  @override
  String get noContactsWithPhoneNumbers => 'Nu s-au găsit contacte cu numere de telefon';

  @override
  String get noContactsMatchSearch => 'Niciun contact nu corespunde căutării';

  @override
  String get failedToLoadContacts => 'Nu s-au putut încărca contactele';

  @override
  String get failedToPrepareConversationForSharing =>
      'Nu s-a putut pregăti conversația pentru partajare. Vă rugăm să încercați din nou.';

  @override
  String get couldNotOpenSmsApp => 'Nu s-a putut deschide aplicația SMS. Vă rugăm să încercați din nou.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Iată despre ce tocmai am discutat: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item copiat în clipboard';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Se conectează la $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Conectează la $deviceName';
  }

  @override
  String get recordingDetails => 'Detalii înregistrare';

  @override
  String get storageLocationSdCard => 'Card SD';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Telefon';

  @override
  String get storageLocationPhoneMemory => 'Telefon (Memorie)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Stocat pe $deviceName';
  }

  @override
  String get transferring => 'Se transferă…';

  @override
  String get transferRequired => 'Transfer necesar';

  @override
  String get downloadingAudioFromSdCard => 'Se descarcă audio de pe cardul SD al dispozitivului';

  @override
  String get transferRequiredDescription =>
      'Această înregistrare este stocată pe cardul SD al dispozitivului. Transferați-o pe telefon pentru a o reda sau partaja.';

  @override
  String get cancelTransfer => 'Anulează transferul';

  @override
  String get transferToPhone => 'Transferă pe telefon';

  @override
  String get privateAndSecureOnDevice => 'Salvat pe acest telefon';

  @override
  String get recordingInfo => 'Informații înregistrare';

  @override
  String get transferInProgress => 'Transfer în curs…';

  @override
  String get shareRecording => 'Partajează înregistrarea';

  @override
  String get deleteRecordingConfirmation => 'Această acțiune nu poate fi anulată.';

  @override
  String get recordingIdLabel => 'ID înregistrare';

  @override
  String get dateTimeLabel => 'Dată și oră';

  @override
  String get durationLabel => 'Durată';

  @override
  String get audioFormatLabel => 'Format audio';

  @override
  String get storageLocationLabel => 'Locația de stocare';

  @override
  String get estimatedSizeLabel => 'Dimensiune estimată';

  @override
  String get deviceModelLabel => 'Model dispozitiv';

  @override
  String get deviceIdLabel => 'ID dispozitiv';

  @override
  String get statusLabel => 'Stare';

  @override
  String get statusProcessed => 'Procesat';

  @override
  String get statusUnprocessed => 'Neprocesat';

  @override
  String get transferCompleteMessage => 'Transfer complet! Acum poți reda această înregistrare.';

  @override
  String transferFailedMessage(String error) {
    return 'Transfer eșuat: $error';
  }

  @override
  String get transferCancelled => 'Transfer anulat';

  @override
  String get bluetoothSyncEnabled => 'Sincronizare Bluetooth activată';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s prin BLE';

  @override
  String get bluetoothMethodDescription =>
      'Folosește conexiunea Bluetooth Low Energy standard. Mai lent, dar nu afectează conexiunea WiFi.';

  @override
  String get selected => 'Selectat';

  @override
  String get selectOption => 'Selectează';

  @override
  String get lowBatteryAlertTitle => 'Alertă baterie descărcată';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Bateria ta este la $level%. E timpul să reîncărcați! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi este complet încărcat';

  @override
  String get batteryFullyChargedBody => 'Dispozitivul tău Omi este complet încărcat. Îl poți decupla acum!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Dispozitivul Omi a fost deconectat';

  @override
  String get deviceDisconnectedNotificationBody => 'Vă rugăm să vă reconectați pentru a continua să utilizați Omi.';

  @override
  String get firmwareUpdateAvailable => 'Actualizare firmware disponibilă';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'O nouă actualizare de firmware ($version) este disponibilă pentru dispozitivul Omi. Doriți să actualizați acum?';
  }

  @override
  String get later => 'Mai târziu';

  @override
  String get appDeletedSuccessfully => 'Aplicația a fost ștearsă cu succes';

  @override
  String get appDeleteFailed => 'Nu s-a putut șterge aplicația. Vă rugăm să încercați din nou mai târziu.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Vizibilitatea aplicației a fost schimbată cu succes. Poate dura câteva minute până se reflectă.';

  @override
  String get errorActivatingAppIntegration =>
      'Eroare la activarea aplicației. Dacă este o aplicație de integrare, asigurați-vă că configurarea este completă.';

  @override
  String get errorUpdatingAppStatus => 'A apărut o eroare la actualizarea stării aplicației.';

  @override
  String get calculatingETA => 'Se calculează…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Aproximativ $minutes minute rămase';
  }

  @override
  String get aboutAMinuteRemaining => 'Aproximativ un minut rămas';

  @override
  String get almostDone => 'Aproape gata…';

  @override
  String get omiSays => 'Omi spune';

  @override
  String get analyzingYourData => 'Se analizează datele tale…';

  @override
  String migratingToProtection(String level) {
    return 'Se migrează la protecție $level…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Nu sunt date de migrat. Se finalizează…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Se migrează $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Toate obiectele au fost migrate. Se finalizează…';

  @override
  String get migrationErrorOccurred => 'A apărut o eroare în timpul migrării. Te rugăm să încerci din nou.';

  @override
  String get migrationComplete => 'Migrare completă!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Datele tale sunt acum protejate cu noile setări $level.';
  }

  @override
  String get chatsLowercase => 'conversații';

  @override
  String get dataLowercase => 'date';

  @override
  String get fallNotificationTitle => 'Aoleu';

  @override
  String get fallNotificationBody => 'Ai căzut?';

  @override
  String get importantConversationTitle => 'Conversație importantă';

  @override
  String get importantConversationBody => 'Tocmai ai avut o conversație importantă. Atinge pentru a partaja rezumatul.';

  @override
  String get templateName => 'Nume șablon';

  @override
  String get templateNameHint => 'ex. Extractor sarcini întâlnire';

  @override
  String get nameMustBeAtLeast3Characters => 'Numele trebuie să aibă cel puțin 3 caractere';

  @override
  String get conversationPromptHint =>
      'ex., Extrageți sarcini, decizii luate și concluzii cheie din conversația furnizată.';

  @override
  String get pleaseEnterAppPrompt => 'Vă rugăm să introduceți un prompt pentru aplicația dvs.';

  @override
  String get promptMustBeAtLeast10Characters => 'Promptul trebuie să aibă cel puțin 10 caractere';

  @override
  String get anyoneCanDiscoverTemplate => 'Oricine poate descoperi șablonul dvs.';

  @override
  String get onlyYouCanUseTemplate => 'Doar dvs. puteți folosi acest șablon';

  @override
  String get generatingDescription => 'Se generează descrierea…';

  @override
  String get creatingAppIcon => 'Se creează pictograma aplicației…';

  @override
  String get installingApp => 'Se instalează aplicația…';

  @override
  String get appCreatedAndInstalled => 'Aplicație creată și instalată!';

  @override
  String get appCreatedSuccessfully => 'Aplicație creată cu succes!';

  @override
  String get failedToCreateApp => 'Nu s-a putut crea aplicația. Vă rugăm să încercați din nou.';

  @override
  String get addAppSelectCoreCapability => 'Selectați încă o capacitate de bază pentru aplicația dvs.';

  @override
  String get addAppSelectPaymentPlan => 'Selectați un plan de plată și introduceți un preț pentru aplicație';

  @override
  String get addAppSelectCapability => 'Selectați cel puțin o capacitate pentru aplicația dvs.';

  @override
  String get addAppSelectLogo => 'Selectați un logo pentru aplicația dvs.';

  @override
  String get addAppEnterChatPrompt => 'Introduceți un prompt de chat pentru aplicația dvs.';

  @override
  String get addAppEnterConversationPrompt => 'Introduceți un prompt de conversație pentru aplicația dvs.';

  @override
  String get addAppSelectTriggerEvent => 'Selectați un eveniment declanșator pentru aplicația dvs.';

  @override
  String get addAppEnterWebhookUrl => 'Introduceți un URL webhook pentru aplicația dvs.';

  @override
  String get addAppSelectCategory => 'Selectați o categorie pentru aplicația dvs.';

  @override
  String get addAppFillRequiredFields => 'Completați corect toate câmpurile obligatorii';

  @override
  String get addAppUpdatedSuccess => 'Aplicație actualizată cu succes 🚀';

  @override
  String get addAppUpdateFailed => 'Actualizare eșuată. Încercați mai târziu';

  @override
  String get addAppSubmittedSuccess => 'Aplicație trimisă cu succes 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Eroare la deschiderea selectorului de fișiere: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Eroare la selectarea imaginii: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Permisiune foto refuzată. Permiteți accesul la fotografii';

  @override
  String get addAppErrorSelectingImageRetry => 'Eroare la selectarea imaginii. Încercați din nou.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Eroare la selectarea miniaturii: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Eroare la selectarea miniaturii. Încercați din nou.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Alte capacități nu pot fi selectate cu Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona nu poate fi selectată cu alte capacități';

  @override
  String get paymentFailedToFetchCountries => 'Nu s-au putut obține țările acceptate. Încercați mai târziu.';

  @override
  String get paymentFailedToSetDefault => 'Nu s-a putut seta metoda de plată implicită. Încercați mai târziu.';

  @override
  String get paymentFailedToSavePaypal => 'Nu s-au putut salva detaliile PayPal. Încercați mai târziu.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Activ';

  @override
  String get paymentStatusConnected => 'Conectat';

  @override
  String get paymentStatusNotConnected => 'Neconectat';

  @override
  String get paymentAppCost => 'Cost aplicație';

  @override
  String get paymentEnterValidAmount => 'Introduceți o sumă validă';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Introduceți o sumă mai mare de 0';

  @override
  String get paymentPlan => 'Plan de plată';

  @override
  String get paymentNoneSelected => 'Nimic selectat';

  @override
  String get aiGenPleaseEnterDescription => 'Vă rugăm să introduceți o descriere pentru aplicația dvs.';

  @override
  String get aiGenCreatingAppIcon => 'Se creează pictograma aplicației…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'A apărut o eroare: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Aplicația a fost creată cu succes!';

  @override
  String get aiGenFailedToCreateApp => 'Nu s-a putut crea aplicația';

  @override
  String get aiGenErrorWhileCreatingApp => 'A apărut o eroare la crearea aplicației';

  @override
  String get aiGenFailedToGenerateApp => 'Nu s-a putut genera aplicația. Vă rugăm să încercați din nou.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Nu s-a putut regenera pictograma';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Vă rugăm să generați mai întâi o aplicație';

  @override
  String get nextButton => 'Următorul';

  @override
  String get connectOmiDevice => 'Conectare dispozitiv Omi';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Treci de la Planul Nelimitat la $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Upgrade programat! Planul tău lunar continuă până la sfârșitul perioadei de facturare, apoi trece automat la anual.';

  @override
  String get couldNotSchedulePlanChange => 'Nu s-a putut programa schimbarea planului. Te rugăm să încerci din nou.';

  @override
  String get subscriptionReactivatedDefault =>
      'Abonamentul tău a fost reactivat! Fără taxă acum - vei fi facturat la sfârșitul perioadei curente.';

  @override
  String get subscriptionSuccessfulCharged => 'Abonament reușit! Ai fost taxat pentru noua perioadă de facturare.';

  @override
  String get couldNotProcessSubscription => 'Nu s-a putut procesa abonamentul. Te rugăm să încerci din nou.';

  @override
  String get couldNotLaunchUpgradePage => 'Nu s-a putut deschide pagina de upgrade. Te rugăm să încerci din nou.';

  @override
  String get transcriptionJsonPlaceholder => 'Inserați configurația JSON aici…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0,00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Eroare la deschiderea selectorului de fișiere: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Eroare: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Conversații îmbinate cu succes';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count conversații au fost îmbinate cu succes';
  }

  @override
  String get actionItemReminderTitle => 'Memento Omi';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName deconectat';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Vă rugăm să vă reconectați pentru a continua să utilizați $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Conectare';

  @override
  String get onboardingYourName => 'Numele tău';

  @override
  String get onboardingLanguage => 'Limbă';

  @override
  String get onboardingPermissions => 'Permisiuni';

  @override
  String get onboardingComplete => 'Finalizat';

  @override
  String get onboardingWelcomeToOmi => 'Bine ai venit la Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Spune-ne despre tine';

  @override
  String get onboardingYoureAllSet => 'Ești pregătit';

  @override
  String get searchTranscriptOrSummary => 'Căutare în transcriere sau rezumat';

  @override
  String get appNotAvailable => 'Ups! Se pare că aplicația pe care o cauți nu este disponibilă.';

  @override
  String get failedToConnectTodoist => 'Conectarea la Todoist a eșuat';

  @override
  String get failedToConnectAsana => 'Conectarea la Asana a eșuat';

  @override
  String get failedToConnectGoogleTasks => 'Conectarea la Google Tasks a eșuat';

  @override
  String get failedToConnectClickUp => 'Conectarea la ClickUp a eșuat';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Conectarea la $serviceName a eșuat: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Conectat cu succes la Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Conectarea la Todoist a eșuat. Te rugăm să încerci din nou.';

  @override
  String get successfullyConnectedAsana => 'Conectat cu succes la Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Conectarea la Asana a eșuat. Te rugăm să încerci din nou.';

  @override
  String get successfullyConnectedGoogleTasks => 'Conectat cu succes la Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Conectarea la Google Tasks a eșuat. Te rugăm să încerci din nou.';

  @override
  String get successfullyConnectedClickUp => 'Conectat cu succes la ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Conectarea la ClickUp a eșuat. Te rugăm să încerci din nou.';

  @override
  String get successfullyConnectedNotion => 'Conectat cu succes la Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Actualizarea stării conexiunii Notion a eșuat.';

  @override
  String get successfullyConnectedGoogle => 'Conectat cu succes la Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Actualizarea stării conexiunii Google a eșuat.';

  @override
  String get successfullyConnectedWhoop => 'Conectat cu succes la Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Actualizarea stării conexiunii Whoop a eșuat.';

  @override
  String get successfullyConnectedGitHub => 'Conectat cu succes la GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Actualizarea stării conexiunii GitHub a eșuat.';

  @override
  String get authFailedToSignInWithGoogle => 'Autentificarea cu Google a eșuat, vă rugăm încercați din nou.';

  @override
  String get authenticationFailed => 'Autentificarea a eșuat. Vă rugăm încercați din nou.';

  @override
  String get authFailedToSignInWithApple => 'Autentificarea cu Apple a eșuat, vă rugăm încercați din nou.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Conectarea cu Apple nu a reușit. Încearcă din nou sau continuă cu Google.';

  @override
  String get authFailedToRetrieveToken => 'Nu s-a putut obține tokenul Firebase, vă rugăm încercați din nou.';

  @override
  String get authUnexpectedErrorFirebase =>
      'Eroare neașteptată la autentificare, eroare Firebase, vă rugăm încercați din nou.';

  @override
  String get authUnexpectedError => 'Eroare neașteptată la autentificare, vă rugăm încercați din nou';

  @override
  String get accountSignInMethods => 'Metode de conectare';

  @override
  String get accountAddSignInMethod => 'Adaugă o metodă de conectare';

  @override
  String get accountAddSignInMethodDetails =>
      'Adaugă o modalitate de conectare la acest cont Omi. Planul, înregistrările și integrările tale rămân în acest cont.';

  @override
  String get accountSignInConflictTitle => 'Această metodă de conectare aparține altui cont';

  @override
  String get accountSignInConflictDetails =>
      'Ești încă în acest cont. Fiecare cont Omi își păstrează propriul plan, propriile înregistrări și integrări.';

  @override
  String get accountSignInMethodAdded => 'Metoda de conectare a fost adăugată';

  @override
  String get authFailedToLinkGoogle => 'Nu s-a putut conecta cu Google, vă rugăm încercați din nou.';

  @override
  String get authFailedToLinkApple => 'Nu s-a putut conecta cu Apple, vă rugăm încercați din nou.';

  @override
  String get onboardingBluetoothRequired => 'Este necesară permisiunea Bluetooth pentru a vă conecta la dispozitiv.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Permisiunea Bluetooth a fost refuzată. Acordați permisiunea în Preferințe Sistem.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Starea permisiunii Bluetooth: $status. Verificați Preferințele Sistem.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Nu s-a putut verifica permisiunea Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Permisiunea pentru notificări a fost refuzată. Acordați permisiunea în Preferințe Sistem.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Permisiunea pentru notificări a fost refuzată. Acordați permisiunea în Preferințe Sistem > Notificări.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Starea permisiunii pentru notificări: $status. Verificați Preferințele Sistem.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Nu s-a putut verifica permisiunea pentru notificări: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Acordați permisiunea pentru locație în Setări > Confidențialitate și securitate > Servicii de localizare';

  @override
  String get onboardingMicrophoneRequired => 'Este necesară permisiunea pentru microfon pentru înregistrare.';

  @override
  String get onboardingMicrophoneDenied =>
      'Permisiunea pentru microfon a fost refuzată. Acordați permisiunea în Preferințe Sistem > Confidențialitate și securitate > Microfon.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Starea permisiunii pentru microfon: $status. Verificați Preferințele Sistem.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Nu s-a putut verifica permisiunea pentru microfon: $error';
  }

  @override
  String get onboardingScreenCaptureRequired =>
      'Este necesară permisiunea de captură a ecranului pentru înregistrarea audio a sistemului.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Permisiunea de captură a ecranului a fost refuzată. Acordați permisiunea în Preferințe Sistem > Confidențialitate și securitate > Înregistrare ecran.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Starea permisiunii de captură a ecranului: $status. Verificați Preferințele Sistem.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Nu s-a putut verifica permisiunea de captură a ecranului: $error';
  }

  @override
  String get onboardingAccessibilityRequired =>
      'Este necesară permisiunea de accesibilitate pentru detectarea întâlnirilor din browser.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Starea permisiunii de accesibilitate: $status. Verificați Preferințele Sistem.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Nu s-a putut verifica permisiunea de accesibilitate: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Captura camerei nu este disponibilă pe această platformă';

  @override
  String get msgCameraPermissionDenied => 'Permisiunea camerei refuzată. Vă rugăm să permiteți accesul la cameră';

  @override
  String msgCameraAccessError(String error) {
    return 'Eroare la accesarea camerei: $error';
  }

  @override
  String get msgPhotoError => 'Eroare la realizarea fotografiei. Vă rugăm să încercați din nou.';

  @override
  String get msgMaxImagesLimit => 'Puteți selecta doar până la 4 imagini';

  @override
  String msgFilePickerError(String error) {
    return 'Eroare la deschiderea selectorului de fișiere: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Eroare la selectarea imaginilor: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Permisiunea pentru fotografii refuzată. Vă rugăm să permiteți accesul la fotografii pentru a selecta imagini';

  @override
  String get msgSelectImagesGenericError => 'Eroare la selectarea imaginilor. Vă rugăm să încercați din nou.';

  @override
  String get msgMaxFilesLimit => 'Puteți selecta doar până la 4 fișiere';

  @override
  String msgSelectFilesError(String error) {
    return 'Eroare la selectarea fișierelor: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Eroare la selectarea fișierelor. Vă rugăm să încercați din nou.';

  @override
  String get msgUploadFileFailed => 'Încărcarea fișierului a eșuat, vă rugăm să încercați din nou mai târziu';

  @override
  String get msgReadingMemories => 'Se citesc amintirile tale…';

  @override
  String get msgLearningMemories => 'Se învață din amintirile tale…';

  @override
  String get msgUploadAttachedFileFailed => 'Încărcarea fișierului atașat a eșuat.';

  @override
  String captureRecordingError(String error) {
    return 'A apărut o eroare în timpul înregistrării: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Înregistrarea s-a oprit: $reason. Este posibil să fie necesar să reconectați ecranele externe sau să reporniți înregistrarea.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Este necesară permisiunea microfonului';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Acordați permisiunea microfonului în Preferințe Sistem';

  @override
  String get captureScreenRecordingPermissionRequired => 'Este necesară permisiunea de înregistrare a ecranului';

  @override
  String get captureDisplayDetectionFailed => 'Detectarea ecranului a eșuat. Înregistrarea s-a oprit.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'URL webhook pentru octeți audio invalidă';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'URL webhook pentru transcriere în timp real invalidă';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'URL webhook pentru conversație creată invalidă';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'URL webhook pentru rezumatul zilnic invalidă';

  @override
  String get devModeSettingsSaved => 'Setări salvate!';

  @override
  String get voiceFailedToTranscribe => 'Nu s-a reușit transcrierea audio';

  @override
  String get pdfTranscriptExport => 'Export transcriere';

  @override
  String get pdfConversationExport => 'Export conversație';

  @override
  String pdfTitleLabel(String title) {
    return 'Titlu: $title';
  }

  @override
  String get conversationNewIndicator => 'Nou';

  @override
  String conversationPhotosCount(int count) {
    return '$count fotografii';
  }

  @override
  String get mergingStatus => 'Se îmbină…';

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
    return '$count oră';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count ore';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours ore $mins min';
  }

  @override
  String timeDaySingular(int count) {
    return '$count zi';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count zile';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days zile $hours ore';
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
  String get moveToFolder => 'Mutați în dosar';

  @override
  String get noFoldersAvailable => 'Nu există dosare disponibile';

  @override
  String get newFolder => 'Dosar nou';

  @override
  String get color => 'Culoare';

  @override
  String get waitingForDevice => 'Se așteaptă dispozitivul…';

  @override
  String get saySomething => 'Spune ceva…';

  @override
  String get initialisingSystemAudio => 'Se inițializează audio-ul sistemului';

  @override
  String get stopRecording => 'Oprește înregistrarea';

  @override
  String get continueRecording => 'Continuă înregistrarea';

  @override
  String get initialisingRecorder => 'Se inițializează reportofonul';

  @override
  String get pauseRecording => 'Pauză înregistrare';

  @override
  String get resumeRecording => 'Reia înregistrarea';

  @override
  String get noDailyRecapsYet => 'Încă nu există rezumate zilnice';

  @override
  String get dailyRecapsDescription => 'Rezumatele zilnice vor apărea aici odată generate';

  @override
  String largeTimeGapDetected(String gap) {
    return 'A fost detectată o diferență mare de timp ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Au fost detectate diferențe mari de timp ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health nu este disponibil pe acest dispozitiv';

  @override
  String get downloadAudio => 'Descarcă audio';

  @override
  String get audioDownloadSuccess => 'Audio descărcat cu succes';

  @override
  String get audioDownloadFailed => 'Descărcarea audio a eșuat';

  @override
  String get downloadingAudio => 'Se descarcă audio…';

  @override
  String get shareAudio => 'Partajează audio';

  @override
  String get preparingAudio => 'Se pregătește audio';

  @override
  String get gettingAudioFiles => 'Se obțin fișierele audio…';

  @override
  String get downloadingAudioProgress => 'Se descarcă audio';

  @override
  String get processingAudio => 'Se procesează audio';

  @override
  String get combiningAudioFiles => 'Se combină fișierele audio…';

  @override
  String get audioReady => 'Audio pregătit';

  @override
  String get openingShareSheet => 'Se deschide foaia de partajare…';

  @override
  String get audioShareFailed => 'Partajarea a eșuat';

  @override
  String get dailyRecaps => 'Recapitulări Zilnice';

  @override
  String get removeFilter => 'Eliminare Filtru';

  @override
  String get categoryConversationAnalysis => 'Analiză conversații';

  @override
  String get categoryHealth => 'Sănătate';

  @override
  String get categoryEducation => 'Educație';

  @override
  String get categoryCommunication => 'Comunicare';

  @override
  String get categoryEmotionalSupport => 'Suport emoțional';

  @override
  String get categoryProductivity => 'Productivitate';

  @override
  String get categoryEntertainment => 'Divertisment';

  @override
  String get categoryFinancial => 'Financiar';

  @override
  String get categoryTravel => 'Călătorii';

  @override
  String get categorySafety => 'Siguranță';

  @override
  String get categoryShopping => 'Cumpărături';

  @override
  String get categorySocial => 'Social';

  @override
  String get categoryNews => 'Știri';

  @override
  String get categoryUtilities => 'Utilitare';

  @override
  String get categoryOther => 'Altele';

  @override
  String get capabilityChat => 'Chat';

  @override
  String get capabilityConversations => 'Conversații';

  @override
  String get capabilityExternalIntegration => 'Integrare externă';

  @override
  String get capabilityNotification => 'Notificare';

  @override
  String get triggerAudioBytes => 'Octeți audio';

  @override
  String get triggerConversationCreation => 'Creare conversație';

  @override
  String get triggerTranscriptProcessed => 'Transcriere procesată';

  @override
  String get actionCreateConversations => 'Creează conversații';

  @override
  String get actionCreateMemories => 'Creează amintiri';

  @override
  String get actionReadConversations => 'Citește conversații';

  @override
  String get actionReadMemories => 'Citește amintiri';

  @override
  String get actionReadTasks => 'Citește sarcini';

  @override
  String get scopeUserName => 'Nume utilizator';

  @override
  String get scopeUserFacts => 'Date utilizator';

  @override
  String get scopeUserConversations => 'Conversații utilizator';

  @override
  String get scopeUserChat => 'Chat utilizator';

  @override
  String get capabilitySummary => 'Rezumat';

  @override
  String get capabilityFeatured => 'Recomandate';

  @override
  String get capabilityTasks => 'Sarcini';

  @override
  String get capabilityIntegrations => 'Integrări';

  @override
  String get categoryProductivityLifestyle => 'Productivitate și stil de viață';

  @override
  String get categorySocialEntertainment => 'Social și divertisment';

  @override
  String get categoryProductivityTools => 'Instrumente de productivitate';

  @override
  String get categoryPersonalWellness => 'Bunăstare personală';

  @override
  String get rating => 'Evaluare';

  @override
  String get categories => 'Categorii';

  @override
  String get sortBy => 'Sortare';

  @override
  String get highestRating => 'Cea mai mare evaluare';

  @override
  String get lowestRating => 'Cea mai mică evaluare';

  @override
  String get resetFilters => 'Resetare filtre';

  @override
  String get applyFilters => 'Aplică filtre';

  @override
  String get mostInstalls => 'Cele mai multe instalări';

  @override
  String get couldNotOpenUrl => 'Nu s-a putut deschide URL-ul. Vă rugăm să încercați din nou.';

  @override
  String get newTask => 'Sarcină nouă';

  @override
  String get viewAll => 'Vezi tot';

  @override
  String get expand => 'Extinde';

  @override
  String get addTask => 'Adaugă sarcină';

  @override
  String get addMcpServer => 'Adaugă server MCP';

  @override
  String get connectExternalAiTools => 'Conectează instrumente AI externe';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return '$count instrumente conectate cu succes';
  }

  @override
  String get mcpSignInNeeded => 'Această conexiune necesită o nouă autentificare.';

  @override
  String get mcpConnectionFailed => 'Conectarea la serverul MCP a eșuat';

  @override
  String get authorizingMcpServer => 'Se autorizează…';

  @override
  String get whereDidYouHearAboutOmi => 'Cum ne-ai găsit?';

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
  String get friendWordOfMouth => 'Prieten';

  @override
  String get otherSource => 'Altele';

  @override
  String get pleaseSpecify => 'Vă rugăm să specificați';

  @override
  String get event => 'Eveniment';

  @override
  String get coworker => 'Coleg';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Fișierul audio nu este disponibil pentru redare';

  @override
  String get audioPlaybackFailed => 'Nu se poate reda audio. Fișierul poate fi corupt sau lipsă.';

  @override
  String get connectionGuide => 'Ghid de conectare';

  @override
  String get iveDoneThis => 'Am făcut asta';

  @override
  String get pairNewDevice => 'Asociază un dispozitiv nou';

  @override
  String get dontSeeYourDevice => 'Nu vedeți dispozitivul?';

  @override
  String get reportAnIssue => 'Raportați o problemă';

  @override
  String get pairingTitleOmi => 'Porniți Omi';

  @override
  String get pairingDescOmi =>
      'Apasă butonul până când Omi vibrează. O lumină roșie înseamnă că este pornit și gata de asociere.';

  @override
  String get pairingTitleOmiDevkit => 'Puneți Omi DevKit în modul de asociere';

  @override
  String get pairingDescOmiDevkit =>
      'Apăsați butonul o dată pentru a porni. LED-ul va clipi violet în modul de asociere.';

  @override
  String get pairingTitleOmiGlass => 'Porniți Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Apăsați și mențineți apăsat butonul lateral timp de 3 secunde pentru a porni.';

  @override
  String get pairingTitlePlaudNote => 'Puneți Plaud Note în modul de asociere';

  @override
  String get pairingDescPlaudNote =>
      'Apăsați și mențineți apăsat butonul lateral timp de 2 secunde. LED-ul roșu va clipi când este gata de asociere.';

  @override
  String get pairingTitleBee => 'Puneți Bee în modul de asociere';

  @override
  String get pairingDescBee => 'Apăsați butonul de 5 ori consecutiv. Lumina va începe să clipească albastru și verde.';

  @override
  String get pairingTitleLimitless => 'Puneți Limitless în modul de asociere';

  @override
  String get pairingDescLimitless =>
      'Când orice lumină este vizibilă, apăsați o dată apoi apăsați și mențineți apăsat până când dispozitivul arată o lumină roz, apoi eliberați.';

  @override
  String get pairingTitleFriendPendant => 'Puneți Friend Pendant în modul de asociere';

  @override
  String get pairingDescFriendPendant =>
      'Apăsați butonul de pe pandantiv pentru a-l porni. Va intra automat în modul de asociere.';

  @override
  String get pairingTitleFieldy => 'Puneți Fieldy în modul de asociere';

  @override
  String get pairingDescFieldy => 'Apăsați și mențineți apăsat dispozitivul până apare lumina pentru a-l porni.';

  @override
  String get pairingTitleAppleWatch => 'Conectați Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Instalați și deschideți aplicația Omi pe Apple Watch, apoi apăsați Conectare în aplicație.';

  @override
  String get pairingTitleNeoOne => 'Puneți Neo One în modul de asociere';

  @override
  String get pairingDescNeoOne =>
      'Apăsați și mențineți apăsat butonul de alimentare până când LED-ul clipește. Dispozitivul va fi detectabil.';

  @override
  String get downloadingFromDevice => 'Se descarcă de pe dispozitiv';

  @override
  String get reconnectingToInternet => 'Se reconectează la internet…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Se încarcă $current din $total';
  }

  @override
  String get processingOnServer => 'Procesare pe server…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Procesare… $current/$total segmente';
  }

  @override
  String get processedStatus => 'Procesat';

  @override
  String get corruptedStatus => 'Corupt';

  @override
  String nPending(int count) {
    return '$count în așteptare';
  }

  @override
  String nProcessed(int count) {
    return '$count procesate';
  }

  @override
  String get synced => 'Sincronizat';

  @override
  String get noPendingRecordings => 'Nu există înregistrări în așteptare';

  @override
  String get noProcessedRecordings => 'Nu există încă înregistrări procesate';

  @override
  String get pending => 'În așteptare';

  @override
  String whatsNewInVersion(String version) {
    return 'Ce este nou în $version';
  }

  @override
  String get addToYourTaskList => 'Adăugați în lista de sarcini?';

  @override
  String get failedToCreateShareLink => 'Nu s-a putut crea linkul de partajare';

  @override
  String get deleteGoal => 'Șterge obiectivul';

  @override
  String get deviceUpToDate => 'Dispozitivul dvs. este la zi';

  @override
  String get wifiConfiguration => 'Configurare WiFi';

  @override
  String get wifiConfigurationSubtitle =>
      'Introduceți datele WiFi pentru a permite dispozitivului să descarce firmware-ul.';

  @override
  String get networkNameSsid => 'Numele rețelei (SSID)';

  @override
  String get enterWifiNetworkName => 'Introduceți numele rețelei WiFi';

  @override
  String get enterWifiPassword => 'Introduceți parola WiFi';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Iată ce știu despre tine';

  @override
  String get onboardingWhatIKnowAboutYouDescription =>
      'Această hartă se actualizează pe măsură ce Omi învață din conversațiile tale.';

  @override
  String get apiEnvironment => 'Mediu API';

  @override
  String get production => 'Producție';

  @override
  String get staging => 'Testare';

  @override
  String get switchRequiresRestart => 'Comutarea necesită repornirea aplicației';

  @override
  String get switchApiConfirmTitle => 'Comutare mediu API';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Comutați la $environment? Va trebui să închideți și să redeschideți aplicația pentru ca modificările să aibă efect.';
  }

  @override
  String get switchAndRestart => 'Comută';

  @override
  String get stagingDisclaimer =>
      'Mediul de testare poate fi instabil, cu performanță inconsistentă și datele pot fi pierdute. Doar pentru testare.';

  @override
  String get apiEnvSavedRestartRequired => 'Salvat. Închideți și redeschideți aplicația pentru a aplica modificările.';

  @override
  String get shared => 'Partajat';

  @override
  String get onlyYouCanSeeConversation => 'Doar tu poți vedea această conversație';

  @override
  String get anyoneWithLinkCanView => 'Oricine are linkul poate vizualiza';

  @override
  String get tasksCleanTodayTitle => 'Curăți sarcinile de azi?';

  @override
  String get tasksCleanTodayMessage => 'Aceasta va elimina doar termenele limită';

  @override
  String get tasksOverdue => 'Întârziate';

  @override
  String get phoneCallsWithOmi => 'Apeluri cu Omi';

  @override
  String get phoneCallsSubtitle => 'Apelati cu transcriere in timp real';

  @override
  String get phoneSetupStep1Title => 'Verificati numarul de telefon';

  @override
  String get phoneSetupStep1Subtitle => 'Va vom suna pentru a confirma';

  @override
  String get phoneSetupStep2Title => 'Introduceti un cod de verificare';

  @override
  String get phoneSetupStep2Subtitle => 'Un cod scurt pe care il introduceti in timpul apelului';

  @override
  String get phoneSetupStep3Title => 'Incepeti sa apelati contactele';

  @override
  String get phoneSetupStep3Subtitle => 'Cu transcriere live integrata';

  @override
  String get phoneGetStarted => 'Incepe';

  @override
  String get callRecordingConsentDisclaimer =>
      'Inregistrarea apelurilor poate necesita consimtamant in jurisdictia dvs.';

  @override
  String get enterYourNumber => 'Introduceti numarul dvs.';

  @override
  String get phoneNumberCallerIdHint => 'Dupa verificare, acesta devine ID-ul dvs. de apelant';

  @override
  String get phoneNumberHint => 'Numar de telefon';

  @override
  String get failedToStartVerification => 'Nu s-a putut initia verificarea';

  @override
  String get phoneContinue => 'Continua';

  @override
  String get verifyYourNumber => 'Verificati numarul dvs.';

  @override
  String get answerTheCallFrom => 'Raspundeti la apelul de la';

  @override
  String get onTheCallEnterThisCode => 'In timpul apelului, introduceti acest cod';

  @override
  String get followTheVoiceInstructions => 'Urmati instructiunile vocale';

  @override
  String get statusCalling => 'Se apeleaza…';

  @override
  String get statusCallInProgress => 'Apel in curs';

  @override
  String get statusVerifiedLabel => 'Verificat';

  @override
  String get statusCallMissed => 'Apel pierdut';

  @override
  String get statusTimedOut => 'Timp expirat';

  @override
  String get phoneTryAgain => 'Incercati din nou';

  @override
  String get phonePageTitle => 'Telefon';

  @override
  String get phoneContactsTab => 'Contacte';

  @override
  String get phoneKeypadTab => 'Tastatura';

  @override
  String get grantContactsAccess => 'Acordati acces la contactele dvs.';

  @override
  String get phoneAllow => 'Permite';

  @override
  String get phoneSearchHint => 'Cauta';

  @override
  String get phoneNoContactsFound => 'Niciun contact gasit';

  @override
  String get phoneEnterNumber => 'Introduceti numarul';

  @override
  String get failedToStartCall => 'Nu s-a putut initia apelul';

  @override
  String get callStateConnecting => 'Se conecteaza…';

  @override
  String get callStateRinging => 'Suna…';

  @override
  String get callStateEnded => 'Apel incheiat';

  @override
  String get callStateFailed => 'Apel esuat';

  @override
  String get transcriptPlaceholder => 'Transcrierea va aparea aici…';

  @override
  String get phoneUnmute => 'Activeaza sunetul';

  @override
  String get phoneMute => 'Dezactiveaza sunetul';

  @override
  String get phoneSpeaker => 'Difuzor';

  @override
  String get phoneEndCall => 'Incheie';

  @override
  String get phoneCallSettingsTitle => 'Setari apeluri';

  @override
  String get showPhoneCallButtonTitle => 'Afișați butonul de apel';

  @override
  String get showPhoneCallButtonDesc => 'Afișați butonul de apel telefonic pe ecranul de pornire';

  @override
  String get yourVerifiedNumbers => 'Numerele dvs. verificate';

  @override
  String get verifiedNumbersDescription => 'Cand apelati pe cineva, va vedea acest numar';

  @override
  String get noVerifiedNumbers => 'Niciun numar verificat';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Stergeti $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Va trebui sa verificati din nou pentru a apela';

  @override
  String get phoneDeleteButton => 'Sterge';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Verificat acum ${minutes}min';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Verificat acum ${hours}h';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Verificat acum ${days}z';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Verificat pe $date';
  }

  @override
  String get verifiedFallback => 'Verificat';

  @override
  String get callAlreadyInProgress => 'Un apel este deja in curs';

  @override
  String get failedToGetCallToken => 'Nu s-a putut obtine tokenul. Verificati mai intai numarul.';

  @override
  String get failedToInitializeCallService => 'Nu s-a putut initializa serviciul de apeluri';

  @override
  String get speakerLabelYou => 'Dvs.';

  @override
  String get speakerLabelUnknown => 'Necunoscut';

  @override
  String get showDailyScoreOnHomepage => 'Afișați scorul zilnic pe pagina principală';

  @override
  String get showTasksOnHomepage => 'Afișați sarcinile pe pagina principală';

  @override
  String get phoneCallsUnlimitedOnly => 'Apeluri telefonice prin Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Efectuați apeluri prin Omi și obțineți transcriere în timp real, rezumate automate și multe altele.';

  @override
  String get phoneCallsUpsellFeature1 => 'Transcriere în timp real a fiecărui apel';

  @override
  String get phoneCallsUpsellFeature2 => 'Rezumate automate ale apelurilor și sarcini';

  @override
  String get phoneCallsUpsellFeature3 => 'Destinatarii văd numărul dvs. real, nu unul aleatoriu';

  @override
  String get phoneCallsUpgradeButton => 'Treceți la Nelimitat';

  @override
  String get phoneCallsMaybeLater => 'Poate mai târziu';

  @override
  String get deleteSynced => 'Șterge sincronizate';

  @override
  String get deletePending => 'Șterge în așteptare';

  @override
  String get deleteAll => 'Șterge tot';

  @override
  String nFiles(int count) {
    return '$count înregistrări';
  }

  @override
  String get manageStorage => 'Gestionare stocare';

  @override
  String get phoneKeypad => 'Tastatură';

  @override
  String get phoneHideKeypad => 'Ascunde tastatura';

  @override
  String get fairUsePolicy => 'Utilizare echitabilă';

  @override
  String get fairUseLoadError => 'Nu s-a putut încărca starea de utilizare echitabilă. Vă rugăm să încercați din nou.';

  @override
  String get fairUseStatusNormal => 'Utilizarea dvs. este în limitele normale.';

  @override
  String get fairUseStageNormal => 'Normal';

  @override
  String get fairUseStageWarning => 'Avertisment';

  @override
  String get fairUseStageThrottle => 'Limitat';

  @override
  String get fairUseStageRestrict => 'Blocat';

  @override
  String get fairUseSpeechUsage => 'Utilizare vocală';

  @override
  String get fairUseToday => 'Astăzi';

  @override
  String get fairUse3Day => '3 zile consecutive';

  @override
  String get fairUseWeekly => 'Săptămânal';

  @override
  String get fairUseAboutTitle => 'Despre utilizarea echitabilă';

  @override
  String get fairUseAboutBody =>
      'Omi este conceput pentru conversații personale, întâlniri și interacțiuni în direct. Utilizarea se măsoară după timpul petrecut vorbind, nu după timpul conectat. Dacă utilizarea ta depășește cu mult uzul personal normal, vei primi mai întâi o avertizare. Utilizarea intensă și continuă poate încetini sau limita transcrierea.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef copiat';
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
  String get transcriptionPaused => 'Înregistrare, reconectare';

  @override
  String get transcriptionPausedReconnecting => 'Încă înregistrează — reconectare la transcriere…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Utilizare echitabilă: $status';
  }

  @override
  String get improveConnectionTitle => 'Îmbunătățire conexiune';

  @override
  String get improveConnectionContent =>
      'Am îmbunătățit modul în care Omi rămâne conectat la dispozitivul tău. Pentru a activa acest lucru, mergi la pagina Informații dispozitiv, apasă \"Deconectare dispozitiv\" și împerechează din nou dispozitivul.';

  @override
  String get improveConnectionAction => 'Am înțeles';

  @override
  String clockSkewWarning(int minutes) {
    return 'Ceasul dispozitivului diferă cu ~$minutes min. Verificați setările de dată și oră.';
  }

  @override
  String get omisStorage => 'Stocarea Omi';

  @override
  String get phoneStorage => 'Stocarea telefonului';

  @override
  String get cloudStorage => 'Stocare în cloud';

  @override
  String get howSyncingWorks => 'Cum funcționează sincronizarea';

  @override
  String get noSyncedRecordings => 'Nicio înregistrare sincronizată încă';

  @override
  String get recordingsSyncAutomatically => 'Înregistrările se sincronizează automat — nu este necesară nicio acțiune.';

  @override
  String get filesDownloadedUploadedNextTime => 'Fișierele deja descărcate vor fi încărcate data viitoare.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count conversații create',
      one: '1 conversație creată',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Atingeți pentru a vizualiza';

  @override
  String get syncFailed => 'Sincronizarea a eșuat';

  @override
  String get keepSyncing => 'Continuă sincronizarea';

  @override
  String get cancelSyncQuestion => 'Anulezi sincronizarea?';

  @override
  String get phoneStorageDesc =>
      'Când Omi se reconectează, înregistrările sunt transferate automat pe telefon înainte de încărcare.';

  @override
  String get cloudStorageDesc =>
      'După încărcare, înregistrările sunt procesate și transcrise. Conversațiile vor fi disponibile într-un minut.';

  @override
  String get tipKeepPhoneNearby => 'Păstrați telefonul aproape pentru sincronizare mai rapidă';

  @override
  String get tipStableInternet => 'Internetul stabil accelerează încărcarea în cloud';

  @override
  String get tipAutoSync => 'Înregistrările se sincronizează automat';

  @override
  String get storageSection => 'Stocare';

  @override
  String get permissions => 'Permisiuni';

  @override
  String get permissionEnabled => 'Activată';

  @override
  String get permissionEnable => 'Activare';

  @override
  String get permissionsPageDescription =>
      'Omi folosește acestea pentru a se conecta la dispozitivul tău, a înregistra sunet, a continua să funcționeze în fundal, a trimite memento-uri și a nota unde au avut loc conversațiile.';

  @override
  String get permissionsRequiredDescription =>
      'Omi are nevoie de câteva permisiuni pentru a funcționa corect. Te rugăm să le acorzi pentru a continua.';

  @override
  String get permissionsSetupTitle => 'Obține cea mai bună experiență';

  @override
  String get permissionsChangeAnytime => 'Poți schimba oricând din Setări > Permisiuni';

  @override
  String get location => 'Locație';

  @override
  String get microphone => 'Microfon';

  @override
  String get whyAreYouCanceling => 'De ce anulezi?';

  @override
  String get cancelReasonSubtitle => 'Ne poți spune de ce pleci?';

  @override
  String get cancelReasonTooExpensive => 'Prea scump';

  @override
  String get cancelReasonNotUsing => 'Nu-l folosesc suficient';

  @override
  String get cancelReasonMissingFeatures => 'Funcții lipsă';

  @override
  String get cancelReasonAudioQuality => 'Calitatea audio/transcrierii';

  @override
  String get cancelReasonBatteryDrain => 'Preocupări privind consumul bateriei';

  @override
  String get cancelReasonFoundAlternative => 'Am găsit o alternativă';

  @override
  String get cancelReasonOther => 'Altele';

  @override
  String get tellUsMore => 'Spune-ne mai multe (opțional)';

  @override
  String get cancelReasonDetailHint => 'Apreciem orice feedback…';

  @override
  String get justAMoment => 'O clipă, te rog';

  @override
  String get cancelConsequencesSubtitle => 'Recomandăm cu tărie să explorați alte opțiuni în loc să anulați.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Planul tău va rămâne activ până la $date. După aceea, vei fi trecut la versiunea gratuită cu funcții limitate.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Perioada ta de probă gratuită durează până pe $date. Până atunci nu plătești nimic.';
  }

  @override
  String get keepMyTrial => 'Păstrează perioada de probă';

  @override
  String get ifYouCancel => 'Dacă anulezi:';

  @override
  String get cancelConsequenceNoAccess => 'Transcrierea în cloud este limitată la orele lunare ale planului gratuit.';

  @override
  String get cancelConsequenceBattery => 'După orele gratuite în cloud, poți transcrie pe un telefon compatibil.';

  @override
  String get cancelConsequenceSpeakers => 'Nu poate recunoaște alte persoane după voce.';

  @override
  String get confirmAndCancel => 'Confirmă și anulează';

  @override
  String get cancelConsequencePhoneCalls => 'Fără transcriere apeluri telefonice în timp real';

  @override
  String get feedbackTitleTooExpensive => 'Ce preț ar fi potrivit pentru tine?';

  @override
  String get feedbackTitleMissingFeatures => 'Ce funcții îți lipsesc?';

  @override
  String get feedbackTitleAudioQuality => 'Ce probleme ai întâmpinat?';

  @override
  String get feedbackTitleBatteryDrain => 'Spune-ne despre problemele cu bateria';

  @override
  String get feedbackTitleFoundAlternative => 'La ce treci?';

  @override
  String get feedbackTitleNotUsing => 'Ce te-ar face să folosești Omi mai mult?';

  @override
  String get feedbackSubtitleTooExpensive => 'Feedback-ul tău ne ajută să găsim echilibrul potrivit.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Construim mereu — acest lucru ne ajută să stabilim priorități.';

  @override
  String get feedbackSubtitleAudioQuality => 'Am dori să înțelegem ce a mers prost.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Acest lucru ajută echipa noastră hardware să se îmbunătățească.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Am dori să aflăm ce v-a atras atenția.';

  @override
  String get feedbackSubtitleNotUsing => 'Vrem să facem Omi mai util pentru tine.';

  @override
  String get deviceDiagnostics => 'Diagnosticarea dispozitivului';

  @override
  String get signalStrength => 'Puterea semnalului';

  @override
  String get connectionUptime => 'Timp de funcționare';

  @override
  String get reconnections => 'Reconectări';

  @override
  String get disconnectHistory => 'Istoric deconectări';

  @override
  String get noDisconnectsRecorded => 'Nicio deconectare înregistrată';

  @override
  String get diagnostics => 'Diagnosticare';

  @override
  String get waitingForData => 'Se așteaptă date…';

  @override
  String get liveRssiOverTime => 'RSSI în timp real';

  @override
  String get noRssiDataYet => 'Încă nu există date RSSI';

  @override
  String get collectingData => 'Se colectează date…';

  @override
  String get cleanDisconnect => 'Deconectare curată';

  @override
  String get connectionTimeout => 'Expirarea timpului de conectare';

  @override
  String get remoteDeviceTerminated => 'Dispozitivul la distanță a încheiat conexiunea';

  @override
  String get pairedToAnotherPhone => 'Asociat cu alt telefon';

  @override
  String get linkKeyMismatch => 'Nepotrivire cheie de legătură';

  @override
  String get connectionFailed => 'Conectare eșuată';

  @override
  String get appClosed => 'Aplicație închisă';

  @override
  String get manualDisconnect => 'Deconectare manuală';

  @override
  String lastNEvents(int count) {
    return 'Ultimele $count evenimente';
  }

  @override
  String get signal => 'Semnal';

  @override
  String get battery => 'Baterie';

  @override
  String get excellent => 'Excelent';

  @override
  String get good => 'Bun';

  @override
  String get fair => 'Acceptabil';

  @override
  String get weak => 'Slab';

  @override
  String gattError(String code) {
    return 'Eroare GATT ($code)';
  }

  @override
  String get batteryHistory => 'Baterie';

  @override
  String get noBatteryDataYet => 'Încă nu există date despre baterie';

  @override
  String get day => 'Zi';

  @override
  String get week => 'Săptămână';

  @override
  String get rollbackToStableFirmware => 'Revenire la firmware-ul stabil';

  @override
  String get rollbackConfirmTitle => 'Reveniți la firmware?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Acest lucru va înlocui firmware-ul curent cu cea mai recentă versiune stabilă ($version). Dispozitivul se va reporni după actualizare.';
  }

  @override
  String get stableFirmware => 'Firmware stabil';

  @override
  String get fetchingStableFirmware => 'Se obține cel mai recent firmware stabil…';

  @override
  String get noStableFirmwareFound => 'Nu s-a putut găsi o versiune stabilă de firmware pentru dispozitivul dvs.';

  @override
  String get installStableFirmware => 'Instalare firmware stabil';

  @override
  String get alreadyOnStableFirmware => 'Sunteți deja pe cea mai recentă versiune stabilă.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration audio salvat local';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Se încarcă $duration de audio pentru transcriere…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Se reîncearcă încărcarea… $duration de audio păstrat pe telefonul tău';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Încărcarea a eșuat — $duration de audio păstrat pe telefonul tău. Atinge pentru a reîncerca.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Încărcarea a eșuat — $duration de audio păstrat pe telefonul tău.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Ascult… aici va apărea o transcriere.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Înregistrare offline — transcrierea va fi recuperată când revii online.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Transcrierea nu este disponibilă — înregistrarea continuă, iar audio-ul tău este salvat.';

  @override
  String get captureNoAudioFromPendant => 'Niciun sunet de la pandantiv';

  @override
  String get capturing => 'Se capturează';

  @override
  String get capturingPhotos => 'Se capturează fotografii';

  @override
  String get willSyncAutomatically => 'se va sincroniza automat';

  @override
  String get enableLocationTitle => 'Activează locația';

  @override
  String get enableLocationDescription =>
      'Permisiunea de locație este necesară pentru a găsi dispozitivele Bluetooth din apropiere.';

  @override
  String get voiceRecordingFound => 'Înregistrare găsită';

  @override
  String get transcriptionConnecting => 'Se conectează transcrierea…';

  @override
  String get transcriptionReconnecting => 'Se reconectează transcrierea…';

  @override
  String get transcriptionUnavailable => 'Transcriere indisponibilă';

  @override
  String get audioOutput => 'Ieșire audio';

  @override
  String get firmwareWarningTitle => 'Important: Citiți înainte de actualizare';

  @override
  String get firmwareFormatWarning =>
      'Acest firmware va formata cardul SD. Vă rugăm să vă asigurați că toate datele offline sunt sincronizate înainte de actualizare.\n\nDacă vedeți o lumină roșie care clipește după instalarea acestei versiuni, nu vă faceți griji. Pur și simplu conectați dispozitivul la aplicație și ar trebui să devină albastru. Lumina roșie înseamnă că ceasul dispozitivului nu a fost încă sincronizat.';

  @override
  String get continueAnyway => 'Continuă';

  @override
  String get tasksClearCompleted => 'Șterge finalizate';

  @override
  String get tasksSelectAll => 'Selectează tot';

  @override
  String tasksDeleteSelected(int count) {
    return 'Șterge $count sarcină(i)';
  }

  @override
  String get tasksMarkComplete => 'Marcat ca finalizat';

  @override
  String get appleHealthManageNote =>
      'Omi accesează Apple Health prin framework-ul HealthKit de la Apple. Poți revoca accesul oricând din Setările iOS.';

  @override
  String get appleHealthConnectCta => 'Conectează-te la Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Deconectează Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Conectat';

  @override
  String get appleHealthFeatureChatTitle => 'Discută despre sănătatea ta';

  @override
  String get appleHealthFeatureChatDesc => 'Întreabă Omi despre pașii, somnul, ritmul cardiac și antrenamentele tale.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Acces doar pentru citire';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi nu scrie niciodată în Apple Health și nu modifică datele tale.';

  @override
  String get appleHealthFeatureSecureTitle => 'Sincronizare sigură';

  @override
  String get appleHealthFeatureSecureDesc => 'Datele tale Apple Health se sincronizează privat cu contul tău Omi.';

  @override
  String get appleHealthDeniedTitle => 'Acces la Apple Health refuzat';

  @override
  String get appleHealthDeniedBody =>
      'Omi nu are permisiunea de a citi datele tale Apple Health. Activează din Setări iOS → Confidențialitate și securitate → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'De ce pleci?';

  @override
  String get deleteFlowReasonSubtitle => 'Feedbackul tău ne ajută să îmbunătățim Omi pentru toți.';

  @override
  String get deleteReasonPrivacy => 'Probleme de confidențialitate';

  @override
  String get deleteReasonNotUsing => 'Nu îl folosesc suficient';

  @override
  String get deleteReasonMissingFeatures => 'Lipsesc funcții de care am nevoie';

  @override
  String get deleteReasonTechnicalIssues => 'Prea multe probleme tehnice';

  @override
  String get deleteReasonFoundAlternative => 'Folosesc altceva';

  @override
  String get deleteReasonTakingBreak => 'Iau doar o pauză';

  @override
  String get deleteReasonOther => 'Altul';

  @override
  String get deletePauseInsteadTitle => 'Întrerupi Omi în loc să-l ștergi?';

  @override
  String get deletePauseInsteadSubtitle => 'Oprește înregistrarea și păstrează totul. Revino oricând.';

  @override
  String get deletePauseRecordingLine =>
      'Înregistrarea se oprește. Cât timp ești plecat, nu se înregistrează nimic nou.';

  @override
  String get deletePauseKeepLine => 'Amintirile, conversațiile și aplicațiile tale rămân exact așa cum sunt.';

  @override
  String get deletePauseReturnLine =>
      'Rămâi autentificat. Reia înregistrarea oricând. Abonamentul tău rămâne neschimbat.';

  @override
  String get pauseOmiButton => 'Întrerupe Omi';

  @override
  String get continueDeletingButton => 'Continuă ștergerea';

  @override
  String get deleteFlowFeedbackTitle => 'Spune-ne mai multe';

  @override
  String get deleteFlowFeedbackSubtitle => 'Ce ar fi făcut ca Omi să funcționeze pentru tine?';

  @override
  String get deleteFlowFeedbackHint => 'Opțional — ideile tale ne ajută să construim un produs mai bun.';

  @override
  String get deleteFlowConfirmTitle => 'Ștergi contul?';

  @override
  String get deleteFlowConfirmSubtitle => 'Acțiunea nu poate fi anulată, nici măcar de echipa de asistență.';

  @override
  String get deleteConsequenceSubscription => 'Orice abonament activ va fi anulat.';

  @override
  String get deleteConsequenceNoRecovery => 'Contul tău nu poate fi restaurat — nici măcar de echipa de suport.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ai $count înregistrări încă în curs de procesare. Dacă ștergi acum, le vei pierde.',
      one: 'Ai 1 înregistrare încă în curs de procesare. Dacă ștergi acum, o vei pierde.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Autentifică-te din nou în decurs de $days zile pentru a-ți restaura contul.',
      one: 'Autentifică-te din nou în decurs de 1 zi pentru a-ți restaura contul.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Scrie DELETE pentru a confirma';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Șterge contul definitiv';

  @override
  String get keepMyAccount => 'Păstrează contul meu';

  @override
  String get deleteAccountFailed => 'Nu am putut șterge contul tău. Încearcă din nou.';

  @override
  String get planUpdate => 'Actualizare plan';

  @override
  String get upgradeYourPlan => 'Îmbunătățește-ți planul';

  @override
  String get youAreOnAPaidPlan => 'Ești pe un plan plătit.';

  @override
  String get chatTitle => 'Chat';

  @override
  String get chatMessages => 'mesaje';

  @override
  String get unlimitedChatThisMonth => 'Mesaje de chat nelimitate luna aceasta';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used din $limit buget de calcul utilizat';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used din $limit mesaje utilizate luna aceasta';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit utilizat';
  }

  @override
  String get chatLimitReachedUpgrade => 'Limita de chat atinsă. Actualizați pentru mai multe mesaje.';

  @override
  String get chatLimitReachedTitle => 'Limita de chat atinsă';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Ați utilizat $used din $limitDisplay pe planul $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Se resetează în $count zile';
  }

  @override
  String resetsInHours(int count) {
    return 'Se resetează în $count ore';
  }

  @override
  String get resetsSoon => 'Se resetează curând';

  @override
  String get upgradePlan => 'Actualizare plan';

  @override
  String get billingMonthly => 'Lunar';

  @override
  String get billingYearly => 'Anual';

  @override
  String savePercent(int percent) {
    return 'Economisiți ~$percent%';
  }

  @override
  String get popular => 'Popular';

  @override
  String get currentPlan => 'Curent';

  @override
  String neoSubtitle(int count) {
    return '$count întrebări pe lună';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count întrebări pe lună';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Chat: $used / $limit utilizat luna aceasta';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Chat: $used utilizat luna aceasta';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Chat: $used / $limit mesaje luna aceasta';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Chat: $used mesaje luna aceasta';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Ai atins limita lunară. Fă upgrade pentru a continua să discuți cu Omi fără restricții.';

  @override
  String get voiceResponseAudio => 'Citește răspunsul Omi cu voce tare';

  @override
  String get voiceResponseMode => 'Răspuns vocal';

  @override
  String get voiceResponseModeTitle => 'Când să rostească răspunsurile';

  @override
  String get voiceResponseOff => 'Oprit';

  @override
  String get voiceResponseHeadphonesOnly => 'Doar căști';

  @override
  String get voiceResponseAlways => 'Întotdeauna';

  @override
  String get agreeAndContinue => 'Accept și continuă';

  @override
  String get startVoiceRecording => 'Porniți înregistrarea vocală';

  @override
  String get startCallRecording => 'Porniți înregistrarea apelului';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Mod voce';

  @override
  String get quickActionAskOmi => 'Întrebați Omi orice';

  @override
  String get record => 'Înregistrează';

  @override
  String get stop => 'Oprește';

  @override
  String get recordWithPhoneMic => 'Înregistrează cu microfonul telefonului';

  @override
  String get recordWithPhoneMicSubtitle => 'Înregistrează și transcrie cu microfonul acestui telefon';

  @override
  String get phoneCall => 'Apel telefonic';

  @override
  String get phoneCallSubtitle => 'Înregistrează un apel cu transcriere în direct';

  @override
  String get searchActionItems => 'Căutați sarcini';

  @override
  String get selectActionItems => 'Selectare multiplă';

  @override
  String chooseExportDestination(int count) {
    return 'Exportă $count element(e) în…';
  }

  @override
  String get bulkExportInProgress => 'Se exportă…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Exportate $count în $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Exportate $success din $total în $platform';
  }

  @override
  String get showCompletedTasks => 'Afișați finalizate';

  @override
  String get hideCompletedTasks => 'Ascundeți finalizate';

  @override
  String get selectAllTasksMenu => 'Selectați tot';

  @override
  String get connectTaskAppToExport => 'Conectați o aplicație de sarcini în Setări pentru a exporta';

  @override
  String get connectAction => 'Conectare';

  @override
  String get deselectAllTasksMenu => 'Deselectați tot';

  @override
  String get bulkExportAlreadyExported => 'Toate sarcinile selectate sunt deja exportate';

  @override
  String get bulkDeleteFailed => 'Nu am putut șterge sarcinile. Vă rugăm să încercați din nou.';

  @override
  String get deleteRecap => 'Șterge rezumatul';

  @override
  String get deleteRecapConfirmTitle => 'Ștergi acest rezumat?';

  @override
  String get deleteRecapConfirmBody =>
      'Acest rezumat va fi eliminat definitiv. Conversațiile originale din ziua respectivă nu sunt afectate.';

  @override
  String get deleteRecapAction => 'Șterge';

  @override
  String get recapDeletedSnackbar => 'Rezumat șters';

  @override
  String get recapDeleteFailed => 'Rezumatul nu a putut fi șters. Încearcă din nou mai târziu.';

  @override
  String get syncStatusBackedUp => 'Copiat de rezervă';

  @override
  String get syncStatusBackingUp => 'Se sincronizează…';

  @override
  String get syncStatusWaiting => 'Așteaptă sincronizarea';

  @override
  String get syncStatusAutoUploadOff => 'Încărcare automată oprită';

  @override
  String get autoUploadOffCustomStt =>
      'Încărcarea automată este oprită deoarece folosești propriul furnizor de transcriere. „Sincronizează” trimite aceste înregistrări către Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Încărcarea automată este oprită deoarece „Sincronizare automată” este oprită. „Sincronizează” trimite aceste înregistrări către Omi.';

  @override
  String get syncStatusRetrying => 'Procesarea a eșuat — se reîncearcă';

  @override
  String get syncStatusFailed => 'Încărcarea a eșuat';

  @override
  String get syncStatusFileUnavailable => 'Fișierul nu este disponibil';

  @override
  String get noRecordingsYet => 'Încă nu există înregistrări';

  @override
  String get syncInProgress => 'Sincronizare în curs';

  @override
  String get syncStatusUploaded => 'Încărcat · se procesează pe Omi';

  @override
  String get deleteWhileProcessingTitle => 'Încă se procesează';

  @override
  String get deleteWhileProcessingMessage =>
      'Această înregistrare este deja încărcată și Omi o procesează. Ștergerea de aici elimină copia de pe telefon. Dacă procesarea eșuează, Omi nu va putea reîncerca de pe acest telefon.';

  @override
  String get syncCardAllBackedUp => 'Toate înregistrările sincronizate';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count de înregistrări gata de sincronizare',
      few: '$count înregistrări gata de sincronizare',
      one: '1 înregistrare gata de sincronizare',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Procesare în Omi…';

  @override
  String get syncCardWaitingInternet => 'Se așteaptă internetul';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count de înregistrări necesită atenție',
      few: '$count înregistrări necesită atenție',
      one: '1 înregistrare necesită atenție',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Înregistrările sunt transferate de pe dispozitivul tău pe acest telefon și stocate local, apoi încărcate pe serverul Omi, unde sunt transcrise și transformate în conversații.';

  @override
  String get syncStepUpload => 'Sincronizare';

  @override
  String get syncStepUploadDesc => 'Înregistrarea ta este trimisă către serverul Omi';

  @override
  String get syncStepProcess => 'Transcriere';

  @override
  String get syncStepProcessDesc => 'Omi transformă audio într-o conversație';

  @override
  String get syncStepBackedUp => 'Conversația e gata';

  @override
  String get syncStepBackedUpDesc => 'O găsești în Conversații';

  @override
  String get syncFailureFootnote =>
      'Dacă procesarea eșuează, înregistrarea se reia automat la următoarea sincronizare.';

  @override
  String get syncStatusConversationCreated => 'Conversație creată';

  @override
  String get syncCardUploadingTitle => 'Se încarcă pe Omi';

  @override
  String get syncCardDownloadingTitle => 'Se descarcă de pe dispozitivul tău';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'Pe dispozitivul tău';

  @override
  String get syncStatusDownloadingFromDevice => 'Se descarcă de pe dispozitivul tău';

  @override
  String get noSyncedRecordingsYet => 'Încă nu există înregistrări sincronizate';

  @override
  String get morePaymentMethodsComingSoon => 'În curând mai multe metode de plată';

  @override
  String get syncProcessingBackgroundHint => 'Acest lucru continuă în fundal — poți părăsi acest ecran.';

  @override
  String get syncCardRateLimited =>
      'Limita de utilizare echitabilă a fost atinsă — sincronizarea va fi reluată automat';

  @override
  String get syncCardThrottlePaused => 'Sincronizarea este întreruptă pentru scurt timp — va fi reluată automat';

  @override
  String get syncCardBackendBusy => 'Încărcările sunt în pauză deocamdată';

  @override
  String get syncCardPausedOnPhone => 'Audio-ul tău este salvat pe acest telefon.';

  @override
  String get unableToDetermineFirmwareVersion => 'Nu se poate determina versiunea curentă a firmware-ului';

  @override
  String get applyCodeToCurrentPlan => 'Aplică planului actual';

  @override
  String get monthlyProCodeOnly => 'Acest cod este pentru abonamentul lunar Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Cod aplicat planului actual.',
        'refused': 'Acest cod nu poate fi aplicat. Verifică codul și planul necesar.',
        'conflict': 'Codul a fost deja folosit sau planul tău are deja o reducere.',
        'rateLimited': 'Prea multe încercări. Așteaptă și încearcă mai târziu.',
        'other': 'Codul nu a putut fi aplicat. Încearcă din nou.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Cod promoțional';

  @override
  String get enterPromoCode => 'Introduceți codul promoțional';

  @override
  String get invalidPromotionCode => 'Cod promoțional invalid.';

  @override
  String get backgroundModeTitle => 'Mod în fundal';

  @override
  String get backgroundModeDescription => 'Păstrează Omi în înregistrare chiar și când aplicația este complet închisă.';

  @override
  String get backgroundModeUnavailable =>
      'Modul de fundal nu este disponibil deoarece nu este conectat niciun dispozitiv compatibil. Conectează un dispozitiv Omi, OpenGlass sau Friend Pendant pentru a folosi această funcție.';

  @override
  String get regenerateRecap => 'Regenerează rezumatul';

  @override
  String get recapRegeneratedSnackbar => 'Rezumat regenerat';

  @override
  String get recapRegenerateFailed => 'Rezumatul nu a putut fi regenerat. Încercați din nou mai târziu.';

  @override
  String get recapRegenerateCooldown => 'Vă rugăm să așteptați câteva secunde înainte de a regenera.';

  @override
  String get recapRegenerateNoConversations => 'Nu există conversații de rezumat pentru această zi.';

  @override
  String get syncCustomSttWarningTitle => 'Sincronizarea folosește transcrierea Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'Folosești propriul furnizor de transcriere. Sincronizarea acestor înregistrări le transcrie pe serverele Omi și se iau în calcul pentru limita de transcriere a planului tău.';

  @override
  String get transcribeLaterTitle => 'Transcrie mai târziu';

  @override
  String get transcribeLaterDescription =>
      'Înregistrează acum, transcrie când vrei. Până atunci, audio rămâne pe telefonul tău.';

  @override
  String get transcribeLaterNote =>
      'Funcționează cu microfonul telefonului și cu dispozitivele Omi și Limitless. Conținutul audio rămâne pe telefon până când alegi să îl încarci.';

  @override
  String get transcribeLaterStorageFull =>
      'Telefonul are spațiu de stocare insuficient, așa că înregistrarea este întreruptă. Eliberează spațiu sau încarcă înregistrările, iar apoi va continua automat.';

  @override
  String get recordingMode => 'Mod de înregistrare';

  @override
  String get captureModeLater => 'Mai târziu';

  @override
  String get captureModeLiveDescription => 'Transcrie în timp real în timp ce vorbești.';

  @override
  String get captureModeLaterDescription => 'Salvează audio acum și transcrie oricând dorești.';

  @override
  String get unmute => 'Reactivează sunetul';

  @override
  String get newRecording => 'Înregistrare nouă';

  @override
  String get transcribeLaterPaused => 'În pauză — audio nu se înregistrează';

  @override
  String get memoryThisDevice => 'Acest dispozitiv';

  @override
  String get memoryThisIphone => 'Acest iPhone';

  @override
  String get memoryThisPhone => 'Acest telefon';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Cum să folosești Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Pune-i o întrebare lui Omi';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Apasă butonul o dată, rostește întrebarea, apoi apasă din nou când ai terminat';

  @override
  String get deviceOnboardingProcessingQuestion => 'Se gândește…';

  @override
  String get deviceOnboardingListening => 'Ascultă…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Oprire';

  @override
  String get deviceOnboardingTurnOnTitle => 'Pornire';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Ține butonul apăsat 3 secunde';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Apasă butonul pentru a-l porni din nou';

  @override
  String get deviceOnboardingHoldButtonHint => 'Ține butonul apăsat ferm până se stinge lumina';

  @override
  String get deviceOnboardingStatusConnected => 'Conectat';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Conectat!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Deconectat';

  @override
  String get deviceOnboardingStatusTurningOff => 'Se oprește…';

  @override
  String get deviceRecordingAfterSetup =>
      'După configurare, apasă de două ori butonul Omi pentru a începe înregistrarea.';

  @override
  String get deviceRecordingAutomatic => 'Mereu activ';

  @override
  String get deviceRecordingAutomaticHint => 'Omi înregistrează automat.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Nu am putut confirma dacă Omi înregistrează. Verifică conexiunea și încearcă din nou.';

  @override
  String get deviceRecordingChoiceTitle => 'Când să înregistreze Omi?';

  @override
  String get deviceRecordingOnDemand => 'La cerere';

  @override
  String get deviceRecordingOnDemandHint =>
      'Cu telefonul conectat, apasă de două ori butonul Omi pentru a porni sau întrerupe temporar înregistrarea.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Personalizează dublul tap';

  @override
  String get deviceOnboardingEndConversation => 'Încheie conversația';

  @override
  String get deviceOnboardingEndConversationDesc => 'Salvează conversația și începe una nouă';

  @override
  String get deviceOnboardingMuteUnmute => 'Dezactivează / Activează sunetul';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Pornește sau oprește microfonul';

  @override
  String get deviceOnboardingStarConversation => 'Marchează conversația în curs';

  @override
  String get deviceOnboardingStarConversationDesc => 'Marchează conversația ca importantă';

  @override
  String get deviceOnboardingSingleTapHint => 'A fost un singur tap — încearcă să atingi de două ori rapid!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Încearcă acum! Atinge Omi de două ori';

  @override
  String get deviceOnboardingContinue => 'Continuă';

  @override
  String get deviceOnboardingFinish => 'Termină';

  @override
  String get deviceOnboardingIntroTitle => 'Cunoaște-ți Omi-ul';

  @override
  String get deviceOnboardingIntroSubtitle => 'Un tur rapid, cu exerciții practice.';

  @override
  String get deviceOnboardingIntroDuration => 'Aproximativ 2 minute';

  @override
  String quoteJumpToTime(String duration) {
    return 'Mergi la $duration';
  }

  @override
  String get quoteShowSources => 'Afișează sursele';

  @override
  String get jumpToLatestMessage => 'Sari la cel mai recent mesaj';

  @override
  String get latest => 'Recent';

  @override
  String get flashFirmware => 'Instalați firmware-ul';

  @override
  String get pendantRecordingTitle => 'Înregistrare pe pandantiv';

  @override
  String get pendantRecordingNote =>
      'Pandantivul tău înregistrează singur. Înregistrările se sincronizează cu telefonul cât timp aplicația este deschisă.';

  @override
  String get pendantSyncingRecordings => 'Se sincronizează înregistrările de pe pandantivul tău…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes min stocat(e)';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Spațiul de stocare al pandantivului este aproape plin — ține aplicația deschisă pentru sincronizare.';

  @override
  String get connectRayBanMeta => 'Conectează Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Folosește ochelarii Ray-Ban Meta ca dispozitiv de captură Omi pentru conversații și context vizual. Omi va deschide aplicația Meta AI pentru a-ți conecta ochelarii.';

  @override
  String get raybanMetaOpenMetaAI => 'Conectează prin Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Finalizează conectarea în aplicația Meta AI, apoi revino aici.';

  @override
  String get raybanMetaCheckAgain => 'Verifică din nou';

  @override
  String get raybanMetaAllowCamera => 'Permite camera pe ochelari';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi folosește camera ochelarilor tăi pentru a adăuga fotografii la conversațiile tale. Poți sări peste acest pas și folosi doar audio.';

  @override
  String get raybanMetaSkipForNow => 'Omite deocamdată';

  @override
  String get raybanMetaAudioOnlyTitle => 'Mod doar audio Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Această versiune de Omi poate folosi microfonul ochelarilor tăi prin Bluetooth. Captura de fotografii necesită versiunea Omi pentru dezvoltatori Meta.';

  @override
  String get raybanMetaMusicPauseNote =>
      'Muzica de pe telefonul tău se întrerupe cât timp este utilizat microfonul ochelarilor.';

  @override
  String get raybanMetaContinue => 'Continuă';

  @override
  String get raybanMetaCapturePhoto => 'Fă o fotografie';

  @override
  String get raybanMetaPhotoRequested => 'Fotografie solicitată — va apărea în conversația ta.';

  @override
  String get raybanMetaMicrophoneReady => 'Microfon pregătit';

  @override
  String get raybanMetaImageCaptureReady => 'Captură de imagine pregătită';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Indisponibil în modul doar audio';

  @override
  String get raybanMetaCamera => 'Cameră';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Eroare la conectarea la Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Stocarea dispozitivului';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% plin';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used din $total utilizat';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free liber';
  }

  @override
  String get deviceStorageNearlyFull => 'Dispozitivul este aproape plin — sincronizează pentru a elibera spațiu.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Fără conexiune — se înregistrează local. Va fi transcris când revii online.';

  @override
  String get dataEncryptedBanner =>
      'Datele tale sunt securizate în mod implicit cu criptare puternică, iar tu controlezi modul în care sunt stocate și utilizate.';

  @override
  String get sttModelAccuracy => 'Acuratețe';

  @override
  String get whisperModelSizeBase => 'De bază';

  @override
  String get cloudTranscription => 'Transcriere în cloud';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Șterge modelul';

  @override
  String get deleteOnDeviceModelConfirm => 'Ștergi acest model?';

  @override
  String get onDeviceModelDownloaded => 'Descărcat';

  @override
  String get sttModelFaster => 'Mai rapid';

  @override
  String get sttFilterAuto => 'Automat';

  @override
  String get sttModelHigher => 'Mai mare';

  @override
  String get whisperModelSizeLarge => 'Mare';

  @override
  String get sttModelLower => 'Mai mică';

  @override
  String get whisperModelSizeMedium => 'Mediu';

  @override
  String get onDeviceModelDeleted => 'Model șters';

  @override
  String get onDeviceModelDownloadFailed => 'Descărcarea modelului a eșuat';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Descărcarea modelului Whisper a eșuat. Încercați din nou.';

  @override
  String get onDeviceModelDownloadSuccess => 'Model descărcat';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Modelul Whisper a fost descărcat cu succes';

  @override
  String get onDeviceModelSize => 'Dimensiunea modelului';

  @override
  String get sttNone => 'Niciunul';

  @override
  String get onDeviceTranscription => 'Transcriere pe dispozitiv';

  @override
  String get onDeviceTranscriptionDesc => 'Transcrierea este procesată local pe dispozitivul dvs.';

  @override
  String get sttModelSlower => 'Mai lent';

  @override
  String get whisperModelSizeSmall => 'Mic';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Furnizor vorbire-în-text';

  @override
  String get speechToTextProviderDesc => 'Selectați serviciul utilizat pentru transcriere';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Viteză';

  @override
  String get whisperModelSizeTiny => 'Foarte mic';

  @override
  String get transcriptionLanguage => 'Limba transcrierii';

  @override
  String get transcriptionLanguageDesc => 'Selectați limba pentru transcrierea vorbirii';

  @override
  String get whisperModel => 'Model Whisper';

  @override
  String get whisperModelDesc => 'Selectați modelul pentru transcrierea pe dispozitiv';

  @override
  String get downgradeToFreemiumTitle => 'Treceți la planul gratuit?';

  @override
  String get downgradeLimitationsHeading => 'Veți întâmpina aceste limitări:';

  @override
  String get downgradeLimitBattery => 'Consum de baterie de 7 ori mai mare';

  @override
  String get downgradeLimitQuality => 'Calitate a transcrierii cu 30% mai slabă';

  @override
  String get downgradeLimitDelay => 'Întârziere de 5-7 secunde';

  @override
  String get downgradeLimitSpeakers => 'Vorbitorii nu pot fi identificați';

  @override
  String get downgradeAnyway => 'Retrogradează oricum';

  @override
  String get googleCalendarNotConnected => 'Google Calendar neconectat';

  @override
  String get googleCalendarConnectPrompt =>
      'Conectați-vă Google Calendar pentru a asocia conversațiile cu evenimente din calendar.';

  @override
  String linkedToEvent(String title) {
    return 'Asociat cu „$title”';
  }

  @override
  String get failedToLinkCalendarEvent => 'Asocierea evenimentului din calendar a eșuat';

  @override
  String get thanksForYourFeedback => 'Mulțumim pentru feedback!';

  @override
  String get copyMessage => 'Copiază mesajul';

  @override
  String get searchSettings => 'Caută în setări';

  @override
  String get errorLoadingAudio => 'Eroare la încărcarea audio';

  @override
  String get rayBanMetaMicPickerTitle => 'Alege microfonul Ray-Ban Meta';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Selectează microfonul Bluetooth al ochelarilor. Muzica este întreruptă cât timp Omi îl folosește.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Nu s-au găsit microfoane Bluetooth. Conectează ochelarii în Configurările iPhone și încearcă din nou.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Microfoanele Bluetooth nu au putut fi încărcate. Verifică dacă Bluetooth este activat și încearcă din nou.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Nu s-a putut conecta la acel microfon. Asigură-te că este conectat în Configurările iPhone.';

  @override
  String get syncStatusTooOld => 'Prea veche pentru sincronizare — Omi nu o poate accepta';

  @override
  String get planSheetChooseYourPlan => 'Alege planul potrivit pentru tine.';

  @override
  String get availableOnMacMobileWeb => 'Disponibil pe Mac, mobil și web';

  @override
  String get popularBadge => 'POPULAR';

  @override
  String get worksOnDesktop => 'Funcționează pe desktop';

  @override
  String get noDesktopAccess => 'Nu funcționează pe desktop';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months luni / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count de luni gratuit',
      few: '$count luni gratuit',
      one: '$count lună gratuit',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi este gratuit, dar versiunea gratuită are limite care îți afectează experiența:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Întârziere de 5-7 secunde (nu în timp real)';

  @override
  String get downgradeToFreemiumAction => 'Treci la versiunea gratuită';

  @override
  String get getFreeUnlimitedAccess => 'Obține Omi Pro gratuit';

  @override
  String get shareDataForTraining => 'Partajează date pentru antrenare';

  @override
  String get yourRequestUnderReview => 'Cererea ta este în curs de examinare';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Actualizare necesară';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Instalează cea mai recentă aplicație Omi pentru a continua după migrarea contului.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Migrare în curs';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Contul tău este în curs de migrare. Funcțiile produsului sunt întrerupte până la finalizarea migrării.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Contul tău este în mentenanță după un rollback al migrării. Unele date mai noi pot fi izolate.';

  @override
  String get accountCutoverOpenStore => 'Deschide magazinul';

  @override
  String chatScopeAbout(String title) {
    return 'Despre: $title';
  }

  @override
  String get askAboutThisConversation => 'Întreabă despre asta';

  @override
  String get sendRawAudioToOmi => 'Trimite sunetul brut către Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Dacă dezactivezi această opțiune, nu se mai trimite o copie audio în timp real împreună cu transcrierea de la furnizorul tău. Întrebările vocale și alte funcții pot trimite în continuare audio către Omi.';

  @override
  String get findDevice => 'Găsește';

  @override
  String get diagnosticsShareFailed => 'Diagnosticul nu a putut fi partajat. Încearcă din nou.';

  @override
  String get appDisabledTitle => 'Această aplicație este dezactivată și nu poate fi instalată.';

  @override
  String get appDisabledWebhookFailures => 'Endpointul ei a eșuat 72 de ore la rând, așa că livrările au fost oprite.';

  @override
  String get appDisabledGeneric => 'A fost dezactivată de Omi.';

  @override
  String get appDisabledOwnerHint =>
      'Repară mai întâi endpointul — reactivarea verifică din nou fiecare URL configurat.';

  @override
  String get appReEnable => 'Reactivează';

  @override
  String get appReEnableFailedTitle => 'Reactivarea a eșuat';

  @override
  String get appReEnableFailedBody => 'Această aplicație nu a putut fi reactivată. Încearcă din nou.';

  @override
  String appDisabledOn(String date) {
    return 'Dezactivată pe $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Ultima eroare: $error.';
  }

  @override
  String get prerecordedTranscript => 'Preînregistrat';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant încă înregistrează, așa că sunetul stocat nu poate fi transferat. Apasă butonul Pendant pentru a opri înregistrarea, apoi sincronizează din nou.';

  @override
  String get pendantFullSyncBlocked =>
      'Spațiul de stocare al Pendantului este plin și acesta este încă în modul de înregistrare, așa că audio-ul stocat nu poate fi transferat. Apăsați butonul Pendantului pentru a opri înregistrarea, apoi sincronizați din nou.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Profilul vocal al lui $name';
  }

  @override
  String get play => 'Redă';

  @override
  String get redo => 'Înregistrează din nou';

  @override
  String get answerWithYourVoice => 'Răspunde cu vocea ta:';

  @override
  String get speechProfileTopicLocation => 'Unde locuiești?';

  @override
  String get speechProfileTopicWork => 'Cu ce te ocupi?';

  @override
  String get speechProfileTopicGoal => 'Care este obiectivul tău pe termen lung?';

  @override
  String get transcriptionNoAudio => 'Transcrierea nu primește audio';

  @override
  String get tapPlusToStartRecording => 'Atinge butonul de înregistrare pentru a începe înregistrarea';

  @override
  String get chatBlockTask => 'Sarcină';

  @override
  String get chatBlockGoal => 'Obiectiv';

  @override
  String get chatBlockConversation => 'Conversație';

  @override
  String get chatBlockMemory => 'Amintire';

  @override
  String get chatBlockPerson => 'Persoană';

  @override
  String get chatBlockUndone => 'Anulat';

  @override
  String get chatBlockUndoFailed => 'Modificarea nu a putut fi anulată';

  @override
  String get chatBlockQuestion => 'Întrebare';

  @override
  String get chatBlockOpenInGoals => 'Deschide în Obiective';

  @override
  String get chatBlockOpenConversation => 'Deschide conversația';

  @override
  String get chatBlockOpenInMemories => 'Deschide în Amintiri';

  @override
  String get chatBlockUnavailable => 'Nu mai este disponibil';

  @override
  String get chatBlockRecommendedNextSteps => 'Pașii următori recomandați';

  @override
  String get couldNotLoadMemories => 'Nu s-au putut încărca amintirile';

  @override
  String get couldNotLoadKnowledgeGraph => 'Nu s-a putut încărca graful de cunoștințe';

  @override
  String get speechToTextUnavailableDesc =>
      'Conversia vorbirii în text nu este disponibilă momentan. Verifică conexiunea la internet și setările de recunoaștere vocală ale dispozitivului, apoi încearcă din nou.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Pentru ca Omi să știe care este vocea ta — vorbește despre orice timp de aproximativ 5 secunde.';

  @override
  String get home => 'Acasă';

  @override
  String get failedToUpdateBaselineStatus => 'Nu s-a putut actualiza această amintire. Încearcă din nou.';

  @override
  String get unstarConversation => 'Elimină steaua conversației';

  @override
  String get moreOptions => 'Mai multe opțiuni';

  @override
  String get filterByDate => 'Filtrează după dată';

  @override
  String get memoryGraph => 'Graful amintirilor';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Voce pregătită pentru recunoaștere',
        'saved_sample_awaiting_embedding': 'Probă salvată; mai este necesară procesarea vocii',
        'not_learned': 'Vocea nu a fost învățată',
        'other': 'Starea vocii este necunoscută',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Etichetează și vorbirea ulterioară a acestui vorbitor';

  @override
  String get updateSummaryWithNewNames => 'Actualizează rezumatul cu numele noi';

  @override
  String get syncStatusUnsupportedAudio => 'Audio nu a putut fi citit — nu poate fi sincronizat';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Ce poți face pentru mine?',
        'goal': 'Ajută-mă să stabilesc un obiectiv',
        'activity': 'Rezumă activitatea mea recentă',
        'improve': 'Cum mă pot îmbunătăți?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Săptămâna viitoare';

  @override
  String get clearSearch => 'Șterge căutarea';

  @override
  String get filterBySpeaker => 'Filtrează după vorbitor';

  @override
  String get notNow => 'Nu acum';

  @override
  String get discard => 'Renunță';

  @override
  String get keepEditing => 'Continuă editarea';

  @override
  String get discardChangesTitle => 'Renunți la modificări?';

  @override
  String get discardChangesMessage => 'Modificările nesalvate se vor pierde.';

  @override
  String get pause => 'Pauză';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ștergi conversațiile ($count)?',
      one: 'Ștergi 1 conversație?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Se șterg și sarcinile, înregistrările audio și amintirile asociate. Amintirile pe care le-ai scris sau editat se păstrează.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Conversații șterse: $count',
      one: '1 conversație ștearsă',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Conversații mutate: $count',
      one: '1 conversație mutată',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Conversațiile nu au putut fi mutate';

  @override
  String discardedConversationTitle(String duration) {
    return 'Respinsă · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Conversațiile pe care le înregistrezi apar aici. Atinge butonul de înregistrare pe Acasă pentru a o înregistra pe prima.';

  @override
  String get conversationMap => 'Harta conversațiilor';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Conversații: $count',
      one: '1 conversație',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Sarcini: $count',
      one: '1 sarcină',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Înapoi 10 secunde';

  @override
  String get skipForward10Seconds => 'Înainte 10 secunde';

  @override
  String get failedToShareRecap => 'Rezumatul nu a putut fi distribuit';

  @override
  String get captureOfflineBuffering => 'Offline, se memorează';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Offline, se memorează · $minutes min';
  }

  @override
  String get memoryDetailsTitle => 'Amintire';

  @override
  String get editMemoryTitle => 'Editează amintirea';

  @override
  String get newMemoryTitle => 'Amintire nouă';

  @override
  String get memoryReadOnlyHint => 'Această amintire este păstrată ca istoric și nu poate fi editată.';

  @override
  String get openConversation => 'Deschide conversația';

  @override
  String get memoryGraphTitle => 'Graficul amintirilor';

  @override
  String get memoryReviewTitle => 'Ce am aflat azi';

  @override
  String get memoryReviewRight => 'Corect';

  @override
  String get memoryReviewWrong => 'Greșit';

  @override
  String get memoryReviewFix => 'Corectează';

  @override
  String get memoryReviewConfirmed => 'Confirmat.';

  @override
  String get memoryReviewDropped => 'Eliminată din amintirile tale.';

  @override
  String get memoryReviewUpdated => 'Actualizat.';

  @override
  String get memoryReviewSaveFailed => 'Nu s-a putut salva, încearcă din nou';

  @override
  String get indentTask => 'Indentează';

  @override
  String get outdentTask => 'Reduce indentarea';

  @override
  String get goalDeleted => 'Obiectiv șters';

  @override
  String get sharedTasksAcceptFailed =>
      'Nu s-au putut accepta aceste sarcini. Poate ai acceptat deja această partajare.';

  @override
  String get pausePlayback => 'Pauză';

  @override
  String get deleteSample => 'Șterge mostra';

  @override
  String get deletePersonTitle => 'Ștergi persoana?';

  @override
  String get deletePersonLabel => 'Șterge persoana';

  @override
  String get noPeopleYet => 'Nicio persoană încă';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ștergi $count sarcini?',
      one: 'Ștergi 1 sarcină?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count sarcini',
      one: '1 sarcină',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Sarcini nefinalizate: $count',
      one: 'Ai 1 sarcină nefinalizată',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Au fost adăugate $count sarcini în listă',
      one: 'A fost adăugată 1 sarcină în listă',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Adaugă $count sarcini',
      one: 'Adaugă 1 sarcină',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count sarcini',
      one: '1 sarcină',
    );
    return '$name a partajat $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Exportat în $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Termen: $date';
  }

  @override
  String get linkEvent => 'Asociază evenimentul';

  @override
  String get noCalendarEventsNearby => 'Nu s-au găsit evenimente în calendar în jurul acestei ore.';

  @override
  String get suggestedEvent => 'Sugerat';

  @override
  String get openInGoogleCalendar => 'Deschide în Google Calendar';

  @override
  String get shareWithAttendees => 'Distribuie participanților';

  @override
  String get unlinkCalendarEvent => 'Anulează asocierea evenimentului';

  @override
  String meetingNotesSubject(String title) {
    return 'Notițe: $title';
  }

  @override
  String get previousResult => 'Rezultatul anterior';

  @override
  String get nextResult => 'Rezultatul următor';

  @override
  String get playFromHere => 'Redă de aici';

  @override
  String get shareConversationQuestion => 'Distribui conversația?';

  @override
  String get conversationTasksEmptyMessage => 'Sarcinile din această conversație vor apărea aici.';

  @override
  String get noPendingTasks => 'Nicio sarcină în așteptare';

  @override
  String nCompleted(int count) {
    return '$count finalizate';
  }

  @override
  String get identifySpeaker => 'Identifică vorbitorul';

  @override
  String get couldNotLoadCheckout =>
      'Pagina de plată nu a putut fi încărcată. Verifică conexiunea și încearcă din nou.';

  @override
  String get phoneFreeCallLimitReached => 'Ai atins limita lunară de apeluri gratuite. Se resetează luna viitoare.';

  @override
  String get couldNotLoadImportHistory => 'Istoricul importurilor nu a putut fi încărcat';

  @override
  String get phoneCallButton => 'Apelează';

  @override
  String get searchContacts => 'Caută contacte';

  @override
  String get phoneContactsAccessTitle => 'Permite accesul la contacte';

  @override
  String get phoneSelectCountryTitle => 'Selectează țara';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Niciun număr verificat';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Verifică-ți numărul pentru a suna prin Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Numărul nu a putut fi șters';

  @override
  String get forgetDeviceConfirmTitle => 'Uitați dispozitivul?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi nu se va mai conecta la acest dispozitiv.';

  @override
  String get deviceForgottenMessage => 'Dispozitiv uitat';

  @override
  String get unpairDeviceConfirmTitle => 'Anulați asocierea dispozitivului?';

  @override
  String get rollBack => 'Revino';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Diagnosticarea dispozitivului Omi';

  @override
  String get diagnosticsFailBadge => 'Eșuat';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'reconectat în $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}z';
  }

  @override
  String durationAgo(String duration) {
    return 'acum $duration';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Urmează limba ta principală';

  @override
  String get creatorPayouts => 'Plăți pentru creatori';

  @override
  String get sttLanguageOverride => 'Suprascrie';

  @override
  String get sttUsePrimaryLanguage => 'Folosește limba principală';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Acest furnizor nu acceptă $language, așa că folosește $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'RAM detectată: $ram GB. Minim recomandat: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Model detectat: $model (mai vechi decât iPhone XS). Recunoașterea pe dispozitiv poate fi mai lentă.';
  }

  @override
  String get copyLogs => 'Copiază jurnalele';

  @override
  String get openProviderDocs => 'Deschide documentația';

  @override
  String get getApiKey => 'Obține cheia API';

  @override
  String get showApiKey => 'Afișează cheia API';

  @override
  String get hideApiKey => 'Ascunde cheia API';

  @override
  String removeVocabularyWord(String word) {
    return 'Elimină $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count cuvinte',
      one: '1 cuvânt',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Mai ai $remaining din $limit apeluri gratuite luna aceasta';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Mai ai $remaining din $limit apeluri gratuite luna aceasta · până la $minutes min fiecare';
  }

  @override
  String get appCreators => 'Creatori de aplicații';

  @override
  String get homeScreen => 'Ecran principal';

  @override
  String get phoneCalls => 'Apeluri telefonice';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Omite audio tăcut înainte de transcriere pentru a reduce costul.';

  @override
  String get flashCustomFirmware => 'Instalează firmware personalizat';

  @override
  String get flashCustomFirmwareDescription => 'Instalează versiuni de firmware personalizate';

  @override
  String get selectFirmwareZip => 'Selectează fișierul ZIP cu firmware';

  @override
  String get customFirmwareWarning =>
      'Firmware-ul personalizat poate defecta dispozitivul. Asigură-te că este o versiune validă de firmware Omi și nu deconecta dispozitivul în timpul actualizării.';

  @override
  String get firmwareFlashed => 'Firmware instalat';

  @override
  String get deviceWillRestart => 'Dispozitivul se va reporni.';

  @override
  String get exportFailedTryAgain => 'Exportul a eșuat. Încearcă din nou.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Dispozitiv: $deviceName';
  }

  @override
  String get keepSubscription => 'Păstrează abonamentul';

  @override
  String get couldNotLoadPage => 'Pagina nu a putut fi încărcată. Verifică conexiunea și încearcă din nou.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Pasul $current din $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Aceste sarcini partajate nu au fost găsite sau linkul a expirat.';

  @override
  String get sharedTasksUnknownSender => 'Cineva';

  @override
  String get allow => 'Permite';

  @override
  String get permissionAllowed => 'Permis';

  @override
  String get permissionBlockedHint => 'Dezactivat în Setări. Permite-l acolo pentru a folosi funcția.';

  @override
  String get useDifferentAccount => 'Folosește alt cont';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Pasul $current din $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Lasă Omi să ruleze câteva zile. Conversațiile, amintirile și sarcinile tale vor începe să se completeze.';

  @override
  String get cantFindDeviceHint =>
      'Nu găsești dispozitivul? Asigură-te că este pornit și aproape de telefon, apoi caută din nou.';

  @override
  String get scanAgain => 'Caută din nou';

  @override
  String get howToPair => 'Cum se asociază';

  @override
  String get contactSupportAction => 'Contactează asistența';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName este offline. Apasă butonul său ca să-l trezești, apoi încearcă din nou.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Baterie $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'Actualizează firmware-ul OmiGlass';

  @override
  String get deviceConnecting => 'Se conectează…';

  @override
  String get recordOptionsTip => 'Sfat: atinge săgeata de pe butonul de înregistrare pentru a înregistra un apel.';

  @override
  String get firmwareUpdateFailedTitle => 'Actualizarea a eșuat';

  @override
  String get firmwareUpdateFailedMessage =>
      'Actualizarea nu s-a încheiat. Dispozitivul are în continuare firmware-ul actual și poate fi folosit în siguranță. Ține-l încărcat și aproape de telefon, apoi încearcă din nou.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Actualizarea nu a putut fi descărcată, iar dispozitivul nu a fost modificat. Verifică conexiunea la internet, apoi încearcă din nou.';

  @override
  String get firmwareBatteryUnavailable =>
      'Nivelul bateriei nu este încă disponibil. Așteaptă puțin și reconectează dispozitivul dacă situația persistă.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Bateria este la $level%. Încarcă dispozitivul la cel puțin 30% înainte de actualizare.';
  }

  @override
  String get startUpdate => 'Pornește actualizarea';

  @override
  String get otaNotSupported => 'Acest firmware nu poate fi actualizat prin Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Nu s-a putut conecta la $deviceName. Ține-l pornit și aproape, apoi încearcă din nou.';
  }

  @override
  String get otaUpdateUnavailable => 'Această actualizare nu este disponibilă acum. Încearcă mai târziu.';

  @override
  String get otaStarting => 'Se pornește actualizarea…';

  @override
  String get otaStartFailed => 'Actualizarea nu a putut porni. Verifică numele și parola Wi-Fi, apoi încearcă din nou.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName repornește cu noul firmware.';
  }

  @override
  String get otaUpdateCancelled => 'Actualizare anulată';

  @override
  String get cancelUpdate => 'Anulează actualizarea';

  @override
  String get otaKeepNearby => 'În timpul actualizării, ține dispozitivul pornit și aproape și nu închide aplicația.';

  @override
  String get otaWifiConnecting => 'Conectare la Wi-Fi…';

  @override
  String get otaWifiConnected => 'Conectat la Wi-Fi';

  @override
  String get otaWifiFailed => 'Nu s-a putut conecta la Wi-Fi. Verifică numele rețelei și parola.';

  @override
  String get otaDownloadFailed => 'Descărcarea firmware-ului a eșuat. Verifică conexiunea Wi-Fi și încearcă din nou.';

  @override
  String get otaInstallFailed => 'Instalarea a eșuat. Dispozitivul are în continuare firmware-ul actual.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName a fost actualizat și va reporni singur.';
  }

  @override
  String get showPassword => 'Afișează parola';

  @override
  String get hidePassword => 'Ascunde parola';

  @override
  String get appNotFoundOrRemoved => 'Această aplicație nu mai este disponibilă';

  @override
  String get startupFailedTitle => 'Omi nu a putut porni';

  @override
  String get startupFailedMessage =>
      'Ceva nu a mers bine în timp ce Omi pornea. Verifică-ți conexiunea, apoi încearcă din nou.';

  @override
  String get startupFailedConfigMessage =>
      'Această versiune de Omi are o problemă de configurare. Nu este o problemă cu dispozitivul tău. Contactează asistența și include detaliile de mai jos.';

  @override
  String get discardRecordingTitle => 'Renunți la înregistrare?';

  @override
  String get discardRecordingMessage =>
      'Mostra ta vocală nu a fost încă salvată. Dacă pleci acum, aceasta va fi eliminată.';

  @override
  String get keepRecording => 'Continuă înregistrarea';

  @override
  String get view => 'Vezi';

  @override
  String appDataAccessTitle(String appName) {
    return 'Permiți accesul pentru $appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName va primi conversațiile, amintirile și înregistrările tale pe serverul dezvoltatorului său. Omi nu răspunde de modul în care sunt folosite acolo aceste date.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName a fost dezactivată';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count evaluări',
      one: '1 evaluare',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Captura $index din $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Chat cu $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Setări $appName';
  }

  @override
  String get appOptions => 'Opțiuni aplicație';

  @override
  String get cancelSubscriptionKeepAccessMessage =>
      'Păstrezi accesul până la sfârșitul perioadei de facturare curente.';

  @override
  String get chatSendMessage => 'Trimite mesajul';

  @override
  String get chatAddAttachment => 'Adaugă atașament';

  @override
  String get removeAttachment => 'Elimină atașamentul';

  @override
  String get chatRemoveSelectedText => 'Elimină textul citat';

  @override
  String get chatOfflineHint => 'Ești offline. Reconectează-te pentru a trimite mesaje.';

  @override
  String get chatReplyFailed => 'Omi nu a putut răspunde. Verifică conexiunea și încearcă din nou.';

  @override
  String disableAppNamed(String appName) {
    return 'Dezactivează $appName';
  }

  @override
  String get whatWentWrong => 'Ce nu a mers bine?';

  @override
  String get selectAReason => 'Alege un motiv';

  @override
  String get submit => 'Trimite';

  @override
  String get feedbackReasonTooVerbose => 'Prea lung';

  @override
  String get feedbackReasonIncorrect => 'Greșit sau inventat';

  @override
  String get feedbackReasonNotHelpful => 'Inutil sau irelevant';

  @override
  String get feedbackReasonIgnoredInstructions => 'Nu a urmat instrucțiunile';

  @override
  String get additionalFeedbackOptional => 'Feedback suplimentar (opțional)';

  @override
  String get helpful => 'Util';

  @override
  String daySummaryForDate(String date) {
    return 'Rezumatul zilei · $date';
  }

  @override
  String get chatStarterYesterday => 'Ce am făcut ieri?';

  @override
  String get chatStarterDoDifferently => 'Ce aș putea face diferit astăzi?';

  @override
  String get chatStarterTeachMe => 'Mă poți învăța ceva nou?';

  @override
  String get thinking => 'Mă gândesc';

  @override
  String get couldNotLoadWhatsNew => 'Nu s-au putut încărca noutățile';

  @override
  String get githubRepositoryUrl => 'URL depozit GitHub';

  @override
  String get githubRepositoryUrlHint => 'Link către depozitul codului sursă al aplicației';

  @override
  String get triggerEvents => 'Evenimente declanșatoare';

  @override
  String get noAppsInCategoryYet => 'Încă nu există aplicații în această categorie';

  @override
  String get scopes => 'Domenii de acces';

  @override
  String get aiAppGeneratorBannerTitle => 'Creează o aplicație cu AI dintr-o atingere';

  @override
  String get refreshManifest => 'Reîmprospătează manifestul';

  @override
  String versionLabel(String version) {
    return 'Versiunea $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ utilizatori';
  }

  @override
  String get discovery => 'Descoperire';

  @override
  String get chatBlockShowMore => 'Afișează mai mult';

  @override
  String get chatBlockShowLess => 'Afișează mai puțin';

  @override
  String get triggerEvent => 'Eveniment declanșator';

  @override
  String get webhookUrl => 'URL webhook';

  @override
  String get appHomeUrl => 'URL-ul paginii principale a aplicației';

  @override
  String get authUrl => 'URL de autentificare';

  @override
  String get setupCompletedUrl => 'URL de configurare finalizată';

  @override
  String get chatToolsManifestUrl => 'URL-ul manifestului instrumentelor de chat';

  @override
  String get invalidWebhookUrlError => 'Introdu un URL webhook valid';

  @override
  String get githubRepositoryUrlRequired => 'URL-ul depozitului GitHub este obligatoriu';

  @override
  String get removeScreenshot => 'Elimină captura de ecran';

  @override
  String get addScreenshot => 'Adaugă o captură de ecran';

  @override
  String get aiGenRegenerateIcon => 'Regenerează pictograma';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count aplicații',
      one: '1 aplicație',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Generează descrierea';

  @override
  String get selectImageFileTitle => 'Selectați un fișier imagine';

  @override
  String get selectThumbnailImageTitle => 'Selectați o imagine miniatură';

  @override
  String get appIdNotFoundError => 'ID-ul aplicației nu a fost găsit';

  @override
  String get manifestRefreshedSuccess => 'Manifestul a fost reîmprospătat cu succes';

  @override
  String get manifestRefreshFailed => 'Reîmprospătarea manifestului a eșuat';

  @override
  String get captureRecordingsSheetTitle => 'Înregistrările acestei conversații';

  @override
  String get captureRecordingSeparate => 'Separă…';

  @override
  String get captureRecordingSeparateTitle => 'Separi această înregistrare?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording va apărea ca o conversație separată și nu va mai fi grupată cu acest eveniment.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Separă';

  @override
  String get captureRecordingSeparateFailed => 'Nu s-a putut separa. Încearcă din nou.';

  @override
  String get captureRecordingOpenFailed => 'Această înregistrare nu a putut fi deschisă.';

  @override
  String get captureRecordingViewing => 'Vizualizezi această înregistrare';

  @override
  String captureRecordedBy(String devices) {
    return 'Înregistrat de $devices';
  }

  @override
  String get captureSourceDesktop => 'Computer';

  @override
  String get renameConversation => 'Redenumește';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Înregistrări: $count',
      one: '1 înregistrare',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Pandantiv';

  @override
  String get conversationDeveloperTools => 'Instrumente pentru dezvoltatori în conversații';

  @override
  String get conversationDeveloperToolsDescription =>
      'Afișează Copiază ID-ul conversației și Testează promptul în meniul conversației';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count alții',
      many: '$count alții',
      few: '$count alții',
      one: '1 altul',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Înregistrare și transcriere';

  @override
  String get notificationsAndDisplay => 'Notificări și afișare';

  @override
  String get helpAndAbout => 'Ajutor și despre';

  @override
  String get speakerTagPromptTitle => 'Ajută-l pe Omi să recunoască vocile';

  @override
  String get speakerTagPromptIsThisYou => 'Ai fost tu?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Este $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Cine este?';

  @override
  String get speakerTagPromptThatsMe => 'Sunt eu';

  @override
  String get speakerTagPromptNotMe => 'Nu sunt eu';

  @override
  String get speakerTagPromptSomeoneNew => 'Cineva nou';

  @override
  String get speakerTagPromptDontKnow => 'Cineva pe care nu-l cunosc';

  @override
  String get speakerTagPromptNotSure => 'Nu sunt sigur';

  @override
  String get speakerTagPromptPlayClip => 'Redă fragmentul';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Ține minte vocile persoanelor pe care le numești';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi păstrează o scurtă mostră de voce pentru a-i recunoaște data viitoare. Poți schimba asta oricând din Setări.';

  @override
  String get speakerTagPromptThanks => 'Mulțumim! Omi va recunoaște tot mai bine vocile.';

  @override
  String get speakerTagPromptNameHint => 'Numele persoanei';

  @override
  String get speakerTagPromptClipUnavailable => 'Fragmentul nu a putut fi redat';

  @override
  String get speakerTagPromptAnswerFailed => 'Nu s-a putut salva. Încearcă din nou.';

  @override
  String get voiceSettingsAskToTag => 'Cere-mi să etichetez vocile';

  @override
  String get voiceSettingsAskToTagSubtitle =>
      'Din când în când, Omi te întreabă cine vorbea în conversațiile tale recente';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Când numești pe cineva, Omi păstrează o scurtă mostră de voce pentru a-l recunoaște data viitoare';

  @override
  String get leaveBlank => 'Lăsați gol';

  @override
  String get mcpOAuthSetup =>
      'Pe claude.ai, adăugați un conector personalizat și lipiți URL-ul serverului. Dacă Claude solicită un Client ID OAuth avansat, utilizați valoarea de mai jos și lăsați secretul gol — nu folosiți niciodată cheia API MCP drept secret OAuth.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Adaugă la ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'Pe Claude Desktop → Settings → Connectors, adăugați un conector personalizat și lipiți URL-ul serverului. Dacă Claude solicită un Client ID OAuth avansat, utilizați valoarea de mai jos și lăsați secretul gol — nu folosiți niciodată cheia API MCP drept secret OAuth.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Transcrierile nu sunt disponibile, înregistrarea continuă pe dispozitiv și va fi procesată mai târziu';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Transcrieri în așteptare $pending/$total';
  }

  @override
  String get captureSourceCall => 'Apel';

  @override
  String get captureSourcePhoneMic => 'Microfonul telefonului';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Reia';

  @override
  String get finish => 'Finalizează';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Pandantiv în pauză · se reia când termini';

  @override
  String get pendantIsListeningTitle => 'Pandantivul tău ascultă';

  @override
  String get oneSourceAtATime => 'Omi înregistrează dintr-o singură sursă odată.';

  @override
  String get recordWithPhoneInstead => 'Înregistrează cu telefonul în schimb';

  @override
  String get pendantPausesUntilYouFinish => 'Pandantivul e în pauză până termini';

  @override
  String get pendantPausesDuringCall => 'Pandantivul e în pauză în timpul apelului';

  @override
  String get keepUsingPendant => 'Continuă cu pandantivul';

  @override
  String get recordWith => 'Înregistrează cu';

  @override
  String get moreWaysToRecord => 'Mai multe moduri de înregistrare';

  @override
  String get openCall => 'Deschide apelul';

  @override
  String get captureRecoveryBannerTitle => 'Omi nu trimite audio';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Opriți Transcribe Later pe pandantiv înainte de a înregistra cu telefonul.';

  @override
  String get captureNotTranscribing => 'Fără transcriere';

  @override
  String get captureAudioSavedTranscribesLater => 'Audio salvat, transcris mai târziu';

  @override
  String get captureBannerTryReconnect => 'Încearcă reconectarea';

  @override
  String get captureBannerRetrySync => 'Reîncearcă sincronizarea';

  @override
  String get captureWedgeBleExplanation =>
      'Legătura Bluetooth cu Omi-ul tău s-a blocat, deci audioul nu mai ajunge în aplicație. Omi continuă să înregistreze pe dispozitiv și se va sincroniza când legătura revine. Reîncercarea reconectează legătura; dacă continuă să eșueze, verifică dispozitivul în Setări > Dispozitiv.';

  @override
  String get captureConnecting => 'Se conectează…';

  @override
  String get captureNoAudioDetail => 'Pandantivul este conectat, dar niciun audio nu ajunge la telefonul tău';

  @override
  String get captureIngressNeedsReconnect => 'Audio nu ajunge la aplicație — reconectați-vă Omi';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Aplicația nu mai poate primi audio de la dispozitivul Omi și nu a reușit să recupereze conexiunea automat. Deconectează și reconectează dispozitivul — din setările dispozitivului sau stingându-l și repornindu-l. Audio salvat pe dispozitiv se va sincroniza mai târziu.';

  @override
  String get captureStillRecording => 'Înregistrarea continuă';

  @override
  String get captureMicInUseElsewhere => 'Microfonul e folosit de altă aplicație';

  @override
  String get captureMicInterruptedDetail =>
      'Un apel sau altă aplicație a preluat microfonul, așa că Omi nu poate asculta acum. Omi va relua singur când microfonul devine liber. Tot ce s-a înregistrat înainte este în siguranță.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Serviciul tău personalizat de transformare a vorbirii în text nu poate fi accesat. Omi păstrează sunetul pe acest telefon și îl trimite când serviciul revine. Nu se pierde nimic.';

  @override
  String get captureStarting => 'Se pornește…';

  @override
  String get capturePhoneStorageFull => 'Spațiul telefonului e plin';

  @override
  String get captureStorageAlmostFull => 'Spațiul e aproape plin';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name și alții';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Ascultă răspunsurile Omi';

  @override
  String get deviceOnboardingVoiceReplySample => 'Am înțeles. Următoarea întâlnire începe peste douăzeci de minute.';

  @override
  String get deviceOnboardingAllSetTitle => 'Totul este pregătit';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Atinge un rând pentru a-l verifica sau modifica.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'Când întrebați cu butonul, Omi își poate citi răspunsul cu voce tare.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Ascultă ultimul tău răspuns';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Redac ultimul răspuns...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Prin $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Prin difuzorul telefonului';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Prin ieșirea audio curentă';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Răspunsurile rămân pe ecran. Nu se vorbeste nimic.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Privat. Vorbește doar prin AirPods, Bluetooth sau căști cu fir.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Utilizează difuzorul telefonului când nu sunt conectate căști.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff =>
      'Omi va rămâne tăcut. Răspunsurile apar în continuare în aplicație.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device conectat. Omi va vorbi aici.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Nu există căști conectate. Omi rămâne tăcut până când conectați unele.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Redă prin $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Redă cu voce tare prin difuzorul telefonului.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Puteți schimba oricând acest lucru în $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Reluați acest tur oricând în $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Căști';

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
  String get usageMinutes => 'minute';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Sarcini';

  @override
  String get usageMonth => 'Luna aceasta';

  @override
  String get usageYear => 'Anul acesta';

  @override
  String get usageAll => 'Toate timpurile';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Aspect';

  @override
  String get appearanceSystem => 'Sistem';

  @override
  String get appearanceLight => 'Luminos';

  @override
  String get appearanceDark => 'Întunecat';

  @override
  String get chatDiscardRecording => 'Renunță';

  @override
  String get voiceQuestionNoSpeech => 'Nu am înțeles — încearcă din nou';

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
  String get searchPeople => 'Caută persoane';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Adaugă \"$query\" ca persoană nouă';
  }

  @override
  String showAllPeople(int count) {
    return 'Afișează toate cele $count persoane';
  }

  @override
  String chatGreeting(String name) {
    return 'Salut $name, întreabă orice';
  }

  @override
  String get activity => 'Activitate';

  @override
  String get places => 'Locuri';

  @override
  String get recaps => 'Rezumate';

  @override
  String get recent => 'Recente';

  @override
  String get searchPartialFailure => 'Unele rezultate nu au putut fi încărcate';

  @override
  String get peopleSearchPlaceholder => 'Caută persoane';

  @override
  String get peopleNotHeardYet => 'Încă neauzit';

  @override
  String get peopleRecent => 'Recente';

  @override
  String get deletePeopleMessage =>
      'Aceasta le elimină mostrele vocale și nu poate fi anulată. Replicile lor din conversațiile trecute devin vorbitori fără nume.';

  @override
  String get personTalkTime => 'Timp de vorbire';

  @override
  String get personLastHeard => 'Ultima ascultare';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ștergi persoane: $count?',
      one: 'Ștergi 1 persoană?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Necesită voce';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Persoane: $count',
      one: '1 persoană',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Nicio persoană potrivită';

  @override
  String get deselectAll => 'Deselectează tot';

  @override
  String get voiceRecognitionSettings => 'Recunoaștere vocală';

  @override
  String get greetingMorning => 'Bună dimineața';

  @override
  String get greetingAfternoon => 'Bună ziua';

  @override
  String get greetingEvening => 'Bună seara';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Ce vrei să afli?';

  @override
  String get askSuggestDecide => 'Ce am decis azi?';

  @override
  String get askSuggestOwe => 'Ce le mai datorez oamenilor?';

  @override
  String get askSuggestNotice => 'Ce a observat Omi?';

  @override
  String get pastChats => 'Conversații anterioare';

  @override
  String get newChat => 'Conversație nouă';

  @override
  String get startFresh => 'Începe de la capăt';

  @override
  String get noPastChats => 'Conversațiile tale cu Omi apar aici.';

  @override
  String get deleteChatQuestion => 'Ștergi această conversație?';

  @override
  String get deleteChatMessage => 'Dispare definitiv din conversațiile anterioare.';

  @override
  String get deleteChat => 'Șterge conversația';

  @override
  String get appsAskWith => 'Întreabă Omi cu';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count conversații azi.',
      one: '1 conversație azi.',
      zero: 'Nicio conversație azi.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Ce era pe ecran';

  @override
  String get meetingScreenshotFallbackCaption => 'Captură de ecran din această întâlnire';

  @override
  String get deleteMeetingScreenshotTitle => 'Ștergi captura de ecran?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Captura de ecran va fi eliminată din nota acestei întâlniri. Acțiunea nu poate fi anulată.';

  @override
  String get conversationSummaryFailed => 'Rezumatul a eșuat';

  @override
  String get reconnectionsRecent => 'Reconectări (ultimele 7 zile)';

  @override
  String get failedConnections => 'Conexiuni eșuate';

  @override
  String get failedConnectionsRecent => 'Conexiuni eșuate (ultimele 7 zile)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count de la asociere';
  }

  @override
  String get peopleFilterLowConfidence => 'Încredere scăzută';

  @override
  String get peopleFilterPinned => 'Fixate';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count fixate',
      one: '1 fixată',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Confirmat';

  @override
  String get confidenceLikely => 'Probabil';

  @override
  String get confidenceUnverified => 'Neverificat';

  @override
  String confidenceMeterLabel(String level) {
    return 'Încredere: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ai etichetat de $count ori',
      one: 'Ai etichetat o dată',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ales la $count sugestii',
      one: 'Ales la o sugestie',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ai confirmat $count etichete automate',
      one: 'Ai confirmat o etichetă automată',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Etichetată automat, nu este confirmată încă';

  @override
  String get confidenceReasonNeverConfirmed => 'Niciodată confirmat';

  @override
  String get confidenceReasonCorrected => 'Ai corectat potrivirea';

  @override
  String get confidenceReasonVoiceReady => 'voce salvată';

  @override
  String get confidenceReasonNeedsVoice => 'nu există încă o mostră de voce';

  @override
  String get confidenceReasonNotHeard => 'încă neauzit';

  @override
  String get confidenceSheetTitle => 'Încredere';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi recunoaște vocea lui $name, iar tu ai confirmat asta.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi de obicei recunoaște vocea lui $name, dar ai confirmat-o doar de câteva ori.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Nu ai etichetat sau confirmat încă pe $name, așa că Omi nu este sigur că îi cunoaște vocea.';
  }

  @override
  String get confidenceEvidenceHeader => 'Dovezi';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Etichetat de tine în $count conversații',
      one: 'Etichetat de tine într-o conversație',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Da la $count sugestii',
      one: 'Da la o sugestie',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ales la $count sugestii',
      one: 'Ales la o sugestie',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ai confirmat $count etichete automate',
      one: 'Ai confirmat o etichetă automată',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ai schimbat $count etichete automate pe altcineva',
      one: 'Ai schimbat o etichetă automată pe altcineva',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count etichete automate neconfirmate încă',
      one: 'O etichetă automată neconfirmată încă',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Eșantion de voce pregătit';

  @override
  String get evidenceNoVoice => 'Încă nu există eșantion de voce';

  @override
  String get evidenceNotHeard => 'Încă neauzit într-o conversație';

  @override
  String get evidenceNothing => 'Nu ai etichetat sau confirmat încă această persoană';

  @override
  String get effectCountsALot => 'Ajută mult';

  @override
  String get effectCounts => 'Ajută';

  @override
  String get effectCountsALittle => 'Ajută puțin';

  @override
  String get effectBarelyCounts => 'Abia ajută';

  @override
  String get effectCountsAgainst => 'Dăunează';

  @override
  String get effectNeeded => 'Necesar pentru Confirmat';

  @override
  String get confidenceToReachConfirmed => 'Pentru a ajunge la Confirmat';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi are nevoie și de un eșantion de voce al lui $name. Etichetează persoana cu „Ține minte vocile” activat.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name este Confirmat. Nu mai trebuie să faci nimic.';
  }

  @override
  String get confidenceFootnote =>
      'Etichetele și confirmările tale contează cel mai mult. Etichetele automate contează puțin până le confirmi.';

  @override
  String get personWhyConfidence => 'De ce?';

  @override
  String pinPersonTitle(String name) {
    return 'Fixează: $name';
  }

  @override
  String get pinAction => 'Fixează';

  @override
  String get unpinAction => 'Desprinde';

  @override
  String personPinnedToast(String name) {
    return 'Fixat: $name';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'Fixare eliminată: $name';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'De ce $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Ștergi $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return 'Persoana $name este fixată. Eșantioanele ei de voce vor fi șterse, Omi nu o va mai recunoaște, iar transcrierile anterioare o vor arăta ca vorbitor fără nume. Acțiunea nu poate fi anulată.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Șterge $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count persoane despre care Omi nu e sigur',
      one: 'O persoană despre care Omi nu e sigur',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody =>
      'Mai ales nume înțelese greșit. Revizuiește-le și șterge-le pe cele care nu sunt reale.';

  @override
  String get reviewAction => 'Revizuiește';

  @override
  String get cleanUpTitle => 'Curățare';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi nu e sigur în privința acestor persoane ($count). Cele mai multe sunt nume înțelese greșit din transcrieri. Debifează-le pe cele pe care vrei să le păstrezi.',
      one: 'Omi nu e sigur în privința acestei persoane. Debifeaz-o ca s-o păstrezi.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Persoanele fixate nu sunt incluse niciodată în curățare.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Șterge $count persoane',
      one: 'Șterge o persoană',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count persoane șterse',
      one: 'O persoană ștearsă',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Nimic de curățat';

  @override
  String get cleanUpNothingMessage => 'Momentan Omi nu are dubii despre nimeni.';

  @override
  String get selectAllSkipsPinned => '„Selectează tot” omite persoanele fixate. Șterge-le pe rând din pagina lor.';

  @override
  String get pinnedNotSelectable => 'Fixată, nu poate fi selectată';

  @override
  String get ignoredVoicesTitle => 'Voci ignorate';

  @override
  String get ignoredVoicesSubtitle => 'TV, podcasturi și alte voci marcate ca „Nu e o persoană”';

  @override
  String get ignoredVoicesEmpty => 'Nicio voce ignorată';

  @override
  String get restoreAction => 'Restaurează';

  @override
  String get voiceRestoredToast => 'Omi te poate întreba din nou despre această voce';

  @override
  String get speakerTagPromptSomeoneElse => 'Altcineva…';

  @override
  String get speakerTagPromptNotAPerson => 'Nu e o persoană';

  @override
  String get speakerTagPromptNotSureAction => 'Nu știu';

  @override
  String get speakerTagPromptThatsMeAction => 'Sunt eu';

  @override
  String get speakerTagPromptClosestVoices => 'Cele mai apropiate voci';

  @override
  String get speakerTagPromptRecentPeople => 'Persoane cu care ai vorbit recent';

  @override
  String get voiceMatchClose => 'Potrivire apropiată';

  @override
  String get voiceMatchPossible => 'Potrivire posibilă';

  @override
  String get voiceMatchWeak => 'Potrivire slabă';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Potrivire vocală: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Răspunsul tău îl ajută pe Omi să recunoască această voce data viitoare.';

  @override
  String get speakerTagPromptHintOwner => 'Răspunsul tău etichetează doar fragmentul redat.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Salvat ca $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Salvat ca tine';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi nu te va mai întreba despre această voce';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Etichetat ca $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Etichetat ca tine';

  @override
  String get speakerTagPromptNotAPersonToast => 'Marcat ca „Nu e o persoană”';

  @override
  String get speakerTagPromptRejectedToast => 'Etichetă eliminată';

  @override
  String get whoIsItTitle => 'Cine e?';

  @override
  String get newPersonEllipsis => 'Persoană nouă…';

  @override
  String addNamedPersonAction(String name) {
    return 'Adaugă „$name”';
  }

  @override
  String get everyoneHeader => 'Toți';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Se aplică tuturor replicilor acestui vorbitor';

  @override
  String get collapseAction => 'Restrânge';

  @override
  String get speakerTagPromptNotMeAction => 'Nu sunt eu';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Etichetează-i în încă $count conversații.',
      one: 'Etichetează-i în încă 1 conversație.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Activați Omi în Comenzi rapide → Siri. Spuneți „$askPhrase” sau „$questionPhrase”, apoi puneți-vă întrebarea.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Puteți spune și „$searchPhrase for what I did today”.';
  }

  @override
  String get updateOmi => 'Actualizați Omi';

  @override
  String updateVersionReady(String version) {
    return 'Versiunea $version este gata';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version este gata';
  }

  @override
  String get updateAvailableTitle => 'Actualizare disponibilă';

  @override
  String get updateAvailableMessage => 'O versiune nouă de Omi este gata, cu remedieri și îmbunătățiri.';

  @override
  String get updateRequiredTitle => 'Actualizare necesară';

  @override
  String get updateRequiredMessage =>
      'Această versiune de Omi nu mai este acceptată. Actualizați pentru a continua înregistrarea și sincronizarea.';

  @override
  String get exportingAllData => 'Se exportă datele tale… Ține Omi deschis; conturile mari pot dura câteva minute.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Vorbitori: $count',
      one: '1 vorbitor',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Eliminare automată a copiilor sincronizate';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Copiile sincronizate se șterg după $days zile';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Șterge copiile locale la $days zile după sincronizare. Copiile din cloud sunt păstrate.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Rânduri etichetate: $count',
      one: '1 rând etichetat',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Voce învățată',
        'pending': 'Se învață vocea…',
        'disabled': 'Salvarea vocii este dezactivată',
        'other': 'Vocea nu a fost încă învățată',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi va recunoaște persoana $name data viitoare.',
        'pending': 'Durează câteva secunde.',
        'disabled': 'Activează salvarea vocilor în Setări ca Omi să poată recunoaște persoana $name.',
        'other': 'Omi are nevoie de mai multă vorbire clară de la $name și va continua să încerce.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Găsită în conversații anterioare: $count',
      one: 'Găsită într-o conversație anterioară',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Probabil',
        'soundsLike': 'Sună ca $name',
        'notPerson': 'Nu este $name',
        'alsoTitle': 'Este și aceasta $name?',
        'alsoBody': 'Omi a găsit aceeași voce în conversații anterioare.',
        'confirmed': 'Ai confirmat această etichetă',
        'other': 'Revizuiește',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration din această voce';
  }

  @override
  String get findDeviceNoneTitle => 'Nu am putut găsi Omi-ul tău';

  @override
  String get findDeviceNoneMessage => 'Pornește-l și ține-l aproape de telefon.';

  @override
  String get startupFailedDetails => 'Detalii';

  @override
  String get couldNotLoadApiKeys => 'Cheile API nu au putut fi încărcate.';

  @override
  String get speakerTagPromptNoAction => 'Nu…';

  @override
  String get diagnosticsRightNow => 'Acum';

  @override
  String get diagnosticsLast7Days => 'Ultimele 7 zile';

  @override
  String get diagnosticsConnectedFor => 'Conectat de';

  @override
  String get diagnosticsVerdictReconnects => 'Se reconectează singur';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Întreruperi scurte, revine în aproximativ $duration de fiecare dată';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Nicio întrerupere săptămâna aceasta';

  @override
  String get diagnosticsVerdictTrouble => 'Probleme de conectare';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Conexiuni eșuate în ultimele 24 de ore: $count';
  }

  @override
  String get diagnosticsDrops => 'Întreruperi';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'aproximativ $count pe oră';
  }

  @override
  String get diagnosticsLongestGap => 'Cea mai lungă întrerupere';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'De la asociere: $drops reconectări, $failed conexiuni eșuate.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Ultimele $duration';
  }

  @override
  String get chatReplyOffline => 'Nu se poate conecta. Verifică-ți conexiunea și încearcă din nou.';

  @override
  String get chatReplyServerError => 'Ceva a mers prost de partea noastră. Încearcă din nou.';

  @override
  String get chatReplyTimeout => 'Răspunsul a durat prea mult. Încearcă din nou.';

  @override
  String get chatReplyNotSignedIn => 'Nu ești conectat. Conectează-te și încearcă din nou.';

  @override
  String get chatAppsLoadFailed => 'Nu s-au putut încărca aplicațiile de chat. Încearcă din nou.';

  @override
  String get assistantVoiceSettingsTitle => 'Voce';

  @override
  String get assistantVoice => 'Vocea asistentului';

  @override
  String get voiceSharedAcrossDevices => 'Vocea aleasă este partajată între mobil și desktop.';

  @override
  String get readChatRepliesAloud => 'Citește răspunsurile din chat cu voce tare';

  @override
  String get readChatRepliesAloudDescription => 'Vorbește doar când \"Răspuns vocal\" permite.';

  @override
  String get voicePreviewSample => 'Bună, sunt Omi. Aceasta este vocea mea.';

  @override
  String get peopleStatsIncomplete => 'Numărătorile pot fi incomplete.';

  @override
  String get previousDay => 'Ziua precedentă';

  @override
  String get nextDay => 'Ziua următoare';

  @override
  String noTasksOnDate(Object date) {
    return 'Nicio sarcină pe $date';
  }

  @override
  String get reprocessingConversationProgress => 'Se reprocesează conversația…';

  @override
  String get conversationReprocessed => 'Conversație actualizată';

  @override
  String get loadingTranscript => 'Se încarcă transcrierea…';

  @override
  String get transcriptLoadFailed => 'Transcrierea nu a putut fi încărcată.';

  @override
  String get processingConversationProgress => 'Se procesează conversația…';

  @override
  String get conversationProcessingFailedMessage => 'Această conversație nu a putut fi procesată.';

  @override
  String get waitForReprocessing => 'Așteaptă finalizarea reprocesării.';

  @override
  String get unnamedSpeakerLabel => 'Vorbitor';

  @override
  String get unresolvedSpeakersNotice =>
      'Etichetele vorbitorilor s-ar putea să nu corespundă între înregistrările din această conversație.';

  @override
  String get unresolvedSpeakersTitle => 'Despre etichetele vorbitorilor';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi nu a putut distinge celelalte voci între înregistrări. Atingeți o etichetă de vorbitor pentru a numi cine vorbește.';

  @override
  String get nameSpeakerTitle => 'Denumiți vorbitorul';

  @override
  String get playbackPreparingAudio => 'Se pregătește audio…';

  @override
  String get playbackBackToCurrent => 'Înapoi la curent';

  @override
  String get playbackAudioUnavailable => 'Audio indisponibil';

  @override
  String get playbackAudioLoadFailed => 'Audio nu a putut fi încărcat';

  @override
  String get playbackAudioNetworkFailed => 'Verificați conexiunea';

  @override
  String get dismiss => 'Ascunde';

  @override
  String get showOnLockScreen => 'Afișează pe ecranul de blocare';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Acest cont este în curs de ștergere. Conectează-te cu alt cont sau așteaptă câteva minute și încearcă din nou.';

  @override
  String get onboardingSetupTitle => 'Se configurează Omi';

  @override
  String get onboardingSetupSubtitle => 'Dă-i lui Omi un moment să se personalizeze';

  @override
  String get onboardingSetupStepWorkspace => 'Se pregătește spațiul tău de lucru';

  @override
  String get onboardingSetupStepLanguage => 'Se ajustează transcrierea pentru limba ta';

  @override
  String get onboardingSetupStepMemory => 'Se configurează memoria ta';

  @override
  String get onboardingSetupStepDevices => 'Se conectează dispozitivele tale';

  @override
  String get onboardingSetupStepPersonalize => 'Se personalizează experiența ta';

  @override
  String get onboardingRatingPromptTitle => 'Îți place Omi?';

  @override
  String get onboardingRatingPromptYes => 'Da';

  @override
  String get onboardingRatingPromptNo => 'Nu';

  @override
  String get partialRecording => 'Înregistrare parțială';

  @override
  String get importTranscriptFiles => 'Fișiere de transcriere';

  @override
  String get importTranscriptFilesDescription => 'Selectează transcrieri SRT, VTT sau TXT ori o arhivă ZIP cu ele';

  @override
  String get importTooManyAttempts => 'Prea multe importuri în acest moment. Încearcă din nou mai târziu.';

  @override
  String get importFileTooLarge => 'Acest fișier este prea mare pentru a fi importat.';

  @override
  String get importUnsupportedFileType => 'Acest tip de fișier nu poate fi importat.';

  @override
  String get reviewTitle => 'Revizuire';

  @override
  String get reviewEntryTitle => 'Întrebări pentru tine';

  @override
  String reviewRemaining(int count) {
    return 'Mai sunt $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Cine a spus asta?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Aceeași persoană cu „$name”?';
  }

  @override
  String get reviewSpellingContext => 'Contextul conversației';

  @override
  String get reviewQuestionSpelling => 'Cum se scrie asta?';

  @override
  String get reviewPlayClip => 'Redă clipul';

  @override
  String get reviewStopClip => 'Oprește clipul';

  @override
  String get reviewOpenDetailsHint => 'Deschide detaliile';

  @override
  String get reviewAnswerMe => 'Eu';

  @override
  String get reviewAnswerOther => 'Altcineva';

  @override
  String get reviewAddTask => 'Adaugă sarcina';

  @override
  String get reviewAnswerFailed => 'Răspunsul tău nu a putut fi salvat. Încearcă din nou.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Acest răspuns etichetează $count conversații';
  }

  @override
  String get reviewUnknownSpeaker => 'Vorbitor necunoscut';

  @override
  String get reviewNewPersonName => 'Numele lui';

  @override
  String get reviewSomeoneElse => 'Altcineva…';

  @override
  String get reviewConfirm => 'Confirmă';

  @override
  String reviewConfirmPerson(String name) {
    return 'Confirmă $name';
  }

  @override
  String get reviewNotSure => 'Nu sunt sigur';

  @override
  String get reviewOpenConversation => 'Conversație';

  @override
  String get reviewTaskField => 'Sarcină';

  @override
  String get reviewDue => 'Termen';

  @override
  String get reviewNoDate => 'Niciunul';

  @override
  String get reviewProject => 'Proiect';

  @override
  String get reviewReasonAlreadyDone => 'Deja făcută';

  @override
  String get reviewReasonNotMine => 'Nu e a mea';

  @override
  String get reviewReasonNotUseful => 'Nu e utilă';

  @override
  String get reviewYesMerge => 'Da, îmbină';

  @override
  String reviewConversationCount(int count) {
    return 'Conversații: $count';
  }

  @override
  String get reviewSpellingCustom => 'Scrie-l';

  @override
  String get reviewLoadFailed => 'Întrebările tale nu au putut fi încărcate.';

  @override
  String get reviewCaughtUpTitle => 'Nimic de răspuns';

  @override
  String get reviewCaughtUpBody => 'Omi te va întreba aici doar când are nevoie de tine.';

  @override
  String get reviewRecentChanges => 'Modificări recente';

  @override
  String get reviewChangeAfter => 'După';

  @override
  String get reviewChangeBefore => 'Înainte';

  @override
  String get reviewChangeRemoved => 'Eliminat din lista activă';

  @override
  String get reviewChangesIntro => 'Ce a schimbat Omi singur în ultimele 30 de zile. Anulează orice pare greșit.';

  @override
  String get reviewChangeUndone => 'Anulat. Omi nu va mai face asta singur.';

  @override
  String get reviewChangeFailed => 'Modificarea nu a putut fi actualizată. Încearcă din nou.';

  @override
  String get reviewChangesLoadFailed => 'Modificările recente nu au putut fi încărcate.';

  @override
  String get reviewNoChangesTitle => 'Nicio modificare încă';

  @override
  String get reviewNoChangesBody => 'Când Omi îți ordonează notițele, modificările apar aici.';

  @override
  String get reviewChangesSectionTerms => 'Nume și termeni';

  @override
  String get reviewChangesSectionTitles => 'Titluri și rezumate';

  @override
  String get reviewChangesSectionOther => 'Alte modificări';

  @override
  String get reviewChangeUndoAll => 'Anulează tot';

  @override
  String get reviewChangeViewConversation => 'Vezi conversația';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Nu s-au putut anula $failed din $total. Încearcă din nou.';
  }

  @override
  String get reviewShowMore => 'Arată mai multe';

  @override
  String get entityKeptCurrent => 'Menținut la zi de Omi';

  @override
  String get entityNotRight => 'Nu e corect?';

  @override
  String get entityCorrectionTitle => 'Ce nu e corect?';

  @override
  String get entityCorrectionHint => 'Spune-i lui Omi ce să corecteze';

  @override
  String get entityCorrectionSaved => 'Mulțumim. Omi va corecta.';

  @override
  String get entityCorrectionFailed => 'Corectarea nu a putut fi trimisă. Încearcă din nou.';

  @override
  String get entityLoadFailed => 'Această pagină nu a putut fi încărcată.';

  @override
  String get entityProject => 'Proiect';

  @override
  String get entityProjects => 'Proiecte';

  @override
  String get entityDecisions => 'Decizii';

  @override
  String get entityOpenTasks => 'Sarcini deschise';

  @override
  String get entityOpenThreads => 'Subiecte deschise';

  @override
  String entityWaitingOn(String name) {
    return 'Se așteaptă $name';
  }

  @override
  String entityDue(String date) {
    return 'Termen: $date';
  }

  @override
  String get entityWhatOmiKnows => 'Ce știe Omi';

  @override
  String get entityRecentConversations => 'Conversații recente';

  @override
  String get tasksNoProject => 'Fără proiect';

  @override
  String get tasksGroupByProject => 'Grupează după proiect';

  @override
  String get tasksGroupByDate => 'Grupează după dată';

  @override
  String get dreamReportTitle => 'Raport Dream';

  @override
  String get dreamReportLiveBanner => 'Dream aplică singur aceste modificări. Le poți anula din Modificări recente.';

  @override
  String get dreamReportRunNow => 'Rulează acum';

  @override
  String get dreamReportRunLimit => 'Nu mai ai rulări manuale azi';

  @override
  String get dreamReportRunInProgress => 'O rulare este deja în desfășurare. Încearcă din nou peste un minut.';

  @override
  String get dreamReportRunFailed => 'Nu s-a putut rula Dream. Încearcă din nou.';

  @override
  String get dreamReportIdle => 'Încă nu e nimic nou de verificat.';

  @override
  String get dreamReportLoadFailed => 'Nu s-a putut încărca raportul Dream.';

  @override
  String get dreamReportEmptyTitle => 'Încă nu există rulări';

  @override
  String get dreamReportEmptyBody =>
      'Dream efectuează o verificare în fundal odată ce se acumulează activitate nouă, sau ori de câte ori apeși Rulează acum.';

  @override
  String get dreamReportScheduled => 'Programată';

  @override
  String get dreamReportManual => 'Manuală';

  @override
  String dreamReportFailed(String error) {
    return 'Eșuată ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Oprită la limita de timp';

  @override
  String get dreamReportNothingFound => 'Nimic de remediat';

  @override
  String get dreamReportWouldFix => 'Ar remedia';

  @override
  String get dreamReportFixed => 'Remediat';

  @override
  String get dreamReportWouldAsk => 'Te-ar întreba';

  @override
  String get dreamReportWouldSuggestTasks => 'Ar sugera sarcini';

  @override
  String get dreamReportLearnedWords => 'Cuvinte învățate';

  @override
  String get dreamReportDeletedItem => 'Element șters';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Au mai rămas $count de rulări manuale azi',
      one: 'A mai rămas 1 rulare manuală azi',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes de remedieri',
      one: '1 remediere',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks de sugestii',
      one: '1 sugestie',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Răspuns salvat pentru acest fragment.';

  @override
  String get pinPersonDescription =>
      'Persoanele fixate rămân în partea de sus a listei tale de Persoane și nu sunt eliminate de Curățare.';

  @override
  String get chatAppsProblemFailed => 'Ceva nu a mers bine. Încearcă din nou.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app este conectat';
  }

  @override
  String get chatAppsRefreshFailed => 'Nu am putut reîmprospăta. Afișăm ce am văzut ultima dată.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Doar pentru citire. Răspunde-i lui Omi în $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Mulțumim. WhatsApp va apărea aici când este gata.';

  @override
  String get chatAppsUseTelegramForNow => 'Folosește Telegram deocamdată';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Nu am putut deschide $app. Verifică dacă este instalată și încearcă din nou.';
  }

  @override
  String get chatAppsTryPromise => 'Ce i-am promis lui Sam ieri?';

  @override
  String get chatAppsDoesSave => 'Salvează amintiri și îți gestionează sarcinile';

  @override
  String get chatAppsOnTheList => 'Pe listă';

  @override
  String get chatAppsNoChatsTitle => 'Încă nu există conversații';

  @override
  String chatAppsInChannel(String app) {
    return 'În $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi va deschide Telegram cu un link privat, doar pentru tine.';

  @override
  String get chatAppsOpenMessages => 'Deschide Mesaje';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Deconectezi $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Sănătatea, banii și tot ce ai marcat ca privat rămân în afara aplicațiilor de chat.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Trimite-i lui Omi un mesaj de pe numărul pe care vrei să-l folosești. Codul din el leagă acel număr de contul tău.';

  @override
  String get chatAppsWhatsAppMessage => 'Lucrăm să aducem Omi pe WhatsApp. Va apărea aici când este gata.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Conversațiile tale cu Omi din $app apar aici.';
  }

  @override
  String get chatAppsViewChats => 'Vezi conversațiile';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi nu va mai răspunde în $app și va șterge istoricul conversațiilor păstrat pentru ea. Mesajele deja existente în $app rămân acolo.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Aceste conversații sunt doar pentru citire aici. Răspunde în $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Adaugă Omi în Contacte';

  @override
  String get chatAppsProPerkContext => 'Omi își amintește contextul în toate aplicațiile';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram și iMessage funcționează acum, cu aceleași amintiri și sarcini.';

  @override
  String get chatAppsComingLater => 'În curând';

  @override
  String get chatAppsProblemRateLimited => 'Prea multe încercări. Așteaptă un minut și încearcă din nou.';

  @override
  String get chatAppsMessage => 'Mesajul';

  @override
  String chatAppsOpenApp(String app) {
    return 'Deschide $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Configurează din două atingeri';

  @override
  String get chatAppsLoadFailedTitle => 'Nu am putut încărca aplicațiile de chat';

  @override
  String get chatAppsInsights => 'Perspective de la Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Dezactivat: le vezi doar în $app.';
  }

  @override
  String get chatAppsProPerkText => 'Trimite mesaje lui Omi din Telegram și iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Trimite un mesaj vocal și Omi îți va răspunde.';

  @override
  String get chatAppsPartOfPro => 'Aplicațiile de chat fac parte din Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Mesaje';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram pe alt dispozitiv?';

  @override
  String get chatAppsHeroMessage =>
      'Întreabă despre ziua ta, salvează amintiri și gestionează sarcini din Telegram sau iMessage. Conversațiile rămân în aplicația pe care o folosești, iar Omi își amintește peste tot ce ați discutat.';

  @override
  String get chatAppsTryRemind => 'Amintește-mi să o sun pe mama duminică';

  @override
  String get chatAppsChannelsTitle => 'Aplicații de chat';

  @override
  String get chatAppsDoesAnswer => 'Răspunde la întrebări despre conversațiile și amintirile tale';

  @override
  String chatAppsChannelChats(String app) {
    return 'Conversații $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'INCLUS ÎN OMI PRO';

  @override
  String get chatAppsLink => 'Linkul';

  @override
  String get chatAppsNeverMessagesOthers => 'Nu trimite niciodată mesaje altor persoane în locul tău';

  @override
  String get chatAppsNotConnectedTitle => 'Neconectat';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Conversațiile tale cu Omi sunt stocate și de Telegram. Omi răspunde doar ție, niciodată altor persoane, iar te poți deconecta oricând.';

  @override
  String get chatAppsProblemOffline => 'Ești offline. Verifică conexiunea și încearcă din nou.';

  @override
  String get chatAppsIMessageSubtitle => 'Trimite mesaje lui Omi de pe numărul tău de telefon';

  @override
  String get chatAppsPrivateMemories => 'Păstrează amintirile private în aplicație';

  @override
  String get chatAppsConnectTelegramTitle => 'Conectează Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Lasă-l pe Omi să-ți trimită aici un rezumat sau o perspectivă.';

  @override
  String get chatAppsTelegramWaiting => 'Așteptăm să atingi Start în Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'Vorbește cu Omi din aplicațiile pe care le folosești deja în fiecare zi.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Conectat ca $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Salvează amintiri și gestionează sarcini direct din chat';

  @override
  String get chatAppsConnectIMessageTitle => 'Trimite un mesaj lui Omi pentru conectare';

  @override
  String get chatAppsWaitingMessage =>
      'Trimite mesajul din Mesaje. Acest ecran se actualizează de îndată ce Omi îl primește.';

  @override
  String get chatAppsShowInApp => 'Afișează aceste conversații în aplicația Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Obține un cod nou și trimite-l din Mesaje.';

  @override
  String get chatAppsNoMessages => 'Niciun mesaj';

  @override
  String get chatAppsHeroTitle => 'Discută cu Omi acolo unde discuți deja';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage și altele';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Codul expiră în $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Această aplicație de chat a fost deconectată.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi răspunde doar ție. Nu trimite niciodată primul mesaj.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Deconectarea șterge istoricul pe care Omi îl păstrează pentru $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Trimite mesaje lui Omi în $app oricând.';
  }

  @override
  String get chatAppsTryAsking => 'Încearcă să întrebi';

  @override
  String get chatAppsTelegramStepReturn => 'Revino aici. Vom confirma că a funcționat.';

  @override
  String get chatAppsDoesFiles => 'Trimite și primește fișiere, fotografii și mesaje vocale';

  @override
  String get chatAppsTryWeek => 'Rezumă-mi săptămâna în trei rânduri';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Conversațiile tale din $app rămân în $app. Omi știe în continuare ce ați discutat în aplicație și în celelalte aplicații de chat.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp urmează';

  @override
  String get chatAppsCodeExpiredTitle => 'Acest cod a expirat';

  @override
  String get chatAppsProblemUnavailable => 'Aplicațiile de chat nu sunt încă disponibile pentru contul tău.';

  @override
  String get chatAppsWhatOmiDoes => 'Ce face Omi în aplicațiile de chat';

  @override
  String get chatAppsVoiceNotes => 'Mesaje vocale';

  @override
  String get chatAppsNotAvailableYet => 'Încă indisponibil';

  @override
  String get chatAppsOpenMessagesAgain => 'Deschide Mesaje din nou';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Conectat pe $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Așteptăm mesajul tău';

  @override
  String get chatAppsEntryTitle => 'Discută cu Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Atinge Deschide Telegram mai jos';

  @override
  String get chatAppsShowInAppOn => 'Activat: apar în aplicația Omi ca conversații doar pentru citire.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Deconectează $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'Atinge Start în conversația cu Omi';

  @override
  String get chatAppsLocked => 'Necesită Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Salut Omi, cod de asociere $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Conversație în $app';
  }

  @override
  String get chatAppsContactsApp => 'Contacte';

  @override
  String get chatAppsCodeNote => 'Codul funcționează o singură dată și expiră în 10 minute.';

  @override
  String get chatAppsMoreComing => 'Urmează mai multe aplicații.';

  @override
  String get chatAppsInTheMeantime => 'Între timp';

  @override
  String get chatAppsGetNewCode => 'Obține un cod nou';

  @override
  String get chatAppsNotifyMe => 'Anunță-mă';

  @override
  String get chatAppsPrefilled => 'Precompletat';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Nu s-a deschis? Trimite asta la $address';
  }

  @override
  String get chatAppsLinkExpired => 'Linkul a expirat. Atinge Deschide Telegram pentru unul nou.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Către: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Marchezi „$task” ca finalizată?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Elimini sarcina „$task”?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return '„$name” este aceeași persoană cu „$other”?';
  }

  @override
  String get reviewProposalMergeMemories => 'Unești două amintiri duplicate?';

  @override
  String get reviewProposalMemory => 'Actualizezi această amintire?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Actualizezi rezumatul pentru „$name”?';
  }

  @override
  String get reviewProposalGeneric => 'Aplici această corectare sugerată?';

  @override
  String get reviewProposalApply => 'Aplică';

  @override
  String get reviewProposalSuggested => 'Sugerat';

  @override
  String get reviewQuestionOutOfDate => 'Această întrebare nu mai este de actualitate, așa că nu s-a schimbat nimic.';

  @override
  String get reviewProposalConflict => 'S-a schimbat de când Dream a sugerat asta, așa că nu s-a aplicat nimic.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count elemente',
      one: '1 element',
      zero: 'Niciun element',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Recomandat';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Vezi toate planurile';

  @override
  String get paywallComparePlans => 'Vezi planurile';

  @override
  String get paywallYourPlan => 'Planul tău';

  @override
  String get paywallNotNow => 'Nu acum';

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
  String get firstCaptureOmi => 'Am un Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Conectează-ți Omi';

  @override
  String get firstCaptureConnectDescription =>
      'Asociază-ți Omi și va înregistra conversațiile tale hands-free, pe tot parcursul zilei.';

  @override
  String get firstCaptureConnect => 'Conectează-mi Omi';

  @override
  String get firstCaptureNoDevice => 'Nu am încă un Omi';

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
      'Verifică că Omi-ul tău este încărcat și că lumina este roșie. Ține-l aproape de telefon și încearcă din nou.';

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
  String get paywallOutlineHeadline => 'Nu mai rata niciun cuvânt.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/an',
        'other': '/lună',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/an',
        'other': '/lună',
      },
    );
    return '$days zile gratuite, apoi $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Înregistrați-vă apelurile telefonice cu Omi';

  @override
  String get paywallTrialHeadline => 'Iată cum funcționează perioada ta de probă gratuită.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Rezumat nelimitat, mereu deschis cu Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Fiecare conversație devine un rezumat clar cu pași următori, astfel încât nimic să nu-ți scape.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Transcrierea de top';

  @override
  String get paywallTrialChipDetails => 'Captează mai multe detalii';

  @override
  String get paywallTrialChipSpeakers => 'Distinge vorbitorii';

  @override
  String get paywallTrialChipNoise => 'Funcționează în încăperi zgomotoase';

  @override
  String get paywallTrialChipAccents => 'Gestionează accentele';

  @override
  String get paywallTrialChipJargon => 'Cunoaște jargonul și numele tale';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Numele vorbitorilor, detectate automat';

  @override
  String get paywallTrialSlideAskTitle => '1.000 de întrebări pe lună, din toate conversațiile';

  @override
  String get paywallTrialBubbleFollowUp => 'Redactează un e-mail de follow-up de la această întâlnire.';

  @override
  String get paywallTrialBubbleConflicts => 'Există conflicte cu ce a spus John marți?';

  @override
  String get paywallTrialBubbleBlockers => 'Găsește orice ne-ar putea încetini.';

  @override
  String get paywallTrialSlideAppsTitle => 'Funcționează cu aplicațiile tale preferate';

  @override
  String get paywallTrialTodayTitle => 'Astăzi';

  @override
  String get paywallTrialTodayBody => 'Totul în Pro este deblocat.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days zile gratuite';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days zile de Omi Pro, din partea noastră.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'În $days zile';
  }

  @override
  String get paywallTrialEndsBody => 'Perioada de probă se încheie. Vei fi taxat, cu excepția cazului în care anulezi.';

  @override
  String get paywallTrialFeatureModels => 'Cele mai recente modele AI';

  @override
  String get paywallTrialProofLabel => 'Ce spun oamenii';

  @override
  String get paywallTrialFeatureAsk => '1.000 de întrebări către Omi pe lună';

  @override
  String get paywallTrialBilledMonthly => 'Facturat lunar';

  @override
  String get paywallTrialBilledYearly => 'Facturat anual';

  @override
  String paywallTrialCta(String price) {
    return 'Începe pentru $price';
  }

  @override
  String get paywallTrialCodeHint => 'Ai un cod Omi Pro? Introdu-l pe ecranul următor.';

  @override
  String get paywallTrialCancelNote => 'Anulează oricând. Fără taxe, fără penalități.';

  @override
  String get paywallMonthlyFallbackTitle => 'Încă nu ești gata pentru un an întreg?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Începe cu planul lunar. Aceleași $days zile gratuite, apoi $price pe lună. Anulezi oricând.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Încearcă lunar gratuit';

  @override
  String paywallTrialStarted(int days) {
    return 'Perioada ta de încercare gratuită de $days zile pentru Omi Pro a început.';
  }

  @override
  String get paywallCancelAnytime => 'Anulează oricând.';

  @override
  String get connectAnAgent => 'Conectează un agent';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Se sincronizează $amount de audio';
  }

  @override
  String get syncCardSyncingTitle => 'Se sincronizează înregistrările';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Se descarcă de pe Omi · $done din $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Se încarcă · $done din $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount gata de sincronizare';
  }

  @override
  String get syncDetailsTitle => 'Detalii sincronizare';

  @override
  String get syncDetailsRightNow => 'Chiar acum';

  @override
  String get syncDetailsYourOmi => 'Omi-ul tău';

  @override
  String get syncDetailsTransferSpeed => 'Viteză de transfer';

  @override
  String get syncDetailsWaitingOnOmi => 'Așteaptă Omi-ul';

  @override
  String get syncDetailsWaitingOnPhone => 'Așteaptă pe acest telefon';

  @override
  String get syncDetailsTranscribing => 'Se transcrie';

  @override
  String get syncDetailsAudioFiles => 'Fișiere audio';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Fișiere încărcate în așteptarea rezultatelor';

  @override
  String get syncDetailsCopy => 'Copiază detaliile pentru asistență';

  @override
  String get chatAppsChannelPlanRequired => 'Disponibil cu Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app este plin';
  }

  @override
  String get chatAppsJoinWaitlist => 'Intră pe lista de așteptare';

  @override
  String get chatAppsOnWaitlist => 'Ești pe lista de așteptare';

  @override
  String get chatAppsWaitlistJoined => 'Ești pe lista de așteptare. Te anunțăm când se eliberează un loc.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Totul e gata, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Prânz cu Sam, care se mută la Lisabona în iunie. Vrei să trimiți prezentarea echipei până vineri și să iei lapte în drum spre casă.';

  @override
  String get onboardingActDemoTask1 => 'Trimite prezentarea echipei până vineri';

  @override
  String get onboardingActDemoTask2 => 'Ia lapte în drum spre casă';

  @override
  String get onboardingActDemoTitle => 'Prânz cu Sam';

  @override
  String get onboardingActDictateBody => 'Spune-o în felul tău. Omi se ocupă de rest.';

  @override
  String get onboardingActDictateBodyOmi => 'Doar vorbește. Omi te ascultă.';

  @override
  String get onboardingActDictateExample =>
      'Tocmai am luat prânzul cu Sam, se mută la Lisabona în iunie! Amintește-mi să trimit prezentarea echipei până vineri și să iau lapte în drum spre casă.';

  @override
  String get onboardingActDictateHint => 'Atinge bifa când ai terminat';

  @override
  String get onboardingActDictateTitle => 'Povestește-i lui Omi despre ziua ta';

  @override
  String get onboardingActIntro => 'Hai să încercăm Omi.';

  @override
  String get onboardingActJustNow => 'Chiar acum';

  @override
  String get onboardingActMicAllow => 'Permite microfonul';

  @override
  String get onboardingActMicBody => 'Ca Omi să te audă când vorbești cu el.';

  @override
  String get onboardingActMicFallbackBody => 'Omi nu trimite încă sunet. Deocamdată folosește telefonul.';

  @override
  String get onboardingActMicTitle => 'Omi are nevoie de microfon';

  @override
  String get onboardingActNoAudioOmi => 'Nu se aude Omi. Verifică dacă e pornit și aproape.';

  @override
  String get onboardingActNoAudioPhone => 'Încă nu te auzim. Încearcă să vorbești puțin mai tare.';

  @override
  String get onboardingActNotesLabel => 'Ziua ta, pe scurt';

  @override
  String get onboardingActPhoneMic => 'Microfonul telefonului';

  @override
  String get onboardingActRateTitle => 'Îți place Omi până acum?';

  @override
  String get onboardingActRemembers => 'Omi își amintește, ca să nu fie nevoie să o faci tu';

  @override
  String get onboardingActSavedToTasks => 'Salvat în sarcinile tale';

  @override
  String get onboardingActTasksLabel => 'Omi ți-a prins sarcinile';

  @override
  String get onboardingActWriting => 'Rezumăm…';

  @override
  String get onboardingActYourWords => 'Iată ce ai spus';

  @override
  String get onboardingConnectOmi => 'Conectează Omi';

  @override
  String get onboardingConnectTapToConnect => 'Atinge Omi-ul tău pentru a te conecta.';

  @override
  String get waitingRoomTitle => 'Ai nevoie de un Omi ca să începi';

  @override
  String get waitingRoomBody =>
      'Este un pandantiv mic pe care îl porți. Îți transformă conversațiile în rezumate și sarcini.';

  @override
  String get waitingRoomOrderedTitle => 'Omi al tău este pe drum';

  @override
  String get waitingRoomOrderedBody => 'Când ajunge, revino aici și conectează-l. Durează cam un minut.';

  @override
  String get waitingRoomArrived => 'Mi-a ajuns Omi';

  @override
  String get waitingRoomStepOrdered => 'Comandat';

  @override
  String get waitingRoomTrackOrder => 'Urmărește comanda';

  @override
  String get waitingRoomTrackOrderDetail => 'Conectează-te cu e-mailul folosit la comandă';

  @override
  String get onboardingNoOmiYet => 'Nu ai încă Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Încă nu am comandat';

  @override
  String get onboardingOmiOrdered => 'L-am comandat';

  @override
  String get onboardingPermissionTapToFix => 'Atinge pentru a remedia';

  @override
  String get onTheWayTitle => 'Pe drum';

  @override
  String get onTheWayAlmostReady => 'Aproape gata';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Înregistrări: $count',
      one: '1 înregistrare',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Nicio activitate încă';

  @override
  String get activityNewSemantics => 'Activitate, elemente noi';

  @override
  String get activityLoadFailed => 'Nu am putut încărca toată activitatea ta';

  @override
  String get activityNewItem => 'Nou';

  @override
  String get activityNeedsAttention => 'Necesită atenție';

  @override
  String get activityRetryAll => 'Reîncearcă tot';

  @override
  String get activityAttentionStorageUnknownTitle => 'Stocarea nu poate fi verificată';

  @override
  String get activityAttentionStorageSubtitle => 'Înregistrările sunt pauzate';

  @override
  String get activityAttentionUploadStalledTitle => 'Încărcarea s-a oprit';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count înregistrări așteaptă',
      one: '1 înregistrare așteaptă',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Generează din nou notițele';

  @override
  String get attentionSummaryFailed => 'Conversația nu a putut fi rezumată';

  @override
  String get activityAttentionSemantics => 'Activitate, necesită atenție';

  @override
  String connectAgentLastUsed(String time) {
    return 'Folosită ultima dată: $time';
  }

  @override
  String get connectAgentDevelopers => 'Chei MCP și API pentru dezvoltatori';

  @override
  String get connectAgentLoadFailed => 'Conexiunile tale nu au putut fi încărcate.';

  @override
  String get connectAgentActionFailed => 'Ceva nu a funcționat. Încearcă din nou.';

  @override
  String get connectChatGptTitle => 'Conectează ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Atinge „Conectare”, apoi conectează-te la Omi';

  @override
  String get connectChatGptStepSend => 'Trimite mesajul pe care l-am scris pentru tine';

  @override
  String get openChatGpt => 'Deschide ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Conectat pe telefon și computer';

  @override
  String get tryAskingChatGpt => 'Încearcă să întrebi ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Atinge una ca să deschizi ChatGPT cu întrebarea deja completată.';

  @override
  String get chatGptExampleMeetings => 'Cu ce am fost de acord în ședințele de ieri?';

  @override
  String get chatGptExampleTasks => 'Transformă sarcinile mele deschise din Omi într-un plan pentru săptămâna asta.';

  @override
  String get chatGptExampleGoals => 'Ce știe Omi despre obiectivele mele?';

  @override
  String get disconnectChatGpt => 'Deconectează ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Deconectezi ChatGPT?';

  @override
  String get disconnectChatGptMessage =>
      'ChatGPT nu va mai putea citi amintirile, conversațiile sau sarcinile tale din Omi.';

  @override
  String connectAgentNamed(String name) {
    return 'Conectează $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Cheia „$name” a fost creată';
  }

  @override
  String get connectAgentPrepareFailed => 'Cheia nu a putut fi creată. Verifică-ți conexiunea și încearcă din nou.';

  @override
  String get copyPrompt => 'Copiază promptul';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Revoci cheia pentru $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name pierde imediat accesul la memoria ta Omi.';
  }

  @override
  String get reconnect => 'Reconectează';

  @override
  String get chatGptNeedsReconnect => 'Are nevoie de mai mult acces. Reconectează pentru a remedia.';

  @override
  String get summaryNotSummarizedYet => 'Încă nu a fost rezumată';

  @override
  String get summaryEmptyStateBody =>
      'Omi poate transforma această conversație într-o prezentare generală, puncte cheie și sarcini.';

  @override
  String get summaryWithOmi => 'Rezumă cu Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Rezumă cu $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Folosește alt șablon';

  @override
  String get summaryFromTheTranscript => 'Din transcriere';

  @override
  String get summaryReadFullTranscript => 'Citește transcrierea completă';

  @override
  String get summarySheetTitle => 'Rezumă cu';

  @override
  String get summaryOmiTemplateSubtitle => 'Prezentare generală, puncte cheie și sarcini';

  @override
  String get summaryYourTemplates => 'Șabloanele tale';

  @override
  String get summarySuggestedTemplates => 'Sugerate pentru această conversație';

  @override
  String get summaryBrowseTemplates => 'Răsfoiește șabloanele';

  @override
  String get summaryCreateYourOwn => 'Creează-ți propriul șablon';

  @override
  String get summaryUseForNewConversations => 'Setează ca implicit';

  @override
  String get summaryTemplatesLoadFailed => 'Nu s-au putut încărca șabloanele tale. Omi funcționează în continuare.';

  @override
  String get summaryNoTemplatesYet =>
      'Nu ai adăugat încă niciun șablon. Răsfoiește câteva sau creează-ți propriul șablon.';

  @override
  String summarySummarizingWith(String name) {
    return 'Se rezumă cu $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name nu a putut finaliza';
  }

  @override
  String get summaryTemplateFailedBody => 'Șablonul nu a returnat un rezumat pentru această conversație.';

  @override
  String get summaryWithOmiInstead => 'Rezumă cu Omi în schimb';

  @override
  String get summaryBusyTitle => 'Se procesează încă';

  @override
  String get summaryBusyBody => 'Omi lucrează deja la această conversație. Rezumatul va apărea aici când se termină.';

  @override
  String get summaryTranscriptionPendingTitle => 'Încă netranscris';

  @override
  String get summaryTranscriptionPendingBody => 'Rezumatul va apărea când transcrierea este gata.';

  @override
  String get summaryCheckAgain => 'Verifică din nou';

  @override
  String get summaryLimitTitle => 'Limita de rezumate a fost atinsă';

  @override
  String get summaryLimitBody => 'Ai regenerat mai multe rezumate în ultima oră. Încearcă din nou mai târziu.';

  @override
  String get summaryFailedTitle => 'Nu s-a putut rezuma';

  @override
  String get summaryProviderQuota => 'Alimentează contul la furnizorul tău de IA sau verifică limita de utilizare.';

  @override
  String get summaryProviderRateLimit =>
      'Furnizorul tău de IA limitează frecvența solicitărilor. Încearcă din nou mai târziu.';

  @override
  String get summaryProviderInvalidKey => 'Actualizează cheia API a furnizorului tău de IA din setări.';

  @override
  String get summaryFailedBody => 'A apărut o problemă la rezumarea acestei conversații.';

  @override
  String get noContentToDisplay => 'Nu există conținut de afișat';

  @override
  String get processingTakingLonger => 'Încă se procesează — durează mai mult decât de obicei.';

  @override
  String get onDeviceAtCapTitle => 'Ai atins limita lunii acesteia';

  @override
  String get onDeviceAtCapBody => 'Omi încă înregistrează. Alege cum va fi transcris restul lunii.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Utilizarea se resetează pe $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Transcrie pe acest telefon';

  @override
  String get onDeviceIncluded => 'Inclus';

  @override
  String get onDeviceOptionChargingBody => 'Rulează în timp ce telefonul se încarcă.';

  @override
  String get onDeviceUpgradeBody => 'Treci la Omi Pro pentru separarea vorbitorilor și o precizie mai mare';

  @override
  String get onDeviceAtCapFooter => 'Oricum ai alege, nu se pierde nimic. Poți schimba asta în Setări › Transcriere.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Pasul $step din $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi descarcă un model de vorbire o singură dată. După aceea, înregistrările tale sunt transformate în text chiar aici, fără să conteze la utilizare.';

  @override
  String get onDeviceSpeechModel => 'Model de vorbire';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Se descarcă prin Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Se descarcă · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Mai sunt aproximativ $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Se așteaptă Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Descărcarea nu s-a încheiat';

  @override
  String get onDeviceModelNotDownloaded => 'Nedescărcat';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Instalat · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Încă indisponibil pe acest telefon';

  @override
  String get onDeviceSetupKeepRecording =>
      'Continuă să înregistrezi în timpul descărcării. Nimic nu așteaptă după asta.';

  @override
  String get onDeviceSetupAudioStays => 'Audio rămâne pe telefon până este transcris.';

  @override
  String get onDeviceWifiOnly => 'Descarcă doar prin Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Descarcă modelul de vorbire';

  @override
  String get onDeviceScheduleTitle => 'Când să transcrie';

  @override
  String get onDeviceScheduleHeadline => 'Când ar trebui să transcrie Omi?';

  @override
  String get onDeviceScheduleBody => 'Poți schimba oricând.';

  @override
  String get onDeviceScheduleCharging => 'În timpul încărcării';

  @override
  String get onDeviceScheduleChargingBody =>
      'Transcrierile apar după ce conectezi încărcătorul, de obicei peste noapte.';

  @override
  String get onDeviceBatteryAlmostNone => 'Baterie: aproape deloc';

  @override
  String get onDeviceScheduleHours => 'La câteva ore';

  @override
  String get onDeviceScheduleHoursBody =>
      'Recuperează în reprize scurte pe baterie, astfel că transcrierile rareori întârzie mai mult de câteva ore.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Baterie: aproximativ $percent% pe zi';
  }

  @override
  String get onDeviceScheduleLive => 'În timp ce vorbești';

  @override
  String get onDeviceScheduleLiveBody => 'Transcrie regulat cât timp Omi este deschis.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Baterie: aproximativ $percent% pe oră de conversație';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration în așteptarea transcrierii';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Vor fi gata după ce pui telefonul la încărcat. Înregistrarea continuă normal.';

  @override
  String get onDeviceQueueHoursBody => 'Omi recuperează la fiecare câteva ore. Înregistrarea continuă normal.';

  @override
  String get onDeviceQueueLowBatteryBody =>
      'Se așteaptă un încărcător, deoarece bateria e descărcată. Înregistrarea continuă normal.';

  @override
  String get onDeviceTranscribeNow => 'Transcrie acum';

  @override
  String get onDeviceUsesBattery => 'Consumă bateria';

  @override
  String get onDeviceTranscribing => 'Se transcrie…';

  @override
  String get onDeviceWaitingForCharger => 'Se așteaptă încărcătorul';

  @override
  String get onDeviceWaitingToTranscribe => 'Așteaptă transcrierea';

  @override
  String get onDeviceWaitingForSetup => 'Salvat, se așteaptă configurarea';

  @override
  String get onDeviceTranscribedOnIphone => 'Transcris pe acest iPhone';

  @override
  String get onDeviceTranscribedOnPhone => 'Transcris pe acest telefon';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Transcris și rezumat pe acest iPhone';

  @override
  String get onDeviceSummarizedByCloud => 'Rezumat de Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'De ce s-a făcut asta pe telefonul tău';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'Ai atins limita lunii acesteia, așa că Omi a transcris asta pe telefonul tău.';

  @override
  String get onDeviceWhySavingLiveHours => 'Ai ales să transcrii pe acest telefon ca să economisești utilizarea.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Rezumatul a fost scris tot pe acest iPhone.';

  @override
  String get onDeviceWhyNoSummary =>
      'Nu există niciun rezumat deoarece rezumatele transcrierilor realizate pe dispozitiv sunt dezactivate.';

  @override
  String get onDeviceWhyCloudTitle => 'De ce a scris Omi Cloud acest rezumat';

  @override
  String get onDeviceWhyCloudIphone =>
      'Acest iPhone nu poate face singur rezumate (e nevoie de un iPhone 15 Pro sau mai nou). Transcrierea a fost făcută pe telefonul tău și doar textul ei a fost trimis la Omi pentru rezumat. Nu se socotește la utilizare.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Acest telefon nu poate face singur rezumate. Transcrierea a fost făcută pe telefonul tău și doar textul ei a fost trimis la Omi pentru rezumat. Nu se socotește la utilizare.';

  @override
  String get onDeviceRedoWithCloud => 'Refă cu Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Treci la Omi Pro pentru separarea vorbitorilor și o precizie mai mare';

  @override
  String get onDeviceKeepEverything => 'Omite rezumatele transcrierilor realizate pe dispozitiv';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Transcrierile realizate pe dispozitiv nu primesc un rezumat automat. Omi poate primi în continuare audio din transcrierea în timp real și sincronizarea în cloud, iar text când discuți pe chat, editezi sau dezactivezi această opțiune.';

  @override
  String get onDeviceAfterLiveHours => 'Când atingi limita';

  @override
  String get onDeviceWhen => 'Când';

  @override
  String get onDeviceSummaries => 'Rezumate';

  @override
  String get onDeviceSummariesOnIphone => 'Pe acest iPhone';

  @override
  String get onDeviceSummariesCloud => 'De Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Transcrie întotdeauna pe acest telefon';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Economisește utilizarea. Fără etichete de vorbitori.';

  @override
  String get onDeviceOnThisPhone => 'Pe acest telefon';

  @override
  String get onDeviceAudioWaiting => 'Audio în așteptare pe telefon';

  @override
  String get onDeviceRemoveModel => 'Elimină modelul de vorbire';

  @override
  String get onDeviceRemoveModelTitle => 'Elimini modelul de vorbire?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Înregistrările vor aștepta pe acest telefon până îl descarci din nou sau utilizarea se resetează.';

  @override
  String get onDeviceRemove => 'Elimină';

  @override
  String get onDeviceFinishSetupTitle => 'Finalizează configurarea pentru a vedea transcrierile';

  @override
  String get onDeviceFinishSetupBody =>
      'Ai atins limita lunii acesteia. Omi încă înregistrează și salvează audio pe telefonul tău. Descarcă modelul de vorbire și va recupera.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Descărcare de $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Acest telefon nu poate rula încă modelul de vorbire. Audio rămâne salvat până se resetează utilizarea sau faci upgrade.';

  @override
  String get onDeviceEntrySubtitle => 'Când atingi limita, transcrie pe acest telefon';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% folosit · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% folosit · au rămas aproximativ $hours ore de înregistrare · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Obțineți mai multă utilizare';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Se pregătește vorbirea · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Înregistrare, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · În așteptarea transcrierii';
  }

  @override
  String get heldAudioLiveTitle => 'Transcrierea în cloud este întreruptă';

  @override
  String get heldAudioLiveBody => 'Ai atins limita acestei luni. Omi continuă să înregistreze.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes min înregistrate de la limită';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration în așteptare';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration în așteptarea transcrierii';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'și încă $count',
      one: 'și încă 1',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Se transcriu înregistrările tale în așteptare';

  @override
  String get processingPaused => 'Procesarea este în pauză. Ai atins limita pentru această lună.';

  @override
  String get processingStored => 'Înregistrările tale sunt salvate pentru mai târziu.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% din timpul acestei luni.';
  }

  @override
  String get processingNewestFirst =>
      'Vom procesa mai întâi cele mai noi înregistrări, în limita cotei disponibile. Restul vor rămâne în așteptare.';

  @override
  String get processingProgress => 'Se procesează înregistrările în așteptare…';

  @override
  String get waitingForTranscriptionAllowance => 'În așteptarea cotei disponibile pentru transcriere';

  @override
  String get processingDeferred => 'În așteptarea procesării';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count conversații în așteptare',
      one: '1 conversație în așteptare',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return '$saved din $total audio salvat';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi încă înregistrează';

  @override
  String get episodeNow => 'Acum';

  @override
  String episodeLiveFor(String duration) {
    return 'Live · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count momente',
      one: '1 moment',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Momente';

  @override
  String get episodeFollowUps => 'Pași următori';

  @override
  String get episodeOpenTranscript => 'Deschide transcrierea';

  @override
  String get episodeSoFar => 'Până acum';

  @override
  String get episodeUpdatedJustNow => 'Actualizat acum · notițe complete la final';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Actualizat acum $minutes min · notițe complete la final';
  }

  @override
  String get episodeNotesUnavailable => 'Notițele live nu se actualizează. Consultați transcrierea deocamdată.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Înregistrare · $duration';
  }

  @override
  String get episodePrevious => 'Episodul anterior';

  @override
  String captureChunksPending(int pending) {
    return 'Fragmente în așteptare: $pending';
  }

  @override
  String get episodeNotesSoon => 'Notițele apar după primele minute de conversație.';

  @override
  String get episodeWrapUpNow => 'Încheie acum';

  @override
  String get episodeWrapsUpHint => 'Omi încheie asta când treci mai departe';

  @override
  String episodeTaskCaptured(String text) {
    return 'Sarcină detectată: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Memento detectat: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Sarcină salvată: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'se adaugă $duration de pe Omi';
  }

  @override
  String get episodeListeningNow => 'Ascultă acum';

  @override
  String get deviceHeardToday => 'Auzit azi';

  @override
  String get deviceToSync => 'de sincronizat';

  @override
  String get deviceRightNow => 'Chiar acum';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Episod live · $duration';
  }

  @override
  String get deviceCatchingUp => 'Recuperare';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done din $total min';
  }

  @override
  String get deviceControls => 'Comenzi';

  @override
  String homeBackgroundLine(String items) {
    return 'De asemenea: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Apasă butonul de pe Omi';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'O apăsare scurtă. Apoi întreabă orice.';

  @override
  String get deviceOnboardingAskNowTitle => 'Pune întrebarea';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Spune cu voce tare. Omi ascultă.';

  @override
  String get deviceOnboardingPressAgainHint => 'Gata? Apasă din nou butonul pentru a trimite.';

  @override
  String trialUpsellTitle(int days) {
    return 'Încearcă Omi Pro gratuit $days de zile';
  }

  @override
  String get trialUpsellCardNote => 'Adaugă un card ca să începi. Astăzi nu plătești nimic.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'După $days de zile începe planul plătit la prețul de mai jos, dacă nu anulezi înainte. Anulezi din Setări > Plan și utilizare.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Vreau perioada de probă de $days de zile';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Începe perioada gratuită de $days zile';
  }

  @override
  String get pairingPowerOnTitle => 'Pornește Omi-ul';

  @override
  String get pairingPowerOnSubtitle => 'Apasă butonul o dată și ține-l aproape de telefon.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Gata. Omi va continua să-ți înregistreze conversațiile în fundal.';

  @override
  String get noThanks => 'Nu, mulțumesc';

  @override
  String get recapInTheBackground => 'În fundal';

  @override
  String retentionOfferAccept(int percent) {
    return 'Rămâi cu $percent% reducere';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Rămâi și plătești $price pe lună în următoarele $months luni.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Gata. $percent% reducere în următoarele $months luni.';
  }

  @override
  String get othersSpeakerLabel => 'Alții';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Gata';

  @override
  String get openLoopAnswerRemind => 'Amintește-mi mai târziu';

  @override
  String get openLoopAnswerDrop => 'Renunță';

  @override
  String get syncRejectionInvalidDate => 'Dată de înregistrare nevalidă';

  @override
  String get syncDeleteKeptUploading => 'Unele părți încă se încarcă și au fost păstrate';

  @override
  String get syncRejectionServer => 'Respins de server';

  @override
  String get syncRejectionTooLarge => 'Prea mare';

  @override
  String get syncCardUploadsPaused => 'Încărcările sunt pauzate pentru o clipă. Vor reveni automat.';

  @override
  String episodeContinues(Object title) {
    return 'Continuă „$title”';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· de la $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Notele încep când sosește transcrierea finală.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Transcrierea finală întârzie cu aproximativ $duration';
  }

  @override
  String get livePreviewCatchingUp => 'Transcrierea finală se actualizează';

  @override
  String get livePreviewNoEngineBody => 'Cuvintele tale apar aici la unul sau două minute după ce le rostești.';

  @override
  String get livePreviewOnPhoneDivider => 'Chiar acum, pe acest telefon';

  @override
  String get livePreviewTurnOnLiveText => 'Activează textul live';

  @override
  String get onTheWayUploadsByItself => 'Se încarcă automat. Conversațiile apar pe măsură ce înregistrările ajung.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Se încarcă automat când revii online. Conversațiile apar pe măsură ce înregistrările ajung.';

  @override
  String get onTheWayDayUploading => 'Se încarcă';

  @override
  String get onTheWayDayNext => 'Urmează';

  @override
  String get onTheWayDayQueued => 'În coadă';

  @override
  String get onTheWayNoDate => 'Fără dată';

  @override
  String get onTheWayFootnote =>
      'Înregistrările care eșuează continuă să fie reîncercate în fundal. Orice nu putem transcrie ni se raportează automat.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count înregistrări nu au fost încă încărcate. Dacă ștergi acum, le vei pierde — lasă aplicația deschisă pentru a termina încărcarea.',
      one:
          '1 înregistrare nu a fost încă încărcată. Dacă ștergi acum, o vei pierde — lasă aplicația deschisă pentru a termina încărcarea.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Vezi ce se va întâmpla cu datele tale înainte să pleci.';

  @override
  String get deletePauseConfirmation => 'Omi este întrerupt. Poți relua înregistrarea oricând.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count înregistrări sunt încă în curs de procesare. Vor fi păstrate în contul tău timp de ',
      one: '1 înregistrare este încă în curs de procesare. Va fi păstrată în contul tău timp de ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days zile.',
      one: '1 zi.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Amintirile și conversațiile tale vor fi șterse după $days zile.',
      one: 'Amintirile și conversațiile tale vor fi șterse după 1 zi.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Aplicațiile și integrările tale se deconectează imediat.';

  @override
  String get deleteSubscriptionImmediately => 'Abonamentul tău se anulează imediat.';

  @override
  String get deleteRestoreTitle => 'Contul tău este în curs de ștergere';

  @override
  String get deleteRestoreSubtitle => 'Te-ai răzgândit? Restaurează-ți contul înainte să fie șters.';

  @override
  String get deleteRestoreKeepData => 'Restaurează-ți amintirile și conversațiile.';

  @override
  String get deleteRestoreBillingNotice =>
      'Abonamentul tău rămâne anulat. Reconectează aplicațiile și integrările după restaurare.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Mai ai $days zile pentru a-ți recupera contul.',
      one: 'Mai ai 1 zi pentru a-ți recupera contul.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Restaurează-mi contul';

  @override
  String get deleteFinishButton => 'Finalizează ștergerea';

  @override
  String get deleteFinishNowButton => 'Șterge-mi contul acum';

  @override
  String get deleteFinishNowWarning =>
      'Astfel se încheie perioada de restaurare. Contul și înregistrările tale vor fi șterse definitiv.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Mai ai mai puțin de o zi pentru a-ți recupera contul.';

  @override
  String get deleteFinishNowTitle => 'Ștergi contul?';

  @override
  String get syncHealthAlerts => 'Alerte de stare a sincronizării';

  @override
  String get syncHealthAlertsDescription => 'Avertizează-mă dacă Omi nu a sincronizat înregistrări de peste o zi';

  @override
  String get syncStallAlertTitle => 'Omi nu se sincronizează';

  @override
  String syncStallAlertBody(int hours) {
    return 'Nicio înregistrare de pe Omi-ul tău nu a fost sincronizată de peste $hours ore. Deschide Omi pentru a verifica conexiunea dispozitivului.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi nu se sincronizează';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Nicio înregistrare sincronizată de peste $hours ore';
  }

  @override
  String get yearlySwitchTitle => 'Treci la anual';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Economisește $amount pe an';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Economisește $amount pe an cu plata anuală';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Anual: $monthly/lună în primul an';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Facturat anual: $price primul an, apoi $yearly pe an';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Același plan, plătit o dată pe an';

  @override
  String get yearlySwitchPlanLabel => 'Plan';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price pe an';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Primul an';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/lună, $price pe an';
  }

  @override
  String get yearlySwitchDueToday => 'De plată azi';

  @override
  String get yearlySwitchRenews => 'Se reînnoiește';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date la $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Include credit pentru restul acestei luni.';

  @override
  String get yearlySwitchDeclined => 'Plată refuzată. Rămâi la plata lunară.';

  @override
  String get yearlySwitchFailed => 'Nu s-a putut schimba. Rămâi la plata lunară.';

  @override
  String get yearlySwitchPreviewFailed => 'Prețul nu a putut fi încărcat.';

  @override
  String get yearlySwitchUnavailable => 'Plata anuală nu este disponibilă acum pentru planul tău.';

  @override
  String get yearlySwitchDoneTitle => 'Acum plătești anual';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Azi s-au încasat $amount. Se reînnoiește pe $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Trimite mesajul din $app. Acest ecran se actualizează de îndată ce Omi îl primește.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Obține un cod nou și trimite-l din $app.';
  }

  @override
  String get episodeWritingNotes => 'Scriem notițele…';

  @override
  String get homeStepTranscribing => 'Se transcrie…';

  @override
  String get episodeWritingNotesDetail => 'Mai întâi terminăm transcrierea. Poți părăsi această pagină.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Până la $time · notițe complete la final';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Transcris până la $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration salvate';
  }

  @override
  String get liveAudioSavedDetail => 'Vorbitorii și transcrierea finală vor apărea aici pe măsură ce se încarcă.';

  @override
  String get searchNoiseFilter => 'Clipuri scurte';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Conversații: $count',
      one: '1 conversație',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Locuri: $count',
      one: '1 loc',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Afișează tot ($count)';
  }

  @override
  String get reviewChangeSeeEvidence => 'Vezi dovezile';

  @override
  String get reviewChangeViewTask => 'Vezi sarcina';

  @override
  String get dreamReportShadowBanner =>
      'Mod previzualizare: Dream arată ce ar modifica, dar în contul tău nu se schimbă încă nimic.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Au fost citite $records elemente · $tokens tokeni';
  }

  @override
  String get dreamReportFeedback => 'Raportat echipei Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count din $limit rulări astăzi';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count de modificări în așteptare',
      one: '1 modificare în așteptare',
      zero: 'Nicio modificare în așteptare',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count de modificări mai vechi omise',
      one: '1 modificare mai veche omisă',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count de rapoarte reținute pentru confidențialitate',
      one: '1 raport reținut pentru confidențialitate',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → telefon';

  @override
  String get syncStepLabelUpload => 'Încărcare';

  @override
  String get syncStepLabelTranscribe => 'Transcriere';

  @override
  String get syncDetailsForSupport => 'Pentru asistență';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Sunt schițate pe telefonul tău în timp ce vorbești. Notele complete sosesc odată cu transcrierea finală.';

  @override
  String get episodeOnThisPhone => 'Pe acest telefon';

  @override
  String get livePreviewNoEngineTitle => 'Se înregistrează în siguranță';

  @override
  String get onTheWayDetailsForSupport => 'Detalii pentru suport';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count clipuri scurte ascunse',
      one: '1 clip scurt ascuns',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Afișează';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ascunde $count clipuri scurte',
      one: 'Ascunde 1 clip scurt',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Aplică întregii înregistrări';

  @override
  String get speakerSelectionChanged => 'Vorbitorul s-a schimbat. Selectează din nou rândurile.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Înregistrarea este prea mare. Selectează mai puține rânduri dintr-o conversație.',
        'partial': 'Unele rânduri au fost salvate. Selectează-le pe cele rămase și încearcă din nou.',
        'other': 'Unele rânduri au fost salvate. Selectează-le pe cele rămase și încearcă din nou.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'S-au redenumit $count rânduri doar în conversațiile disponibile.',
      one: 'S-au redenumit 1 rânduri doar în conversațiile disponibile.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Alte rânduri ale acestei voci (acoperirea înregistrării neconfirmată)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Se finalizează…';

  @override
  String get buildAndShareApp => 'Construiește și partajează aplicația ta personalizată';

  @override
  String get membersAndCounting => '8000+ membri și numărul crește.';

  @override
  String get privacyIntro =>
      'La Omi, ne angajăm să îți protejăm confidențialitatea. Această pagină îți permite să controlezi modul în care datele tale sunt stocate și utilizate.';

  @override
  String get dataProtectionDesc =>
      'Datele tale sunt securizate implicit cu criptare puternică. Revizuiește setările și opțiunile viitoare de confidențialitate mai jos.';

  @override
  String get transcriptionConfig => 'Configurează furnizorul STT';

  @override
  String get importDataConfig => 'Importă date din alte surse';

  @override
  String get understandingSubtitle => 'Cuvinte înțelese din conversațiile tale.';

  @override
  String get rememberingSubtitle => 'Fapte și detalii memorate pentru tine.';

  @override
  String get debugLogsDesc => 'Ajută la diagnosticarea problemelor';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Acest lucru va șterge toate datele derivate din graficul de cunoștințe (noduri și conexiuni). Amintirile tale originale vor rămâne în siguranță. Graficul va fi reconstruit în timp sau la următoarea solicitare.';

  @override
  String get deleteKnowledgeGraphDesc => 'Șterge toate nodurile și conexiunile';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Pe măsură ce modelul nostru se îmbunătățește, putem oferi rezultate de transcriere mai bune pentru înregistrările tale.';

  @override
  String get bestInClassTranscription => 'Cea mai bună transcriere din clasă fără configurare';

  @override
  String get optimizedForConversation => 'Optimizat pentru conversație';

  @override
  String get highAccuracy => 'Acuratețe ridicată';

  @override
  String get privacyFirst => 'Confidențialitate pe primul loc';

  @override
  String get keepGoing => 'Continuă așa, te descurci excelent';

  @override
  String get personalGrowthJourney => 'Călătoria ta de creștere personală cu AI care ascultă fiecare cuvânt al tău.';

  @override
  String get memoryAllowUse => 'Permite utilizarea';

  @override
  String get memoryDontUse => 'Nu utiliza';

  @override
  String get alwaysInContext => 'Mereu în context';

  @override
  String get firmwareBatteryAbove15 => 'Baterie peste 15%';

  @override
  String get configureSttProvider => 'Configurare furnizor STT';

  @override
  String get clearAllNodesAndConnections => 'Șterge toate nodurile și conexiunile';

  @override
  String get welcomeToOmiDescription =>
      'Bun venit la Omi! Companionul tău AI este gata să te ajute cu conversații, sarcini și multe altele.';

  @override
  String get conversationsProcessedAutomatically => 'Conversațiile sunt procesate automat';

  @override
  String get getInsightsInstantly => 'Obține informații și rezumate instantaneu';

  @override
  String get dailyScoreDescription => 'Un scor care te ajută să te\nconcentrezi mai bine pe execuție.';

  @override
  String get startConversation => 'Începeți o conversație și lăsați magia să înceapă';

  @override
  String get wearableAiCompanion => 'Companion AI portabil';

  @override
  String get organizeAndControlMemories => 'Organizează și controlează-ți amintirile';

  @override
  String get setAllMemoriesToPrivate => 'Setează toate amintirile ca private';

  @override
  String get setAllMemoriesToPublic => 'Setează toate amintirile ca publice';

  @override
  String get selectPreferredLanguageForBestExperience => 'Selectați limba preferată pentru cea mai bună experiență Omi';

  @override
  String get enableFeaturesForBestExperience =>
      'Activați funcțiile pentru cea mai bună experiență Omi pe dispozitivul dvs.';

  @override
  String get deliveryTimeDescription => 'Când să primiți rezumatul zilnic';

  @override
  String get configureSTTProvider => 'Configurați furnizorul STT';

  @override
  String get setConversationEndDescription => 'Setați când conversațiile se termină automat';

  @override
  String get clearNodesDescription => 'Ștergeți toate nodurile și conexiunile';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Aceasta va șterge toate datele derivate din graficul de cunoștințe. Amintirile dvs. originale rămân în siguranță.';

  @override
  String get createAndShareYourApp => 'Creează și partajează aplicația ta';

  @override
  String get e2eeDescription =>
      'Criptarea end-to-end este standardul de aur pentru confidențialitate. Când este activată, datele dvs. sunt criptate pe dispozitivul dvs. înainte de a fi trimise la serverele noastre. Aceasta înseamnă că nimeni, nici măcar Omi, nu poate accesa conținutul dvs.';

  @override
  String get secureEncryptionDescription =>
      'Datele dvs. sunt criptate cu o cheie unică pentru dvs. pe serverele noastre, găzduite pe Google Cloud. Aceasta înseamnă că conținutul dvs. brut este inaccesibil pentru oricine, inclusiv personalul Omi sau Google, direct din baza de date.';

  @override
  String get e2eeCardDescription =>
      'Activați pentru securitate maximă, unde doar dvs. puteți accesa datele dvs. Atingeți pentru a afla mai multe.';

  @override
  String get yourOmiUnleashed => 'Omi-ul dvs., dezlănțuit. Deveniți nelimitat pentru posibilități nesfârșite.';

  @override
  String get privacyIntroText =>
      'La Omi, luăm foarte în serios confidențialitatea ta. Vrem să fim transparenți despre datele pe care le colectăm și cum le folosim. Iată ce trebuie să știi:';

  @override
  String get commitmentText =>
      'Ne angajăm să folosim datele pe care le colectăm doar pentru a face Omi un produs mai bun pentru tine. Confidențialitatea și încrederea ta sunt primordiale pentru noi.';

  @override
  String get thankYouText =>
      'Îți mulțumim că ești un utilizator valoros al Omi. Dacă ai întrebări sau nelămuriri, nu ezita să ne contactezi la team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Aceasta va șterge toate datele derivate ale graficului cunoștințelor (noduri și conexiuni). Amintirile tale originale vor rămâne în siguranță. Graficul va fi reconstruit în timp sau la următoarea solicitare.';

  @override
  String get howPeopleWorks =>
      'Odată ce o persoană este creată, puteți merge la transcripția unei conversații și să le atribuiți segmentele corespunzătoare, astfel Omi va putea recunoaște și vocea lor!';

  @override
  String get buildAndShareYourCustomApp => 'Construiește și partajează aplicația ta personalizată';

  @override
  String get onboardingChooseYourPreference => 'Alege preferința ta';

  @override
  String get onboardingGrantRequiredAccess => 'Acordă accesul necesar';

  @override
  String get apiEnvironmentDescription => 'Alegeți la ce server să vă conectați';

  @override
  String get phoneCallsUpsellFeature4 => 'Apelurile dvs. rămân private și sigure';

  @override
  String get omisStorageDesc =>
      'Când Omi nu este conectat la telefon, stochează audio local în memoria sa integrată. Nu veți pierde niciodată o înregistrare.';

  @override
  String get permissionsSetupDescription => 'Activează câteva permisiuni pentru ca Omi să își poată face magia.';

  @override
  String get architectSubtitle => 'AI avansat — mii de conversații + automatizare agent';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current din $total';
  }

  @override
  String get newestFirst => 'Cele mai noi primele';

  @override
  String get backgroundModeNote => 'Deocamdată funcționează doar cu dispozitive Omi și este îmbunătățit continuu.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Neînregistrat ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'O verificare rapidă a vocilor din ultimele două zile';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Transcrieri în așteptare $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi nu trimite audio — atinge pentru a reconecta';

  @override
  String get capturePendantDisconnectedDetail =>
      'Pandantivul a pierdut conexiunea cu acest telefon. Omi se va reconecta singur când pandantivul este pornit și în apropiere. Tot ce s-a înregistrat înainte este în siguranță.';

  @override
  String get capturePendantDisconnectedShort => 'Omi se va reconecta singur';

  @override
  String pinPersonSubtitle(String name) {
    return 'Păstrează persoana $name și așteaptă-te la ea în conversațiile tale';
  }

  @override
  String get pinPersonHonestLine => 'Omi întreabă înainte de a potrivi voci asemănătoare.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Da crește încrederea în $name.';
  }

  @override
  String get localCopiesSection => 'Copii locale';

  @override
  String get forYou => 'Pentru tine';

  @override
  String get stopThese => 'Oprește acestea';

  @override
  String get addToTasks => 'Adaugă la Sarcini';

  @override
  String get showInTranscript => 'Afișează transcrierea';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Scadență aproximativă $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Scadență provizorie $date';
  }

  @override
  String get openTask => 'Deschide sarcina';

  @override
  String get completeTask => 'Finalizează sarcina';

  @override
  String get reopenTask => 'Redeschide sarcina';

  @override
  String get addingToTasks => 'Se adaugă la Sarcini';

  @override
  String get taskAddedToTasks => 'Sarcină creată';

  @override
  String get completedStatus => 'Finalizat';

  @override
  String get notCompletedStatus => 'În așteptare';

  @override
  String get referralAffiliate => 'Program de afiliere';

  @override
  String get referralCampaignTerms =>
      'Prietenii primesc 10% reducere la dispozitivele Omi. Achizițiile primilor 2 prieteni diferiți deblochează 2 luni Pro, cele ale următorilor 3 prieteni diferiți încă 3. Maximum 5 prieteni și 5 luni în total.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months luni Pro · $count/$target achiziții';
  }

  @override
  String get referralClaim => 'Revendică recompensa';

  @override
  String referralClaimed(int months) {
    return '$months luni Pro revendicate';
  }

  @override
  String get referralRewardPending => 'Recompensa se păstrează până se încheie abonamentul plătit.';

  @override
  String get referralCampaignTitle => 'Recomandă Omi. Primește Pro gratuit.';

  @override
  String get referralCampaignSubtitle => '10% reducere la Omi pentru ei. Până la 5 luni de Pro pentru tine.';

  @override
  String get referralShareInvite => 'Distribuie invitația';

  @override
  String get referralYourRewards => 'Recompensele tale';

  @override
  String get referralRewardFirstTitle => '2 luni de Pro';

  @override
  String get referralRewardFirstDetail => 'Când 2 prieteni cumpără Omi';

  @override
  String get referralRewardSecondTitle => 'Încă 3 luni';

  @override
  String get referralRewardSecondDetail => 'Când încă 3 prieteni cumpără';

  @override
  String get referralClaimShort => 'Revendică';

  @override
  String get paymentDeclinedTitle => 'Cardul dvs. a fost refuzat';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Actualizați cardul sau recuperați $plan pentru $price pe lună';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Plata ta anuală de $yearly nu a reușit. Pe $date sau ulterior te vom trece la planul lunar, la $monthly pe lună. Actualizează cardul pentru a rămâne la planul anual sau anulează din $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Acum ai planul lunar';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'Pe $date s-au debitat $price, iar planul se reînnoiește lunar. Anulează din $settings. Pentru o rambursare, scrie la $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Planul dvs. Omi nu a început. Actualizați cardul pentru a-l activa.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Actualizați cardul pentru a păstra $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Actualizați cardul pentru a recupera $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Are sarcini asociate';

  @override
  String get hasTasksFilter => 'Cu sarcini';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Actualizarea nu s-a instalat. Pandantivul tău funcționează în continuare cu firmware-ul actual ($version). Te rugăm să contactezi asistența în loc să reîncerci actualizarea.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Treci la lunar';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price pe lună';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Înlocuiește plata anuală neachitată de $yearly. Se reînnoiește lunar. Anulezi oricând.';
  }

  @override
  String get monthlySwitchDeclined => 'Plată refuzată. Planul tău nu s-a schimbat.';

  @override
  String get monthlySwitchUnavailable => 'Trecerea nu este disponibilă acum. Actualizează cardul în schimb.';

  @override
  String get monthlySwitchDoneTitle => 'Acum plătești lunar';

  @override
  String monthlySwitchDoneBody(String price) {
    return '$price plătiți azi. Se reînnoiește lunar.';
  }

  @override
  String get processingDeleteScopeChanged => 'Lista de procesare s-a schimbat. Verifică lista și încearcă din nou.';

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
      other: '$limitString de minute gratuite',
      few: '$limitString minute gratuite',
      one: '$limitString minut gratuit',
    );
    return '$usedString din $_temp0 folosite';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Se resetează pe $date';
  }

  @override
  String get freeCapBody => 'Transcrierea gratuită în cloud este întreruptă temporar.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Transcriere în cloud nelimitată';

  @override
  String get freeCapProAccuracy => 'Cea mai bună acuratețe';

  @override
  String get freeCapProWaiting => 'Transcrie înregistrările în așteptare';

  @override
  String get planChoiceRowTitle => 'Alege cum continui transcrierea';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro sau pe acest telefon';

  @override
  String get freeCapPhoneSubtitle => 'Gratuit. Rămâne activ până revii.';

  @override
  String get transcribingOnThisPhone => 'Se transcrie pe acest telefon';

  @override
  String get getPro => 'Obține Pro';

  @override
  String get unlock => 'Deblochează';

  @override
  String get transcribeWith => 'Transcrie cu';

  @override
  String get omiCloud => 'Cloud Omi';

  @override
  String get thisPhone => 'Acest telefon';

  @override
  String get onDeviceReady => 'Gata';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Au rămas $left din $limit min · se resetează pe $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes minute în cloud disponibile';
  }

  @override
  String get switchBack => 'Revino';

  @override
  String get setUpThisPhone => 'Configurează acest telefon';

  @override
  String get speechRecognition => 'Recunoaștere vocală';

  @override
  String get audioStaysOnPhone => 'Sunetul rămâne pe telefon';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Descărcare de $size MB';
  }

  @override
  String get downloadNow => 'Descarcă acum';

  @override
  String get onWifiLater => 'Mai târziu pe Wi-Fi';

  @override
  String get conversationWritingSummary => 'Se scrie rezumatul tău…';

  @override
  String get onTheWayServerWork => 'Activitate raportată de server';

  @override
  String get finishNothingToProcess => 'Încă nu este nimic de procesat.';

  @override
  String get finishStillProcessing => 'Încă se procesează. Va apărea pe pagina principală.';

  @override
  String get finishBackToHome => 'Înapoi la pagina principală';

  @override
  String get conversationSummaryWhenItEnds => 'Rezumat când se încheie această conversație';

  @override
  String get deviceUploadsWaitingOnServer => 'Încărcări în așteptare pe server';

  @override
  String get syncSectionUploaded => 'Încărcate';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Audioul tău este în siguranță pe dispozitiv sau pe telefon';

  @override
  String conversationSummaryThrough(String time) {
    return 'Rezumat până la $time';
  }

  @override
  String get conversationRecentTranscript => 'Transcriere recentă';

  @override
  String get finishAlreadySaved => 'Salvată deja. Este în secțiunea Acasă.';

  @override
  String get finishAudioNotReceived => 'Fișierul audio este încă pe drum.';

  @override
  String get finishFailedOffline => 'Nu a funcționat. Fișierul tău audio este în siguranță.';

  @override
  String get finishFailed => 'Nu a funcționat. Fișierul tău audio este în siguranță.';

  @override
  String get micBlockedCannotRecord => 'Permite accesul la microfon pentru a înregistra.';

  @override
  String get couldNotStartRecording => 'Nu s-a putut porni înregistrarea.';

  @override
  String get restorePurchasesFailed => 'Nu am putut verifica planul tău.';

  @override
  String get firmwareCheckFailed => 'Nu s-a putut verifica dacă există actualizări.';

  @override
  String get conversationStillPublic => 'Este încă partajată prin link.';

  @override
  String get goalSaveFailed => 'Nu s-a putut salva obiectivul tău.';

  @override
  String get goalDeleteFailed => 'Nu s-a putut șterge. Obiectivul a fost restaurat.';

  @override
  String get goalsLoadFailed => 'Nu s-au putut încărca obiectivele tale.';

  @override
  String get missingTargetEndedRecording => 'Înregistrarea aceasta s-a încheiat.';

  @override
  String get missingTargetMemory => 'Această amintire nu mai există.';

  @override
  String get missingTargetTask => 'Această sarcină nu mai există.';

  @override
  String get missingTargetConversation => 'Nu s-a putut deschide această conversație.';

  @override
  String get couldNotRefreshConversations => 'Nu s-a putut actualiza.';

  @override
  String get connectDeviceForOfflineSync => 'Conectează-ți Omi pentru a sincroniza.';

  @override
  String get useDifferentAccountMessage =>
      'Sesiunea va fi închisă, iar setările Omi de pe acest telefon vor fi resetate.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Nu s-au găsit ochelarii. Sunt porniți?';

  @override
  String get couldNotMoveTask => 'Nu s-a putut muta sarcina.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Șters. Sarcinile blocate ($count) au fost păstrate.',
      one: 'Șters. 1 sarcină blocată a fost păstrată.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Nu s-a putut salva această modificare.';

  @override
  String get couldNotLoadNotificationSettings => 'Nu s-au putut încărca setările tale.';

  @override
  String get waitForOmiToFinish => 'Așteaptă ca Omi să termine.';

  @override
  String get voiceNoteTooShort => 'Prea scurt. Ține apăsat pentru a înregistra.';

  @override
  String get submitAppMissingFields => 'Adaugă nume, descriere, imagine, categorie și capacitate pentru a trimite.';

  @override
  String get appSetupNotFinished => 'Configurarea nu este încă finalizată.';

  @override
  String get finishNothingKeptTitle => 'Nimic de păstrat';

  @override
  String get submitAppFinishDetails => 'Completează detaliile de capacitate și preț de mai sus pentru a trimite.';

  @override
  String get finishNothingNew => 'Nimic nou deocamdată.';

  @override
  String get takingLongerThanUsual => 'Durează mai mult decât de obicei. Va apărea în secțiunea Acasă.';

  @override
  String get couldNotCheckOnIt => 'Nu am putut verifica. Încearcă din nou.';

  @override
  String get upgradeToOpenThisOne => 'Fă upgrade pentru a o deschide.';

  @override
  String get missingTargetConversationGone => 'Această conversație a fost ștearsă.';

  @override
  String get cantConnectRightNow => 'Nu se poate conecta momentan.';

  @override
  String get loadOlderFailed => 'Nu s-au putut încărca cele mai vechi. Atinge pentru a reîncerca.';

  @override
  String listeningWithDuration(String duration) {
    return 'Ascultare · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Așteaptă să se încheie pentru a o modifica.';

  @override
  String get finishedSummaryReady => 'Rezumat gata';

  @override
  String get writingSummaryStatus => 'Se scrie rezumatul…';

  @override
  String get stillWorkingOnIt => 'Încă lucrăm la asta.';

  @override
  String get deviceReadyToUse => 'Pregătit pentru utilizare';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Firmware-ul dispozitivului tău este prea vechi pentru această actualizare. Contactează echipa de asistență pentru ajutor la actualizarea dispozitivului.';

  @override
  String get firmwareUpdateAppRequired =>
      'Această actualizare de firmware necesită o versiune mai nouă a aplicației Omi. Actualizează aplicația din magazinul de aplicații, apoi verifică din nou.';

  @override
  String get quietPayerTitle => 'Nicio înregistrare de 5 zile';

  @override
  String get quietPayerMessage => 'Verifică-ți Omi.';

  @override
  String get quietPayerCheck => 'Verifică';

  @override
  String get playManageSubscription => 'Gestionează abonamentul';

  @override
  String get playBilledByGoogle => 'Facturat prin Google Play';

  @override
  String get playPurchasePending => 'Plata este în așteptare. Omi Pro începe imediat ce Google Play o confirmă.';

  @override
  String get playRestoreOtherSignIn =>
      'Omi Pro este pe alt cont. Conectează-te cu contul folosit la cumpărare sau contactează asistența.';

  @override
  String get playRestoreUnavailable => 'Nu am putut verifica achiziția. Încearcă din nou sau contactează asistența.';

  @override
  String get playRestoreSwitch => 'Schimbă contul';

  @override
  String get playRestoreSupport => 'Contactează asistența';

  @override
  String get playPurchaseOtherAccount => 'Această achiziție Google Play aparține altui cont Omi.';

  @override
  String get playPurchaseNotConfirmed => 'Nu am putut confirma încă achiziția. Vom reîncerca automat.';

  @override
  String get playRenewalTerms =>
      'Se reînnoiește automat la prețul afișat până când anulezi. Gestionează sau anulează oricând din Google Play.';

  @override
  String get playPaidAppUnavailable => 'Indisponibil pe Android';

  @override
  String get pageNotAvailableInApp => 'Această pagină nu este disponibilă în aplicație.';

  @override
  String get shopOrderPlacedCheckEmail => 'Comanda a fost plasată. Verifică e-mailul pentru confirmare.';

  @override
  String get prepaidCodeOnlyEntry => 'Valorifică un cod preplătit';

  @override
  String get prepaidCodeOnlyDiscountError => 'Aici pot fi valorificate doar codurile plătite integral în avans.';

  @override
  String get prepaidCodeEntry => 'Ai un cod?';

  @override
  String get prepaidCodeTitle => 'Folosește un cod';

  @override
  String get prepaidCodeFieldHint => 'Introdu codul tău';

  @override
  String get prepaidCodeRedeem => 'Folosește';

  @override
  String get prepaidCodeRedeemed => 'Cod folosit';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Acest cod nu este valid. Verifică-l și încearcă din nou.',
        'used': 'Acest cod a fost deja folosit.',
        'expired': 'Acest cod a expirat.',
        'hasPlan': 'Ai deja un plan. Codul tău nu a fost folosit. Folosește-l după ce planul tău se încheie.',
        'notPrepaid': 'Acest cod nu poate fi folosit aici. Folosește-l când alegi un plan.',
        'notEligible': 'Acest cod nu poate fi folosit în acest cont.',
        'rateLimited': 'Prea multe încercări. Încearcă mai târziu.',
        'other': 'Ceva nu a funcționat. Încearcă din nou.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Facturat prin omi.me. Anulează aici oricând.';

  @override
  String get playStripeBilledOnWebShort => 'Facturat prin omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Planul tău $plan este întrerupt.';
  }

  @override
  String get firmwareNewestSupportedForDevice =>
      'Dispozitivul tău are deja cea mai recentă versiune de firmware acceptată';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Sincronizează mai întâi înregistrările';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Unele înregistrări sunt încă pe dispozitivul tău. Lasă-le să termine de sincronizat cu telefonul tău, apoi pornește actualizarea.';

  @override
  String get deleteFromServerTitle => 'Ștergi peste tot?';

  @override
  String get deleteFromServerMessage =>
      'Această înregistrare a fost încărcată, dar nu a fost încă transcrisă. Ștergerea ei elimină definitiv și copia de pe serverele Omi, așa că nu va fi transcrisă niciodată. Acțiunea nu poate fi anulată.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Deja transcrisă. Șterge conversația ei pentru a o elimina.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Această înregistrare va fi procesată în continuare. Poți șterge conversația când apare.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Ștergerea de aici elimină copia de pe telefon. Conversațiile înregistrărilor deja transcrise rămân.';

  @override
  String get batteryRestartToRefresh => 'Repornește Omi pentru a actualiza valoarea';

  @override
  String get transcriptHoldLineHint => 'Ține apăsat pe un rând pentru a numi cine vorbește.';

  @override
  String get experimentalDesign => 'Design experimental';

  @override
  String get experimentalDesignDescription => 'Încearcă noul design înainte de lansare.';

  @override
  String get endConversationShort => 'Încheie';

  @override
  String get storageUploadedTitle => 'Deja încărcate';

  @override
  String get storageUploadedSubtitle => 'Transcrise. Dacă elimini copia de pe telefon, nu pierzi nimic.';

  @override
  String get storageFreeUpSpace => 'Eliberează spațiu';

  @override
  String get storageNotUploadedTitle => 'Încă neîncărcate';

  @override
  String get storageNotUploadedWarning => 'Dacă ștergi, acest audio se pierde definitiv.';

  @override
  String get storageDeleteEverything => 'Șterge tot';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Eliberezi $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Elimină copia de pe telefon a înregistrărilor audio deja transcrise. Conversațiile tale rămân.';

  @override
  String get storageDeletePendingMessage =>
      'Acest audio nu a fost încărcat, deci nu poate fi recuperat. Sincronizarea se pune pe pauză în timpul ștergerii.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Ștergi toate $duration de audio?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Include $duration care nu a fost încărcat și nu poate fi recuperat. Sincronizarea se pune pe pauză în timpul ștergerii.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Elimină toate înregistrările păstrate pe acest telefon. Conversațiile tale rămân.';

  @override
  String get storageClearStopping => 'Se oprește sincronizarea…';

  @override
  String storageClearDeleting(String progress) {
    return 'Se șterge… $progress';
  }

  @override
  String get storageClearVerifying => 'Se verifică ce a rămas…';

  @override
  String storageClearDone(String duration) {
    return 'S-au șters $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'S-au șters $deleted. $remaining nu au putut fi șterse.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration este încă pe Omi-ul tău. Conectează-l și încearcă din nou.';
  }

  @override
  String get storageClearFailed => 'Nu s-a putut șterge. Încearcă din nou.';

  @override
  String get syncDetailsBeingChecked => 'Copii de rezervă ale conversațiilor salvate';

  @override
  String get consentPromisesTitle => 'Conversațiile tale rămân ale tale';

  @override
  String get consentPromiseEncrypted => 'Criptate în timpul transferului și al stocării.';

  @override
  String get consentPromiseOpenSource => 'Omi este open source, așa că oricine poate verifica ce face.';

  @override
  String get consentPromiseDeleteAnytime => 'Poți șterge oricând orice conversație sau toate datele tale.';

  @override
  String get consentPromiseNoTraining => 'Partenerii noștri AI nu își antrenează modelele pe conversațiile tale.';

  @override
  String get permissionPrimingBlocked =>
      'Această funcție este dezactivată în Setări. Activeaz-o acolo pentru a o folosi.';

  @override
  String get permissionPrimingNotificationsTitle => 'Primește acțiunile de urmărire imediat ce sunt gata';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi trimite rezumate ale conversațiilor, mementouri pentru sarcini și răspunsuri din aplicațiile tale. Poți schimba oricând această opțiune în Setări.';

  @override
  String get permissionPrimingNotificationsCta => 'Permite notificările';

  @override
  String get permissionPrimingNotificationsSample => 'Conversația ta cu Sam: 3 acțiuni de urmărire de trimis';

  @override
  String get permissionPrimingLocationTitle => 'Ține minte unde s-au întâmplat lucrurile';

  @override
  String get permissionPrimingLocationBody =>
      'Omi folosește locația ta pentru a nota unde au avut loc conversațiile și pentru a oferi răspunsuri locale în chat (cum ar fi vremea și locurile din apropiere), folosind AI și căutarea pe web. Poți schimba acest lucru oricând în Setări.';

  @override
  String get permissionPrimingLocationCta => 'Permite accesul la locație';

  @override
  String get permissionPrimingLocationSample => 'Cafea cu Sam · Centru';

  @override
  String get permissionPrimingBackgroundTitle => 'Lasă Omi să ruleze în fundal';

  @override
  String get pairingHavingTrouble => 'Ai probleme?';

  @override
  String get pairingHoldCloseTitle => 'Ține Omi aproape de telefon';

  @override
  String get pairingLookingForOmi => 'Se caută Omi…';

  @override
  String get pairingConnecting => 'Se conectează…';

  @override
  String get pairingConnected => 'Conectat';

  @override
  String get pairingClosedCheckLight => 'Nicio lumină? Apasă butonul o dată ca să-l pornești.';

  @override
  String get pairingClosedCheckCharge => 'Tot nu e lumină? Încarcă-l câteva minute.';

  @override
  String get pairingClosedCheckNear => 'Ține dispozitivul lângă telefon, apoi încearcă din nou.';

  @override
  String get pairingPickerClosed => 'Niciun dispozitiv selectat.';

  @override
  String get pairingReadyTitle => 'Omi este gata';

  @override
  String get firstMemoryListeningDevice => 'Ascultă prin Omi';

  @override
  String get firstMemoryListeningPhone => 'Ascultă prin telefon';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi are nevoie de microfon ca să te audă.';

  @override
  String get firstMemoryAllowMicrophone => 'Permite microfonul';

  @override
  String get firstMemoryCouldNotStart => 'Omi nu a putut începe să asculte. Poți sări peste acest pas deocamdată.';

  @override
  String get firstMemoryFreeTalkTitle => 'Povestește-i lui Omi despre săptămâna ta';

  @override
  String get firstMemoryFreeTalkDevice =>
      'Vorbește pur și simplu. Omi te ascultă deja, nu trebuie să apeși niciun buton.';

  @override
  String get firstMemoryFreeTalkPhone => 'Vorbește pur și simplu. Deocamdată, Omi ascultă prin telefon.';

  @override
  String get firstMemoryFreeTalkHints =>
      'De exemplu: la ce lucrezi, ce îți place să faci în timpul liber sau pe cine vei vedea săptămâna aceasta.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Cuvintele tale vor apărea aici în timp ce vorbești.';

  @override
  String get pairingAddDevice => 'Adaugă dispozitiv';

  @override
  String get pairingAddDeviceHint =>
      'Pornește dispozitivul și ține-l aproape de telefon, apoi atinge Adaugă dispozitiv.';

  @override
  String get pairingLookingForDevice => 'Se caută dispozitivul…';

  @override
  String get pairingConnectFailed =>
      'Conectarea nu a reușit. Verifică dacă lumina este roșie și dacă dispozitivul este lângă telefon sau alege alt dispozitiv.';

  @override
  String get pairingPickerUnavailable => 'Nu am putut începe conectarea. Încearcă din nou puțin mai târziu.';

  @override
  String get pairingSetupFailed =>
      'Configurarea nu s-a încheiat. Ține dispozitivul aproape de telefon și încearcă din nou.';

  @override
  String get deviceOnboardingSkipStep => 'Omite acest pas';

  @override
  String get voiceProfileNotesOnTheWay => 'Notițele tale sunt în drum spre Acasă';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi înregistrează o conversație chiar acum. Deschide-o din partea de sus a ecranului Acasă și atinge „Încheie conversația”, apoi revino pentru a-ți învăța vocea pe Omi.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Derulează înapoi cu $seconds secunde';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Derulează înainte cu $seconds secunde';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Timp de vorbire $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Redă fragmentul de la $time';
  }

  @override
  String get speakerClipStop => 'Oprește fragmentul';

  @override
  String playbackSpeedChange(String speed) {
    return 'Schimbă viteza la $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'de pe Omi';

  @override
  String get deviceNotUploading => 'Nu se încarcă';

  @override
  String get deviceSafeOnPhone => 'în siguranță pe acest telefon';

  @override
  String deviceUploadingQueue(String duration) {
    return 'Se încarcă $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Audio-ul este transferat de pe Omi pe acest telefon. Conversațiile se completează pe măsură ce acesta ajunge.';

  @override
  String get uploadsNotGoingThrough => 'Încărcările nu funcționează';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count înregistrări sunt în siguranță pe acest telefon. Omi încearcă din nou automat.',
      one: '1 înregistrare este în siguranță pe acest telefon. Omi încearcă din nou automat.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Nu s-a putut încărca';

  @override
  String get localAudioKeepRecent => 'Ultimele 7 zile';

  @override
  String get localAudioKeepAlways => 'Întotdeauna';

  @override
  String get localAudioKeepRecentSubtitle => 'Conversațiile recente se redau imediat. Până la 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Fiecare înregistrare rămâne pe acest telefon.';

  @override
  String get syncCardNoNewRecordings => 'Nu există înregistrări noi de sincronizat';

  @override
  String get deviceAlsoCatchingUp => 'se transferă și de pe Omi';

  @override
  String localAudioKeepDays(int days) {
    return '$days zile';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Până când o ștergi';

  @override
  String get localAudioKeepCurrentSubtitle =>
      'Setarea ta actuală. Alege una dintre opțiunile de mai jos pentru a o schimba.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Păstrezi doar ultimele 7 zile?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Audio-ul mai vechi de 7 zile va fi eliminat de pe acest telefon. Conversațiile tale rămân, iar audio-ul păstrat de Omi în cloud rămâne acolo.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Elimină audio-ul mai vechi';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count înregistrări în așteptare',
      one: '1 înregistrare în așteptare',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Păstrate în siguranță · deblochează pentru a citi';

  @override
  String get homeLockedSubtitleNoPlans => 'În siguranță · procesare în pauză';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count note mai vechi',
      one: '1 notă mai veche',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Peste 30 de zile · nu a fost ștearsă';

  @override
  String get olderNotesTitle => 'Mai vechi de 30 de zile';

  @override
  String get olderNotesPlan =>
      'Planul gratuit arată notele din ultimele 30 de zile. Pro le arată din nou pe cele mai vechi.';

  @override
  String get freeHistoryNoticeTitle => 'Notele mai vechi vor avea nevoie de Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Începând cu $date, planul gratuit arată notele din ultimele $days de zile. Notele mai vechi sunt ascunse, nu șterse. Pro le arată din nou pe toate. Poți exporta totul oricând în Setări, la $page.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Nimic nu a fost șters. Poți exporta totul în Setări, la $page.';
  }

  @override
  String get homeTakingLonger => 'Durează mai mult decât de obicei';

  @override
  String get homeFinishingOpensWhenReady => 'Se deschide imediat ce este gata';

  @override
  String get activityOnThisPhone => 'Pe acest telefon';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nu am putut stabili din ce cont s-au făcut $count de înregistrări pe acest telefon. Rămân pe telefon.',
      many: 'Nu am putut stabili din ce cont s-au făcut $count de înregistrări pe acest telefon. Rămân pe telefon.',
      few: 'Nu am putut stabili din ce cont s-au făcut $count înregistrări pe acest telefon. Rămân pe telefon.',
      one: 'Nu am putut stabili din ce cont s-a făcut $count înregistrare pe acest telefon. Rămâne pe telefon.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count înregistrări, păstrate doar pe acest telefon',
      one: '1 înregistrare, păstrată doar pe acest telefon',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Transcrie tot';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Nu s-a putut finaliza „$title”';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Nu s-a putut finaliza o conversație';

  @override
  String get homeRecordingCouldNotSend => 'Nu s-a putut trimite o înregistrare';

  @override
  String get cancelCheckMyOmi => 'Verifică Omi-ul meu';

  @override
  String get firstMemoryKeepTalking => 'Continuă să vorbești…';

  @override
  String get firstMemoryGotYourVoice => 'Vocea ta a fost recunoscută';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/lună';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Economisești $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Salvată. A început o conversație nouă.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Dezactivează / Activează sunetul';

  @override
  String get pairingWakeStepPress => 'Apasă butonul până când Omi vibrează.';

  @override
  String get pairingWakeStepLight =>
      'Caută o lumină roșie, continuă sau intermitentă. Roșu înseamnă că este pornit și gata de asociere. Lumina este deja roșie? Ești gata.';

  @override
  String get pairingWakeStepClose => 'Ține-l lângă telefon, apoi atinge Continuă.';

  @override
  String get pairingChooseDifferentDevice => 'Alege alt dispozitiv';

  @override
  String get pairingStillConnecting =>
      'Se conectează în continuare… Verifică dacă lumina este roșie și dacă dispozitivul este chiar lângă telefon.';

  @override
  String get pairingSwitchingDevice => 'Se încheie această conexiune…';

  @override
  String get pairingHelpTitle => 'Ajutor pentru asociere';

  @override
  String get pairingHelpLightTitle => 'Ce înseamnă lumina';

  @override
  String get pairingHelpLightRed => 'Roșu: pornit și gata de asociere';

  @override
  String get pairingHelpLightBlinking => 'Roșu intermitent: pornit și așteaptă ca telefonul să-i seteze ceasul';

  @override
  String get pairingHelpLightBlue => 'Albastru: conectat la telefon';

  @override
  String get pairingHelpLightOff => 'Fără lumină: este oprit sau bateria este descărcată. Încarcă-l câteva minute.';

  @override
  String get pairingHelpPowerTitle => 'Pornirea și oprirea';

  @override
  String get pairingHelpTurnOn => 'Pornire: apasă butonul până când Omi vibrează.';

  @override
  String get pairingHelpTurnOff => 'Oprire: ține apăsat butonul timp de 3 secunde.';

  @override
  String get pairingHelpWaitAfterOff => 'Tocmai l-ai oprit? Așteaptă câteva secunde înainte să-l pornești din nou.';

  @override
  String get pairingHelpStillTitle => 'Tot nu se conectează?';

  @override
  String get pairingHelpKeepClose => 'Ține Omi chiar lângă telefon, cu Bluetooth pornit.';

  @override
  String get pairingHelpRestart => 'Oprește și repornește Omi, apoi încearcă din nou.';

  @override
  String get pairingHelpOtherDevices => 'Folosești alt dispozitiv? Vezi toate dispozitivele compatibile';

  @override
  String get connectClaudeTitle => 'Conectează Claude';

  @override
  String get connectClaudeStepCopy => 'Copiem linkul serverului Omi';

  @override
  String get connectClaudeStepAdd => 'Lipește-l într-un conector personalizat';

  @override
  String get connectClaudeStepApprove => 'Atinge Adaugă, apoi Conectează și autentifică-te în Omi';

  @override
  String get connectClaudeStepRoutine => 'Dă-i numele Omi și lipește ce am copiat';

  @override
  String get connectClaudeStepApi => 'Atinge API, apoi Creează';

  @override
  String get connectClaudeStepToken => 'Copiază tokenul, revino și lipește-l';

  @override
  String get connectClaudePasteEmpty => 'Nu este nimic de lipit. Copiază mai întâi în Claude.';

  @override
  String get connectClaudeTokenMissing => 'Acesta nu este tokenul. Copiază-l în Claude și lipește-l aici.';

  @override
  String get connectClaudeRejected => 'Claude nu a acceptat acest token. Creează unul nou în Claude și lipește-l.';

  @override
  String get connectClaudeStepLink => 'Atinge Gata, copiază linkul API, revino și lipește-l';

  @override
  String get connectClaudeLinkMissing => 'Acesta nu este linkul API. Copiază-l în Claude și lipește-l aici.';

  @override
  String get connectClaudeOpen => 'Copiază linkul și deschide Claude';

  @override
  String get disconnectClaude => 'Deconectează Claude';

  @override
  String get disconnectClaudeQuestion => 'Deconectezi Claude?';

  @override
  String get disconnectClaudeMessage =>
      'Claude nu va mai putea accesa amintirile, conversațiile sau sarcinile tale din Omi.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Dacă Claude solicită un OAuth Client ID, introdu $clientId și lasă secretul clientului necompletat.';
  }

  @override
  String get connectAiPromptGearHint => 'Conectează ChatGPT, Claude sau agenții tăi oricând din Setări.';

  @override
  String get recapNotifyTitle => 'Rezumatul tău zilnic este gata';

  @override
  String get recapNotifyBody =>
      'Omi îți face rezumatul zilei: cele mai importante momente, decizii și sarcini. Activează notificările ca să primești fiecare rezumat imediat ce este gata.';

  @override
  String get recapNotifyAllow => 'Activează notificările';

  @override
  String get livePreviewLiveTextReason => 'Vezi cum apar cuvintele tale în timp ce vorbești.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Dacă începi azi, prima plată în jurul datei de $date';
  }

  @override
  String get storageDeleteFromPhone => 'Șterge de pe acest telefon';

  @override
  String get storageDeleteFromOmi => 'Șterge de pe Omi-ul tău';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Ștergi $duration de pe acest telefon?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Ștergi $duration de pe Omi-ul tău?';
  }

  @override
  String get pairingYourDevices => 'Dispozitivele tale';

  @override
  String get pairingYourDevicesHint => 'Atinge dispozitivul la care vrei să te conectezi.';

  @override
  String get pairingDeviceNearby => 'În apropiere';

  @override
  String get pairingDeviceNotNearby => 'Nu este în apropiere';

  @override
  String get pairingDeviceChecking => 'Se verifică…';

  @override
  String get pairingDeviceCurrent => 'Dispozitiv curent';

  @override
  String get pairingDeviceCouldNotConnect => 'Nu s-a putut conecta';

  @override
  String get pairingDeviceOptions => 'Opțiuni dispozitiv';

  @override
  String get pairingRemoveDevice => 'Elimină din Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Nu s-a putut elimina acest dispozitiv. Încearcă din nou sau elimină-l din Setări > Omi > Accesorii.';

  @override
  String get pairingPairNewDevice => 'Asociază un dispozitiv nou';

  @override
  String get pairingNewDeviceHint =>
      'Deja conectat anterior? Alege-l de mai sus. Pentru un dispozitiv nou, pornește-l și ține-l aproape de telefon.';

  @override
  String get voiceSetupTitle => 'Învață-o pe Omi să recunoască vocile';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total gata';
  }

  @override
  String get voiceSetupReadyTitle => 'Recunoașterea vocală este activată';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Voci recunoscute de Omi: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Vocea ta';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi îți recunoaște vocea';

  @override
  String get voiceSetupOwnVoiceTodo => 'Astfel, Omi nu te va confunda niciodată cu altcineva';

  @override
  String get voiceSetupCloudAudio => 'Audio în cloud';

  @override
  String get voiceSetupCloudAudioDone => 'Înregistrările sunt salvate, ca Omi să poată învăța din ele';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi învață vocile din înregistrările salvate';

  @override
  String get voiceSetupRemember => 'Ține minte vocile persoanelor etichetate';

  @override
  String get voiceSetupRememberDone => 'Omi păstrează o mostră scurtă din vocea fiecărei persoane pe care o etichetezi';

  @override
  String get voiceSetupRememberTodo => 'Omi păstrează o mostră scurtă când etichetezi pe cineva';

  @override
  String get voiceSetupTurnOn => 'Activează';

  @override
  String get voiceSetupTeach => 'Învață-o pe Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Activează salvarea vocilor, ca Omi să îl poată recunoaște pe $name data viitoare.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Audio în cloud este dezactivat';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi învață vocile din înregistrările salvate. Activează audio în cloud pentru ca Omi să îl poată recunoaște pe $name.';
  }

  @override
  String get voiceNotSaved => 'Vocea nu a fost salvată';

  @override
  String get personVoiceSection => 'Voce';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi recunoaște vocea lui $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi învață vocea lui $name…';
  }

  @override
  String get personVoiceNoSample => 'Încă nu există nicio mostră vocală';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Etichetează-l pe $name într-o conversație, iar Omi va păstra o mostră scurtă din vocea lui.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Încă aproximativ $seconds s de vorbire clară de la $name vor fi suficiente.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi are nevoie și de o mostră vocală de la $name. Mai întâi finalizează configurarea vocii în Persoane.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi are nevoie și de o mostră vocală de la $name. Etichetează persoana într-o conversație.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Nu s-au putut șterge toate persoanele: $deleted/$total șterse. Încearcă din nou pentru restul.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi înregistrează o conversație chiar acum. Încheie-o, iar Omi o va salva ca de obicei, apoi îți va asculta vocea.';

  @override
  String get voiceProfileEndAndTeach => 'Încheie conversația și învață-o pe Omi';

  @override
  String get voiceProfileOmiPaused => 'Omi este în pauză. Reia înregistrarea pentru a-i învăța vocea ta lui Omi.';

  @override
  String get voiceProfileCouldNotResume => 'Înregistrarea nu a putut fi reluată. Încearcă din nou.';

  @override
  String get voiceProfileCouldNotEnd => 'Conversația nu a putut fi încheiată. Încearcă din nou.';

  @override
  String get voiceSetupReadyEmpty =>
      'Spune numele cuiva în timpul unei conversații, iar Omi va învăța să-i recunoască vocea';

  @override
  String get storageOnThisPhone => 'Pe acest telefon';

  @override
  String get storageOnYourOmi => 'Pe Omi-ul tău';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'Pe acest telefon $phone · Pe Omi-ul tău $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Ștergi $duration de audio?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration pe telefonul tău';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi a păstrat acest audio pe telefonul tău. Telefonul tău îl transcrie gratuit în timp ce se încarcă.';

  @override
  String get phoneKeptAudioTranscribing => 'Se transcrie pe acest telefon…';

  @override
  String get phoneKeptAudioSettingUp => 'Se pregătește transcrierea pe telefon';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Conectează-te la Wi-Fi pentru a configura transcrierea pe telefon';

  @override
  String get phoneKeptAudioUnsupported =>
      'Acest telefon nu poate transcrie pe dispozitiv. Fă upgrade la Omi Pro pentru transcriere în cloud.';

  @override
  String get processOnPhoneNow => 'Transcrie pe acest telefon';

  @override
  String get useThisMonthsMinutes => 'Folosește minutele din această lună';

  @override
  String get phoneKeptUploadStarted => 'Se încarcă folosind minutele din această lună';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration în așteptare';
  }

  @override
  String get heldAudioWaitingTitle => 'În așteptarea procesării';

  @override
  String get heldAudioWaitingStatus => 'În așteptarea procesării';

  @override
  String get heldAudioKeptNotice => 'Salvat pe telefonul tău. Serverele noastre îl păstrează 60 de zile.';

  @override
  String get heldAudioUpgradeToProcess => 'Fă upgrade pentru a procesa acum';

  @override
  String get cloudHeldAudioBody =>
      'Procesarea acum folosește minutele din această lună, începând cu cele mai noi înregistrări.';

  @override
  String get cloudHeldAudioProcessing => 'Se procesează';

  @override
  String heldProcessStarted(String duration) {
    return 'Se procesează $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Se procesează $processed. $left nu s-au încadrat în minutele acestei luni.';
  }

  @override
  String get heldProcessNoMinutes => 'Nu mai ai minute luna aceasta';

  @override
  String get heldProcessNothingWaiting => 'Nu există nimic în așteptare pentru procesare';

  @override
  String get onDeviceChargingOnly => 'Descarcă doar în timpul încărcării';

  @override
  String get onDeviceModelChoice => 'Model';

  @override
  String get onDeviceModelChoiceBody =>
      'Fiecare model acoperă limbi diferite. Se descarcă doar modelul pe care îl folosești.';

  @override
  String get onDeviceModelAuto => 'Automat';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Automat ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Alege modelul pentru limba transcrierii tale. La tine este folosit $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 de limbi europene, inclusiv engleză, spaniolă, franceză, germană, italiană, portugheză, poloneză, neerlandeză, rusă și ucraineană.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Chineză, cantoneză, japoneză, coreeană și engleză.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Aproape 100 de limbi. Folosește acest model când celelalte nu acoperă limba ta.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Aproape 100 de limbi. Mai mic și mai rapid, dar mai puțin precis.';

  @override
  String get onDeviceModelLowMemory =>
      'Acest telefon are mai puțin de 6 GB de memorie, așa că folosește Whisper base în locul modelelor mai mari.';

  @override
  String get onDeviceModelSwitchTitle => 'Schimbi modelul vocal?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Modelul actual va fi șters de pe acest telefon, iar $model ($size) va fi descărcat.';
  }

  @override
  String get onDeviceModelSwitch => 'Schimbă';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Puneți Omi pe încărcător pentru actualizare. Nivelul bateriei afișat poate fi învechit.';

  @override
  String get pairingDeviceStillConnecting => 'Încă se conectează · ține-l lângă telefonul tău';

  @override
  String get pairingDeviceTapToRetry => 'Apasă pentru a încerca din nou';

  @override
  String get pairingStopConnecting => 'Oprește conectarea';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Nu sunt în apropiere ($count)';
  }

  @override
  String get recapRecordedTitle => 'Timp de înregistrare';

  @override
  String get recapRecordedExplainer => 'Vorbire înregistrată în conversațiile din acest rezumat.';

  @override
  String get recapScreenTimeTitle => 'Timp petrecut pe ecran';

  @override
  String get recapScreenTimeExplainer => 'De la Omi pentru Mac. Pauzele de peste 5 minute nu sunt luate în calcul.';

  @override
  String get recapNoMemories => 'Nicio amintire nouă în acest rezumat.';

  @override
  String get recapNoTasks => 'Nicio sarcină nouă în acest rezumat.';

  @override
  String get newOwnerOfferTitle => 'Înainte să pleci';

  @override
  String get newOwnerOfferSubtitle =>
      'Ia primul an de Omi Pro la un preț exclusiv pentru proprietarii noi, o singură dată.';

  @override
  String get newOwnerOfferPeriod => 'pentru primul an';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Apoi $regular/an. Anulează oricând.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Oferta se încheie pe $date';
  }

  @override
  String get newOwnerOfferCta => 'Profită de ofertă';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Astăzi se încasează $price. Se reînnoiește la $regular/an, dacă nu anulezi din Setări > Plan și utilizare.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Primul an de Pro la $price până pe $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Ultima zi pentru prețul de proprietar nou';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Oferta de $price pentru primul an de Pro se încheie pe $date';
  }

  @override
  String get connectAgentAdd => 'Adaugă un agent';

  @override
  String get connectAgentAddTitle => 'Adaugă un agent';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, asistentul meu…';

  @override
  String get connectAgentAddNameEmpty => 'Introdu un nume pentru agent.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Folosește cel mult $max de caractere.';
  }

  @override
  String get connectAgentAddNameReserved => 'Folosește un nume fără „(Omi app)”.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Ai conectat deja un agent pe nume $name. Deschide-l în schimb din listă.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Cheie copiată. Lipește-o doar în seiful de secrete al agentului tău, apoi golește clipboardul.';

  @override
  String get connectAgentCopyKeyQuestion => 'Copiezi chiar cheia?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Oricine are această cheie poate citi amintirile și conversațiile tale din Omi până când o revoci. Lipește-o doar în seiful de secrete al lui $name, niciodată într-un chat.';
  }

  @override
  String get connectAgentCopyKey => 'Copiază cheia';

  @override
  String get connectAgentKeyWhat => 'Cheie';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Deconectezi $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Lipește promptul în Muse';

  @override
  String get connectMuseStepClientId => 'Introdu ID-ul de client Omi';

  @override
  String get connectMuseStepApprove => 'Deschide linkul și autentifică-te în Omi';

  @override
  String get connectMuseCopyClientId => 'Copiază ID-ul clientului';

  @override
  String get connectMuseClientIdWhat => 'ID-ul clientului';

  @override
  String get homeAgentCardTitle => 'Conectează la Omi instrumentele AI pe care le folosești deja';

  @override
  String get onboardingAiToolsTitle => 'Ce AI folosești?';

  @override
  String get onboardingAiToolsOther => 'Altele';

  @override
  String get moreAgents => 'Mai mulți agenți';

  @override
  String get moreApps => 'Mai multe aplicații';

  @override
  String get connectAgentAgents => 'Agenți';

  @override
  String get connectAgentWaitingToConnect => 'În așteptarea conexiunii';

  @override
  String get connectAgentLinkOnce => 'Linkul funcționează o singură dată și expiră în 1 oră.';

  @override
  String get connectAgentNewLinkShort => 'Link nou';

  @override
  String get onboardingAiToolsNone => 'Nu folosesc instrumente AI';

  @override
  String get onboardingAiToolsPick => 'Alege unul pentru a-l conecta la Omi.';

  @override
  String get deviceLinkNotConnected => 'Neconectat';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Neconectat de la $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device nu este în apropiere';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Adu-l mai aproape sau verifică dacă este încărcat';

  @override
  String get yourDaysTitle => 'Zilele tale';

  @override
  String get yourDaysPreviousWeek => 'Săptămâna precedentă';

  @override
  String get yourDaysNextWeek => 'Săptămâna următoare';

  @override
  String get yourDaysPreviousMonth => 'Luna precedentă';

  @override
  String get yourDaysNextMonth => 'Luna următoare';

  @override
  String get yourDaysLoadFailed => 'Nu s-au putut încărca zilele tale';

  @override
  String get yourDaysCountsPartial => 'Este posibil ca unele conversații să lipsească din aceste cifre';

  @override
  String get yourDaysAskAboutWeek => 'Întreabă despre această săptămână';

  @override
  String get yourDaysTodaySoFar => 'Astăzi până acum';

  @override
  String yourDaysRecapTonight(String time) {
    return 'rezumat diseară la $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Încă fără rezumat';

  @override
  String get yourDaysWriteRecap => 'Scrie rezumatul';

  @override
  String get yourDaysWriting => 'Se scrie…';

  @override
  String get yourDaysNothingRecorded => 'Nicio înregistrare';

  @override
  String get yourDaysLight => 'Puțin';

  @override
  String get yourDaysBusy => 'Mult';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count zile',
      one: '1 zi',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Rezumă aceste zile';

  @override
  String get yourDaysAsk => 'Întreabă despre ele';

  @override
  String get yourDaysSeeConversations => 'Vezi conversațiile';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Rezumă zilele mele ($range): ce s-a întâmplat, ce am decis și ce rămâne încă deschis.';
  }

  @override
  String get activityLogTitle => 'Jurnal de activitate';

  @override
  String get activityLogChangesTitle => 'Modificări făcute de Omi';

  @override
  String get activityLogHistoryTitle => 'Istoric de procesare';

  @override
  String get activityLogHistoryEmpty => 'Nimic de afișat';

  @override
  String get activityLogAllChanges => 'Toate modificările';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'A aranjat $count persoane',
      one: 'A aranjat 1 persoană',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'A actualizat $count amintiri',
      one: 'A actualizat 1 amintire',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'A actualizat $count sarcini',
      one: 'A actualizat 1 sarcină',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'A corectat $count ortografii',
      one: 'A corectat 1 ortografie',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'A actualizat $count conversații',
      one: 'A actualizat 1 conversație',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'A făcut $count modificări',
      one: 'A făcut 1 modificare',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Înregistrare · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream a aranjat $count persoane',
      one: 'Dream a aranjat 1 persoană',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream a făcut $count modificări',
      one: 'Dream a făcut 1 modificare',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Doar $count înregistrări pe acest telefon',
      one: 'Doar 1 înregistrare pe acest telefon',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Trimite înainte de $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Apasă pentru a încerca din nou';

  @override
  String get phoneOnlyRecordingPaused => 'Înregistrare în pauză';

  @override
  String get phoneOnlySheetTitle => 'Doar pe acest telefon';

  @override
  String get phoneOnlySheetBody => 'Omi poate transcrie audio cu vechime de până la 60 de zile.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Mai sunt $count zile',
      one: 'Mai este 1 zi',
      zero: 'Ultima zi',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Transcrie tot';

  @override
  String get phoneOnlyTranscribeBoth => 'Transcrie ambele';

  @override
  String get phoneOnlyRemindLater => 'Amintește-mi în 3 zile';

  @override
  String get phoneOnlySaveAudio => 'Salvează audio';

  @override
  String get phoneOnlySaveAll => 'Salvează tot';

  @override
  String get phoneOnlySaveFailed => 'Nu s-a putut salva audio-ul.';

  @override
  String get phoneOnlyTooOld => 'Prea veche pentru transcriere';

  @override
  String get yourDaysAskWeekDraft => 'Rezumă săptămâna aceasta';

  @override
  String get yourDaysAskDaysDraft => 'Rezumă zilele acestea';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count în plus',
      one: '+1 în plus',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Conectează Omi la agenții tăi AI';

  @override
  String get onboardingAiToolsMemoryTitle => 'Dă-i asistentului tău AI o memorie';

  @override
  String get onboardingAgentExample1 => 'Priya vrea factura pentru Halvorsen până joi. O pregătesc?';

  @override
  String get onboardingAgentExample2 => 'Marcus vrea să discutați prețurile marți la 10. Trimit invitația?';

  @override
  String get onboardingAgentExample3 =>
      'Dana zice că reînnoirea depinde de remedierea onboardingului. Compun un răspuns?';

  @override
  String get onboardingAgentExample4 => 'Lena zice că întâlnirea s-a mutat la Asheville. Schimb rezervarea la hotel?';

  @override
  String get onboardingAgentExample5 => 'Joon vrea chestionarul de securitate înainte de apelul cu Acme. Îl încep?';

  @override
  String get onboardingAgentExample6 => 'Ines zice că boardul vrea date despre clienții pierduți, nu venituri. Refac?';

  @override
  String get onboardingAgentExample7 => 'Tom a mutat întâlnirea 1:1 pe miercuri. Vrea întâi o schiță a planului.';

  @override
  String get onboardingAgentExample8 => 'Kenji vrea doar 5 pe lista de interviuri până pe 14. Îi selectez?';

  @override
  String get onboardingAgentExample9 => 'I-ai promis lui Ben un răspuns despre prețul pilotului după apel. Îl schițez?';

  @override
  String get onboardingAgentExample10 => 'Echipa Rosei vrea planul de migrare în scris înainte de evaluarea de luni.';

  @override
  String get onboardingAgentExample11 => 'Ziua Miei e sâmbătă. A pomenit de o geacă albastră. O caut?';

  @override
  String get onboardingAgentExample12 => 'Bunica face 90 de ani în iunie. Îți amintesc s-o suni în săptămâna aceea?';

  @override
  String get onboardingAgentExample13 => 'Jonah vrea de ziua lui kitul de construit robotul roșu. Îl caut?';

  @override
  String get onboardingAgentExample14 => 'Keiko are recital joi la 18:00. Mut apelul tău de la aceeași oră?';

  @override
  String get onboardingAgentExample15 => 'Sora lui Ravi vine vineri. Vrei idei de cină pentru patru?';

  @override
  String get onboardingAgentExample16 => 'Aniversarea voastră e pe 14 și ai zis că Maren vrea un pick-up.';

  @override
  String get onboardingAgentExample17 => 'Hana ți-a cerut rețeta de maia. Vrei să i-o trimit?';

  @override
  String get onboardingAgentExample18 => 'Mama ta face 60 de ani în aprilie. Încep să planific o excursie la Kyoto?';

  @override
  String get onboardingAgentExample19 => 'I-ai promis lui Noor pozele de Eid. Le trimit acum?';

  @override
  String get onboardingAgentExample20 =>
      'Dev aterizează vineri la 9:40 și ai zis că-l iei de la aeroport. Adaug în calendar?';

  @override
  String get onboardingAgentExample21 => 'Instalatorul vine marți între 8 și 12. Îți blochez dimineața în calendar?';

  @override
  String get onboardingAgentExample22 => 'Frânele costă 640 USD și trebuie reparate până în martie. Pun un memento?';

  @override
  String get onboardingAgentExample23 => 'Dna Okafor a cerut formularul pentru excursie până luni. Îți amintesc?';

  @override
  String get onboardingAgentExample24 => 'Chiria crește la 1.850 USD de la 1 feb. Verific data notificării?';

  @override
  String get onboardingAgentExample25 => 'Nu mai ai ouă și lapte de ovăz. Le adaug pe amândouă pe listă?';

  @override
  String get onboardingAgentExample26 => 'Ți s-a spus că pașaportul expiră în mai. Încep demersurile pentru unul nou?';

  @override
  String get onboardingAgentExample27 => 'Pianul se mută joia la 16:15. Schimb ora la care o iei pe Maya?';

  @override
  String get onboardingAgentExample28 => 'Veterinarul zice că Biscuit trebuie vaccinat pe 3 martie. Fac programarea?';

  @override
  String get onboardingAgentExample29 => 'Biroul de autorizații închide vinerea la 16:00. Mergi joi?';

  @override
  String get onboardingAgentExample30 => 'Contabilul vrea chitanțele până pe 31 ianuarie. Creez un dosar?';

  @override
  String get onboardingAgentExample31 => 'Ai zis că vrei să înveți portugheză. Rezerv 10 minute pe zi?';

  @override
  String get onboardingAgentExample32 => 'Am salvat localul de pe Fifth Avenue cu cel mai bun ramen, după tine.';

  @override
  String get onboardingAgentExample33 =>
      'Ai pomenit maratonul de trei ori săptămâna asta. Vrei un plan de antrenament?';

  @override
  String get onboardingAgentExample34 =>
      'Trei persoane au recomandat aceeași carte despre Kyoto. E pe lista ta de lectură.';

  @override
  String get onboardingAgentExample35 => 'Ai zis că-l suni înapoi pe tata. Îți rezerv 20 de minute duminică?';

  @override
  String get onboardingAgentExample36 => 'Am salvat ideea de pe drumul spre casă cu mica bibliotecă din hol.';

  @override
  String get onboardingAgentExample37 => 'Joi vrei s-o întrebi pe Maya de job. Îți pregătesc câteva notițe?';

  @override
  String get onboardingAgentExample38 => 'Am rezumat cursul în trei idei și am inclus întrebarea ta. Vrei să-l vezi?';

  @override
  String get onboardingAgentExample39 => 'La cină ai zis că ați fost la Lisabona în 2019, nu în 2018. Verific?';

  @override
  String get onboardingAgentExample40 => 'La plimbare, i-ai promis lui Jen rețeta. O trimit acum?';

  @override
  String get onboardingAgentExample41 =>
      'Fiica ta a întrebat de trei ori despre Lună. Îi pregătesc un răspuns pe înțelesul ei?';

  @override
  String get onboardingAgentExample42 => 'I-ai zis meșterului „tipul cu duba”. Vrei numărul lui?';

  @override
  String get onboardingAgentExample43 => 'Pe hol ai zis „hai să reluăm discuția despre buget joi”. Pun în calendar?';

  @override
  String get onboardingAgentExample44 => 'Mai alergi cei 5 km sâmbătă? Îți pun un memento la 6:30?';

  @override
  String get onboardingAgentExample45 => 'I-ai zis Anei că nu mai mergeți la Berlin. Anulez rezervarea la hotel?';

  @override
  String get onboardingAgentExample46 => 'Ai zis că localul thailandez închide la 22:00. E 21:40. Sun în avans?';

  @override
  String get onboardingAgentExample47 => 'Ai zis că busuiocul se ofilește. Îți amintesc să-l uzi?';

  @override
  String get homeListeningHintMessage => 'Vorbește ca de obicei. Un rezumat apare la câteva minute după ce termini.';

  @override
  String get homeSampleConversationTitle => 'Prima ta zi cu Omi';

  @override
  String get homeSampleConversationLabel => 'Exemplu';

  @override
  String get homeSampleConversationSummary =>
      'Cabinetul stomatologic trebuie să-ți mute detartrajul de joi. Ți-au oferit vineri la 10 și îl păstrează dacă suni înapoi până miercuri.';

  @override
  String get homeSampleConversationTask => 'Sună la cabinetul stomatologic până miercuri ca să confirmi vineri la 10';

  @override
  String get homeSampleConversationLine1 =>
      'Bună ziua, vă sunăm de la cabinetul stomatologic. Trebuie să vă mutăm detartrajul de joi.';

  @override
  String get homeSampleConversationLine2 => 'Vinerea ar putea merge. Verific și vă sun înapoi.';

  @override
  String get homeSampleConversationLine3 => 'Sigur. Vineri la 10 e liber. Sunați-ne până miercuri și vi-l păstrăm.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Se pregătesc $doneString din $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Salvate: $savedString din $totalString fișiere. Nu s-au putut citi: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Spațiu liber insuficient. Salvarea acestui audio necesită aproximativ $gigabytesString GB liberi.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Înregistrări care nu pot fi asociate contului tău: $count',
      one: '1 înregistrare nu poate fi asociată contului tău',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pot proveni de la alt cont folosit pe acest telefon.',
      one: 'Poate proveni de la alt cont folosit pe acest telefon.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Descarcă tot';

  @override
  String get captureCheckSttKey => 'Verifică cheia API';

  @override
  String get captureSttAudioRefused => 'O parte din audio nu a fost transcris';

  @override
  String get capturePhoneWarm => 'Telefon cald, pauză';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Primește încă $days zile gratuite. Perioada ta de probă durează acum până pe $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Primește încă $days zile gratuite';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Gata. Perioada ta de probă gratuită durează acum până pe $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/lună în primul an';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/lună în anul următor';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Facturare anuală: $amount pe $date, apoi $renewal pe an. Astăzi nu se percepe nimic.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Planul tău trece la facturare anuală. Facturare anuală: $amount pe $date, apoi $renewal pe an. Astăzi nu se percepe nimic.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Rămâi pentru $price/lună';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Gata. Vei fi taxat cu $amount pe $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount, facturat pe $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Înseamnă $price/lună timp de un an, apoi $renewal pe an. Astăzi nu se percepe nimic.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Planul tău trece la facturare anuală. Înseamnă $price/lună timp de un an, apoi $renewal pe an. Astăzi nu se percepe nimic.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Păstrează planul meu';

  @override
  String get cancelTrialTitle30 => '30 de zile, gratuit';

  @override
  String get cancelTrialTitle45 => 'Încă 15 zile, gratuit';

  @override
  String get cancelTrialSub30 => 'O săptămână trece repede. Toată luna e din partea noastră.';

  @override
  String get cancelTrialSub45 => 'Nu ești încă sigur? Nu te grăbi, e din partea noastră.';

  @override
  String get cancelTrialBadge => 'Ofertă unică';

  @override
  String get cancelTrialWas7 => '7 zile';

  @override
  String get cancelTrialWas30 => '30 de zile';

  @override
  String get cancelTrialFree30 => '30 de zile\ngratuit';

  @override
  String get cancelTrialFree45 => '45 de zile\ngratuit';

  @override
  String get cancelTrialUnit => 'de Omi Pro';

  @override
  String get cancelTrialToday => '\$0 astăzi';

  @override
  String get cancelTrialTodayBody => 'Tot ce include Pro rămâne deblocat.';

  @override
  String get cancelTrialReminder => 'Fără surprize';

  @override
  String get cancelTrialReminderBody => 'Îți vom aminti cu 3 zile înainte de final.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Gratuit până pe $date, apoi $price pe an. Anulează oricând înainte.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Gratuit până pe $date, apoi $price pe lună. Anulează oricând înainte.';
  }

  @override
  String get cancelTrialAccept30 => 'Obține 30 de zile gratuite';

  @override
  String get cancelTrialAccept45 => 'Obține încă 15 zile gratuite';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Luna viitoare la $price';
  }

  @override
  String get cancelPaidTitleYear => 'Plătim jumătate din anul următor';

  @override
  String get cancelPaidSubtitle => 'Rămâi cu Omi Pro și păstrează toate beneficiile pe care le ai.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Obține o lună la $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Obține 6 luni gratuite';

  @override
  String get cancelPaidFreeYear => '6 luni\ngratuite';

  @override
  String get cancelPaidUnitYear => 'în următorul an de abonament';

  @override
  String get cancelPaidUnitMonth => 'pentru o lună întreagă de Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Abonamentul tău este plătit până pe $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Luna ta la $price începe pe $date.';
  }

  @override
  String get cancelPaidFact => 'Totul rămâne disponibil';

  @override
  String get cancelPaidFactBody => 'Păstrează toate funcțiile Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price pe $date, apoi $renewal pe lună începând cu $renewalDate. Poți anula oricând.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price pentru un an pe $date, apoi $renewal pe an începând cu $renewalDate. Poți anula oricând.';
  }

  @override
  String get deviceCalendarTitle => 'Calendarul dispozitivului';

  @override
  String get deviceCalendarConnectBody =>
      'Sincronizează calendarele de pe acest dispozitiv pentru note de ședință și chat.';

  @override
  String get deviceCalendarAccessOff => 'Accesul la calendar este dezactivat. Activează-l în Setări.';

  @override
  String get deviceCalendarNoCalendars => 'Nu există calendare pe acest dispozitiv.';

  @override
  String get deviceCalendarOnThisDevice => 'Pe acest dispozitiv';

  @override
  String get deviceCalendarSynced => 'Calendar sincronizat';

  @override
  String get paywallTrialMonthlyNoTrial => 'Fără perioadă de probă gratuită';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, se încasează azi';
  }

  @override
  String get paywallPlanHeadline => 'Iată ce primești cu Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Audio-ul tău este salvat pe acest telefon. Omi va continua să încerce să îl încarce automat.';

  @override
  String get syncBackupChecking => 'Omi verifică dacă serverul a primit tot audio-ul înregistrat live.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Aceasta șterge toate cele $count fișiere audio din această înregistrare.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration pe acest telefon fără transcriere confirmată';
  }

  @override
  String get syncReviewRecordings => 'Revizuiește înregistrările';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Trimite $duration de înregistrări de pe acest telefon către Omi pentru transcriere? Aceasta folosește minute de cloud.';
  }

  @override
  String get syncSendToCloud => 'Trimite în cloud';

  @override
  String get syncKeepOnPhone => 'Păstrează pe telefon';

  @override
  String get syncPhoneReviewFailed =>
      'Aceste înregistrări nu sunt disponibile momentan pentru transcriere în cloud. Te rugăm să încerci din nou mai târziu.';

  @override
  String get checkingRecording => 'Se verifică înregistrarea…';

  @override
  String get noFailedRecordings => 'Nicio înregistrare eșuată';

  @override
  String get reprocessShort => 'Reprocesează';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count surse',
      one: '1 sursă',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Proiecte';

  @override
  String get taskProjectUnknown => 'Proiect indisponibil';

  @override
  String get taskProjectNew => 'Proiect nou';

  @override
  String get taskProjectRename => 'Redenumește proiectul';

  @override
  String get taskProjectArchive => 'Arhivează proiectul';

  @override
  String get taskProjectRestore => 'Restaurează proiectul';

  @override
  String get taskProjectAnchor => 'Alege o sarcină neatribuită pentru a începe acest proiect.';

  @override
  String get taskProjectName => 'Numele proiectului';

  @override
  String get taskProjectMove => 'Mută în proiect';

  @override
  String get taskProjectError => 'Nu s-a putut actualiza proiectul. Încearcă din nou.';

  @override
  String get taskProjectLoadError => 'Nu s-au putut încărca proiectele.';

  @override
  String get taskProjectPartial =>
      'Unele sarcini nu au putut fi mutate. Verifică dacă proiectul și sarcinile au același obiectiv.';

  @override
  String get taskProjectArchived => 'Arhivat';

  @override
  String get taskProjectMismatch => 'Alege un proiect deschis cu același obiectiv.';

  @override
  String taskProjectAuto(String name) {
    return 'Adăugată la $name';
  }

  @override
  String get taskProjectCreateFailed =>
      'Nu s-a putut crea un proiect nou. Este posibil ca această sarcină să aibă deja un proiect.';

  @override
  String get projectCreateAction => 'Creează proiect';

  @override
  String get projectFirstTask => 'Prima sarcină';

  @override
  String get projectChooseTask => 'Alege o sarcină existentă';

  @override
  String get projectNoProjects => 'Încă nu există proiecte';

  @override
  String get projectEmptyHint => 'Grupează sarcinile asociate într-un proiect pentru a le păstra împreună.';

  @override
  String get projectAlreadyExists => 'Există deja un proiect cu acest nume.';

  @override
  String get projectArchivedHint => 'Restaurează acest proiect înainte de a adăuga sarcini.';

  @override
  String get projectSavedTaskRetry => 'Sarcina a fost salvată. Încearcă din nou pentru a finaliza crearea proiectului.';

  @override
  String get projectUseTask => 'Folosește această sarcină';

  @override
  String get projectChooseTitle => 'Alege o sarcină';

  @override
  String get projectCreatedFeedback => 'Proiectul a fost creat';

  @override
  String get taskProjectPickerTitle => 'Proiect';

  @override
  String get syncDetailsWaitingToUpload => 'În așteptarea încărcării';

  @override
  String get syncDetailsOnDeviceOnly => 'Doar pe dispozitiv';

  @override
  String get dreamReportExplainer =>
      'Dream îți pune contul la punct în fundal. Corectează greșelile de tastare și numele auzite greșit în conversațiile tale, unește duplicatele și transformă ceea ce discuți în amintiri și sarcini sugerate.';

  @override
  String get dreamReportPassExplainer =>
      'Fiecare rulare este o verificare: o singură trecere prin schimbările din contul tău de la ultima dată. Poți anula orice modificare făcută de Dream în Modificări recente.';

  @override
  String get googleTasksDueDateOnly =>
      'Sarcinile tale se sincronizează cu contul tău Google Tasks. Google Tasks păstrează data scadenței, dar nu și ora, așa că memento-urile proprii ale Omi te anunță în continuare la ora pe care ai setat-o.';

  @override
  String get phoneRecordingsPickerTitle => 'Înregistrări de pe dispozitiv';

  @override
  String get phoneRecordingsPickerHint =>
      'Alege înregistrările de transcris în cloud. Nimic nu se trimite până când nu confirmi.';

  @override
  String get phoneRecordingsSearch => 'Caută după zi sau oră';

  @override
  String get phoneRecordingFromOmi => 'De la Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count înregistrări selectate',
      one: '1 înregistrare selectată',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Trimite $duration în cloud';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Trimiți $count înregistrări în cloud?',
      one: 'Trimiți 1 înregistrare în cloud?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Copii de rezervă ale conversațiilor salvate';

  @override
  String get storageSavedBackupsSubtitle =>
      'Conversațiile tale sunt deja salvate. Ștergerea acestor copii de pe telefon eliberează spațiu, dar scurtele lacune pe care transcrierea de pe dispozitiv nu le-a surprins nu pot fi recuperate.';

  @override
  String get storageDeleteBackups => 'Șterge copiile de rezervă de pe acest telefon';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Ștergi copiile de rezervă ale conversațiilor ($duration)?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Conversațiile salvate rămân. Scurtele lacune pe care transcrierea de pe dispozitiv nu le-a surprins nu pot fi recuperate ulterior din aceste copii. Sincronizarea se întrerupe temporar în timpul ștergerii.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Șterge și copiile de rezervă salvate ale conversațiilor ($duration). Scurtele lacune pe care transcrierea de pe dispozitiv nu le-a surprins nu pot fi recuperate ulterior.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Istoricul conexiunii nu este disponibil';

  @override
  String get beeAudioKeyTitle => 'Cheie audio Bee';

  @override
  String get beeAudioKeyIntro =>
      'Firmware-ul Bee 0.6.1 și versiunile ulterioare criptează audio. Omi îl decriptează pe acest telefon cu cheia brățării tale. O brățară care are deja o cheie nu acceptă una nouă, așa că Omi are nevoie de cheia pe care o folosește deja. Obține-o cu datele tale de conectare Bee sau lipește-o dacă o ai. Cheia trebuie obținută o singură dată și apoi este refolosită.';

  @override
  String get beeAudioKeyStoredNone => 'Nicio cheie salvată pentru această brățară';

  @override
  String get beeAudioKeyStoredToken => 'Salvat: token complet al cheii Bee';

  @override
  String get beeAudioKeyStoredBareKey => 'Salvat: cheie audio de 16 octeți';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Ultima conexiune: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Obține cheia cu contul tău Bee';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi trimite aceleași cereri ca aplicația Bee. Lipește tokenul de sesiune (antetul x-bee-token dintr-o cerere a aplicației Bee) și fraza de recuperare, sau valorile x-bee-proof și x-bee-secret din aceeași cerere. Ele ajung doar la serverele Bee și nu sunt salvate. Se păstrează doar cheia obținută, în stocarea securizată a acestui telefon.';

  @override
  String get beeAudioKeyConnectFirst => 'Conectează mai întâi brățara ca Omi să poată citi ID-ul dispozitivului.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Token de sesiune (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Frază de recuperare';

  @override
  String get beeAudioKeyOrProofSecret => 'Sau, în locul frazei de recuperare:';

  @override
  String get beeAudioKeyProofLabel => 'Dovadă (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Secret (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Obține cheia';

  @override
  String get beeAudioKeyFetching => 'Se obține...';

  @override
  String get beeAudioKeyPasteTitle => 'Lipește o cheie pe care o ai deja';

  @override
  String get beeAudioKeyPasteBody =>
      'Lipește cheia audio de 16 octeți sau tokenul complet al cheii Bee de 108 octeți, în format hex sau base64. Funcționează și un cadru complet de instalare a cheii, prefixul 18 C0 este eliminat automat.';

  @override
  String get beeAudioKeyPasteLabel => 'Cheie sau token de cheie';

  @override
  String get beeAudioKeyInvalid =>
      'Se aștepta o cheie de 16 octeți sau un token de cheie Bee de 108 octeți, în format hex sau base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Acest token de cheie a fost emis pentru altă brățară.';

  @override
  String get beeAudioKeySave => 'Salvează cheia';

  @override
  String get beeAudioKeyReplace => 'Înlocuiește cheia';

  @override
  String get beeAudioKeyCopy => 'Copiază cheia';

  @override
  String get beeAudioKeyRemove => 'Elimină cheia';

  @override
  String get beeAudioKeyRemoveTitle => 'Elimini cheia audio Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi nu va putea decripta audio de la această brățară până nu adaugi din nou cheia. Cheia de pe brățară nu se schimbă. Copiază mai întâi cheia dacă vrei să o păstrezi.';

  @override
  String get beeAudioKeySaved => 'Cheie salvată. Deconectează și reconectează brățara pentru a o folosi.';

  @override
  String get beeAudioKeyCopied => 'Cheie copiată. Păstreaz-o într-un loc privat.';

  @override
  String get beeAudioKeySaveFailed => 'Cheia nu a putut fi salvată.';

  @override
  String get beeAudioKeyFetchFailed => 'Cheia nu a putut fi obținută. Încearcă din nou.';

  @override
  String get beeFetchSessionRejected => 'Bee nu a acceptat tokenul de sesiune. Copiază unul nou și încearcă din nou.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee nu a returnat o cheie de recuperare pentru acest cont.';

  @override
  String get beeFetchWrongPassphrase => 'Fraza de recuperare nu se potrivește. Verifică cuvintele și încearcă din nou.';

  @override
  String get beeFetchCredentialsRejected => 'Bee nu a acceptat dovada și secretul.';

  @override
  String get beeFetchUnreadableResponse => 'Răspunsul Bee nu conținea un token de cheie pentru această brățară.';

  @override
  String get beeFetchNetwork => 'Serverele Bee nu au putut fi contactate. Verifică conexiunea și încearcă din nou.';

  @override
  String get beeFetchServerError => 'Serverul Bee a returnat o eroare. Încearcă din nou mai târziu.';

  @override
  String get beeEncryptionReady => 'Audio criptat funcționează.';

  @override
  String get beeEncryptionAwaitingAudio => 'Cheia este setată. Se așteaptă audio de la brățară pentru confirmare.';

  @override
  String get beeEncryptionOpus => 'Brățara trimite audio Opus, pe care Omi încă nu îl decodează de la Bee.';

  @override
  String get beeEncryptionNoSecureIds => 'Brățara nu a răspuns la cererea de ID securizat.';

  @override
  String get beeEncryptionSealedNoKey => 'Brățara are deja o cheie. Obține-o sau lipește-o aici, apoi reconectează-te.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Brățara nu are încă o cheie și are nevoie de tokenul complet al cheii Bee de 108 octeți. Obține-l cu contul tău Bee.';

  @override
  String get beeEncryptionInstallNoReply => 'Brățara nu a răspuns la instalarea cheii.';

  @override
  String get beeEncryptionInstallRejected => 'Brățara a refuzat tokenul de cheie.';

  @override
  String get beeEncryptionNoSessionNonce => 'Brățara nu a trimis un nonce de sesiune.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Audio ajunge, dar nu se decriptează. Probabil cheia salvată nu este a acestei brățări.';

  @override
  String get beeEncryptionSetupFailed =>
      'Configurarea audio criptat a eșuat. Reconectează-te pentru a încerca din nou.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Dispozitivul tău $name rulează firmware-ul v$version, care criptează audio.\n\nOmi îl poate decoda după ce are cheia audio a brățării: deschide Setări dispozitiv, atinge Cheie audio Bee, obține cheia cu contul tău Bee sau lipește una pe care o ai deja, apoi reconectează-te.\n\nPână când se adaugă o cheie, înregistrarea audio nu va funcționa cu acest firmware.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Copiezi cheia?';

  @override
  String get beeAudioKeyCopyBody =>
      'Oricine are această cheie poate decripta audio de la brățara ta, iar alte aplicații pot citi clipboardul. Lipește-o imediat într-un loc privat. Omi golește clipboardul după 1 minut.';

  @override
  String get restoreNoPlanHint =>
      'Nu s-a găsit niciun plan activ. Achiziția ta include Pro? Verifică e-mailul comenzii pentru un link sau un cod.';

  @override
  String get restoreEnterCode => 'Introdu codul';

  @override
  String get shopifyClaimUsed => 'Această ofertă a fost deja folosită.';

  @override
  String get shopifyClaimHasPlan => 'Ai deja un plan activ.';

  @override
  String get shopifyClaimRevoked => 'Această ofertă nu mai este disponibilă.';

  @override
  String get shopifyClaimInvalid => 'Acest link este invalid. Verifică e-mailul comenzii pentru linkul original.';

  @override
  String get shopifyClaimFailed => 'Nu s-a putut activa Omi Pro. Te rugăm să încerci din nou.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro este activ până pe $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Am găsit Omi Pro-ul tău';

  @override
  String get playRestoreUnavailableTitle => 'Restaurarea nu s-a finalizat';

  @override
  String get summaryReadingTranscript => 'Se citește transcrierea…';

  @override
  String get summaryGeneratingTitle => 'Se generează titlul…';

  @override
  String get summarySafeToLeave => 'Rulează în fundal · poți pleca fără probleme';

  @override
  String get summaryStageTranscriptReady => 'Transcriere gata';

  @override
  String get summaryStageTitleAndActionItems => 'Titlu și sarcini';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Planul tău gratuit transcrie pe telefon. Fă upgrade pentru a transcrie în cloud.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Fiecare apăsare transformă o înregistrare într-o transcriere, fără rezumat, folosind minutele din această lună.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Acest audio aparține conversațiilor salvate, așa că telefonul tău nu îl poate transcrie. Fă upgrade la Omi Pro pentru transcriere în cloud.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Telefonul tău transcrie gratuit $freeAmount în timp ce se încarcă. Celelalte $linkedAmount aparțin conversațiilor salvate și necesită Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Continuă pe acest telefon';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Transcrierea în cloud se încheie pe $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Transcriere în cloud până pe $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Păstrează transcrieri instant în cloud cu Omi Pro. Altfel, Omi trece la transcriere nelimitată și gratuită pe dispozitiv — automat peste noapte, în timp ce telefonul se încarcă, sau la cerere oricând (consumă baterie).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Acest telefon nu poate transcrie pe dispozitiv. Fă upgrade la Omi Pro pentru a continua transcrierea după $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'De ce acest telefon nu poate transcrie';

  @override
  String get phoneHelpAndroid17Body =>
      'Transcrierea offline este suspendată temporar pe Android 17 pentru a preveni blocările. Înregistrările tale rămân în siguranță pe telefonul tău — sau fă upgrade la Omi Pro pentru transcriere instant în cloud.';

  @override
  String get phoneHelpProcessorBody =>
      'Transcrierea pe dispozitiv necesită un procesor de telefon pe 64 de biți compatibil. Înregistrările tale rămân în siguranță pe telefonul tău — sau fă upgrade la Omi Pro pentru transcriere instant în cloud.';

  @override
  String get phoneHelpUnavailableBody =>
      'Transcrierea pe dispozitiv nu este încă disponibilă pentru acest telefon sau această limbă. Înregistrările tale rămân în siguranță pe telefonul tău — sau fă upgrade la Omi Pro pentru transcriere instant în cloud.';

  @override
  String get phoneHelpLinkedTitle => 'De ce telefonul tău nu poate transcrie acest audio';

  @override
  String get phoneHelpLinkedBody =>
      'Acest audio este vorbire suplimentară pentru conversații deja salvate în cloud. Transcrierea lui pe telefon ar crea conversații duplicate. Fă upgrade la Omi Pro pentru a-l îmbina automat în conversațiile tale salvate.';

  @override
  String get phoneHelpHowTitle => 'Cum funcționează transcrierea pe telefon';

  @override
  String get phoneHelpChargingTitle => 'Gratuit peste noapte, în timp ce se încarcă';

  @override
  String get phoneHelpChargingBody =>
      'Omi transcrie automat înregistrările păstrate în timp ce telefonul este conectat la încărcător (necesită Wi-Fi o dată pentru a descărca modelul de vorbire).';

  @override
  String get phoneHelpOnDemandTitle => 'La cerere, oricând';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Apasă $button pentru a procesa imediat (consumă baterie).';
  }

  @override
  String get phoneHelpProTitle => 'Instant cu Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Fă upgrade pentru transcrieri în cloud în timp real și etichete vorbitorilor, fără să aștepți încărcătorul.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name nu are încă vocea configurată. Copiază acest prompt și lipește-l în conversația cu $name, ca agentul să poată răspunde la butonul pendantului.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Copiază promptul de configurare a vocii';

  @override
  String leadAgentSentTo(String name) {
    return 'Trimis către $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Trimis către $name · Livrat';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Trimis către $name · În coadă';
  }

  @override
  String get personaSourcesTitle => 'Permiți persoanei tale să folosească date private?';

  @override
  String get personaSourcesPublishTitle => 'Facem persoana ta publică?';

  @override
  String personaSourcesPublicBody(String name) {
    return '„$name” este publică. Oricine conversează cu ea poate afla din tot ce folosește.';
  }

  @override
  String get personaSourcesNow => 'Momentan, aceasta poate include amintirile tale private și conversațiile recente.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'După ce „$name” devine publică, oricine conversează cu ea poate afla din tot ce folosește. Alege ce va fi asta.';
  }

  @override
  String get personaSourcesPublicOnly => 'Folosește doar date publice';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Doar amintirile setate ca publice și postările tale conectate de pe X. Omi rescrie persoana ta și descrierea acesteia în consecință.';

  @override
  String get personaSourcesAllow => 'Permite date private';

  @override
  String get personaSourcesAllowDetail =>
      'Și amintirile tale private și conversațiile recente. Alte persoane pot afla ce conțin acestea.';

  @override
  String get personaSourcesLater =>
      'Nimic nu se schimbă până când nu alegi. Poți răspunde sau schimba asta în Setări, la Date și confidențialitate.';

  @override
  String get personaSourcesChangeLater => 'Poți schimba asta mai târziu în Setări, la Date și confidențialitate.';

  @override
  String get personaSourcesSavedPublicOnly => 'Salvat. Omi rescrie persoana ta.';

  @override
  String get personaSourcesSavedAllowed => 'Salvat. Persoana ta poate folosi date private.';

  @override
  String get personaSourcesSetting => 'Persona publică';

  @override
  String get personaSourcesSettingDetail => 'Ce pot afla oamenii din persoana ta';

  @override
  String get personaSourcesStatePublicOnly => 'Folosește doar amintiri publice și postări de pe X';

  @override
  String get personaSourcesStateAllowed => 'Poate folosi amintiri private și conversații';

  @override
  String get personaSourcesStateUnanswered => 'Niciun răspuns deocamdată. Poate folosi conversații recente';

  @override
  String get freshNoOmiGetOne => 'Nu ai un Omi? Ia-ți unul';

  @override
  String get freshKickerPrivacy => 'Confidențialitate';

  @override
  String get freshDataEncrypted => 'Criptat';

  @override
  String get freshDataEncryptedDetail => 'La transfer și la stocare';

  @override
  String get freshDataOpenSource => 'Cod deschis';

  @override
  String get freshDataOpenSourceDetail => 'Oricine poate verifica ce face';

  @override
  String get freshDataDelete => 'Șterge oricând';

  @override
  String get freshDataDeleteDetail => 'Orice conversație sau toate datele tale';

  @override
  String get freshKickerImportant => 'Important';

  @override
  String get freshPermissionsTitle => 'Activează notificările și locația';

  @override
  String get freshPermissionsNoteIphone => 'iPhone-ul te va întreba despre fiecare.';

  @override
  String get freshPermissionsNotePhone => 'Telefonul te va întreba despre fiecare.';

  @override
  String get freshSampleNotification => 'Discuție cu Sam: 3 lucruri de făcut';

  @override
  String get freshSamplePlace => 'Cafea cu Sam';

  @override
  String get freshSamplePlaceDetail => 'Centru · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Notificările sunt dezactivate';

  @override
  String get freshNotificationsOffBody => 'Nu vei primi alerte când rezumatele sau sarcinile vor fi gata.';

  @override
  String get freshLocationOffTitle => 'Locația este dezactivată';

  @override
  String get freshLocationOffBody => 'Conversațiile nu vor arăta unde au avut loc.';

  @override
  String get freshTurnOnInSettings => 'Activează din Setări';

  @override
  String get freshContinueWithout => 'Continuă oricum';

  @override
  String get freshMoreLanguages => 'Mai multe limbi';

  @override
  String get freshRedLightReady => 'Lumina roșie înseamnă că este gata de conectare.';

  @override
  String get freshKickerTour => 'Tur';

  @override
  String get freshTourBody => 'Un tur rapid și practic. Aproximativ 2 minute.';

  @override
  String get freshKickerAsk => 'Întreabă';

  @override
  String get freshAskTitle => 'Omi îți poate răspunde la întrebări';

  @override
  String get freshOneShortPress => 'O apăsare scurtă';

  @override
  String get freshAskOutLoud => 'Întreabă orice cu voce tare';

  @override
  String get freshPressAgain => 'Apasă din nou butonul când ai terminat';

  @override
  String get freshVoiceOffDetail => 'Răspunsurile rămân pe ecran';

  @override
  String get freshVoiceHeadphonesDetail => 'Privat, doar în urechile tale';

  @override
  String get freshVoiceAlwaysDetail => 'Difuzorul telefonului când nu ai căști';

  @override
  String get freshKickerPower => 'Pornire și oprire';

  @override
  String get freshTurnOffTitle => 'Oprește Omi-ul';

  @override
  String get freshTurnOffDetail => 'Lumina se stinge și Omi se oprește';

  @override
  String get freshTurnOnTitle => 'Pornește Omi-ul din nou';

  @override
  String get freshTurnOnPress => 'Apasă butonul o dată';

  @override
  String get freshTurnOnDetail => 'Omi vibrează și începe din nou să înregistreze';

  @override
  String get freshLightBlue => 'Albastru';

  @override
  String get freshLightRed => 'Roșu';

  @override
  String get freshLightNone => 'Fără lumină';

  @override
  String get freshLightReady => 'Gata de conectare';

  @override
  String get freshDoubleTapTitle => 'Alege ce face dublul tap';

  @override
  String get freshMuteDetail => 'Pune înregistrarea pe pauză când vrei intimitate';

  @override
  String get freshEndDetail => 'Salveaz-o și începe una nouă';

  @override
  String get freshStarDetail => 'Marcheaz-o ca importantă';

  @override
  String get freshAskSummary => 'Apasă, vorbește, apasă din nou';

  @override
  String get freshVoiceAnswers => 'Răspunsuri vocale';

  @override
  String get freshHoldButton => 'Ține butonul apăsat';

  @override
  String get freshReplay => 'Poți relua acest tur oricând din Setări.';

  @override
  String get freshKickerFirstRecording => 'Prima înregistrare';

  @override
  String get freshWorkTitle => 'Cu ce te ocupi?';

  @override
  String get freshWorkFounder => 'Fondator';

  @override
  String get freshWorkManager => 'Manager';

  @override
  String get freshWorkEngineer => 'Inginer';

  @override
  String get freshWhyTitle => 'De ce Omi?';

  @override
  String get freshChooseAny => 'Alege oricâte';

  @override
  String get freshWhyMeetings => 'Întâlniri';

  @override
  String get freshWhyStudying => 'Studiu';

  @override
  String get freshKickerOneQuestion => 'O întrebare';

  @override
  String get freshKickerAiTools => 'Instrumente AI';

  @override
  String get freshAiToolsTitle => 'Dă-i auz AI-ului tău';

  @override
  String freshAiToolsConnect(String app) {
    return 'Conectează $app';
  }

  @override
  String get freshKickerAlmostThere => 'Aproape gata';

  @override
  String get freshUseOnMac => 'Folosește Omi pe Mac';

  @override
  String get freshWhileYouWait => 'Cât timp aștepți';

  @override
  String get freshTrialReminder => 'Îți vom aminti înainte să se încheie perioada de probă.';

  @override
  String get doubleTapAskOmi => 'Întreabă Omi (tap unic dezactivat)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Rezumatul s-a schimbat, așa că modificarea ta nu a fost salvată. Atinge de două ori rezumatul ca să îți vezi textul.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Alegerea ta este salvată, dar $appName nu primește încă sarcinile tale.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName nu a confirmat că actualizarea s-a încheiat. Așteaptă puțin, apoi încearcă din nou ca să verifici versiunea.';
  }

  @override
  String get omiStillPaused => 'Omi este încă în pauză';

  @override
  String get phoneCallNumberInvalid => 'Acest număr de telefon nu pare corect. Verifică-l sau adaugă prefixul țării.';

  @override
  String get planChangedNowMessage => 'Noul tău plan este activ acum.';

  @override
  String get planChangedAfterTrialMessage =>
      'Perioada de probă gratuită continuă. Noul tău plan începe după ce aceasta se termină.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Modificare programată! Planul tău anual continuă până la sfârșitul perioadei de facturare, apoi trece automat la cel lunar.';

  @override
  String get transcriptLineChanged =>
      'Această linie s-a schimbat în timp ce o editai. Deschide-o din nou pentru a o corecta.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Aplicația ta este gata, dar iconița ei a eșuat. Trimite din nou promptul pentru a reîncerca doar iconița.';

  @override
  String get summaryTranscriptionFailedTitle => 'Nu s-a putut transcrie';

  @override
  String get tasksLoadFailed => 'Nu s-au putut încărca sarcinile tale.';

  @override
  String get couldNotLoadTask => 'Nu s-a putut încărca această sarcină';

  @override
  String get homeLockedProcess => 'Atinge pentru a procesa';

  @override
  String get processingLimitReached => 'Limită lunară atinsă';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Procesezi $count înregistrări?',
      one: 'Procesezi $count înregistrare?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Aproximativ $count minute',
      one: 'Aproximativ $count minut',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Aproximativ $hours ore',
      one: 'Aproximativ $hours oră',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Se așteaptă sunet';

  @override
  String get agentHandoffNotDelivered => 'Nelivrat';

  @override
  String get agentHandoffUnconfirmedTitle => 'Neconfirmat';

  @override
  String agentHandoffUnconfirmed(String name) {
    return 'Este posibil ca $name să fi primit deja cererea. Verifică în $name înainte să ceri din nou.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name și-a atins limita';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name nu este conectat';
  }

  @override
  String get agentHandoffDeclined => 'Netrimis. Omi nu poate face asta singur.';

  @override
  String get agentHandoffEarlierMessages => 'Se trimit și mesajele recente din chat.';

  @override
  String get agentHandoffIncluded => 'Inclus într-o cerere ulterioară.';

  @override
  String get agentHandoffAsksOnce => 'Data viitoare Omi trimite direct, cu mesajele recente dacă este nevoie.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name va răspunde și la butonul pendantului tău în locul Omi. Poți schimba asta în Integrări.';
  }

  @override
  String get pendantButtonTitle => 'Butonul pendantului';

  @override
  String get pendantButtonOmiDetail => 'Răspunde la butonul pendantului tău';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Apasă o dată pentru a vorbi cu $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Necesită configurare pentru voce';

  @override
  String get pendantButtonSendTest => 'Trimite test';

  @override
  String get pendantButtonTestDelivered => 'Livrat';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Livrat în $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Căsuța vocală nu este încă configurată';

  @override
  String get pendantButtonTestNotListening => 'Agentul nu ascultă acum';

  @override
  String get pendantButtonTestWakeUnavailable => 'Serviciul de trezire nu este disponibil — încearcă din nou';

  @override
  String get pendantButtonTestTimeout => 'S-a depășit timpul de așteptare pentru webhook';

  @override
  String get pendantButtonTestUrlRejected => 'Adresa URL a webhook-ului a fost respinsă';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook-ul a returnat $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Prea multe teste. Așteaptă un minut și încearcă din nou.';

  @override
  String get pendantButtonTestFailed => 'Nu s-a putut trimite testul. Încearcă din nou.';

  @override
  String get updatePaymentMethod => 'Actualizați metoda de plată';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Audio fără o copie de rezervă confirmată ($duration) se poate pierde definitiv.';
  }

  @override
  String get exportIncomplete => 'Omi nu a putut include toate datele tale. Nu a fost partajat niciun fișier.';

  @override
  String get exportSaveFailed =>
      'Nu s-a putut salva exportul pe acest dispozitiv. Verifică spațiul de stocare disponibil și încearcă din nou.';

  @override
  String get syncInvalidFile =>
      'Omi nu a putut încărca un fișier în acest format. Contactează echipa de suport pentru ajutor.';

  @override
  String get transcriptReadUnavailable => 'Nu putem încărca această transcriere momentan.';

  @override
  String get connectDotStepPaste => 'Lipește mesajul copiat în Dot-ul tău';

  @override
  String get connectDotSetUp => 'Configurează în Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Offline · Actualizat $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Nu s-a putut actualiza · Actualizat $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Ultima actualizare $time';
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
  String get batteryAfterFirstCharge => 'Bateria apare după prima încărcare (~20–30 min)';

  @override
  String get batteryChargingFirstReading => 'Bateria se încarcă · citire în ~20–30 min';

  @override
  String get batteryFirstChargeFullLabel => 'Încărcare completă';

  @override
  String get batteryFirstChargeFullValue => 'Aproximativ 45–60 minute';

  @override
  String get batteryFirstChargeReliableLabel => 'Citire fiabilă';

  @override
  String get batteryFirstChargeReliableValue => 'Aproximativ 20–30 minute în încărcător';

  @override
  String get batteryFirstChargeSheetBody =>
      'Procentul bateriei Omi devine fiabil după prima încărcare. Până atunci, îl ascundem ca să nu vezi un număr inexact.';

  @override
  String get batteryFirstChargeSheetTitle => 'Citirea bateriei';

  @override
  String get batteryFirstChargeUnplugTip =>
      'În timpul încărcării, citirea poate rămâne ascunsă până când scoți Omi pentru scurt timp din încărcător.';

  @override
  String get pairingEmptyBlue => 'Lumină albastră? Deconectează Omi de la celălalt telefon.';

  @override
  String get pairingEmptyRed => 'Lumină roșie fixă sau intermitentă? Ține Omi aproape de iPhone-ul tău.';

  @override
  String get pairingEmptyWake => 'Nicio lumină? Apasă o dată butonul lui Omi. Încă stins? Încarcă pandantivul.';

  @override
  String get useLocationInChat => 'Folosește locația în chat';

  @override
  String get useLocationInChatDesc =>
      'Partajează locația ta cu chatul Omi și căutarea pe web pentru răspunsuri locale, precum vremea și locurile din apropiere.';

  @override
  String get pairingTurnBluetoothOn => 'Activează Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth este dezactivat. Activează-l pentru a-ți găsi Omi.';

  @override
  String get pairingBluetoothWaiting => 'Omi va începe căutarea imediat ce Bluetooth este gata.';

  @override
  String get pairingBluetoothUnavailable => 'Verifică setările Bluetooth ale telefonului și încearcă din nou.';

  @override
  String get pairingNearbyDevices => 'Permite dispozitivele din apropiere';

  @override
  String get pairingNearbyReason =>
      'Omi are nevoie de această permisiune pentru a găsi dispozitivul tău purtabil și a se conecta la acesta.';

  @override
  String get pairingLocationReason => 'Această versiune de Android necesită acces la locație pentru a-ți găsi Omi.';

  @override
  String get pairingNearbySettings =>
      'În Setări, apasă pe Permisiuni și permite dispozitivele din apropiere pentru Omi.';

  @override
  String get pairingLocationSettings =>
      'În Setări, apasă pe Permisiuni și permite accesul la locație pentru Omi cât timp folosești aplicația.';

  @override
  String get pairingBluetoothOffTitle => 'Activează Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'În așteptarea Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth indisponibil';

  @override
  String get setupGetOmiDevice => 'Cumpără un Omi';

  @override
  String get pairingErrorTryAgain => 'Nu am reușit să ne conectăm. Hai să încercăm din nou.';
}
