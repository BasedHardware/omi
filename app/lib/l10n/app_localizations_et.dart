// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Estonian (`et`).
class AppLocalizationsEt extends AppLocalizations {
  AppLocalizationsEt([String locale = 'et']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Jaga salvestamise töökindluse aruandeid';

  @override
  String get chunkTimelineSharingDescription =>
      'Saada Omi toele salvestusajad, üleslaadimise olek ja seadme seisund, et aidata uurida puuduvaid salvestisi. Aruanded ei sisalda heli ega transkriptsioone.';

  @override
  String get sessionExpiredSignInAgain => 'Seanss aegus — logige uuesti sisse.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Vestlus';

  @override
  String get transcriptTab => 'Transkriptsioon';

  @override
  String get actionItemsTab => 'Ülesanded';

  @override
  String get deleteConversationTitle => 'Kustuta vestlus?';

  @override
  String get conversationDeleteCloudWarning =>
      'Pilvekoopiad kustutatakse sinu kontolt ja kõigist sünkroonitud seadmetest. Kui tagasivõtmise aeg lõpeb, on kustutamine lõplik.';

  @override
  String get deleteConversationMessage =>
      'Kustutatakse ka seotud ülesanded, helisalvestised ja mälestused. Sinu kirjutatud või muudetud mälestused jäävad alles.';

  @override
  String get confirm => 'Kinnita';

  @override
  String get cancel => 'Tühista';

  @override
  String get ok => 'OK';

  @override
  String get delete => 'Kustuta';

  @override
  String get add => 'Lisa';

  @override
  String get update => 'Uuenda';

  @override
  String get save => 'Salvesta';

  @override
  String get edit => 'Muuda';

  @override
  String get close => 'Sulge';

  @override
  String get clear => 'Tühjenda';

  @override
  String get copyTranscript => 'Kopeeri transkriptsioon';

  @override
  String get copySummary => 'Kopeeri kokkuvõte';

  @override
  String get copyConversationId => 'Kopeeri vestluse ID';

  @override
  String get conversationIdCopied => 'Vestluse ID kopeeriti lõikelauale';

  @override
  String get testPrompt => 'Testi käsku';

  @override
  String get reprocessConversation => 'Töötle vestlust uuesti';

  @override
  String get deleteConversation => 'Kustuta vestlus';

  @override
  String get contentCopied => 'Sisu kopeeritud lõikelauale';

  @override
  String get failedToUpdateStarred => 'Tärni lisamine ebaõnnestus.';

  @override
  String get conversationUrlNotShared => 'Vestluse URL-i ei saanud jagada.';

  @override
  String get errorProcessingConversation => 'Viga vestluse töötlemisel. Palun proovige hiljem uuesti.';

  @override
  String get noInternetConnection => 'Internetiühendus puudub';

  @override
  String get unableToDeleteConversation => 'Vestlust ei õnnestunud kustutada';

  @override
  String get somethingWentWrong => 'Midagi läks valesti! Palun proovige hiljem uuesti.';

  @override
  String get copyErrorMessage => 'Kopeeri veateade';

  @override
  String get errorCopied => 'Veateade kopeeritud lõikelauale';

  @override
  String get remaining => 'Jäänud';

  @override
  String get loading => 'Laadimine…';

  @override
  String get loadingDuration => 'Kestuse laadimine…';

  @override
  String secondsCount(int count) {
    return '$count sekundit';
  }

  @override
  String get people => 'Inimesed';

  @override
  String get addNewPerson => 'Lisa uus isik';

  @override
  String get editPerson => 'Muuda isikut';

  @override
  String get createPersonHint => 'Looge uus isik ja õpetage Omi-le ära tundma ka tema kõnet!';

  @override
  String get speechProfile => 'Hääleprofiil';

  @override
  String sampleNumber(int number) {
    return 'Näidis $number';
  }

  @override
  String get settings => 'Seaded';

  @override
  String get language => 'Keel';

  @override
  String get selectLanguage => 'Vali keel';

  @override
  String get deleting => 'Kustutamine…';

  @override
  String get pleaseCompleteAuthentication =>
      'Palun lõpetage autentimine oma brauseris. Kui olete valmis, naasake rakendusse.';

  @override
  String get failedToStartAuthentication => 'Autentimise alustamine ebaõnnestus';

  @override
  String get importStarted => 'Import algas! Saate teate, kui see on lõpetatud.';

  @override
  String get failedToStartImport => 'Impordi alustamine ebaõnnestus. Palun proovige uuesti.';

  @override
  String get couldNotAccessFile => 'Valitud failile ei pääsenud ligi';

  @override
  String get askOmi => 'Küsi Omilt';

  @override
  String get done => 'Valmis';

  @override
  String get disconnected => 'Ühendus puudub';

  @override
  String get searching => 'Otsimine';

  @override
  String get connectDevice => 'Ühenda seade';

  @override
  String get monthlyLimitReached => 'Olete jõudnud oma kuulimiidini.';

  @override
  String get checkUsage => 'Kontrolli kasutust';

  @override
  String get syncingRecordings => 'Salvestiste sünkroonimine';

  @override
  String get recordingsToSync => 'Sünkroonimist vajavad salvestised';

  @override
  String get allCaughtUp => 'Kõik on sünkroonitud';

  @override
  String get sync => 'Sünkrooni';

  @override
  String get pendantUpToDate => 'Ripats on ajakohane';

  @override
  String get allRecordingsSynced => 'Kõik salvestised on sünkroonitud';

  @override
  String get syncingInProgress => 'Sünkroonimine käib';

  @override
  String get readyToSync => 'Valmis sünkroonimiseks';

  @override
  String get tapSyncToStart => 'Alustamiseks vajutage Sünkrooni';

  @override
  String get pendantStopQuestionTitle => 'Miks te enam ripatsit ei kanna?';

  @override
  String get pendantStopReasonUncomfortable => 'Ebamugav kanda';

  @override
  String get pendantStopReasonHabit => 'Unustasin selle või mul ei kujunenud harjumust';

  @override
  String get pendantStopReasonCharging => 'Laadimine on tüütu';

  @override
  String get pendantStopReasonValue => 'Pole piisavalt kasulik';

  @override
  String get pendantStopReasonDevice => 'Probleem seadmega';

  @override
  String get pendantStopReasonOther => 'Muu';

  @override
  String get pendantStopOptionalNote => 'Lisa märkus (valikuline)';

  @override
  String get pendantStopSendNote => 'Saada märkus';

  @override
  String get pendantStopQuestionThanks => 'Täname, et jagasite tagasisidet';

  @override
  String get pendantNotConnected => 'Ripats pole ühendatud. Sünkroonimiseks ühendage see.';

  @override
  String get everythingSynced => 'Kõik on juba sünkroonitud.';

  @override
  String get recordingsNotSynced => 'Teil on salvestisi, mis pole veel sünkroonitud.';

  @override
  String get syncingBackground => 'Jätkame teie salvestiste sünkroonimist taustal.';

  @override
  String get noConversationsYet => 'Vestlusi pole veel';

  @override
  String get noStarredConversations => 'Tärniga vestlusi pole';

  @override
  String get starConversationHint => 'Vestluse tärniga märkimiseks avage see ja puudutage päises tärni ikooni.';

  @override
  String get searchConversations => 'Otsi vestluseid';

  @override
  String selectedCount(int count) {
    return '$count valitud';
  }

  @override
  String get merge => 'Ühenda';

  @override
  String get mergeConversations => 'Ühenda vestlused';

  @override
  String mergeConversationsMessage(int count) {
    return 'See ühendab $count vestlust üheks. Algsed vestlused kustutatakse ja neid ei saa taastada.';
  }

  @override
  String get mergingInBackground => 'Ühendamine käib taustal. See võib võtta hetke aega.';

  @override
  String get failedToStartMerge => 'Ühendamise alustamine ebaõnnestus';

  @override
  String get askAnything => 'Küsi mida tahes';

  @override
  String get noMessagesYet => 'Sõnumeid pole veel!\nMiks te ei alusta vestlust?';

  @override
  String get deletingMessages => 'Teie sõnumite kustutamine Omi mälust…';

  @override
  String get messageCopied => '✨ Sõnum kopeeritud lõikelauale';

  @override
  String get cannotReportOwnMessage => 'Te ei saa oma sõnumitest teatada.';

  @override
  String get reportMessage => 'Teata sõnumist';

  @override
  String get reportMessageConfirm => 'Kas teatada sellest sõnumist?';

  @override
  String get messageReported => 'Sõnumist teatati edukalt.';

  @override
  String get thankYouFeedback => 'Täname tagasiside eest!';

  @override
  String get clearChat => 'Kustuta vestlus';

  @override
  String get clearChatConfirm => 'Kõik selle vestluse sõnumid kustutatakse. Seda ei saa tagasi võtta.';

  @override
  String get maxFilesLimit => 'Korraga saate üles laadida ainult 4 faili';

  @override
  String get chatWithOmi => 'Vestlus Omi-ga';

  @override
  String get apps => 'Rakendused';

  @override
  String get noAppsFound => 'Rakendusi ei leitud';

  @override
  String get tryAdjustingSearch => 'Proovige otsingu või filtrite muutmist';

  @override
  String get createYourOwnApp => 'Loo oma rakendus';

  @override
  String get searchApps => 'Otsi rakendusi';

  @override
  String get myApps => 'Minu loodud';

  @override
  String get installedApps => 'Paigaldatud rakendused';

  @override
  String get unableToFetchApps =>
      'Rakenduste laadimine ebaõnnestus :(\n\nPalun kontrollige oma internetiühendust ja proovige uuesti.';

  @override
  String get aboutOmi => 'Omi kohta';

  @override
  String get privacyPolicy => 'Privaatsuspoliitikaga';

  @override
  String get visitWebsite => 'Külasta veebisaiti';

  @override
  String get helpOrInquiries => 'Abi või päringud?';

  @override
  String get joinCommunity => 'Liitu kogukonnaga!';

  @override
  String get deleteAccountTitle => 'Kustuta konto';

  @override
  String get deleteAccountConfirm => 'Kas olete kindel, et soovite oma konto kustutada?';

  @override
  String get cannotBeUndone => 'Seda ei saa tagasi võtta.';

  @override
  String get allDataErased => 'Sinu mälestused ja vestlused kustutatakse.';

  @override
  String get appsDisconnected => 'Sinu rakendused ja integratsioonid ühendatakse lahti.';

  @override
  String get exportBeforeDelete =>
      'Saate oma andmed enne konto kustutamist eksportida, kuid pärast kustutamist ei saa neid taastada.';

  @override
  String get deleteAccountCheckbox =>
      'Mõistan, et minu konto kustutamine on püsiv ja kõik andmed, sealhulgas mälestused ja vestlused, lähevad kaotsi ega ole taastatavad.';

  @override
  String get areYouSure => 'Kas olete kindel?';

  @override
  String get deleteAccountFinal =>
      'See toiming on pöördumatu ja kustutab jäädavalt teie konto ja kõik sellega seotud andmed. Kas olete kindel, et soovite jätkata?';

  @override
  String get deleteNow => 'Kustuta kohe';

  @override
  String get goBack => 'Mine tagasi';

  @override
  String get checkBoxToConfirm =>
      'Märkige ruut, et kinnitada, et mõistate, et teie konto kustutamine on püsiv ja pöördumatu.';

  @override
  String get profile => 'Profiil';

  @override
  String get name => 'Nimi';

  @override
  String get email => 'E-post';

  @override
  String get customVocabulary => 'Kohandatud Sõnavara';

  @override
  String get identifyingOthers => 'Teiste Tuvastamine';

  @override
  String get paymentMethods => 'Makseviisid';

  @override
  String get conversationDisplay => 'Vestluste Kuvamine';

  @override
  String get dataPrivacy => 'Andmete Privaatsus';

  @override
  String get userId => 'Kasutaja ID';

  @override
  String get notSet => 'Määramata';

  @override
  String get userIdCopied => 'Kasutaja ID kopeeritud lõikelauale';

  @override
  String get systemDefault => 'Süsteemi vaikimisi';

  @override
  String get planAndUsage => 'Plaan ja kasutus';

  @override
  String get offlineSync => 'Võrguühenduseta sünkroonimine';

  @override
  String get autoSync => 'Automaatne sünkroonimine';

  @override
  String get autoSyncDescription => 'Sünkrooni võrguühenduseta salvestised automaatselt, kui seade ühendatakse';

  @override
  String get omiButtonActions => 'Omi nupu toimingud';

  @override
  String get deviceSettings => 'Seadme seaded';

  @override
  String get integrations => 'Integratsioonid';

  @override
  String get suggestFeature => 'Soovita funktsiooni';

  @override
  String get helpCenter => 'Abikeskus';

  @override
  String get developerSettings => 'Arendaja seaded';

  @override
  String get getOmiForMac => 'Hangi Omi Mac-ile';

  @override
  String get referralProgram => 'Viiteprogramm';

  @override
  String get signOut => 'Logi Välja';

  @override
  String get appAndDeviceCopied => 'Rakenduse ja seadme üksikasjad kopeeritud';

  @override
  String get wrapped2025 => 'Kokkuvõte 2025';

  @override
  String get yourPrivacyYourControl => 'Teie privaatsus, teie kontroll';

  @override
  String get learnMore => 'Loe lähemalt…';

  @override
  String get dataProtectionLevel => 'Andmekaitse tase';

  @override
  String get appAccess => 'Rakenduse juurdepääs';

  @override
  String get appAccessDesc =>
      'Järgmised rakendused pääsevad juurde teie andmetele. Puudutage rakendust selle õiguste haldamiseks.';

  @override
  String get noAppsExternalAccess => 'Ühelgi paigaldatud rakendusel pole välise juurdepääsu teie andmetele.';

  @override
  String get deviceName => 'Seadme nimi';

  @override
  String get deviceId => 'Seadme ID';

  @override
  String get firmware => 'Püsivara';

  @override
  String get sdCardSync => 'SD-kaardi sünkroonimine';

  @override
  String get hardwareRevision => 'Riistvara versioon';

  @override
  String get modelNumber => 'Mudeli number';

  @override
  String get manufacturer => 'Tootja';

  @override
  String get doubleTap => 'Topeltpuudutus';

  @override
  String get ledBrightness => 'LED heledus';

  @override
  String get micGain => 'Mikrofoni võimendus';

  @override
  String get disconnect => 'Katkesta ühendus';

  @override
  String get forgetDevice => 'Unusta seade';

  @override
  String get chargingIssues => 'Laadimisprobleemid';

  @override
  String get disconnectDevice => 'Katkesta seadme ühendus';

  @override
  String get unpairDevice => 'Tühista seadme sidumine';

  @override
  String get unpairAndForget => 'Tühista sidumine ja unusta seade';

  @override
  String get deviceDisconnectedMessage => 'Teie Omi on ühendus katkestatud 😔';

  @override
  String get deviceUnpairedMessage =>
      'Seadme sidumine tühistatud. Minge Seaded > Bluetooth ja unustage seade sidumise tühistamise lõpetamiseks.';

  @override
  String get unpairDialogTitle => 'Tühista seadme sidumine';

  @override
  String get unpairDialogMessage =>
      'See tühistab seadme sidumise, et seda saaks ühendada teise telefoniga. Protsessi lõpetamiseks peate minema Seaded > Bluetooth ja unustama seadme.';

  @override
  String get deviceLastKnownLocation => 'Viimane teadaolev asukoht';

  @override
  String get deviceApproximateLocation => 'Ligikaudne viimane asukoht';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Viimati nähtud $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Viimati nähtud just praegu';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Asukoht salvestati $when, enne ühenduse katkemist';
  }

  @override
  String get openInMaps => 'Ava kaardirakenduses';

  @override
  String get deviceSaveLastLocation => 'Salvesta viimane asukoht';

  @override
  String get deviceSaveLastLocationDesc =>
      'Lubage asukoha juurdepääs, et näha, kuhu teie seade järgmine kord ühenduse kaotab.';

  @override
  String get deviceNotConnected => 'Seade pole ühendatud';

  @override
  String get connectDeviceMessage => 'Ühendage oma Omi seade, et pääseda juurde\nseadme seadetele ja kohandamisele';

  @override
  String get deviceInfoSection => 'Seadme teave';

  @override
  String get customizationSection => 'Kohandamine';

  @override
  String get hardwareSection => 'Riistvara';

  @override
  String get v2Undetected => 'Võrguühenduseta sünkroonimine pole saadaval';

  @override
  String get v2UndetectedMessage =>
      'Võrguühenduseta sünkroonimine vajab SD-kaardi salvestusruumiga ühendatud Omi seadet. Teie praegune seade seda ei toeta.';

  @override
  String get endConversation => 'Lõpeta vestlus';

  @override
  String get pauseResume => 'Peata/jätka';

  @override
  String get starConversation => 'Märgi vestlus tärniga';

  @override
  String get doubleTapAction => 'Topeltpuudutuse tegevus';

  @override
  String get endAndProcess => 'Lõpeta ja töötle vestlus';

  @override
  String get pauseResumeRecording => 'Peata/jätka salvestamine';

  @override
  String get starOngoing => 'Märgi käimasolev vestlus tärniga';

  @override
  String get off => 'Väljas';

  @override
  String get max => 'Maks';

  @override
  String get mute => 'Vaigista';

  @override
  String get quiet => 'Vaikne';

  @override
  String get normal => 'Tavaline';

  @override
  String get high => 'Kõrge';

  @override
  String get micGainDescMuted => 'Mikrofon on vaigistatud';

  @override
  String get micGainDescLow => 'Väga vaikne - valjude keskkondade jaoks';

  @override
  String get micGainDescModerate => 'Vaikne - mõõduka müra jaoks';

  @override
  String get micGainDescNeutral => 'Neutraalne - tasakaalustatud salvestamine';

  @override
  String get micGainDescSlightlyBoosted => 'Veidi võimendatud - tavakasutus';

  @override
  String get micGainDescBoosted => 'Võimendatud - vaiksetele keskkondadele';

  @override
  String get micGainDescHigh => 'Kõrge - kaugete või vaikste häälte jaoks';

  @override
  String get micGainDescVeryHigh => 'Väga kõrge - väga vaiksetele allikatele';

  @override
  String get micGainDescMax => 'Maksimum - kasutage ettevaatusega';

  @override
  String get developerSettingsTitle => 'Arendaja seaded';

  @override
  String get saving => 'Salvestamine…';

  @override
  String get beta => 'BEETA';

  @override
  String get transcription => 'Transkriptsioon';

  @override
  String get conversationTimeout => 'Vestluse aegumine';

  @override
  String get conversationTimeoutConfig => 'Kui kaua Omi ootab vaikust enne vestluse lõpetamist';

  @override
  String get importData => 'Impordi andmed';

  @override
  String get debugDiagnostics => 'Silumis- ja diagnostika';

  @override
  String get endpointUrl => 'Lõpp-punkti URL';

  @override
  String get noApiKeys => 'API võtmeid pole veel';

  @override
  String get createKeyToStart => 'Alustamiseks looge võti';

  @override
  String get createKey => 'Loo Võti';

  @override
  String get docs => 'Dokumentatsioon';

  @override
  String get yourOmiInsights => 'Teie Omi ülevaated';

  @override
  String get today => 'Täna';

  @override
  String get thisMonth => 'See kuu';

  @override
  String get thisYear => 'See aasta';

  @override
  String get allTime => 'Kogu aeg';

  @override
  String get noActivityYet => 'Tegevust pole veel';

  @override
  String get startConversationToSeeInsights => 'Alustage Omi-ga vestlust,\net näha siinkohal oma kasutuse ülevaadet.';

  @override
  String get listening => 'Kuulamine';

  @override
  String get listeningSubtitle => 'Aeg, mil Omi on aktiivselt kuulanud.';

  @override
  String get understanding => 'Mõistmine';

  @override
  String get providing => 'Pakkumine';

  @override
  String get providingSubtitle => 'Ülesanded ja märkmed, automaatselt salvestatud.';

  @override
  String get remembering => 'Meelde jätmine';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Halda plaani';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Teie plaan tühistatakse $date.';
  }

  @override
  String get basicPlan => 'Tasuta plaan';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used/$limit min kasutatud';
  }

  @override
  String get upgrade => 'Uuenda';

  @override
  String get upgradeToUnlimited => 'Uuenda Omi Pro-le';

  @override
  String basicPlanDesc(int limit) {
    return 'Teie plaan sisaldab $limit tasuta minutit kuus. Uuendage piiramatuks.';
  }

  @override
  String get shareStatsMessage => 'Jagan oma Omi statistikat! (omi.me - teie alati sees AI assistent)';

  @override
  String get sharePeriodToday => 'Täna on Omi:';

  @override
  String get sharePeriodMonth => 'Sel kuul on Omi:';

  @override
  String get sharePeriodYear => 'Sel aastal on Omi:';

  @override
  String get sharePeriodAllTime => 'Seni on Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Kuulanud $minutes minutit';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Mõistnud $words sõna';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Pakkunud $count ülevaadet';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Meelde jätnud $count mälestust';
  }

  @override
  String get debugLogs => 'Silumislogid';

  @override
  String get debugLogsAutoDelete => 'Kustutatakse automaatselt 3 päeva pärast.';

  @override
  String get noLogFilesFound => 'Logifaile ei leitud.';

  @override
  String get omiDebugLog => 'Omi silumislogi';

  @override
  String get logShared => 'Logi jagatud';

  @override
  String get selectLogFile => 'Vali logifail';

  @override
  String get shareLogs => 'Jaga logisid';

  @override
  String get debugLogCleared => 'Silumislogi tühjendatud';

  @override
  String get exportStarted => 'Eksport algas. See võib võtta mõne sekundi…';

  @override
  String get exportAllData => 'Ekspordi kõik andmed';

  @override
  String get exportDataDesc => 'Ekspordi vestlused JSON-failina';

  @override
  String get exportedConversations => 'Omi-st eksporditud vestlused';

  @override
  String get exportShared => 'Eksport jagatud';

  @override
  String get deleteKnowledgeGraphTitle => 'Kustuta teadmiste graaf?';

  @override
  String get knowledgeGraphDeleted => 'Teadmiste graaf kustutatud';

  @override
  String deleteGraphFailed(String error) {
    return 'Graafi kustutamine ebaõnnestus: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Kustuta teadmiste graaf';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP server';

  @override
  String get mcpServerDesc => 'Ühendage AI assistendid oma andmetega';

  @override
  String get serverUrl => 'Serveri URL';

  @override
  String get urlCopied => 'URL kopeeritud';

  @override
  String get apiKeyAuth => 'API võtme autentimine';

  @override
  String get header => 'Päis';

  @override
  String get authorizationBearer => 'Authorization: Bearer <võti>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'Kliendi ID';

  @override
  String get clientSecret => 'Kliendi saladus';

  @override
  String get useMcpApiKey => 'Kasutage oma MCP API võtit';

  @override
  String get webhooks => 'Veebikongid';

  @override
  String get conversationEvents => 'Vestlussündmused';

  @override
  String get newConversationCreated => 'Uus vestlus loodud';

  @override
  String get realtimeTranscript => 'Reaalajas transkriptsioon';

  @override
  String get transcriptReceived => 'Transkriptsioon vastu võetud';

  @override
  String get audioBytes => 'Helibaite';

  @override
  String get audioDataReceived => 'Heliandmed vastu võetud';

  @override
  String get intervalSeconds => 'Intervall (sekundid)';

  @override
  String get daySummary => 'Päeva kokkuvõte';

  @override
  String get summaryGenerated => 'Kokkuvõte loodud';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Kopeeri konfiguratsioon';

  @override
  String get configCopied => 'Konfiguratsioon kopeeritud lõikelauale';

  @override
  String get listeningMins => 'Kuulamine (min)';

  @override
  String get understandingWords => 'Mõistmine (sõnad)';

  @override
  String get insights => 'Ülevaated';

  @override
  String get memories => 'Mälestused';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used/$limit min kasutatud sel kuul';
  }

  @override
  String get visibility => 'Nähtavus';

  @override
  String get visibilitySubtitle => 'Kontrollige, millised vestlused teie loendis kuvatakse';

  @override
  String get showShortConversations => 'Kuva lühikesed vestlused';

  @override
  String get showShortConversationsDesc => 'Kuva künnisest lühemaid vestlusi';

  @override
  String get showDiscardedConversations => 'Näita filtreeritud vestlusi';

  @override
  String get showDiscardedConversationsDesc =>
      'Kaasa avalehele filtreeritud vestlused ja taustamüra sisaldavad vestlused';

  @override
  String get shortConversationThreshold => 'Lühikese vestluse künnis';

  @override
  String get shortConversationThresholdSubtitle => 'Sellest lühemad vestlused peidetakse, kui pole ülalpool lubatud';

  @override
  String get durationThreshold => 'Kestuse künnis';

  @override
  String get durationThresholdDesc => 'Peida sellest lühemad vestlused';

  @override
  String minLabel(int count) {
    return '$count min';
  }

  @override
  String get customVocabularyTitle => 'Kohandatud sõnavara';

  @override
  String get addWords => 'Lisa sõnad';

  @override
  String get addWordsDesc => 'Nimed, terminid või ebatavalised sõnad';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Ühenda';

  @override
  String get comingSoon => 'Tulekul';

  @override
  String get integrationsFooter => 'Ühendage oma rakendused, et vestluses andmeid ja mõõdikuid vaadata.';

  @override
  String get completeAuthInBrowser => 'Palun lõpetage autentimine oma brauseris. Kui olete valmis, naasake rakendusse.';

  @override
  String failedToStartAuth(String appName) {
    return '$appName autentimise alustamine ebaõnnestus';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Katkesta ühendus rakendusega $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Saate $appName igal ajal uuesti ühendada.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Ühendus rakendusega $appName katkestatud';
  }

  @override
  String get failedToDisconnect => 'Ühenduse katkestamine ebaõnnestus';

  @override
  String connectTo(String appName) {
    return 'Ühenda rakendusega $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Peate andma Omi-le loa juurdepääsuks teie $appName andmetele. See avab teie brauseri autentimiseks.';
  }

  @override
  String get continueAction => 'Jätka';

  @override
  String get languageTitle => 'Keel';

  @override
  String get primaryLanguage => 'Põhikeel';

  @override
  String get automaticTranslation => 'Automaatne tõlge';

  @override
  String get detectLanguages => 'Tuvasta 10+ keelt';

  @override
  String get authorizeSavingRecordings => 'Luba salvestiste salvestamine';

  @override
  String get thanksForAuthorizing => 'Täname loa andmise eest!';

  @override
  String get needYourPermission => 'Vajame teie luba';

  @override
  String get alreadyGavePermission =>
      'Olete juba andnud meile loa teie salvestiste salvestamiseks. Siin on meeldetuletus, miks me seda vajame:';

  @override
  String get wouldLikePermission => 'Sooviksime teie luba teie helisalvestiste salvestamiseks. Siin on põhjus:';

  @override
  String get improveSpeechProfile => 'Parandage oma kõneprofiili';

  @override
  String get improveSpeechProfileDesc =>
      'Kasutame salvestisi, et edasi treenida ja parandada teie isiklikku kõneprofiili.';

  @override
  String get trainFamilyProfiles => 'Treenige profiile sõprade ja pere jaoks';

  @override
  String get trainFamilyProfilesDesc =>
      'Teie salvestised aitavad meil ära tunda ja luua profiile teie sõprade ja pere jaoks.';

  @override
  String get enhanceTranscriptAccuracy => 'Parandage transkriptsiooni täpsust';

  @override
  String get legalNotice =>
      'Õiguslik teade: Häälsalvestuste salvestamise ja salvestamise seaduslikkus võib sõltuvalt teie asukohast ja selle funktsiooni kasutamisest erineda. Teie kohustus on tagada kohalike seaduste ja määruste järgimine.';

  @override
  String get alreadyAuthorized => 'Juba autoriseeritud';

  @override
  String get authorize => 'Autoriseeri';

  @override
  String get revokeAuthorization => 'Tühista autoriseerimine';

  @override
  String get authorizationSuccessful => 'Autoriseerimine õnnestus!';

  @override
  String get failedToAuthorize => 'Autoriseerimine ebaõnnestus. Palun proovige uuesti.';

  @override
  String get authorizationRevoked => 'Autoriseerimine tühistatud.';

  @override
  String get recordingsDeleted => 'Salvestised kustutatud.';

  @override
  String get failedToRevoke => 'Autoriseerimise tühistamine ebaõnnestus. Palun proovige uuesti.';

  @override
  String get permissionRevokedTitle => 'Luba tühistatud';

  @override
  String get permissionRevokedMessage => 'Kas soovite, et me eemaldaksime ka kõik teie olemasolevad salvestised?';

  @override
  String get yes => 'Jah';

  @override
  String get editName => 'Muuda nime';

  @override
  String get howShouldOmiCallYou => 'Kuidas peaks Omi teid kutsuma?';

  @override
  String get enterYourName => 'Sisestage oma nimi';

  @override
  String get nameCannotBeEmpty => 'Nimi ei saa olla tühi';

  @override
  String get nameUpdatedSuccessfully => 'Nimi edukalt uuendatud!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Loe valitud kalendreid. Uued sündmused kasutavad kalendrit $calendar.';
  }

  @override
  String get calendarSettings => 'Kalendri seaded';

  @override
  String get calendarProviders => 'Kalendri pakkujad';

  @override
  String get macOsCalendar => 'macOS kalender';

  @override
  String get connectMacOsCalendar => 'Ühendage oma kohalik macOS kalender';

  @override
  String get googleCalendar => 'Google Kalender';

  @override
  String get syncGoogleAccount => 'Sünkroonige oma Google\'i kontoga';

  @override
  String get showMeetingsMenuBar => 'Kuva tulevased koosolekud menüüribal';

  @override
  String get showMeetingsMenuBarDesc => 'Kuva oma järgmine koosolek ja aeg selle alguseni macOS-i menüüribal';

  @override
  String get showEventsNoParticipants => 'Kuva ilma osalejateta sündmusi';

  @override
  String get showEventsNoParticipantsDesc => 'Kui lubatud, näitab Coming Up sündmusi ilma osalejate või videolingita.';

  @override
  String get yourMeetings => 'Teie koosolekud';

  @override
  String get refresh => 'Värskenda';

  @override
  String get noUpcomingMeetings => 'Tulevaid kohtumisi pole';

  @override
  String get checkingNextDays => 'Kontrolli järgmist 30 päeva';

  @override
  String get tomorrow => 'Homme';

  @override
  String get googleCalendarComingSoon => 'Google Calendar integratsioon tuleb varsti!';

  @override
  String connectedAsUser(String userId) {
    return 'Ühendatud kasutajana: $userId';
  }

  @override
  String get defaultWorkspace => 'Vaikimisi tööala';

  @override
  String get tasksCreatedInWorkspace => 'Ülesanded luuakse sellesse tööalasse';

  @override
  String get defaultProjectOptional => 'Vaikimisi projekt (valikuline)';

  @override
  String get leaveUnselectedTasks => 'Jätke valimata, et luua ülesanded ilma projektita';

  @override
  String get noProjectsInWorkspace => 'Selles tööalas projekte ei leitud';

  @override
  String get conversationTimeoutDesc => 'Valige, kui kaua vaikuses oodatakse enne vestluse automaatset lõpetamist:';

  @override
  String get timeout2Minutes => '2 minutit';

  @override
  String get timeout2MinutesDesc => 'Lõpeta vestlus pärast 2-minutilist vaikust';

  @override
  String get timeout5Minutes => '5 minutit';

  @override
  String get timeout5MinutesDesc => 'Lõpeta vestlus pärast 5-minutilist vaikust';

  @override
  String get timeout10Minutes => '10 minutit';

  @override
  String get timeout10MinutesDesc => 'Lõpeta vestlus pärast 10-minutilist vaikust';

  @override
  String get timeout30Minutes => '30 minutit';

  @override
  String get timeout30MinutesDesc => 'Lõpeta vestlus pärast 30-minutilist vaikust';

  @override
  String get timeout4Hours => '4 tundi';

  @override
  String get timeout4HoursDesc => 'Lõpeta vestlus pärast 4-tunnist vaikust';

  @override
  String get conversationEndAfterHours => 'Vestlused lõpevad nüüd pärast 4-tunnist vaikust';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Vestlused lõpevad nüüd pärast $minutes minuti pikkust vaikust';
  }

  @override
  String get tellUsPrimaryLanguage => 'Öelge meile oma põhikeel';

  @override
  String get languageForTranscription => 'Omi kasutab seda keelt transkriptsiooni, kokkuvõtete ja mälestuste jaoks.';

  @override
  String get singleLanguageModeInfo => 'Ühe keele režiim on lubatud. Tõlge on keelatud suurema täpsuse jaoks.';

  @override
  String get searchLanguageHint => 'Otsige keelt nime või koodi järgi';

  @override
  String get noLanguagesFound => 'Keeli ei leitud';

  @override
  String get skip => 'Jäta vahele';

  @override
  String languageSetTo(String language) {
    return 'Keeleks määratud $language';
  }

  @override
  String get failedToSetLanguage => 'Keele määramine ebaõnnestus';

  @override
  String appSettings(String appName) {
    return '$appName seaded';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Katkesta ühendus rakendusega $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'See eemaldab teie $appName autentimise. Peate uuesti ühendama, et seda uuesti kasutada.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Ühendatud rakendusega $appName';
  }

  @override
  String get account => 'Konto';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Teie ülesanded sünkroonitakse teie $appName kontoga';
  }

  @override
  String get defaultSpace => 'Vaikimisi ruum';

  @override
  String get selectSpaceInWorkspace => 'Valige ruum oma tööalast';

  @override
  String get noSpacesInWorkspace => 'Selles tööalas ruume ei leitud';

  @override
  String get defaultList => 'Vaikimisi loend';

  @override
  String get tasksAddedToList => 'Ülesanded lisatakse sellesse loendisse';

  @override
  String get noListsInSpace => 'Selles ruumis loendeid ei leitud';

  @override
  String failedToLoadRepos(String error) {
    return 'Hoidlate laadimine ebaõnnestus: $error';
  }

  @override
  String get defaultRepoSaved => 'Vaikimisi hoidla salvestatud';

  @override
  String get failedToSaveDefaultRepo => 'Vaikimisi hoidla salvestamine ebaõnnestus';

  @override
  String get defaultRepository => 'Vaikimisi hoidla';

  @override
  String get selectDefaultRepoDesc =>
      'Valige vaikimisi hoidla probleemide loomiseks. Probleemide loomisel saate siiski määrata teise hoidla.';

  @override
  String get noReposFound => 'Hoidlaid ei leitud';

  @override
  String get private => 'Privaatne';

  @override
  String updatedDate(String date) {
    return 'Uuendatud $date';
  }

  @override
  String get yesterday => 'Eile';

  @override
  String daysAgo(int count) {
    return '$count päeva tagasi';
  }

  @override
  String get oneWeekAgo => '1 nädal tagasi';

  @override
  String weeksAgo(int count) {
    return '$count nädalat tagasi';
  }

  @override
  String get oneMonthAgo => '1 kuu tagasi';

  @override
  String monthsAgo(int count) {
    return '$count kuud tagasi';
  }

  @override
  String get issuesCreatedInRepo => 'Probleemid luuakse teie vaikimisi hoidlasse';

  @override
  String get taskIntegrations => 'Ülesannete integratsioonid';

  @override
  String get configureSettings => 'Seadista seaded';

  @override
  String get completeAuthBrowser => 'Palun lõpetage autentimine oma brauseris. Kui olete valmis, naasake rakendusse.';

  @override
  String failedToStartAppAuth(String appName) {
    return '$appName autentimise alustamine ebaõnnestus';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Ühenda rakendusega $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Peate andma Omi-le loa ülesannete loomiseks teie $appName kontol. See avab teie brauseri autentimiseks.';
  }

  @override
  String get continueButton => 'Jätka';

  @override
  String appIntegration(String appName) {
    return '$appName integratsioon';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName ei ole veel toetatud.';
  }

  @override
  String get gotIt => 'Selge';

  @override
  String get tasksExportedOneApp => 'Ülesandeid saab eksportida korraga ühte rakendusse.';

  @override
  String get completeYourUpgrade => 'Viige oma uuendamine lõpule';

  @override
  String get importConfiguration => 'Impordi konfiguratsioon';

  @override
  String get exportConfiguration => 'Ekspordi konfiguratsioon';

  @override
  String get bringYourOwn => 'Tooge oma oma';

  @override
  String get payYourSttProvider => 'Omis on tasuta. Transkriptsiooni pakkujale maksad otse.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Host on nõutud';

  @override
  String get validPortRequired => 'Kehtiv port on nõutud';

  @override
  String get validWebsocketUrlRequired => 'Kehtiv WebSocket URL on nõutud (wss://)';

  @override
  String get apiUrlRequired => 'API URL on nõutud';

  @override
  String get apiKeyRequired => 'API võti on nõutud';

  @override
  String get invalidJsonConfig => 'Vigane JSON-konfiguratsioon';

  @override
  String errorSaving(String error) {
    return 'Salvestamise viga: $error';
  }

  @override
  String get configCopiedToClipboard => 'Konfiguratsioon kopeeritud lõikelauale';

  @override
  String get pasteJsonConfig => 'Kleepige oma JSON-konfiguratsioon allpool:';

  @override
  String get addApiKeyAfterImport => 'Peate pärast importimist lisama oma API võtme';

  @override
  String get paste => 'Kleebi';

  @override
  String get import => 'Impordi';

  @override
  String get invalidProviderInConfig => 'Vigane pakkuja konfiguratsioonis';

  @override
  String importedConfig(String providerName) {
    return 'Imporditud $providerName konfiguratsioon';
  }

  @override
  String invalidJson(String error) {
    return 'Vigane JSON: $error';
  }

  @override
  String get provider => 'Pakkuja';

  @override
  String get live => 'Otse';

  @override
  String get onDevice => 'Seadmel';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'Sisestage oma STT HTTP otspunkt';

  @override
  String get websocketUrl => 'WebSocket URL';

  @override
  String get enterLiveSttWebsocket => 'Sisestage oma reaalajas STT WebSocket otspunkt';

  @override
  String get apiKey => 'API võti';

  @override
  String get enterApiKey => 'Sisestage oma API võti';

  @override
  String get storedLocallyNeverShared =>
      'API-võti salvestatakse sellesse telefoni ja saadetakse sinu transkriptsiooniteenuse pakkujale.';

  @override
  String get host => 'Host';

  @override
  String get port => 'Port';

  @override
  String get advanced => 'Täpsem';

  @override
  String get configuration => 'Konfiguratsioon';

  @override
  String get requestConfiguration => 'Päringu konfiguratsioon';

  @override
  String get responseSchema => 'Vastuse skeem';

  @override
  String get modified => 'Muudetud';

  @override
  String get resetRequestConfig => 'Lähtesta päringu konfiguratsioon vaikimisi';

  @override
  String get logs => 'Logid';

  @override
  String get logsCopied => 'Logid kopeeritud';

  @override
  String get noLogsYet => 'Logisid pole veel. Salvesta midagi, et näha päringuid transkriptsiooniteenuse pakkujale.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device salvestab vormingus, mida see pakkuja ei oska lugeda ($reason), seega kasutatakse selle asemel Omi transkriptsiooni.';
  }

  @override
  String get omiTranscription => 'Omi transkriptsioon';

  @override
  String get instantSpeakerLabels => 'Kohesed kõneleja sildid';

  @override
  String get languageTranslation => '100+ keele tõlge';

  @override
  String get autoLanguageDetection => 'Automaatne keele tuvastamine';

  @override
  String get saveChanges => 'Salvesta muudatused';

  @override
  String get resetToDefault => 'Lähtesta vaikeväärtusele';

  @override
  String get viewTemplate => 'Vaata malli';

  @override
  String get trySomethingLike => 'Proovige midagi sellist nagu…';

  @override
  String get tryIt => 'Proovi seda';

  @override
  String get creatingPlan => 'Plaani loomine';

  @override
  String get developingLogic => 'Loogika arendamine';

  @override
  String get designingApp => 'Rakenduse kujundamine';

  @override
  String get generatingIconStep => 'Ikooni genereerimine';

  @override
  String get finalTouches => 'Viimased lihvid';

  @override
  String get processing => 'Töötlemine';

  @override
  String get features => 'Funktsioonid';

  @override
  String get creatingYourApp => 'Teie rakenduse loomine…';

  @override
  String get generatingIcon => 'Ikooni genereerimine…';

  @override
  String get whatShouldWeMake => 'Mida me peaksime tegema?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Kirjeldus';

  @override
  String get publicLabel => 'Avalik';

  @override
  String get privateLabel => 'Privaatne';

  @override
  String get free => 'Tasuta';

  @override
  String get perMonth => '/ kuu';

  @override
  String get tailoredConversationSummaries => 'Kohandatud vestluste kokkuvõtted';

  @override
  String get customChatbotPersonality => 'Kohandatud vestlusroboti isiksus';

  @override
  String get makePublic => 'Tee avalikuks';

  @override
  String get anyoneCanDiscover => 'Igaüks saab teie rakendust avastada';

  @override
  String get onlyYouCanUse => 'Ainult teie saate seda rakendust kasutada';

  @override
  String get paidApp => 'Tasuline rakendus';

  @override
  String get usersPayToUse => 'Kasutajad maksavad teie rakenduse kasutamise eest';

  @override
  String get freeForEveryone => 'Tasuta kõigile';

  @override
  String get perMonthLabel => '/ kuu';

  @override
  String get creating => 'Loomine…';

  @override
  String get createApp => 'Loo rakendus';

  @override
  String get searchingForDevices => 'Seadmete otsimine';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'seadet',
      one: 'seade',
    );
    return '$count $_temp0 lähedal';
  }

  @override
  String get pairingSuccessful => 'Ühendus on loodud!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Viga Apple Watch\'iga ühendamisel: $error';
  }

  @override
  String get dontShowAgain => 'Ära näita uuesti';

  @override
  String get iUnderstand => 'Ma mõistan';

  @override
  String get enableBluetooth => 'Luba Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi vajab Bluetoothi, et ühenduda teie kantava seadmega. Palun lubage Bluetooth ja proovige uuesti.';

  @override
  String get contactSupport => 'Võta ühendust toega?';

  @override
  String get connectLater => 'Ühenda hiljem';

  @override
  String get grantPermissions => 'Anna load';

  @override
  String get backgroundActivity => 'Taustegevus';

  @override
  String get backgroundActivityDesc =>
      'Omi saab salvestamist jätkata, kui teie ekraan on välja lülitatud või kasutate teist rakendust.';

  @override
  String get locationAccess => 'Asukoha juurdepääs';

  @override
  String get locationAccessDesc => 'Et Omi saaks märkida, kus sinu vestlused toimusid.';

  @override
  String get notifications => 'Teavitused';

  @override
  String get notificationsDesc =>
      'Et Omi saaks saata sulle vestluste kokkuvõtteid, ülesannete meeldetuletusi ja vastuseid sinu rakendustest.';

  @override
  String get locationServiceDisabled => 'Asukohateenused keelatud';

  @override
  String get locationServiceDisabledDesc =>
      'Asukohateenused on selles seadmes välja lülitatud. Lülita need seadetes sisse.';

  @override
  String get backgroundLocationDenied => 'Tausta asukoha juurdepääs keelatud';

  @override
  String get backgroundLocationDeniedDesc =>
      'Palun minge seadme seadetesse ja määrake asukoha luba väärtusele \"Luba alati\"';

  @override
  String get lovingOmi => 'Meeldib Omi?';

  @override
  String get maybeLater => 'Võib-olla hiljem';

  @override
  String get speechProfileIntro => 'Omi peab õppima teie eesmärke ja häält. Saate seda hiljem muuta.';

  @override
  String get getStarted => 'Alusta';

  @override
  String get allDone => 'Kõik tehtud!';

  @override
  String get skipThisQuestion => 'Jäta see küsimus vahele';

  @override
  String get skipForNow => 'Jäta praegu vahele';

  @override
  String get connectionError => 'Ühenduse viga';

  @override
  String get connectionErrorDesc =>
      'Serveriga ühendamine ebaõnnestus. Palun kontrollige oma internetiühendust ja proovige uuesti.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Vigane salvestis tuvastatud';

  @override
  String get multipleSpeakersDesc =>
      'Tundub, et salvestises on mitu kõnelejat. Palun veenduge, et olete vaikses kohas ja proovige uuesti.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Kõnet ei tuvastatud piisavalt. Palun rääkige rohkem ja proovige uuesti.';

  @override
  String get invalidRecordingDesc => 'Palun veenduge, et räägite vähemalt 5 sekundit ja mitte rohkem kui 90.';

  @override
  String get areYouThere => 'Kas olete seal?';

  @override
  String get noSpeechDesc =>
      'Me ei suutnud kõnet tuvastada. Palun veenduge, et räägite vähemalt 10 sekundit ja mitte rohkem kui 3 minutit.';

  @override
  String get connectionLost => 'Ühendus kadus';

  @override
  String get connectionLostDesc => 'Ühendus katkestati. Palun kontrollige oma internetiühendust ja proovige uuesti.';

  @override
  String get tryAgain => 'Proovi uuesti';

  @override
  String get connectOmiOmiGlass => 'Ühenda Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Jätka ilma seadmeta';

  @override
  String get permissionsRequired => 'Õigused nõutavad';

  @override
  String get permissionsRequiredDesc =>
      'See rakendus vajab nõuetekohaseks toimimiseks Bluetoothi ja asukoha lube. Palun lubage need seadetes.';

  @override
  String get openSettings => 'Ava seaded';

  @override
  String get whatsYourName => 'Mis on teie nimi?';

  @override
  String get speakTranscribeSummarize => 'Sina räägid. Omi teeb märkmeid.';

  @override
  String get signInWithApple => 'Logi sisse Apple\'iga';

  @override
  String get signInWithGoogle => 'Logi sisse Google\'iga';

  @override
  String get byContinuingAgree => 'Jätkates nõustute meie ';

  @override
  String get termsOfUse => 'Kasutustingimustega';

  @override
  String get omiYourAiCompanion => 'Omi – teie AI kaaslane';

  @override
  String get captureEveryMoment => 'Omi salvestab su vestlused ja kirjutab sinu eest\nkokkuvõtte ja ülesanded.';

  @override
  String get appleWatchSetup => 'Apple Watch\'i seadistamine';

  @override
  String get permissionRequestedExclaim => 'Tagasi oma Apple Watchi juurde';

  @override
  String get microphonePermission => 'Laske Omil teid kuulda';

  @override
  String get permissionGrantedNow => 'Avage Omi oma Apple Watchil ja puudutage seejärel siin Jätka.';

  @override
  String get needMicrophonePermission =>
      'Omi vajab vestluste salvestamiseks mikrofoni juurdepääsu. Puudutage Jätka ja valige seejärel, kas lubate juurdepääsu oma iPhone\'is. Kui Omi sulgub teie kellal, avage see uuesti.';

  @override
  String get grantPermissionButton => 'Jätka';

  @override
  String get needHelp => 'Vajate abi?';

  @override
  String get troubleshootingSteps =>
      'Installige ja avage Omi oma kellal. Lubage mikrofoni juurdepääs, kui soovite salvestada. Kui rakendus sulgub, avage see uuesti. Seejärel puudutage iPhone\'is Jätka.';

  @override
  String get recordingStartedSuccessfully => 'Salvestamine algas edukalt!';

  @override
  String get permissionNotGrantedYet =>
      'Omi vajab endiselt mikrofoni juurdepääsu. Kontrollige oma sätteid ja avage Omi kellal uuesti.';

  @override
  String get errorRequestingPermission => 'Mikrofoni juurdepääsu taotleda ei õnnestunud. Proovige uuesti.';

  @override
  String get errorStartingRecording => 'Teie Apple Watchi ühendust ei saanud kontrollida. Proovige uuesti.';

  @override
  String get selectPrimaryLanguage => 'Valige oma põhikeel';

  @override
  String get languageBenefits => 'Omi kirjutab üles, mida te ütlete, ja loob selles keeles kokkuvõtteid ja mälestusi.';

  @override
  String get whatsYourPrimaryLanguage => 'Mis on teie põhikeel?';

  @override
  String get selectYourLanguage => 'Valige oma keel';

  @override
  String get actionItemsTitle => 'Ülesanded';

  @override
  String get actionItemsDescription => 'Puudutage muutmiseks • Vajutage pikalt valimiseks • Libistage toimingute jaoks';

  @override
  String get tabToDo => 'Teha';

  @override
  String get tabDone => 'Tehtud';

  @override
  String get tabOld => 'Vanad';

  @override
  String get emptyTodoMessage => '🎉 Kõik tehtud!\nOotel ülesandeid pole';

  @override
  String get emptyDoneMessage => 'Lõpetatud punkte pole veel';

  @override
  String get emptyOldMessage => '✅ Vanu ülesandeid pole';

  @override
  String get noItems => 'Punkte pole';

  @override
  String get actionItemMarkedIncomplete => 'Ülesanne märgitud mittelõpetatuks';

  @override
  String get actionItemCompleted => 'Ülesanne lõpetatud';

  @override
  String get deleteActionItemTitle => 'Kustuta ülesanne';

  @override
  String get deleteActionItemMessage => 'Kas kustutada see ülesanne?';

  @override
  String get deleteSelectedItemsTitle => 'Kustuta valitud punktid';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Kas kustutada $count valitud ülesannet$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Ülesanne \"$description\" kustutatud';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count ülesanne$s kustutatud';
  }

  @override
  String get failedToDeleteItem => 'Ülesande kustutamine ebaõnnestus';

  @override
  String get failedToDeleteItems => 'Punktide kustutamine ebaõnnestus';

  @override
  String get failedToDeleteSomeItems => 'Mõne punkti kustutamine ebaõnnestus';

  @override
  String get welcomeActionItemsTitle => 'Valmis ülesanneteks';

  @override
  String get welcomeActionItemsDescription =>
      'Teie AI eraldab teie vestlustest automaatselt ülesanded. Need ilmuvad siia, kui need luuakse.';

  @override
  String get autoExtractionFeature => 'Automaatselt vestlustest eraldatud';

  @override
  String get editSwipeFeature => 'Puudutage muutmiseks, libistage lõpetamiseks või kustutamiseks';

  @override
  String itemsSelected(int count) {
    return '$count valitud';
  }

  @override
  String get selectAll => 'Vali kõik';

  @override
  String get deleteSelected => 'Kustuta valitud';

  @override
  String get searchMemories => 'Otsi mälestusi';

  @override
  String get memoryDeleted => 'Mälestus kustutatud';

  @override
  String get memoryHistoryPartial => 'Osa mälestuste ajaloost pole saadaval. Kuvatakse seni saadud ajalugu.';

  @override
  String get memoryHistory => 'Ajalugu';

  @override
  String get recordingWithYourPhone => 'Salvestab telefoniga';

  @override
  String get wrapUp => 'Lõpeta';

  @override
  String get recordingDiscarded => 'Salvestis loobutud';

  @override
  String get undo => 'Tühista';

  @override
  String get noMemoriesYet => 'Mälestusi pole veel';

  @override
  String get noAutoMemories => 'Automaatselt eraldatud mälestusi pole veel';

  @override
  String get noManualMemories => 'Käsitsi lisatud mälestusi pole veel';

  @override
  String get noMemoriesInCategories => 'Neis kategooriates pole mälestusi';

  @override
  String get noMemoriesFound => 'Mälestusi ei leitud';

  @override
  String get addFirstMemory => 'Lisa oma esimene mälestus';

  @override
  String get clearMemoryTitle => 'Tühjenda Omi mälu';

  @override
  String get clearMemoryMessage => 'Kõik teie mälestused kustutatakse. Seda ei saa tagasi võtta.';

  @override
  String get clearMemoryButton => 'Tühjenda mälu';

  @override
  String get memoryClearedSuccess => 'Omi mälu teie kohta on tühjendatud';

  @override
  String get noMemoriesToDelete => 'Pole mälestusi kustutamiseks';

  @override
  String get createMemoryTooltip => 'Loo uus mälestus';

  @override
  String get createActionItemTooltip => 'Loo uus ülesanne';

  @override
  String get memoryManagement => 'Mäluhaldus';

  @override
  String get filterMemories => 'Filtreeri mälestusi';

  @override
  String totalMemoriesCount(int count) {
    return 'Teil on kokku $count mälestust';
  }

  @override
  String get publicMemories => 'Avalikud mälestused';

  @override
  String get privateMemories => 'Privaatsed mälestused';

  @override
  String get makeAllPrivate => 'Muuda kõik mälestused privaatseks';

  @override
  String get makeAllPublic => 'Muuda kõik mälestused avalikuks';

  @override
  String get deleteAllMemories => 'Kustuta kõik mälestused';

  @override
  String get allMemoriesPrivateResult => 'Kõik mälestused on nüüd privaatsed';

  @override
  String get allMemoriesPublicResult => 'Kõik mälestused on nüüd avalikud';

  @override
  String get newMemory => '✨ Uus mälestus';

  @override
  String get editMemory => '✏️ Muuda mälestust';

  @override
  String get pinAsBaseline => 'Kinnita alusena';

  @override
  String get unpinAsBaseline => 'Eemalda aluselt';

  @override
  String get baselineMemory => 'Alusmälu';

  @override
  String get memoryContentHint => 'Eelistan hommikusi koosolekuid.';

  @override
  String get failedToSaveMemory => 'Salvestamine ebaõnnestus. Palun kontrollige oma ühendust.';

  @override
  String get saveMemory => 'Salvesta mälestus';

  @override
  String get retry => 'Proovi uuesti';

  @override
  String get createActionItem => 'Loo ülesanne';

  @override
  String get editActionItem => 'Muuda ülesannet';

  @override
  String get actionItemDescriptionHint => 'Mida on vaja teha?';

  @override
  String get actionItemDescriptionEmpty => 'Ülesande kirjeldus ei saa olla tühi.';

  @override
  String get actionItemUpdated => 'Ülesanne uuendatud';

  @override
  String get failedToUpdateActionItem => 'Ülesande uuendamine ebaõnnestus';

  @override
  String get actionItemCreated => 'Ülesanne loodud';

  @override
  String get failedToCreateActionItem => 'Ülesande loomine ebaõnnestus';

  @override
  String get dueDate => 'Tähtaeg';

  @override
  String get time => 'Aeg';

  @override
  String get addDueDate => 'Lisa tähtaeg';

  @override
  String get pressDoneToSave => 'Vajutage valmis salvestamiseks';

  @override
  String get pressDoneToCreate => 'Vajutage valmis loomiseks';

  @override
  String get filterAll => 'Kõik';

  @override
  String get filterSystem => 'Teie kohta';

  @override
  String get filterInteresting => 'Ülevaated';

  @override
  String get filterManual => 'Käsitsi';

  @override
  String get completed => 'Lõpetatud';

  @override
  String get markComplete => 'Märgi lõpetatuks';

  @override
  String get actionItemDeleted => 'Ülesanne kustutatud';

  @override
  String get failedToDeleteActionItem => 'Ülesande kustutamine ebaõnnestus';

  @override
  String get deleteActionItemConfirmTitle => 'Kustuta ülesanne';

  @override
  String get deleteActionItemConfirmMessage => 'Kas kustutada see ülesanne?';

  @override
  String get appLanguage => 'Rakenduse keel';

  @override
  String get appInterfaceSectionTitle => 'Rakenduse liides';

  @override
  String get speechTranscriptionSectionTitle => 'Kõne ja transkriptsioon';

  @override
  String get languageSettingsHelperText =>
      'Rakenduse keel muudab menüüsid ja nuppe. Põhikeel mõjutab, kuidas teie salvestisi transkribeeritakse.';

  @override
  String get translationNotice => 'Tõlke teatis';

  @override
  String get translationNoticeMessage =>
      'Omi tõlgib vestlused teie põhikeelde. Värskendage seda igal ajal jaotises Seaded → Profiilid.';

  @override
  String get pleaseCheckInternetConnection => 'Palun kontrollige oma internetiühendust ja proovige uuesti';

  @override
  String get pleaseSelectReason => 'Palun valige põhjus';

  @override
  String get tellUsMoreWhatWentWrong => 'Rääkige meile rohkem sellest, mis valesti läks…';

  @override
  String get selectText => 'Vali tekst';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Maksimaalselt $count eesmärki lubatud';
  }

  @override
  String get conversationCannotBeMerged => 'Seda vestlust ei saa ühendada (lukustatud või juba ühendamisel)';

  @override
  String get pleaseEnterFolderName => 'Palun sisestage kausta nimi';

  @override
  String get failedToCreateFolder => 'Kausta loomine ebaõnnestus';

  @override
  String get failedToUpdateFolder => 'Kausta värskendamine ebaõnnestus';

  @override
  String get folderName => 'Kausta nimi';

  @override
  String get descriptionOptional => 'Kirjeldus (valikuline)';

  @override
  String get failedToDeleteFolder => 'Kausta kustutamine ebaõnnestus';

  @override
  String get editFolder => 'Muuda kausta';

  @override
  String get deleteFolder => 'Kustuta kaust';

  @override
  String get transcriptCopiedToClipboard => 'Transkriptsioon kopeeritud lõikelauale';

  @override
  String get summaryCopiedToClipboard => 'Kokkuvõte kopeeritud lõikelauale';

  @override
  String get conversationUrlCouldNotBeShared => 'Vestluse URL-i ei saanud jagada.';

  @override
  String get urlCopiedToClipboard => 'URL kopeeritud lõikelauale';

  @override
  String get exportTranscript => 'Ekspordi transkriptsioon';

  @override
  String get exportSummary => 'Ekspordi kokkuvõte';

  @override
  String get exportButton => 'Ekspordi';

  @override
  String get actionItemsCopiedToClipboard => 'Ülesanded kopeeritud lõikelauale';

  @override
  String get summarize => 'Kokkuvõte';

  @override
  String get generateSummary => 'Genereeri kokkuvõte';

  @override
  String get conversationNotFoundOrDeleted => 'Vestlust ei leitud või see on kustutatud';

  @override
  String get deleteMemory => 'Kustuta mälestus';

  @override
  String get thisActionCannotBeUndone => 'Seda ei saa tagasi võtta.';

  @override
  String memoriesCount(int count) {
    return '$count mälu';
  }

  @override
  String get noMemoriesInCategory => 'Selles kategoorias pole veel mälestusi';

  @override
  String get addYourFirstMemory => 'Lisa oma esimene mälestus';

  @override
  String get firmwareDisconnectUsb => 'Eemaldage USB';

  @override
  String get firmwareUsbWarning => 'USB-ühendus värskenduste ajal võib teie seadet kahjustada.';

  @override
  String get firmwareBatteryRequirement => 'Aku üle 30%';

  @override
  String get firmwareEnsureBattery => 'Veenduge, et teie seadmel on 30% akut.';

  @override
  String get firmwareStableConnection => 'Stabiilne ühendus';

  @override
  String get firmwareConnectWifi => 'Ühendage WiFi-ga või mobiilsidevõrguga.';

  @override
  String failedToStartUpdate(String error) {
    return 'Värskenduse alustamine ebaõnnestus: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Enne värskendamist veenduge:';

  @override
  String get confirmed => 'Kinnitatud!';

  @override
  String get release => 'Vabastage';

  @override
  String get slideToUpdate => 'Värskendamiseks libistage';

  @override
  String copiedToClipboard(String title) {
    return '$title kopeeritud lõikelauale';
  }

  @override
  String get batteryLevel => 'Aku tase';

  @override
  String get charging => 'Laadimine';

  @override
  String get productUpdate => 'Toote värskendus';

  @override
  String get offline => 'Ühenduseta';

  @override
  String get available => 'Saadaval';

  @override
  String get unpairDeviceDialogTitle => 'Tühista seadme sidumine';

  @override
  String get unpairDeviceDialogMessage =>
      'See tühistab seadme sidumise, et seda saaks ühendada teise telefoniga. Peate minema Seaded > Bluetooth ja unustama seadme protsessi lõpetamiseks.';

  @override
  String get unpair => 'Tühista sidumine';

  @override
  String get unpairAndForgetDevice => 'Tühista sidumine ja unusta seade';

  @override
  String get unknownDevice => 'Tundmatu';

  @override
  String get unknown => 'Tundmatu';

  @override
  String get productName => 'Toote nimi';

  @override
  String get serialNumber => 'Seerianumber';

  @override
  String get connected => 'Ühendatud';

  @override
  String get privacyPolicyTitle => 'Privaatsuspoliitika';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label kopeeritud';
  }

  @override
  String get noApiKeysYet => 'API võtmeid pole veel. Looge üks oma rakendusega integreerimiseks.';

  @override
  String get createKeyToGetStarted => 'Loo võti alustamiseks';

  @override
  String get setWhenConversationsAutoEnd => 'Kui kaua Omi ootab vaikust enne vestluse lõpetamist';

  @override
  String get importDataFromOtherSources => 'Impordi andmeid teistest allikatest';

  @override
  String get debugAndDiagnostics => 'Silumine ja diagnostika';

  @override
  String get autoDeletesAfter3Days => 'Automaatne kustutamine 3 päeva pärast';

  @override
  String get helpsDiagnoseIssues => 'Aitab probleeme diagnoosida';

  @override
  String get exportStartedMessage => 'Eksport alustatud. See võib võtta mõne sekundi…';

  @override
  String get exportConversationsToJson => 'Ekspordi vestlused JSON-faili';

  @override
  String get knowledgeGraphDeletedSuccess => 'Teadmiste graaf edukalt kustutatud';

  @override
  String failedToDeleteGraph(String error) {
    return 'Graafi kustutamine ebaõnnestus: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Ühenda AI-assistendid oma andmetega';

  @override
  String get realTimeTranscript => 'Reaalajas transkriptsioon';

  @override
  String get experimental => 'Eksperimentaalne';

  @override
  String get transcriptionDiagnostics => 'Transkriptsiooni diagnostika';

  @override
  String get detailedDiagnosticMessages => 'Üksikasjalikud diagnostikasõnumid';

  @override
  String get followUpQuestions => 'Järgmised küsimused';

  @override
  String get suggestQuestionsAfterConversations => 'Soovita küsimusi pärast vestlusi';

  @override
  String get goalTracker => 'Eesmärkide jälgija';

  @override
  String get trackPersonalGoalsOnHomepage => 'Jälgi oma isiklikke eesmärke avalehel';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Ülesande kirjeldus ei tohi olla tühi';

  @override
  String get saved => 'Salvestatud';

  @override
  String get overdue => 'Tähtaja ületanud';

  @override
  String get failedToUpdateDueDate => 'Tähtaja värskendamine ebaõnnestus';

  @override
  String get markIncomplete => 'Märgi lõpetamatuks';

  @override
  String get editDueDate => 'Muuda tähtaega';

  @override
  String get setDueDate => 'Määra tähtaeg';

  @override
  String get clearDueDate => 'Kustuta tähtaeg';

  @override
  String get failedToClearDueDate => 'Tähtaja kustutamine ebaõnnestus';

  @override
  String get mondayAbbr => 'E';

  @override
  String get tuesdayAbbr => 'T';

  @override
  String get wednesdayAbbr => 'K';

  @override
  String get thursdayAbbr => 'N';

  @override
  String get fridayAbbr => 'R';

  @override
  String get saturdayAbbr => 'L';

  @override
  String get sundayAbbr => 'P';

  @override
  String get howDoesItWork => 'Kuidas see töötab?';

  @override
  String get sdCardSyncDescription => 'SD-kaardi sünkroonimine impordib teie mälestused SD-kaardilt rakendusse';

  @override
  String get checksForAudioFiles => 'Kontrollib helifaile SD-kaardil';

  @override
  String get omiSyncsAudioFiles => 'Omi sünkroonib seejärel helifailid serveriga';

  @override
  String get serverProcessesAudio => 'Server töötleb helifaile ja loob mälestusi';

  @override
  String get youreAllSet => 'Oled valmis!';

  @override
  String get startUsingOmi => 'Alusta Omi kasutamist';

  @override
  String get back => 'Tagasi';

  @override
  String get keyboardShortcuts => 'Kiirklahvid';

  @override
  String get toggleControlBar => 'Lülita juhtpaneeli';

  @override
  String get pressKeys => 'Vajutage klahve…';

  @override
  String get cmdRequired => '⌘ on nõutud';

  @override
  String get invalidKey => 'Kehtetu klahv';

  @override
  String get space => 'Tühik';

  @override
  String get search => 'Otsi';

  @override
  String get searchPlaceholder => 'Otsi';

  @override
  String get untitledConversation => 'Pealkirjata vestlus';

  @override
  String countRemaining(String count) {
    return '$count järel';
  }

  @override
  String get addGoal => 'Lisa eesmärk';

  @override
  String get editGoal => 'Muuda eesmärki';

  @override
  String get icon => 'Ikoon';

  @override
  String get goalTitle => 'Eesmärgi pealkiri';

  @override
  String get current => 'Praegune';

  @override
  String get target => 'Sihtmärk';

  @override
  String get saveGoal => 'Salvesta';

  @override
  String get goals => 'Eesmärgid';

  @override
  String get tapToAddGoal => 'Puuduta eesmärgi lisamiseks';

  @override
  String welcomeBack(String name) {
    return 'Tere tulemast tagasi, $name';
  }

  @override
  String get yourConversations => 'Teie vestlused';

  @override
  String get reviewAndManageConversations => 'Vaadake üle ja hallake oma salvestatud vestlusi';

  @override
  String get useMobileAppToCapture => 'Kasutage heeli salvestamiseks mobiilirakendust';

  @override
  String get showAll => 'Kuva kõik →';

  @override
  String get noTasksForToday => 'Täna pole ülesandeid.\nKüsi Omi käest rohkem ülesandeid või loo need käsitsi.';

  @override
  String get dailyScore => 'PÄEVA SKOOR';

  @override
  String get searchResults => 'Otsingutulemused';

  @override
  String get actionItems => 'Ülesanded';

  @override
  String get tasksToday => 'Täna';

  @override
  String get tasksTomorrow => 'Homme';

  @override
  String get tasksNoDeadline => 'Tähtajata';

  @override
  String get tasksLater => 'Hiljem';

  @override
  String get loadingTasks => 'Ülesannete laadimine…';

  @override
  String get tasks => 'Ülesanded';

  @override
  String get swipeTasksToIndent => 'Libista ülesandeid taande jaoks, lohista kategooriate vahel';

  @override
  String get create => 'Loo';

  @override
  String get noTasksYet => 'Ülesandeid pole veel';

  @override
  String get tasksFromConversationsWillAppear =>
      'Teie vestlustest pärit ülesanded ilmuvad siia.\nKlõpsake ülesande käsitsi lisamiseks nuppu Loo.';

  @override
  String get monthJan => 'Jaan';

  @override
  String get monthFeb => 'Veebr';

  @override
  String get monthMar => 'Märts';

  @override
  String get monthApr => 'apr';

  @override
  String get monthMay => 'Mai';

  @override
  String get monthJun => 'Juuni';

  @override
  String get monthJul => 'Juuli';

  @override
  String get monthAug => 'aug';

  @override
  String get monthSep => 'Sept';

  @override
  String get monthOct => 'Okt';

  @override
  String get monthNov => 'nov';

  @override
  String get monthDec => 'Dets';

  @override
  String get timePM => 'PM';

  @override
  String get timeAM => 'AM';

  @override
  String get actionItemUpdatedSuccessfully => 'Ülesanne edukalt uuendatud';

  @override
  String get actionItemCreatedSuccessfully => 'Ülesanne edukalt loodud';

  @override
  String get actionItemDeletedSuccessfully => 'Ülesanne edukalt kustutatud';

  @override
  String get deleteActionItem => 'Kustuta ülesanne';

  @override
  String get deleteActionItemConfirmation => 'Kas kustutada see ülesanne? Seda ei saa tagasi võtta.';

  @override
  String get enterActionItemDescription => 'Sisesta ülesande kirjeldus';

  @override
  String get markAsCompleted => 'Märgi lõpetatuks';

  @override
  String get setDueDateAndTime => 'Määra tähtaeg ja kellaaeg';

  @override
  String get reloadingApps => 'Rakenduste uuesti laadimine…';

  @override
  String get loadingApps => 'Rakenduste laadimine…';

  @override
  String get browseInstallCreateApps => 'Sirvi, installi ja loo rakendusi';

  @override
  String get all => 'Kõik';

  @override
  String get open => 'Ava';

  @override
  String get install => 'Paigalda';

  @override
  String get noAppsAvailable => 'Rakendusi pole saadaval';

  @override
  String get unableToLoadApps => 'Rakenduste laadimine ebaõnnestus';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Proovi otsingumõisteid või filtreid kohandada';

  @override
  String get checkBackLaterForNewApps => 'Kontrolli hiljem uusi rakendusi';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Palun kontrolli oma internetiühendust ja proovi uuesti';

  @override
  String get createNewApp => 'Loo uus rakendus';

  @override
  String get buildSubmitCustomOmiApp => 'Ehita ja esita oma kohandatud Omi rakendus';

  @override
  String get submittingYourApp => 'Sinu rakenduse esitamine…';

  @override
  String get preparingFormForYou => 'Vormi ettevalmistamine sinu jaoks…';

  @override
  String get appDetails => 'Rakenduse üksikasjad';

  @override
  String get paymentDetails => 'Makse üksikasjad';

  @override
  String get previewAndScreenshots => 'Eelvaade ja ekraanipildid';

  @override
  String get appCapabilities => 'Rakenduse võimalused';

  @override
  String get aiPrompts => 'AI vihjed';

  @override
  String get chatPrompt => 'Vestluse viip';

  @override
  String get chatPromptPlaceholder =>
      'Sa oled suurepärane rakendus, sinu töö on vastata kasutajate küsimustele ja panna nad end hästi tundma…';

  @override
  String get conversationPrompt => 'Vestluse viip';

  @override
  String get conversationPromptPlaceholder =>
      'Sa oled suurepärane rakendus, sulle antakse vestluse transkriptsioon ja kokkuvõte…';

  @override
  String get notificationScopes => 'Teavituste ulatused';

  @override
  String get appPrivacyAndTerms => 'Rakenduse privaatsus ja tingimused';

  @override
  String get makeMyAppPublic => 'Tee minu rakendus avalikuks';

  @override
  String get submitAppTermsAgreement =>
      'Selle rakenduse esitamisega nõustun Omi AI teenuse tingimuste ja privaatsuspoliitikaga';

  @override
  String get submitApp => 'Esita rakendus';

  @override
  String get needHelpGettingStarted => 'Vajad abi alustamiseks?';

  @override
  String get clickHereForAppBuildingGuides => 'Klõpsa siia rakenduste loomise juhiste ja dokumentatsiooni jaoks';

  @override
  String get submitAppQuestion => 'Esita rakendus?';

  @override
  String get submitAppPublicDescription =>
      'Sinu rakendust vaadatakse üle ja tehakse avalikuks. Võid seda kohe kasutada, isegi ülevaatuse ajal!';

  @override
  String get submitAppPrivateDescription =>
      'Sinu rakendust vaadatakse üle ja tehakse sulle privaatselt kättesaadavaks. Võid seda kohe kasutada, isegi ülevaatuse ajal!';

  @override
  String get startEarning => 'Alusta teenimist! 💰';

  @override
  String get connectStripeOrPayPal => 'Ühenda Stripe või PayPal, et saada rakenduse eest makseid.';

  @override
  String get connectNow => 'Ühenda kohe';

  @override
  String get installsCount => 'Paigaldused';

  @override
  String get uninstallApp => 'Desinstalli rakendus';

  @override
  String get subscribe => 'Telli';

  @override
  String get dataAccessNotice => 'Andmetele juurdepääsu teatis';

  @override
  String get dataAccessWarning =>
      'See rakendus pääseb ligi teie andmetele. Omi AI ei vastuta selle eest, kuidas see rakendus teie andmeid kasutab, muudab või kustutab';

  @override
  String get installApp => 'Installi rakendus';

  @override
  String get betaTesterNotice =>
      'Olete selle rakenduse beeta-testija. See ei ole veel avalik. See muutub avalikuks pärast kinnitamist.';

  @override
  String get appUnderReviewOwner =>
      'Teie rakendus on ülevaatamisel ja nähtav ainult teile. See muutub avalikuks pärast kinnitamist.';

  @override
  String get appRejectedNotice =>
      'Teie rakendus on tagasi lükatud. Palun värskendage rakenduse üksikasju ja esitage see uuesti ülevaatamiseks.';

  @override
  String get setupSteps => 'Seadistamise sammud';

  @override
  String get setupInstructions => 'Seadistusjuhised';

  @override
  String get integrationInstructions => 'Integratsiooni juhised';

  @override
  String get preview => 'Eelvaade';

  @override
  String get aboutTheApp => 'Rakendusest';

  @override
  String get chatPersonality => 'Vestluse isiksus';

  @override
  String get ratingsAndReviews => 'Hinnangud ja arvustused';

  @override
  String get noRatings => 'hinnanguid pole';

  @override
  String ratingsCount(String count) {
    return '$count+ hinnangut';
  }

  @override
  String get errorActivatingApp => 'Viga rakenduse aktiveerimisel';

  @override
  String get integrationSetupRequired => 'Kui see on integratsioonirakendus, veenduge, et seadistamine on lõpetatud.';

  @override
  String get installed => 'Paigaldatud';

  @override
  String get appIdLabel => 'Rakenduse ID';

  @override
  String get appNameLabel => 'Rakenduse nimi';

  @override
  String get appNamePlaceholder => 'Minu suurepärane rakendus';

  @override
  String get pleaseEnterAppName => 'Palun sisestage rakenduse nimi';

  @override
  String get categoryLabel => 'Kategooria';

  @override
  String get selectCategory => 'Valige kategooria';

  @override
  String get descriptionLabel => 'Kirjeldus';

  @override
  String get appDescriptionPlaceholder =>
      'Minu suurepärane rakendus on suurepärane rakendus, mis teeb hämmastav asju. See on parim rakendus!';

  @override
  String get pleaseProvideValidDescription => 'Palun esitage kehtiv kirjeldus';

  @override
  String get appPricingLabel => 'Rakenduse hinnakujundus';

  @override
  String get noneSelected => 'Valimata';

  @override
  String get appIdCopiedToClipboard => 'Rakenduse ID kopeeritud lõikelauale';

  @override
  String get appCategoryModalTitle => 'Rakenduse kategooria';

  @override
  String get pricingFree => 'Tasuta';

  @override
  String get pricingPaid => 'Tasuline';

  @override
  String get loadingCapabilities => 'Võimete laadimine…';

  @override
  String get filterInstalled => 'Paigaldatud';

  @override
  String get filterMyApps => 'Minu rakendused';

  @override
  String get clearSelection => 'Tühista valik';

  @override
  String get filterCategory => 'Kategooria';

  @override
  String get rating4PlusStars => '4+ tärni';

  @override
  String get rating3PlusStars => '3+ tärni';

  @override
  String get rating2PlusStars => '2+ tärni';

  @override
  String get rating1PlusStars => '1+ täht';

  @override
  String get filterRating => 'Hinnang';

  @override
  String get filterCapabilities => 'Võimed';

  @override
  String get noNotificationScopesAvailable => 'Teatiste ulatusi pole saadaval';

  @override
  String get popularApps => 'Populaarsed rakendused';

  @override
  String get pleaseProvidePrompt => 'Palun esitage viip';

  @override
  String chatWithAppName(String appName) {
    return 'Vestle rakendusega $appName';
  }

  @override
  String get defaultAiAssistant => 'Vaikimisi AI abiline';

  @override
  String get readyToChat => '✨ Valmis vestluseks!';

  @override
  String get connectionNeeded => '🌐 Vajalik ühendus';

  @override
  String get checkInternetConnection => 'Palun kontrollige oma internetiühendust';

  @override
  String get wasThisHelpful => 'Kas see oli kasulik?';

  @override
  String get thankYouForFeedback => 'Täname tagasiside eest!';

  @override
  String get maxFilesUploadError => 'Saate üles laadida ainult 4 faili korraga';

  @override
  String get attachedFiles => '📎 Lisatud failid';

  @override
  String get takePhoto => 'Tee foto';

  @override
  String get captureWithCamera => 'Jäädvusta kaameraga';

  @override
  String get selectImages => 'Vali pildid';

  @override
  String get chooseFromGallery => 'Vali galeriist';

  @override
  String get selectFile => 'Vali fail';

  @override
  String get chooseAnyFileType => 'Vali mis tahes failitüüp';

  @override
  String get cannotReportOwnMessages => 'Te ei saa oma sõnumeid teatada';

  @override
  String get messageReportedSuccessfully => '✅ Sõnum edukalt teatatud';

  @override
  String get confirmReportMessage => 'Kas teatada sellest sõnumist?';

  @override
  String get selectChatAssistant => 'Vali vestlusabiline';

  @override
  String get enableMoreApps => 'Luba rohkem rakendusi';

  @override
  String get chatCleared => 'Vestlus kustutatud';

  @override
  String get clearChatTitle => 'Kustuta vestlus?';

  @override
  String get confirmClearChat => 'Kas tühjendada see vestlus? Seda ei saa tagasi võtta.';

  @override
  String get copy => 'Kopeeri';

  @override
  String get share => 'Jaga';

  @override
  String get report => 'Teata';

  @override
  String get microphonePermissionRequired => 'Helisalvestuse jaoks on vajalik mikrofoni luba.';

  @override
  String get microphonePermissionDenied =>
      'Mikrofoni luba keelatud. Palun andke luba Süsteemieelistused > Privaatsus ja turvalisus > Mikrofon.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Mikrofoni loa kontrollimine ebaõnnestus: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Heli transkribeerimine ebaõnnestus';

  @override
  String get transcribing => 'Transkribeerimine…';

  @override
  String get discardedConversation => 'Kustutatud vestlus';

  @override
  String get at => 'kell';

  @override
  String get from => 'alates';

  @override
  String get copied => 'Kopeeritud';

  @override
  String get copyLink => 'Kopeeri link';

  @override
  String get hideTranscript => 'Peida transkriptsioon';

  @override
  String get viewTranscript => 'Vaata transkriptsiooni';

  @override
  String get conversationDetails => 'Vestluse üksikasjad';

  @override
  String get transcript => 'Transkriptsioon';

  @override
  String segmentsCount(int count) {
    return '$count segmenti';
  }

  @override
  String get noTranscriptAvailable => 'Transkriptsioon pole saadaval';

  @override
  String get noTranscriptMessage => 'Sellel vestlusel pole transkriptsiooni.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'Vestluse URL-i ei saanud genereerida.';

  @override
  String get failedToGenerateConversationLink => 'Vestluse lingi genereerimine ebaõnnestus';

  @override
  String get failedToGenerateShareLink => 'Jagamislingi genereerimine ebaõnnestus';

  @override
  String get reloadingConversations => 'Vestluste ümberlaadimine…';

  @override
  String get user => 'Kasutaja';

  @override
  String get starred => 'Tärniga';

  @override
  String get date => 'Kuupäev';

  @override
  String get noResultsFound => 'Tulemusi ei leitud';

  @override
  String get tryAdjustingSearchTerms => 'Proovige kohandada otsingusõnu';

  @override
  String get starConversationsToFindQuickly => 'Märkige vestlused tärniga, et neid siit kiiresti leida';

  @override
  String noConversationsOnDate(String date) {
    return 'Vestlusi pole kuupäeval $date';
  }

  @override
  String get trySelectingDifferentDate => 'Proovige valida teine kuupäev';

  @override
  String get conversations => 'Vestlused';

  @override
  String get chat => 'Vestlus';

  @override
  String get actions => 'Toimingud';

  @override
  String get syncAvailable => 'Sünkroonimine saadaval';

  @override
  String get referAFriend => 'Soovita sõbrale';

  @override
  String get help => 'Abi';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Uuenda Omi Pro-le';

  @override
  String get getOmiDevice => 'Hangi Omi seade';

  @override
  String get loadingMemories => 'Mälestuste laadimine…';

  @override
  String get allMemories => 'Kõik mälestused';

  @override
  String get aboutYou => 'Sinu kohta';

  @override
  String get manual => 'Käsitsi';

  @override
  String get loadingYourMemories => 'Teie mälestuste laadimine…';

  @override
  String get createYourFirstMemory => 'Loo alustamiseks oma esimene mälestus';

  @override
  String get tryAdjustingFilter => 'Proovige kohandada otsingut või filtrit';

  @override
  String get whatWouldYouLikeToRemember => 'Mida soovid meeles pidada?';

  @override
  String get category => 'Kategooria';

  @override
  String get public => 'Avalik';

  @override
  String get transcriptEditLimitReached =>
      'Selle transkriptsiooni muudatuste piirarv on täis. Sinu muudatust ei salvestatud.';

  @override
  String get failedToSaveCheckConnection => 'Salvestamine ebaõnnestus. Kontrolli ühendust.';

  @override
  String get createMemory => 'Loo mälestus';

  @override
  String get deleteMemoryConfirmation => 'Kas kustutada see mälestus? Seda ei saa tagasi võtta.';

  @override
  String get makePrivate => 'Tee privaatseks';

  @override
  String get total => 'Kokku';

  @override
  String get makeAllMemoriesPrivate => 'Tee kõik mälestused privaatseks';

  @override
  String get makeAllMemoriesPublic => 'Tee kõik mälestused avalikuks';

  @override
  String get permanentlyRemoveAllMemories => 'Eemalda püsivalt kõik mälestused Omist';

  @override
  String get allMemoriesAreNowPrivate => 'Kõik mälestused on nüüd privaatsed';

  @override
  String get allMemoriesAreNowPublic => 'Kõik mälestused on nüüd avalikud';

  @override
  String get clearOmisMemory => 'Tühjenda Omi mälu';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Kõik mälestused ($count) kustutatakse. Seda ei saa tagasi võtta.';
  }

  @override
  String get omisMemoryCleared => 'Omi mälu sinu kohta on tühjendatud';

  @override
  String get welcomeToOmi => 'Tere tulemast Omi';

  @override
  String get continueWithApple => 'Jätka Apple\'iga';

  @override
  String get continueWithGoogle => 'Jätka Google\'iga';

  @override
  String get byContinuingYouAgree => 'Jätkates nõustute meie ';

  @override
  String get termsOfService => 'Teenusetingimustega';

  @override
  String get and => ' ja ';

  @override
  String get dataAndPrivacy => 'Andmed ja privaatsus';

  @override
  String get secureAuthViaAppleId => 'Turvaline autentimine Apple ID kaudu';

  @override
  String get secureAuthViaGoogleAccount => 'Turvaline autentimine Google\'i konto kaudu';

  @override
  String get whatWeCollect => 'Mida me kogume';

  @override
  String get dataCollectionMessage =>
      'Jätkates salvestatakse teie vestlused, salvestused ja isikuandmed turvaliselt meie serveritesse, et pakkuda AI-põhiseid ülevaateid ja võimaldada kõiki rakenduse funktsioone.';

  @override
  String get dataProtection => 'Andmekaitse';

  @override
  String get yourDataIsProtected => 'Teie andmed on kaitstud ja neid reguleerib meie ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Palun valige oma põhikeel';

  @override
  String get chooseYourLanguage => 'Valige oma keel';

  @override
  String get searchLanguages => 'Otsi keeli';

  @override
  String get selectALanguage => 'Valige keel';

  @override
  String get tryDifferentSearchTerm => 'Proovige teist otsingusõna';

  @override
  String get pleaseEnterYourName => 'Palun sisestage oma nimi';

  @override
  String get nameMustBeAtLeast2Characters => 'Nimi peab olema vähemalt 2 tähemärki';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Öelge meile, kuidas te soovite, et teid pöördutaks. See aitab isikupärastada teie Omi kogemust.';

  @override
  String charactersCount(int count) {
    return '$count tähemärki';
  }

  @override
  String get microphoneAccess => 'Mikrofoni juurdepääs';

  @override
  String get recordAudioConversations => 'Helisalvestiste salvestamine';

  @override
  String get screenRecording => 'Ekraanisalvestus';

  @override
  String get captureSystemAudioFromMeetings => 'Süsteemiheli jäädvustamine koosolekutest';

  @override
  String get screenRecordingDescription =>
      'Omi vajab ekraanisalvestuse luba, et jäädvustada süsteemiheli teie brauseripõhistest koosolekutest.';

  @override
  String get accessibility => 'Juurdepääsetavus';

  @override
  String get detectBrowserBasedMeetings => 'Tuvastage brauseripõhised koosolekud';

  @override
  String get accessibilityDescription =>
      'Omi vajab juurdepääsetavuse luba, et tuvastada, millal te liitute Zoom, Meet või Teams koosolekutega oma brauseris.';

  @override
  String get pleaseWait => 'Palun oodake…';

  @override
  String get joinTheCommunity => 'Liitu kogukonnaga!';

  @override
  String get loadingProfile => 'Profiili laadimine…';

  @override
  String get profileSettings => 'Profiili seaded';

  @override
  String get noEmailSet => 'E-posti ei ole seatud';

  @override
  String get userIdCopiedToClipboard => 'Kasutaja ID kopeeritud';

  @override
  String get yourInformation => 'Teie Andmed';

  @override
  String get setYourName => 'Määra oma nimi';

  @override
  String get changeYourName => 'Muuda oma nime';

  @override
  String get voiceAndPeople => 'Hääl ja Inimesed';

  @override
  String get teachOmiYourVoice => 'Õpeta Omi-le oma häält';

  @override
  String get tellOmiWhoSaidIt => 'Ütle Omi-le, kes seda ütles 🗣️';

  @override
  String get payment => 'Makse';

  @override
  String get addOrChangeYourPaymentMethod => 'Lisa või muuda makseviisi';

  @override
  String get preferences => 'Eelistused';

  @override
  String get helpImproveOmiBySharing => 'Aita Omi-d parandada, jagades anonümiseeritud analüüsandmeid';

  @override
  String get deleteAccount => 'Kustuta Konto';

  @override
  String get deleteYourAccountAndAllData => 'Kustuta oma konto ja kõik andmed';

  @override
  String get clearLogs => 'Kustuta logid';

  @override
  String get debugLogsCleared => 'Silumislogid kustutatud';

  @override
  String get exportConversations => 'Ekspordi vestlused';

  @override
  String get exportAllConversationsToJson => 'Eksportige kõik oma vestlused JSON-faili.';

  @override
  String get conversationsExportStarted => 'Vestluste eksport algas. See võib võtta mõned sekundid, palun oodake.';

  @override
  String get mcpDescription =>
      'Omi ühendamiseks teiste rakendustega, et lugeda, otsida ja hallata oma mälestusi ja vestlusi. Alustamiseks looge võti.';

  @override
  String get apiKeys => 'API võtmed';

  @override
  String errorLabel(String error) {
    return 'Viga: $error';
  }

  @override
  String get noApiKeysFound => 'API võtmeid ei leitud. Alustamiseks looge üks.';

  @override
  String get advancedSettings => 'Täpsemad seaded';

  @override
  String get triggersWhenNewConversationCreated => 'Käivitatakse, kui luuakse uus vestlus.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Käivitatakse, kui saadakse uus transkriptsioon.';

  @override
  String get realtimeAudioBytes => 'Reaalajas helibaidid';

  @override
  String get triggersWhenAudioBytesReceived => 'Käivitatakse, kui saadakse helibaidid.';

  @override
  String get everyXSeconds => 'Iga x sekundi järel';

  @override
  String get triggersWhenDaySummaryGenerated => 'Käivitatakse, kui luuakse päeva kokkuvõte.';

  @override
  String get tryLatestExperimentalFeatures => 'Proovige Omi meeskonna uusimaid eksperimentaalseid funktsioone.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Transkriptsiooni teenuse diagnostika olek';

  @override
  String get enableDetailedDiagnosticMessages => 'Luba üksikasjalikud diagnostikateated transkriptsiooni teenusest';

  @override
  String get autoCreateAndTagNewSpeakers => 'Loo ja märgista uued kõnelejad automaatselt';

  @override
  String get automaticallyCreateNewPerson => 'Loo automaatselt uus inimene, kui transkriptsioonis tuvastatakse nimi.';

  @override
  String get pilotFeatures => 'Pilootfunktsioonid';

  @override
  String get pilotFeaturesDescription => 'Need funktsioonid on testid ja toe pakkumist ei garanteerita.';

  @override
  String get suggestFollowUpQuestion => 'Soovita jätkuküsimust';

  @override
  String get saveSettings => 'Salvesta Seaded';

  @override
  String get syncingDeveloperSettings => 'Arendaja seadete sünkroonimine…';

  @override
  String get summary => 'Kokkuvõte';

  @override
  String get auto => 'Automaatne';

  @override
  String get noSummaryForApp =>
      'Selle rakenduse jaoks pole kokkuvõtet saadaval. Proovi teist rakendust paremate tulemuste saamiseks.';

  @override
  String get tryAnotherApp => 'Proovi teist rakendust';

  @override
  String generatedBy(String appName) {
    return 'Loonud $appName';
  }

  @override
  String get overview => 'Ülevaade';

  @override
  String get otherAppResults => 'Teiste rakenduste tulemused';

  @override
  String get unknownApp => 'Tundmatu rakendus';

  @override
  String get noSummaryAvailable => 'Kokkuvõte pole saadaval';

  @override
  String get conversationNoSummaryYet => 'Sellel vestlusel pole veel kokkuvõtet.';

  @override
  String get chooseSummarizationApp => 'Vali kokkuvõtte rakendus';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName määratud vaikerakenduseks kokkuvõtte jaoks';
  }

  @override
  String get letOmiChooseAutomatically => 'Lase Omil automaatselt parim rakendus valida';

  @override
  String get deleteConversationConfirmation => 'Kas kustutada see vestlus? Seda ei saa tagasi võtta.';

  @override
  String get conversationDeleted => 'Vestlus kustutatud';

  @override
  String get generatingLink => 'Lingi genereerimine…';

  @override
  String get editConversation => 'Muuda vestlust';

  @override
  String get conversationLinkCopiedToClipboard => 'Vestluse link kopeeritud lõikelauale';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Vestluse transkriptsioon kopeeritud lõikelauale';

  @override
  String get editConversationDialogTitle => 'Muuda vestlust';

  @override
  String get changeTheConversationTitle => 'Muuda vestluse pealkirja';

  @override
  String get conversationTitle => 'Vestluse pealkiri';

  @override
  String get enterConversationTitle => 'Sisesta vestluse pealkiri…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Vestluse pealkiri edukalt uuendatud';

  @override
  String get failedToUpdateConversationTitle => 'Vestluse pealkirja uuendamine ebaõnnestus';

  @override
  String get errorUpdatingConversationTitle => 'Viga vestluse pealkirja uuendamisel';

  @override
  String get settingUp => 'Seadistamine…';

  @override
  String get startYourFirstRecording => 'Alustage oma esimest salvestust';

  @override
  String get preparingSystemAudioCapture => 'Süsteemiheli salvestamise ettevalmistamine';

  @override
  String get reconnecting => 'Taasühendamine…';

  @override
  String get recordingActive => 'Salvestamine aktiivne';

  @override
  String get startRecording => 'Alusta salvestamist';

  @override
  String resumingInCountdown(String countdown) {
    return 'Jätkamine ${countdown}s pärast…';
  }

  @override
  String get tapPlayToResume => 'Puudutage esitamist jätkamiseks';

  @override
  String get listeningForAudio => 'Heli kuulamine…';

  @override
  String get preparingAudioCapture => 'Helisalvestuse ettevalmistamine';

  @override
  String get clickToBeginRecording => 'Klõpsake salvestamise alustamiseks';

  @override
  String get translated => 'tõlgitud';

  @override
  String get liveTranscript => 'Reaalajas transkriptsioon';

  @override
  String segmentsSingular(String count) {
    return '$count segment';
  }

  @override
  String segmentsPlural(String count) {
    return '$count segmenti';
  }

  @override
  String get paused => 'Peatatud';

  @override
  String get initializing => 'Algseadistamine…';

  @override
  String get recording => 'Salvestamine';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Mikrofon on vahetatud. Jätkamine ${countdown}s pärast';
  }

  @override
  String get clickPlayToResumeOrStop => 'Klõpsake esitamisel jätkamiseks või stopp lõpetamiseks';

  @override
  String get settingUpSystemAudioCapture => 'Süsteemiheli salvestamise seadistamine';

  @override
  String get clickToBeginRecordingSystemAudio => 'Klõpsake süsteemiheli salvestamise alustamiseks';

  @override
  String get you => 'Sina';

  @override
  String speakerWithId(String speakerId) {
    return 'Kõneleja $speakerId';
  }

  @override
  String get translatedByOmi => 'tõlgitud Omi poolt';

  @override
  String get backToConversations => 'Tagasi vestluste juurde';

  @override
  String get systemAudio => 'Süsteem';

  @override
  String get mic => 'Mikrofon';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Helisisend määratud: $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Viga heliseadme vahetamisel: $error';
  }

  @override
  String get selectAudioInput => 'Valige helisisend';

  @override
  String get loadingDevices => 'Seadmete laadimine…';

  @override
  String get settingsHeader => 'SEADED';

  @override
  String get plansAndBilling => 'Plaanid ja Arveldus';

  @override
  String get calendarIntegration => 'Kalendri Integratsioon';

  @override
  String get dailySummary => 'Päeva kokkuvõte';

  @override
  String get developer => 'Arendaja';

  @override
  String get about => 'Teave';

  @override
  String get selectTime => 'Vali aeg';

  @override
  String get accountGroup => 'Konto';

  @override
  String get signOutQuestion => 'Logi välja?';

  @override
  String get signOutConfirmation =>
      'Vestluste nägemiseks pead uuesti sisse logima. Seotud seade ja rakenduse eelistused jäävad sellesse telefoni.';

  @override
  String get customVocabularyHeader => 'KOHANDATUD SÕNAVARA';

  @override
  String get addWordsDescription => 'Lisage sõnad, mida Omi peaks transkribeerimisel ära tundma.';

  @override
  String get enterWordsHint => 'Sisestage sõnad (komaga eraldatud)';

  @override
  String get dailySummaryHeader => 'PÄEVANE KOKKUVÕTE';

  @override
  String get dailySummaryTitle => 'Päevane Kokkuvõte';

  @override
  String get dailySummaryDescription => 'Saa isikupärastatud kokkuvõte päeva vestlustest teavitusena.';

  @override
  String get deliveryTime => 'Edastamise aeg';

  @override
  String get subscription => 'Tellimus';

  @override
  String get viewPlansAndUsage => 'Vaata Plaane ja Kasutust';

  @override
  String get viewPlansDescription => 'Halda oma tellimust ja vaata kasutusstatistikat';

  @override
  String get addOrChangePaymentMethod => 'Lisa või muuda oma makseviisi';

  @override
  String get displayOptions => 'Kuvamisvalikud';

  @override
  String get showMeetingsInMenuBar => 'Näita kohtumisi menüüribal';

  @override
  String get displayUpcomingMeetingsDescription => 'Kuva tulevasi kohtumisi menüüribal';

  @override
  String get showEventsWithoutParticipants => 'Näita sündmusi ilma osalejateta';

  @override
  String get includePersonalEventsDescription => 'Kaasa isiklikud sündmused ilma osalejateta';

  @override
  String get upcomingMeetings => 'Tulevased kohtumised';

  @override
  String get checkingNext7Days => 'Järgmise 7 päeva kontrollimine';

  @override
  String get shortcuts => 'Kiirklahvid';

  @override
  String get shortcutChangeInstruction => 'Klõpsake kiirklahvil, et seda muuta. Tühistamiseks vajutage Escape.';

  @override
  String get importDataDescription => 'Impordi andmed teistest allikatest';

  @override
  String get exportConversationsDescription => 'Ekspordi vestlused JSON-vormingus';

  @override
  String get exportingConversations => 'Vestluste eksportimine…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Kustutada teadmiste graafik?';

  @override
  String get connectOmiWithAI => 'Ühenda Omi AI-assistentidega';

  @override
  String get noAPIKeys => 'API võtmed puuduvad. Looge üks alustamiseks.';

  @override
  String get autoCreateWhenDetected => 'Loo automaatselt, kui nimi tuvastatakse';

  @override
  String get trackPersonalGoals => 'Jälgi isiklikke eesmärke avalehel';

  @override
  String get endpointURL => 'Lõpp-punkti URL';

  @override
  String get links => 'Lingid';

  @override
  String get discordMemberCount => 'Üle 8000 liikme Discordis';

  @override
  String get userInformation => 'Kasutajateave';

  @override
  String get capabilities => 'Võimalused';

  @override
  String get previewScreenshots => 'Ekraanipiltide eelvaade';

  @override
  String get holdOnPreparingForm => 'Oota, valmistame vormi teile ette';

  @override
  String get bySubmittingYouAgreeToOmi => 'Esitades nõustute Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Tingimused ja Privaatsuspoliitika';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'Aitab diagnoosida probleeme. Kustutatakse automaatselt 3 päeva pärast.';

  @override
  String get manageYourApp => 'Halda oma rakendust';

  @override
  String get updatingYourApp => 'Rakenduse värskendamine';

  @override
  String get fetchingYourAppDetails => 'Rakenduse üksikasjade hankimine';

  @override
  String get updateAppQuestion => 'Värskenda rakendust?';

  @override
  String get updateAppConfirmation => 'Muudatused jõustuvad pärast meie meeskonna ülevaatust.';

  @override
  String get updateApp => 'Värskenda rakendust';

  @override
  String get createAndSubmitNewApp => 'Loo ja esita uus rakendus';

  @override
  String appsCount(String count) {
    return 'Rakendused ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Privaatsed rakendused ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Avalikud rakendused ($count)';
  }

  @override
  String get no => 'Ei';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Tellimus tühistatud edukalt. See jääb aktiivseks kuni praeguse arveldusperioodi lõpuni.';

  @override
  String get failedToCancelSubscription => 'Tellimuse tühistamine ebaõnnestus. Palun proovi uuesti.';

  @override
  String get invalidPaymentUrl => 'Vigane makse URL';

  @override
  String get permissionsAndTriggers => 'Load ja päästikud';

  @override
  String get chatFeatures => 'Vestluse funktsioonid';

  @override
  String get uninstall => 'Desinstalli';

  @override
  String get installs => 'PAIGALDUSED';

  @override
  String get priceLabel => 'HIND';

  @override
  String get updatedLabel => 'UUENDATUD';

  @override
  String get createdLabel => 'LOODUD';

  @override
  String get featuredLabel => 'ESILETÕSTETUD';

  @override
  String get cancelSubscriptionQuestion => 'Tühista tellimus?';

  @override
  String get cancelSubscriptionConfirmation => 'Teil on juurdepääs praeguse arveldusperioodi lõpuni.';

  @override
  String get cancelSubscriptionButton => 'Tühista tellimus';

  @override
  String get cancelling => 'Tühistamine…';

  @override
  String get betaTesterMessage =>
      'Olete selle rakenduse beetatestija. See ei ole veel avalik. See muutub avalikuks pärast heakskiitu.';

  @override
  String get appUnderReviewMessage =>
      'Teie rakendus on läbivaatamisel ja nähtav ainult teile. See muutub avalikuks pärast heakskiitu.';

  @override
  String get appRejectedMessage =>
      'Teie rakendus lükati tagasi. Palun uuendage andmeid ja esitage uuesti läbivaatamiseks.';

  @override
  String get invalidIntegrationUrl => 'Vigane integratsiooni URL';

  @override
  String get tapToComplete => 'Puuduta lõpetamiseks';

  @override
  String get invalidSetupInstructionsUrl => 'Vigane seadistusjuhiste URL';

  @override
  String get pushToTalk => 'Vajuta rääkimiseks';

  @override
  String get summaryPrompt => 'Kokkuvõtte viip';

  @override
  String get pleaseSelectARating => 'Palun valige hinnang';

  @override
  String get reviewAddedSuccessfully => 'Arvustus edukalt lisatud 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Arvustus edukalt uuendatud 🚀';

  @override
  String get failedToSubmitReview => 'Arvustuse esitamine ebaõnnestus. Palun proovi uuesti.';

  @override
  String get addYourReview => 'Lisa oma arvustus';

  @override
  String get editYourReview => 'Muuda oma arvustust';

  @override
  String get writeAReviewOptional => 'Kirjuta arvustus (valikuline)';

  @override
  String get submitReview => 'Esita arvustus';

  @override
  String get updateReview => 'Uuenda arvustust';

  @override
  String get yourReview => 'Teie arvustus';

  @override
  String get anonymousUser => 'Anonüümne kasutaja';

  @override
  String get issueActivatingApp => 'Selle rakenduse aktiveerimisel tekkis probleem. Palun proovi uuesti.';

  @override
  String get dataAccessNoticeDescription =>
      'See rakendus pääseb ligi teie andmetele. Omi AI ei vastuta selle eest, kuidas teie andmeid kasutatakse.';

  @override
  String get copyUrl => 'Kopeeri URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Esm';

  @override
  String get weekdayTue => 'Tei';

  @override
  String get weekdayWed => 'Kol';

  @override
  String get weekdayThu => 'Nel';

  @override
  String get weekdayFri => 'Ree';

  @override
  String get weekdaySat => 'Lau';

  @override
  String get weekdaySun => 'Püh';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return '$serviceName integratsioon tuleb peagi';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Juba eksporditud $platform';
  }

  @override
  String get anotherPlatform => 'teise platvormiga';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Palun autentimige $serviceName kaudu Seaded > Ülesannete integratsioonid';
  }

  @override
  String addingToService(String serviceName) {
    return 'Lisamine $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Lisatud $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Lisamine $serviceName ebaõnnestus';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Apple Reminders luba keelatud';

  @override
  String failedToCreateApiKey(String error) {
    return 'Teenusepakkuja API võtme loomine ebaõnnestus: $error';
  }

  @override
  String get createAKey => 'Loo võti';

  @override
  String get apiKeyRevokedSuccessfully => 'API võti tühistatud edukalt';

  @override
  String failedToRevokeApiKey(String error) {
    return 'API võtme tühistamine ebaõnnestus: $error';
  }

  @override
  String get omiApiKeys => 'Omi API võtmed';

  @override
  String get apiKeysDescription =>
      'API võtmeid kasutatakse autentimiseks, kui teie rakendus suhtleb Omi serveriga. Need võimaldavad teie rakendusel luua mälestusi ja turvaliselt juurde pääseda teistele Omi teenustele.';

  @override
  String get aboutOmiApiKeys => 'Omi API võtmete kohta';

  @override
  String get yourNewKey => 'Teie uus võti:';

  @override
  String get copyToClipboard => 'Kopeeri lõikelauale';

  @override
  String get pleaseCopyKeyNow => 'Palun kopeerige see nüüd ja kirjutage kuhugi turvalisesse kohta. ';

  @override
  String get willNotSeeAgain => 'Te ei saa seda enam näha.';

  @override
  String get revokeKey => 'Tühista võti';

  @override
  String get revokeApiKeyQuestion => 'Tühistada API võti?';

  @override
  String get revokeApiKeyWarning =>
      'Seda võtit kasutavad rakendused kaotavad API-juurdepääsu. Seda ei saa tagasi võtta.';

  @override
  String get revoke => 'Tühista';

  @override
  String get whatWouldYouLikeToCreate => 'Mida soovite luua?';

  @override
  String get createAnApp => 'Loo rakendus';

  @override
  String get itemApp => 'Rakendus';

  @override
  String keepItemPublic(String item) {
    return 'Hoia $item avalik';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Muuta $item avalikuks?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Muuta $item privaatseks?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Kui muudate $item avalikuks, saavad kõik seda kasutada';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Kui muudate $item nüüd privaatseks, lakkab see töötamast kõigil ja on nähtav ainult teile';
  }

  @override
  String get manageApp => 'Halda rakendust';

  @override
  String deleteItemTitle(String item) {
    return 'Kustuta $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Kustuta $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item kustutatakse. Seda ei saa tagasi võtta.';
  }

  @override
  String get revokeKeyQuestion => 'Tühista võti?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Kõik, mis kasutab võtit \"$keyName\", kaotab juurdepääsu. Seda ei saa tagasi võtta.';
  }

  @override
  String get createNewKey => 'Loo uus võti';

  @override
  String get keyNameHint => 'nt Claude Desktop';

  @override
  String get pleaseEnterAName => 'Palun sisestage nimi.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Võtme loomine ebaõnnestus: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Võtme loomine ebaõnnestus. Palun proovige uuesti.';

  @override
  String get keyCreated => 'Võti loodud';

  @override
  String get keyCreatedMessage => 'Teie uus võti on loodud. Palun kopeerige see nüüd. Te ei näe seda enam.';

  @override
  String get keyWord => 'Võti';

  @override
  String get externalAppAccess => 'Väliste rakenduste juurdepääs';

  @override
  String get externalAppAccessDescription =>
      'Järgmistel installitud rakendustel on välised integratsioonid ja need saavad juurdepääsu teie andmetele, nagu vestlused ja mälestused.';

  @override
  String get noExternalAppsHaveAccess => 'Ühelgi välisel rakendusel pole juurdepääsu teie andmetele.';

  @override
  String get maximumSecurityE2ee => 'Maksimaalne turvalisus (E2EE)';

  @override
  String get importantTradeoffs => 'Olulised kompromissid:';

  @override
  String get e2eeTradeoff1 => '• Mõned funktsioonid, nagu väliste rakenduste integratsioonid, võivad olla keelatud.';

  @override
  String get e2eeTradeoff2 => '• Kui kaotate oma parooli, ei saa teie andmeid taastada.';

  @override
  String get featureComingSoon => 'See funktsioon on peagi tulemas!';

  @override
  String get migrationInProgressMessage => 'Migreerimine käimas. Te ei saa kaitsetaset muuta enne selle lõpetamist.';

  @override
  String get migrationFailed => 'Migreerimine ebaõnnestus';

  @override
  String migratingFromTo(String source, String target) {
    return 'Migreerimine $source kaudu $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total objekti';
  }

  @override
  String get secureEncryption => 'Turvaline krüpteerimine';

  @override
  String get endToEndEncryption => 'Otsast otsani krüpteerimine';

  @override
  String get dataAlwaysEncrypted => 'Olenemata tasemest on teie andmed alati krüpteeritud puhkeolekus ja edastamisel.';

  @override
  String get readOnlyScope => 'Ainult lugemine';

  @override
  String get fullAccessScope => 'Täielik juurdepääs';

  @override
  String get readScope => 'Lugemine';

  @override
  String get writeScope => 'Kirjutamine';

  @override
  String get apiKeyCreated => 'API võti loodud!';

  @override
  String get saveKeyWarning => 'Salvesta see võti kohe! Sa ei näe seda enam kunagi.';

  @override
  String get yourApiKey => 'TEIE API VÕTI';

  @override
  String get tapToCopy => 'Puudutage kopeerimiseks';

  @override
  String get copyKey => 'Kopeeri võti';

  @override
  String get createApiKey => 'Loo API võti';

  @override
  String get accessDataProgrammatically => 'Pääsete oma andmetele programmiliselt juurde';

  @override
  String get keyNameLabel => 'VÕTME NIMI';

  @override
  String get keyNamePlaceholder => 'nt. Minu rakenduse integratsioon';

  @override
  String get permissionsLabel => 'ÕIGUSED';

  @override
  String get permissionsInfoNote =>
      'R = Lugemine, W = Kirjutamine. Vaikimisi ainult lugemine, kui midagi pole valitud.';

  @override
  String get developerApi => 'Arendaja API';

  @override
  String get createAKeyToGetStarted => 'Alustamiseks loo võti';

  @override
  String errorWithMessage(String error) {
    return 'Viga: $error';
  }

  @override
  String get omiTraining => 'Omi Koolitus';

  @override
  String get trainingDataProgram => 'Treeningandmete programm';

  @override
  String get getOmiUnlimitedFree => 'Saage Omi Pro tasuta, panustades oma andmetega AI mudelite treenimisse.';

  @override
  String get trainingDataBullets =>
      '• Sinu andmed aitavad parandada AI mudeleid\n• Jagatakse ainult mittetundlikke andmeid';

  @override
  String get learnMoreAtOmiTraining => 'Lisateave omi.me/training';

  @override
  String get agreeToContributeData => 'Ma mõistan ja nõustun panustama oma andmetega AI treenimisse';

  @override
  String get submitRequest => 'Esita taotlus';

  @override
  String get thankYouRequestUnderReview => 'Aitäh! Teie taotlus on läbivaatamisel. Teavitame teid pärast kinnitamist.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Teie plaan jääb aktiivseks kuni $date. Pärast seda kaotate juurdepääsu piiramatutele funktsioonidele.';
  }

  @override
  String get confirmCancellation => 'Kinnita tühistamine';

  @override
  String get keepMyPlan => 'Säilita minu plaan';

  @override
  String get subscriptionSetToCancel => 'Teie tellimus on seatud tühistuma perioodi lõpus.';

  @override
  String get switchedToOnDevice => 'Lülitatud seadme transkriptsioonile';

  @override
  String get couldNotSwitchToFreePlan => 'Tasuta plaanile lülitumine ebaõnnestus. Palun proovi uuesti.';

  @override
  String get couldNotLoadPlans => 'Saadaolevaid plaane ei õnnestunud laadida. Palun proovi uuesti.';

  @override
  String get selectedPlanNotAvailable => 'Valitud plaan pole saadaval. Palun proovi uuesti.';

  @override
  String get upgradeToAnnualPlan => 'Täienda aastasele plaanile';

  @override
  String get importantBillingInfo => 'Oluline arvelduse teave:';

  @override
  String get monthlyPlanContinues => 'Teie praegune kuuplaan jätkub kuni arveldusperioodi lõpuni';

  @override
  String get paymentMethodCharged => 'Teie olemasolev makseviis debiteeritakse automaatselt, kui teie kuuplaan lõpeb';

  @override
  String get annualSubscriptionStarts => 'Teie 12-kuuline aastatellimus algab automaatselt pärast makse tegemist';

  @override
  String get thirteenMonthsCoverage => 'Saate kokku 13 kuud katvust (praegune kuu + 12 kuud aastas)';

  @override
  String get confirmUpgrade => 'Kinnita täiendus';

  @override
  String get confirmPlanChange => 'Kinnita plaani muutmine';

  @override
  String get confirmAndProceed => 'Kinnita ja jätka';

  @override
  String get upgradeScheduled => 'Täiendus planeeritud';

  @override
  String get changePlan => 'Muuda plaani';

  @override
  String get upgradeAlreadyScheduled => 'Teie täiendus aastasele plaanile on juba planeeritud';

  @override
  String get youAreOnUnlimitedPlan => 'Olete Piiramatul plaanil.';

  @override
  String planEndedOn(String date) {
    return 'Teie plaan lõppes $date.\nTellige uuesti kohe - teilt võetakse kohe tasu uue arveldusperioodi eest.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Teie $plan pakett lõpeb $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Tellige uuesti kohe, et säilitada oma eelised - tasu ei võeta kuni $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Teie plaan on seatud tühistuma $date.\nTellige uuesti kohe, et säilitada oma eelised - tasu ei võeta kuni $date.';
  }

  @override
  String get annualPlanStartsAutomatically => 'Teie aastane plaan algab automaatselt, kui teie kuuplaan lõpeb.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Teie $plan pakett uueneb $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Teie plaan uueneb $date.';
  }

  @override
  String get unlimitedConversations => 'Piiramatult vestlusi';

  @override
  String get askOmiAnything => 'Küsige Omilt kõike oma elu kohta';

  @override
  String get unlockOmiInfiniteMemory => 'Piiramatult mälestusi';

  @override
  String get youreOnAnnualPlan => 'Olete aastasel plaanil';

  @override
  String get alreadyBestValuePlan => 'Teil on juba parima väärtusega plaan. Muudatusi pole vaja.';

  @override
  String get unableToLoadPlans => 'Plaanide laadimine ebaõnnestus';

  @override
  String get checkConnectionTryAgain => 'Kontrolli ühendust ja proovi uuesti.';

  @override
  String get useFreePlan => 'Kasuta tasuta plaani';

  @override
  String get continueText => 'Jätka';

  @override
  String get checkoutExistingSubscription =>
      'Sul on juba tellimus. Halda oma praegust tellimust uue alustamise asemel.';

  @override
  String get resubscribeFirstToChangePlans => 'Paketi muutmiseks tellige esmalt uuesti.';

  @override
  String get resubscribe => 'Telli uuesti';

  @override
  String get couldNotOpenPaymentSettings => 'Makseseadeid ei saanud avada. Palun proovi uuesti.';

  @override
  String get managePaymentMethod => 'Halda makseviisi';

  @override
  String get cancelSubscription => 'Tühista tellimus';

  @override
  String endsOnDate(String date) {
    return 'Lõpeb $date';
  }

  @override
  String get active => 'Aktiivne';

  @override
  String get freePlan => 'Tasuta plaan';

  @override
  String get configure => 'Seadista';

  @override
  String get privacyInformation => 'Privaatsusinfo';

  @override
  String get yourPrivacyMattersToUs => 'Teie privaatsus on meile oluline';

  @override
  String get whatWeTrack => 'Mida jälgime';

  @override
  String get anonymityAndPrivacy => 'Anonüümsus ja privaatsus';

  @override
  String get optInAndOptOutOptions => 'Nõustumise ja keeldumise valikud';

  @override
  String get ourCommitment => 'Meie kohustus';

  @override
  String get password => 'Parool';

  @override
  String get saveCredentials => 'Salvesta mandaadid';

  @override
  String get clearCredentials => 'Kustuta mandaadid';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Kokkuvõte loodud kuupäevaks $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Kokkuvõtte loomine ebaõnnestus. Veenduge, et teil on selle päeva vestlusi.';

  @override
  String get summaryNotFound => 'Kokkuvõtet ei leitud';

  @override
  String get yourDaysJourney => 'Teie päeva teekond';

  @override
  String get highlights => 'Esiletõstetud';

  @override
  String get unresolvedQuestions => 'Lahendamata küsimused';

  @override
  String get decisions => 'Otsused';

  @override
  String get learnings => 'Õpitu';

  @override
  String get autoDeletesAfterThreeDays => 'Kustutatakse automaatselt 3 päeva pärast.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Teadmusgraaf edukalt kustutatud';

  @override
  String get exportStartedMayTakeFewSeconds => 'Eksport alustatud. See võib võtta mõne sekundi…';

  @override
  String get configureDailySummaryDigest => 'Seadista oma igapäevane ülesannete kokkuvõte';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Juurdepääs: $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'käivitab $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription ja on $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'On $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Konkreetset andmetele juurdepääsu pole seadistatud.';

  @override
  String get minutes => 'minutit';

  @override
  String get omiHas => 'Omil on:';

  @override
  String get premiumMinutesUsed => 'Premium minutid kasutatud.';

  @override
  String get setupOnDevice => 'Seadista seadmes';

  @override
  String get forUnlimitedFreeTranscription => 'piiramatuks tasuta transkriptsiooniks.';

  @override
  String premiumMinsLeft(int count) {
    return '$count premium minutit jäänud.';
  }

  @override
  String get alwaysAvailable => 'alati saadaval.';

  @override
  String get importHistory => 'Importimise ajalugu';

  @override
  String get noImportsYet => 'Importe pole veel';

  @override
  String get selectZipFileToImport => 'Vali importimiseks .zip fail!';

  @override
  String get otherDevicesComingSoon => 'Teised seadmed tulekul';

  @override
  String get deleteAllLimitlessConversations => 'Kustuta kõik Limitless vestlused?';

  @override
  String get deleteAllLimitlessWarning =>
      'Kõik Limitlessist imporditud vestlused kustutatakse. Seda ei saa tagasi võtta.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Kustutatud $count Limitless vestlust';
  }

  @override
  String get failedToDeleteConversations => 'Vestluste kustutamine ebaõnnestus';

  @override
  String get deleteImportedData => 'Kustuta imporditud andmed';

  @override
  String get statusPending => 'Ootel';

  @override
  String get statusProcessing => 'Töötlemine';

  @override
  String get statusCompleted => 'Lõpetatud';

  @override
  String get statusFailed => 'Ebaõnnestunud';

  @override
  String nConversations(int count) {
    return '$count vestlust';
  }

  @override
  String get pleaseEnterName => 'Palun sisesta nimi';

  @override
  String get nameMustBeBetweenCharacters => 'Nimi peab olema 2 kuni 40 tähemärki';

  @override
  String get deleteSampleQuestion => 'Kustuta näidis?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Isiku $name häälenäidis eemaldatakse. Seda ei saa tagasi võtta.';
  }

  @override
  String get confirmDeletion => 'Kinnita kustutamine';

  @override
  String deletePersonConfirmation(String name) {
    return 'See eemaldab isiku $name häälenäidised ja seda ei saa tagasi võtta. Tema read varasemates vestlustes muutuvad nimetuteks kõnelejateks.';
  }

  @override
  String get howItWorksTitle => 'Kuidas see töötab?';

  @override
  String get tapToDelete => 'Puuduta kustutamiseks';

  @override
  String get newTag => 'UUS';

  @override
  String get needHelpChatWithUs => 'Vajad abi? Vestle meiega';

  @override
  String get localStorageEnabled => 'Kohalik salvestus lubatud';

  @override
  String get localStorageDisabled => 'Kohalik salvestus keelatud';

  @override
  String failedToUpdateSettings(String error) {
    return 'Seadete värskendamine ebaõnnestus: $error';
  }

  @override
  String get privacyNotice => 'Privaatsusteade';

  @override
  String get recordingsMayCaptureOthers =>
      'Salvestised võivad jäädvustada teiste inimeste hääli. Enne lubamist veenduge, et teil on kõigi osalejate nõusolek.';

  @override
  String get enable => 'Luba';

  @override
  String get storeAudioOnPhone => 'Hoia heli telefonis';

  @override
  String get on => 'On';

  @override
  String get storeAudioDescription =>
      'Hiljutised vestlused esitatakse kohe telefonist. Omi säilitab viimase 7 päeva heli kuni 2 GB ulatuses ja hoiab alati alles heli, mida pole veel üles laaditud. Kõige säilitamiseks vali „Alati“.';

  @override
  String get cloudStorageEnabled => 'Pilvesalvestus lubatud';

  @override
  String get cloudStorageDisabled => 'Pilvesalvestus keelatud';

  @override
  String get enableCloudStorage => 'Luba pilvesalvestus';

  @override
  String get storeAudioOnCloud => 'Salvesta heli pilve';

  @override
  String get cloudStorageDialogMessage =>
      'Teie reaalajas salvestised salvestatakse privaatsesse pilvesalvestusse, kui räägite.';

  @override
  String get storeAudioCloudDescription => 'Laeb salvestised üles, kui räägid, et saaksid neid hiljem taasesitada.';

  @override
  String get downloadingFirmware => 'Püsivara allalaadimine';

  @override
  String get installingFirmware => 'Püsivara paigaldamine';

  @override
  String get firmwareUpdateWarning =>
      'Ärge sulgege rakendust ega lülitage seadet välja. See võib teie seadet kahjustada.';

  @override
  String get firmwareUpdated => 'Püsivara uuendatud';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Palun taaskäivitage $deviceName värskenduse lõpuleviimiseks.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Teie seade on ajakohane';

  @override
  String get currentVersion => 'Praegune versioon';

  @override
  String get latestVersion => 'Uusim versioon';

  @override
  String get whatsNew => 'Mis on uut';

  @override
  String get installUpdate => 'Installi värskendus';

  @override
  String get updateNow => 'Värskenda kohe';

  @override
  String get updateGuide => 'Värskendamise juhend';

  @override
  String get checkingForUpdates => 'Värskenduste otsimine';

  @override
  String get checkingFirmwareVersion => 'Püsivara versiooni kontrollimine…';

  @override
  String get firmwareUpdate => 'Püsivara värskendus';

  @override
  String get payments => 'Maksed';

  @override
  String get connectPaymentMethodInfo =>
      'Ühendage allpool maksemeetod, et alustada oma rakenduste eest maksete saamist.';

  @override
  String get selectedPaymentMethod => 'Valitud maksemeetod';

  @override
  String get availablePaymentMethods => 'Saadaolevad maksemeetodid';

  @override
  String get activeStatus => 'Aktiivne';

  @override
  String get connectedStatus => 'Ühendatud';

  @override
  String get notConnectedStatus => 'Pole ühendatud';

  @override
  String get setActive => 'Määra aktiivseks';

  @override
  String get getPaidThroughStripe => 'Saate oma rakenduste müügi eest tasu Stripe\'i kaudu';

  @override
  String get monthlyPayouts => 'Igakuised väljamaksed';

  @override
  String get monthlyPayoutsDescription => 'Saate igakuiseid makseid otse oma kontole, kui jõuate 10 \$ teenimiseni';

  @override
  String get secureAndReliable => 'Turvaline ja usaldusväärne';

  @override
  String get stripeSecureDescription => 'Stripe tagab teie rakenduse tulude turvalised ja õigeaegsed ülekanded';

  @override
  String get selectYourCountry => 'Valige oma riik';

  @override
  String get countrySelectionPermanent => 'Teie riigivalik on püsiv ja seda ei saa hiljem muuta.';

  @override
  String get byClickingConnectNow => 'Klõpsates \"Ühenda kohe\" nõustute';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe ühendatud konto leping';

  @override
  String get errorConnectingToStripe => 'Viga Stripe\'iga ühendamisel! Palun proovige hiljem uuesti.';

  @override
  String get connectingYourStripeAccount => 'Teie Stripe konto ühendamine';

  @override
  String get stripeOnboardingInstructions =>
      'Palun viige Stripe\'i registreerimisprotsess lõpule oma brauseris. See leht värskendatakse automaatselt pärast lõpetamist.';

  @override
  String get failedTryAgain => 'Ebaõnnestus? Proovi uuesti';

  @override
  String get illDoItLater => 'Teen seda hiljem';

  @override
  String get successfullyConnected => 'Edukalt ühendatud!';

  @override
  String get stripeReadyForPayments =>
      'Teie Stripe konto on nüüd valmis makseid vastu võtma. Saate kohe alustada oma rakenduste müügist teenimist.';

  @override
  String get updateStripeDetails => 'Värskenda Stripe andmeid';

  @override
  String get errorUpdatingStripeDetails => 'Viga Stripe andmete värskendamisel! Palun proovige hiljem uuesti.';

  @override
  String get updatePayPal => 'Värskenda PayPal';

  @override
  String get setUpPayPal => 'Seadista PayPal';

  @override
  String get updatePayPalAccountDetails => 'Värskendage oma PayPali konto andmeid';

  @override
  String get connectPayPalToReceivePayments =>
      'Ühendage oma PayPali konto, et alustada oma rakenduste eest maksete saamist';

  @override
  String get paypalEmail => 'PayPali e-post';

  @override
  String get paypalMeLink => 'PayPal.me link';

  @override
  String get stripeRecommendation =>
      'Kui Stripe on teie riigis saadaval, soovitame tungivalt seda kasutada kiiremate ja lihtsamate väljamaksete jaoks.';

  @override
  String get updatePayPalDetails => 'Värskenda PayPali andmeid';

  @override
  String get savePayPalDetails => 'Salvesta PayPali andmed';

  @override
  String get pleaseEnterPayPalEmail => 'Palun sisestage oma PayPali e-post';

  @override
  String get pleaseEnterPayPalMeLink => 'Palun sisestage oma PayPal.me link';

  @override
  String get doNotIncludeHttpInLink => 'Ärge lisage lingile http, https ega www';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Palun sisestage kehtiv PayPal.me link';

  @override
  String get pleaseEnterValidEmail => 'Palun sisestage kehtiv e-posti aadress';

  @override
  String get syncingYourRecordings => 'Sinu salvestuste sünkroonimine';

  @override
  String get syncYourRecordings => 'Sünkrooni oma salvestused';

  @override
  String get syncNow => 'Sünkrooni kohe';

  @override
  String get error => 'Viga';

  @override
  String get speechSamples => 'Kõnenäidised';

  @override
  String additionalSampleIndex(String index) {
    return 'Lisanäidis $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Kestus: $seconds sekundit';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Lisakõnenäidis eemaldatud';

  @override
  String get consentDataMessage =>
      'Jätkates salvestatakse teie vestlused, salvestised ja isikuandmed turvaliselt meie serverites. Teie helisalvestisi ja transkriptsioone töötlevad kolmandate osapoolte AI-teenused (sealhulgas Deepgram transkriptsiooni ja OpenAI analüüsi jaoks), et pakkuda teile AI-põhiseid ülevaateid ja võimaldada kõiki rakenduse funktsioone.';

  @override
  String get tasksEmptyStateMessage => 'Ülesande loomiseks alusta vestlust.';

  @override
  String get clearChatAction => 'Tühjenda vestlus';

  @override
  String get enableApps => 'Luba rakendused';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'näita rohkem ↓';

  @override
  String get showLess => 'näita vähem ↑';

  @override
  String get loadingYourRecording => 'Salvestuse laadimine…';

  @override
  String get photoDiscardedMessage => 'See foto kõrvaldati, kuna see polnud oluline.';

  @override
  String get analyzing => 'Analüüsimine…';

  @override
  String get searchCountries => 'Otsi riike...';

  @override
  String get checkingAppleWatch => 'Apple Watchi kontrollimine…';

  @override
  String get installOmiOnAppleWatch => 'Installige Omi oma\nApple Watchi';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Apple Watchi kasutamiseks Omiga peate esmalt installima Omi rakenduse oma kellale.';

  @override
  String get openOmiOnAppleWatch => 'Avage Omi oma\nApple Watchis';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Omi rakendus on teie Apple Watchile installitud. Avage see ja puudutage käivitamiseks Start.';

  @override
  String get openWatchApp => 'Ava Watchi rakendus';

  @override
  String get iveInstalledAndOpenedTheApp => 'Olen rakenduse installinud ja avanud';

  @override
  String get unableToOpenWatchApp =>
      'Avage oma iPhone\'is rakendus Watch. Leidke Omi jaotisest Saadaolevad rakendused ja puudutage Installi.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch ühendatud!';

  @override
  String get appleWatchNotReachable => 'Teie Apple Watchiga ei saanud ühendust. Avage Omi kellal ja proovige uuesti.';

  @override
  String errorCheckingConnection(String error) {
    return 'Ühenduse kontrollimisel ilmnes viga: $error';
  }

  @override
  String get muted => 'Vaigistatud';

  @override
  String get processNow => 'Töötle kohe';

  @override
  String get finishedConversation => 'Vestlus lõppenud?';

  @override
  String get stopRecordingConfirmation => 'Kas lõpetada salvestamine ja teha vestlusest kohe kokkuvõte?';

  @override
  String get conversationEndsManually => 'Vestlus lõpeb ainult käsitsi.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Vestlus võetakse kokku pärast $minutes minut$suffix vaikust.';
  }

  @override
  String get dontAskAgain => 'Ära küsi uuesti';

  @override
  String get waitingForTranscriptOrPhotos => 'Ootan transkriptsiooni või fotosid…';

  @override
  String get noSummaryYet => 'Kokkuvõtet veel pole';

  @override
  String hints(String text) {
    return 'Vihjed: $text';
  }

  @override
  String get testConversationPrompt => 'Testi vestluse viipa';

  @override
  String get prompt => 'Viip';

  @override
  String get result => 'Tulemus:';

  @override
  String get compareTranscripts => 'Võrdle transkriptsioone';

  @override
  String get notHelpful => 'Ei olnud kasulik';

  @override
  String get exportTasksWithOneTap => 'Ekspordi ülesanded ühe puudutusega!';

  @override
  String get inProgress => 'Töötlemisel';

  @override
  String get photos => 'Fotod';

  @override
  String get rawData => 'Töötlemata andmed';

  @override
  String get content => 'Sisu';

  @override
  String get noSummary => 'Kokkuvõte puudub';

  @override
  String get updateOmiFirmware => 'Värskenda Omi püsivara';

  @override
  String get anErrorOccurredTryAgain => 'Tekkis viga. Palun proovige uuesti.';

  @override
  String get welcomeBackSimple => 'Tere tulemast tagasi';

  @override
  String get addVocabularyDescription => 'Lisage sõnad, mida Omi peaks transkriptsiooni ajal ära tundma.';

  @override
  String get enterWordsCommaSeparated => 'Sisestage sõnad (komadega eraldatud)';

  @override
  String get whenToReceiveDailySummary => 'Millal saada oma igapäevane kokkuvõte';

  @override
  String get checkingNextSevenDays => 'Kontrollitakse järgmist 7 päeva';

  @override
  String failedToDeleteError(String error) {
    return 'Kustutamine ebaõnnestus: $error';
  }

  @override
  String get developerApiKeys => 'Arendaja API võtmed';

  @override
  String get noApiKeysCreateOne => 'API võtmeid pole. Looge üks alustamiseks.';

  @override
  String get commandRequired => '⌘ on nõutav';

  @override
  String get spaceKey => 'Tühik';

  @override
  String loadMoreRemaining(String count) {
    return 'Laadi rohkem ($count järel)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Top $percentile% kasutaja';
  }

  @override
  String get wrappedMinutes => 'minutit';

  @override
  String get wrappedConversations => 'vestlust';

  @override
  String get wrappedDaysActive => 'aktiivset päeva';

  @override
  String get wrappedYouTalkedAbout => 'Sa rääkisid';

  @override
  String get wrappedActionItems => 'Ülesanded';

  @override
  String get wrappedTasksCreated => 'loodud ülesannet';

  @override
  String get wrappedCompleted => 'lõpetatud';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% lõpetamismäär';
  }

  @override
  String get wrappedYourTopDays => 'Sinu parimad päevad';

  @override
  String get wrappedBestMoments => 'Parimad hetked';

  @override
  String get wrappedMyBuddies => 'Minu sõbrad';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Ei suutnud lõpetada rääkimist';

  @override
  String get wrappedShow => 'SARI';

  @override
  String get wrappedMovie => 'FILM';

  @override
  String get wrappedBook => 'RAAMAT';

  @override
  String get wrappedCelebrity => 'KUULSUS';

  @override
  String get wrappedFood => 'TOIT';

  @override
  String get wrappedMovieRecs => 'Filmisoovitused sõpradele';

  @override
  String get wrappedBiggest => 'Suurim';

  @override
  String get wrappedStruggle => 'Väljakutse';

  @override
  String get wrappedButYouPushedThrough => 'Aga sa said hakkama 💪';

  @override
  String get wrappedWin => 'Võit';

  @override
  String get wrappedYouDidIt => 'Sa tegid seda! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 fraasi';

  @override
  String get wrappedMins => 'min';

  @override
  String get wrappedConvos => 'vestlust';

  @override
  String get wrappedDays => 'päeva';

  @override
  String get wrappedMyBuddiesLabel => 'MINU SÕBRAD';

  @override
  String get wrappedObsessionsLabel => 'KINNISIDEED';

  @override
  String get wrappedStruggleLabel => 'VÄLJAKUTSE';

  @override
  String get wrappedWinLabel => 'VÕIT';

  @override
  String get wrappedTopPhrasesLabel => 'TOP FRAASID';

  @override
  String get wrappedLetsHitRewind => 'Kerime tagasi sinu';

  @override
  String get wrappedGenerateMyWrapped => 'Genereeri minu Wrapped';

  @override
  String get wrappedProcessingDefault => 'Töötlemine…';

  @override
  String get wrappedCreatingYourStory => 'Loome sinu\n2025 aasta lugu…';

  @override
  String get wrappedSomethingWentWrong => 'Midagi läks\nvalesti';

  @override
  String get wrappedAnErrorOccurred => 'Tekkis viga';

  @override
  String get wrappedTryAgain => 'Proovi uuesti';

  @override
  String get wrappedNoDataAvailable => 'Andmed pole saadaval';

  @override
  String get wrappedOmiLifeRecap => 'Omi elu kokkuvõte';

  @override
  String get wrappedSwipeUpToBegin => 'Pühkige üles alustamiseks';

  @override
  String get wrappedShareText => 'Minu 2025, jäädvustatud Omi poolt ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Jagamine ebaõnnestus. Palun proovige uuesti.';

  @override
  String get wrappedFailedToStartGeneration => 'Genereerimise alustamine ebaõnnestus. Palun proovige uuesti.';

  @override
  String get wrappedStarting => 'Alustamine…';

  @override
  String get wrappedShare => 'Jaga';

  @override
  String get wrappedShareYourWrapped => 'Jaga oma Wrapped';

  @override
  String get wrappedMy2025 => 'Minu 2025';

  @override
  String get wrappedRememberedByOmi => 'jäädvustatud Omi poolt';

  @override
  String get wrappedMostFunDay => 'Kõige lõbusam';

  @override
  String get wrappedMostProductiveDay => 'Kõige produktiivsem';

  @override
  String get wrappedMostIntenseDay => 'Kõige intensiivsem';

  @override
  String get wrappedFunniestMoment => 'Naljavam';

  @override
  String get wrappedMostCringeMoment => 'Piinlikum';

  @override
  String get wrappedMinutesLabel => 'minutit';

  @override
  String get wrappedConversationsLabel => 'vestlust';

  @override
  String get wrappedDaysActiveLabel => 'aktiivset päeva';

  @override
  String get wrappedTasksGenerated => 'ülesannet loodud';

  @override
  String get wrappedTasksCompleted => 'ülesannet lõpetatud';

  @override
  String get wrappedTopFivePhrases => 'Top 5 fraasi';

  @override
  String get wrappedAGreatDay => 'Suurepärane päev';

  @override
  String get wrappedGettingItDone => 'Asjade ärategemine';

  @override
  String get wrappedAChallenge => 'Väljakutse';

  @override
  String get wrappedAHilariousMoment => 'Naljakas hetk';

  @override
  String get wrappedThatAwkwardMoment => 'See piinlik hetk';

  @override
  String get wrappedYouHadFunnyMoments => 'Sul oli sel aastal naljakaid hetki!';

  @override
  String get wrappedWeveAllBeenThere => 'Me kõik oleme seal olnud!';

  @override
  String get wrappedFriend => 'Sõber';

  @override
  String get wrappedYourBuddy => 'Sinu sõber!';

  @override
  String get wrappedNotMentioned => 'Pole mainitud';

  @override
  String get wrappedTheHardPart => 'Raske osa';

  @override
  String get wrappedPersonalGrowth => 'Isiklik areng';

  @override
  String get wrappedFunDay => 'Lõbus';

  @override
  String get wrappedProductiveDay => 'Produktiivne';

  @override
  String get wrappedIntenseDay => 'Intensiivne';

  @override
  String get wrappedFunnyMomentTitle => 'Naljakas hetk';

  @override
  String get wrappedCringeMomentTitle => 'Piinlik hetk';

  @override
  String get wrappedYouTalkedAboutBadge => 'Rääkisid';

  @override
  String get wrappedCompletedLabel => 'Lõpetatud';

  @override
  String get wrappedMyBuddiesCard => 'Minu sõbrad';

  @override
  String get wrappedBuddiesLabel => 'SÕBRAD';

  @override
  String get wrappedObsessionsLabelUpper => 'KINNISMÕTTED';

  @override
  String get wrappedStruggleLabelUpper => 'VÕITLUS';

  @override
  String get wrappedWinLabelUpper => 'VÕIT';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP FRAASID';

  @override
  String get wrappedYourHeader => 'Sinu';

  @override
  String get wrappedTopDaysHeader => 'Parimad päevad';

  @override
  String get wrappedYourTopDaysBadge => 'Sinu parimad päevad';

  @override
  String get wrappedBestHeader => 'Parimad';

  @override
  String get wrappedMomentsHeader => 'Hetked';

  @override
  String get wrappedBestMomentsBadge => 'Parimad hetked';

  @override
  String get wrappedBiggestHeader => 'Suurim';

  @override
  String get wrappedStruggleHeader => 'Võitlus';

  @override
  String get wrappedWinHeader => 'Võit';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Aga sa said hakkama 💪';

  @override
  String get wrappedYouDidItEmoji => 'Sa tegid seda! 🎉';

  @override
  String get wrappedHours => 'tundi';

  @override
  String get wrappedActions => 'tegevust';

  @override
  String get multipleSpeakersDetected => 'Tuvastati mitu kõnelejat';

  @override
  String get multipleSpeakersDescription =>
      'Tundub, et salvestises on mitu kõnelejat. Veenduge, et olete vaikses kohas ja proovige uuesti.';

  @override
  String get invalidRecordingDetected => 'Tuvastati kehtetu salvestis';

  @override
  String get notEnoughSpeechDescription => 'Ei tuvastatud piisavalt kõnet. Palun rääkige rohkem ja proovige uuesti.';

  @override
  String get speechDurationDescription => 'Veenduge, et räägite vähemalt 5 sekundit ja mitte rohkem kui 90.';

  @override
  String get connectionLostDescription => 'Ühendus katkes. Kontrollige oma internetiühendust ja proovige uuesti.';

  @override
  String get howToTakeGoodSample => 'Kuidas teha head proovi?';

  @override
  String get goodSampleInstructions =>
      '1. Veenduge, et olete vaikses kohas.\n2. Rääkige selgelt ja loomulikult.\n3. Veenduge, et teie seade on oma loomulikus asendis kaelal.\n\nKui see on loodud, saate seda alati parandada või uuesti teha.';

  @override
  String get noDeviceConnectedUseMic => 'Ühendatud seadet pole. Kasutatakse telefoni mikrofoni.';

  @override
  String get doItAgain => 'Tee uuesti';

  @override
  String get listenToSpeechProfile => 'Kuula minu häälprofiili ➡️';

  @override
  String get recognizingOthers => 'Teiste tuvastamine 👀';

  @override
  String get keepGoingGreat => 'Jätka, sul läheb suurepäraselt';

  @override
  String get somethingWentWrongTryAgain => 'Midagi läks valesti! Palun proovi hiljem uuesti.';

  @override
  String get uploadingVoiceProfile => 'Teie hääleprofiili üleslaadimine….';

  @override
  String get memorizingYourVoice => 'Teie hääle meeldejätmine…';

  @override
  String get personalizingExperience => 'Teie kogemuse isikupärastamine…';

  @override
  String get keepSpeakingUntil100 => 'Rääkige edasi, kuni jõuate 100%-ni.';

  @override
  String get greatJobAlmostThere => 'Suurepärane töö, olete peaaegu kohal';

  @override
  String get soCloseJustLittleMore => 'Nii lähedal, veel natuke';

  @override
  String get notificationFrequency => 'Teavituste sagedus';

  @override
  String get controlNotificationFrequency => 'Määrake, kui sageli Omi saadab teile ennetavaid teavitusi.';

  @override
  String get yourScore => 'Teie skoor';

  @override
  String get dailyScoreBreakdown => 'Päeva skoori ülevaade';

  @override
  String get todaysScore => 'Tänane skoor';

  @override
  String get tasksCompleted => 'Ülesanded täidetud';

  @override
  String get completionRate => 'Täitmise määr';

  @override
  String get howItWorks => 'Kuidas see töötab';

  @override
  String get dailyScoreExplanation =>
      'Teie päeva skoor põhineb ülesannete täitmisel. Täitke oma ülesanded skoori parandamiseks!';

  @override
  String get notificationFrequencyDescription =>
      'Kontrolli, kui sageli Omi saadab sulle proaktiivseid teavitusi ja meeldetuletusi.';

  @override
  String get sliderOff => 'Väljas';

  @override
  String get sliderMax => 'Maks.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Kokkuvõte genereeritud kuupäevale $date';
  }

  @override
  String get failedToGenerateSummary =>
      'Kokkuvõtte genereerimine ebaõnnestus. Veendu, et sul on vestlusi sellel päeval.';

  @override
  String get recap => 'Kokkuvõte';

  @override
  String deleteQuoted(String name) {
    return 'Kustuta \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Teisalda $count vestlust kausta:';
  }

  @override
  String get noFolder => 'Kausta pole';

  @override
  String get removeFromAllFolders => 'Eemalda kõigist kaustadest';

  @override
  String get searchAppsPlaceholder => 'Otsi 1500+ rakendust';

  @override
  String get filters => 'Filtrid';

  @override
  String get frequencyOff => 'Väljas';

  @override
  String get frequencyMinimal => 'Minimaalne';

  @override
  String get frequencyLow => 'Madal';

  @override
  String get frequencyBalanced => 'Tasakaalustatud';

  @override
  String get frequencyHigh => 'Kõrge';

  @override
  String get frequencyMaximum => 'Maksimaalne';

  @override
  String get frequencyDescOff => 'Pole proaktiivseid teateid';

  @override
  String get frequencyDescMinimal => 'Ainult kiireloomulised asjad, umbes 1–3 päevas';

  @override
  String get frequencyDescLow => 'Ainult olulised asjad, umbes 3–5 päevas';

  @override
  String get frequencyDescBalanced => 'Kasulikud soovitused, umbes 5–8 päevas';

  @override
  String get frequencyDescHigh => 'Rohkem soovitusi, umbes 6–9 päevas';

  @override
  String get frequencyDescMaximum => 'Iga kasulik seos, kuni 9 päevas';

  @override
  String get clearChatQuestion => 'Kustuta vestlus?';

  @override
  String get syncingMessages => 'Sõnumite sünkroonimine serveriga…';

  @override
  String get chatAppsTitle => 'Vestlusrakendused';

  @override
  String get selectApp => 'Vali rakendus';

  @override
  String get noChatAppsEnabled =>
      'Vestlusrakendusi pole lubatud.\nPuudutage rakenduste lisamiseks \"Luba rakendused\".';

  @override
  String get disable => 'Keela';

  @override
  String get photoLibrary => 'Fotokogu';

  @override
  String get chooseFile => 'Vali fail';

  @override
  String get connectAiAssistantsToYourData => 'Ühendage AI-assistendid oma andmetega';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Jälgi oma isiklikke eesmärke avalehel';

  @override
  String get deleteRecording => 'Kustuta salvestis';

  @override
  String get thisCannotBeUndone => 'Seda ei saa tagasi võtta.';

  @override
  String get sdCard => 'SD-kaart';

  @override
  String get fromSd => 'SD-lt';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Sünkroonimine';

  @override
  String get failedStatus => 'Ebaõnnestunud';

  @override
  String etaLabel(String time) {
    return 'Hinnanguline aeg: $time';
  }

  @override
  String get phone => 'Telefon';

  @override
  String get cancelSync => 'Tühista sünkroonimine';

  @override
  String get cancelSyncMessage => 'Juba allalaaditud andmed salvestatakse. Võite hiljem jätkata.';

  @override
  String get syncCancelled => 'Sünkroonimine tühistatud';

  @override
  String get deleteProcessedFiles => 'Kustuta töödeldud failid';

  @override
  String get processedFilesDeleted => 'Töödeldud failid kustutatud';

  @override
  String get deviceNotResponding => 'Seade ei vastanud. Palun proovige uuesti.';

  @override
  String get sdCardProcessing => 'SD-kaardi töötlemine';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Töödeldakse $count salvestis(t). Failid eemaldatakse SD-kaardilt pärast töötlemist.';
  }

  @override
  String get process => 'Töötle';

  @override
  String get processingFailed => 'Töötlemine ebaõnnestus';

  @override
  String get downloadingFromSdCard => 'Allalaadimine SD-kaardilt';

  @override
  String conversationsCreated(int count) {
    return '$count vestlust loodud';
  }

  @override
  String get internetRequired => 'Internet on vajalik';

  @override
  String get processAudio => 'Töötle heli';

  @override
  String get start => 'Alusta';

  @override
  String get noRecordings => 'Salvestisi pole';

  @override
  String get audioFromOmiWillAppearHere => 'Teie Omi seadmest pärinev heli ilmub siia';

  @override
  String get deleteProcessed => 'Kustuta töödeldud';

  @override
  String get tryDifferentFilter => 'Proovige teist filtrit';

  @override
  String get recordings => 'Salvestised';

  @override
  String get enableRemindersAccess => 'Apple meeldetuletuste kasutamiseks lubage meeldetuletuste juurdepääs seadetes';

  @override
  String todayAtTime(String time) {
    return 'Täna kell $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Eile kell $time';
  }

  @override
  String get lessThanAMinute => 'Vähem kui minut';

  @override
  String estimatedMinutes(int count) {
    return '~$count minut(it)';
  }

  @override
  String estimatedHours(int count) {
    return '~$count tund(i)';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Hinnanguline: $time jäänud';
  }

  @override
  String get summarizingConversation => 'Vestluse kokkuvõtte tegemine…\nSee võib võtta mõne sekundi';

  @override
  String get resummarizingConversation => 'Vestluse uuesti kokkuvõtte tegemine…\nSee võib võtta mõne sekundi';

  @override
  String get nothingInterestingRetry => 'Midagi huvitavat ei leitud,\nkas soovid uuesti proovida?';

  @override
  String get noSummaryForConversation => 'Selle vestluse jaoks\npole kokkuvõtet saadaval.';

  @override
  String get unknownLocation => 'Tundmatu asukoht';

  @override
  String get couldNotLoadMap => 'Kaarti ei õnnestunud laadida';

  @override
  String get triggerConversationIntegration => 'Käivita vestluse loomise integratsioon';

  @override
  String get webhookUrlNotSet => 'Webhooki URL pole määratud';

  @override
  String get setWebhookUrlInSettings => 'Selle funktsiooni kasutamiseks määra webhooki URL arendaja seadetes.';

  @override
  String get sendWebUrl => 'Saada veebi URL';

  @override
  String get sendTranscript => 'Saada transkriptsioon';

  @override
  String get sendSummary => 'Saada kokkuvõte';

  @override
  String get debugModeDetected => 'Silumisrežiim tuvastatud';

  @override
  String get performanceReduced => 'Jõudlus võib olla vähenenud';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Automaatne sulgemine $seconds sekundi pärast';
  }

  @override
  String get modelRequired => 'Mudel nõutav';

  @override
  String get downloadWhisperModel => 'Laadi alla whisper mudel, et kasutada seadmes transkriptsiooni';

  @override
  String get deviceNotCompatible => 'Sinu seade ei ühildu seadmes transkriptsiooniga';

  @override
  String get deviceRequirements => 'Teie seade ei vasta seadmesisese transkriptsiooni nõuetele.';

  @override
  String get willLikelyCrash => 'Selle lubamine põhjustab tõenäoliselt rakenduse krahhi või hangumise.';

  @override
  String get transcriptionSlowerLessAccurate => 'Transkriptsioon on oluliselt aeglasem ja vähem täpne.';

  @override
  String get proceedAnyway => 'Jätka siiski';

  @override
  String get olderDeviceDetected => 'Tuvastati vanem seade';

  @override
  String get onDeviceSlower => 'Seadmesisene transkriptsioon võib sellel seadmel olla aeglasem.';

  @override
  String get batteryUsageHigher => 'Akukasutus on suurem kui pilves transkriptsiooni puhul.';

  @override
  String get considerOmiCloud => 'Kaaluge parema jõudluse saavutamiseks Omi Cloudi kasutamist.';

  @override
  String get highResourceUsage => 'Suur ressursikasutus';

  @override
  String get onDeviceIntensive => 'Seadmesisene transkriptsioon on arvutuslikult intensiivne.';

  @override
  String get batteryDrainIncrease => 'Aku tarbimine suureneb märkimisväärselt.';

  @override
  String get deviceMayWarmUp => 'Seade võib pikaajalisel kasutamisel soojeneda.';

  @override
  String get speedAccuracyLower => 'Kiirus ja täpsus võivad olla pilvemudeli omadest madalamad.';

  @override
  String get cloudProvider => 'Pilveteenuse pakkuja';

  @override
  String get viewUsage => 'Vaata kasutust';

  @override
  String get localProcessingInfo =>
      'Heli töödeldakse kohapeal. Töötab võrguühenduseta, on privaatsem, kuid kasutab rohkem akut.';

  @override
  String get model => 'Mudel';

  @override
  String get performanceWarning => 'Jõudluse hoiatus';

  @override
  String get largeModelWarning =>
      'See mudel on suur ja võib põhjustada rakenduse krahhi või väga aeglase töö mobiilseadmetes.\n\nSoovitatav on kasutada \"small\" või \"base\" mudelit.';

  @override
  String get usingNativeIosSpeech => 'Kasutatakse iOS-i natiivset kõnetuvastust';

  @override
  String get noModelDownloadRequired =>
      'Kasutatakse teie seadme algset kõnemootorit. Mudeli allalaadimine pole vajalik.';

  @override
  String get modelReady => 'Mudel on valmis';

  @override
  String get redownload => 'Laadi uuesti alla';

  @override
  String get doNotCloseApp => 'Palun ärge sulgege rakendust.';

  @override
  String get downloading => 'Allalaadimine…';

  @override
  String get downloadModel => 'Laadi mudel alla';

  @override
  String estimatedSize(String size) {
    return 'Hinnanguline suurus: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Saadaval ruumi: $space';
  }

  @override
  String get notEnoughSpace => 'Hoiatus: Pole piisavalt ruumi!';

  @override
  String get download => 'Laadi alla';

  @override
  String downloadError(String error) {
    return 'Allalaadimise viga: $error';
  }

  @override
  String get cancelled => 'Tühistatud';

  @override
  String get deviceNotCompatibleTitle => 'Seade ei ühildu';

  @override
  String get deviceNotMeetRequirements => 'Teie seade ei vasta seadmes transkriptsiooni nõuetele.';

  @override
  String get transcriptionSlowerOnDevice => 'Seadmes transkriptsioon võib sellel seadmel olla aeglasem.';

  @override
  String get computationallyIntensive => 'Seadmes transkriptsioon on arvutuslikult intensiivne.';

  @override
  String get batteryDrainSignificantly => 'Aku tühjenemine suureneb märkimisväärselt.';

  @override
  String get audioProcessedLocally =>
      'Heli töödeldakse kohapeal. Töötab võrguühenduseta, privaatsem, kuid kasutab rohkem akut.';

  @override
  String get languageLabel => 'Keel';

  @override
  String get modelLabel => 'Mudel';

  @override
  String get modelTooLargeWarning =>
      'See mudel on suur ja võib põhjustada rakenduse krahhi või väga aeglase töö mobiilseadmetes.\n\nSoovitatav on small või base.';

  @override
  String get nativeEngineNoDownload =>
      'Kasutatakse teie seadme natiivset kõnemootorit. Mudeli allalaadimine pole vajalik.';

  @override
  String modelReadyWithName(String model) {
    return 'Mudel valmis ($model)';
  }

  @override
  String get reDownload => 'Laadi uuesti alla';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Laadin alla $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Valmistan ette $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Allalaadimise viga: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Eeldatav suurus: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Saadaolev ruum: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Omi reaalajas transkriptsioon on loodud reaalajas vestlusteks ja märgib, kes mida ütles.';

  @override
  String get reset => 'Lähtesta';

  @override
  String get useTemplateFrom => 'Kasuta malli allikast';

  @override
  String get selectProviderTemplate => 'Valige teenusepakkuja mall…';

  @override
  String get quicklyPopulateResponse => 'Täida kiiresti tuntud teenusepakkuja vastuse vorminguga';

  @override
  String get quicklyPopulateRequest => 'Täida kiiresti tuntud teenusepakkuja päringu vorminguga';

  @override
  String get invalidJsonError => 'Vigane JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Laadi mudel alla ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Mudel: $model';
  }

  @override
  String get device => 'Seade';

  @override
  String get chatAssistantsTitle => 'Vestlusassistendid';

  @override
  String get permissionReadConversations => 'Loe vestlusi';

  @override
  String get permissionReadMemories => 'Loe mälestusi';

  @override
  String get permissionReadTasks => 'Loe ülesandeid';

  @override
  String get permissionCreateConversations => 'Loo vestlusi';

  @override
  String get permissionCreateMemories => 'Loo mälestusi';

  @override
  String get permissionTypeAccess => 'Juurdepääs';

  @override
  String get permissionTypeCreate => 'Loo';

  @override
  String get permissionTypeTrigger => 'Päästik';

  @override
  String get permissionDescReadConversations => 'See rakendus pääseb ligi sinu vestlustele.';

  @override
  String get permissionDescReadMemories => 'See rakendus pääseb ligi sinu mälestustele.';

  @override
  String get permissionDescReadTasks => 'See rakendus pääseb ligi sinu ülesannetele.';

  @override
  String get permissionDescCreateConversations => 'See rakendus saab luua uusi vestlusi.';

  @override
  String get permissionDescCreateMemories => 'See rakendus saab luua uusi mälestusi.';

  @override
  String get realtimeListening => 'Reaalajas kuulamine';

  @override
  String get setupCompleted => 'Lõpetatud';

  @override
  String get pleaseSelectRating => 'Palun vali hinnang';

  @override
  String get writeReviewOptional => 'Kirjuta arvustus (valikuline)';

  @override
  String get setupQuestionsIntro => 'Aidake meil Omit paremaks muuta, vastates mõnele küsimusele. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. Mis on teie amet?';

  @override
  String get setupQuestionUsage => '2. Kus plaanite oma Omit kasutada?';

  @override
  String get setupQuestionAge => '3. Mis on teie vanuserühm?';

  @override
  String get setupAnswerAllQuestions => 'Te pole veel kõikidele küsimustele vastanud! 🥺';

  @override
  String get setupSkipHelp => 'Jäta vahele, ma ei soovi aidata :C';

  @override
  String get professionEntrepreneur => 'Ettevõtja';

  @override
  String get professionSoftwareEngineer => 'Tarkvaraarendaja';

  @override
  String get professionProductManager => 'Tootejuht';

  @override
  String get professionExecutive => 'Juht';

  @override
  String get professionSales => 'Müük';

  @override
  String get professionStudent => 'Tudeng';

  @override
  String get usageAtWork => 'Tööl';

  @override
  String get usageIrlEvents => 'Päriselus üritustel';

  @override
  String get usageOnline => 'Internetis';

  @override
  String get usageSocialSettings => 'Sotsiaalsetes olukordades';

  @override
  String get usageEverywhere => 'Kõikjal';

  @override
  String get customBackendUrlTitle => 'Kohandatud serveri URL';

  @override
  String get backendUrlLabel => 'Serveri URL';

  @override
  String get saveUrlButton => 'Salvesta URL';

  @override
  String get enterBackendUrlError => 'Palun sisestage serveri URL';

  @override
  String get urlMustEndWithSlashError => 'URL peab lõppema \"/\"';

  @override
  String get invalidUrlError => 'Palun sisestage kehtiv URL';

  @override
  String get backendUrlSavedSuccess => 'Serveri URL salvestatud!';

  @override
  String get signInTitle => 'Logi sisse';

  @override
  String get signInButton => 'Logi sisse';

  @override
  String get enterEmailError => 'Palun sisestage oma e-post';

  @override
  String get invalidEmailError => 'Palun sisestage kehtiv e-post';

  @override
  String get enterPasswordError => 'Palun sisestage oma parool';

  @override
  String get passwordMinLengthError => 'Parool peab olema vähemalt 8 tähemärki';

  @override
  String get signInSuccess => 'Sisselogimine õnnestus!';

  @override
  String get alreadyHaveAccountLogin => 'Kas teil on juba konto? Logige sisse';

  @override
  String get emailLabel => 'E-post';

  @override
  String get passwordLabel => 'Parool';

  @override
  String get createAccountTitle => 'Loo konto';

  @override
  String get nameLabel => 'Nimi';

  @override
  String get repeatPasswordLabel => 'Korda parooli';

  @override
  String get signUpButton => 'Registreeru';

  @override
  String get enterNameError => 'Palun sisestage oma nimi';

  @override
  String get passwordsDoNotMatch => 'Paroolid ei kattu';

  @override
  String get signUpSuccess => 'Registreerimine õnnestus!';

  @override
  String get loadingKnowledgeGraph => 'Teadmisgraafiku laadimine…';

  @override
  String get noKnowledgeGraphYet => 'Teadmisgraafikut pole veel';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Teadmisgraafiku loomine mälestustest…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Teie teadmisgraafik luuakse automaatselt, kui loote uusi mälestusi.';

  @override
  String get buildGraphButton => 'Loo graafik';

  @override
  String get checkOutMyMemoryGraph => 'Vaata minu mälugraafikut!';

  @override
  String get getButton => 'Hangi';

  @override
  String openingApp(String appName) {
    return 'Avan $appName…';
  }

  @override
  String get writeSomething => 'Kirjuta midagi';

  @override
  String get submitReply => 'Saada vastus';

  @override
  String get editYourReply => 'Muuda vastust';

  @override
  String get replyToReview => 'Vasta arvustusele';

  @override
  String get rateAndReviewThisApp => 'Hinda ja arvusta seda rakendust';

  @override
  String get noChangesInReview => 'Arvustuses pole muudatusi uuendamiseks.';

  @override
  String get cantRateWithoutInternet => 'Ei saa rakendust hinnata ilma internetiühenduseta.';

  @override
  String get appAnalytics => 'Rakenduse analüütika';

  @override
  String get learnMoreLink => 'lisateave';

  @override
  String get moneyEarned => 'Teenitud raha';

  @override
  String get writeYourReply => 'Kirjuta oma vastus…';

  @override
  String get replySentSuccessfully => 'Vastus saadeti edukalt';

  @override
  String failedToSendReply(String error) {
    return 'Vastuse saatmine ebaõnnestus: $error';
  }

  @override
  String get send => 'Saada';

  @override
  String starFilter(int count) {
    return '$count tärni';
  }

  @override
  String get noReviewsFound => 'Arvustusi ei leitud';

  @override
  String get editReply => 'Muuda vastust';

  @override
  String get reply => 'Vasta';

  @override
  String starFilterLabel(int count) {
    return '$count tärn';
  }

  @override
  String get sharePublicLink => 'Jaga avalikku linki';

  @override
  String get connectedKnowledgeData => 'Ühendatud teadmiste andmed';

  @override
  String get enterName => 'Sisesta nimi';

  @override
  String get goal => 'EESMÄRK';

  @override
  String get tapToTrackThisGoal => 'Puudutage selle eesmärgi jälgimiseks';

  @override
  String get tapToSetAGoal => 'Puudutage eesmärgi seadmiseks';

  @override
  String get processedConversations => 'Töödeldud vestlused';

  @override
  String get updatedConversations => 'Uuendatud vestlused';

  @override
  String get newConversations => 'Uued vestlused';

  @override
  String get summaryTemplate => 'Kokkuvõtte mall';

  @override
  String get suggestedTemplates => 'Soovitatud mallid';

  @override
  String get otherTemplates => 'Muud mallid';

  @override
  String get availableTemplates => 'Saadaolevad mallid';

  @override
  String get getCreative => 'Ole loov';

  @override
  String get defaultLabel => 'Vaikimisi';

  @override
  String get lastUsedLabel => 'Viimati kasutatud';

  @override
  String get setDefaultApp => 'Määra vaikerakendus';

  @override
  String setDefaultAppContent(String appName) {
    return 'Kas määrata $appName vaikimisi kokkuvõtte rakenduseks?\n\nSeda rakendust kasutatakse automaatselt kõigi tulevaste vestluste kokkuvõtete jaoks.';
  }

  @override
  String get setDefaultButton => 'Määra vaikimisi';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName määratud vaikimisi kokkuvõtte rakenduseks';
  }

  @override
  String get createCustomTemplate => 'Loo kohandatud mall';

  @override
  String get allTemplates => 'Kõik mallid';

  @override
  String failedToInstallApp(String appName) {
    return '$appName installimine ebaõnnestus. Palun proovi uuesti.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Viga $appName installimisel: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Märgi kõneleja $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Selle nimega isik on juba olemas.';

  @override
  String get selectYouFromList => 'Enda märkimiseks valige nimekirjast \"Sina\".';

  @override
  String get enterPersonsName => 'Sisesta isiku nimi';

  @override
  String get addPerson => 'Lisa isik';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Märgi teised segmendid sellelt kõnelejalt ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Märgi teised segmendid';

  @override
  String get managePeople => 'Halda inimesi';

  @override
  String get shareViaSms => 'Jaga SMS-i kaudu';

  @override
  String get selectContactsToShareSummary => 'Vali kontaktid vestluse kokkuvõtte jagamiseks';

  @override
  String get searchContactsHint => 'Otsi kontakte';

  @override
  String contactsSelectedCount(int count) {
    return '$count valitud';
  }

  @override
  String get clearAllSelection => 'Tühista kõik';

  @override
  String get selectContactsToShare => 'Vali kontaktid jagamiseks';

  @override
  String shareWithContactCount(int count) {
    return 'Jaga $count kontaktiga';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Jaga $count kontaktiga';
  }

  @override
  String get contactsPermissionRequired => 'Nõutav kontaktide luba';

  @override
  String get contactsPermissionRequiredForSms => 'SMS-i kaudu jagamiseks on vajalik kontaktide luba';

  @override
  String get grantContactsPermissionForSms => 'SMS-i kaudu jagamiseks andke palun kontaktide luba';

  @override
  String get noContactsWithPhoneNumbers => 'Telefoninumbritega kontakte ei leitud';

  @override
  String get noContactsMatchSearch => 'Ükski kontakt ei vasta teie otsingule';

  @override
  String get failedToLoadContacts => 'Kontaktide laadimine ebaõnnestus';

  @override
  String get failedToPrepareConversationForSharing =>
      'Vestluse jagamiseks ettevalmistamine ebaõnnestus. Palun proovige uuesti.';

  @override
  String get couldNotOpenSmsApp => 'SMS-i rakendust ei saanud avada. Palun proovige uuesti.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Siin on see, millest me just rääkisime: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item kopeeritud lõikelauale';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Ühendamine seadmega $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Ühenda seadmega $deviceName';
  }

  @override
  String get recordingDetails => 'Salvestise üksikasjad';

  @override
  String get storageLocationSdCard => 'SD-kaart';

  @override
  String get storageLocationLimitlessPendant => 'Limitless ripats';

  @override
  String get storageLocationPhone => 'Telefon';

  @override
  String get storageLocationPhoneMemory => 'Telefon (mälu)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Salvestatud seadmesse $deviceName';
  }

  @override
  String get transferring => 'Ülekandmine…';

  @override
  String get transferRequired => 'Ülekanne vajalik';

  @override
  String get downloadingAudioFromSdCard => 'Heli allalaadimine seadme SD-kaardilt';

  @override
  String get transferRequiredDescription =>
      'See salvestis on salvestatud teie seadme SD-kaardile. Kandke see oma telefoni, et seda esitada.';

  @override
  String get cancelTransfer => 'Tühista ülekanne';

  @override
  String get transferToPhone => 'Kanna telefoni';

  @override
  String get privateAndSecureOnDevice => 'Salvestatud sellesse telefoni';

  @override
  String get recordingInfo => 'Salvestise teave';

  @override
  String get transferInProgress => 'Ülekanne käib…';

  @override
  String get shareRecording => 'Jaga salvestist';

  @override
  String get deleteRecordingConfirmation => 'Seda ei saa tagasi võtta.';

  @override
  String get recordingIdLabel => 'Salvestise ID';

  @override
  String get dateTimeLabel => 'Kuupäev ja kellaaeg';

  @override
  String get durationLabel => 'Kestus';

  @override
  String get audioFormatLabel => 'Helivorming';

  @override
  String get storageLocationLabel => 'Salvestuskoht';

  @override
  String get estimatedSizeLabel => 'Eeldatav suurus';

  @override
  String get deviceModelLabel => 'Seadme mudel';

  @override
  String get deviceIdLabel => 'Seadme ID';

  @override
  String get statusLabel => 'Olek';

  @override
  String get statusProcessed => 'Töödeldud';

  @override
  String get statusUnprocessed => 'Töötlemata';

  @override
  String get transferCompleteMessage => 'Ülekanne lõpetatud! Nüüd saate seda salvestist esitada.';

  @override
  String transferFailedMessage(String error) {
    return 'Ülekanne ebaõnnestus: $error';
  }

  @override
  String get transferCancelled => 'Ülekanne tühistatud';

  @override
  String get bluetoothSyncEnabled => 'Bluetoothi sünkroonimine lubatud';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s BLE kaudu';

  @override
  String get bluetoothMethodDescription =>
      'Kasutab standardset Bluetooth Low Energy ühendust. Aeglasem, kuid ei mõjuta WiFi-ühendust.';

  @override
  String get selected => 'Valitud';

  @override
  String get selectOption => 'Vali';

  @override
  String get lowBatteryAlertTitle => 'Tühja aku hoiatus';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Sinu aku on $level%. Aeg laadida! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi on täielikult laetud';

  @override
  String get batteryFullyChargedBody => 'Teie Omi seade on täielikult laetud. Võite selle lahti ühendada!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Teie Omi seade on lahti ühendatud';

  @override
  String get deviceDisconnectedNotificationBody => 'Palun ühendage uuesti, et jätkata Omi kasutamist.';

  @override
  String get firmwareUpdateAvailable => 'Püsivara värskendus saadaval';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Teie Omi seadme jaoks on saadaval uus püsivara värskendus ($version). Kas soovite kohe värskendada?';
  }

  @override
  String get later => 'Hiljem';

  @override
  String get appDeletedSuccessfully => 'Rakendus kustutati edukalt';

  @override
  String get appDeleteFailed => 'Rakenduse kustutamine ebaõnnestus. Palun proovi hiljem uuesti.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Rakenduse nähtavus muudeti edukalt. Muudatuse kajastumine võib võtta mõne minuti.';

  @override
  String get errorActivatingAppIntegration =>
      'Viga rakenduse aktiveerimisel. Kui see on integratsioonirakendus, veendu, et seadistus on lõpule viidud.';

  @override
  String get errorUpdatingAppStatus => 'Rakenduse oleku uuendamisel ilmnes viga.';

  @override
  String get calculatingETA => 'Arvutamine…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Umbes $minutes minutit jäänud';
  }

  @override
  String get aboutAMinuteRemaining => 'Umbes minut jäänud';

  @override
  String get almostDone => 'Peaaegu valmis…';

  @override
  String get omiSays => 'Omi ütleb';

  @override
  String get analyzingYourData => 'Teie andmete analüüsimine…';

  @override
  String migratingToProtection(String level) {
    return '$level kaitsele migreerimine…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Andmeid migreerida pole. Lõpetamine…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return '$itemType migreerimine… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Kõik objektid migreeritud. Lõpetamine…';

  @override
  String get migrationErrorOccurred => 'Migreerimise ajal tekkis viga. Palun proovige uuesti.';

  @override
  String get migrationComplete => 'Migratsioon lõpetatud!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Teie andmed on nüüd kaitstud uute $level seadistustega.';
  }

  @override
  String get chatsLowercase => 'vestlused';

  @override
  String get dataLowercase => 'andmed';

  @override
  String get fallNotificationTitle => 'Oih';

  @override
  String get fallNotificationBody => 'Kas te kukkusite?';

  @override
  String get importantConversationTitle => 'Oluline vestlus';

  @override
  String get importantConversationBody => 'Teil oli just oluline vestlus. Puudutage kokkuvõtte jagamiseks.';

  @override
  String get templateName => 'Malli nimi';

  @override
  String get templateNameHint => 'nt. Koosoleku ülesannete ekstraktor';

  @override
  String get nameMustBeAtLeast3Characters => 'Nimi peab olema vähemalt 3 tähemärki';

  @override
  String get conversationPromptHint => 'nt Eraldage vestlusest ülesanded, tehtud otsused ja põhipunktid.';

  @override
  String get pleaseEnterAppPrompt => 'Palun sisestage oma rakenduse viip';

  @override
  String get promptMustBeAtLeast10Characters => 'Viip peab olema vähemalt 10 tähemärki';

  @override
  String get anyoneCanDiscoverTemplate => 'Igaüks saab teie malli avastada';

  @override
  String get onlyYouCanUseTemplate => 'Ainult teie saate seda malli kasutada';

  @override
  String get generatingDescription => 'Kirjelduse genereerimine…';

  @override
  String get creatingAppIcon => 'Rakenduse ikooni loomine…';

  @override
  String get installingApp => 'Rakenduse installimine…';

  @override
  String get appCreatedAndInstalled => 'Rakendus loodud ja installitud!';

  @override
  String get appCreatedSuccessfully => 'Rakendus edukalt loodud!';

  @override
  String get failedToCreateApp => 'Rakenduse loomine ebaõnnestus. Palun proovige uuesti.';

  @override
  String get addAppSelectCoreCapability => 'Valige veel üks põhivõime oma rakenduse jaoks';

  @override
  String get addAppSelectPaymentPlan => 'Valige maksepakett ja sisestage oma rakenduse hind';

  @override
  String get addAppSelectCapability => 'Valige oma rakenduse jaoks vähemalt üks võime';

  @override
  String get addAppSelectLogo => 'Valige oma rakenduse jaoks logo';

  @override
  String get addAppEnterChatPrompt => 'Sisestage vestluse viip oma rakenduse jaoks';

  @override
  String get addAppEnterConversationPrompt => 'Sisestage vestluse viip oma rakenduse jaoks';

  @override
  String get addAppSelectTriggerEvent => 'Valige oma rakenduse jaoks käivitussündmus';

  @override
  String get addAppEnterWebhookUrl => 'Sisestage webhook URL oma rakenduse jaoks';

  @override
  String get addAppSelectCategory => 'Valige oma rakenduse jaoks kategooria';

  @override
  String get addAppFillRequiredFields => 'Täitke kõik kohustuslikud väljad õigesti';

  @override
  String get addAppUpdatedSuccess => 'Rakendus edukalt värskendatud 🚀';

  @override
  String get addAppUpdateFailed => 'Värskendamine ebaõnnestus. Proovige hiljem uuesti';

  @override
  String get addAppSubmittedSuccess => 'Rakendus edukalt esitatud 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Viga failivalija avamisel: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Viga pildi valimisel: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Fotode luba keelatud. Lubage juurdepääs fotodele';

  @override
  String get addAppErrorSelectingImageRetry => 'Viga pildi valimisel. Proovige uuesti.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Viga pisipildi valimisel: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Viga pisipildi valimisel. Proovige uuesti.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Teisi võimeid ei saa Personaga valida';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Personat ei saa teiste võimetega valida';

  @override
  String get paymentFailedToFetchCountries => 'Toetatud riikide toomine ebaõnnestus. Proovige hiljem uuesti.';

  @override
  String get paymentFailedToSetDefault => 'Vaikimisi makseviisi määramine ebaõnnestus. Proovige hiljem uuesti.';

  @override
  String get paymentFailedToSavePaypal => 'PayPali andmete salvestamine ebaõnnestus. Proovige hiljem uuesti.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Aktiivne';

  @override
  String get paymentStatusConnected => 'Ühendatud';

  @override
  String get paymentStatusNotConnected => 'Pole ühendatud';

  @override
  String get paymentAppCost => 'Rakenduse hind';

  @override
  String get paymentEnterValidAmount => 'Sisestage kehtiv summa';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Sisestage summa, mis on suurem kui 0';

  @override
  String get paymentPlan => 'Maksepakett';

  @override
  String get paymentNoneSelected => 'Midagi pole valitud';

  @override
  String get aiGenPleaseEnterDescription => 'Palun sisesta oma rakenduse kirjeldus';

  @override
  String get aiGenCreatingAppIcon => 'Rakenduse ikooni loomine…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Tekkis viga: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Rakendus edukalt loodud!';

  @override
  String get aiGenFailedToCreateApp => 'Rakenduse loomine ebaõnnestus';

  @override
  String get aiGenErrorWhileCreatingApp => 'Rakenduse loomisel tekkis viga';

  @override
  String get aiGenFailedToGenerateApp => 'Rakenduse genereerimine ebaõnnestus. Palun proovi uuesti.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Ikooni uuesti genereerimine ebaõnnestus';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Palun genereeri kõigepealt rakendus';

  @override
  String get nextButton => 'Järgmine';

  @override
  String get connectOmiDevice => 'Ühenda Omi seade';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Te lähete oma Unlimited paketilt üle $title paketile.';
  }

  @override
  String get planUpgradeScheduledMessage => 'Uuendamine on ajastatud! Teie kuupakett jätkub arveldusperioodi lõpuni.';

  @override
  String get couldNotSchedulePlanChange => 'Paketi muutmist ei õnnestunud ajastada. Palun proovige uuesti.';

  @override
  String get subscriptionReactivatedDefault =>
      'Teie tellimus on taastatud! Praegu tasu ei võeta - arve esitatakse järgmisel arveldusperioodil.';

  @override
  String get subscriptionSuccessfulCharged => 'Tellimus õnnestus! Teilt on uue arveldusperioodi eest tasu võetud.';

  @override
  String get couldNotProcessSubscription => 'Tellimust ei õnnestunud töödelda. Palun proovige uuesti.';

  @override
  String get couldNotLaunchUpgradePage => 'Uuenduse lehte ei õnnestunud avada. Palun proovige uuesti.';

  @override
  String get transcriptionJsonPlaceholder => 'Kleepige oma JSON konfiguratsioon siia…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Viga failivalija avamisel: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Viga: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Vestlused ühendati edukalt';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count vestlust ühendati edukalt';
  }

  @override
  String get actionItemReminderTitle => 'Omi meeldetuletus';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName ühendus katkestatud';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Palun ühenda uuesti, et jätkata oma $deviceName kasutamist.';
  }

  @override
  String get onboardingSignIn => 'Logi sisse';

  @override
  String get onboardingYourName => 'Sinu nimi';

  @override
  String get onboardingLanguage => 'Keel';

  @override
  String get onboardingPermissions => 'Õigused';

  @override
  String get onboardingComplete => 'Valmis';

  @override
  String get onboardingWelcomeToOmi => 'Tere tulemast Omi-sse';

  @override
  String get onboardingTellUsAboutYourself => 'Räägi meile endast';

  @override
  String get onboardingYoureAllSet => 'Kõik on valmis';

  @override
  String get searchTranscriptOrSummary => 'Otsi transkriptsioonist või kokkuvõttest';

  @override
  String get appNotAvailable => 'Oih! Tundub, et otsitav rakendus pole saadaval.';

  @override
  String get failedToConnectTodoist => 'Todoistiga ühendamine ebaõnnestus';

  @override
  String get failedToConnectAsana => 'Asanaga ühendamine ebaõnnestus';

  @override
  String get failedToConnectGoogleTasks => 'Google Tasksiga ühendamine ebaõnnestus';

  @override
  String get failedToConnectClickUp => 'ClickUpiga ühendamine ebaõnnestus';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return '$serviceName ühendamine ebaõnnestus: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Edukalt ühendatud Todoistiga!';

  @override
  String get failedToConnectTodoistRetry => 'Todoistiga ühendamine ebaõnnestus. Palun proovi uuesti.';

  @override
  String get successfullyConnectedAsana => 'Edukalt ühendatud Asanaga!';

  @override
  String get failedToConnectAsanaRetry => 'Asanaga ühendamine ebaõnnestus. Palun proovi uuesti.';

  @override
  String get successfullyConnectedGoogleTasks => 'Edukalt ühendatud Google Tasksiga!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Google Tasksiga ühendamine ebaõnnestus. Palun proovi uuesti.';

  @override
  String get successfullyConnectedClickUp => 'Edukalt ühendatud ClickUpiga!';

  @override
  String get failedToConnectClickUpRetry => 'ClickUpiga ühendamine ebaõnnestus. Palun proovi uuesti.';

  @override
  String get successfullyConnectedNotion => 'Edukalt ühendatud Notioniga!';

  @override
  String get failedToRefreshNotionStatus => 'Notioni ühenduse oleku värskendamine ebaõnnestus.';

  @override
  String get successfullyConnectedGoogle => 'Edukalt ühendatud Google\'iga!';

  @override
  String get failedToRefreshGoogleStatus => 'Google\'i ühenduse oleku värskendamine ebaõnnestus.';

  @override
  String get successfullyConnectedWhoop => 'Edukalt ühendatud Whoopiga!';

  @override
  String get failedToRefreshWhoopStatus => 'Whoopi ühenduse oleku värskendamine ebaõnnestus.';

  @override
  String get successfullyConnectedGitHub => 'Edukalt ühendatud GitHubiga!';

  @override
  String get failedToRefreshGitHubStatus => 'GitHubi ühenduse oleku värskendamine ebaõnnestus.';

  @override
  String get authFailedToSignInWithGoogle => 'Google\'iga sisselogimine ebaõnnestus, palun proovige uuesti.';

  @override
  String get authenticationFailed => 'Autentimine ebaõnnestus. Palun proovige uuesti.';

  @override
  String get authFailedToSignInWithApple => 'Apple\'iga sisselogimine ebaõnnestus, palun proovige uuesti.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Apple\'iga sisselogimine ei õnnestunud. Proovi uuesti või jätka Google\'iga.';

  @override
  String get authFailedToRetrieveToken => 'Firebase tokeni hankimine ebaõnnestus, palun proovige uuesti.';

  @override
  String get authUnexpectedErrorFirebase => 'Ootamatu viga sisselogimisel, Firebase viga, palun proovige uuesti.';

  @override
  String get authUnexpectedError => 'Ootamatu viga sisselogimisel, palun proovige uuesti';

  @override
  String get accountSignInMethods => 'Sisselogimisviisid';

  @override
  String get accountAddSignInMethod => 'Lisa sisselogimisviis';

  @override
  String get accountAddSignInMethodDetails =>
      'Lisa sellele Omi kontole sisselogimisviis. Sinu pakett, salvestised ja integratsioonid jäävad sellele kontole.';

  @override
  String get accountSignInConflictTitle => 'See sisselogimisviis on seotud teise kontoga';

  @override
  String get accountSignInConflictDetails =>
      'Oled endiselt sellele kontole sisse logitud. Igal Omi kontol on oma pakett, salvestised ja integratsioonid.';

  @override
  String get accountSignInMethodAdded => 'Sisselogimisviis lisatud';

  @override
  String get authFailedToLinkGoogle => 'Google\'iga sidumine ebaõnnestus, palun proovige uuesti.';

  @override
  String get authFailedToLinkApple => 'Apple\'iga sidumine ebaõnnestus, palun proovige uuesti.';

  @override
  String get onboardingBluetoothRequired => 'Seadmega ühenduse loomiseks on vajalik Bluetoothi luba.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs => 'Bluetoothi luba keelatud. Palun andke luba Süsteemieelistustes.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Bluetoothi loa olek: $status. Palun kontrollige Süsteemieelistusi.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Bluetoothi loa kontrollimine ebaõnnestus: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Teavituste luba keelatud. Palun andke luba Süsteemieelistustes.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Teavituste luba keelatud. Palun andke luba Süsteemieelistused > Teavitused.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Teavituste loa olek: $status. Palun kontrollige Süsteemieelistusi.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Teavituste loa kontrollimine ebaõnnestus: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Palun andke asukohaluba Seaded > Privaatsus ja turvalisus > Asukohateenused';

  @override
  String get onboardingMicrophoneRequired => 'Salvestamiseks on vajalik mikrofoni luba.';

  @override
  String get onboardingMicrophoneDenied =>
      'Mikrofoni luba keelatud. Palun andke luba Süsteemieelistused > Privaatsus ja turvalisus > Mikrofon.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Mikrofoni loa olek: $status. Palun kontrollige Süsteemieelistusi.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Mikrofoni loa kontrollimine ebaõnnestus: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Süsteemiheli salvestamiseks on vajalik ekraanipildi luba.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Ekraanipildi luba keelatud. Palun andke luba Süsteemieelistused > Privaatsus ja turvalisus > Ekraani salvestamine.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Ekraanipildi loa olek: $status. Palun kontrollige Süsteemieelistusi.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Ekraanipildi loa kontrollimine ebaõnnestus: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'Brauseri koosolekute tuvastamiseks on vajalik ligipääsetavuse luba.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Ligipääsetavuse loa olek: $status. Palun kontrollige Süsteemieelistusi.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Ligipääsetavuse loa kontrollimine ebaõnnestus: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Kaamera jäädvustamine pole sellel platvormil saadaval';

  @override
  String get msgCameraPermissionDenied => 'Kaamera luba keelatud. Palun lubage juurdepääs kaamerale';

  @override
  String msgCameraAccessError(String error) {
    return 'Viga kaamerale juurdepääsul: $error';
  }

  @override
  String get msgPhotoError => 'Viga foto tegemisel. Palun proovige uuesti.';

  @override
  String get msgMaxImagesLimit => 'Saate valida kuni 4 pilti';

  @override
  String msgFilePickerError(String error) {
    return 'Viga failivalija avamisel: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Viga piltide valimisel: $error';
  }

  @override
  String get msgPhotosPermissionDenied => 'Fotode luba keelatud. Palun lubage juurdepääs fotodele piltide valimiseks';

  @override
  String get msgSelectImagesGenericError => 'Viga piltide valimisel. Palun proovige uuesti.';

  @override
  String get msgMaxFilesLimit => 'Saate valida kuni 4 faili';

  @override
  String msgSelectFilesError(String error) {
    return 'Viga failide valimisel: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Viga failide valimisel. Palun proovige uuesti.';

  @override
  String get msgUploadFileFailed => 'Faili üleslaadimine ebaõnnestus, palun proovige hiljem uuesti';

  @override
  String get msgReadingMemories => 'Loen sinu mälestusi…';

  @override
  String get msgLearningMemories => 'Õpin sinu mälestustest…';

  @override
  String get msgUploadAttachedFileFailed => 'Manustatud faili üleslaadimine ebaõnnestus.';

  @override
  String captureRecordingError(String error) {
    return 'Salvestamisel ilmnes viga: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Salvestamine peatatud: $reason. Võimalik, et peate välised ekraanid uuesti ühendama või salvestamise taaskäivitama.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Mikrofoni luba on vajalik';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Andke mikrofoni luba Süsteemieelistustes';

  @override
  String get captureScreenRecordingPermissionRequired => 'Ekraani salvestamise luba on vajalik';

  @override
  String get captureDisplayDetectionFailed => 'Ekraani tuvastamine ebaõnnestus. Salvestamine peatatud.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Kehtetu helibaitide veebihaagi URL';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Kehtetu reaalajas transkriptsiooni veebihaagi URL';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Kehtetu loodud vestluse veebihaagi URL';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Kehtetu päeva kokkuvõtte veebihaagi URL';

  @override
  String get devModeSettingsSaved => 'Seaded salvestatud!';

  @override
  String get voiceFailedToTranscribe => 'Heli transkribeerimine ebaõnnestus';

  @override
  String get pdfTranscriptExport => 'Transkriptsiooni eksport';

  @override
  String get pdfConversationExport => 'Vestluse eksport';

  @override
  String pdfTitleLabel(String title) {
    return 'Pealkiri: $title';
  }

  @override
  String get conversationNewIndicator => 'Uus';

  @override
  String conversationPhotosCount(int count) {
    return '$count fotot';
  }

  @override
  String get mergingStatus => 'Ühendamine…';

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
    return '$count tund';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count tundi';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours tundi $mins min';
  }

  @override
  String timeDaySingular(int count) {
    return '$count päev';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count päeva';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days päeva $hours tundi';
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
  String get moveToFolder => 'Teisalda kausta';

  @override
  String get noFoldersAvailable => 'Kaustad pole saadaval';

  @override
  String get newFolder => 'Uus kaust';

  @override
  String get color => 'Värv';

  @override
  String get waitingForDevice => 'Ootan seadet…';

  @override
  String get saySomething => 'Ütle midagi…';

  @override
  String get initialisingSystemAudio => 'Süsteemiheli initsialiseerimine';

  @override
  String get stopRecording => 'Peata salvestus';

  @override
  String get continueRecording => 'Jätka salvestamist';

  @override
  String get initialisingRecorder => 'Salvestaja initsialiseerimine';

  @override
  String get pauseRecording => 'Peata salvestus';

  @override
  String get resumeRecording => 'Jätka salvestamist';

  @override
  String get noDailyRecapsYet => 'Päevaseid kokkuvõtteid veel pole';

  @override
  String get dailyRecapsDescription => 'Teie päevased kokkuvõtted ilmuvad siia pärast nende loomist';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Tuvastati suur ajavahe ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Tuvastati suured ajavahed ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health pole selles seadmes saadaval';

  @override
  String get downloadAudio => 'Laadi heli alla';

  @override
  String get audioDownloadSuccess => 'Heli on edukalt alla laaditud';

  @override
  String get audioDownloadFailed => 'Heli allalaadimine ebaõnnestus';

  @override
  String get downloadingAudio => 'Heli allalaadimine…';

  @override
  String get shareAudio => 'Jaga heli';

  @override
  String get preparingAudio => 'Heli ettevalmistamine';

  @override
  String get gettingAudioFiles => 'Helifailide hankimine…';

  @override
  String get downloadingAudioProgress => 'Heli allalaadimine';

  @override
  String get processingAudio => 'Heli töötlemine';

  @override
  String get combiningAudioFiles => 'Helifailide ühendamine…';

  @override
  String get audioReady => 'Heli on valmis';

  @override
  String get openingShareSheet => 'Jagamislehe avamine…';

  @override
  String get audioShareFailed => 'Jagamine ebaõnnestus';

  @override
  String get dailyRecaps => 'Päevased Kokkuvõtted';

  @override
  String get removeFilter => 'Eemalda Filter';

  @override
  String get categoryConversationAnalysis => 'Vestluste analüüs';

  @override
  String get categoryHealth => 'Tervis';

  @override
  String get categoryEducation => 'Haridus';

  @override
  String get categoryCommunication => 'Suhtlus';

  @override
  String get categoryEmotionalSupport => 'Emotsionaalne tugi';

  @override
  String get categoryProductivity => 'Tootlikkus';

  @override
  String get categoryEntertainment => 'Meelelahutus';

  @override
  String get categoryFinancial => 'Rahandus';

  @override
  String get categoryTravel => 'Reisimine';

  @override
  String get categorySafety => 'Turvalisus';

  @override
  String get categoryShopping => 'Ostlemine';

  @override
  String get categorySocial => 'Sotsiaalne';

  @override
  String get categoryNews => 'Uudised';

  @override
  String get categoryUtilities => 'Tööriistad';

  @override
  String get categoryOther => 'Muu';

  @override
  String get capabilityChat => 'Vestlus';

  @override
  String get capabilityConversations => 'Vestlused';

  @override
  String get capabilityExternalIntegration => 'Väline integratsioon';

  @override
  String get capabilityNotification => 'Teavitus';

  @override
  String get triggerAudioBytes => 'Heli baidid';

  @override
  String get triggerConversationCreation => 'Vestluse loomine';

  @override
  String get triggerTranscriptProcessed => 'Transkriptsioon töödeldud';

  @override
  String get actionCreateConversations => 'Loo vestlused';

  @override
  String get actionCreateMemories => 'Loo mälestused';

  @override
  String get actionReadConversations => 'Loe vestlusi';

  @override
  String get actionReadMemories => 'Loe mälestusi';

  @override
  String get actionReadTasks => 'Loe ülesandeid';

  @override
  String get scopeUserName => 'Kasutajanimi';

  @override
  String get scopeUserFacts => 'Kasutaja faktid';

  @override
  String get scopeUserConversations => 'Kasutaja vestlused';

  @override
  String get scopeUserChat => 'Kasutaja vestlus';

  @override
  String get capabilitySummary => 'Kokkuvõte';

  @override
  String get capabilityFeatured => 'Esiletõstetud';

  @override
  String get capabilityTasks => 'Ülesanded';

  @override
  String get capabilityIntegrations => 'Integratsioonid';

  @override
  String get categoryProductivityLifestyle => 'Tootlikkus ja elustiil';

  @override
  String get categorySocialEntertainment => 'Sotsiaalne ja meelelahutus';

  @override
  String get categoryProductivityTools => 'Tootlikkuse tööriistad';

  @override
  String get categoryPersonalWellness => 'Isiklik heaolu';

  @override
  String get rating => 'Hinnang';

  @override
  String get categories => 'Kategooriad';

  @override
  String get sortBy => 'Sorteeri';

  @override
  String get highestRating => 'Kõrgeim hinnang';

  @override
  String get lowestRating => 'Madalaim hinnang';

  @override
  String get resetFilters => 'Lähtesta filtrid';

  @override
  String get applyFilters => 'Rakenda filtrid';

  @override
  String get mostInstalls => 'Enim paigaldusi';

  @override
  String get couldNotOpenUrl => 'URL-i avamine ebaõnnestus. Palun proovige uuesti.';

  @override
  String get newTask => 'Uus ülesanne';

  @override
  String get viewAll => 'Vaata kõiki';

  @override
  String get expand => 'Laienda';

  @override
  String get addTask => 'Lisa ülesanne';

  @override
  String get addMcpServer => 'Lisa MCP server';

  @override
  String get connectExternalAiTools => 'Ühenda välised AI tööriistad';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return '$count tööriista edukalt ühendatud';
  }

  @override
  String get mcpSignInNeeded => 'See ühendus vajab uut sisselogimist.';

  @override
  String get mcpConnectionFailed => 'MCP serveriga ühendamine ebaõnnestus';

  @override
  String get authorizingMcpServer => 'Autoriseerimine…';

  @override
  String get whereDidYouHearAboutOmi => 'Kuidas sa meid leidsid?';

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
  String get friendWordOfMouth => 'Sõber';

  @override
  String get otherSource => 'Muu';

  @override
  String get pleaseSpecify => 'Palun täpsusta';

  @override
  String get event => 'Sündmus';

  @override
  String get coworker => 'Kolleeg';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Helifail ei ole esitamiseks saadaval';

  @override
  String get audioPlaybackFailed => 'Heli esitamine ebaõnnestus. Fail võib olla rikutud või puududa.';

  @override
  String get connectionGuide => 'Ühendamisjuhend';

  @override
  String get iveDoneThis => 'Olen seda teinud';

  @override
  String get pairNewDevice => 'Sidu uus seade';

  @override
  String get dontSeeYourDevice => 'Ei näe oma seadet?';

  @override
  String get reportAnIssue => 'Teata probleemist';

  @override
  String get pairingTitleOmi => 'Lülitage Omi sisse';

  @override
  String get pairingDescOmi =>
      'Vajutage nuppu, kuni Omi vibreerib. Punane tuli tähendab, et seade on sisse lülitatud ja paarimiseks valmis.';

  @override
  String get pairingTitleOmiDevkit => 'Lülitage Omi DevKit sidumisrežiimi';

  @override
  String get pairingDescOmiDevkit => 'Vajutage nuppu üks kord sisselülitamiseks. LED vilgub sidumisrežiimis lillana.';

  @override
  String get pairingTitleOmiGlass => 'Lülitage Omi Glass sisse';

  @override
  String get pairingDescOmiGlass => 'Vajutage ja hoidke külgnuppu 3 sekundit sisselülitamiseks.';

  @override
  String get pairingTitlePlaudNote => 'Lülitage Plaud Note sidumisrežiimi';

  @override
  String get pairingDescPlaudNote =>
      'Vajutage ja hoidke külgnuppu 2 sekundit. Punane LED vilgub, kui seade on sidumiseks valmis.';

  @override
  String get pairingTitleBee => 'Lülitage Bee sidumisrežiimi';

  @override
  String get pairingDescBee => 'Vajutage nuppu 5 korda järjest. Tuli hakkab vilkuma siniselt ja roheliselt.';

  @override
  String get pairingTitleLimitless => 'Lülitage Limitless sidumisrežiimi';

  @override
  String get pairingDescLimitless =>
      'Kui mõni tuli põleb, vajutage üks kord ja seejärel vajutage ja hoidke all, kuni seade näitab roosat valgust, seejärel vabastage.';

  @override
  String get pairingTitleFriendPendant => 'Lülitage Friend Pendant sidumisrežiimi';

  @override
  String get pairingDescFriendPendant =>
      'Vajutage ripatsil olevat nuppu selle sisselülitamiseks. See lülitub automaatselt sidumisrežiimi.';

  @override
  String get pairingTitleFieldy => 'Lülitage Fieldy sidumisrežiimi';

  @override
  String get pairingDescFieldy => 'Vajutage ja hoidke seadet all, kuni ilmub valgus, et seda sisse lülitada.';

  @override
  String get pairingTitleAppleWatch => 'Ühendage Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Installige ja avage Omi rakendus oma Apple Watchis, seejärel puudutage rakenduses Ühenda.';

  @override
  String get pairingTitleNeoOne => 'Lülitage Neo One sidumisrežiimi';

  @override
  String get pairingDescNeoOne => 'Vajutage ja hoidke toitenuppu, kuni LED vilgub. Seade on leitav.';

  @override
  String get downloadingFromDevice => 'Seadmest allalaadimine';

  @override
  String get reconnectingToInternet => 'Internetiga uuesti ühendamine…';

  @override
  String uploadingToCloud(int current, int total) {
    return '$current/$total üleslaadimine';
  }

  @override
  String get processingOnServer => 'Töötlemine serveris…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Töötlemine… $current/$total segmenti';
  }

  @override
  String get processedStatus => 'Töödeldud';

  @override
  String get corruptedStatus => 'Rikutud';

  @override
  String nPending(int count) {
    return '$count ootel';
  }

  @override
  String nProcessed(int count) {
    return '$count töödeldud';
  }

  @override
  String get synced => 'Sünkroonitud';

  @override
  String get noPendingRecordings => 'Ootel salvestisi pole';

  @override
  String get noProcessedRecordings => 'Töödeldud salvestisi pole veel';

  @override
  String get pending => 'Ootel';

  @override
  String whatsNewInVersion(String version) {
    return 'Mis on uut versioonis $version';
  }

  @override
  String get addToYourTaskList => 'Lisada oma ülesannete loendisse?';

  @override
  String get failedToCreateShareLink => 'Jagamislingi loomine ebaõnnestus';

  @override
  String get deleteGoal => 'Kustuta eesmärk';

  @override
  String get deviceUpToDate => 'Teie seade on ajakohane';

  @override
  String get wifiConfiguration => 'WiFi seadistamine';

  @override
  String get wifiConfigurationSubtitle => 'Sisestage WiFi andmed, et seade saaks püsivara alla laadida.';

  @override
  String get networkNameSsid => 'Võrgu nimi (SSID)';

  @override
  String get enterWifiNetworkName => 'Sisestage WiFi võrgu nimi';

  @override
  String get enterWifiPassword => 'Sisestage WiFi parool';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Siin on, mida ma sinust tean';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'See kaart uueneb, kui Omi õpib teie vestlustest.';

  @override
  String get apiEnvironment => 'API keskkond';

  @override
  String get production => 'Tootmine';

  @override
  String get staging => 'Testkeskkond';

  @override
  String get switchRequiresRestart => 'Vahetamine nõuab rakenduse taaskäivitamist';

  @override
  String get switchApiConfirmTitle => 'Vaheta API keskkonda';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Lülituda keskkonnale $environment? Peate rakenduse sulgema ja uuesti avama, et muudatused jõustuksid.';
  }

  @override
  String get switchAndRestart => 'Lülita';

  @override
  String get stagingDisclaimer =>
      'Testkeskkond võib olla ebastabiilne, ebaühtlase jõudlusega ja andmed võivad kaduda. Ainult testimiseks.';

  @override
  String get apiEnvSavedRestartRequired => 'Salvestatud. Sulgege ja avage rakendus uuesti, et muudatused rakenduks.';

  @override
  String get shared => 'Jagatud';

  @override
  String get onlyYouCanSeeConversation => 'Ainult teie saate seda vestlust näha';

  @override
  String get anyoneWithLinkCanView => 'Igaüks, kellel on link, saab vaadata';

  @override
  String get tasksCleanTodayTitle => 'Puhastada tänased ülesanded?';

  @override
  String get tasksCleanTodayMessage => 'See eemaldab ainult tähtajad';

  @override
  String get tasksOverdue => 'Tähtaja ületanud';

  @override
  String get phoneCallsWithOmi => 'Koned Omiga';

  @override
  String get phoneCallsSubtitle => 'Helistage reaalajas transkriptsiooniga';

  @override
  String get phoneSetupStep1Title => 'Kinnitage oma telefoninumber';

  @override
  String get phoneSetupStep1Subtitle => 'Helistame teile kinnitamiseks';

  @override
  String get phoneSetupStep2Title => 'Sisestage kinnituskood';

  @override
  String get phoneSetupStep2Subtitle => 'Luhike kood, mille sisestate kone ajal';

  @override
  String get phoneSetupStep3Title => 'Hakake oma kontaktidele helistama';

  @override
  String get phoneSetupStep3Subtitle => 'Sisseehitatud otsetranskriptsiooniga';

  @override
  String get phoneGetStarted => 'Alusta';

  @override
  String get callRecordingConsentDisclaimer => 'Kone salvestamine voib teie jurisdiktsioonis nousoleku nousolekut';

  @override
  String get enterYourNumber => 'Sisestage oma number';

  @override
  String get phoneNumberCallerIdHint => 'Parast kinnitamist saab see teie helistaja ID-ks';

  @override
  String get phoneNumberHint => 'Telefoninumber';

  @override
  String get failedToStartVerification => 'Kinnitamise alustamine ebaonnestus';

  @override
  String get phoneContinue => 'Jatka';

  @override
  String get verifyYourNumber => 'Kinnitage oma number';

  @override
  String get answerTheCallFrom => 'Vasta konesle numbrilt';

  @override
  String get onTheCallEnterThisCode => 'Kone ajal sisestage see kood';

  @override
  String get followTheVoiceInstructions => 'Jargige haaljuhiseid';

  @override
  String get statusCalling => 'Helistamine…';

  @override
  String get statusCallInProgress => 'Kone pooleli';

  @override
  String get statusVerifiedLabel => 'Kinnitatud';

  @override
  String get statusCallMissed => 'Vastamata kone';

  @override
  String get statusTimedOut => 'Aeg otsas';

  @override
  String get phoneTryAgain => 'Proovi uuesti';

  @override
  String get phonePageTitle => 'Telefon';

  @override
  String get phoneContactsTab => 'Kontaktid';

  @override
  String get phoneKeypadTab => 'Klaviatuur';

  @override
  String get grantContactsAccess => 'Andke juurdepaus oma kontaktidele';

  @override
  String get phoneAllow => 'Luba';

  @override
  String get phoneSearchHint => 'Otsi';

  @override
  String get phoneNoContactsFound => 'Kontakte ei leitud';

  @override
  String get phoneEnterNumber => 'Sisestage number';

  @override
  String get failedToStartCall => 'Kone alustamine ebaonnestus';

  @override
  String get callStateConnecting => 'Uhendamine…';

  @override
  String get callStateRinging => 'Heliseb…';

  @override
  String get callStateEnded => 'Kone loppenud';

  @override
  String get callStateFailed => 'Kone ebaonnestus';

  @override
  String get transcriptPlaceholder => 'Transkriptsioon ilmub siia…';

  @override
  String get phoneUnmute => 'Eemalda vaigistus';

  @override
  String get phoneMute => 'Vaigista';

  @override
  String get phoneSpeaker => 'Kolar';

  @override
  String get phoneEndCall => 'Lopeta';

  @override
  String get phoneCallSettingsTitle => 'Kone seaded';

  @override
  String get showPhoneCallButtonTitle => 'Kuva kõnenuppu';

  @override
  String get showPhoneCallButtonDesc => 'Kuva telefonikõne nupp avakuval';

  @override
  String get yourVerifiedNumbers => 'Teie kinnitatud numbrid';

  @override
  String get verifiedNumbersDescription => 'Kui helistate kellelegi, naevad nad seda numbrit';

  @override
  String get noVerifiedNumbers => 'Kinnitatud numbreid pole';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Kustuta $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Helistamiseks peate uuesti kinnitama';

  @override
  String get phoneDeleteButton => 'Kustuta';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Kinnitatud ${minutes}m tagasi';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Kinnitatud ${hours}t tagasi';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Kinnitatud ${days}p tagasi';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Kinnitatud $date';
  }

  @override
  String get verifiedFallback => 'Kinnitatud';

  @override
  String get callAlreadyInProgress => 'Kone on juba pooleli';

  @override
  String get failedToGetCallToken => 'Tokeni hankimine ebaonnestus. Kinnitage esmalt oma number.';

  @override
  String get failedToInitializeCallService => 'Koneteenuse kaivitamine ebaonnestus';

  @override
  String get speakerLabelYou => 'Teie';

  @override
  String get speakerLabelUnknown => 'Tundmatu';

  @override
  String get showDailyScoreOnHomepage => 'Kuva päevapunktid avalehel';

  @override
  String get showTasksOnHomepage => 'Kuva ülesanded avalehel';

  @override
  String get phoneCallsUnlimitedOnly => 'Telefonikõned Omi kaudu';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Tehke kõnesid Omi kaudu ja saage reaalajas transkriptsioon, automaatsed kokkuvõtted ja palju muud.';

  @override
  String get phoneCallsUpsellFeature1 => 'Iga kõne reaalajas transkriptsioon';

  @override
  String get phoneCallsUpsellFeature2 => 'Automaatsed kõnekokkuvõtted ja ülesanded';

  @override
  String get phoneCallsUpsellFeature3 => 'Saajad näevad teie pärisnumbrit, mitte juhuslikku';

  @override
  String get phoneCallsUpgradeButton => 'Uuenda Piiramatuks';

  @override
  String get phoneCallsMaybeLater => 'Võib-olla hiljem';

  @override
  String get deleteSynced => 'Kustuta sünkroniseeritud';

  @override
  String get deletePending => 'Kustuta ootel olevad';

  @override
  String get deleteAll => 'Kustuta kõik';

  @override
  String nFiles(int count) {
    return '$count salvestist';
  }

  @override
  String get manageStorage => 'Halda salvestusruumi';

  @override
  String get phoneKeypad => 'Klahvistik';

  @override
  String get phoneHideKeypad => 'Peida klahvistik';

  @override
  String get fairUsePolicy => 'Õiglane kasutus';

  @override
  String get fairUseLoadError => 'Õiglase kasutuse olekut ei õnnestunud laadida. Palun proovige uuesti.';

  @override
  String get fairUseStatusNormal => 'Teie kasutus on tavapiirides.';

  @override
  String get fairUseStageNormal => 'Tavaline';

  @override
  String get fairUseStageWarning => 'Hoiatus';

  @override
  String get fairUseStageThrottle => 'Piiratud';

  @override
  String get fairUseStageRestrict => 'Keelatud';

  @override
  String get fairUseSpeechUsage => 'Kõne kasutus';

  @override
  String get fairUseToday => 'Täna';

  @override
  String get fairUse3Day => '3-päevane periood';

  @override
  String get fairUseWeekly => 'Nädalane periood';

  @override
  String get fairUseAboutTitle => 'Õiglase kasutuse kohta';

  @override
  String get fairUseAboutBody =>
      'Omi on mõeldud isiklikeks vestlusteks, koosolekuteks ja reaalajas suhtluseks. Kasutust mõõdetakse kõnelemisele kulutatud ajaga, mitte ühendatud ajaga. Kui su kasutus on tavapärasest isiklikust kasutusest oluliselt suurem, saad enne hoiatuse. Pideva tõsise kasutamise korral võib transkriptsioon aeglustuda või piirduda.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef kopeeritud';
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
  String get transcriptionPaused => 'Salvestamine, taasühendamine';

  @override
  String get transcriptionPausedReconnecting => 'Salvestamine jätkub — ühenduse taastamine transkriptsiooniga…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Õiglane kasutus: $status';
  }

  @override
  String get improveConnectionTitle => 'Ühenduse parandamine';

  @override
  String get improveConnectionContent =>
      'Oleme parandanud, kuidas Omi jääb teie seadmega ühendusse. Selle aktiveerimiseks minge seadme teabe lehele, puudutage \"Katkesta seadme ühendus\" ja ühendage seade uuesti.';

  @override
  String get improveConnectionAction => 'Selge';

  @override
  String clockSkewWarning(int minutes) {
    return 'Teie seadme kell erineb ~$minutes min. Kontrollige kuupäeva ja kellaaja seadeid.';
  }

  @override
  String get omisStorage => 'Omi salvestusruum';

  @override
  String get phoneStorage => 'Telefoni salvestusruum';

  @override
  String get cloudStorage => 'Pilvsalvestus';

  @override
  String get howSyncingWorks => 'Kuidas sünkroonimine töötab';

  @override
  String get noSyncedRecordings => 'Sünkroonitud salvestusi veel pole';

  @override
  String get recordingsSyncAutomatically => 'Salvestised sünkroonitakse automaatselt — tegevust pole vaja.';

  @override
  String get filesDownloadedUploadedNextTime => 'Juba allalaaditud failid laaditakse üles järgmisel korral.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count vestlust loodud',
      one: '1 vestlus loodud',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Puudutage vaatamiseks';

  @override
  String get syncFailed => 'Sünkroonimine ebaõnnestus';

  @override
  String get keepSyncing => 'Jätka sünkroonimist';

  @override
  String get cancelSyncQuestion => 'Tühista sünkroonimine?';

  @override
  String get phoneStorageDesc =>
      'Kui Omi uuesti ühendub, kantakse salvestised automaatselt teie telefoni enne üleslaadimist.';

  @override
  String get cloudStorageDesc =>
      'Pärast üleslaadimist töödeldakse ja transkribeeritakse teie salvestised. Vestlused on saadaval minuti jooksul.';

  @override
  String get tipKeepPhoneNearby => 'Hoidke telefon lähedal kiiremaks sünkroonimiseks';

  @override
  String get tipStableInternet => 'Stabiilne internet kiirendab pilveüleslaadimist';

  @override
  String get tipAutoSync => 'Salvestised sünkroonitakse automaatselt';

  @override
  String get storageSection => 'Salvestusruum';

  @override
  String get permissions => 'Õigused';

  @override
  String get permissionEnabled => 'Lubatud';

  @override
  String get permissionEnable => 'Luba';

  @override
  String get permissionsPageDescription =>
      'Omi kasutab neid, et ühenduda sinu seadmega, salvestada heli, töötada taustal, saata meeldetuletusi ja märkida, kus vestlused toimusid.';

  @override
  String get permissionsRequiredDescription =>
      'Omi vajab mõningaid õigusi, et korralikult töötada. Palun anna need jätkamiseks.';

  @override
  String get permissionsSetupTitle => 'Saage parim kogemus';

  @override
  String get permissionsChangeAnytime => 'Saate neid igal ajal muuta jaotises Seaded > Õigused';

  @override
  String get location => 'Asukoht';

  @override
  String get microphone => 'Mikrofon';

  @override
  String get whyAreYouCanceling => 'Miks tühistate?';

  @override
  String get cancelReasonSubtitle => 'Kas saate meile öelda, miks lahkute?';

  @override
  String get cancelReasonTooExpensive => 'Liiga kallis';

  @override
  String get cancelReasonNotUsing => 'Ei kasuta piisavalt';

  @override
  String get cancelReasonMissingFeatures => 'Puuduvad funktsioonid';

  @override
  String get cancelReasonAudioQuality => 'Heli/transkriptsiooni kvaliteet';

  @override
  String get cancelReasonBatteryDrain => 'Aku tühjenemise mured';

  @override
  String get cancelReasonFoundAlternative => 'Leidsin alternatiivi';

  @override
  String get cancelReasonOther => 'Muu';

  @override
  String get tellUsMore => 'Rääkige meile rohkem (valikuline)';

  @override
  String get cancelReasonDetailHint => 'Hindame igasugust tagasisidet…';

  @override
  String get justAMoment => 'Üks hetk, palun';

  @override
  String get cancelConsequencesSubtitle => 'Soovitame tungivalt uurida oma teisi võimalusi tühistamise asemel.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Teie plaan jääb aktiivseks kuni $date. Pärast seda viiakse teid üle tasuta versioonile piiratud funktsioonidega.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Sinu tasuta prooviperiood kestab kuni $date. Enne seda sa midagi ei maksa.';
  }

  @override
  String get keepMyTrial => 'Jäta prooviperiood alles';

  @override
  String get ifYouCancel => 'Kui tühistate:';

  @override
  String get cancelConsequenceNoAccess => 'Pilvetranskriptsioon on piiratud tasuta paketi kuutundidega.';

  @override
  String get cancelConsequenceBattery => 'Pärast tasuta pilvetunde saad transkribeerida toetatud telefonis.';

  @override
  String get cancelConsequenceSpeakers => 'Ei tunne teisi inimesi hääle järgi ära.';

  @override
  String get confirmAndCancel => 'Kinnita ja tühista';

  @override
  String get cancelConsequencePhoneCalls => 'Puudub reaalajas telefonikõnede transkriptsioon';

  @override
  String get feedbackTitleTooExpensive => 'Milline hind sobiks teile?';

  @override
  String get feedbackTitleMissingFeatures => 'Milliseid funktsioone teil puudu on?';

  @override
  String get feedbackTitleAudioQuality => 'Milliseid probleeme kogesite?';

  @override
  String get feedbackTitleBatteryDrain => 'Rääkige meile akuprobleemidest';

  @override
  String get feedbackTitleFoundAlternative => 'Millele lähete üle?';

  @override
  String get feedbackTitleNotUsing => 'Mis paneks teid Omi rohkem kasutama?';

  @override
  String get feedbackSubtitleTooExpensive => 'Teie tagasiside aitab meil leida õige tasakaalu.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Ehitame alati — see aitab meil prioriteete seada.';

  @override
  String get feedbackSubtitleAudioQuality => 'Tahaksime mõista, mis läks valesti.';

  @override
  String get feedbackSubtitleBatteryDrain => 'See aitab meie riistvarameeskonnal paraneda.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Tahaksime teada, mis teie tähelepanu köitis.';

  @override
  String get feedbackSubtitleNotUsing => 'Tahame muuta Omi teile kasulikumaks.';

  @override
  String get deviceDiagnostics => 'Seadme diagnostika';

  @override
  String get signalStrength => 'Signaali tugevus';

  @override
  String get connectionUptime => 'Tööaeg';

  @override
  String get reconnections => 'Taasühendused';

  @override
  String get disconnectHistory => 'Katkestuste ajalugu';

  @override
  String get noDisconnectsRecorded => 'Katkestusi pole registreeritud';

  @override
  String get diagnostics => 'Diagnostika';

  @override
  String get waitingForData => 'Andmete ootel…';

  @override
  String get liveRssiOverTime => 'Reaalajas RSSI ajas';

  @override
  String get noRssiDataYet => 'RSSI andmeid veel pole';

  @override
  String get collectingData => 'Andmete kogumine…';

  @override
  String get cleanDisconnect => 'Puhas katkestus';

  @override
  String get connectionTimeout => 'Ühenduse ajalõpp';

  @override
  String get remoteDeviceTerminated => 'Kaugseade katkestas ühenduse';

  @override
  String get pairedToAnotherPhone => 'Seotud teise telefoniga';

  @override
  String get linkKeyMismatch => 'Lingivõtme mittevastavus';

  @override
  String get connectionFailed => 'Ühendamine ebaõnnestus';

  @override
  String get appClosed => 'Rakendus suletud';

  @override
  String get manualDisconnect => 'Käsitsi katkestus';

  @override
  String lastNEvents(int count) {
    return 'Viimased $count sündmust';
  }

  @override
  String get signal => 'Signaal';

  @override
  String get battery => 'Aku';

  @override
  String get excellent => 'Suurepärane';

  @override
  String get good => 'Hea';

  @override
  String get fair => 'Rahuldav';

  @override
  String get weak => 'Nõrk';

  @override
  String gattError(String code) {
    return 'GATT viga ($code)';
  }

  @override
  String get batteryHistory => 'Aku';

  @override
  String get noBatteryDataYet => 'Aku andmed puuduvad';

  @override
  String get day => 'Päev';

  @override
  String get week => 'Nädal';

  @override
  String get rollbackToStableFirmware => 'Tagasi stabiilsele püsivarale';

  @override
  String get rollbackConfirmTitle => 'Taastada püsivara?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'See asendab teie praeguse püsivara uusima stabiilse versiooniga ($version). Teie seade taaskäivitub pärast värskendust.';
  }

  @override
  String get stableFirmware => 'Stabiilne püsivara';

  @override
  String get fetchingStableFirmware => 'Uusima stabiilse püsivara toomine…';

  @override
  String get noStableFirmwareFound => 'Teie seadmele ei leitud stabiilset püsivara versiooni.';

  @override
  String get installStableFirmware => 'Paigalda stabiilne püsivara';

  @override
  String get alreadyOnStableFirmware => 'Teil on juba uusim stabiilne versioon.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration heli salvestatud kohapeal';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Laadin üles $duration heli transkribeerimiseks…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Üleslaadimist proovitakse uuesti… $duration heli on sinu telefonis alles';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Üleslaadimine ebaõnnestus — $duration heli on sinu telefonis alles. Uuesti proovimiseks puuduta.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Üleslaadimine ebaõnnestus — $duration heli on sinu telefonis alles.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Kuulan… siia ilmub transkriptsioon.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Salvestamine võrguühenduseta — transkriptsioon jõuab järele, kui oled taas võrgus.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Transkribeerimine pole saadaval — salvestamine jätkub ja sinu heli salvestatakse.';

  @override
  String get captureNoAudioFromPendant => 'Ripatsist ei tule heli';

  @override
  String get capturing => 'Salvestamine';

  @override
  String get capturingPhotos => 'Fotode jäädvustamine';

  @override
  String get willSyncAutomatically => 'sünkroniseeritakse automaatselt';

  @override
  String get enableLocationTitle => 'Luba asukoht';

  @override
  String get enableLocationDescription => 'Asukoha luba on vajalik läheduses olevate Bluetooth-seadmete leidmiseks.';

  @override
  String get voiceRecordingFound => 'Salvestis leitud';

  @override
  String get transcriptionConnecting => 'Transkriptsiooni ühendamine…';

  @override
  String get transcriptionReconnecting => 'Transkriptsiooni uuesti ühendamine…';

  @override
  String get transcriptionUnavailable => 'Transkriptsioon pole saadaval';

  @override
  String get audioOutput => 'Heliväljund';

  @override
  String get firmwareWarningTitle => 'Oluline: Lugege enne uuendamist';

  @override
  String get firmwareFormatWarning =>
      'See püsivara vormindab SD-kaardi. Palun veenduge, et kõik võrguühenduseta andmed on enne uuendamist sünkroniseeritud.\n\nKui näete pärast selle versiooni installimist vilkuvat punast tuld, ärge muretsege. Ühendage seade lihtsalt rakendusega ja see peaks muutuma siniseks. Punane tuli tähendab, et seadme kell pole veel sünkroniseeritud.';

  @override
  String get continueAnyway => 'Jätka';

  @override
  String get tasksClearCompleted => 'Kustuta lõpetatud';

  @override
  String get tasksSelectAll => 'Vali kõik';

  @override
  String tasksDeleteSelected(int count) {
    return 'Kustuta $count ülesanne(t)';
  }

  @override
  String get tasksMarkComplete => 'Märgitud lõpetatuks';

  @override
  String get appleHealthManageNote =>
      'Omi kasutab Apple Health\'i juurdepääsuks Apple\'i HealthKit\'i raamistikku. Juurdepääsu saate igal ajal tühistada iOS\'i seadetes.';

  @override
  String get appleHealthConnectCta => 'Ühenda Apple Health\'iga';

  @override
  String get appleHealthDisconnectCta => 'Katkesta ühendus Apple Health\'iga';

  @override
  String get appleHealthConnectedBadge => 'Ühendatud';

  @override
  String get appleHealthFeatureChatTitle => 'Vestle oma tervisest';

  @override
  String get appleHealthFeatureChatDesc => 'Küsi Omilt oma sammude, une, pulsi ja treeningute kohta.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Ainult lugemisõigus';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi ei kirjuta kunagi Apple Health\'i ega muuda teie andmeid.';

  @override
  String get appleHealthFeatureSecureTitle => 'Turvaline sünkroonimine';

  @override
  String get appleHealthFeatureSecureDesc => 'Teie Apple Health\'i andmed sünkroonitakse privaatselt teie Omi kontoga.';

  @override
  String get appleHealthDeniedTitle => 'Apple Health\'i juurdepääs keelatud';

  @override
  String get appleHealthDeniedBody =>
      'Omil pole luba teie Apple Health\'i andmete lugemiseks. Lubage see: iOS Seaded → Privaatsus ja turvalisus → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Miks sa lahkud?';

  @override
  String get deleteFlowReasonSubtitle => 'Sinu tagasiside aitab meil Omi kõigi jaoks paremaks muuta.';

  @override
  String get deleteReasonPrivacy => 'Privaatsusprobleemid';

  @override
  String get deleteReasonNotUsing => 'Ei kasuta seda piisavalt';

  @override
  String get deleteReasonMissingFeatures => 'Puuduvad funktsioonid, mida vajan';

  @override
  String get deleteReasonTechnicalIssues => 'Liiga palju tehnilisi probleeme';

  @override
  String get deleteReasonFoundAlternative => 'Kasutan midagi muud';

  @override
  String get deleteReasonTakingBreak => 'Teen lihtsalt pausi';

  @override
  String get deleteReasonOther => 'Muu';

  @override
  String get deletePauseInsteadTitle => 'Kas peatada Omi selle asemel?';

  @override
  String get deletePauseInsteadSubtitle => 'Peata salvestamine ja säilita kõik. Võid igal ajal tagasi tulla.';

  @override
  String get deletePauseRecordingLine => 'Salvestamine peatub. Sinu äraoleku ajal midagi uut ei salvestata.';

  @override
  String get deletePauseKeepLine => 'Sinu mälestused, vestlused ja rakendused jäävad täpselt nii, nagu need on.';

  @override
  String get deletePauseReturnLine =>
      'Jääd sisselogituks. Jätka salvestamist igal ajal. Sinu tellimus jätkub muutumatult.';

  @override
  String get pauseOmiButton => 'Peata Omi';

  @override
  String get continueDeletingButton => 'Jätka kustutamist';

  @override
  String get deleteFlowFeedbackTitle => 'Räägi rohkem';

  @override
  String get deleteFlowFeedbackSubtitle => 'Mis oleks pannud Omi sinu jaoks toimima?';

  @override
  String get deleteFlowFeedbackHint => 'Valikuline — sinu mõtted aitavad meil paremat toodet ehitada.';

  @override
  String get deleteFlowConfirmTitle => 'Kas kustutada oma konto?';

  @override
  String get deleteFlowConfirmSubtitle => 'Seda ei saa tagasi võtta, isegi mitte kasutajatoe abil.';

  @override
  String get deleteConsequenceSubscription => 'Kõik aktiivsed tellimused tühistatakse.';

  @override
  String get deleteConsequenceNoRecovery => 'Sinu kontot ei saa taastada — isegi mitte tugi.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Sul on $count salvestist, mida alles töödeldakse. Nende kustutamisel kaotad need.',
      one: 'Sul on 1 salvestis, mida alles töödeldakse. Selle kustutamisel kaotad selle.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Logi konto taastamiseks $days päeva jooksul uuesti sisse.',
      one: 'Logi konto taastamiseks 1 päeva jooksul uuesti sisse.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Kinnitamiseks tipi DELETE';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Kustuta konto jäädavalt';

  @override
  String get keepMyAccount => 'Säilita minu konto';

  @override
  String get deleteAccountFailed => 'Sinu kontot ei õnnestunud kustutada. Palun proovi uuesti.';

  @override
  String get planUpdate => 'Plaani uuendus';

  @override
  String get upgradeYourPlan => 'Uuenda oma plaani';

  @override
  String get youAreOnAPaidPlan => 'Oled tasulisel plaanil.';

  @override
  String get chatTitle => 'Vestlus';

  @override
  String get chatMessages => 'sõnumit';

  @override
  String get unlimitedChatThisMonth => 'Piiramatu arv vestlussõnumeid sel kuul';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used / $limit arvutuseelarvet kasutatud';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used / $limit sõnumit kasutatud sel kuul';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit kasutatud';
  }

  @override
  String get chatLimitReachedUpgrade => 'Vestluse limiit täis. Uuenda rohkemate sõnumite jaoks.';

  @override
  String get chatLimitReachedTitle => 'Vestluse limiit täis';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Oled kasutanud $used oma $limitDisplay plaanist $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Lähtestub $count päeva pärast';
  }

  @override
  String resetsInHours(int count) {
    return 'Lähtestub $count tunni pärast';
  }

  @override
  String get resetsSoon => 'Lähtestub peagi';

  @override
  String get upgradePlan => 'Uuenda plaani';

  @override
  String get billingMonthly => 'Kuine';

  @override
  String get billingYearly => 'Aastane';

  @override
  String savePercent(int percent) {
    return 'Säästa ~$percent%';
  }

  @override
  String get popular => 'Populaarne';

  @override
  String get currentPlan => 'Praegune';

  @override
  String neoSubtitle(int count) {
    return '$count küsimust kuus';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count küsimust kuus';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Vestlus: $used / $limit kasutatud sel kuul';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Vestlus: $used kasutatud sel kuul';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Vestlus: $used / $limit sõnumit sel kuul';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Vestlus: $used sõnumit sel kuul';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Olete saavutanud oma igakuise limiidi. Uuendage, et jätkata Omiga piiranguteta vestlemist.';

  @override
  String get voiceResponseAudio => 'Loe Omi vastus ette';

  @override
  String get voiceResponseMode => 'Hääleline vastus';

  @override
  String get voiceResponseModeTitle => 'Millal vastuseid ette lugeda';

  @override
  String get voiceResponseOff => 'Väljas';

  @override
  String get voiceResponseHeadphonesOnly => 'Ainult kõrvaklapid';

  @override
  String get voiceResponseAlways => 'Alati';

  @override
  String get agreeAndContinue => 'Nõustun ja jätka';

  @override
  String get startVoiceRecording => 'Alusta häälsalvestust';

  @override
  String get startCallRecording => 'Alusta kõne salvestamist';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Häälrežiim';

  @override
  String get quickActionAskOmi => 'Küsi Omilt midagi';

  @override
  String get record => 'Salvesta';

  @override
  String get stop => 'Peata';

  @override
  String get recordWithPhoneMic => 'Salvesta telefoni mikrofoniga';

  @override
  String get recordWithPhoneMicSubtitle => 'Salvesta ja transkribeeri selle telefoni mikrofoniga';

  @override
  String get phoneCall => 'Telefonikõne';

  @override
  String get phoneCallSubtitle => 'Salvesta kõne reaalajas transkriptsiooniga';

  @override
  String get searchActionItems => 'Otsi ülesandeid';

  @override
  String get selectActionItems => 'Vali mitu';

  @override
  String chooseExportDestination(int count) {
    return 'Ekspordi $count üksus(t) asukohta…';
  }

  @override
  String get bulkExportInProgress => 'Eksportimine…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Eksporditi $count asukohta $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Eksporditi $success/$total asukohta $platform';
  }

  @override
  String get showCompletedTasks => 'Kuva lõpetatud';

  @override
  String get hideCompletedTasks => 'Peida lõpetatud';

  @override
  String get selectAllTasksMenu => 'Vali kõik';

  @override
  String get connectTaskAppToExport => 'Eksportimiseks ühendage Seadetes ülesannete rakendus';

  @override
  String get connectAction => 'Ühenda';

  @override
  String get deselectAllTasksMenu => 'Tühista kõigi valik';

  @override
  String get bulkExportAlreadyExported => 'Kõik valitud ülesanded on juba eksporditud';

  @override
  String get bulkDeleteFailed => 'Ülesandeid ei õnnestunud kustutada. Palun proovi uuesti.';

  @override
  String get deleteRecap => 'Kustuta kokkuvõte';

  @override
  String get deleteRecapConfirmTitle => 'Kustutada see kokkuvõte?';

  @override
  String get deleteRecapConfirmBody =>
      'Kokkuvõte eemaldatakse jäädavalt. Selle päeva algsed vestlused jäävad puutumata.';

  @override
  String get deleteRecapAction => 'Kustuta';

  @override
  String get recapDeletedSnackbar => 'Kokkuvõte kustutatud';

  @override
  String get recapDeleteFailed => 'Kokkuvõtet ei saanud kustutada. Proovi hiljem uuesti.';

  @override
  String get syncStatusBackedUp => 'Varundatud';

  @override
  String get syncStatusBackingUp => 'Sünkroonimine…';

  @override
  String get syncStatusWaiting => 'Ootab sünkroonimist';

  @override
  String get syncStatusAutoUploadOff => 'Automaatne üleslaadimine on väljas';

  @override
  String get autoUploadOffCustomStt =>
      'Automaatne üleslaadimine on väljas, sest kasutate oma transkriptsiooniteenust. „Sünkrooni“ saadab need salvestised Omi-sse.';

  @override
  String get autoUploadOffAutoSync =>
      'Automaatne üleslaadimine on väljas, sest „Automaatne sünkroonimine“ on välja lülitatud. „Sünkrooni“ saadab need salvestised Omi-sse.';

  @override
  String get syncStatusRetrying => 'Töötlemine ebaõnnestus — proovin uuesti';

  @override
  String get syncStatusFailed => 'Üleslaadimine ebaõnnestus';

  @override
  String get syncStatusFileUnavailable => 'Fail pole saadaval';

  @override
  String get noRecordingsYet => 'Salvestisi veel pole';

  @override
  String get syncInProgress => 'Sünkroonimine käib';

  @override
  String get syncStatusUploaded => 'Üles laaditud · töödeldakse Omis';

  @override
  String get deleteWhileProcessingTitle => 'Töötlemine veel käib';

  @override
  String get deleteWhileProcessingMessage =>
      'See salvestis on juba üles laaditud ja Omi töötleb seda. Siin kustutamine eemaldab telefoni koopia. Kui töötlemine ebaõnnestub, ei saa Omi sellest telefonist uuesti proovida.';

  @override
  String get syncCardAllBackedUp => 'Kõik salvestused sünkroonitud';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count salvestust on sünkroonimiseks valmis',
      one: '1 salvestus on sünkroonimiseks valmis',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Töötlemine Omis…';

  @override
  String get syncCardWaitingInternet => 'Ootan internetiühendust';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count salvestist vajab tähelepanu',
      one: '1 salvestis vajab tähelepanu',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Salvestised kantakse sinu seadmest sellesse telefoni ja salvestatakse kohapeal ning seejärel laaditakse üles Omi serverisse, kus need transkribeeritakse ja muudetakse vestlusteks.';

  @override
  String get syncStepUpload => 'Sünkrooni';

  @override
  String get syncStepUploadDesc => 'Sinu salvestis saadetakse Omi serverisse';

  @override
  String get syncStepProcess => 'Transkribeerimine';

  @override
  String get syncStepProcessDesc => 'Omi muudab heli vestluseks';

  @override
  String get syncStepBackedUp => 'Vestlus on valmis';

  @override
  String get syncStepBackedUpDesc => 'Leiad selle jaotisest Vestlused';

  @override
  String get syncFailureFootnote =>
      'Kui töötlemine ebaõnnestub, proovitakse salvestist järgmise sünkroonimise käigus automaatselt uuesti.';

  @override
  String get syncStatusConversationCreated => 'Vestlus loodud';

  @override
  String get syncCardUploadingTitle => 'Üleslaadimine Omisse';

  @override
  String get syncCardDownloadingTitle => 'Allalaadimine sinu seadmest';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'Sinu seadmes';

  @override
  String get syncStatusDownloadingFromDevice => 'Allalaadimine sinu seadmest';

  @override
  String get noSyncedRecordingsYet => 'Sünkroonitud salvestisi pole veel';

  @override
  String get morePaymentMethodsComingSoon => 'Peagi rohkem makseviise';

  @override
  String get syncProcessingBackgroundHint => 'See jätkub taustal — võite sellelt ekraanilt lahkuda.';

  @override
  String get syncCardRateLimited => 'Õiglase kasutuse piir on saavutatud — sünkroonimine jätkub automaatselt';

  @override
  String get syncCardThrottlePaused => 'Sünkroonimine on korraks peatatud — see jätkub automaatselt';

  @override
  String get syncCardBackendBusy => 'Üleslaadimine on praegu peatatud';

  @override
  String get syncCardPausedOnPhone => 'Sinu heli on selles telefonis salvestatud.';

  @override
  String get unableToDetermineFirmwareVersion => 'Praeguse püsivara versiooni ei õnnestunud tuvastada';

  @override
  String get applyCodeToCurrentPlan => 'Rakenda praegusele paketile';

  @override
  String get monthlyProCodeOnly => 'See kood on Omi Pro kuupaketi jaoks.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Kood rakendati sinu praegusele paketile.',
        'refused': 'Seda koodi ei saa rakendada. Kontrolli koodi ja nõutavat paketti.',
        'conflict': 'Koodi on juba kasutatud või paketil on juba soodustus.',
        'rateLimited': 'Liiga palju katseid. Oota ja proovi hiljem uuesti.',
        'other': 'Koodi ei saanud rakendada. Proovi uuesti.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Sooduskood';

  @override
  String get enterPromoCode => 'Sisestage sooduskood';

  @override
  String get invalidPromotionCode => 'Kehtetu sooduskood.';

  @override
  String get backgroundModeTitle => 'Taustarežiim';

  @override
  String get backgroundModeDescription => 'Hoia oma Omi salvestamas ka siis, kui rakendus on täielikult suletud.';

  @override
  String get backgroundModeUnavailable =>
      'Taustarežiim pole saadaval, sest ühtegi ühilduvat seadet pole ühendatud. Selle funktsiooni kasutamiseks ühenda Omi, OpenGlass või Friend Pendant seade.';

  @override
  String get regenerateRecap => 'Loo kokkuvõte uuesti';

  @override
  String get recapRegeneratedSnackbar => 'Kokkuvõte loodi uuesti';

  @override
  String get recapRegenerateFailed => 'Kokkuvõtet ei õnnestunud uuesti luua. Proovi hiljem uuesti.';

  @override
  String get recapRegenerateCooldown => 'Palun oota mõni sekund enne uuesti loomist.';

  @override
  String get recapRegenerateNoConversations => 'Selle päeva jaoks pole vestlusi, mida kokku võtta.';

  @override
  String get syncCustomSttWarningTitle => 'Sünkroonimine kasutab Omi transkriptsiooni';

  @override
  String get syncCustomSttWarningMessage =>
      'Kasutate oma transkriptsiooniteenust. Nende salvestiste sünkroonimine transkribeerib need Omi serverites ja need arvestatakse teie paketi transkriptsioonilimiidi sisse.';

  @override
  String get transcribeLaterTitle => 'Transkribeeri hiljem';

  @override
  String get transcribeLaterDescription =>
      'Salvesta kohe, transkribeeri siis, kui soovid. Seni jääb heli sinu telefoni.';

  @override
  String get transcribeLaterNote =>
      'Töötab telefoni mikrofoni ning Omi ja Limitless seadmetega. Heli jääb sinu telefoni seni, kuni otsustad selle üles laadida.';

  @override
  String get transcribeLaterStorageFull =>
      'Sinu telefonis on vähe mäluruumi, seega salvestamine on peatatud. Vabasta ruumi või laadi salvestised üles, siis jätkub salvestamine automaatselt.';

  @override
  String get recordingMode => 'Salvestusrežiim';

  @override
  String get captureModeLater => 'Hiljem';

  @override
  String get captureModeLiveDescription => 'Transkribeeri reaalajas, kui räägid.';

  @override
  String get captureModeLaterDescription => 'Salvesta heli kohe ja transkribeeri, millal soovid.';

  @override
  String get unmute => 'Tühista vaigistus';

  @override
  String get newRecording => 'Uus salvestus';

  @override
  String get transcribeLaterPaused => 'Peatatud — heli ei salvestata';

  @override
  String get memoryThisDevice => 'See seade';

  @override
  String get memoryThisIphone => 'See iPhone';

  @override
  String get memoryThisPhone => 'See telefon';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Kuidas Omi\'t kasutada';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Esita Omile küsimus';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Vajuta nuppu üks kord, esita küsimus ja vajuta lõpetamiseks uuesti';

  @override
  String get deviceOnboardingProcessingQuestion => 'Mõtlen…';

  @override
  String get deviceOnboardingListening => 'Kuulan…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Lülita välja';

  @override
  String get deviceOnboardingTurnOnTitle => 'Lülita sisse';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Hoia nuppu 3 sekundit all';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Vajuta nuppu, et see uuesti sisse lülitada';

  @override
  String get deviceOnboardingHoldButtonHint => 'Hoia nuppu kindlalt all, kuni tuli kustub';

  @override
  String get deviceOnboardingStatusConnected => 'Ühendatud';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Ühendatud!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Ühendus katkenud';

  @override
  String get deviceOnboardingStatusTurningOff => 'Lülitan välja…';

  @override
  String get deviceRecordingAfterSetup => 'Pärast seadistamist vajuta salvestamiseks kaks korda Omi nuppu.';

  @override
  String get deviceRecordingAutomatic => 'Alati sees';

  @override
  String get deviceRecordingAutomaticHint => 'Omi salvestab automaatselt.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Me ei saanud kinnitada, kas Omi salvestab. Kontrollige oma ühendust ja proovige uuesti.';

  @override
  String get deviceRecordingChoiceTitle => 'Millal peaks Omi salvestama?';

  @override
  String get deviceRecordingOnDemand => 'Vajaduse korral';

  @override
  String get deviceRecordingOnDemandHint =>
      'Kui telefon on ühendatud, vajuta salvestamise alustamiseks või peatamiseks kaks korda Omi nuppu.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Kohanda topeltkoputust';

  @override
  String get deviceOnboardingEndConversation => 'Lõpeta vestlus';

  @override
  String get deviceOnboardingEndConversationDesc => 'Salvestab selle vestluse ja alustab uut';

  @override
  String get deviceOnboardingMuteUnmute => 'Vaigista / Taasta heli';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Lülita mikrofon sisse või välja';

  @override
  String get deviceOnboardingStarConversation => 'Märgi käimasolev vestlus tähega';

  @override
  String get deviceOnboardingStarConversationDesc => 'Märgi vestlus oluliseks';

  @override
  String get deviceOnboardingSingleTapHint => 'See oli üks koputus — proovi koputada kaks korda kiiresti!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Proovi kohe! Koputa oma Omile kaks korda';

  @override
  String get deviceOnboardingContinue => 'Jätka';

  @override
  String get deviceOnboardingFinish => 'Lõpeta';

  @override
  String get deviceOnboardingIntroTitle => 'Tutvu oma Omiga';

  @override
  String get deviceOnboardingIntroSubtitle => 'Lühike praktiline tutvustus.';

  @override
  String get deviceOnboardingIntroDuration => 'Umbes 2 minutit';

  @override
  String quoteJumpToTime(String duration) {
    return 'Mine ajale $duration';
  }

  @override
  String get quoteShowSources => 'Näita allikaid';

  @override
  String get jumpToLatestMessage => 'Hüppa uusima sõnumi juurde';

  @override
  String get latest => 'Uusim';

  @override
  String get flashFirmware => 'Installi püsivara';

  @override
  String get pendantRecordingTitle => 'Salvestamine ripatsil';

  @override
  String get pendantRecordingNote =>
      'Sinu ripats salvestab iseseisvalt. Salvestised sünkroonitakse telefoniga, kui rakendus on avatud.';

  @override
  String get pendantSyncingRecordings => 'Ripatsi salvestiste sünkroonimine…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes min salvestatud';
  }

  @override
  String get pendantStorageAlmostFull => 'Ripatsi mälu on peaaegu täis — hoia rakendus avatud, et sünkroonida.';

  @override
  String get connectRayBanMeta => 'Ühenda Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Kasuta oma Ray-Ban Meta prille Omi jäädvustusseadmena vestluste ja visuaalse konteksti jaoks. Omi avab Meta AI rakenduse, et sinu prillid siduda.';

  @override
  String get raybanMetaOpenMetaAI => 'Ühenda Meta AI kaudu';

  @override
  String get raybanMetaWaitingForMetaAI => 'Lõpeta ühendamine Meta AI rakenduses ja tule siis siia tagasi.';

  @override
  String get raybanMetaCheckAgain => 'Kontrolli uuesti';

  @override
  String get raybanMetaAllowCamera => 'Luba prillide kaamera';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi kasutab sinu prillide kaamerat, et lisada vestlustele fotosid. Võid selle vahele jätta ja kasutada ainult heli.';

  @override
  String get raybanMetaSkipForNow => 'Jäta praegu vahele';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta ainult heli režiim';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'See Omi versioon saab kasutada sinu prillide mikrofoni Bluetoothi kaudu. Fotode jäädvustamiseks on vaja Omi Meta arendajaversiooni.';

  @override
  String get raybanMetaMusicPauseNote => 'Sinu telefoni muusika peatub, kui prillide mikrofon on kasutusel.';

  @override
  String get raybanMetaContinue => 'Jätka';

  @override
  String get raybanMetaCapturePhoto => 'Jäädvusta foto';

  @override
  String get raybanMetaPhotoRequested => 'Foto taotletud — see ilmub sinu vestlusesse.';

  @override
  String get raybanMetaMicrophoneReady => 'Mikrofon on valmis';

  @override
  String get raybanMetaImageCaptureReady => 'Pildistamine on valmis';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Pole saadaval ainult heli režiimis';

  @override
  String get raybanMetaCamera => 'Kaamera';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Viga Ray-Ban Metaga ühendamisel: $error';
  }

  @override
  String get deviceStorageTitle => 'Seadme salvestusruum';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% täis';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used / $total kasutatud';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free vaba';
  }

  @override
  String get deviceStorageNearlyFull => 'Seade on peaaegu täis — sünkroonige ruumi vabastamiseks.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Ühendus puudub – salvestatakse lokaalselt. See transkribeeritakse, kui oled taas võrgus.';

  @override
  String get dataEncryptedBanner =>
      'Sinu andmed on vaikimisi kaitstud tugeva krüptimisega ja sina kontrollid, kuidas neid salvestatakse ja kasutatakse.';

  @override
  String get sttModelAccuracy => 'Täpsus';

  @override
  String get whisperModelSizeBase => 'Baas';

  @override
  String get cloudTranscription => 'Pilves transkriptsioon';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Kustuta mudel';

  @override
  String get deleteOnDeviceModelConfirm => 'Kas kustutada see mudel?';

  @override
  String get onDeviceModelDownloaded => 'Alla laaditud';

  @override
  String get sttModelFaster => 'Kiirem';

  @override
  String get sttFilterAuto => 'Automaatne';

  @override
  String get sttModelHigher => 'Kõrgem';

  @override
  String get whisperModelSizeLarge => 'Suur';

  @override
  String get sttModelLower => 'Madalam';

  @override
  String get whisperModelSizeMedium => 'Keskmine';

  @override
  String get onDeviceModelDeleted => 'Mudel kustutatud';

  @override
  String get onDeviceModelDownloadFailed => 'Mudeli allalaadimine ebaõnnestus';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Whisperi mudeli allalaadimine ebaõnnestus. Palun proovi uuesti.';

  @override
  String get onDeviceModelDownloadSuccess => 'Mudel alla laaditud';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Whisperi mudel laaditi edukalt alla';

  @override
  String get onDeviceModelSize => 'Mudeli suurus';

  @override
  String get sttNone => 'Puudub';

  @override
  String get onDeviceTranscription => 'Seadmes transkriptsioon';

  @override
  String get onDeviceTranscriptionDesc => 'Transkriptsioon töödeldakse kohapeal sinu seadmes';

  @override
  String get sttModelSlower => 'Aeglasem';

  @override
  String get whisperModelSizeSmall => 'Väike';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Kõne tekstiks teisendaja';

  @override
  String get speechToTextProviderDesc => 'Vali transkriptsiooniks kasutatav teenus';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Kiirus';

  @override
  String get whisperModelSizeTiny => 'Pisike';

  @override
  String get transcriptionLanguage => 'Transkriptsiooni keel';

  @override
  String get transcriptionLanguageDesc => 'Vali kõne transkriptsiooni keel';

  @override
  String get whisperModel => 'Whisper mudel';

  @override
  String get whisperModelDesc => 'Vali seadmes transkriptsiooni mudel';

  @override
  String get downgradeToFreemiumTitle => 'Kas minna üle tasuta plaanile?';

  @override
  String get downgradeLimitationsHeading => 'Sind ootavad ees järgmised piirangud:';

  @override
  String get downgradeLimitBattery => '7x suurem akukulu';

  @override
  String get downgradeLimitQuality => '30% madalam transkriptsiooni kvaliteet';

  @override
  String get downgradeLimitDelay => '5–7 sekundi pikkune viivitus';

  @override
  String get downgradeLimitSpeakers => 'Kõnelejaid ei saa tuvastada';

  @override
  String get downgradeAnyway => 'Alanda siiski';

  @override
  String get googleCalendarNotConnected => 'Google Kalender pole ühendatud';

  @override
  String get googleCalendarConnectPrompt => 'Ühenda oma Google Kalender, et siduda vestlusi kalendrisündmustega.';

  @override
  String linkedToEvent(String title) {
    return 'Seotud sündmusega „$title“';
  }

  @override
  String get failedToLinkCalendarEvent => 'Kalendrisündmuse sidumine ebaõnnestus';

  @override
  String get thanksForYourFeedback => 'Täname tagasiside eest!';

  @override
  String get copyMessage => 'Kopeeri sõnum';

  @override
  String get searchSettings => 'Otsi seadetest';

  @override
  String get errorLoadingAudio => 'Heli laadimine ebaõnnestus';

  @override
  String get rayBanMetaMicPickerTitle => 'Valige Ray-Ban Meta mikrofon';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Valige prillide Bluetooth-mikrofon. Muusika peatub, kui Omi seda kasutab.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Bluetooth-mikrofone ei leitud. Ühendage prillid iPhone\'i seadetes ja proovige uuesti.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth-mikrofone ei saanud laadida. Kontrollige, kas Bluetooth on sisse lülitatud, ja proovige uuesti.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Selle mikrofoniga ei saanud ühendust luua. Veenduge, et see oleks iPhone\'i seadetes ühendatud.';

  @override
  String get syncStatusTooOld => 'Sünkroonimiseks liiga vana — Omi ei saa seda vastu võtta';

  @override
  String get planSheetChooseYourPlan => 'Vali endale sobiv pakett.';

  @override
  String get availableOnMacMobileWeb => 'Saadaval Macis, mobiilis ja veebis';

  @override
  String get popularBadge => 'POPULAARNE';

  @override
  String get worksOnDesktop => 'Töötab arvutis';

  @override
  String get noDesktopAccess => 'Ei tööta arvutis';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months kuud / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count kuud tasuta',
      one: '1 kuu tasuta',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro => 'Omi on tasuta, kuid tasuta versioonil on piirangud, mis mõjutavad sinu kogemust:';

  @override
  String get downgradeLimitDelayNotRealTime => '5–7 sekundi viivitus (mitte reaalajas)';

  @override
  String get downgradeToFreemiumAction => 'Mine üle tasuta versioonile';

  @override
  String get getFreeUnlimitedAccess => 'Saa Omi Pro tasuta';

  @override
  String get shareDataForTraining => 'Jaga andmeid treenimiseks';

  @override
  String get yourRequestUnderReview => 'Sinu taotlus on läbivaatamisel';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Päivitys vaaditaan';

  @override
  String get accountCutoverUpdateRequiredMessage => 'Asenna uusin Omi-sovellus jatkaaksesi tilin siirron jälkeen.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Siirto käynnissä';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Tiliäsi siirretään. Tuoteominaisuudet on keskeytetty, kunnes siirto valmistuu.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Tilisi on huollossa siirron peruutuksen jälkeen. Uudempaa dataa voi olla eristettynä.';

  @override
  String get accountCutoverOpenStore => 'Avaa kauppa';

  @override
  String chatScopeAbout(String title) {
    return 'Teave: $title';
  }

  @override
  String get askAboutThisConversation => 'Küsi selle kohta';

  @override
  String get sendRawAudioToOmi => 'Saada töötlemata heli Omisse';

  @override
  String get sendRawAudioToOmiDescription =>
      'Kui lülitad selle välja, ei saadeta enam koos sinu teenusepakkuja transkriptsiooniga reaalajas helikoopiat. Häälküsimused ja muud funktsioonid võivad endiselt Omile heli saata.';

  @override
  String get findDevice => 'Leia';

  @override
  String get diagnosticsShareFailed => 'Diagnostikat ei õnnestunud jagada. Proovi uuesti.';

  @override
  String get appDisabledTitle => 'See rakendus on välja lülitatud ja seda ei saa paigaldada.';

  @override
  String get appDisabledWebhookFailures => 'Selle lõpp-punkt ebaõnnestus 72 tundi järjest, seega saatmine peatati.';

  @override
  String get appDisabledGeneric => 'Omi lülitas selle välja.';

  @override
  String get appDisabledOwnerHint =>
      'Paranda kõigepealt lõpp-punkt — uuesti sisselülitamisel kontrollitakse iga seadistatud URL uuesti.';

  @override
  String get appReEnable => 'Lülita uuesti sisse';

  @override
  String get appReEnableFailedTitle => 'Uuesti sisselülitamine ebaõnnestus';

  @override
  String get appReEnableFailedBody => 'Seda rakendust ei õnnestunud uuesti sisse lülitada. Proovi uuesti.';

  @override
  String appDisabledOn(String date) {
    return 'Välja lülitatud $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Viimane viga: $error.';
  }

  @override
  String get prerecordedTranscript => 'Eelsalvestatud';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant salvestab endiselt, seega salvestatud heli ei saa üle kanda. Salvestamise peatamiseks vajuta Pendanti nuppu ja sünkrooni uuesti.';

  @override
  String get pendantFullSyncBlocked =>
      'Pendanti mälu on täis ja see on endiselt salvestusrežiimis, seega salvestatud heli ei saa üle kanda. Salvestamise peatamiseks vajuta Pendanti nuppu ja seejärel sünkrooni uuesti.';

  @override
  String speechProfileOwnerTitle(String name) {
    return '$name: hääleprofiil';
  }

  @override
  String get play => 'Esita';

  @override
  String get redo => 'Salvesta uuesti';

  @override
  String get answerWithYourVoice => 'Vasta oma häälega:';

  @override
  String get speechProfileTopicLocation => 'Kus sa elad?';

  @override
  String get speechProfileTopicWork => 'Mis tööd sa teed?';

  @override
  String get speechProfileTopicGoal => 'Mis on sinu pikaajaline eesmärk?';

  @override
  String get transcriptionNoAudio => 'Transkriptsioon ei saa heli';

  @override
  String get tapPlusToStartRecording => 'Salvestamise alustamiseks puuduta salvestusnuppu';

  @override
  String get chatBlockTask => 'Ülesanne';

  @override
  String get chatBlockGoal => 'Eesmärk';

  @override
  String get chatBlockConversation => 'Vestlus';

  @override
  String get chatBlockMemory => 'Mälestus';

  @override
  String get chatBlockPerson => 'Isik';

  @override
  String get chatBlockUndone => 'Tühistatud';

  @override
  String get chatBlockUndoFailed => 'Seda muudatust ei õnnestunud tühistada';

  @override
  String get chatBlockQuestion => 'Küsimus';

  @override
  String get chatBlockOpenInGoals => 'Ava eesmärkides';

  @override
  String get chatBlockOpenConversation => 'Ava vestlus';

  @override
  String get chatBlockOpenInMemories => 'Ava mälestustes';

  @override
  String get chatBlockUnavailable => 'Pole enam saadaval';

  @override
  String get chatBlockRecommendedNextSteps => 'Soovitatud järgmised sammud';

  @override
  String get couldNotLoadMemories => 'Mälestusi ei õnnestunud laadida';

  @override
  String get couldNotLoadKnowledgeGraph => 'Teadmiste graafi ei õnnestunud laadida';

  @override
  String get speechToTextUnavailableDesc =>
      'Kõne tekstiks teisendamine pole praegu saadaval. Kontrolli internetiühendust ja seadme kõnetuvastuse seadeid ning proovi uuesti.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Et Omi teaks, milline hääl on sinu oma — räägi ükskõik millest umbes 5 sekundit.';

  @override
  String get home => 'Avaleht';

  @override
  String get failedToUpdateBaselineStatus => 'Seda mälestust ei õnnestunud uuendada. Proovi uuesti.';

  @override
  String get unstarConversation => 'Eemalda vestluselt tärn';

  @override
  String get moreOptions => 'Rohkem valikuid';

  @override
  String get filterByDate => 'Filtreeri kuupäeva järgi';

  @override
  String get memoryGraph => 'Mälude graaf';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Hääl on tuvastamiseks valmis',
        'saved_sample_awaiting_embedding': 'Näidis salvestatud, hääle töötlemine on ootel',
        'not_learned': 'Hääl pole õpitud',
        'other': 'Hääle olek teadmata',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Märgi ka selle kõneleja hilisem kõne';

  @override
  String get updateSummaryWithNewNames => 'Uuenda kokkuvõtet uute nimedega';

  @override
  String get syncStatusUnsupportedAudio => 'Heli ei õnnestunud lugeda — sünkroonimine pole võimalik';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Mida sa minu heaks teha saad?',
        'goal': 'Aita mul eesmärk seada',
        'activity': 'Tee kokkuvõte minu hiljutisest tegevusest',
        'improve': 'Kuidas saan end parandada?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Järgmisel nädalal';

  @override
  String get clearSearch => 'Tühjenda otsing';

  @override
  String get filterBySpeaker => 'Filtreeri kõneleja järgi';

  @override
  String get notNow => 'Mitte praegu';

  @override
  String get discard => 'Loobu';

  @override
  String get keepEditing => 'Jätka muutmist';

  @override
  String get discardChangesTitle => 'Kas loobuda muudatustest?';

  @override
  String get discardChangesMessage => 'Salvestamata muudatused lähevad kaotsi.';

  @override
  String get pause => 'Paus';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kas kustutada $count vestlust?',
      one: 'Kas kustutada 1 vestlus?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Kustutatakse ka seotud ülesanded, helisalvestised ja mälestused. Sinu kirjutatud või muudetud mälestused jäävad alles.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count vestlust kustutatud',
      one: '1 vestlus kustutatud',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count vestlust teisaldatud',
      one: '1 vestlus teisaldatud',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Vestlusi ei saanud teisaldada';

  @override
  String discardedConversationTitle(String duration) {
    return 'Loobutud · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Siin kuvatakse salvestatud vestlused. Esimese salvestamiseks puuduta avalehel salvestusnuppu.';

  @override
  String get conversationMap => 'Vestluste kaart';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count vestlust',
      one: '1 vestlus',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ülesannet',
      one: '1 ülesanne',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => '10 sekundit tagasi';

  @override
  String get skipForward10Seconds => '10 sekundit edasi';

  @override
  String get failedToShareRecap => 'Kokkuvõtet ei saanud jagada';

  @override
  String get captureOfflineBuffering => 'Võrguühenduseta, puhverdamine';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Võrguühenduseta, puhverdamine · $minutes min';
  }

  @override
  String get memoryDetailsTitle => 'Mälestus';

  @override
  String get editMemoryTitle => 'Muuda mälestust';

  @override
  String get newMemoryTitle => 'Uus mälestus';

  @override
  String get memoryReadOnlyHint => 'Seda mälestust hoitakse ajaloona ja seda ei saa muuta.';

  @override
  String get openConversation => 'Ava vestlus';

  @override
  String get memoryGraphTitle => 'Mälestuste graaf';

  @override
  String get memoryReviewTitle => 'Mida ma täna õppisin';

  @override
  String get memoryReviewRight => 'Õige';

  @override
  String get memoryReviewWrong => 'Vale';

  @override
  String get memoryReviewFix => 'Paranda';

  @override
  String get memoryReviewConfirmed => 'Kinnitatud.';

  @override
  String get memoryReviewDropped => 'Eemaldatud sinu mälestustest.';

  @override
  String get memoryReviewUpdated => 'Uuendatud.';

  @override
  String get memoryReviewSaveFailed => 'Salvestamine ebaõnnestus, proovi uuesti';

  @override
  String get indentTask => 'Taanda';

  @override
  String get outdentTask => 'Vähenda taanet';

  @override
  String get goalDeleted => 'Eesmärk kustutatud';

  @override
  String get sharedTasksAcceptFailed =>
      'Neid ülesandeid ei saanud vastu võtta. Võib-olla oled selle jagamise juba vastu võtnud.';

  @override
  String get pausePlayback => 'Paus';

  @override
  String get deleteSample => 'Kustuta näidis';

  @override
  String get deletePersonTitle => 'Kas kustutada isik?';

  @override
  String get deletePersonLabel => 'Kustuta isik';

  @override
  String get noPeopleYet => 'Isikuid veel pole';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kas kustutada $count ülesannet?',
      one: 'Kas kustutada 1 ülesanne?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ülesannet',
      one: '1 ülesanne',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Sul on $count lõpetamata ülesannet',
      one: 'Sul on 1 lõpetamata ülesanne',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Sinu loendisse lisati $count ülesannet',
      one: 'Sinu loendisse lisati 1 ülesanne',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Lisa $count ülesannet',
      one: 'Lisa 1 ülesanne',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ülesannet',
      one: '1 ülesannet',
    );
    return '$name jagas $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Eksporditud rakendusse $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Tähtaeg $date';
  }

  @override
  String get linkEvent => 'Seo sündmus';

  @override
  String get noCalendarEventsNearby => 'Selle aja ümbruses ei leitud kalendrisündmusi.';

  @override
  String get suggestedEvent => 'Soovitatud';

  @override
  String get openInGoogleCalendar => 'Ava Google\'i kalendris';

  @override
  String get shareWithAttendees => 'Jaga osalejatega';

  @override
  String get unlinkCalendarEvent => 'Eemalda kalendrisündmuse seos';

  @override
  String meetingNotesSubject(String title) {
    return 'Märkmed: $title';
  }

  @override
  String get previousResult => 'Eelmine tulemus';

  @override
  String get nextResult => 'Järgmine tulemus';

  @override
  String get playFromHere => 'Esita siit';

  @override
  String get shareConversationQuestion => 'Kas jagada vestlust?';

  @override
  String get conversationTasksEmptyMessage => 'Selle vestluse ülesanded ilmuvad siia.';

  @override
  String get noPendingTasks => 'Ootel ülesandeid pole';

  @override
  String nCompleted(int count) {
    return '$count tehtud';
  }

  @override
  String get identifySpeaker => 'Tuvasta kõneleja';

  @override
  String get couldNotLoadCheckout => 'Makselehte ei õnnestunud laadida. Kontrolli ühendust ja proovi uuesti.';

  @override
  String get phoneFreeCallLimitReached => 'Tasuta kõnede kuulimiit on täis. See lähtestub järgmisel kuul.';

  @override
  String get couldNotLoadImportHistory => 'Impordiajalugu ei õnnestunud laadida';

  @override
  String get phoneCallButton => 'Helista';

  @override
  String get searchContacts => 'Otsi kontakte';

  @override
  String get phoneContactsAccessTitle => 'Luba juurdepääs kontaktidele';

  @override
  String get phoneSelectCountryTitle => 'Vali riik';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Kinnitatud numbreid pole';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Kinnita oma number, et Omi kaudu helistada.';

  @override
  String get phoneDeleteNumberFailed => 'Seda numbrit ei õnnestunud kustutada';

  @override
  String get forgetDeviceConfirmTitle => 'Kas unustada seade?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi lõpetab selle seadmega ühendumise.';

  @override
  String get deviceForgottenMessage => 'Seade unustatud';

  @override
  String get unpairDeviceConfirmTitle => 'Kas tühistada seadme sidumine?';

  @override
  String get rollBack => 'Taasta';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Omi seadme diagnostika';

  @override
  String get diagnosticsFailBadge => 'Ebaõnnestus';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'taasühendatud $duration pärast';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}p';
  }

  @override
  String durationAgo(String duration) {
    return '$duration tagasi';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Järgib sinu põhikeelt';

  @override
  String get creatorPayouts => 'Loojate väljamaksed';

  @override
  String get sttLanguageOverride => 'Muuda';

  @override
  String get sttUsePrimaryLanguage => 'Kasuta põhikeelt';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'See teenusepakkuja ei toeta keelt $language, seega kasutatakse keelt $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Tuvastatud RAM: $ram GB. Soovitatav miinimum: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Tuvastatud mudel: $model (vanem kui iPhone XS). Seadmesisene tuvastus võib olla aeglasem.';
  }

  @override
  String get copyLogs => 'Kopeeri logid';

  @override
  String get openProviderDocs => 'Ava dokumentatsioon';

  @override
  String get getApiKey => 'Hangi API-võti';

  @override
  String get showApiKey => 'Näita API-võtit';

  @override
  String get hideApiKey => 'Peida API-võti';

  @override
  String removeVocabularyWord(String word) {
    return 'Eemalda $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count sõna',
      one: '1 sõna',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Sel kuul on jäänud $remaining tasuta kõnet $limit-st';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Sel kuul on jäänud $remaining tasuta kõnet $limit-st · kuni $minutes min igaüks';
  }

  @override
  String get appCreators => 'Rakenduste loojad';

  @override
  String get homeScreen => 'Avakuva';

  @override
  String get phoneCalls => 'Telefonikõned';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Jätab enne transkriptsiooni vaikse heli vahele, et kulusid vähendada.';

  @override
  String get flashCustomFirmware => 'Paigalda kohandatud püsivara';

  @override
  String get flashCustomFirmwareDescription => 'Paigalda kohandatud püsivara järke';

  @override
  String get selectFirmwareZip => 'Vali püsivara ZIP-fail';

  @override
  String get customFirmwareWarning =>
      'Kohandatud püsivara võib seadme kasutuskõlbmatuks muuta. Veendu, et see on kehtiv Omi püsivara järk, ja ära katkesta ühendust uuendamise ajal.';

  @override
  String get firmwareFlashed => 'Püsivara paigaldatud';

  @override
  String get deviceWillRestart => 'Seade taaskäivitub.';

  @override
  String get exportFailedTryAgain => 'Eksport ebaõnnestus. Proovi uuesti.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Seade: $deviceName';
  }

  @override
  String get keepSubscription => 'Jäta tellimus alles';

  @override
  String get couldNotLoadPage => 'Lehte ei õnnestunud laadida. Kontrolli ühendust ja proovi uuesti.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Samm $current/$total';
  }

  @override
  String get sharedTasksLinkExpired => 'Neid jagatud ülesandeid ei leitud või link on aegunud.';

  @override
  String get sharedTasksUnknownSender => 'Keegi';

  @override
  String get allow => 'Luba';

  @override
  String get permissionAllowed => 'Lubatud';

  @override
  String get permissionBlockedHint => 'Seadetes välja lülitatud. Selle kasutamiseks luba see seal.';

  @override
  String get useDifferentAccount => 'Kasuta teist kontot';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Samm $current/$total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Lase Omil mõned päevad töötada. Sinu vestlused, mälestused ja ülesanded hakkavad täienema.';

  @override
  String get cantFindDeviceHint =>
      'Ei leia seadet? Veendu, et see on sisse lülitatud ja telefoni lähedal, ning otsi uuesti.';

  @override
  String get scanAgain => 'Otsi uuesti';

  @override
  String get howToPair => 'Kuidas siduda';

  @override
  String get contactSupportAction => 'Võta toega ühendust';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName on võrguühenduseta. Vajuta selle nuppu äratamiseks ja proovi uuesti.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Aku $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'Värskenda OmiGlassi püsivara';

  @override
  String get deviceConnecting => 'Ühendamine…';

  @override
  String get recordOptionsTip => 'Nõuanne: telefonikõne salvestamiseks puuduta salvestusnupul olevat noolt.';

  @override
  String get firmwareUpdateFailedTitle => 'Värskendamine ebaõnnestus';

  @override
  String get firmwareUpdateFailedMessage =>
      'Värskendus ei lõppenud. Seadmel on endiselt praegune püsivara ja seda on ohutu kasutada. Hoia see laetuna ja telefoni lähedal ning proovi uuesti.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Värskendust ei õnnestunud alla laadida ja seadet ei muudetud. Kontrolli internetiühendust ja proovi uuesti.';

  @override
  String get firmwareBatteryUnavailable =>
      'Aku laetuse tase pole veel saadaval. Oota veidi ja ühenda seade uuesti, kui see ei muutu.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Aku on $level%. Lae seade enne värskendamist vähemalt 30%-ni.';
  }

  @override
  String get startUpdate => 'Alusta värskendamist';

  @override
  String get otaNotSupported => 'Seda püsivara ei saa Wi-Fi kaudu värskendada.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Seadmega $deviceName ei saanud ühendust. Hoia see sisse lülitatuna ja lähedal ning proovi uuesti.';
  }

  @override
  String get otaUpdateUnavailable => 'See värskendus pole praegu saadaval. Proovi hiljem uuesti.';

  @override
  String get otaStarting => 'Värskenduse alustamine…';

  @override
  String get otaStartFailed =>
      'Värskendust ei õnnestunud alustada. Kontrolli Wi-Fi nime ja parooli ning proovi uuesti.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName taaskäivitub uue püsivaraga.';
  }

  @override
  String get otaUpdateCancelled => 'Värskendus tühistati';

  @override
  String get cancelUpdate => 'Tühista värskendus';

  @override
  String get otaKeepNearby => 'Hoia seade värskenduse ajal sisse lülitatuna ja lähedal ning ära sulge rakendust.';

  @override
  String get otaWifiConnecting => 'Wi-Fi-ga ühendamine…';

  @override
  String get otaWifiConnected => 'Wi-Fi-ga ühendatud';

  @override
  String get otaWifiFailed => 'Wi-Fi-ga ei õnnestunud liituda. Kontrolli võrgu nime ja parooli.';

  @override
  String get otaDownloadFailed => 'Püsivara allalaadimine ebaõnnestus. Kontrolli Wi-Fi-ühendust ja proovi uuesti.';

  @override
  String get otaInstallFailed => 'Installimine ebaõnnestus. Seadmel on endiselt praegune püsivara.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName on värskendatud ja taaskäivitub ise.';
  }

  @override
  String get showPassword => 'Näita parooli';

  @override
  String get hidePassword => 'Peida parool';

  @override
  String get appNotFoundOrRemoved => 'See rakendus ei ole enam saadaval';

  @override
  String get startupFailedTitle => 'Omi käivitamine ebaõnnestus';

  @override
  String get startupFailedMessage =>
      'Omi käivitamisel läks midagi valesti. Kontrolli oma ühendust ja proovi seejärel uuesti.';

  @override
  String get startupFailedConfigMessage =>
      'Selles Omi versioonis on seadistusprobleem. See ei ole sinu seadme viga. Võta ühendust toega ja lisa allolevad üksikasjad.';

  @override
  String get discardRecordingTitle => 'Kas loobuda salvestusest?';

  @override
  String get discardRecordingMessage => 'Sinu häälenäidist pole veel salvestatud. Kui lahkud nüüd, see kustutatakse.';

  @override
  String get keepRecording => 'Jätka salvestamist';

  @override
  String get view => 'Vaata';

  @override
  String appDataAccessTitle(String appName) {
    return 'Kas lubada rakendusele $appName juurdepääs?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName saab sinu vestlused, mälestused ja salvestised oma arendaja serverisse. Omi ei vastuta selle eest, kuidas neid andmeid seal kasutatakse.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName on keelatud';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count hinnangut',
      one: '1 hinnang',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Ekraanipilt $index/$total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Vestle rakendusega $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Rakenduse $appName seaded';
  }

  @override
  String get appOptions => 'Rakenduse valikud';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Juurdepääs jääb alles kuni praeguse arveldusperioodi lõpuni.';

  @override
  String get chatSendMessage => 'Saada sõnum';

  @override
  String get chatAddAttachment => 'Lisa manus';

  @override
  String get removeAttachment => 'Eemalda manus';

  @override
  String get chatRemoveSelectedText => 'Eemalda tsiteeritud tekst';

  @override
  String get chatOfflineHint => 'Oled võrguühenduseta. Sõnumite saatmiseks loo uuesti ühendus.';

  @override
  String get chatReplyFailed => 'Omi ei saanud vastata. Kontrolli ühendust ja proovi uuesti.';

  @override
  String disableAppNamed(String appName) {
    return 'Keela $appName';
  }

  @override
  String get whatWentWrong => 'Mis läks valesti?';

  @override
  String get selectAReason => 'Vali põhjus';

  @override
  String get submit => 'Saada';

  @override
  String get feedbackReasonTooVerbose => 'Liiga sõnaohter';

  @override
  String get feedbackReasonIncorrect => 'Vale või välja mõeldud';

  @override
  String get feedbackReasonNotHelpful => 'Ei aidanud või pole asjakohane';

  @override
  String get feedbackReasonIgnoredInstructions => 'Ei järginud juhiseid';

  @override
  String get additionalFeedbackOptional => 'Lisatagasiside (valikuline)';

  @override
  String get helpful => 'Kasulik';

  @override
  String daySummaryForDate(String date) {
    return 'Päeva kokkuvõte · $date';
  }

  @override
  String get chatStarterYesterday => 'Mida ma eile tegin?';

  @override
  String get chatStarterDoDifferently => 'Mida saaksin täna teisiti teha?';

  @override
  String get chatStarterTeachMe => 'Kas saad mulle midagi uut õpetada?';

  @override
  String get thinking => 'Mõtlen';

  @override
  String get couldNotLoadWhatsNew => 'Uudiseid ei õnnestunud laadida';

  @override
  String get githubRepositoryUrl => 'GitHubi hoidla URL';

  @override
  String get githubRepositoryUrlHint => 'Link rakenduse lähtekoodi hoidlale';

  @override
  String get triggerEvents => 'Käivitavad sündmused';

  @override
  String get noAppsInCategoryYet => 'Selles kategoorias pole veel rakendusi';

  @override
  String get scopes => 'Ulatused';

  @override
  String get aiAppGeneratorBannerTitle => 'Loo tehisintellektiga rakendus ühe puudutusega';

  @override
  String get refreshManifest => 'Värskenda manifesti';

  @override
  String versionLabel(String version) {
    return 'Versioon $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ kasutajat';
  }

  @override
  String get discovery => 'Avastus';

  @override
  String get chatBlockShowMore => 'Näita rohkem';

  @override
  String get chatBlockShowLess => 'Näita vähem';

  @override
  String get triggerEvent => 'Käivitussündmus';

  @override
  String get webhookUrl => 'Webhooki URL';

  @override
  String get appHomeUrl => 'Rakenduse avalehe URL';

  @override
  String get authUrl => 'Autentimise URL';

  @override
  String get setupCompletedUrl => 'Seadistuse lõpetamise URL';

  @override
  String get chatToolsManifestUrl => 'Vestlustööriistade manifesti URL';

  @override
  String get invalidWebhookUrlError => 'Sisesta kehtiv webhooki URL';

  @override
  String get githubRepositoryUrlRequired => 'GitHubi hoidla URL on kohustuslik';

  @override
  String get removeScreenshot => 'Eemalda ekraanipilt';

  @override
  String get addScreenshot => 'Lisa ekraanipilt';

  @override
  String get aiGenRegenerateIcon => 'Loo ikoon uuesti';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakendust',
      one: '1 rakendus',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Genereeri kirjeldus';

  @override
  String get selectImageFileTitle => 'Vali pildifail';

  @override
  String get selectThumbnailImageTitle => 'Vali pisipilt';

  @override
  String get appIdNotFoundError => 'Rakenduse ID-d ei leitud';

  @override
  String get manifestRefreshedSuccess => 'Manifest värskendati edukalt';

  @override
  String get manifestRefreshFailed => 'Manifesti värskendamine ebaõnnestus';

  @override
  String get captureRecordingsSheetTitle => 'Selle vestluse salvestised';

  @override
  String get captureRecordingSeparate => 'Eralda…';

  @override
  String get captureRecordingSeparateTitle => 'Kas eraldada see salvestis?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording kuvatakse eraldi vestlusena ja seda ei rühmitata enam selle sündmusega.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Eralda';

  @override
  String get captureRecordingSeparateFailed => 'Eraldamine ebaõnnestus. Proovi uuesti.';

  @override
  String get captureRecordingOpenFailed => 'Seda salvestist ei saanud avada.';

  @override
  String get captureRecordingViewing => 'Vaatad seda salvestist';

  @override
  String captureRecordedBy(String devices) {
    return 'Salvestas $devices';
  }

  @override
  String get captureSourceDesktop => 'Arvuti';

  @override
  String get renameConversation => 'Nimeta ümber';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count salvestist',
      one: '1 salvestis',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Ripats';

  @override
  String get conversationDeveloperTools => 'Arendaja tööriistad vestlustes';

  @override
  String get conversationDeveloperToolsDescription =>
      'Näita vestluse menüüs valikuid Kopeeri vestluse ID ja Testi viipa';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count teist',
      many: '$count teist',
      few: '$count teist',
      one: '1 teine',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Salvestamine ja transkriptsioon';

  @override
  String get notificationsAndDisplay => 'Teavitused ja kuva';

  @override
  String get helpAndAbout => 'Abi ja teave';

  @override
  String get speakerTagPromptTitle => 'Aita Omil hääli ära tunda';

  @override
  String get speakerTagPromptIsThisYou => 'Kas see olid sina?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Kas see on $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Kes see on?';

  @override
  String get speakerTagPromptThatsMe => 'See olen mina';

  @override
  String get speakerTagPromptNotMe => 'Pole mina';

  @override
  String get speakerTagPromptSomeoneNew => 'Keegi uus';

  @override
  String get speakerTagPromptDontKnow => 'Keegi, keda ma ei tunne';

  @override
  String get speakerTagPromptNotSure => 'Pole kindel';

  @override
  String get speakerTagPromptPlayClip => 'Esita klipp';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Jäta meelde nende inimeste hääled, kellele nime annad';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi hoiab alles lühikese häälenäidise, et neid järgmine kord ära tunda. Saad seda igal ajal seadetes muuta.';

  @override
  String get speakerTagPromptThanks => 'Aitäh! Omi tunneb hääli nüüd paremini ära.';

  @override
  String get speakerTagPromptNameHint => 'Nimi';

  @override
  String get speakerTagPromptClipUnavailable => 'Seda klippi ei õnnestunud esitada';

  @override
  String get speakerTagPromptAnswerFailed => 'Salvestamine ebaõnnestus. Proovi uuesti.';

  @override
  String get voiceSettingsAskToTag => 'Palu mul hääli märgistada';

  @override
  String get voiceSettingsAskToTagSubtitle => 'Aeg-ajalt küsib Omi, kes sinu hiljutistes vestlustes rääkis';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Kui annad kellelegi nime, hoiab Omi alles lühikese häälenäidise, et teda järgmine kord ära tunda';

  @override
  String get leaveBlank => 'Jäta tühjaks';

  @override
  String get mcpOAuthSetup =>
      'Lehel claude.ai lisa kohandatud konnektor ja kleebi serveri URL. Kui Claude küsib täiustatud OAuth Client ID-d, kasuta allolevat väärtust ja jäta saladus tühjaks — ära kunagi kasuta oma MCP API võtit OAuth saladusena.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Lisa faili ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'Lehel Claude Desktop → Settings → Connectors lisa kohandatud konnektor ja kleebi serveri URL. Kui Claude küsib täiustatud OAuth Client ID-d, kasuta allolevat väärtust ja jäta saladus tühjaks — ära kunagi kasuta oma MCP API võtit OAuth saladusena.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Transkriptsioonid pole saadaval, salvestamine jätkub seadmel ja töödeldakse hiljem';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Ootel transkriptsioonid $pending/$total';
  }

  @override
  String get captureSourceCall => 'Kõne';

  @override
  String get captureSourcePhoneMic => 'Telefoni mikrofon';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Jätka';

  @override
  String get finish => 'Lõpeta';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Ripats peatatud · jätkab, kui lõpetad';

  @override
  String get pendantIsListeningTitle => 'Sinu ripats kuulab';

  @override
  String get oneSourceAtATime => 'Omi salvestab korraga ainult ühest allikast.';

  @override
  String get recordWithPhoneInstead => 'Salvesta hoopis telefoniga';

  @override
  String get pendantPausesUntilYouFinish => 'Ripats on peatatud, kuni lõpetad';

  @override
  String get pendantPausesDuringCall => 'Ripats on kõne ajal peatatud';

  @override
  String get keepUsingPendant => 'Jätka ripatsiga';

  @override
  String get recordWith => 'Salvestusviis';

  @override
  String get moreWaysToRecord => 'Rohkem salvestusviise';

  @override
  String get openCall => 'Ava kõne';

  @override
  String get captureRecoveryBannerTitle => 'Omi ei saada heli';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Peata ripatsi režiim Transcribe Later enne telefoniga salvestamist.';

  @override
  String get captureNotTranscribing => 'Transkriptsioon puudub';

  @override
  String get captureAudioSavedTranscribesLater => 'Heli salvestatud, transkribeeritakse hiljem';

  @override
  String get captureBannerTryReconnect => 'Proovi uuesti ühendada';

  @override
  String get captureBannerRetrySync => 'Proovi sünkroonimist uuesti';

  @override
  String get captureWedgeBleExplanation =>
      'Bluetooth-ühendus sinu Omiga on seiskunud, seega ei jõua heli rakendusse. Omi jätkab salvestamist seadmes ja sünkroonib, kui ühendus taastub. Uuesti proovimine ühendab lingi uuesti; kui see ikka ebaõnnestub, kontrolli seadet jaotises Seaded > Seade.';

  @override
  String get captureConnecting => 'Ühendamine…';

  @override
  String get captureNoAudioDetail => 'Ripats on ühendatud, kuid ükski heli ei jõua teie telefonini';

  @override
  String get captureIngressNeedsReconnect => 'Heli ei jõua rakendusse — ühenda Omi uuesti';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Rakendus ei saa enam Omi seadmelt heli kätte ega suutnud ühendust automaatselt taastada. Ühenda seade lahti ja tagasi — seadete kaudu või välja ja sisse lülitades. Seadmesse salvestatud heli sünkroniseeritakse hiljem.';

  @override
  String get captureStillRecording => 'Salvestamine jätkub';

  @override
  String get captureMicInUseElsewhere => 'Mikrofoni kasutab teine rakendus';

  @override
  String get captureMicInterruptedDetail =>
      'Kõne või mõni teine rakendus võttis mikrofoni, seega Omi praegu ei kuule. Omi jätkab ise, kui mikrofon vabaneb. Kõik varem salvestatu on alles.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Sinu kohandatud kõnetuvastusteenus pole kättesaadav. Omi hoiab heli selles telefonis ja saadab selle, kui teenus taastub. Midagi ei lähe kaduma.';

  @override
  String get captureStarting => 'Käivitamine…';

  @override
  String get capturePhoneStorageFull => 'Telefoni mälu on täis';

  @override
  String get captureStorageAlmostFull => 'Mälu on peaaegu täis';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name ja teised';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Kuula Omi vastuseid';

  @override
  String get deviceOnboardingVoiceReplySample => 'Selge. Sinu järgmine kohtumine algab kahekümne minuti pärast.';

  @override
  String get deviceOnboardingAllSetTitle => 'Kõik on valmis';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Puuduta rida, et seda üle vaadata või muuta.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'Kui küsite nupuga, saab Omi oma vastuse valjusti lugeda.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Kuulake oma viimast vastust';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Teie viimase vastuse esitamine...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return '$device kaudu';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Läbi telefoni kõlari';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Läbi praeguse heliväljundi';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Vastused jäävad ekraanile. Midagi ei räägita.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Privaatne. Räägib ainult AirPods, Bluetooth või juhtmega kõrvaklappide kaudu.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription => 'Kasutab telefoni kõlarit, kui kõrvaklappe pole ühendatud.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi vaikib. Vastused kuvatakse endiselt rakenduses.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device ühendatud. Siin räägib Omi.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Kõrvaklappe pole ühendatud. Omi vaikib, kuni ühendate mõne.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Mängib läbi numbri $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Mängib valjult läbi telefoni kõlari.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Saate seda igal ajal muuta numbril $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Esitage seda ringkäiku igal ajal uuesti numbril $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Kõrvaklapid';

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
  String get usageMinutes => 'minutit';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Ülesanded';

  @override
  String get usageMonth => 'See kuu';

  @override
  String get usageYear => 'See aasta';

  @override
  String get usageAll => 'Kogu aeg';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Välimus';

  @override
  String get appearanceSystem => 'Süsteem';

  @override
  String get appearanceLight => 'Hele';

  @override
  String get appearanceDark => 'Tume';

  @override
  String get chatDiscardRecording => 'Loobu';

  @override
  String get voiceQuestionNoSpeech => 'Ma ei saanud aru — proovige uuesti';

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
  String get searchPeople => 'Otsi inimesi';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Lisa \"$query\" uue inimesena';
  }

  @override
  String showAllPeople(int count) {
    return 'Kuva kõik inimesed ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'Tere, $name, küsi mida tahes';
  }

  @override
  String get activity => 'Tegevus';

  @override
  String get places => 'Kohad';

  @override
  String get recaps => 'Kokkuvõtted';

  @override
  String get recent => 'Hiljutised';

  @override
  String get searchPartialFailure => 'Mõnda tulemust ei õnnestunud laadida';

  @override
  String get peopleSearchPlaceholder => 'Otsi inimesi';

  @override
  String get peopleNotHeardYet => 'Pole veel kuulnud';

  @override
  String get peopleRecent => 'Hiljutised';

  @override
  String get deletePeopleMessage =>
      'See eemaldab nende häälenäidised ja seda ei saa tagasi võtta. Nende read varasemates vestlustes muutuvad nimetuteks kõnelejateks.';

  @override
  String get personTalkTime => 'Rääkimisaeg';

  @override
  String get personLastHeard => 'Viimati kuuldud';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kustuta $count inimest?',
      one: 'Kustuta 1 inimene?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Hääl puudub';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count inimest',
      one: '1 inimene',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Sobivaid inimesi pole';

  @override
  String get deselectAll => 'Tühista kõik valikud';

  @override
  String get voiceRecognitionSettings => 'Häältuvastus';

  @override
  String get greetingMorning => 'Tere hommikust';

  @override
  String get greetingAfternoon => 'Tere päevast';

  @override
  String get greetingEvening => 'Tere õhtust';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Mida sa tahad teada?';

  @override
  String get askSuggestDecide => 'Mida ma täna otsustasin?';

  @override
  String get askSuggestOwe => 'Mida ma inimestele veel võlgnen?';

  @override
  String get askSuggestNotice => 'Mida Omi märkas?';

  @override
  String get pastChats => 'Varasemad vestlused';

  @override
  String get newChat => 'Uus vestlus';

  @override
  String get startFresh => 'Alusta otsast';

  @override
  String get noPastChats => 'Sinu vestlused Omiga ilmuvad siia.';

  @override
  String get deleteChatQuestion => 'Kas kustutada see vestlus?';

  @override
  String get deleteChatMessage => 'See kaob varasematest vestlustest jäädavalt.';

  @override
  String get deleteChat => 'Kustuta vestlus';

  @override
  String get appsAskWith => 'Küsi Omilt koos';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count vestlust täna.',
      one: '1 vestlus täna.',
      zero: 'Täna vestlusi pole.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Mis oli ekraanil';

  @override
  String get meetingScreenshotFallbackCaption => 'Ekraanipilt sellelt koosolekult';

  @override
  String get deleteMeetingScreenshotTitle => 'Kas kustutada ekraanipilt?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'See eemaldab ekraanipildi selle koosoleku märkmest. Seda ei saa tagasi võtta.';

  @override
  String get conversationSummaryFailed => 'Kokkuvõtte loomine ebaõnnestus';

  @override
  String get reconnectionsRecent => 'Taasühendused (viimased 7 päeva)';

  @override
  String get failedConnections => 'Ebaõnnestunud ühendused';

  @override
  String get failedConnectionsRecent => 'Ebaõnnestunud ühendused (viimased 7 päeva)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count pärast sidumist';
  }

  @override
  String get peopleFilterLowConfidence => 'Väike kindlus';

  @override
  String get peopleFilterPinned => 'Esile tõstetud';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count esile tõstetud',
      one: '1 esile tõstetud',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Kinnitatud';

  @override
  String get confidenceLikely => 'Tõenäoline';

  @override
  String get confidenceUnverified => 'Kinnitamata';

  @override
  String confidenceMeterLabel(String level) {
    return 'Kindlus: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Märgistasid $count korda',
      one: 'Märgistasid ühe korra',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Valitud $count soovituses',
      one: 'Valitud 1 soovituses',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kinnitasid $count automaatset märgistust',
      one: 'Kinnitasid 1 automaatse märgistuse',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Automaatselt märgistatud, pole veel kinnitatud';

  @override
  String get confidenceReasonNeverConfirmed => 'Pole kunagi kinnitatud';

  @override
  String get confidenceReasonCorrected => 'Parandasid selle vaste';

  @override
  String get confidenceReasonVoiceReady => 'hääl salvestatud';

  @override
  String get confidenceReasonNeedsVoice => 'häälenäidist veel pole';

  @override
  String get confidenceReasonNotHeard => 'veel kuulmata';

  @override
  String get confidenceSheetTitle => 'Kindlus';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi tunneb inimese $name häält ja sa oled seda kinnitanud.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi tunneb inimese $name häält tavaliselt ära, kuid oled seda kinnitanud vaid paar korda.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Sa pole $name veel märgistanud ega kinnitanud, seega Omi pole kindel, kas ta tunneb tema häält.';
  }

  @override
  String get confidenceEvidenceHeader => 'Alus';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Märgistatud sinu poolt $count vestluses',
      one: 'Märgistatud sinu poolt 1 vestluses',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Jah $count soovitusele',
      one: 'Jah 1 soovitusele',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Valitud $count soovituses',
      one: 'Valitud 1 soovituses',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kinnitatud $count automaatset märgistust',
      one: 'Kinnitatud 1 automaatne märgistus',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Muutsid $count automaatset märgistust kellegi teise kasuks',
      one: 'Muutsid 1 automaatse märgistuse kellegi teise kasuks',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count automaatset märgistust pole veel kinnitatud',
      one: '1 automaatne märgistus pole veel kinnitatud',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Hääleproov valmis';

  @override
  String get evidenceNoVoice => 'Hääleproovi veel pole';

  @override
  String get evidenceNotHeard => 'Pole veel vestluses kuuldud';

  @override
  String get evidenceNothing => 'Sa pole teda veel märgistanud ega kinnitanud';

  @override
  String get effectCountsALot => 'Aitab palju';

  @override
  String get effectCounts => 'Aitab';

  @override
  String get effectCountsALittle => 'Aitab veidi';

  @override
  String get effectBarelyCounts => 'Aitab vaevu';

  @override
  String get effectCountsAgainst => 'Kahjustab';

  @override
  String get effectNeeded => 'Vajalik tasemeks „Kinnitatud“';

  @override
  String get confidenceToReachConfirmed => 'Kinnitatud tasemeni jõudmiseks';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi vajab ka inimese $name hääleproovi. Märgista ta, kui „Jäta hääled meelde“ on sisse lülitatud.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name on staatuses Kinnitatud. Muid samme pole vaja teha.';
  }

  @override
  String get confidenceFootnote =>
      'Kõige rohkem loevad sinu märgistused ja kinnitused. Automaatsed märgistused loevad vähe, kuni sa need kinnitad.';

  @override
  String get personWhyConfidence => 'Miks?';

  @override
  String pinPersonTitle(String name) {
    return 'Tõsta $name esile';
  }

  @override
  String get pinAction => 'Tõsta esile';

  @override
  String get unpinAction => 'Eemalda esiletõstmine';

  @override
  String personPinnedToast(String name) {
    return '$name tõsteti esile';
  }

  @override
  String personUnpinnedToast(String name) {
    return '$name esiletõstmine eemaldati';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Miks $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Kustuta $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name on esile tõstetud. Tema hääleproovid eemaldatakse, Omi lõpetab tema tuvastamise ja varasemates ärakirjades kuvatakse ta nimetu kõnelejana. Seda ei saa tagasi võtta.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Kustuta $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count inimest, kelles Omi ei ole kindel',
      one: '1 inimene, kelles Omi ei ole kindel',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'Enamasti valesti kuuldud nimed. Vaata need üle ja eemalda need, mis pole päris.';

  @override
  String get reviewAction => 'Vaata üle';

  @override
  String get cleanUpTitle => 'Puhastamine';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi ei ole nende $count inimese suhtes kindel. Enamik on ärakirjadest valesti kuuldud nimed. Eemalda märge nendelt, keda soovid alles hoida.',
      one: 'Omi ei ole selle inimese suhtes kindel. Eemalda märge, et ta alles hoida.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Esile tõstetud inimesi ei kaasata kunagi puhastamisse.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kustuta $count inimest',
      one: 'Kustuta 1 inimene',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count inimest kustutatud',
      one: '1 inimene kustutatud',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Pole midagi puhastada';

  @override
  String get cleanUpNothingMessage => 'Omi ei ole praegu kellegi suhtes kahtlev.';

  @override
  String get selectAllSkipsPinned =>
      '„Vali kõik“ jätab esile tõstetud inimesed vahele. Kustuta nad ükshaaval nende lehelt.';

  @override
  String get pinnedNotSelectable => 'Esile tõstetud, ei saa valida';

  @override
  String get ignoredVoicesTitle => 'Ignoreeritud hääled';

  @override
  String get ignoredVoicesSubtitle => 'Telekas, taskuhäälingud ja muud hääled, mille märkisid kui „Pole inimene“';

  @override
  String get ignoredVoicesEmpty => 'Ignoreeritud hääli pole';

  @override
  String get restoreAction => 'Taasta';

  @override
  String get voiceRestoredToast => 'Omi võib selle hääle kohta uuesti küsida';

  @override
  String get speakerTagPromptSomeoneElse => 'Keegi teine…';

  @override
  String get speakerTagPromptNotAPerson => 'Pole inimene';

  @override
  String get speakerTagPromptNotSureAction => 'Ei tea';

  @override
  String get speakerTagPromptThatsMeAction => 'See olen mina';

  @override
  String get speakerTagPromptClosestVoices => 'Lähimad hääled';

  @override
  String get speakerTagPromptRecentPeople => 'Inimesed, kellega hiljuti rääkisid';

  @override
  String get voiceMatchClose => 'Lähedane vaste';

  @override
  String get voiceMatchPossible => 'Võimalik vaste';

  @override
  String get voiceMatchWeak => 'Nõrk vaste';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Hääle vaste: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Sinu vastus aitab Omil selle hääle järgmine kord ära tunda.';

  @override
  String get speakerTagPromptHintOwner => 'Sinu vastus märgistab ainult esitatud lõigu.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Salvestatud kui $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Salvestatud sinuna';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi ei küsi selle hääle kohta enam';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Märgistatud kui $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Märgistatud sinuna';

  @override
  String get speakerTagPromptNotAPersonToast => 'Märgitud kui mitte inimene';

  @override
  String get speakerTagPromptRejectedToast => 'Märgistus eemaldatud';

  @override
  String get whoIsItTitle => 'Kes see on?';

  @override
  String get newPersonEllipsis => 'Uus inimene…';

  @override
  String addNamedPersonAction(String name) {
    return 'Lisa „$name“';
  }

  @override
  String get everyoneHeader => 'Kõik';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Kehtib kõigile selle kõneleja ridadele';

  @override
  String get collapseAction => 'Ahenda';

  @override
  String get speakerTagPromptNotMeAction => 'Pole mina';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Märgi nad veel $count vestluses.',
      one: 'Märgi nad veel 1 vestluses.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Lülitage Omi sisse jaotises Otseteed → Siri. Ütlege „$askPhrase“ või „$questionPhrase“ ja seejärel esitage oma küsimus.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Saate öelda ka „$searchPhrase for what I did today“.';
  }

  @override
  String get updateOmi => 'Uuenda Omi';

  @override
  String updateVersionReady(String version) {
    return 'Versioon $version on valmis';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version on valmis';
  }

  @override
  String get updateAvailableTitle => 'Värskendus on saadaval';

  @override
  String get updateAvailableMessage => 'Omi uus versioon on valmis – parandused ja täiustused.';

  @override
  String get updateRequiredTitle => 'Värskendus on vajalik';

  @override
  String get updateRequiredMessage =>
      'Seda Omi versiooni enam ei toetata. Värskenda, et jätkata salvestamist ja sünkroonimist.';

  @override
  String get exportingAllData =>
      'Teie andmete eksportimine… Hoidke Omi avatud; suurte kontode puhul võib see võtta mitu minutit.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count kõnelejat',
      one: '1 kõneleja',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Sünkroonitud koopiate automaatne eemaldamine';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Sünkroonitud koopiad kustutatakse pärast $days päeva';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Kustutab kohalikud koopiad $days päeva pärast sünkroonimist. Pilvekoopiad jäävad alles.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Märgitud $count rida',
      one: 'Märgitud 1 rida',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Hääl õpitud',
        'pending': 'Häält õpitakse…',
        'disabled': 'Hääle salvestamine on välja lülitatud',
        'other': 'Häält pole veel õpitud',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi tunneb $name järgmisel korral ära.',
        'pending': 'See võtab mõne sekundi.',
        'disabled': 'Lülita seadetes sisse häälte salvestamine, et Omi saaks $name ära tunda.',
        'other': 'Omi vajab inimeselt $name rohkem selget kõnet ja proovib edasi.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Leitud $count varasemast vestlusest',
      one: 'Leitud 1 varasemast vestlusest',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Tõenäoline',
        'soundsLike': 'Kõlab nagu $name',
        'notPerson': 'Pole $name',
        'alsoTitle': 'Kas see on ka $name?',
        'alsoBody': 'Omi leidis sama hääle varasematest vestlustest.',
        'confirmed': 'Kinnitasid selle sildi',
        'other': 'Vaata üle',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration sellest häälest';
  }

  @override
  String get findDeviceNoneTitle => 'Teie Omi ei leitud';

  @override
  String get findDeviceNoneMessage => 'Lülita see sisse ja hoia telefoni lähedal.';

  @override
  String get startupFailedDetails => 'Üksikasjad';

  @override
  String get couldNotLoadApiKeys => 'API-võtmeid ei õnnestunud laadida.';

  @override
  String get speakerTagPromptNoAction => 'Ei…';

  @override
  String get diagnosticsRightNow => 'Praegu';

  @override
  String get diagnosticsLast7Days => 'Viimased 7 päeva';

  @override
  String get diagnosticsConnectedFor => 'Ühendatud';

  @override
  String get diagnosticsVerdictReconnects => 'Taasühendub ise';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Lühikesed katkestused, iga kord tagasi umbes $duration pärast';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Sel nädalal katkestusi pole';

  @override
  String get diagnosticsVerdictTrouble => 'Ühendamisega on probleeme';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Ebaõnnestunud ühendused viimase 24 tunni jooksul: $count';
  }

  @override
  String get diagnosticsDrops => 'Katkestused';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'umbes $count tunnis';
  }

  @override
  String get diagnosticsLongestGap => 'Pikim paus';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Sidumisest alates: $drops taasühendust, $failed ebaõnnestunud ühendust.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Viimased $duration';
  }

  @override
  String get chatReplyOffline => 'Ühendust ei saa luua. Kontrolli ühendust ja proovi uuesti.';

  @override
  String get chatReplyServerError => 'Meie poolel läks midagi valesti. Palun proovi uuesti.';

  @override
  String get chatReplyTimeout => 'Vastus võttis liiga kaua aega. Palun proovi uuesti.';

  @override
  String get chatReplyNotSignedIn => 'Sa pole sisse logitud. Logi sisse ja proovi uuesti.';

  @override
  String get chatAppsLoadFailed => 'Vestlusrakendusi ei õnnestunud laadida. Palun proovi uuesti.';

  @override
  String get assistantVoiceSettingsTitle => 'Hääl';

  @override
  String get assistantVoice => 'Assistendi hääl';

  @override
  String get voiceSharedAcrossDevices => 'Sinu häälevalik on ühine mobiilis ja töölaual.';

  @override
  String get readChatRepliesAloud => 'Loe vestluse vastused ette';

  @override
  String get readChatRepliesAloudDescription => 'Räägib ainult siis, kui \"Häälvastus\" seda lubab.';

  @override
  String get voicePreviewSample => 'Tere, mina olen Omi. See on minu hääl.';

  @override
  String get peopleStatsIncomplete => 'Arvud võivad olla puudulikud.';

  @override
  String get previousDay => 'Eelmine päev';

  @override
  String get nextDay => 'Järgmine päev';

  @override
  String noTasksOnDate(Object date) {
    return '$date pole ülesandeid';
  }

  @override
  String get reprocessingConversationProgress => 'Vestlust töödeldakse uuesti…';

  @override
  String get conversationReprocessed => 'Vestlus on uuendatud';

  @override
  String get loadingTranscript => 'Transkriptsiooni laadimine…';

  @override
  String get transcriptLoadFailed => 'Transkriptsiooni ei õnnestunud laadida.';

  @override
  String get processingConversationProgress => 'Vestlust töödeldakse…';

  @override
  String get conversationProcessingFailedMessage => 'Seda vestlust ei õnnestunud töödelda.';

  @override
  String get waitForReprocessing => 'Oota, kuni uuesti töötlemine lõpeb.';

  @override
  String get unnamedSpeakerLabel => 'Kõneleja';

  @override
  String get unresolvedSpeakersNotice =>
      'Kõnelejate märgised ei pruugi selles vestluses olevate salvestiste vahel kokku sobida.';

  @override
  String get unresolvedSpeakersTitle => 'Kõnelejate siltidest';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi ei suutnud teisi hääli salvestuste vahel eristada. Puudutage kõneleja silti, et nimetada, kes räägib.';

  @override
  String get nameSpeakerTitle => 'Nimeta kõneleja';

  @override
  String get playbackPreparingAudio => 'Heli ettevalmistamine…';

  @override
  String get playbackBackToCurrent => 'Tagasi praeguse juurde';

  @override
  String get playbackAudioUnavailable => 'Heli pole saadaval';

  @override
  String get playbackAudioLoadFailed => 'Heli ei õnnestunud laadida';

  @override
  String get playbackAudioNetworkFailed => 'Kontrollige ühendust';

  @override
  String get dismiss => 'Peida';

  @override
  String get showOnLockScreen => 'Kuva lukustuskuval';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Seda kontot kustutatakse. Logi sisse teise kontoga või oota paar minutit ja proovi uuesti.';

  @override
  String get onboardingSetupTitle => 'Sinu Omi seadistamine';

  @override
  String get onboardingSetupSubtitle => 'Anna Omile hetk kohandamiseks';

  @override
  String get onboardingSetupStepWorkspace => 'Sinu tööruumi ettevalmistamine';

  @override
  String get onboardingSetupStepLanguage => 'Transkriptsiooni häälestamine sinu keelele';

  @override
  String get onboardingSetupStepMemory => 'Sinu mälu seadistamine';

  @override
  String get onboardingSetupStepDevices => 'Sinu seadmete ühendamine';

  @override
  String get onboardingSetupStepPersonalize => 'Sinu kogemuse isikupärastamine';

  @override
  String get onboardingRatingPromptTitle => 'Kas Omi meeldib sulle?';

  @override
  String get onboardingRatingPromptYes => 'Jah';

  @override
  String get onboardingRatingPromptNo => 'Ei';

  @override
  String get partialRecording => 'Osaline salvestus';

  @override
  String get importTranscriptFiles => 'Transkriptsioonifailid';

  @override
  String get importTranscriptFilesDescription => 'Vali SRT-, VTT- või TXT-transkriptsioonid või neid sisaldav ZIP';

  @override
  String get importTooManyAttempts => 'Praegu on liiga palju importimisi. Proovi hiljem uuesti.';

  @override
  String get importFileTooLarge => 'See fail on importimiseks liiga suur.';

  @override
  String get importUnsupportedFileType => 'Seda failitüüpi ei saa importida.';

  @override
  String get reviewTitle => 'Ülevaatus';

  @override
  String get reviewEntryTitle => 'Küsimused sulle';

  @override
  String reviewRemaining(int count) {
    return 'Jäänud $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Kes seda ütles?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Sama inimene mis „$name“?';
  }

  @override
  String get reviewSpellingContext => 'Vestluse kontekst';

  @override
  String get reviewQuestionSpelling => 'Kuidas seda kirjutatakse?';

  @override
  String get reviewPlayClip => 'Esita klipp';

  @override
  String get reviewStopClip => 'Peata klipp';

  @override
  String get reviewOpenDetailsHint => 'Avab üksikasjad';

  @override
  String get reviewAnswerMe => 'Mina';

  @override
  String get reviewAnswerOther => 'Muu';

  @override
  String get reviewAddTask => 'Lisa ülesanne';

  @override
  String get reviewAnswerFailed => 'Vastust ei õnnestunud salvestada. Proovi uuesti.';

  @override
  String reviewAnswersConversations(int count) {
    return 'See vastus märgistab vestlusi: $count';
  }

  @override
  String get reviewUnknownSpeaker => 'Tundmatu kõneleja';

  @override
  String get reviewNewPersonName => 'Nende nimi';

  @override
  String get reviewSomeoneElse => 'Keegi teine…';

  @override
  String get reviewConfirm => 'Kinnita';

  @override
  String reviewConfirmPerson(String name) {
    return 'Kinnita: $name';
  }

  @override
  String get reviewNotSure => 'Pole kindel';

  @override
  String get reviewOpenConversation => 'Vestlus';

  @override
  String get reviewTaskField => 'Ülesanne';

  @override
  String get reviewDue => 'Tähtaeg';

  @override
  String get reviewNoDate => 'Puudub';

  @override
  String get reviewProject => 'Projekt';

  @override
  String get reviewReasonAlreadyDone => 'Juba tehtud';

  @override
  String get reviewReasonNotMine => 'Pole minu oma';

  @override
  String get reviewReasonNotUseful => 'Pole kasulik';

  @override
  String get reviewYesMerge => 'Jah, ühenda';

  @override
  String reviewConversationCount(int count) {
    return 'Vestlusi: $count';
  }

  @override
  String get reviewSpellingCustom => 'Sisesta ise';

  @override
  String get reviewLoadFailed => 'Sinu küsimusi ei õnnestunud laadida.';

  @override
  String get reviewCaughtUpTitle => 'Pole midagi vastata';

  @override
  String get reviewCaughtUpBody => 'Omi küsib siin ainult siis, kui tal on sind vaja.';

  @override
  String get reviewRecentChanges => 'Hiljutised muudatused';

  @override
  String get reviewChangeAfter => 'Pärast';

  @override
  String get reviewChangeBefore => 'Enne';

  @override
  String get reviewChangeRemoved => 'Aktiivsest loendist eemaldatud';

  @override
  String get reviewChangesIntro =>
      'Mida Omi on viimase 30 päeva jooksul ise muutnud. Võta tagasi kõik, mis tundub vale.';

  @override
  String get reviewChangeUndone => 'Tagasi võetud. Omi ei tee seda ise uuesti.';

  @override
  String get reviewChangeFailed => 'Muudatust ei õnnestunud värskendada. Proovi uuesti.';

  @override
  String get reviewChangesLoadFailed => 'Hiljutisi muudatusi ei õnnestunud laadida.';

  @override
  String get reviewNoChangesTitle => 'Muudatusi pole veel';

  @override
  String get reviewNoChangesBody => 'Kui Omi su märkmeid korrastab, ilmuvad muudatused siia.';

  @override
  String get reviewChangesSectionTerms => 'Nimed ja terminid';

  @override
  String get reviewChangesSectionTitles => 'Pealkirjad ja kokkuvõtted';

  @override
  String get reviewChangesSectionOther => 'Muud muudatused';

  @override
  String get reviewChangeUndoAll => 'Võta kõik tagasi';

  @override
  String get reviewChangeViewConversation => 'Vaata vestlust';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return '$failed/$total tagasivõtmine ebaõnnestus. Proovi uuesti.';
  }

  @override
  String get reviewShowMore => 'Näita rohkem';

  @override
  String get entityKeptCurrent => 'Omi hoiab ajakohasena';

  @override
  String get entityNotRight => 'Pole õige?';

  @override
  String get entityCorrectionTitle => 'Mis pole õige?';

  @override
  String get entityCorrectionHint => 'Ütle Omile, mida parandada';

  @override
  String get entityCorrectionSaved => 'Aitäh. Omi parandab selle.';

  @override
  String get entityCorrectionFailed => 'Parandust ei õnnestunud saata. Proovi uuesti.';

  @override
  String get entityLoadFailed => 'Seda lehte ei õnnestunud laadida.';

  @override
  String get entityProject => 'Projekt';

  @override
  String get entityProjects => 'Projektid';

  @override
  String get entityDecisions => 'Otsused';

  @override
  String get entityOpenTasks => 'Avatud ülesanded';

  @override
  String get entityOpenThreads => 'Avatud teemad';

  @override
  String entityWaitingOn(String name) {
    return 'Ootab: $name';
  }

  @override
  String entityDue(String date) {
    return 'Tähtaeg $date';
  }

  @override
  String get entityWhatOmiKnows => 'Mida Omi teab';

  @override
  String get entityRecentConversations => 'Hiljutised vestlused';

  @override
  String get tasksNoProject => 'Projekti pole';

  @override
  String get tasksGroupByProject => 'Rühmita projekti järgi';

  @override
  String get tasksGroupByDate => 'Rühmita kuupäeva järgi';

  @override
  String get dreamReportTitle => 'Dreami aruanne';

  @override
  String get dreamReportLiveBanner =>
      'Dream rakendab need muudatused ise. Võta need tagasi jaotises Hiljutised muudatused.';

  @override
  String get dreamReportRunNow => 'Käivita kohe';

  @override
  String get dreamReportRunLimit => 'Täna pole käsitsi käivitusi enam järel';

  @override
  String get dreamReportRunInProgress => 'Käivitus juba töötab. Proovi minuti pärast uuesti.';

  @override
  String get dreamReportRunFailed => 'Dreami käivitamine ebaõnnestus. Proovi uuesti.';

  @override
  String get dreamReportIdle => 'Pole veel midagi uut vaadata.';

  @override
  String get dreamReportLoadFailed => 'Dreami aruande laadimine ebaõnnestus.';

  @override
  String get dreamReportEmptyTitle => 'Käivitusi pole veel';

  @override
  String get dreamReportEmptyBody =>
      'Dream teeb taustal ühe läbivaatuse, kui uut tegevust on piisavalt kogunenud, või alati, kui vajutate Käivita kohe.';

  @override
  String get dreamReportScheduled => 'Ajastatud';

  @override
  String get dreamReportManual => 'Käsitsi';

  @override
  String dreamReportFailed(String error) {
    return 'Ebaõnnestus ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Peatus ajapiiri tõttu';

  @override
  String get dreamReportNothingFound => 'Pole midagi parandada';

  @override
  String get dreamReportWouldFix => 'Parandaks';

  @override
  String get dreamReportFixed => 'Parandatud';

  @override
  String get dreamReportWouldAsk => 'Küsiks sinult';

  @override
  String get dreamReportWouldSuggestTasks => 'Soovitaks ülesandeid';

  @override
  String get dreamReportLearnedWords => 'Õpitud sõnad';

  @override
  String get dreamReportDeletedItem => 'Kustutatud üksus';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Täna jäi $count käsitsi käivitust',
      one: 'Täna jäi 1 käsitsi käivitus',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes parandust',
      one: '1 parandus',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks soovitust',
      one: '1 soovitus',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Vastus on selle lõigu jaoks salvestatud.';

  @override
  String get pinPersonDescription =>
      'Esile tõstetud inimesed jäävad sinu Inimeste loendi ülaossa ega ole Puhastamisega eemaldatavad.';

  @override
  String get chatAppsProblemFailed => 'Midagi läks valesti. Proovi uuesti.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app on ühendatud';
  }

  @override
  String get chatAppsRefreshFailed => 'Värskendamine ebaõnnestus. Näitame viimast teadaolevat seisu.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Kirjutuskaitstud. Vasta Omile rakenduses $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Aitäh. WhatsApp ilmub siia, kui on valmis.';

  @override
  String get chatAppsUseTelegramForNow => 'Kasuta praegu Telegrami';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Rakendust $app ei saanud avada. Veendu, et see on installitud, ja proovi uuesti.';
  }

  @override
  String get chatAppsTryPromise => 'Mida ma eile Samile lubasin?';

  @override
  String get chatAppsDoesSave => 'Salvestab mälestusi ja haldab sinu ülesandeid';

  @override
  String get chatAppsOnTheList => 'Nimekirjas';

  @override
  String get chatAppsNoChatsTitle => 'Vestlusi pole veel';

  @override
  String chatAppsInChannel(String app) {
    return 'Rakenduses $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi avab Telegrami privaatse lingiga, mis on ainult sinu jaoks.';

  @override
  String get chatAppsOpenMessages => 'Ava Sõnumid';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Kas katkestada $app ühendus?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Tervis, raha ja kõik, mille oled privaatseks märkinud, jääb vestlusrakendustest välja.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Saada Omile üks sõnum numbrilt, mida soovid kasutada. Selles olev kood seob selle numbri sinu kontoga.';

  @override
  String get chatAppsWhatsAppMessage => 'Töötame selle nimel, et Omi jõuaks WhatsAppi. See ilmub siia, kui on valmis.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Vestlused, mida pead Omiga rakenduses $app, ilmuvad siia.';
  }

  @override
  String get chatAppsViewChats => 'Vaata vestlusi';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi lõpetab vastamise rakenduses $app ja kustutab selle jaoks hoitava vestlusajaloo. Rakenduses $app juba olevad sõnumid jäävad sinna.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Need vestlused on siin kirjutuskaitstud. Vasta rakenduses $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Lisa Omi kontaktidesse';

  @override
  String get chatAppsProPerkContext => 'Omi mäletab konteksti igas rakenduses';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram ja iMessage töötavad juba täna, samade mälestuste ja ülesannetega.';

  @override
  String get chatAppsComingLater => 'Tulekul hiljem';

  @override
  String get chatAppsProblemRateLimited => 'Liiga palju katseid. Oota minut ja proovi uuesti.';

  @override
  String get chatAppsMessage => 'Sõnum';

  @override
  String chatAppsOpenApp(String app) {
    return 'Ava $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Seadistub kahe puudutusega';

  @override
  String get chatAppsLoadFailedTitle => 'Vestlusrakendusi ei saanud laadida';

  @override
  String get chatAppsInsights => 'Omi ülevaated';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Väljas: näed neid ainult rakenduses $app.';
  }

  @override
  String get chatAppsProPerkText => 'Kirjuta Omile Telegramist ja iMessage\'ist';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Saada häälsõnum ja Omi vastab sellele.';

  @override
  String get chatAppsPartOfPro => 'Vestlusrakendused kuuluvad Omi Pro juurde';

  @override
  String get chatAppsMessagesApp => 'Sõnumid';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram teises seadmes?';

  @override
  String get chatAppsHeroMessage =>
      'Küsi oma päeva kohta, salvesta mälestusi ja halda ülesandeid Telegramist või iMessage\'ist. Sinu vestlused jäävad rakendusse, mida kasutad, ja Omi mäletab kõikjal, millest te rääkisite.';

  @override
  String get chatAppsTryRemind => 'Tuleta mulle pühapäeval meelde emale helistada';

  @override
  String get chatAppsChannelsTitle => 'Vestlusrakendused';

  @override
  String get chatAppsDoesAnswer => 'Vastab küsimustele sinu vestluste ja mälestuste kohta';

  @override
  String chatAppsChannelChats(String app) {
    return '$app-i vestlused';
  }

  @override
  String get chatAppsIncludedWithPro => 'KUULUB OMI PRO JUURDE';

  @override
  String get chatAppsLink => 'Link';

  @override
  String get chatAppsNeverMessagesOthers => 'Ei kirjuta kunagi sinu eest teistele inimestele';

  @override
  String get chatAppsNotConnectedTitle => 'Pole ühendatud';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Telegram salvestab ka sinu vestlused Omiga. Omi vastab ainult sulle, mitte kunagi teistele, ja saad ühenduse igal ajal katkestada.';

  @override
  String get chatAppsProblemOffline => 'Oled võrguühenduseta. Kontrolli ühendust ja proovi uuesti.';

  @override
  String get chatAppsIMessageSubtitle => 'Kirjuta Omile oma telefoninumbrilt';

  @override
  String get chatAppsPrivateMemories => 'Hoia privaatsed mälestused rakenduses';

  @override
  String get chatAppsConnectTelegramTitle => 'Ühenda Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Luba Omil saata sulle siia kokkuvõte või ülevaade.';

  @override
  String get chatAppsTelegramWaiting => 'Ootan, et puudutaksid Telegramis nuppu Alusta…';

  @override
  String get chatAppsEntrySubtitle => 'Räägi Omiga rakendustest, mida kasutad iga päev.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Ühendatud kasutajana $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Salvesta mälestusi ja halda ülesandeid otse vestlusest';

  @override
  String get chatAppsConnectIMessageTitle => 'Kirjuta Omile ühendamiseks';

  @override
  String get chatAppsWaitingMessage => 'Saada sõnum rakenduses Sõnumid. See ekraan uueneb, kui Omi selle kätte saab.';

  @override
  String get chatAppsShowInApp => 'Näita neid vestlusi Omi rakenduses';

  @override
  String get chatAppsCodeExpiredMessage => 'Hangi uus kood ja saada see rakendusest Sõnumid.';

  @override
  String get chatAppsNoMessages => 'Sõnumeid pole';

  @override
  String get chatAppsHeroTitle => 'Vestle Omiga seal, kus sa juba vestled';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage ja palju muud';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Kood aegub $time pärast';
  }

  @override
  String get chatAppsNotConnectedMessage => 'See vestlusrakendus on lahti ühendatud.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi vastab ainult sulle. Ta ei kirjuta kunagi esimesena.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Ühenduse katkestamine kustutab ajaloo, mida Omi $app jaoks hoiab.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Kirjuta Omile rakenduses $app millal tahes.';
  }

  @override
  String get chatAppsTryAsking => 'Proovi küsida';

  @override
  String get chatAppsTelegramStepReturn => 'Tule siia tagasi. Kinnitame, et see õnnestus.';

  @override
  String get chatAppsDoesFiles => 'Saadab ja võtab vastu faile, fotosid ja häälsõnumeid';

  @override
  String get chatAppsTryWeek => 'Võta mu nädal kokku kolme reaga';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Sinu $app-i vestlused jäävad rakendusse $app. Omi teab siiski, millest te rääkisite rakenduses ja sinu teistes vestlusrakendustes.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp on tulemas';

  @override
  String get chatAppsCodeExpiredTitle => 'See kood aegus';

  @override
  String get chatAppsProblemUnavailable => 'Vestlusrakendused pole sinu kontol veel saadaval.';

  @override
  String get chatAppsWhatOmiDoes => 'Mida Omi vestlusrakendustes teeb';

  @override
  String get chatAppsVoiceNotes => 'Häälsõnumid';

  @override
  String get chatAppsNotAvailableYet => 'Pole veel saadaval';

  @override
  String get chatAppsOpenMessagesAgain => 'Ava Sõnumid uuesti';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Ühendatud $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Ootan sinu sõnumit';

  @override
  String get chatAppsEntryTitle => 'Vestle Omiga';

  @override
  String get chatAppsTelegramStepOpen => 'Puuduta all nuppu Ava Telegram';

  @override
  String get chatAppsShowInAppOn => 'Sees: need ilmuvad Omi rakenduses kirjutuskaitstud vestlustena.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Katkesta $app ühendus';
  }

  @override
  String get chatAppsTelegramStepStart => 'Puuduta oma vestluses Omiga nuppu Alusta';

  @override
  String get chatAppsLocked => 'Nõuab Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Tere Omi, sidumiskood $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Vestlus rakenduses $app';
  }

  @override
  String get chatAppsContactsApp => 'Kontaktid';

  @override
  String get chatAppsCodeNote => 'Kood töötab ainult ühe korra ja aegub 10 minuti pärast.';

  @override
  String get chatAppsMoreComing => 'Rohkem rakendusi on tulemas.';

  @override
  String get chatAppsInTheMeantime => 'Vahepeal';

  @override
  String get chatAppsGetNewCode => 'Hangi uus kood';

  @override
  String get chatAppsNotifyMe => 'Anna mulle teada';

  @override
  String get chatAppsPrefilled => 'Eeltäidetud';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Ei avanenud? Saada see numbrile $address';
  }

  @override
  String get chatAppsLinkExpired => 'See link aegus. Uue saamiseks puuduta nuppu Ava Telegram.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Kellele: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Kas märkida „$task“ tehtuks?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Kas eemaldada ülesanne „$task“?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Kas „$name“ on sama inimene kui „$other“?';
  }

  @override
  String get reviewProposalMergeMemories => 'Kas liita kaks topeltmälestust?';

  @override
  String get reviewProposalMemory => 'Kas uuendada seda mälestust?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Kas uuendada „$name“ kokkuvõtet?';
  }

  @override
  String get reviewProposalGeneric => 'Kas rakendada see soovitatud parandus?';

  @override
  String get reviewProposalApply => 'Rakenda';

  @override
  String get reviewProposalSuggested => 'Soovitatud';

  @override
  String get reviewQuestionOutOfDate => 'See küsimus on aegunud, seega midagi ei muudetud.';

  @override
  String get reviewProposalConflict => 'See on pärast Dreami soovitust muutunud, seega midagi ei rakendatud.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count üksust',
      one: '1 üksus',
      zero: 'Üksusi pole',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Soovitatud';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Vaata kõiki plaane';

  @override
  String get paywallComparePlans => 'Vaata pakette';

  @override
  String get paywallYourPlan => 'Teie plaan';

  @override
  String get paywallNotNow => 'Mitte praegu';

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
  String get firstCaptureOmi => 'Mul on Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Ühenda oma Omi';

  @override
  String get firstCaptureConnectDescription => 'Paarista Omi ja see salvestab vestlused käed-vabalt kogu päeva.';

  @override
  String get firstCaptureConnect => 'Ühenda minu Omi';

  @override
  String get firstCaptureNoDevice => 'Mul ei ole veel Omit';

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
      'Kontrollige, kas teie Omi on laetud ja selle tuli on punane. Hoidke see telefoni lähedal ja proovige uuesti.';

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
  String get paywallOutlineHeadline => 'Ära jäta enam ühtegi sõna vahele.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/aasta',
        'other': '/kuu',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/aasta',
        'other': '/kuu',
      },
    );
    return '$days päeva tasuta, seejärel $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Salvesta oma telefonikõned Omiga';

  @override
  String get paywallTrialHeadline => 'Nii töötab sinu tasuta prooviperiood.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Piiramatult kokkuvõtteid, Pro-ga alati avatud';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Iga vestlusest saab selge kokkuvõte koos järgmiste sammudega, et midagi ei ununeks.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Parim transkriptsioon';

  @override
  String get paywallTrialChipDetails => 'Püüab kinni rohkem detaile';

  @override
  String get paywallTrialChipSpeakers => 'Eristab kõnelejaid';

  @override
  String get paywallTrialChipNoise => 'Töötab mürarikkas keskkonnas';

  @override
  String get paywallTrialChipAccents => 'Tuleb toime aktsentidega';

  @override
  String get paywallTrialChipJargon => 'Tunneb sinu žargooni ja nimesid';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Kõnelejate nimed, tuvastatud automaatselt';

  @override
  String get paywallTrialSlideAskTitle => '1000 küsimust kuus, kõigi vestluste kohta';

  @override
  String get paywallTrialBubbleFollowUp => 'Koosta sellelt koosolekult järelmeil.';

  @override
  String get paywallTrialBubbleConflicts => 'Kas on mingeid vastuolusid sellega, mida John teisipäeval ütles?';

  @override
  String get paywallTrialBubbleBlockers => 'Leia kõik, mis võiks meid aeglustada.';

  @override
  String get paywallTrialSlideAppsTitle => 'Töötab sinu lemmikrakendustega';

  @override
  String get paywallTrialTodayTitle => 'Täna';

  @override
  String get paywallTrialTodayBody => 'Kõik Pro funktsioonid on avatud.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days tasuta päeva';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days päeva Omi Pro\'d, meie kulul.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return '$days päeva pärast';
  }

  @override
  String get paywallTrialEndsBody => 'Prooviperiood lõpeb. Sulle esitatakse arve, kui sa ei tühista.';

  @override
  String get paywallTrialFeatureModels => 'Uusimad AI mudelid';

  @override
  String get paywallTrialProofLabel => 'Mida inimesed ütlevad';

  @override
  String get paywallTrialFeatureAsk => '1000 küsimust Omile kuus';

  @override
  String get paywallTrialBilledMonthly => 'Arveldatakse igakuiselt';

  @override
  String get paywallTrialBilledYearly => 'Arveldatakse iga-aastaselt';

  @override
  String paywallTrialCta(String price) {
    return 'Alusta hinnaga $price';
  }

  @override
  String get paywallTrialCodeHint => 'Kas sul on Omi Pro kood? Sisesta see järgmisel ekraanil.';

  @override
  String get paywallTrialCancelNote => 'Tühista igal ajal. Ei mingeid tasusid ega trahve.';

  @override
  String get paywallMonthlyFallbackTitle => 'Pole veel terveks aastaks valmis?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Alusta hoopis kuupaketiga. Samad $days päeva tasuta, seejärel $price kuus. Tühista igal ajal.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Proovi kuupaketti tasuta';

  @override
  String paywallTrialStarted(int days) {
    return 'Sinu $days-päevane Omi Pro tasuta prooviperiood on alanud.';
  }

  @override
  String get paywallCancelAnytime => 'Tühista igal ajal.';

  @override
  String get connectAnAgent => 'Ühenda agent';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Sünkroonin $amount heli';
  }

  @override
  String get syncCardSyncingTitle => 'Sünkroonin sinu salvestusi';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Laadin alla sinu Omist · $done / $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Üleslaadimine · $done / $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount on sünkroonimiseks valmis';
  }

  @override
  String get syncDetailsTitle => 'Sünkroonimise üksikasjad';

  @override
  String get syncDetailsRightNow => 'Praegu';

  @override
  String get syncDetailsYourOmi => 'Sinu Omi';

  @override
  String get syncDetailsTransferSpeed => 'Edastuskiirus';

  @override
  String get syncDetailsWaitingOnOmi => 'Ootab sinu Omit';

  @override
  String get syncDetailsWaitingOnPhone => 'Ootab selles telefonis';

  @override
  String get syncDetailsTranscribing => 'Transkribeerimine';

  @override
  String get syncDetailsAudioFiles => 'Helifailid';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Üleslaaditud failid, mis ootavad tulemusi';

  @override
  String get syncDetailsCopy => 'Kopeeri üksikasjad klienditoele';

  @override
  String get chatAppsChannelPlanRequired => 'Saadaval paketiga Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app on täis';
  }

  @override
  String get chatAppsJoinWaitlist => 'Liitu ootenimekirjaga';

  @override
  String get chatAppsOnWaitlist => 'Oled ootenimekirjas';

  @override
  String get chatAppsWaitlistJoined => 'Oled ootenimekirjas. Anname teada, kui koht vabaneb.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Kõik on valmis, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Lõuna Samiga, kes kolib juunis Lissaboni. Tahad reedeks esitluse meeskonnale saata ja koduteel piima osta.';

  @override
  String get onboardingActDemoTask1 => 'Saata esitlus reedeks tiimile';

  @override
  String get onboardingActDemoTask2 => 'Osta koduteel piima';

  @override
  String get onboardingActDemoTitle => 'Lõuna Samiga';

  @override
  String get onboardingActDictateBody => 'Ütle omal moel. Ülejäänu teeb Omi.';

  @override
  String get onboardingActDictateBodyOmi => 'Lihtsalt räägi. Sinu Omi kuulab.';

  @override
  String get onboardingActDictateExample =>
      'Sõin just Samiga lõunat, ta kolib juunis Lissaboni! Tuleta mulle meelde saata esitlus reedeks tiimile ja osta koduteel piima.';

  @override
  String get onboardingActDictateHint => 'Kui oled valmis, puuduta linnukest';

  @override
  String get onboardingActDictateTitle => 'Räägi Omile oma päevast';

  @override
  String get onboardingActIntro => 'Proovime Omit.';

  @override
  String get onboardingActJustNow => 'Just praegu';

  @override
  String get onboardingActMicAllow => 'Luba mikrofon';

  @override
  String get onboardingActMicBody => 'Et Omi kuuleks sind, kui sa temaga räägid.';

  @override
  String get onboardingActMicFallbackBody => 'Omi ei saada veel heli. Kasuta praegu oma telefoni.';

  @override
  String get onboardingActMicTitle => 'Omi vajab su mikrofoni';

  @override
  String get onboardingActNoAudioOmi => 'Omit pole kuulda. Veendu, et see on sees ja lähedal.';

  @override
  String get onboardingActNoAudioPhone => 'Me ei kuule sind veel. Proovi natuke valjemini rääkida.';

  @override
  String get onboardingActNotesLabel => 'Sinu päev lühidalt';

  @override
  String get onboardingActPhoneMic => 'Telefoni mikrofon';

  @override
  String get onboardingActRateTitle => 'Kas Omi meeldib sulle seni?';

  @override
  String get onboardingActRemembers => 'Omi mäletab, et sina ei peaks';

  @override
  String get onboardingActSavedToTasks => 'Salvestatud sinu ülesannetesse';

  @override
  String get onboardingActTasksLabel => 'Omi märkas sinu ülesandeid';

  @override
  String get onboardingActWriting => 'Teeme kokkuvõtet…';

  @override
  String get onboardingActYourWords => 'Seda sa ütlesid';

  @override
  String get onboardingConnectOmi => 'Ühenda Omi';

  @override
  String get onboardingConnectTapToConnect => 'Ühendamiseks puuduta oma Omit.';

  @override
  String get waitingRoomTitle => 'Alustamiseks on sul vaja Omit';

  @override
  String get waitingRoomBody =>
      'See on väike ripats, mida kannad. See muudab su vestlused kokkuvõteteks ja ülesanneteks.';

  @override
  String get waitingRoomOrderedTitle => 'Sinu Omi on teel';

  @override
  String get waitingRoomOrderedBody =>
      'Kui see kohale jõuab, tule siia tagasi ja ühenda see. Selleks kulub umbes minut.';

  @override
  String get waitingRoomArrived => 'Minu Omi jõudis kohale';

  @override
  String get waitingRoomStepOrdered => 'Tellitud';

  @override
  String get waitingRoomTrackOrder => 'Jälgi tellimust';

  @override
  String get waitingRoomTrackOrderDetail => 'Logi sisse e-postiga, millega tellisid';

  @override
  String get onboardingNoOmiYet => 'Sul pole veel Omit?';

  @override
  String get onboardingOmiNotOrdered => 'Pole veel tellinud';

  @override
  String get onboardingOmiOrdered => 'Olen selle tellinud';

  @override
  String get onboardingPermissionTapToFix => 'Puuduta parandamiseks';

  @override
  String get onTheWayTitle => 'Teel';

  @override
  String get onTheWayAlmostReady => 'Peaaegu valmis';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count salvestist',
      one: '1 salvestis',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Tegevusi veel pole';

  @override
  String get activityNewSemantics => 'Tegevus, uued üksused';

  @override
  String get activityLoadFailed => 'Kogu tegevust ei õnnestunud laadida';

  @override
  String get activityNewItem => 'Uus';

  @override
  String get activityNeedsAttention => 'Vajab tähelepanu';

  @override
  String get activityRetryAll => 'Proovi kõiki uuesti';

  @override
  String get activityAttentionStorageUnknownTitle => 'Salvestusruumi ei õnnestunud kontrollida';

  @override
  String get activityAttentionStorageSubtitle => 'Salvestised peatatud';

  @override
  String get activityAttentionUploadStalledTitle => 'Üleslaadimine on seiskunud';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ootab $count salvestist',
      one: 'Ootab 1 salvestis',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Loo märkmed uuesti';

  @override
  String get attentionSummaryFailed => 'Seda vestlust ei õnnestunud kokku võtta';

  @override
  String get activityAttentionSemantics => 'Tegevus, vajab tähelepanu';

  @override
  String connectAgentLastUsed(String time) {
    return 'Viimati kasutatud $time';
  }

  @override
  String get connectAgentDevelopers => 'MCP ja API võtmed arendajatele';

  @override
  String get connectAgentLoadFailed => 'Sinu ühendusi ei õnnestunud laadida.';

  @override
  String get connectAgentActionFailed => 'Midagi läks valesti. Proovi uuesti.';

  @override
  String get connectChatGptTitle => 'Ühenda ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Puuduta „Ühenda“ ja logi seejärel Omisse sisse';

  @override
  String get connectChatGptStepSend => 'Saada sõnum, mille me sinu eest kirjutasime';

  @override
  String get openChatGpt => 'Ava ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Ühendatud telefonis ja arvutis';

  @override
  String get tryAskingChatGpt => 'Proovi küsida ChatGPT-lt';

  @override
  String get tryAskingChatGptFooter => 'Puuduta üht, et avada ChatGPT juba sisestatud küsimusega.';

  @override
  String get chatGptExampleMeetings => 'Millega ma eilsetel koosolekutel nõustusin?';

  @override
  String get chatGptExampleTasks => 'Tee minu avatud Omi ülesannetest selle nädala plaan.';

  @override
  String get chatGptExampleGoals => 'Mida Omi minu eesmärkidest teab?';

  @override
  String get disconnectChatGpt => 'Katkesta ChatGPT ühendus';

  @override
  String get disconnectChatGptQuestion => 'Kas katkestada ChatGPT ühendus?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT ei saa enam lugeda sinu Omi mälestusi, vestlusi ega ülesandeid.';

  @override
  String connectAgentNamed(String name) {
    return 'Ühenda $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Võti „$name“ on loodud';
  }

  @override
  String get connectAgentPrepareFailed => 'Võtit ei õnnestunud luua. Kontrolli ühendust ja proovi uuesti.';

  @override
  String get copyPrompt => 'Kopeeri viip';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Kas tühistada $name võti?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name kaotab kohe ligipääsu sinu Omi mälule.';
  }

  @override
  String get reconnect => 'Ühenda uuesti';

  @override
  String get chatGptNeedsReconnect => 'Vajab rohkem juurdepääsu. Paranda uuesti ühendamisega.';

  @override
  String get summaryNotSummarizedYet => 'Veel kokku võtmata';

  @override
  String get summaryEmptyStateBody => 'Omi saab muuta selle vestluse ülevaateks, põhipunktideks ja ülesanneteks.';

  @override
  String get summaryWithOmi => 'Võta Omiga kokku';

  @override
  String summaryWithTemplate(String name) {
    return 'Võta kokku: $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Kasuta teist malli';

  @override
  String get summaryFromTheTranscript => 'Transkriptsioonist';

  @override
  String get summaryReadFullTranscript => 'Loe kogu transkriptsiooni';

  @override
  String get summarySheetTitle => 'Kokkuvõtte tegija';

  @override
  String get summaryOmiTemplateSubtitle => 'Ülevaade, põhipunktid ja ülesanded';

  @override
  String get summaryYourTemplates => 'Sinu mallid';

  @override
  String get summarySuggestedTemplates => 'Soovitatud selle vestluse jaoks';

  @override
  String get summaryBrowseTemplates => 'Sirvi malle';

  @override
  String get summaryCreateYourOwn => 'Loo oma';

  @override
  String get summaryUseForNewConversations => 'Määra minu vaikevalikuks';

  @override
  String get summaryTemplatesLoadFailed => 'Sinu malle ei õnnestunud laadida. Omi töötab endiselt.';

  @override
  String get summaryNoTemplatesYet => 'Sa pole veel ühtegi malli lisanud. Sirvi mõnda või loo oma.';

  @override
  String summarySummarizingWith(String name) {
    return 'Kokkuvõtte tegemine: $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name ei suutnud lõpetada';
  }

  @override
  String get summaryTemplateFailedBody => 'Mall ei tagastanud selle vestluse kokkuvõtet.';

  @override
  String get summaryWithOmiInstead => 'Võta hoopis Omiga kokku';

  @override
  String get summaryBusyTitle => 'Töötlemine käib veel';

  @override
  String get summaryBusyBody => 'Omi juba töötab selle vestlusega. Kokkuvõte ilmub siia, kui see valmis saab.';

  @override
  String get summaryTranscriptionPendingTitle => 'Pole veel transkribeeritud';

  @override
  String get summaryTranscriptionPendingBody => 'Kokkuvõte ilmub, kui transkriptsioon on valmis.';

  @override
  String get summaryCheckAgain => 'Kontrolli uuesti';

  @override
  String get summaryLimitTitle => 'Kokkuvõtete limiit on täis';

  @override
  String get summaryLimitBody => 'Oled viimase tunni jooksul mitu kokkuvõtet uuesti loonud. Proovi hiljem uuesti.';

  @override
  String get summaryFailedTitle => 'Kokkuvõtet ei õnnestunud teha';

  @override
  String get summaryProviderQuota => 'Lisa oma tehisintellekti teenusepakkuja kontole krediiti või kontrolli kvooti.';

  @override
  String get summaryProviderRateLimit =>
      'Sinu tehisintellekti teenusepakkuja piirab päringute sagedust. Proovi hiljem uuesti.';

  @override
  String get summaryProviderInvalidKey => 'Uuenda seadetes oma tehisintellekti teenusepakkuja API-võtit.';

  @override
  String get summaryFailedBody => 'Selle vestluse kokkuvõtte tegemisel läks midagi valesti.';

  @override
  String get noContentToDisplay => 'Sisu pole kuvamiseks';

  @override
  String get processingTakingLonger => 'Ikka käimas — see võtab kauem aega kui tavaliselt.';

  @override
  String get onDeviceAtCapTitle => 'Oled jõudnud selle kuu limiidini';

  @override
  String get onDeviceAtCapBody => 'Omi salvestab endiselt. Valige, kuidas ülejäänud kuu transkribeeritakse.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Sinu kasutus lähtestatakse $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Transkribeeri selles telefonis';

  @override
  String get onDeviceIncluded => 'Hinnas';

  @override
  String get onDeviceOptionChargingBody => 'Töötab, kui telefon laeb.';

  @override
  String get onDeviceUpgradeBody => 'Mine üle Omi Pro-le kõnelejate eristamiseks ja suurema täpsuse saamiseks';

  @override
  String get onDeviceAtCapFooter =>
      'Mõlemal juhul ei lähe midagi kaduma. Saate seda muuta jaotises Seaded › Transkriptsioon.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Samm $step/$total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi laadib kõnemudeli alla ühe korra. Pärast seda muudetakse sinu salvestused siinsamas tekstiks, ilma et need kasutuse hulka läheksid.';

  @override
  String get onDeviceSpeechModel => 'Kõnemudel';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Allalaadimine Wi-Fi kaudu · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Allalaadimine · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Umbes $time jäänud';
  }

  @override
  String get onDeviceWaitingForWifi => 'Ootab Wi-Fi-t';

  @override
  String get onDeviceDownloadFailed => 'Allalaadimine ei lõppenud';

  @override
  String get onDeviceModelNotDownloaded => 'Pole alla laaditud';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Installitud · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Selles telefonis veel pole saadaval';

  @override
  String get onDeviceSetupKeepRecording => 'Salvestage allalaadimise ajal edasi. Miski ei oota selle järel.';

  @override
  String get onDeviceSetupAudioStays => 'Heli jääb teie telefoni, kuni see on transkribeeritud.';

  @override
  String get onDeviceWifiOnly => 'Laadi alla ainult Wi-Fi kaudu';

  @override
  String get onDeviceDownloadModel => 'Laadi kõnemudel alla';

  @override
  String get onDeviceScheduleTitle => 'Millal transkribeerida';

  @override
  String get onDeviceScheduleHeadline => 'Millal peaks Omi transkribeerima?';

  @override
  String get onDeviceScheduleBody => 'Saad seda igal ajal muuta.';

  @override
  String get onDeviceScheduleCharging => 'Laadimise ajal';

  @override
  String get onDeviceScheduleChargingBody =>
      'Transkriptsioonid ilmuvad pärast laadijasse ühendamist, tavaliselt üleöö.';

  @override
  String get onDeviceBatteryAlmostNone => 'Aku: peaaegu ei kulu';

  @override
  String get onDeviceScheduleHours => 'Iga paari tunni järel';

  @override
  String get onDeviceScheduleHoursBody =>
      'Teeb akutoitel lühikeste hoogudega järele, nii et transkriptsioonid jäävad harva rohkem kui paar tundi maha.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Aku: umbes $percent% päevas';
  }

  @override
  String get onDeviceScheduleLive => 'Rääkimise ajal';

  @override
  String get onDeviceScheduleLiveBody => 'Transkribeerib regulaarselt, kui Omi on avatud.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Aku: umbes $percent% vestlustunni kohta';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration ootab transkribeerimist';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Need on valmis pärast telefoni laadijasse ühendamist. Salvestamine jätkub tavapäraselt.';

  @override
  String get onDeviceQueueHoursBody => 'Omi teeb iga paari tunni järel järele. Salvestamine jätkub tavapäraselt.';

  @override
  String get onDeviceQueueLowBatteryBody => 'Ootab laadijat, sest aku on tühjenemas. Salvestamine jätkub tavapäraselt.';

  @override
  String get onDeviceTranscribeNow => 'Transkribeeri kohe';

  @override
  String get onDeviceUsesBattery => 'Kulutab akut';

  @override
  String get onDeviceTranscribing => 'Transkribeerimine…';

  @override
  String get onDeviceWaitingForCharger => 'Ootab laadijat';

  @override
  String get onDeviceWaitingToTranscribe => 'Ootab transkribeerimist';

  @override
  String get onDeviceWaitingForSetup => 'Salvestatud, ootab seadistamist';

  @override
  String get onDeviceTranscribedOnIphone => 'Transkribeeritud selles iPhone\'is';

  @override
  String get onDeviceTranscribedOnPhone => 'Transkribeeritud selles telefonis';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Transkribeeritud ja kokku võetud selles iPhone\'is';

  @override
  String get onDeviceSummarizedByCloud => 'Kokku võtnud Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Miks seda tehti teie telefonis';

  @override
  String get onDeviceWhyLiveHoursUsed => 'Jõudsid selle kuu limiidini, seega transkribeeris Omi selle sinu telefonis.';

  @override
  String get onDeviceWhySavingLiveHours => 'Valisid selles telefonis transkribeerimise, et kasutust säästa.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Ka kokkuvõte koostati selles iPhone\'is.';

  @override
  String get onDeviceWhyNoSummary =>
      'Seadmes loodud transkriptsioonide kokkuvõtted on välja lülitatud, seega kokkuvõtet pole.';

  @override
  String get onDeviceWhyCloudTitle => 'Miks Omi Cloud selle kokkuvõtte koostas';

  @override
  String get onDeviceWhyCloudIphone =>
      'See iPhone ei suuda ise kokkuvõtteid teha (selleks on vaja iPhone 15 Pro või uuemat). Transkriptsioon tehti teie telefonis ja kokkuvõtte jaoks saadeti Omile ainult selle tekst. See ei lähe sinu kasutuse hulka.';

  @override
  String get onDeviceWhyCloudPhone =>
      'See telefon ei suuda ise kokkuvõtteid teha. Transkriptsioon tehti teie telefonis ja kokkuvõtte jaoks saadeti Omile ainult selle tekst. See ei lähe sinu kasutuse hulka.';

  @override
  String get onDeviceRedoWithCloud => 'Tee uuesti Omi Cloudiga';

  @override
  String get onDeviceRedoHint => 'Mine üle Omi Pro-le kõnelejate eristamiseks ja suurema täpsuse saamiseks';

  @override
  String get onDeviceKeepEverything => 'Jäta seadmes loodud transkriptsioonide kokkuvõtted vahele';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Seadmes loodud transkriptsioonidest ei tehta automaatselt kokkuvõtteid. Omi võib endiselt saada heli reaalajas transkribeerimisel ja pilvega sünkroonimisel ning teksti vestlemisel, muutmisel või pärast selle sätte väljalülitamist.';

  @override
  String get onDeviceAfterLiveHours => 'Kui jõuad oma limiidini';

  @override
  String get onDeviceWhen => 'Millal';

  @override
  String get onDeviceSummaries => 'Kokkuvõtted';

  @override
  String get onDeviceSummariesOnIphone => 'Selles iPhone\'is';

  @override
  String get onDeviceSummariesCloud => 'Omi Cloudi abil';

  @override
  String get onDeviceSaveLiveHours => 'Transkribeeri alati selles telefonis';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Säästab kasutust. Kõneleja silte pole.';

  @override
  String get onDeviceOnThisPhone => 'Selles telefonis';

  @override
  String get onDeviceAudioWaiting => 'Telefonis ootav heli';

  @override
  String get onDeviceRemoveModel => 'Eemalda kõnemudel';

  @override
  String get onDeviceRemoveModelTitle => 'Kas eemaldada kõnemudel?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Salvestused ootavad selles telefonis, kuni laed selle uuesti alla või sinu kasutus lähtestatakse.';

  @override
  String get onDeviceRemove => 'Eemalda';

  @override
  String get onDeviceFinishSetupTitle => 'Transkriptsioonide nägemiseks lõpetage seadistamine';

  @override
  String get onDeviceFinishSetupBody =>
      'Oled jõudnud selle kuu limiidini. Omi salvestab heli endiselt sinu telefoni. Laadi kõnemudel alla ja see jõuab järele.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Allalaadimine $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'See telefon ei saa kõnemudelit veel käitada. Heli jääb salvestatuks, kuni sinu kasutus lähtestatakse või täiendad.';

  @override
  String get onDeviceEntrySubtitle => 'Kui jõuad limiidini, transkribeeri selles telefonis';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% kasutatud · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% kasutatud · salvestamist on jäänud umbes $hours tundi · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Hangi rohkem kasutust';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Kõne ettevalmistamine · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Salvestus, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Ootab transkribeerimist';
  }

  @override
  String get heldAudioLiveTitle => 'Pilvetranskriptsioon on peatatud';

  @override
  String get heldAudioLiveBody => 'Oled jõudnud selle kuu limiidini. Omi jätkab salvestamist.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes min salvestatud pärast limiiti';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration ootel';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration ootab transkribeerimist';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ja veel $count',
      one: 'ja veel 1',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Sinu ootel salvestiste transkribeerimine';

  @override
  String get processingPaused => 'Töötlus on peatatud. Oled jõudnud selle kuu piiranguni.';

  @override
  String get processingStored => 'Teie salvestised jäävad hilisemaks alles.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% selle kuu ajast.';
  }

  @override
  String get processingNewestFirst =>
      'Töötleme esmalt uusimad salvestised saadaoleva mahu piires. Ülejäänud jäävad ootele.';

  @override
  String get processingProgress => 'Sinu ootel salvestiste töötlemine…';

  @override
  String get waitingForTranscriptionAllowance => 'Ootab saadaolevat transkribeerimismahtu';

  @override
  String get processingDeferred => 'Ootab töötlemist';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count vestlust ootel',
      one: '1 vestlus ootel',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'Salvestatud $saved / $total helist';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi salvestab edasi';

  @override
  String get episodeNow => 'Praegu';

  @override
  String episodeLiveFor(String duration) {
    return 'Otse · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count hetke',
      one: '1 hetk',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Hetked';

  @override
  String get episodeFollowUps => 'Järgmised sammud';

  @override
  String get episodeOpenTranscript => 'Ava transkriptsioon';

  @override
  String get episodeSoFar => 'Seni';

  @override
  String get episodeUpdatedJustNow => 'Uuendatud just praegu · täielikud märkmed lõpus';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Uuendatud $minutes min tagasi · täielikud märkmed lõpus';
  }

  @override
  String get episodeNotesUnavailable => 'Jooksvad märkmed ei uuene. Vaata praegu transkriptsiooni.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Salvestamine · $duration';
  }

  @override
  String get episodePrevious => 'Eelmine episood';

  @override
  String captureChunksPending(int pending) {
    return 'Ootel lõigud: $pending';
  }

  @override
  String get episodeNotesSoon => 'Märkmed ilmuvad pärast esimesi vestlusminuteid.';

  @override
  String get episodeWrapUpNow => 'Lõpeta kohe';

  @override
  String get episodeWrapsUpHint => 'Omi lõpetab selle, kui liigud edasi';

  @override
  String episodeTaskCaptured(String text) {
    return 'Ülesanne tabatud: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Meeldetuletus tabatud: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Ülesanne salvestatud: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'lisatakse $duration sinu Omist';
  }

  @override
  String get episodeListeningNow => 'Kuulab praegu';

  @override
  String get deviceHeardToday => 'Täna kuuldud';

  @override
  String get deviceToSync => 'sünkroonida';

  @override
  String get deviceRightNow => 'Praegu';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Otseepisood · $duration';
  }

  @override
  String get deviceCatchingUp => 'Järele jõudmas';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done / $total min';
  }

  @override
  String get deviceControls => 'Juhtimine';

  @override
  String homeBackgroundLine(String items) {
    return 'Lisaks: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Vajuta Omi nuppu';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Üks lühike vajutus. Siis küsi mida iganes.';

  @override
  String get deviceOnboardingAskNowTitle => 'Esita oma küsimus';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Ütle see valjusti. Omi kuulab.';

  @override
  String get deviceOnboardingPressAgainHint => 'Valmis? Vajuta nuppu uuesti, et saata.';

  @override
  String trialUpsellTitle(int days) {
    return 'Proovi Omi Pro\'d tasuta $days päeva';
  }

  @override
  String get trialUpsellCardNote => 'Alustamiseks lisa kaart. Täna sa midagi ei maksa.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return '$days päeva pärast algab tasuline pakett allpool toodud hinnaga, kui sa enne ei tühista. Tühista: Seaded > Plaan ja kasutus.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Võta $days-päevane proov';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Alusta $days-päevast tasuta proovi';
  }

  @override
  String get pairingPowerOnTitle => 'Lülitage oma Omi sisse';

  @override
  String get pairingPowerOnSubtitle => 'Vajuta korra nuppu ja hoia telefoni lähedal.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Ongi kõik. Omi salvestab su vestlusi taustal edasi.';

  @override
  String get noThanks => 'Ei, aitäh';

  @override
  String get recapInTheBackground => 'Taustal';

  @override
  String retentionOfferAccept(int percent) {
    return 'Jää $percent% allahindlusega';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Jää ja maksa $price kuus järgmised $months kuud.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Valmis. $percent% allahindlust järgmised $months kuud.';
  }

  @override
  String get othersSpeakerLabel => 'Teised';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Tehtud';

  @override
  String get openLoopAnswerRemind => 'Meenuta hiljem';

  @override
  String get openLoopAnswerDrop => 'Jäta ära';

  @override
  String get syncRejectionInvalidDate => 'Vigane salvestuse kuupäev';

  @override
  String get syncDeleteKeptUploading => 'Mõned osad on endiselt üleslaadimisel ja need jäeti alles';

  @override
  String get syncRejectionServer => 'Server lükkas tagasi';

  @override
  String get syncRejectionTooLarge => 'Liiga suur';

  @override
  String get syncCardUploadsPaused => 'Üleslaadimine on hetkeks peatatud. See jätkub automaatselt.';

  @override
  String episodeContinues(Object title) {
    return 'Jätkab “$title”';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· alates $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Märkmed algavad, kui saabub lõplik transkriptsioon.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Lõplik transkriptsioon jääb umbes $duration maha';
  }

  @override
  String get livePreviewCatchingUp => 'Lõplik transkriptsioon jõuab järgi';

  @override
  String get livePreviewNoEngineBody => 'Teie sõnad ilmuvad siia ühe kuni kahe minuti pärast.';

  @override
  String get livePreviewOnPhoneDivider => 'Just praegu, selles telefonis';

  @override
  String get livePreviewTurnOnLiveText => 'Lülita reaalajas tekst sisse';

  @override
  String get onTheWayUploadsByItself => 'Laadib ise üles. Vestlused täituvad, kui see kohale jõuab.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Laadib ise üles, kui olete taas võrgus. Vestlused täituvad, kui see kohale jõuab.';

  @override
  String get onTheWayDayUploading => 'Laadib üles';

  @override
  String get onTheWayDayNext => 'Järgmine';

  @override
  String get onTheWayDayQueued => 'Järjekorras';

  @override
  String get onTheWayNoDate => 'Kuupäeveta';

  @override
  String get onTheWayFootnote =>
      'Salvestised, mis ei õnnestu, proovitakse taustal pidevalt uuesti. Kõik, mida me ei suuda transkribeerida, raporteeritakse meile automaatselt.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count salvestist pole veel üles laaditud. Kustutamisel kaotad need — jäta rakendus avatuks, et üleslaadimine lõpule viia.',
      one:
          '1 salvestis pole veel üles laaditud. Kustutamisel kaotad selle — jäta rakendus avatuks, et üleslaadimine lõpule viia.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Vaata enne lahkumist, mis sinu andmetega juhtub.';

  @override
  String get deletePauseConfirmation => 'Omi on peatatud. Võid salvestamist igal ajal jätkata.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count salvestist on endiselt töötlemisel. Neid hoitakse teie kontol veel ',
      one: '1 salvestis on endiselt töötlemisel. Seda hoitakse teie kontol veel ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days päeva.',
      one: '1 päev.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Sinu mälestused ja vestlused kustutatakse $days päeva pärast.',
      one: 'Sinu mälestused ja vestlused kustutatakse 1 päeva pärast.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Sinu rakendused ja integratsioonid ühendatakse kohe lahti.';

  @override
  String get deleteSubscriptionImmediately => 'Sinu tellimus tühistatakse kohe.';

  @override
  String get deleteRestoreTitle => 'Sinu konto ootab kustutamist';

  @override
  String get deleteRestoreSubtitle => 'Mõtlesid ümber? Taasta oma konto enne selle kustutamist.';

  @override
  String get deleteRestoreKeepData => 'Taasta oma mälestused ja vestlused.';

  @override
  String get deleteRestoreBillingNotice =>
      'Sinu tellimus jääb tühistatuks. Ühenda rakendused ja integratsioonid pärast taastamist uuesti.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Teil on veel $days päeva aega oma konto taastamiseks.',
      one: 'Teil on veel 1 päev aega oma konto taastamiseks.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Taasta minu konto';

  @override
  String get deleteFinishButton => 'Lõpeta kustutamine';

  @override
  String get deleteFinishNowButton => 'Kustuta minu konto kohe';

  @override
  String get deleteFinishNowWarning =>
      'See lõpetab konto taastamise võimaluse. Sinu konto ja selle salvestised kustutatakse jäädavalt.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Teil on vähem kui üks päev aega oma konto taastamiseks.';

  @override
  String get deleteFinishNowTitle => 'Kas kustutada oma konto?';

  @override
  String get syncHealthAlerts => 'Sünkroonimise hoiatused';

  @override
  String get syncHealthAlertsDescription => 'Teavita, kui Omi pole üle päeva salvestusi sünkrooninud';

  @override
  String get syncStallAlertTitle => 'Omi ei sünkrooni';

  @override
  String syncStallAlertBody(int hours) {
    return 'Üle $hours tunni pole sinu Omist sünkroonitud ühtegi salvestust. Ava Omi ja kontrolli seadme ühendust.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi ei sünkrooni';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Üle $hours tunni pole sünkroonitud ühtegi salvestust';
  }

  @override
  String get yearlySwitchTitle => 'Mine üle aastasele';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Säästa $amount aastas';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Säästa aastamaksega $amount aastas';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Aastane: $monthly/kuu esimesel aastal';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Arveldatakse kord aastas: esimene aasta $price, seejärel $yearly aastas';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Sama pakett, makse kord aastas';

  @override
  String get yearlySwitchPlanLabel => 'Pakett';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price aastas';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Esimene aasta';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/kuu, $price aastas';
  }

  @override
  String get yearlySwitchDueToday => 'Tasuda täna';

  @override
  String get yearlySwitchRenews => 'Uueneb';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date hinnaga $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Sisaldab krediiti selle kuu ülejäänud aja eest.';

  @override
  String get yearlySwitchDeclined => 'Makse lükati tagasi. Maksad endiselt igakuiselt.';

  @override
  String get yearlySwitchFailed => 'Üleminek ebaõnnestus. Maksad endiselt igakuiselt.';

  @override
  String get yearlySwitchPreviewFailed => 'Hinda ei õnnestunud laadida.';

  @override
  String get yearlySwitchUnavailable => 'Aastamaks pole sinu paketile praegu saadaval.';

  @override
  String get yearlySwitchDoneTitle => 'Maksad nüüd kord aastas';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Täna võeti $amount. Uueneb $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Saada sõnum rakenduses $app. See ekraan uueneb, kui Omi selle kätte saab.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Hangi uus kood ja saada see rakendusest $app.';
  }

  @override
  String get episodeWritingNotes => 'Kirjutame märkmeid…';

  @override
  String get homeStepTranscribing => 'Transkribeerime…';

  @override
  String get episodeWritingNotesDetail => 'Kõigepealt lõpetame transkriptsiooni. Võid sellelt lehelt lahkuda.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Katab kuni $time · täielikud märkmed lõpus';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Transkribeeritud kuni $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration salvestatud';
  }

  @override
  String get liveAudioSavedDetail => 'Kõnelejad ja lõplik transkriptsioon ilmuvad siia üleslaadimise ajal.';

  @override
  String get searchNoiseFilter => 'Lühiklipid';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count vestlust',
      one: '1 vestlus',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count kohta',
      one: '1 koht',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Näita kõiki ($count)';
  }

  @override
  String get reviewChangeSeeEvidence => 'Vaata tõendeid';

  @override
  String get reviewChangeViewTask => 'Vaata ülesannet';

  @override
  String get dreamReportShadowBanner =>
      'Eelvaate režiim: Dream näitab, mida see muudaks, kuid sinu kontol ei muutu veel midagi.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Loetud $records üksust · $tokens tokenit';
  }

  @override
  String get dreamReportFeedback => 'Teatatud Omi tiimile';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count/$limit käivitust täna';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count muudatust ootel',
      one: '1 muudatus ootel',
      zero: 'Ootel muudatusi pole',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count vanemat muudatust vahele jäetud',
      one: '1 vanem muudatus vahele jäetud',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count aruannet hoiti privaatsuse tõttu tagasi',
      one: '1 aruanne hoiti privaatsuse tõttu tagasi',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → telefon';

  @override
  String get syncStepLabelUpload => 'Üleslaadimine';

  @override
  String get syncStepLabelTranscribe => 'Transkriptsioon';

  @override
  String get syncDetailsForSupport => 'Klienditoele';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Koostatakse teie telefonis, samal ajal kui räägite. Täielikud märkmed saabuvad koos lõpliku transkriptsiooniga.';

  @override
  String get episodeOnThisPhone => 'Selles telefonis';

  @override
  String get livePreviewNoEngineTitle => 'Salvestab turvaliselt';

  @override
  String get onTheWayDetailsForSupport => 'Üksikasjad toe jaoks';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count lühikest klippi on peidetud',
      one: '1 lühike klipp on peidetud',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Kuva';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Peida $count lühikest klippi',
      one: 'Peida 1 lühike klipp',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Rakenda kogu salvestisele';

  @override
  String get speakerSelectionChanged => 'Kõneleja muutus. Vali read uuesti.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Salvestis on liiga suur. Vali ühes vestluses vähem ridu.',
        'partial': 'Mõned read salvestati. Vali ülejäänud ja proovi uuesti.',
        'other': 'Mõned read salvestati. Vali ülejäänud ja proovi uuesti.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nimetati ümber $count rida ainult saadaolevates vestlustes.',
      one: 'Nimetati ümber 1 rida ainult saadaolevates vestlustes.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Selle hääle muud read (salvestise ulatus kinnitamata)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Lõpetamine…';

  @override
  String get buildAndShareApp => 'Looge ja jagage oma kohandatud rakendust';

  @override
  String get membersAndCounting => '8000+ liiget ja arv kasvab.';

  @override
  String get privacyIntro =>
      'Omi-s oleme pühendunud teie privaatsuse kaitsmisele. See leht võimaldab teil kontrollida, kuidas teie andmeid säilitatakse ja kasutatakse.';

  @override
  String get dataProtectionDesc =>
      'Teie andmed on vaikimisi kaitstud tugeva krüpteerimisega. Vaadake allpool oma seadeid ja tulevasi privaatsusvalikuid.';

  @override
  String get transcriptionConfig => 'Seadistage STT pakkuja';

  @override
  String get importDataConfig => 'Importige andmed teistest allikatest';

  @override
  String get understandingSubtitle => 'Teie vestlustest mõistetud sõnad.';

  @override
  String get rememberingSubtitle => 'Teie jaoks meeles peetud faktid ja üksikasjad.';

  @override
  String get debugLogsDesc => 'Aitab diagnoosida probleeme';

  @override
  String get deleteKnowledgeGraphMessage =>
      'See kustutab kõik tuletatud teadmiste graafi andmed (sõlmed ja ühendused). Teie algsed mälestused jäävad turvaliseks. Graaf taastatakse aja jooksul või järgmise päringu korral.';

  @override
  String get deleteKnowledgeGraphDesc => 'Tühjenda kõik sõlmed ja ühendused';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Kui meie mudel paraneb, saame pakkuda teie salvestiste jaoks paremaid transkriptsioone.';

  @override
  String get bestInClassTranscription => 'Parim oma klassis transkriptsioon nullseadistusega';

  @override
  String get optimizedForConversation => 'Optimeeritud vestluseks';

  @override
  String get highAccuracy => 'Kõrge täpsus';

  @override
  String get privacyFirst => 'Privaatsus esmalt';

  @override
  String get keepGoing => 'Jätkake, teil läheb suurepäraselt';

  @override
  String get personalGrowthJourney => 'Teie isikliku arengu teekond AI-ga, mis kuulab iga teie sõna.';

  @override
  String get memoryAllowUse => 'Luba kasutamine';

  @override
  String get memoryDontUse => 'Ära kasuta';

  @override
  String get alwaysInContext => 'Alati kontekstis';

  @override
  String get firmwareBatteryAbove15 => 'Aku üle 15%';

  @override
  String get configureSttProvider => 'Seadista STT pakkuja';

  @override
  String get clearAllNodesAndConnections => 'Kustuta kõik sõlmed ja ühendused';

  @override
  String get welcomeToOmiDescription =>
      'Tere tulemast Omi juurde! Teie AI kaaslane on valmis aitama vestluste, ülesannete ja muuga.';

  @override
  String get conversationsProcessedAutomatically => 'Vestlusi töödeldakse automaatselt';

  @override
  String get getInsightsInstantly => 'Saate kohe ülevaateid ja kokkuvõtteid';

  @override
  String get dailyScoreDescription => 'Skoor, mis aitab teil paremini\nkeskenduda täitmisele.';

  @override
  String get startConversation => 'Alustage vestlust ja laske maagia alata';

  @override
  String get wearableAiCompanion => 'Kantav AI kaaslane';

  @override
  String get organizeAndControlMemories => 'Korraldage ja kontrollige oma mälestusi';

  @override
  String get setAllMemoriesToPrivate => 'Määra kõik mälestused privaatseks';

  @override
  String get setAllMemoriesToPublic => 'Määra kõik mälestused avalikuks';

  @override
  String get selectPreferredLanguageForBestExperience => 'Valige oma eelistatud keel parima Omi kogemuse jaoks';

  @override
  String get enableFeaturesForBestExperience => 'Lubage funktsioonid parima Omi kogemuse jaoks oma seadmes.';

  @override
  String get deliveryTimeDescription => 'Millal saada päevast kokkuvõtet';

  @override
  String get configureSTTProvider => 'Konfigureerige STT pakkuja';

  @override
  String get setConversationEndDescription => 'Määrake, millal vestlused automaatselt lõpevad';

  @override
  String get clearNodesDescription => 'Kustuta kõik sõlmed ja ühendused';

  @override
  String get deleteKnowledgeGraphWarning =>
      'See kustutab kõik tuletatud teadmiste graafiku andmed. Teie algse mälestused jäävad turvaliseks.';

  @override
  String get createAndShareYourApp => 'Loo ja jaga oma rakendust';

  @override
  String get e2eeDescription =>
      'Otsast otsani krüpteerimine on privaatsuse kuldstandard. Kui see on lubatud, krüpteeritakse teie andmed teie seadmes enne nende saatmist meie serveritesse. See tähendab, et keegi, isegi mitte Omi, ei saa teie sisule juurde pääseda.';

  @override
  String get secureEncryptionDescription =>
      'Teie andmed on krüpteeritud teile ainulaadse võtmega meie serverites, mis asuvad Google Cloudis. See tähendab, et teie toorandmed pole kellelegi kättesaadavad, sealhulgas Omi töötajatele või Google\'ile, otse andmebaasist.';

  @override
  String get e2eeCardDescription =>
      'Lubab maksimaalse turvalisuse, kus ainult teie saate oma andmetele juurde pääseda. Puudutage, et rohkem teada saada.';

  @override
  String get yourOmiUnleashed => 'Teie Omi, vabastatud. Minge piiramatu juurde lõputute võimaluste jaoks.';

  @override
  String get privacyIntroText =>
      'Omis võtame teie privaatsust väga tõsiselt. Tahame olla läbipaistvad andmete osas, mida kogume ja kuidas neid kasutame. Siin on see, mida peate teadma:';

  @override
  String get commitmentText =>
      'Oleme pühendunud kasutama kogutud andmeid ainult Omi paremaks muutmiseks. Teie privaatsus ja usaldus on meile ülimalt olulised.';

  @override
  String get thankYouText =>
      'Täname, et olete Omi väärtuslik kasutaja. Kui teil on küsimusi või muresid, võtke meiega ühendust aadressil team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'See kustutab kõik tuletatud teadmusgraafi andmed (sõlmed ja ühendused). Teie algsed mälestused jäävad turvaliseks. Graaf ehitatakse aja jooksul või järgmise päringu korral uuesti üles.';

  @override
  String get howPeopleWorks =>
      'Kui inimene on loodud, võite minna vestluse transkriptsiooni juurde ja määrata talle vastavad segmendid, nii saab Omi ka tema kõnet tuvastada!';

  @override
  String get buildAndShareYourCustomApp => 'Ehita ja jaga oma kohandatud rakendust';

  @override
  String get onboardingChooseYourPreference => 'Vali oma eelistus';

  @override
  String get onboardingGrantRequiredAccess => 'Anna nõutav juurdepääs';

  @override
  String get apiEnvironmentDescription => 'Valige, millise serveriga ühenduda';

  @override
  String get phoneCallsUpsellFeature4 => 'Teie kõned jäävad privaatseks ja turvaliseks';

  @override
  String get omisStorageDesc =>
      'Kui teie Omi pole telefoniga ühendatud, salvestab see heli kohalikult sisseehitatud mällu. Te ei kaota kunagi salvestist.';

  @override
  String get permissionsSetupDescription => 'Lubage mõned õigused, et Omi saaks oma võlu avaldada.';

  @override
  String get architectSubtitle => 'Võimas AI — tuhanded vestlused + agentne automatiseerimine';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current / $total';
  }

  @override
  String get newestFirst => 'Uusimad esmalt';

  @override
  String get backgroundModeNote => 'Praegu töötab ainult Omi seadmetega ja seda täiustatakse pidevalt.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Salvestamata ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Kiire ülevaade viimase kahe päeva häältest';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Ootel transkriptsioonid $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi ei saada heli — puudutage uuesti ühendamiseks';

  @override
  String get capturePendantDisconnectedDetail =>
      'Ripats kaotas ühenduse selle telefoniga. Omi loob ühenduse ise uuesti, kui ripats on sisse lülitatud ja lähedal. Kõik varem salvestatu on alles.';

  @override
  String get capturePendantDisconnectedShort => 'Omi loob ühenduse ise uuesti';

  @override
  String pinPersonSubtitle(String name) {
    return 'Hoia $name alles ja oota teda oma vestlustes';
  }

  @override
  String get pinPersonHonestLine => 'Omi küsib enne sarnaste häälte sobitamist.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Jah tõstab inimese $name kindlust.';
  }

  @override
  String get localCopiesSection => 'Kohalikud koopiad';

  @override
  String get forYou => 'Sulle';

  @override
  String get stopThese => 'Peata need';

  @override
  String get addToTasks => 'Lisa ülesannetesse';

  @override
  String get showInTranscript => 'Näita transkriptsioonis';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Tähtaeg umbes $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Esialgne tähtaeg $date';
  }

  @override
  String get openTask => 'Ava ülesanne';

  @override
  String get completeTask => 'Lõpeta ülesanne';

  @override
  String get reopenTask => 'Ava ülesanne uuesti';

  @override
  String get addingToTasks => 'Lisatakse ülesannetesse';

  @override
  String get taskAddedToTasks => 'Ülesanne loodud';

  @override
  String get completedStatus => 'Lõpetatud';

  @override
  String get notCompletedStatus => 'Ootel';

  @override
  String get referralAffiliate => 'Partnerprogramm';

  @override
  String get referralCampaignTerms =>
      'Sõbrad saavad Omi seadmetelt 10% soodustust. Esimese 2 erineva sõbra ostud annavad 2 kuud Pro-d, järgmise 3 erineva sõbra ostud veel 3 kuud. Kuni 5 sõpra ja kokku 5 kuud.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months kuud Pro-d · $count/$target ostu';
  }

  @override
  String get referralClaim => 'Võta preemia';

  @override
  String referralClaimed(int months) {
    return '$months Pro-kuud võetud';
  }

  @override
  String get referralRewardPending => 'Preemia säilib tasulise tellimuse lõpuni.';

  @override
  String get referralCampaignTitle => 'Soovita Omit. Saa Pro tasuta.';

  @override
  String get referralCampaignSubtitle => 'Neile 10% allahindlust Omile. Sulle kuni 5 kuud Pro.';

  @override
  String get referralShareInvite => 'Jaga kutset';

  @override
  String get referralYourRewards => 'Sinu preemiad';

  @override
  String get referralRewardFirstTitle => '2 kuud Pro';

  @override
  String get referralRewardFirstDetail => 'Kui 2 sõpra ostavad Omi';

  @override
  String get referralRewardSecondTitle => 'Veel 3 kuud';

  @override
  String get referralRewardSecondDetail => 'Kui veel 3 sõpra ostavad';

  @override
  String get referralClaimShort => 'Lunasta';

  @override
  String get paymentDeclinedTitle => 'Sinu kaart lükati tagasi';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Uuenda kaarti või saa $plan tagasi hinnaga $price kuus';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Sinu aastamakse $yearly ei läinud läbi. $date või hiljem viime su üle kuupaketile hinnaga $monthly kuus. Aastapaketi säilitamiseks uuenda oma kaarti või tühista tellimus: $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Sul on nüüd kuupakett';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date võeti $price ja pakett uueneb igakuiselt. Tühista: $settings. Tagasimakse saamiseks kirjuta aadressile $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Sinu Omi pakett ei alanud. Uuenda oma kaarti, et see sisse lülitada.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Uuenda kaarti, et säilitada $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Uuenda kaarti, et $plan tagasi saada';
  }

  @override
  String get hasLinkedTasksLabel => 'Sisaldab seotud ülesandeid';

  @override
  String get hasTasksFilter => 'Ülesannetega';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Värskendust ei paigaldatud. Sinu ripats töötab edasi praeguse püsivaraga ($version). Võta värskenduse kordamise asemel ühendust toega.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Mine üle igakuisele';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price kuus';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Asendab tasumata aastamakse $yearly. Uueneb igakuiselt. Tühista igal ajal.';
  }

  @override
  String get monthlySwitchDeclined => 'Makse lükati tagasi. Sinu pakett ei muutunud.';

  @override
  String get monthlySwitchUnavailable => 'Üleminek pole praegu saadaval. Uuenda selle asemel kaarti.';

  @override
  String get monthlySwitchDoneTitle => 'Maksad nüüd igakuiselt';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'Täna makstud $price. Uueneb igakuiselt.';
  }

  @override
  String get processingDeleteScopeChanged => 'Töötlemise loend on muutunud. Vaata see üle ja proovi uuesti.';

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
      other: '$limitString tasuta minutit',
      one: '$limitString tasuta minut',
    );
    return '$usedString/$_temp0 kasutatud';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Lähtestub $date';
  }

  @override
  String get freeCapBody => 'Tasuta transkribeerimine pilves on peatatud.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Piiramatu pilvetranskriptsioon';

  @override
  String get freeCapProAccuracy => 'Parim täpsus';

  @override
  String get freeCapProWaiting => 'Transkribeerib ootel salvestused';

  @override
  String get planChoiceRowTitle => 'Vali, kuidas transkribeerimist jätkata';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro või selles telefonis';

  @override
  String get freeCapPhoneSubtitle => 'Tasuta. Jääb sisse, kuni lülitad tagasi.';

  @override
  String get transcribingOnThisPhone => 'Transkribeerimine selles telefonis';

  @override
  String get getPro => 'Hangi Pro';

  @override
  String get unlock => 'Ava';

  @override
  String get transcribeWith => 'Transkribeeri';

  @override
  String get omiCloud => 'Omi pilv';

  @override
  String get thisPhone => 'See telefon';

  @override
  String get onDeviceReady => 'Valmis';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Alles $left/$limit min · lähtestub $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return 'Saadaval $minutes pilveminutit';
  }

  @override
  String get switchBack => 'Lülita tagasi';

  @override
  String get setUpThisPhone => 'Seadista see telefon';

  @override
  String get speechRecognition => 'Kõnetuvastus';

  @override
  String get audioStaysOnPhone => 'Heli jääb su telefoni';

  @override
  String onDeviceModelDownloadSize(int size) {
    return '$size MB allalaadimine';
  }

  @override
  String get downloadNow => 'Laadi kohe alla';

  @override
  String get onWifiLater => 'Hiljem Wi-Fi kaudu';

  @override
  String get conversationWritingSummary => 'Kirjutame sinu kokkuvõtet…';

  @override
  String get onTheWayServerWork => 'Serveri teatatud töö';

  @override
  String get finishNothingToProcess => 'Veel pole midagi töödelda.';

  @override
  String get finishStillProcessing => 'Veel töödeldakse. See ilmub avalehele.';

  @override
  String get finishBackToHome => 'Tagasi avalehele';

  @override
  String get conversationSummaryWhenItEnds => 'Kokkuvõte, kui see vestlus lõpeb';

  @override
  String get deviceUploadsWaitingOnServer => 'Üleslaadimised ootavad serveris';

  @override
  String get syncSectionUploaded => 'Üles laaditud';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Teie audio on turvaliselt teie seadmes või telefonis';

  @override
  String conversationSummaryThrough(String time) {
    return 'Kokkuvõte kuni $time';
  }

  @override
  String get conversationRecentTranscript => 'Hiljutine transkriptsioon';

  @override
  String get finishAlreadySaved => 'Juba salvestatud. See on avalehel.';

  @override
  String get finishAudioNotReceived => 'Heli on veel teel.';

  @override
  String get finishFailedOffline => 'See ei õnnestunud. Sinu heli on alles.';

  @override
  String get finishFailed => 'See ei õnnestunud. Sinu heli on alles.';

  @override
  String get micBlockedCannotRecord => 'Luba mikrofon salvestamiseks.';

  @override
  String get couldNotStartRecording => 'Salvestamist ei saanud alustada.';

  @override
  String get restorePurchasesFailed => 'Sinu plaani ei saanud kontrollida.';

  @override
  String get firmwareCheckFailed => 'Värskendusi ei saanud kontrollida.';

  @override
  String get conversationStillPublic => 'See on endiselt lingiga jagatud.';

  @override
  String get goalSaveFailed => 'Sinu eesmärki ei saanud salvestada.';

  @override
  String get goalDeleteFailed => 'Kustutamine ei õnnestunud. Eesmärk taastati.';

  @override
  String get goalsLoadFailed => 'Sinu eesmärke ei saanud laadida.';

  @override
  String get missingTargetEndedRecording => 'See salvestis on lõppenud.';

  @override
  String get missingTargetMemory => 'See mälestus on kadunud.';

  @override
  String get missingTargetTask => 'See ülesanne on kadunud.';

  @override
  String get missingTargetConversation => 'Seda vestlust ei saanud avada.';

  @override
  String get couldNotRefreshConversations => 'Värskendamine ei õnnestunud.';

  @override
  String get connectDeviceForOfflineSync => 'Ühenda oma Omi sünkroonimiseks.';

  @override
  String get useDifferentAccountMessage => 'Sa logitakse välja ja selle telefoni Omi seaded lähtestatakse.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Prille ei leitud. Kas need on sisse lülitatud?';

  @override
  String get couldNotMoveTask => 'Ülesannet ei saanud teisaldada.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kustutatud. $count lukus ülesannet jäeti alles.',
      one: 'Kustutatud. 1 lukus ülesanne jäeti alles.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Seda muudatust ei saanud salvestada.';

  @override
  String get couldNotLoadNotificationSettings => 'Sinu seadeid ei saanud laadida.';

  @override
  String get waitForOmiToFinish => 'Oota, kuni Omi lõpetab.';

  @override
  String get voiceNoteTooShort => 'Liiga lühike. Salvestamiseks hoia all.';

  @override
  String get submitAppMissingFields => 'Esitamiseks lisa nimi, kirjeldus, pilt, kategooria ja võimekus.';

  @override
  String get appSetupNotFinished => 'Seadistus pole veel lõpetatud.';

  @override
  String get finishNothingKeptTitle => 'Pole midagi säilitada';

  @override
  String get submitAppFinishDetails => 'Esitamiseks täienda ülaltoodud võimekuse ja hinnakujunduse üksikasjad.';

  @override
  String get finishNothingNew => 'Midagi uut pole veel.';

  @override
  String get takingLongerThanUsual => 'Kestab tavalisest kauem. See jõuab varsti avalehele.';

  @override
  String get couldNotCheckOnIt => 'Selle kohta ei saanud kontrollida. Proovi uuesti.';

  @override
  String get upgradeToOpenThisOne => 'Selle avamiseks uuenda plaani.';

  @override
  String get missingTargetConversationGone => 'See vestlus kustutati.';

  @override
  String get cantConnectRightNow => 'Praegu ei saa ühendust luua.';

  @override
  String get loadOlderFailed => 'Vanemaid ei saanud laadida. Proovimiseks puuduta.';

  @override
  String listeningWithDuration(String duration) {
    return 'Kuulan · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Oota, kuni see lõpeb, et seda muuta.';

  @override
  String get finishedSummaryReady => 'Kokkuvõte on valmis';

  @override
  String get writingSummaryStatus => 'Kirjutan kokkuvõtet…';

  @override
  String get stillWorkingOnIt => 'Töötame veel selle kallal.';

  @override
  String get deviceReadyToUse => 'Valmis kasutamiseks';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Teie seadme püsivara on selle värskenduse jaoks liiga vana. Seadme värskendamiseks abi saamiseks võtke ühendust klienditoega.';

  @override
  String get firmwareUpdateAppRequired =>
      'See püsivara värskendus vajab Omi rakenduse uuemat versiooni. Värskendage rakendust oma rakenduste poes ja kontrollige seejärel uuesti.';

  @override
  String get quietPayerTitle => '5 päeva pole salvestisi';

  @override
  String get quietPayerMessage => 'Kontrolli oma Omit.';

  @override
  String get quietPayerCheck => 'Kontrolli';

  @override
  String get playManageSubscription => 'Halda tellimust';

  @override
  String get playBilledByGoogle => 'Arveldus Google Play kaudu';

  @override
  String get playPurchasePending => 'Makse ootel. Omi Pro algab, kui Google Play selle kinnitab.';

  @override
  String get playRestoreOtherSignIn =>
      'Sinu Omi Pro on teisel kontol. Logi sisse ostuks kasutatud kontoga või võta ühendust klienditoega.';

  @override
  String get playRestoreUnavailable => 'Ostu ei saanud kinnitada. Proovi uuesti või võta ühendust klienditoega.';

  @override
  String get playRestoreSwitch => 'Vaheta kontot';

  @override
  String get playRestoreSupport => 'Võta toega ühendust';

  @override
  String get playPurchaseOtherAccount => 'See Google Play ost kuulub teisele Omi kontole.';

  @override
  String get playPurchaseNotConfirmed => 'Ostu ei õnnestunud veel kinnitada. Proovime automaatselt uuesti.';

  @override
  String get playRenewalTerms =>
      'Uueneb automaatselt näidatud hinnaga, kuni tühistad. Halda või tühista igal ajal Google Plays.';

  @override
  String get playPaidAppUnavailable => 'Androidis pole saadaval';

  @override
  String get pageNotAvailableInApp => 'See leht pole rakenduses saadaval.';

  @override
  String get shopOrderPlacedCheckEmail => 'Tellimus on esitatud. Kinnituse leiad oma e-postist.';

  @override
  String get prepaidCodeOnlyEntry => 'Lunasta ettemakstud kood';

  @override
  String get prepaidCodeOnlyDiscountError => 'Siin saab lunastada ainult täielikult ettemakstud koode.';

  @override
  String get prepaidCodeEntry => 'Kas sul on kood?';

  @override
  String get prepaidCodeTitle => 'Lunasta kood';

  @override
  String get prepaidCodeFieldHint => 'Sisesta oma kood';

  @override
  String get prepaidCodeRedeem => 'Lunasta';

  @override
  String get prepaidCodeRedeemed => 'Kood on lunastatud';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'See kood ei kehti. Kontrolli seda ja proovi uuesti.',
        'used': 'Seda koodi on juba kasutatud.',
        'expired': 'Selle koodi kehtivus on lõppenud.',
        'hasPlan': 'Sul on juba pakett. Sinu koodi ei kasutatud. Lunasta see, kui su pakett lõpeb.',
        'notPrepaid': 'Seda koodi ei saa siin lunastada. Kasuta seda paketi valimisel.',
        'notEligible': 'Seda koodi ei saa selles kontos kasutada.',
        'rateLimited': 'Liiga palju katseid. Proovi hiljem uuesti.',
        'other': 'Midagi läks valesti. Proovi uuesti.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Arveldatakse omi.me kaudu. Tühista siin igal ajal.';

  @override
  String get playStripeBilledOnWebShort => 'Arveldatakse omi.me kaudu.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Sinu $plan pakett on peatatud.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Teie seadmes on juba uusim toetatud püsivaraversioon';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Sünkroonige oma salvestised esmalt';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Mõned salvestised on veel teie seadmes. Oodake, kuni need on telefonisse sünkroonitud, ja seejärel alustage uuendust.';

  @override
  String get deleteFromServerTitle => 'Kas kustutada kõikjalt?';

  @override
  String get deleteFromServerMessage =>
      'See salvestis on üles laaditud, kuid veel transkribeerimata. Kustutamine eemaldab jäädavalt ka koopia Omi serveritest, nii et seda ei transkribeerita kunagi. Seda ei saa tagasi võtta.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Juba transkribeeritud. Eemaldamiseks kustuta selle vestlus.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Selle salvestise töötlemine jätkub. Saad vestluse kustutada, kui see ilmub.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Siin kustutades eemaldad koopia telefonist. Juba transkribeeritud salvestiste vestlused jäävad alles.';

  @override
  String get batteryRestartToRefresh => 'Taaskäivitage Omi värskendamiseks';

  @override
  String get transcriptHoldLineHint => 'Vajuta ja hoia rida, et anda kõnelejale nimi.';

  @override
  String get experimentalDesign => 'Eksperimentaalne kujundus';

  @override
  String get experimentalDesignDescription => 'Proovi uut kujundust enne selle avaldamist.';

  @override
  String get endConversationShort => 'Lõpeta';

  @override
  String get storageUploadedTitle => 'Juba üles laaditud';

  @override
  String get storageUploadedSubtitle => 'Transkribeeritud. Telefoni koopia kustutamine ei kaota midagi.';

  @override
  String get storageFreeUpSpace => 'Vabasta ruumi';

  @override
  String get storageNotUploadedTitle => 'Pole veel üles laaditud';

  @override
  String get storageNotUploadedWarning => 'Kustutamisel kaob see heli jäädavalt.';

  @override
  String get storageDeleteEverything => 'Kustuta kõik';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Vabasta $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Eemaldab selle telefoni koopia juba transkribeeritud helist. Teie vestlused jäävad alles.';

  @override
  String get storageDeletePendingMessage =>
      'Seda heli pole üles laaditud, seega seda ei saa taastada. Sünkroonimine peatub kustutamise ajaks.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Kustuta kõik $duration heli?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Sealhulgas $duration, mida pole üles laaditud ja mida ei saa taastada. Sünkroonimine peatub kustutamise ajaks.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Eemaldab kõik selles telefonis hoitud salvestised. Teie vestlused jäävad alles.';

  @override
  String get storageClearStopping => 'Sünkroonimise peatamine…';

  @override
  String storageClearDeleting(String progress) {
    return 'Kustutamine… $progress';
  }

  @override
  String get storageClearVerifying => 'Kontrollitakse, mis on alles…';

  @override
  String storageClearDone(String duration) {
    return 'Kustutati $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Kustutati $deleted. $remaining ei õnnestunud kustutada.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration asub veel teie Omis. Ühendage see ja proovige uuesti.';
  }

  @override
  String get storageClearFailed => 'Kustutamine ei õnnestunud. Proovige uuesti.';

  @override
  String get syncDetailsBeingChecked => 'Salvestatud vestluste varukoopiad';

  @override
  String get consentPromisesTitle => 'Sinu vestlused jäävad sinu omadeks';

  @override
  String get consentPromiseEncrypted => 'Krüpteeritud edastamisel ja salvestamisel.';

  @override
  String get consentPromiseOpenSource => 'Omi on avatud lähtekoodiga, nii et igaüks saab kontrollida, mida see teeb.';

  @override
  String get consentPromiseDeleteAnytime => 'Kustuta igal ajal mis tahes vestlus või kõik oma andmed.';

  @override
  String get consentPromiseNoTraining => 'Meie tehisintellekti partnerid ei treeni oma mudeleid sinu vestlustega.';

  @override
  String get permissionPrimingBlocked => 'See on seadetes välja lülitatud. Kasutamiseks lülita see seal sisse.';

  @override
  String get permissionPrimingNotificationsTitle => 'Saa järelteavitused kohe, kui need on valmis';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi saadab vestluste kokkuvõtteid, ülesannete meeldetuletusi ja vastuseid sinu rakendustest. Saad seda seadetes igal ajal muuta.';

  @override
  String get permissionPrimingNotificationsCta => 'Luba teavitused';

  @override
  String get permissionPrimingNotificationsSample => 'Sinu vestlus Samiga: 3 järelteavitust saatmiseks';

  @override
  String get permissionPrimingLocationTitle => 'Pea meeles, kus miski juhtus';

  @override
  String get permissionPrimingLocationBody =>
      'Omi kasutab teie asukohta, et märkida üles, kus vestlused toimusid, ja pakkuda vestluses kohalikke vastuseid (nt ilm ja lähedalasuvad kohad) tehisintellekti ja veebiotsingu abil. Saate seda igal ajal seadetes muuta.';

  @override
  String get permissionPrimingLocationCta => 'Luba asukoht';

  @override
  String get permissionPrimingLocationSample => 'Kohv Samiga · Kesklinn';

  @override
  String get permissionPrimingBackgroundTitle => 'Hoia Omi taustal töös';

  @override
  String get pairingHavingTrouble => 'Kas tekkis probleem?';

  @override
  String get pairingHoldCloseTitle => 'Hoia Omi telefoni lähedal';

  @override
  String get pairingLookingForOmi => 'Omi otsimine…';

  @override
  String get pairingConnecting => 'Ühendamine…';

  @override
  String get pairingConnected => 'Ühendatud';

  @override
  String get pairingClosedCheckLight => 'Tuld pole? Vajuta nuppu üks kord, et see sisse lülitada.';

  @override
  String get pairingClosedCheckCharge => 'Ikka tuld pole? Lae seda paar minutit.';

  @override
  String get pairingClosedCheckNear => 'Hoia seadet telefoni kõrval ja proovi uuesti.';

  @override
  String get pairingPickerClosed => 'Ühtegi seadet ei valitud.';

  @override
  String get pairingReadyTitle => 'Sinu Omi on valmis';

  @override
  String get firstMemoryListeningDevice => 'Kuulab sinu Omi kaudu';

  @override
  String get firstMemoryListeningPhone => 'Kuulab sinu telefoni kaudu';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi vajab sinu kuulamiseks mikrofoni.';

  @override
  String get firstMemoryAllowMicrophone => 'Luba mikrofon';

  @override
  String get firstMemoryCouldNotStart => 'Omi ei saanud kuulamist alustada. Võid selle praegu vahele jätta.';

  @override
  String get firstMemoryFreeTalkTitle => 'Räägi Omile oma nädalast';

  @override
  String get firstMemoryFreeTalkDevice => 'Lihtsalt räägi. Sinu Omi juba kuulab, nuppe pole vaja vajutada.';

  @override
  String get firstMemoryFreeTalkPhone => 'Lihtsalt räägi. Praegu kuulab Omi sinu telefoni kaudu.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Näiteks: millega tegeled, mida sulle vabal ajal teha meeldib või kellega sel nädalal kohtud.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Sinu sõnad ilmuvad siia, kui räägid.';

  @override
  String get pairingAddDevice => 'Lisa seade';

  @override
  String get pairingAddDeviceHint =>
      'Lülita seade sisse ja hoia seda telefoni lähedal, seejärel puuduta valikut „Lisa seade“.';

  @override
  String get pairingLookingForDevice => 'Sinu seadme otsimine…';

  @override
  String get pairingConnectFailed =>
      'Ühendamine ebaõnnestus. Kontrollige, kas tuli põleb punaselt ja seade on telefoni kõrval, või valige mõni muu seade.';

  @override
  String get pairingPickerUnavailable => 'Ühendust ei saanud alustada. Proovige hetke pärast uuesti.';

  @override
  String get pairingSetupFailed => 'Seadistamine ei jõudnud lõpule. Hoia seade telefoni lähedal ja proovi uuesti.';

  @override
  String get deviceOnboardingSkipStep => 'Jäta see samm vahele';

  @override
  String get voiceProfileNotesOnTheWay => 'Sinu märkmed on teel avalehele';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi salvestab praegu vestlust. Ava see Avalehe ülaosas ja puuduta „Lõpeta vestlus“, siis tule tagasi, et õpetada Omile oma häält.';

  @override
  String playbackSkipBack(String seconds) {
    return '$seconds sekundit tagasi';
  }

  @override
  String playbackSkipForward(String seconds) {
    return '$seconds sekundit edasi';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Kõneaeg $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Esita klipp kohast $time';
  }

  @override
  String get speakerClipStop => 'Peata klipp';

  @override
  String playbackSpeedChange(String speed) {
    return 'Muuda kiirus väärtusele $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'sinu Omist';

  @override
  String get deviceNotUploading => 'Ei laadi üles';

  @override
  String get deviceSafeOnPhone => 'turvaliselt selles telefonis';

  @override
  String deviceUploadingQueue(String duration) {
    return 'Laadimine: $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Heli teisaldamine sinu Omist sellesse telefoni. Vestlused ilmuvad kohale jõudes.';

  @override
  String get uploadsNotGoingThrough => 'Üleslaadimine ei õnnestu';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count salvestist on selles telefonis turvaliselt alles. Omi proovib ise uuesti.',
      one: '1 salvestis on selles telefonis turvaliselt alles. Omi proovib ise uuesti.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Üleslaadimine ebaõnnestus';

  @override
  String get localAudioKeepRecent => 'Viimased 7 päeva';

  @override
  String get localAudioKeepAlways => 'Alati';

  @override
  String get localAudioKeepRecentSubtitle => 'Hiljutised vestlused esitatakse kohe. Kuni 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Iga salvestis jääb sellesse telefoni.';

  @override
  String get syncCardNoNewRecordings => 'Sünkroonimiseks pole uusi salvestisi';

  @override
  String get deviceAlsoCatchingUp => 'tuleb samuti sinu Omist';

  @override
  String localAudioKeepDays(int days) {
    return '$days päeva';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Kuni selle kustutad';

  @override
  String get localAudioKeepCurrentSubtitle => 'Sinu praegune seade. Selle muutmiseks vali allpool üks valik.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Kas säilitada ainult viimased 7 päeva?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Üle 7 päeva vanad helifailid eemaldatakse sellest telefonist. Vestlused jäävad alles, nagu ka heli, mida Omi pilves säilitab.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Eemalda vanem heli';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count salvestist ootab',
      one: '1 salvestis ootab',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Turvaliselt hoitud · ava lugemiseks';

  @override
  String get homeLockedSubtitleNoPlans => 'Turvaliselt salvestatud · töötlemine peatatud';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count vanemat märget',
      one: '1 vanem märge',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Üle 30 päeva vana · pole kustutatud';

  @override
  String get olderNotesTitle => 'Vanemad kui 30 päeva';

  @override
  String get olderNotesPlan => 'Tasuta pakett näitab viimase 30 päeva märkmeid. Pro näitab vanemaid uuesti.';

  @override
  String get freeHistoryNoticeTitle => 'Vanemate märkmete jaoks on vaja Prod';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Alates $date näitab tasuta pakett viimase $days päeva märkmeid. Vanemad märkmed on peidetud, mitte kustutatud. Pro näitab neid kõiki uuesti. Saad kõik igal ajal eksportida seadetes jaotises $page.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Midagi pole kustutatud. Saad kõik eksportida seadetes jaotises $page.';
  }

  @override
  String get homeTakingLonger => 'Võtab tavapärasest rohkem aega';

  @override
  String get homeFinishingOpensWhenReady => 'Avaneb niipea, kui see on valmis';

  @override
  String get activityOnThisPhone => 'Selles telefonis';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Me ei tuvastanud, millise kontoga tehti selles telefonis $count salvestist. Need jäävad telefoni.',
      many: 'Me ei tuvastanud, millise kontoga tehti selles telefonis $count salvestist. Need jäävad telefoni.',
      few: 'Me ei tuvastanud, millise kontoga tehti selles telefonis $count salvestist. Need jäävad telefoni.',
      one: 'Me ei tuvastanud, millise kontoga tehti selles telefonis $count salvestis. See jääb telefoni.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count salvestist, mis on ainult selles telefonis',
      one: '1 salvestis, mis on ainult selles telefonis',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Transkribeeri kõik';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Vestlust „$title“ ei õnnestunud lõpetada';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Vestlust ei õnnestunud lõpetada';

  @override
  String get homeRecordingCouldNotSend => 'Salvestist ei õnnestunud saata';

  @override
  String get cancelCheckMyOmi => 'Kontrolli minu Omit';

  @override
  String get firstMemoryKeepTalking => 'Jätka rääkimist…';

  @override
  String get firstMemoryGotYourVoice => 'Sinu hääl on tuvastatud';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/kuu';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Säästa $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Salvestatud. Algas uus vestlus.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Vaigista / Taasta heli';

  @override
  String get pairingWakeStepPress => 'Vajutage nuppu, kuni Omi vibreerib.';

  @override
  String get pairingWakeStepLight =>
      'Otsige punast tuld, mis põleb ühtlaselt või vilgub. Punane tuli tähendab, et seade on sisse lülitatud ja paarimiseks valmis. Tuli juba põleb punaselt? Kõik on valmis.';

  @override
  String get pairingWakeStepClose => 'Hoidke see telefoni kõrval ja puudutage nuppu Jätka.';

  @override
  String get pairingChooseDifferentDevice => 'Valige mõni muu seade';

  @override
  String get pairingStillConnecting =>
      'Ühendamine kestab endiselt… Kontrollige, kas tuli põleb punaselt ja seade on otse telefoni kõrval.';

  @override
  String get pairingSwitchingDevice => 'Selle ühenduse lõpetamine…';

  @override
  String get pairingHelpTitle => 'Abi sidumisel';

  @override
  String get pairingHelpLightTitle => 'Mida tuli tähendab';

  @override
  String get pairingHelpLightRed => 'Punane: sisse lülitatud ja paarimiseks valmis';

  @override
  String get pairingHelpLightBlinking => 'Vilkuv punane: sisse lülitatud ja ootab, kuni telefon seadistab kella';

  @override
  String get pairingHelpLightBlue => 'Sinine: telefoniga ühendatud';

  @override
  String get pairingHelpLightOff => 'Tuli ei põle: seade on välja lülitatud või aku on tühi. Laadige seda mõni minut.';

  @override
  String get pairingHelpPowerTitle => 'Sisse- ja väljalülitamine';

  @override
  String get pairingHelpTurnOn => 'Sisselülitamine: vajutage nuppu, kuni Omi vibreerib.';

  @override
  String get pairingHelpTurnOff => 'Väljalülitamine: hoidke nuppu 3 sekundit all.';

  @override
  String get pairingHelpWaitAfterOff =>
      'Lülitasite selle just välja? Oodake mõni sekund, enne kui selle uuesti sisse lülitate.';

  @override
  String get pairingHelpStillTitle => 'Ühendus ikka ei toimi?';

  @override
  String get pairingHelpKeepClose => 'Hoidke Omi otse telefoni kõrval ja Bluetooth sisse lülitatuna.';

  @override
  String get pairingHelpRestart => 'Lülitage Omi välja ja uuesti sisse ning proovige siis veel kord.';

  @override
  String get pairingHelpOtherDevices => 'Kasutate muud seadet? Vaadake kõiki toetatud seadmeid';

  @override
  String get connectClaudeTitle => 'Ühenda Claude';

  @override
  String get connectClaudeStepCopy => 'Kopeerime Omi serverilingi';

  @override
  String get connectClaudeStepAdd => 'Kleebi see kohandatud konnektorisse';

  @override
  String get connectClaudeStepApprove => 'Puuduta „Lisa“, seejärel „Ühenda“ ja logi Omi sisse';

  @override
  String get connectClaudeStepRoutine => 'Pane nimeks Omi ja kleebi see, mille me kopeerisime';

  @override
  String get connectClaudeStepApi => 'Puuduta „API“, seejärel „Loo“';

  @override
  String get connectClaudeStepToken => 'Kopeeri token, tule tagasi ja kleebi see';

  @override
  String get connectClaudePasteEmpty => 'Pole midagi kleepida. Kopeeri see esmalt Claude\'is.';

  @override
  String get connectClaudeTokenMissing => 'See pole token. Kopeeri see Claude\'is ja kleebi siia.';

  @override
  String get connectClaudeRejected => 'Claude ei võtnud seda tokenit vastu. Loo Claude\'is uus ja kleebi see.';

  @override
  String get connectClaudeStepLink => 'Puuduta „Valmis“, kopeeri API link, tule tagasi ja kleebi see';

  @override
  String get connectClaudeLinkMissing => 'See pole API link. Kopeeri see Claude\'is ja kleebi siia.';

  @override
  String get connectClaudeOpen => 'Kopeeri link ja ava Claude';

  @override
  String get disconnectClaude => 'Katkesta Claude\'i ühendus';

  @override
  String get disconnectClaudeQuestion => 'Katkesta Claude\'i ühendus?';

  @override
  String get disconnectClaudeMessage => 'Claude ei saa enam lugeda sinu Omi mälestusi, vestlusi ega ülesandeid.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Kui Claude küsib OAuthi kliendi ID-d, sisesta $clientId ja jäta kliendi saladus tühjaks.';
  }

  @override
  String get connectAiPromptGearHint => 'Ühenda ChatGPT, Claude või oma agendid igal ajal seadetes.';

  @override
  String get recapNotifyTitle => 'Sinu päevaülevaade on valmis';

  @override
  String get recapNotifyBody =>
      'Omi teeb sinu päevast kokkuvõtte: olulisemad hetked, otsused ja ülesanded. Lülita teavitused sisse, et saada iga kokkuvõte kohe, kui see on valmis.';

  @override
  String get recapNotifyAllow => 'Lülita märguanded sisse';

  @override
  String get livePreviewLiveTextReason => 'Vaadake, kuidas teie sõnad rääkimise ajal ilmuvad.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Kui alustad täna, esimene makse umbes $date';
  }

  @override
  String get storageDeleteFromPhone => 'Kustuta sellest telefonist';

  @override
  String get storageDeleteFromOmi => 'Kustuta oma Omi seadmelt';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Kustuta $duration sellest telefonist?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Kustuta $duration oma Omi seadmelt?';
  }

  @override
  String get pairingYourDevices => 'Teie seadmed';

  @override
  String get pairingYourDevicesHint => 'Puudutage seadet, mille soovite ühendada.';

  @override
  String get pairingDeviceNearby => 'Läheduses';

  @override
  String get pairingDeviceNotNearby => 'Pole läheduses';

  @override
  String get pairingDeviceChecking => 'Kontrollimine…';

  @override
  String get pairingDeviceCurrent => 'Praegune seade';

  @override
  String get pairingDeviceCouldNotConnect => 'Ühendamine ebaõnnestus';

  @override
  String get pairingDeviceOptions => 'Seadme valikud';

  @override
  String get pairingRemoveDevice => 'Eemalda Omi rakendusest';

  @override
  String get pairingRemoveDeviceFailed =>
      'Seda seadet ei õnnestunud eemaldada. Proovige uuesti või eemaldage see menüüst Seaded > Omi > Tarvikud.';

  @override
  String get pairingPairNewDevice => 'Seo uus seade';

  @override
  String get pairingNewDeviceHint =>
      'Kas olete seda varem ühendanud? Valige see ülalt. Uue seadme puhul lülitage see sisse ja hoidke seda telefoni lähedal.';

  @override
  String get voiceSetupTitle => 'Õpeta Omit hääli ära tundma';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total tehtud';
  }

  @override
  String get voiceSetupReadyTitle => 'Hääletuvastus on sisse lülitatud';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Hääled, mida Omi tunneb: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Sinu hääl';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi tunneb sinu hääle ära';

  @override
  String get voiceSetupOwnVoiceTodo => 'Et Omi sind kellegi teisega segi ei ajaks';

  @override
  String get voiceSetupCloudAudio => 'Pilveheli';

  @override
  String get voiceSetupCloudAudioDone => 'Salvestised salvestatakse, et Omi saaks neist õppida';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi õpib iga hääle salvestatud vestlustest';

  @override
  String get voiceSetupRemember => 'Jäta nimetatud hääled meelde';

  @override
  String get voiceSetupRememberDone => 'Omi salvestab lühikese näidise iga inimese häälest, kelle nime ütled';

  @override
  String get voiceSetupRememberTodo => 'Omi salvestab lühikese näidise, kui ütled kellegi nime';

  @override
  String get voiceSetupTurnOn => 'Lülita sisse';

  @override
  String get voiceSetupTeach => 'Õpeta Omit';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Lülita see sisse, et Omi tunneks järgmine kord $name ära.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Pilveheli on välja lülitatud';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi õpib hääli salvestatud vestlustest. Lülita pilveheli sisse, et Omi tunneks $name ära.';
  }

  @override
  String get voiceNotSaved => 'Häält ei salvestatud';

  @override
  String get personVoiceSection => 'Hääl';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi tunneb ära $name hääle';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi õpib parajasti $name häält…';
  }

  @override
  String get personVoiceNoSample => 'Häälenäidis puudub';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Märgi $name vestluses ja Omi salvestab lühikese häälenäidise.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Veel umbes $seconds s selget kõnet inimeselt $name ja sellest piisab.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi vajab ka inimese $name häälenäidist. Lõpeta esmalt hääle seadistamine lehel Inimesed.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi vajab ka inimese $name häälenäidist. Märgi ta vestluses.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Kõiki ei saanud kustutada: $deleted/$total kustutatud. Proovi ülejäänud uuesti.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi salvestab praegu vestlust. Lõpeta see ja Omi salvestab selle tavapäraselt, seejärel kuulab sinu häält.';

  @override
  String get voiceProfileEndAndTeach => 'Lõpeta vestlus ja õpeta';

  @override
  String get voiceProfileOmiPaused => 'Sinu Omi on peatatud. Jätka salvestamist, et õpetada Omile oma häält.';

  @override
  String get voiceProfileCouldNotResume => 'Salvestamist ei õnnestunud jätkata. Proovi uuesti.';

  @override
  String get voiceProfileCouldNotEnd => 'Vestlust ei õnnestunud lõpetada. Proovi uuesti.';

  @override
  String get voiceSetupReadyEmpty => 'Nimeta vestluses keegi ja Omi õpib tema häält ära tundma';

  @override
  String get storageOnThisPhone => 'Selles telefonis';

  @override
  String get storageOnYourOmi => 'Teie Omis';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'Selles telefonis $phone · Teie Omis $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Kustuta $duration heli?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration sinu telefonis';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi hoidis selle teie telefonis. Teie telefon transkribeerib selle laadimise ajal tasuta.';

  @override
  String get phoneKeptAudioTranscribing => 'Selles telefonis transkribeerimine…';

  @override
  String get phoneKeptAudioSettingUp => 'Telefonis transkribeerimise ettevalmistamine';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Ühenda Wi-Fi-ga, et seadistada telefonis transkribeerimine';

  @override
  String get phoneKeptAudioUnsupported =>
      'See telefon ei saa seadmes transkribeerida. Täiendage Omi Pro-le, et transkribeerida pilves.';

  @override
  String get processOnPhoneNow => 'Transkribeeri selles telefonis';

  @override
  String get useThisMonthsMinutes => 'Kasuta selle kuu minuteid';

  @override
  String get phoneKeptUploadStarted => 'Laadimine selle kuu minutite arvelt';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration ootel';
  }

  @override
  String get heldAudioWaitingTitle => 'Ootab töötlemist';

  @override
  String get heldAudioWaitingStatus => 'Ootab töötlemist';

  @override
  String get heldAudioKeptNotice => 'Salvestatud teie telefonis. Meie serverid säilitavad seda 60 päeva.';

  @override
  String get heldAudioUpgradeToProcess => 'Uuendage plaani, et kohe töödelda';

  @override
  String get cloudHeldAudioBody => 'Kohe töötlemine kasutab selle kuu minuteid, alustades uusimatest.';

  @override
  String get cloudHeldAudioProcessing => 'Töötlemine';

  @override
  String heldProcessStarted(String duration) {
    return 'Töödeldakse $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Töödeldakse $processed. $left ei mahtunud selle kuu minutite sisse.';
  }

  @override
  String get heldProcessNoMinutes => 'Sellel kuul pole minuteid alles';

  @override
  String get heldProcessNothingWaiting => 'Töötlemist ootavaid salvestisi pole';

  @override
  String get onDeviceChargingOnly => 'Laadi alla ainult laadimise ajal';

  @override
  String get onDeviceModelChoice => 'Mudel';

  @override
  String get onDeviceModelChoiceBody => 'Iga mudel toetab eri keeli. Alla laaditakse ainult see, mida kasutad.';

  @override
  String get onDeviceModelAuto => 'Automaatne';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Automaatne ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Valib mudeli sinu transkriptsioonikeele järgi. Sinu puhul kasutatakse mudelit $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 Euroopa keelt, sealhulgas inglise, hispaania, prantsuse, saksa, itaalia, portugali, poola, hollandi, vene ja ukraina keel.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Hiina, kantoni, jaapani, korea ja inglise keel.';

  @override
  String get onDeviceModelWhisperSmallBody => 'Peaaegu 100 keelt. Kasuta seda, kui teised sinu keelt ei toeta.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Peaaegu 100 keelt. Väiksem ja kiirem, kuid vähem täpne.';

  @override
  String get onDeviceModelLowMemory =>
      'Selles telefonis on vähem kui 6 GB mälu, seega kasutab see suuremate mudelite asemel Whisper base’i.';

  @override
  String get onDeviceModelSwitchTitle => 'Kas vahetada kõnemudelit?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Praegune mudel kustutatakse sellest telefonist ja alla laaditakse $model ($size).';
  }

  @override
  String get onDeviceModelSwitch => 'Vaheta';

  @override
  String get firmwareBatteryNeedsCharger => 'Pane Omi uuendamiseks laadijale. Aku näit võib olla aegunud.';

  @override
  String get pairingDeviceStillConnecting => 'Endiselt ühendatakse · hoidke see telefoni kõrval';

  @override
  String get pairingDeviceTapToRetry => 'Uuesti proovimiseks puudutage';

  @override
  String get pairingStopConnecting => 'Peata ühendamine';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Pole lähedal ($count)';
  }

  @override
  String get recapRecordedTitle => 'Salvestatud';

  @override
  String get recapRecordedExplainer => 'Selle kokkuvõtte vestlustes salvestatud kõne.';

  @override
  String get recapScreenTimeTitle => 'Ekraaniaeg';

  @override
  String get recapScreenTimeExplainer => 'Pärineb rakendusest Omi for Mac. Üle 5 minuti kestvaid pause ei arvestata.';

  @override
  String get recapNoMemories => 'Selles kokkuvõttes pole uusi mälestusi.';

  @override
  String get recapNoTasks => 'Selles kokkuvõttes pole uusi ülesandeid.';

  @override
  String get newOwnerOfferTitle => 'Enne kui lähed';

  @override
  String get newOwnerOfferSubtitle =>
      'Saa Omi Pro esimene aasta ühekordse hinnaga, mis kehtib ainult uutele omanikele.';

  @override
  String get newOwnerOfferPeriod => 'esimese aasta eest';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Seejärel $regular/aasta. Tühista igal ajal.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Pakkumine lõpeb $date';
  }

  @override
  String get newOwnerOfferCta => 'Võta pakkumine';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Täna võetakse tasu $price. Uueneb hinnaga $regular/aasta, kui sa ei tühista: Seaded > Plaan ja kasutus.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Pro esimene aasta $price eest kuni $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Uue omaniku hinna viimane päev';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Pro esimese aasta hind $price kehtib kuni $date';
  }

  @override
  String get connectAgentAdd => 'Lisa agent';

  @override
  String get connectAgentAddTitle => 'Lisa agent';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, minu assistent…';

  @override
  String get connectAgentAddNameEmpty => 'Sisestage agendile nimi.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Kasutage $max tähemärki või vähem.';
  }

  @override
  String get connectAgentAddNameReserved => 'Kasutage nime ilma „(Omi app)“.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Te olete juba ühendanud agendi nimega $name. Avage see hoopis loendist.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Võti kopeeritud. Kleepige see ainult oma agendi saladuste hoidlasse ja tühjendage seejärel lõikelaud.';

  @override
  String get connectAgentCopyKeyQuestion => 'Kas kopeerida võti ise?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Igaüks, kellel on see võti, saab lugeda teie Omi mälestusi ja vestlusi, kuni võtme tühistate. Kleepige see ainult agendi $name saladuste hoidlasse, mitte kunagi vestlusesse.';
  }

  @override
  String get connectAgentCopyKey => 'Kopeeri võti';

  @override
  String get connectAgentKeyWhat => 'Võti';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Kas ühendada $name lahti?';
  }

  @override
  String get connectMuseStepPrompt => 'Kleepige käsk Musesse';

  @override
  String get connectMuseStepClientId => 'Sisestage Omi kliendi ID';

  @override
  String get connectMuseStepApprove => 'Avage link ja logige Omi sisse';

  @override
  String get connectMuseCopyClientId => 'Kopeeri kliendi ID';

  @override
  String get connectMuseClientIdWhat => 'Kliendi ID';

  @override
  String get homeAgentCardTitle => 'Ühendage Omiga AI-tööriistad, mida juba kasutate';

  @override
  String get onboardingAiToolsTitle => 'Millist AI-d te kasutate?';

  @override
  String get onboardingAiToolsOther => 'Muu';

  @override
  String get moreAgents => 'Veel agente';

  @override
  String get moreApps => 'Veel rakendusi';

  @override
  String get connectAgentAgents => 'Agentid';

  @override
  String get connectAgentWaitingToConnect => 'Ootab ühendust';

  @override
  String get connectAgentLinkOnce => 'Link töötab ühe korra ja aegub 1 tunni pärast.';

  @override
  String get connectAgentNewLinkShort => 'Uus link';

  @override
  String get onboardingAiToolsNone => 'Ma ei kasuta AI tööriistu';

  @override
  String get onboardingAiToolsPick => 'Valige üks, et see Omiga ühendada.';

  @override
  String get deviceLinkNotConnected => 'Pole ühendatud';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Pole ühendatud alates $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device pole lähedal';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Too see lähemale või kontrolli, kas see on laetud';

  @override
  String get yourDaysTitle => 'Sinu päevad';

  @override
  String get yourDaysPreviousWeek => 'Eelmine nädal';

  @override
  String get yourDaysNextWeek => 'Järgmine nädal';

  @override
  String get yourDaysPreviousMonth => 'Eelmine kuu';

  @override
  String get yourDaysNextMonth => 'Järgmine kuu';

  @override
  String get yourDaysLoadFailed => 'Sinu päevade laadimine ei õnnestunud';

  @override
  String get yourDaysCountsPartial => 'Mõned vestlused võivad nendest arvudest puududa';

  @override
  String get yourDaysAskAboutWeek => 'Küsi selle nädala kohta';

  @override
  String get yourDaysTodaySoFar => 'Täna seni';

  @override
  String yourDaysRecapTonight(String time) {
    return 'kokkuvõte täna kell $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Kokkuvõtet veel pole';

  @override
  String get yourDaysWriteRecap => 'Kirjuta kokkuvõte';

  @override
  String get yourDaysWriting => 'Kirjutamisel…';

  @override
  String get yourDaysNothingRecorded => 'Midagi ei salvestatud';

  @override
  String get yourDaysLight => 'Vähe';

  @override
  String get yourDaysBusy => 'Palju';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count päeva',
      one: '1 päev',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Tee nende päevade kokkuvõte';

  @override
  String get yourDaysAsk => 'Küsi nende kohta';

  @override
  String get yourDaysSeeConversations => 'Vaata vestlusi';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Tee minu päevadest ($range) kokkuvõte: mis juhtus, mille üle ma otsustasin ja mis on veel lahendamata.';
  }

  @override
  String get activityLogTitle => 'Tegevuslogi';

  @override
  String get activityLogChangesTitle => 'Omi tehtud muudatused';

  @override
  String get activityLogHistoryTitle => 'Töötlemise ajalugu';

  @override
  String get activityLogHistoryEmpty => 'Pole midagi kuvada';

  @override
  String get activityLogAllChanges => 'Kõik muudatused';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Korrastas $count inimest',
      one: 'Korrastas 1 inimese',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Uuendas $count mälestust',
      one: 'Uuendas 1 mälestust',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Uuendas $count ülesannet',
      one: 'Uuendas 1 ülesannet',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Parandas $count kirjaviisi',
      one: 'Parandas 1 kirjaviisi',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Uuendas $count vestlust',
      one: 'Uuendas 1 vestlust',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Tegi $count muudatust',
      one: 'Tegi 1 muudatuse',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Salvestis · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream korrastas $count inimest',
      one: 'Dream korrastas 1 inimese',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream tegi $count muudatust',
      one: 'Dream tegi 1 muudatuse',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count salvestist ainult selles telefonis',
      one: '1 salvestis ainult selles telefonis',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Saada enne $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Puuduta uuesti proovimiseks';

  @override
  String get phoneOnlyRecordingPaused => 'Salvestus peatatud';

  @override
  String get phoneOnlySheetTitle => 'Ainult selles telefonis';

  @override
  String get phoneOnlySheetBody => 'Omi saab transkribeerida kuni 60 päeva vanu helisalvestisi.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count päeva alles',
      one: '1 päev alles',
      zero: 'Viimane päev',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Transkribeeri kõik';

  @override
  String get phoneOnlyTranscribeBoth => 'Transkribeeri mõlemad';

  @override
  String get phoneOnlyRemindLater => 'Meenuta 3 päeva pärast';

  @override
  String get phoneOnlySaveAudio => 'Salvesta heli';

  @override
  String get phoneOnlySaveAll => 'Salvesta kõik';

  @override
  String get phoneOnlySaveFailed => 'Heli salvestamine ebaõnnestus.';

  @override
  String get phoneOnlyTooOld => 'Liiga vana transkribeerimiseks';

  @override
  String get yourDaysAskWeekDraft => 'Tee selle nädala kokkuvõte';

  @override
  String get yourDaysAskDaysDraft => 'Tee nende päevade kokkuvõte';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count veel',
      one: '+1 veel',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Ühenda Omi oma tehisintellektiagentidega';

  @override
  String get onboardingAiToolsMemoryTitle => 'Andke oma tehisarule mälu';

  @override
  String get onboardingAgentExample1 => 'Priya tahab Halvorseni arvet neljapäevaks. Kas teen mustandi?';

  @override
  String get onboardingAgentExample2 => 'Marcus tahab teisipäeval kell 10 hindadest rääkida. Kas saadan kutse?';

  @override
  String get onboardingAgentExample3 => 'Dana sõnul sõltub pikendamine liitumisvea parandusest. Kas koostan vastuse?';

  @override
  String get onboardingAgentExample4 => 'Lena ütles, et tiimi väljasõit toimub nüüd Asheville’is. Kas vahetan hotelli?';

  @override
  String get onboardingAgentExample5 => 'Joon vajab enne Acme kõnet turvaküsimustikku. Kas hakkan seda täitma?';

  @override
  String get onboardingAgentExample6 => 'Ines: nõukogu tahab käibe asemel näha klientide kadu. Kas teen uue ülevaate?';

  @override
  String get onboardingAgentExample7 => 'Tom tõstis teie vestluse kolmapäevale ja palus enne tegevuskava mustandit.';

  @override
  String get onboardingAgentExample8 => 'Kenji tahab 14. kuupäevaks viit kandidaati vestlusele. Kas valin välja?';

  @override
  String get onboardingAgentExample9 => 'Lubasite Benile pärast kõnet piloodi hinna kohta vastata. Kas teen mustandi?';

  @override
  String get onboardingAgentExample10 => 'Rosa tiim vajab enne esmaspäevast ülevaatust kirjalikku üleminekuplaani.';

  @override
  String get onboardingAgentExample11 => 'Mial on laupäeval sünnipäev ja ta mainis sinist jopet. Kas otsin selle üles?';

  @override
  String get onboardingAgentExample12 => 'Vanaema saab juunis 90. Kas tuletan sel nädalal helistamist meelde?';

  @override
  String get onboardingAgentExample13 => 'Jonah tahab sünnipäevaks punast robotikomplekti. Kas otsin selle üles?';

  @override
  String get onboardingAgentExample14 => 'Keiko esineb neljapäeval kell 18. Kas tõstan teie kell 18 algava kõne ümber?';

  @override
  String get onboardingAgentExample15 => 'Ravi õde tuleb reedel külla. Kas pakun õhtusöögiideid neljale?';

  @override
  String get onboardingAgentExample16 => 'Teie aastapäev on 14. kuupäeval ja ütlesite, et Maren tahab plaadimängijat.';

  @override
  String get onboardingAgentExample17 => 'Hana küsis teie juuretise retsepti. Kas saadan talle?';

  @override
  String get onboardingAgentExample18 => 'Teie ema saab aprillis 60. Kas hakkan Kyoto reisi plaanima?';

  @override
  String get onboardingAgentExample19 => 'Lubasite Noorile eid’i pildid saata. Kas jagan neid kohe?';

  @override
  String get onboardingAgentExample20 =>
      'Dev maandub reedel kell 9.40 ja lubasite talle vastu minna. Kas lisan kalendrisse?';

  @override
  String get onboardingAgentExample21 => 'Torumees tuleb teisipäeval kella 8–12. Kas panen hommiku kalendris kinni?';

  @override
  String get onboardingAgentExample22 =>
      'Mehaanik: pidurid tuleb märtsiks vahetada ja see maksab 640 \$. Kas lisan meeldetuletuse?';

  @override
  String get onboardingAgentExample23 => 'Proua Okafor ootab väljasõidu vormi esmaspäevaks. Kas tuletan meelde?';

  @override
  String get onboardingAgentExample24 =>
      'Üürileandja tõstab 1. veebr üüri 1850 dollarile. Kas kontrollin teate kuupäeva?';

  @override
  String get onboardingAgentExample25 => 'Ütlesite, et munad ja kaerapiim on otsas. Kas lisan mõlemad nimekirja?';

  @override
  String get onboardingAgentExample26 => 'Ametnik ütles, et teie pass aegub mais. Kas alustan uue passi taotlust?';

  @override
  String get onboardingAgentExample27 =>
      'Klavertund on nüüd neljapäeviti kell 16.15. Kas nihutan Maya kojutoomise aegu?';

  @override
  String get onboardingAgentExample28 => 'Loomaarsti sõnul vajab Biscuit 3. märtsil vaktsiini. Kas broneerin aja?';

  @override
  String get onboardingAgentExample29 => 'Lubade büroo sulgeb reedeti kell 16. Kas lähete parem neljapäeval?';

  @override
  String get onboardingAgentExample30 => 'Raamatupidaja ootab kviitungeid 31. jaanuariks. Kas loon neile kausta?';

  @override
  String get onboardingAgentExample31 => 'Mainisite, et tahate portugali keelt õppida. Kuidas oleks 10 minutit päevas?';

  @override
  String get onboardingAgentExample32 => 'Ütlesite, et 5. avenüül saab linna parimat ramen’it. Salvestasin selle koha.';

  @override
  String get onboardingAgentExample33 => 'Olete sel nädalal maratoni kolm korda maininud. Kas soovite treeninguplaani?';

  @override
  String get onboardingAgentExample34 => 'Kolm inimest soovitasid sama Kyoto raamatut. Lisasin selle lugemisnimekirja.';

  @override
  String get onboardingAgentExample35 => 'Lubasite isale tagasi helistada. Kas panen pühapäevaks 20 minutit kinni?';

  @override
  String get onboardingAgentExample36 => 'Salvestasin teie koduteel tekkinud mõtte: väike raamatukogu fuajeesse.';

  @override
  String get onboardingAgentExample37 => 'Tahate neljapäeval Mayalt töö kohta küsida. Kas panen jutupunktid kirja?';

  @override
  String get onboardingAgentExample38 => 'Loengust jäi kirja kolm põhiideed ja teie küsimus. Kas soovite kokkuvõtet?';

  @override
  String get onboardingAgentExample39 => 'Õhtusöögil ütlesite, et Lissabon oli 2019, mitte 2018. Kas uurin järele?';

  @override
  String get onboardingAgentExample40 => 'Jalutuskäigul lubasite Jenile retsepti saata. Kas saadan kohe?';

  @override
  String get onboardingAgentExample41 => 'Teie tütar küsis Kuu kohta kolm korda. Kas pakun lapsele sobiva vastuse?';

  @override
  String get onboardingAgentExample42 => 'Nimetasite töömeest „kaubikuga tüübiks“. Kas soovite tema numbrit?';

  @override
  String get onboardingAgentExample43 => 'Koridoris ütlesite „vaatame eelarve neljapäeval üle“. Kas lisan kalendrisse?';

  @override
  String get onboardingAgentExample44 => 'Kas laupäevane 5 km jooks on ikka plaanis? Kas tuletan kell 6.30 meelde?';

  @override
  String get onboardingAgentExample45 => 'Ütlesite Anale, et Berliini reis jääb ära. Kas vabastan hotellibroneeringu?';

  @override
  String get onboardingAgentExample46 =>
      'Ütlesite, et Tai söögikoht sulgeb kell 22. Praegu on 21.40. Kas helistan ette?';

  @override
  String get onboardingAgentExample47 => 'Ütlesite, et basiilik närbub. Kas tuletan kastmist meelde?';

  @override
  String get homeListeningHintMessage => 'Räägi nagu tavaliselt. Kokkuvõte ilmub paar minutit pärast lõpetamist.';

  @override
  String get homeSampleConversationTitle => 'Sinu esimene päev Omiga';

  @override
  String get homeSampleConversationLabel => 'Näidis';

  @override
  String get homeSampleConversationSummary =>
      'Hambakliinik peab sinu neljapäevase hambapuhastuse ümber tõstma. Nad pakkusid reedet kell 10 ja hoiavad aega, kui helistad kolmapäevaks tagasi.';

  @override
  String get homeSampleConversationTask => 'Helista kolmapäevaks hambakliinikusse ja kinnita reede kell 10';

  @override
  String get homeSampleConversationLine1 =>
      'Tere, siin hambakliinik. Peame teie neljapäevase hambapuhastuse ümber tõstma.';

  @override
  String get homeSampleConversationLine2 => 'Reede võiks sobida. Vaatan järele ja helistan tagasi.';

  @override
  String get homeSampleConversationLine3 =>
      'Selge. Reedel kell 10 on vaba. Helistage kolmapäevaks ja hoiame selle teile.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Ettevalmistamine $doneString/$totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Salvestatud $savedString/$totalString faili. Lugeda ei õnnestunud: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Vaba ruumi pole piisavalt. Selle heli salvestamiseks on vaja umbes $gigabytesString GB.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count salvestist ei saa sinu kontoga siduda',
      one: '1 salvestist ei saa sinu kontoga siduda',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Need võivad pärineda teiselt kontolt, mida selles telefonis kasutati.',
      one: 'See võib pärineda teiselt kontolt, mida selles telefonis kasutati.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Laadi kõik alla';

  @override
  String get captureCheckSttKey => 'Kontrolli API-võtit';

  @override
  String get captureSttAudioRefused => 'Osa helist jäi transkriptsioonita';

  @override
  String get capturePhoneWarm => 'Telefon on soe, paus';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Saa $days päeva juurde tasuta. Sinu prooviperiood kestab nüüd kuni $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Saa $days päeva juurde tasuta';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Valmis. Sinu tasuta prooviperiood kestab nüüd kuni $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/kuu esimesel aastal';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/kuu järgmisel aastal';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Arveldus kord aastas: $amount kuupäeval $date, seejärel $renewal aastas. Täna ei võeta midagi.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Sinu plaan muutub aastaseks. Arveldus kord aastas: $amount kuupäeval $date, seejärel $renewal aastas. Täna ei võeta midagi.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Jää hinnaga $price/kuu';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Valmis. Sinult võetakse $amount kuupäeval $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount arveldatakse $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'See on $price/kuu aasta jooksul, seejärel $renewal aastas. Täna ei võeta midagi.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Sinu plaan muutub aastaseks. See on $price/kuu aasta jooksul, seejärel $renewal aastas. Täna ei võeta midagi.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Säilita minu plaan';

  @override
  String get cancelTrialTitle30 => 'Võta 30 päeva tasuta';

  @override
  String get cancelTrialTitle45 => 'Võta veel 15 päeva tasuta';

  @override
  String get cancelTrialSub30 => 'Nädal möödub kiiresti. Terve kuu on meie poolt.';

  @override
  String get cancelTrialSub45 => 'Pole veel kindel? Võta aega, see on meie poolt.';

  @override
  String get cancelTrialBadge => 'Ühekordne pakkumine';

  @override
  String get cancelTrialWas7 => '7 päeva';

  @override
  String get cancelTrialWas30 => '30 päeva';

  @override
  String get cancelTrialFree30 => '30 päeva\ntasuta';

  @override
  String get cancelTrialFree45 => '45 päeva\ntasuta';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => 'Täna \$0';

  @override
  String get cancelTrialTodayBody => 'Kõik Pro võimalused jäävad avatuks.';

  @override
  String get cancelTrialReminder => 'Ei mingeid üllatusi';

  @override
  String get cancelTrialReminderBody => 'Tuletame meelde 3 päeva enne lõppu.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Tasuta kuni $date, seejärel $price aastas. Tühista enne seda igal ajal.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Tasuta kuni $date, seejärel $price kuus. Tühista enne seda igal ajal.';
  }

  @override
  String get cancelTrialAccept30 => 'Võta 30 tasuta päeva';

  @override
  String get cancelTrialAccept45 => 'Võta veel 15 tasuta päeva';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Järgmine kuu hinnaga $price';
  }

  @override
  String get cancelPaidTitleYear => 'Maksame poole sinu järgmise aasta eest';

  @override
  String get cancelPaidSubtitle => 'Jätka Omi Proga ja säilita kõik oma võimalused.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Võta kuu hinnaga $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Võta 6 kuud tasuta';

  @override
  String get cancelPaidFreeYear => '6 kuud\ntasuta';

  @override
  String get cancelPaidUnitYear => 'järgmisel tellimusaastal';

  @override
  String get cancelPaidUnitMonth => 'terve kuu Omi Pro eest';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Sinu tellimus kehtib kuni $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Sinu kuu hinnaga $price algab $date.';
  }

  @override
  String get cancelPaidFact => 'Kõik jääb kättesaadavaks';

  @override
  String get cancelPaidFactBody => 'Säilita kõik Omi Pro võimalused.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price kuupäeval $date, seejärel $renewal kuus alates $renewalDate. Tühista igal ajal.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return 'Aasta eest $price kuupäeval $date, seejärel $renewal aastas alates $renewalDate. Tühista igal ajal.';
  }

  @override
  String get deviceCalendarTitle => 'Seadme kalender';

  @override
  String get deviceCalendarConnectBody => 'Sünkroonige selle seadme kalendrid koosolekumärkmete ja vestluste jaoks.';

  @override
  String get deviceCalendarAccessOff => 'Kalendri juurdepääs on välja lülitatud. Lülitage see seadetes sisse.';

  @override
  String get deviceCalendarNoCalendars => 'Selles seadmes pole kalendreid.';

  @override
  String get deviceCalendarOnThisDevice => 'Selles seadmes';

  @override
  String get deviceCalendarSynced => 'Kalender sünkronitud';

  @override
  String get paywallTrialMonthlyNoTrial => 'Tasuta prooviaega pole';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, võetakse täna';
  }

  @override
  String get paywallPlanHeadline => 'Mida Omi Pro sulle annab.';

  @override
  String get syncWaitingAutoRetry =>
      'Teie heli on salvestatud selles telefonis. Omi püüab seda jätkuvalt automaatselt üles laadida.';

  @override
  String get syncBackupChecking => 'Omi kontrollib, kas server sai kõik otse salvestatud helid kätte.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'See kustutab selle salvestise kõik $count helifaili.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration selles telefonis ilma kinnitatud transkriptsioonita';
  }

  @override
  String get syncReviewRecordings => 'Vaata salvestisi üle';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Kas saata $duration salvestisi sellest telefonist Omile transkripteerimiseks? See kasutab pilveminuteid.';
  }

  @override
  String get syncSendToCloud => 'Saada pilve';

  @override
  String get syncKeepOnPhone => 'Hoia telefonis';

  @override
  String get syncPhoneReviewFailed =>
      'Need salvestised pole praegu pilvetranskriptsiooniks saadaval. Palun proovige hiljem uuesti.';

  @override
  String get checkingRecording => 'Salvestust kontrollitakse…';

  @override
  String get noFailedRecordings => 'Nurjunud salvestisi pole';

  @override
  String get reprocessShort => 'Töötle uuesti';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count allikat',
      one: '1 allikas',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Projektid';

  @override
  String get taskProjectUnknown => 'Projekt pole saadaval';

  @override
  String get taskProjectNew => 'Uus projekt';

  @override
  String get taskProjectRename => 'Nimeta projekt ümber';

  @override
  String get taskProjectArchive => 'Arhiveeri projekt';

  @override
  String get taskProjectRestore => 'Taasta projekt';

  @override
  String get taskProjectAnchor => 'Valige määramata ülesanne selle projekti alustamiseks.';

  @override
  String get taskProjectName => 'Projekti nimi';

  @override
  String get taskProjectMove => 'Teisalda projekti';

  @override
  String get taskProjectError => 'Projekti uuendamine ebaõnnestus. Proovige uuesti.';

  @override
  String get taskProjectLoadError => 'Projektide laadimine ebaõnnestus.';

  @override
  String get taskProjectPartial =>
      'Mõnda ülesannet ei saanud teisaldada. Kontrollige, kas projekt ja ülesanded kuuluvad sama eesmärgi alla.';

  @override
  String get taskProjectArchived => 'Arhiveeritud';

  @override
  String get taskProjectMismatch => 'Valige sama eesmärgiga avatud projekt.';

  @override
  String taskProjectAuto(String name) {
    return 'Lisati projekti $name';
  }

  @override
  String get taskProjectCreateFailed =>
      'Uue projekti loomine ebaõnnestus. Võimalik, et sellel ülesandel on juba projekt.';

  @override
  String get projectCreateAction => 'Looge projekt';

  @override
  String get projectFirstTask => 'Esimene ülesanne';

  @override
  String get projectChooseTask => 'Valige olemasolev ülesanne';

  @override
  String get projectNoProjects => 'Projekte pole veel';

  @override
  String get projectEmptyHint => 'Rühmitage seotud ülesanded projekti, et hoida need koos.';

  @override
  String get projectAlreadyExists => 'Selle nimega projekt on juba olemas.';

  @override
  String get projectArchivedHint => 'Taastage see projekt enne ülesannete lisamist.';

  @override
  String get projectSavedTaskRetry => 'Ülesanne on salvestatud. Proovige uuesti, et projekti loomine lõpetada.';

  @override
  String get projectUseTask => 'Kasutage seda ülesannet';

  @override
  String get projectChooseTitle => 'Valige ülesanne';

  @override
  String get projectCreatedFeedback => 'Projekt loodi';

  @override
  String get taskProjectPickerTitle => 'Projekt';

  @override
  String get syncDetailsWaitingToUpload => 'Ootab üleslaadimist';

  @override
  String get syncDetailsOnDeviceOnly => 'Ainult seadmes';

  @override
  String get dreamReportExplainer =>
      'Dream koristab teie kontot taustal. See parandab teie vestlustes kirjavigu ja valesti kuuldud nimesid, liidab duplikaadid ning muudab selle, millest te räägite, mälestusteks ja soovitatud ülesanneteks.';

  @override
  String get dreamReportPassExplainer =>
      'Iga käivitus on üks läbivaatus: üks kontroll selle üle, mis teie kontos on viimasest saadik muutunud. Dreami tehtud muudatusi saate tühistada jaotises Viimased muudatused.';

  @override
  String get googleTasksDueDateOnly =>
      'Teie ülesanded sünkroonitakse teie Google Tasksi kontole. Google Tasks säilitab tähtaja, kuid mitte täpset kellaaega, seega Omi enda meeldetuletused teavitavad teid siiski teie määratud ajal.';

  @override
  String get phoneRecordingsPickerTitle => 'Salvestised seadmes';

  @override
  String get phoneRecordingsPickerHint =>
      'Vali salvestised, mida pilves transkribeerida. Enne kinnitamist ei saadeta midagi.';

  @override
  String get phoneRecordingsSearch => 'Otsi päeva või kellaaja järgi';

  @override
  String get phoneRecordingFromOmi => 'Omilt';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count salvestist valitud',
      one: '1 salvestis valitud',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Saada $duration pilve';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Saada $count salvestist pilve?',
      one: 'Saada 1 salvestis pilve?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Salvestatud vestluste varukoopiad';

  @override
  String get storageSavedBackupsSubtitle =>
      'Sinu vestlused on juba salvestatud. Nende telefonikoopiate kustutamine vabastab ruumi, kuid lühikesi katkeid, mida seadmesisene transkriptsioon vahele jätnud on, ei saa enam taastada.';

  @override
  String get storageDeleteBackups => 'Kustuta selle telefoni varukoopiad';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Kustutada $duration vestluste varukoopiaid?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Sinu salvestatud vestlused jäävad alles. Lühikesi katkeid, mida seadmesisene transkriptsioon vahele jätnud on, ei saa hiljem nendest koopiatest taastada. Sünkroonimine peatub, kuni need kustutatakse.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Kustutab ka $duration salvestatud vestluste varukoopiaid. Lühikesi katkeid, mida seadmesisene transkriptsioon vahele jätnud on, ei saa hiljem enam taastada.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Ühenduse ajalugu pole saadaval';

  @override
  String get beeAudioKeyTitle => 'Bee helivõti';

  @override
  String get beeAudioKeyIntro =>
      'Bee püsivara 0.6.1 ja uuemad krüpteerivad heli. Omi dekrüpteerib selle selles telefonis teie käevõru võtmega. Käevõru, millel on juba võti, uut võtit vastu ei võta, seega vajab Omi võtit, mida käevõru juba kasutab. Hankige see oma Bee sisselogimisega või kleepige, kui see on teil olemas. Võti tuleb hankida ainult üks kord, seejärel kasutatakse seda uuesti.';

  @override
  String get beeAudioKeyStoredNone => 'Selle käevõru jaoks pole võtit salvestatud';

  @override
  String get beeAudioKeyStoredToken => 'Salvestatud: täielik Bee võtmeluba';

  @override
  String get beeAudioKeyStoredBareKey => 'Salvestatud: 16-baidine helivõti';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Viimane ühendus: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Hankige võti oma Bee sisselogimisega';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi teeb samu päringuid nagu Bee rakendus. Kleepige oma seansiluba (x-bee-token päis Bee rakenduse päringust) ja taastefraas või sama päringu väärtused x-bee-proof ja x-bee-secret. Need saadetakse ainult Bee serveritesse ja neid ei salvestata. Alles hoitakse ainult hangitud võti, selle telefoni turvalises salvestusruumis.';

  @override
  String get beeAudioKeyConnectFirst => 'Ühendage esmalt käevõru, et Omi saaks lugeda selle seadme ID-d.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Seansiluba (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Taastefraas';

  @override
  String get beeAudioKeyOrProofSecret => 'Või taastefraasi asemel:';

  @override
  String get beeAudioKeyProofLabel => 'Tõend (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Saladus (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Hangi võti';

  @override
  String get beeAudioKeyFetching => 'Hankimine...';

  @override
  String get beeAudioKeyPasteTitle => 'Kleepige olemasolev võti';

  @override
  String get beeAudioKeyPasteBody =>
      'Kleepige 16-baidine helivõti või täielik 108-baidine Bee võtmeluba hex- või base64-vormingus. Sobib ka terve võtme paigaldusraam, algav 18 C0 eemaldatakse automaatselt.';

  @override
  String get beeAudioKeyPasteLabel => 'Võti või võtmeluba';

  @override
  String get beeAudioKeyInvalid => 'Oodati 16-baidist võtit või 108-baidist Bee võtmeluba hex- või base64-vormingus.';

  @override
  String get beeAudioKeyWrongBracelet => 'See võtmeluba on välja antud teisele käevõrule.';

  @override
  String get beeAudioKeySave => 'Salvesta võti';

  @override
  String get beeAudioKeyReplace => 'Asenda võti';

  @override
  String get beeAudioKeyCopy => 'Kopeeri võti';

  @override
  String get beeAudioKeyRemove => 'Eemalda võti';

  @override
  String get beeAudioKeyRemoveTitle => 'Kas eemaldada Bee helivõti?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi ei saa selle käevõru heli dekrüpteerida enne, kui lisate võtme uuesti. Käevõrul olev võti ei muutu. Kui soovite võtme alles jätta, kopeerige see enne.';

  @override
  String get beeAudioKeySaved =>
      'Võti salvestatud. Selle kasutamiseks katkestage käevõru ühendus ja ühendage see uuesti.';

  @override
  String get beeAudioKeyCopied => 'Võti kopeeritud. Hoidke seda privaatses kohas.';

  @override
  String get beeAudioKeySaveFailed => 'Võtit ei õnnestunud salvestada.';

  @override
  String get beeAudioKeyFetchFailed => 'Võtit ei õnnestunud hankida. Proovige uuesti.';

  @override
  String get beeFetchSessionRejected => 'Bee ei aktsepteerinud seansiluba. Kopeerige uus ja proovige uuesti.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee ei tagastanud selle konto jaoks taastevõtit.';

  @override
  String get beeFetchWrongPassphrase => 'Taastefraas ei sobinud. Kontrollige sõnu ja proovige uuesti.';

  @override
  String get beeFetchCredentialsRejected => 'Bee ei aktsepteerinud tõendit ja saladust.';

  @override
  String get beeFetchUnreadableResponse => 'Bee vastus ei sisaldanud selle käevõru võtmeluba.';

  @override
  String get beeFetchNetwork => 'Bee serveritega ei saadud ühendust. Kontrollige ühendust ja proovige uuesti.';

  @override
  String get beeFetchServerError => 'Bee server tagastas vea. Proovige hiljem uuesti.';

  @override
  String get beeEncryptionReady => 'Krüpteeritud heli töötab.';

  @override
  String get beeEncryptionAwaitingAudio => 'Võti on seatud. Ootan käevõrult heli, et seda kinnitada.';

  @override
  String get beeEncryptionOpus => 'Käevõru saadab Opus-heli, mida Omi Bee puhul veel ei dekodeeri.';

  @override
  String get beeEncryptionNoSecureIds => 'Käevõru ei vastanud turvalise ID päringule.';

  @override
  String get beeEncryptionSealedNoKey =>
      'Käevõrul on juba võti. Hankige või kleepige see siia ja ühendage siis uuesti.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Käevõrul pole veel võtit ja see vajab täielikku 108-baidist Bee võtmeluba. Hankige see oma Bee sisselogimisega.';

  @override
  String get beeEncryptionInstallNoReply => 'Käevõru ei vastanud võtme paigaldamisele.';

  @override
  String get beeEncryptionInstallRejected => 'Käevõru lükkas võtmeloa tagasi.';

  @override
  String get beeEncryptionNoSessionNonce => 'Käevõru ei saatnud seansi nonce\'i.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Heli saabub, kuid seda ei õnnestu dekrüpteerida. Salvestatud võti ei kuulu tõenäoliselt sellele käevõrule.';

  @override
  String get beeEncryptionSetupFailed =>
      'Krüpteeritud heli seadistamine ebaõnnestus. Uuesti proovimiseks ühendage uuesti.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Teie $name kasutab püsivara v$version, mis krüpteerib heli.\n\nOmi saab selle dekodeerida, kui tal on käevõru helivõti: avage Seadme seaded, puudutage valikut Bee helivõti, hankige võti oma Bee sisselogimisega või kleepige olemasolev võti ja ühendage seejärel uuesti.\n\nKuni võtit pole lisatud, ei tööta selle püsivaraga heli salvestamine.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Kas kopeerida võti?';

  @override
  String get beeAudioKeyCopyBody =>
      'Igaüks, kellel on see võti, saab teie käevõru heli dekrüpteerida, ja teised rakendused saavad lõikelauda lugeda. Kleepige see kohe privaatsesse kohta. Omi tühjendab lõikelaua 1 minuti pärast.';

  @override
  String get restoreNoPlanHint =>
      'Aktiivset plaani ei leitud. Kas teie ostu hulka kuulus Pro? Vaadake oma tellimuse e-kirjast linki või koodi.';

  @override
  String get restoreEnterCode => 'Sisesta kood';

  @override
  String get shopifyClaimUsed => 'See pakkumine on juba kasutatud.';

  @override
  String get shopifyClaimHasPlan => 'Teil on juba aktiivne plaan.';

  @override
  String get shopifyClaimRevoked => 'See pakkumine ei ole enam saadaval.';

  @override
  String get shopifyClaimInvalid => 'See link ei ole kehtiv. Vaadake oma tellimuse e-kirjast algset linki.';

  @override
  String get shopifyClaimFailed => 'Omi Pro aktiveerimine ebaõnnestus. Palun proovige uuesti.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro kehtib kuni $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Leidsime teie Omi Pro';

  @override
  String get playRestoreUnavailableTitle => 'Taastamine ei lõppenud';

  @override
  String get summaryReadingTranscript => 'Transkriptsiooni lugemine…';

  @override
  String get summaryGeneratingTitle => 'Pealkirja genereerimine…';

  @override
  String get summarySafeToLeave => 'Töötab taustal · võite rahulikult lahkuda';

  @override
  String get summaryStageTranscriptReady => 'Transkriptsioon on valmis';

  @override
  String get summaryStageTitleAndActionItems => 'Pealkiri ja ülesanded';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Teie tasuta pakett transkribeerib teie telefonis. Täiendage, et transkribeerida pilves.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Iga vajutus muudab ühe salvestise transkriptsiooniks ilma kokkuvõtteta, kasutades selle kuu minuteid.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'See heli kuulub salvestatud vestluste juurde, seega ei saa teie telefon seda transkribeerida. Täiendage Omi Pro-le, et transkribeerida pilves.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Teie telefon transkribeerib $freeAmount laadimise ajal tasuta. Ülejäänud $linkedAmount kuulub salvestatud vestluste juurde ja selle jaoks on vaja Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Jätka selles telefonis';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Pilves transkribeerimine lõpeb $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Pilves transkribeerimine kuni $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Säilitage Omi Pro-ga kohesed pilves transkriptsioonid. Muidu lülitub Omi üle tasuta ja piiramatu seadmesisese transkribeerimise juurde — automaatselt öösel, kui teie telefon laeb, või igal ajal nõudmisel (kulutab akut).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'See telefon ei saa seadmes transkribeerida. Täiendage Omi Pro-le, et jätkata transkribeerimist pärast $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Miks see telefon ei saa transkribeerida';

  @override
  String get phoneHelpAndroid17Body =>
      'Võrguühenduseta transkribeerimine on Android 17-s krahhide vältimiseks ajutiselt peatatud. Teie salvestised jäävad turvaliselt teie telefonisse — või täiendage Omi Pro-le kohese pilves transkribeerimise jaoks.';

  @override
  String get phoneHelpProcessorBody =>
      'Seadmes transkribeerimine nõuab toetatud 64-bitist telefoniprotsessorit. Teie salvestised jäävad turvaliselt teie telefonisse — või täiendage Omi Pro-le kohese pilves transkribeerimise jaoks.';

  @override
  String get phoneHelpUnavailableBody =>
      'Seadmes transkribeerimine ei ole veel selle telefoni või keele jaoks saadaval. Teie salvestised jäävad turvaliselt teie telefonisse — või täiendage Omi Pro-le kohese pilves transkribeerimise jaoks.';

  @override
  String get phoneHelpLinkedTitle => 'Miks teie telefon ei saa seda transkribeerida';

  @override
  String get phoneHelpLinkedBody =>
      'See heli on lisakõne juba pilves salvestatud vestlustele. Selle transkribeerimine teie telefonis looks duplikaatvestlusi. Täiendage Omi Pro-le, et see automaatselt teie salvestatud vestlustega liituks.';

  @override
  String get phoneHelpHowTitle => 'Kuidas toimib transkribeerimine telefonis';

  @override
  String get phoneHelpChargingTitle => 'Tasuta öösel laadimise ajal';

  @override
  String get phoneHelpChargingBody =>
      'Omi transkribeerib säilitatud salvestised automaatselt, kui telefon laeb (kõnemudeli allalaadimiseks on vaja ühekordset Wi-Fi-ühendust).';

  @override
  String get phoneHelpOnDemandTitle => 'Nõudmisel igal ajal';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Puudutage $button, et töödelda kohe (kulutab akut).';
  }

  @override
  String get phoneHelpProTitle => 'Kohene Omi Pro-ga';

  @override
  String get phoneHelpProBody =>
      'Täiendage, et saada reaalajas pilves transkriptsioone ja kõnelejate silte ilma laadija ootamiseta.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name pole veel häält seadistanud. Kopeerige see käsk ja kleepige see $name juurde, et see saaks vastata teie ripatsi nupule.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Kopeeri häälseadistuse käsk';

  @override
  String leadAgentSentTo(String name) {
    return 'Saadetud: $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Saadetud: $name · Kohale toimetatud';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Saadetud: $name · Järjekorras';
  }

  @override
  String get personaSourcesTitle => 'Kas lubada teie isiksusel kasutada privaatseid andmeid?';

  @override
  String get personaSourcesPublishTitle => 'Kas muuta teie isiksus avalikuks?';

  @override
  String personaSourcesPublicBody(String name) {
    return '„$name“ on avalik. Inimesed, kes sellega vestlevad, saavad õppida kõigest, mida see kasutab.';
  }

  @override
  String get personaSourcesNow => 'Praegu võib see hõlmata teie privaatseid mälestusi ja hiljutisi vestlusi.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Kui „$name“ on avalik, saavad inimesed, kes sellega vestlevad, õppida kõigest, mida see kasutab. Valige, mis see on.';
  }

  @override
  String get personaSourcesPublicOnly => 'Kasuta ainult avalikke andmeid';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Ainult avalikuks määratud mälestused ja teie ühendatud X-postitused. Omi kirjutab teie isiksuse ja selle kirjelduse vastavalt ümber.';

  @override
  String get personaSourcesAllow => 'Luba privaatsed andmed';

  @override
  String get personaSourcesAllowDetail =>
      'Ka teie privaatsed mälestused ja hiljutised vestlused. Teised inimesed võivad teada saada, mis neis on.';

  @override
  String get personaSourcesLater =>
      'Enne valimist ei muutu midagi. Võite vastata või seda muuta seadetes, jaotises Andmed ja privaatsus.';

  @override
  String get personaSourcesChangeLater => 'Saate seda hiljem muuta seadetes, jaotises Andmed ja privaatsus.';

  @override
  String get personaSourcesSavedPublicOnly => 'Salvestatud. Omi kirjutab teie isiksuse ümber.';

  @override
  String get personaSourcesSavedAllowed => 'Salvestatud. Teie isiksus saab kasutada privaatseid andmeid.';

  @override
  String get personaSourcesSetting => 'Avalik isiksus';

  @override
  String get personaSourcesSettingDetail => 'Mida inimesed saavad teie isiksusest õppida';

  @override
  String get personaSourcesStatePublicOnly => 'Kasutab ainult avalikke mälestusi ja X-postitusi';

  @override
  String get personaSourcesStateAllowed => 'Võib kasutada privaatseid mälestusi ja vestlusi';

  @override
  String get personaSourcesStateUnanswered => 'Pole veel valitud. Võib kasutada hiljutisi vestlusi';

  @override
  String get freshNoOmiGetOne => 'Pole veel Omit? Hangi endale';

  @override
  String get freshKickerPrivacy => 'Privaatsus';

  @override
  String get freshDataEncrypted => 'Krüpteeritud';

  @override
  String get freshDataEncryptedDetail => 'Edastamisel ja salvestatuna';

  @override
  String get freshDataOpenSource => 'Avatud lähtekood';

  @override
  String get freshDataOpenSourceDetail => 'Igaüks saab kontrollida, mida see teeb';

  @override
  String get freshDataDelete => 'Kustuta igal ajal';

  @override
  String get freshDataDeleteDetail => 'Üksik vestlus või kõik sinu andmed';

  @override
  String get freshKickerImportant => 'Oluline';

  @override
  String get freshPermissionsTitle => 'Lülita teavitused ja asukoht sisse';

  @override
  String get freshPermissionsNoteIphone => 'Sinu iPhone küsib kummagi jaoks luba.';

  @override
  String get freshPermissionsNotePhone => 'Sinu telefon küsib kummagi jaoks luba.';

  @override
  String get freshSampleNotification => 'Vestlus Samiga: 3 järeltegevust';

  @override
  String get freshSamplePlace => 'Kohv Samiga';

  @override
  String get freshSamplePlaceDetail => 'Kesklinn · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Teavitused on väljas';

  @override
  String get freshNotificationsOffBody => 'Te ei saa teavitusi, kui kokkuvõtted või ülesanded on valmis.';

  @override
  String get freshLocationOffTitle => 'Asukoht on väljas';

  @override
  String get freshLocationOffBody => 'Vestluste juures ei ole näha, kus need toimusid.';

  @override
  String get freshTurnOnInSettings => 'Lülita seadetes sisse';

  @override
  String get freshContinueWithout => 'Jätka siiski';

  @override
  String get freshMoreLanguages => 'Rohkem keeli';

  @override
  String get freshRedLightReady => 'Punane tuli tähendab, et see on ühendamiseks valmis.';

  @override
  String get freshKickerTour => 'Tutvustus';

  @override
  String get freshTourBody => 'Kiire praktiline tutvustus. Umbes 2 minutit.';

  @override
  String get freshKickerAsk => 'Küsi';

  @override
  String get freshAskTitle => 'Omi oskab sinu küsimustele vastata';

  @override
  String get freshOneShortPress => 'Üks lühike vajutus';

  @override
  String get freshAskOutLoud => 'Küsi valjusti mida tahes';

  @override
  String get freshPressAgain => 'Kui oled lõpetanud, vajuta nuppu uuesti';

  @override
  String get freshVoiceOffDetail => 'Vastused jäävad ekraanile';

  @override
  String get freshVoiceHeadphonesDetail => 'Privaatselt, ainult sinu kõrvus';

  @override
  String get freshVoiceAlwaysDetail => 'Telefoni kõlar, kui kõrvaklappe pole';

  @override
  String get freshKickerPower => 'Sisse ja välja';

  @override
  String get freshTurnOffTitle => 'Lülitage oma Omi välja';

  @override
  String get freshTurnOffDetail => 'Tuli kustub ja Omi lülitub välja';

  @override
  String get freshTurnOnTitle => 'Lülitage oma Omi uuesti sisse';

  @override
  String get freshTurnOnPress => 'Vajuta nuppu üks kord';

  @override
  String get freshTurnOnDetail => 'Omi vibreerib ja hakkab uuesti salvestama';

  @override
  String get freshLightBlue => 'Sinine';

  @override
  String get freshLightRed => 'Punane';

  @override
  String get freshLightNone => 'Tuli ei põle';

  @override
  String get freshLightReady => 'Ühendamiseks valmis';

  @override
  String get freshDoubleTapTitle => 'Vali, mida topeltpuudutus teeb';

  @override
  String get freshMuteDetail => 'Peata salvestamine, kui soovid privaatsust';

  @override
  String get freshEndDetail => 'Salvesta see ja alusta uut';

  @override
  String get freshStarDetail => 'Märgi see oluliseks';

  @override
  String get freshAskSummary => 'Vajuta, räägi, vajuta uuesti';

  @override
  String get freshVoiceAnswers => 'Häälvastused';

  @override
  String get freshHoldButton => 'Hoia nuppu all';

  @override
  String get freshReplay => 'Korda tutvustust igal ajal seadetes.';

  @override
  String get freshKickerFirstRecording => 'Esimene salvestus';

  @override
  String get freshWorkTitle => 'Millega sa tegeled?';

  @override
  String get freshWorkFounder => 'Asutaja';

  @override
  String get freshWorkManager => 'Juht';

  @override
  String get freshWorkEngineer => 'Insener';

  @override
  String get freshWhyTitle => 'Miks Omi?';

  @override
  String get freshChooseAny => 'Võid valida mitu';

  @override
  String get freshWhyMeetings => 'Koosolekud';

  @override
  String get freshWhyStudying => 'Õppimine';

  @override
  String get freshKickerOneQuestion => 'Üks küsimus';

  @override
  String get freshKickerAiTools => 'AI-tööriistad';

  @override
  String get freshAiToolsTitle => 'Anna oma AI-le kõrvad';

  @override
  String freshAiToolsConnect(String app) {
    return 'Ühenda $app';
  }

  @override
  String get freshKickerAlmostThere => 'Peaaegu valmis';

  @override
  String get freshUseOnMac => 'Kasuta Omit oma Macis';

  @override
  String get freshWhileYouWait => 'Kuni ootad';

  @override
  String get freshTrialReminder => 'Tuletame sulle meelde enne prooviperioodi lõppu.';

  @override
  String get doubleTapAskOmi => 'Küsi Omilt (üksikkoputus väljas)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Kokkuvõte muutus, seega sinu muudatust ei salvestatud. Oma teksti nägemiseks topeltpuuduta kokkuvõtet.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Sinu valik on salvestatud, kuid $appName ei saa veel sinu ülesandeid.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName ei kinnitanud, et värskendus on lõppenud. Oota hetk ja proovi siis uuesti, et versiooni kontrollida.';
  }

  @override
  String get omiStillPaused => 'Omi on endiselt peatatud';

  @override
  String get phoneCallNumberInvalid => 'See telefoninumber ei tundu õige. Kontrollige seda või lisage riigikood.';

  @override
  String get planChangedNowMessage => 'Teie uus pakett on nüüd aktiivne.';

  @override
  String get planChangedAfterTrialMessage => 'Teie tasuta prooviperiood jätkub. Uus pakett algab, kui see lõpeb.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Muudatus on plaanitud! Teie aastane pakett jätkub kuni arveldusperioodi lõpuni ja lülitub seejärel automaatselt kuupaketile.';

  @override
  String get transcriptLineChanged => 'See rida muutus, kui te seda redigeerisite. Avage see uuesti parandamiseks.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Teie rakendus on valmis, kuid selle ikooni loomine ebaõnnestus. Saadage oma käsk uuesti, et proovida ainult ikooni.';

  @override
  String get summaryTranscriptionFailedTitle => 'Transkribeerimine ebaõnnestus';

  @override
  String get tasksLoadFailed => 'Ülesannete laadimine ebaõnnestus.';

  @override
  String get couldNotLoadTask => 'Selle ülesande laadimine ebaõnnestus';

  @override
  String get homeLockedProcess => 'Töötlemiseks puudutage';

  @override
  String get processingLimitReached => 'Kuulimiit on täis';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kas töödelda $count salvestist?',
      one: 'Kas töödelda $count salvestis?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Umbes $count minutit',
      one: 'Umbes $count minut',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Umbes $hours tundi',
      one: 'Umbes $hours tund',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Heli ootel';

  @override
  String get agentHandoffNotDelivered => 'Pole kohale toimetatud';

  @override
  String get agentHandoffUnconfirmedTitle => 'Kinnitamata';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name võib selle juba saanud olla. Enne uuesti küsimist vaata agenti $name.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name on jõudnud limiidini';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name pole ühendatud';
  }

  @override
  String get agentHandoffDeclined => 'Ei saadetud. Omi ei saa seda ise teha.';

  @override
  String get agentHandoffEarlierMessages => 'Kaasa lähevad ka hiljutised vestluse sõnumid.';

  @override
  String get agentHandoffIncluded => 'Lisatud hilisemasse päringusse.';

  @override
  String get agentHandoffAsksOnce => 'Järgmisel korral saadab Omi kohe, vajadusel koos hiljutiste sõnumitega.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name vastab Omi asemel ka teie ripatsi nupule. Seda saab muuta jaotises Integratsioonid.';
  }

  @override
  String get pendantButtonTitle => 'Ripatsi nupp';

  @override
  String get pendantButtonOmiDetail => 'Vastab teie ripatsi nupule';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Vajuta üks kord, et rääkida agendiga $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Vajab häälseadistust';

  @override
  String get pendantButtonSendTest => 'Saada test';

  @override
  String get pendantButtonTestDelivered => 'Toimetatud';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Toimetatud $latencyMs ms jooksul';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Häälepostkast pole veel seadistatud';

  @override
  String get pendantButtonTestNotListening => 'Agent ei kuula praegu';

  @override
  String get pendantButtonTestWakeUnavailable => 'Äratuseteenus pole saadaval — proovige uuesti';

  @override
  String get pendantButtonTestTimeout => 'Webhooki ootamine aegus';

  @override
  String get pendantButtonTestUrlRejected => 'Webhooki URL lükati tagasi';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook tagastas $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Liiga palju teste. Oodake minut ja proovige uuesti.';

  @override
  String get pendantButtonTestFailed => 'Testi ei õnnestunud saata. Proovige uuesti.';

  @override
  String get updatePaymentMethod => 'Uuenda makseviisi';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Audio ilma kinnitatud varukoopiata ($duration) võib jäädavalt kaduda.';
  }

  @override
  String get exportIncomplete => 'Omi ei saanud kõiki andmeid kaasata. Ühtegi faili ei jagatud.';

  @override
  String get exportSaveFailed =>
      'Ekspordi salvestamine sellesse seadmesse ebaõnnestus. Kontrollige saadaolevat salvestusruumi ja proovige uuesti.';

  @override
  String get syncInvalidFile =>
      'Omi ei saanud sellises vormingus faili üles laadida. Abi saamiseks võtke ühendust toega.';

  @override
  String get transcriptReadUnavailable => 'Seda transkriptsiooni ei saa praegu laadida.';

  @override
  String get connectDotStepPaste => 'Kleepige kopeeritud sõnum oma Dot-i';

  @override
  String get connectDotSetUp => 'Seadista Dot-is';

  @override
  String homeOfflineUpdated(String time) {
    return 'Võrguühenduseta · Uuendatud $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Värskendamine nurjus · Uuendatud $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Viimati uuendatud $time';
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
  String get batteryAfterFirstCharge => 'Aku kuvatakse pärast esimest laadimist (~20–30 min)';

  @override
  String get batteryChargingFirstReading => 'Aku laadimine · näit ~20–30 min pärast';

  @override
  String get batteryFirstChargeFullLabel => 'Täislaadimine';

  @override
  String get batteryFirstChargeFullValue => 'Ligikaudu 45–60 minutit';

  @override
  String get batteryFirstChargeReliableLabel => 'Usaldusväärne näit';

  @override
  String get batteryFirstChargeReliableValue => 'Ligikaudu 20–30 minutit laadijal';

  @override
  String get batteryFirstChargeSheetBody =>
      'Teie Omi akuprotsendi näit muutub usaldusväärseks pärast esimest laadimist. Seni hoiame seda peidus, et te ei näeks ebatäpset numbrit.';

  @override
  String get batteryFirstChargeSheetTitle => 'Aku näit';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Laadimise ajal võib näit jääda peidetuks, kuni võtate Omi hetkeks laadijalt maha.';

  @override
  String get pairingEmptyBlue => 'Sinine tuli? Lahutage Omi oma teisest telefonist.';

  @override
  String get pairingEmptyRed => 'Püsiv või vilkuv punane tuli? Hoidke Omi oma iPhone\'i lähedal.';

  @override
  String get pairingEmptyWake => 'Valgust pole? Vajutage korra Omi nuppu. Ikka ei sütti? Laadige seda.';

  @override
  String get useLocationInChat => 'Kasuta asukohta vestluses';

  @override
  String get useLocationInChatDesc =>
      'Jagage oma asukohta Omi vestluse ja veebiotsinguga, et saada kohalikke vastuseid, nagu ilm ja lähedalasuvad kohad.';

  @override
  String get pairingTurnBluetoothOn => 'Lülita Bluetooth sisse';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth on välja lülitatud. Lülita see sisse, et oma Omi üles leida.';

  @override
  String get pairingBluetoothWaiting => 'Omi alustab otsimist niipea, kui Bluetooth on valmis.';

  @override
  String get pairingBluetoothUnavailable => 'Kontrolli telefoni Bluetooth-seadeid ja proovi uuesti.';

  @override
  String get pairingNearbyDevices => 'Luba lähedusseadmed';

  @override
  String get pairingNearbyReason => 'Omi vajab seda luba, et leida sinu kantav seade ja luua sellega ühendus.';

  @override
  String get pairingLocationReason => 'See Androidi versioon vajab sinu Omi leidmiseks juurdepääsu asukohale.';

  @override
  String get pairingNearbySettings => 'Seadetes puuduta Lubad ja luba Omi jaoks lähedusseadmed.';

  @override
  String get pairingLocationSettings =>
      'Seadetes puuduta Lubad ja luba Omi jaoks asukoht ainult rakenduse kasutamise ajal.';

  @override
  String get pairingBluetoothOffTitle => 'Lülita Bluetooth sisse';

  @override
  String get pairingBluetoothWaitingTitle => 'Oodatakse Bluetoothi';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth pole saadaval';

  @override
  String get setupGetOmiDevice => 'Hankige Omi';

  @override
  String get pairingErrorTryAgain => 'Ühendust ei saanud luua. Proovime uuesti.';
}
