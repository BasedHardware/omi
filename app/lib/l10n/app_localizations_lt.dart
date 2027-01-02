// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Lithuanian (`lt`).
class AppLocalizationsLt extends AppLocalizations {
  AppLocalizationsLt([String locale = 'lt']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Bendrinti įrašymo patikimumo ataskaitas';

  @override
  String get chunkTimelineSharingDescription =>
      'Siųskite įrašymo laiką, įkėlimo būseną ir įrenginio būklę „Omi“ pagalbai, kad ji galėtų ištirti dingusius įrašus. Ataskaitose nėra garso ar išklotinių.';

  @override
  String get sessionExpiredSignInAgain => 'Seanso laikas baigėsi — prisijunkite dar kartą.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Pokalbis';

  @override
  String get transcriptTab => 'Transkripcija';

  @override
  String get actionItemsTab => 'Užduotys';

  @override
  String get deleteConversationTitle => 'Ištrinti pokalbį?';

  @override
  String get conversationDeleteCloudWarning =>
      'Debesijos kopijos ištrinamos iš jūsų paskyros ir visų sinchronizuotų įrenginių. Pasibaigus atšaukimo laikui, jų atkurti nebegalėsite.';

  @override
  String get deleteConversationMessage =>
      'Taip pat bus ištrinti susiję garso įrašai, užduotys ir prisiminimai. Jūsų parašyti ar redaguoti prisiminimai išliks.';

  @override
  String get confirm => 'Patvirtinti';

  @override
  String get cancel => 'Atšaukti';

  @override
  String get ok => 'Gerai';

  @override
  String get delete => 'Ištrinti';

  @override
  String get add => 'Pridėti';

  @override
  String get update => 'Atnaujinti';

  @override
  String get save => 'Išsaugoti';

  @override
  String get edit => 'Redaguoti';

  @override
  String get close => 'Uždaryti';

  @override
  String get clear => 'Išvalyti';

  @override
  String get copyTranscript => 'Kopijuoti transkripciją';

  @override
  String get copySummary => 'Kopijuoti santrauką';

  @override
  String get copyConversationId => 'Kopijuoti pokalbio ID';

  @override
  String get conversationIdCopied => 'Pokalbio ID nukopijuotas į mainų sritį';

  @override
  String get testPrompt => 'Testuoti užklausą';

  @override
  String get reprocessConversation => 'Perdoroti pokalbį';

  @override
  String get deleteConversation => 'Ištrinti pokalbį';

  @override
  String get contentCopied => 'Turinys nukopijuotas į iškarpinę';

  @override
  String get failedToUpdateStarred => 'Nepavyko atnaujinti žvaigždutės būsenos.';

  @override
  String get conversationUrlNotShared => 'Pokalbio nuorodos nepavyko bendrinti.';

  @override
  String get errorProcessingConversation => 'Klaida dorojant pokalbį. Bandykite dar kartą vėliau.';

  @override
  String get noInternetConnection => 'Nėra interneto ryšio';

  @override
  String get unableToDeleteConversation => 'Nepavyko ištrinti pokalbio';

  @override
  String get somethingWentWrong => 'Kažkas nepavyko! Bandykite dar kartą vėliau.';

  @override
  String get copyErrorMessage => 'Kopijuoti klaidos pranešimą';

  @override
  String get errorCopied => 'Klaidos pranešimas nukopijuotas į iškarpinę';

  @override
  String get remaining => 'Liko';

  @override
  String get loading => 'Kraunama…';

  @override
  String get loadingDuration => 'Kraunama trukmė…';

  @override
  String secondsCount(int count) {
    return '$count sek.';
  }

  @override
  String get people => 'Žmonės';

  @override
  String get addNewPerson => 'Pridėti naują asmenį';

  @override
  String get editPerson => 'Redaguoti asmenį';

  @override
  String get createPersonHint => 'Sukurkite naują asmenį ir apmokykite Omi atpažinti jų kalbą!';

  @override
  String get speechProfile => 'Balso profilis';

  @override
  String sampleNumber(int number) {
    return 'Pavyzdys $number';
  }

  @override
  String get settings => 'Nustatymai';

  @override
  String get language => 'Kalba';

  @override
  String get selectLanguage => 'Pasirinkti kalbą';

  @override
  String get deleting => 'Trinama…';

  @override
  String get pleaseCompleteAuthentication => 'Užbaikite autentifikaciją naršyklėje. Baigę grįžkite į programą.';

  @override
  String get failedToStartAuthentication => 'Nepavyko pradėti autentifikacijos';

  @override
  String get importStarted => 'Importavimas pradėtas! Gausite pranešimą, kai bus baigta.';

  @override
  String get failedToStartImport => 'Nepavyko pradėti importavimo. Bandykite dar kartą.';

  @override
  String get couldNotAccessFile => 'Nepavyko pasiekti pasirinkto failo';

  @override
  String get askOmi => 'Paklausti Omi';

  @override
  String get done => 'Atlikta';

  @override
  String get disconnected => 'Atjungta';

  @override
  String get searching => 'Ieškoma';

  @override
  String get connectDevice => 'Prijungti įrenginį';

  @override
  String get monthlyLimitReached => 'Pasiekėte mėnesio limitą.';

  @override
  String get checkUsage => 'Tikrinti naudojimą';

  @override
  String get syncingRecordings => 'Sinchronizuojami įrašai';

  @override
  String get recordingsToSync => 'Įrašai sinchronizavimui';

  @override
  String get allCaughtUp => 'Viskas atnaujinta';

  @override
  String get sync => 'Sinchronizuoti';

  @override
  String get pendantUpToDate => 'Pakabukas atnaujintas';

  @override
  String get allRecordingsSynced => 'Visi įrašai sinchronizuoti';

  @override
  String get syncingInProgress => 'Vyksta sinchronizavimas';

  @override
  String get readyToSync => 'Paruošta sinchronizuoti';

  @override
  String get tapSyncToStart => 'Paspauskite Sinchronizuoti, kad pradėtumėte';

  @override
  String get pendantStopQuestionTitle => 'Kodėl nustojote nešioti savo pakabuką?';

  @override
  String get pendantStopReasonUncomfortable => 'Nepatogu nešioti';

  @override
  String get pendantStopReasonHabit => 'Pamiršdavau arba įprotis taip ir nesusidarė';

  @override
  String get pendantStopReasonCharging => 'Įkrovimas kelia per daug rūpesčių';

  @override
  String get pendantStopReasonValue => 'Nepakankamai naudingas';

  @override
  String get pendantStopReasonDevice => 'Įrenginio problema';

  @override
  String get pendantStopReasonOther => 'Kita';

  @override
  String get pendantStopOptionalNote => 'Pridėti pastabą (neprivaloma)';

  @override
  String get pendantStopSendNote => 'Siųsti pastabą';

  @override
  String get pendantStopQuestionThanks => 'Dėkojame, kad pasidalinote savo atsiliepimu';

  @override
  String get pendantNotConnected => 'Pakabukas neprijungtas. Prijunkite, kad sinchronizuotumėte.';

  @override
  String get everythingSynced => 'Viskas jau sinchronizuota.';

  @override
  String get recordingsNotSynced => 'Turite nesinchronizuotų įrašų.';

  @override
  String get syncingBackground => 'Tęsime įrašų sinchronizavimą fone.';

  @override
  String get noConversationsYet => 'Dar nėra pokalbių';

  @override
  String get noStarredConversations => 'Nėra pokalbių su žvaigždute';

  @override
  String get starConversationHint =>
      'Norėdami pažymėti pokalbį, atidarykite jį ir paspauskite žvaigždutės piktogramą antraštėje.';

  @override
  String get searchConversations => 'Ieškoti pokalbių';

  @override
  String selectedCount(int count) {
    return 'Pasirinkta: $count';
  }

  @override
  String get merge => 'Sujungti';

  @override
  String get mergeConversations => 'Sujungti pokalbius';

  @override
  String mergeConversationsMessage(int count) {
    return 'Bus sujungti $count pokalbiai į vieną. Pradiniai pokalbiai bus ištrinti ir jų nebus galima atkurti.';
  }

  @override
  String get mergingInBackground => 'Sujungiama fone. Tai gali užtrukti.';

  @override
  String get failedToStartMerge => 'Nepavyko pradėti sujungimo';

  @override
  String get askAnything => 'Klauskite bet ko';

  @override
  String get noMessagesYet => 'Kol kas nėra žinučių!\nKodėl gi nepradėtumėte pokalbio?';

  @override
  String get deletingMessages => 'Ištrinami jūsų pranešimai iš Omi atminties…';

  @override
  String get messageCopied => '✨ Pranešimas nukopijuotas į iškarpinę';

  @override
  String get cannotReportOwnMessage => 'Negalite pranešti apie savo žinutes.';

  @override
  String get reportMessage => 'Pranešti apie pranešimą';

  @override
  String get reportMessageConfirm => 'Pranešti apie šią žinutę?';

  @override
  String get messageReported => 'Apie žinutę pranešta sėkmingai.';

  @override
  String get thankYouFeedback => 'Ačiū už jūsų atsiliepimą!';

  @override
  String get clearChat => 'Išvalyti pokalbį';

  @override
  String get clearChatConfirm => 'Visos šio pokalbio žinutės bus ištrintos. Šio veiksmo negalima atšaukti.';

  @override
  String get maxFilesLimit => 'Galite įkelti tik 4 failus vienu metu';

  @override
  String get chatWithOmi => 'Pokalbis su Omi';

  @override
  String get apps => 'Programėlės';

  @override
  String get noAppsFound => 'Programų nerasta';

  @override
  String get tryAdjustingSearch => 'Pabandykite pakeisti paiešką arba filtrus';

  @override
  String get createYourOwnApp => 'Sukurkite savo programėlę';

  @override
  String get searchApps => 'Ieškoti programų';

  @override
  String get myApps => 'Sukurta manęs';

  @override
  String get installedApps => 'Įdiegtos programėlės';

  @override
  String get unableToFetchApps =>
      'Nepavyko gauti programėlių :(\n\nPatikrinkite interneto ryšį ir bandykite dar kartą.';

  @override
  String get aboutOmi => 'Apie Omi';

  @override
  String get privacyPolicy => 'Privatumo politika';

  @override
  String get visitWebsite => 'Apsilankyti svetainėje';

  @override
  String get helpOrInquiries => 'Pagalba ar užklausos?';

  @override
  String get joinCommunity => 'Prisijunkite prie bendruomenės!';

  @override
  String get deleteAccountTitle => 'Ištrinti paskyrą';

  @override
  String get deleteAccountConfirm => 'Ar tikrai norite ištrinti savo paskyrą?';

  @override
  String get cannotBeUndone => 'Šio veiksmo negalima atšaukti.';

  @override
  String get allDataErased => 'Jūsų prisiminimai ir pokalbiai bus ištrinti.';

  @override
  String get appsDisconnected => 'Jūsų programos ir integracijos bus atjungtos.';

  @override
  String get exportBeforeDelete =>
      'Prieš ištrindami paskyrą galite eksportuoti duomenis, tačiau ištrynus jų atkurti neįmanoma.';

  @override
  String get deleteAccountCheckbox =>
      'Suprantu, kad mano paskyros ištrynimas yra galutinis ir visi duomenys, įskaitant prisiminimus ir pokalbius, bus prarasti ir jų atkurti nebus įmanoma.';

  @override
  String get areYouSure => 'Ar tikrai?';

  @override
  String get deleteAccountFinal =>
      'Šis veiksmas yra negrįžtamas ir galutinai ištrins jūsų paskyrą ir visus susijusius duomenis. Ar tikrai norite tęsti?';

  @override
  String get deleteNow => 'Ištrinti dabar';

  @override
  String get goBack => 'Grįžti atgal';

  @override
  String get checkBoxToConfirm =>
      'Pažymėkite langelį, kad patvirtintumėte, jog suprantate, kad paskyros ištrynimas yra galutinis ir negrįžtamas.';

  @override
  String get profile => 'Profilis';

  @override
  String get name => 'Vardas';

  @override
  String get email => 'El. paštas';

  @override
  String get customVocabulary => 'Pasirinktinis Žodynas';

  @override
  String get identifyingOthers => 'Kitų Identifikavimas';

  @override
  String get paymentMethods => 'Mokėjimo Būdai';

  @override
  String get conversationDisplay => 'Pokalbių Rodymas';

  @override
  String get dataPrivacy => 'Duomenų Privatumas';

  @override
  String get userId => 'Vartotojo ID';

  @override
  String get notSet => 'Nenustatyta';

  @override
  String get userIdCopied => 'Naudotojo ID nukopijuotas į iškarpinę';

  @override
  String get systemDefault => 'Sistemos numatytasis';

  @override
  String get planAndUsage => 'Planas ir naudojimas';

  @override
  String get offlineSync => 'Sinchronizavimas neprisijungus';

  @override
  String get autoSync => 'Automatinis sinchronizavimas';

  @override
  String get autoSyncDescription =>
      'Automatiškai sinchronizuoti neprisijungus įrašytus įrašus, kai prijungiamas įrenginys';

  @override
  String get omiButtonActions => 'Omi mygtuko veiksmai';

  @override
  String get deviceSettings => 'Įrenginio nustatymai';

  @override
  String get integrations => 'Integracijos';

  @override
  String get suggestFeature => 'Pasiūlyti funkciją';

  @override
  String get helpCenter => 'Pagalbos centras';

  @override
  String get developerSettings => 'Kūrėjo nustatymai';

  @override
  String get getOmiForMac => 'Gauti Omi Mac';

  @override
  String get referralProgram => 'Rekomendacijų programa';

  @override
  String get signOut => 'Atsijungti';

  @override
  String get appAndDeviceCopied => 'Programėlės ir įrenginio informacija nukopijuota';

  @override
  String get wrapped2025 => '2025 apžvalga';

  @override
  String get yourPrivacyYourControl => 'Jūsų privatumas, jūsų kontrolė';

  @override
  String get learnMore => 'Sužinoti daugiau…';

  @override
  String get dataProtectionLevel => 'Duomenų apsaugos lygis';

  @override
  String get appAccess => 'Programėlių prieiga';

  @override
  String get appAccessDesc =>
      'Šios programėlės gali pasiekti jūsų duomenis. Paspauskite programėlę, kad valdytumėte jos leidimus.';

  @override
  String get noAppsExternalAccess => 'Jokios įdiegtos programėlės neturi išorinės prieigos prie jūsų duomenų.';

  @override
  String get deviceName => 'Įrenginio pavadinimas';

  @override
  String get deviceId => 'Įrenginio ID';

  @override
  String get firmware => 'Programinė įranga';

  @override
  String get sdCardSync => 'SD kortelės sinchronizavimas';

  @override
  String get hardwareRevision => 'Aparatinės įrangos versija';

  @override
  String get modelNumber => 'Modelio numeris';

  @override
  String get manufacturer => 'Gamintojas';

  @override
  String get doubleTap => 'Dvigubas bakstelėjimas';

  @override
  String get ledBrightness => 'LED ryškumas';

  @override
  String get micGain => 'Mikrofono stiprinimas';

  @override
  String get disconnect => 'Atjungti';

  @override
  String get forgetDevice => 'Pamiršti įrenginį';

  @override
  String get chargingIssues => 'Įkrovimo problemos';

  @override
  String get disconnectDevice => 'Atjungti įrenginį';

  @override
  String get unpairDevice => 'Atjungti įrenginio susiejimą';

  @override
  String get unpairAndForget => 'Atjungti ir pamiršti įrenginį';

  @override
  String get deviceDisconnectedMessage => 'Jūsų Omi buvo atjungtas 😔';

  @override
  String get deviceUnpairedMessage =>
      'Įrenginys atjungtas. Eikite į Nustatymai > Bluetooth ir pamiršite įrenginį, kad užbaigtumėte atsiejimą.';

  @override
  String get unpairDialogTitle => 'Atjungti įrenginį';

  @override
  String get unpairDialogMessage =>
      'Taip atjungsite įrenginį, kad jį būtų galima prijungti prie kito telefono. Norėdami užbaigti procesą, turėsite eiti į Nustatymus > „Bluetooth\" ir pamiršti įrenginį.';

  @override
  String get deviceLastKnownLocation => 'Paskutinė žinoma vieta';

  @override
  String get deviceApproximateLocation => 'Apytikslė paskutinė vieta';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Paskutinį kartą matyta $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Paskutinį kartą matyta ką tik';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Vieta išsaugota $when, iki atsijungimo';
  }

  @override
  String get openInMaps => 'Atidaryti žemėlapiuose';

  @override
  String get deviceSaveLastLocation => 'Išsaugoti paskutinę vietą';

  @override
  String get deviceSaveLastLocationDesc =>
      'Leiskite prieigą prie vietos, kad pamatytumėte, kur jūsų įrenginys kitą kartą atsijungs.';

  @override
  String get deviceNotConnected => 'Įrenginys neprijungtas';

  @override
  String get connectDeviceMessage => 'Prijunkite Omi įrenginį, kad pasiektumėte\nįrenginio nustatymus ir pritaikymą';

  @override
  String get deviceInfoSection => 'Įrenginio informacija';

  @override
  String get customizationSection => 'Pritaikymas';

  @override
  String get hardwareSection => 'Aparatinė įranga';

  @override
  String get v2Undetected => 'Sinchronizavimas neprisijungus nepasiekiamas';

  @override
  String get v2UndetectedMessage =>
      'Sinchronizavimui neprisijungus reikalingas prijungtas Omi įrenginys su SD kortelės atmintimi. Jūsų dabartinis įrenginys to nepalaiko.';

  @override
  String get endConversation => 'Baigti pokalbį';

  @override
  String get pauseResume => 'Pristabdyti / tęsti';

  @override
  String get starConversation => 'Pažymėti pokalbį';

  @override
  String get doubleTapAction => 'Dvigubo bakstelėjimo veiksmas';

  @override
  String get endAndProcess => 'Baigti ir apdoroti pokalbį';

  @override
  String get pauseResumeRecording => 'Pristabdyti / tęsti įrašymą';

  @override
  String get starOngoing => 'Pažymėti vykstantį pokalbį';

  @override
  String get off => 'Išj.';

  @override
  String get max => 'Maksimalus';

  @override
  String get mute => 'Nutildyti';

  @override
  String get quiet => 'Tylus';

  @override
  String get normal => 'Normalus';

  @override
  String get high => 'Aukštas';

  @override
  String get micGainDescMuted => 'Mikrofonas nutildytas';

  @override
  String get micGainDescLow => 'Labai tylus – triukšmingai aplinkai';

  @override
  String get micGainDescModerate => 'Tylus – vidutiniam triukšmui';

  @override
  String get micGainDescNeutral => 'Neutralus – subalansuotas įrašymas';

  @override
  String get micGainDescSlightlyBoosted => 'Šiek tiek sustiprintas – įprastam naudojimui';

  @override
  String get micGainDescBoosted => 'Sustiprintas – tyliai aplinkai';

  @override
  String get micGainDescHigh => 'Aukštas – tolimam ar tyliam balsui';

  @override
  String get micGainDescVeryHigh => 'Labai aukštas – labai tyliems šaltiniams';

  @override
  String get micGainDescMax => 'Maksimalus – naudokite atsargiai';

  @override
  String get developerSettingsTitle => 'Kūrėjo nustatymai';

  @override
  String get saving => 'Išsaugoma…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'Transkripcija';

  @override
  String get conversationTimeout => 'Pokalbio skirtasis laikas';

  @override
  String get conversationTimeoutConfig => 'Kiek laiko Omi laukia tylos prieš baigdama pokalbį';

  @override
  String get importData => 'Importuoti duomenis';

  @override
  String get debugDiagnostics => 'Derinimas ir diagnostika';

  @override
  String get endpointUrl => 'Galinio taško URL';

  @override
  String get noApiKeys => 'Kol kas nėra API raktų';

  @override
  String get createKeyToStart => 'Sukurkite raktą, kad pradėtumėte';

  @override
  String get createKey => 'Sukurti Raktą';

  @override
  String get docs => 'Dokumentacija';

  @override
  String get yourOmiInsights => 'Jūsų Omi įžvalgos';

  @override
  String get today => 'Šiandien';

  @override
  String get thisMonth => 'Šį mėnesį';

  @override
  String get thisYear => 'Šiais metais';

  @override
  String get allTime => 'Visą laiką';

  @override
  String get noActivityYet => 'Kol kas nėra veiklos';

  @override
  String get startConversationToSeeInsights => 'Pradėkite pokalbį su Omi,\nkad čia matytumėte naudojimo įžvalgas.';

  @override
  String get listening => 'Klausymasis';

  @override
  String get listeningSubtitle => 'Bendras laikas, kurį Omi aktyviai klausėsi.';

  @override
  String get understanding => 'Supratimas';

  @override
  String get providing => 'Teikimas';

  @override
  String get providingSubtitle => 'Automatiškai užfiksuotos užduotys ir pastabos.';

  @override
  String get remembering => 'Prisiminimas';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Valdyti planą';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Jūsų planas bus atšauktas $date.';
  }

  @override
  String get basicPlan => 'Nemokamas planas';

  @override
  String usageLimitMessage(String used, int limit) {
    return 'Panaudota $used iš $limit min.';
  }

  @override
  String get upgrade => 'Atnaujinti';

  @override
  String get upgradeToUnlimited => 'Atnaujinti į Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Jūsų planas apima $limit nemokamų minučių per mėnesį. Atnaujinkite, kad gautumėte neribotą.';
  }

  @override
  String get shareStatsMessage => 'Dalinu savo Omi statistika! (omi.me – jūsų visada veikiantis DI asistentas)';

  @override
  String get sharePeriodToday => 'Šiandien Omi:';

  @override
  String get sharePeriodMonth => 'Šį mėnesį Omi:';

  @override
  String get sharePeriodYear => 'Šiais metais Omi:';

  @override
  String get sharePeriodAllTime => 'Iki šiol Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Klausėsi $minutes minučių';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Suprato $words žodžių';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Suteikė $count įžvalgų';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Prisiminė $count prisiminimų';
  }

  @override
  String get debugLogs => 'Derinimo žurnalai';

  @override
  String get debugLogsAutoDelete => 'Automatiškai ištrinami po 3 dienų.';

  @override
  String get noLogFilesFound => 'Nerasta jokių žurnalo failų.';

  @override
  String get omiDebugLog => 'Omi derinimo žurnalas';

  @override
  String get logShared => 'Žurnalas bendrintas';

  @override
  String get selectLogFile => 'Pasirinkti žurnalo failą';

  @override
  String get shareLogs => 'Dalintis žurnalais';

  @override
  String get debugLogCleared => 'Derinimo žurnalas išvalytas';

  @override
  String get exportStarted => 'Eksportavimas pradėtas. Tai gali užtrukti keletą sekundžių…';

  @override
  String get exportAllData => 'Eksportuoti visus duomenis';

  @override
  String get exportDataDesc => 'Eksportuoti pokalbius į JSON failą';

  @override
  String get exportedConversations => 'Eksportuoti pokalbiai iš Omi';

  @override
  String get exportShared => 'Eksportas bendrintas';

  @override
  String get deleteKnowledgeGraphTitle => 'Ištrinti žinių grafiką?';

  @override
  String get knowledgeGraphDeleted => 'Žinių grafas ištrintas';

  @override
  String deleteGraphFailed(String error) {
    return 'Nepavyko ištrinti grafiko: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Ištrinti žinių grafiką';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP serveris';

  @override
  String get mcpServerDesc => 'Prijunkite DI asistentus prie savo duomenų';

  @override
  String get serverUrl => 'Serverio URL';

  @override
  String get urlCopied => 'URL nukopijuotas';

  @override
  String get apiKeyAuth => 'API rakto autentifikacija';

  @override
  String get header => 'Antraštė';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'Kliento ID';

  @override
  String get clientSecret => 'Kliento paslaptis';

  @override
  String get useMcpApiKey => 'Naudokite savo MCP API raktą';

  @override
  String get webhooks => 'Webhook\'ai';

  @override
  String get conversationEvents => 'Pokalbio įvykiai';

  @override
  String get newConversationCreated => 'Sukurtas naujas pokalbis';

  @override
  String get realtimeTranscript => 'Realaus laiko transkripcija';

  @override
  String get transcriptReceived => 'Transkripcija gauta';

  @override
  String get audioBytes => 'Garso baitai';

  @override
  String get audioDataReceived => 'Garso duomenys gauti';

  @override
  String get intervalSeconds => 'Intervalas (sekundės)';

  @override
  String get daySummary => 'Dienos santrauka';

  @override
  String get summaryGenerated => 'Santrauka sugeneruota';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Kopijuoti konfigūraciją';

  @override
  String get configCopied => 'Konfigūracija nukopijuota į iškarpinę';

  @override
  String get listeningMins => 'Klausymasis (min.)';

  @override
  String get understandingWords => 'Supratimas (žodžiai)';

  @override
  String get insights => 'Įžvalgos';

  @override
  String get memories => 'Prisiminimai';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return 'Šį mėnesį panaudota $used iš $limit min.';
  }

  @override
  String get visibility => 'Matomumas';

  @override
  String get visibilitySubtitle => 'Kontroliuokite, kurie pokalbiai rodomi jūsų sąraše';

  @override
  String get showShortConversations => 'Rodyti trumpus pokalbius';

  @override
  String get showShortConversationsDesc => 'Rodyti pokalbius, trumpesnius už ribą';

  @override
  String get showDiscardedConversations => 'Rodyti filtruotus pokalbius';

  @override
  String get showDiscardedConversationsDesc => 'Įtraukti filtruotus ir fono triukšmo pokalbius pradžios ekrane';

  @override
  String get shortConversationThreshold => 'Trumpo pokalbio riba';

  @override
  String get shortConversationThresholdSubtitle =>
      'Pokalbiai, trumpesni už šią ribą, bus paslėpti, nebent įjungta aukščiau';

  @override
  String get durationThreshold => 'Trukmės riba';

  @override
  String get durationThresholdDesc => 'Slėpti pokalbius, trumpesnius už šią ribą';

  @override
  String minLabel(int count) {
    return '$count min.';
  }

  @override
  String get customVocabularyTitle => 'Pasirinktinis žodynas';

  @override
  String get addWords => 'Pridėti žodžių';

  @override
  String get addWordsDesc => 'Vardai, terminai ar neįprasti žodžiai';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Prisijungti';

  @override
  String get comingSoon => 'Greitai';

  @override
  String get integrationsFooter => 'Prijunkite savo programėles, kad matytumėte duomenis ir metrikas pokalbyje.';

  @override
  String get completeAuthInBrowser => 'Užbaikite autentifikaciją naršyklėje. Baigę grįžkite į programą.';

  @override
  String failedToStartAuth(String appName) {
    return 'Nepavyko pradėti $appName autentifikacijos';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Atjungti $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return '$appName galite vėl prijungti bet kada.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Atjungta nuo $appName';
  }

  @override
  String get failedToDisconnect => 'Nepavyko atjungti';

  @override
  String connectTo(String appName) {
    return 'Prisijungti prie $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Jums reikės autorizuoti Omi prieigą prie jūsų $appName duomenų. Bus atidaryta naršyklė autentifikacijai.';
  }

  @override
  String get continueAction => 'Tęsti';

  @override
  String get languageTitle => 'Kalba';

  @override
  String get primaryLanguage => 'Pagrindinė kalba';

  @override
  String get automaticTranslation => 'Automatinis vertimas';

  @override
  String get detectLanguages => 'Aptikti 10+ kalbų';

  @override
  String get authorizeSavingRecordings => 'Leisti išsaugoti įrašus';

  @override
  String get thanksForAuthorizing => 'Ačiū, kad leidote!';

  @override
  String get needYourPermission => 'Mums reikia jūsų leidimo';

  @override
  String get alreadyGavePermission => 'Jau davėte mums leidimą išsaugoti jūsų įrašus. Primename, kodėl mums to reikia:';

  @override
  String get wouldLikePermission => 'Norėtume jūsų leidimo išsaugoti jūsų balso įrašus. Štai kodėl:';

  @override
  String get improveSpeechProfile => 'Pagerinti jūsų kalbos profilį';

  @override
  String get improveSpeechProfileDesc =>
      'Naudojame įrašus tolesniam jūsų asmeninio kalbos profilio mokymui ir tobulinimui.';

  @override
  String get trainFamilyProfiles => 'Mokyti draugų ir šeimos profilius';

  @override
  String get trainFamilyProfilesDesc => 'Jūsų įrašai padeda atpažinti ir kurti profilius jūsų draugams ir šeimai.';

  @override
  String get enhanceTranscriptAccuracy => 'Pagerinti transkripcijos tikslumą';

  @override
  String get legalNotice =>
      'Teisinis pranešimas: balso duomenų įrašymo ir saugojimo teisėtumas gali skirtis priklausomai nuo jūsų buvimo vietos ir kaip naudojate šią funkciją. Tai jūsų atsakomybė užtikrinti atitiktį vietiniams įstatymams ir taisyklėms.';

  @override
  String get alreadyAuthorized => 'Jau autorizuota';

  @override
  String get authorize => 'Leisti';

  @override
  String get revokeAuthorization => 'Atšaukti leidimą';

  @override
  String get authorizationSuccessful => 'Leidimas sėkmingas!';

  @override
  String get failedToAuthorize => 'Nepavyko autorizuoti. Bandykite dar kartą.';

  @override
  String get authorizationRevoked => 'Leidimas atšauktas.';

  @override
  String get recordingsDeleted => 'Įrašai ištrinti.';

  @override
  String get failedToRevoke => 'Nepavyko atšaukti leidimo. Bandykite dar kartą.';

  @override
  String get permissionRevokedTitle => 'Leidimas atšauktas';

  @override
  String get permissionRevokedMessage => 'Ar norite, kad ištrintume visus jūsų esamus įrašus?';

  @override
  String get yes => 'Taip';

  @override
  String get editName => 'Redaguoti vardą';

  @override
  String get howShouldOmiCallYou => 'Kaip Omi turėtų jus vadinti?';

  @override
  String get enterYourName => 'Įveskite savo vardą';

  @override
  String get nameCannotBeEmpty => 'Vardas negali būti tuščias';

  @override
  String get nameUpdatedSuccessfully => 'Vardas sėkmingai atnaujintas!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Skaityti pasirinktus kalendorius. Naujiems įvykiams naudojamas $calendar.';
  }

  @override
  String get calendarSettings => 'Kalendoriaus nustatymai';

  @override
  String get calendarProviders => 'Kalendoriaus teikėjai';

  @override
  String get macOsCalendar => 'macOS kalendorius';

  @override
  String get connectMacOsCalendar => 'Prijunkite savo vietinį macOS kalendorių';

  @override
  String get googleCalendar => 'Google kalendorius';

  @override
  String get syncGoogleAccount => 'Sinchronizuoti su savo Google paskyra';

  @override
  String get showMeetingsMenuBar => 'Rodyti būsimus susitikimus meniu juostoje';

  @override
  String get showMeetingsMenuBarDesc => 'Rodyti kitą susitikimą ir laiką iki jo pradžios macOS meniu juostoje';

  @override
  String get showEventsNoParticipants => 'Rodyti renginius be dalyvių';

  @override
  String get showEventsNoParticipantsDesc => 'Kai įjungta, „Coming Up\" rodo renginius be dalyvių ar vaizdo nuorodos.';

  @override
  String get yourMeetings => 'Jūsų susitikimai';

  @override
  String get refresh => 'Atnaujinti';

  @override
  String get noUpcomingMeetings => 'Nėra artėjančių susitikimų';

  @override
  String get checkingNextDays => 'Tikrinama ateinančių 30 dienų';

  @override
  String get tomorrow => 'Rytoj';

  @override
  String get googleCalendarComingSoon => 'Google kalendoriaus integracija greitai!';

  @override
  String connectedAsUser(String userId) {
    return 'Prisijungta kaip vartotojas: $userId';
  }

  @override
  String get defaultWorkspace => 'Numatytoji darbo sritis';

  @override
  String get tasksCreatedInWorkspace => 'Užduotys bus sukurtos šioje darbo srityje';

  @override
  String get defaultProjectOptional => 'Numatytasis projektas (nebūtinas)';

  @override
  String get leaveUnselectedTasks => 'Palikite nepasirinkus, kad sukurtumėte užduotis be projekto';

  @override
  String get noProjectsInWorkspace => 'Šioje darbo srityje nerasta projektų';

  @override
  String get conversationTimeoutDesc => 'Pasirinkite, kiek laiko laukti tylos prieš automatiškai baigiant pokalbį:';

  @override
  String get timeout2Minutes => '2 minutės';

  @override
  String get timeout2MinutesDesc => 'Baigti pokalbį po 2 minučių tylos';

  @override
  String get timeout5Minutes => '5 minutės';

  @override
  String get timeout5MinutesDesc => 'Baigti pokalbį po 5 minučių tylos';

  @override
  String get timeout10Minutes => '10 minučių';

  @override
  String get timeout10MinutesDesc => 'Baigti pokalbį po 10 minučių tylos';

  @override
  String get timeout30Minutes => '30 minučių';

  @override
  String get timeout30MinutesDesc => 'Baigti pokalbį po 30 minučių tylos';

  @override
  String get timeout4Hours => '4 valandos';

  @override
  String get timeout4HoursDesc => 'Baigti pokalbį po 4 valandų tylos';

  @override
  String get conversationEndAfterHours => 'Pokalbiai dabar bus baigiami po 4 valandų tylos';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Pokalbiai dabar bus baigiami po $minutes minutės(-ių) tylos';
  }

  @override
  String get tellUsPrimaryLanguage => 'Pasakykite mums savo pagrindinę kalbą';

  @override
  String get languageForTranscription => 'Omi naudoja šią kalbą transkribavimui, santraukoms ir prisiminimams.';

  @override
  String get singleLanguageModeInfo =>
      'Įjungtas vienos kalbos režimas. Vertimas išjungtas, kad būtų didesnis tikslumas.';

  @override
  String get searchLanguageHint => 'Ieškoti kalbos pagal pavadinimą ar kodą';

  @override
  String get noLanguagesFound => 'Kalbų nerasta';

  @override
  String get skip => 'Praleisti';

  @override
  String languageSetTo(String language) {
    return 'Kalba nustatyta į $language';
  }

  @override
  String get failedToSetLanguage => 'Nepavyko nustatyti kalbos';

  @override
  String appSettings(String appName) {
    return '$appName nustatymai';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Atjungti nuo $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Bus pašalinta jūsų $appName autentifikacija. Jums reikės vėl prisijungti, kad ją naudotumėte.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Prisijungta prie $appName';
  }

  @override
  String get account => 'Paskyra';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Jūsų užduotys bus sinchronizuotos su jūsų $appName paskyra';
  }

  @override
  String get defaultSpace => 'Numatytoji erdvė';

  @override
  String get selectSpaceInWorkspace => 'Pasirinkite erdvę savo darbo srityje';

  @override
  String get noSpacesInWorkspace => 'Šioje darbo srityje nerasta erdvių';

  @override
  String get defaultList => 'Numatytasis sąrašas';

  @override
  String get tasksAddedToList => 'Užduotys bus pridėtos į šį sąrašą';

  @override
  String get noListsInSpace => 'Šioje erdvėje nerasta sąrašų';

  @override
  String failedToLoadRepos(String error) {
    return 'Nepavyko įkelti saugyklų: $error';
  }

  @override
  String get defaultRepoSaved => 'Numatytoji saugykla išsaugota';

  @override
  String get failedToSaveDefaultRepo => 'Nepavyko išsaugoti numatytosios saugyklos';

  @override
  String get defaultRepository => 'Numatytoji saugykla';

  @override
  String get selectDefaultRepoDesc =>
      'Pasirinkite numatytąją saugyklą problemų kūrimui. Kurdami problemas galite nurodyti kitą saugyklą.';

  @override
  String get noReposFound => 'Saugyklų nerasta';

  @override
  String get private => 'Privati';

  @override
  String updatedDate(String date) {
    return 'Atnaujinta $date';
  }

  @override
  String get yesterday => 'Vakar';

  @override
  String daysAgo(int count) {
    return 'prieš $count d.';
  }

  @override
  String get oneWeekAgo => 'prieš 1 savaitę';

  @override
  String weeksAgo(int count) {
    return 'prieš $count sav.';
  }

  @override
  String get oneMonthAgo => 'prieš 1 mėnesį';

  @override
  String monthsAgo(int count) {
    return 'prieš $count mėn.';
  }

  @override
  String get issuesCreatedInRepo => 'Problemos bus sukurtos jūsų numatytojoje saugykloje';

  @override
  String get taskIntegrations => 'Užduočių integracijos';

  @override
  String get configureSettings => 'Konfigūruoti nustatymus';

  @override
  String get completeAuthBrowser => 'Užbaikite autentifikaciją naršyklėje. Baigę grįžkite į programą.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Nepavyko pradėti $appName autentifikacijos';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Prisijungti prie $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Jums reikės autorizuoti Omi kurti užduotis jūsų $appName paskyroje. Bus atidaryta naršyklė autentifikacijai.';
  }

  @override
  String get continueButton => 'Tęsti';

  @override
  String appIntegration(String appName) {
    return '$appName integracija';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName dar nepalaikoma.';
  }

  @override
  String get gotIt => 'Supratau';

  @override
  String get tasksExportedOneApp => 'Užduotys gali būti eksportuojamos į vieną programėlę vienu metu.';

  @override
  String get completeYourUpgrade => 'Užbaikite savo atnaujinimą';

  @override
  String get importConfiguration => 'Importuoti konfigūraciją';

  @override
  String get exportConfiguration => 'Eksportuoti konfigūraciją';

  @override
  String get bringYourOwn => 'Naudokite savo';

  @override
  String get payYourSttProvider => 'Omi yra nemokama. Už transkribavimą mokate tiesiogiai savo teikėjui.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Reikalingas pagrindinis kompiuteris';

  @override
  String get validPortRequired => 'Reikalingas tinkamas prievadas';

  @override
  String get validWebsocketUrlRequired => 'Reikalingas tinkamas WebSocket URL (wss://)';

  @override
  String get apiUrlRequired => 'Reikalingas API URL';

  @override
  String get apiKeyRequired => 'Reikalingas API raktas';

  @override
  String get invalidJsonConfig => 'Netinkama JSON konfigūracija';

  @override
  String errorSaving(String error) {
    return 'Klaida išsaugant: $error';
  }

  @override
  String get configCopiedToClipboard => 'Konfigūracija nukopijuota į iškarpinę';

  @override
  String get pasteJsonConfig => 'Įklijuokite savo JSON konfigūraciją žemiau:';

  @override
  String get addApiKeyAfterImport => 'Importavę turėsite pridėti savo API raktą';

  @override
  String get paste => 'Įklijuoti';

  @override
  String get import => 'Importuoti';

  @override
  String get invalidProviderInConfig => 'Netinkamas teikėjas konfigūracijoje';

  @override
  String importedConfig(String providerName) {
    return 'Importuota $providerName konfigūracija';
  }

  @override
  String invalidJson(String error) {
    return 'Netinkamas JSON: $error';
  }

  @override
  String get provider => 'Teikėjas';

  @override
  String get live => 'Tiesioginis';

  @override
  String get onDevice => 'Įrenginyje';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'Įveskite savo STT HTTP galinį tašką';

  @override
  String get websocketUrl => 'WebSocket URL';

  @override
  String get enterLiveSttWebsocket => 'Įveskite savo tiesioginį STT WebSocket galinį tašką';

  @override
  String get apiKey => 'API raktas';

  @override
  String get enterApiKey => 'Įveskite savo API raktą';

  @override
  String get storedLocallyNeverShared =>
      'API raktas saugomas šiame telefone ir siunčiamas jūsų transkribavimo paslaugos teikėjui.';

  @override
  String get host => 'Pagrindinis kompiuteris';

  @override
  String get port => 'Prievadas';

  @override
  String get advanced => 'Išplėstiniai';

  @override
  String get configuration => 'Konfigūracija';

  @override
  String get requestConfiguration => 'Užklausos konfigūracija';

  @override
  String get responseSchema => 'Atsakymo schema';

  @override
  String get modified => 'Pakeista';

  @override
  String get resetRequestConfig => 'Atkurti užklausos konfigūraciją į numatytąją';

  @override
  String get logs => 'Žurnalai';

  @override
  String get logsCopied => 'Žurnalai nukopijuoti';

  @override
  String get noLogsYet =>
      'Kol kas žurnalų nėra. Įrašykite ką nors, kad matytumėte užklausas jūsų transkribavimo teikėjui.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device įrašo formatu, kurio šis teikėjas negali nuskaityti ($reason), todėl bus naudojama Omi transkribavimas.';
  }

  @override
  String get omiTranscription => 'Omi transkripcija';

  @override
  String get instantSpeakerLabels => 'Akimirksniu kalbėtojų etiketės';

  @override
  String get languageTranslation => '100+ kalbų vertimas';

  @override
  String get autoLanguageDetection => 'Automatinis kalbos aptikimas';

  @override
  String get saveChanges => 'Išsaugoti pakeitimus';

  @override
  String get resetToDefault => 'Atstatyti į numatytąją';

  @override
  String get viewTemplate => 'Peržiūrėti šabloną';

  @override
  String get trySomethingLike => 'Pabandykite kažką panašaus…';

  @override
  String get tryIt => 'Išbandykite';

  @override
  String get creatingPlan => 'Kuriamas planas';

  @override
  String get developingLogic => 'Kuriama logika';

  @override
  String get designingApp => 'Projektuojama programėlė';

  @override
  String get generatingIconStep => 'Generuojama piktograma';

  @override
  String get finalTouches => 'Paskutiniai patobulinimai';

  @override
  String get processing => 'Apdorojama';

  @override
  String get features => 'Funkcijos';

  @override
  String get creatingYourApp => 'Kuriama jūsų programėlė…';

  @override
  String get generatingIcon => 'Generuojama piktograma…';

  @override
  String get whatShouldWeMake => 'Ką turėtume sukurti?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Aprašymas';

  @override
  String get publicLabel => 'Vieša';

  @override
  String get privateLabel => 'Privati';

  @override
  String get free => 'Nemokai';

  @override
  String get perMonth => '/ Mėnesį';

  @override
  String get tailoredConversationSummaries => 'Pritaikytos pokalbių santraukos';

  @override
  String get customChatbotPersonality => 'Pasirinktinė pokalbių roboto asmenybė';

  @override
  String get makePublic => 'Padaryti viešą';

  @override
  String get anyoneCanDiscover => 'Bet kas gali rasti jūsų programėlę';

  @override
  String get onlyYouCanUse => 'Tik jūs galite naudoti šią programėlę';

  @override
  String get paidApp => 'Mokama programėlė';

  @override
  String get usersPayToUse => 'Vartotojai moka, kad naudotų jūsų programėlę';

  @override
  String get freeForEveryone => 'Nemokamai visiems';

  @override
  String get perMonthLabel => '/ mėnesį';

  @override
  String get creating => 'Kuriama…';

  @override
  String get createApp => 'Sukurti programą';

  @override
  String get searchingForDevices => 'Ieškoma įrenginių';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'įrenginiai',
      one: 'įrenginys',
    );
    return '$count $_temp0 netoliese';
  }

  @override
  String get pairingSuccessful => 'Ryšys užmegztas!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Klaida jungiantis prie Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Daugiau nerodyti';

  @override
  String get iUnderstand => 'Suprantu';

  @override
  String get enableBluetooth => 'Įjungti Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi reikia Bluetooth, kad prisijungtų prie jūsų nešiojamo įrenginio. Įjunkite Bluetooth ir bandykite dar kartą.';

  @override
  String get contactSupport => 'Susisiekti su palaikymu?';

  @override
  String get connectLater => 'Prijungti vėliau';

  @override
  String get grantPermissions => 'Suteikti leidimus';

  @override
  String get backgroundActivity => 'Foninė veikla';

  @override
  String get backgroundActivityDesc =>
      'Omi gali toliau įrašinėti, kai ekranas išjungtas arba naudojate kitą programėlę.';

  @override
  String get locationAccess => 'Vietos prieiga';

  @override
  String get locationAccessDesc => 'Kad Omi galėtų pažymėti, kur vyko jūsų pokalbiai.';

  @override
  String get notifications => 'Pranešimai';

  @override
  String get notificationsDesc =>
      'Kad Omi galėtų siųsti pokalbių santraukas, užduočių priminimus ir programėlių atsakymus.';

  @override
  String get locationServiceDisabled => 'Vietos tarnyba išjungta';

  @override
  String get locationServiceDisabledDesc => 'Šiame įrenginyje vietos paslaugos išjungtos. Įjunkite jas nustatymuose.';

  @override
  String get backgroundLocationDenied => 'Foninės vietos prieiga atmesta';

  @override
  String get backgroundLocationDeniedDesc =>
      'Eikite į įrenginio nustatymus ir nustatykite vietos leidimą į „Visada leisti\"';

  @override
  String get lovingOmi => 'Patinka Omi?';

  @override
  String get maybeLater => 'Gal vėliau';

  @override
  String get speechProfileIntro => 'Omi turi išmokti jūsų tikslus ir balsą. Vėliau galėsite tai pakeisti.';

  @override
  String get getStarted => 'Pradėti';

  @override
  String get allDone => 'Viskas atlikta!';

  @override
  String get skipThisQuestion => 'Praleisti šį klausimą';

  @override
  String get skipForNow => 'Praleisti kol kas';

  @override
  String get connectionError => 'Ryšio klaida';

  @override
  String get connectionErrorDesc =>
      'Nepavyko prisijungti prie serverio. Patikrinkite interneto ryšį ir bandykite dar kartą.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Aptiktas netinkamas įrašas';

  @override
  String get multipleSpeakersDesc =>
      'Atrodo, kad įraše yra keli kalbėtojai. Įsitikinkite, kad esate tylioje vietoje, ir bandykite dar kartą.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Neaptikta pakankamai kalbos. Kalbėkite daugiau ir bandykite dar kartą.';

  @override
  String get invalidRecordingDesc => 'Įsitikinkite, kad kalbate bent 5 sekundes ir ne ilgiau nei 90.';

  @override
  String get areYouThere => 'Ar jūs čia?';

  @override
  String get noSpeechDesc =>
      'Nepavyko aptikti jokios kalbos. Įsitikinkite, kad kalbate bent 10 sekundžių ir ne ilgiau nei 3 minutes.';

  @override
  String get connectionLost => 'Ryšys prarastas';

  @override
  String get connectionLostDesc => 'Ryšys buvo nutrauktas. Patikrinkite interneto ryšį ir bandykite dar kartą.';

  @override
  String get tryAgain => 'Bandyti dar kartą';

  @override
  String get connectOmiOmiGlass => 'Prijungti Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Tęsti be įrenginio';

  @override
  String get permissionsRequired => 'Reikalingi leidimai';

  @override
  String get permissionsRequiredDesc =>
      'Šiai programai reikia Bluetooth ir vietos leidimų, kad tinkamai veiktų. Įjunkite juos nustatymuose.';

  @override
  String get openSettings => 'Atidaryti nustatymus';

  @override
  String get whatsYourName => 'Koks tavo vardas?';

  @override
  String get speakTranscribeSummarize => 'Jūs kalbate. Omi rašo pastabas.';

  @override
  String get signInWithApple => 'Prisijungti su Apple';

  @override
  String get signInWithGoogle => 'Prisijungti su Google';

  @override
  String get byContinuingAgree => 'Tęsdami sutinkate su mūsų ';

  @override
  String get termsOfUse => 'Naudojimo sąlygomis';

  @override
  String get omiYourAiCompanion => 'Omi – jūsų DI palydovas';

  @override
  String get captureEveryMoment => 'Omi įrašo jūsų pokalbius ir už jus parašo\nsantrauką ir darbus.';

  @override
  String get appleWatchSetup => 'Apple Watch sąranka';

  @override
  String get permissionRequestedExclaim => 'Grįžkite prie savo Apple Watch';

  @override
  String get microphonePermission => 'Leiskite Omi girdėti jus';

  @override
  String get permissionGrantedNow => 'Atidarykite Omi savo Apple Watch, tada čia palieskite „Tęsti“.';

  @override
  String get needMicrophonePermission =>
      'Omi reikia mikrofono prieigos, kad galėtų įrašinėti pokalbius. Palieskite „Tęsti“, tada savo iPhone pasirinkite, ar leisti prieigą. Jei Omi užsidaro laikrodyje, atidarykite jį dar kartą.';

  @override
  String get grantPermissionButton => 'Tęsti';

  @override
  String get needHelp => 'Reikia pagalbos?';

  @override
  String get troubleshootingSteps =>
      'Įdiekite ir atidarykite Omi laikrodyje. Jei norite įrašinėti, leiskite mikrofono prieigą. Jei programėlė užsidaro, atidarykite ją dar kartą. Tada savo iPhone palieskite „Tęsti“.';

  @override
  String get recordingStartedSuccessfully => 'Įrašymas pradėtas sėkmingai!';

  @override
  String get permissionNotGrantedYet =>
      'Omi vis dar reikia mikrofono prieigos. Patikrinkite nustatymus, tada vėl atidarykite Omi laikrodyje.';

  @override
  String get errorRequestingPermission => 'Nepavyko paprašyti mikrofono prieigos. Bandykite dar kartą.';

  @override
  String get errorStartingRecording => 'Nepavyko patikrinti jūsų Apple Watch ryšio. Bandykite dar kartą.';

  @override
  String get selectPrimaryLanguage => 'Pasirinkite savo pagrindinę kalbą';

  @override
  String get languageBenefits => 'Omi užrašys, ką sakote, ir sukurs santraukas bei prisiminimus šia kalba.';

  @override
  String get whatsYourPrimaryLanguage => 'Kokia jūsų pagrindinė kalba?';

  @override
  String get selectYourLanguage => 'Pasirinkite savo kalbą';

  @override
  String get actionItemsTitle => 'Užduotys';

  @override
  String get actionItemsDescription =>
      'Bakstelėkite, kad redaguotumėte • Ilgai spauskite, kad pasirinktumėte • Braukite veiksmams';

  @override
  String get tabToDo => 'Atlikti';

  @override
  String get tabDone => 'Baigta';

  @override
  String get tabOld => 'Senos';

  @override
  String get emptyTodoMessage => '🎉 Viskas atnaujinta!\nNėra laukiančių užduočių';

  @override
  String get emptyDoneMessage => 'Kol kas nėra baigtų elementų';

  @override
  String get emptyOldMessage => '✅ Nėra senų užduočių';

  @override
  String get noItems => 'Nėra elementų';

  @override
  String get actionItemMarkedIncomplete => 'Užduotis pažymėta kaip nebaigta';

  @override
  String get actionItemCompleted => 'Užduotis baigta';

  @override
  String get deleteActionItemTitle => 'Ištrinti užduotį';

  @override
  String get deleteActionItemMessage => 'Ištrinti šią užduotį?';

  @override
  String get deleteSelectedItemsTitle => 'Ištrinti pasirinktus elementus';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Ištrinti $count pasirinktas užduotis$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Užduotis „$description\" ištrinta';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return 'Ištrinta $count užduotis(-ių)$s';
  }

  @override
  String get failedToDeleteItem => 'Nepavyko ištrinti užduoties';

  @override
  String get failedToDeleteItems => 'Nepavyko ištrinti elementų';

  @override
  String get failedToDeleteSomeItems => 'Nepavyko ištrinti kai kurių elementų';

  @override
  String get welcomeActionItemsTitle => 'Pasiruošę užduotims';

  @override
  String get welcomeActionItemsDescription =>
      'Jūsų DI automatiškai išgaus užduotis iš jūsų pokalbių. Jos atsiras čia, kai bus sukurtos.';

  @override
  String get autoExtractionFeature => 'Automatiškai išgauta iš pokalbių';

  @override
  String get editSwipeFeature => 'Bakstelėkite, kad redaguotumėte, braukite, kad baigtumėte ar ištrintumėte';

  @override
  String itemsSelected(int count) {
    return 'Pasirinkta: $count';
  }

  @override
  String get selectAll => 'Pasirinkti viską';

  @override
  String get deleteSelected => 'Ištrinti pasirinktus';

  @override
  String get searchMemories => 'Ieškoti prisiminimų';

  @override
  String get memoryDeleted => 'Prisiminimas ištrintas';

  @override
  String get memoryHistoryPartial => 'Dalis prisiminimų istorijos nepasiekiama. Rodoma iki šiol gauta istorija.';

  @override
  String get memoryHistory => 'Istorija';

  @override
  String get recordingWithYourPhone => 'Įrašoma telefonu';

  @override
  String get wrapUp => 'Užbaigti';

  @override
  String get recordingDiscarded => 'Įrašas atmestas';

  @override
  String get undo => 'Atšaukti';

  @override
  String get noMemoriesYet => 'Dar nėra prisiminimų';

  @override
  String get noAutoMemories => 'Kol kas nėra automatiškai išgautų prisiminimų';

  @override
  String get noManualMemories => 'Kol kas nėra rankinio prisiminimų';

  @override
  String get noMemoriesInCategories => 'Šiose kategorijose nėra prisiminimų';

  @override
  String get noMemoriesFound => 'Prisiminimų nerasta';

  @override
  String get addFirstMemory => 'Pridėti pirmąjį prisiminimą';

  @override
  String get clearMemoryTitle => 'Išvalyti Omi atmintį';

  @override
  String get clearMemoryMessage => 'Visi jūsų prisiminimai bus ištrinti. Šio veiksmo negalima atšaukti.';

  @override
  String get clearMemoryButton => 'Išvalyti atmintį';

  @override
  String get memoryClearedSuccess => 'Omi atmintis apie jus išvalyta';

  @override
  String get noMemoriesToDelete => 'Nėra atminimų trynimui';

  @override
  String get createMemoryTooltip => 'Sukurti naują prisiminimą';

  @override
  String get createActionItemTooltip => 'Sukurti naują užduotį';

  @override
  String get memoryManagement => 'Atminties valdymas';

  @override
  String get filterMemories => 'Filtruoti prisiminimus';

  @override
  String totalMemoriesCount(int count) {
    return 'Turite $count prisiminimų iš viso';
  }

  @override
  String get publicMemories => 'Vieši prisiminimai';

  @override
  String get privateMemories => 'Privatūs prisiminimai';

  @override
  String get makeAllPrivate => 'Padaryti visus prisiminimus privačius';

  @override
  String get makeAllPublic => 'Padaryti visus prisiminimus viešus';

  @override
  String get deleteAllMemories => 'Ištrinti visus atminimus';

  @override
  String get allMemoriesPrivateResult => 'Visi prisiminimai dabar privatūs';

  @override
  String get allMemoriesPublicResult => 'Visi prisiminimai dabar vieši';

  @override
  String get newMemory => '✨ Naujas atminimas';

  @override
  String get editMemory => '✏️ Redaguoti atminimą';

  @override
  String get pinAsBaseline => 'Prisegti kaip pagrindą';

  @override
  String get unpinAsBaseline => 'Atsegti nuo pagrindo';

  @override
  String get baselineMemory => 'Pagrindinė atmintis';

  @override
  String get memoryContentHint => 'Pirmenybę teikiu rytiniams susitikimams.';

  @override
  String get failedToSaveMemory => 'Nepavyko išsaugoti. Patikrinkite ryšį.';

  @override
  String get saveMemory => 'Išsaugoti prisiminimą';

  @override
  String get retry => 'Bandyti dar kartą';

  @override
  String get createActionItem => 'Sukurti užduotį';

  @override
  String get editActionItem => 'Redaguoti užduotį';

  @override
  String get actionItemDescriptionHint => 'Ką reikia padaryti?';

  @override
  String get actionItemDescriptionEmpty => 'Užduoties aprašymas negali būti tuščias.';

  @override
  String get actionItemUpdated => 'Užduotis atnaujinta';

  @override
  String get failedToUpdateActionItem => 'Nepavyko atnaujinti užduoties';

  @override
  String get actionItemCreated => 'Užduotis sukurta';

  @override
  String get failedToCreateActionItem => 'Nepavyko sukurti užduoties';

  @override
  String get dueDate => 'Terminas';

  @override
  String get time => 'Laikas';

  @override
  String get addDueDate => 'Pridėti terminą';

  @override
  String get pressDoneToSave => 'Paspauskite atlikta, kad išsaugotumėte';

  @override
  String get pressDoneToCreate => 'Paspauskite atlikta, kad sukurtumėte';

  @override
  String get filterAll => 'Viskas';

  @override
  String get filterSystem => 'Apie jus';

  @override
  String get filterInteresting => 'Įžvalgos';

  @override
  String get filterManual => 'Rankinis';

  @override
  String get completed => 'Užbaigta';

  @override
  String get markComplete => 'Pažymėti kaip užbaigtą';

  @override
  String get actionItemDeleted => 'Užduotis ištrinta';

  @override
  String get failedToDeleteActionItem => 'Nepavyko ištrinti užduoties';

  @override
  String get deleteActionItemConfirmTitle => 'Ištrinti užduotį';

  @override
  String get deleteActionItemConfirmMessage => 'Ištrinti šią užduotį?';

  @override
  String get appLanguage => 'Programėlės kalba';

  @override
  String get appInterfaceSectionTitle => 'Programos sąsaja';

  @override
  String get speechTranscriptionSectionTitle => 'Kalba ir transkribavimas';

  @override
  String get languageSettingsHelperText =>
      'Programėlės kalba keičia meniu ir mygtukus. Pagrindinė kalba lemia, kaip transkribuojami jūsų įrašai.';

  @override
  String get translationNotice => 'Vertimo pranešimas';

  @override
  String get translationNoticeMessage =>
      'Omi verčia pokalbius į jūsų pagrindinę kalbą. Atnaujinkite bet kada skiltyje Nustatymai → Profiliai.';

  @override
  String get pleaseCheckInternetConnection => 'Patikrinkite interneto ryšį ir bandykite dar kartą';

  @override
  String get pleaseSelectReason => 'Pasirinkite priežastį';

  @override
  String get tellUsMoreWhatWentWrong => 'Pasakykite mums daugiau apie tai, kas nutiko ne taip…';

  @override
  String get selectText => 'Pasirinkti tekstą';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Maksimaliai $count tikslų leidžiama';
  }

  @override
  String get conversationCannotBeMerged => 'Šis pokalbis negali būti sujungtas (užrakintas arba jau sujungiamas)';

  @override
  String get pleaseEnterFolderName => 'Įveskite aplanko pavadinimą';

  @override
  String get failedToCreateFolder => 'Nepavyko sukurti aplanko';

  @override
  String get failedToUpdateFolder => 'Nepavyko atnaujinti aplanko';

  @override
  String get folderName => 'Aplanko pavadinimas';

  @override
  String get descriptionOptional => 'Aprašymas (nebūtinas)';

  @override
  String get failedToDeleteFolder => 'Nepavyko ištrinti aplanko';

  @override
  String get editFolder => 'Redaguoti aplanką';

  @override
  String get deleteFolder => 'Ištrinti aplanką';

  @override
  String get transcriptCopiedToClipboard => 'Transkriptai nukopijuoti į iškarpinę';

  @override
  String get summaryCopiedToClipboard => 'Santrauka nukopijuota į iškarpinę';

  @override
  String get conversationUrlCouldNotBeShared => 'Pokalbio URL nepavyko bendrinti.';

  @override
  String get urlCopiedToClipboard => 'URL nukopijuotas į iškarpinę';

  @override
  String get exportTranscript => 'Eksportuoti transkriptą';

  @override
  String get exportSummary => 'Eksportuoti santrauką';

  @override
  String get exportButton => 'Eksportuoti';

  @override
  String get actionItemsCopiedToClipboard => 'Užduotys nukopijuotos į iškarpinę';

  @override
  String get summarize => 'Apibendrinti';

  @override
  String get generateSummary => 'Generuoti suvestinę';

  @override
  String get conversationNotFoundOrDeleted => 'Pokalbis nerastas arba buvo ištrintas';

  @override
  String get deleteMemory => 'Ištrinti atminimą';

  @override
  String get thisActionCannotBeUndone => 'Šio veiksmo negalima atšaukti.';

  @override
  String memoriesCount(int count) {
    return '$count atminčių';
  }

  @override
  String get noMemoriesInCategory => 'Šioje kategorijoje dar nėra atsiminimų';

  @override
  String get addYourFirstMemory => 'Pridėkite pirmąjį prisiminimą';

  @override
  String get firmwareDisconnectUsb => 'Atjunkite USB';

  @override
  String get firmwareUsbWarning => 'USB ryšys atnaujinimo metu gali sugadinti jūsų įrenginį.';

  @override
  String get firmwareBatteryRequirement => 'Baterija virš 30%';

  @override
  String get firmwareEnsureBattery => 'Įsitikinkite, kad jūsų įrenginyje yra 30% baterijos.';

  @override
  String get firmwareStableConnection => 'Stabilus ryšys';

  @override
  String get firmwareConnectWifi => 'Prisijunkite prie WiFi arba mobiliojo ryšio.';

  @override
  String failedToStartUpdate(String error) {
    return 'Nepavyko pradėti atnaujinimo: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Prieš atnaujinant įsitikinkite:';

  @override
  String get confirmed => 'Patvirtinta!';

  @override
  String get release => 'Paleisti';

  @override
  String get slideToUpdate => 'Slinkite norėdami atnaujinti';

  @override
  String copiedToClipboard(String title) {
    return '$title nukopijuota į iškarpinę';
  }

  @override
  String get batteryLevel => 'Baterijos lygis';

  @override
  String get charging => 'Kraunama';

  @override
  String get productUpdate => 'Produkto atnaujinimas';

  @override
  String get offline => 'Neprisijungęs';

  @override
  String get available => 'Prieinamas';

  @override
  String get unpairDeviceDialogTitle => 'Atjungti įrenginio susiejimą';

  @override
  String get unpairDeviceDialogMessage =>
      'Tai atjungs įrenginio susiejimą, kad jį būtų galima prijungti prie kito telefono. Turėsite eiti į Nustatymai > Bluetooth ir pamiršti įrenginį, kad užbaigtumėte procesą.';

  @override
  String get unpair => 'Atjungti susiejimą';

  @override
  String get unpairAndForgetDevice => 'Atjungti susiejimą ir pamiršti įrenginį';

  @override
  String get unknownDevice => 'Nežinomas';

  @override
  String get unknown => 'Nežinomas';

  @override
  String get productName => 'Produkto pavadinimas';

  @override
  String get serialNumber => 'Serijos numeris';

  @override
  String get connected => 'Prijungtas';

  @override
  String get privacyPolicyTitle => 'Privatumo politika';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label nukopijuota';
  }

  @override
  String get noApiKeysYet => 'Dar nėra API raktų. Sukurkite vieną integracijai su savo programa.';

  @override
  String get createKeyToGetStarted => 'Sukurkite raktą, kad pradėtumėte';

  @override
  String get setWhenConversationsAutoEnd => 'Kiek laiko Omi laukia tylos prieš baigdama pokalbį';

  @override
  String get importDataFromOtherSources => 'Importuoti duomenis iš kitų šaltinių';

  @override
  String get debugAndDiagnostics => 'Derinimas ir diagnostika';

  @override
  String get autoDeletesAfter3Days => 'Automatinis ištrynimas po 3 dienų';

  @override
  String get helpsDiagnoseIssues => 'Padeda diagnozuoti problemas';

  @override
  String get exportStartedMessage => 'Eksportavimas pradėtas. Tai gali užtrukti kelias sekundes…';

  @override
  String get exportConversationsToJson => 'Eksportuoti pokalbius į JSON failą';

  @override
  String get knowledgeGraphDeletedSuccess => 'Žinių grafikas sėkmingai ištrintas';

  @override
  String failedToDeleteGraph(String error) {
    return 'Nepavyko ištrinti grafiko: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Prijunkite AI asistentus prie savo duomenų';

  @override
  String get realTimeTranscript => 'Nuorašas realiuoju laiku';

  @override
  String get experimental => 'Eksperimentinis';

  @override
  String get transcriptionDiagnostics => 'Nuorašo diagnostika';

  @override
  String get detailedDiagnosticMessages => 'Išsamūs diagnostiniai pranešimai';

  @override
  String get followUpQuestions => 'Tolimesnės užklausos';

  @override
  String get suggestQuestionsAfterConversations => 'Siūlyti klausimus po pokalbių';

  @override
  String get goalTracker => 'Tikslų stebėjimas';

  @override
  String get trackPersonalGoalsOnHomepage => 'Sekite savo asmeninius tikslus pagrindiniame puslapyje';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Užduoties aprašymas negali būti tuščias';

  @override
  String get saved => 'Išsaugota';

  @override
  String get overdue => 'Pavėluota';

  @override
  String get failedToUpdateDueDate => 'Nepavyko atnaujinti termino';

  @override
  String get markIncomplete => 'Pažymėti kaip neužbaigtą';

  @override
  String get editDueDate => 'Redaguoti terminą';

  @override
  String get setDueDate => 'Nustatyti terminą';

  @override
  String get clearDueDate => 'Išvalyti terminą';

  @override
  String get failedToClearDueDate => 'Nepavyko išvalyti termino';

  @override
  String get mondayAbbr => 'Pr';

  @override
  String get tuesdayAbbr => 'An';

  @override
  String get wednesdayAbbr => 'Tr';

  @override
  String get thursdayAbbr => 'Kt';

  @override
  String get fridayAbbr => 'Pn';

  @override
  String get saturdayAbbr => 'Št';

  @override
  String get sundayAbbr => 'Sk';

  @override
  String get howDoesItWork => 'Kaip tai veikia?';

  @override
  String get sdCardSyncDescription =>
      'SD kortelės sinchronizavimas importuos jūsų atsiminimus iš SD kortelės į programą';

  @override
  String get checksForAudioFiles => 'Patikrina garso failus SD kortelėje';

  @override
  String get omiSyncsAudioFiles => 'Omi tada sinchronizuoja garso failus su serveriu';

  @override
  String get serverProcessesAudio => 'Serveris apdoroja garso failus ir sukuria atsiminimus';

  @override
  String get youreAllSet => 'Viskas paruošta!';

  @override
  String get startUsingOmi => 'Pradėti naudoti Omi';

  @override
  String get back => 'Atgal';

  @override
  String get keyboardShortcuts => 'Klaviatūros Spartieji Klavišai';

  @override
  String get toggleControlBar => 'Perjungti valdymo juostą';

  @override
  String get pressKeys => 'Paspauskite klavišus…';

  @override
  String get cmdRequired => '⌘ būtinas';

  @override
  String get invalidKey => 'Netinkamas klavišas';

  @override
  String get space => 'Tarpas';

  @override
  String get search => 'Ieškoti';

  @override
  String get searchPlaceholder => 'Ieškoti';

  @override
  String get untitledConversation => 'Pokalbis be pavadinimo';

  @override
  String countRemaining(String count) {
    return '$count liko';
  }

  @override
  String get addGoal => 'Pridėti tikslą';

  @override
  String get editGoal => 'Redaguoti tikslą';

  @override
  String get icon => 'Piktograma';

  @override
  String get goalTitle => 'Tikslo pavadinimas';

  @override
  String get current => 'Dabartinis';

  @override
  String get target => 'Tikslas';

  @override
  String get saveGoal => 'Išsaugoti';

  @override
  String get goals => 'Tikslai';

  @override
  String get tapToAddGoal => 'Bakstelėkite, kad pridėtumėte tikslą';

  @override
  String welcomeBack(String name) {
    return 'Sveiki sugrįžę, $name';
  }

  @override
  String get yourConversations => 'Jūsų pokalbiai';

  @override
  String get reviewAndManageConversations => 'Peržiūrėkite ir tvarkykite įrašytus pokalbius';

  @override
  String get useMobileAppToCapture => 'Naudokite mobilią programą garso įrašymui';

  @override
  String get showAll => 'Rodyti viską →';

  @override
  String get noTasksForToday =>
      'Šiandien nėra užduočių.\nPaprašykite Omi daugiau užduočių arba sukurkite rankiniu būdu.';

  @override
  String get dailyScore => 'DIENOS BALAS';

  @override
  String get searchResults => 'Paieškos rezultatai';

  @override
  String get actionItems => 'Užduotys';

  @override
  String get tasksToday => 'Šiandien';

  @override
  String get tasksTomorrow => 'Rytoj';

  @override
  String get tasksNoDeadline => 'Be termino';

  @override
  String get tasksLater => 'Vėliau';

  @override
  String get loadingTasks => 'Įkeliamos užduotys…';

  @override
  String get tasks => 'Užduotys';

  @override
  String get swipeTasksToIndent => 'Braukite užduotis, kad įtrauktumėte, vilkite tarp kategorijų';

  @override
  String get create => 'Kurti';

  @override
  String get noTasksYet => 'Dar nėra užduočių';

  @override
  String get tasksFromConversationsWillAppear =>
      'Užduotys iš jūsų pokalbių bus rodomos čia.\nSpustelėkite Kurti, kad pridėtumėte vieną rankiniu būdu.';

  @override
  String get monthJan => 'Saus';

  @override
  String get monthFeb => 'Vas';

  @override
  String get monthMar => 'Kov';

  @override
  String get monthApr => 'Bal';

  @override
  String get monthMay => 'Geg';

  @override
  String get monthJun => 'Birž';

  @override
  String get monthJul => 'Liep';

  @override
  String get monthAug => 'Rugp';

  @override
  String get monthSep => 'Rugs';

  @override
  String get monthOct => 'Spal';

  @override
  String get monthNov => 'Lapkr';

  @override
  String get monthDec => 'Gruod';

  @override
  String get timePM => 'PM';

  @override
  String get timeAM => 'AM';

  @override
  String get actionItemUpdatedSuccessfully => 'Užduotis sėkmingai atnaujinta';

  @override
  String get actionItemCreatedSuccessfully => 'Užduotis sėkmingai sukurta';

  @override
  String get actionItemDeletedSuccessfully => 'Užduotis sėkmingai ištrinta';

  @override
  String get deleteActionItem => 'Ištrinti užduotį';

  @override
  String get deleteActionItemConfirmation => 'Ištrinti šią užduotį? Šio veiksmo negalima atšaukti.';

  @override
  String get enterActionItemDescription => 'Įveskite užduoties aprašymą';

  @override
  String get markAsCompleted => 'Pažymėti kaip atliktą';

  @override
  String get setDueDateAndTime => 'Nustatyti terminą ir laiką';

  @override
  String get reloadingApps => 'Programų perkrovimas…';

  @override
  String get loadingApps => 'Programų įkėlimas…';

  @override
  String get browseInstallCreateApps => 'Naršykite, įdiekite ir kurkite programas';

  @override
  String get all => 'Visi';

  @override
  String get open => 'Atidaryti';

  @override
  String get install => 'Įdiegti';

  @override
  String get noAppsAvailable => 'Nėra prieinamų programų';

  @override
  String get unableToLoadApps => 'Nepavyko įkelti programų';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Pabandykite pakoreguoti paieškos terminus arba filtrus';

  @override
  String get checkBackLaterForNewApps => 'Užsukite vėliau dėl naujų programų';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Patikrinkite interneto ryšį ir bandykite dar kartą';

  @override
  String get createNewApp => 'Sukurti naują programėlę';

  @override
  String get buildSubmitCustomOmiApp => 'Sukurkite ir pateikite savo tinkintą Omi programėlę';

  @override
  String get submittingYourApp => 'Jūsų programėlė pateikiama…';

  @override
  String get preparingFormForYou => 'Ruošiama forma jums…';

  @override
  String get appDetails => 'Programėlės informacija';

  @override
  String get paymentDetails => 'Mokėjimo informacija';

  @override
  String get previewAndScreenshots => 'Peržiūra ir ekrano kopijos';

  @override
  String get appCapabilities => 'Programėlės galimybės';

  @override
  String get aiPrompts => 'DI nurodymai';

  @override
  String get chatPrompt => 'Pokalbio nurodymas';

  @override
  String get chatPromptPlaceholder =>
      'Jūs esate puiki programėlė, jūsų darbas – atsakyti į vartotojų užklausas ir padaryti, kad jie jaustųsi gerai…';

  @override
  String get conversationPrompt => 'Pokalbio raginimas';

  @override
  String get conversationPromptPlaceholder => 'Jūs esate puiki programėlė, gausite pokalbio transkripcą ir santrauką…';

  @override
  String get notificationScopes => 'Pranešimų sritys';

  @override
  String get appPrivacyAndTerms => 'Programėlės privatumas ir sąlygos';

  @override
  String get makeMyAppPublic => 'Padaryti mano programėlę viešą';

  @override
  String get submitAppTermsAgreement =>
      'Pateikdamas šią programėlę, sutinku su Omi AI paslaugų teikimo sąlygomis ir privatumo politika';

  @override
  String get submitApp => 'Pateikti programėlę';

  @override
  String get needHelpGettingStarted => 'Reikia pagalbos pradedant?';

  @override
  String get clickHereForAppBuildingGuides => 'Spustelėkite čia programėlių kūrimo vadovams ir dokumentacijai';

  @override
  String get submitAppQuestion => 'Pateikti programėlę?';

  @override
  String get submitAppPublicDescription =>
      'Jūsų programėlė bus peržiūrėta ir padaryta vieša. Galite pradėti ją naudoti iš karto, net peržiūros metu!';

  @override
  String get submitAppPrivateDescription =>
      'Jūsų programėlė bus peržiūrėta ir padaryta prieinama jums privačiai. Galite pradėti ją naudoti iš karto, net peržiūros metu!';

  @override
  String get startEarning => 'Pradėkite uždirbti! 💰';

  @override
  String get connectStripeOrPayPal => 'Prijunkite Stripe arba PayPal, kad gautumėte mokėjimus už savo programėlę.';

  @override
  String get connectNow => 'Prijungti dabar';

  @override
  String get installsCount => 'Diegimai';

  @override
  String get uninstallApp => 'Pašalinti programą';

  @override
  String get subscribe => 'Prenumeruoti';

  @override
  String get dataAccessNotice => 'Duomenų prieigos pranešimas';

  @override
  String get dataAccessWarning =>
      'Ši programa turės prieigą prie jūsų duomenų. Omi AI neatsako už tai, kaip ši programa naudoja, modifikuoja ar ištrina jūsų duomenis';

  @override
  String get installApp => 'Įdiegti programą';

  @override
  String get betaTesterNotice => 'Esate šios programos beta testuotojas. Ji dar nėra vieša. Ji taps vieša patvirtinus.';

  @override
  String get appUnderReviewOwner => 'Jūsų programa peržiūrima ir matoma tik jums. Ji taps vieša patvirtinus.';

  @override
  String get appRejectedNotice =>
      'Jūsų programa buvo atmesta. Atnaujinkite programos informaciją ir pateikite ją iš naujo peržiūrai.';

  @override
  String get setupSteps => 'Sąrankos veiksmai';

  @override
  String get setupInstructions => 'Sąrankos instrukcijos';

  @override
  String get integrationInstructions => 'Integracijos instrukcijos';

  @override
  String get preview => 'Peržiūra';

  @override
  String get aboutTheApp => 'Apie programą';

  @override
  String get chatPersonality => 'Pokalbio asmenybė';

  @override
  String get ratingsAndReviews => 'Įvertinimai ir atsiliepimai';

  @override
  String get noRatings => 'nėra įvertinimų';

  @override
  String ratingsCount(String count) {
    return '$count+ įvertinimų';
  }

  @override
  String get errorActivatingApp => 'Klaida aktyvinant programą';

  @override
  String get integrationSetupRequired => 'Jei tai integracijos programa, įsitikinkite, kad sąranka užbaigta.';

  @override
  String get installed => 'Įdiegta';

  @override
  String get appIdLabel => 'Programos ID';

  @override
  String get appNameLabel => 'Programos pavadinimas';

  @override
  String get appNamePlaceholder => 'Mano nuostabi programa';

  @override
  String get pleaseEnterAppName => 'Įveskite programos pavadinimą';

  @override
  String get categoryLabel => 'Kategorija';

  @override
  String get selectCategory => 'Pasirinkite kategoriją';

  @override
  String get descriptionLabel => 'Aprašymas';

  @override
  String get appDescriptionPlaceholder =>
      'Mano nuostabi programa yra puiki programa, kuri daro nuostabius dalykus. Tai geriausia programa!';

  @override
  String get pleaseProvideValidDescription => 'Pateikite tinkamą aprašymą';

  @override
  String get appPricingLabel => 'Programos kainodara';

  @override
  String get noneSelected => 'Nepasirinkta';

  @override
  String get appIdCopiedToClipboard => 'Programos ID nukopijuotas į iškarpinę';

  @override
  String get appCategoryModalTitle => 'Programos kategorija';

  @override
  String get pricingFree => 'Nemokama';

  @override
  String get pricingPaid => 'Mokama';

  @override
  String get loadingCapabilities => 'Įkeliamos galimybės…';

  @override
  String get filterInstalled => 'Įdiegta';

  @override
  String get filterMyApps => 'Mano programos';

  @override
  String get clearSelection => 'Išvalyti pasirinkimą';

  @override
  String get filterCategory => 'Kategorija';

  @override
  String get rating4PlusStars => '4+ žvaigždutės';

  @override
  String get rating3PlusStars => '3+ žvaigždutės';

  @override
  String get rating2PlusStars => '2+ žvaigždutės';

  @override
  String get rating1PlusStars => '1+ žvaigždutė';

  @override
  String get filterRating => 'Įvertinimas';

  @override
  String get filterCapabilities => 'Galimybės';

  @override
  String get noNotificationScopesAvailable => 'Pranešimų sritys nepasiekiamos';

  @override
  String get popularApps => 'Populiarios programos';

  @override
  String get pleaseProvidePrompt => 'Pateikite raginimą';

  @override
  String chatWithAppName(String appName) {
    return 'Pokalbis su $appName';
  }

  @override
  String get defaultAiAssistant => 'Numatytasis AI asistentas';

  @override
  String get readyToChat => '✨ Pasiruošęs pokalbiui!';

  @override
  String get connectionNeeded => '🌐 Reikalingas ryšys';

  @override
  String get checkInternetConnection => 'Patikrinkite interneto ryšį';

  @override
  String get wasThisHelpful => 'Ar tai buvo naudinga?';

  @override
  String get thankYouForFeedback => 'Dėkojame už atsiliepimą!';

  @override
  String get maxFilesUploadError => 'Vienu metu galite įkelti tik 4 failus';

  @override
  String get attachedFiles => '📎 Pridėti failai';

  @override
  String get takePhoto => 'Fotografuoti';

  @override
  String get captureWithCamera => 'Užfiksuoti kamera';

  @override
  String get selectImages => 'Pasirinkti paveikslėlius';

  @override
  String get chooseFromGallery => 'Pasirinkti iš galerijos';

  @override
  String get selectFile => 'Pasirinkti failą';

  @override
  String get chooseAnyFileType => 'Pasirinkti bet kokį failo tipą';

  @override
  String get cannotReportOwnMessages => 'Negalite pranešti apie savo žinutes';

  @override
  String get messageReportedSuccessfully => '✅ Pranešimas sėkmingai praneštas';

  @override
  String get confirmReportMessage => 'Pranešti apie šią žinutę?';

  @override
  String get selectChatAssistant => 'Pasirinkti pokalbio asistentą';

  @override
  String get enableMoreApps => 'Įjungti daugiau programėlių';

  @override
  String get chatCleared => 'Pokalbis išvalytas';

  @override
  String get clearChatTitle => 'Išvalyti pokalbį?';

  @override
  String get confirmClearChat => 'Išvalyti šį pokalbį? Šio veiksmo negalima atšaukti.';

  @override
  String get copy => 'Kopijuoti';

  @override
  String get share => 'Dalintis';

  @override
  String get report => 'Pranešti';

  @override
  String get microphonePermissionRequired => 'Norint įrašyti balsą, reikalingas mikrofono leidimas.';

  @override
  String get microphonePermissionDenied =>
      'Mikrofono leidimas atmestas. Suteikite leidimą Sistemos nustatymai > Privatumas ir sauga > Mikrofonas.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Nepavyko patikrinti mikrofono leidimo: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Nepavyko transkribuoti garso';

  @override
  String get transcribing => 'Transkribuojama…';

  @override
  String get discardedConversation => 'Atmestas pokalbis';

  @override
  String get at => 'ties';

  @override
  String get from => 'nuo';

  @override
  String get copied => 'Nukopijuota';

  @override
  String get copyLink => 'Kopijuoti nuorodą';

  @override
  String get hideTranscript => 'Slėpti transkripciją';

  @override
  String get viewTranscript => 'Rodyti transkripciją';

  @override
  String get conversationDetails => 'Pokalbio išsami informacija';

  @override
  String get transcript => 'Transkripcija';

  @override
  String segmentsCount(int count) {
    return '$count segmentai';
  }

  @override
  String get noTranscriptAvailable => 'Nėra transkriptų';

  @override
  String get noTranscriptMessage => 'Šis pokalbis neturi transkripcijos.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'Pokalbio URL negalima sugeneruoti.';

  @override
  String get failedToGenerateConversationLink => 'Nepavyko sugeneruoti pokalbio nuorodos';

  @override
  String get failedToGenerateShareLink => 'Nepavyko sugeneruoti bendrinimo nuorodos';

  @override
  String get reloadingConversations => 'Pokalbių perkrovimas…';

  @override
  String get user => 'Vartotojas';

  @override
  String get starred => 'Pažymėta žvaigždute';

  @override
  String get date => 'Data';

  @override
  String get noResultsFound => 'Rezultatų nerasta';

  @override
  String get tryAdjustingSearchTerms => 'Pabandykite koreguoti paieškos terminus';

  @override
  String get starConversationsToFindQuickly => 'Pažymėkite pokalbius žvaigždute, kad greitai rastumėte juos čia';

  @override
  String noConversationsOnDate(String date) {
    return 'Nėra pokalbių $date';
  }

  @override
  String get trySelectingDifferentDate => 'Pabandykite pasirinkti kitą datą';

  @override
  String get conversations => 'Pokalbiai';

  @override
  String get chat => 'Pokalbis';

  @override
  String get actions => 'Veiksmai';

  @override
  String get syncAvailable => 'Sinchronizacija prieinama';

  @override
  String get referAFriend => 'Rekomenduoti draugui';

  @override
  String get help => 'Pagalba';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Atnaujinti į Omi Pro';

  @override
  String get getOmiDevice => 'Gauti Omi įrenginį';

  @override
  String get loadingMemories => 'Įkeliami prisiminimai…';

  @override
  String get allMemories => 'Visi prisiminimai';

  @override
  String get aboutYou => 'Apie jus';

  @override
  String get manual => 'Rankinis';

  @override
  String get loadingYourMemories => 'Įkeliami jūsų prisiminimai…';

  @override
  String get createYourFirstMemory => 'Sukurkite pirmąjį prisiminimą, kad pradėtumėte';

  @override
  String get tryAdjustingFilter => 'Pabandykite koreguoti paiešką arba filtrą';

  @override
  String get whatWouldYouLikeToRemember => 'Ką norėtumėte prisiminti?';

  @override
  String get category => 'Kategorija';

  @override
  String get public => 'Vieša';

  @override
  String get transcriptEditLimitReached =>
      'Pasiektas šios transkripcijos redagavimų limitas. Jūsų pakeitimas neišsaugotas.';

  @override
  String get failedToSaveCheckConnection => 'Nepavyko išsaugoti. Patikrinkite savo ryšį.';

  @override
  String get createMemory => 'Sukurti atminimą';

  @override
  String get deleteMemoryConfirmation => 'Ištrinti šį prisiminimą? Šio veiksmo negalima atšaukti.';

  @override
  String get makePrivate => 'Padaryti privačią';

  @override
  String get total => 'Iš viso';

  @override
  String get makeAllMemoriesPrivate => 'Padaryti visus atminimus privačius';

  @override
  String get makeAllMemoriesPublic => 'Padaryti visus atminimus viešus';

  @override
  String get permanentlyRemoveAllMemories => 'Visam laikui pašalinti visus atminimus iš Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Visi atminimai dabar privatūs';

  @override
  String get allMemoriesAreNowPublic => 'Visi atminimai dabar vieši';

  @override
  String get clearOmisMemory => 'Išvalyti Omi atmintį';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Visi prisiminimai ($count) bus ištrinti. Šio veiksmo negalima atšaukti.';
  }

  @override
  String get omisMemoryCleared => 'Omi atmintis apie jus buvo išvalyta';

  @override
  String get welcomeToOmi => 'Sveiki atvykę į Omi';

  @override
  String get continueWithApple => 'Tęsti su Apple';

  @override
  String get continueWithGoogle => 'Tęsti su Google';

  @override
  String get byContinuingYouAgree => 'Tęsdami sutinkate su mūsų ';

  @override
  String get termsOfService => 'Paslaugų sąlygomis';

  @override
  String get and => ' ir ';

  @override
  String get dataAndPrivacy => 'Duomenys ir privatumas';

  @override
  String get secureAuthViaAppleId => 'Saugus autentifikavimas per Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Saugus autentifikavimas per Google paskyrą';

  @override
  String get whatWeCollect => 'Ką renkame';

  @override
  String get dataCollectionMessage =>
      'Tęsdami, jūsų pokalbiai, įrašai ir asmeninė informacija bus saugiai saugomi mūsų serveriuose, kad galėtume teikti AI valdomą įžvalgą ir įgalinti visas programos funkcijas.';

  @override
  String get dataProtection => 'Duomenų apsauga';

  @override
  String get yourDataIsProtected => 'Jūsų duomenys yra saugomi ir valdomi pagal mūsų ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Pasirinkite pagrindinę kalbą';

  @override
  String get chooseYourLanguage => 'Pasirinkite kalbą';

  @override
  String get searchLanguages => 'Ieškoti kalbų';

  @override
  String get selectALanguage => 'Pasirinkite kalbą';

  @override
  String get tryDifferentSearchTerm => 'Pabandykite kitą paieškos terminą';

  @override
  String get pleaseEnterYourName => 'Įveskite savo vardą';

  @override
  String get nameMustBeAtLeast2Characters => 'Vardas turi būti bent 2 simbolių';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Pasakykite mums, kaip norėtumėte būti kreipiamasi. Tai padeda personalizuoti jūsų Omi patirtį.';

  @override
  String charactersCount(int count) {
    return '$count simboliai';
  }

  @override
  String get microphoneAccess => 'Mikrofono prieiga';

  @override
  String get recordAudioConversations => 'Įrašyti garso pokalbius';

  @override
  String get screenRecording => 'Ekrano įrašymas';

  @override
  String get captureSystemAudioFromMeetings => 'Užfiksuoti sistemos garsą iš susitikimų';

  @override
  String get screenRecordingDescription =>
      'Omi reikia ekrano įrašymo leidimo, kad užfiksuotų sistemos garsą iš jūsų naršyklėje vykstančių susitikimų.';

  @override
  String get accessibility => 'Prieinamumas';

  @override
  String get detectBrowserBasedMeetings => 'Aptikti naršyklėje vykstančius susitikimus';

  @override
  String get accessibilityDescription =>
      'Omi reikia prieinamumo leidimo, kad aptiktų, kada prisijungiate prie Zoom, Meet ar Teams susitikimų naršyklėje.';

  @override
  String get pleaseWait => 'Prašome palaukti…';

  @override
  String get joinTheCommunity => 'Prisijunkite prie bendruomenės!';

  @override
  String get loadingProfile => 'Įkeliamas profilis…';

  @override
  String get profileSettings => 'Profilio nustatymai';

  @override
  String get noEmailSet => 'El. paštas nenustatytas';

  @override
  String get userIdCopiedToClipboard => 'Vartotojo ID nukopijuotas';

  @override
  String get yourInformation => 'Jūsų Informacija';

  @override
  String get setYourName => 'Nustatyti savo vardą';

  @override
  String get changeYourName => 'Pakeisti savo vardą';

  @override
  String get voiceAndPeople => 'Balsas ir Žmonės';

  @override
  String get teachOmiYourVoice => 'Išmokykite Omi savo balsą';

  @override
  String get tellOmiWhoSaidIt => 'Pasakykite Omi, kas tai pasakė 🗣️';

  @override
  String get payment => 'Mokėjimas';

  @override
  String get addOrChangeYourPaymentMethod => 'Pridėti arba pakeisti mokėjimo būdą';

  @override
  String get preferences => 'Nuostatos';

  @override
  String get helpImproveOmiBySharing => 'Padėkite tobulinti Omi dalindamiesi anoniminiais analitikos duomenimis';

  @override
  String get deleteAccount => 'Ištrinti Paskyrą';

  @override
  String get deleteYourAccountAndAllData => 'Ištrinti paskyrą ir visus duomenis';

  @override
  String get clearLogs => 'Išvalyti žurnalus';

  @override
  String get debugLogsCleared => 'Derinimo žurnalai išvalyti';

  @override
  String get exportConversations => 'Eksportuoti pokalbius';

  @override
  String get exportAllConversationsToJson => 'Eksportuokite visus savo pokalbius į JSON failą.';

  @override
  String get conversationsExportStarted =>
      'Pokalbių eksportavimas pradėtas. Tai gali užtrukti kelias sekundes, palaukite.';

  @override
  String get mcpDescription =>
      'Norėdami prijungti Omi prie kitų programų, kad skaitytumėte, ieškotumėte ir tvarkytumėte savo prisiminimus ir pokalbius. Sukurkite raktą, kad pradėtumėte.';

  @override
  String get apiKeys => 'API raktai';

  @override
  String errorLabel(String error) {
    return 'Klaida: $error';
  }

  @override
  String get noApiKeysFound => 'Nerasta API raktų. Sukurkite vieną, kad pradėtumėte.';

  @override
  String get advancedSettings => 'Išplėstiniai nustatymai';

  @override
  String get triggersWhenNewConversationCreated => 'Suaktyvinamas, kai sukuriamas naujas pokalbis.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Suaktyvinamas, kai gaunama nauja transkripcija.';

  @override
  String get realtimeAudioBytes => 'Realaus laiko garso baitai';

  @override
  String get triggersWhenAudioBytesReceived => 'Suaktyvinamas, kai gaunami garso baitai.';

  @override
  String get everyXSeconds => 'Kas x sekundžių';

  @override
  String get triggersWhenDaySummaryGenerated => 'Suaktyvinamas, kai generuojama dienos santrauka.';

  @override
  String get tryLatestExperimentalFeatures => 'Išbandykite naujausias eksperimentines Omi komandos funkcijas.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Transkripcijos paslaugos diagnostikos būsena';

  @override
  String get enableDetailedDiagnosticMessages => 'Įjungti išsamius diagnostikos pranešimus iš transkripcijos paslaugos';

  @override
  String get autoCreateAndTagNewSpeakers => 'Automatiškai kurti ir žymėti naujus kalbėtojus';

  @override
  String get automaticallyCreateNewPerson =>
      'Automatiškai sukurti naują asmenį, kai transkripcijoje aptinkamas vardas.';

  @override
  String get pilotFeatures => 'Bandomosios funkcijos';

  @override
  String get pilotFeaturesDescription => 'Šios funkcijos yra testai ir nėra garantuojama parama.';

  @override
  String get suggestFollowUpQuestion => 'Pasiūlyti tolesnį klausimą';

  @override
  String get saveSettings => 'Išsaugoti Nustatymus';

  @override
  String get syncingDeveloperSettings => 'Sinchronizuojami kūrėjo nustatymai…';

  @override
  String get summary => 'Santrauka';

  @override
  String get auto => 'Automatinis';

  @override
  String get noSummaryForApp => 'Šiai programai santraukos nėra. Išbandykite kitą programą geresniems rezultatams.';

  @override
  String get tryAnotherApp => 'Išbandykite kitą programėlę';

  @override
  String generatedBy(String appName) {
    return 'Sugeneravo $appName';
  }

  @override
  String get overview => 'Apžvalga';

  @override
  String get otherAppResults => 'Kitų programėlių rezultatai';

  @override
  String get unknownApp => 'Nežinoma programa';

  @override
  String get noSummaryAvailable => 'Santrauka nepasiekiama';

  @override
  String get conversationNoSummaryYet => 'Šis pokalbis dar neturi santraukos.';

  @override
  String get chooseSummarizationApp => 'Pasirinkite santraukos programėlę';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName nustatyta kaip numatytoji santraukos programėlė';
  }

  @override
  String get letOmiChooseAutomatically => 'Leisti Omi automatiškai pasirinkti geriausią programėlę';

  @override
  String get deleteConversationConfirmation => 'Ištrinti šį pokalbį? Šio veiksmo negalima atšaukti.';

  @override
  String get conversationDeleted => 'Pokalbis ištrintas';

  @override
  String get generatingLink => 'Generuojama nuoroda…';

  @override
  String get editConversation => 'Redaguoti pokalbį';

  @override
  String get conversationLinkCopiedToClipboard => 'Pokalbio nuoroda nukopijuota į iškarpinę';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Pokalbio transkripcijos tekstas nukopijuotas į iškarpinę';

  @override
  String get editConversationDialogTitle => 'Redaguoti pokalbį';

  @override
  String get changeTheConversationTitle => 'Pakeisti pokalbio pavadinimą';

  @override
  String get conversationTitle => 'Pokalbio pavadinimas';

  @override
  String get enterConversationTitle => 'Įveskite pokalbio pavadinimą…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Pokalbio pavadinimas sėkmingai atnaujintas';

  @override
  String get failedToUpdateConversationTitle => 'Nepavyko atnaujinti pokalbio pavadinimo';

  @override
  String get errorUpdatingConversationTitle => 'Klaida atnaujinant pokalbio pavadinimą';

  @override
  String get settingUp => 'Nustatoma…';

  @override
  String get startYourFirstRecording => 'Pradėkite pirmąjį įrašą';

  @override
  String get preparingSystemAudioCapture => 'Ruošiamas sistemos garso įrašymas';

  @override
  String get reconnecting => 'Jungiamasi iš naujo…';

  @override
  String get recordingActive => 'Įrašymas aktyvus';

  @override
  String get startRecording => 'Pradėti įrašymą';

  @override
  String resumingInCountdown(String countdown) {
    return 'Tęsiama po ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Bakstelėkite atkurti, kad tęstumėte';

  @override
  String get listeningForAudio => 'Klausomasi garso…';

  @override
  String get preparingAudioCapture => 'Ruošiamas garso įrašymas';

  @override
  String get clickToBeginRecording => 'Spustelėkite, kad pradėtumėte įrašymą';

  @override
  String get translated => 'išversta';

  @override
  String get liveTranscript => 'Tiesioginis transkribavimas';

  @override
  String segmentsSingular(String count) {
    return '$count segmentas';
  }

  @override
  String segmentsPlural(String count) {
    return '$count segmentai';
  }

  @override
  String get paused => 'Pristabdyta';

  @override
  String get initializing => 'Inicijuojama…';

  @override
  String get recording => 'Įrašoma';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Mikrofonas pakeistas. Tęsiama po ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Spustelėkite atkurti, kad tęstumėte, arba stabdyti, kad baigtumėte';

  @override
  String get settingUpSystemAudioCapture => 'Nustatomas sistemos garso įrašymas';

  @override
  String get clickToBeginRecordingSystemAudio => 'Spustelėkite, kad pradėtumėte sistemos garso įrašymą';

  @override
  String get you => 'Jūs';

  @override
  String speakerWithId(String speakerId) {
    return 'Kalbėtojas $speakerId';
  }

  @override
  String get translatedByOmi => 'išvertė Omi';

  @override
  String get backToConversations => 'Grįžti į pokalbius';

  @override
  String get systemAudio => 'Sistema';

  @override
  String get mic => 'Mikrofonas';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Garso įvestis nustatyta į $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Klaida keičiant garso įrenginį: $error';
  }

  @override
  String get selectAudioInput => 'Pasirinkite garso įvestį';

  @override
  String get loadingDevices => 'Kraunami įrenginiai…';

  @override
  String get settingsHeader => 'NUSTATYMAI';

  @override
  String get plansAndBilling => 'Planai ir Atsiskaitymas';

  @override
  String get calendarIntegration => 'Kalendoriaus Integracija';

  @override
  String get dailySummary => 'Dienos suvestinė';

  @override
  String get developer => 'Kūrėjas';

  @override
  String get about => 'Apie';

  @override
  String get selectTime => 'Pasirinkti laiką';

  @override
  String get accountGroup => 'Paskyra';

  @override
  String get signOutQuestion => 'Atsijungti?';

  @override
  String get signOutConfirmation =>
      'Norėdami matyti pokalbius, turėsite prisijungti iš naujo. Susietas įrenginys ir programėlės nuostatos lieka šiame telefone.';

  @override
  String get customVocabularyHeader => 'PASIRINKTINIS ŽODYNAS';

  @override
  String get addWordsDescription => 'Pridėkite žodžius, kuriuos Omi turėtų atpažinti transkribavimo metu.';

  @override
  String get enterWordsHint => 'Įveskite žodžius (atskirti kableliais)';

  @override
  String get dailySummaryHeader => 'DIENOS SANTRAUKA';

  @override
  String get dailySummaryTitle => 'Dienos Santrauka';

  @override
  String get dailySummaryDescription => 'Gaukite asmeniškai pritaikytą dienos pokalbių suvestinę kaip pranešimą.';

  @override
  String get deliveryTime => 'Pristatymo laikas';

  @override
  String get subscription => 'Prenumerata';

  @override
  String get viewPlansAndUsage => 'Peržiūrėti Planus ir Naudojimą';

  @override
  String get viewPlansDescription => 'Tvarkykite prenumeratą ir peržiūrėkite naudojimo statistiką';

  @override
  String get addOrChangePaymentMethod => 'Pridėkite arba pakeiskite mokėjimo būdą';

  @override
  String get displayOptions => 'Rodymo parinktys';

  @override
  String get showMeetingsInMenuBar => 'Rodyti susitikimus meniu juostoje';

  @override
  String get displayUpcomingMeetingsDescription => 'Rodyti būsimus susitikimus meniu juostoje';

  @override
  String get showEventsWithoutParticipants => 'Rodyti įvykius be dalyvių';

  @override
  String get includePersonalEventsDescription => 'Įtraukti asmeninius įvykius be dalyvių';

  @override
  String get upcomingMeetings => 'Artėjantys susitikimai';

  @override
  String get checkingNext7Days => 'Tikrinamos kitos 7 dienos';

  @override
  String get shortcuts => 'Spartieji klavišai';

  @override
  String get shortcutChangeInstruction =>
      'Spustelėkite spartųjį klavišą, kad jį pakeistumėte. Paspauskite Escape, kad atšauktumėte.';

  @override
  String get importDataDescription => 'Importuoti duomenis iš kitų šaltinių';

  @override
  String get exportConversationsDescription => 'Eksportuoti pokalbius į JSON';

  @override
  String get exportingConversations => 'Eksportuojami pokalbiai…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Ištrinti žinių grafiką?';

  @override
  String get connectOmiWithAI => 'Prijunkite Omi prie AI asistentų';

  @override
  String get noAPIKeys => 'Nėra API raktų. Sukurkite vieną, kad pradėtumėte.';

  @override
  String get autoCreateWhenDetected => 'Automatiškai kurti aptikus vardą';

  @override
  String get trackPersonalGoals => 'Stebėti asmeninius tikslus pagrindiniame puslapyje';

  @override
  String get endpointURL => 'Galinio taško URL';

  @override
  String get links => 'Nuorodos';

  @override
  String get discordMemberCount => 'Daugiau nei 8000 narių Discord platformoje';

  @override
  String get userInformation => 'Vartotojo informacija';

  @override
  String get capabilities => 'Galimybės';

  @override
  String get previewScreenshots => 'Ekrano nuotraukų peržiūra';

  @override
  String get holdOnPreparingForm => 'Palaukite, ruošiame jums formą';

  @override
  String get bySubmittingYouAgreeToOmi => 'Pateikdami sutinkate su Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Sąlygos ir Privatumo Politika';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'Padeda diagnozuoti problemas. Automatiškai ištrinamas po 3 dienų.';

  @override
  String get manageYourApp => 'Tvarkykite savo programėlę';

  @override
  String get updatingYourApp => 'Atnaujinama jūsų programėlė';

  @override
  String get fetchingYourAppDetails => 'Gaunama programėlės informacija';

  @override
  String get updateAppQuestion => 'Atnaujinti programėlę?';

  @override
  String get updateAppConfirmation => 'Pakeitimai bus matomi po mūsų komandos peržiūros.';

  @override
  String get updateApp => 'Atnaujinti programėlę';

  @override
  String get createAndSubmitNewApp => 'Sukurkite ir pateikite naują programėlę';

  @override
  String appsCount(String count) {
    return 'Programėlės ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Privačios programėlės ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Viešos programėlės ($count)';
  }

  @override
  String get no => 'Ne';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Prenumerata sėkmingai atšaukta. Ji liks aktyvi iki dabartinio atsiskaitymo laikotarpio pabaigos.';

  @override
  String get failedToCancelSubscription => 'Nepavyko atšaukti prenumeratos. Bandykite dar kartą.';

  @override
  String get invalidPaymentUrl => 'Netinkamas mokėjimo URL';

  @override
  String get permissionsAndTriggers => 'Leidimai ir aktyvikliai';

  @override
  String get chatFeatures => 'Pokalbio funkcijos';

  @override
  String get uninstall => 'Pašalinti';

  @override
  String get installs => 'ĮDIEGIMAI';

  @override
  String get priceLabel => 'KAINA';

  @override
  String get updatedLabel => 'ATNAUJINTA';

  @override
  String get createdLabel => 'SUKURTA';

  @override
  String get featuredLabel => 'REKOMENDUOJAMA';

  @override
  String get cancelSubscriptionQuestion => 'Atšaukti prenumeratą?';

  @override
  String get cancelSubscriptionConfirmation => 'Turėsite prieigą iki dabartinio atsiskaitymo laikotarpio pabaigos.';

  @override
  String get cancelSubscriptionButton => 'Atšaukti prenumeratą';

  @override
  String get cancelling => 'Atšaukiama…';

  @override
  String get betaTesterMessage =>
      'Jūs esate šios programėlės beta testuotojas. Ji dar nėra vieša. Ji taps vieša po patvirtinimo.';

  @override
  String get appUnderReviewMessage =>
      'Jūsų programėlė yra peržiūrima ir matoma tik jums. Ji taps vieša po patvirtinimo.';

  @override
  String get appRejectedMessage => 'Jūsų programėlė buvo atmesta. Atnaujinkite informaciją ir pateikite iš naujo.';

  @override
  String get invalidIntegrationUrl => 'Neteisingas integracijos URL';

  @override
  String get tapToComplete => 'Bakstelėkite, kad užbaigtumėte';

  @override
  String get invalidSetupInstructionsUrl => 'Neteisingas sąrankos instrukcijų URL';

  @override
  String get pushToTalk => 'Paspauskite kalbėti';

  @override
  String get summaryPrompt => 'Santraukos užuomina';

  @override
  String get pleaseSelectARating => 'Pasirinkite įvertinimą';

  @override
  String get reviewAddedSuccessfully => 'Atsiliepimas sėkmingai pridėtas 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Atsiliepimas sėkmingai atnaujintas 🚀';

  @override
  String get failedToSubmitReview => 'Nepavyko pateikti atsiliepimo. Bandykite dar kartą.';

  @override
  String get addYourReview => 'Pridėkite savo atsiliepimą';

  @override
  String get editYourReview => 'Redaguoti savo atsiliepimą';

  @override
  String get writeAReviewOptional => 'Parašykite atsiliepimą (neprivaloma)';

  @override
  String get submitReview => 'Pateikti atsiliepimą';

  @override
  String get updateReview => 'Atnaujinti atsiliepimą';

  @override
  String get yourReview => 'Jūsų atsiliepimas';

  @override
  String get anonymousUser => 'Anoniminis naudotojas';

  @override
  String get issueActivatingApp => 'Aktyvuojant šią programėlę įvyko klaida. Bandykite dar kartą.';

  @override
  String get dataAccessNoticeDescription =>
      'Ši programėlė turės prieigą prie jūsų duomenų. Omi AI nėra atsakinga už tai, kaip jūsų duomenis naudoja, keičia ar ištrina ši programėlė';

  @override
  String get copyUrl => 'Kopijuoti URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Pr';

  @override
  String get weekdayTue => 'An';

  @override
  String get weekdayWed => 'Tr';

  @override
  String get weekdayThu => 'Kt';

  @override
  String get weekdayFri => 'Pn';

  @override
  String get weekdaySat => 'Še';

  @override
  String get weekdaySun => 'Sk';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return '$serviceName integracija netrukus';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Jau eksportuota į $platform';
  }

  @override
  String get anotherPlatform => 'kitą platformą';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Prašome prisijungti prie $serviceName Nustatymai > Užduočių integracijos';
  }

  @override
  String addingToService(String serviceName) {
    return 'Pridedama į $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Pridėta į $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Nepavyko pridėti į $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Apple Reminders leidimas atmestas';

  @override
  String failedToCreateApiKey(String error) {
    return 'Nepavyko sukurti tiekėjo API rakto: $error';
  }

  @override
  String get createAKey => 'Sukurti raktą';

  @override
  String get apiKeyRevokedSuccessfully => 'API raktas sėkmingai atšauktas';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Nepavyko atšaukti API rakto: $error';
  }

  @override
  String get omiApiKeys => 'Omi API raktai';

  @override
  String get apiKeysDescription =>
      'API raktai naudojami autentifikavimui, kai jūsų programa bendrauja su Omi serveriu. Jie leidžia jūsų programai kurti prisiminimus ir saugiai pasiekti kitas Omi paslaugas.';

  @override
  String get aboutOmiApiKeys => 'Apie Omi API raktus';

  @override
  String get yourNewKey => 'Jūsų naujas raktas:';

  @override
  String get copyToClipboard => 'Kopijuoti į iškarpinę';

  @override
  String get pleaseCopyKeyNow => 'Prašome nukopijuoti dabar ir užsirašyti saugioje vietoje. ';

  @override
  String get willNotSeeAgain => 'Negalėsite jo pamatyti dar kartą.';

  @override
  String get revokeKey => 'Atšaukti raktą';

  @override
  String get revokeApiKeyQuestion => 'Atšaukti API raktą?';

  @override
  String get revokeApiKeyWarning =>
      'Šį raktą naudojančios programos praras prieigą prie API. Šio veiksmo negalima atšaukti.';

  @override
  String get revoke => 'Atšaukti';

  @override
  String get whatWouldYouLikeToCreate => 'Ką norėtumėte sukurti?';

  @override
  String get createAnApp => 'Sukurti programėlę';

  @override
  String get itemApp => 'Programėlė';

  @override
  String keepItemPublic(String item) {
    return 'Laikyti $item viešą';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Padaryti $item viešą?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Padaryti $item privačią?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Jei padarysite $item viešą, ją galės naudoti visi';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Jei dabar padarysite $item privačią, ji nustos veikti visiems ir bus matoma tik jums';
  }

  @override
  String get manageApp => 'Valdyti programėlę';

  @override
  String deleteItemTitle(String item) {
    return 'Ištrinti $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Ištrinti $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item bus ištrinta. Šio veiksmo negalima atšaukti.';
  }

  @override
  String get revokeKeyQuestion => 'Atšaukti raktą?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Viskas, kas naudoja \"$keyName\", praras prieigą. Šio veiksmo negalima atšaukti.';
  }

  @override
  String get createNewKey => 'Sukurti naują raktą';

  @override
  String get keyNameHint => 'pvz., Claude Desktop';

  @override
  String get pleaseEnterAName => 'Įveskite pavadinimą.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Nepavyko sukurti rakto: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Nepavyko sukurti rakto. Bandykite dar kartą.';

  @override
  String get keyCreated => 'Raktas sukurtas';

  @override
  String get keyCreatedMessage => 'Jūsų naujas raktas sukurtas. Prašome nukopijuoti jį dabar. Daugiau jo nematysite.';

  @override
  String get keyWord => 'Raktas';

  @override
  String get externalAppAccess => 'Išorinių programų prieiga';

  @override
  String get externalAppAccessDescription =>
      'Šios įdiegtos programos turi išorines integracijas ir gali pasiekti jūsų duomenis, tokius kaip pokalbiai ir prisiminimai.';

  @override
  String get noExternalAppsHaveAccess => 'Jokios išorinės programos neturi prieigos prie jūsų duomenų.';

  @override
  String get maximumSecurityE2ee => 'Maksimalus saugumas (E2EE)';

  @override
  String get importantTradeoffs => 'Svarbūs kompromisai:';

  @override
  String get e2eeTradeoff1 => '• Kai kurios funkcijos, pvz., išorinių programų integracijos, gali būti išjungtos.';

  @override
  String get e2eeTradeoff2 => '• Jei prarasite slaptažodį, jūsų duomenų negalima atkurti.';

  @override
  String get featureComingSoon => 'Ši funkcija netrukus bus prieinama!';

  @override
  String get migrationInProgressMessage => 'Migracija vyksta. Negalite keisti apsaugos lygio, kol ji nebaigta.';

  @override
  String get migrationFailed => 'Migracija nepavyko';

  @override
  String migratingFromTo(String source, String target) {
    return 'Migruojama iš $source į $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total objektų';
  }

  @override
  String get secureEncryption => 'Saugus šifravimas';

  @override
  String get endToEndEncryption => 'Šifravimas nuo galo iki galo';

  @override
  String get dataAlwaysEncrypted =>
      'Nepriklausomai nuo lygio, jūsų duomenys visada yra užšifruoti ramybės būsenoje ir perduodami.';

  @override
  String get readOnlyScope => 'Tik skaitymas';

  @override
  String get fullAccessScope => 'Pilna prieiga';

  @override
  String get readScope => 'Skaityti';

  @override
  String get writeScope => 'Rašyti';

  @override
  String get apiKeyCreated => 'API raktas sukurtas!';

  @override
  String get saveKeyWarning => 'Išsaugokite šį raktą dabar! Daugiau jo nematysite.';

  @override
  String get yourApiKey => 'JŪSŲ API RAKTAS';

  @override
  String get tapToCopy => 'Bakstelėkite, kad nukopijuotumėte';

  @override
  String get copyKey => 'Kopijuoti raktą';

  @override
  String get createApiKey => 'Sukurti API raktą';

  @override
  String get accessDataProgrammatically => 'Pasiekite savo duomenis programiškai';

  @override
  String get keyNameLabel => 'RAKTO PAVADINIMAS';

  @override
  String get keyNamePlaceholder => 'pvz., Mano programėlės integracija';

  @override
  String get permissionsLabel => 'LEIDIMAI';

  @override
  String get permissionsInfoNote => 'R = Skaityti, W = Rašyti. Numatytasis tik skaitymas, jei nieko nepasirinkta.';

  @override
  String get developerApi => 'Kūrėjo API';

  @override
  String get createAKeyToGetStarted => 'Sukurkite raktą, kad pradėtumėte';

  @override
  String errorWithMessage(String error) {
    return 'Klaida: $error';
  }

  @override
  String get omiTraining => 'Omi Mokymai';

  @override
  String get trainingDataProgram => 'Mokymo duomenų programa';

  @override
  String get getOmiUnlimitedFree => 'Gaukite Omi Pro nemokamai, prisidėdami savo duomenimis prie AI modelių mokymo.';

  @override
  String get trainingDataBullets =>
      '• Jūsų duomenys padeda tobulinti DI modelius\n• Dalijamasi tik nejautriais duomenimis';

  @override
  String get learnMoreAtOmiTraining => 'Sužinokite daugiau omi.me/training';

  @override
  String get agreeToContributeData => 'Suprantu ir sutinku prisidėti savo duomenimis AI mokymui';

  @override
  String get submitRequest => 'Pateikti užklausą';

  @override
  String get thankYouRequestUnderReview => 'Ačiū! Jūsų užklausa peržiūrima. Pranešime, kai bus patvirtinta.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Jūsų planas liks aktyvus iki $date. Po to prarasite prieigą prie neribotų funkcijų.';
  }

  @override
  String get confirmCancellation => 'Patvirtinti atšaukimą';

  @override
  String get keepMyPlan => 'Palikti mano planą';

  @override
  String get subscriptionSetToCancel => 'Jūsų prenumerata nustatyta atšaukti pasibaigus laikotarpiui.';

  @override
  String get switchedToOnDevice => 'Perjungta į įrenginio transkripciją';

  @override
  String get couldNotSwitchToFreePlan => 'Nepavyko perjungti į nemokamą planą. Bandykite dar kartą.';

  @override
  String get couldNotLoadPlans => 'Nepavyko įkelti galimų planų. Bandykite dar kartą.';

  @override
  String get selectedPlanNotAvailable => 'Pasirinktas planas neprieinamas. Bandykite dar kartą.';

  @override
  String get upgradeToAnnualPlan => 'Atnaujinti į metinį planą';

  @override
  String get importantBillingInfo => 'Svarbi atsiskaitymo informacija:';

  @override
  String get monthlyPlanContinues => 'Jūsų dabartinis mėnesinis planas tęsis iki atsiskaitymo laikotarpio pabaigos';

  @override
  String get paymentMethodCharged =>
      'Jūsų esamas mokėjimo būdas bus automatiškai apmokestintas, kai baigsis mėnesinis planas';

  @override
  String get annualSubscriptionStarts => 'Jūsų 12 mėnesių metinė prenumerata automatiškai prasidės po apmokėjimo';

  @override
  String get thirteenMonthsCoverage => 'Gausite iš viso 13 mėnesių aprėptį (dabartinis mėnuo + 12 mėnesių per metus)';

  @override
  String get confirmUpgrade => 'Patvirtinti atnaujinimą';

  @override
  String get confirmPlanChange => 'Patvirtinti plano pakeitimą';

  @override
  String get confirmAndProceed => 'Patvirtinti ir tęsti';

  @override
  String get upgradeScheduled => 'Atnaujinimas suplanuotas';

  @override
  String get changePlan => 'Keisti planą';

  @override
  String get upgradeAlreadyScheduled => 'Jūsų atnaujinimas į metinį planą jau suplanuotas';

  @override
  String get youAreOnUnlimitedPlan => 'Jūs esate Neribotame plane.';

  @override
  String planEndedOn(String date) {
    return 'Jūsų planas baigėsi $date.\nPersiregistruokite dabar - jums bus nedelsiant apmokestinta už naują atsiskaitymo laikotarpį.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Jūsų $plan planas baigiasi $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Persiregistruokite dabar, kad išsaugotumėte privalumus - nėra mokesčio iki $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Jūsų planas nustatytas atšaukti $date.\nPersiregistruokite dabar, kad išsaugotumėte privalumus - nėra mokesčio iki $date.';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'Jūsų metinis planas automatiškai prasidės, kai baigsis mėnesinis planas.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Jūsų $plan planas bus atnaujintas $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Jūsų planas atnaujinamas $date.';
  }

  @override
  String get unlimitedConversations => 'Neribotos pokalbiai';

  @override
  String get askOmiAnything => 'Paklauskite Omi bet ko apie savo gyvenimą';

  @override
  String get unlockOmiInfiniteMemory => 'Neriboti prisiminimai';

  @override
  String get youreOnAnnualPlan => 'Jūs esate metiniame plane';

  @override
  String get alreadyBestValuePlan => 'Jau turite geriausios vertės planą. Pakeitimų nereikia.';

  @override
  String get unableToLoadPlans => 'Nepavyko įkelti planų';

  @override
  String get checkConnectionTryAgain => 'Patikrinkite ryšį ir bandykite dar kartą.';

  @override
  String get useFreePlan => 'Naudoti nemokamą planą';

  @override
  String get continueText => 'Tęsti';

  @override
  String get checkoutExistingSubscription =>
      'Jau turite prenumeratą. Užuot pradėję naują, tvarkykite esamą prenumeratą.';

  @override
  String get resubscribeFirstToChangePlans => 'Norėdami pakeisti planą, pirmiausia užsiprenumeruokite iš naujo.';

  @override
  String get resubscribe => 'Persiregistruoti';

  @override
  String get couldNotOpenPaymentSettings => 'Nepavyko atidaryti mokėjimo nustatymų. Bandykite dar kartą.';

  @override
  String get managePaymentMethod => 'Tvarkyti mokėjimo būdą';

  @override
  String get cancelSubscription => 'Atšaukti prenumeratą';

  @override
  String endsOnDate(String date) {
    return 'Baigiasi $date';
  }

  @override
  String get active => 'Aktyvus';

  @override
  String get freePlan => 'Nemokamas planas';

  @override
  String get configure => 'Konfigūruoti';

  @override
  String get privacyInformation => 'Privatumo informacija';

  @override
  String get yourPrivacyMattersToUs => 'Jūsų privatumas mums svarbus';

  @override
  String get whatWeTrack => 'Ką sekame';

  @override
  String get anonymityAndPrivacy => 'Anonimiškumas ir privatumas';

  @override
  String get optInAndOptOutOptions => 'Sutikimo ir atsisakymo parinktys';

  @override
  String get ourCommitment => 'Mūsų įsipareigojimas';

  @override
  String get password => 'Slaptažodis';

  @override
  String get saveCredentials => 'Išsaugoti duomenis';

  @override
  String get clearCredentials => 'Išvalyti duomenis';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Santrauka sugeneruota $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Nepavyko sukurti santraukos. Įsitikinkite, kad turite pokalbių tai dienai.';

  @override
  String get summaryNotFound => 'Santrauka nerasta';

  @override
  String get yourDaysJourney => 'Jūsų dienos kelionė';

  @override
  String get highlights => 'Svarbiausios vietos';

  @override
  String get unresolvedQuestions => 'Neišspręsti klausimai';

  @override
  String get decisions => 'Sprendimai';

  @override
  String get learnings => 'Išmokta';

  @override
  String get autoDeletesAfterThreeDays => 'Automatiškai ištrinami po 3 dienų.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Žinių grafas sėkmingai ištrintas';

  @override
  String get exportStartedMayTakeFewSeconds => 'Eksportas pradėtas. Tai gali užtrukti kelias sekundes…';

  @override
  String get configureDailySummaryDigest => 'Sukonfigūruokite savo kasdienę užduočių suvestinę';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Prieiga prie $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'suaktyvinta $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription ir yra $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Yra $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Nenustatyta konkreti prieiga prie duomenų.';

  @override
  String get minutes => 'minučių';

  @override
  String get omiHas => 'Omi turi:';

  @override
  String get premiumMinutesUsed => 'Premium minutės išnaudotos.';

  @override
  String get setupOnDevice => 'Nustatyti įrenginyje';

  @override
  String get forUnlimitedFreeTranscription => 'neribotam nemokamam transkribavimui.';

  @override
  String premiumMinsLeft(int count) {
    return 'Liko $count premium minučių.';
  }

  @override
  String get alwaysAvailable => 'visada prieinama.';

  @override
  String get importHistory => 'Importavimo istorija';

  @override
  String get noImportsYet => 'Dar nėra importų';

  @override
  String get selectZipFileToImport => 'Pasirinkite .zip failą importavimui!';

  @override
  String get otherDevicesComingSoon => 'Kiti įrenginiai netrukus';

  @override
  String get deleteAllLimitlessConversations => 'Ištrinti visus Limitless pokalbius?';

  @override
  String get deleteAllLimitlessWarning =>
      'Visi iš Limitless importuoti pokalbiai bus ištrinti. Šio veiksmo negalima atšaukti.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Ištrinta $count Limitless pokalbių';
  }

  @override
  String get failedToDeleteConversations => 'Nepavyko ištrinti pokalbių';

  @override
  String get deleteImportedData => 'Ištrinti importuotus duomenis';

  @override
  String get statusPending => 'Laukiama';

  @override
  String get statusProcessing => 'Apdorojama';

  @override
  String get statusCompleted => 'Baigta';

  @override
  String get statusFailed => 'Nepavyko';

  @override
  String nConversations(int count) {
    return '$count pokalbių';
  }

  @override
  String get pleaseEnterName => 'Įveskite vardą';

  @override
  String get nameMustBeBetweenCharacters => 'Vardas turi būti nuo 2 iki 40 simbolių';

  @override
  String get deleteSampleQuestion => 'Ištrinti pavyzdį?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Asmens $name balso pavyzdys bus pašalintas. Šio veiksmo negalima atšaukti.';
  }

  @override
  String get confirmDeletion => 'Patvirtinti ištrynimą';

  @override
  String deletePersonConfirmation(String name) {
    return 'Tai pašalins asmens $name balso pavyzdžius ir to atšaukti negalima. Replikos ankstesniuose pokalbiuose taps be vardo kalbėtojais.';
  }

  @override
  String get howItWorksTitle => 'Kaip tai veikia?';

  @override
  String get tapToDelete => 'Bakstelėkite, kad ištrintumėte';

  @override
  String get newTag => 'NAUJA';

  @override
  String get needHelpChatWithUs => 'Reikia pagalbos? Susisiekite su mumis';

  @override
  String get localStorageEnabled => 'Vietinė saugykla įjungta';

  @override
  String get localStorageDisabled => 'Vietinė saugykla išjungta';

  @override
  String failedToUpdateSettings(String error) {
    return 'Nepavyko atnaujinti nustatymų: $error';
  }

  @override
  String get privacyNotice => 'Privatumo pranešimas';

  @override
  String get recordingsMayCaptureOthers =>
      'Įrašai gali užfiksuoti kitų balsus. Prieš įjungdami įsitikinkite, kad turite visų dalyvių sutikimą.';

  @override
  String get enable => 'Įjungti';

  @override
  String get storeAudioOnPhone => 'Laikyti garsą telefone';

  @override
  String get on => 'Įj.';

  @override
  String get storeAudioDescription =>
      'Naujausių pokalbių galite klausytis iškart telefone. Omi išsaugo paskutinių 7 dienų įrašus (iki 2 GB) ir visada saugo dar neįkeltą garsą. Pasirinkite „Visada“, kad išsaugotumėte viską.';

  @override
  String get cloudStorageEnabled => 'Debesų saugykla įjungta';

  @override
  String get cloudStorageDisabled => 'Debesų saugykla išjungta';

  @override
  String get enableCloudStorage => 'Įjungti debesų saugyklą';

  @override
  String get storeAudioOnCloud => 'Saugoti garsą debesyje';

  @override
  String get cloudStorageDialogMessage =>
      'Jūsų įrašai realiuoju laiku bus saugomi privačioje debesų saugykloje, kol kalbate.';

  @override
  String get storeAudioCloudDescription => 'Įkelia jūsų įrašus kalbant, kad vėliau galėtumėte juos atkurti.';

  @override
  String get downloadingFirmware => 'Atsisiunčiama programinė įranga';

  @override
  String get installingFirmware => 'Diegiama programinė įranga';

  @override
  String get firmwareUpdateWarning =>
      'Neuždarykite programos ir neišjunkite įrenginio. Tai gali sugadinti jūsų įrenginį.';

  @override
  String get firmwareUpdated => 'Programinė įranga atnaujinta';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Paleiskite $deviceName iš naujo, kad užbaigtumėte atnaujinimą.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Jūsų įrenginys yra atnaujintas';

  @override
  String get currentVersion => 'Dabartinė versija';

  @override
  String get latestVersion => 'Naujausia versija';

  @override
  String get whatsNew => 'Kas naujo';

  @override
  String get installUpdate => 'Įdiegti atnaujinimą';

  @override
  String get updateNow => 'Atnaujinti dabar';

  @override
  String get updateGuide => 'Atnaujinimo vadovas';

  @override
  String get checkingForUpdates => 'Tikrinami atnaujinimai';

  @override
  String get checkingFirmwareVersion => 'Tikrinama programinės įrangos versija…';

  @override
  String get firmwareUpdate => 'Programinės įrangos atnaujinimas';

  @override
  String get payments => 'Mokėjimai';

  @override
  String get connectPaymentMethodInfo =>
      'Prijunkite mokėjimo būdą žemiau, kad pradėtumėte gauti išmokas už savo programas.';

  @override
  String get selectedPaymentMethod => 'Pasirinktas mokėjimo būdas';

  @override
  String get availablePaymentMethods => 'Galimi mokėjimo būdai';

  @override
  String get activeStatus => 'Aktyvus';

  @override
  String get connectedStatus => 'Prisijungta';

  @override
  String get notConnectedStatus => 'Neprisijungta';

  @override
  String get setActive => 'Nustatyti kaip aktyvų';

  @override
  String get getPaidThroughStripe => 'Gaukite mokėjimus už programų pardavimus per Stripe';

  @override
  String get monthlyPayouts => 'Mėnesiniai mokėjimai';

  @override
  String get monthlyPayoutsDescription =>
      'Gaukite mėnesinius mokėjimus tiesiai į sąskaitą, kai pasiekiate 10 \$ uždarbį';

  @override
  String get secureAndReliable => 'Saugus ir patikimas';

  @override
  String get stripeSecureDescription => 'Stripe užtikrina saugius ir savalaikius jūsų programos pajamų pervedimus';

  @override
  String get selectYourCountry => 'Pasirinkite savo šalį';

  @override
  String get countrySelectionPermanent => 'Jūsų šalies pasirinkimas yra nuolatinis ir vėliau negali būti pakeistas.';

  @override
  String get byClickingConnectNow => 'Spustelėdami \"Prisijungti dabar\" sutinkate su';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe susietos paskyros sutartis';

  @override
  String get errorConnectingToStripe => 'Klaida jungiantis prie Stripe! Bandykite dar kartą vėliau.';

  @override
  String get connectingYourStripeAccount => 'Jūsų Stripe paskyros prijungimas';

  @override
  String get stripeOnboardingInstructions =>
      'Prašome užbaigti Stripe registracijos procesą naršyklėje. Šis puslapis bus automatiškai atnaujintas po užbaigimo.';

  @override
  String get failedTryAgain => 'Nepavyko? Bandykite dar kartą';

  @override
  String get illDoItLater => 'Padarysiu vėliau';

  @override
  String get successfullyConnected => 'Sėkmingai prisijungta!';

  @override
  String get stripeReadyForPayments =>
      'Jūsų Stripe paskyra dabar paruošta gauti mokėjimus. Galite iš karto pradėti uždirbti iš programų pardavimų.';

  @override
  String get updateStripeDetails => 'Atnaujinti Stripe duomenis';

  @override
  String get errorUpdatingStripeDetails => 'Klaida atnaujinant Stripe duomenis! Bandykite dar kartą vėliau.';

  @override
  String get updatePayPal => 'Atnaujinti PayPal';

  @override
  String get setUpPayPal => 'Nustatyti PayPal';

  @override
  String get updatePayPalAccountDetails => 'Atnaujinkite savo PayPal paskyros duomenis';

  @override
  String get connectPayPalToReceivePayments =>
      'Prijunkite savo PayPal paskyrą, kad pradėtumėte gauti mokėjimus už savo programas';

  @override
  String get paypalEmail => 'PayPal el. paštas';

  @override
  String get paypalMeLink => 'PayPal.me nuoroda';

  @override
  String get stripeRecommendation =>
      'Jei Stripe yra prieinamas jūsų šalyje, labai rekomenduojame jį naudoti greitesnėms ir lengvesnėms išmokoms.';

  @override
  String get updatePayPalDetails => 'Atnaujinti PayPal duomenis';

  @override
  String get savePayPalDetails => 'Išsaugoti PayPal duomenis';

  @override
  String get pleaseEnterPayPalEmail => 'Įveskite savo PayPal el. paštą';

  @override
  String get pleaseEnterPayPalMeLink => 'Įveskite savo PayPal.me nuorodą';

  @override
  String get doNotIncludeHttpInLink => 'Neįtraukite http, https ar www į nuorodą';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Įveskite galiojančią PayPal.me nuorodą';

  @override
  String get pleaseEnterValidEmail => 'Įveskite galiojantį el. pašto adresą';

  @override
  String get syncingYourRecordings => 'Sinchronizuojami jūsų įrašai';

  @override
  String get syncYourRecordings => 'Sinchronizuokite savo įrašus';

  @override
  String get syncNow => 'Sinchronizuoti dabar';

  @override
  String get error => 'Klaida';

  @override
  String get speechSamples => 'Balso pavyzdžiai';

  @override
  String additionalSampleIndex(String index) {
    return 'Papildomas pavyzdys $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Trukmė: $seconds sekundžių';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Papildomas balso pavyzdys pašalintas';

  @override
  String get consentDataMessage =>
      'Tęsdami, jūsų pokalbiai, įrašai ir asmeninė informacija bus saugiai saugomi mūsų serveriuose. Jūsų garso įrašai ir transkripcijos apdorojami trečiųjų šalių AI paslaugų (įskaitant Deepgram transkripcijai ir OpenAI analizei), kad suteiktų jums AI paremtas įžvalgas ir įgalintų visas programėlės funkcijas.';

  @override
  String get tasksEmptyStateMessage => 'Pradėkite pokalbį, kad sukurtumėte užduotį.';

  @override
  String get clearChatAction => 'Išvalyti pokalbį';

  @override
  String get enableApps => 'Įjungti programas';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'rodyti daugiau ↓';

  @override
  String get showLess => 'rodyti mažiau ↑';

  @override
  String get loadingYourRecording => 'Įkeliamas įrašas…';

  @override
  String get photoDiscardedMessage => 'Ši nuotrauka buvo atmesta, nes nebuvo reikšminga.';

  @override
  String get analyzing => 'Analizuojama…';

  @override
  String get searchCountries => 'Ieškoti šalių...';

  @override
  String get checkingAppleWatch => 'Tikrinamas Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Įdiekite Omi savo\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Norėdami naudoti Apple Watch su Omi, pirmiausia turite įdiegti Omi programą savo laikrodyje.';

  @override
  String get openOmiOnAppleWatch => 'Atidarykite Omi savo\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Omi programa įdiegta jūsų Apple Watch. Atidarykite ją ir bakstelėkite Pradėti.';

  @override
  String get openWatchApp => 'Atidaryti Watch programą';

  @override
  String get iveInstalledAndOpenedTheApp => 'Įdiegiau ir atidariau programą';

  @override
  String get unableToOpenWatchApp =>
      'Savo iPhone atidarykite Watch programėlę. Raskite Omi skiltyje „Galimos programėlės“ ir palieskite „Įdiegti“.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch sėkmingai prijungtas!';

  @override
  String get appleWatchNotReachable =>
      'Nepavyko prisijungti prie jūsų Apple Watch. Atidarykite Omi laikrodyje ir bandykite dar kartą.';

  @override
  String errorCheckingConnection(String error) {
    return 'Ryšio tikrinimo klaida: $error';
  }

  @override
  String get muted => 'Nutildyta';

  @override
  String get processNow => 'Apdoroti dabar';

  @override
  String get finishedConversation => 'Pokalbis baigtas?';

  @override
  String get stopRecordingConfirmation => 'Sustabdyti įrašymą ir apibendrinti pokalbį dabar?';

  @override
  String get conversationEndsManually => 'Pokalbis baigsis tik rankiniu būdu.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Pokalbis apibendrinamas po $minutes minučių$suffix tylos.';
  }

  @override
  String get dontAskAgain => 'Daugiau neklausti';

  @override
  String get waitingForTranscriptOrPhotos => 'Laukiama transkripcijos arba nuotraukų…';

  @override
  String get noSummaryYet => 'Santraukos dar nėra';

  @override
  String hints(String text) {
    return 'Patarimai: $text';
  }

  @override
  String get testConversationPrompt => 'Išbandyti pokalbio raginimą';

  @override
  String get prompt => 'Raginimas';

  @override
  String get result => 'Rezultatas:';

  @override
  String get compareTranscripts => 'Palyginti transkripcijas';

  @override
  String get notHelpful => 'Nenaudinga';

  @override
  String get exportTasksWithOneTap => 'Eksportuokite užduotis vienu bakstelėjimu!';

  @override
  String get inProgress => 'Vykdoma';

  @override
  String get photos => 'Nuotraukos';

  @override
  String get rawData => 'Neapdoroti duomenys';

  @override
  String get content => 'Turinys';

  @override
  String get noSummary => 'Nėra santraukos';

  @override
  String get updateOmiFirmware => 'Atnaujinti Omi programinę įrangą';

  @override
  String get anErrorOccurredTryAgain => 'Įvyko klaida. Bandykite dar kartą.';

  @override
  String get welcomeBackSimple => 'Sveiki sugrįžę';

  @override
  String get addVocabularyDescription => 'Pridėkite žodžius, kuriuos Omi turėtų atpažinti transkripcijos metu.';

  @override
  String get enterWordsCommaSeparated => 'Įveskite žodžius (atskirti kableliais)';

  @override
  String get whenToReceiveDailySummary => 'Kada gauti dienos santrauką';

  @override
  String get checkingNextSevenDays => 'Tikrinamos ateinančios 7 dienos';

  @override
  String failedToDeleteError(String error) {
    return 'Nepavyko ištrinti: $error';
  }

  @override
  String get developerApiKeys => 'Kūrėjo API raktai';

  @override
  String get noApiKeysCreateOne => 'Nėra API raktų. Sukurkite vieną, kad pradėtumėte.';

  @override
  String get commandRequired => '⌘ būtinas';

  @override
  String get spaceKey => 'Tarpas';

  @override
  String loadMoreRemaining(String count) {
    return 'Įkelti daugiau ($count liko)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Top $percentile% vartotojas';
  }

  @override
  String get wrappedMinutes => 'minučių';

  @override
  String get wrappedConversations => 'pokalbių';

  @override
  String get wrappedDaysActive => 'aktyvių dienų';

  @override
  String get wrappedYouTalkedAbout => 'Kalbėjote apie';

  @override
  String get wrappedActionItems => 'Užduotys';

  @override
  String get wrappedTasksCreated => 'sukurtų užduočių';

  @override
  String get wrappedCompleted => 'atlikta';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% atlikimo rodiklis';
  }

  @override
  String get wrappedYourTopDays => 'Jūsų geriausios dienos';

  @override
  String get wrappedBestMoments => 'Geriausi momentai';

  @override
  String get wrappedMyBuddies => 'Mano draugai';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Negalėjau nustoti kalbėti apie';

  @override
  String get wrappedShow => 'SERIALAS';

  @override
  String get wrappedMovie => 'FILMAS';

  @override
  String get wrappedBook => 'KNYGA';

  @override
  String get wrappedCelebrity => 'ĮŽYMYBĖ';

  @override
  String get wrappedFood => 'MAISTAS';

  @override
  String get wrappedMovieRecs => 'Filmų rekomendacijos draugams';

  @override
  String get wrappedBiggest => 'Didžiausias';

  @override
  String get wrappedStruggle => 'Iššūkis';

  @override
  String get wrappedButYouPushedThrough => 'Bet jūs tai įveikėte 💪';

  @override
  String get wrappedWin => 'Pergalė';

  @override
  String get wrappedYouDidIt => 'Jums pavyko! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 frazės';

  @override
  String get wrappedMins => 'min';

  @override
  String get wrappedConvos => 'pokalbių';

  @override
  String get wrappedDays => 'dienų';

  @override
  String get wrappedMyBuddiesLabel => 'MANO DRAUGAI';

  @override
  String get wrappedObsessionsLabel => 'OBSESIJOS';

  @override
  String get wrappedStruggleLabel => 'IŠŠŪKIS';

  @override
  String get wrappedWinLabel => 'PERGALĖ';

  @override
  String get wrappedTopPhrasesLabel => 'TOP FRAZĖS';

  @override
  String get wrappedLetsHitRewind => 'Atsukime tavo';

  @override
  String get wrappedGenerateMyWrapped => 'Generuoti mano Wrapped';

  @override
  String get wrappedProcessingDefault => 'Apdorojama…';

  @override
  String get wrappedCreatingYourStory => 'Kuriame tavo\n2025 istoriją…';

  @override
  String get wrappedSomethingWentWrong => 'Kažkas\nnepavyko';

  @override
  String get wrappedAnErrorOccurred => 'Įvyko klaida';

  @override
  String get wrappedTryAgain => 'Bandyti dar kartą';

  @override
  String get wrappedNoDataAvailable => 'Nėra duomenų';

  @override
  String get wrappedOmiLifeRecap => 'Omi gyvenimo apžvalga';

  @override
  String get wrappedSwipeUpToBegin => 'Braukite aukštyn, kad pradėtumėte';

  @override
  String get wrappedShareText => 'Mano 2025, įsiminta Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Nepavyko dalintis. Bandykite dar kartą.';

  @override
  String get wrappedFailedToStartGeneration => 'Nepavyko pradėti generavimo. Bandykite dar kartą.';

  @override
  String get wrappedStarting => 'Pradedama…';

  @override
  String get wrappedShare => 'Dalintis';

  @override
  String get wrappedShareYourWrapped => 'Dalinkis savo Wrapped';

  @override
  String get wrappedMy2025 => 'Mano 2025';

  @override
  String get wrappedRememberedByOmi => 'įsiminta Omi';

  @override
  String get wrappedMostFunDay => 'Linksmiausia';

  @override
  String get wrappedMostProductiveDay => 'Produktyviausia';

  @override
  String get wrappedMostIntenseDay => 'Intensyviausia';

  @override
  String get wrappedFunniestMoment => 'Juokingiausia';

  @override
  String get wrappedMostCringeMoment => 'Gėdingiausia';

  @override
  String get wrappedMinutesLabel => 'minučių';

  @override
  String get wrappedConversationsLabel => 'pokalbių';

  @override
  String get wrappedDaysActiveLabel => 'aktyvių dienų';

  @override
  String get wrappedTasksGenerated => 'sukurta užduočių';

  @override
  String get wrappedTasksCompleted => 'atlikta užduočių';

  @override
  String get wrappedTopFivePhrases => 'Top 5 frazės';

  @override
  String get wrappedAGreatDay => 'Puiki diena';

  @override
  String get wrappedGettingItDone => 'Padaryti tai';

  @override
  String get wrappedAChallenge => 'Iššūkis';

  @override
  String get wrappedAHilariousMoment => 'Linksma akimirka';

  @override
  String get wrappedThatAwkwardMoment => 'Ta keista akimirka';

  @override
  String get wrappedYouHadFunnyMoments => 'Turėjai linksmų akimirkų šiais metais!';

  @override
  String get wrappedWeveAllBeenThere => 'Visi esame tai patyrę!';

  @override
  String get wrappedFriend => 'Draugas';

  @override
  String get wrappedYourBuddy => 'Tavo draugas!';

  @override
  String get wrappedNotMentioned => 'Nepaminėta';

  @override
  String get wrappedTheHardPart => 'Sunki dalis';

  @override
  String get wrappedPersonalGrowth => 'Asmeninis augimas';

  @override
  String get wrappedFunDay => 'Linksma';

  @override
  String get wrappedProductiveDay => 'Produktyvu';

  @override
  String get wrappedIntenseDay => 'Intensyvu';

  @override
  String get wrappedFunnyMomentTitle => 'Linksma akimirka';

  @override
  String get wrappedCringeMomentTitle => 'Keista akimirka';

  @override
  String get wrappedYouTalkedAboutBadge => 'Kalbėjai apie';

  @override
  String get wrappedCompletedLabel => 'Baigta';

  @override
  String get wrappedMyBuddiesCard => 'Mano draugai';

  @override
  String get wrappedBuddiesLabel => 'DRAUGAI';

  @override
  String get wrappedObsessionsLabelUpper => 'POMĖGIAI';

  @override
  String get wrappedStruggleLabelUpper => 'KOVA';

  @override
  String get wrappedWinLabelUpper => 'PERGALĖ';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP FRAZĖS';

  @override
  String get wrappedYourHeader => 'Tavo';

  @override
  String get wrappedTopDaysHeader => 'Geriausios dienos';

  @override
  String get wrappedYourTopDaysBadge => 'Tavo geriausios dienos';

  @override
  String get wrappedBestHeader => 'Geriausios';

  @override
  String get wrappedMomentsHeader => 'Akimirkos';

  @override
  String get wrappedBestMomentsBadge => 'Geriausios akimirkos';

  @override
  String get wrappedBiggestHeader => 'Didžiausia';

  @override
  String get wrappedStruggleHeader => 'Kova';

  @override
  String get wrappedWinHeader => 'Pergalė';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Bet tu tai įveikei 💪';

  @override
  String get wrappedYouDidItEmoji => 'Tu tai padarei! 🎉';

  @override
  String get wrappedHours => 'valandų';

  @override
  String get wrappedActions => 'veiksmų';

  @override
  String get multipleSpeakersDetected => 'Aptikti keli kalbėtojai';

  @override
  String get multipleSpeakersDescription =>
      'Atrodo, kad įraše yra keli kalbėtojai. Įsitikinkite, kad esate ramioje vietoje ir bandykite dar kartą.';

  @override
  String get invalidRecordingDetected => 'Aptiktas netinkamas įrašas';

  @override
  String get notEnoughSpeechDescription => 'Neaptikta pakankamai kalbos. Prašome kalbėti daugiau ir bandyti dar kartą.';

  @override
  String get speechDurationDescription => 'Įsitikinkite, kad kalbate bent 5 sekundes ir ne daugiau kaip 90.';

  @override
  String get connectionLostDescription => 'Ryšys nutrūko. Patikrinkite savo interneto ryšį ir bandykite dar kartą.';

  @override
  String get howToTakeGoodSample => 'Kaip padaryti gerą pavyzdį?';

  @override
  String get goodSampleInstructions =>
      '1. Įsitikinkite, kad esate ramioje vietoje.\n2. Kalbėkite aiškiai ir natūraliai.\n3. Įsitikinkite, kad jūsų įrenginys yra natūralioje padėtyje ant kaklo.\n\nSukūrus visada galite patobulinti arba padaryti iš naujo.';

  @override
  String get noDeviceConnectedUseMic => 'Neprijungtas joks įrenginys. Bus naudojamas telefono mikrofonas.';

  @override
  String get doItAgain => 'Daryti iš naujo';

  @override
  String get listenToSpeechProfile => 'Klausytis mano balso profilio ➡️';

  @override
  String get recognizingOthers => 'Atpažįstami kiti 👀';

  @override
  String get keepGoingGreat => 'Tęskite, jums puikiai sekasi';

  @override
  String get somethingWentWrongTryAgain => 'Kažkas nutiko! Bandykite dar kartą vėliau.';

  @override
  String get uploadingVoiceProfile => 'Įkeliamas jūsų balso profilis….';

  @override
  String get memorizingYourVoice => 'Įsimenamas jūsų balsas…';

  @override
  String get personalizingExperience => 'Pritaikoma jūsų patirtis…';

  @override
  String get keepSpeakingUntil100 => 'Kalbėkite toliau, kol pasieksite 100%.';

  @override
  String get greatJobAlmostThere => 'Puikus darbas, beveik baigėte';

  @override
  String get soCloseJustLittleMore => 'Taip arti, dar truputį';

  @override
  String get notificationFrequency => 'Pranešimų dažnumas';

  @override
  String get controlNotificationFrequency => 'Valdykite, kaip dažnai Omi siunčia jums aktyvius pranešimus.';

  @override
  String get yourScore => 'Jūsų balas';

  @override
  String get dailyScoreBreakdown => 'Dienos balo suvestinė';

  @override
  String get todaysScore => 'Šiandienos balas';

  @override
  String get tasksCompleted => 'Užduotys atliktos';

  @override
  String get completionRate => 'Užbaigimo rodiklis';

  @override
  String get howItWorks => 'Kaip tai veikia';

  @override
  String get dailyScoreExplanation =>
      'Jūsų dienos balas pagrįstas užduočių atlikimu. Atlikite užduotis, kad pagerintumėte balą!';

  @override
  String get notificationFrequencyDescription =>
      'Valdykite, kaip dažnai Omi siunčia jums aktyvius pranešimus ir priminimus.';

  @override
  String get sliderOff => 'Išjungta';

  @override
  String get sliderMax => 'Maks.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Suvestinė sukurta datai $date';
  }

  @override
  String get failedToGenerateSummary => 'Nepavyko sugeneruoti suvestinės. Įsitikinkite, kad tą dieną turite pokalbių.';

  @override
  String get recap => 'Apžvalga';

  @override
  String deleteQuoted(String name) {
    return 'Ištrinti \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Perkelti $count pokalbius į:';
  }

  @override
  String get noFolder => 'Be aplanko';

  @override
  String get removeFromAllFolders => 'Pašalinti iš visų aplankų';

  @override
  String get searchAppsPlaceholder => 'Ieškoti 1500+ programėlių';

  @override
  String get filters => 'Filtrai';

  @override
  String get frequencyOff => 'Išjungta';

  @override
  String get frequencyMinimal => 'Minimalus';

  @override
  String get frequencyLow => 'Žemas';

  @override
  String get frequencyBalanced => 'Subalansuotas';

  @override
  String get frequencyHigh => 'Aukštas';

  @override
  String get frequencyMaximum => 'Maksimalus';

  @override
  String get frequencyDescOff => 'Jokių proaktyvių pranešimų';

  @override
  String get frequencyDescMinimal => 'Tik skubūs dalykai, apie 1–3 per dieną';

  @override
  String get frequencyDescLow => 'Tik svarbūs dalykai, apie 3–5 per dieną';

  @override
  String get frequencyDescBalanced => 'Naudingi pasiūlymai, apie 5–8 per dieną';

  @override
  String get frequencyDescHigh => 'Daugiau pasiūlymų, apie 6–9 per dieną';

  @override
  String get frequencyDescMaximum => 'Kiekvienas naudingas ryšys, iki 9 per dieną';

  @override
  String get clearChatQuestion => 'Išvalyti pokalbį?';

  @override
  String get syncingMessages => 'Sinchronizuojami pranešimai su serveriu…';

  @override
  String get chatAppsTitle => 'Pokalbių programos';

  @override
  String get selectApp => 'Pasirinkti programą';

  @override
  String get noChatAppsEnabled =>
      'Nėra įjungtų pokalbių programų.\nBakstelėkite \"Įjungti programas\", kad pridėtumėte.';

  @override
  String get disable => 'Išjungti';

  @override
  String get photoLibrary => 'Nuotraukų biblioteka';

  @override
  String get chooseFile => 'Pasirinkti failą';

  @override
  String get connectAiAssistantsToYourData => 'Prijungti AI asistentus prie savo duomenų';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Sekti savo asmeninius tikslus pagrindiniame puslapyje';

  @override
  String get deleteRecording => 'Ištrinti įrašą';

  @override
  String get thisCannotBeUndone => 'Šio veiksmo negalima atšaukti.';

  @override
  String get sdCard => 'SD kortelė';

  @override
  String get fromSd => 'Iš SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Sinchronizuojama';

  @override
  String get failedStatus => 'Nepavyko';

  @override
  String etaLabel(String time) {
    return 'ETA: $time';
  }

  @override
  String get phone => 'Telefonas';

  @override
  String get cancelSync => 'Atšaukti sinchronizavimą';

  @override
  String get cancelSyncMessage => 'Jau atsisiųsti duomenys bus išsaugoti. Galėsite tęsti vėliau.';

  @override
  String get syncCancelled => 'Sinchronizavimas atšauktas';

  @override
  String get deleteProcessedFiles => 'Ištrinti apdorotus failus';

  @override
  String get processedFilesDeleted => 'Apdoroti failai ištrinti';

  @override
  String get deviceNotResponding => 'Įrenginys neatsako. Bandykite dar kartą.';

  @override
  String get sdCardProcessing => 'SD kortelės apdorojimas';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Apdorojamas (-i) $count įrašas (-ai). Failai bus pašalinti iš SD kortelės po apdorojimo.';
  }

  @override
  String get process => 'Apdoroti';

  @override
  String get processingFailed => 'Apdorojimas nepavyko';

  @override
  String get downloadingFromSdCard => 'Atsisiunčiama iš SD kortelės';

  @override
  String conversationsCreated(int count) {
    return 'Sukurta pokalbių: $count';
  }

  @override
  String get internetRequired => 'Reikalingas internetas';

  @override
  String get processAudio => 'Apdoroti garsą';

  @override
  String get start => 'Pradėti';

  @override
  String get noRecordings => 'Nėra įrašų';

  @override
  String get audioFromOmiWillAppearHere => 'Garsas iš jūsų Omi įrenginio bus rodomas čia';

  @override
  String get deleteProcessed => 'Ištrinti apdorotus';

  @override
  String get tryDifferentFilter => 'Pabandykite kitą filtrą';

  @override
  String get recordings => 'Įrašai';

  @override
  String get enableRemindersAccess =>
      'Norėdami naudoti Apple Priminimus, įgalinkite prieigą prie Priminimų Nustatymuose';

  @override
  String todayAtTime(String time) {
    return 'Šiandien $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Vakar $time';
  }

  @override
  String get lessThanAMinute => 'Mažiau nei minutė';

  @override
  String estimatedMinutes(int count) {
    return '~$count min.';
  }

  @override
  String estimatedHours(int count) {
    return '~$count val.';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Apytikriai liko: $time';
  }

  @override
  String get summarizingConversation => 'Sumuojamas pokalbis…\nTai gali užtrukti kelias sekundes';

  @override
  String get resummarizingConversation => 'Iš naujo sumuojamas pokalbis…\nTai gali užtrukti kelias sekundes';

  @override
  String get nothingInterestingRetry => 'Nieko įdomaus nerasta,\nar norite bandyti dar kartą?';

  @override
  String get noSummaryForConversation => 'Šiam pokalbiui\nsantraukos nėra.';

  @override
  String get unknownLocation => 'Nežinoma vieta';

  @override
  String get couldNotLoadMap => 'Nepavyko įkelti žemėlapio';

  @override
  String get triggerConversationIntegration => 'Paleisti pokalbio kūrimo integraciją';

  @override
  String get webhookUrlNotSet => 'Webhook URL nenustatytas';

  @override
  String get setWebhookUrlInSettings => 'Norėdami naudoti šią funkciją, nustatykite webhook URL kūrėjo nustatymuose.';

  @override
  String get sendWebUrl => 'Siųsti žiniatinklio URL';

  @override
  String get sendTranscript => 'Siųsti transkripciją';

  @override
  String get sendSummary => 'Siųsti santrauką';

  @override
  String get debugModeDetected => 'Aptiktas derinimo režimas';

  @override
  String get performanceReduced => 'Našumas gali būti sumažėjęs';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Automatiškai užsidaro po $seconds sekundžių';
  }

  @override
  String get modelRequired => 'Reikalingas modelis';

  @override
  String get downloadWhisperModel => 'Atsisiųskite whisper modelį, kad galėtumėte naudoti transkripcija įrenginyje';

  @override
  String get deviceNotCompatible => 'Jūsų įrenginys nesuderinamas su transkripcija įrenginyje';

  @override
  String get deviceRequirements => 'Jūsų įrenginys neatitinka transkripcijos įrenginyje reikalavimų.';

  @override
  String get willLikelyCrash => 'Įjungus tai tikriausiai programa užstrigs arba sustings.';

  @override
  String get transcriptionSlowerLessAccurate => 'Transkripcija bus žymiai lėtesnė ir mažiau tiksli.';

  @override
  String get proceedAnyway => 'Vis tiek tęsti';

  @override
  String get olderDeviceDetected => 'Aptiktas senesnis įrenginys';

  @override
  String get onDeviceSlower => 'Transkripcija įrenginyje šiame įrenginyje gali būti lėtesnė.';

  @override
  String get batteryUsageHigher => 'Baterijos naudojimas bus didesnis nei debesies transkripcijos.';

  @override
  String get considerOmiCloud => 'Apsvarstykite Omi Cloud naudojimą geresniam veikimui.';

  @override
  String get highResourceUsage => 'Didelis išteklių naudojimas';

  @override
  String get onDeviceIntensive => 'Transkripcija įrenginyje reikalauja daug skaičiavimo resursų.';

  @override
  String get batteryDrainIncrease => 'Akumuliatoriaus naudojimas žymiai padidės.';

  @override
  String get deviceMayWarmUp => 'Įrenginys gali įkaisti ilgesnio naudojimo metu.';

  @override
  String get speedAccuracyLower => 'Greitis ir tikslumas gali būti mažesni nei debesies modelių.';

  @override
  String get cloudProvider => 'Debesies tiekėjas';

  @override
  String get viewUsage => 'Peržiūrėti naudojimą';

  @override
  String get localProcessingInfo =>
      'Garsas apdorojamas vietoje. Veikia neprisijungus, privatiau, bet naudoja daugiau akumuliatoriaus.';

  @override
  String get model => 'Modelis';

  @override
  String get performanceWarning => 'Veikimo įspėjimas';

  @override
  String get largeModelWarning =>
      'Šis modelis yra didelis ir gali sukelti programos gedimą arba labai lėtą veikimą mobiliuosiuose įrenginiuose.\n\nRekomenduojama \"small\" arba \"base\".';

  @override
  String get usingNativeIosSpeech => 'Naudojamas vietinis iOS kalbos atpažinimas';

  @override
  String get noModelDownloadRequired =>
      'Bus naudojamas jūsų įrenginio kalbos variklis. Modelio atsisiuntimas nereikalingas.';

  @override
  String get modelReady => 'Modelis paruoštas';

  @override
  String get redownload => 'Atsisiųsti iš naujo';

  @override
  String get doNotCloseApp => 'Prašome neuždaryti programos.';

  @override
  String get downloading => 'Atsisiunčiama…';

  @override
  String get downloadModel => 'Atsisiųsti modelį';

  @override
  String estimatedSize(String size) {
    return 'Numatomas dydis: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Laisva vieta: $space';
  }

  @override
  String get notEnoughSpace => 'Įspėjimas: Nepakanka vietos!';

  @override
  String get download => 'Atsisiųsti';

  @override
  String downloadError(String error) {
    return 'Atsisiuntimo klaida: $error';
  }

  @override
  String get cancelled => 'Atšaukta';

  @override
  String get deviceNotCompatibleTitle => 'Įrenginys nesuderinamas';

  @override
  String get deviceNotMeetRequirements => 'Jūsų įrenginys neatitinka transkripcijos įrenginyje reikalavimų.';

  @override
  String get transcriptionSlowerOnDevice => 'Transkripcija įrenginyje gali būti lėtesnė šiame įrenginyje.';

  @override
  String get computationallyIntensive => 'Transkripcija įrenginyje reikalauja daug skaičiavimo resursų.';

  @override
  String get batteryDrainSignificantly => 'Baterijos išsikrovimas žymiai padidės.';

  @override
  String get audioProcessedLocally =>
      'Garsas apdorojamas vietoje. Veikia neprisijungus, privatiau, bet naudoja daugiau baterijos.';

  @override
  String get languageLabel => 'Kalba';

  @override
  String get modelLabel => 'Modelis';

  @override
  String get modelTooLargeWarning =>
      'Šis modelis yra didelis ir gali sukelti programos užstrigimą arba labai lėtą veikimą mobiliuosiuose įrenginiuose.\n\nRekomenduojama small arba base.';

  @override
  String get nativeEngineNoDownload =>
      'Bus naudojamas jūsų įrenginio vietinis kalbos variklis. Modelio atsisiuntimas nereikalingas.';

  @override
  String modelReadyWithName(String model) {
    return 'Modelis paruoštas ($model)';
  }

  @override
  String get reDownload => 'Atsisiųsti iš naujo';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Atsisiunčiamas $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Ruošiamas $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Atsisiuntimo klaida: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Numatomas dydis: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Laisva vieta: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Omi tiesioginė transkripcija sukurta realaus laiko pokalbiams ir pažymi, kas ką pasakė.';

  @override
  String get reset => 'Atstatyti';

  @override
  String get useTemplateFrom => 'Naudoti šabloną iš';

  @override
  String get selectProviderTemplate => 'Pasirinkite tiekėjo šabloną…';

  @override
  String get quicklyPopulateResponse => 'Greitai užpildyti žinomu tiekėjo atsakymo formatu';

  @override
  String get quicklyPopulateRequest => 'Greitai užpildyti žinomu tiekėjo užklausos formatu';

  @override
  String get invalidJsonError => 'Netinkamas JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Atsisiųsti modelį ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Modelis: $model';
  }

  @override
  String get device => 'Įrenginys';

  @override
  String get chatAssistantsTitle => 'Pokalbių asistentai';

  @override
  String get permissionReadConversations => 'Skaityti pokalbius';

  @override
  String get permissionReadMemories => 'Skaityti prisiminimus';

  @override
  String get permissionReadTasks => 'Skaityti užduotis';

  @override
  String get permissionCreateConversations => 'Kurti pokalbius';

  @override
  String get permissionCreateMemories => 'Kurti prisiminimus';

  @override
  String get permissionTypeAccess => 'Prieiga';

  @override
  String get permissionTypeCreate => 'Kurti';

  @override
  String get permissionTypeTrigger => 'Aktyviklis';

  @override
  String get permissionDescReadConversations => 'Ši programa gali pasiekti jūsų pokalbius.';

  @override
  String get permissionDescReadMemories => 'Ši programa gali pasiekti jūsų prisiminimus.';

  @override
  String get permissionDescReadTasks => 'Ši programa gali pasiekti jūsų užduotis.';

  @override
  String get permissionDescCreateConversations => 'Ši programa gali kurti naujus pokalbius.';

  @override
  String get permissionDescCreateMemories => 'Ši programa gali kurti naujus prisiminimus.';

  @override
  String get realtimeListening => 'Klausymasis realiu laiku';

  @override
  String get setupCompleted => 'Baigta';

  @override
  String get pleaseSelectRating => 'Pasirinkite įvertinimą';

  @override
  String get writeReviewOptional => 'Parašykite atsiliepimą (neprivaloma)';

  @override
  String get setupQuestionsIntro => 'Padėkite mums tobulinti Omi atsakydami į kelis klausimus. 👋';

  @override
  String get setupQuestionProfession => '1. Kuo užsiimate?';

  @override
  String get setupQuestionUsage => '2. Kur planuojate naudoti savo Omi?';

  @override
  String get setupQuestionAge => '3. Koks jūsų amžiaus intervalas?';

  @override
  String get setupAnswerAllQuestions => 'Jūs dar neatsakėte į visus klausimus\\! ✋';

  @override
  String get setupSkipHelp => 'Praleisti, nenoriu padėti :C';

  @override
  String get professionEntrepreneur => 'Verslininkas';

  @override
  String get professionSoftwareEngineer => 'Programuotojas';

  @override
  String get professionProductManager => 'Produkto vadovas';

  @override
  String get professionExecutive => 'Vadovas';

  @override
  String get professionSales => 'Pardavimai';

  @override
  String get professionStudent => 'Studentas';

  @override
  String get usageAtWork => 'Darbe';

  @override
  String get usageIrlEvents => 'Gyvuose renginiuose';

  @override
  String get usageOnline => 'Internete';

  @override
  String get usageSocialSettings => 'Socialinėje aplinkoje';

  @override
  String get usageEverywhere => 'Visur';

  @override
  String get customBackendUrlTitle => 'Pasirinktinis serverio URL';

  @override
  String get backendUrlLabel => 'Serverio URL';

  @override
  String get saveUrlButton => 'Išsaugoti URL';

  @override
  String get enterBackendUrlError => 'Įveskite serverio URL';

  @override
  String get urlMustEndWithSlashError => 'URL turi baigtis \"/\"';

  @override
  String get invalidUrlError => 'Įveskite tinkamą URL';

  @override
  String get backendUrlSavedSuccess => 'Serverio URL išsaugotas!';

  @override
  String get signInTitle => 'Prisijungti';

  @override
  String get signInButton => 'Prisijungti';

  @override
  String get enterEmailError => 'Įveskite savo el. paštą';

  @override
  String get invalidEmailError => 'Įveskite tinkamą el. paštą';

  @override
  String get enterPasswordError => 'Įveskite savo slaptažodį';

  @override
  String get passwordMinLengthError => 'Slaptažodis turi būti bent 8 simbolių';

  @override
  String get signInSuccess => 'Prisijungimas sėkmingas!';

  @override
  String get alreadyHaveAccountLogin => 'Jau turite paskyrą? Prisijunkite';

  @override
  String get emailLabel => 'El. paštas';

  @override
  String get passwordLabel => 'Slaptažodis';

  @override
  String get createAccountTitle => 'Sukurti paskyrą';

  @override
  String get nameLabel => 'Vardas';

  @override
  String get repeatPasswordLabel => 'Pakartokite slaptažodį';

  @override
  String get signUpButton => 'Registruotis';

  @override
  String get enterNameError => 'Įveskite savo vardą';

  @override
  String get passwordsDoNotMatch => 'Slaptažodžiai nesutampa';

  @override
  String get signUpSuccess => 'Registracija sėkminga!';

  @override
  String get loadingKnowledgeGraph => 'Įkeliamas žinių grafas…';

  @override
  String get noKnowledgeGraphYet => 'Dar nėra žinių grafo';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Kuriamas žinių grafas iš prisiminimų…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Jūsų žinių grafas bus sukurtas automatiškai, kai sukursite naujų prisiminimų.';

  @override
  String get buildGraphButton => 'Sukurti grafą';

  @override
  String get checkOutMyMemoryGraph => 'Pažiūrėkite mano atminties grafą!';

  @override
  String get getButton => 'Gauti';

  @override
  String openingApp(String appName) {
    return 'Atidaroma $appName…';
  }

  @override
  String get writeSomething => 'Parašykite ką nors';

  @override
  String get submitReply => 'Siųsti atsakymą';

  @override
  String get editYourReply => 'Redaguoti atsakymą';

  @override
  String get replyToReview => 'Atsakyti į atsiliepimą';

  @override
  String get rateAndReviewThisApp => 'Įvertinkite ir peržiūrėkite šią programėlę';

  @override
  String get noChangesInReview => 'Nėra atsiliepimo pakeitimų atnaujinti.';

  @override
  String get cantRateWithoutInternet => 'Negalima įvertinti programėlės be interneto ryšio.';

  @override
  String get appAnalytics => 'Programėlės analitika';

  @override
  String get learnMoreLink => 'sužinoti daugiau';

  @override
  String get moneyEarned => 'Uždirbti pinigai';

  @override
  String get writeYourReply => 'Rašykite savo atsakymą…';

  @override
  String get replySentSuccessfully => 'Atsakymas sėkmingai išsiųstas';

  @override
  String failedToSendReply(String error) {
    return 'Nepavyko išsiųsti atsakymo: $error';
  }

  @override
  String get send => 'Siųsti';

  @override
  String starFilter(int count) {
    return '$count žvaigždė';
  }

  @override
  String get noReviewsFound => 'Atsiliepimų nerasta';

  @override
  String get editReply => 'Redaguoti atsakymą';

  @override
  String get reply => 'Atsakyti';

  @override
  String starFilterLabel(int count) {
    return '$count žvaigždė';
  }

  @override
  String get sharePublicLink => 'Bendrinti viešą nuorodą';

  @override
  String get connectedKnowledgeData => 'Susieti žinių duomenys';

  @override
  String get enterName => 'Įveskite vardą';

  @override
  String get goal => 'TIKSLAS';

  @override
  String get tapToTrackThisGoal => 'Bakstelėkite, kad sektumėte šį tikslą';

  @override
  String get tapToSetAGoal => 'Bakstelėkite, kad nustatytumėte tikslą';

  @override
  String get processedConversations => 'Apdoroti pokalbiai';

  @override
  String get updatedConversations => 'Atnaujinti pokalbiai';

  @override
  String get newConversations => 'Nauji pokalbiai';

  @override
  String get summaryTemplate => 'Santraukos šablonas';

  @override
  String get suggestedTemplates => 'Siūlomi šablonai';

  @override
  String get otherTemplates => 'Kiti šablonai';

  @override
  String get availableTemplates => 'Galimi šablonai';

  @override
  String get getCreative => 'Būkite kūrybingi';

  @override
  String get defaultLabel => 'Numatytasis';

  @override
  String get lastUsedLabel => 'Paskutinis naudotas';

  @override
  String get setDefaultApp => 'Nustatyti numatytąją programą';

  @override
  String setDefaultAppContent(String appName) {
    return 'Ar nustatyti $appName kaip numatytąją santraukų programą?\n\nŠi programa bus automatiškai naudojama visoms būsimoms pokalbių santraukoms.';
  }

  @override
  String get setDefaultButton => 'Nustatyti numatytąją';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName nustatyta kaip numatytoji santraukų programa';
  }

  @override
  String get createCustomTemplate => 'Sukurti pasirinktinį šabloną';

  @override
  String get allTemplates => 'Visi šablonai';

  @override
  String failedToInstallApp(String appName) {
    return 'Nepavyko įdiegti $appName. Bandykite dar kartą.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Klaida diegiant $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Pažymėti kalbėtoją $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Asmuo su tokiu vardu jau egzistuoja.';

  @override
  String get selectYouFromList => 'Norėdami pažymėti save, pasirinkite \"Jūs\" iš sąrašo.';

  @override
  String get enterPersonsName => 'Įveskite asmens vardą';

  @override
  String get addPerson => 'Pridėti asmenį';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Pažymėti kitus šio kalbėtojo segmentus ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Pažymėti kitus segmentus';

  @override
  String get managePeople => 'Valdyti žmones';

  @override
  String get shareViaSms => 'Bendrinti per SMS';

  @override
  String get selectContactsToShareSummary => 'Pasirinkite kontaktus pokalbio santraukai bendrinti';

  @override
  String get searchContactsHint => 'Ieškoti kontaktų';

  @override
  String contactsSelectedCount(int count) {
    return '$count pasirinkta';
  }

  @override
  String get clearAllSelection => 'Išvalyti viską';

  @override
  String get selectContactsToShare => 'Pasirinkite kontaktus bendrinimui';

  @override
  String shareWithContactCount(int count) {
    return 'Bendrinti su $count kontaktu';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Bendrinti su $count kontaktais';
  }

  @override
  String get contactsPermissionRequired => 'Reikalingas kontaktų leidimas';

  @override
  String get contactsPermissionRequiredForSms => 'Norint bendrinti per SMS, reikalingas kontaktų leidimas';

  @override
  String get grantContactsPermissionForSms => 'Suteikite kontaktų leidimą, kad galėtumėte bendrinti per SMS';

  @override
  String get noContactsWithPhoneNumbers => 'Nerasta kontaktų su telefono numeriais';

  @override
  String get noContactsMatchSearch => 'Nėra kontaktų, atitinkančių jūsų paiešką';

  @override
  String get failedToLoadContacts => 'Nepavyko įkelti kontaktų';

  @override
  String get failedToPrepareConversationForSharing => 'Nepavyko paruošti pokalbio bendrinimui. Bandykite dar kartą.';

  @override
  String get couldNotOpenSmsApp => 'Nepavyko atidaryti SMS programos. Bandykite dar kartą.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Štai ką ką tik aptarėme: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item nukopijuota į iškarpinę';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Jungiamasi prie $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Prijungti prie $deviceName';
  }

  @override
  String get recordingDetails => 'Įrašo informacija';

  @override
  String get storageLocationSdCard => 'SD kortelė';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Telefonas';

  @override
  String get storageLocationPhoneMemory => 'Telefonas (atmintis)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Saugoma įrenginyje $deviceName';
  }

  @override
  String get transferring => 'Perkeliama…';

  @override
  String get transferRequired => 'Reikalingas perkėlimas';

  @override
  String get downloadingAudioFromSdCard => 'Atsisiunčiamas garsas iš jūsų įrenginio SD kortelės';

  @override
  String get transferRequiredDescription =>
      'Šis įrašas saugomas jūsų įrenginio SD kortelėje. Perkelkite jį į telefoną, kad galėtumėte paleisti arba bendrinti.';

  @override
  String get cancelTransfer => 'Atšaukti perkėlimą';

  @override
  String get transferToPhone => 'Perkelti į telefoną';

  @override
  String get privateAndSecureOnDevice => 'Išsaugota šiame telefone';

  @override
  String get recordingInfo => 'Įrašo informacija';

  @override
  String get transferInProgress => 'Vyksta perkėlimas…';

  @override
  String get shareRecording => 'Bendrinti įrašą';

  @override
  String get deleteRecordingConfirmation => 'Šio veiksmo negalima atšaukti.';

  @override
  String get recordingIdLabel => 'Įrašo ID';

  @override
  String get dateTimeLabel => 'Data ir laikas';

  @override
  String get durationLabel => 'Trukmė';

  @override
  String get audioFormatLabel => 'Garso formatas';

  @override
  String get storageLocationLabel => 'Saugojimo vieta';

  @override
  String get estimatedSizeLabel => 'Numatomas dydis';

  @override
  String get deviceModelLabel => 'Įrenginio modelis';

  @override
  String get deviceIdLabel => 'Įrenginio ID';

  @override
  String get statusLabel => 'Būsena';

  @override
  String get statusProcessed => 'Apdorota';

  @override
  String get statusUnprocessed => 'Neapdorota';

  @override
  String get transferCompleteMessage => 'Perkėlimas baigtas\\! Dabar galite paleisti šį įrašą.';

  @override
  String transferFailedMessage(String error) {
    return 'Perkėlimas nepavyko: $error';
  }

  @override
  String get transferCancelled => 'Perkėlimas atšauktas';

  @override
  String get bluetoothSyncEnabled => 'Bluetooth sinchronizavimas įjungtas';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s per BLE';

  @override
  String get bluetoothMethodDescription =>
      'Naudoja standartinį Bluetooth Low Energy ryšį. Lėčiau, bet neturi įtakos WiFi ryšiui.';

  @override
  String get selected => 'Pasirinkta';

  @override
  String get selectOption => 'Pasirinkti';

  @override
  String get lowBatteryAlertTitle => 'Įspėjimas apie senką bateriją';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Jūsų baterija yra $level%. Laikas įkrauti! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi yra visiškai įkrautas';

  @override
  String get batteryFullyChargedBody => 'Jūsų Omi įrenginys yra visiškai įkrautas. Galite jį atjungti!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Jūsų Omi įrenginys atsijungė';

  @override
  String get deviceDisconnectedNotificationBody => 'Prašome prisijungti iš naujo, kad galėtumėte toliau naudoti Omi.';

  @override
  String get firmwareUpdateAvailable => 'Yra programinės aparatinės įrangos atnaujinimas';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Jūsų Omi įrenginiui yra naujas programinės aparatinės įrangos atnaujinimas ($version). Ar norite atnaujinti dabar?';
  }

  @override
  String get later => 'Vėliau';

  @override
  String get appDeletedSuccessfully => 'Programa sėkmingai ištrinta';

  @override
  String get appDeleteFailed => 'Nepavyko ištrinti programos. Bandykite vėliau.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Programos matomumas sėkmingai pakeistas. Gali užtrukti kelias minutes.';

  @override
  String get errorActivatingAppIntegration =>
      'Klaida aktyvuojant programą. Jei tai integracijos programa, įsitikinkite, kad sąranka užbaigta.';

  @override
  String get errorUpdatingAppStatus => 'Atnaujinant programos būseną įvyko klaida.';

  @override
  String get calculatingETA => 'Skaičiuojama…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Liko apie $minutes minučių';
  }

  @override
  String get aboutAMinuteRemaining => 'Liko apie minutę';

  @override
  String get almostDone => 'Beveik baigta…';

  @override
  String get omiSays => 'Omi says';

  @override
  String get analyzingYourData => 'Analizuojami jūsų duomenys…';

  @override
  String migratingToProtection(String level) {
    return 'Migruojama į $level apsaugą…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Nėra duomenų migracijai. Užbaigiama…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Migruojama $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Visi objektai perkelti. Užbaigiama…';

  @override
  String get migrationErrorOccurred => 'Migracijos metu įvyko klaida. Bandykite dar kartą.';

  @override
  String get migrationComplete => 'Migracija baigta\\!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Jūsų duomenys dabar apsaugoti naujais $level nustatymais.';
  }

  @override
  String get chatsLowercase => 'pokalbiai';

  @override
  String get dataLowercase => 'duomenys';

  @override
  String get fallNotificationTitle => 'Oi';

  @override
  String get fallNotificationBody => 'Ar jūs nukritote?';

  @override
  String get importantConversationTitle => 'Svarbus pokalbis';

  @override
  String get importantConversationBody =>
      'Ką tik turėjote svarbų pokalbį. Bakstelėkite, kad pasidalintumėte santrauka.';

  @override
  String get templateName => 'Šablono pavadinimas';

  @override
  String get templateNameHint => 'pvz., Susitikimo užduočių ištrauktuvas';

  @override
  String get nameMustBeAtLeast3Characters => 'Pavadinimas turi būti bent 3 simbolių';

  @override
  String get conversationPromptHint =>
      'pvz., Ištraukite užduotis, priimtus sprendimus ir pagrindinius dalykus iš pokalbio.';

  @override
  String get pleaseEnterAppPrompt => 'Įveskite programėlės užuominą';

  @override
  String get promptMustBeAtLeast10Characters => 'Užuomina turi būti bent 10 simbolių';

  @override
  String get anyoneCanDiscoverTemplate => 'Bet kas gali atrasti jūsų šabloną';

  @override
  String get onlyYouCanUseTemplate => 'Tik jūs galite naudoti šį šabloną';

  @override
  String get generatingDescription => 'Generuojamas aprašymas…';

  @override
  String get creatingAppIcon => 'Kuriama programėlės piktograma…';

  @override
  String get installingApp => 'Diegiama programėlė…';

  @override
  String get appCreatedAndInstalled => 'Programėlė sukurta ir įdiegta!';

  @override
  String get appCreatedSuccessfully => 'Programėlė sėkmingai sukurta!';

  @override
  String get failedToCreateApp => 'Nepavyko sukurti programėlės. Bandykite dar kartą.';

  @override
  String get addAppSelectCoreCapability => 'Pasirinkite dar vieną pagrindinę galimybę savo programėlei';

  @override
  String get addAppSelectPaymentPlan => 'Pasirinkite mokėjimo planą ir įveskite savo programėlės kainą';

  @override
  String get addAppSelectCapability => 'Pasirinkite bent vieną galimybę savo programėlei';

  @override
  String get addAppSelectLogo => 'Pasirinkite logotipą savo programėlei';

  @override
  String get addAppEnterChatPrompt => 'Įveskite pokalbių užklausą savo programėlei';

  @override
  String get addAppEnterConversationPrompt => 'Įveskite pokalbio užklausą savo programėlei';

  @override
  String get addAppSelectTriggerEvent => 'Pasirinkite paleidimo įvykį savo programėlei';

  @override
  String get addAppEnterWebhookUrl => 'Įveskite webhook URL savo programėlei';

  @override
  String get addAppSelectCategory => 'Pasirinkite kategoriją savo programėlei';

  @override
  String get addAppFillRequiredFields => 'Teisingai užpildykite visus privalomus laukus';

  @override
  String get addAppUpdatedSuccess => 'Programėlė sėkmingai atnaujinta 🚀';

  @override
  String get addAppUpdateFailed => 'Atnaujinimas nepavyko. Bandykite vėliau';

  @override
  String get addAppSubmittedSuccess => 'Programėlė sėkmingai pateikta 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Klaida atidarant failų pasirinkiklį: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Klaida pasirenkant vaizdą: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Nuotraukų leidimas atmestas. Leiskite prieigą prie nuotraukų';

  @override
  String get addAppErrorSelectingImageRetry => 'Klaida pasirenkant vaizdą. Bandykite dar kartą.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Klaida pasirenkant miniatiūrą: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Klaida pasirenkant miniatiūrą. Bandykite dar kartą.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Kitų galimybių negalima pasirinkti su Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona negalima pasirinkti su kitomis galimybėmis';

  @override
  String get paymentFailedToFetchCountries => 'Nepavyko gauti palaikomų šalių. Bandykite vėliau.';

  @override
  String get paymentFailedToSetDefault => 'Nepavyko nustatyti numatytojo mokėjimo būdo. Bandykite vėliau.';

  @override
  String get paymentFailedToSavePaypal => 'Nepavyko išsaugoti PayPal duomenų. Bandykite vėliau.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Aktyvus';

  @override
  String get paymentStatusConnected => 'Prijungta';

  @override
  String get paymentStatusNotConnected => 'Neprijungta';

  @override
  String get paymentAppCost => 'Programėlės kaina';

  @override
  String get paymentEnterValidAmount => 'Įveskite galiojančią sumą';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Įveskite sumą, didesnę nei 0';

  @override
  String get paymentPlan => 'Mokėjimo planas';

  @override
  String get paymentNoneSelected => 'Nepasirinkta';

  @override
  String get aiGenPleaseEnterDescription => 'Įveskite programėlės aprašymą';

  @override
  String get aiGenCreatingAppIcon => 'Kuriama programėlės piktograma…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Įvyko klaida: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Programėlė sėkmingai sukurta!';

  @override
  String get aiGenFailedToCreateApp => 'Nepavyko sukurti programėlės';

  @override
  String get aiGenErrorWhileCreatingApp => 'Kuriant programėlę įvyko klaida';

  @override
  String get aiGenFailedToGenerateApp => 'Nepavyko sugeneruoti programėlės. Bandykite dar kartą.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Nepavyko iš naujo sugeneruoti piktogramos';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Pirmiausia sugeneruokite programėlę';

  @override
  String get nextButton => 'Toliau';

  @override
  String get connectOmiDevice => 'Prijungti Omi įrenginį';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Jūs keičiate savo Neribotą planą į $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Atnaujinimas suplanuotas\\! Jūsų mėnesinis planas tęsiasi iki atsiskaitymo laikotarpio pabaigos, tada automatiškai persijungia į metinį.';

  @override
  String get couldNotSchedulePlanChange => 'Nepavyko suplanuoti plano pakeitimo. Bandykite dar kartą.';

  @override
  String get subscriptionReactivatedDefault =>
      'Jūsų prenumerata buvo atnaujinta\\! Dabar mokėjimo nėra – jums bus išrašyta sąskaita jūsų dabartinio laikotarpio pabaigoje.';

  @override
  String get subscriptionSuccessfulCharged =>
      'Prenumerata sėkminga\\! Jums buvo nuskaičiuota už naują atsiskaitymo laikotarpį.';

  @override
  String get couldNotProcessSubscription => 'Nepavyko apdoroti prenumeratos. Bandykite dar kartą.';

  @override
  String get couldNotLaunchUpgradePage => 'Nepavyko atidaryti atnaujinimo puslapio. Bandykite dar kartą.';

  @override
  String get transcriptionJsonPlaceholder => 'Įklijuokite savo JSON konfigūraciją čia…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Klaida atidarant failų pasirinkiklį: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Klaida: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Pokalbiai sėkmingai sujungti';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count pokalbiai sėkmingai sujungti';
  }

  @override
  String get actionItemReminderTitle => 'Omi priminimas';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName atjungtas';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Prašome prisijungti iš naujo, kad galėtumėte toliau naudoti savo $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Prisijungti';

  @override
  String get onboardingYourName => 'Jūsų vardas';

  @override
  String get onboardingLanguage => 'Kalba';

  @override
  String get onboardingPermissions => 'Leidimai';

  @override
  String get onboardingComplete => 'Baigta';

  @override
  String get onboardingWelcomeToOmi => 'Sveiki atvykę į Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Papasakokite apie save';

  @override
  String get onboardingYoureAllSet => 'Viskas paruošta';

  @override
  String get searchTranscriptOrSummary => 'Ieškoti transkripcijoje ar santraukoje';

  @override
  String get appNotAvailable => 'Oi! Atrodo, kad ieškoma programėlė nepasiekiama.';

  @override
  String get failedToConnectTodoist => 'Nepavyko prisijungti prie Todoist';

  @override
  String get failedToConnectAsana => 'Nepavyko prisijungti prie Asana';

  @override
  String get failedToConnectGoogleTasks => 'Nepavyko prisijungti prie Google Tasks';

  @override
  String get failedToConnectClickUp => 'Nepavyko prisijungti prie ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Nepavyko prisijungti prie $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Sėkmingai prisijungta prie Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Nepavyko prisijungti prie Todoist. Bandykite dar kartą.';

  @override
  String get successfullyConnectedAsana => 'Sėkmingai prisijungta prie Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Nepavyko prisijungti prie Asana. Bandykite dar kartą.';

  @override
  String get successfullyConnectedGoogleTasks => 'Sėkmingai prisijungta prie Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Nepavyko prisijungti prie Google Tasks. Bandykite dar kartą.';

  @override
  String get successfullyConnectedClickUp => 'Sėkmingai prisijungta prie ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Nepavyko prisijungti prie ClickUp. Bandykite dar kartą.';

  @override
  String get successfullyConnectedNotion => 'Sėkmingai prisijungta prie Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Nepavyko atnaujinti Notion ryšio būsenos.';

  @override
  String get successfullyConnectedGoogle => 'Sėkmingai prisijungta prie Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Nepavyko atnaujinti Google ryšio būsenos.';

  @override
  String get successfullyConnectedWhoop => 'Sėkmingai prisijungta prie Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Nepavyko atnaujinti Whoop ryšio būsenos.';

  @override
  String get successfullyConnectedGitHub => 'Sėkmingai prisijungta prie GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Nepavyko atnaujinti GitHub ryšio būsenos.';

  @override
  String get authFailedToSignInWithGoogle => 'Nepavyko prisijungti su Google, bandykite dar kartą.';

  @override
  String get authenticationFailed => 'Autentifikacija nepavyko. Bandykite dar kartą.';

  @override
  String get authFailedToSignInWithApple => 'Nepavyko prisijungti su Apple, bandykite dar kartą.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Prisijungti su Apple nepavyko. Bandykite dar kartą arba tęskite su Google.';

  @override
  String get authFailedToRetrieveToken => 'Nepavyko gauti Firebase žetono, bandykite dar kartą.';

  @override
  String get authUnexpectedErrorFirebase => 'Netikėta klaida prisijungiant, Firebase klaida, bandykite dar kartą.';

  @override
  String get authUnexpectedError => 'Netikėta klaida prisijungiant, bandykite dar kartą';

  @override
  String get accountSignInMethods => 'Prisijungimo būdai';

  @override
  String get accountAddSignInMethod => 'Pridėti prisijungimo būdą';

  @override
  String get accountAddSignInMethodDetails =>
      'Pridėkite prisijungimo prie šios Omi paskyros būdą. Jūsų planas, įrašai ir integracijos liks šioje paskyroje.';

  @override
  String get accountSignInConflictTitle => 'Šis prisijungimo būdas susietas su kita paskyra';

  @override
  String get accountSignInConflictDetails =>
      'Vis dar esate prisijungę prie šios paskyros. Kiekvienoje Omi paskyroje lieka jos planas, įrašai ir integracijos.';

  @override
  String get accountSignInMethodAdded => 'Prisijungimo būdas pridėtas';

  @override
  String get authFailedToLinkGoogle => 'Nepavyko susieti su Google, bandykite dar kartą.';

  @override
  String get authFailedToLinkApple => 'Nepavyko susieti su Apple, bandykite dar kartą.';

  @override
  String get onboardingBluetoothRequired => 'Norint prisijungti prie įrenginio, reikalingas Bluetooth leidimas.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Bluetooth leidimas atmestas. Suteikite leidimą Sistemos nuostatose.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Bluetooth leidimo būsena: $status. Patikrinkite Sistemos nuostatas.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Nepavyko patikrinti Bluetooth leidimo: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Pranešimų leidimas atmestas. Suteikite leidimą Sistemos nuostatose.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Pranešimų leidimas atmestas. Suteikite leidimą Sistemos nuostatos > Pranešimai.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Pranešimų leidimo būsena: $status. Patikrinkite Sistemos nuostatas.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Nepavyko patikrinti pranešimų leidimo: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Suteikite vietos leidimą Nustatymai > Privatumas ir sauga > Vietos paslaugos';

  @override
  String get onboardingMicrophoneRequired => 'Įrašymui reikalingas mikrofono leidimas.';

  @override
  String get onboardingMicrophoneDenied =>
      'Mikrofono leidimas atmestas. Suteikite leidimą Sistemos nuostatos > Privatumas ir sauga > Mikrofonas.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Mikrofono leidimo būsena: $status. Patikrinkite Sistemos nuostatas.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Nepavyko patikrinti mikrofono leidimo: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Sistemos garso įrašymui reikalingas ekrano fiksavimo leidimas.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Ekrano fiksavimo leidimas atmestas. Suteikite leidimą Sistemos nuostatos > Privatumas ir sauga > Ekrano įrašymas.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Ekrano fiksavimo leidimo būsena: $status. Patikrinkite Sistemos nuostatas.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Nepavyko patikrinti ekrano fiksavimo leidimo: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'Naršyklės susitikimų aptikimui reikalingas prieinamumo leidimas.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Prieinamumo leidimo būsena: $status. Patikrinkite Sistemos nuostatas.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Nepavyko patikrinti prieinamumo leidimo: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Kameros fiksavimas šioje platformoje nepasiekiamas';

  @override
  String get msgCameraPermissionDenied => 'Kameros leidimas atmestas. Leiskite prieigą prie kameros';

  @override
  String msgCameraAccessError(String error) {
    return 'Klaida prisijungiant prie kameros: $error';
  }

  @override
  String get msgPhotoError => 'Klaida fotografuojant. Bandykite dar kartą.';

  @override
  String get msgMaxImagesLimit => 'Galite pasirinkti tik iki 4 paveikslėlių';

  @override
  String msgFilePickerError(String error) {
    return 'Klaida atidarant failų pasirinkiklį: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Klaida renkantis paveikslėlius: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Nuotraukų leidimas atmestas. Leiskite prieigą prie nuotraukų, kad galėtumėte pasirinkti paveikslėlius';

  @override
  String get msgSelectImagesGenericError => 'Klaida renkantis paveikslėlius. Bandykite dar kartą.';

  @override
  String get msgMaxFilesLimit => 'Galite pasirinkti tik iki 4 failų';

  @override
  String msgSelectFilesError(String error) {
    return 'Klaida renkantis failus: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Klaida renkantis failus. Bandykite dar kartą.';

  @override
  String get msgUploadFileFailed => 'Failo įkėlimas nepavyko, bandykite vėliau';

  @override
  String get msgReadingMemories => 'Skaitomi jūsų prisiminimai…';

  @override
  String get msgLearningMemories => 'Mokomasi iš jūsų prisiminimų…';

  @override
  String get msgUploadAttachedFileFailed => 'Nepavyko įkelti pridėto failo.';

  @override
  String captureRecordingError(String error) {
    return 'Įrašymo metu įvyko klaida: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Įrašymas sustabdytas: $reason. Gali tekti iš naujo prijungti išorinius ekranus arba paleisti įrašymą iš naujo.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Reikalingas mikrofono leidimas';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Suteikite mikrofono leidimą Sistemos nuostatose';

  @override
  String get captureScreenRecordingPermissionRequired => 'Reikalingas ekrano įrašymo leidimas';

  @override
  String get captureDisplayDetectionFailed => 'Ekrano aptikimas nepavyko. Įrašymas sustabdytas.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Neteisingas garso baitų webhook URL';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Neteisingas realaus laiko transkripcijos webhook URL';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Neteisingas sukurto pokalbio webhook URL';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Neteisingas dienos santraukos webhook URL';

  @override
  String get devModeSettingsSaved => 'Nustatymai išsaugoti!';

  @override
  String get voiceFailedToTranscribe => 'Nepavyko transkribuoti garso';

  @override
  String get pdfTranscriptExport => 'Transkripcijos eksportas';

  @override
  String get pdfConversationExport => 'Pokalbio eksportas';

  @override
  String pdfTitleLabel(String title) {
    return 'Pavadinimas: $title';
  }

  @override
  String get conversationNewIndicator => 'Naujas';

  @override
  String conversationPhotosCount(int count) {
    return '$count nuotraukos';
  }

  @override
  String get mergingStatus => 'Sujungiama…';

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
    return '$count val';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count val';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours val $mins min';
  }

  @override
  String timeDaySingular(int count) {
    return '$count diena';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count dienos';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days dienos $hours val';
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
    return '${count}v';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '${hours}v ${mins}m';
  }

  @override
  String get moveToFolder => 'Perkelti į aplanką';

  @override
  String get noFoldersAvailable => 'Nėra pasiekiamų aplankų';

  @override
  String get newFolder => 'Naujas aplankas';

  @override
  String get color => 'Spalva';

  @override
  String get waitingForDevice => 'Laukiama įrenginio…';

  @override
  String get saySomething => 'Pasakykite ką nors…';

  @override
  String get initialisingSystemAudio => 'Inicijuojamas sistemos garsas';

  @override
  String get stopRecording => 'Sustabdyti įrašymą';

  @override
  String get continueRecording => 'Tęsti įrašymą';

  @override
  String get initialisingRecorder => 'Inicijuojamas diktofonas';

  @override
  String get pauseRecording => 'Pristabdyti įrašymą';

  @override
  String get resumeRecording => 'Tęsti įrašymą';

  @override
  String get noDailyRecapsYet => 'Dar nėra dienos santraukų';

  @override
  String get dailyRecapsDescription => 'Jūsų dienos santraukos bus rodomos čia, kai bus sukurtos';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Aptiktas didelis laiko tarpas ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Aptikti dideli laiko tarpai ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health nepasiekiama šiame įrenginyje';

  @override
  String get downloadAudio => 'Atsisiųsti garsą';

  @override
  String get audioDownloadSuccess => 'Garsas sėkmingai atsisiųstas';

  @override
  String get audioDownloadFailed => 'Nepavyko atsisiųsti garso';

  @override
  String get downloadingAudio => 'Atsisiunčiamas garsas…';

  @override
  String get shareAudio => 'Bendrinti garsą';

  @override
  String get preparingAudio => 'Ruošiamas garsas';

  @override
  String get gettingAudioFiles => 'Gaunami garso failai…';

  @override
  String get downloadingAudioProgress => 'Atsisiunčiamas garsas';

  @override
  String get processingAudio => 'Apdorojamas garsas';

  @override
  String get combiningAudioFiles => 'Sujungiami garso failai…';

  @override
  String get audioReady => 'Garsas paruoštas';

  @override
  String get openingShareSheet => 'Atidaromas bendrinimo lapas…';

  @override
  String get audioShareFailed => 'Bendrinimas nepavyko';

  @override
  String get dailyRecaps => 'Dienos Apžvalgos';

  @override
  String get removeFilter => 'Pašalinti Filtrą';

  @override
  String get categoryConversationAnalysis => 'Pokalbių analizė';

  @override
  String get categoryHealth => 'Sveikata';

  @override
  String get categoryEducation => 'Švietimas';

  @override
  String get categoryCommunication => 'Komunikacija';

  @override
  String get categoryEmotionalSupport => 'Emocinė parama';

  @override
  String get categoryProductivity => 'Produktyvumas';

  @override
  String get categoryEntertainment => 'Pramogos';

  @override
  String get categoryFinancial => 'Finansai';

  @override
  String get categoryTravel => 'Kelionės';

  @override
  String get categorySafety => 'Saugumas';

  @override
  String get categoryShopping => 'Apsipirkimas';

  @override
  String get categorySocial => 'Socialinis';

  @override
  String get categoryNews => 'Naujienos';

  @override
  String get categoryUtilities => 'Įrankiai';

  @override
  String get categoryOther => 'Kita';

  @override
  String get capabilityChat => 'Pokalbis';

  @override
  String get capabilityConversations => 'Pokalbiai';

  @override
  String get capabilityExternalIntegration => 'Išorinė integracija';

  @override
  String get capabilityNotification => 'Pranešimas';

  @override
  String get triggerAudioBytes => 'Garso baitai';

  @override
  String get triggerConversationCreation => 'Pokalbio kūrimas';

  @override
  String get triggerTranscriptProcessed => 'Transkripcija apdorota';

  @override
  String get actionCreateConversations => 'Kurti pokalbius';

  @override
  String get actionCreateMemories => 'Kurti prisiminimus';

  @override
  String get actionReadConversations => 'Skaityti pokalbius';

  @override
  String get actionReadMemories => 'Skaityti prisiminimus';

  @override
  String get actionReadTasks => 'Skaityti užduotis';

  @override
  String get scopeUserName => 'Vartotojo vardas';

  @override
  String get scopeUserFacts => 'Vartotojo faktai';

  @override
  String get scopeUserConversations => 'Vartotojo pokalbiai';

  @override
  String get scopeUserChat => 'Vartotojo pokalbis';

  @override
  String get capabilitySummary => 'Santrauka';

  @override
  String get capabilityFeatured => 'Rekomenduojami';

  @override
  String get capabilityTasks => 'Užduotys';

  @override
  String get capabilityIntegrations => 'Integracijos';

  @override
  String get categoryProductivityLifestyle => 'Produktyvumas ir gyvenimo būdas';

  @override
  String get categorySocialEntertainment => 'Socialinis ir pramogos';

  @override
  String get categoryProductivityTools => 'Produktyvumo įrankiai';

  @override
  String get categoryPersonalWellness => 'Asmeninė gerovė';

  @override
  String get rating => 'Įvertinimas';

  @override
  String get categories => 'Kategorijos';

  @override
  String get sortBy => 'Rūšiuoti';

  @override
  String get highestRating => 'Aukščiausias įvertinimas';

  @override
  String get lowestRating => 'Žemiausias įvertinimas';

  @override
  String get resetFilters => 'Atstatyti filtrus';

  @override
  String get applyFilters => 'Taikyti filtrus';

  @override
  String get mostInstalls => 'Daugiausia įdiegimų';

  @override
  String get couldNotOpenUrl => 'Nepavyko atidaryti URL. Bandykite dar kartą.';

  @override
  String get newTask => 'Nauja užduotis';

  @override
  String get viewAll => 'Peržiūrėti viską';

  @override
  String get expand => 'Išskleisti';

  @override
  String get addTask => 'Pridėti užduotį';

  @override
  String get addMcpServer => 'Pridėti MCP serverį';

  @override
  String get connectExternalAiTools => 'Prijungti išorinius AI įrankius';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return 'Sėkmingai prijungta $count įrankių';
  }

  @override
  String get mcpSignInNeeded => 'Šiam ryšiui reikia prisijungti iš naujo.';

  @override
  String get mcpConnectionFailed => 'Nepavyko prisijungti prie MCP serverio';

  @override
  String get authorizingMcpServer => 'Autorizuojama…';

  @override
  String get whereDidYouHearAboutOmi => 'Kaip mus radote?';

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
  String get friendWordOfMouth => 'Draugas';

  @override
  String get otherSource => 'Kita';

  @override
  String get pleaseSpecify => 'Prašome patikslinti';

  @override
  String get event => 'Renginys';

  @override
  String get coworker => 'Bendradarbis';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Garso failas nepasiekiamas atkūrimui';

  @override
  String get audioPlaybackFailed => 'Nepavyksta atkurti garso. Failas gali būti pažeistas arba trūkstamas.';

  @override
  String get connectionGuide => 'Prisijungimo vadovas';

  @override
  String get iveDoneThis => 'Tai padariau';

  @override
  String get pairNewDevice => 'Susieti naują įrenginį';

  @override
  String get dontSeeYourDevice => 'Nematote savo įrenginio?';

  @override
  String get reportAnIssue => 'Pranešti apie problemą';

  @override
  String get pairingTitleOmi => 'Įjunkite Omi';

  @override
  String get pairingDescOmi =>
      'Spauskite mygtuką, kol Omi suvibruos. Raudona lemputė reiškia, kad įrenginys įjungtas ir paruoštas susieti.';

  @override
  String get pairingTitleOmiDevkit => 'Įjunkite Omi DevKit susiejimo režimą';

  @override
  String get pairingDescOmiDevkit =>
      'Paspauskite mygtuką vieną kartą, kad įjungtumėte. LED mirksės violetine spalva susiejimo režimu.';

  @override
  String get pairingTitleOmiGlass => 'Įjunkite Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Paspauskite ir palaikykite šoninį mygtuką 3 sekundes, kad įjungtumėte.';

  @override
  String get pairingTitlePlaudNote => 'Įjunkite Plaud Note susiejimo režimą';

  @override
  String get pairingDescPlaudNote =>
      'Paspauskite ir palaikykite šoninį mygtuką 2 sekundes. Raudonas LED mirksės, kai bus paruoštas susiejimui.';

  @override
  String get pairingTitleBee => 'Įjunkite Bee susiejimo režimą';

  @override
  String get pairingDescBee => 'Paspauskite mygtuką 5 kartus iš eilės. Šviesa pradės mirksėti mėlynai ir žaliai.';

  @override
  String get pairingTitleLimitless => 'Įjunkite Limitless susiejimo režimą';

  @override
  String get pairingDescLimitless =>
      'Kai matoma bet kokia šviesa, paspauskite vieną kartą, tada paspauskite ir palaikykite, kol įrenginys parodys rožinę šviesą, tada atleiskite.';

  @override
  String get pairingTitleFriendPendant => 'Įjunkite Friend Pendant susiejimo režimą';

  @override
  String get pairingDescFriendPendant =>
      'Paspauskite mygtuką ant pakabuko, kad jį įjungtumėte. Jis automatiškai persijungs į susiejimo režimą.';

  @override
  String get pairingTitleFieldy => 'Įjunkite Fieldy susiejimo režimą';

  @override
  String get pairingDescFieldy => 'Paspauskite ir palaikykite įrenginį, kol pasirodys šviesa, kad jį įjungtumėte.';

  @override
  String get pairingTitleAppleWatch => 'Prijunkite Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Įdiekite ir atidarykite Omi programėlę savo Apple Watch, tada bakstelėkite Prisijungti programėlėje.';

  @override
  String get pairingTitleNeoOne => 'Įjunkite Neo One susiejimo režimą';

  @override
  String get pairingDescNeoOne =>
      'Paspauskite ir palaikykite maitinimo mygtuką, kol LED pradės mirksėti. Įrenginys bus aptinkamas.';

  @override
  String get downloadingFromDevice => 'Atsisiunčiama iš įrenginio';

  @override
  String get reconnectingToInternet => 'Jungiamasi prie interneto iš naujo…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Įkeliama $current iš $total';
  }

  @override
  String get processingOnServer => 'Apdorojama serveryje…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Apdorojama… $current/$total segmentų';
  }

  @override
  String get processedStatus => 'Apdorota';

  @override
  String get corruptedStatus => 'Sugadinta';

  @override
  String nPending(int count) {
    return '$count laukiančių';
  }

  @override
  String nProcessed(int count) {
    return '$count apdorotų';
  }

  @override
  String get synced => 'Sinchronizuota';

  @override
  String get noPendingRecordings => 'Nėra laukiančių įrašų';

  @override
  String get noProcessedRecordings => 'Dar nėra apdorotų įrašų';

  @override
  String get pending => 'Laukiama';

  @override
  String whatsNewInVersion(String version) {
    return 'Kas naujo $version';
  }

  @override
  String get addToYourTaskList => 'Pridėti prie užduočių sąrašo?';

  @override
  String get failedToCreateShareLink => 'Nepavyko sukurti bendrinimo nuorodos';

  @override
  String get deleteGoal => 'Ištrinti tikslą';

  @override
  String get deviceUpToDate => 'Jūsų įrenginys yra atnaujintas';

  @override
  String get wifiConfiguration => 'WiFi konfigūracija';

  @override
  String get wifiConfigurationSubtitle =>
      'Įveskite WiFi prisijungimo duomenis, kad įrenginys galėtų atsisiųsti programinę įrangą.';

  @override
  String get networkNameSsid => 'Tinklo pavadinimas (SSID)';

  @override
  String get enterWifiNetworkName => 'Įveskite WiFi tinklo pavadinimą';

  @override
  String get enterWifiPassword => 'Įveskite WiFi slaptažodį';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Štai ką žinau apie tave';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'Šis žemėlapis atnaujinamas, kai Omi mokosi iš jūsų pokalbių.';

  @override
  String get apiEnvironment => 'API aplinka';

  @override
  String get production => 'Gamyba';

  @override
  String get staging => 'Testavimo aplinka';

  @override
  String get switchRequiresRestart => 'Perjungimui reikia iš naujo paleisti programėlę';

  @override
  String get switchApiConfirmTitle => 'Perjungti API aplinką';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Perjungti į $environment? Turėsite uždaryti ir vėl atidaryti programėlę, kad pakeitimai įsigaliotų.';
  }

  @override
  String get switchAndRestart => 'Perjungti';

  @override
  String get stagingDisclaimer =>
      'Testavimo aplinka gali būti nestabili, turėti nenuoseklų veikimą ir duomenys gali būti prarasti. Tik testavimui.';

  @override
  String get apiEnvSavedRestartRequired =>
      'Išsaugota. Uždarykite ir vėl atidarykite programėlę, kad pritaikytumėte pakeitimus.';

  @override
  String get shared => 'Bendrinamas';

  @override
  String get onlyYouCanSeeConversation => 'Tik jūs galite matyti šį pokalbį';

  @override
  String get anyoneWithLinkCanView => 'Bet kas, turintis nuorodą, gali peržiūrėti';

  @override
  String get tasksCleanTodayTitle => 'Išvalyti šiandienos užduotis?';

  @override
  String get tasksCleanTodayMessage => 'Bus pašalinti tik terminai';

  @override
  String get tasksOverdue => 'Vėluojančios';

  @override
  String get phoneCallsWithOmi => 'Skambuciai su Omi';

  @override
  String get phoneCallsSubtitle => 'Skambinkite su transkripcija realiu laiku';

  @override
  String get phoneSetupStep1Title => 'Patvirtinkite savo telefono numeri';

  @override
  String get phoneSetupStep1Subtitle => 'Paskambinsime jums patvirtinti';

  @override
  String get phoneSetupStep2Title => 'Iveskite patvirtinimo koda';

  @override
  String get phoneSetupStep2Subtitle => 'Trumpas kodas, kuri ivesite skambuchio metu';

  @override
  String get phoneSetupStep3Title => 'Pradekite skambinti savo kontaktams';

  @override
  String get phoneSetupStep3Subtitle => 'Su integruota tiesioginee transkripcija';

  @override
  String get phoneGetStarted => 'Pradeti';

  @override
  String get callRecordingConsentDisclaimer => 'Skambuciu irasymas gali reikalauti sutikimo jusu jurisdikcijoje';

  @override
  String get enterYourNumber => 'Iveskite savo numeri';

  @override
  String get phoneNumberCallerIdHint => 'Po patvirtinimo tai taps jusu skambintojo ID';

  @override
  String get phoneNumberHint => 'Telefono numeris';

  @override
  String get failedToStartVerification => 'Nepavyko pradeti patvirtinimo';

  @override
  String get phoneContinue => 'Testi';

  @override
  String get verifyYourNumber => 'Patvirtinkite savo numeri';

  @override
  String get answerTheCallFrom => 'Atsiliepkite i skambutai is';

  @override
  String get onTheCallEnterThisCode => 'Skambuchio metu iveskite si koda';

  @override
  String get followTheVoiceInstructions => 'Sekite balso instrukcijas';

  @override
  String get statusCalling => 'Skambinama…';

  @override
  String get statusCallInProgress => 'Skambutis vyksta';

  @override
  String get statusVerifiedLabel => 'Patvirtinta';

  @override
  String get statusCallMissed => 'Praleistas skambutis';

  @override
  String get statusTimedOut => 'Laikas baigesi';

  @override
  String get phoneTryAgain => 'Bandyti dar karta';

  @override
  String get phonePageTitle => 'Telefonas';

  @override
  String get phoneContactsTab => 'Kontaktai';

  @override
  String get phoneKeypadTab => 'Klaviatura';

  @override
  String get grantContactsAccess => 'Suteikite prieiga prie kontaktu';

  @override
  String get phoneAllow => 'Leisti';

  @override
  String get phoneSearchHint => 'Ieskoti';

  @override
  String get phoneNoContactsFound => 'Kontaktu nerasta';

  @override
  String get phoneEnterNumber => 'Iveskite numeri';

  @override
  String get failedToStartCall => 'Nepavyko pradeti skambutai';

  @override
  String get callStateConnecting => 'Jungiamasi…';

  @override
  String get callStateRinging => 'Skamba…';

  @override
  String get callStateEnded => 'Skambutis baigtas';

  @override
  String get callStateFailed => 'Skambutis nepavyko';

  @override
  String get transcriptPlaceholder => 'Transkripcija bus rodoma cia…';

  @override
  String get phoneUnmute => 'Ijungti garsa';

  @override
  String get phoneMute => 'Nutildyti';

  @override
  String get phoneSpeaker => 'Garsiakalbis';

  @override
  String get phoneEndCall => 'Baigti';

  @override
  String get phoneCallSettingsTitle => 'Skambuciu nustatymai';

  @override
  String get showPhoneCallButtonTitle => 'Rodyti skambučio mygtuką';

  @override
  String get showPhoneCallButtonDesc => 'Rodyti telefono skambučio mygtuką pradiniame ekrane';

  @override
  String get yourVerifiedNumbers => 'Jusu patvirtinti numeriai';

  @override
  String get verifiedNumbersDescription => 'Kai skambinate kam nors, jie matys si numeri';

  @override
  String get noVerifiedNumbers => 'Nera patvirtintu numeriu';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Istrinti $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Turesite patvirtinti is naujo, kad galetumete skambinti';

  @override
  String get phoneDeleteButton => 'Istrinti';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Patvirtinta pries ${minutes}min';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Patvirtinta pries ${hours}val';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Patvirtinta pries ${days}d';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Patvirtinta $date';
  }

  @override
  String get verifiedFallback => 'Patvirtinta';

  @override
  String get callAlreadyInProgress => 'Skambutis jau vyksta';

  @override
  String get failedToGetCallToken => 'Nepavyko gauti zymeklio. Pirma patvirtinkite savo numeri.';

  @override
  String get failedToInitializeCallService => 'Nepavyko inicializuoti skambuciu paslaugos';

  @override
  String get speakerLabelYou => 'Jus';

  @override
  String get speakerLabelUnknown => 'Nezinomas';

  @override
  String get showDailyScoreOnHomepage => 'Rodyti dienos balą pagrindiniame puslapyje';

  @override
  String get showTasksOnHomepage => 'Rodyti užduotis pagrindiniame puslapyje';

  @override
  String get phoneCallsUnlimitedOnly => 'Telefono skambučiai per Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Skambinkite per Omi ir gaukite transkripcijas realiu laiku, automatinius santraukas ir daugiau.';

  @override
  String get phoneCallsUpsellFeature1 => 'Kiekvieno skambučio transkripcija realiu laiku';

  @override
  String get phoneCallsUpsellFeature2 => 'Automatinės skambučių santraukos ir užduotys';

  @override
  String get phoneCallsUpsellFeature3 => 'Gavėjai mato jūsų tikrąjį numerį, ne atsitiktinį';

  @override
  String get phoneCallsUpgradeButton => 'Atnaujinti iki Neriboto';

  @override
  String get phoneCallsMaybeLater => 'Gal vėliau';

  @override
  String get deleteSynced => 'Ištrinti sinchronizuotus';

  @override
  String get deletePending => 'Ištrinti laukiančius';

  @override
  String get deleteAll => 'Ištrinti viską';

  @override
  String nFiles(int count) {
    return '$count įrašų';
  }

  @override
  String get manageStorage => 'Tvarkyti saugyklą';

  @override
  String get phoneKeypad => 'Klaviatūra';

  @override
  String get phoneHideKeypad => 'Slėpti klaviatūrą';

  @override
  String get fairUsePolicy => 'Sąžiningas naudojimas';

  @override
  String get fairUseLoadError => 'Nepavyko įkelti sąžiningo naudojimo būsenos. Bandykite dar kartą.';

  @override
  String get fairUseStatusNormal => 'Jūsų naudojimas yra normaliose ribose.';

  @override
  String get fairUseStageNormal => 'Normalus';

  @override
  String get fairUseStageWarning => 'Įspėjimas';

  @override
  String get fairUseStageThrottle => 'Apribotas';

  @override
  String get fairUseStageRestrict => 'Užblokuotas';

  @override
  String get fairUseSpeechUsage => 'Kalbos naudojimas';

  @override
  String get fairUseToday => 'Šiandien';

  @override
  String get fairUse3Day => '3 dienų slankus';

  @override
  String get fairUseWeekly => 'Savaitinis slankus';

  @override
  String get fairUseAboutTitle => 'Apie sąžiningą naudojimą';

  @override
  String get fairUseAboutBody =>
      'Omi sukurtas asmeniniams pokalbiams, susitikimams ir tiesioginei sąveikai. Naudojimas matuojamas pagal laiką, praleistą kalbant, o ne prisijungus. Jei jūsų naudojimas gerokai viršija įprastą asmeninį naudojimą, pirmiausia gausite įspėjimą. Nuolatinis intensyvus naudojimas gali sulėtinti arba apriboti transkribavimą.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef nukopijuota';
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
  String get transcriptionPaused => 'Įrašoma, jungiamasi iš naujo';

  @override
  String get transcriptionPausedReconnecting => 'Vis dar įrašoma — jungiamasi prie transkripcijos…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Sąžiningas naudojimas: $status';
  }

  @override
  String get improveConnectionTitle => 'Pagerinti ryšį';

  @override
  String get improveConnectionContent =>
      'Patobulinome, kaip Omi lieka prisijungęs prie jūsų įrenginio. Norėdami tai aktyvuoti, eikite į įrenginio informacijos puslapį, bakstelėkite \"Atjungti įrenginį\" ir vėl susiekite savo įrenginį.';

  @override
  String get improveConnectionAction => 'Supratau';

  @override
  String clockSkewWarning(int minutes) {
    return 'Jūsų įrenginio laikrodis skiriasi ~$minutes min. Patikrinkite datos ir laiko nustatymus.';
  }

  @override
  String get omisStorage => 'Omi saugykla';

  @override
  String get phoneStorage => 'Telefono saugykla';

  @override
  String get cloudStorage => 'Debesų saugykla';

  @override
  String get howSyncingWorks => 'Kaip veikia sinchronizavimas';

  @override
  String get noSyncedRecordings => 'Dar nėra sinchronizuotų įrašų';

  @override
  String get recordingsSyncAutomatically => 'Įrašai sinchronizuojami automatiškai — jokių veiksmų nereikia.';

  @override
  String get filesDownloadedUploadedNextTime => 'Jau atsisiųsti failai bus įkelti kitą kartą.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count pokalbių sukurta',
      one: '1 pokalbis sukurtas',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Bakstelėkite, kad pamatytumėte';

  @override
  String get syncFailed => 'Sinchronizavimas nepavyko';

  @override
  String get keepSyncing => 'Tęsti sinchronizavimą';

  @override
  String get cancelSyncQuestion => 'Atšaukti sinchronizavimą?';

  @override
  String get phoneStorageDesc =>
      'Kai Omi vėl prisijungia, įrašai automatiškai perkeliami į jūsų telefoną prieš įkėlimą.';

  @override
  String get cloudStorageDesc =>
      'Įkėlus, jūsų įrašai apdorojami ir transkribuojami. Pokalbiai bus prieinami per minutę.';

  @override
  String get tipKeepPhoneNearby => 'Laikykite telefoną šalia greitesniam sinchronizavimui';

  @override
  String get tipStableInternet => 'Stabilus internetas pagreitina įkėlimą į debesį';

  @override
  String get tipAutoSync => 'Įrašai sinchronizuojami automatiškai';

  @override
  String get storageSection => 'Saugykla';

  @override
  String get permissions => 'Leidimai';

  @override
  String get permissionEnabled => 'Įjungta';

  @override
  String get permissionEnable => 'Įjungti';

  @override
  String get permissionsPageDescription =>
      'Omi naudoja šiuos leidimus, kad prisijungtų prie įrenginio, įrašytų garsą, veiktų fone, siųstų priminimus ir pažymėtų, kur vyko pokalbiai.';

  @override
  String get permissionsRequiredDescription =>
      'Omi reikia kelių leidimų, kad tinkamai veiktų. Prašome juos suteikti, kad galėtumėte tęsti.';

  @override
  String get permissionsSetupTitle => 'Gaukite geriausią patirtį';

  @override
  String get permissionsChangeAnytime => 'Galite tai pakeisti bet kada nustatymuose > Leidimai';

  @override
  String get location => 'Vieta';

  @override
  String get microphone => 'Mikrofonas';

  @override
  String get whyAreYouCanceling => 'Kodėl atšaukiate?';

  @override
  String get cancelReasonSubtitle => 'Ar galite pasakyti, kodėl išeinate?';

  @override
  String get cancelReasonTooExpensive => 'Per brangu';

  @override
  String get cancelReasonNotUsing => 'Nepakankamai naudoju';

  @override
  String get cancelReasonMissingFeatures => 'Trūkstamos funkcijos';

  @override
  String get cancelReasonAudioQuality => 'Garso/transkripcijos kokybė';

  @override
  String get cancelReasonBatteryDrain => 'Baterijos eikvojimo problemos';

  @override
  String get cancelReasonFoundAlternative => 'Radau alternatyvą';

  @override
  String get cancelReasonOther => 'Kita';

  @override
  String get tellUsMore => 'Papasakokite daugiau (neprivaloma)';

  @override
  String get cancelReasonDetailHint => 'Vertiname bet kokį atsiliepimą…';

  @override
  String get justAMoment => 'Vieną minutėlę';

  @override
  String get cancelConsequencesSubtitle => 'Labai rekomenduojame išnagrinėti kitas galimybes vietoj atšaukimo.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Jūsų planas liks aktyvus iki $date. Po to būsite perkelti į nemokamą versiją su ribotomis funkcijomis.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Jūsų nemokamas bandomasis laikotarpis tęsiasi iki $date. Iki tol nieko nemokate.';
  }

  @override
  String get keepMyTrial => 'Palikti bandomąjį laikotarpį';

  @override
  String get ifYouCancel => 'Jei atšauksite:';

  @override
  String get cancelConsequenceNoAccess => 'Transkribavimas debesyje ribojamas nemokamo plano mėnesio valandomis.';

  @override
  String get cancelConsequenceBattery =>
      'Išnaudoję nemokamas debesies valandas, galite transkribuoti palaikomame telefone.';

  @override
  String get cancelConsequenceSpeakers => 'Negali atpažinti kitų žmonių pagal balsą.';

  @override
  String get confirmAndCancel => 'Patvirtinti ir atšaukti';

  @override
  String get cancelConsequencePhoneCalls => 'Jokio realaus laiko telefono skambučių transkripcijos';

  @override
  String get feedbackTitleTooExpensive => 'Kokia kaina jums tiktų?';

  @override
  String get feedbackTitleMissingFeatures => 'Kokių funkcijų jums trūksta?';

  @override
  String get feedbackTitleAudioQuality => 'Kokių problemų patyrėte?';

  @override
  String get feedbackTitleBatteryDrain => 'Papasakokite apie baterijos problemas';

  @override
  String get feedbackTitleFoundAlternative => 'Į ką pereinate?';

  @override
  String get feedbackTitleNotUsing => 'Kas paskatintų jus daugiau naudoti Omi?';

  @override
  String get feedbackSubtitleTooExpensive => 'Jūsų atsiliepimai padeda rasti tinkamą balansą.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Visada kuriame — tai padeda mums nustatyti prioritetus.';

  @override
  String get feedbackSubtitleAudioQuality => 'Norėtume suprasti, kas nutiko.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Tai padeda mūsų aparatūros komandai tobulėti.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Norėtume sužinoti, kas patraukė jūsų dėmesį.';

  @override
  String get feedbackSubtitleNotUsing => 'Norime padaryti Omi naudingesnį jums.';

  @override
  String get deviceDiagnostics => 'Įrenginio diagnostika';

  @override
  String get signalStrength => 'Signalo stiprumas';

  @override
  String get connectionUptime => 'Veikimo laikas';

  @override
  String get reconnections => 'Pakartotiniai prisijungimai';

  @override
  String get disconnectHistory => 'Atjungimų istorija';

  @override
  String get noDisconnectsRecorded => 'Atjungimų neužregistruota';

  @override
  String get diagnostics => 'Diagnostika';

  @override
  String get waitingForData => 'Laukiama duomenų…';

  @override
  String get liveRssiOverTime => 'RSSI realiuoju laiku';

  @override
  String get noRssiDataYet => 'Kol kas nėra RSSI duomenų';

  @override
  String get collectingData => 'Renkami duomenys…';

  @override
  String get cleanDisconnect => 'Švarus atjungimas';

  @override
  String get connectionTimeout => 'Ryšio laikas baigėsi';

  @override
  String get remoteDeviceTerminated => 'Nuotolinis įrenginys nutraukė ryšį';

  @override
  String get pairedToAnotherPhone => 'Susieta su kitu telefonu';

  @override
  String get linkKeyMismatch => 'Ryšio rakto neatitikimas';

  @override
  String get connectionFailed => 'Prisijungimas nepavyko';

  @override
  String get appClosed => 'Programėlė uždaryta';

  @override
  String get manualDisconnect => 'Rankinis atjungimas';

  @override
  String lastNEvents(int count) {
    return 'Paskutiniai $count įvykiai';
  }

  @override
  String get signal => 'Signalas';

  @override
  String get battery => 'Baterija';

  @override
  String get excellent => 'Puiku';

  @override
  String get good => 'Gerai';

  @override
  String get fair => 'Patenkinamai';

  @override
  String get weak => 'Silpnas';

  @override
  String gattError(String code) {
    return 'GATT klaida ($code)';
  }

  @override
  String get batteryHistory => 'Baterija';

  @override
  String get noBatteryDataYet => 'Kol kas nėra baterijos duomenų';

  @override
  String get day => 'Diena';

  @override
  String get week => 'Savaitė';

  @override
  String get rollbackToStableFirmware => 'Grįžti prie stabilios programinės įrangos';

  @override
  String get rollbackConfirmTitle => 'Grąžinti programinę įrangą?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Tai pakeis dabartinę programinę įrangą naujausia stabilia versija ($version). Jūsų įrenginys bus paleistas iš naujo po atnaujinimo.';
  }

  @override
  String get stableFirmware => 'Stabili programinė įranga';

  @override
  String get fetchingStableFirmware => 'Gaunama naujausia stabili programinė įranga…';

  @override
  String get noStableFirmwareFound => 'Nepavyko rasti stabilios programinės įrangos versijos jūsų įrenginiui.';

  @override
  String get installStableFirmware => 'Įdiegti stabilią programinę įrangą';

  @override
  String get alreadyOnStableFirmware => 'Jau naudojate naujausią stabilią versiją.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration garso įrašyta vietoje';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Įkeliama $duration garso įrašo transkripcijai…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Bandoma įkelti dar kartą… $duration garso įrašo išsaugota jūsų telefone';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Įkelti nepavyko — $duration garso įrašo išsaugota jūsų telefone. Palieskite, kad bandytumėte dar kartą.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Įkelti nepavyko — $duration garso įrašo išsaugota jūsų telefone.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Klausomasi… čia atsiras transkripcija.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Įrašoma neprisijungus — transkripcija pasivys, kai vėl prisijungsite.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Transkripcija nepasiekiama — įrašymas tęsiamas, o jūsų garsas išsaugomas.';

  @override
  String get captureNoAudioFromPendant => 'Iš pakabuko negaunama garso';

  @override
  String get capturing => 'Įrašoma';

  @override
  String get capturingPhotos => 'Fotografuojama';

  @override
  String get willSyncAutomatically => 'bus sinchronizuota automatiškai';

  @override
  String get enableLocationTitle => 'Įjungti vietą';

  @override
  String get enableLocationDescription =>
      'Vietos leidimas reikalingas norint rasti netoliese esančius Bluetooth įrenginius.';

  @override
  String get voiceRecordingFound => 'Rastas įrašas';

  @override
  String get transcriptionConnecting => 'Jungiamasi prie transkripcijos…';

  @override
  String get transcriptionReconnecting => 'Perjungiamasi prie transkripcijos…';

  @override
  String get transcriptionUnavailable => 'Transkripcija nepasiekiama';

  @override
  String get audioOutput => 'Garso išvestis';

  @override
  String get firmwareWarningTitle => 'Svarbu: Perskaitykite prieš atnaujinimą';

  @override
  String get firmwareFormatWarning =>
      'Ši programinė įranga suformatuos SD kortelę. Prieš atnaujinimą įsitikinkite, kad visi neprisijungus esantys duomenys yra sinchronizuoti.\n\nJei po šios versijos įdiegimo matote mirksintį raudoną šviesą, nesijaudinkite. Tiesiog prijunkite įrenginį prie programėlės ir jis turėtų tapti mėlynas. Raudona šviesa reiškia, kad įrenginio laikrodis dar nebuvo sinchronizuotas.';

  @override
  String get continueAnyway => 'Tęsti';

  @override
  String get tasksClearCompleted => 'Išvalyti atliktus';

  @override
  String get tasksSelectAll => 'Pasirinkti viską';

  @override
  String tasksDeleteSelected(int count) {
    return 'Ištrinti $count užduotį(is)';
  }

  @override
  String get tasksMarkComplete => 'Pažymėta kaip atlikta';

  @override
  String get appleHealthManageNote =>
      'Omi pasiekia Apple Health per Apple HealthKit sistemą. Prieigą galite bet kada atšaukti iOS nustatymuose.';

  @override
  String get appleHealthConnectCta => 'Prijungti Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Atjungti Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Prijungta';

  @override
  String get appleHealthFeatureChatTitle => 'Kalbėkitės apie savo sveikatą';

  @override
  String get appleHealthFeatureChatDesc => 'Klauskite Omi apie žingsnius, miegą, pulsą ir treniruotes.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Prieiga tik skaitymui';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi niekada nerašo į Apple Health ir nekeičia jūsų duomenų.';

  @override
  String get appleHealthFeatureSecureTitle => 'Saugus sinchronizavimas';

  @override
  String get appleHealthFeatureSecureDesc => 'Jūsų Apple Health duomenys privačiai sinchronizuojami su Omi paskyra.';

  @override
  String get appleHealthDeniedTitle => 'Prieiga prie Apple Health atmesta';

  @override
  String get appleHealthDeniedBody =>
      'Omi neturi leidimo skaityti jūsų Apple Health duomenis. Įjunkite: iOS Nustatymai → Privatumas ir sauga → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Kodėl išeini?';

  @override
  String get deleteFlowReasonSubtitle => 'Tavo atsiliepimai padeda mums tobulinti Omi visiems.';

  @override
  String get deleteReasonPrivacy => 'Privatumo problemos';

  @override
  String get deleteReasonNotUsing => 'Naudoju nepakankamai dažnai';

  @override
  String get deleteReasonMissingFeatures => 'Trūksta funkcijų, kurių man reikia';

  @override
  String get deleteReasonTechnicalIssues => 'Per daug techninių problemų';

  @override
  String get deleteReasonFoundAlternative => 'Naudoju kažką kita';

  @override
  String get deleteReasonTakingBreak => 'Tiesiog darau pertrauką';

  @override
  String get deleteReasonOther => 'Kita';

  @override
  String get deletePauseInsteadTitle => 'Gal pristabdyti Omi?';

  @override
  String get deletePauseInsteadSubtitle => 'Sustabdykite įrašymą ir išsaugokite viską. Grįžkite bet kada.';

  @override
  String get deletePauseRecordingLine => 'Įrašymas sustabdomas. Kol jūsų nėra, nieko naujo neįrašoma.';

  @override
  String get deletePauseKeepLine => 'Jūsų prisiminimai, pokalbiai ir programėlės išsaugomi tokie, kokie yra.';

  @override
  String get deletePauseReturnLine => 'Liksite prisijungę. Galite bet kada tęsti įrašymą. Jūsų prenumerata nesikeis.';

  @override
  String get pauseOmiButton => 'Pristabdyti Omi';

  @override
  String get continueDeletingButton => 'Tęsti trynimą';

  @override
  String get deleteFlowFeedbackTitle => 'Papasakok daugiau';

  @override
  String get deleteFlowFeedbackSubtitle => 'Kas būtų padarę Omi tinkamą tau?';

  @override
  String get deleteFlowFeedbackHint => 'Neprivaloma — tavo mintys padeda mums sukurti geresnį produktą.';

  @override
  String get deleteFlowConfirmTitle => 'Ištrinti paskyrą?';

  @override
  String get deleteFlowConfirmSubtitle => 'To negalima atšaukti, net ir padedant pagalbos tarnybai.';

  @override
  String get deleteConsequenceSubscription => 'Bet kokia aktyvi prenumerata bus atšaukta.';

  @override
  String get deleteConsequenceNoRecovery => 'Tavo paskyros negalima atkurti — net ir palaikymo komandai.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Vis dar apdorojama $count įrašų. Ištrynus dabar jie bus prarasti.',
      one: 'Vis dar apdorojamas 1 įrašas. Ištrynus dabar jis bus prarastas.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Prisijunkite dar kartą per $days dienų, kad atkurtumėte paskyrą.',
      one: 'Prisijunkite dar kartą per 1 dieną, kad atkurtumėte paskyrą.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Norėdami patvirtinti, įveskite DELETE';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Visam laikui ištrinti paskyrą';

  @override
  String get keepMyAccount => 'Palikti mano paskyrą';

  @override
  String get deleteAccountFailed => 'Nepavyko ištrinti tavo paskyros. Bandyk dar kartą.';

  @override
  String get planUpdate => 'Plano atnaujinimas';

  @override
  String get upgradeYourPlan => 'Atnaujinkite savo planą';

  @override
  String get youAreOnAPaidPlan => 'Jūs naudojate mokamą planą.';

  @override
  String get chatTitle => 'Pokalbis';

  @override
  String get chatMessages => 'žinučių';

  @override
  String get unlimitedChatThisMonth => 'Neriboti pokalbių pranešimai šį mėnesį';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used iš $limit skaičiavimo biudžeto panaudota';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used iš $limit žinučių panaudota šį mėnesį';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit panaudota';
  }

  @override
  String get chatLimitReachedUpgrade => 'Pokalbio limitas pasiektas. Atnaujinkite daugiau žinučių.';

  @override
  String get chatLimitReachedTitle => 'Pokalbio limitas pasiektas';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Panaudojote $used iš $limitDisplay plane $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Atsistatys po $count dienų';
  }

  @override
  String resetsInHours(int count) {
    return 'Atsistatys po $count valandų';
  }

  @override
  String get resetsSoon => 'Greitai atsistatys';

  @override
  String get upgradePlan => 'Atnaujinti planą';

  @override
  String get billingMonthly => 'Mėnesinis';

  @override
  String get billingYearly => 'Metinis';

  @override
  String savePercent(int percent) {
    return 'Sutaupykite ~$percent%';
  }

  @override
  String get popular => 'Populiarus';

  @override
  String get currentPlan => 'Dabartinis';

  @override
  String neoSubtitle(int count) {
    return '$count klausimų per mėnesį';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count klausimų per mėnesį';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Pokalbis: $used / $limit panaudota šį mėnesį';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Pokalbis: $used panaudota šį mėnesį';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Pokalbis: $used / $limit žinučių šį mėnesį';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Pokalbis: $used žinučių šį mėnesį';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Pasiekėte savo mėnesinį limitą. Atnaujinkite, kad galėtumėte toliau bendrauti su Omi be apribojimų.';

  @override
  String get voiceResponseAudio => 'Skaityti Omi atsakymą garsiai';

  @override
  String get voiceResponseMode => 'Balso atsakymas';

  @override
  String get voiceResponseModeTitle => 'Kada įgarsinti atsakymus';

  @override
  String get voiceResponseOff => 'Išjungta';

  @override
  String get voiceResponseHeadphonesOnly => 'Tik ausinėmis';

  @override
  String get voiceResponseAlways => 'Visada';

  @override
  String get agreeAndContinue => 'Sutinku ir tęsti';

  @override
  String get startVoiceRecording => 'Pradėti balso įrašymą';

  @override
  String get startCallRecording => 'Pradėti skambučio įrašymą';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Balso režimas';

  @override
  String get quickActionAskOmi => 'Paklauskite Omi bet ko';

  @override
  String get record => 'Įrašyti';

  @override
  String get stop => 'Sustabdyti';

  @override
  String get recordWithPhoneMic => 'Įrašyti telefono mikrofonu';

  @override
  String get recordWithPhoneMicSubtitle => 'Įrašykite ir transkribuokite šio telefono mikrofonu';

  @override
  String get phoneCall => 'Telefono skambutis';

  @override
  String get phoneCallSubtitle => 'Įrašykite skambutį su tiesiogine transkripcija';

  @override
  String get searchActionItems => 'Ieškoti užduočių';

  @override
  String get selectActionItems => 'Pasirinkti kelis';

  @override
  String chooseExportDestination(int count) {
    return 'Eksportuoti $count elementą(-us) į…';
  }

  @override
  String get bulkExportInProgress => 'Eksportuojama…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Eksportuota $count į $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Eksportuota $success iš $total į $platform';
  }

  @override
  String get showCompletedTasks => 'Rodyti užbaigtas';

  @override
  String get hideCompletedTasks => 'Slėpti užbaigtas';

  @override
  String get selectAllTasksMenu => 'Pasirinkti viską';

  @override
  String get connectTaskAppToExport => 'Prijunkite užduočių programą Nustatymuose, kad galėtumėte eksportuoti';

  @override
  String get connectAction => 'Prijungti';

  @override
  String get deselectAllTasksMenu => 'Atžymėti viską';

  @override
  String get bulkExportAlreadyExported => 'Visos pasirinktos užduotys jau eksportuotos';

  @override
  String get bulkDeleteFailed => 'Nepavyko ištrinti užduočių. Bandykite dar kartą.';

  @override
  String get deleteRecap => 'Ištrinti suvestinę';

  @override
  String get deleteRecapConfirmTitle => 'Ištrinti šią suvestinę?';

  @override
  String get deleteRecapConfirmBody =>
      'Ši suvestinė bus visam laikui pašalinta. Tos dienos pradinės pokalbiai nebus paveikti.';

  @override
  String get deleteRecapAction => 'Ištrinti';

  @override
  String get recapDeletedSnackbar => 'Suvestinė ištrinta';

  @override
  String get recapDeleteFailed => 'Nepavyko ištrinti suvestinės. Bandykite vėliau.';

  @override
  String get syncStatusBackedUp => 'Sukurta atsarginė kopija';

  @override
  String get syncStatusBackingUp => 'Sinchronizuojama…';

  @override
  String get syncStatusWaiting => 'Laukiama sinchronizavimo';

  @override
  String get syncStatusAutoUploadOff => 'Automatinis įkėlimas išjungtas';

  @override
  String get autoUploadOffCustomStt =>
      'Automatinis įkėlimas išjungtas, nes naudojate savo transkripcijos paslaugą. „Sinchronizuoti“ išsiunčia šiuos įrašus į Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Automatinis įkėlimas išjungtas, nes „Automatinis sinchronizavimas“ išjungtas. „Sinchronizuoti“ išsiunčia šiuos įrašus į Omi.';

  @override
  String get syncStatusRetrying => 'Nepavyko apdoroti — bandoma dar kartą';

  @override
  String get syncStatusFailed => 'Įkelti nepavyko';

  @override
  String get syncStatusFileUnavailable => 'Failas nepasiekiamas';

  @override
  String get noRecordingsYet => 'Įrašų dar nėra';

  @override
  String get syncInProgress => 'Vyksta sinchronizavimas';

  @override
  String get syncStatusUploaded => 'Įkelta · apdorojama Omi';

  @override
  String get deleteWhileProcessingTitle => 'Vis dar apdorojama';

  @override
  String get deleteWhileProcessingMessage =>
      'Šis įrašas jau įkeltas, ir Omi jį apdoroja. Ištrynus čia pašalinama telefone esanti kopija. Jei apdorojimas nepavyks, Omi negalės bandyti dar kartą iš šio telefono.';

  @override
  String get syncCardAllBackedUp => 'Visi įrašai sinchronizuoti';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count įrašų paruošta sinchronizuoti',
      many: '$count įrašo paruošta sinchronizuoti',
      few: '$count įrašai paruošti sinchronizuoti',
      one: '1 įrašas paruoštas sinchronizuoti',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Apdorojama Omi…';

  @override
  String get syncCardWaitingInternet => 'Laukiama interneto';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count įrašų reikia dėmesio',
      many: '$count įrašo reikia dėmesio',
      few: '$count įrašams reikia dėmesio',
      one: '$count įrašui reikia dėmesio',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Įrašai perkeliami iš jūsų įrenginio į šį telefoną ir saugomi vietoje, o paskui įkeliami į Omi serverį, kur jie transkribuojami ir paverčiami pokalbiais.';

  @override
  String get syncStepUpload => 'Sinchronizuoti';

  @override
  String get syncStepUploadDesc => 'Jūsų įrašas siunčiamas į Omi serverį';

  @override
  String get syncStepProcess => 'Transkripcija';

  @override
  String get syncStepProcessDesc => 'Omi paverčia garsą pokalbiu';

  @override
  String get syncStepBackedUp => 'Pokalbis paruoštas';

  @override
  String get syncStepBackedUpDesc => 'Rasite skiltyje Pokalbiai';

  @override
  String get syncFailureFootnote =>
      'Jei apdorojimas nepavyksta, įrašas automatiškai pakartojamas kitos sinchronizacijos metu.';

  @override
  String get syncStatusConversationCreated => 'Pokalbis sukurtas';

  @override
  String get syncCardUploadingTitle => 'Įkeliama į Omi';

  @override
  String get syncCardDownloadingTitle => 'Atsisiunčiama iš jūsų įrenginio';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'Jūsų įrenginyje';

  @override
  String get syncStatusDownloadingFromDevice => 'Atsisiunčiama iš jūsų įrenginio';

  @override
  String get noSyncedRecordingsYet => 'Sinchronizuotų įrašų dar nėra';

  @override
  String get morePaymentMethodsComingSoon => 'Netrukus daugiau mokėjimo būdų';

  @override
  String get syncProcessingBackgroundHint => 'Tai tęsiasi fone — galite išeiti iš šio ekrano.';

  @override
  String get syncCardRateLimited => 'Pasiekta sąžiningo naudojimo riba — sinchronizavimas bus tęsiamas automatiškai';

  @override
  String get syncCardThrottlePaused => 'Sinchronizavimas trumpam pristabdytas — jis bus tęsiamas automatiškai';

  @override
  String get syncCardBackendBusy => 'Įkėlimai kol kas pristabdyti';

  @override
  String get syncCardPausedOnPhone => 'Jūsų garso įrašai išsaugoti šiame telefone.';

  @override
  String get unableToDetermineFirmwareVersion =>
      'Nepavyko nustatyti dabartinės programinės aparatinės įrangos versijos';

  @override
  String get applyCodeToCurrentPlan => 'Taikyti dabartiniam planui';

  @override
  String get monthlyProCodeOnly => 'Šis kodas skirtas mėnesiniam „Omi Pro“ planui.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Kodas pritaikytas dabartiniam planui.',
        'refused': 'Šio kodo pritaikyti negalima. Patikrinkite kodą ir reikiamą planą.',
        'conflict': 'Kodas jau panaudotas arba jūsų planui jau taikoma nuolaida.',
        'rateLimited': 'Per daug bandymų. Palaukite ir bandykite vėliau.',
        'other': 'Kodo pritaikyti nepavyko. Bandykite dar kartą.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Reklamos kodas';

  @override
  String get enterPromoCode => 'Įveskite reklamos kodą';

  @override
  String get invalidPromotionCode => 'Neteisingas reklamos kodas.';

  @override
  String get backgroundModeTitle => 'Fono režimas';

  @override
  String get backgroundModeDescription => 'Palikite Omi įrašinėti net kai programėlė visiškai uždaryta.';

  @override
  String get backgroundModeUnavailable =>
      'Foninis režimas nepasiekiamas, nes neprijungtas suderinamas įrenginys. Prijunkite Omi, OpenGlass arba Friend Pendant įrenginį, kad galėtumėte naudoti šią funkciją.';

  @override
  String get regenerateRecap => 'Sukurti santrauką iš naujo';

  @override
  String get recapRegeneratedSnackbar => 'Santrauka sukurta iš naujo';

  @override
  String get recapRegenerateFailed => 'Nepavyko iš naujo sukurti santraukos. Bandykite vėliau.';

  @override
  String get recapRegenerateCooldown => 'Palaukite kelias sekundes prieš generuodami iš naujo.';

  @override
  String get recapRegenerateNoConversations => 'Šiai dienai nėra pokalbių, kuriuos būtų galima apibendrinti.';

  @override
  String get syncCustomSttWarningTitle => 'Sinchronizavimas naudoja Omi transkripciją';

  @override
  String get syncCustomSttWarningMessage =>
      'Naudojate savo transkripcijos paslaugą. Sinchronizuojant šiuos įrašus jie transkribuojami Omi serveriuose ir įskaičiuojami į jūsų plano transkripcijos limitą.';

  @override
  String get transcribeLaterTitle => 'Transkribuoti vėliau';

  @override
  String get transcribeLaterDescription =>
      'Įrašykite dabar, transkribuokite, kai norėsite. Iki tol garsas lieka jūsų telefone.';

  @override
  String get transcribeLaterNote =>
      'Veikia su telefono mikrofonu bei Omi ir Limitless įrenginiais. Garsas lieka jūsų telefone, kol nuspręsite jį įkelti.';

  @override
  String get transcribeLaterStorageFull =>
      'Telefone trūksta vietos, todėl įrašymas pristabdytas. Atlaisvinkite vietos arba įkelkite įrašus ir įrašymas bus automatiškai atnaujintas.';

  @override
  String get recordingMode => 'Įrašymo režimas';

  @override
  String get captureModeLater => 'Vėliau';

  @override
  String get captureModeLiveDescription => 'Transkribuokite tikruoju laiku, kol kalbate.';

  @override
  String get captureModeLaterDescription => 'Išsaugokite garsą dabar ir transkribuokite kada panorėję.';

  @override
  String get unmute => 'Įjungti garsą';

  @override
  String get newRecording => 'Naujas įrašas';

  @override
  String get transcribeLaterPaused => 'Pristabdyta — garsas neįrašomas';

  @override
  String get memoryThisDevice => 'Šis įrenginys';

  @override
  String get memoryThisIphone => 'Šis iPhone';

  @override
  String get memoryThisPhone => 'Šis telefonas';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Kaip naudoti Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Užduokite Omi klausimą';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Vieną kartą paspauskite mygtuką, užduokite klausimą ir baigę paspauskite dar kartą';

  @override
  String get deviceOnboardingProcessingQuestion => 'Galvojama…';

  @override
  String get deviceOnboardingListening => 'Klausoma…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Išjungti';

  @override
  String get deviceOnboardingTurnOnTitle => 'Įjungti';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Palaikykite mygtuką 3 sekundes';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Paspauskite mygtuką, kad vėl įjungtumėte';

  @override
  String get deviceOnboardingHoldButtonHint => 'Tvirtai laikykite mygtuką, kol užges lemputė';

  @override
  String get deviceOnboardingStatusConnected => 'Prijungta';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Prijungta!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Atjungta';

  @override
  String get deviceOnboardingStatusTurningOff => 'Išjungiama…';

  @override
  String get deviceRecordingAfterSetup => 'Baigę sąranką dukart paspauskite „Omi“ mygtuką, kad pradėtumėte įrašymą.';

  @override
  String get deviceRecordingAutomatic => 'Visada įjungta';

  @override
  String get deviceRecordingAutomaticHint => '„Omi“ įrašo automatiškai.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Nepavyko patvirtinti, ar Omi įrašinėja. Patikrinkite ryšį ir bandykite dar kartą.';

  @override
  String get deviceRecordingChoiceTitle => 'Kada „Omi“ turėtų įrašyti?';

  @override
  String get deviceRecordingOnDemand => 'Prireikus';

  @override
  String get deviceRecordingOnDemandHint =>
      'Kai telefonas prijungtas, dukart paspauskite „Omi“ mygtuką, kad pradėtumėte arba pristabdytumėte įrašymą.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Tinkinti dvigubą bakstelėjimą';

  @override
  String get deviceOnboardingEndConversation => 'Baigti pokalbį';

  @override
  String get deviceOnboardingEndConversationDesc => 'Išsaugo šį pokalbį ir pradeda naują';

  @override
  String get deviceOnboardingMuteUnmute => 'Nutildyti / Įjungti garsą';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Įjungti arba išjungti mikrofoną';

  @override
  String get deviceOnboardingStarConversation => 'Pažymėti vykstantį pokalbį žvaigždute';

  @override
  String get deviceOnboardingStarConversationDesc => 'Pažymėti pokalbį kaip svarbų';

  @override
  String get deviceOnboardingSingleTapHint =>
      'Tai buvo vienas bakstelėjimas — pabandykite greitai bakstelėti du kartus!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Išbandykite dabar! Dukart bakstelėkite Omi';

  @override
  String get deviceOnboardingContinue => 'Tęsti';

  @override
  String get deviceOnboardingFinish => 'Baigti';

  @override
  String get deviceOnboardingIntroTitle => 'Susipažinkite su savo Omi';

  @override
  String get deviceOnboardingIntroSubtitle => 'Trumpa praktinė pažintis.';

  @override
  String get deviceOnboardingIntroDuration => 'Apie 2 min.';

  @override
  String quoteJumpToTime(String duration) {
    return 'Pereiti į $duration';
  }

  @override
  String get quoteShowSources => 'Rodyti šaltinius';

  @override
  String get jumpToLatestMessage => 'Peršokti į naujausią pranešimą';

  @override
  String get latest => 'Naujausias';

  @override
  String get flashFirmware => 'Įrašyti programinę aparatinę įrangą';

  @override
  String get pendantRecordingTitle => 'Įrašoma pakabuke';

  @override
  String get pendantRecordingNote =>
      'Jūsų pakabukas įrašinėja savarankiškai. Įrašai sinchronizuojami su telefonu, kol programa atidaryta.';

  @override
  String get pendantSyncingRecordings => 'Sinchronizuojami įrašai iš jūsų pakabuko…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes min išsaugota';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Pakabuko atmintis beveik pilna — laikykite programą atidarytą, kad vyktų sinchronizavimas.';

  @override
  String get connectRayBanMeta => 'Prijungti Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Naudokite savo Ray-Ban Meta akinius kaip Omi įrašymo įrenginį pokalbiams ir vaizdiniam kontekstui. Omi atidarys Meta AI programėlę, kad susietų jūsų akinius.';

  @override
  String get raybanMetaOpenMetaAI => 'Prisijungti per Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Užbaikite prisijungimą Meta AI programėlėje ir grįžkite čia.';

  @override
  String get raybanMetaCheckAgain => 'Tikrinti dar kartą';

  @override
  String get raybanMetaAllowCamera => 'Leisti naudoti akinių kamerą';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi naudoja jūsų akinių kamerą, kad pridėtų nuotraukas prie jūsų pokalbių. Galite tai praleisti ir naudoti tik garsą.';

  @override
  String get raybanMetaSkipForNow => 'Praleisti kol kas';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta tik garso režimas';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Ši Omi versija gali naudoti jūsų akinių mikrofoną per Bluetooth. Nuotraukoms fiksuoti reikia Meta kūrėjų Omi versijos.';

  @override
  String get raybanMetaMusicPauseNote => 'Muzika jūsų telefone pristabdoma, kol naudojamas akinių mikrofonas.';

  @override
  String get raybanMetaContinue => 'Tęsti';

  @override
  String get raybanMetaCapturePhoto => 'Fotografuoti';

  @override
  String get raybanMetaPhotoRequested => 'Nuotrauka užsakyta — ji pasirodys jūsų pokalbyje.';

  @override
  String get raybanMetaMicrophoneReady => 'Mikrofonas paruoštas';

  @override
  String get raybanMetaImageCaptureReady => 'Vaizdų fiksavimas paruoštas';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Negalima tik garso režimu';

  @override
  String get raybanMetaCamera => 'Kamera';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Klaida jungiantis prie Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Įrenginio saugykla';

  @override
  String deviceStoragePercentFull(int percent) {
    return 'užpildyta $percent%';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return 'panaudota $used iš $total';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free laisva';
  }

  @override
  String get deviceStorageNearlyFull => 'Įrenginys beveik pilnas — sinchronizuokite, kad atlaisvintumėte vietos.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Nėra ryšio – įrašoma vietoje. Bus transkribuota, kai vėl būsite prisijungę.';

  @override
  String get dataEncryptedBanner =>
      'Jūsų duomenys pagal numatytuosius nustatymus apsaugoti stipriu šifravimu, o jūs valdote, kaip jie saugomi ir naudojami.';

  @override
  String get sttModelAccuracy => 'Tikslumas';

  @override
  String get whisperModelSizeBase => 'Bazinis';

  @override
  String get cloudTranscription => 'Debesies transkripcija';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Ištrinti modelį';

  @override
  String get deleteOnDeviceModelConfirm => 'Ištrinti šį modelį?';

  @override
  String get onDeviceModelDownloaded => 'Atsisiųsta';

  @override
  String get sttModelFaster => 'Greičiau';

  @override
  String get sttFilterAuto => 'Automatiškai';

  @override
  String get sttModelHigher => 'Didesnis';

  @override
  String get whisperModelSizeLarge => 'Didelis';

  @override
  String get sttModelLower => 'Mažesnis';

  @override
  String get whisperModelSizeMedium => 'Vidutinis';

  @override
  String get onDeviceModelDeleted => 'Modelis ištrintas';

  @override
  String get onDeviceModelDownloadFailed => 'Nepavyko atsisiųsti modelio';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Nepavyko atsisiųsti Whisper modelio. Bandykite dar kartą.';

  @override
  String get onDeviceModelDownloadSuccess => 'Modelis atsisiųstas';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Whisper modelis sėkmingai atsisiųstas';

  @override
  String get onDeviceModelSize => 'Modelio dydis';

  @override
  String get sttNone => 'Nėra';

  @override
  String get onDeviceTranscription => 'Transkripcija įrenginyje';

  @override
  String get onDeviceTranscriptionDesc => 'Transkripcija apdorojama vietoje jūsų įrenginyje';

  @override
  String get sttModelSlower => 'Lėčiau';

  @override
  String get whisperModelSizeSmall => 'Mažas';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Kalbos į tekstą teikėjas';

  @override
  String get speechToTextProviderDesc => 'Pasirinkite transkripcijai naudojamą paslaugą';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Greitis';

  @override
  String get whisperModelSizeTiny => 'Mažytis';

  @override
  String get transcriptionLanguage => 'Transkripcijos kalba';

  @override
  String get transcriptionLanguageDesc => 'Pasirinkite kalbos transkripcijos kalbą';

  @override
  String get whisperModel => 'Whisper modelis';

  @override
  String get whisperModelDesc => 'Pasirinkite modelį transkripcijai įrenginyje';

  @override
  String get downgradeToFreemiumTitle => 'Pereiti į nemokamą planą?';

  @override
  String get downgradeLimitationsHeading => 'Susidursite su šiais apribojimais:';

  @override
  String get downgradeLimitBattery => '7 kartus didesnės baterijos sąnaudos';

  @override
  String get downgradeLimitQuality => '30% prastesnė transkripcijos kokybė';

  @override
  String get downgradeLimitDelay => '5-7 sekundžių vėlavimas';

  @override
  String get downgradeLimitSpeakers => 'Neįmanoma atpažinti kalbėtojų';

  @override
  String get downgradeAnyway => 'Vis tiek pereiti';

  @override
  String get googleCalendarNotConnected => 'Google kalendorius neprijungtas';

  @override
  String get googleCalendarConnectPrompt =>
      'Prijunkite Google kalendorių, kad galėtumėte susieti pokalbius su kalendoriaus įvykiais.';

  @override
  String linkedToEvent(String title) {
    return 'Susieta su „$title“';
  }

  @override
  String get failedToLinkCalendarEvent => 'Nepavyko susieti kalendoriaus įvykio';

  @override
  String get thanksForYourFeedback => 'Ačiū už atsiliepimą!';

  @override
  String get copyMessage => 'Kopijuoti žinutę';

  @override
  String get searchSettings => 'Ieškoti nustatymuose';

  @override
  String get errorLoadingAudio => 'Klaida įkeliant garso įrašą';

  @override
  String get rayBanMetaMicPickerTitle => 'Pasirinkite „Ray-Ban Meta“ mikrofoną';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Pasirinkite akinių Bluetooth mikrofoną. Kol „Omi“ jį naudoja, muzika pristabdoma.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Bluetooth mikrofonų nerasta. Prijunkite akinius iPhone nustatymuose ir bandykite dar kartą.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Nepavyko įkelti Bluetooth mikrofonų. Patikrinkite, ar Bluetooth įjungtas, ir bandykite dar kartą.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Nepavyko prisijungti prie šio mikrofono. Įsitikinkite, kad jis prijungtas iPhone nustatymuose.';

  @override
  String get syncStatusTooOld => 'Per senas sinchronizuoti — „Omi“ negali jo priimti';

  @override
  String get planSheetChooseYourPlan => 'Pasirinkite jums tinkantį planą.';

  @override
  String get availableOnMacMobileWeb => 'Pasiekiama Mac, mobiliajame ir žiniatinklyje';

  @override
  String get popularBadge => 'POPULIARU';

  @override
  String get worksOnDesktop => 'Veikia kompiuteryje';

  @override
  String get noDesktopAccess => 'Neveikia kompiuteryje';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months mėn. / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count mėnesių nemokamai',
      many: '$count mėnesio nemokamai',
      few: '$count mėnesiai nemokamai',
      one: '$count mėnuo nemokamai',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi yra nemokamas, tačiau nemokama versija turi apribojimų, kurie veikia jūsų patirtį:';

  @override
  String get downgradeLimitDelayNotRealTime => '5–7 sekundžių delsa (ne realiuoju laiku)';

  @override
  String get downgradeToFreemiumAction => 'Pereiti prie nemokamos versijos';

  @override
  String get getFreeUnlimitedAccess => 'Gaukite Omi Pro nemokamai';

  @override
  String get shareDataForTraining => 'Dalytis duomenimis mokymui';

  @override
  String get yourRequestUnderReview => 'Jūsų užklausa nagrinėjama';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Wymagana aktualizacja';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Zainstaluj najnowszą aplikację Omi, aby kontynuować po migracji konta.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Trwa migracja';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Twoje konto jest migrowane. Funkcje produktu są wstrzymane do końca migracji.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Twoje konto jest w trybie konserwacji po cofnięciu migracji. Nowsze dane mogą zostać odizolowane.';

  @override
  String get accountCutoverOpenStore => 'Otwórz sklep';

  @override
  String chatScopeAbout(String title) {
    return 'Apie: $title';
  }

  @override
  String get askAboutThisConversation => 'Paklausti apie tai';

  @override
  String get sendRawAudioToOmi => 'Siųsti neapdorotą garsą į Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Išjungus šią parinktį, kartu su jūsų paslaugų teikėjo transkripcija nebebus siunčiama garso kopija realiuoju laiku. Klausimai balsu ir kitos funkcijos vis tiek gali siųsti garsą į „Omi“.';

  @override
  String get findDevice => 'Rasti';

  @override
  String get diagnosticsShareFailed => 'Nepavyko bendrinti diagnostikos. Bandykite dar kartą.';

  @override
  String get appDisabledTitle => 'Ši programėlė išjungta ir jos įdiegti negalima.';

  @override
  String get appDisabledWebhookFailures =>
      'Jos galinis taškas nepavyko 72 valandas iš eilės, todėl pristatymai buvo sustabdyti.';

  @override
  String get appDisabledGeneric => 'Ją išjungė „Omi“.';

  @override
  String get appDisabledOwnerHint =>
      'Pirmiausia pataisykite galinį tašką — įjungiant iš naujo kiekvienas sukonfigūruotas URL tikrinamas dar kartą.';

  @override
  String get appReEnable => 'Įjungti iš naujo';

  @override
  String get appReEnableFailedTitle => 'Nepavyko įjungti iš naujo';

  @override
  String get appReEnableFailedBody => 'Šios programėlės nepavyko įjungti iš naujo. Bandykite dar kartą.';

  @override
  String appDisabledOn(String date) {
    return 'Išjungta $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Paskutinė klaida: $error.';
  }

  @override
  String get prerecordedTranscript => 'Išankstinis įrašas';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant vis dar įrašinėja, todėl išsaugoto garso perkelti negalima. Paspauskite Pendant mygtuką, kad sustabdytumėte įrašymą, tada sinchronizuokite dar kartą.';

  @override
  String get pendantFullSyncBlocked =>
      'Pendant atmintis pilna ir jis vis dar įrašymo režime, todėl išsaugoto garso perkelti negalima. Paspauskite Pendant mygtuką, kad sustabdytumėte įrašymą, tada sinchronizuokite iš naujo.';

  @override
  String speechProfileOwnerTitle(String name) {
    return '$name balso profilis';
  }

  @override
  String get play => 'Leisti';

  @override
  String get redo => 'Įrašyti iš naujo';

  @override
  String get answerWithYourVoice => 'Atsakykite balsu:';

  @override
  String get speechProfileTopicLocation => 'Kur gyvenate?';

  @override
  String get speechProfileTopicWork => 'Kokį darbą dirbate?';

  @override
  String get speechProfileTopicGoal => 'Koks jūsų ilgalaikis tikslas?';

  @override
  String get transcriptionNoAudio => 'Transkripcija negauna garso';

  @override
  String get tapPlusToStartRecording => 'Norėdami pradėti įrašymą, palieskite įrašymo mygtuką';

  @override
  String get chatBlockTask => 'Užduotis';

  @override
  String get chatBlockGoal => 'Tikslas';

  @override
  String get chatBlockConversation => 'Pokalbis';

  @override
  String get chatBlockMemory => 'Prisiminimas';

  @override
  String get chatBlockPerson => 'Asmuo';

  @override
  String get chatBlockUndone => 'Atšaukta';

  @override
  String get chatBlockUndoFailed => 'Nepavyko atšaukti šio pakeitimo';

  @override
  String get chatBlockQuestion => 'Klausimas';

  @override
  String get chatBlockOpenInGoals => 'Atidaryti skiltyje „Tikslai“';

  @override
  String get chatBlockOpenConversation => 'Atidaryti pokalbį';

  @override
  String get chatBlockOpenInMemories => 'Atidaryti skiltyje „Prisiminimai“';

  @override
  String get chatBlockUnavailable => 'Nebepasiekiama';

  @override
  String get chatBlockRecommendedNextSteps => 'Rekomenduojami tolesni veiksmai';

  @override
  String get couldNotLoadMemories => 'Nepavyko įkelti prisiminimų';

  @override
  String get couldNotLoadKnowledgeGraph => 'Nepavyko įkelti žinių grafo';

  @override
  String get speechToTextUnavailableDesc =>
      'Kalbos vertimas tekstu šiuo metu nepasiekiamas. Patikrinkite interneto ryšį ir įrenginio kalbos atpažinimo nustatymus, tada bandykite dar kartą.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Kad Omi žinotų, kuris balsas yra jūsų — kalbėkite apie bet ką maždaug 5 sekundes.';

  @override
  String get home => 'Pradžia';

  @override
  String get failedToUpdateBaselineStatus => 'Nepavyko atnaujinti šio prisiminimo. Bandykite dar kartą.';

  @override
  String get unstarConversation => 'Pašalinti pokalbio žvaigždutę';

  @override
  String get moreOptions => 'Daugiau parinkčių';

  @override
  String get filterByDate => 'Filtruoti pagal datą';

  @override
  String get memoryGraph => 'Prisiminimų grafas';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Balsas paruoštas atpažinti',
        'saved_sample_awaiting_embedding': 'Pavyzdys išsaugotas, dar reikia apdoroti balsą',
        'not_learned': 'Balsas neišmoktas',
        'other': 'Balso būsena nežinoma',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Pažymėti ir vėlesnę šio kalbėtojo kalbą';

  @override
  String get updateSummaryWithNewNames => 'Atnaujinti santrauką su naujais vardais';

  @override
  String get syncStatusUnsupportedAudio => 'Nepavyko nuskaityti garso — sinchronizuoti negalima';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Ką gali dėl manęs padaryti?',
        'goal': 'Padėk man išsikelti tikslą',
        'activity': 'Apibendrink mano naujausią veiklą',
        'improve': 'Kaip galiu tobulėti?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Kitą savaitę';

  @override
  String get clearSearch => 'Išvalyti paiešką';

  @override
  String get filterBySpeaker => 'Filtruoti pagal kalbėtoją';

  @override
  String get notNow => 'Ne dabar';

  @override
  String get discard => 'Atmesti';

  @override
  String get keepEditing => 'Tęsti redagavimą';

  @override
  String get discardChangesTitle => 'Atmesti pakeitimus?';

  @override
  String get discardChangesMessage => 'Neišsaugoti pakeitimai bus prarasti.';

  @override
  String get pause => 'Pristabdyti';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ištrinti pokalbius ($count)?',
      one: 'Ištrinti 1 pokalbį?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Taip pat bus ištrinti susiję garso įrašai, užduotys ir prisiminimai. Jūsų parašyti ar redaguoti prisiminimai išliks.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ištrinta pokalbių: $count',
      one: 'Ištrintas 1 pokalbis',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Perkelta pokalbių: $count',
      one: 'Perkeltas 1 pokalbis',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Nepavyko perkelti pokalbių';

  @override
  String discardedConversationTitle(String duration) {
    return 'Atmesta · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Čia rodomi įrašyti pokalbiai. Pirmam įrašyti pradžios ekrane bakstelėkite įrašymo mygtuką.';

  @override
  String get conversationMap => 'Pokalbių žemėlapis';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pokalbių: $count',
      one: '1 pokalbis',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Užduočių: $count',
      one: '1 užduotis',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Atgal 10 sekundžių';

  @override
  String get skipForward10Seconds => 'Pirmyn 10 sekundžių';

  @override
  String get failedToShareRecap => 'Nepavyko bendrinti santraukos';

  @override
  String get captureOfflineBuffering => 'Neprisijungta, buferizuojama';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Neprisijungta, buferizuojama · $minutes min.';
  }

  @override
  String get memoryDetailsTitle => 'Prisiminimas';

  @override
  String get editMemoryTitle => 'Redaguoti prisiminimą';

  @override
  String get newMemoryTitle => 'Naujas prisiminimas';

  @override
  String get memoryReadOnlyHint => 'Šis prisiminimas saugomas kaip istorija ir jo redaguoti negalima.';

  @override
  String get openConversation => 'Atidaryti pokalbį';

  @override
  String get memoryGraphTitle => 'Prisiminimų grafas';

  @override
  String get memoryReviewTitle => 'Ką šiandien sužinojau';

  @override
  String get memoryReviewRight => 'Teisinga';

  @override
  String get memoryReviewWrong => 'Neteisinga';

  @override
  String get memoryReviewFix => 'Pataisyti';

  @override
  String get memoryReviewConfirmed => 'Patvirtinta.';

  @override
  String get memoryReviewDropped => 'Pašalinta iš jūsų prisiminimų.';

  @override
  String get memoryReviewUpdated => 'Atnaujinta.';

  @override
  String get memoryReviewSaveFailed => 'Nepavyko išsaugoti, bandykite dar kartą';

  @override
  String get indentTask => 'Įtraukti';

  @override
  String get outdentTask => 'Sumažinti įtrauką';

  @override
  String get goalDeleted => 'Tikslas ištrintas';

  @override
  String get sharedTasksAcceptFailed => 'Nepavyko priimti šių užduočių. Galbūt šį bendrinimą jau priėmėte.';

  @override
  String get pausePlayback => 'Pristabdyti';

  @override
  String get deleteSample => 'Ištrinti pavyzdį';

  @override
  String get deletePersonTitle => 'Ištrinti asmenį?';

  @override
  String get deletePersonLabel => 'Ištrinti asmenį';

  @override
  String get noPeopleYet => 'Asmenų dar nėra';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ištrinti užduotis ($count)?',
      one: 'Ištrinti 1 užduotį?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Užduočių: $count',
      one: '1 užduotis',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Neatliktos užduotys: $count',
      one: 'Turite 1 neatliktą užduotį',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Į jūsų sąrašą įtraukta užduočių: $count',
      one: 'Į jūsų sąrašą įtraukta 1 užduotis',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pridėti užduotis ($count)',
      one: 'Pridėti 1 užduotį',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'užduotimis ($count)',
      one: '1 užduotimi',
    );
    return '$name pasidalijo $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Eksportuota į $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Terminas $date';
  }

  @override
  String get linkEvent => 'Susieti įvykį';

  @override
  String get noCalendarEventsNearby => 'Apie šį laiką kalendoriaus įvykių nerasta.';

  @override
  String get suggestedEvent => 'Siūloma';

  @override
  String get openInGoogleCalendar => 'Atidaryti „Google“ kalendoriuje';

  @override
  String get shareWithAttendees => 'Bendrinti su dalyviais';

  @override
  String get unlinkCalendarEvent => 'Atsieti kalendoriaus įvykį';

  @override
  String meetingNotesSubject(String title) {
    return 'Užrašai: $title';
  }

  @override
  String get previousResult => 'Ankstesnis rezultatas';

  @override
  String get nextResult => 'Kitas rezultatas';

  @override
  String get playFromHere => 'Leisti nuo čia';

  @override
  String get shareConversationQuestion => 'Bendrinti pokalbį?';

  @override
  String get conversationTasksEmptyMessage => 'Šio pokalbio užduotys bus rodomos čia.';

  @override
  String get noPendingTasks => 'Laukiančių užduočių nėra';

  @override
  String nCompleted(int count) {
    return 'Atlikta: $count';
  }

  @override
  String get identifySpeaker => 'Nustatyti kalbėtoją';

  @override
  String get couldNotLoadCheckout => 'Nepavyko įkelti apmokėjimo puslapio. Patikrinkite ryšį ir bandykite dar kartą.';

  @override
  String get phoneFreeCallLimitReached => 'Pasiektas mėnesio nemokamų skambučių limitas. Jis atsinaujins kitą mėnesį.';

  @override
  String get couldNotLoadImportHistory => 'Nepavyko įkelti importavimo istorijos';

  @override
  String get phoneCallButton => 'Skambinti';

  @override
  String get searchContacts => 'Ieškoti kontaktų';

  @override
  String get phoneContactsAccessTitle => 'Leisti prieigą prie kontaktų';

  @override
  String get phoneSelectCountryTitle => 'Pasirinkite šalį';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Nėra patvirtintų numerių';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Patvirtinkite savo numerį, kad galėtumėte skambinti per Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Nepavyko ištrinti šio numerio';

  @override
  String get forgetDeviceConfirmTitle => 'Pamiršti įrenginį?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi nebesijungs prie šio įrenginio.';

  @override
  String get deviceForgottenMessage => 'Įrenginys pamirštas';

  @override
  String get unpairDeviceConfirmTitle => 'Atsieti įrenginį?';

  @override
  String get rollBack => 'Grąžinti';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Omi įrenginio diagnostika';

  @override
  String get diagnosticsFailBadge => 'Nepavyko';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'vėl prisijungta per $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}d';
  }

  @override
  String durationAgo(String duration) {
    return 'prieš $duration';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Naudoja jūsų pagrindinę kalbą';

  @override
  String get creatorPayouts => 'Išmokos kūrėjams';

  @override
  String get sttLanguageOverride => 'Pakeisti';

  @override
  String get sttUsePrimaryLanguage => 'Naudoti pagrindinę kalbą';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Šis teikėjas nepalaiko $language, todėl naudoja $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Aptikta RAM: $ram GB. Rekomenduojamas minimumas: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Aptiktas modelis: $model (senesnis nei iPhone XS). Atpažinimas įrenginyje gali būti lėtesnis.';
  }

  @override
  String get copyLogs => 'Kopijuoti žurnalus';

  @override
  String get openProviderDocs => 'Atidaryti dokumentaciją';

  @override
  String get getApiKey => 'Gauti API raktą';

  @override
  String get showApiKey => 'Rodyti API raktą';

  @override
  String get hideApiKey => 'Slėpti API raktą';

  @override
  String removeVocabularyWord(String word) {
    return 'Pašalinti $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count žodžiai',
      one: '1 žodis',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Šį mėnesį liko $remaining iš $limit nemokamų skambučių';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Šį mėnesį liko $remaining iš $limit nemokamų skambučių · iki $minutes min kiekvienas';
  }

  @override
  String get appCreators => 'Programėlių kūrėjai';

  @override
  String get homeScreen => 'Pradinis ekranas';

  @override
  String get phoneCalls => 'Skambučiai';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Prieš transkribavimą praleidžia tylųjį garsą, kad sumažintų išlaidas.';

  @override
  String get flashCustomFirmware => 'Įdiegti pasirinktinę programinę aparatinę įrangą';

  @override
  String get flashCustomFirmwareDescription => 'Įdiekite pasirinktinius programinės aparatinės įrangos leidimus';

  @override
  String get selectFirmwareZip => 'Pasirinkite programinės aparatinės įrangos ZIP failą';

  @override
  String get customFirmwareWarning =>
      'Pasirinktinė programinė aparatinė įranga gali sugadinti įrenginį. Įsitikinkite, kad tai tinkamas Omi leidimas, ir neatjunkite įrenginio atnaujinimo metu.';

  @override
  String get firmwareFlashed => 'Programinė aparatinė įranga įdiegta';

  @override
  String get deviceWillRestart => 'Įrenginys bus paleistas iš naujo.';

  @override
  String get exportFailedTryAgain => 'Eksportuoti nepavyko. Bandykite dar kartą.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Įrenginys: $deviceName';
  }

  @override
  String get keepSubscription => 'Palikti prenumeratą';

  @override
  String get couldNotLoadPage => 'Nepavyko įkelti puslapio. Patikrinkite ryšį ir bandykite dar kartą.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return '$current veiksmas iš $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Šios bendrinamos užduotys nerastos arba nuorodos galiojimas baigėsi.';

  @override
  String get sharedTasksUnknownSender => 'Kažkas';

  @override
  String get allow => 'Leisti';

  @override
  String get permissionAllowed => 'Leidžiama';

  @override
  String get permissionBlockedHint => 'Išjungta nustatymuose. Norėdami naudoti, leiskite tai ten.';

  @override
  String get useDifferentAccount => 'Naudoti kitą paskyrą';

  @override
  String onboardingStepOf(int current, int total) {
    return '$current veiksmas iš $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Leiskite Omi veikti kelias dienas. Jūsų pokalbiai, prisiminimai ir darbai pradės kauptis.';

  @override
  String get cantFindDeviceHint =>
      'Nerandate įrenginio? Įsitikinkite, kad jis įjungtas ir netoli telefono, tada ieškokite dar kartą.';

  @override
  String get scanAgain => 'Ieškoti dar kartą';

  @override
  String get howToPair => 'Kaip susieti';

  @override
  String get contactSupportAction => 'Susisiekti su pagalba';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName neprisijungęs. Paspauskite jo mygtuką, kad pažadintumėte, ir bandykite dar kartą.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Akumuliatorius $level %';
  }

  @override
  String get updateOmiGlassFirmware => 'Atnaujinti OmiGlass programinę aparatinę įrangą';

  @override
  String get deviceConnecting => 'Jungiamasi…';

  @override
  String get recordOptionsTip => 'Patarimas: norėdami įrašyti skambutį, bakstelėkite rodyklę ant įrašymo mygtuko.';

  @override
  String get firmwareUpdateFailedTitle => 'Atnaujinti nepavyko';

  @override
  String get firmwareUpdateFailedMessage =>
      'Atnaujinimas nebaigtas. Įrenginyje vis dar yra dabartinė programinė aparatinė įranga, jį saugu naudoti. Įkraukite jį, laikykite prie telefono ir bandykite dar kartą.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Atnaujinimo atsisiųsti nepavyko, įrenginys nepakeistas. Patikrinkite interneto ryšį ir bandykite dar kartą.';

  @override
  String get firmwareBatteryUnavailable =>
      'Akumuliatoriaus įkrovos lygis dar nepasiekiamas. Šiek tiek palaukite ir prisijunkite iš naujo, jei niekas nepasikeis.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Akumuliatorius $level %. Prieš atnaujindami įkraukite įrenginį bent iki 30 %.';
  }

  @override
  String get startUpdate => 'Pradėti atnaujinimą';

  @override
  String get otaNotSupported => 'Šios programinės aparatinės įrangos negalima atnaujinti per „Wi-Fi“.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Nepavyko prisijungti prie $deviceName. Laikykite jį įjungtą ir netoli, tada bandykite dar kartą.';
  }

  @override
  String get otaUpdateUnavailable => 'Šis atnaujinimas dabar nepasiekiamas. Bandykite vėliau.';

  @override
  String get otaStarting => 'Pradedamas atnaujinimas…';

  @override
  String get otaStartFailed =>
      'Nepavyko pradėti atnaujinimo. Patikrinkite „Wi-Fi“ pavadinimą ir slaptažodį ir bandykite dar kartą.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName paleidžiamas iš naujo su nauja programine aparatine įranga.';
  }

  @override
  String get otaUpdateCancelled => 'Atnaujinimas atšauktas';

  @override
  String get cancelUpdate => 'Atšaukti atnaujinimą';

  @override
  String get otaKeepNearby => 'Atnaujinimo metu laikykite įrenginį įjungtą ir netoli, neuždarykite programėlės.';

  @override
  String get otaWifiConnecting => 'Jungiamasi prie „Wi-Fi“…';

  @override
  String get otaWifiConnected => 'Prisijungta prie „Wi-Fi“';

  @override
  String get otaWifiFailed => 'Nepavyko prisijungti prie „Wi-Fi“. Patikrinkite tinklo pavadinimą ir slaptažodį.';

  @override
  String get otaDownloadFailed =>
      'Nepavyko atsisiųsti programinės aparatinės įrangos. Patikrinkite „Wi-Fi“ ryšį ir bandykite dar kartą.';

  @override
  String get otaInstallFailed => 'Įdiegti nepavyko. Įrenginyje vis dar yra dabartinė programinė aparatinė įranga.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName atnaujintas ir pats pasileis iš naujo.';
  }

  @override
  String get showPassword => 'Rodyti slaptažodį';

  @override
  String get hidePassword => 'Slėpti slaptažodį';

  @override
  String get appNotFoundOrRemoved => 'Ši programėlė nebėra pasiekiama';

  @override
  String get startupFailedTitle => 'Nepavyko paleisti Omi';

  @override
  String get startupFailedMessage =>
      'Kažkas nutiko ne taip, kai Omi buvo paleidžiama. Patikrink ryšį ir bandyk dar kartą.';

  @override
  String get startupFailedConfigMessage =>
      'Šioje Omi versijoje yra konfigūracijos problema. Tai nėra jūsų įrenginio problema. Susisiek su pagalba ir pridėk toliau pateiktą informaciją.';

  @override
  String get discardRecordingTitle => 'Atmesti įrašą?';

  @override
  String get discardRecordingMessage => 'Tavo balso pavyzdys dar neišsaugotas. Jei dabar išeisi, jis bus atmestas.';

  @override
  String get keepRecording => 'Tęsti įrašymą';

  @override
  String get view => 'Peržiūrėti';

  @override
  String appDataAccessTitle(String appName) {
    return 'Leisti $appName prieigą?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName gaus jūsų pokalbius, prisiminimus ir įrašus savo kūrėjo serveryje. Omi neatsako už tai, kaip ten naudojami šie duomenys.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName išjungta';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count įvertinimai',
      one: '1 įvertinimas',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Ekrano kopija $index iš $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Pokalbis su $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return '$appName nustatymai';
  }

  @override
  String get appOptions => 'Programėlės parinktys';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Prieiga išliks iki dabartinio atsiskaitymo laikotarpio pabaigos.';

  @override
  String get chatSendMessage => 'Siųsti žinutę';

  @override
  String get chatAddAttachment => 'Pridėti priedą';

  @override
  String get removeAttachment => 'Pašalinti priedą';

  @override
  String get chatRemoveSelectedText => 'Pašalinti cituojamą tekstą';

  @override
  String get chatOfflineHint => 'Esate neprisijungę. Prisijunkite, kad galėtumėte siųsti žinutes.';

  @override
  String get chatReplyFailed => 'Omi nepavyko atsakyti. Patikrinkite ryšį ir bandykite dar kartą.';

  @override
  String disableAppNamed(String appName) {
    return 'Išjungti $appName';
  }

  @override
  String get whatWentWrong => 'Kas buvo negerai?';

  @override
  String get selectAReason => 'Pasirinkite priežastį';

  @override
  String get submit => 'Pateikti';

  @override
  String get feedbackReasonTooVerbose => 'Per daug žodžių';

  @override
  String get feedbackReasonIncorrect => 'Neteisinga arba išgalvota';

  @override
  String get feedbackReasonNotHelpful => 'Nenaudinga arba nesusiję';

  @override
  String get feedbackReasonIgnoredInstructions => 'Nesilaikė nurodymų';

  @override
  String get additionalFeedbackOptional => 'Papildomi atsiliepimai (neprivaloma)';

  @override
  String get helpful => 'Naudinga';

  @override
  String daySummaryForDate(String date) {
    return 'Dienos santrauka · $date';
  }

  @override
  String get chatStarterYesterday => 'Ką veikiau vakar?';

  @override
  String get chatStarterDoDifferently => 'Ką šiandien galėčiau daryti kitaip?';

  @override
  String get chatStarterTeachMe => 'Ar gali išmokyti mane ko nors naujo?';

  @override
  String get thinking => 'Galvoju';

  @override
  String get couldNotLoadWhatsNew => 'Nepavyko įkelti naujienų';

  @override
  String get githubRepositoryUrl => 'GitHub saugyklos URL';

  @override
  String get githubRepositoryUrlHint => 'Nuoroda į programėlės šaltinio kodo saugyklą';

  @override
  String get triggerEvents => 'Paleidimo įvykiai';

  @override
  String get noAppsInCategoryYet => 'Šioje kategorijoje dar nėra programėlių';

  @override
  String get scopes => 'Aprėptys';

  @override
  String get aiAppGeneratorBannerTitle => 'Sukurkite programėlę su DI vienu palietimu';

  @override
  String get refreshManifest => 'Atnaujinti manifestą';

  @override
  String versionLabel(String version) {
    return 'Versija $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ naudotojų';
  }

  @override
  String get discovery => 'Atradimas';

  @override
  String get chatBlockShowMore => 'Rodyti daugiau';

  @override
  String get chatBlockShowLess => 'Rodyti mažiau';

  @override
  String get triggerEvent => 'Paleidimo įvykis';

  @override
  String get webhookUrl => 'Webhook URL';

  @override
  String get appHomeUrl => 'Programėlės pagrindinio puslapio URL';

  @override
  String get authUrl => 'Autentifikavimo URL';

  @override
  String get setupCompletedUrl => 'Sąrankos užbaigimo URL';

  @override
  String get chatToolsManifestUrl => 'Pokalbių įrankių manifesto URL';

  @override
  String get invalidWebhookUrlError => 'Įveskite galiojantį webhook URL';

  @override
  String get githubRepositoryUrlRequired => 'GitHub saugyklos URL yra privalomas';

  @override
  String get removeScreenshot => 'Pašalinti ekrano kopiją';

  @override
  String get addScreenshot => 'Pridėti ekrano kopiją';

  @override
  String get aiGenRegenerateIcon => 'Sugeneruoti piktogramą iš naujo';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Programėlės: $count',
      one: '1 programėlė',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Generuoti aprašymą';

  @override
  String get selectImageFileTitle => 'Pasirinkite vaizdo failą';

  @override
  String get selectThumbnailImageTitle => 'Pasirinkite miniatiūrą';

  @override
  String get appIdNotFoundError => 'Programos ID nerastas';

  @override
  String get manifestRefreshedSuccess => 'Manifestas sėkmingai atnaujintas';

  @override
  String get manifestRefreshFailed => 'Nepavyko atnaujinti manifesto';

  @override
  String get captureRecordingsSheetTitle => 'Šio pokalbio įrašai';

  @override
  String get captureRecordingSeparate => 'Atskirti…';

  @override
  String get captureRecordingSeparateTitle => 'Atskirti šį įrašą?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording bus rodomas kaip atskiras pokalbis ir daugiau nebus grupuojamas su šiuo įvykiu.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Atskirti';

  @override
  String get captureRecordingSeparateFailed => 'Nepavyko atskirti. Bandykite dar kartą.';

  @override
  String get captureRecordingOpenFailed => 'Nepavyko atidaryti šio įrašo.';

  @override
  String get captureRecordingViewing => 'Peržiūrite šį įrašą';

  @override
  String captureRecordedBy(String devices) {
    return 'Įrašė $devices';
  }

  @override
  String get captureSourceDesktop => 'Kompiuteris';

  @override
  String get renameConversation => 'Pervadinti';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Įrašų: $count',
      one: '1 įrašas',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Pakabukas';

  @override
  String get conversationDeveloperTools => 'Kūrėjo įrankiai pokalbiuose';

  @override
  String get conversationDeveloperToolsDescription =>
      'Rodyti pokalbio meniu „Kopijuoti pokalbio ID“ ir „Išbandyti raginimą“';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'dar $count',
      many: 'dar $count',
      few: 'dar $count',
      one: 'dar 1',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Įrašymas ir transkripcija';

  @override
  String get notificationsAndDisplay => 'Pranešimai ir rodinys';

  @override
  String get helpAndAbout => 'Pagalba ir apie';

  @override
  String get speakerTagPromptTitle => 'Padėkite Omi atpažinti balsus';

  @override
  String get speakerTagPromptIsThisYou => 'Ar tai buvote jūs?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Ar tai $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Kas tai?';

  @override
  String get speakerTagPromptThatsMe => 'Tai aš';

  @override
  String get speakerTagPromptNotMe => 'Ne aš';

  @override
  String get speakerTagPromptSomeoneNew => 'Kažkas naujas';

  @override
  String get speakerTagPromptDontKnow => 'Kažkas, ko nepažįstu';

  @override
  String get speakerTagPromptNotSure => 'Nesu tikras';

  @override
  String get speakerTagPromptPlayClip => 'Leisti įrašą';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Įsiminti žmonių, kuriuos pavadinate, balsus';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi išsaugo trumpą balso pavyzdį, kad kitą kartą juos atpažintų. Tai galite bet kada pakeisti nustatymuose.';

  @override
  String get speakerTagPromptThanks => 'Ačiū! Omi geriau atpažins balsus.';

  @override
  String get speakerTagPromptNameHint => 'Vardas';

  @override
  String get speakerTagPromptClipUnavailable => 'Nepavyko paleisti šio įrašo';

  @override
  String get speakerTagPromptAnswerFailed => 'Nepavyko išsaugoti. Bandykite dar kartą.';

  @override
  String get voiceSettingsAskToTag => 'Prašyti manęs pažymėti balsus';

  @override
  String get voiceSettingsAskToTagSubtitle => 'Kartais Omi paklaus, kas kalbėjo jūsų naujausiuose pokalbiuose';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Kai ką nors pavadinate, Omi išsaugo trumpą balso pavyzdį, kad kitą kartą jį atpažintų';

  @override
  String get leaveBlank => 'Palikite tuščią';

  @override
  String get mcpOAuthSetup =>
      'claude.ai svetainėje pridėkite pasirinktinę jungtį ir įklijuokite serverio URL. Jei Claude paprašys išplėstinio OAuth Client ID, naudokite toliau pateiktą reikšmę ir palikite slaptažodį tuščią — niekada nenaudokite savo MCP API rakto kaip OAuth paslapties.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Pridėti prie ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'Claude Desktop → Settings → Connectors svetainėje pridėkite pasirinktinę jungtį ir įklijuokite serverio URL. Jei Claude paprašys išplėstinio OAuth Client ID, naudokite toliau pateiktą reikšmę ir palikite slaptažodį tuščią — niekada nenaudokite savo MCP API rakto kaip OAuth paslapties.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Transkripcijos neprieinamos, įrašymas tęsiamas įrenginyje ir bus apdorotas vėliau';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Laukiančios transkripcijos $pending/$total';
  }

  @override
  String get captureSourceCall => 'Skambutis';

  @override
  String get captureSourcePhoneMic => 'Telefono mikrofonas';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Tęsti';

  @override
  String get finish => 'Baigti';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Pakabukas pristabdytas · tęs, kai baigsite';

  @override
  String get pendantIsListeningTitle => 'Jūsų pakabukas klausosi';

  @override
  String get oneSourceAtATime => 'Omi vienu metu įrašo tik iš vieno šaltinio.';

  @override
  String get recordWithPhoneInstead => 'Verčiau įrašyti telefonu';

  @override
  String get pendantPausesUntilYouFinish => 'Pakabukas pristabdomas, kol baigsite';

  @override
  String get pendantPausesDuringCall => 'Pakabukas pristabdomas skambučio metu';

  @override
  String get keepUsingPendant => 'Toliau naudoti pakabuką';

  @override
  String get recordWith => 'Įrašyti naudojant';

  @override
  String get moreWaysToRecord => 'Daugiau įrašymo būdų';

  @override
  String get openCall => 'Atidaryti skambutį';

  @override
  String get captureRecoveryBannerTitle => 'Omi nesiunčia garso';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Prieš įrašinėdami telefonu, sustabdykite „Transcribe Later“ pakabuke.';

  @override
  String get captureNotTranscribing => 'Neperrašoma';

  @override
  String get captureAudioSavedTranscribesLater => 'Garsas išsaugotas, bus perrašytas vėliau';

  @override
  String get captureBannerTryReconnect => 'Pabandyti prisijungti iš naujo';

  @override
  String get captureBannerRetrySync => 'Pakartoti sinchronizavimą';

  @override
  String get captureWedgeBleExplanation =>
      'Bluetooth ryšys su jūsų Omi nutrūko, todėl garsas nepasieka programos. Omi toliau įrašinėja įrenginyje ir sinchronizuos, kai ryšys atsistatys. Bandymas iš naujo vėl užmezga ryšį; jei tai ir toliau nepavyksta, patikrinkite įrenginį skiltyje Nustatymai > Įrenginys.';

  @override
  String get captureConnecting => 'Jungiamasi…';

  @override
  String get captureNoAudioDetail => 'Pakabukas prijungtas, tačiau joks garsas nepasiekia jūsų telefono';

  @override
  String get captureIngressNeedsReconnect => 'Garsas nepasiekia programos — iš naujo prijunkite Omi';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Programa nebegauna gauti garso iš Omi įrenginio ir nepavyko automatiškai atkurti ryšio. Atjunkite ir vėl prijunkite įrenginį — įrenginio nustatymuose arba jį išjungdami ir vėl įjungdami. Įrenginyje išsaugotas garsas bus sinchronizuotas vėliau.';

  @override
  String get captureStillRecording => 'Įrašymas tęsiamas';

  @override
  String get captureMicInUseElsewhere => 'Mikrofoną naudoja kita programa';

  @override
  String get captureMicInterruptedDetail =>
      'Skambutis ar kita programa užėmė mikrofoną, todėl Omi dabar negirdi. Omi tęs pats, kai mikrofonas atsilaisvins. Viskas, kas įrašyta iki šiol, išsaugota.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Jūsų pasirinkta kalbos atpažinimo paslauga nepasiekiama. Omi laiko garsą šiame telefone ir išsiųs jį, kai paslauga vėl veiks. Niekas neprarandama.';

  @override
  String get captureStarting => 'Paleidžiama…';

  @override
  String get capturePhoneStorageFull => 'Telefono atmintis pilna';

  @override
  String get captureStorageAlmostFull => 'Atmintis beveik pilna';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name ir kiti';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Klausykitės „Omi“ atsakymų';

  @override
  String get deviceOnboardingVoiceReplySample => 'Supratau. Kitas jūsų susitikimas prasidės po dvidešimties minučių.';

  @override
  String get deviceOnboardingAllSetTitle => 'Viskas paruošta';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Palieskite eilutę, kad ją peržiūrėtumėte arba pakeistumėte.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'Kai klausiate mygtuku, Omi gali perskaityti atsakymą garsiai.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Išgirskite savo paskutinį atsakymą';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Leidžiamas paskutinis jūsų atsakymas...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Tel. $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Per telefono garsiakalbį';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Per esamą garso išvestį';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Atsakymai lieka ekrane. Nieko nekalbama.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Privatus. Kalba tik per AirPods, Bluetooth arba laidines ausines.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription => 'Naudoja telefono garsiakalbį, kai neprijungtos ausinės.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi tylės. Atsakymai vis tiek rodomi programoje.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device prijungtas. Čia kalbės Omi.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Neprijungtos ausinės. Omi tyli, kol kai kuriuos prijungiate.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Groja per $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Groja garsiai per telefono garsiakalbį.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Tai galite bet kada pakeisti numeriu $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Pakartokite šią kelionę bet kuriuo metu $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Ausinės';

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
  String get usageMinutes => 'minučių';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Užduotys';

  @override
  String get usageMonth => 'Šį mėnesį';

  @override
  String get usageYear => 'Šiais metais';

  @override
  String get usageAll => 'Visą laiką';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Išvaizda';

  @override
  String get appearanceSystem => 'Sistema';

  @override
  String get appearanceLight => 'Šviesus';

  @override
  String get appearanceDark => 'Tamsus';

  @override
  String get chatDiscardRecording => 'Atmesti';

  @override
  String get voiceQuestionNoSpeech => 'Neišgirdau — bandykite dar kartą';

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
  String get searchPeople => 'Ieškoti žmonių';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Pridėti „$query“ kaip naują asmenį';
  }

  @override
  String showAllPeople(int count) {
    return 'Rodyti visus asmenis ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'Labas, $name, klausk ko tik nori';
  }

  @override
  String get activity => 'Veikla';

  @override
  String get places => 'Vietos';

  @override
  String get recaps => 'Santraukos';

  @override
  String get recent => 'Naujausi';

  @override
  String get searchPartialFailure => 'Kai kurių rezultatų nepavyko įkelti';

  @override
  String get peopleSearchPlaceholder => 'Ieškoti žmonių';

  @override
  String get peopleNotHeardYet => 'Dar negirdėta';

  @override
  String get peopleRecent => 'Naujausi';

  @override
  String get deletePeopleMessage =>
      'Tai pašalins jų balso pavyzdžius ir to atšaukti negalima. Jų replikos ankstesniuose pokalbiuose taps be vardo kalbėtojais.';

  @override
  String get personTalkTime => 'Kalbėjimo laikas';

  @override
  String get personLastHeard => 'Paskutinį kartą girdėta';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ištrinti žmones: $count?',
      one: 'Ištrinti 1 žmogų?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Trūksta balso';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Asmenų: $count',
      one: '1 asmuo',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Atitinkančių asmenų nėra';

  @override
  String get deselectAll => 'Atžymėti viską';

  @override
  String get voiceRecognitionSettings => 'Balso atpažinimas';

  @override
  String get greetingMorning => 'Labas rytas';

  @override
  String get greetingAfternoon => 'Laba diena';

  @override
  String get greetingEvening => 'Labas vakaras';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Ką norite sužinoti?';

  @override
  String get askSuggestDecide => 'Ką šiandien nusprendžiau?';

  @override
  String get askSuggestOwe => 'Ką dar esu skolingas žmonėms?';

  @override
  String get askSuggestNotice => 'Ką pastebėjo Omi?';

  @override
  String get pastChats => 'Ankstesni pokalbiai';

  @override
  String get newChat => 'Naujas pokalbis';

  @override
  String get startFresh => 'Pradėti iš naujo';

  @override
  String get noPastChats => 'Jūsų pokalbiai su Omi rodomi čia.';

  @override
  String get deleteChatQuestion => 'Ištrinti šį pokalbį?';

  @override
  String get deleteChatMessage => 'Jis visam laikui dings iš ankstesnių pokalbių.';

  @override
  String get deleteChat => 'Ištrinti pokalbį';

  @override
  String get appsAskWith => 'Klauskite Omi su';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count pokalbiai šiandien.',
      one: '1 pokalbis šiandien.',
      zero: 'Šiandien pokalbių nėra.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Kas buvo ekrane';

  @override
  String get meetingScreenshotFallbackCaption => 'Šio susitikimo ekrano kopija';

  @override
  String get deleteMeetingScreenshotTitle => 'Ištrinti ekrano kopiją?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Ekrano kopija bus pašalinta iš šio susitikimo užrašo. Šio veiksmo anuliuoti negalima.';

  @override
  String get conversationSummaryFailed => 'Santrauka nepavyko';

  @override
  String get reconnectionsRecent => 'Persijungimai iš naujo (paskutinės 7 dienos)';

  @override
  String get failedConnections => 'Nepavykę ryšiai';

  @override
  String get failedConnectionsRecent => 'Nepavykę ryšiai (paskutinės 7 dienos)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count nuo susiejimo';
  }

  @override
  String get peopleFilterLowConfidence => 'Mažas tikrumas';

  @override
  String get peopleFilterPinned => 'Prisegti';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Prisegta: $count',
      one: '1 prisegtas',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Patvirtintas';

  @override
  String get confidenceLikely => 'Tikėtinas';

  @override
  String get confidenceUnverified => 'Nepatvirtintas';

  @override
  String confidenceMeterLabel(String level) {
    return 'Tikrumas: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pažymėjote kartų: $count',
      one: 'Pažymėjote vieną kartą',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pasirinkta pasiūlymų: $count',
      one: 'Pasirinkta 1 pasiūlyme',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Patvirtinote $count automatinių pažymėjimų',
      one: 'Patvirtinote 1 automatinį pažymėjimą',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Pažymėta automatiškai, dar nepatvirtinta';

  @override
  String get confidenceReasonNeverConfirmed => 'Niekada nepatvirtinta';

  @override
  String get confidenceReasonCorrected => 'Pataisėte jo atitikmenį';

  @override
  String get confidenceReasonVoiceReady => 'balsas išsaugotas';

  @override
  String get confidenceReasonNeedsVoice => 'balso pavyzdžio dar nėra';

  @override
  String get confidenceReasonNotHeard => 'dar negirdėta';

  @override
  String get confidenceSheetTitle => 'Tikrumas';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi atpažįsta $name balsą, ir jūs tai patvirtinote.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi dažniausiai atpažįsta $name balsą, bet patvirtinote tik kelis kartus.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Dar nepažymėjote ir nepatvirtinote $name, todėl Omi nėra tikras, ar atpažįsta to asmens balsą.';
  }

  @override
  String get confidenceEvidenceHeader => 'Įrodymai';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Jūs pažymėjote pokalbiuose: $count',
      one: 'Jūs pažymėjote 1 pokalbyje',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Taip pasiūlymuose: $count',
      one: 'Taip 1 pasiūlyme',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pasirinkta pasiūlymų: $count',
      one: 'Pasirinkta 1 pasiūlyme',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Patvirtinote $count automatinių pažymėjimų',
      one: 'Patvirtinote 1 automatinį pažymėjimą',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pakeitėte $count automatinių pažymėjimų kitiems asmenims',
      one: 'Pakeitėte 1 automatinį pažymėjimą kitam asmeniui',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count automatinių pažymėjimų dar nepatvirtinta',
      one: '1 automatinis pažymėjimas dar nepatvirtintas',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Balso pavyzdys paruoštas';

  @override
  String get evidenceNoVoice => 'Balso pavyzdžio dar nėra';

  @override
  String get evidenceNotHeard => 'Dar negirdėta pokalbyje';

  @override
  String get evidenceNothing => 'Dar nepažymėjote ir nepatvirtinote';

  @override
  String get effectCountsALot => 'Labai padeda';

  @override
  String get effectCounts => 'Padeda';

  @override
  String get effectCountsALittle => 'Šiek tiek padeda';

  @override
  String get effectBarelyCounts => 'Vos padeda';

  @override
  String get effectCountsAgainst => 'Kenkia';

  @override
  String get effectNeeded => 'Reikia, kad būtų patvirtintas';

  @override
  String get confidenceToReachConfirmed => 'Kad taptų patvirtintas';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi taip pat reikia $name balso pavyzdžio. Pažymėkite, kai įjungta „Prisiminti balsus“.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name yra Patvirtintas. Daugiau nieko daryti nereikia.';
  }

  @override
  String get confidenceFootnote =>
      'Labiausiai vertinamos jūsų pažymėjimai ir patvirtinimai. Automatiniai pažymėjimai mažai ką reiškia, kol jų nepatvirtinate.';

  @override
  String get personWhyConfidence => 'Kodėl?';

  @override
  String pinPersonTitle(String name) {
    return 'Prisegti $name';
  }

  @override
  String get pinAction => 'Prisegti';

  @override
  String get unpinAction => 'Atsegti';

  @override
  String personPinnedToast(String name) {
    return 'Prisegta: $name';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'Atsegta: $name';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Kodėl $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Ištrinti $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return 'Prisegta: $name. Balso pavyzdžiai bus pašalinti, Omi nustos atpažinti šį asmenį, o ankstesnėse transkripcijose jis bus rodomas kaip bevardis kalbėtojas. Šio veiksmo atšaukti negalima.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Ištrinti $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Omi abejoja dėl žmonių: $count',
      one: 'Omi abejoja dėl 1 asmens',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody =>
      'Dažniausiai neteisingai išgirsti vardai. Peržiūrėkite ir pašalinkite tuos, kurie nėra tikri.';

  @override
  String get reviewAction => 'Peržiūrėti';

  @override
  String get cleanUpTitle => 'Sutvarkymas';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi abejoja dėl šių žmonių: $count. Dauguma yra neteisingai išgirsti vardai iš transkripcijų. Nuimkite varnelę prie tų, kuriuos norite palikti.',
      one: 'Omi abejoja dėl šio asmens. Nuimkite varnelę, jei norite jį palikti.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Prisegti žmonės niekada neįtraukiami į sutvarkymą.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ištrinti žmonių: $count',
      one: 'Ištrinti 1 asmenį',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ištrinta žmonių: $count',
      one: 'Ištrintas 1 asmuo',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Nėra ką tvarkyti';

  @override
  String get cleanUpNothingMessage => 'Omi šiuo metu dėl nieko neabejoja.';

  @override
  String get selectAllSkipsPinned =>
      'Pasirinkus viską, prisegti žmonės praleidžiami. Ištrinkite juos po vieną jų puslapyje.';

  @override
  String get pinnedNotSelectable => 'Prisegtas, negalima pasirinkti';

  @override
  String get ignoredVoicesTitle => 'Ignoruojami balsai';

  @override
  String get ignoredVoicesSubtitle => 'TV, tinklalaidės ir kiti balsai, kuriuos pažymėjote kaip „Ne asmuo“';

  @override
  String get ignoredVoicesEmpty => 'Ignoruojamų balsų nėra';

  @override
  String get restoreAction => 'Atkurti';

  @override
  String get voiceRestoredToast => 'Omi gali vėl paklausti apie šį balsą';

  @override
  String get speakerTagPromptSomeoneElse => 'Kažkas kitas…';

  @override
  String get speakerTagPromptNotAPerson => 'Ne asmuo';

  @override
  String get speakerTagPromptNotSureAction => 'Nežinau';

  @override
  String get speakerTagPromptThatsMeAction => 'Tai aš';

  @override
  String get speakerTagPromptClosestVoices => 'Artimiausi balsai';

  @override
  String get speakerTagPromptRecentPeople => 'Žmonės, su kuriais neseniai kalbėjote';

  @override
  String get voiceMatchClose => 'Artimas atitikmuo';

  @override
  String get voiceMatchPossible => 'Galimas atitikmuo';

  @override
  String get voiceMatchWeak => 'Silpnas atitikmuo';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Balso atitikimas: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Jūsų atsakymas padeda Omi kitą kartą atpažinti šį balsą.';

  @override
  String get speakerTagPromptHintOwner => 'Jūsų atsakymas žymi tik paleistą ištrauką.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Išsaugota kaip $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Išsaugota kaip jūs';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi daugiau nebeklaus apie šį balsą';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Pažymėta kaip $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Pažymėta kaip jūs';

  @override
  String get speakerTagPromptNotAPersonToast => 'Pažymėta kaip ne asmuo';

  @override
  String get speakerTagPromptRejectedToast => 'Žymė pašalinta';

  @override
  String get whoIsItTitle => 'Kas tai?';

  @override
  String get newPersonEllipsis => 'Naujas asmuo…';

  @override
  String addNamedPersonAction(String name) {
    return 'Pridėti „$name“';
  }

  @override
  String get everyoneHeader => 'Visi';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Taikoma kiekvienai šio kalbėtojo eilutei';

  @override
  String get collapseAction => 'Sutraukti';

  @override
  String get speakerTagPromptNotMeAction => 'Ne aš';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pažymėkite juos dar $count pokalbiuose.',
      one: 'Pažymėkite juos dar 1 pokalbyje.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Įjunkite Omi skyriuje Sparčieji klavišai → Siri. Pasakykite „$askPhrase“ arba „$questionPhrase“, tada užduokite savo klausimą.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Taip pat galite pasakyti „$searchPhrase for what I did today“.';
  }

  @override
  String get updateOmi => 'Atnaujinti Omi';

  @override
  String updateVersionReady(String version) {
    return '$version versija paruošta';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version paruošta';
  }

  @override
  String get updateAvailableTitle => 'Yra naujinys';

  @override
  String get updateAvailableMessage => 'Nauja Omi versija paruošta – su pataisymais ir patobulinimais.';

  @override
  String get updateRequiredTitle => 'Būtina atnaujinti';

  @override
  String get updateRequiredMessage =>
      'Ši Omi versija nebepalaikoma. Atnaujinkite, kad galėtumėte toliau įrašyti ir sinchronizuoti.';

  @override
  String get exportingAllData =>
      'Eksportuojami jūsų duomenys… Palikite Omi atvertą; didelėms paskyroms tai gali užtrukti kelias minutes.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kalbėtojų: $count',
      one: '1 kalbėtojas',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Automatiškai šalinti sinchronizuotas kopijas';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Sinchronizuotos kopijos ištrinamos po $days dienų';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Ištrina vietines kopijas po $days dienų nuo sinchronizavimo. Debesies kopijos išsaugomos.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pažymėta eilučių: $count',
      one: 'Pažymėta 1 eilutė',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Balsas išmoktas',
        'pending': 'Mokomasi balso…',
        'disabled': 'Balso išsaugojimas išjungtas',
        'other': 'Balsas dar neišmoktas',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi kitą kartą atpažins $name.',
        'pending': 'Tai užtrunka kelias sekundes.',
        'disabled': 'Įjunkite balsų išsaugojimą nustatymuose, kad Omi galėtų atpažinti $name.',
        'other': 'Omi reikia daugiau aiškios $name kalbos ir toliau bandys.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Rasta ankstesniuose pokalbiuose: $count',
      one: 'Rasta 1 ankstesniame pokalbyje',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Tikėtina',
        'soundsLike': 'Skamba kaip $name',
        'notPerson': 'Ne $name',
        'alsoTitle': 'Ar tai taip pat $name?',
        'alsoBody': 'Omi rado tą patį balsą ankstesniuose pokalbiuose.',
        'confirmed': 'Patvirtinote šią žymą',
        'other': 'Peržiūrėti',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration šio balso';
  }

  @override
  String get findDeviceNoneTitle => 'Nepavyko rasti jūsų Omi';

  @override
  String get findDeviceNoneMessage => 'Įjunkite jį ir laikykite šalia telefono.';

  @override
  String get startupFailedDetails => 'Išsami informacija';

  @override
  String get couldNotLoadApiKeys => 'Nepavyko įkelti API raktų.';

  @override
  String get speakerTagPromptNoAction => 'Ne…';

  @override
  String get diagnosticsRightNow => 'Dabar';

  @override
  String get diagnosticsLast7Days => 'Paskutinės 7 dienos';

  @override
  String get diagnosticsConnectedFor => 'Prijungta';

  @override
  String get diagnosticsVerdictReconnects => 'Prisijungia iš naujo savaime';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Trumpi nutrūkimai, kaskart grįžta maždaug per $duration';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Šią savaitę nutrūkimų nebuvo';

  @override
  String get diagnosticsVerdictTrouble => 'Kyla prisijungimo problemų';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Nepavykę ryšiai per paskutines 24 valandas: $count';
  }

  @override
  String get diagnosticsDrops => 'Nutrūkimai';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'maždaug $count per valandą';
  }

  @override
  String get diagnosticsLongestGap => 'Ilgiausia pertrauka';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Nuo susiejimo: $drops pakartotinių prisijungimų, $failed nepavykusių prisijungimų.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Paskutinės $duration';
  }

  @override
  String get chatReplyOffline => 'Nepavyko prisijungti. Patikrinkite ryšį ir bandykite dar kartą.';

  @override
  String get chatReplyServerError => 'Mūsų pusėje įvyko klaida. Bandykite dar kartą.';

  @override
  String get chatReplyTimeout => 'Atsakymas užtruko per ilgai. Bandykite dar kartą.';

  @override
  String get chatReplyNotSignedIn => 'Nesate prisijungę. Prisijunkite ir bandykite dar kartą.';

  @override
  String get chatAppsLoadFailed => 'Nepavyko įkelti pokalbių programų. Bandykite dar kartą.';

  @override
  String get assistantVoiceSettingsTitle => 'Balsas';

  @override
  String get assistantVoice => 'Asistento balsas';

  @override
  String get voiceSharedAcrossDevices => 'Pasirinktas balsas bendras mobiliesiems ir kompiuteriui.';

  @override
  String get readChatRepliesAloud => 'Skaityti pokalbio atsakymus garsiai';

  @override
  String get readChatRepliesAloudDescription => 'Kalba tik tada, kai leidžia \"Balso atsakas\".';

  @override
  String get voicePreviewSample => 'Sveiki, aš Omi. Tai mano balsas.';

  @override
  String get peopleStatsIncomplete => 'Skaičiai gali būti neišsamūs.';

  @override
  String get previousDay => 'Ankstesnė diena';

  @override
  String get nextDay => 'Kita diena';

  @override
  String noTasksOnDate(Object date) {
    return '$date nėra užduočių';
  }

  @override
  String get reprocessingConversationProgress => 'Pokalbis apdorojamas iš naujo…';

  @override
  String get conversationReprocessed => 'Pokalbis atnaujintas';

  @override
  String get loadingTranscript => 'Įkeliamas nuorašas…';

  @override
  String get transcriptLoadFailed => 'Nepavyko įkelti nuorašo.';

  @override
  String get processingConversationProgress => 'Pokalbis apdorojamas…';

  @override
  String get conversationProcessingFailedMessage => 'Šio pokalbio nepavyko apdoroti.';

  @override
  String get waitForReprocessing => 'Palaukite, kol bus baigtas pakartotinis apdorojimas.';

  @override
  String get unnamedSpeakerLabel => 'Kalbėtojas';

  @override
  String get unresolvedSpeakersNotice => 'Kalbėtojų pažymėjimai gali nesutapti tarp šio pokalbio įrašų.';

  @override
  String get unresolvedSpeakersTitle => 'Apie kalbėtojų žymas';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi nepavyko atskirti kitų balsų tarp įrašų. Palieskite kalbėtojo žymą, kad pavadintumėte, kas kalba.';

  @override
  String get nameSpeakerTitle => 'Pavadinti kalbėtoją';

  @override
  String get playbackPreparingAudio => 'Ruošiamas garsas…';

  @override
  String get playbackBackToCurrent => 'Atgal prie dabartinio';

  @override
  String get playbackAudioUnavailable => 'Garsas nepasiekiamas';

  @override
  String get playbackAudioLoadFailed => 'Nepavyko įkelti garso';

  @override
  String get playbackAudioNetworkFailed => 'Patikrinkite ryšį';

  @override
  String get dismiss => 'Slėpti';

  @override
  String get showOnLockScreen => 'Rodyti užrakinimo ekrane';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Ši paskyra šalinama. Prisijunkite kita paskyra arba palaukite kelias minutes ir bandykite dar kartą.';

  @override
  String get onboardingSetupTitle => 'Ruošiamas jūsų Omi';

  @override
  String get onboardingSetupSubtitle => 'Duokite Omi akimirką prisitaikyti';

  @override
  String get onboardingSetupStepWorkspace => 'Ruošiama jūsų darbo erdvė';

  @override
  String get onboardingSetupStepLanguage => 'Derinama transkripcija jūsų kalbai';

  @override
  String get onboardingSetupStepMemory => 'Nustatoma jūsų atmintis';

  @override
  String get onboardingSetupStepDevices => 'Jungiami jūsų įrenginiai';

  @override
  String get onboardingSetupStepPersonalize => 'Personalizuojama jūsų patirtis';

  @override
  String get onboardingRatingPromptTitle => 'Ar jums patinka Omi?';

  @override
  String get onboardingRatingPromptYes => 'Taip';

  @override
  String get onboardingRatingPromptNo => 'Ne';

  @override
  String get partialRecording => 'Dalinis įrašas';

  @override
  String get importTranscriptFiles => 'Transkripcijų failai';

  @override
  String get importTranscriptFilesDescription => 'Pasirinkite SRT, VTT arba TXT transkripcijas arba jų ZIP archyvą';

  @override
  String get importTooManyAttempts => 'Šiuo metu per daug importavimų. Bandykite vėliau.';

  @override
  String get importFileTooLarge => 'Šis failas per didelis, kad būtų importuotas.';

  @override
  String get importUnsupportedFileType => 'Šio tipo failo importuoti negalima.';

  @override
  String get reviewTitle => 'Peržiūra';

  @override
  String get reviewEntryTitle => 'Klausimai jums';

  @override
  String reviewRemaining(int count) {
    return 'Liko: $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Kas tai pasakė?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Tas pats asmuo kaip „$name“?';
  }

  @override
  String get reviewSpellingContext => 'Pokalbio kontekstas';

  @override
  String get reviewQuestionSpelling => 'Kaip tai rašoma?';

  @override
  String get reviewPlayClip => 'Leisti fragmentą';

  @override
  String get reviewStopClip => 'Sustabdyti fragmentą';

  @override
  String get reviewOpenDetailsHint => 'Atidaro išsamią informaciją';

  @override
  String get reviewAnswerMe => 'Aš';

  @override
  String get reviewAnswerOther => 'Kita';

  @override
  String get reviewAddTask => 'Pridėti užduotį';

  @override
  String get reviewAnswerFailed => 'Nepavyko išsaugoti atsakymo. Bandykite dar kartą.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Šis atsakymas pažymi pokalbius: $count';
  }

  @override
  String get reviewUnknownSpeaker => 'Nežinomas kalbėtojas';

  @override
  String get reviewNewPersonName => 'Jų vardas';

  @override
  String get reviewSomeoneElse => 'Kažkas kitas…';

  @override
  String get reviewConfirm => 'Patvirtinti';

  @override
  String reviewConfirmPerson(String name) {
    return 'Patvirtinti: $name';
  }

  @override
  String get reviewNotSure => 'Nesu tikras';

  @override
  String get reviewOpenConversation => 'Pokalbis';

  @override
  String get reviewTaskField => 'Užduotis';

  @override
  String get reviewDue => 'Terminas';

  @override
  String get reviewNoDate => 'Nėra';

  @override
  String get reviewProject => 'Projektas';

  @override
  String get reviewReasonAlreadyDone => 'Jau padaryta';

  @override
  String get reviewReasonNotMine => 'Ne mano';

  @override
  String get reviewReasonNotUseful => 'Nenaudinga';

  @override
  String get reviewYesMerge => 'Taip, sujungti';

  @override
  String reviewConversationCount(int count) {
    return 'Pokalbių: $count';
  }

  @override
  String get reviewSpellingCustom => 'Įvesti';

  @override
  String get reviewLoadFailed => 'Nepavyko įkelti jūsų klausimų.';

  @override
  String get reviewCaughtUpTitle => 'Nėra į ką atsakyti';

  @override
  String get reviewCaughtUpBody => 'Omi čia klaus tik tada, kai jūsų reikės.';

  @override
  String get reviewRecentChanges => 'Naujausi pakeitimai';

  @override
  String get reviewChangeAfter => 'Po';

  @override
  String get reviewChangeBefore => 'Prieš';

  @override
  String get reviewChangeRemoved => 'Pašalinta iš aktyvaus sąrašo';

  @override
  String get reviewChangesIntro =>
      'Ką Omi pats pakeitė per pastarąsias 30 dienų. Atšaukite viską, kas atrodo neteisinga.';

  @override
  String get reviewChangeUndone => 'Atšaukta. Omi to pats nekartos.';

  @override
  String get reviewChangeFailed => 'Nepavyko atnaujinti šio pakeitimo. Bandykite dar kartą.';

  @override
  String get reviewChangesLoadFailed => 'Nepavyko įkelti naujausių pakeitimų.';

  @override
  String get reviewNoChangesTitle => 'Pakeitimų dar nėra';

  @override
  String get reviewNoChangesBody => 'Kai Omi sutvarkys jūsų užrašus, pakeitimai atsiras čia.';

  @override
  String get reviewChangesSectionTerms => 'Vardai ir terminai';

  @override
  String get reviewChangesSectionTitles => 'Pavadinimai ir santraukos';

  @override
  String get reviewChangesSectionOther => 'Kiti pakeitimai';

  @override
  String get reviewChangeUndoAll => 'Atšaukti viską';

  @override
  String get reviewChangeViewConversation => 'Peržiūrėti pokalbį';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Nepavyko atšaukti $failed iš $total. Bandykite dar kartą.';
  }

  @override
  String get reviewShowMore => 'Rodyti daugiau';

  @override
  String get entityKeptCurrent => 'Atnaujintą palaiko Omi';

  @override
  String get entityNotRight => 'Neteisinga?';

  @override
  String get entityCorrectionTitle => 'Kas neteisinga?';

  @override
  String get entityCorrectionHint => 'Pasakykite Omi, ką pataisyti';

  @override
  String get entityCorrectionSaved => 'Ačiū. Omi tai pataisys.';

  @override
  String get entityCorrectionFailed => 'Nepavyko išsiųsti pataisos. Bandykite dar kartą.';

  @override
  String get entityLoadFailed => 'Nepavyko įkelti šio puslapio.';

  @override
  String get entityProject => 'Projektas';

  @override
  String get entityProjects => 'Projektai';

  @override
  String get entityDecisions => 'Sprendimai';

  @override
  String get entityOpenTasks => 'Atviros užduotys';

  @override
  String get entityOpenThreads => 'Atviros temos';

  @override
  String entityWaitingOn(String name) {
    return 'Laukiama: $name';
  }

  @override
  String entityDue(String date) {
    return 'Terminas: $date';
  }

  @override
  String get entityWhatOmiKnows => 'Ką Omi žino';

  @override
  String get entityRecentConversations => 'Naujausi pokalbiai';

  @override
  String get tasksNoProject => 'Be projekto';

  @override
  String get tasksGroupByProject => 'Grupuoti pagal projektą';

  @override
  String get tasksGroupByDate => 'Grupuoti pagal datą';

  @override
  String get dreamReportTitle => 'Dream ataskaita';

  @override
  String get dreamReportLiveBanner =>
      'Dream šiuos pakeitimus taiko pats. Bet kurį galite atšaukti skiltyje Naujausi pakeitimai.';

  @override
  String get dreamReportRunNow => 'Vykdyti dabar';

  @override
  String get dreamReportRunLimit => 'Šiandien rankinių paleidimų nebeliko';

  @override
  String get dreamReportRunInProgress => 'Ciklas jau vyksta. Bandykite dar kartą po minutės.';

  @override
  String get dreamReportRunFailed => 'Nepavyko paleisti Dream. Bandykite dar kartą.';

  @override
  String get dreamReportIdle => 'Kol kas nėra nieko naujo peržiūrėti.';

  @override
  String get dreamReportLoadFailed => 'Nepavyko įkelti Dream ataskaitos.';

  @override
  String get dreamReportEmptyTitle => 'Ciklų dar nėra';

  @override
  String get dreamReportEmptyBody =>
      'Dream etapą atlieka fone, kai susikaupia nauja veikla, arba bet kada, kai bakstelėsite „Vykdyti dabar“.';

  @override
  String get dreamReportScheduled => 'Suplanuota';

  @override
  String get dreamReportManual => 'Rankinis';

  @override
  String dreamReportFailed(String error) {
    return 'Nepavyko ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Sustojo pasiekus laiko limitą';

  @override
  String get dreamReportNothingFound => 'Nėra ką taisyti';

  @override
  String get dreamReportWouldFix => 'Ką pataisytų';

  @override
  String get dreamReportFixed => 'Pataisyta';

  @override
  String get dreamReportWouldAsk => 'Ką paklaustų';

  @override
  String get dreamReportWouldSuggestTasks => 'Kokias užduotis pasiūlytų';

  @override
  String get dreamReportLearnedWords => 'Išmokti žodžiai';

  @override
  String get dreamReportDeletedItem => 'Ištrintas elementas';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Šiandien liko $count rankinių paleidimų',
      one: 'Šiandien liko 1 rankinis paleidimas',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes pataisymų',
      one: '1 pataisymas',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks pasiūlymų',
      one: '1 pasiūlymas',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Atsakymas išsaugotas šiai ištraukai.';

  @override
  String get pinPersonDescription =>
      'Prisegtieji žmonės lieka viršuje jūsų Žmonių sąraše ir nėra pašalinami per Sutvarkymą.';

  @override
  String get chatAppsProblemFailed => 'Kažkas nepavyko. Bandykite dar kartą.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app prijungta';
  }

  @override
  String get chatAppsRefreshFailed => 'Nepavyko atnaujinti. Rodoma tai, ką matėme paskutinį kartą.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Tik skaitymui. Atsakykite Omi programoje $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Ačiū. Kai WhatsApp bus paruošta, ji pasirodys čia.';

  @override
  String get chatAppsUseTelegramForNow => 'Kol kas naudoti Telegram';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Nepavyko atidaryti $app. Įsitikinkite, kad ji įdiegta, ir bandykite dar kartą.';
  }

  @override
  String get chatAppsTryPromise => 'Ką vakar pažadėjau Samui?';

  @override
  String get chatAppsDoesSave => 'Išsaugo prisiminimus ir tvarko jūsų užduotis';

  @override
  String get chatAppsOnTheList => 'Sąraše';

  @override
  String get chatAppsNoChatsTitle => 'Pokalbių dar nėra';

  @override
  String chatAppsInChannel(String app) {
    return 'Programoje $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi atidarys Telegram su privačia nuoroda, skirta tik jums.';

  @override
  String get chatAppsOpenMessages => 'Atidaryti Žinutes';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Atjungti $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Sveikata, finansai ir viskas, ką pažymėjote kaip privatų, lieka už pokalbių programų ribų.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Atsiųskite Omi vieną žinutę iš numerio, kurį norite naudoti. Joje esantis kodas susieja tą numerį su jūsų paskyra.';

  @override
  String get chatAppsWhatsAppMessage => 'Dirbame, kad Omi atkeliautų į WhatsApp. Kai bus paruošta, ji pasirodys čia.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Pokalbiai su Omi programoje $app rodomi čia.';
  }

  @override
  String get chatAppsViewChats => 'Peržiūrėti pokalbius';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi nustos atsakinėti programoje $app ir ištrins jai saugomą pokalbių istoriją. Žinutės, jau esančios programoje $app, ten ir liks.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Čia šie pokalbiai tik skaitomi. Atsakykite programoje $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Pridėti Omi prie kontaktų';

  @override
  String get chatAppsProPerkContext => 'Omi prisimena kontekstą visose programose';

  @override
  String get chatAppsWhatsAppMeantime =>
      'Telegram ir iMessage veikia jau dabar, su tais pačiais prisiminimais ir užduotimis.';

  @override
  String get chatAppsComingLater => 'Netrukus';

  @override
  String get chatAppsProblemRateLimited => 'Per daug bandymų. Palaukite minutę ir bandykite dar kartą.';

  @override
  String get chatAppsMessage => 'Žinutė';

  @override
  String chatAppsOpenApp(String app) {
    return 'Atidaryti $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Nustatykite dviem palietimais';

  @override
  String get chatAppsLoadFailedTitle => 'Nepavyko įkelti pokalbių programų';

  @override
  String get chatAppsInsights => 'Omi įžvalgos';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Išjungta: matote juos tik programoje $app.';
  }

  @override
  String get chatAppsProPerkText => 'Rašykite Omi iš Telegram ir iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Atsiųskite balso žinutę, o Omi į ją atsakys.';

  @override
  String get chatAppsPartOfPro => 'Pokalbių programos įeina į Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Žinutės';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram kitame įrenginyje?';

  @override
  String get chatAppsHeroMessage =>
      'Klauskite apie savo dieną, išsaugokite prisiminimus ir tvarkykite užduotis iš Telegram ar iMessage. Pokalbiai lieka jūsų naudojamoje programoje, o Omi prisimena, apie ką kalbėjote, visur.';

  @override
  String get chatAppsTryRemind => 'Priminti paskambinti mamai sekmadienį';

  @override
  String get chatAppsChannelsTitle => 'Pokalbių programos';

  @override
  String get chatAppsDoesAnswer => 'Atsako į klausimus apie jūsų pokalbius ir prisiminimus';

  @override
  String chatAppsChannelChats(String app) {
    return '$app pokalbiai';
  }

  @override
  String get chatAppsIncludedWithPro => 'ĮTRAUKTA Į OMI PRO';

  @override
  String get chatAppsLink => 'Nuoroda';

  @override
  String get chatAppsNeverMessagesOthers => 'Niekada nerašo kitiems žmonėms jūsų vardu';

  @override
  String get chatAppsNotConnectedTitle => 'Neprijungta';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Jūsų pokalbius su Omi taip pat saugo Telegram. Omi atsako tik jums, niekada kitiems žmonėms, o atsijungti galite bet kada.';

  @override
  String get chatAppsProblemOffline => 'Esate neprisijungę. Patikrinkite ryšį ir bandykite dar kartą.';

  @override
  String get chatAppsIMessageSubtitle => 'Rašykite Omi iš savo telefono numerio';

  @override
  String get chatAppsPrivateMemories => 'Laikyti privačius prisiminimus programoje';

  @override
  String get chatAppsConnectTelegramTitle => 'Prijungti Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Leiskite Omi čia atsiųsti apibendrinimą ar įžvalgą.';

  @override
  String get chatAppsTelegramWaiting => 'Laukiama, kol palieskosite Pradėti Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'Kalbėkitės su Omi programose, kurias naudojate kiekvieną dieną.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Prisijungta kaip $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Išsaugokite prisiminimus ir tvarkykite užduotis tiesiai pokalbyje';

  @override
  String get chatAppsConnectIMessageTitle => 'Parašykite Omi, kad prijungtumėte';

  @override
  String get chatAppsWaitingMessage =>
      'Išsiųskite žinutę programoje Žinutės. Šis ekranas atsinaujins, kai tik Omi ją gaus.';

  @override
  String get chatAppsShowInApp => 'Rodyti šiuos pokalbius Omi programoje';

  @override
  String get chatAppsCodeExpiredMessage => 'Gaukite naują kodą ir išsiųskite jį iš Žinučių.';

  @override
  String get chatAppsNoMessages => 'Žinučių nėra';

  @override
  String get chatAppsHeroTitle => 'Kalbėkitės su Omi ten, kur jau kalbatės';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage ir daugiau';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Kodas baigs galioti po $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Ši pokalbių programa buvo atjungta.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi atsako tik jums. Pirma niekada nerašo.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Atjungus ištrinama istorija, kurią Omi saugo apie $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Rašykite Omi programoje $app bet kada.';
  }

  @override
  String get chatAppsTryAsking => 'Pabandykite paklausti';

  @override
  String get chatAppsTelegramStepReturn => 'Grįžkite čia. Patvirtinsime, kad pavyko.';

  @override
  String get chatAppsDoesFiles => 'Siunčia ir gauna failus, nuotraukas ir balso žinutes';

  @override
  String get chatAppsTryWeek => 'Apibendrink mano savaitę trimis eilutėmis';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Jūsų $app pokalbiai lieka programoje $app. Omi vis tiek žino, apie ką kalbėjote šioje ir kitose pokalbių programose.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp jau netrukus';

  @override
  String get chatAppsCodeExpiredTitle => 'Šis kodas nebegalioja';

  @override
  String get chatAppsProblemUnavailable => 'Pokalbių programos jūsų paskyrai dar neprieinamos.';

  @override
  String get chatAppsWhatOmiDoes => 'Ką Omi daro pokalbių programose';

  @override
  String get chatAppsVoiceNotes => 'Balso žinutės';

  @override
  String get chatAppsNotAvailableYet => 'Dar neprieinama';

  @override
  String get chatAppsOpenMessagesAgain => 'Atidaryti Žinutes dar kartą';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Prijungta $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Laukiama jūsų žinutės';

  @override
  String get chatAppsEntryTitle => 'Kalbėkitės su Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Žemiau palieskite Atidaryti Telegram';

  @override
  String get chatAppsShowInAppOn => 'Įjungta: jie rodomi Omi programoje kaip tik skaitomi pokalbiai.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Atjungti $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'Pokalbyje su Omi palieskite Pradėti';

  @override
  String get chatAppsLocked => 'Reikia Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Sveika, Omi, susiejimo kodas $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Pokalbis programoje $app';
  }

  @override
  String get chatAppsContactsApp => 'Kontaktai';

  @override
  String get chatAppsCodeNote => 'Kodas veikia vieną kartą ir baigia galioti po 10 minučių.';

  @override
  String get chatAppsMoreComing => 'Netrukus bus daugiau programų.';

  @override
  String get chatAppsInTheMeantime => 'Kol kas';

  @override
  String get chatAppsGetNewCode => 'Gauti naują kodą';

  @override
  String get chatAppsNotifyMe => 'Pranešti man';

  @override
  String get chatAppsPrefilled => 'Iš anksto užpildyta';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Neatsidarė? Atsiųskite tai numeriu $address';
  }

  @override
  String get chatAppsLinkExpired => 'Ta nuoroda nebegalioja. Palieskite Atidaryti Telegram, kad gautumėte naują.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Kam: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Pažymėti „$task“ kaip atliktą?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Pašalinti užduotį „$task“?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Ar „$name“ yra tas pats asmuo kaip „$other“?';
  }

  @override
  String get reviewProposalMergeMemories => 'Sujungti du pasikartojančius prisiminimus?';

  @override
  String get reviewProposalMemory => 'Atnaujinti šį prisiminimą?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Atnaujinti „$name“ santrauką?';
  }

  @override
  String get reviewProposalGeneric => 'Pritaikyti šį siūlomą pataisymą?';

  @override
  String get reviewProposalApply => 'Pritaikyti';

  @override
  String get reviewProposalSuggested => 'Siūloma';

  @override
  String get reviewQuestionOutOfDate => 'Šis klausimas paseno, todėl niekas nepasikeitė.';

  @override
  String get reviewProposalConflict => 'Tai pasikeitė po Dream pasiūlymo, todėl nieko nepritaikyta.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count elementai',
      one: '1 elementas',
      zero: 'Nėra elementų',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Rekomenduojama';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Žiūrėti visus planus';

  @override
  String get paywallComparePlans => 'Peržiūrėti planus';

  @override
  String get paywallYourPlan => 'Jūsų planas';

  @override
  String get paywallNotNow => 'Ne dabar';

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
  String get firstCaptureOmi => 'Turiu Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Prijunkite savo Omi';

  @override
  String get firstCaptureConnectDescription =>
      'Susiekite savo Omi ir jis fiksuos jūsų pokalbius laisvų rankų režimu, visą dieną.';

  @override
  String get firstCaptureConnect => 'Prijungti mano Omi';

  @override
  String get firstCaptureNoDevice => 'Dar neturiu Omi';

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
      'Patikrinkite, ar jūsų Omi įkrautas ir ar jo lemputė raudona. Laikykite jį šalia telefono ir bandykite dar kartą.';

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
  String get paywallOutlineHeadline => 'Daugiau nepraleiskite nė žodžio.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/metus',
        'other': '/mėn.',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/metus',
        'other': '/mėn.',
      },
    );
    return '$days dienų nemokamai, tada $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Įrašykite savo telefono skambučius su Omi';

  @override
  String get paywallTrialHeadline => 'Štai kaip veikia jūsų nemokama bandomoji versija.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Neribotos santraukos, visada atviros su Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Kiekvienas pokalbis tampa aiškia santrauka su tolesniais veiksmais, kad niekas nepasimestų.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Geriausia transkripcija';

  @override
  String get paywallTrialChipDetails => 'Užfiksuoja daugiau detalių';

  @override
  String get paywallTrialChipSpeakers => 'Atskirti kalbėtojai';

  @override
  String get paywallTrialChipNoise => 'Veikia triukšmingose patalpose';

  @override
  String get paywallTrialChipAccents => 'Supranta akcentus';

  @override
  String get paywallTrialChipJargon => 'Žino jūsų žargoną ir vardus';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Kalbėtojų vardai, nustatomi automatiškai';

  @override
  String get paywallTrialSlideAskTitle => '1 000 klausimų per mėnesį apie visus pokalbius';

  @override
  String get paywallTrialBubbleFollowUp => 'Parašykite tolesnį el. laišką po šio susitikimo.';

  @override
  String get paywallTrialBubbleConflicts => 'Ar yra kokių nors prieštaravimų tam, ką Jonas sakė antradienį?';

  @override
  String get paywallTrialBubbleBlockers => 'Raskite viską, kas galėtų mus sulėtinti.';

  @override
  String get paywallTrialSlideAppsTitle => 'Veikia su jūsų mėgstamiausiomis programėlėmis';

  @override
  String get paywallTrialTodayTitle => 'Šiandien';

  @override
  String get paywallTrialTodayBody => 'Viskas Pro atrakinta.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days dienos nemokamai';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days dienos Omi Pro, mūsų sąskaita.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'Po $days dienų';
  }

  @override
  String get paywallTrialEndsBody => 'Bandomasis laikotarpis baigiasi. Būsite apmokestinti, nebent atšauksite.';

  @override
  String get paywallTrialFeatureModels => 'Naujausi AI modeliai';

  @override
  String get paywallTrialProofLabel => 'Ką sako žmonės';

  @override
  String get paywallTrialFeatureAsk => '1 000 klausimų Omi per mėnesį';

  @override
  String get paywallTrialBilledMonthly => 'Apmokestinama kas mėnesį';

  @override
  String get paywallTrialBilledYearly => 'Apmokestinama kasmet';

  @override
  String paywallTrialCta(String price) {
    return 'Pradėti už $price';
  }

  @override
  String get paywallTrialCodeHint => 'Turite Omi Pro kodą? Įveskite jį kitame ekrane.';

  @override
  String get paywallTrialCancelNote => 'Atšaukti bet kada. Jokių mokesčių, jokių baudų.';

  @override
  String get paywallMonthlyFallbackTitle => 'Dar nesiryžtate visiems metams?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Pradėkite nuo mėnesio plano. Tos pačios $days dienos nemokamai, tada $price per mėnesį. Atšaukite bet kada.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Išbandyti mėnesio planą nemokamai';

  @override
  String paywallTrialStarted(int days) {
    return 'Jūsų $days dienų nemokamas Omi Pro bandomasis laikotarpis prasidėjo.';
  }

  @override
  String get paywallCancelAnytime => 'Atšaukite bet kada.';

  @override
  String get connectAnAgent => 'Prijungti agentą';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Sinchronizuojama $amount garso įrašų';
  }

  @override
  String get syncCardSyncingTitle => 'Sinchronizuojami jūsų įrašai';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Atsisiunčiama iš Omi · $done iš $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Įkeliama · $done iš $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount paruošta sinchronizuoti';
  }

  @override
  String get syncDetailsTitle => 'Sinchronizavimo informacija';

  @override
  String get syncDetailsRightNow => 'Šiuo metu';

  @override
  String get syncDetailsYourOmi => 'Jūsų Omi';

  @override
  String get syncDetailsTransferSpeed => 'Perdavimo sparta';

  @override
  String get syncDetailsWaitingOnOmi => 'Laukia Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Laukia šiame telefone';

  @override
  String get syncDetailsTranscribing => 'Transkribuojama';

  @override
  String get syncDetailsAudioFiles => 'Garso failai';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Įkelti failai, kurių rezultatų dar laukiama';

  @override
  String get syncDetailsCopy => 'Kopijuoti informaciją palaikymo komandai';

  @override
  String get chatAppsChannelPlanRequired => 'Prieinama su Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app užpildytas';
  }

  @override
  String get chatAppsJoinWaitlist => 'Prisijungti prie laukiančiųjų sąrašo';

  @override
  String get chatAppsOnWaitlist => 'Esate laukiančiųjų sąraše';

  @override
  String get chatAppsWaitlistJoined => 'Esate laukiančiųjų sąraše. Pranešime, kai atsiras vietos.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Viskas paruošta, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Pietūs su Sem, kuri birželį persikelia į Lisaboną. Iki penktadienio norite išsiųsti komandai pristatymą ir grįžtant nupirkti pieno.';

  @override
  String get onboardingActDemoTask1 => 'Iki penktadienio nusiųsti pristatymą komandai';

  @override
  String get onboardingActDemoTask2 => 'Grįžtant namo nupirkti pieno';

  @override
  String get onboardingActDemoTitle => 'Pietūs su Sem';

  @override
  String get onboardingActDictateBody => 'Sakykite savaip. Visa kita padarys Omi.';

  @override
  String get onboardingActDictateBodyOmi => 'Tiesiog kalbėkite. Jūsų Omi klauso.';

  @override
  String get onboardingActDictateExample =>
      'Ką tik pietavau su Sem, birželį ji kraustosi į Lisaboną! Primink man iki penktadienio nusiųsti pristatymą komandai ir grįžtant namo nupirkti pieno.';

  @override
  String get onboardingActDictateHint => 'Baigę bakstelėkite varnelę';

  @override
  String get onboardingActDictateTitle => 'Papasakokite Omi apie savo dieną';

  @override
  String get onboardingActIntro => 'Išbandykime Omi.';

  @override
  String get onboardingActJustNow => 'Ką tik';

  @override
  String get onboardingActMicAllow => 'Leisti mikrofoną';

  @override
  String get onboardingActMicBody => 'Kad Omi girdėtų, kai su juo kalbate.';

  @override
  String get onboardingActMicFallbackBody => 'Omi dar nesiunčia garso. Kol kas naudokite telefoną.';

  @override
  String get onboardingActMicTitle => 'Omi reikia mikrofono';

  @override
  String get onboardingActNoAudioOmi => 'Omi negirdėti. Patikrinkite, ar jis įjungtas ir šalia.';

  @override
  String get onboardingActNoAudioPhone => 'Dar jūsų negirdime. Pabandykite kalbėti šiek tiek garsiau.';

  @override
  String get onboardingActNotesLabel => 'Jūsų diena trumpai';

  @override
  String get onboardingActPhoneMic => 'Telefono mikrofonas';

  @override
  String get onboardingActRateTitle => 'Ar Omi jums patinka?';

  @override
  String get onboardingActRemembers => 'Omi prisimena, kad jums nereikėtų';

  @override
  String get onboardingActSavedToTasks => 'Išsaugota jūsų užduotyse';

  @override
  String get onboardingActTasksLabel => 'Omi pastebėjo jūsų darbus';

  @override
  String get onboardingActWriting => 'Apibendriname…';

  @override
  String get onboardingActYourWords => 'Štai ką pasakėte';

  @override
  String get onboardingConnectOmi => 'Prijunkite Omi';

  @override
  String get onboardingConnectTapToConnect => 'Palieskite savo Omi, kad prisijungtumėte.';

  @override
  String get waitingRoomTitle => 'Norint pradėti, jums reikia Omi';

  @override
  String get waitingRoomBody =>
      'Tai mažas pakabukas, kurį nešiojate. Jis jūsų pokalbius paverčia santraukomis ir užduotimis.';

  @override
  String get waitingRoomOrderedTitle => 'Jūsų Omi jau pakeliui';

  @override
  String get waitingRoomOrderedBody => 'Kai jis atkeliaus, grįžkite čia ir prijunkite. Tai trunka maždaug minutę.';

  @override
  String get waitingRoomArrived => 'Mano Omi atkeliavo';

  @override
  String get waitingRoomStepOrdered => 'Užsakyta';

  @override
  String get waitingRoomTrackOrder => 'Sekti užsakymą';

  @override
  String get waitingRoomTrackOrderDetail => 'Prisijunkite el. paštu, kurį nurodėte užsakydami';

  @override
  String get onboardingNoOmiYet => 'Dar neturite Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Dar neužsisakiau';

  @override
  String get onboardingOmiOrdered => 'Jau užsisakiau';

  @override
  String get onboardingPermissionTapToFix => 'Bakstelėkite, kad pataisytumėte';

  @override
  String get onTheWayTitle => 'Pakeliui';

  @override
  String get onTheWayAlmostReady => 'Beveik paruošta';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Įrašų: $count',
      one: '1 įrašas',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Veiklos dar nėra';

  @override
  String get activityNewSemantics => 'Veikla, nauji elementai';

  @override
  String get activityLoadFailed => 'Nepavyko įkelti visos jūsų veiklos';

  @override
  String get activityNewItem => 'Nauja';

  @override
  String get activityNeedsAttention => 'Reikia dėmesio';

  @override
  String get activityRetryAll => 'Bandyti visus iš naujo';

  @override
  String get activityAttentionStorageUnknownTitle => 'Nepavyko patikrinti atminties';

  @override
  String get activityAttentionStorageSubtitle => 'Įrašai pristabdyti';

  @override
  String get activityAttentionUploadStalledTitle => 'Įkėlimas sustojo';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Laukia $count įrašų',
      one: 'Laukia 1 įrašas',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Kurti pastabas iš naujo';

  @override
  String get attentionSummaryFailed => 'Nepavyko apibendrinti šio pokalbio';

  @override
  String get activityAttentionSemantics => 'Veikla, reikalauja dėmesio';

  @override
  String connectAgentLastUsed(String time) {
    return 'Paskutinį kartą naudota $time';
  }

  @override
  String get connectAgentDevelopers => 'MCP ir API raktai kūrėjams';

  @override
  String get connectAgentLoadFailed => 'Nepavyko įkelti jūsų ryšių.';

  @override
  String get connectAgentActionFailed => 'Kažkas nepavyko. Bandykite dar kartą.';

  @override
  String get connectChatGptTitle => 'Prijungti ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Palieskite „Prijungti“, tada prisijunkite prie Omi';

  @override
  String get connectChatGptStepSend => 'Išsiųskite žinutę, kurią už jus parašėme';

  @override
  String get openChatGpt => 'Atidaryti ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Prijungta telefone ir kompiuteryje';

  @override
  String get tryAskingChatGpt => 'Pabandykite paklausti ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Palieskite vieną, kad atidarytumėte ChatGPT su jau įrašytu klausimu.';

  @override
  String get chatGptExampleMeetings => 'Dėl ko sutikau vakarykščiuose susitikimuose?';

  @override
  String get chatGptExampleTasks => 'Paversk mano atviras Omi užduotis šios savaitės planu.';

  @override
  String get chatGptExampleGoals => 'Ką Omi žino apie mano tikslus?';

  @override
  String get disconnectChatGpt => 'Atjungti ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Atjungti ChatGPT?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT nebegalės skaityti jūsų Omi prisiminimų, pokalbių ar užduočių.';

  @override
  String connectAgentNamed(String name) {
    return 'Prijungti $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Raktas „$name“ sukurtas';
  }

  @override
  String get connectAgentPrepareFailed => 'Nepavyko sukurti rakto. Patikrinkite ryšį ir bandykite dar kartą.';

  @override
  String get copyPrompt => 'Kopijuoti užklausą';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Atšaukti $name raktą?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name iš karto praras prieigą prie jūsų Omi atminties.';
  }

  @override
  String get reconnect => 'Prisijungti iš naujo';

  @override
  String get chatGptNeedsReconnect => 'Reikia daugiau prieigos. Prisijunkite iš naujo, kad ištaisytumėte.';

  @override
  String get summaryNotSummarizedYet => 'Dar nesantraukta';

  @override
  String get summaryEmptyStateBody => 'Omi gali paversti šį pokalbį apžvalga, pagrindiniais punktais ir užduotimis.';

  @override
  String get summaryWithOmi => 'Apibendrinti su Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Apibendrinti su $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Naudoti kitą šabloną';

  @override
  String get summaryFromTheTranscript => 'Iš transkripcijos';

  @override
  String get summaryReadFullTranscript => 'Skaityti visą transkripciją';

  @override
  String get summarySheetTitle => 'Apibendrinti su';

  @override
  String get summaryOmiTemplateSubtitle => 'Apžvalga, pagrindiniai punktai ir užduotys';

  @override
  String get summaryYourTemplates => 'Jūsų šablonai';

  @override
  String get summarySuggestedTemplates => 'Siūloma šiam pokalbiui';

  @override
  String get summaryBrowseTemplates => 'Naršyti šablonus';

  @override
  String get summaryCreateYourOwn => 'Sukurti savo';

  @override
  String get summaryUseForNewConversations => 'Nustatyti kaip numatytąjį';

  @override
  String get summaryTemplatesLoadFailed => 'Nepavyko įkelti jūsų šablonų. Omi vis tiek veikia.';

  @override
  String get summaryNoTemplatesYet => 'Dar nepridėjote jokių šablonų. Peržiūrėkite kelis arba sukurkite savo.';

  @override
  String summarySummarizingWith(String name) {
    return 'Apibendrinama su $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name nepavyko užbaigti';
  }

  @override
  String get summaryTemplateFailedBody => 'Šablonas nepateikė šio pokalbio santraukos.';

  @override
  String get summaryWithOmiInstead => 'Verčiau apibendrinti su Omi';

  @override
  String get summaryBusyTitle => 'Vis dar apdorojama';

  @override
  String get summaryBusyBody => 'Omi jau apdoroja šį pokalbį. Santrauka bus parodyta čia, kai bus baigta.';

  @override
  String get summaryTranscriptionPendingTitle => 'Dar netranskribuota';

  @override
  String get summaryTranscriptionPendingBody => 'Santrauka bus parodyta, kai bus paruošta transkripcija.';

  @override
  String get summaryCheckAgain => 'Tikrinti dar kartą';

  @override
  String get summaryLimitTitle => 'Pasiektas santraukų limitas';

  @override
  String get summaryLimitBody =>
      'Per pastarąją valandą kelis kartus iš naujo sugeneravote santraukas. Bandykite vėliau.';

  @override
  String get summaryFailedTitle => 'Nepavyko apibendrinti';

  @override
  String get summaryProviderQuota => 'Papildykite paskyros balansą pas DI paslaugų teikėją arba patikrinkite kvotą.';

  @override
  String get summaryProviderRateLimit => 'Jūsų DI paslaugų teikėjas riboja užklausų dažnį. Bandykite dar kartą vėliau.';

  @override
  String get summaryProviderInvalidKey => 'Nustatymuose atnaujinkite DI paslaugų teikėjo API raktą.';

  @override
  String get summaryFailedBody => 'Apibendrinant šį pokalbį kažkas nutiko.';

  @override
  String get noContentToDisplay => 'Nėra turinio rodyti';

  @override
  String get processingTakingLonger => 'Vis dar vyksta — tai užtrunka ilgiau nei įprasta.';

  @override
  String get onDeviceAtCapTitle => 'Pasiekėte šio mėnesio limitą';

  @override
  String get onDeviceAtCapBody => 'Omi vis dar įrašinėja. Pasirinkite, kaip bus transkribuojama likusi mėnesio dalis.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Jūsų naudojimas atnaujinamas $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Transkribuoti šiame telefone';

  @override
  String get onDeviceIncluded => 'Įskaičiuota';

  @override
  String get onDeviceOptionChargingBody => 'Veikia, kol telefonas kraunasi.';

  @override
  String get onDeviceUpgradeBody => 'Pereikite į Omi Pro, kad būtų atskirti kalbėtojai ir padidėtų tikslumas';

  @override
  String get onDeviceAtCapFooter => 'Niekas neprarandama. Tai galite pakeisti skiltyje Nustatymai › Transkripcija.';

  @override
  String onDeviceStepOf(int step, int total) {
    return '$step žingsnis iš $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi vieną kartą atsisiunčia kalbos modelį. Po to įrašai čia pat virsta tekstu ir neįskaičiuojami į naudojimą.';

  @override
  String get onDeviceSpeechModel => 'Kalbos modelis';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Atsisiunčiama per Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Atsisiunčiama · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Liko apie $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Laukiama Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Atsisiuntimas nebaigtas';

  @override
  String get onDeviceModelNotDownloaded => 'Neatsisiųsta';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Įdiegta · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Šiame telefone dar nepasiekiama';

  @override
  String get onDeviceSetupKeepRecording => 'Įrašinėkite toliau, kol vyksta atsisiuntimas. Niekas nelaukia.';

  @override
  String get onDeviceSetupAudioStays => 'Garsas lieka telefone, kol bus transkribuotas.';

  @override
  String get onDeviceWifiOnly => 'Atsisiųsti tik per Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Atsisiųsti kalbos modelį';

  @override
  String get onDeviceScheduleTitle => 'Kada transkribuoti';

  @override
  String get onDeviceScheduleHeadline => 'Kada Omi turėtų transkribuoti?';

  @override
  String get onDeviceScheduleBody => 'Tai galite pakeisti bet kada.';

  @override
  String get onDeviceScheduleCharging => 'Kraunantis';

  @override
  String get onDeviceScheduleChargingBody => 'Transkripcijos atsiranda prijungus kroviklį, dažniausiai per naktį.';

  @override
  String get onDeviceBatteryAlmostNone => 'Baterija: beveik nenaudojama';

  @override
  String get onDeviceScheduleHours => 'Kas kelias valandas';

  @override
  String get onDeviceScheduleHoursBody =>
      'Trumpais intervalais pasiveja naudodamas bateriją, todėl transkripcijos retai vėluoja daugiau nei kelias valandas.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Baterija: apie $percent% per dieną';
  }

  @override
  String get onDeviceScheduleLive => 'Kalbant';

  @override
  String get onDeviceScheduleLiveBody => 'Reguliariai transkribuoja, kol Omi atidaryta.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Baterija: apie $percent% per pokalbio valandą';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration laukia transkripcijos';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Jie bus paruošti, kai prijungsite telefoną prie kroviklio. Įrašymas tęsiamas kaip įprasta.';

  @override
  String get onDeviceQueueHoursBody => 'Omi pasiveja kas kelias valandas. Įrašymas tęsiamas kaip įprasta.';

  @override
  String get onDeviceQueueLowBatteryBody => 'Laukiama kroviklio, nes baterija senka. Įrašymas tęsiamas kaip įprasta.';

  @override
  String get onDeviceTranscribeNow => 'Transkribuoti dabar';

  @override
  String get onDeviceUsesBattery => 'Naudoja bateriją';

  @override
  String get onDeviceTranscribing => 'Transkribuojama…';

  @override
  String get onDeviceWaitingForCharger => 'Laukiama kroviklio';

  @override
  String get onDeviceWaitingToTranscribe => 'Laukia transkripcijos';

  @override
  String get onDeviceWaitingForSetup => 'Išsaugota, laukiama sąrankos';

  @override
  String get onDeviceTranscribedOnIphone => 'Transkribuota šiame iPhone';

  @override
  String get onDeviceTranscribedOnPhone => 'Transkribuota šiame telefone';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Transkribuota ir apibendrinta šiame iPhone';

  @override
  String get onDeviceSummarizedByCloud => 'Apibendrino Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Kodėl tai atlikta jūsų telefone';

  @override
  String get onDeviceWhyLiveHoursUsed => 'Pasiekėte šio mėnesio limitą, todėl Omi tai transkribavo jūsų telefone.';

  @override
  String get onDeviceWhySavingLiveHours => 'Pasirinkote transkripciją šiame telefone, kad sutaupytumėte naudojimą.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Santrauka taip pat parašyta šiame iPhone.';

  @override
  String get onDeviceWhyNoSummary => 'Įrenginyje sukurtų nuorašų santraukos išjungtos, todėl santraukos nėra.';

  @override
  String get onDeviceWhyCloudTitle => 'Kodėl šią santrauką parašė Omi Cloud';

  @override
  String get onDeviceWhyCloudIphone =>
      'Šis iPhone negali pats sukurti santraukos (tam reikia iPhone 15 Pro ar naujesnio). Transkripcija sukurta jūsų telefone, o santraukai sudaryti į Omi išsiųstas tik jos tekstas. Tai neįskaičiuojama į naudojimą.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Šis telefonas negali pats sukurti santraukos. Transkripcija sukurta jūsų telefone, o santraukai sudaryti į Omi išsiųstas tik jos tekstas. Tai neįskaičiuojama į naudojimą.';

  @override
  String get onDeviceRedoWithCloud => 'Perdaryti su Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Pereikite į Omi Pro, kad būtų atskirti kalbėtojai ir padidėtų tikslumas';

  @override
  String get onDeviceKeepEverything => 'Praleisti įrenginyje sukurtų nuorašų santraukas';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Įrenginyje sukurtų nuorašų santraukos automatiškai nekuriamos. Omi vis tiek gali gauti garsą transkribuojant tiesiogiai ir sinchronizuojant su debesimi, o tekstą – kai kalbatės, redaguojate arba išjungiate šį nustatymą.';

  @override
  String get onDeviceAfterLiveHours => 'Kai pasiekiate limitą';

  @override
  String get onDeviceWhen => 'Kada';

  @override
  String get onDeviceSummaries => 'Santraukos';

  @override
  String get onDeviceSummariesOnIphone => 'Šiame iPhone';

  @override
  String get onDeviceSummariesCloud => 'Naudojant Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Visada transkribuoti šiame telefone';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Taupo naudojimą. Be kalbėtojų žymų.';

  @override
  String get onDeviceOnThisPhone => 'Šiame telefone';

  @override
  String get onDeviceAudioWaiting => 'Telefone laukiantis garsas';

  @override
  String get onDeviceRemoveModel => 'Pašalinti kalbos modelį';

  @override
  String get onDeviceRemoveModelTitle => 'Pašalinti kalbos modelį?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Įrašai lauks šiame telefone, kol vėl jį atsisiųsite arba naudojimas bus atnaujintas.';

  @override
  String get onDeviceRemove => 'Pašalinti';

  @override
  String get onDeviceFinishSetupTitle => 'Užbaikite sąranką, kad matytumėte transkripcijas';

  @override
  String get onDeviceFinishSetupBody =>
      'Pasiekėte šio mėnesio limitą. Omi vis dar įrašinėja ir saugo garsą jūsų telefone. Atsisiųskite kalbos modelį ir jis pasivys.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Atsisiuntimas: $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Šis telefonas dar negali paleisti kalbos modelio. Garsas lieka išsaugotas, kol naudojimas bus atnaujintas arba atnaujinsite planą.';

  @override
  String get onDeviceEntrySubtitle => 'Pasiekus limitą, transkribuokite šiame telefone';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% panaudota · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% panaudota · liko apie $hours val. įrašo · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Gaukite daugiau naudojimo';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Ruošiama kalba · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Įrašas, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Laukia transkripcijos';
  }

  @override
  String get heldAudioLiveTitle => 'Debesijos transkripcija pristabdyta';

  @override
  String get heldAudioLiveBody => 'Pasiekėte šio mėnesio limitą. Omi toliau įrašinėja.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes min įrašyta nuo limito';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration laukia';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration laukia transkripcijos';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ir dar $count',
      one: 'ir dar 1',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Transkribuojami jūsų laukiantys įrašai';

  @override
  String get processingPaused => 'Apdorojimas pristabdytas. Pasiekėte šio mėnesio limitą.';

  @override
  String get processingStored => 'Jūsų įrašai išsaugoti vėlesniam apdorojimui.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% šio mėnesio laiko.';
  }

  @override
  String get processingNewestFirst => 'Pirmiausia apdorosime naujausius įrašus pagal likusį limitą. Kiti liks laukti.';

  @override
  String get processingProgress => 'Apdorojami laukiantys įrašai…';

  @override
  String get waitingForTranscriptionAllowance => 'Laukiama, kol bus prieinama transkribavimo kvota';

  @override
  String get processingDeferred => 'Laukia apdorojimo';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count pokalbių laukia',
      one: '1 pokalbis laukia',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'Išsaugota $saved iš $total garso';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi vis dar įrašo';

  @override
  String get episodeNow => 'Dabar';

  @override
  String episodeLiveFor(String duration) {
    return 'Tiesiogiai · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count akimirkos',
      one: '1 akimirka',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Akimirkos';

  @override
  String get episodeFollowUps => 'Tolesni veiksmai';

  @override
  String get episodeOpenTranscript => 'Atidaryti transkripciją';

  @override
  String get episodeSoFar => 'Kol kas';

  @override
  String get episodeUpdatedJustNow => 'Atnaujinta ką tik · pilni užrašai pabaigoje';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Atnaujinta prieš $minutes min. · pilni užrašai pabaigoje';
  }

  @override
  String get episodeNotesUnavailable => 'Einamosios pastabos neatnaujinamos. Kol kas peržiūrėkite transkripciją.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Įrašoma · $duration';
  }

  @override
  String get episodePrevious => 'Ankstesnis epizodas';

  @override
  String captureChunksPending(int pending) {
    return 'Laukiančios dalys: $pending';
  }

  @override
  String get episodeNotesSoon => 'Užrašai atsiranda po pirmųjų pokalbio minučių.';

  @override
  String get episodeWrapUpNow => 'Užbaigti dabar';

  @override
  String get episodeWrapsUpHint => 'Omi tai užbaigs, kai pereisite prie kito';

  @override
  String episodeTaskCaptured(String text) {
    return 'Užfiksuota užduotis: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Užfiksuotas priminimas: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Užduotis išsaugota: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'pridedama $duration iš jūsų Omi';
  }

  @override
  String get episodeListeningNow => 'Dabar klausosi';

  @override
  String get deviceHeardToday => 'Išgirsta šiandien';

  @override
  String get deviceToSync => 'sinchronizuoti';

  @override
  String get deviceRightNow => 'Šiuo metu';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Tiesioginis epizodas · $duration';
  }

  @override
  String get deviceCatchingUp => 'Vejamasi';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done iš $total min.';
  }

  @override
  String get deviceControls => 'Valdikliai';

  @override
  String homeBackgroundLine(String items) {
    return 'Taip pat: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Paspauskite Omi mygtuką';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Vienas trumpas paspaudimas. Tada klauskite bet ko.';

  @override
  String get deviceOnboardingAskNowTitle => 'Užduokite klausimą';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Pasakykite garsiai. Omi klauso.';

  @override
  String get deviceOnboardingPressAgainHint => 'Baigėte? Paspauskite mygtuką dar kartą, kad išsiųstumėte.';

  @override
  String trialUpsellTitle(int days) {
    return 'Išbandykite Omi Pro nemokamai $days dienų';
  }

  @override
  String get trialUpsellCardNote => 'Norėdami pradėti, pridėkite kortelę. Šiandien nieko nemokate.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Po $days d. prasidės mokamas planas žemiau nurodyta kaina, nebent atšauksite anksčiau. Atšaukti galite skiltyje „Nustatymai > Planas ir naudojimas“.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Gauti $days dienų bandymą';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Pradėkite $days dienų nemokamą bandymą';
  }

  @override
  String get pairingPowerOnTitle => 'Įjunkite savo Omi';

  @override
  String get pairingPowerOnSubtitle => 'Paspauskite mygtuką vieną kartą ir laikykite prie telefono.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Tiek. Omi toliau įrašinės jūsų pokalbius fone.';

  @override
  String get noThanks => 'Ne, ačiū';

  @override
  String get recapInTheBackground => 'Fone';

  @override
  String retentionOfferAccept(int percent) {
    return 'Likti su $percent% nuolaida';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Likite ir mokėkite $price per mėnesį ateinančius $months mėnesius.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Atlikta. $percent% nuolaida ateinančius $months mėnesius.';
  }

  @override
  String get othersSpeakerLabel => 'Kiti';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Atlikta';

  @override
  String get openLoopAnswerRemind => 'Priminti vėliau';

  @override
  String get openLoopAnswerDrop => 'Atmesti';

  @override
  String get syncRejectionInvalidDate => 'Netinkamas įrašo data';

  @override
  String get syncDeleteKeptUploading => 'Kai kurios dalys vis dar įkeliamos ir buvo paliktos';

  @override
  String get syncRejectionServer => 'Serveris atmetė';

  @override
  String get syncRejectionTooLarge => 'Per didelis';

  @override
  String get syncCardUploadsPaused => 'Įkėlimai trumpai pristabdyti. Jie atsinaujins automatiškai.';

  @override
  String episodeContinues(Object title) {
    return 'Tęsia „$title“';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· nuo $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Pastabos prasidės, kai atvyks galutinė transkripcija.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Galutinė transkripcija atsilieka maždaug $duration';
  }

  @override
  String get livePreviewCatchingUp => 'Galutinė transkripcija pasivijo';

  @override
  String get livePreviewNoEngineBody => 'Tavo žodžiai čia pasirodo po minutės ar dviejų.';

  @override
  String get livePreviewOnPhoneDivider => 'Ką tik, šiame telefone';

  @override
  String get livePreviewTurnOnLiveText => 'Įjungti tiesioginį tekstą';

  @override
  String get onTheWayUploadsByItself => 'Įkeliama automatiškai. Pokalbiai atsiras, vos įrašams pasiekus serverį.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Įkeliama automatiškai, kai vėl būsite prisijungę. Pokalbiai atsiras, vos įrašams pasiekus serverį.';

  @override
  String get onTheWayDayUploading => 'Įkeliama';

  @override
  String get onTheWayDayNext => 'Kitas eilėje';

  @override
  String get onTheWayDayQueued => 'Laukia eilėje';

  @override
  String get onTheWayNoDate => 'Be datos';

  @override
  String get onTheWayFootnote =>
      'Nepavykę įrašai toliau bandomi fone. Viskas, ko nepavyksta transkribuoti, mums automatiškai pranešama.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count įrašų dar neįkelta. Ištrynus dabar jie bus prarasti — palikite programėlę atidarytą, kol įkėlimas bus baigtas.',
      one:
          '1 įrašas dar neįkeltas. Ištrynus dabar jis bus prarastas — palikite programėlę atidarytą, kol įkėlimas bus baigtas.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Prieš išeidami peržiūrėkite, kas nutiks jūsų duomenims.';

  @override
  String get deletePauseConfirmation => 'Omi pristabdytas. Galite bet kada tęsti įrašymą.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dar apdorojama $count įrašų. Jie jūsų paskyroje bus saugomi dar ',
      one: '1 įrašas vis dar apdorojamas. Jis jūsų paskyroje bus saugomas dar ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days dienas.',
      one: '1 dieną.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Jūsų prisiminimai ir pokalbiai bus ištrinti po $days dienų.',
      one: 'Jūsų prisiminimai ir pokalbiai bus ištrinti po 1 dienos.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Jūsų programėlės ir integracijos bus išjungtos iš karto.';

  @override
  String get deleteSubscriptionImmediately => 'Jūsų prenumerata bus atšaukta iš karto.';

  @override
  String get deleteRestoreTitle => 'Jūsų paskyra laukia ištrynimo';

  @override
  String get deleteRestoreSubtitle => 'Persigalvojote? Atkurkite paskyrą, kol ji dar neištrinta.';

  @override
  String get deleteRestoreKeepData => 'Atkurkite savo prisiminimus ir pokalbius.';

  @override
  String get deleteRestoreBillingNotice =>
      'Jūsų prenumerata liks atšaukta. Atkūrę paskyrą iš naujo prijunkite programėles ir integracijas.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Paskyrai atkurti liko $days dienų.',
      one: 'Paskyrai atkurti liko 1 diena.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Atkurti mano paskyrą';

  @override
  String get deleteFinishButton => 'Baigti ištrynimą';

  @override
  String get deleteFinishNowButton => 'Ištrinti mano paskyrą dabar';

  @override
  String get deleteFinishNowWarning =>
      'Taip baigsis paskyros atkūrimo laikotarpis. Jūsų paskyra ir joje esantys įrašai bus ištrinti visam laikui.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Paskyrai atkurti liko mažiau nei viena diena.';

  @override
  String get deleteFinishNowTitle => 'Ištrinti jūsų paskyrą?';

  @override
  String get syncHealthAlerts => 'Sinchronizavimo būsenos įspėjimai';

  @override
  String get syncHealthAlertsDescription => 'Įspėti, jei Omi daugiau nei parą nesinchronizavo įrašų';

  @override
  String get syncStallAlertTitle => 'Omi nesinchronizuojama';

  @override
  String syncStallAlertBody(int hours) {
    return 'Dažiau nei $hours val. iš jūsų Omi nesinchronizuotas nė vienas įrašas. Atidarykite Omi ir patikrinkite įrenginio ryšį.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi nesinchronizuojama';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Dažiau nei $hours val. nesinchronizuotas nė vienas įrašas';
  }

  @override
  String get yearlySwitchTitle => 'Pereiti prie metinio';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Sutaupykite $amount per metus';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Sutaupykite $amount per metus mokėdami kas metus';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Kasmet: $monthly/mėn. pirmaisiais metais';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Mokama kasmet: pirmieji metai $price, vėliau $yearly per metus';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Tas pats planas, mokama kartą per metus';

  @override
  String get yearlySwitchPlanLabel => 'Planas';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price per metus';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Pirmieji metai';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/mėn., $price per metus';
  }

  @override
  String get yearlySwitchDueToday => 'Mokėti šiandien';

  @override
  String get yearlySwitchRenews => 'Atnaujinama';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date už $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Įskaičiuotas kreditas už likusią šio mėnesio dalį.';

  @override
  String get yearlySwitchDeclined => 'Mokėjimas atmestas. Toliau mokate kas mėnesį.';

  @override
  String get yearlySwitchFailed => 'Nepavyko pereiti. Toliau mokate kas mėnesį.';

  @override
  String get yearlySwitchPreviewFailed => 'Nepavyko įkelti kainos.';

  @override
  String get yearlySwitchUnavailable => 'Metinis mokėjimas jūsų planui šiuo metu negalimas.';

  @override
  String get yearlySwitchDoneTitle => 'Dabar mokate kas metus';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Šiandien nuskaičiuota $amount. Atnaujinama $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Išsiųskite žinutę programoje $app. Šis ekranas atsinaujins, kai tik Omi ją gaus.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Gaukite naują kodą ir išsiųskite jį per $app.';
  }

  @override
  String get episodeWritingNotes => 'Rašomos pastabos…';

  @override
  String get homeStepTranscribing => 'Transkribuojama…';

  @override
  String get episodeWritingNotesDetail => 'Pirmiausia baigiame transkripciją. Galite palikti šį puslapį.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Iki $time · pilnos pastabos pabaigoje';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Transkribuota iki $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return 'Išsaugota $duration';
  }

  @override
  String get liveAudioSavedDetail => 'Kalbėtojai ir galutinė transkripcija atsiras čia įkeliant.';

  @override
  String get searchNoiseFilter => 'Trumpi klipai';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pokalbių: $count',
      one: '1 pokalbis',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Vietų: $count',
      one: '1 vieta',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Rodyti visus ($count)';
  }

  @override
  String get reviewChangeSeeEvidence => 'Žiūrėti įrodymus';

  @override
  String get reviewChangeViewTask => 'Peržiūrėti užduotį';

  @override
  String get dreamReportShadowBanner =>
      'Peržiūros režimas: Dream parodo, ką pakeistų, bet jūsų paskyroje kol kas niekas nesikeičia.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Perskaityta elementų: $records · žetonų: $tokens';
  }

  @override
  String get dreamReportFeedback => 'Pranešta Omi komandai';

  @override
  String dreamReportPasses(int count, int limit) {
    return 'Šiandien $count iš $limit ciklų';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count pakeitimų laukia',
      one: '1 pakeitimas laukia',
      zero: 'Nėra laukiančių pakeitimų',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count senesnių pakeitimų praleista',
      one: '1 senesnis pakeitimas praleistas',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ataskaitų sulaikyta dėl privatumo',
      one: '1 ataskaita sulaikyta dėl privatumo',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → telefonas';

  @override
  String get syncStepLabelUpload => 'Įkėlimas';

  @override
  String get syncStepLabelTranscribe => 'Transkribavimas';

  @override
  String get syncDetailsForSupport => 'Palaikymo komandai';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Kuriamos telefone, kol kalbate. Pilnos pastabos atvyks kartu su galutine transkripcija.';

  @override
  String get episodeOnThisPhone => 'Šiame telefone';

  @override
  String get livePreviewNoEngineTitle => 'Saugiai įrašinėja';

  @override
  String get onTheWayDetailsForSupport => 'Išsami informacija palaikymo komandai';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Paslėpta $count trumpų įrašų',
      one: 'Paslėptas 1 trumpas įrašas',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Rodyti';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Slėpti $count trumpus įrašus',
      one: 'Slėpti 1 trumpą įrašą',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Taikyti visam įrašui';

  @override
  String get speakerSelectionChanged => 'Kalbėtojas pasikeitė. Pasirinkite eilutes dar kartą.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Įrašas per didelis. Pasirinkite mažiau eilučių viename pokalbyje.',
        'partial': 'Kai kurios eilutės išsaugotos. Pasirinkite likusias ir bandykite dar kartą.',
        'other': 'Kai kurios eilutės išsaugotos. Pasirinkite likusias ir bandykite dar kartą.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pervadinta $count eilučių tik prieinamuose pokalbiuose.',
      one: 'Pervadinta 1 eilučių tik prieinamuose pokalbiuose.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Kitos šio balso eilutės (įrašo aprėptis nepatvirtinta)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Baigiama…';

  @override
  String get buildAndShareApp => 'Sukurkite ir bendrinkite savo programėlę';

  @override
  String get membersAndCounting => '8000+ narių ir skaičius auga.';

  @override
  String get privacyIntro =>
      'Omi įsipareigoja saugoti jūsų privatumą. Šis puslapis leidžia kontroliuoti, kaip jūsų duomenys saugomi ir naudojami.';

  @override
  String get dataProtectionDesc =>
      'Jūsų duomenys pagal numatytuosius nustatymus apsaugoti stipriu šifravimu. Peržiūrėkite savo nustatymus ir būsimas privatumo parinktis žemiau.';

  @override
  String get transcriptionConfig => 'Konfigūruoti STT teikėją';

  @override
  String get importDataConfig => 'Importuoti duomenis iš kitų šaltinių';

  @override
  String get understandingSubtitle => 'Žodžiai, suprasti iš jūsų pokalbių.';

  @override
  String get rememberingSubtitle => 'Faktai ir detalės, prisiminti jums.';

  @override
  String get debugLogsDesc => 'Padeda diagnozuoti problemas';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Taip bus ištrinti visi išvesti žinių grafiko duomenys (mazgai ir ryšiai). Jūsų originalūs prisiminimai liks saugūs. Grafikas bus atstatytas laikui bėgant arba pagal kitą užklausą.';

  @override
  String get deleteKnowledgeGraphDesc => 'Išvalyti visus mazgus ir ryšius';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Mūsų modeliui tobulėjant, galime pateikti geresnius transkripcijos rezultatus jūsų įrašams.';

  @override
  String get bestInClassTranscription => 'Geriausia klasės transkripcija be jokio nustatymo';

  @override
  String get optimizedForConversation => 'Optimizuota pokalbiams';

  @override
  String get highAccuracy => 'Aukštas tikslumas';

  @override
  String get privacyFirst => 'Pirmiausiai privatumas';

  @override
  String get keepGoing => 'Tęskite, jums puikiai sekasi';

  @override
  String get personalGrowthJourney => 'Jūsų asmeninio augimo kelionė su AI, kuris klauso kiekvieno jūsų žodžio.';

  @override
  String get memoryAllowUse => 'Leisti naudoti';

  @override
  String get memoryDontUse => 'Nenaudoti';

  @override
  String get alwaysInContext => 'Visada kontekste';

  @override
  String get firmwareBatteryAbove15 => 'Baterija virš 15%';

  @override
  String get configureSttProvider => 'Konfigūruoti STT teikėją';

  @override
  String get clearAllNodesAndConnections => 'Išvalyti visus mazgus ir ryšius';

  @override
  String get welcomeToOmiDescription =>
      'Sveiki atvykę į Omi! Jūsų AI palydovas pasirengęs padėti jums pokalbių, užduočių ir daugiau.';

  @override
  String get conversationsProcessedAutomatically => 'Pokalbiai apdorojami automatiškai';

  @override
  String get getInsightsInstantly => 'Gaukite įžvalgas ir santraukas akimirksniu';

  @override
  String get dailyScoreDescription => 'Balas, padedantis geriau\nsutelkti dėmesį į vykdymą.';

  @override
  String get startConversation => 'Pradėkite pokalbį ir leiskite magijai prasidėti';

  @override
  String get wearableAiCompanion => 'Nešiojamas AI palydovas';

  @override
  String get organizeAndControlMemories => 'Organizuokite ir valdykite savo atmintis';

  @override
  String get setAllMemoriesToPrivate => 'Nustatyti visus atminimus kaip privačius';

  @override
  String get setAllMemoriesToPublic => 'Nustatyti visus atminimus kaip viešus';

  @override
  String get selectPreferredLanguageForBestExperience => 'Pasirinkite pageidaujamą kalbą geriausiam Omi patirčiai';

  @override
  String get enableFeaturesForBestExperience => 'Įjunkite funkcijas geriausiai Omi patirčiai jūsų įrenginyje.';

  @override
  String get deliveryTimeDescription => 'Kada gauti dienos santrauką';

  @override
  String get configureSTTProvider => 'Sukonfigūruoti STT teikėją';

  @override
  String get setConversationEndDescription => 'Nustatykite, kada pokalbiai automatiškai baigiasi';

  @override
  String get clearNodesDescription => 'Išvalyti visus mazgus ir ryšius';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Tai ištrins visus išvestinius žinių grafiko duomenis. Jūsų originalios atminties išliks saugios.';

  @override
  String get createAndShareYourApp => 'Sukurkite ir dalinkitės savo programėle';

  @override
  String get e2eeDescription =>
      'Šifravimas nuo galo iki galo yra privatumo aukso standartas. Kai įjungta, jūsų duomenys užšifruojami jūsų įrenginyje prieš juos siunčiant į mūsų serverius. Tai reiškia, kad niekas, net Omi, negali pasiekti jūsų turinio.';

  @override
  String get secureEncryptionDescription =>
      'Jūsų duomenys yra užšifruoti jums unikaliu raktu mūsų serveriuose, prieglobstuose Google Cloud. Tai reiškia, kad jūsų neapdoroti duomenys yra neprieinami niekam, įskaitant Omi darbuotojus ar Google, tiesiogiai iš duomenų bazės.';

  @override
  String get e2eeCardDescription =>
      'Įgalinkite maksimaliam saugumui, kai tik jūs galite pasiekti savo duomenis. Bakstelėkite, kad sužinotumėte daugiau.';

  @override
  String get yourOmiUnleashed => 'Jūsų Omi, paleistas. Tapkite neribotu dėl begalinių galimybių.';

  @override
  String get privacyIntroText =>
      'Omi labai rimtai žiūrime į jūsų privatumą. Norime būti skaidrūs dėl renkamų duomenų ir kaip juos naudojame. Štai ką turite žinoti:';

  @override
  String get commitmentText =>
      'Mes įsipareigojame naudoti surinktus duomenis tik tam, kad Omi būtų geresnis produktas jums. Jūsų privatumas ir pasitikėjimas mums yra svarbiausias.';

  @override
  String get thankYouText =>
      'Dėkojame, kad esate vertinamas Omi vartotojas. Jei turite klausimų ar rūpesčių, susisiekite su mumis adresu team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Tai ištrins visus išvestinius žinių grafo duomenis (mazgus ir ryšius). Jūsų originalūs prisiminimai išliks saugūs. Grafas bus atstatytas laikui bėgant arba kitą kartą pateikus užklausą.';

  @override
  String get howPeopleWorks =>
      'Kai asmuo sukurtas, galite eiti į pokalbio transkripciją ir priskirti jam atitinkamus segmentus, tokiu būdu Omi galės atpažinti ir jų kalbą!';

  @override
  String get buildAndShareYourCustomApp => 'Sukurkite ir dalinkitės savo pritaikyta programėle';

  @override
  String get onboardingChooseYourPreference => 'Pasirinkite savo nuostatą';

  @override
  String get onboardingGrantRequiredAccess => 'Suteikti reikiamą prieigą';

  @override
  String get apiEnvironmentDescription => 'Pasirinkite, prie kurio serverio prisijungti';

  @override
  String get phoneCallsUpsellFeature4 => 'Jūsų skambučiai lieka privatūs ir saugūs';

  @override
  String get omisStorageDesc =>
      'Kai jūsų Omi nėra prijungtas prie telefono, jis saugo garsą vietoje savo integruotoje atmintyje. Niekada neprarasite įrašo.';

  @override
  String get permissionsSetupDescription => 'Įjunkite kelis leidimus, kad Omi galėtų atlikti savo magiją.';

  @override
  String get architectSubtitle => 'Pažangus AI — tūkstančiai pokalbių + agentinė automatizacija';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current iš $total';
  }

  @override
  String get newestFirst => 'Pirma naujausi';

  @override
  String get backgroundModeNote => 'Kol kas veikia tik su Omi įrenginiais ir nuolat tobulinama.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Neįrašyta ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Greita paskutinių dviejų dienų balsų patikra';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Laukiančios transkripcijos $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi nesiunčia garso — palieskite, kad prisijungtumėte iš naujo';

  @override
  String get capturePendantDisconnectedDetail =>
      'Pakabukas prarado ryšį su šiuo telefonu. Omi pats vėl prisijungs, kai pakabukas bus įjungtas ir netoliese. Viskas, kas įrašyta iki šiol, išsaugota.';

  @override
  String get capturePendantDisconnectedShort => 'Omi pats vėl prisijungs';

  @override
  String pinPersonSubtitle(String name) {
    return 'Palikti $name ir tikėtis jų jūsų pokalbiuose';
  }

  @override
  String get pinPersonHonestLine => 'Prieš susiedama panašius balsus, Omi paklausia.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Taip padidina $name tikrumą.';
  }

  @override
  String get localCopiesSection => 'Vietinės kopijos';

  @override
  String get forYou => 'Jums';

  @override
  String get stopThese => 'Sustabdyti šiuos';

  @override
  String get addToTasks => 'Pridėti prie užduočių';

  @override
  String get showInTranscript => 'Rodyti transkripciją';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Terminas apie $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Preliminarus terminas $date';
  }

  @override
  String get openTask => 'Atidaryti užduotį';

  @override
  String get completeTask => 'Užbaigti užduotį';

  @override
  String get reopenTask => 'Atnaujinti užduotį';

  @override
  String get addingToTasks => 'Pridedama prie užduočių';

  @override
  String get taskAddedToTasks => 'Užduotis sukurta';

  @override
  String get completedStatus => 'Užbaigta';

  @override
  String get notCompletedStatus => 'Laukiama';

  @override
  String get referralAffiliate => 'Partnerių programa';

  @override
  String get referralCampaignTerms =>
      'Draugai gauna 10% nuolaidą Omi įrenginiams. Pirmų 2 skirtingų draugų pirkimai atrakina 2 mėnesius Pro, kitų 3 skirtingų draugų pirkimai dar 3. Iki 5 draugų ir iš viso 5 mėnesių.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months mėn. Pro · $count/$target pirkimų';
  }

  @override
  String get referralClaim => 'Atsiimti atlygį';

  @override
  String referralClaimed(int months) {
    return 'Atsiimta $months mėn. Pro';
  }

  @override
  String get referralRewardPending => 'Atlygis saugomas iki mokamos prenumeratos pabaigos.';

  @override
  String get referralCampaignTitle => 'Rekomenduokite Omi. Gaukite Pro nemokamai.';

  @override
  String get referralCampaignSubtitle => 'Jiems 10% nuolaida Omi. Tau iki 5 mėnesių Pro.';

  @override
  String get referralShareInvite => 'Bendrinti kvietimą';

  @override
  String get referralYourRewards => 'Tavo apdovanojimai';

  @override
  String get referralRewardFirstTitle => '2 mėnesiai Pro';

  @override
  String get referralRewardFirstDetail => 'Kai 2 draugai nusipirks Omi';

  @override
  String get referralRewardSecondTitle => 'Dar 3 mėnesiai';

  @override
  String get referralRewardSecondDetail => 'Kai nusipirks dar 3 draugai';

  @override
  String get referralClaimShort => 'Atsiimti';

  @override
  String get paymentDeclinedTitle => 'Jūsų kortelė atmesta';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Atnaujinkite kortelę arba vėl naudokite $plan už $price per mėnesį';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Jūsų metinis mokėjimas $yearly nepavyko. $date arba vėliau perkelsime jus į mėnesinį planą už $monthly per mėnesį. Atnaujinkite kortelę, kad liktumėte prie metinio, arba atšaukite čia: $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Dabar naudojate mėnesinį planą';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date nuskaičiuota $price, planas atnaujinamas kas mėnesį. Atšaukite čia: $settings. Dėl pinigų grąžinimo rašykite $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Jūsų Omi planas neprasidėjo. Atnaujinkite kortelę, kad jį įjungtumėte.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Atnaujinkite kortelę, kad ir toliau naudotumėte $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Atnaujinkite kortelę, kad vėl naudotumėte $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Yra susietų užduočių';

  @override
  String get hasTasksFilter => 'Su užduotimis';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Atnaujinimas neįdiegtas. Jūsų pakabukas toliau veikia su dabartine programine įranga ($version). Užuot bandę atnaujinti dar kartą, susisiekite su pagalba.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Pereiti prie mėnesinio';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price per mėnesį';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Pakeičia neapmokėtą $yearly metinį mokestį. Atnaujinama kas mėnesį. Atšaukti galite bet kada.';
  }

  @override
  String get monthlySwitchDeclined => 'Mokėjimas atmestas. Jūsų planas nepasikeitė.';

  @override
  String get monthlySwitchUnavailable => 'Perėjimas šiuo metu negalimas. Geriau atnaujinkite kortelę.';

  @override
  String get monthlySwitchDoneTitle => 'Dabar mokate kas mėnesį';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'Šiandien sumokėta $price. Atnaujinama kas mėnesį.';
  }

  @override
  String get processingDeleteScopeChanged => 'Apdorojimo sąrašas pasikeitė. Peržiūrėkite jį ir bandykite dar kartą.';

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
      other: '$limitString nemokamų minučių',
      one: '$limitString nemokamos minutės',
    );
    return 'Panaudota $usedString iš $_temp0';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Atsinaujina $date';
  }

  @override
  String get freeCapBody => 'Nemokamas transkribavimas debesyje pristabdytas.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Neribotas transkribavimas debesyje';

  @override
  String get freeCapProAccuracy => 'Didžiausias tikslumas';

  @override
  String get freeCapProWaiting => 'Transkribuoja laukiančius įrašus';

  @override
  String get planChoiceRowTitle => 'Pasirinkite, kaip tęsti transkribavimą';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro arba šiame telefone';

  @override
  String get freeCapPhoneSubtitle => 'Nemokama. Lieka įjungta, kol perjungsite atgal.';

  @override
  String get transcribingOnThisPhone => 'Transkribuojama šiame telefone';

  @override
  String get getPro => 'Gauti Pro';

  @override
  String get unlock => 'Atrakinti';

  @override
  String get transcribeWith => 'Transkribuoti naudojant';

  @override
  String get omiCloud => 'Omi debesis';

  @override
  String get thisPhone => 'Šis telefonas';

  @override
  String get onDeviceReady => 'Paruošta';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Liko $left iš $limit min. · atsinaujina $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return 'Galima $minutes debesies min.';
  }

  @override
  String get switchBack => 'Grįžti';

  @override
  String get setUpThisPhone => 'Nustatykite šį telefoną';

  @override
  String get speechRecognition => 'Kalbos atpažinimas';

  @override
  String get audioStaysOnPhone => 'Garsas lieka jūsų telefone';

  @override
  String onDeviceModelDownloadSize(int size) {
    return '$size MB atsisiuntimas';
  }

  @override
  String get downloadNow => 'Atsisiųsti dabar';

  @override
  String get onWifiLater => 'Vėliau per Wi-Fi';

  @override
  String get conversationWritingSummary => 'Rašoma jūsų santrauka…';

  @override
  String get onTheWayServerWork => 'Serverio praneštas darbas';

  @override
  String get finishNothingToProcess => 'Kol kas nėra ką apdoroti.';

  @override
  String get finishStillProcessing => 'Vis dar apdorojama. Tai atsiras pagrindiniame puslapyje.';

  @override
  String get finishBackToHome => 'Grįžti į pagrindinį';

  @override
  String get conversationSummaryWhenItEnds => 'Santrauka, kai šis pokalbis baigsis';

  @override
  String get deviceUploadsWaitingOnServer => 'Įkėlimai laukia serveryje';

  @override
  String get syncSectionUploaded => 'Įkelta';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Jūsų garso įrašai saugūs jūsų įrenginyje arba telefone';

  @override
  String conversationSummaryThrough(String time) {
    return 'Santrauka iki $time';
  }

  @override
  String get conversationRecentTranscript => 'Naujausia transkripcija';

  @override
  String get finishAlreadySaved => 'Jau išsaugota. Rasite pradžioje.';

  @override
  String get finishAudioNotReceived => 'Garso įrašas dar kelyje.';

  @override
  String get finishFailedOffline => 'Nepavyko. Jūsų garso įrašas saugus.';

  @override
  String get finishFailed => 'Nepavyko. Jūsų garso įrašas saugus.';

  @override
  String get micBlockedCannotRecord => 'Norėdami įrašyti, leiskite naudoti mikrofoną.';

  @override
  String get couldNotStartRecording => 'Nepavyko pradėti įrašymo.';

  @override
  String get restorePurchasesFailed => 'Nepavyko patikrinti jūsų plano.';

  @override
  String get firmwareCheckFailed => 'Nepavyko patikrinti, ar yra atnaujinimų.';

  @override
  String get conversationStillPublic => 'Vis dar bendrinama pagal nuorodą.';

  @override
  String get goalSaveFailed => 'Nepavyko išsaugoti jūsų tikslo.';

  @override
  String get goalDeleteFailed => 'Nepavyko ištrinti. Tikslas atkurtas.';

  @override
  String get goalsLoadFailed => 'Nepavyko įkelti jūsų tikslų.';

  @override
  String get missingTargetEndedRecording => 'Šis įrašas jau baigėsi.';

  @override
  String get missingTargetMemory => 'Šio prisiminimo nebėra.';

  @override
  String get missingTargetTask => 'Šios užduoties nebėra.';

  @override
  String get missingTargetConversation => 'Nepavyko atidaryti šio pokalbio.';

  @override
  String get couldNotRefreshConversations => 'Nepavyko atnaujinti.';

  @override
  String get connectDeviceForOfflineSync => 'Norėdami sinchronizuoti, prijunkite savo Omi.';

  @override
  String get useDifferentAccountMessage => 'Būsite atsijungę, o šio telefono Omi nustatymai bus atstatyti.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Akiniai nerasti. Ar jie įjungti?';

  @override
  String get couldNotMoveTask => 'Nepavyko perkelti užduoties.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ištrinta. $count užrakintos užduotys paliktos.',
      one: 'Ištrinta. 1 užrakta užduotis palikta.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Nepavyko išsaugoti šio pakeitimo.';

  @override
  String get couldNotLoadNotificationSettings => 'Nepavyko įkelti jūsų nustatymų.';

  @override
  String get waitForOmiToFinish => 'Palaukite, kol Omi baigs.';

  @override
  String get voiceNoteTooShort => 'Per trumpai. Norėdami įrašyti, laikykite nuspaudę.';

  @override
  String get submitAppMissingFields =>
      'Norėdami pateikti, pridėkite pavadinimą, aprašymą, paveikslėlį, kategoriją ir gebėjimą.';

  @override
  String get appSetupNotFinished => 'Sąranka dar neatlikta.';

  @override
  String get finishNothingKeptTitle => 'Nėra ką palikti';

  @override
  String get submitAppFinishDetails => 'Norėdami pateikti, užpildykite aukščiau nurodytus gebėjimo ir kainų duomenis.';

  @override
  String get finishNothingNew => 'Kol kas nieko naujo.';

  @override
  String get takingLongerThanUsual => 'Trunka ilgiau nei įprastai. Jį rasite pradžioje.';

  @override
  String get couldNotCheckOnIt => 'Nepavyko patikrinti. Bandykite dar kartą.';

  @override
  String get upgradeToOpenThisOne => 'Norėdami atidaryti, atnaujinkite planą.';

  @override
  String get missingTargetConversationGone => 'Šis pokalbis buvo ištrintas.';

  @override
  String get cantConnectRightNow => 'Šiuo metu nepavyksta prisijungti.';

  @override
  String get loadOlderFailed => 'Nepavyko įkelti senesnių. Bakstelėkite, norėdami bandyti dar kartą.';

  @override
  String listeningWithDuration(String duration) {
    return 'Klausomasi · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Norėdami pakeisti, palaukite, kol jis baigsis.';

  @override
  String get finishedSummaryReady => 'Santrauka paruošta';

  @override
  String get writingSummaryStatus => 'Rašoma santrauka…';

  @override
  String get stillWorkingOnIt => 'Vis dar dirbama.';

  @override
  String get deviceReadyToUse => 'Paruošta naudoti';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Jūsų įrenginio programinė aparatinė įranga per sena šiam naujinimui. Kreipkitės į palaikymo tarnybą, kad padėtų atnaujinti įrenginį.';

  @override
  String get firmwareUpdateAppRequired =>
      'Šiam programinės aparatinės įrangos naujinimui reikia naujesnės „Omi“ programėlės versijos. Atnaujinkite programėlę savo programėlių parduotuvėje ir patikrinkite dar kartą.';

  @override
  String get quietPayerTitle => '5 dienas nėra įrašų';

  @override
  String get quietPayerMessage => 'Patikrinkite savo Omi.';

  @override
  String get quietPayerCheck => 'Patikrinti';

  @override
  String get playManageSubscription => 'Tvarkyti prenumeratą';

  @override
  String get playBilledByGoogle => 'Mokestis per Google Play';

  @override
  String get playPurchasePending => 'Mokėjimas laukia. Omi Pro prasidės, kai Google Play jį patvirtins.';

  @override
  String get playRestoreOtherSignIn =>
      '„Omi Pro“ yra kitoje paskyroje. Prisijunkite prie paskyros, su kuria pirkote, arba kreipkitės į pagalbos tarnybą.';

  @override
  String get playRestoreUnavailable =>
      'Nepavyko patvirtinti pirkimo. Bandykite dar kartą arba kreipkitės į pagalbos tarnybą.';

  @override
  String get playRestoreSwitch => 'Keisti paskyrą';

  @override
  String get playRestoreSupport => 'Susisiekti su pagalba';

  @override
  String get playPurchaseOtherAccount => 'Šis Google Play pirkinys priklauso kitai Omi paskyrai.';

  @override
  String get playPurchaseNotConfirmed => 'Pirkinio dar nepavyko patvirtinti. Bandysime dar kartą automatiškai.';

  @override
  String get playRenewalTerms =>
      'Automatiškai atnaujinama nurodyta kaina, kol atšauksite. Tvarkykite ar atšaukite bet kada Google Play.';

  @override
  String get playPaidAppUnavailable => 'Android nepasiekiama';

  @override
  String get pageNotAvailableInApp => 'Šis puslapis programėlėje nepasiekiamas.';

  @override
  String get shopOrderPlacedCheckEmail => 'Užsakymas pateiktas. Patvirtinimą rasite el. pašte.';

  @override
  String get prepaidCodeOnlyEntry => 'Panaudoti iš anksto apmokėtą kodą';

  @override
  String get prepaidCodeOnlyDiscountError => 'Čia galima panaudoti tik visiškai iš anksto apmokėtus kodus.';

  @override
  String get prepaidCodeEntry => 'Turite kodą?';

  @override
  String get prepaidCodeTitle => 'Panaudoti kodą';

  @override
  String get prepaidCodeFieldHint => 'Įveskite savo kodą';

  @override
  String get prepaidCodeRedeem => 'Panaudoti';

  @override
  String get prepaidCodeRedeemed => 'Kodas panaudotas';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Šis kodas negalioja. Patikrinkite jį ir bandykite dar kartą.',
        'used': 'Šis kodas jau panaudotas.',
        'expired': 'Šio kodo galiojimas baigėsi.',
        'hasPlan': 'Jau turite planą. Jūsų kodas nepanaudotas. Panaudokite jį, kai baigsis jūsų planas.',
        'notPrepaid': 'Šio kodo čia panaudoti negalima. Panaudokite jį rinkdamiesi planą.',
        'notEligible': 'Šio kodo negalima naudoti šioje paskyroje.',
        'rateLimited': 'Per daug bandymų. Bandykite vėliau.',
        'other': 'Kažkas nepavyko. Bandykite dar kartą.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Mokama per omi.me. Atšaukite čia bet kada.';

  @override
  String get playStripeBilledOnWebShort => 'Mokama per omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Jūsų $plan planas pristabdytas.';
  }

  @override
  String get firmwareNewestSupportedForDevice =>
      'Jūsų įrenginyje jau yra naujausia palaikoma aparatinės programinės įrangos versija';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Pirmiausia sinchronizuokite savo įrašus';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Kai kurie įrašai dar yra jūsų įrenginyje. Leiskite jiems užbaigti sinchronizavimą į telefoną, tada pradėkite atnaujinimą.';

  @override
  String get deleteFromServerTitle => 'Ištrinti visur?';

  @override
  String get deleteFromServerMessage =>
      'Šis įrašas įkeltas, bet dar nepaverstas tekstu. Jį ištrynus visam laikui ištrinama ir kopija Omi serveriuose, todėl jis niekada nebus paverstas tekstu. To negalima atšaukti.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Jau paverstas tekstu. Norėdami pašalinti, ištrinkite jo pokalbį.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Šis įrašas ir toliau bus apdorojamas. Galėsi ištrinti pokalbį, kai jis pasirodys.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Ištrynus čia, kopija pašalinama iš telefono. Jau transkribuotų įrašų pokalbiai išlieka.';

  @override
  String get batteryRestartToRefresh => 'Paleiskite Omi iš naujo, kad atnaujintumėte';

  @override
  String get transcriptHoldLineHint => 'Paspauskite ir palaikykite eilutę, kad pavadintumėte kalbantįjį.';

  @override
  String get experimentalDesign => 'Eksperimentinis dizainas';

  @override
  String get experimentalDesignDescription => 'Išbandykite naują dizainą prieš jį išleidžiant.';

  @override
  String get endConversationShort => 'Baigti';

  @override
  String get storageUploadedTitle => 'Jau įkelta';

  @override
  String get storageUploadedSubtitle => 'Transkribuota. Pašalinus telefono kopiją, nieko neprarasite.';

  @override
  String get storageFreeUpSpace => 'Atlaisvinti vietos';

  @override
  String get storageNotUploadedTitle => 'Dar neįkelta';

  @override
  String get storageNotUploadedWarning => 'Ištrynus, šis garsas prarandamas negrįžtamai.';

  @override
  String get storageDeleteEverything => 'Ištrinti viską';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Atlaisvinti $duration vietos?';
  }

  @override
  String get storageFreeUpMessage => 'Pašalina šio telefono kopiją jau transkribuoto garso. Jūsų pokalbiai išlieka.';

  @override
  String get storageDeletePendingMessage =>
      'Šis garsas nebuvo įkeltas, todėl jo atkurti negalima. Trynimo metu sinchronizacija pristabdoma.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Ištrinti visą $duration garso?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Įeina $duration, kuris nebuvo įkeltas ir atkurti negalima. Trynimo metu sinchronizacija pristabdoma.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Pašalina visus šiame telefone saugomus įrašus. Jūsų pokalbiai išlieka.';

  @override
  String get storageClearStopping => 'Sustabdoma sinchronizacija…';

  @override
  String storageClearDeleting(String progress) {
    return 'Ištrinama… $progress';
  }

  @override
  String get storageClearVerifying => 'Tikrinama, kas liko…';

  @override
  String storageClearDone(String duration) {
    return 'Ištrinta $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Ištrinta $deleted. $remaining ištrinti nepavyko.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration vis dar yra jūsų Omi įrenginyje. Prijunkite jį ir bandykite dar kartą.';
  }

  @override
  String get storageClearFailed => 'Nepavyko ištrinti. Bandykite dar kartą.';

  @override
  String get syncDetailsBeingChecked => 'Išsaugotų pokalbių atsarginės kopijos';

  @override
  String get consentPromisesTitle => 'Jūsų pokalbiai lieka jūsų';

  @override
  String get consentPromiseEncrypted => 'Šifruojami siunčiant ir saugant.';

  @override
  String get consentPromiseOpenSource => 'Omi yra atvirojo kodo, todėl visi gali patikrinti, ką ji daro.';

  @override
  String get consentPromiseDeleteAnytime => 'Bet kada ištrinkite bet kurį pokalbį arba visus savo duomenis.';

  @override
  String get consentPromiseNoTraining => 'Mūsų DI partneriai nenaudoja jūsų pokalbių savo modeliams mokyti.';

  @override
  String get permissionPrimingBlocked => 'Ši funkcija išjungta nustatymuose. Įjunkite ją ten, kad galėtumėte naudotis.';

  @override
  String get permissionPrimingNotificationsTitle => 'Gaukite priminimus, kai tik jie paruošti';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi siunčia pokalbių santraukas, užduočių priminimus ir atsakymus iš jūsų programų. Tai bet kada galite pakeisti nustatymuose.';

  @override
  String get permissionPrimingNotificationsCta => 'Leisti pranešimus';

  @override
  String get permissionPrimingNotificationsSample =>
      'Jūsų pokalbis su Samu: 3 tolesni veiksmai, kuriuos reikia išsiųsti';

  @override
  String get permissionPrimingLocationTitle => 'Prisiminkite, kur viskas vyko';

  @override
  String get permissionPrimingLocationBody =>
      'Omi naudoja jūsų vietovę, kad užfiksuotų, kur vyko pokalbiai, ir kad naudodama AI bei paiešką internete pateiktų vietinius atsakymus pokalbiuose (pavyzdžiui, apie orus ir netoliese esančias vietas). Tai bet kada galite pakeisti Nustatymuose.';

  @override
  String get permissionPrimingLocationCta => 'Leisti vietovės nustatymą';

  @override
  String get permissionPrimingLocationSample => 'Kava su Samu · Miesto centras';

  @override
  String get permissionPrimingBackgroundTitle => 'Leiskite Omi veikti fone';

  @override
  String get pairingHavingTrouble => 'Kyla problemų?';

  @override
  String get pairingHoldCloseTitle => 'Laikykite Omi šalia telefono';

  @override
  String get pairingLookingForOmi => 'Ieškoma jūsų Omi…';

  @override
  String get pairingConnecting => 'Jungiamasi…';

  @override
  String get pairingConnected => 'Prijungta';

  @override
  String get pairingClosedCheckLight => 'Nešviečia? Vieną kartą paspauskite mygtuką, kad įjungtumėte.';

  @override
  String get pairingClosedCheckCharge => 'Vis dar nešviečia? Pakraukite kelias minutes.';

  @override
  String get pairingClosedCheckNear => 'Priglauskite įrenginį prie telefono ir bandykite dar kartą.';

  @override
  String get pairingPickerClosed => 'Įrenginys nepasirinktas.';

  @override
  String get pairingReadyTitle => 'Jūsų Omi paruošta';

  @override
  String get firstMemoryListeningDevice => 'Klausomasi per jūsų Omi';

  @override
  String get firstMemoryListeningPhone => 'Klausomasi per jūsų telefoną';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi reikia mikrofono, kad jus girdėtų.';

  @override
  String get firstMemoryAllowMicrophone => 'Leisti naudoti mikrofoną';

  @override
  String get firstMemoryCouldNotStart => 'Omi nepavyko pradėti klausytis. Kol kas galite praleisti šį žingsnį.';

  @override
  String get firstMemoryFreeTalkTitle => 'Papasakokite Omi apie savo savaitę';

  @override
  String get firstMemoryFreeTalkDevice => 'Tiesiog kalbėkite. Jūsų Omi jau klausosi, mygtukų spausti nereikia.';

  @override
  String get firstMemoryFreeTalkPhone => 'Tiesiog kalbėkite. Kol kas Omi klausosi per jūsų telefoną.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Pavyzdžiui, kuo užsiimate, ką mėgstate veikti laisvalaikiu arba ką šią savaitę sutiksite.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Jūsų žodžiai bus rodomi čia, kol kalbėsite.';

  @override
  String get pairingAddDevice => 'Pridėti įrenginį';

  @override
  String get pairingAddDeviceHint =>
      'Įjunkite įrenginį, laikykite jį šalia telefono ir bakstelėkite „Pridėti įrenginį“.';

  @override
  String get pairingLookingForDevice => 'Ieškoma jūsų įrenginio…';

  @override
  String get pairingConnectFailed =>
      'Nepavyko prisijungti. Patikrinkite, ar lemputė raudona ir įrenginys yra šalia telefono, arba pasirinkite kitą įrenginį.';

  @override
  String get pairingPickerUnavailable => 'Nepavyko pradėti jungimo. Pabandykite dar kartą po akimirkos.';

  @override
  String get pairingSetupFailed =>
      'Nepavyko užbaigti sąrankos. Laikykite įrenginį šalia telefono ir bandykite dar kartą.';

  @override
  String get deviceOnboardingSkipStep => 'Praleisti šį žingsnį';

  @override
  String get voiceProfileNotesOnTheWay => 'Jūsų užrašai jau keliauja į pagrindinį ekraną';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi šiuo metu įrašo pokalbį. Atidarykite jį Pradžios ekrano viršuje ir bakstelėkite „Baigti pokalbį“, tada grįžkite mokyti Omi savo balso.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Atsukti $seconds sek.';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Persukti į priekį $seconds sek.';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Kalbėjimo trukmė $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Leisti garso fragmentą nuo $time';
  }

  @override
  String get speakerClipStop => 'Sustabdyti garso fragmentą';

  @override
  String playbackSpeedChange(String speed) {
    return 'Keisti greitį į $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'iš jūsų Omi';

  @override
  String get deviceNotUploading => 'Neįkeliama';

  @override
  String get deviceSafeOnPhone => 'saugiai šiame telefone';

  @override
  String deviceUploadingQueue(String duration) {
    return 'Įkeliama $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Garso įrašai perkeliami iš jūsų Omi į šį telefoną. Pokalbiai pildomi jiems atkeliaujant.';

  @override
  String get uploadsNotGoingThrough => 'Nepavyksta įkelti';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Įrašai saugiai laikomi šiame telefone. Jų skaičius: $count. Omi automatiškai bandys dar kartą.',
      one: '1 įrašas saugiai laikomas šiame telefone. Omi automatiškai bandys dar kartą.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Nepavyko įkelti';

  @override
  String get localAudioKeepRecent => 'Paskutinės 7 dienos';

  @override
  String get localAudioKeepAlways => 'Visada';

  @override
  String get localAudioKeepRecentSubtitle => 'Naujausių pokalbių galite klausytis iškart. Iki 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Visi įrašai lieka šiame telefone.';

  @override
  String get syncCardNoNewRecordings => 'Nėra naujų įrašų, kuriuos reikėtų sinchronizuoti';

  @override
  String get deviceAlsoCatchingUp => 'taip pat perkeliama iš jūsų Omi';

  @override
  String localAudioKeepDays(int days) {
    return '$days dienų';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Kol ištrinsite';

  @override
  String get localAudioKeepCurrentSubtitle =>
      'Dabartinis nustatymas. Pasirinkite vieną iš parinkčių, kad jį pakeistumėte.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Palikti tik paskutinių 7 dienų įrašus?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Senesni nei 7 dienų garso įrašai bus pašalinti iš šio telefono. Pokalbiai liks, o Omi debesyje saugomi garso įrašai taip pat liks ten.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Pašalinti senesnius garso įrašus';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count įrašų laukia',
      one: '1 įrašas laukia',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Saugiai išsaugoti · atrakinkite, kad skaitytumėte';

  @override
  String get homeLockedSubtitleNoPlans => 'Saugiai išsaugota · apdorojimas pristabdytas';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Senesni užrašai: $count',
      one: '1 senesnis užrašas',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Senesnis nei 30 dienų · neištrinta';

  @override
  String get olderNotesTitle => 'Senesni nei 30 dienų';

  @override
  String get olderNotesPlan => 'Nemokamas planas rodo pastarųjų 30 dienų užrašus. „Pro“ vėl rodo senesnius.';

  @override
  String get freeHistoryNoticeTitle => 'Senesniems užrašams reikės „Pro“';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Nuo $date nemokamas planas rodo pastarųjų $days dienų užrašus. Senesni užrašai paslepiami, o ne ištrinami. „Pro“ vėl rodo juos visus. Viską bet kada galite eksportuoti nustatymuose, skiltyje „$page“.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Niekas neištrinta. Viską galite eksportuoti nustatymuose, skiltyje „$page“.';
  }

  @override
  String get homeTakingLonger => 'Trunka ilgiau nei įprasta';

  @override
  String get homeFinishingOpensWhenReady => 'Atsidarys, kai tik bus paruošta';

  @override
  String get activityOnThisPhone => 'Šiame telefone';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nepavyko nustatyti, su kuria paskyra šiame telefone padaryta $count įrašų. Jie lieka telefone.',
      many: 'Nepavyko nustatyti, su kuria paskyra šiame telefone padaryta $count įrašų. Jie lieka telefone.',
      few: 'Nepavyko nustatyti, su kuria paskyra šiame telefone padaryti $count įrašai. Jie lieka telefone.',
      one: 'Nepavyko nustatyti, su kuria paskyra šiame telefone padarytas $count įrašas. Jis lieka telefone.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count įrašų, saugomų tik šiame telefone',
      one: '1 įrašas, saugomas tik šiame telefone',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Transkribuoti visus';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Nepavyko užbaigti „$title“';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Nepavyko užbaigti pokalbio';

  @override
  String get homeRecordingCouldNotSend => 'Nepavyko išsiųsti įrašo';

  @override
  String get cancelCheckMyOmi => 'Patikrinti mano Omi';

  @override
  String get firstMemoryKeepTalking => 'Kalbėkite toliau…';

  @override
  String get firstMemoryGotYourVoice => 'Balsas atpažintas';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/mėn.';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Sutaupykite $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Išsaugota. Pradėtas naujas pokalbis.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Nutildyti / Įjungti garsą';

  @override
  String get pairingWakeStepPress => 'Spauskite mygtuką, kol Omi suvibruos.';

  @override
  String get pairingWakeStepLight =>
      'Ieškokite nuolat šviečiančios arba mirksinčios raudonos lemputės. Raudona reiškia, kad įrenginys įjungtas ir paruoštas susieti. Lemputė jau raudona? Viskas paruošta.';

  @override
  String get pairingWakeStepClose => 'Laikykite jį šalia telefono, tada bakstelėkite Tęsti.';

  @override
  String get pairingChooseDifferentDevice => 'Pasirinkti kitą įrenginį';

  @override
  String get pairingStillConnecting =>
      'Vis dar jungiama… Patikrinkite, ar lemputė raudona ir įrenginys yra visai šalia telefono.';

  @override
  String get pairingSwitchingDevice => 'Šis ryšys nutraukiamas…';

  @override
  String get pairingHelpTitle => 'Susiejimo pagalba';

  @override
  String get pairingHelpLightTitle => 'Ką reiškia lemputė';

  @override
  String get pairingHelpLightRed => 'Raudona: įjungta ir paruošta susieti';

  @override
  String get pairingHelpLightBlinking => 'Mirksinti raudona: įjungta ir laukia, kol telefonas nustatys laikrodį';

  @override
  String get pairingHelpLightBlue => 'Mėlyna: prijungta prie telefono';

  @override
  String get pairingHelpLightOff =>
      'Lemputė nešviečia: įrenginys išjungtas arba išsikrovęs akumuliatorius. Įkraukite kelias minutes.';

  @override
  String get pairingHelpPowerTitle => 'Įjungimas ir išjungimas';

  @override
  String get pairingHelpTurnOn => 'Įjungimas: spauskite mygtuką, kol Omi suvibruos.';

  @override
  String get pairingHelpTurnOff => 'Išjungimas: palaikykite mygtuką 3 sekundes.';

  @override
  String get pairingHelpWaitAfterOff => 'Ką tik išjungėte? Prieš vėl įjungdami palaukite kelias sekundes.';

  @override
  String get pairingHelpStillTitle => 'Vis dar nepavyksta prijungti?';

  @override
  String get pairingHelpKeepClose => 'Įjunkite Bluetooth ir laikykite Omi visai šalia telefono.';

  @override
  String get pairingHelpRestart => 'Išjunkite ir vėl įjunkite Omi, tada bandykite dar kartą.';

  @override
  String get pairingHelpOtherDevices => 'Naudojate kitą įrenginį? Peržiūrėkite visus palaikomus įrenginius';

  @override
  String get connectClaudeTitle => 'Prijungti Claude';

  @override
  String get connectClaudeStepCopy => 'Nukopijuosime Omi serverio nuorodą';

  @override
  String get connectClaudeStepAdd => 'Įklijuokite ją į tinkintą jungtį';

  @override
  String get connectClaudeStepApprove => 'Palieskite „Pridėti“, tada „Prisijungti“ ir prisijunkite prie Omi';

  @override
  String get connectClaudeStepRoutine => 'Pavadinkite „Omi“ ir įklijuokite tai, ką nukopijavome';

  @override
  String get connectClaudeStepApi => 'Palieskite „API“, tada „Sukurti“';

  @override
  String get connectClaudeStepToken => 'Nukopijuokite prieigos raktą, grįžkite ir įklijuokite';

  @override
  String get connectClaudePasteEmpty => 'Nėra ko įklijuoti. Pirmiausia nukopijuokite „Claude“.';

  @override
  String get connectClaudeTokenMissing => 'Tai ne prieigos raktas. Nukopijuokite jį „Claude“ ir įklijuokite čia.';

  @override
  String get connectClaudeRejected => '„Claude“ nepriėmė šio prieigos rakto. Sukurkite naują „Claude“ ir įklijuokite.';

  @override
  String get connectClaudeStepLink => 'Palieskite „Atlikta“, nukopijuokite API nuorodą, grįžkite ir įklijuokite';

  @override
  String get connectClaudeLinkMissing => 'Tai ne API nuoroda. Nukopijuokite ją „Claude“ ir įklijuokite čia.';

  @override
  String get connectClaudeOpen => 'Kopijuoti nuorodą ir atidaryti Claude';

  @override
  String get disconnectClaude => 'Atjungti Claude';

  @override
  String get disconnectClaudeQuestion => 'Atjungti Claude?';

  @override
  String get disconnectClaudeMessage => 'Claude nebegalės skaityti jūsų Omi prisiminimų, pokalbių ar užduočių.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Jei Claude paprašys OAuth kliento ID, įveskite $clientId, o kliento paslaptį palikite tuščią.';
  }

  @override
  String get connectAiPromptGearHint => 'Nustatymuose bet kada prijunkite ChatGPT, Claude ar savo agentus.';

  @override
  String get recapNotifyTitle => 'Jūsų dienos apžvalga paruošta';

  @override
  String get recapNotifyBody =>
      'Omi apibendrina jūsų dieną: svarbiausi įvykiai, sprendimai ir užduotys. Įjunkite pranešimus, kad kiekvieną suvestinę gautumėte iškart, kai ji paruošta.';

  @override
  String get recapNotifyAllow => 'Įjungti pranešimus';

  @override
  String get livePreviewLiveTextReason => 'Stebėkite, kaip jūsų žodžiai pasirodo kalbant.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Jei pradėsite šiandien, pirmas mokėjimas apie $date';
  }

  @override
  String get storageDeleteFromPhone => 'Ištrinti iš šio telefono';

  @override
  String get storageDeleteFromOmi => 'Ištrinti iš savo Omi';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Ištrinti $duration iš šio telefono?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Ištrinti $duration iš savo Omi?';
  }

  @override
  String get pairingYourDevices => 'Jūsų įrenginiai';

  @override
  String get pairingYourDevicesHint => 'Palieskite įrenginį, kurį norite prijungti.';

  @override
  String get pairingDeviceNearby => 'Netoliese';

  @override
  String get pairingDeviceNotNearby => 'Ne netoliese';

  @override
  String get pairingDeviceChecking => 'Tikrinama…';

  @override
  String get pairingDeviceCurrent => 'Dabartinis įrenginys';

  @override
  String get pairingDeviceCouldNotConnect => 'Nepavyko prisijungti';

  @override
  String get pairingDeviceOptions => 'Įrenginio parinktys';

  @override
  String get pairingRemoveDevice => 'Pašalinti iš Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Nepavyko pašalinti šio įrenginio. Bandykite dar kartą arba pašalinkite jį skiltyje Nustatymai > Omi > Priedai.';

  @override
  String get pairingPairNewDevice => 'Susieti naują įrenginį';

  @override
  String get pairingNewDeviceHint =>
      'Jau prisijungėte anksčiau? Pasirinkite jį aukščiau. Naujam įrenginiui įjunkite jį ir laikykite šalia telefono.';

  @override
  String get voiceSetupTitle => 'Išmokykite Omi atpažinti balsus';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total atlikta';
  }

  @override
  String get voiceSetupReadyTitle => 'Balso atpažinimas įjungtas';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Omi atpažįsta balsus: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Jūsų balsas';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi pažįsta jūsų balsą';

  @override
  String get voiceSetupOwnVoiceTodo => 'Kad Omi niekada nesupainiotų jūsų su kitu žmogumi';

  @override
  String get voiceSetupCloudAudio => 'Garso įrašai debesyje';

  @override
  String get voiceSetupCloudAudioDone => 'Įrašai išsaugomi, kad Omi galėtų iš jų mokytis';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi mokosi kiekvieno balso iš išsaugotų įrašų';

  @override
  String get voiceSetupRemember => 'Įsiminti įvardytų žmonių balsus';

  @override
  String get voiceSetupRememberDone => 'Omi išsaugo trumpą kiekvieno jūsų įvardyto žmogaus balso pavyzdį';

  @override
  String get voiceSetupRememberTodo => 'Įvardijus žmogų, Omi išsaugo trumpą jo balso pavyzdį';

  @override
  String get voiceSetupTurnOn => 'Įjungti';

  @override
  String get voiceSetupTeach => 'Išmokyti Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Įjunkite, kad kitą kartą Omi atpažintų $name.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Garso įrašai debesyje išjungti';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi mokosi balsų iš išsaugotų įrašų. Įjunkite garso įrašus debesyje, kad Omi galėtų atpažinti $name.';
  }

  @override
  String get voiceNotSaved => 'Balsas neišsaugotas';

  @override
  String get personVoiceSection => 'Balsas';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi atpažįsta $name balsą';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi mokosi $name balso…';
  }

  @override
  String get personVoiceNoSample => 'Balso pavyzdžio dar nėra';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Pažymėkite $name pokalbyje ir Omi išsaugos trumpą jo balso pavyzdį.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Dar apie $seconds s aiškios $name kalbos turėtų pakakti.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi reikia ir $name balso pavyzdžio. Pirmiausia užbaikite balso sąranką skiltyje „Žmonės“.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi reikia ir $name balso pavyzdžio. Pažymėkite šį žmogų pokalbyje.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Nepavyko ištrinti visų: $deleted/$total ištrinta. Bandykite dar kartą, kad ištrintumėte likusius.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi šiuo metu įrašo pokalbį. Užbaikite jį: Omi išsaugos kaip įprastai, tada klausysis jūsų balso.';

  @override
  String get voiceProfileEndAndTeach => 'Baigti pokalbį ir mokyti';

  @override
  String get voiceProfileOmiPaused => 'Jūsų Omi pristabdytas. Tęskite įrašymą, kad išmokytumėte Omi savo balso.';

  @override
  String get voiceProfileCouldNotResume => 'Nepavyko tęsti įrašymo. Bandykite dar kartą.';

  @override
  String get voiceProfileCouldNotEnd => 'Nepavyko užbaigti pokalbio. Bandykite dar kartą.';

  @override
  String get voiceSetupReadyEmpty => 'Pokalbyje nurodykite žmogaus vardą, ir Omi išmoks atpažinti to žmogaus balsą';

  @override
  String get storageOnThisPhone => 'Šiame telefone';

  @override
  String get storageOnYourOmi => 'Jūsų Omi įrenginyje';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'Šiame telefone $phone · Jūsų Omi įrenginyje $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Ištrinti $duration garso?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration telefone';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi paliko tai jūsų telefone. Kol telefonas įkraunamas, jis tai transkribuoja nemokamai.';

  @override
  String get phoneKeptAudioTranscribing => 'Šiame telefone vyksta transkribavimas…';

  @override
  String get phoneKeptAudioSettingUp => 'Ruošiama transkribavimo telefone funkcija';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Prisijunkite prie „Wi-Fi“, kad nustatytumėte transkribavimą telefone';

  @override
  String get phoneKeptAudioUnsupported =>
      'Šis telefonas negali transkribuoti įrenginyje. Norėdami transkribuoti debesyje, atnaujinkite iki Omi Pro.';

  @override
  String get processOnPhoneNow => 'Transkribuoti šiame telefone';

  @override
  String get useThisMonthsMinutes => 'Naudoti šio mėnesio minutes';

  @override
  String get phoneKeptUploadStarted => 'Įkeliama naudojant šio mėnesio minutes';

  @override
  String cloudHeldAudioTitle(String duration) {
    return 'Laukia $duration';
  }

  @override
  String get heldAudioWaitingTitle => 'Laukiama apdorojimo';

  @override
  String get heldAudioWaitingStatus => 'Laukiama apdorojimo';

  @override
  String get heldAudioKeptNotice => 'Išsaugota jūsų telefone. Mūsų serveriai jį saugo 60 dienų.';

  @override
  String get heldAudioUpgradeToProcess => 'Atnaujinkite, kad apdorotumėte dabar';

  @override
  String get cloudHeldAudioBody => 'Apdorojant dabar naudojamos šio mėnesio minutės, pradedant nuo naujausių įrašų.';

  @override
  String get cloudHeldAudioProcessing => 'Apdorojama';

  @override
  String heldProcessStarted(String duration) {
    return 'Apdorojama $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Apdorojama $processed. $left netilpo į šio mėnesio minutes.';
  }

  @override
  String get heldProcessNoMinutes => 'Šį mėnesį minučių nebeliko';

  @override
  String get heldProcessNothingWaiting => 'Nėra laukiančių įrašų, kuriuos būtų galima apdoroti';

  @override
  String get onDeviceChargingOnly => 'Atsisiųsti tik kraunant';

  @override
  String get onDeviceModelChoice => 'Modelis';

  @override
  String get onDeviceModelChoiceBody =>
      'Kiekvienas modelis palaiko skirtingas kalbas. Atsisiunčiamas tik jūsų naudojamas modelis.';

  @override
  String get onDeviceModelAuto => 'Automatinis';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Automatinis ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Parenka modelį pagal transkripcijos kalbą. Naudojate $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 Europos kalbos, įskaitant anglų, ispanų, prancūzų, vokiečių, italų, portugalų, lenkų, olandų, rusų ir ukrainiečių.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Kinų, kantoniečių, japonų, korėjiečių ir anglų kalbos.';

  @override
  String get onDeviceModelWhisperSmallBody => 'Beveik 100 kalbų. Naudokite šį modelį, jei kiti nepalaiko jūsų kalbos.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Beveik 100 kalbų. Mažesnis ir greitesnis, bet ne toks tikslus.';

  @override
  String get onDeviceModelLowMemory =>
      'Šiame telefone yra mažiau nei 6 GB atminties, todėl vietoj didesnių modelių naudojamas Whisper base.';

  @override
  String get onDeviceModelSwitchTitle => 'Perjungti kalbos modelį?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Dabartinis modelis bus ištrintas iš šio telefono, o $model ($size) bus atsisiųstas.';
  }

  @override
  String get onDeviceModelSwitch => 'Perjungti';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Norėdami atnaujinti, padėkite Omi ant įkroviklio. Baterijos rodmenys gali būti neaktualūs.';

  @override
  String get pairingDeviceStillConnecting => 'Vis jungiamasi · laikykite jį šalia telefono';

  @override
  String get pairingDeviceTapToRetry => 'Palieskite, kad bandytumėte dar kartą';

  @override
  String get pairingStopConnecting => 'Stabdyti jungimąsi';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Nėra netoliese ($count)';
  }

  @override
  String get recapRecordedTitle => 'Įrašyta';

  @override
  String get recapRecordedExplainer => 'Šios santraukos pokalbiuose įrašyta kalba.';

  @override
  String get recapScreenTimeTitle => 'Ekrano laikas';

  @override
  String get recapScreenTimeExplainer => 'Iš „Omi for Mac“. Pertraukos, ilgesnės nei 5 minutės, neįskaičiuojamos.';

  @override
  String get recapNoMemories => 'Šioje santraukoje naujų prisiminimų nėra.';

  @override
  String get recapNoTasks => 'Šioje santraukoje naujų užduočių nėra.';

  @override
  String get newOwnerOfferTitle => 'Prieš išeidami';

  @override
  String get newOwnerOfferSubtitle => 'Gaukite pirmuosius Omi Pro metus už vienkartinę kainą naujiems savininkams.';

  @override
  String get newOwnerOfferPeriod => 'už pirmuosius metus';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Vėliau $regular/metus. Atšaukite bet kada.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Pasiūlymas baigiasi $date';
  }

  @override
  String get newOwnerOfferCta => 'Pasinaudoti pasiūlymu';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Šiandien nuskaičiuojama $price. Atnaujinama už $regular/metus, nebent atšauksite skiltyje „Nustatymai > Planas ir naudojimas“.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Pirmieji Pro metai už $price iki $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Paskutinė naujo savininko kainos diena';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Pirmųjų Pro metų kaina $price galioja iki $date';
  }

  @override
  String get connectAgentAdd => 'Pridėti agentą';

  @override
  String get connectAgentAddTitle => 'Pridėti agentą';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, mano asistentas…';

  @override
  String get connectAgentAddNameEmpty => 'Įveskite agento pavadinimą.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Naudokite ne daugiau kaip $max ženklų.';
  }

  @override
  String get connectAgentAddNameReserved => 'Naudokite pavadinimą be „(Omi app)“.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Agentas, vardu $name, jau susietas. Vietoj to atverkite jį iš sąrašo.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Raktas nukopijuotas. Įklijuokite jį tik į agento slaptos informacijos saugyklą, tada išvalykite mainų sritį.';

  @override
  String get connectAgentCopyKeyQuestion => 'Kopijuoti patį raktą?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Šį raktą turintis bet kas gali skaityti jūsų Omi prisiminimus ir pokalbius, kol jį atšauksite. Įklijuokite jį tik į $name slaptos informacijos saugyklą, niekada – į pokalbį.';
  }

  @override
  String get connectAgentCopyKey => 'Kopijuoti raktą';

  @override
  String get connectAgentKeyWhat => 'Raktas';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Atjungti $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Įklijuokite užklausą į Muse';

  @override
  String get connectMuseStepClientId => 'Įveskite Omi kliento ID';

  @override
  String get connectMuseStepApprove => 'Atverkite nuorodą ir prisijunkite prie Omi';

  @override
  String get connectMuseCopyClientId => 'Kopijuoti kliento ID';

  @override
  String get connectMuseClientIdWhat => 'Kliento ID';

  @override
  String get homeAgentCardTitle => 'Prijunkite prie Omi DI įrankius, kuriuos jau naudojate';

  @override
  String get onboardingAiToolsTitle => 'Kurią DI naudojate?';

  @override
  String get onboardingAiToolsOther => 'Kita';

  @override
  String get moreAgents => 'Daugiau agentų';

  @override
  String get moreApps => 'Daugiau programėlių';

  @override
  String get connectAgentAgents => 'Agentai';

  @override
  String get connectAgentWaitingToConnect => 'Laukiama prisijungimo';

  @override
  String get connectAgentLinkOnce => 'Nuoroda veikia tik vieną kartą ir galioja 1 valandą.';

  @override
  String get connectAgentNewLinkShort => 'Nauja nuoroda';

  @override
  String get onboardingAiToolsNone => 'Nenaudoju DI įrankių';

  @override
  String get onboardingAiToolsPick => 'Pasirinkite vieną, kad prijungtumėte jį prie Omi.';

  @override
  String get deviceLinkNotConnected => 'Neprisijungęs';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Neprisijungęs nuo $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device nėra netoliese';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Padėkite arčiau arba patikrinkite, ar jis įkrautas';

  @override
  String get yourDaysTitle => 'Jūsų dienos';

  @override
  String get yourDaysPreviousWeek => 'Ankstesnė savaitė';

  @override
  String get yourDaysNextWeek => 'Kita savaitė';

  @override
  String get yourDaysPreviousMonth => 'Ankstesnis mėnuo';

  @override
  String get yourDaysNextMonth => 'Kitas mėnuo';

  @override
  String get yourDaysLoadFailed => 'Nepavyko įkelti jūsų dienų';

  @override
  String get yourDaysCountsPartial => 'Kai kurie pokalbiai gali būti praleisti šiuose skaičiavimuose';

  @override
  String get yourDaysAskAboutWeek => 'Klausti apie šią savaitę';

  @override
  String get yourDaysTodaySoFar => 'Šiandien iki šiol';

  @override
  String yourDaysRecapTonight(String time) {
    return 'santrauka šį vakarą $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Dar nėra santraukos';

  @override
  String get yourDaysWriteRecap => 'Rašyti santrauką';

  @override
  String get yourDaysWriting => 'Rašoma…';

  @override
  String get yourDaysNothingRecorded => 'Nieko neįrašyta';

  @override
  String get yourDaysLight => 'Mažai';

  @override
  String get yourDaysBusy => 'Daug';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count dienos',
      one: '1 diena',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Apibendrinti šias dienas';

  @override
  String get yourDaysAsk => 'Klausti apie jas';

  @override
  String get yourDaysSeeConversations => 'Žiūrėti pokalbius';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Apibendrink mano dienas ($range): kas nutiko, ką nusprendžiau ir kas dar nebaigta.';
  }

  @override
  String get activityLogTitle => 'Veiklos žurnalas';

  @override
  String get activityLogChangesTitle => 'Omi atlikti pakeitimai';

  @override
  String get activityLogHistoryTitle => 'Apdorojimo istorija';

  @override
  String get activityLogHistoryEmpty => 'Nėra ką rodyti';

  @override
  String get activityLogAllChanges => 'Visi pakeitimai';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Sutvarkyta $count žmonių',
      one: 'Sutvarkyta 1 žmogus',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Atnaujinta $count prisiminimų',
      one: 'Atnaujinta 1 prisiminimas',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Atnaujinta $count užduočių',
      one: 'Atnaujinta 1 užduotis',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ištaisyta $count rašybų',
      one: 'Ištaisyta 1 rašyba',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Atnaujinta $count pokalbių',
      one: 'Atnaujintas 1 pokalbis',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Atlikta $count pakeitimų',
      one: 'Atliktas 1 pakeitimas',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Įrašas · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream sutvarkė $count žmonių',
      one: 'Dream sutvarkė 1 žmogų',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream atliko $count pakeitimų',
      one: 'Dream atliko 1 pakeitimą',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count įrašai tik šiame telefone',
      one: '1 įrašas tik šiame telefone',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Išsiųsti iki $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Palieskite, norėdami bandyti dar kartą';

  @override
  String get phoneOnlyRecordingPaused => 'Įrašymas pristabdytas';

  @override
  String get phoneOnlySheetTitle => 'Tik šiame telefone';

  @override
  String get phoneOnlySheetBody => 'Omi gali transkribuoti iki 60 dienų senumo garso įrašus.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Liko $count dienos',
      one: 'Liko 1 diena',
      zero: 'Paskutinė diena',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Transkribuoti visus';

  @override
  String get phoneOnlyTranscribeBoth => 'Transkribuoti abu';

  @override
  String get phoneOnlyRemindLater => 'Priminti po 3 dienų';

  @override
  String get phoneOnlySaveAudio => 'Išsaugoti garsą';

  @override
  String get phoneOnlySaveAll => 'Išsaugoti viską';

  @override
  String get phoneOnlySaveFailed => 'Nepavyko išsaugoti garso.';

  @override
  String get phoneOnlyTooOld => 'Transkribavimui per senas';

  @override
  String get yourDaysAskWeekDraft => 'Apibendrink šią savaitę';

  @override
  String get yourDaysAskDaysDraft => 'Apibendrink šias dienas';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'dar +$count',
      one: 'dar +1',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Prijunkite Omi prie savo DI agentų';

  @override
  String get onboardingAiToolsMemoryTitle => 'Suteikite savo DI atmintį';

  @override
  String get onboardingAgentExample1 => 'Prija prašo „Halvorsen“ sąskaitos iki ketvirtadienio. Parengti?';

  @override
  String get onboardingAgentExample2 => 'Markus nori aptarti kainas antradienį 10 val. Siųsti kvietimą?';

  @override
  String get onboardingAgentExample3 => 'Sutarties pratęsimas priklauso nuo įvedimo pataisos, sako Dana. Atsakyti?';

  @override
  String get onboardingAgentExample4 => 'Lena sakė, kad išvyka perkelta į Ašvilį. Pakeisti viešbučio rezervaciją?';

  @override
  String get onboardingAgentExample5 => 'Junui reikia saugumo anketos prieš pokalbį su „Acme“. Pradėti pildyti?';

  @override
  String get onboardingAgentExample6 => 'Valdybai reikia klientų nubyrėjimo, o ne pajamų duomenų. Perkurti suvestinę?';

  @override
  String get onboardingAgentExample7 => 'Tomas perkėlė jūsų pokalbį į trečiadienį. Iki tol prašo plano juodraščio.';

  @override
  String get onboardingAgentExample8 => 'Kendžis iki 14 d. nori atrinkti 5 kandidatus pokalbiui. Atrinkti?';

  @override
  String get onboardingAgentExample9 => 'Žadėjote Benui po pokalbio atsakyti dėl piloto kainos. Parengti atsakymą?';

  @override
  String get onboardingAgentExample10 => 'Rozos komandai iki pirmadienio peržiūros reikia rašytinio migracijos plano.';

  @override
  String get onboardingAgentExample11 => 'Mijos gimtadienis šeštadienį. Ji minėjo mėlyną striukę. Paieškoti?';

  @override
  String get onboardingAgentExample12 => 'Močiutei birželį sukaks 90. Priminti tą savaitę jai paskambinti?';

  @override
  String get onboardingAgentExample13 => 'Jonas gimtadieniui nori raudono roboto konstruktoriaus. Paieškoti?';

  @override
  String get onboardingAgentExample14 => 'Keiko koncertuoja ketvirtadienį 18 val. Perkelti jūsų skambutį?';

  @override
  String get onboardingAgentExample15 => 'Ravio sesuo atvyksta penktadienį. Pasiūlyti vakarienės idėjų keturiems?';

  @override
  String get onboardingAgentExample16 => 'Jūsų metinės 14 d., o Maren nori plokštelių grotuvo.';

  @override
  String get onboardingAgentExample17 => 'Hana prašė jūsų duonos raugo recepto. Nusiųsti?';

  @override
  String get onboardingAgentExample18 => 'Mamai balandį sukaks 60. Pradėti planuoti kelionę į Kiotą?';

  @override
  String get onboardingAgentExample19 => 'Žadėjote Nur atsiųsti Eid šventės nuotraukas. Pasidalyti dabar?';

  @override
  String get onboardingAgentExample20 => 'Devas atskrenda penktadienį 9.40. Žadėjote jį pasiimti. Įrašyti?';

  @override
  String get onboardingAgentExample21 => 'Santechnikas atvyks antradienį tarp 8 ir 12 val. Rezervuoti rytą?';

  @override
  String get onboardingAgentExample22 => 'Mechanikas sakė, kad stabdžiai kainuos 640 \$, keisti iki kovo. Priminti?';

  @override
  String get onboardingAgentExample23 =>
      'Ponia Okafor sakė, kad išvykos anketą reikia atiduoti iki pirmadienio. Priminti?';

  @override
  String get onboardingAgentExample24 => 'Nuo vasario 1 d. nuoma padidės iki 1 850 \$. Patikrinti pranešimo datą?';

  @override
  String get onboardingAgentExample25 => 'Sakėte, kad baigėsi kiaušiniai ir avižų pienas. Įtraukti į sąrašą?';

  @override
  String get onboardingAgentExample26 => 'Jūsų pasas galioja iki gegužės. Pradėti paso keitimą?';

  @override
  String get onboardingAgentExample27 => 'Pianino pamokos ketvirtadieniais 16.15. Pakeisti Majos paėmimo laiką?';

  @override
  String get onboardingAgentExample28 => 'Veterinaras sakė, kad Biskvitą reikia skiepyti kovo 3 d. Užregistruoti?';

  @override
  String get onboardingAgentExample29 => 'Leidimų skyrius penktadienį užsidaro 16 val. Eiti ketvirtadienį?';

  @override
  String get onboardingAgentExample30 => 'Buhalteris prašo kvitų iki sausio 31 d. Sukurti aplanką?';

  @override
  String get onboardingAgentExample31 => 'Minėjote, kad norite mokytis portugalų kalbos. Skirti 10 min. per dieną?';

  @override
  String get onboardingAgentExample32 => 'Sakėte, kad 5-ojoje gatvėje geriausias rameno baras mieste. Išsaugojau.';

  @override
  String get onboardingAgentExample33 => 'Šią savaitę triskart minėjote maratoną. Parengti treniruočių planą?';

  @override
  String get onboardingAgentExample34 => 'Trise rekomendavo tą pačią knygą apie Kiotą. Įtraukiau į skaitinių sąrašą.';

  @override
  String get onboardingAgentExample35 => 'Žadėjote perskambinti tėčiui. Rezervuoti 20 min. sekmadienį?';

  @override
  String get onboardingAgentExample36 => 'Išsaugojau jūsų idėją iš kelio namo – maža biblioteka fojė.';

  @override
  String get onboardingAgentExample37 => 'Ketvirtadienį norite paklausti Majos apie darbą. Parengti užrašus?';

  @override
  String get onboardingAgentExample38 => 'Parengiau paskaitos santrauką su trimis mintimis ir jūsų klausimu. Parodyti?';

  @override
  String get onboardingAgentExample39 => 'Per vakarienę sakėte, kad į Lisaboną vykote 2019 m., ne 2018 m. Patikrinti?';

  @override
  String get onboardingAgentExample40 => 'Per pasivaikščiojimą žadėjote Jen atsiųsti receptą. Siųsti dabar?';

  @override
  String get onboardingAgentExample41 => 'Dukra triskart klausė apie Mėnulį. Parengti vaikui suprantamą atsakymą?';

  @override
  String get onboardingAgentExample42 => 'Meistrą pavadinote „tuo vyruku su furgonu“. Rasti jo numerį?';

  @override
  String get onboardingAgentExample43 =>
      'Koridoriuje sakėte „grįžkime prie biudžeto ketvirtadienį“. Įrašyti į kalendorių?';

  @override
  String get onboardingAgentExample44 => 'Šeštadienį planavote bėgti 5 km. Dar bėgsite? Priminti 6.30?';

  @override
  String get onboardingAgentExample45 => 'Anai sakėte, kad kelionės į Berlyną nebus. Atšaukti viešbučio rezervaciją?';

  @override
  String get onboardingAgentExample46 => 'Tailando restoranas užsidaro 22 val. Dabar 21.40. Paskambinti iš anksto?';

  @override
  String get onboardingAgentExample47 => 'Sakėte, kad bazilikas vysta. Priminti palaistyti?';

  @override
  String get homeListeningHintMessage =>
      'Kalbėkite kaip įprastai. Santrauka pasirodys praėjus kelioms minutėms po pabaigos.';

  @override
  String get homeSampleConversationTitle => 'Jūsų pirmoji diena su Omi';

  @override
  String get homeSampleConversationLabel => 'Pavyzdys';

  @override
  String get homeSampleConversationSummary =>
      'Odontologijos klinika turi perkelti jūsų ketvirtadienio dantų valymą. Pasiūlė penktadienį 10 val. ir palaikys laiką, jei paskambinsite iki trečiadienio.';

  @override
  String get homeSampleConversationTask =>
      'Iki trečiadienio paskambinti į odontologijos kliniką ir patvirtinti penktadienį 10 val.';

  @override
  String get homeSampleConversationLine1 =>
      'Laba diena, skambiname iš odontologijos klinikos. Turime perkelti jūsų ketvirtadienio dantų valymą.';

  @override
  String get homeSampleConversationLine2 => 'Penktadienis galėtų tikti. Pasitikrinsiu ir perskambinsiu.';

  @override
  String get homeSampleConversationLine3 =>
      'Gerai. Penktadienį 10 val. laisva. Paskambinkite iki trečiadienio ir palaikysime.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Ruošiama $doneString iš $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Išsaugota: $savedString iš $totalString failų. Nepavyko perskaityti: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Nepakanka laisvos vietos. Šiam garsui išsaugoti reikia apie $gigabytesString GB.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Įrašai, kurių nepavyksta susieti su jūsų paskyra: $count',
      one: 'Įrašo nepavyksta susieti su jūsų paskyra',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Jie gali būti iš kitos paskyros, naudotos šiame telefone.',
      one: 'Jis gali būti iš kitos paskyros, naudotos šiame telefone.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Atsisiųsti viską';

  @override
  String get captureCheckSttKey => 'Patikrinkite API raktą';

  @override
  String get captureSttAudioRefused => 'Dalis įrašo netranskribuota';

  @override
  String get capturePhoneWarm => 'Telefonas įkaitęs, pristabdoma';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Gaukite dar $days dienų nemokamai. Jūsų bandomasis laikotarpis dabar tęsiasi iki $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Gauti dar $days dienų nemokamai';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Atlikta. Jūsų nemokamas bandomasis laikotarpis dabar tęsiasi iki $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/mėn. pirmaisiais metais';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/mėn. kitais metais';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Mokama kartą per metus: $amount $date, vėliau $renewal per metus. Šiandien nieko nenuskaičiuojama.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Jūsų planas keičiamas į metinį. Mokama kartą per metus: $amount $date, vėliau $renewal per metus. Šiandien nieko nenuskaičiuojama.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Likti už $price/mėn.';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Atlikta. $amount bus nuskaičiuota $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount bus nuskaičiuota $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Tai $price/mėn. metus, vėliau $renewal per metus. Šiandien nieko nenuskaičiuojama.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Jūsų planas keičiamas į metinį. Tai $price/mėn. metus, vėliau $renewal per metus. Šiandien nieko nenuskaičiuojama.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Palikti mano planą';

  @override
  String get cancelTrialTitle30 => 'Gaukite 30 dienų nemokamai';

  @override
  String get cancelTrialTitle45 => 'Gaukite dar 15 dienų nemokamai';

  @override
  String get cancelTrialSub30 => 'Savaitė prabėga greitai. Visas mėnuo – mūsų dovana.';

  @override
  String get cancelTrialSub45 => 'Dar nesate tikri? Neskubėkite, tai mūsų dovana.';

  @override
  String get cancelTrialBadge => 'Vienkartinis pasiūlymas';

  @override
  String get cancelTrialWas7 => '7 dienos';

  @override
  String get cancelTrialWas30 => '30 dienų';

  @override
  String get cancelTrialFree30 => '30 dienų\nnemokamai';

  @override
  String get cancelTrialFree45 => '45 dienos\nnemokamai';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => 'Šiandien \$0';

  @override
  String get cancelTrialTodayBody => 'Visos Pro funkcijos lieka atrakintos.';

  @override
  String get cancelTrialReminder => 'Jokių netikėtumų';

  @override
  String get cancelTrialReminderBody => 'Priminsime likus 3 dienoms iki pabaigos.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Nemokamai iki $date, vėliau $price per metus. Iki tol galite bet kada atšaukti.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Nemokamai iki $date, vėliau $price per mėnesį. Iki tol galite bet kada atšaukti.';
  }

  @override
  String get cancelTrialAccept30 => 'Gauti 30 nemokamų dienų';

  @override
  String get cancelTrialAccept45 => 'Gauti dar 15 nemokamų dienų';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Kitas mėnuo už $price';
  }

  @override
  String get cancelPaidTitleYear => 'Padengsime pusę kitų metų kainos';

  @override
  String get cancelPaidSubtitle => 'Likite su „Omi Pro“ ir išsaugokite visus turimus privalumus.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Gauti mėnesį už $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Gauti 6 mėnesius nemokamai';

  @override
  String get cancelPaidFreeYear => '6 mėnesiai\nnemokamai';

  @override
  String get cancelPaidUnitYear => 'kitais prenumeratos metais';

  @override
  String get cancelPaidUnitMonth => 'už visą „Omi Pro“ mėnesį';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Prenumerata apmokėta iki $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Jūsų mėnuo už $price prasidės $date.';
  }

  @override
  String get cancelPaidFact => 'Viskas lieka prieinama';

  @override
  String get cancelPaidFactBody => 'Išsaugokite visas „Omi Pro“ funkcijas.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price mokėsite $date, vėliau $renewal per mėnesį nuo $renewalDate. Galite bet kada atšaukti.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price už metus mokėsite $date, vėliau $renewal per metus nuo $renewalDate. Galite bet kada atšaukti.';
  }

  @override
  String get deviceCalendarTitle => 'Įrenginio kalendorius';

  @override
  String get deviceCalendarConnectBody =>
      'Sinchronizuokite šio įrenginio kalendorius susitikimų užrašams ir pokalbiams.';

  @override
  String get deviceCalendarAccessOff => 'Prieiga prie kalendoriaus išjungta. Įjunkite ją Nustatymuose.';

  @override
  String get deviceCalendarNoCalendars => 'Šiame įrenginyje nėra kalendorių.';

  @override
  String get deviceCalendarOnThisDevice => 'Šiame įrenginyje';

  @override
  String get deviceCalendarSynced => 'Kalendorius sinchronizuotas';

  @override
  String get paywallTrialMonthlyNoTrial => 'Be nemokamo bandomojo laikotarpio';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, nuskaitoma šiandien';
  }

  @override
  String get paywallPlanHeadline => 'Štai ką gaunate su Omi Pro.';

  @override
  String get syncWaitingAutoRetry => 'Jūsų garsas išsaugotas šiame telefone. Omi toliau bandys jį įkelti automatiškai.';

  @override
  String get syncBackupChecking => 'Omi tikrina, ar serveris gavo visus tiesiogiai įrašytus garso įrašus.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Tai ištrins visus $count šio įrašo garso failus.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration šiame telefone be patvirtintos transkripcijos';
  }

  @override
  String get syncReviewRecordings => 'Peržiūrėti įrašus';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Siųsti $duration įrašus iš šio telefono į Omi transkribavimui? Tai naudoja debesies minutes.';
  }

  @override
  String get syncSendToCloud => 'Siųsti į debesį';

  @override
  String get syncKeepOnPhone => 'Palikti telefone';

  @override
  String get syncPhoneReviewFailed =>
      'Šie įrašai šiuo metu neprieinami transkribavimui debesyje. Bandykite dar kartą vėliau.';

  @override
  String get checkingRecording => 'Tikrinamas įrašas…';

  @override
  String get noFailedRecordings => 'Nėra nepavykusių įrašų';

  @override
  String get reprocessShort => 'Perdoroti';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count šaltiniai',
      one: '1 šaltinis',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Projektai';

  @override
  String get taskProjectUnknown => 'Projektas neprieinamas';

  @override
  String get taskProjectNew => 'Naujas projektas';

  @override
  String get taskProjectRename => 'Pervadinti projektą';

  @override
  String get taskProjectArchive => 'Archyvuoti projektą';

  @override
  String get taskProjectRestore => 'Atkurti projektą';

  @override
  String get taskProjectAnchor => 'Pasirinkite nepriskirtą užduotį, kad pradėtumėte šį projektą.';

  @override
  String get taskProjectName => 'Projekto pavadinimas';

  @override
  String get taskProjectMove => 'Perkelti į projektą';

  @override
  String get taskProjectError => 'Nepavyko atnaujinti projekto. Bandykite dar kartą.';

  @override
  String get taskProjectLoadError => 'Nepavyko įkelti projektų.';

  @override
  String get taskProjectPartial =>
      'Kai kurių užduočių nepavyko perkelti. Patikrinkite, ar projektas ir užduotys turi tą patį tikslą.';

  @override
  String get taskProjectArchived => 'Archyvuotas';

  @override
  String get taskProjectMismatch => 'Pasirinkite atvirą projektą su tokiu pačiu tikslu.';

  @override
  String taskProjectAuto(String name) {
    return 'Pridėta prie $name';
  }

  @override
  String get taskProjectCreateFailed =>
      'Nepavyko sukurti naujo projekto. Gali būti, kad ši užduotis jau turi projektą.';

  @override
  String get projectCreateAction => 'Sukurti projektą';

  @override
  String get projectFirstTask => 'Pirmoji užduotis';

  @override
  String get projectChooseTask => 'Pasirinkti esamą užduotį';

  @override
  String get projectNoProjects => 'Kol kas nėra projektų';

  @override
  String get projectEmptyHint => 'Susijusias užduotis grupuokite projekte, kad jos būtų kartu.';

  @override
  String get projectAlreadyExists => 'Projektas tokiu pavadinimu jau yra.';

  @override
  String get projectArchivedHint => 'Prieš pridėdami užduočių, atkurkite šį projektą.';

  @override
  String get projectSavedTaskRetry => 'Užduotis išsaugota. Bandykite dar kartą, kad užbaigtumėte projekto kūrimą.';

  @override
  String get projectUseTask => 'Naudoti šią užduotį';

  @override
  String get projectChooseTitle => 'Pasirinkti užduotį';

  @override
  String get projectCreatedFeedback => 'Projektas sukurtas';

  @override
  String get taskProjectPickerTitle => 'Projektas';

  @override
  String get syncDetailsWaitingToUpload => 'Laukia įkėlimo';

  @override
  String get syncDetailsOnDeviceOnly => 'Tik įrenginyje';

  @override
  String get dreamReportExplainer =>
      'Dream tvarko jūsų paskyrą fone. Jis ištaiso rašybos klaidas ir klaidingai išgirstus vardus jūsų pokalbiuose, sujungia dubliuotus įrašus ir tai, apie ką kalbate, paverčia prisiminimais ir siūlomomis užduotimis.';

  @override
  String get dreamReportPassExplainer =>
      'Kiekvienas vykdymas yra vienas etapas: viena patikra, kas paskyroje pasikeitė nuo paskutiniojo. Bet kokį Dream atliktą pakeitimą galite atšaukti skiltyje „Naujausi pakeitimai“.';

  @override
  String get googleTasksDueDateOnly =>
      'Jūsų užduotys sinchronizuojamos su jūsų Google Tasks paskyra. Google Tasks išlaiko termino datą, bet ne laiką, todėl patys Omi priminimai vis tiek perspės jus nustatytu laiku.';

  @override
  String get phoneRecordingsPickerTitle => 'Įrenginio įrašai';

  @override
  String get phoneRecordingsPickerHint =>
      'Pasirinkite įrašus, kuriuos transkribuoti debesyje. Nieko nesiunčiama, kol nepatvirtinsite.';

  @override
  String get phoneRecordingsSearch => 'Ieškoti pagal dieną ar laiką';

  @override
  String get phoneRecordingFromOmi => 'Iš Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pasirinkta $count įrašų',
      one: 'Pasirinktas 1 įrašas',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Siųsti $duration į debesį';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Siųsti $count įrašus į debesį?',
      one: 'Siųsti 1 įrašą į debesį?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Išsaugotų pokalbių atsarginės kopijos';

  @override
  String get storageSavedBackupsSubtitle =>
      'Jūsų pokalbiai jau išsaugoti. Ištrynus šias telefono kopijas atlaisvinsite vietos, tačiau trumpų pertraukėlių, kurių praleido įrenginio transkribavimas, atkurti nebus galima.';

  @override
  String get storageDeleteBackups => 'Ištrinti šio telefono atsarginę kopiją';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Ištrinti $duration pokalbių atsarginių kopijų?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Išsaugoti pokalbiai išliks. Trumpų pertraukėlių, kurių praleido įrenginio transkribavimas, vėliau iš šių kopijų atkurti nebus galima. Sinchronizavimas pristabdomas, kol jos ištrinamos.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Taip pat ištrins $duration išsaugotų pokalbių atsarginių kopijų. Trumpų pertraukėlių, kurių praleido įrenginio transkribavimas, vėliau atkurti nebus galima.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Ryšio istorija nepasiekiama';

  @override
  String get beeAudioKeyTitle => 'Bee garso raktas';

  @override
  String get beeAudioKeyIntro =>
      'Bee programinė įranga 0.6.1 ir naujesnė šifruoja garsą. Omi jį iššifruoja šiame telefone naudodama jūsų apyrankės raktą. Apyrankė, kuri jau turi raktą, naujo nepriims, todėl Omi reikia rakto, kurį ji jau naudoja. Gaukite jį prisijungę prie Bee arba įklijuokite, jei jį turite. Raktą reikia gauti tik kartą, vėliau jis naudojamas pakartotinai.';

  @override
  String get beeAudioKeyStoredNone => 'Šiai apyrankei raktas neišsaugotas';

  @override
  String get beeAudioKeyStoredToken => 'Išsaugota: visas Bee rakto prieigos raktas';

  @override
  String get beeAudioKeyStoredBareKey => 'Išsaugota: 16 baitų garso raktas';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Paskutinis prisijungimas: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Gauti raktą prisijungus prie Bee';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi siunčia tokias pačias užklausas kaip Bee programėlė. Įklijuokite seanso prieigos raktą (x-bee-token antraštę iš Bee programėlės užklausos) ir atkūrimo frazę arba tos pačios užklausos x-bee-proof ir x-bee-secret reikšmes. Jos siunčiamos tik į Bee serverius ir neišsaugomos. Išsaugomas tik gautas raktas, saugioje šio telefono saugykloje.';

  @override
  String get beeAudioKeyConnectFirst => 'Pirmiausia prijunkite apyrankę, kad Omi galėtų nuskaityti jos įrenginio ID.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Seanso prieigos raktas (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Atkūrimo frazė';

  @override
  String get beeAudioKeyOrProofSecret => 'Arba vietoj atkūrimo frazės:';

  @override
  String get beeAudioKeyProofLabel => 'Įrodymas (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Paslaptis (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Gauti raktą';

  @override
  String get beeAudioKeyFetching => 'Gaunama...';

  @override
  String get beeAudioKeyPasteTitle => 'Įklijuokite turimą raktą';

  @override
  String get beeAudioKeyPasteBody =>
      'Įklijuokite 16 baitų garso raktą arba visą 108 baitų Bee rakto prieigos raktą hex arba base64 formatu. Tinka ir visas rakto diegimo kadras, pradinis 18 C0 pašalinamas automatiškai.';

  @override
  String get beeAudioKeyPasteLabel => 'Raktas arba rakto prieigos raktas';

  @override
  String get beeAudioKeyInvalid =>
      'Tikėtasi 16 baitų rakto arba 108 baitų Bee rakto prieigos rakto hex arba base64 formatu.';

  @override
  String get beeAudioKeyWrongBracelet => 'Šis rakto prieigos raktas išduotas kitai apyrankei.';

  @override
  String get beeAudioKeySave => 'Išsaugoti raktą';

  @override
  String get beeAudioKeyReplace => 'Pakeisti raktą';

  @override
  String get beeAudioKeyCopy => 'Kopijuoti raktą';

  @override
  String get beeAudioKeyRemove => 'Pašalinti raktą';

  @override
  String get beeAudioKeyRemoveTitle => 'Pašalinti Bee garso raktą?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi negalės iššifruoti šios apyrankės garso, kol vėl nepridėsite rakto. Apyrankėje esantis raktas nesikeičia. Jei norite raktą pasilikti, pirmiausia jį nukopijuokite.';

  @override
  String get beeAudioKeySaved => 'Raktas išsaugotas. Norėdami jį naudoti, atjunkite apyrankę ir vėl ją prijunkite.';

  @override
  String get beeAudioKeyCopied => 'Raktas nukopijuotas. Laikykite jį privačioje vietoje.';

  @override
  String get beeAudioKeySaveFailed => 'Nepavyko išsaugoti rakto.';

  @override
  String get beeAudioKeyFetchFailed => 'Nepavyko gauti rakto. Bandykite dar kartą.';

  @override
  String get beeFetchSessionRejected =>
      'Bee nepriėmė seanso prieigos rakto. Nukopijuokite naują ir bandykite dar kartą.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee negrąžino atkūrimo rakto šiai paskyrai.';

  @override
  String get beeFetchWrongPassphrase => 'Atkūrimo frazė nesutapo. Patikrinkite žodžius ir bandykite dar kartą.';

  @override
  String get beeFetchCredentialsRejected => 'Bee nepriėmė įrodymo ir paslapties.';

  @override
  String get beeFetchUnreadableResponse => 'Bee atsakyme nebuvo šios apyrankės rakto prieigos rakto.';

  @override
  String get beeFetchNetwork => 'Nepavyko pasiekti Bee serverių. Patikrinkite ryšį ir bandykite dar kartą.';

  @override
  String get beeFetchServerError => 'Bee serveris grąžino klaidą. Bandykite vėliau.';

  @override
  String get beeEncryptionReady => 'Šifruotas garsas veikia.';

  @override
  String get beeEncryptionAwaitingAudio => 'Raktas nustatytas. Laukiama garso iš apyrankės, kad jis būtų patvirtintas.';

  @override
  String get beeEncryptionOpus => 'Apyrankė siunčia Opus garsą, kurio Omi iš Bee dar nedekoduoja.';

  @override
  String get beeEncryptionNoSecureIds => 'Apyrankė neatsakė į saugaus ID užklausą.';

  @override
  String get beeEncryptionSealedNoKey =>
      'Apyrankė jau turi raktą. Gaukite arba įklijuokite jį čia, tada prisijunkite iš naujo.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Apyrankė dar neturi rakto, jai reikia viso 108 baitų Bee rakto prieigos rakto. Gaukite jį prisijungę prie Bee.';

  @override
  String get beeEncryptionInstallNoReply => 'Apyrankė neatsakė į rakto diegimą.';

  @override
  String get beeEncryptionInstallRejected => 'Apyrankė atmetė rakto prieigos raktą.';

  @override
  String get beeEncryptionNoSessionNonce => 'Apyrankė neatsiuntė seanso nonce.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Garsas gaunamas, bet neiššifruojamas. Išsaugotas raktas tikriausiai ne šios apyrankės.';

  @override
  String get beeEncryptionSetupFailed =>
      'Nepavyko nustatyti šifruoto garso. Prisijunkite iš naujo ir bandykite dar kartą.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Jūsų $name veikia su programine įranga v$version, kuri šifruoja garsą.\n\nOmi gali jį iškoduoti, kai turės apyrankės garso raktą: atidarykite Įrenginio nustatymai, bakstelėkite Bee garso raktas, gaukite raktą prisijungę prie Bee arba įklijuokite turimą raktą, tada prisijunkite iš naujo.\n\nKol raktas nepridėtas, garso įrašymas su šia programine įranga neveiks.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Kopijuoti raktą?';

  @override
  String get beeAudioKeyCopyBody =>
      'Bet kas, turintis šį raktą, gali iššifruoti jūsų apyrankės garsą, o kitos programos gali skaityti iškarpinę. Iškart įklijuokite jį į privačią vietą. Omi išvalo iškarpinę po 1 minutės.';

  @override
  String get restoreNoPlanHint =>
      'Aktyvaus plano nerasta. Ar jūsų pirkimas apima Pro? Nuorodą ar kodą rasite užsakymo el. laiške.';

  @override
  String get restoreEnterCode => 'Įvesti kodą';

  @override
  String get shopifyClaimUsed => 'Šis pasiūlymas jau panaudotas.';

  @override
  String get shopifyClaimHasPlan => 'Jūs jau turite aktyvų planą.';

  @override
  String get shopifyClaimRevoked => 'Šis pasiūlymas nebeprieinamas.';

  @override
  String get shopifyClaimInvalid => 'Ši nuoroda negalioja. Originalią nuorodą rasite užsakymo el. laiške.';

  @override
  String get shopifyClaimFailed => 'Nepavyko panaudoti Omi Pro. Bandykite dar kartą.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro aktyvus iki $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Radome jūsų Omi Pro';

  @override
  String get playRestoreUnavailableTitle => 'Atkūrimas nebuvo baigtas';

  @override
  String get summaryReadingTranscript => 'Skaitoma transkripciją…';

  @override
  String get summaryGeneratingTitle => 'Generuojamas pavadinimas…';

  @override
  String get summarySafeToLeave => 'Veikia fone · galima saugiai išeiti';

  @override
  String get summaryStageTranscriptReady => 'Transkripcija paruošta';

  @override
  String get summaryStageTitleAndActionItems => 'Pavadinimas ir užduotys';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Jūsų nemokamas planas transkribuoja jūsų telefone. Norėdami transkribuoti debesyje, atnaujinkite planą.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Kiekvienas paspaudimas vieną įrašą paverčia transkripcija be santraukos, naudojant šio mėnesio minutes.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Šis audio priklauso išsaugotiems pokalbiams, todėl telefonas negali jo transkribuoti. Norėdami transkribuoti debesyje, atnaujinkite iki Omi Pro.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Kol telefonas įkraunamas, jis nemokamai transkribuoja $freeAmount. Likusi $linkedAmount dalis priklauso išsaugotiems pokalbiams ir reikalauja Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Tęsti šiame telefone';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Debesinė transkripcija baigiasi $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Debesinė transkripcija iki $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Su Omi Pro išsaugokite akimirksnines debesines transkripcijas. Priešingu atveju Omi pereina prie neribotos nemokamos transkripcijos įrenginyje — automatiškai naktį, kol telefonas įkraunamas, arba bet kada pareikalavus (naudoja bateriją).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Šis telefonas negali transkribuoti įrenginyje. Norėdami ir toliau transkribuoti po $date, atnaujinkite iki Omi Pro.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Kodėl šis telefonas negali transkribuoti';

  @override
  String get phoneHelpAndroid17Body =>
      'Android 17 įrenginiuose transkripcija be interneto laikinai sustabdyta, kad būtų išvengta strigčių. Jūsų įrašai lieka saugiai jūsų telefone — arba atnaujinkite iki Omi Pro ir gaukite akimirksninę debesinę transkripciją.';

  @override
  String get phoneHelpProcessorBody =>
      'Transkripcijai įrenginyje reikalingas palaikomas 64 bitų telefono procesorius. Jūsų įrašai lieka saugiai jūsų telefone — arba atnaujinkite iki Omi Pro ir gaukite akimirksninę debesinę transkripciją.';

  @override
  String get phoneHelpUnavailableBody =>
      'Transkripcija įrenginyje šiam telefonui ar kalbai dar neprieinama. Jūsų įrašai lieka saugiai jūsų telefone — arba atnaujinkite iki Omi Pro ir gaukite akimirksninę debesinę transkripciją.';

  @override
  String get phoneHelpLinkedTitle => 'Kodėl jūsų telefonas negali to transkribuoti';

  @override
  String get phoneHelpLinkedBody =>
      'Šis audio yra papildoma kalba pokalbiams, jau išsaugotiems debesyje. Jo transkribavimas telefone sukurtų dubliuotus pokalbius. Atnaujinkite iki Omi Pro, kad jis būtų automatiškai sujungtas su jūsų išsaugotais pokalbiais.';

  @override
  String get phoneHelpHowTitle => 'Kaip veikia transkripcija telefone';

  @override
  String get phoneHelpChargingTitle => 'Nemokama naktį, kol telefonas įkraunamas';

  @override
  String get phoneHelpChargingBody =>
      'Omi automatiškai transkribuoja paliktus įrašus, kol telefonas prijungtas prie maitinimo (kalbos modeliui atsisiųsti vieną kartą reikia Wi-Fi).';

  @override
  String get phoneHelpOnDemandTitle => 'Bet kada pareikalavus';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Palieskite $button, kad apdorotumėte nedelsiant (naudoja bateriją).';
  }

  @override
  String get phoneHelpProTitle => 'Akimirksniu su Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Atnaujinkite, kad gautumėte debesines transkripcijas realiu laiku ir kalbėtojų etiketes, nelaukdami telefono įkrovimo.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name dar nenustatė balso. Nukopijuokite šią užklausą ir įklijuokite ją $name, kad galėtų atsakyti į jūsų pakabuko mygtuką.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Kopijuoti balso sąrankos užklausą';

  @override
  String leadAgentSentTo(String name) {
    return 'Išsiųsta: $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Išsiųsta: $name · Pristatyta';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Išsiųsta: $name · Eilėje';
  }

  @override
  String get personaSourcesTitle => 'Leisti jūsų persona naudoti privačius duomenis?';

  @override
  String get personaSourcesPublishTitle => 'Publikuoti jūsų persona?';

  @override
  String personaSourcesPublicBody(String name) {
    return '„$name“ yra vieša. Su ja bendraujantys žmonės gali mokytis iš visko, ką ji naudoja.';
  }

  @override
  String get personaSourcesNow => 'Šiuo metu tai gali apimti jūsų privačius prisiminimus ir naujausius pokalbius.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Kai „$name“ taps vieša, su ja bendraujantys žmonės galės mokytis iš visko, ką ji naudoja. Pasirinkite, ką ji naudos.';
  }

  @override
  String get personaSourcesPublicOnly => 'Naudoti tik viešus duomenis';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Tik prisiminimai, nustatyti kaip vieši, ir jūsų susieti X įrašai. Omi perrašo jūsų personą ir jos aprašymą, kad jie atitiktų.';

  @override
  String get personaSourcesAllow => 'Leisti privačius duomenis';

  @override
  String get personaSourcesAllowDetail =>
      'Taip pat jūsų privačius prisiminimus ir naujausius pokalbius. Kiti žmonės gali sužinoti, kas juose yra.';

  @override
  String get personaSourcesLater =>
      'Kol nepasirinksite, niekas nesikeičia. Atsakyti arba pakeisti tai galite Nustatymuose, skiltyje Duomenys ir privatumas.';

  @override
  String get personaSourcesChangeLater => 'Tai vėliau galite pakeisti Nustatymuose, skiltyje Duomenys ir privatumas.';

  @override
  String get personaSourcesSavedPublicOnly => 'Įrašyta. Omi perrašo jūsų personą.';

  @override
  String get personaSourcesSavedAllowed => 'Įrašyta. Jūsų persona gali naudoti privačius duomenis.';

  @override
  String get personaSourcesSetting => 'Vieša persona';

  @override
  String get personaSourcesSettingDetail => 'Ką žmonės gali sužinoti iš jūsų personos';

  @override
  String get personaSourcesStatePublicOnly => 'Naudoja tik viešus prisiminimus ir X įrašus';

  @override
  String get personaSourcesStateAllowed => 'Gali naudoti privačius prisiminimus ir pokalbius';

  @override
  String get personaSourcesStateUnanswered => 'Dar nepasirinkta. Gali naudoti naujausius pokalbius';

  @override
  String get freshNoOmiGetOne => 'Neturite Omi? Įsigykite';

  @override
  String get freshKickerPrivacy => 'Privatumas';

  @override
  String get freshDataEncrypted => 'Užšifruota';

  @override
  String get freshDataEncryptedDetail => 'Perduodant ir saugant';

  @override
  String get freshDataOpenSource => 'Atvirasis kodas';

  @override
  String get freshDataOpenSourceDetail => 'Kiekvienas gali patikrinti, kaip veikia';

  @override
  String get freshDataDelete => 'Ištrinkite bet kada';

  @override
  String get freshDataDeleteDetail => 'Bet kurį pokalbį arba visus duomenis';

  @override
  String get freshKickerImportant => 'Svarbu';

  @override
  String get freshPermissionsTitle => 'Įjunkite pranešimus ir vietą';

  @override
  String get freshPermissionsNoteIphone => 'Jūsų iPhone paprašys kiekvieno leidimo atskirai.';

  @override
  String get freshPermissionsNotePhone => 'Telefonas paprašys kiekvieno leidimo atskirai.';

  @override
  String get freshSampleNotification => 'Pokalbis su Sam: 3 tolesni darbai';

  @override
  String get freshSamplePlace => 'Kava su Sam';

  @override
  String get freshSamplePlaceDetail => 'Miesto centras · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Pranešimai išjungti';

  @override
  String get freshNotificationsOffBody => 'Kai santraukos ar užduotys bus paruoštos, įspėjimų negausite.';

  @override
  String get freshLocationOffTitle => 'Vieta išjungta';

  @override
  String get freshLocationOffBody => 'Prie pokalbių nebus rodoma, kur jie vyko.';

  @override
  String get freshTurnOnInSettings => 'Įjungti nustatymuose';

  @override
  String get freshContinueWithout => 'Vis tiek tęsti';

  @override
  String get freshMoreLanguages => 'Daugiau kalbų';

  @override
  String get freshRedLightReady => 'Raudona lemputė reiškia, kad galima prijungti.';

  @override
  String get freshKickerTour => 'Pažintis';

  @override
  String get freshTourBody => 'Trumpa praktinė pažintis. Apie 2 minutes.';

  @override
  String get freshKickerAsk => 'Klausimai';

  @override
  String get freshAskTitle => 'Omi gali atsakyti į jūsų klausimus';

  @override
  String get freshOneShortPress => 'Vienas trumpas paspaudimas';

  @override
  String get freshAskOutLoud => 'Garsiai klauskite bet ko';

  @override
  String get freshPressAgain => 'Baigę dar kartą paspauskite mygtuką';

  @override
  String get freshVoiceOffDetail => 'Atsakymai lieka ekrane';

  @override
  String get freshVoiceHeadphonesDetail => 'Privačiai, tik jūsų ausyse';

  @override
  String get freshVoiceAlwaysDetail => 'Per telefono garsiakalbį, kai nėra ausinių';

  @override
  String get freshKickerPower => 'Maitinimas';

  @override
  String get freshTurnOffTitle => 'Išjunkite savo Omi';

  @override
  String get freshTurnOffDetail => 'Lemputė užgęsta ir Omi išsijungia';

  @override
  String get freshTurnOnTitle => 'Vėl įjunkite savo Omi';

  @override
  String get freshTurnOnPress => 'Paspauskite mygtuką vieną kartą';

  @override
  String get freshTurnOnDetail => 'Omi suvibruoja ir vėl pradeda įrašinėti';

  @override
  String get freshLightBlue => 'Mėlyna';

  @override
  String get freshLightRed => 'Raudona';

  @override
  String get freshLightNone => 'Nešviečia';

  @override
  String get freshLightReady => 'Galima prijungti';

  @override
  String get freshDoubleTapTitle => 'Pasirinkite, ką daro dvigubas bakstelėjimas';

  @override
  String get freshMuteDetail => 'Pristabdykite įrašymą, kai norite privatumo';

  @override
  String get freshEndDetail => 'Išsaugoti ir pradėti naują';

  @override
  String get freshStarDetail => 'Pažymėti kaip svarbų';

  @override
  String get freshAskSummary => 'Paspauskite, kalbėkite, vėl paspauskite';

  @override
  String get freshVoiceAnswers => 'Atsakymai balsu';

  @override
  String get freshHoldButton => 'Palaikykite mygtuką';

  @override
  String get freshReplay => 'Šią pažintį bet kada galite pakartoti nustatymuose.';

  @override
  String get freshKickerFirstRecording => 'Pirmasis įrašas';

  @override
  String get freshWorkTitle => 'Kuo užsiimate?';

  @override
  String get freshWorkFounder => 'Įkūrėjas';

  @override
  String get freshWorkManager => 'Vadovas';

  @override
  String get freshWorkEngineer => 'Inžinierius';

  @override
  String get freshWhyTitle => 'Kodėl Omi?';

  @override
  String get freshChooseAny => 'Rinkitės kelis';

  @override
  String get freshWhyMeetings => 'Susitikimai';

  @override
  String get freshWhyStudying => 'Mokslai';

  @override
  String get freshKickerOneQuestion => 'Vienas klausimas';

  @override
  String get freshKickerAiTools => 'DI įrankiai';

  @override
  String get freshAiToolsTitle => 'Suteikite savo DI klausą';

  @override
  String freshAiToolsConnect(String app) {
    return 'Prijungti $app';
  }

  @override
  String get freshKickerAlmostThere => 'Beveik baigta';

  @override
  String get freshUseOnMac => 'Naudokite Omi savo Mac';

  @override
  String get freshWhileYouWait => 'Kol laukiate';

  @override
  String get freshTrialReminder => 'Priminsime prieš baigiantis bandomajam laikotarpiui.';

  @override
  String get doubleTapAskOmi => 'Klausti Omi (vienas bakstelėjimas išjungtas)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Santrauka pasikeitė, todėl jūsų pakeitimas neišsaugotas. Dukart bakstelėkite santrauką, kad pamatytumėte savo tekstą.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Jūsų pasirinkimas išsaugotas, bet $appName dar negauna jūsų užduočių.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName nepatvirtino, kad naujinimas baigtas. Šiek tiek palaukite, tada bandykite dar kartą, kad patikrintumėte versiją.';
  }

  @override
  String get omiStillPaused => 'Omi vis dar pristabdytas';

  @override
  String get phoneCallNumberInvalid =>
      'Šis telefono numeris atrodo neteisingai. Patikrinkite jį arba pridėkite šalies kodą.';

  @override
  String get planChangedNowMessage => 'Naujas planas jau aktyvus.';

  @override
  String get planChangedAfterTrialMessage =>
      'Nemokamas bandomasis laikotarpis tęsiasi. Naujas planas prasidės jį pasibaigus.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Pakeitimas suplanuotas! Jūsų metinis planas veiks iki atsiskaitymo laikotarpio pabaigos, o tada automatiškai pereis prie mėnesinio plano.';

  @override
  String get transcriptLineChanged =>
      'Ši eilutė pasikeitė, kol ją redagavote. Norėdami pataisyti, atverkite ją dar kartą.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Jūsų programėlė paruošta, bet jos piktogramos sukurti nepavyko. Išsiųskite savo užklausą dar kartą, norėdami pakartoti tik piktogramą.';

  @override
  String get summaryTranscriptionFailedTitle => 'Nepavyko transkribuoti';

  @override
  String get tasksLoadFailed => 'Nepavyko įkelti jūsų užduočių.';

  @override
  String get couldNotLoadTask => 'Nepavyko įkelti šios užduoties';

  @override
  String get homeLockedProcess => 'Palieskite, kad apdorotumėte';

  @override
  String get processingLimitReached => 'Pasiektas mėnesio limitas';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Apdoroti $count įrašus?',
      one: 'Apdoroti $count įrašą?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Apie $count minutes',
      one: 'Apie $count minutę',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Apie $hours valandas',
      one: 'Apie $hours valandą',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Laukiama garso';

  @override
  String get agentHandoffNotDelivered => 'Nepristatyta';

  @override
  String get agentHandoffUnconfirmedTitle => 'Nepatvirtinta';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name galbūt jau tai gavo. Prieš prašydami dar kartą, patikrinkite $name.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name pasiekė limitą';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name neprijungtas';
  }

  @override
  String get agentHandoffDeclined => 'Neišsiųsta. Omi pats to padaryti negali.';

  @override
  String get agentHandoffEarlierMessages => 'Kartu siunčiamos ir naujausios pokalbio žinutės.';

  @override
  String get agentHandoffIncluded => 'Įtraukta į vėlesnę užklausą.';

  @override
  String get agentHandoffAsksOnce => 'Kitą kartą Omi išsiųs iškart, prireikus su naujausiomis žinutėmis.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name vietoj Omi atsakys ir į jūsų pakabuko mygtuką. Tai galite pakeisti skiltyje „Integracijos“.';
  }

  @override
  String get pendantButtonTitle => 'Pakabuko mygtukas';

  @override
  String get pendantButtonOmiDetail => 'Atsako į jūsų pakabuko mygtuką';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Paspauskite vieną kartą, kad kalbėtumėte su $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Reikia balso sąrankos';

  @override
  String get pendantButtonSendTest => 'Siųsti testą';

  @override
  String get pendantButtonTestDelivered => 'Pristatyta';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Pristatyta per $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Balso gautuvė dar nesukonfigūruota';

  @override
  String get pendantButtonTestNotListening => 'Agentas šiuo metu neklauso';

  @override
  String get pendantButtonTestWakeUnavailable => 'Pažadinimo tarnyba neprieinama — bandykite dar kartą';

  @override
  String get pendantButtonTestTimeout => 'Baigėsi webhook laukimo laikas';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL atmestas';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook grąžino $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Per daug testų. Palaukite minutę ir bandykite dar kartą.';

  @override
  String get pendantButtonTestFailed => 'Nepavyko išsiųsti testo. Bandykite dar kartą.';

  @override
  String get updatePaymentMethod => 'Atnaujinti mokėjimo būdą';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Garso įrašas be patvirtintos atsarginės kopijos ($duration) gali būti prarastas visam laikui.';
  }

  @override
  String get exportIncomplete => 'Omi nepavyko įtraukti visų jūsų duomenų. Joks failas nebuvo bendrintas.';

  @override
  String get exportSaveFailed =>
      'Nepavyko išsaugoti eksporto šiame įrenginyje. Patikrinkite laisvą saugyklos vietą ir bandykite dar kartą.';

  @override
  String get syncInvalidFile =>
      'Omi nepavyko įkelti šio formato failo. Jei reikia pagalbos, susisiekite su pagalbos centru.';

  @override
  String get transcriptReadUnavailable => 'Šiuo metu nepavyksta įkelti šios transkripcijos.';

  @override
  String get connectDotStepPaste => 'Įklijuokite nukopijuotą pranešimą į savo Dot';

  @override
  String get connectDotSetUp => 'Nustatyti programoje Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Neprisijungus · Atnaujinta $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Nepavyko atnaujinti · Atnaujinta $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Paskutinį kartą atnaujinta $time';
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
  String get batteryAfterFirstCharge => 'Baterija rodoma po pirmo įkrovimo (~20–30 min)';

  @override
  String get batteryChargingFirstReading => 'Baterija įkraunama · rodmenys po ~20–30 min';

  @override
  String get batteryFirstChargeFullLabel => 'Visiškas įkrovimas';

  @override
  String get batteryFirstChargeFullValue => 'Apie 45–60 minutes';

  @override
  String get batteryFirstChargeReliableLabel => 'Patikimi rodmenys';

  @override
  String get batteryFirstChargeReliableValue => 'Apie 20–30 minučių įkroviklyje';

  @override
  String get batteryFirstChargeSheetBody =>
      'Omi baterijos įkrovos lygio rodmuo tampa patikimas po pirmo įkrovimo. Iki tol jį slepiame, kad nematytumėte netikslaus skaičiaus.';

  @override
  String get batteryFirstChargeSheetTitle => 'Baterijos rodmenys';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Kol įkraunama, rodmenys gali likti paslėpti, kol trumpam išimsite Omi iš įkroviklio.';

  @override
  String get pairingEmptyBlue => 'Mėlyna šviesa? Atjunkite Omi nuo kito telefono.';

  @override
  String get pairingEmptyRed => 'Nepertraukiama arba mirksinti raudona šviesa? Laikykite Omi arti savo iPhone.';

  @override
  String get pairingEmptyWake => 'Nėra šviesos? Vieną kartą paspauskite Omi mygtuką. Vis tiek neįsijungia? Įkraukite.';

  @override
  String get useLocationInChat => 'Naudoti vietovę pokalbiuose';

  @override
  String get useLocationInChatDesc =>
      'Bendrinkite savo vietovę su Omi pokalbiais ir paieška internete, kad gautumėte vietinius atsakymus, pavyzdžiui, apie orus ir netoliese esančias vietas.';

  @override
  String get pairingTurnBluetoothOn => 'Įjungti Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth išjungtas. Įjunkite jį, kad rastumėte savo Omi.';

  @override
  String get pairingBluetoothWaiting => 'Kai tik Bluetooth bus paruoštas, Omi pradės ieškoti.';

  @override
  String get pairingBluetoothUnavailable => 'Patikrinkite telefono Bluetooth nustatymus ir bandykite dar kartą.';

  @override
  String get pairingNearbyDevices => 'Leisti netoliese esančius įrenginius';

  @override
  String get pairingNearbyReason =>
      'Šis leidimas reikalingas, kad Omi galėtų rasti jūsų nešiojamą įrenginį ir prie jo prisijungti.';

  @override
  String get pairingLocationReason =>
      'Ši „Android“ versija reikalauja prieigos prie vietos, kad galėtų rasti jūsų Omi.';

  @override
  String get pairingNearbySettings =>
      'Nustatymuose palieskite „Leidimai“ ir leiskite Omi naudoti netoliese esančius įrenginius.';

  @override
  String get pairingLocationSettings =>
      'Nustatymuose palieskite „Leidimai“ ir leiskite Omi naudoti vietą, kol naudojatės programa.';

  @override
  String get pairingBluetoothOffTitle => 'Įjunkite Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Laukiama Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth neprieinamas';

  @override
  String get setupGetOmiDevice => 'Įsigykite Omi';

  @override
  String get pairingErrorTryAgain => 'Nepavyko prisijungti. Bandykime dar kartą.';
}
