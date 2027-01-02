// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Hindi (`hi`).
class AppLocalizationsHi extends AppLocalizations {
  AppLocalizationsHi([String locale = 'hi']) : super(locale);

  @override
  String get chunkTimelineSharing => 'रिकॉर्डिंग की विश्वसनीयता की रिपोर्ट साझा करें';

  @override
  String get chunkTimelineSharingDescription =>
      'गुम रिकॉर्डिंग की जाँच के लिए रिकॉर्डिंग का समय, अपलोड की स्थिति और डिवाइस की स्थिति Omi सपोर्ट को भेजें। रिपोर्ट में ऑडियो या ट्रांसक्रिप्ट शामिल नहीं होते।';

  @override
  String get sessionExpiredSignInAgain => 'सत्र की समय-सीमा समाप्त हो गई — फिर से साइन इन करें।';

  @override
  String get appTitle => 'ओमी';

  @override
  String get conversationTab => 'बातचीत';

  @override
  String get transcriptTab => 'प्रतिलेख';

  @override
  String get actionItemsTab => 'कार्य';

  @override
  String get deleteConversationTitle => 'बातचीत हटाएं?';

  @override
  String get conversationDeleteCloudWarning =>
      'क्लाउड में रखी कॉपियाँ आपके खाते और सिंक किए गए सभी डिवाइस से हट जाएँगी। पूर्ववत करने का समय खत्म होने के बाद इन्हें वापस नहीं लाया जा सकेगा।';

  @override
  String get deleteConversationMessage =>
      'इससे जुड़े कार्य, ऑडियो और यादें भी हट जाएँगे। आपने जो यादें लिखी हैं या बदली हैं, वे बनी रहेंगी।';

  @override
  String get confirm => 'पुष्टि करें';

  @override
  String get cancel => 'रद्द करें';

  @override
  String get ok => 'ठीक है';

  @override
  String get delete => 'हटाएं';

  @override
  String get add => 'जोड़ें';

  @override
  String get update => 'अपडेट करें';

  @override
  String get save => 'सहेजें';

  @override
  String get edit => 'संपादित करें';

  @override
  String get close => 'बंद करें';

  @override
  String get clear => 'साफ़ करें';

  @override
  String get copyTranscript => 'प्रतिलिपि कॉपी करें';

  @override
  String get copySummary => 'सारांश कॉपी करें';

  @override
  String get copyConversationId => 'बातचीत ID कॉपी करें';

  @override
  String get conversationIdCopied => 'बातचीत ID क्लिपबोर्ड पर कॉपी हो गई';

  @override
  String get testPrompt => 'टेस्ट प्रॉम्प्ट';

  @override
  String get reprocessConversation => 'बातचीत को पुनः संसाधित करें';

  @override
  String get deleteConversation => 'बातचीत हटाएं';

  @override
  String get contentCopied => 'सामग्री क्लिपबोर्ड पर कॉपी की गई';

  @override
  String get failedToUpdateStarred => 'तारांकित स्थिति अपडेट करने में विफल।';

  @override
  String get conversationUrlNotShared => 'बातचीत URL साझा नहीं किया गया।';

  @override
  String get errorProcessingConversation => 'बातचीत संसाधित करने में त्रुटि। कृपया बाद में पुनः प्रयास करें।';

  @override
  String get noInternetConnection => 'कोई इंटरनेट कनेक्शन नहीं';

  @override
  String get unableToDeleteConversation => 'बातचीत हटाने में असमर्थ';

  @override
  String get somethingWentWrong => 'कुछ गलत हो गया! कृपया बाद में पुनः प्रयास करें।';

  @override
  String get copyErrorMessage => 'त्रुटि संदेश कॉपी करें';

  @override
  String get errorCopied => 'त्रुटि संदेश कॉपी किया गया';

  @override
  String get remaining => 'शेष';

  @override
  String get loading => 'लोड हो रहा है…';

  @override
  String get loadingDuration => 'अवधि लोड हो रही है…';

  @override
  String secondsCount(int count) {
    return '$count सेकंड';
  }

  @override
  String get people => 'लोग';

  @override
  String get addNewPerson => 'नया व्यक्ति जोड़ें';

  @override
  String get editPerson => 'व्यक्ति संपादित करें';

  @override
  String get createPersonHint => 'एक नया व्यक्ति बनाएं और Omi को उनकी आवाज़ पहचानने के लिए प्रशिक्षित करें!';

  @override
  String get speechProfile => 'वॉइस प्रोफ़ाइल';

  @override
  String sampleNumber(int number) {
    return 'नमूना $number';
  }

  @override
  String get settings => 'सेटिंग्स';

  @override
  String get language => 'भाषा';

  @override
  String get selectLanguage => 'भाषा चुनें';

  @override
  String get deleting => 'हटा रहा है…';

  @override
  String get pleaseCompleteAuthentication => 'कृपया अपने ब्राउज़र में प्रमाणीकरण पूरा करें। हो जाने पर ऐप पर वापस आएं।';

  @override
  String get failedToStartAuthentication => 'प्रमाणीकरण शुरू करने में विफल';

  @override
  String get importStarted => 'आयात शुरू हुआ! पूरा होने पर हम आपको सूचित करेंगे।';

  @override
  String get failedToStartImport => 'आयात शुरू करने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get couldNotAccessFile => 'चयनित फ़ाइल नहीं खोल सके';

  @override
  String get askOmi => 'Omi से पूछें';

  @override
  String get done => 'हो गया';

  @override
  String get disconnected => 'डिस्कनेक्ट किया गया';

  @override
  String get searching => 'खोज रहे हैं';

  @override
  String get connectDevice => 'डिवाइस कनेक्ट करें';

  @override
  String get monthlyLimitReached => 'आप अपनी मासिक सीमा तक पहुँच गए हैं।';

  @override
  String get checkUsage => 'उपयोग जांचें';

  @override
  String get syncingRecordings => 'रिकॉर्डिंग सिंक हो रही है';

  @override
  String get recordingsToSync => 'सिंक करने के लिए रिकॉर्डिंग';

  @override
  String get allCaughtUp => 'सब कुछ सिंक हो गया';

  @override
  String get sync => 'सिंक';

  @override
  String get pendantUpToDate => 'पेंडेंट अद्यतित है';

  @override
  String get allRecordingsSynced => 'सभी रिकॉर्डिंग सिंक हो गईं';

  @override
  String get syncingInProgress => 'सिंक जारी है';

  @override
  String get readyToSync => 'सिंक करने के लिए तैयार';

  @override
  String get tapSyncToStart => 'शुरू करने के लिए सिंक टैप करें';

  @override
  String get pendantStopQuestionTitle => 'आपने पेंडेंट पहनना क्यों बंद कर दिया?';

  @override
  String get pendantStopReasonUncomfortable => 'पहनने में असहज';

  @override
  String get pendantStopReasonHabit => 'भूल जाते थे या आदत कभी नहीं बनी';

  @override
  String get pendantStopReasonCharging => 'चार्ज करना परेशानी भरा है';

  @override
  String get pendantStopReasonValue => 'इतना उपयोगी नहीं था';

  @override
  String get pendantStopReasonDevice => 'डिवाइस में समस्या थी';

  @override
  String get pendantStopReasonOther => 'अन्य';

  @override
  String get pendantStopOptionalNote => 'नोट जोड़ें (वैकल्पिक)';

  @override
  String get pendantStopSendNote => 'नोट भेजें';

  @override
  String get pendantStopQuestionThanks => 'अपनी प्रतिक्रिया साझा करने के लिए धन्यवाद';

  @override
  String get pendantNotConnected => 'पेंडेंट कनेक्ट नहीं है। सिंक करने के लिए कनेक्ट करें।';

  @override
  String get everythingSynced => 'सब कुछ सिंक है।';

  @override
  String get recordingsNotSynced => 'आपकी कुछ रिकॉर्डिंग अभी सिंक नहीं हुई हैं।';

  @override
  String get syncingBackground => 'हम बैकग्राउंड में आपकी रिकॉर्डिंग सिंक करते रहेंगे।';

  @override
  String get noConversationsYet => 'अभी तक कोई बातचीत नहीं';

  @override
  String get noStarredConversations => 'कोई तारांकित बातचीत नहीं';

  @override
  String get starConversationHint => 'बातचीत को तारांकित करने के लिए, उसे खोलें और शीर्ष पर तारे के आइकन को टैप करें।';

  @override
  String get searchConversations => 'बातचीत खोजें';

  @override
  String selectedCount(int count) {
    return '$count चयनित';
  }

  @override
  String get merge => 'विलय करें';

  @override
  String get mergeConversations => 'बातचीत का विलय करें';

  @override
  String mergeConversationsMessage(int count) {
    return 'यह $count बातचीतों को एक में मिला देगा। मूल बातचीतें हटा दी जाएंगी और उन्हें वापस नहीं लाया जा सकेगा।';
  }

  @override
  String get mergingInBackground => 'बैकग्राउंड में विलय हो रहा है। इसमें थोड़ा समय लग सकता है।';

  @override
  String get failedToStartMerge => 'विलय शुरू करने में विफल';

  @override
  String get askAnything => 'कुछ भी पूछें';

  @override
  String get noMessagesYet => 'अभी तक कोई संदेश नहीं!\nबातचीत क्यों नहीं शुरू करते?';

  @override
  String get deletingMessages => 'Omi की मेमोरी से आपके संदेशों को हटा रहा है…';

  @override
  String get messageCopied => '✨ संदेश क्लिपबोर्ड पर कॉपी किया गया';

  @override
  String get cannotReportOwnMessage => 'आप अपने खुद के संदेशों की रिपोर्ट नहीं कर सकते।';

  @override
  String get reportMessage => 'संदेश रिपोर्ट करें';

  @override
  String get reportMessageConfirm => 'इस संदेश की रिपोर्ट करें?';

  @override
  String get messageReported => 'संदेश सफलतापूर्वक रिपोर्ट किया गया।';

  @override
  String get thankYouFeedback => 'आपकी प्रतिक्रिया के लिए धन्यवाद!';

  @override
  String get clearChat => 'चैट साफ करें';

  @override
  String get clearChatConfirm => 'इस चैट के सभी संदेश हट जाएंगे। यह पूर्ववत नहीं किया जा सकता।';

  @override
  String get maxFilesLimit => 'आप एक बार में केवल 4 फ़ाइलें अपलोड कर सकते हैं';

  @override
  String get chatWithOmi => 'Omi के साथ चैट करें';

  @override
  String get apps => 'ऐप्स';

  @override
  String get noAppsFound => 'कोई ऐप नहीं मिला';

  @override
  String get tryAdjustingSearch => 'अपनी खोज या फ़िल्टर समायोजित करने का प्रयास करें';

  @override
  String get createYourOwnApp => 'अपना खुद का ऐप बनाएं';

  @override
  String get searchApps => 'ऐप्स खोजें';

  @override
  String get myApps => 'मेरे द्वारा बनाया गया';

  @override
  String get installedApps => 'इंस्टॉल किए गए ऐप्स';

  @override
  String get unableToFetchApps => 'ऐप्स लोड करने में असमर्थ :(\n\nकृपया अपना इंटरनेट कनेक्शन जांचें।';

  @override
  String get aboutOmi => 'Omi के बारे में';

  @override
  String get privacyPolicy => 'गोपनीयता नीति';

  @override
  String get visitWebsite => 'वेबसाइट पर जाएं';

  @override
  String get helpOrInquiries => 'मदद या पूछताछ?';

  @override
  String get joinCommunity => 'समुदाय में शामिल हों!';

  @override
  String get deleteAccountTitle => 'खाता हटाएं';

  @override
  String get deleteAccountConfirm => 'क्या आप वाकई अपना खाता हटाना चाहते हैं?';

  @override
  String get cannotBeUndone => 'यह पूर्ववत नहीं किया जा सकता।';

  @override
  String get allDataErased => 'आपकी यादें और बातचीत मिटा दी जाएँगी।';

  @override
  String get appsDisconnected => 'आपके ऐप्स और इंटीग्रेशन डिस्कनेक्ट हो जाएँगे।';

  @override
  String get exportBeforeDelete =>
      'अपना खाता हटाने से पहले आप अपना डेटा निर्यात कर सकते हैं। एक बार हटाए जाने के बाद, इसे पुनर्प्राप्त नहीं किया जा सकता है।';

  @override
  String get deleteAccountCheckbox =>
      'मैं समझता/समझती हूं कि अपना खाता हटाना स्थायी है और यादों और बातचीत सहित सभी डेटा हमेशा के लिए खो जाएंगे।';

  @override
  String get areYouSure => 'क्या आप सुनिश्चित हैं?';

  @override
  String get deleteAccountFinal =>
      'यह क्रिया अपरिवर्तनीय है और आपके खाते और उससे जुड़े सभी डेटा को स्थायी रूप से हटा देगी। क्या आप जारी रखना चाहते हैं?';

  @override
  String get deleteNow => 'अभी हटाएं';

  @override
  String get goBack => 'वापस जाएं';

  @override
  String get checkBoxToConfirm =>
      'पुष्टि करने के लिए चेकबॉक्स चेक करें कि आप समझते हैं कि आपका खाता हटाना स्थायी और अपरिवर्तनीय है।';

  @override
  String get profile => 'प्रोफ़ाइल';

  @override
  String get name => 'नाम';

  @override
  String get email => 'ईमेल';

  @override
  String get customVocabulary => 'कस्टम शब्दावली';

  @override
  String get identifyingOthers => 'दूसरों की पहचान';

  @override
  String get paymentMethods => 'भुगतान विधियाँ';

  @override
  String get conversationDisplay => 'बातचीत प्रदर्शन';

  @override
  String get dataPrivacy => 'डेटा गोपनीयता';

  @override
  String get userId => 'उपयोगकर्ता ID';

  @override
  String get notSet => 'सेट नहीं';

  @override
  String get userIdCopied => 'उपयोगकर्ता ID कॉपी किया गया';

  @override
  String get systemDefault => 'सिस्टम डिफ़ॉल्ट';

  @override
  String get planAndUsage => 'योजना और उपयोग';

  @override
  String get offlineSync => 'ऑफलाइन सिंक';

  @override
  String get autoSync => 'स्वतः सिंक';

  @override
  String get autoSyncDescription => 'जब आपका डिवाइस कनेक्ट हो, तो ऑफ़लाइन रिकॉर्डिंग अपने आप सिंक करें';

  @override
  String get omiButtonActions => 'Omi बटन क्रियाएँ';

  @override
  String get deviceSettings => 'डिवाइस सेटिंग्स';

  @override
  String get integrations => 'एकीकरण';

  @override
  String get suggestFeature => 'कोई फ़ीचर सुझाएँ';

  @override
  String get helpCenter => 'सहायता केंद्र';

  @override
  String get developerSettings => 'डेवलपर सेटिंग्स';

  @override
  String get getOmiForMac => 'Mac के लिए Omi प्राप्त करें';

  @override
  String get referralProgram => 'रेफ़रल कार्यक्रम';

  @override
  String get signOut => 'साइन आउट';

  @override
  String get appAndDeviceCopied => 'ऐप और डिवाइस विवरण कॉपी किए गए';

  @override
  String get wrapped2025 => '2025 रैप्ड';

  @override
  String get yourPrivacyYourControl => 'आपकी गोपनीयता, आपका नियंत्रण';

  @override
  String get learnMore => 'और जानें…';

  @override
  String get dataProtectionLevel => 'डेटा सुरक्षा स्तर';

  @override
  String get appAccess => 'ऐप एक्सेस';

  @override
  String get appAccessDesc =>
      'निम्नलिखित ऐप्स के पास आपके डेटा तक पहुंच है। अनुमतियाँ प्रबंधित करने के लिए किसी ऐप पर टैप करें।';

  @override
  String get noAppsExternalAccess => 'किसी भी इंस्टॉल किए गए ऐप के पास आपके डेटा तक बाहरी पहुंच नहीं है।';

  @override
  String get deviceName => 'डिवाइस का नाम';

  @override
  String get deviceId => 'डिवाइस आईडी';

  @override
  String get firmware => 'फर्मवेयर';

  @override
  String get sdCardSync => 'SD कार्ड सिंक';

  @override
  String get hardwareRevision => 'हार्डवेयर संशोधन';

  @override
  String get modelNumber => 'मॉडल संख्या';

  @override
  String get manufacturer => 'निर्माता';

  @override
  String get doubleTap => 'डबल टैप';

  @override
  String get ledBrightness => 'LED चमक';

  @override
  String get micGain => 'माइक गेन';

  @override
  String get disconnect => 'डिस्कनेक्ट करें';

  @override
  String get forgetDevice => 'डिवाइस भूल जाएं';

  @override
  String get chargingIssues => 'चार्जिंग समस्याएं';

  @override
  String get disconnectDevice => 'डिवाइस डिस्कनेक्ट करें';

  @override
  String get unpairDevice => 'डिवाइस को अनपेयर करें';

  @override
  String get unpairAndForget => 'अनपेयर करें और डिवाइस भूल जाएं';

  @override
  String get deviceDisconnectedMessage => 'आपका Omi डिस्कनेक्ट हो गया 😔';

  @override
  String get deviceUnpairedMessage =>
      'डिवाइस अनपेयर किया गया। अनपेयरिंग पूरी करने के लिए सेटिंग्स > ब्लूटूथ पर जाएं और डिवाइस को भूल जाएं।';

  @override
  String get unpairDialogTitle => 'डिवाइस अनपेयर करें';

  @override
  String get unpairDialogMessage =>
      'यह डिवाइस को अनपेयर कर देगा ताकि इसे दूसरे फोन पर इस्तेमाल किया जा सके। प्रक्रिया पूरी करने के लिए आपको सेटिंग्स > ब्लूटूथ पर जाना होगा और डिवाइस को भूलना होगा।';

  @override
  String get deviceLastKnownLocation => 'अंतिम ज्ञात स्थान';

  @override
  String get deviceApproximateLocation => 'अनुमानित अंतिम स्थान';

  @override
  String deviceLastSeenWhen(String when) {
    return 'आखिरी बार देखा गया $when';
  }

  @override
  String get deviceLastSeenJustNow => 'आखिरी बार अभी-अभी देखा गया';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'स्थान सहेजा गया $when, डिस्कनेक्ट होने से पहले';
  }

  @override
  String get openInMaps => 'मैप्स में खोलें';

  @override
  String get deviceSaveLastLocation => 'अंतिम स्थान सहेजें';

  @override
  String get deviceSaveLastLocationDesc =>
      'लोकेशन एक्सेस की अनुमति दें ताकि अगली बार आप देख सकें कि आपका डिवाइस कहाँ डिस्कनेक्ट होता है।';

  @override
  String get deviceNotConnected => 'डिवाइस कनेक्ट नहीं है';

  @override
  String get connectDeviceMessage => 'सेटिंग्स और अनुकूलन तक पहुँचने के लिए अपने Omi डिवाइस को कनेक्ट करें।';

  @override
  String get deviceInfoSection => 'डिवाइस जानकारी';

  @override
  String get customizationSection => 'अनुकूलन';

  @override
  String get hardwareSection => 'हार्डवेयर';

  @override
  String get v2Undetected => 'ऑफ़लाइन सिंक उपलब्ध नहीं है';

  @override
  String get v2UndetectedMessage =>
      'ऑफ़लाइन सिंक के लिए SD कार्ड स्टोरेज वाला कनेक्टेड Omi डिवाइस चाहिए। आपका वर्तमान डिवाइस इसका समर्थन नहीं करता।';

  @override
  String get endConversation => 'बातचीत समाप्त करें';

  @override
  String get pauseResume => 'रोकें/दोबारा शुरू करें';

  @override
  String get starConversation => 'बातचीत को तारांकित करें';

  @override
  String get doubleTapAction => 'डबल टैप क्रिया';

  @override
  String get endAndProcess => 'समाप्त करें और संसाधित करें';

  @override
  String get pauseResumeRecording => 'रिकॉर्डिंग रोकें/दोबारा शुरू करें';

  @override
  String get starOngoing => 'चल रही बातचीत को तारांकित करें';

  @override
  String get off => 'बंद';

  @override
  String get max => 'अधिकतम';

  @override
  String get mute => 'म्यूट';

  @override
  String get quiet => 'शांत';

  @override
  String get normal => 'सामान्य';

  @override
  String get high => 'उच्च';

  @override
  String get micGainDescMuted => 'माइक्रोफ़ोन म्यूट है';

  @override
  String get micGainDescLow => 'बहुत कम - बहुत शोर वाले वातावरण के लिए';

  @override
  String get micGainDescModerate => 'कम - मध्यम शोर के लिए';

  @override
  String get micGainDescNeutral => 'तटस्थ - संतुलित रिकॉर्डिंग';

  @override
  String get micGainDescSlightlyBoosted => 'थोड़ा बढ़ाया हुआ - सामान्य उपयोग';

  @override
  String get micGainDescBoosted => 'बढ़ाया हुआ - शांत वातावरण के लिए';

  @override
  String get micGainDescHigh => 'उच्च - दूर या शांत आवाज़ों के लिए';

  @override
  String get micGainDescVeryHigh => 'बहुत उच्च - बहुत शांत स्रोतों के लिए';

  @override
  String get micGainDescMax => 'अधिकतम - सावधानी के साथ प्रयोग करें';

  @override
  String get developerSettingsTitle => 'डेवलपर सेटिंग्स';

  @override
  String get saving => 'सहेजा जा रहा है…';

  @override
  String get beta => 'बीटा';

  @override
  String get transcription => 'प्रतिलेखन';

  @override
  String get conversationTimeout => 'बातचीत समय समाप्त';

  @override
  String get conversationTimeoutConfig => 'Omi बातचीत समाप्त करने से पहले कितनी देर तक खामोशी का इंतज़ार करता है';

  @override
  String get importData => 'डेटा आयात करें';

  @override
  String get debugDiagnostics => 'डीबग और डायग्नोस्टिक्स';

  @override
  String get endpointUrl => 'एंडपॉइंट URL';

  @override
  String get noApiKeys => 'अभी तक कोई API कुंजी नहीं';

  @override
  String get createKeyToStart => 'शुरू करने के लिए एक कुंजी बनाएं';

  @override
  String get createKey => 'कुंजी बनाएं';

  @override
  String get docs => 'दस्तावेज़';

  @override
  String get yourOmiInsights => 'आपकी Omi अंतर्दृष्टि';

  @override
  String get today => 'आज';

  @override
  String get thisMonth => 'इस महीने';

  @override
  String get thisYear => 'इस साल';

  @override
  String get allTime => 'अब तक';

  @override
  String get noActivityYet => 'अभी तक कोई गतिविधि नहीं';

  @override
  String get startConversationToSeeInsights => 'अपनी अंतर्दृष्टि यहां देखने के लिए\nOmi के साथ बातचीत शुरू करें।';

  @override
  String get listening => 'सुन रहा है';

  @override
  String get listeningSubtitle => 'Omi द्वारा सक्रिय रूप से सुनी गई कुल अवधि।';

  @override
  String get understanding => 'समझ रहा है';

  @override
  String get providing => 'प्रदान कर रहा है';

  @override
  String get providingSubtitle => 'स्वचालित रूप से कैप्चर किए गए कार्य और नोट्स।';

  @override
  String get remembering => 'याद रख रहा है';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'योजना प्रबंधित करें';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'आपकी योजना $date को समाप्त हो रही है।';
  }

  @override
  String get basicPlan => 'निःशुल्क योजना';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used / $limit मिनट उपयोग किए गए';
  }

  @override
  String get upgrade => 'अपग्रेड करें';

  @override
  String get upgradeToUnlimited => 'Omi Pro में अपग्रेड करें';

  @override
  String basicPlanDesc(int limit) {
    return 'आपकी योजना में $limit मुफ़्त मिनट/माह शामिल हैं।';
  }

  @override
  String get shareStatsMessage => 'मेरे Omi आँकड़े साझा कर रहा हूँ! (omi.me - मेरा हमेशा चालू रहने वाला AI साथी)';

  @override
  String get sharePeriodToday => 'आज Omi:';

  @override
  String get sharePeriodMonth => 'इस महीने Omi:';

  @override
  String get sharePeriodYear => 'इस साल Omi:';

  @override
  String get sharePeriodAllTime => 'अब तक Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 $minutes मिनट सुना';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 $words शब्द समझे';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ $count अंतर्दृष्टि प्रदान कीं';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 $count यादें सहेजीं';
  }

  @override
  String get debugLogs => 'डिबग लॉग';

  @override
  String get debugLogsAutoDelete => '3 दिनों के बाद स्वचालित रूप से हटा दिया जाता है।';

  @override
  String get noLogFilesFound => 'कोई लॉग फ़ाइल नहीं मिली।';

  @override
  String get omiDebugLog => 'Omi डीबग लॉग';

  @override
  String get logShared => 'लॉग साझा किया गया';

  @override
  String get selectLogFile => 'लॉग फ़ाइल चुनें';

  @override
  String get shareLogs => 'लॉग साझा करें';

  @override
  String get debugLogCleared => 'डीबग लॉग साफ़ किया गया';

  @override
  String get exportStarted => 'निर्यात शुरू हुआ। इसमें कुछ सेकंड लग सकते हैं…';

  @override
  String get exportAllData => 'सारा डेटा निर्यात करें';

  @override
  String get exportDataDesc => 'बातचीत को JSON फ़ाइल में निर्यात करें';

  @override
  String get exportedConversations => 'Omi निर्यातित बातचीत';

  @override
  String get exportShared => 'निर्यात साझा किया गया';

  @override
  String get deleteKnowledgeGraphTitle => 'नॉलेज ग्राफ़ हटाएं?';

  @override
  String get knowledgeGraphDeleted => 'ज्ञान ग्राफ़ हटाया गया';

  @override
  String deleteGraphFailed(String error) {
    return 'ग्राफ़ हटाने में विफल: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'नॉलेज ग्राफ़ हटाएं';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP सर्वर';

  @override
  String get mcpServerDesc => 'AI सहायकों को अपने डेटा से कनेक्ट करें';

  @override
  String get serverUrl => 'सर्वर URL';

  @override
  String get urlCopied => 'URL कॉपी किया गया';

  @override
  String get apiKeyAuth => 'API कुंजी प्रमाणीकरण';

  @override
  String get header => 'हेडर';

  @override
  String get authorizationBearer => 'Authorization Bearer';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'Client ID';

  @override
  String get clientSecret => 'Client Secret';

  @override
  String get useMcpApiKey => 'अपनी MCP API कुंजी का उपयोग करें';

  @override
  String get webhooks => 'वेबहुक';

  @override
  String get conversationEvents => 'बातचीत इवेंट';

  @override
  String get newConversationCreated => 'नई बातचीत बनाई गई';

  @override
  String get realtimeTranscript => 'रियल-टाइम ट्रांसक्रिप्ट';

  @override
  String get transcriptReceived => 'ट्रांसक्रिप्ट प्राप्त';

  @override
  String get audioBytes => 'ऑडियो बाइट्स';

  @override
  String get audioDataReceived => 'ऑडियो डेटा प्राप्त';

  @override
  String get intervalSeconds => 'अंतराल (सेकंड)';

  @override
  String get daySummary => 'दिन का सारांश';

  @override
  String get summaryGenerated => 'सारांश उत्पन्न हुआ';

  @override
  String get claudeDesktop => 'Claude डेस्कटॉप';

  @override
  String get copyConfig => 'कॉन्फ़िगरेशन कॉपी करें';

  @override
  String get configCopied => 'कॉन्फ़िगरेशन कॉपी किया गया';

  @override
  String get listeningMins => 'सुनना (मिनट)';

  @override
  String get understandingWords => 'समझना (शब्द)';

  @override
  String get insights => 'अंतर्दृष्टि';

  @override
  String get memories => 'यादें';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return 'इस महीने $used/$limit मिनट उपयोग किए गए';
  }

  @override
  String get visibility => 'दृश्यता';

  @override
  String get visibilitySubtitle => 'नियंत्रित करें कि आपकी सूची में कौन सी बातचीत दिखाई दे';

  @override
  String get showShortConversations => 'छोटी बातचीत दिखाएं';

  @override
  String get showShortConversationsDesc => 'थ्रेसहोल्ड से छोटी बातचीत दिखाएं';

  @override
  String get showDiscardedConversations => 'फ़िल्टर की गई बातचीत दिखाएँ';

  @override
  String get showDiscardedConversationsDesc => 'होम पर फ़िल्टर की गई और बैकग्राउंड शोर वाली बातचीत शामिल करें';

  @override
  String get shortConversationThreshold => 'लघु वार्तालाप थ्रेसहोल्ड';

  @override
  String get shortConversationThresholdSubtitle => 'इससे छोटी बातचीत छिपाई जाएगी (जब तक कि ऊपर सक्षम न हो)';

  @override
  String get durationThreshold => 'अवधि थ्रेसहोल्ड';

  @override
  String get durationThresholdDesc => 'इससे छोटी बातचीत छिपाएं';

  @override
  String minLabel(int count) {
    return '$count मिनट';
  }

  @override
  String get customVocabularyTitle => 'कस्टम शब्दावली';

  @override
  String get addWords => 'शब्द जोड़ें';

  @override
  String get addWordsDesc => 'नाम, शब्दशब्दावली, या असामान्य शब्द';

  @override
  String get vocabularyHint => 'शब्दावली (अल्पविराम से अलग)';

  @override
  String get connect => 'कनेक्ट करें';

  @override
  String get comingSoon => 'जल्द आ रहा है';

  @override
  String get integrationsFooter => 'चैट में डेटा और मेट्रिक्स देखने के लिए अपने ऐप्स कनेक्ट करें।';

  @override
  String get completeAuthInBrowser => 'कृपया अपने ब्राउज़र में प्रमाणीकरण पूरा करें।';

  @override
  String failedToStartAuth(String appName) {
    return '$appName के लिए प्रमाणीकरण शुरू करने में विफल';
  }

  @override
  String disconnectAppTitle(String appName) {
    return '$appName डिस्कनेक्ट करें?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'आप $appName को कभी भी फिर से कनेक्ट कर सकते हैं।';
  }

  @override
  String disconnectedFrom(String appName) {
    return '$appName से डिस्कनेक्ट हो गया';
  }

  @override
  String get failedToDisconnect => 'डिस्कनेक्ट करने में विफल';

  @override
  String connectTo(String appName) {
    return '$appName से कनेक्ट करें';
  }

  @override
  String authAccessMessage(String appName) {
    return 'आपको अपने $appName डेटा तक पहुँचने के लिए Omi को अधिकृत करने की आवश्यकता है।';
  }

  @override
  String get continueAction => 'जारी रखें';

  @override
  String get languageTitle => 'भाषा';

  @override
  String get primaryLanguage => 'प्राथमिक भाषा';

  @override
  String get automaticTranslation => 'स्वचालित अनुवाद';

  @override
  String get detectLanguages => '10+ भाषाओं का पता लगाएं';

  @override
  String get authorizeSavingRecordings => 'रिकॉर्डिंग सहेजने को अधिकृत करें';

  @override
  String get thanksForAuthorizing => 'अधिकृत करने के लिए धन्यवाद!';

  @override
  String get needYourPermission => 'हमें आपकी अनुमति चाहिए';

  @override
  String get alreadyGavePermission =>
      'आपने हमें अपनी रिकॉर्डिंग सहेजने की अनुमति पहले ही दे दी है। हमें इसकी आवश्यकता क्यों है, इसका एक अनुस्मारक:';

  @override
  String get wouldLikePermission => 'हम आपकी वॉयस रिकॉर्डिंग सहेजने के लिए आपकी अनुमति चाहते हैं। यहाँ क्यों है:';

  @override
  String get improveSpeechProfile => 'अपनी वाक् प्रोफ़ाइल सुधारें';

  @override
  String get improveSpeechProfileDesc =>
      'हम आपकी व्यक्तिगत वाक् प्रोफ़ाइल को आगे प्रशिक्षित करने और सुधारने के लिए रिकॉर्डिंग का उपयोग करते हैं।';

  @override
  String get trainFamilyProfiles => 'दोस्तों और परिवार की प्रोफ़ाइल प्रशिक्षित करें';

  @override
  String get trainFamilyProfilesDesc =>
      'आपकी रिकॉर्डिंग हमें आपके दोस्तों और परिवार के सदस्यों को पहचानने और उनके लिए प्रोफ़ाइल बनाने में मदद करती हैं।';

  @override
  String get enhanceTranscriptAccuracy => 'ट्रांसक्रिप्ट सटीकता बढ़ाएं';

  @override
  String get legalNotice => 'कानूनी नोटिस: रिकॉर्डिंग की वैधता आपके स्थान के आधार पर भिन्न हो सकती है।';

  @override
  String get alreadyAuthorized => 'पहले ही अधिकृत';

  @override
  String get authorize => 'अधिकृत करें';

  @override
  String get revokeAuthorization => 'प्राधिकरण रद्द करें';

  @override
  String get authorizationSuccessful => 'प्राधिकरण सफल!';

  @override
  String get failedToAuthorize => 'अधिकृत करने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get authorizationRevoked => 'प्राधिकरण रद्द कर दिया गया।';

  @override
  String get recordingsDeleted => 'रिकॉर्डिंग हटा दी गईं।';

  @override
  String get failedToRevoke => 'प्राधिकरण रद्द करने में विफल।';

  @override
  String get permissionRevokedTitle => 'अनुमति रद्द कर दी गई';

  @override
  String get permissionRevokedMessage => 'क्या आप चाहते हैं कि हम आपकी सभी मौजूदा रिकॉर्डिंग भी हटा दें?';

  @override
  String get yes => 'हाँ';

  @override
  String get editName => 'नाम संपादित करें';

  @override
  String get howShouldOmiCallYou => 'Omi आपको क्या कहकर बुलाए?';

  @override
  String get enterYourName => 'अपना नाम दर्ज करें';

  @override
  String get nameCannotBeEmpty => 'नाम खाली नहीं हो सकता';

  @override
  String get nameUpdatedSuccessfully => 'नाम सफलतापूर्वक अपडेट किया गया!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'चुने गए कैलेंडर पढ़ें। नए इवेंट $calendar में बनेंगे।';
  }

  @override
  String get calendarSettings => 'कैलेंडर सेटिंग्स';

  @override
  String get calendarProviders => 'कैलेंडर प्रदाता';

  @override
  String get macOsCalendar => 'macOS कैलेंडर';

  @override
  String get connectMacOsCalendar => 'अपने स्थानीय macOS कैलेंडर को कनेक्ट करें';

  @override
  String get googleCalendar => 'Google कैलेंडर';

  @override
  String get syncGoogleAccount => 'अपने Google खाते के साथ सिंक करें';

  @override
  String get showMeetingsMenuBar => 'मेनू बार में बैठकें दिखाएं';

  @override
  String get showMeetingsMenuBarDesc => 'macOS मेनू बार में अपनी अगली बैठक और शेष समय दिखाएं';

  @override
  String get showEventsNoParticipants => 'बिना प्रतिभागियों वाले ईवेंट दिखाएं';

  @override
  String get showEventsNoParticipantsDesc =>
      'यदि सक्षम किया गया, तो \'आगामी\' बिना प्रतिभागियों या वीडियो लिंक वाले ईवेंट दिखाएगा।';

  @override
  String get yourMeetings => 'आपकी बैठकें';

  @override
  String get refresh => 'रीफ्रेश करें';

  @override
  String get noUpcomingMeetings => 'कोई आगामी बैठक नहीं';

  @override
  String get checkingNextDays => 'अगले 30 दिनों की जाँच की जा रही है';

  @override
  String get tomorrow => 'कल';

  @override
  String get googleCalendarComingSoon => 'Google कैलेंडर एकीकरण जल्द आ रहा है!';

  @override
  String connectedAsUser(String userId) {
    return 'उपयोगकर्ता के रूप में कनेक्टेड: $userId';
  }

  @override
  String get defaultWorkspace => 'डिफ़ॉल्ट कार्यक्षेत्र';

  @override
  String get tasksCreatedInWorkspace => 'कार्य इस कार्यक्षेत्र में बनाए जाएंगे';

  @override
  String get defaultProjectOptional => 'डिफ़ॉल्ट प्रोजेक्ट (वैकल्पिक)';

  @override
  String get leaveUnselectedTasks => 'बिना प्रोजेक्ट वाले कार्यों के लिए चयनित न छोड़ें';

  @override
  String get noProjectsInWorkspace => 'इस कार्यक्षेत्र में कोई प्रोजेक्ट नहीं मिला';

  @override
  String get conversationTimeoutDesc => 'स्वचालित रूप से समाप्त होने से पहले कितनी देर तक मौन रहना है, यह चुनें:';

  @override
  String get timeout2Minutes => '2 मिनट';

  @override
  String get timeout2MinutesDesc => '2 मिनट के मौन के बाद समाप्त';

  @override
  String get timeout5Minutes => '5 मिनट';

  @override
  String get timeout5MinutesDesc => '5 मिनट के मौन के बाद समाप्त';

  @override
  String get timeout10Minutes => '10 मिनट';

  @override
  String get timeout10MinutesDesc => '10 मिनट के मौन के बाद समाप्त';

  @override
  String get timeout30Minutes => '30 मिनट';

  @override
  String get timeout30MinutesDesc => '30 मिनट के मौन के बाद समाप्त';

  @override
  String get timeout4Hours => '4 घंटे';

  @override
  String get timeout4HoursDesc => '4 घंटे के मौन के बाद समाप्त';

  @override
  String get conversationEndAfterHours => 'बातचीत 4 घंटे के मौन के बाद समाप्त हो जाएगी';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'बातचीत $minutes मिनट के मौन के बाद समाप्त हो जाएगी';
  }

  @override
  String get tellUsPrimaryLanguage => 'हमें अपनी प्राथमिक भाषा बताएं';

  @override
  String get languageForTranscription => 'Omi इस भाषा का उपयोग ट्रांसक्रिप्शन, सारांश और यादों के लिए करता है।';

  @override
  String get singleLanguageModeInfo => 'एकल भाषा मोड चालू है।';

  @override
  String get searchLanguageHint => 'नाम या कोड द्वारा भाषा खोजें';

  @override
  String get noLanguagesFound => 'कोई भाषा नहीं मिली';

  @override
  String get skip => 'छोड़ें';

  @override
  String languageSetTo(String language) {
    return 'भाषा $language पर सेट की गई';
  }

  @override
  String get failedToSetLanguage => 'भाषा सेट करने में विफल';

  @override
  String appSettings(String appName) {
    return '$appName सेटिंग्स';
  }

  @override
  String disconnectFromApp(String appName) {
    return '$appName से डिस्कनेक्ट करें?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'यह आपके $appName प्रमाणीकरण को हटा देगा।';
  }

  @override
  String connectedToApp(String appName) {
    return '$appName से कनेक्टेड';
  }

  @override
  String get account => 'खाता';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'आपके कार्य आपके $appName खाते में सिंक हो जाते हैं';
  }

  @override
  String get defaultSpace => 'डिफ़ॉल्ट स्थान';

  @override
  String get selectSpaceInWorkspace => 'कार्यक्षेत्र में एक स्थान चुनें';

  @override
  String get noSpacesInWorkspace => 'कोई स्थान नहीं मिला';

  @override
  String get defaultList => 'डिफ़ॉल्ट सूची';

  @override
  String get tasksAddedToList => 'कार्य इस सूची में जोड़े जाएंगे';

  @override
  String get noListsInSpace => 'कोई सूची नहीं मिली';

  @override
  String failedToLoadRepos(String error) {
    return 'रिपॉजिटरी लोड करने में विफल: $error';
  }

  @override
  String get defaultRepoSaved => 'डिफ़ॉल्ट रिपॉजिटरी सहेजी गई';

  @override
  String get failedToSaveDefaultRepo => 'डिफ़ॉल्ट रिपॉजिटरी सहेजने में विफल';

  @override
  String get defaultRepository => 'डिफ़ॉल्ट रिपॉजिटरी';

  @override
  String get selectDefaultRepoDesc => 'समस्याएं बनाने के लिए एक डिफ़ॉल्ट रिपो चुनें।';

  @override
  String get noReposFound => 'कोई रिपॉजिटरी नहीं मिली';

  @override
  String get private => 'निजी';

  @override
  String updatedDate(String date) {
    return '$date को अपडेट किया गया';
  }

  @override
  String get yesterday => 'कल';

  @override
  String daysAgo(int count) {
    return '$count दिन पहले';
  }

  @override
  String get oneWeekAgo => '1 सप्ताह पहले';

  @override
  String weeksAgo(int count) {
    return '$count सप्ताह पहले';
  }

  @override
  String get oneMonthAgo => '1 महीने पहले';

  @override
  String monthsAgo(int count) {
    return '$count महीने पहले';
  }

  @override
  String get issuesCreatedInRepo => 'समस्याएं आपके डिफ़ॉल्ट रिपो में बनाई जाएंगी';

  @override
  String get taskIntegrations => 'कार्य एकीकरण';

  @override
  String get configureSettings => 'सेटिंग्स कॉन्फ़िगर करें';

  @override
  String get completeAuthBrowser => 'कृपया अपने ब्राउज़र में प्रमाणीकरण पूरा करें। हो जाने पर, ऐप पर वापस आएं।';

  @override
  String failedToStartAppAuth(String appName) {
    return '$appName प्रमाणीकरण शुरू करने में विफल';
  }

  @override
  String connectToAppTitle(String appName) {
    return '$appName से कनेक्ट करें';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'आपको अपने $appName खाते में कार्य बनाने के लिए Omi को अधिकृत करना होगा। यह प्रमाणीकरण के लिए आपका ब्राउज़र खोलेगा।';
  }

  @override
  String get continueButton => 'जारी रखें';

  @override
  String appIntegration(String appName) {
    return '$appName एकीकरण';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName अभी समर्थित नहीं है।';
  }

  @override
  String get gotIt => 'समझ गया';

  @override
  String get tasksExportedOneApp => 'कार्यों को एक समय में केवल एक ऐप में निर्यात किया जा सकता है।';

  @override
  String get completeYourUpgrade => 'अपना अपग्रेड पूरा करें';

  @override
  String get importConfiguration => 'कॉन्फ़िगरेशन आयात करें';

  @override
  String get exportConfiguration => 'कॉन्फ़िगरेशन निर्यात करें';

  @override
  String get bringYourOwn => 'अपना खुद का लाएं';

  @override
  String get payYourSttProvider => 'Omi में मुफ़्त। आप अपने ट्रांसक्रिप्शन प्रदाता को सीधे भुगतान करते हैं।';

  @override
  String get omiUnlimited => 'Omi असीमित';

  @override
  String get hostRequired => 'होस्ट आवश्यक है';

  @override
  String get validPortRequired => 'मान्य पोर्ट आवश्यक है';

  @override
  String get validWebsocketUrlRequired => 'मान्य वेबसॉकेट URL आवश्यक है (wss://)';

  @override
  String get apiUrlRequired => 'API URL आवश्यक है';

  @override
  String get apiKeyRequired => 'API कुंजी आवश्यक है';

  @override
  String get invalidJsonConfig => 'अमान्य JSON कॉन्फ़िग';

  @override
  String errorSaving(String error) {
    return 'सहेजते समय त्रुटि: $error';
  }

  @override
  String get configCopiedToClipboard => 'कॉन्फ़िगरेशन क्लिपबोर्ड पर कॉपी किया गया';

  @override
  String get pasteJsonConfig => 'अपना JSON कॉन्फ़िग नीचे पेस्ट करें:';

  @override
  String get addApiKeyAfterImport => 'आयात करने के बाद आपको अपनी खुद की API कुंजी जोड़नी होगी';

  @override
  String get paste => 'पेस्ट';

  @override
  String get import => 'आयात';

  @override
  String get invalidProviderInConfig => 'कॉन्फ़िग में अमान्य प्रदाता';

  @override
  String importedConfig(String providerName) {
    return '$providerName कॉन्फ़िग आयात किया गया';
  }

  @override
  String invalidJson(String error) {
    return 'अमान्य JSON: $error';
  }

  @override
  String get provider => 'प्रदाता';

  @override
  String get live => 'लाइव';

  @override
  String get onDevice => 'ऑन-डिवाइस';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'अपना STT HTTP एंडपॉइंट दर्ज करें';

  @override
  String get websocketUrl => 'वेबसॉकेट URL';

  @override
  String get enterLiveSttWebsocket => 'अपना लाइव STT वेबसॉकेट एंडपॉइंट दर्ज करें';

  @override
  String get apiKey => 'API कुंजी';

  @override
  String get enterApiKey => 'अपनी API कुंजी दर्ज करें';

  @override
  String get storedLocallyNeverShared =>
      'API कुंजी इस फ़ोन पर सेव की जाती है और आपके ट्रांसक्रिप्शन सेवा प्रदाता को भेजी जाती है।';

  @override
  String get host => 'होस्ट';

  @override
  String get port => 'पोर्ट';

  @override
  String get advanced => 'उन्नत';

  @override
  String get configuration => 'कॉन्फ़िगरेशन';

  @override
  String get requestConfiguration => 'अनुरोध कॉन्फ़िगरेशन';

  @override
  String get responseSchema => 'प्रतिक्रिया स्कीमा';

  @override
  String get modified => 'संशोधित';

  @override
  String get resetRequestConfig => 'अनुरोध कॉन्फ़िगरेशन रीसेट करें';

  @override
  String get logs => 'लॉग';

  @override
  String get logsCopied => 'लॉग कॉपी किए गए';

  @override
  String get noLogsYet => 'अभी कोई लॉग नहीं। ट्रांसक्रिप्शन प्रदाता के अनुरोध देखने के लिए कुछ रिकॉर्ड करें।';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device ऐसे फ़ॉर्मैट में रिकॉर्ड करता है जिसे यह प्रदाता नहीं पढ़ सकता ($reason), इसलिए इसके बजाय Omi की ट्रांसक्रिप्शन इस्तेमाल होगी।';
  }

  @override
  String get omiTranscription => 'Omi प्रतिलेखन';

  @override
  String get instantSpeakerLabels => 'तत्काल स्पीकर लेबल';

  @override
  String get languageTranslation => '100+ भाषा अनुवाद';

  @override
  String get autoLanguageDetection => 'स्वचालित भाषा पहचान';

  @override
  String get saveChanges => 'परिवर्तन सहेजें';

  @override
  String get resetToDefault => 'डिफ़ॉल्ट पर रीसेट करें';

  @override
  String get viewTemplate => 'टेम्पलेट देखें';

  @override
  String get trySomethingLike => 'कुछ इस तरह आज़माएँ…';

  @override
  String get tryIt => 'इसे आज़माएं';

  @override
  String get creatingPlan => 'योजना बनाई जा रही है';

  @override
  String get developingLogic => 'तर्क विकसित किया जा रहा है';

  @override
  String get designingApp => 'ऐप डिज़ाइन किया जा रहा है';

  @override
  String get generatingIconStep => 'आइकन बनाया जा रहा है';

  @override
  String get finalTouches => 'अंतिम स्पर्श';

  @override
  String get processing => 'प्रोसेस हो रहा है';

  @override
  String get features => 'विशेषताएं';

  @override
  String get creatingYourApp => 'आपका ऐप बनाया जा रहा है…';

  @override
  String get generatingIcon => 'आइकन बनाया जा रहा है…';

  @override
  String get whatShouldWeMake => 'हमें क्या बनाना चाहिए?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'विवरण';

  @override
  String get publicLabel => 'सार्वजनिक';

  @override
  String get privateLabel => 'निजी';

  @override
  String get free => 'निःशुल्क';

  @override
  String get perMonth => '/ माह';

  @override
  String get tailoredConversationSummaries => 'अनुकूलित वार्तालाप सारांश';

  @override
  String get customChatbotPersonality => 'कस्टम चैटबॉट व्यक्तित्व';

  @override
  String get makePublic => 'सार्वजनिक बनाएं';

  @override
  String get anyoneCanDiscover => 'कोई भी आपका ऐप खोज सकता है';

  @override
  String get onlyYouCanUse => 'केवल आप इस ऐप का उपयोग कर सकते हैं';

  @override
  String get paidApp => 'सशुल्क ऐप';

  @override
  String get usersPayToUse => 'उपयोगकर्ता आपके ऐप का उपयोग करने के लिए भुगतान करते हैं';

  @override
  String get freeForEveryone => 'सभी के लिए मुफ़्त';

  @override
  String get perMonthLabel => '/ माह';

  @override
  String get creating => 'बना रहा है…';

  @override
  String get createApp => 'ऐप बनाएं';

  @override
  String get searchingForDevices => 'डिवाइस खोज रहा है';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'डिवाइस',
      one: 'डिवाइस',
    );
    return '$count $_temp0 आस-पास';
  }

  @override
  String get pairingSuccessful => 'आप कनेक्ट हो गए हैं!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Apple Watch कनेक्ट करने में त्रुटि: $error';
  }

  @override
  String get dontShowAgain => 'दोबारा न दिखाएं';

  @override
  String get iUnderstand => 'मैं समझता हूं';

  @override
  String get enableBluetooth => 'ब्लूटूथ सक्षम करें';

  @override
  String get bluetoothNeeded => 'आपके वियरेबल से कनेक्ट करने के लिए Omi को ब्लूटूथ की आवश्यकता है।';

  @override
  String get contactSupport => 'संपर्क करें?';

  @override
  String get connectLater => 'बाद में कनेक्ट करें';

  @override
  String get grantPermissions => 'अनुमतियां दें';

  @override
  String get backgroundActivity => 'बैकग्राउंड गतिविधि';

  @override
  String get backgroundActivityDesc =>
      'जब आपकी स्क्रीन बंद हो या आप कोई दूसरा ऐप उपयोग कर रहे हों, तब भी Omi रिकॉर्डिंग जारी रख सकता है।';

  @override
  String get locationAccess => 'स्थान पहुंच';

  @override
  String get locationAccessDesc => 'ताकि Omi नोट कर सके कि आपकी बातचीत कहाँ हुई।';

  @override
  String get notifications => 'सूचनाएं';

  @override
  String get notificationsDesc => 'ताकि Omi आपको बातचीत के सारांश, टास्क रिमाइंडर और आपके ऐप्स के जवाब भेज सके।';

  @override
  String get locationServiceDisabled => 'स्थान सेवा अक्षम है';

  @override
  String get locationServiceDisabledDesc => 'इस डिवाइस पर लोकेशन सेवाएँ बंद हैं। उन्हें सेटिंग्स में चालू करें।';

  @override
  String get backgroundLocationDenied => 'बैकग्राउंड स्थान अस्वीकृत';

  @override
  String get backgroundLocationDeniedDesc => 'कृपया सेटिंग में \'हमेशा\' की अनुमति दें';

  @override
  String get lovingOmi => 'Omi पसंद आ रहा है?';

  @override
  String get maybeLater => 'शायद बाद में';

  @override
  String get speechProfileIntro => 'Omi को आपके लक्ष्यों और आपकी आवाज़ सीखनी होगी। आप इसे बाद में संशोधित कर सकते हैं।';

  @override
  String get getStarted => 'शुरू करें';

  @override
  String get allDone => 'सब हो गया!';

  @override
  String get skipThisQuestion => 'इस प्रश्न को छोड़ें';

  @override
  String get skipForNow => 'अभी छोड़ें';

  @override
  String get connectionError => 'कनेक्शन त्रुटि';

  @override
  String get connectionErrorDesc => 'सर्वर से कनेक्ट करने में विफल।';

  @override
  String get invalidRecordingMultipleSpeakers => 'अमान्य रिकॉर्डिंग';

  @override
  String get multipleSpeakersDesc => 'ऐसा लगता है कि कई स्पीकर हैं।';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'पर्याप्त भाषण नहीं मिला।';

  @override
  String get invalidRecordingDesc => 'कृपया सुनिश्चित करें कि आप कम से कम 5 सेकंड बोलें।';

  @override
  String get areYouThere => 'क्या आप वहां हैं?';

  @override
  String get noSpeechDesc => 'हम भाषण का पता नहीं लगा सके।';

  @override
  String get connectionLost => 'कनेक्शन टूट गया';

  @override
  String get connectionLostDesc => 'कनेक्शन खो गया था।';

  @override
  String get tryAgain => 'पुनः प्रयास करें';

  @override
  String get connectOmiOmiGlass => 'Omi / OmiGlass कनेक्ट करें';

  @override
  String get continueWithoutDevice => 'डिवाइस के बिना जारी रखें';

  @override
  String get permissionsRequired => 'अनुमतियाँ आवश्यक';

  @override
  String get permissionsRequiredDesc => 'ब्लूटूथ और स्थान की अनुमति आवश्यक है।';

  @override
  String get openSettings => 'सेटिंग्स खोलें';

  @override
  String get whatsYourName => 'आपका नाम क्या है?';

  @override
  String get speakTranscribeSummarize => 'आप बोलिए। Omi नोट्स लेता है।';

  @override
  String get signInWithApple => 'Apple के साथ साइन इन करें';

  @override
  String get signInWithGoogle => 'Google के साथ साइन इन करें';

  @override
  String get byContinuingAgree => 'जारी रखकर, आप हमारी शर्तों से सहमत होते हैं ';

  @override
  String get termsOfUse => 'उपयोग की शर्तें';

  @override
  String get omiYourAiCompanion => 'Omi – आपका AI साथी';

  @override
  String get captureEveryMoment => 'Omi आपकी बातचीत रिकॉर्ड करता है और आपके लिए\nसारांश और काम की सूची लिखता है।';

  @override
  String get appleWatchSetup => 'Apple Watch सेटअप';

  @override
  String get permissionRequestedExclaim => 'अपने Apple Watch पर वापस जाएं';

  @override
  String get microphonePermission => 'Omi को आपकी आवाज़ सुनने दें';

  @override
  String get permissionGrantedNow => 'अपने Apple Watch पर Omi खोलें, फिर यहां जारी रखें पर टैप करें।';

  @override
  String get needMicrophonePermission =>
      'Omi को बातचीत रिकॉर्ड करने के लिए माइक्रोफ़ोन की अनुमति चाहिए। जारी रखें पर टैप करें, फिर चुनें कि अपने iPhone पर अनुमति देनी है या नहीं। अगर Omi आपकी घड़ी पर बंद हो जाए, तो उसे दोबारा खोलें।';

  @override
  String get grantPermissionButton => 'जारी रखें';

  @override
  String get needHelp => 'मदद चाहिए?';

  @override
  String get troubleshootingSteps =>
      'अपनी घड़ी पर Omi इंस्टॉल करें और खोलें। अगर आप रिकॉर्ड करना चाहते हैं, तो माइक्रोफ़ोन की अनुमति दें। अगर ऐप बंद हो जाए, तो उसे दोबारा खोलें। फिर अपने iPhone पर जारी रखें पर टैप करें।';

  @override
  String get recordingStartedSuccessfully => 'रिकॉर्डिंग सफलतापूर्वक शुरू हुई!';

  @override
  String get permissionNotGrantedYet =>
      'Omi को अभी भी माइक्रोफ़ोन की अनुमति चाहिए। अपनी सेटिंग्स जांचें, फिर अपनी घड़ी पर Omi दोबारा खोलें।';

  @override
  String get errorRequestingPermission => 'माइक्रोफ़ोन की अनुमति मांगी नहीं जा सकी। फिर से प्रयास करें।';

  @override
  String get errorStartingRecording => 'आपके Apple Watch के कनेक्शन की जांच नहीं हो सकी। फिर से प्रयास करें।';

  @override
  String get selectPrimaryLanguage => 'अपनी प्राथमिक भाषा चुनें';

  @override
  String get languageBenefits => 'Omi आपके कहे हुए को लिखेगा और इस भाषा में सारांश और स्मृतियां बनाएगा।';

  @override
  String get whatsYourPrimaryLanguage => 'आपकी प्राथमिक भाषा क्या है?';

  @override
  String get selectYourLanguage => 'अपनी भाषा चुनें';

  @override
  String get actionItemsTitle => 'कार्य';

  @override
  String get actionItemsDescription =>
      'संपादित करने के लिए टैप करें • चुनने के लिए होल्ड करें • कार्रवाई के लिए स्वाइप करें';

  @override
  String get tabToDo => 'करने के लिए';

  @override
  String get tabDone => 'पूर्ण';

  @override
  String get tabOld => 'पुराना';

  @override
  String get emptyTodoMessage => '🎉 सब हो गया!\nकोई लंबित कार्य नहीं';

  @override
  String get emptyDoneMessage => 'अभी तक कोई पूर्ण आइटम नहीं';

  @override
  String get emptyOldMessage => '✅ कोई पुराने कार्य नहीं';

  @override
  String get noItems => 'कोई आइटम नहीं';

  @override
  String get actionItemMarkedIncomplete => 'कार्य अपूर्ण चिह्नित किया गया';

  @override
  String get actionItemCompleted => 'कार्य पूर्ण';

  @override
  String get deleteActionItemTitle => 'कार्य हटाएं';

  @override
  String get deleteActionItemMessage => 'यह कार्य हटाएं?';

  @override
  String get deleteSelectedItemsTitle => 'चयनित हटाएं';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return '$count चयनित कार्य$s हटाएं?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'कार्य \"$description\" हटाया गया';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count कार्य$s हटाए गए';
  }

  @override
  String get failedToDeleteItem => 'कार्य हटाने में विफल';

  @override
  String get failedToDeleteItems => 'आइटम हटाने में विफल';

  @override
  String get failedToDeleteSomeItems => 'कुछ आइटम हटाने में विफल';

  @override
  String get welcomeActionItemsTitle => 'कार्यों के लिए तैयार';

  @override
  String get welcomeActionItemsDescription =>
      'आपका AI आपकी बातचीत से स्वचालित रूप से कार्य निकालेगा। बनाए जाने पर वे यहां दिखाई देंगे।';

  @override
  String get autoExtractionFeature => 'बातचीत से स्वचालित रूप से निकाला गया';

  @override
  String get editSwipeFeature => 'टैप करें, स्वाइप करें, प्रबंधित करें';

  @override
  String itemsSelected(int count) {
    return '$count चयनित';
  }

  @override
  String get selectAll => 'सभी चुनें';

  @override
  String get deleteSelected => 'चयनित हटाएं';

  @override
  String get searchMemories => 'यादें खोजें';

  @override
  String get memoryDeleted => 'याद हटा दी गई।';

  @override
  String get memoryHistoryPartial =>
      'यादों के इतिहास का कुछ हिस्सा उपलब्ध नहीं है। अब तक प्राप्त इतिहास दिखाया जा रहा है।';

  @override
  String get memoryHistory => 'इतिहास';

  @override
  String get recordingWithYourPhone => 'आपके फ़ोन से रिकॉर्ड हो रहा है';

  @override
  String get wrapUp => 'समाप्त करें';

  @override
  String get recordingDiscarded => 'रिकॉर्डिंग हटा दी गई';

  @override
  String get undo => 'पूर्ववत करें';

  @override
  String get noMemoriesYet => 'अभी कोई यादें नहीं';

  @override
  String get noAutoMemories => 'कोई स्वतः यादें नहीं';

  @override
  String get noManualMemories => 'कोई मैनुअल यादें नहीं';

  @override
  String get noMemoriesInCategories => 'इन श्रेणियों में कोई यादें नहीं';

  @override
  String get noMemoriesFound => 'कोई यादें नहीं मिलीं';

  @override
  String get addFirstMemory => 'अपनी पहली याद जोड़ें';

  @override
  String get clearMemoryTitle => 'Omi मेमोरी साफ़ करें?';

  @override
  String get clearMemoryMessage => 'आपकी सभी यादें हट जाएंगी। यह पूर्ववत नहीं किया जा सकता।';

  @override
  String get clearMemoryButton => 'स्मृति साफ़ करें';

  @override
  String get memoryClearedSuccess => 'मेमोरी साफ़ हो गई';

  @override
  String get noMemoriesToDelete => 'हटाने के लिए कोई यादें नहीं';

  @override
  String get createMemoryTooltip => 'नई याद बनाएं';

  @override
  String get createActionItemTooltip => 'नया कार्य बनाएं';

  @override
  String get memoryManagement => 'स्मृति प्रबंधन';

  @override
  String get filterMemories => 'यादें फ़िल्टर करें';

  @override
  String totalMemoriesCount(int count) {
    return 'आपके पास $count यादें हैं';
  }

  @override
  String get publicMemories => 'सार्वजनिक यादें';

  @override
  String get privateMemories => 'निजी यादें';

  @override
  String get makeAllPrivate => 'सभी निजी बनाएं';

  @override
  String get makeAllPublic => 'सभी सार्वजनिक बनाएं';

  @override
  String get deleteAllMemories => 'सभी यादें हटाएं';

  @override
  String get allMemoriesPrivateResult => 'सभी यादें अब निजी हैं';

  @override
  String get allMemoriesPublicResult => 'सभी यादें अब सार्वजनिक हैं';

  @override
  String get newMemory => '✨ नई स्मृति';

  @override
  String get editMemory => '✏️ स्मृति संपादित करें';

  @override
  String get pinAsBaseline => 'आधार के रूप में पिन करें';

  @override
  String get unpinAsBaseline => 'आधार से अनपिन करें';

  @override
  String get baselineMemory => 'आधार मेमोरी';

  @override
  String get memoryContentHint => 'मुझे सुबह की बैठकें पसंद हैं।';

  @override
  String get failedToSaveMemory => 'सहेजने में विफल।';

  @override
  String get saveMemory => 'याद सहेजें';

  @override
  String get retry => 'पुनः प्रयास करें';

  @override
  String get createActionItem => 'कार्य बनाएं';

  @override
  String get editActionItem => 'कार्य संपादित करें';

  @override
  String get actionItemDescriptionHint => 'क्या करने की आवश्यकता है?';

  @override
  String get actionItemDescriptionEmpty => 'विवरण खाली नहीं हो सकता।';

  @override
  String get actionItemUpdated => 'कार्य अपडेट किया गया';

  @override
  String get failedToUpdateActionItem => 'कार्य अपडेट करने में विफल';

  @override
  String get actionItemCreated => 'कार्य बनाया गया';

  @override
  String get failedToCreateActionItem => 'कार्य बनाने में विफल';

  @override
  String get dueDate => 'नियत तारीख';

  @override
  String get time => 'समय';

  @override
  String get addDueDate => 'नियत तारीख जोड़ें';

  @override
  String get pressDoneToSave => 'सहेजने के लिए पूर्ण दबाएं';

  @override
  String get pressDoneToCreate => 'बनाने के लिए पूर्ण दबाएं';

  @override
  String get filterAll => 'सभी';

  @override
  String get filterSystem => 'आपके बारे में';

  @override
  String get filterInteresting => 'अंतर्दृष्टि';

  @override
  String get filterManual => 'मैनुअल';

  @override
  String get completed => 'पूर्ण';

  @override
  String get markComplete => 'पूर्ण के रूप में चिह्नित करें';

  @override
  String get actionItemDeleted => 'कार्य हटाया गया';

  @override
  String get failedToDeleteActionItem => 'कार्य हटाने में विफल';

  @override
  String get deleteActionItemConfirmTitle => 'कार्य हटाएं';

  @override
  String get deleteActionItemConfirmMessage => 'यह कार्य हटाएं?';

  @override
  String get appLanguage => 'ऐप भाषा';

  @override
  String get appInterfaceSectionTitle => 'ऐप इंटरफ़ेस';

  @override
  String get speechTranscriptionSectionTitle => 'वाणी और ट्रांसक्रिप्शन';

  @override
  String get languageSettingsHelperText =>
      'ऐप भाषा मेनू और बटन बदलती है। प्राथमिक भाषा आपकी रिकॉर्डिंग के ट्रांसक्रिप्शन को प्रभावित करती है।';

  @override
  String get translationNotice => 'अनुवाद सूचना';

  @override
  String get translationNoticeMessage =>
      'Omi बातचीत को आपकी मुख्य भाषा में अनुवाद करता है। इसे सेटिंग्स → प्रोफाइल में कभी भी अपडेट करें।';

  @override
  String get pleaseCheckInternetConnection => 'कृपया अपना इंटरनेट कनेक्शन जांचें और पुनः प्रयास करें';

  @override
  String get pleaseSelectReason => 'कृपया एक कारण चुनें';

  @override
  String get tellUsMoreWhatWentWrong => 'हमें बताएं कि क्या गलत हुआ…';

  @override
  String get selectText => 'टेक्स्ट चुनें';

  @override
  String maximumGoalsAllowed(int count) {
    return 'अधिकतम $count लक्ष्य अनुमत';
  }

  @override
  String get conversationCannotBeMerged => 'यह बातचीत मर्ज नहीं की जा सकती (लॉक या पहले से मर्ज हो रही है)';

  @override
  String get pleaseEnterFolderName => 'कृपया एक फ़ोल्डर नाम दर्ज करें';

  @override
  String get failedToCreateFolder => 'फ़ोल्डर बनाने में विफल';

  @override
  String get failedToUpdateFolder => 'फ़ोल्डर अपडेट करने में विफल';

  @override
  String get folderName => 'फ़ोल्डर नाम';

  @override
  String get descriptionOptional => 'विवरण (वैकल्पिक)';

  @override
  String get failedToDeleteFolder => 'फ़ोल्डर हटाने में विफल';

  @override
  String get editFolder => 'फ़ोल्डर संपादित करें';

  @override
  String get deleteFolder => 'फ़ोल्डर हटाएं';

  @override
  String get transcriptCopiedToClipboard => 'ट्रांसक्रिप्ट क्लिपबोर्ड पर कॉपी किया गया';

  @override
  String get summaryCopiedToClipboard => 'सारांश क्लिपबोर्ड पर कॉपी किया गया';

  @override
  String get conversationUrlCouldNotBeShared => 'बातचीत URL साझा नहीं किया जा सका।';

  @override
  String get urlCopiedToClipboard => 'URL क्लिपबोर्ड पर कॉपी किया गया';

  @override
  String get exportTranscript => 'ट्रांसक्रिप्ट निर्यात करें';

  @override
  String get exportSummary => 'सारांश निर्यात करें';

  @override
  String get exportButton => 'निर्यात करें';

  @override
  String get actionItemsCopiedToClipboard => 'कार्य क्लिपबोर्ड पर कॉपी किए गए';

  @override
  String get summarize => 'सारांश';

  @override
  String get generateSummary => 'सारांश बनाएं';

  @override
  String get conversationNotFoundOrDeleted => 'बातचीत नहीं मिली या हटा दी गई है';

  @override
  String get deleteMemory => 'स्मृति हटाएं';

  @override
  String get thisActionCannotBeUndone => 'यह पूर्ववत नहीं किया जा सकता।';

  @override
  String memoriesCount(int count) {
    return '$count यादें';
  }

  @override
  String get noMemoriesInCategory => 'इस श्रेणी में अभी तक कोई यादें नहीं हैं';

  @override
  String get addYourFirstMemory => 'अपनी पहली याद जोड़ें';

  @override
  String get firmwareDisconnectUsb => 'USB डिस्कनेक्ट करें';

  @override
  String get firmwareUsbWarning => 'अपडेट के दौरान USB कनेक्शन आपके डिवाइस को नुकसान पहुंचा सकता है।';

  @override
  String get firmwareBatteryRequirement => 'बैटरी 30% से अधिक';

  @override
  String get firmwareEnsureBattery => 'सुनिश्चित करें कि आपके डिवाइस में 30% बैटरी है।';

  @override
  String get firmwareStableConnection => 'स्थिर कनेक्शन';

  @override
  String get firmwareConnectWifi => 'WiFi या सेलुलर से कनेक्ट करें।';

  @override
  String failedToStartUpdate(String error) {
    return 'अपडेट शुरू करने में विफल: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'अपडेट से पहले, सुनिश्चित करें:';

  @override
  String get confirmed => 'पुष्टि की गई!';

  @override
  String get release => 'छोड़ें';

  @override
  String get slideToUpdate => 'अपडेट के लिए स्लाइड करें';

  @override
  String copiedToClipboard(String title) {
    return '$title क्लिपबोर्ड में कॉपी किया गया';
  }

  @override
  String get batteryLevel => 'बैटरी स्तर';

  @override
  String get charging => 'चार्ज हो रहा है';

  @override
  String get productUpdate => 'उत्पाद अपडेट';

  @override
  String get offline => 'ऑफ़लाइन';

  @override
  String get available => 'उपलब्ध';

  @override
  String get unpairDeviceDialogTitle => 'डिवाइस को अनपेयर करें';

  @override
  String get unpairDeviceDialogMessage =>
      'यह डिवाइस को अनपेयर कर देगा ताकि इसे किसी अन्य फोन से कनेक्ट किया जा सके। प्रक्रिया पूरी करने के लिए आपको सेटिंग्स > ब्लूटूथ पर जाना होगा और डिवाइस को भूलना होगा।';

  @override
  String get unpair => 'अनपेयर करें';

  @override
  String get unpairAndForgetDevice => 'अनपेयर करें और डिवाइस भूल जाएं';

  @override
  String get unknownDevice => 'अज्ञात उपकरण';

  @override
  String get unknown => 'अज्ञात';

  @override
  String get productName => 'उत्पाद का नाम';

  @override
  String get serialNumber => 'क्रम संख्या';

  @override
  String get connected => 'कनेक्ट किया गया';

  @override
  String get privacyPolicyTitle => 'गोपनीयता नीति';

  @override
  String get omiSttProvider => 'Omi STT प्रदाता';

  @override
  String labelCopied(String label) {
    return '$label कॉपी किया गया';
  }

  @override
  String get noApiKeysYet => 'अभी तक कोई API कुंजी नहीं है। अपने ऐप के साथ एकीकृत करने के लिए एक बनाएं।';

  @override
  String get createKeyToGetStarted => 'शुरू करने के लिए एक कुंजी बनाएं';

  @override
  String get setWhenConversationsAutoEnd => 'Omi बातचीत समाप्त करने से पहले कितनी देर तक खामोशी का इंतज़ार करता है';

  @override
  String get importDataFromOtherSources => 'अन्य स्रोतों से डेटा आयात करें';

  @override
  String get debugAndDiagnostics => 'डीबग और डायग्नोस्टिक्स';

  @override
  String get autoDeletesAfter3Days => '3 दिनों के बाद स्वतः हट जाता है';

  @override
  String get helpsDiagnoseIssues => 'समस्याओं का निदान करने में मदद करता है';

  @override
  String get exportStartedMessage => 'निर्यात शुरू हो गया। इसमें कुछ सेकंड लग सकते हैं…';

  @override
  String get exportConversationsToJson => 'बातचीत को JSON फ़ाइल में निर्यात करें';

  @override
  String get knowledgeGraphDeletedSuccess => 'ज्ञान ग्राफ सफलतापूर्वक हटा दिया गया';

  @override
  String failedToDeleteGraph(String error) {
    return 'ग्राफ हटाने में विफल: $error';
  }

  @override
  String get connectAiAssistantsToData => 'AI सहायकों को अपने डेटा से कनेक्ट करें';

  @override
  String get realTimeTranscript => 'रीयल-टाइम ट्रांसक्रिप्ट';

  @override
  String get experimental => 'प्रायोगिक';

  @override
  String get transcriptionDiagnostics => 'ट्रांसक्रिप्शन डायग्नोस्टिक्स';

  @override
  String get detailedDiagnosticMessages => 'विस्तृत नैदानिक संदेश';

  @override
  String get followUpQuestions => 'फॉलो-अप प्रश्न';

  @override
  String get suggestQuestionsAfterConversations => 'बातचीत के बाद प्रश्न सुझाएं';

  @override
  String get goalTracker => 'लक्ष्य ट्रैकर';

  @override
  String get trackPersonalGoalsOnHomepage => 'होमपेज पर अपने व्यक्तिगत लक्ष्यों को ट्रैक करें';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'कार्य विवरण खाली नहीं हो सकता';

  @override
  String get saved => 'सहेजा गया';

  @override
  String get overdue => 'विलंबित';

  @override
  String get failedToUpdateDueDate => 'नियत तिथि अपडेट करने में विफल';

  @override
  String get markIncomplete => 'अपूर्ण के रूप में चिह्नित करें';

  @override
  String get editDueDate => 'नियत तिथि संपादित करें';

  @override
  String get setDueDate => 'नियत तारीख सेट करें';

  @override
  String get clearDueDate => 'नियत तिथि साफ़ करें';

  @override
  String get failedToClearDueDate => 'नियत तिथि साफ़ करने में विफल';

  @override
  String get mondayAbbr => 'सोम';

  @override
  String get tuesdayAbbr => 'मंगल';

  @override
  String get wednesdayAbbr => 'बुध';

  @override
  String get thursdayAbbr => 'गुरु';

  @override
  String get fridayAbbr => 'शुक्र';

  @override
  String get saturdayAbbr => 'शनि';

  @override
  String get sundayAbbr => 'रवि';

  @override
  String get howDoesItWork => 'यह कैसे काम करता है?';

  @override
  String get sdCardSyncDescription => 'SD कार्ड सिंक आपकी यादों को SD कार्ड से ऐप में आयात करेगा';

  @override
  String get checksForAudioFiles => 'SD कार्ड पर ऑडियो फाइलों की जांच करता है';

  @override
  String get omiSyncsAudioFiles => 'Omi फिर ऑडियो फाइलों को सर्वर के साथ सिंक करता है';

  @override
  String get serverProcessesAudio => 'सर्वर ऑडियो फाइलों को प्रोसेस करता है और यादें बनाता है';

  @override
  String get youreAllSet => 'आप तैयार हैं!';

  @override
  String get startUsingOmi => 'Omi उपयोग शुरू करें';

  @override
  String get back => 'पीछे';

  @override
  String get keyboardShortcuts => 'कीबोर्ड शॉर्टकट';

  @override
  String get toggleControlBar => 'नियंत्रण पट्टी टॉगल करें';

  @override
  String get pressKeys => 'कुंजियाँ दबाएं…';

  @override
  String get cmdRequired => '⌘ आवश्यक';

  @override
  String get invalidKey => 'अमान्य कुंजी';

  @override
  String get space => 'स्पेस';

  @override
  String get search => 'खोजें';

  @override
  String get searchPlaceholder => 'खोजें';

  @override
  String get untitledConversation => 'शीर्षक रहित बातचीत';

  @override
  String countRemaining(String count) {
    return '$count शेष';
  }

  @override
  String get addGoal => 'लक्ष्य जोड़ें';

  @override
  String get editGoal => 'लक्ष्य संपादित करें';

  @override
  String get icon => 'आइकन';

  @override
  String get goalTitle => 'लक्ष्य शीर्षक';

  @override
  String get current => 'वर्तमान';

  @override
  String get target => 'लक्ष्य';

  @override
  String get saveGoal => 'सहेजें';

  @override
  String get goals => 'लक्ष्य';

  @override
  String get tapToAddGoal => 'लक्ष्य जोड़ने के लिए टैप करें';

  @override
  String welcomeBack(String name) {
    return 'वापसी पर स्वागत है, $name';
  }

  @override
  String get yourConversations => 'आपकी बातचीत';

  @override
  String get reviewAndManageConversations => 'अपनी रिकॉर्ड की गई बातचीत की समीक्षा करें और प्रबंधित करें';

  @override
  String get useMobileAppToCapture => 'ऑडियो कैप्चर करने के लिए अपने मोबाइल ऐप का उपयोग करें';

  @override
  String get showAll => 'सभी दिखाएं →';

  @override
  String get noTasksForToday => 'आज के लिए कोई कार्य नहीं।\nअधिक कार्यों के लिए Omi से पूछें या मैन्युअल रूप से बनाएं।';

  @override
  String get dailyScore => 'दैनिक स्कोर';

  @override
  String get searchResults => 'खोज परिणाम';

  @override
  String get actionItems => 'कार्य';

  @override
  String get tasksToday => 'आज';

  @override
  String get tasksTomorrow => 'कल';

  @override
  String get tasksNoDeadline => 'कोई समय सीमा नहीं';

  @override
  String get tasksLater => 'बाद में';

  @override
  String get loadingTasks => 'कार्य लोड हो रहे हैं…';

  @override
  String get tasks => 'कार्य';

  @override
  String get swipeTasksToIndent => 'इंडेंट करने के लिए कार्यों को स्वाइप करें, श्रेणियों के बीच खींचें';

  @override
  String get create => 'बनाएं';

  @override
  String get noTasksYet => 'अभी तक कोई कार्य नहीं';

  @override
  String get tasksFromConversationsWillAppear =>
      'आपकी बातचीत से कार्य यहां दिखाई देंगे।\nमैन्युअल रूप से एक जोड़ने के लिए बनाएं पर क्लिक करें।';

  @override
  String get monthJan => 'जन';

  @override
  String get monthFeb => 'फ़र';

  @override
  String get monthMar => 'मार्च';

  @override
  String get monthApr => 'अप्रै';

  @override
  String get monthMay => 'मई';

  @override
  String get monthJun => 'जून';

  @override
  String get monthJul => 'जुल';

  @override
  String get monthAug => 'अग';

  @override
  String get monthSep => 'सित';

  @override
  String get monthOct => 'अक्टू';

  @override
  String get monthNov => 'नव';

  @override
  String get monthDec => 'दिस';

  @override
  String get timePM => 'PM';

  @override
  String get timeAM => 'AM';

  @override
  String get actionItemUpdatedSuccessfully => 'कार्य सफलतापूर्वक अपडेट किया गया';

  @override
  String get actionItemCreatedSuccessfully => 'कार्य सफलतापूर्वक बनाया गया';

  @override
  String get actionItemDeletedSuccessfully => 'कार्य सफलतापूर्वक हटाया गया';

  @override
  String get deleteActionItem => 'कार्य हटाएं';

  @override
  String get deleteActionItemConfirmation => 'यह कार्य हटाएं? यह पूर्ववत नहीं किया जा सकता।';

  @override
  String get enterActionItemDescription => 'कार्य विवरण दर्ज करें';

  @override
  String get markAsCompleted => 'पूर्ण के रूप में चिह्नित करें';

  @override
  String get setDueDateAndTime => 'नियत तारीख और समय सेट करें';

  @override
  String get reloadingApps => 'ऐप्स फिर से लोड हो रहे हैं…';

  @override
  String get loadingApps => 'ऐप्स लोड हो रहे हैं…';

  @override
  String get browseInstallCreateApps => 'ऐप्स ब्राउज़, इंस्टॉल और बनाएं';

  @override
  String get all => 'सभी';

  @override
  String get open => 'खोलें';

  @override
  String get install => 'इंस्टॉल करें';

  @override
  String get noAppsAvailable => 'कोई ऐप उपलब्ध नहीं';

  @override
  String get unableToLoadApps => 'ऐप्स लोड करने में असमर्थ';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'अपनी खोज शर्तों या फ़िल्टर को समायोजित करने का प्रयास करें';

  @override
  String get checkBackLaterForNewApps => 'नए ऐप्स के लिए बाद में जांचें';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'कृपया अपना इंटरनेट कनेक्शन जांचें और फिर से प्रयास करें';

  @override
  String get createNewApp => 'नया ऐप बनाएं';

  @override
  String get buildSubmitCustomOmiApp => 'अपना कस्टम Omi ऐप बनाएं और सबमिट करें';

  @override
  String get submittingYourApp => 'आपका ऐप सबमिट किया जा रहा है…';

  @override
  String get preparingFormForYou => 'आपके लिए फॉर्म तैयार किया जा रहा है…';

  @override
  String get appDetails => 'ऐप विवरण';

  @override
  String get paymentDetails => 'भुगतान विवरण';

  @override
  String get previewAndScreenshots => 'पूर्वावलोकन और स्क्रीनशॉट';

  @override
  String get appCapabilities => 'ऐप क्षमताएं';

  @override
  String get aiPrompts => 'AI संकेत';

  @override
  String get chatPrompt => 'चैट संकेत';

  @override
  String get chatPromptPlaceholder =>
      'आप एक शानदार ऐप हैं, आपका काम उपयोगकर्ता के प्रश्नों का उत्तर देना और उन्हें अच्छा महसूस कराना है…';

  @override
  String get conversationPrompt => 'बातचीत प्रॉम्प्ट';

  @override
  String get conversationPromptPlaceholder => 'आप एक शानदार ऐप हैं, आपको बातचीत का प्रतिलेख और सारांश दिया जाएगा…';

  @override
  String get notificationScopes => 'सूचना श्रेणियां';

  @override
  String get appPrivacyAndTerms => 'ऐप गोपनीयता और शर्तें';

  @override
  String get makeMyAppPublic => 'मेरे ऐप को सार्वजनिक बनाएं';

  @override
  String get submitAppTermsAgreement =>
      'इस ऐप को सबमिट करके, मैं Omi AI की सेवा की शर्तों और गोपनीयता नीति से सहमत हूं';

  @override
  String get submitApp => 'ऐप सबमिट करें';

  @override
  String get needHelpGettingStarted => 'शुरू करने में मदद चाहिए?';

  @override
  String get clickHereForAppBuildingGuides => 'ऐप निर्माण गाइड और दस्तावेज़ीकरण के लिए यहां क्लिक करें';

  @override
  String get submitAppQuestion => 'ऐप सबमिट करें?';

  @override
  String get submitAppPublicDescription =>
      'आपके ऐप की समीक्षा की जाएगी और इसे सार्वजनिक किया जाएगा। आप इसे तुरंत उपयोग करना शुरू कर सकते हैं, यहां तक कि समीक्षा के दौरान भी!';

  @override
  String get submitAppPrivateDescription =>
      'आपके ऐप की समीक्षा की जाएगी और इसे आपके लिए निजी तौर पर उपलब्ध कराया जाएगा। आप इसे तुरंत उपयोग करना शुरू कर सकते हैं, यहां तक कि समीक्षा के दौरान भी!';

  @override
  String get startEarning => 'कमाई शुरू करें! 💰';

  @override
  String get connectStripeOrPayPal => 'अपने ऐप के लिए भुगतान प्राप्त करने के लिए Stripe या PayPal कनेक्ट करें।';

  @override
  String get connectNow => 'अभी कनेक्ट करें';

  @override
  String get installsCount => 'इंस्टॉल';

  @override
  String get uninstallApp => 'ऐप अनइंस्टॉल करें';

  @override
  String get subscribe => 'सदस्यता लें';

  @override
  String get dataAccessNotice => 'डेटा एक्सेस सूचना';

  @override
  String get dataAccessWarning =>
      'यह ऐप आपके डेटा तक पहुंच बनाएगा। Omi AI इस बात के लिए जिम्मेदार नहीं है कि इस ऐप द्वारा आपके डेटा का उपयोग, संशोधन या हटाया कैसे जाता है';

  @override
  String get installApp => 'ऐप इंस्टॉल करें';

  @override
  String get betaTesterNotice =>
      'आप इस ऐप के लिए बीटा परीक्षक हैं। यह अभी तक सार्वजनिक नहीं है। स्वीकृत होने के बाद यह सार्वजनिक हो जाएगा।';

  @override
  String get appUnderReviewOwner =>
      'आपका ऐप समीक्षाधीन है और केवल आपके लिए दृश्यमान है। स्वीकृत होने के बाद यह सार्वजनिक हो जाएगा।';

  @override
  String get appRejectedNotice =>
      'आपका ऐप अस्वीकार कर दिया गया है। कृपया ऐप विवरण अपडेट करें और समीक्षा के लिए पुनः सबमिट करें।';

  @override
  String get setupSteps => 'सेटअप चरण';

  @override
  String get setupInstructions => 'सेटअप निर्देश';

  @override
  String get integrationInstructions => 'एकीकरण निर्देश';

  @override
  String get preview => 'पूर्वावलोकन';

  @override
  String get aboutTheApp => 'ऐप के बारे में';

  @override
  String get chatPersonality => 'चैट व्यक्तित्व';

  @override
  String get ratingsAndReviews => 'रेटिंग और समीक्षाएं';

  @override
  String get noRatings => 'कोई रेटिंग नहीं';

  @override
  String ratingsCount(String count) {
    return '$count+ रेटिंग';
  }

  @override
  String get errorActivatingApp => 'ऐप सक्रिय करने में त्रुटि';

  @override
  String get integrationSetupRequired => 'यदि यह एक एकीकरण ऐप है, तो सुनिश्चित करें कि सेटअप पूर्ण हो गया है।';

  @override
  String get installed => 'इंस्टॉल';

  @override
  String get appIdLabel => 'ऐप ID';

  @override
  String get appNameLabel => 'ऐप का नाम';

  @override
  String get appNamePlaceholder => 'मेरा शानदार ऐप';

  @override
  String get pleaseEnterAppName => 'कृपया ऐप का नाम दर्ज करें';

  @override
  String get categoryLabel => 'श्रेणी';

  @override
  String get selectCategory => 'श्रेणी चुनें';

  @override
  String get descriptionLabel => 'विवरण';

  @override
  String get appDescriptionPlaceholder => 'मेरा शानदार ऐप एक बेहतरीन ऐप है जो अद्भुत काम करता है। यह सबसे अच्छा ऐप है!';

  @override
  String get pleaseProvideValidDescription => 'कृपया एक मान्य विवरण प्रदान करें';

  @override
  String get appPricingLabel => 'ऐप मूल्य निर्धारण';

  @override
  String get noneSelected => 'कुछ नहीं चुना गया';

  @override
  String get appIdCopiedToClipboard => 'ऐप ID क्लिपबोर्ड पर कॉपी की गई';

  @override
  String get appCategoryModalTitle => 'ऐप श्रेणी';

  @override
  String get pricingFree => 'मुफ़्त';

  @override
  String get pricingPaid => 'सशुल्क';

  @override
  String get loadingCapabilities => 'क्षमताएं लोड हो रही हैं…';

  @override
  String get filterInstalled => 'इंस्टॉल किया गया';

  @override
  String get filterMyApps => 'मेरे ऐप्स';

  @override
  String get clearSelection => 'चयन साफ़ करें';

  @override
  String get filterCategory => 'श्रेणी';

  @override
  String get rating4PlusStars => '4+ सितारे';

  @override
  String get rating3PlusStars => '3+ सितारे';

  @override
  String get rating2PlusStars => '2+ सितारे';

  @override
  String get rating1PlusStars => '1+ सितारा';

  @override
  String get filterRating => 'रेटिंग';

  @override
  String get filterCapabilities => 'क्षमताएं';

  @override
  String get noNotificationScopesAvailable => 'कोई सूचना स्कोप उपलब्ध नहीं हैं';

  @override
  String get popularApps => 'लोकप्रिय ऐप्स';

  @override
  String get pleaseProvidePrompt => 'कृपया एक प्रॉम्प्ट प्रदान करें';

  @override
  String chatWithAppName(String appName) {
    return '$appName के साथ चैट';
  }

  @override
  String get defaultAiAssistant => 'डिफ़ॉल्ट AI सहायक';

  @override
  String get readyToChat => '✨ चैट के लिए तैयार!';

  @override
  String get connectionNeeded => '🌐 कनेक्शन की आवश्यकता है';

  @override
  String get checkInternetConnection => 'कृपया अपना इंटरनेट कनेक्शन जांचें';

  @override
  String get wasThisHelpful => 'क्या यह सहायक था?';

  @override
  String get thankYouForFeedback => 'आपकी प्रतिक्रिया के लिए धन्यवाद!';

  @override
  String get maxFilesUploadError => 'आप एक बार में केवल 4 फ़ाइलें अपलोड कर सकते हैं';

  @override
  String get attachedFiles => '📎 संलग्न फ़ाइलें';

  @override
  String get takePhoto => 'फोटो लें';

  @override
  String get captureWithCamera => 'कैमरे से कैप्चर करें';

  @override
  String get selectImages => 'छवियाँ चुनें';

  @override
  String get chooseFromGallery => 'गैलरी से चुनें';

  @override
  String get selectFile => 'एक फ़ाइल चुनें';

  @override
  String get chooseAnyFileType => 'कोई भी फ़ाइल प्रकार चुनें';

  @override
  String get cannotReportOwnMessages => 'आप अपने स्वयं के संदेश रिपोर्ट नहीं कर सकते';

  @override
  String get messageReportedSuccessfully => '✅ संदेश सफलतापूर्वक रिपोर्ट किया गया';

  @override
  String get confirmReportMessage => 'इस संदेश की रिपोर्ट करें?';

  @override
  String get selectChatAssistant => 'चैट सहायक चुनें';

  @override
  String get enableMoreApps => 'अधिक ऐप्स सक्षम करें';

  @override
  String get chatCleared => 'चैट साफ़ की गई';

  @override
  String get clearChatTitle => 'चैट साफ़ करें?';

  @override
  String get confirmClearChat => 'यह चैट साफ़ करें? यह पूर्ववत नहीं किया जा सकता।';

  @override
  String get copy => 'कॉपी करें';

  @override
  String get share => 'शेयर करें';

  @override
  String get report => 'रिपोर्ट करें';

  @override
  String get microphonePermissionRequired => 'वॉयस रिकॉर्डिंग के लिए माइक्रोफ़ोन अनुमति आवश्यक है।';

  @override
  String get microphonePermissionDenied =>
      'माइक्रोफ़ोन अनुमति अस्वीकार। कृपया सिस्टम प्राथमिकताएं > गोपनीयता और सुरक्षा > माइक्रोफ़ोन में अनुमति दें।';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'माइक्रोफ़ोन अनुमति जांचने में विफल: $error';
  }

  @override
  String get failedToTranscribeAudio => 'ऑडियो ट्रांसक्राइब करने में विफल';

  @override
  String get transcribing => 'ट्रांसक्राइब कर रहा है…';

  @override
  String get discardedConversation => 'रद्द की गई बातचीत';

  @override
  String get at => 'पर';

  @override
  String get from => 'से';

  @override
  String get copied => 'कॉपी किया गया';

  @override
  String get copyLink => 'लिंक कॉपी करें';

  @override
  String get hideTranscript => 'ट्रांसक्रिप्ट छुपाएं';

  @override
  String get viewTranscript => 'ट्रांसक्रिप्ट देखें';

  @override
  String get conversationDetails => 'बातचीत विवरण';

  @override
  String get transcript => 'ट्रांसक्रिप्ट';

  @override
  String segmentsCount(int count) {
    return '$count खंड';
  }

  @override
  String get noTranscriptAvailable => 'कोई ट्रांसक्रिप्ट उपलब्ध नहीं';

  @override
  String get noTranscriptMessage => 'इस बातचीत में ट्रांसक्रिप्ट नहीं है।';

  @override
  String get conversationUrlCouldNotBeGenerated => 'बातचीत URL बनाया नहीं जा सका।';

  @override
  String get failedToGenerateConversationLink => 'बातचीत लिंक बनाने में विफल';

  @override
  String get failedToGenerateShareLink => 'साझा करने का लिंक बनाने में विफल';

  @override
  String get reloadingConversations => 'बातचीत को फिर से लोड किया जा रहा है…';

  @override
  String get user => 'उपयोगकर्ता';

  @override
  String get starred => 'तारांकित';

  @override
  String get date => 'तारीख';

  @override
  String get noResultsFound => 'कोई परिणाम नहीं मिला';

  @override
  String get tryAdjustingSearchTerms => 'अपने खोज शब्दों को समायोजित करने का प्रयास करें';

  @override
  String get starConversationsToFindQuickly => 'बातचीत को तारांकित करें ताकि उन्हें यहां जल्दी से खोज सकें';

  @override
  String noConversationsOnDate(String date) {
    return '$date को कोई बातचीत नहीं';
  }

  @override
  String get trySelectingDifferentDate => 'एक अलग तारीख चुनने का प्रयास करें';

  @override
  String get conversations => 'बातचीत';

  @override
  String get chat => 'चैट';

  @override
  String get actions => 'क्रियाएं';

  @override
  String get syncAvailable => 'सिंक उपलब्ध है';

  @override
  String get referAFriend => 'किसी मित्र को संदर्भित करें';

  @override
  String get help => 'सहायता';

  @override
  String get pro => 'प्रो';

  @override
  String get upgradeToPro => 'Omi Pro में अपग्रेड करें';

  @override
  String get getOmiDevice => 'Omi डिवाइस प्राप्त करें';

  @override
  String get loadingMemories => 'यादें लोड हो रही हैं…';

  @override
  String get allMemories => 'सभी यादें';

  @override
  String get aboutYou => 'आपके बारे में';

  @override
  String get manual => 'मैन्युअल';

  @override
  String get loadingYourMemories => 'आपकी यादें लोड हो रही हैं…';

  @override
  String get createYourFirstMemory => 'शुरू करने के लिए अपनी पहली याद बनाएं';

  @override
  String get tryAdjustingFilter => 'अपनी खोज या फ़िल्टर समायोजित करने का प्रयास करें';

  @override
  String get whatWouldYouLikeToRemember => 'आप क्या याद रखना चाहेंगे?';

  @override
  String get category => 'श्रेणी';

  @override
  String get public => 'सार्वजनिक';

  @override
  String get transcriptEditLimitReached => 'इस ट्रांसक्रिप्ट की संपादन सीमा पूरी हो गई है। आपका बदलाव सहेजा नहीं गया।';

  @override
  String get failedToSaveCheckConnection => 'सहेजने में विफल। कृपया अपना कनेक्शन जांचें।';

  @override
  String get createMemory => 'स्मृति बनाएं';

  @override
  String get deleteMemoryConfirmation => 'यह याद हटाएं? यह पूर्ववत नहीं किया जा सकता।';

  @override
  String get makePrivate => 'निजी बनाएं';

  @override
  String get total => 'कुल';

  @override
  String get makeAllMemoriesPrivate => 'सभी यादों को निजी बनाएं';

  @override
  String get makeAllMemoriesPublic => 'सभी यादों को सार्वजनिक बनाएं';

  @override
  String get permanentlyRemoveAllMemories => 'Omi से सभी यादों को स्थायी रूप से हटाएं';

  @override
  String get allMemoriesAreNowPrivate => 'सभी यादें अब निजी हैं';

  @override
  String get allMemoriesAreNowPublic => 'सभी यादें अब सार्वजनिक हैं';

  @override
  String get clearOmisMemory => 'Omi की स्मृति साफ़ करें';

  @override
  String clearMemoryConfirmation(int count) {
    return 'सभी $count यादें हट जाएंगी। यह पूर्ववत नहीं किया जा सकता।';
  }

  @override
  String get omisMemoryCleared => 'आपके बारे में Omi की स्मृति साफ़ कर दी गई है';

  @override
  String get welcomeToOmi => 'Omi में आपका स्वागत है';

  @override
  String get continueWithApple => 'Apple के साथ जारी रखें';

  @override
  String get continueWithGoogle => 'Google के साथ जारी रखें';

  @override
  String get byContinuingYouAgree => 'जारी रखने से, आप हमारी ';

  @override
  String get termsOfService => 'सेवा की शर्तों';

  @override
  String get and => ' और ';

  @override
  String get dataAndPrivacy => 'डेटा और गोपनीयता';

  @override
  String get secureAuthViaAppleId => 'Apple ID के माध्यम से सुरक्षित प्रमाणीकरण';

  @override
  String get secureAuthViaGoogleAccount => 'Google खाते के माध्यम से सुरक्षित प्रमाणीकरण';

  @override
  String get whatWeCollect => 'हम क्या एकत्र करते हैं';

  @override
  String get dataCollectionMessage =>
      'जारी रखने से, आपकी बातचीत, रिकॉर्डिंग और व्यक्तिगत जानकारी AI-संचालित अंतर्दृष्टि प्रदान करने और सभी ऐप सुविधाओं को सक्षम करने के लिए हमारे सर्वर पर सुरक्षित रूप से संग्रहीत की जाएगी।';

  @override
  String get dataProtection => 'डेटा सुरक्षा';

  @override
  String get yourDataIsProtected => 'आपका डेटा सुरक्षित है और हमारी ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'कृपया अपनी प्राथमिक भाषा चुनें';

  @override
  String get chooseYourLanguage => 'अपनी भाषा चुनें';

  @override
  String get searchLanguages => 'भाषाएं खोजें';

  @override
  String get selectALanguage => 'एक भाषा चुनें';

  @override
  String get tryDifferentSearchTerm => 'एक अलग खोज शब्द आज़माएं';

  @override
  String get pleaseEnterYourName => 'कृपया अपना नाम दर्ज करें';

  @override
  String get nameMustBeAtLeast2Characters => 'नाम कम से कम 2 वर्णों का होना चाहिए';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'हमें बताएं कि आप कैसे संबोधित होना पसंद करेंगे। यह आपके Omi अनुभव को वैयक्तिकृत करने में मदद करता है।';

  @override
  String charactersCount(int count) {
    return '$count वर्ण';
  }

  @override
  String get microphoneAccess => 'माइक्रोफ़ोन एक्सेस';

  @override
  String get recordAudioConversations => 'ऑडियो वार्तालाप रिकॉर्ड करें';

  @override
  String get screenRecording => 'स्क्रीन रिकॉर्डिंग';

  @override
  String get captureSystemAudioFromMeetings => 'मीटिंग से सिस्टम ऑडियो कैप्चर करें';

  @override
  String get screenRecordingDescription =>
      'Omi को आपके ब्राउज़र-आधारित मीटिंग से सिस्टम ऑडियो कैप्चर करने के लिए स्क्रीन रिकॉर्डिंग अनुमति की आवश्यकता है।';

  @override
  String get accessibility => 'पहुंच-योग्यता';

  @override
  String get detectBrowserBasedMeetings => 'ब्राउज़र-आधारित मीटिंग का पता लगाएं';

  @override
  String get accessibilityDescription =>
      'Omi को यह पता लगाने के लिए पहुंच-योग्यता अनुमति की आवश्यकता है कि आप अपने ब्राउज़र में Zoom, Meet, या Teams मीटिंग में कब शामिल होते हैं।';

  @override
  String get pleaseWait => 'कृपया प्रतीक्षा करें…';

  @override
  String get joinTheCommunity => 'समुदाय में शामिल हों!';

  @override
  String get loadingProfile => 'प्रोफ़ाइल लोड हो रही है…';

  @override
  String get profileSettings => 'प्रोफ़ाइल सेटिंग्स';

  @override
  String get noEmailSet => 'कोई ईमेल सेट नहीं है';

  @override
  String get userIdCopiedToClipboard => 'उपयोगकर्ता ID कॉपी की गई';

  @override
  String get yourInformation => 'आपकी जानकारी';

  @override
  String get setYourName => 'अपना नाम सेट करें';

  @override
  String get changeYourName => 'अपना नाम बदलें';

  @override
  String get voiceAndPeople => 'आवाज़ और लोग';

  @override
  String get teachOmiYourVoice => 'Omi को अपनी आवाज सिखाएं';

  @override
  String get tellOmiWhoSaidIt => 'Omi को बताएं कि किसने कहा 🗣️';

  @override
  String get payment => 'भुगतान';

  @override
  String get addOrChangeYourPaymentMethod => 'भुगतान विधि जोड़ें या बदलें';

  @override
  String get preferences => 'प्राथमिकताएँ';

  @override
  String get helpImproveOmiBySharing => 'गुमनाम विश्लेषण डेटा साझा करके Omi को बेहतर बनाने में मदद करें';

  @override
  String get deleteAccount => 'खाता हटाएं';

  @override
  String get deleteYourAccountAndAllData => 'अपना खाता और सभी डेटा हटाएं';

  @override
  String get clearLogs => 'लॉग साफ़ करें';

  @override
  String get debugLogsCleared => 'डीबग लॉग साफ़ किए गए';

  @override
  String get exportConversations => 'बातचीत निर्यात करें';

  @override
  String get exportAllConversationsToJson => 'अपनी सभी बातचीत को JSON फ़ाइल में निर्यात करें।';

  @override
  String get conversationsExportStarted =>
      'बातचीत निर्यात शुरू हुआ। इसमें कुछ सेकंड लग सकते हैं, कृपया प्रतीक्षा करें।';

  @override
  String get mcpDescription =>
      'अपनी यादों और बातचीत को पढ़ने, खोजने और प्रबंधित करने के लिए Omi को अन्य अनुप्रयोगों से कनेक्ट करने के लिए। शुरू करने के लिए एक कुंजी बनाएं।';

  @override
  String get apiKeys => 'API कुंजियाँ';

  @override
  String errorLabel(String error) {
    return 'त्रुटि: $error';
  }

  @override
  String get noApiKeysFound => 'कोई API कुंजी नहीं मिली। शुरू करने के लिए एक बनाएं।';

  @override
  String get advancedSettings => 'उन्नत सेटिंग्स';

  @override
  String get triggersWhenNewConversationCreated => 'जब एक नई बातचीत बनाई जाती है तो ट्रिगर होता है।';

  @override
  String get triggersWhenNewTranscriptReceived => 'जब एक नया ट्रांसक्रिप्ट प्राप्त होता है तो ट्रिगर होता है।';

  @override
  String get realtimeAudioBytes => 'रियल-टाइम ऑडियो बाइट्स';

  @override
  String get triggersWhenAudioBytesReceived => 'जब ऑडियो बाइट्स प्राप्त होते हैं तो ट्रिगर होता है।';

  @override
  String get everyXSeconds => 'हर x सेकंड';

  @override
  String get triggersWhenDaySummaryGenerated => 'जब दिन का सारांश जेनरेट होता है तो ट्रिगर होता है।';

  @override
  String get tryLatestExperimentalFeatures => 'Omi टीम की नवीनतम प्रायोगिक सुविधाएं आज़माएं।';

  @override
  String get transcriptionServiceDiagnosticStatus => 'ट्रांसक्रिप्शन सेवा डायग्नोस्टिक स्थिति';

  @override
  String get enableDetailedDiagnosticMessages => 'ट्रांसक्रिप्शन सेवा से विस्तृत डायग्नोस्टिक संदेश सक्षम करें';

  @override
  String get autoCreateAndTagNewSpeakers => 'नए वक्ताओं को स्वचालित रूप से बनाएं और टैग करें';

  @override
  String get automaticallyCreateNewPerson =>
      'जब ट्रांसक्रिप्ट में एक नाम का पता चलता है तो स्वचालित रूप से एक नया व्यक्ति बनाएं।';

  @override
  String get pilotFeatures => 'पायलट सुविधाएं';

  @override
  String get pilotFeaturesDescription => 'ये सुविधाएं परीक्षण हैं और समर्थन की गारंटी नहीं है।';

  @override
  String get suggestFollowUpQuestion => 'फॉलो-अप प्रश्न सुझाएं';

  @override
  String get saveSettings => 'सेटिंग्स सहेजें';

  @override
  String get syncingDeveloperSettings => 'डेवलपर सेटिंग्स सिंक हो रही हैं…';

  @override
  String get summary => 'सारांश';

  @override
  String get auto => 'स्वचालित';

  @override
  String get noSummaryForApp => 'इस ऐप के लिए कोई सारांश उपलब्ध नहीं है। बेहतर परिणामों के लिए कोई अन्य ऐप आज़माएं।';

  @override
  String get tryAnotherApp => 'दूसरा ऐप आज़माएं';

  @override
  String generatedBy(String appName) {
    return '$appName द्वारा उत्पन्न';
  }

  @override
  String get overview => 'अवलोकन';

  @override
  String get otherAppResults => 'अन्य ऐप परिणाम';

  @override
  String get unknownApp => 'अज्ञात ऐप';

  @override
  String get noSummaryAvailable => 'कोई सारांश उपलब्ध नहीं';

  @override
  String get conversationNoSummaryYet => 'इस बातचीत का अभी तक कोई सारांश नहीं है।';

  @override
  String get chooseSummarizationApp => 'सारांश ऐप चुनें';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName को डिफ़ॉल्ट सारांश ऐप के रूप में सेट किया गया';
  }

  @override
  String get letOmiChooseAutomatically => 'Omi को स्वचालित रूप से सर्वोत्तम ऐप चुनने दें';

  @override
  String get deleteConversationConfirmation => 'यह बातचीत हटाएं? यह पूर्ववत नहीं किया जा सकता।';

  @override
  String get conversationDeleted => 'बातचीत हटा दी गई';

  @override
  String get generatingLink => 'लिंक बनाया जा रहा है…';

  @override
  String get editConversation => 'बातचीत संपादित करें';

  @override
  String get conversationLinkCopiedToClipboard => 'बातचीत लिंक क्लिपबोर्ड पर कॉपी किया गया';

  @override
  String get conversationTranscriptCopiedToClipboard => 'बातचीत प्रतिलेख क्लिपबोर्ड पर कॉपी किया गया';

  @override
  String get editConversationDialogTitle => 'बातचीत संपादित करें';

  @override
  String get changeTheConversationTitle => 'बातचीत शीर्षक बदलें';

  @override
  String get conversationTitle => 'बातचीत शीर्षक';

  @override
  String get enterConversationTitle => 'बातचीत शीर्षक दर्ज करें…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'बातचीत शीर्षक सफलतापूर्वक अपडेट किया गया';

  @override
  String get failedToUpdateConversationTitle => 'बातचीत शीर्षक अपडेट करने में विफल';

  @override
  String get errorUpdatingConversationTitle => 'बातचीत शीर्षक अपडेट करने में त्रुटि';

  @override
  String get settingUp => 'सेट अप हो रहा है…';

  @override
  String get startYourFirstRecording => 'अपनी पहली रिकॉर्डिंग शुरू करें';

  @override
  String get preparingSystemAudioCapture => 'सिस्टम ऑडियो कैप्चर तैयार हो रहा है';

  @override
  String get reconnecting => 'फिर से कनेक्ट हो रहा है…';

  @override
  String get recordingActive => 'रिकॉर्डिंग सक्रिय';

  @override
  String get startRecording => 'रिकॉर्डिंग शुरू करें';

  @override
  String resumingInCountdown(String countdown) {
    return '${countdown}s में फिर से शुरू हो रहा है…';
  }

  @override
  String get tapPlayToResume => 'फिर से शुरू करने के लिए प्ले पर टैप करें';

  @override
  String get listeningForAudio => 'ऑडियो सुन रहे हैं…';

  @override
  String get preparingAudioCapture => 'ऑडियो कैप्चर तैयार हो रहा है';

  @override
  String get clickToBeginRecording => 'रिकॉर्डिंग शुरू करने के लिए क्लिक करें';

  @override
  String get translated => 'अनुवादित';

  @override
  String get liveTranscript => 'लाइव ट्रांसक्रिप्ट';

  @override
  String segmentsSingular(String count) {
    return '$count खंड';
  }

  @override
  String segmentsPlural(String count) {
    return '$count खंड';
  }

  @override
  String get paused => 'रोका गया';

  @override
  String get initializing => 'आरंभ हो रहा है…';

  @override
  String get recording => 'रिकॉर्ड कर रहे हैं';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'माइक्रोफ़ोन बदला गया। ${countdown}s में फिर से शुरू हो रहा है';
  }

  @override
  String get clickPlayToResumeOrStop => 'फिर से शुरू करने के लिए प्ले पर या समाप्त करने के लिए स्टॉप पर क्लिक करें';

  @override
  String get settingUpSystemAudioCapture => 'सिस्टम ऑडियो कैप्चर सेट अप हो रहा है';

  @override
  String get clickToBeginRecordingSystemAudio => 'सिस्टम ऑडियो रिकॉर्डिंग शुरू करने के लिए क्लिक करें';

  @override
  String get you => 'आप';

  @override
  String speakerWithId(String speakerId) {
    return 'स्पीकर $speakerId';
  }

  @override
  String get translatedByOmi => 'Omi द्वारा अनुवादित';

  @override
  String get backToConversations => 'बातचीत पर वापस जाएं';

  @override
  String get systemAudio => 'सिस्टम';

  @override
  String get mic => 'माइक';

  @override
  String audioInputSetTo(String deviceName) {
    return 'ऑडियो इनपुट $deviceName पर सेट किया गया';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'ऑडियो डिवाइस बदलने में त्रुटि: $error';
  }

  @override
  String get selectAudioInput => 'ऑडियो इनपुट चुनें';

  @override
  String get loadingDevices => 'डिवाइस लोड हो रहे हैं…';

  @override
  String get settingsHeader => 'सेटिंग्स';

  @override
  String get plansAndBilling => 'योजनाएं और बिलिंग';

  @override
  String get calendarIntegration => 'कैलेंडर एकीकरण';

  @override
  String get dailySummary => 'दैनिक सारांश';

  @override
  String get developer => 'डेवलपर';

  @override
  String get about => 'के बारे में';

  @override
  String get selectTime => 'समय चुनें';

  @override
  String get accountGroup => 'खाता';

  @override
  String get signOutQuestion => 'साइन आउट करें?';

  @override
  String get signOutConfirmation =>
      'अपनी बातचीत देखने के लिए आपको फिर से साइन इन करना होगा। आपका पेयर किया गया डिवाइस और ऐप की पसंद इस फ़ोन पर बनी रहेंगी।';

  @override
  String get customVocabularyHeader => 'कस्टम शब्दावली';

  @override
  String get addWordsDescription => 'ऐसे शब्द जोड़ें जिन्हें Omi ट्रांसक्रिप्शन के दौरान पहचाननी चाहिए।';

  @override
  String get enterWordsHint => 'शब्द दर्ज करें (कॉमा से अलग)';

  @override
  String get dailySummaryHeader => 'दैनिक सारांश';

  @override
  String get dailySummaryTitle => 'दैनिक सारांश';

  @override
  String get dailySummaryDescription => 'अपने दिन की बातचीत का एक व्यक्तिगत सारांश सूचना के रूप में प्राप्त करें।';

  @override
  String get deliveryTime => 'डिलीवरी समय';

  @override
  String get subscription => 'सदस्यता';

  @override
  String get viewPlansAndUsage => 'योजनाएं और उपयोग देखें';

  @override
  String get viewPlansDescription => 'अपनी सदस्यता प्रबंधित करें और उपयोग आँकड़े देखें';

  @override
  String get addOrChangePaymentMethod => 'अपनी भुगतान विधि जोड़ें या बदलें';

  @override
  String get displayOptions => 'प्रदर्शन विकल्प';

  @override
  String get showMeetingsInMenuBar => 'मेनू बार में मीटिंग दिखाएं';

  @override
  String get displayUpcomingMeetingsDescription => 'मेनू बार में आगामी मीटिंग दिखाएं';

  @override
  String get showEventsWithoutParticipants => 'प्रतिभागियों के बिना इवेंट दिखाएं';

  @override
  String get includePersonalEventsDescription => 'उपस्थित लोगों के बिना व्यक्तिगत इवेंट शामिल करें';

  @override
  String get upcomingMeetings => 'आगामी बैठकें';

  @override
  String get checkingNext7Days => 'अगले 7 दिनों की जांच';

  @override
  String get shortcuts => 'शॉर्टकट';

  @override
  String get shortcutChangeInstruction => 'इसे बदलने के लिए शॉर्टकट पर क्लिक करें। रद्द करने के लिए Escape दबाएं।';

  @override
  String get importDataDescription => 'अन्य स्रोतों से डेटा आयात करें';

  @override
  String get exportConversationsDescription => 'वार्तालाप JSON में निर्यात करें';

  @override
  String get exportingConversations => 'बातचीत निर्यात हो रही है…';

  @override
  String get deleteKnowledgeGraphQuestion => 'ज्ञान ग्राफ हटाएं?';

  @override
  String get connectOmiWithAI => 'Omi को AI सहायकों से कनेक्ट करें';

  @override
  String get noAPIKeys => 'कोई API कुंजी नहीं। शुरू करने के लिए एक बनाएं।';

  @override
  String get autoCreateWhenDetected => 'नाम का पता चलने पर स्वतः बनाएं';

  @override
  String get trackPersonalGoals => 'होमपेज पर व्यक्तिगत लक्ष्यों को ट्रैक करें';

  @override
  String get endpointURL => 'एंडपॉइंट URL';

  @override
  String get links => 'लिंक';

  @override
  String get discordMemberCount => 'Discord पर 8000+ सदस्य';

  @override
  String get userInformation => 'उपयोगकर्ता जानकारी';

  @override
  String get capabilities => 'क्षमताएं';

  @override
  String get previewScreenshots => 'स्क्रीनशॉट पूर्वावलोकन';

  @override
  String get holdOnPreparingForm => 'रुकिए, हम आपके लिए फॉर्म तैयार कर रहे हैं';

  @override
  String get bySubmittingYouAgreeToOmi => 'सबमिट करके, आप Omi की ';

  @override
  String get termsAndPrivacyPolicy => 'शर्तें और गोपनीयता नीति';

  @override
  String get helpsDiagnoseIssuesAutoDeletes =>
      'समस्याओं का निदान करने में मदद करता है। 3 दिनों के बाद स्वचालित रूप से हटा दिया जाता है।';

  @override
  String get manageYourApp => 'अपना ऐप प्रबंधित करें';

  @override
  String get updatingYourApp => 'आपका ऐप अपडेट हो रहा है';

  @override
  String get fetchingYourAppDetails => 'आपके ऐप का विवरण प्राप्त हो रहा है';

  @override
  String get updateAppQuestion => 'ऐप अपडेट करें?';

  @override
  String get updateAppConfirmation => 'हमारी टीम की समीक्षा के बाद परिवर्तन लाइव होंगे।';

  @override
  String get updateApp => 'ऐप अपडेट करें';

  @override
  String get createAndSubmitNewApp => 'नया ऐप बनाएं और सबमिट करें';

  @override
  String appsCount(String count) {
    return 'ऐप्स ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'निजी ऐप्स ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'सार्वजनिक ऐप्स ($count)';
  }

  @override
  String get no => 'नहीं';

  @override
  String get subscriptionCancelledSuccessfully =>
      'सदस्यता सफलतापूर्वक रद्द हो गई। यह वर्तमान बिलिंग अवधि के अंत तक सक्रिय रहेगी।';

  @override
  String get failedToCancelSubscription => 'सदस्यता रद्द करने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get invalidPaymentUrl => 'अमान्य भुगतान URL';

  @override
  String get permissionsAndTriggers => 'अनुमतियाँ और ट्रिगर';

  @override
  String get chatFeatures => 'चैट सुविधाएं';

  @override
  String get uninstall => 'अनइंस्टॉल करें';

  @override
  String get installs => 'इंस्टॉल';

  @override
  String get priceLabel => 'मूल्य';

  @override
  String get updatedLabel => 'अपडेट किया गया';

  @override
  String get createdLabel => 'बनाया गया';

  @override
  String get featuredLabel => 'विशेष';

  @override
  String get cancelSubscriptionQuestion => 'सदस्यता रद्द करें?';

  @override
  String get cancelSubscriptionConfirmation => 'आपकी वर्तमान बिलिंग अवधि के अंत तक पहुंच जारी रहेगी।';

  @override
  String get cancelSubscriptionButton => 'सदस्यता रद्द करें';

  @override
  String get cancelling => 'रद्द हो रहा है…';

  @override
  String get betaTesterMessage =>
      'आप इस ऐप के बीटा टेस्टर हैं। यह अभी सार्वजनिक नहीं है। अनुमोदित होने के बाद सार्वजनिक होगा।';

  @override
  String get appUnderReviewMessage =>
      'आपका ऐप समीक्षाधीन है और केवल आपको दिखाई दे रहा है। अनुमोदित होने के बाद सार्वजनिक होगा।';

  @override
  String get appRejectedMessage => 'आपका ऐप अस्वीकृत हो गया। कृपया विवरण अपडेट करें और समीक्षा के लिए पुनः सबमिट करें।';

  @override
  String get invalidIntegrationUrl => 'अमान्य इंटीग्रेशन URL';

  @override
  String get tapToComplete => 'पूरा करने के लिए टैप करें';

  @override
  String get invalidSetupInstructionsUrl => 'अमान्य सेटअप निर्देश URL';

  @override
  String get pushToTalk => 'बोलने के लिए दबाएं';

  @override
  String get summaryPrompt => 'सारांश प्रॉम्प्ट';

  @override
  String get pleaseSelectARating => 'कृपया एक रेटिंग चुनें';

  @override
  String get reviewAddedSuccessfully => 'समीक्षा सफलतापूर्वक जोड़ी गई 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'समीक्षा सफलतापूर्वक अपडेट की गई 🚀';

  @override
  String get failedToSubmitReview => 'समीक्षा सबमिट करने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get addYourReview => 'अपनी समीक्षा जोड़ें';

  @override
  String get editYourReview => 'अपनी समीक्षा संपादित करें';

  @override
  String get writeAReviewOptional => 'समीक्षा लिखें (वैकल्पिक)';

  @override
  String get submitReview => 'समीक्षा सबमिट करें';

  @override
  String get updateReview => 'समीक्षा अपडेट करें';

  @override
  String get yourReview => 'आपकी समीक्षा';

  @override
  String get anonymousUser => 'अनाम उपयोगकर्ता';

  @override
  String get issueActivatingApp => 'इस ऐप को सक्रिय करने में समस्या हुई। कृपया पुनः प्रयास करें।';

  @override
  String get dataAccessNoticeDescription =>
      'आपका डेटा सुरक्षित रूप से संग्रहीत है और केवल आपके द्वारा उपयोग किया जाता है। हम आपकी अनुमति के बिना आपका डेटा तीसरे पक्ष के साथ साझा नहीं करते।';

  @override
  String get copyUrl => 'URL कॉपी करें';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'सोम';

  @override
  String get weekdayTue => 'मंगल';

  @override
  String get weekdayWed => 'बुध';

  @override
  String get weekdayThu => 'गुरु';

  @override
  String get weekdayFri => 'शुक्र';

  @override
  String get weekdaySat => 'शनि';

  @override
  String get weekdaySun => 'रवि';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return '$serviceName एकीकरण जल्द आ रहा है';
  }

  @override
  String alreadyExportedTo(String platform) {
    return '$platform में पहले ही निर्यात किया गया';
  }

  @override
  String get anotherPlatform => 'किसी अन्य प्लेटफ़ॉर्म';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'कृपया सेटिंग्स > टास्क इंटीग्रेशन में $serviceName से प्रमाणित करें';
  }

  @override
  String addingToService(String serviceName) {
    return '$serviceName में जोड़ा जा रहा है…';
  }

  @override
  String addedToService(String serviceName) {
    return '$serviceName में जोड़ा गया';
  }

  @override
  String failedToAddToService(String serviceName) {
    return '$serviceName में जोड़ने में विफल';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Apple Reminders के लिए अनुमति अस्वीकृत';

  @override
  String failedToCreateApiKey(String error) {
    return 'प्रदाता API कुंजी बनाने में विफल: $error';
  }

  @override
  String get createAKey => 'एक कुंजी बनाएं';

  @override
  String get apiKeyRevokedSuccessfully => 'API कुंजी सफलतापूर्वक रद्द की गई';

  @override
  String failedToRevokeApiKey(String error) {
    return 'API कुंजी रद्द करने में विफल: $error';
  }

  @override
  String get omiApiKeys => 'Omi API कुंजियाँ';

  @override
  String get apiKeysDescription =>
      'API कुंजियाँ प्रमाणीकरण के लिए उपयोग की जाती हैं जब आपका ऐप Omi सर्वर के साथ संवाद करता है। वे आपके एप्लिकेशन को यादें बनाने और अन्य Omi सेवाओं तक सुरक्षित रूप से पहुंचने की अनुमति देती हैं।';

  @override
  String get aboutOmiApiKeys => 'Omi API कुंजियों के बारे में';

  @override
  String get yourNewKey => 'आपकी नई कुंजी:';

  @override
  String get copyToClipboard => 'क्लिपबोर्ड पर कॉपी करें';

  @override
  String get pleaseCopyKeyNow => 'कृपया इसे अभी कॉपी करें और कहीं सुरक्षित जगह लिख लें। ';

  @override
  String get willNotSeeAgain => 'आप इसे फिर से नहीं देख पाएंगे।';

  @override
  String get revokeKey => 'कुंजी रद्द करें';

  @override
  String get revokeApiKeyQuestion => 'API कुंजी रद्द करें?';

  @override
  String get revokeApiKeyWarning =>
      'इस कुंजी का उपयोग करने वाले ऐप्स API की पहुंच खो देंगे। यह पूर्ववत नहीं किया जा सकता।';

  @override
  String get revoke => 'रद्द करें';

  @override
  String get whatWouldYouLikeToCreate => 'आप क्या बनाना चाहेंगे?';

  @override
  String get createAnApp => 'एक ऐप बनाएं';

  @override
  String get itemApp => 'ऐप';

  @override
  String keepItemPublic(String item) {
    return '$item को सार्वजनिक रखें';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return '$item को सार्वजनिक करें?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return '$item को निजी करें?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'यदि आप $item को सार्वजनिक करते हैं, तो इसे सभी द्वारा उपयोग किया जा सकता है';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'यदि आप अभी $item को निजी करते हैं, तो यह सभी के लिए काम करना बंद कर देगा और केवल आपको दिखाई देगा';
  }

  @override
  String get manageApp => 'ऐप प्रबंधित करें';

  @override
  String deleteItemTitle(String item) {
    return '$item हटाएं';
  }

  @override
  String deleteItemQuestion(String item) {
    return '$item हटाएं?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return 'इस $item को हटाना पूर्ववत नहीं किया जा सकता।';
  }

  @override
  String get revokeKeyQuestion => 'कुंजी रद्द करें?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return '\"$keyName\" का उपयोग करने वाली हर चीज़ की पहुंच बंद हो जाएगी। यह पूर्ववत नहीं किया जा सकता।';
  }

  @override
  String get createNewKey => 'नई कुंजी बनाएं';

  @override
  String get keyNameHint => 'जैसे, Claude Desktop';

  @override
  String get pleaseEnterAName => 'कृपया एक नाम दर्ज करें।';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'कुंजी बनाने में विफल: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'कुंजी बनाने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get keyCreated => 'कुंजी बनाई गई';

  @override
  String get keyCreatedMessage => 'आपकी नई कुंजी बना दी गई है। कृपया इसे अभी कॉपी करें। आप इसे दोबारा नहीं देख पाएंगे।';

  @override
  String get keyWord => 'कुंजी';

  @override
  String get externalAppAccess => 'बाहरी ऐप एक्सेस';

  @override
  String get externalAppAccessDescription =>
      'निम्नलिखित इंस्टॉल किए गए ऐप्स में बाहरी एकीकरण हैं और वे आपके डेटा तक पहुंच सकते हैं, जैसे बातचीत और यादें।';

  @override
  String get noExternalAppsHaveAccess => 'किसी भी बाहरी ऐप के पास आपके डेटा तक पहुंच नहीं है।';

  @override
  String get maximumSecurityE2ee => 'अधिकतम सुरक्षा (E2EE)';

  @override
  String get importantTradeoffs => 'महत्वपूर्ण समझौते:';

  @override
  String get e2eeTradeoff1 => '• बाहरी ऐप इंटीग्रेशन जैसी कुछ सुविधाएं अक्षम हो सकती हैं।';

  @override
  String get e2eeTradeoff2 => '• यदि आप अपना पासवर्ड खो देते हैं, तो आपका डेटा पुनर्प्राप्त नहीं किया जा सकता।';

  @override
  String get featureComingSoon => 'यह सुविधा जल्द आ रही है!';

  @override
  String get migrationInProgressMessage => 'माइग्रेशन प्रगति में है। पूरा होने तक आप सुरक्षा स्तर नहीं बदल सकते।';

  @override
  String get migrationFailed => 'माइग्रेशन विफल';

  @override
  String migratingFromTo(String source, String target) {
    return '$source से $target में माइग्रेट हो रहा है';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total ऑब्जेक्ट';
  }

  @override
  String get secureEncryption => 'सुरक्षित एन्क्रिप्शन';

  @override
  String get endToEndEncryption => 'एंड-टू-एंड एन्क्रिप्शन';

  @override
  String get dataAlwaysEncrypted => 'स्तर के बावजूद, आपका डेटा हमेशा आराम और पारगमन में एन्क्रिप्टेड रहता है।';

  @override
  String get readOnlyScope => 'केवल पढ़ने के लिए';

  @override
  String get fullAccessScope => 'पूर्ण पहुंच';

  @override
  String get readScope => 'पढ़ें';

  @override
  String get writeScope => 'लिखें';

  @override
  String get apiKeyCreated => 'API कुंजी बनाई गई!';

  @override
  String get saveKeyWarning => 'इस कुंजी को अभी सहेजें! आप इसे दोबारा नहीं देख पाएंगे।';

  @override
  String get yourApiKey => 'आपकी API कुंजी';

  @override
  String get tapToCopy => 'कॉपी करने के लिए टैप करें';

  @override
  String get copyKey => 'कुंजी कॉपी करें';

  @override
  String get createApiKey => 'API कुंजी बनाएं';

  @override
  String get accessDataProgrammatically => 'अपने डेटा को प्रोग्रामेटिक रूप से एक्सेस करें';

  @override
  String get keyNameLabel => 'कुंजी नाम';

  @override
  String get keyNamePlaceholder => 'उदा., मेरा ऐप इंटीग्रेशन';

  @override
  String get permissionsLabel => 'अनुमतियाँ';

  @override
  String get permissionsInfoNote => 'R = पढ़ें, W = लिखें। कुछ भी चयनित न होने पर डिफ़ॉल्ट केवल पढ़ने के लिए।';

  @override
  String get developerApi => 'डेवलपर API';

  @override
  String get createAKeyToGetStarted => 'शुरू करने के लिए एक कुंजी बनाएं';

  @override
  String errorWithMessage(String error) {
    return 'त्रुटि: $error';
  }

  @override
  String get omiTraining => 'Omi प्रशिक्षण';

  @override
  String get trainingDataProgram => 'प्रशिक्षण डेटा कार्यक्रम';

  @override
  String get getOmiUnlimitedFree =>
      'AI मॉडल को प्रशिक्षित करने के लिए अपना डेटा योगदान करके मुफ्त में Omi Pro प्राप्त करें।';

  @override
  String get trainingDataBullets =>
      '• आपका डेटा AI मॉडल को बेहतर बनाने में मदद करता है\n• केवल गैर-संवेदनशील डेटा साझा किया जाता है';

  @override
  String get learnMoreAtOmiTraining => 'omi.me/training पर और जानें';

  @override
  String get agreeToContributeData => 'मैं AI प्रशिक्षण के लिए अपना डेटा योगदान करने को समझता/समझती हूं और सहमत हूं';

  @override
  String get submitRequest => 'अनुरोध सबमिट करें';

  @override
  String get thankYouRequestUnderReview => 'धन्यवाद! आपका अनुरोध समीक्षाधीन है। स्वीकृति के बाद हम आपको सूचित करेंगे।';

  @override
  String planRemainsActiveUntil(String date) {
    return 'आपकी योजना $date तक सक्रिय रहेगी। उसके बाद, आप अपनी असीमित सुविधाओं तक पहुंच खो देंगे।';
  }

  @override
  String get confirmCancellation => 'रद्दीकरण की पुष्टि करें';

  @override
  String get keepMyPlan => 'मेरी योजना रखें';

  @override
  String get subscriptionSetToCancel => 'आपकी सदस्यता अवधि के अंत में रद्द होने के लिए सेट है।';

  @override
  String get switchedToOnDevice => 'डिवाइस पर ट्रांसक्रिप्शन पर स्विच किया गया';

  @override
  String get couldNotSwitchToFreePlan => 'मुफ्त योजना पर स्विच नहीं कर सका। कृपया पुनः प्रयास करें।';

  @override
  String get couldNotLoadPlans => 'उपलब्ध योजनाएं लोड नहीं हो सकीं। कृपया पुनः प्रयास करें।';

  @override
  String get selectedPlanNotAvailable => 'चयनित योजना उपलब्ध नहीं है। कृपया पुनः प्रयास करें।';

  @override
  String get upgradeToAnnualPlan => 'वार्षिक योजना में अपग्रेड करें';

  @override
  String get importantBillingInfo => 'महत्वपूर्ण बिलिंग जानकारी:';

  @override
  String get monthlyPlanContinues => 'आपकी वर्तमान मासिक योजना आपके बिलिंग अवधि के अंत तक जारी रहेगी';

  @override
  String get paymentMethodCharged =>
      'जब आपकी मासिक योजना समाप्त होगी तो आपकी मौजूदा भुगतान विधि से स्वचालित रूप से शुल्क लिया जाएगा';

  @override
  String get annualSubscriptionStarts => 'आपकी 12 महीने की वार्षिक सदस्यता शुल्क के बाद स्वचालित रूप से शुरू हो जाएगी';

  @override
  String get thirteenMonthsCoverage => 'आपको कुल 13 महीने की कवरेज मिलेगी (वर्तमान महीना + 12 महीने वार्षिक)';

  @override
  String get confirmUpgrade => 'अपग्रेड की पुष्टि करें';

  @override
  String get confirmPlanChange => 'योजना परिवर्तन की पुष्टि करें';

  @override
  String get confirmAndProceed => 'पुष्टि करें और आगे बढ़ें';

  @override
  String get upgradeScheduled => 'अपग्रेड निर्धारित';

  @override
  String get changePlan => 'योजना बदलें';

  @override
  String get upgradeAlreadyScheduled => 'आपका वार्षिक योजना में अपग्रेड पहले से निर्धारित है';

  @override
  String get youAreOnUnlimitedPlan => 'आप अनलिमिटेड प्लान पर हैं।';

  @override
  String planEndedOn(String date) {
    return 'आपकी योजना $date को समाप्त हो गई।\nअभी पुनः सदस्यता लें - नई बिलिंग अवधि के लिए तुरंत शुल्क लिया जाएगा।';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'आपका $plan प्लान $date को समाप्त होगा।';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'अपने लाभ बनाए रखने के लिए अभी पुनः सदस्यता लें - $date तक कोई शुल्क नहीं।';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'आपकी योजना $date को रद्द होने के लिए सेट है।\nअपने लाभ बनाए रखने के लिए अभी पुनः सदस्यता लें - $date तक कोई शुल्क नहीं।';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'जब आपकी मासिक योजना समाप्त होगी तो आपकी वार्षिक योजना स्वचालित रूप से शुरू हो जाएगी।';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'आपका $plan प्लान $date को नवीनीकृत होगा।';
  }

  @override
  String planRenewsOn(String date) {
    return 'आपकी योजना $date को नवीनीकृत होती है।';
  }

  @override
  String get unlimitedConversations => 'असीमित बातचीत';

  @override
  String get askOmiAnything => 'अपने जीवन के बारे में Omi से कुछ भी पूछें';

  @override
  String get unlockOmiInfiniteMemory => 'असीमित यादें';

  @override
  String get youreOnAnnualPlan => 'आप वार्षिक योजना पर हैं';

  @override
  String get alreadyBestValuePlan => 'आपके पास पहले से सबसे अच्छी मूल्य योजना है। किसी बदलाव की जरूरत नहीं।';

  @override
  String get unableToLoadPlans => 'प्लान लोड करने में असमर्थ';

  @override
  String get checkConnectionTryAgain => 'अपना कनेक्शन जाँचें और फिर से कोशिश करें।';

  @override
  String get useFreePlan => 'मुफ्त योजना का उपयोग करें';

  @override
  String get continueText => 'जारी रखें';

  @override
  String get checkoutExistingSubscription =>
      'आपके पास पहले से सदस्यता है। नई सदस्यता शुरू करने के बजाय अपनी मौजूदा सदस्यता प्रबंधित करें।';

  @override
  String get resubscribeFirstToChangePlans => 'प्लान बदलने के लिए पहले पुनः सदस्यता लें।';

  @override
  String get resubscribe => 'पुनः सदस्यता लें';

  @override
  String get couldNotOpenPaymentSettings => 'भुगतान सेटिंग्स नहीं खुल सकीं। कृपया पुनः प्रयास करें।';

  @override
  String get managePaymentMethod => 'भुगतान विधि प्रबंधित करें';

  @override
  String get cancelSubscription => 'सदस्यता रद्द करें';

  @override
  String endsOnDate(String date) {
    return '$date को समाप्त होता है';
  }

  @override
  String get active => 'सक्रिय';

  @override
  String get freePlan => 'मुफ्त योजना';

  @override
  String get configure => 'कॉन्फ़िगर करें';

  @override
  String get privacyInformation => 'गोपनीयता जानकारी';

  @override
  String get yourPrivacyMattersToUs => 'आपकी गोपनीयता हमारे लिए महत्वपूर्ण है';

  @override
  String get whatWeTrack => 'हम क्या ट्रैक करते हैं';

  @override
  String get anonymityAndPrivacy => 'गुमनामी और गोपनीयता';

  @override
  String get optInAndOptOutOptions => 'ऑप्ट-इन और ऑप्ट-आउट विकल्प';

  @override
  String get ourCommitment => 'हमारी प्रतिबद्धता';

  @override
  String get password => 'पासवर्ड';

  @override
  String get saveCredentials => 'क्रेडेंशियल सहेजें';

  @override
  String get clearCredentials => 'क्रेडेंशियल साफ़ करें';

  @override
  String summaryGeneratedForDate(String date) {
    return 'सारांश $date के लिए बनाया गया';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'सारांश बनाने में विफल। सुनिश्चित करें कि उस दिन की बातचीत हो।';

  @override
  String get summaryNotFound => 'सारांश नहीं मिला';

  @override
  String get yourDaysJourney => 'आपके दिन की यात्रा';

  @override
  String get highlights => 'मुख्य बातें';

  @override
  String get unresolvedQuestions => 'अनसुलझे प्रश्न';

  @override
  String get decisions => 'निर्णय';

  @override
  String get learnings => 'सीखें';

  @override
  String get autoDeletesAfterThreeDays => '3 दिनों के बाद स्वचालित रूप से हटा दिया जाता है।';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'नॉलेज ग्राफ सफलतापूर्वक हटाया गया';

  @override
  String get exportStartedMayTakeFewSeconds => 'निर्यात शुरू हुआ। इसमें कुछ सेकंड लग सकते हैं…';

  @override
  String get configureDailySummaryDigest => 'अपना दैनिक कार्य सारांश कॉन्फ़िगर करें';

  @override
  String accessesDataTypes(String dataTypes) {
    return '$dataTypes तक पहुंच';
  }

  @override
  String triggeredByType(String triggerType) {
    return '$triggerType द्वारा ट्रिगर';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription और $triggerDescription।';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return '$triggerDescription।';
  }

  @override
  String get noSpecificDataAccessConfigured => 'कोई विशिष्ट डेटा एक्सेस कॉन्फ़िगर नहीं किया गया।';

  @override
  String get minutes => 'मिनट';

  @override
  String get omiHas => 'Omi के पास है:';

  @override
  String get premiumMinutesUsed => 'प्रीमियम मिनट उपयोग किए गए।';

  @override
  String get setupOnDevice => 'डिवाइस पर सेटअप करें';

  @override
  String get forUnlimitedFreeTranscription => 'असीमित मुफ्त ट्रांसक्रिप्शन के लिए।';

  @override
  String premiumMinsLeft(int count) {
    return '$count प्रीमियम मिनट शेष।';
  }

  @override
  String get alwaysAvailable => 'हमेशा उपलब्ध।';

  @override
  String get importHistory => 'आयात इतिहास';

  @override
  String get noImportsYet => 'अभी तक कोई आयात नहीं';

  @override
  String get selectZipFileToImport => 'आयात करने के लिए .zip फ़ाइल चुनें!';

  @override
  String get otherDevicesComingSoon => 'अन्य डिवाइस जल्द आ रहे हैं';

  @override
  String get deleteAllLimitlessConversations => 'सभी Limitless वार्तालाप हटाएं?';

  @override
  String get deleteAllLimitlessWarning => 'Limitless से आयात की गई सभी बातचीत हट जाएंगी। यह पूर्ववत नहीं किया जा सकता।';

  @override
  String deletedLimitlessConversations(int count) {
    return '$count Limitless वार्तालाप हटाए गए';
  }

  @override
  String get failedToDeleteConversations => 'वार्तालाप हटाने में विफल';

  @override
  String get deleteImportedData => 'आयातित डेटा हटाएं';

  @override
  String get statusPending => 'लंबित';

  @override
  String get statusProcessing => 'प्रसंस्करण';

  @override
  String get statusCompleted => 'पूर्ण';

  @override
  String get statusFailed => 'विफल';

  @override
  String nConversations(int count) {
    return '$count वार्तालाप';
  }

  @override
  String get pleaseEnterName => 'कृपया एक नाम दर्ज करें';

  @override
  String get nameMustBeBetweenCharacters => 'नाम 2 से 40 अक्षरों के बीच होना चाहिए';

  @override
  String get deleteSampleQuestion => 'नमूना हटाएं?';

  @override
  String deleteSampleConfirmation(String name) {
    return '$name का आवाज़ नमूना हटा दिया जाएगा। यह पूर्ववत नहीं किया जा सकता।';
  }

  @override
  String get confirmDeletion => 'हटाने की पुष्टि करें';

  @override
  String deletePersonConfirmation(String name) {
    return 'इससे $name के आवाज़ के नमूने हट जाएंगे और इसे पूर्ववत नहीं किया जा सकता। पिछली बातचीतों में उनकी बातें बिना नाम वाले वक्ता बन जाएंगी।';
  }

  @override
  String get howItWorksTitle => 'यह कैसे काम करता है?';

  @override
  String get tapToDelete => 'हटाने के लिए टैप करें';

  @override
  String get newTag => 'नया';

  @override
  String get needHelpChatWithUs => 'मदद चाहिए? हमसे चैट करें';

  @override
  String get localStorageEnabled => 'स्थानीय संग्रहण सक्षम';

  @override
  String get localStorageDisabled => 'स्थानीय संग्रहण अक्षम';

  @override
  String failedToUpdateSettings(String error) {
    return 'सेटिंग्स अपडेट करने में विफल: $error';
  }

  @override
  String get privacyNotice => 'गोपनीयता सूचना';

  @override
  String get recordingsMayCaptureOthers =>
      'रिकॉर्डिंग दूसरों की आवाज़ें कैप्चर कर सकती हैं। सक्षम करने से पहले सभी प्रतिभागियों की सहमति सुनिश्चित करें।';

  @override
  String get enable => 'सक्षम करें';

  @override
  String get storeAudioOnPhone => 'ऑडियो फ़ोन पर रखें';

  @override
  String get on => 'चालू';

  @override
  String get storeAudioDescription =>
      'हाल की बातचीत फ़ोन से तुरंत चलती है। Omi पिछले 7 दिनों की रिकॉर्डिंग, अधिकतम 2 GB तक, रखता है और जो ऑडियो अभी अपलोड नहीं हुआ है उसे हमेशा रखता है। सब कुछ रखने के लिए हमेशा चुनें।';

  @override
  String get cloudStorageEnabled => 'क्लाउड स्टोरेज सक्षम';

  @override
  String get cloudStorageDisabled => 'क्लाउड स्टोरेज अक्षम';

  @override
  String get enableCloudStorage => 'क्लाउड स्टोरेज सक्षम करें';

  @override
  String get storeAudioOnCloud => 'ऑडियो क्लाउड में संग्रहित करें';

  @override
  String get cloudStorageDialogMessage =>
      'बोलते समय आपकी रीयल-टाइम रिकॉर्डिंग निजी क्लाउड स्टोरेज में संग्रहीत की जाएंगी।';

  @override
  String get storeAudioCloudDescription =>
      'आप बोलते समय अपनी रिकॉर्डिंग अपलोड करता है, ताकि आप उन्हें बाद में सुन सकें।';

  @override
  String get downloadingFirmware => 'फर्मवेयर डाउनलोड हो रहा है';

  @override
  String get installingFirmware => 'फर्मवेयर इंस्टॉल हो रहा है';

  @override
  String get firmwareUpdateWarning => 'ऐप बंद न करें या डिवाइस बंद न करें। इससे आपका डिवाइस खराब हो सकता है।';

  @override
  String get firmwareUpdated => 'फर्मवेयर अपडेट हो गया';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'अपडेट पूरा करने के लिए कृपया अपना $deviceName पुनः प्रारंभ करें।';
  }

  @override
  String get yourDeviceIsUpToDate => 'आपका डिवाइस अप टू डेट है';

  @override
  String get currentVersion => 'वर्तमान संस्करण';

  @override
  String get latestVersion => 'नवीनतम संस्करण';

  @override
  String get whatsNew => 'नया क्या है';

  @override
  String get installUpdate => 'अपडेट इंस्टॉल करें';

  @override
  String get updateNow => 'अभी अपडेट करें';

  @override
  String get updateGuide => 'अपडेट गाइड';

  @override
  String get checkingForUpdates => 'अपडेट की जांच हो रही है';

  @override
  String get checkingFirmwareVersion => 'फर्मवेयर संस्करण की जांच हो रही है…';

  @override
  String get firmwareUpdate => 'फर्मवेयर अपडेट';

  @override
  String get payments => 'भुगतान';

  @override
  String get connectPaymentMethodInfo =>
      'अपने ऐप्स के लिए भुगतान प्राप्त करना शुरू करने के लिए नीचे एक भुगतान विधि कनेक्ट करें।';

  @override
  String get selectedPaymentMethod => 'चयनित भुगतान विधि';

  @override
  String get availablePaymentMethods => 'उपलब्ध भुगतान विधियाँ';

  @override
  String get activeStatus => 'सक्रिय';

  @override
  String get connectedStatus => 'कनेक्टेड';

  @override
  String get notConnectedStatus => 'कनेक्ट नहीं';

  @override
  String get setActive => 'सक्रिय के रूप में सेट करें';

  @override
  String get getPaidThroughStripe => 'Stripe के माध्यम से अपने ऐप की बिक्री के लिए भुगतान प्राप्त करें';

  @override
  String get monthlyPayouts => 'मासिक भुगतान';

  @override
  String get monthlyPayoutsDescription =>
      'जब आप \$10 की कमाई तक पहुंचें तो सीधे अपने खाते में मासिक भुगतान प्राप्त करें';

  @override
  String get secureAndReliable => 'सुरक्षित और विश्वसनीय';

  @override
  String get stripeSecureDescription => 'Stripe आपके ऐप राजस्व के सुरक्षित और समय पर हस्तांतरण सुनिश्चित करता है';

  @override
  String get selectYourCountry => 'अपना देश चुनें';

  @override
  String get countrySelectionPermanent => 'आपका देश चयन स्थायी है और बाद में बदला नहीं जा सकता।';

  @override
  String get byClickingConnectNow => '\"अभी कनेक्ट करें\" पर क्लिक करके आप सहमत होते हैं';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe कनेक्टेड खाता समझौता';

  @override
  String get errorConnectingToStripe => 'Stripe से कनेक्ट करने में त्रुटि! कृपया बाद में पुनः प्रयास करें।';

  @override
  String get connectingYourStripeAccount => 'आपका Stripe खाता कनेक्ट हो रहा है';

  @override
  String get stripeOnboardingInstructions =>
      'कृपया अपने ब्राउज़र में Stripe ऑनबोर्डिंग प्रक्रिया पूरी करें। पूरा होने पर यह पेज स्वचालित रूप से अपडेट हो जाएगा।';

  @override
  String get failedTryAgain => 'विफल? पुनः प्रयास करें';

  @override
  String get illDoItLater => 'मैं बाद में करूंगा';

  @override
  String get successfullyConnected => 'सफलतापूर्वक कनेक्ट हो गया!';

  @override
  String get stripeReadyForPayments =>
      'आपका Stripe खाता अब भुगतान प्राप्त करने के लिए तैयार है। आप तुरंत अपने ऐप की बिक्री से कमाई शुरू कर सकते हैं।';

  @override
  String get updateStripeDetails => 'Stripe विवरण अपडेट करें';

  @override
  String get errorUpdatingStripeDetails => 'Stripe विवरण अपडेट करने में त्रुटि! कृपया बाद में पुनः प्रयास करें।';

  @override
  String get updatePayPal => 'PayPal अपडेट करें';

  @override
  String get setUpPayPal => 'PayPal सेट अप करें';

  @override
  String get updatePayPalAccountDetails => 'अपने PayPal खाते का विवरण अपडेट करें';

  @override
  String get connectPayPalToReceivePayments =>
      'अपने ऐप्स के लिए भुगतान प्राप्त करना शुरू करने के लिए अपना PayPal खाता कनेक्ट करें';

  @override
  String get paypalEmail => 'PayPal ईमेल';

  @override
  String get paypalMeLink => 'PayPal.me लिंक';

  @override
  String get stripeRecommendation =>
      'यदि आपके देश में Stripe उपलब्ध है, तो तेज़ और आसान भुगतान के लिए हम इसका उपयोग करने की अत्यधिक अनुशंसा करते हैं।';

  @override
  String get updatePayPalDetails => 'PayPal विवरण अपडेट करें';

  @override
  String get savePayPalDetails => 'PayPal विवरण सहेजें';

  @override
  String get pleaseEnterPayPalEmail => 'कृपया अपना PayPal ईमेल दर्ज करें';

  @override
  String get pleaseEnterPayPalMeLink => 'कृपया अपना PayPal.me लिंक दर्ज करें';

  @override
  String get doNotIncludeHttpInLink => 'लिंक में http या https या www शामिल न करें';

  @override
  String get pleaseEnterValidPayPalMeLink => 'कृपया एक वैध PayPal.me लिंक दर्ज करें';

  @override
  String get pleaseEnterValidEmail => 'कृपया एक वैध ईमेल पता दर्ज करें';

  @override
  String get syncingYourRecordings => 'आपकी रिकॉर्डिंग सिंक हो रही हैं';

  @override
  String get syncYourRecordings => 'अपनी रिकॉर्डिंग सिंक करें';

  @override
  String get syncNow => 'अभी सिंक करें';

  @override
  String get error => 'त्रुटि';

  @override
  String get speechSamples => 'भाषण के नमूने';

  @override
  String additionalSampleIndex(String index) {
    return 'अतिरिक्त नमूना $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'अवधि: $seconds सेकंड';
  }

  @override
  String get additionalSpeechSampleRemoved => 'अतिरिक्त भाषण नमूना हटाया गया';

  @override
  String get consentDataMessage =>
      'जारी रखने पर, आपकी बातचीत, रिकॉर्डिंग और व्यक्तिगत जानकारी हमारे सर्वर पर सुरक्षित रूप से संग्रहीत की जाएगी। आपकी ऑडियो रिकॉर्डिंग और ट्रांसक्रिप्ट तीसरे पक्ष की AI सेवाओं (ट्रांसक्रिप्शन के लिए Deepgram और विश्लेषण के लिए OpenAI सहित) द्वारा संसाधित किए जाते हैं ताकि आपको AI-संचालित अंतर्दृष्टि प्रदान की जा सके और सभी ऐप सुविधाएँ सक्षम की जा सकें।';

  @override
  String get tasksEmptyStateMessage => 'टास्क बनाने के लिए बातचीत शुरू करें।';

  @override
  String get clearChatAction => 'चैट साफ़ करें';

  @override
  String get enableApps => 'ऐप्स सक्षम करें';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'और दिखाएं ↓';

  @override
  String get showLess => 'कम दिखाएं ↑';

  @override
  String get loadingYourRecording => 'आपकी रिकॉर्डिंग लोड हो रही है…';

  @override
  String get photoDiscardedMessage => 'यह फोटो हटा दी गई क्योंकि यह महत्वपूर्ण नहीं थी।';

  @override
  String get analyzing => 'विश्लेषण हो रहा है…';

  @override
  String get searchCountries => 'देश खोजें...';

  @override
  String get checkingAppleWatch => 'Apple Watch की जाँच हो रही है…';

  @override
  String get installOmiOnAppleWatch => 'अपने Apple Watch पर\nOmi इंस्टॉल करें';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Omi के साथ Apple Watch का उपयोग करने के लिए, आपको पहले अपनी घड़ी पर Omi ऐप इंस्टॉल करना होगा।';

  @override
  String get openOmiOnAppleWatch => 'अपने Apple Watch पर\nOmi खोलें';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Omi ऐप आपके Apple Watch पर इंस्टॉल है। इसे खोलें और शुरू करने के लिए Start पर टैप करें।';

  @override
  String get openWatchApp => 'Watch ऐप खोलें';

  @override
  String get iveInstalledAndOpenedTheApp => 'मैंने ऐप इंस्टॉल और खोल लिया है';

  @override
  String get unableToOpenWatchApp =>
      'अपने iPhone पर Watch ऐप खोलें। उपलब्ध ऐप्स के अंतर्गत Omi खोजें और इंस्टॉल पर टैप करें।';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch सफलतापूर्वक कनेक्ट हो गया!';

  @override
  String get appleWatchNotReachable =>
      'हम आपके Apple Watch से कनेक्ट नहीं हो सके। अपनी घड़ी पर Omi खोलें और फिर से प्रयास करें।';

  @override
  String errorCheckingConnection(String error) {
    return 'कनेक्शन जाँचने में त्रुटि: $error';
  }

  @override
  String get muted => 'म्यूट';

  @override
  String get processNow => 'अभी प्रोसेस करें';

  @override
  String get finishedConversation => 'बातचीत समाप्त?';

  @override
  String get stopRecordingConfirmation => 'रिकॉर्डिंग रोकें और अभी बातचीत का सारांश बनाएं?';

  @override
  String get conversationEndsManually => 'बातचीत केवल मैन्युअल रूप से समाप्त होगी।';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'बातचीत $minutes मिनट$suffix की चुप्पी के बाद सारांशित होती है।';
  }

  @override
  String get dontAskAgain => 'मुझसे दोबारा मत पूछो';

  @override
  String get waitingForTranscriptOrPhotos => 'ट्रांसक्रिप्ट या फ़ोटो की प्रतीक्षा…';

  @override
  String get noSummaryYet => 'अभी तक कोई सारांश नहीं';

  @override
  String hints(String text) {
    return 'संकेत: $text';
  }

  @override
  String get testConversationPrompt => 'बातचीत प्रॉम्प्ट टेस्ट करें';

  @override
  String get prompt => 'प्रॉम्प्ट';

  @override
  String get result => 'परिणाम:';

  @override
  String get compareTranscripts => 'ट्रांसक्रिप्ट की तुलना करें';

  @override
  String get notHelpful => 'सहायक नहीं';

  @override
  String get exportTasksWithOneTap => 'एक टैप से कार्य निर्यात करें!';

  @override
  String get inProgress => 'प्रगति में';

  @override
  String get photos => 'फ़ोटो';

  @override
  String get rawData => 'कच्चा डेटा';

  @override
  String get content => 'सामग्री';

  @override
  String get noSummary => 'कोई सारांश नहीं';

  @override
  String get updateOmiFirmware => 'Omi फर्मवेयर अपडेट करें';

  @override
  String get anErrorOccurredTryAgain => 'एक त्रुटि हुई। कृपया पुनः प्रयास करें।';

  @override
  String get welcomeBackSimple => 'वापसी पर स्वागत है';

  @override
  String get addVocabularyDescription => 'ऐसे शब्द जोड़ें जिन्हें Omi को ट्रांसक्रिप्शन के दौरान पहचानना चाहिए।';

  @override
  String get enterWordsCommaSeparated => 'शब्द दर्ज करें (अल्पविराम से अलग)';

  @override
  String get whenToReceiveDailySummary => 'अपना दैनिक सारांश कब प्राप्त करें';

  @override
  String get checkingNextSevenDays => 'अगले 7 दिनों की जाँच';

  @override
  String failedToDeleteError(String error) {
    return 'हटाने में विफल: $error';
  }

  @override
  String get developerApiKeys => 'डेवलपर API कुंजियाँ';

  @override
  String get noApiKeysCreateOne => 'कोई API कुंजी नहीं। शुरू करने के लिए एक बनाएं।';

  @override
  String get commandRequired => '⌘ आवश्यक है';

  @override
  String get spaceKey => 'स्पेस';

  @override
  String loadMoreRemaining(String count) {
    return 'और लोड करें ($count शेष)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'शीर्ष $percentile% उपयोगकर्ता';
  }

  @override
  String get wrappedMinutes => 'मिनट';

  @override
  String get wrappedConversations => 'बातचीत';

  @override
  String get wrappedDaysActive => 'सक्रिय दिन';

  @override
  String get wrappedYouTalkedAbout => 'आपने बात की';

  @override
  String get wrappedActionItems => 'कार्य';

  @override
  String get wrappedTasksCreated => 'बनाए गए कार्य';

  @override
  String get wrappedCompleted => 'पूर्ण';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% पूर्णता दर';
  }

  @override
  String get wrappedYourTopDays => 'आपके शीर्ष दिन';

  @override
  String get wrappedBestMoments => 'सर्वश्रेष्ठ पल';

  @override
  String get wrappedMyBuddies => 'मेरे दोस्त';

  @override
  String get wrappedCouldntStopTalkingAbout => 'बात करना बंद नहीं कर सका';

  @override
  String get wrappedShow => 'शो';

  @override
  String get wrappedMovie => 'फिल्म';

  @override
  String get wrappedBook => 'किताब';

  @override
  String get wrappedCelebrity => 'सेलिब्रिटी';

  @override
  String get wrappedFood => 'खाना';

  @override
  String get wrappedMovieRecs => 'दोस्तों के लिए फिल्म सुझाव';

  @override
  String get wrappedBiggest => 'सबसे बड़ी';

  @override
  String get wrappedStruggle => 'चुनौती';

  @override
  String get wrappedButYouPushedThrough => 'लेकिन आपने कर दिखाया 💪';

  @override
  String get wrappedWin => 'जीत';

  @override
  String get wrappedYouDidIt => 'आपने कर दिखाया! 🎉';

  @override
  String get wrappedTopPhrases => 'शीर्ष 5 वाक्य';

  @override
  String get wrappedMins => 'मिनट';

  @override
  String get wrappedConvos => 'बातचीत';

  @override
  String get wrappedDays => 'दिन';

  @override
  String get wrappedMyBuddiesLabel => 'मेरे दोस्त';

  @override
  String get wrappedObsessionsLabel => 'जुनून';

  @override
  String get wrappedStruggleLabel => 'चुनौती';

  @override
  String get wrappedWinLabel => 'जीत';

  @override
  String get wrappedTopPhrasesLabel => 'शीर्ष वाक्य';

  @override
  String get wrappedLetsHitRewind => 'चलो आपके साल को रिवाइंड करें';

  @override
  String get wrappedGenerateMyWrapped => 'मेरा Wrapped बनाएं';

  @override
  String get wrappedProcessingDefault => 'प्रोसेसिंग…';

  @override
  String get wrappedCreatingYourStory => 'आपकी\n2025 कहानी बना रहे हैं…';

  @override
  String get wrappedSomethingWentWrong => 'कुछ गड़बड़\nहो गई';

  @override
  String get wrappedAnErrorOccurred => 'एक त्रुटि हुई';

  @override
  String get wrappedTryAgain => 'फिर से कोशिश करें';

  @override
  String get wrappedNoDataAvailable => 'कोई डेटा उपलब्ध नहीं';

  @override
  String get wrappedOmiLifeRecap => 'Omi लाइफ रीकैप';

  @override
  String get wrappedSwipeUpToBegin => 'शुरू करने के लिए ऊपर स्वाइप करें';

  @override
  String get wrappedShareText => 'मेरा 2025, Omi द्वारा याद किया गया ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'शेयर करने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get wrappedFailedToStartGeneration => 'जनरेशन शुरू करने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get wrappedStarting => 'शुरू हो रहा है…';

  @override
  String get wrappedShare => 'शेयर करें';

  @override
  String get wrappedShareYourWrapped => 'अपना Wrapped शेयर करें';

  @override
  String get wrappedMy2025 => 'मेरा 2025';

  @override
  String get wrappedRememberedByOmi => 'Omi द्वारा याद किया गया';

  @override
  String get wrappedMostFunDay => 'सबसे मजेदार';

  @override
  String get wrappedMostProductiveDay => 'सबसे उत्पादक';

  @override
  String get wrappedMostIntenseDay => 'सबसे तीव्र';

  @override
  String get wrappedFunniestMoment => 'सबसे हास्यास्पद';

  @override
  String get wrappedMostCringeMoment => 'सबसे शर्मनाक';

  @override
  String get wrappedMinutesLabel => 'मिनट';

  @override
  String get wrappedConversationsLabel => 'बातचीत';

  @override
  String get wrappedDaysActiveLabel => 'सक्रिय दिन';

  @override
  String get wrappedTasksGenerated => 'कार्य बनाए गए';

  @override
  String get wrappedTasksCompleted => 'कार्य पूरे किए';

  @override
  String get wrappedTopFivePhrases => 'टॉप 5 फ्रेज';

  @override
  String get wrappedAGreatDay => 'एक शानदार दिन';

  @override
  String get wrappedGettingItDone => 'काम पूरा करना';

  @override
  String get wrappedAChallenge => 'एक चुनौती';

  @override
  String get wrappedAHilariousMoment => 'एक मजेदार पल';

  @override
  String get wrappedThatAwkwardMoment => 'वो अजीब पल';

  @override
  String get wrappedYouHadFunnyMoments => 'इस साल आपके मजेदार पल रहे!';

  @override
  String get wrappedWeveAllBeenThere => 'हम सब वहाँ रहे हैं!';

  @override
  String get wrappedFriend => 'दोस्त';

  @override
  String get wrappedYourBuddy => 'आपका दोस्त!';

  @override
  String get wrappedNotMentioned => 'उल्लेख नहीं';

  @override
  String get wrappedTheHardPart => 'कठिन भाग';

  @override
  String get wrappedPersonalGrowth => 'व्यक्तिगत विकास';

  @override
  String get wrappedFunDay => 'मजेदार';

  @override
  String get wrappedProductiveDay => 'उत्पादक';

  @override
  String get wrappedIntenseDay => 'तीव्र';

  @override
  String get wrappedFunnyMomentTitle => 'मजेदार पल';

  @override
  String get wrappedCringeMomentTitle => 'शर्मनाक पल';

  @override
  String get wrappedYouTalkedAboutBadge => 'आपने बात की';

  @override
  String get wrappedCompletedLabel => 'पूर्ण';

  @override
  String get wrappedMyBuddiesCard => 'मेरे दोस्त';

  @override
  String get wrappedBuddiesLabel => 'दोस्त';

  @override
  String get wrappedObsessionsLabelUpper => 'जुनून';

  @override
  String get wrappedStruggleLabelUpper => 'संघर्ष';

  @override
  String get wrappedWinLabelUpper => 'जीत';

  @override
  String get wrappedTopPhrasesLabelUpper => 'टॉप फ्रेज';

  @override
  String get wrappedYourHeader => 'आपके';

  @override
  String get wrappedTopDaysHeader => 'सर्वश्रेष्ठ दिन';

  @override
  String get wrappedYourTopDaysBadge => 'आपके सर्वश्रेष्ठ दिन';

  @override
  String get wrappedBestHeader => 'सर्वश्रेष्ठ';

  @override
  String get wrappedMomentsHeader => 'पल';

  @override
  String get wrappedBestMomentsBadge => 'सर्वश्रेष्ठ पल';

  @override
  String get wrappedBiggestHeader => 'सबसे बड़ा';

  @override
  String get wrappedStruggleHeader => 'संघर्ष';

  @override
  String get wrappedWinHeader => 'जीत';

  @override
  String get wrappedButYouPushedThroughEmoji => 'लेकिन आपने कर दिखाया 💪';

  @override
  String get wrappedYouDidItEmoji => 'आपने कर लिया! 🎉';

  @override
  String get wrappedHours => 'घंटे';

  @override
  String get wrappedActions => 'कार्य';

  @override
  String get multipleSpeakersDetected => 'कई वक्ता पाए गए';

  @override
  String get multipleSpeakersDescription =>
      'ऐसा लगता है कि रिकॉर्डिंग में कई वक्ता हैं। कृपया सुनिश्चित करें कि आप एक शांत जगह पर हैं और पुनः प्रयास करें।';

  @override
  String get invalidRecordingDetected => 'अमान्य रिकॉर्डिंग पाई गई';

  @override
  String get notEnoughSpeechDescription => 'पर्याप्त भाषण नहीं पाया गया। कृपया अधिक बोलें और पुनः प्रयास करें।';

  @override
  String get speechDurationDescription => 'कृपया सुनिश्चित करें कि आप कम से कम 5 सेकंड और 90 से अधिक नहीं बोलते हैं।';

  @override
  String get connectionLostDescription =>
      'कनेक्शन बाधित हो गया था। कृपया अपना इंटरनेट कनेक्शन जांचें और पुनः प्रयास करें।';

  @override
  String get howToTakeGoodSample => 'एक अच्छा नमूना कैसे लें?';

  @override
  String get goodSampleInstructions =>
      '1. सुनिश्चित करें कि आप एक शांत जगह पर हैं।\n2. स्पष्ट और स्वाभाविक रूप से बोलें।\n3. सुनिश्चित करें कि आपका उपकरण आपकी गर्दन पर अपनी प्राकृतिक स्थिति में है।\n\nएक बार बन जाने के बाद, आप इसे हमेशा सुधार सकते हैं या फिर से कर सकते हैं।';

  @override
  String get noDeviceConnectedUseMic => 'कोई उपकरण कनेक्ट नहीं है। फोन माइक्रोफोन का उपयोग किया जाएगा।';

  @override
  String get doItAgain => 'फिर से करें';

  @override
  String get listenToSpeechProfile => 'मेरी वॉइस प्रोफ़ाइल सुनें ➡️';

  @override
  String get recognizingOthers => 'दूसरों को पहचानना 👀';

  @override
  String get keepGoingGreat => 'जारी रखें, आप बहुत अच्छा कर रहे हैं';

  @override
  String get somethingWentWrongTryAgain => 'कुछ गलत हो गया! कृपया बाद में पुनः प्रयास करें।';

  @override
  String get uploadingVoiceProfile => 'आपकी वॉइस प्रोफाइल अपलोड हो रही है….';

  @override
  String get memorizingYourVoice => 'आपकी आवाज़ याद की जा रही है…';

  @override
  String get personalizingExperience => 'आपका अनुभव व्यक्तिगत किया जा रहा है…';

  @override
  String get keepSpeakingUntil100 => '100% तक पहुंचने तक बोलते रहें।';

  @override
  String get greatJobAlmostThere => 'शानदार काम, आप लगभग वहां हैं';

  @override
  String get soCloseJustLittleMore => 'बस थोड़ा और';

  @override
  String get notificationFrequency => 'सूचना आवृत्ति';

  @override
  String get controlNotificationFrequency => 'नियंत्रित करें कि Omi आपको कितनी बार सक्रिय सूचनाएं भेजता है।';

  @override
  String get yourScore => 'आपका स्कोर';

  @override
  String get dailyScoreBreakdown => 'दैनिक स्कोर विवरण';

  @override
  String get todaysScore => 'आज का स्कोर';

  @override
  String get tasksCompleted => 'कार्य पूर्ण';

  @override
  String get completionRate => 'पूर्णता दर';

  @override
  String get howItWorks => 'यह कैसे काम करता है';

  @override
  String get dailyScoreExplanation =>
      'आपका दैनिक स्कोर कार्य पूर्णता पर आधारित है। अपना स्कोर सुधारने के लिए अपने कार्य पूरे करें!';

  @override
  String get notificationFrequencyDescription =>
      'नियंत्रित करें कि Omi आपको कितनी बार सक्रिय सूचनाएं और अनुस्मारक भेजता है।';

  @override
  String get sliderOff => 'बंद';

  @override
  String get sliderMax => 'अधिकतम';

  @override
  String summaryGeneratedFor(String date) {
    return '$date के लिए सारांश बनाया गया';
  }

  @override
  String get failedToGenerateSummary => 'सारांश बनाने में विफल। सुनिश्चित करें कि उस दिन की बातचीत मौजूद है।';

  @override
  String get recap => 'रीकैप';

  @override
  String deleteQuoted(String name) {
    return '\"$name\" हटाएं';
  }

  @override
  String moveConversationsTo(int count) {
    return '$count बातचीत को यहां ले जाएं:';
  }

  @override
  String get noFolder => 'कोई फ़ोल्डर नहीं';

  @override
  String get removeFromAllFolders => 'सभी फ़ोल्डरों से हटाएं';

  @override
  String get searchAppsPlaceholder => '1500+ ऐप्स में खोजें';

  @override
  String get filters => 'फ़िल्टर';

  @override
  String get frequencyOff => 'बंद';

  @override
  String get frequencyMinimal => 'न्यूनतम';

  @override
  String get frequencyLow => 'कम';

  @override
  String get frequencyBalanced => 'संतुलित';

  @override
  String get frequencyHigh => 'उच्च';

  @override
  String get frequencyMaximum => 'अधिकतम';

  @override
  String get frequencyDescOff => 'कोई सक्रिय सूचनाएं नहीं';

  @override
  String get frequencyDescMinimal => 'केवल ज़रूरी बातें, लगभग 1–3 प्रतिदिन';

  @override
  String get frequencyDescLow => 'केवल ज़रूरी बातें, लगभग 3–5 प्रतिदिन';

  @override
  String get frequencyDescBalanced => 'उपयोगी सुझाव, लगभग 5–8 प्रतिदिन';

  @override
  String get frequencyDescHigh => 'और सुझाव, लगभग 6–9 प्रतिदिन';

  @override
  String get frequencyDescMaximum => 'हर उपयोगी संबंध, प्रतिदिन अधिकतम 9';

  @override
  String get clearChatQuestion => 'चैट साफ करें?';

  @override
  String get syncingMessages => 'सर्वर के साथ संदेश सिंक हो रहे हैं…';

  @override
  String get chatAppsTitle => 'चैट ऐप्स';

  @override
  String get selectApp => 'ऐप चुनें';

  @override
  String get noChatAppsEnabled => 'कोई चैट ऐप सक्षम नहीं है।\nकुछ जोड़ने के लिए \"ऐप्स सक्षम करें\" पर टैप करें।';

  @override
  String get disable => 'अक्षम करें';

  @override
  String get photoLibrary => 'फोटो लाइब्रेरी';

  @override
  String get chooseFile => 'फ़ाइल चुनें';

  @override
  String get connectAiAssistantsToYourData => 'AI सहायकों को अपने डेटा से जोड़ें';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'होमपेज पर अपने व्यक्तिगत लक्ष्यों को ट्रैक करें';

  @override
  String get deleteRecording => 'रिकॉर्डिंग हटाएं';

  @override
  String get thisCannotBeUndone => 'यह पूर्ववत नहीं किया जा सकता।';

  @override
  String get sdCard => 'SD कार्ड';

  @override
  String get fromSd => 'SD से';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'सिंक हो रहा है';

  @override
  String get failedStatus => 'विफल';

  @override
  String etaLabel(String time) {
    return 'अनुमानित समय: $time';
  }

  @override
  String get phone => 'फोन';

  @override
  String get cancelSync => 'सिंक रद्द करें';

  @override
  String get cancelSyncMessage => 'पहले से डाउनलोड किया गया डेटा सहेजा जाएगा। आप बाद में फिर से शुरू कर सकते हैं।';

  @override
  String get syncCancelled => 'सिंक रद्द कर दिया गया';

  @override
  String get deleteProcessedFiles => 'संसाधित फ़ाइलें हटाएं';

  @override
  String get processedFilesDeleted => 'संसाधित फ़ाइलें हटा दी गईं';

  @override
  String get deviceNotResponding => 'डिवाइस ने प्रतिक्रिया नहीं दी। कृपया पुनः प्रयास करें।';

  @override
  String get sdCardProcessing => 'SD कार्ड प्रोसेसिंग';

  @override
  String sdCardProcessingMessage(int count) {
    return '$count रिकॉर्डिंग प्रोसेस हो रही हैं। फ़ाइलें बाद में SD कार्ड से हटा दी जाएंगी।';
  }

  @override
  String get process => 'प्रोसेस करें';

  @override
  String get processingFailed => 'प्रोसेसिंग विफल';

  @override
  String get downloadingFromSdCard => 'SD कार्ड से डाउनलोड हो रहा है';

  @override
  String conversationsCreated(int count) {
    return '$count वार्तालाप बनाए गए';
  }

  @override
  String get internetRequired => 'प्रोसेसिंग के लिए इंटरनेट कनेक्शन आवश्यक है';

  @override
  String get processAudio => 'ऑडियो प्रोसेस करें';

  @override
  String get start => 'शुरू करें';

  @override
  String get noRecordings => 'कोई रिकॉर्डिंग नहीं';

  @override
  String get audioFromOmiWillAppearHere => 'Omi से ऑडियो यहां दिखाई देगा';

  @override
  String get deleteProcessed => 'प्रोसेस किए गए हटाएं';

  @override
  String get tryDifferentFilter => 'कोई अलग फ़िल्टर आज़माएं';

  @override
  String get recordings => 'रिकॉर्डिंग';

  @override
  String get enableRemindersAccess =>
      'Apple रिमाइंडर का उपयोग करने के लिए कृपया सेटिंग्स में रिमाइंडर एक्सेस सक्षम करें';

  @override
  String todayAtTime(String time) {
    return 'आज $time पर';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'कल $time पर';
  }

  @override
  String get lessThanAMinute => 'एक मिनट से कम';

  @override
  String estimatedMinutes(int count) {
    return '~$count मिनट';
  }

  @override
  String estimatedHours(int count) {
    return '~$count घंटे';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'अनुमानित: $time शेष';
  }

  @override
  String get summarizingConversation => 'बातचीत का सारांश…\nइसमें कुछ सेकंड लग सकते हैं';

  @override
  String get resummarizingConversation => 'बातचीत का पुनः सारांश…\nइसमें कुछ सेकंड लग सकते हैं';

  @override
  String get nothingInterestingRetry => 'कुछ दिलचस्प नहीं मिला,\nक्या आप फिर से कोशिश करना चाहते हैं?';

  @override
  String get noSummaryForConversation => 'इस बातचीत के लिए\nकोई सारांश उपलब्ध नहीं है।';

  @override
  String get unknownLocation => 'अज्ञात स्थान';

  @override
  String get couldNotLoadMap => 'मानचित्र लोड नहीं हो सका';

  @override
  String get triggerConversationIntegration => 'बातचीत निर्माण एकीकरण ट्रिगर करें';

  @override
  String get webhookUrlNotSet => 'Webhook URL सेट नहीं है';

  @override
  String get setWebhookUrlInSettings =>
      'इस सुविधा का उपयोग करने के लिए कृपया डेवलपर सेटिंग्स में webhook URL सेट करें।';

  @override
  String get sendWebUrl => 'वेब URL भेजें';

  @override
  String get sendTranscript => 'प्रतिलिपि भेजें';

  @override
  String get sendSummary => 'सारांश भेजें';

  @override
  String get debugModeDetected => 'डीबग मोड का पता चला';

  @override
  String get performanceReduced => 'प्रदर्शन कम हो सकता है';

  @override
  String autoClosingInSeconds(int seconds) {
    return '$seconds सेकंड में स्वचालित रूप से बंद हो रहा है';
  }

  @override
  String get modelRequired => 'मॉडल आवश्यक';

  @override
  String get downloadWhisperModel => 'डिवाइस पर ट्रांसक्रिप्शन का उपयोग करने के लिए व्हिस्पर मॉडल डाउनलोड करें';

  @override
  String get deviceNotCompatible => 'आपका डिवाइस ऑन-डिवाइस ट्रांसक्रिप्शन के साथ संगत नहीं है';

  @override
  String get deviceRequirements => 'आपका डिवाइस ऑन-डिवाइस ट्रांसक्रिप्शन की आवश्यकताओं को पूरा नहीं करता।';

  @override
  String get willLikelyCrash => 'इसे सक्षम करने से ऐप क्रैश या फ्रीज हो सकता है।';

  @override
  String get transcriptionSlowerLessAccurate => 'ट्रांसक्रिप्शन काफी धीमा और कम सटीक होगा।';

  @override
  String get proceedAnyway => 'फिर भी जारी रखें';

  @override
  String get olderDeviceDetected => 'पुराना डिवाइस पाया गया';

  @override
  String get onDeviceSlower => 'इस डिवाइस पर ऑन-डिवाइस ट्रांसक्रिप्शन धीमा हो सकता है।';

  @override
  String get batteryUsageHigher => 'बैटरी उपयोग क्लाउड ट्रांसक्रिप्शन से अधिक होगा।';

  @override
  String get considerOmiCloud => 'बेहतर प्रदर्शन के लिए Omi Cloud का उपयोग करने पर विचार करें।';

  @override
  String get highResourceUsage => 'उच्च संसाधन उपयोग';

  @override
  String get onDeviceIntensive => 'ऑन-डिवाइस ट्रांसक्रिप्शन कम्प्यूटेशनल रूप से गहन है।';

  @override
  String get batteryDrainIncrease => 'बैटरी की खपत काफी बढ़ जाएगी।';

  @override
  String get deviceMayWarmUp => 'लंबे समय तक उपयोग के दौरान डिवाइस गर्म हो सकता है।';

  @override
  String get speedAccuracyLower => 'गति और सटीकता क्लाउड मॉडल से कम हो सकती है।';

  @override
  String get cloudProvider => 'क्लाउड प्रदाता';

  @override
  String get viewUsage => 'उपयोग देखें';

  @override
  String get localProcessingInfo =>
      'ऑडियो स्थानीय रूप से प्रोसेस होता है। ऑफलाइन काम करता है, अधिक निजी है, लेकिन अधिक बैटरी का उपयोग करता है।';

  @override
  String get model => 'मॉडल';

  @override
  String get performanceWarning => 'प्रदर्शन चेतावनी';

  @override
  String get largeModelWarning =>
      'यह मॉडल बड़ा है और मोबाइल डिवाइस पर ऐप क्रैश हो सकता है या बहुत धीमे चल सकता है।\n\n\"small\" या \"base\" की सिफारिश की जाती है।';

  @override
  String get usingNativeIosSpeech => 'मूल iOS स्पीच रिकग्निशन का उपयोग';

  @override
  String get noModelDownloadRequired =>
      'आपके डिवाइस का नेटिव स्पीच इंजन उपयोग किया जाएगा। कोई मॉडल डाउनलोड आवश्यक नहीं।';

  @override
  String get modelReady => 'मॉडल तैयार';

  @override
  String get redownload => 'पुनः डाउनलोड करें';

  @override
  String get doNotCloseApp => 'कृपया ऐप बंद न करें।';

  @override
  String get downloading => 'डाउनलोड हो रहा है…';

  @override
  String get downloadModel => 'मॉडल डाउनलोड करें';

  @override
  String estimatedSize(String size) {
    return 'अनुमानित आकार: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'उपलब्ध स्थान: $space';
  }

  @override
  String get notEnoughSpace => 'चेतावनी: पर्याप्त स्थान नहीं!';

  @override
  String get download => 'डाउनलोड';

  @override
  String downloadError(String error) {
    return 'डाउनलोड त्रुटि: $error';
  }

  @override
  String get cancelled => 'रद्द';

  @override
  String get deviceNotCompatibleTitle => 'डिवाइस संगत नहीं है';

  @override
  String get deviceNotMeetRequirements => 'आपका डिवाइस ऑन-डिवाइस ट्रांसक्रिप्शन की आवश्यकताओं को पूरा नहीं करता।';

  @override
  String get transcriptionSlowerOnDevice => 'इस डिवाइस पर ऑन-डिवाइस ट्रांसक्रिप्शन धीमा हो सकता है।';

  @override
  String get computationallyIntensive => 'ऑन-डिवाइस ट्रांसक्रिप्शन कम्प्यूटेशनली गहन है।';

  @override
  String get batteryDrainSignificantly => 'बैटरी की खपत काफी बढ़ जाएगी।';

  @override
  String get audioProcessedLocally =>
      'ऑडियो स्थानीय रूप से संसाधित होता है। ऑफ़लाइन काम करता है, अधिक निजी, लेकिन अधिक बैटरी उपयोग करता है।';

  @override
  String get languageLabel => 'भाषा';

  @override
  String get modelLabel => 'मॉडल';

  @override
  String get modelTooLargeWarning =>
      'यह मॉडल बड़ा है और मोबाइल डिवाइस पर ऐप क्रैश या बहुत धीमा हो सकता है।\n\nsmall या base की सिफारिश की जाती है।';

  @override
  String get nativeEngineNoDownload => 'आपके डिवाइस का मूल स्पीच इंजन उपयोग किया जाएगा। मॉडल डाउनलोड की आवश्यकता नहीं।';

  @override
  String modelReadyWithName(String model) {
    return 'मॉडल तैयार ($model)';
  }

  @override
  String get reDownload => 'पुनः डाउनलोड';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return '$model डाउनलोड हो रहा है: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return '$model तैयार हो रहा है…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'डाउनलोड त्रुटि: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'अनुमानित आकार: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'उपलब्ध स्थान: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Omi का लाइव ट्रांसक्रिप्शन रियल-टाइम बातचीत के लिए बना है और बताता है कि किसने क्या कहा।';

  @override
  String get reset => 'रीसेट';

  @override
  String get useTemplateFrom => 'टेम्पलेट का उपयोग करें';

  @override
  String get selectProviderTemplate => 'प्रदाता टेम्पलेट चुनें…';

  @override
  String get quicklyPopulateResponse => 'ज्ञात प्रदाता प्रतिक्रिया प्रारूप से जल्दी भरें';

  @override
  String get quicklyPopulateRequest => 'ज्ञात प्रदाता अनुरोध प्रारूप से जल्दी भरें';

  @override
  String get invalidJsonError => 'अमान्य JSON';

  @override
  String downloadModelWithName(String model) {
    return 'मॉडल डाउनलोड करें ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'मॉडल: $model';
  }

  @override
  String get device => 'डिवाइस';

  @override
  String get chatAssistantsTitle => 'चैट सहायक';

  @override
  String get permissionReadConversations => 'बातचीत पढ़ें';

  @override
  String get permissionReadMemories => 'यादें पढ़ें';

  @override
  String get permissionReadTasks => 'कार्य पढ़ें';

  @override
  String get permissionCreateConversations => 'बातचीत बनाएं';

  @override
  String get permissionCreateMemories => 'यादें बनाएं';

  @override
  String get permissionTypeAccess => 'पहुंच';

  @override
  String get permissionTypeCreate => 'बनाएं';

  @override
  String get permissionTypeTrigger => 'ट्रिगर';

  @override
  String get permissionDescReadConversations => 'यह ऐप आपकी बातचीत तक पहुंच सकता है।';

  @override
  String get permissionDescReadMemories => 'यह ऐप आपकी यादों तक पहुंच सकता है।';

  @override
  String get permissionDescReadTasks => 'यह ऐप आपके कार्यों तक पहुंच सकता है।';

  @override
  String get permissionDescCreateConversations => 'यह ऐप नई बातचीत बना सकता है।';

  @override
  String get permissionDescCreateMemories => 'यह ऐप नई यादें बना सकता है।';

  @override
  String get realtimeListening => 'रीयलटाइम सुनना';

  @override
  String get setupCompleted => 'पूर्ण';

  @override
  String get pleaseSelectRating => 'कृपया रेटिंग चुनें';

  @override
  String get writeReviewOptional => 'समीक्षा लिखें (वैकल्पिक)';

  @override
  String get setupQuestionsIntro => 'आइए आपको बेहतर जानने के लिए कुछ सवाल पूछें';

  @override
  String get setupQuestionProfession => 'आपका पेशा क्या है?';

  @override
  String get setupQuestionUsage => 'आप Omi का उपयोग कहां करेंगे?';

  @override
  String get setupQuestionAge => 'आपकी आयु सीमा क्या है?';

  @override
  String get setupAnswerAllQuestions => 'कृपया सभी प्रश्नों का उत्तर दें';

  @override
  String get setupSkipHelp => 'छोड़ें';

  @override
  String get professionEntrepreneur => 'उद्यमी';

  @override
  String get professionSoftwareEngineer => 'सॉफ्टवेयर इंजीनियर';

  @override
  String get professionProductManager => 'प्रोडक्ट मैनेजर';

  @override
  String get professionExecutive => 'कार्यकारी';

  @override
  String get professionSales => 'बिक्री';

  @override
  String get professionStudent => 'छात्र';

  @override
  String get usageAtWork => 'काम पर';

  @override
  String get usageIrlEvents => 'वास्तविक जीवन की घटनाओं में';

  @override
  String get usageOnline => 'ऑनलाइन मीटिंग में';

  @override
  String get usageSocialSettings => 'सामाजिक परिस्थितियों में';

  @override
  String get usageEverywhere => 'हर जगह';

  @override
  String get customBackendUrlTitle => 'कस्टम बैकएंड URL';

  @override
  String get backendUrlLabel => 'बैकएंड URL';

  @override
  String get saveUrlButton => 'URL सहेजें';

  @override
  String get enterBackendUrlError => 'कृपया बैकएंड URL दर्ज करें';

  @override
  String get urlMustEndWithSlashError => 'URL \"/\" से समाप्त होना चाहिए';

  @override
  String get invalidUrlError => 'कृपया एक वैध URL दर्ज करें';

  @override
  String get backendUrlSavedSuccess => 'बैकएंड URL सफलतापूर्वक सहेजा गया!';

  @override
  String get signInTitle => 'साइन इन करें';

  @override
  String get signInButton => 'साइन इन करें';

  @override
  String get enterEmailError => 'कृपया अपना ईमेल दर्ज करें';

  @override
  String get invalidEmailError => 'कृपया एक वैध ईमेल दर्ज करें';

  @override
  String get enterPasswordError => 'कृपया अपना पासवर्ड दर्ज करें';

  @override
  String get passwordMinLengthError => 'पासवर्ड कम से कम 8 अक्षरों का होना चाहिए';

  @override
  String get signInSuccess => 'साइन इन सफल!';

  @override
  String get alreadyHaveAccountLogin => 'पहले से खाता है? लॉग इन करें';

  @override
  String get emailLabel => 'ईमेल';

  @override
  String get passwordLabel => 'पासवर्ड';

  @override
  String get createAccountTitle => 'खाता बनाएं';

  @override
  String get nameLabel => 'नाम';

  @override
  String get repeatPasswordLabel => 'पासवर्ड दोहराएं';

  @override
  String get signUpButton => 'साइन अप करें';

  @override
  String get enterNameError => 'कृपया अपना नाम दर्ज करें';

  @override
  String get passwordsDoNotMatch => 'पासवर्ड मेल नहीं खाते';

  @override
  String get signUpSuccess => 'साइन अप सफल!';

  @override
  String get loadingKnowledgeGraph => 'ज्ञान ग्राफ़ लोड हो रहा है…';

  @override
  String get noKnowledgeGraphYet => 'अभी तक कोई ज्ञान ग्राफ़ नहीं';

  @override
  String get buildingKnowledgeGraphFromMemories => 'यादों से ज्ञान ग्राफ़ बनाया जा रहा है…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'जब आप नई यादें बनाएंगे तो आपका ज्ञान ग्राफ़ स्वचालित रूप से बनेगा।';

  @override
  String get buildGraphButton => 'ग्राफ़ बनाएं';

  @override
  String get checkOutMyMemoryGraph => 'मेरा मेमोरी ग्राफ़ देखें!';

  @override
  String get getButton => 'प्राप्त करें';

  @override
  String openingApp(String appName) {
    return '$appName खुल रहा है…';
  }

  @override
  String get writeSomething => 'कुछ लिखें';

  @override
  String get submitReply => 'जवाब भेजें';

  @override
  String get editYourReply => 'अपना जवाब संपादित करें';

  @override
  String get replyToReview => 'समीक्षा का जवाब दें';

  @override
  String get rateAndReviewThisApp => 'इस ऐप को रेट और समीक्षा करें';

  @override
  String get noChangesInReview => 'समीक्षा में अपडेट करने के लिए कोई बदलाव नहीं।';

  @override
  String get cantRateWithoutInternet => 'इंटरनेट कनेक्शन के बिना ऐप को रेट नहीं कर सकते।';

  @override
  String get appAnalytics => 'ऐप एनालिटिक्स';

  @override
  String get learnMoreLink => 'अधिक जानें';

  @override
  String get moneyEarned => 'कमाई';

  @override
  String get writeYourReply => 'अपना जवाब लिखें…';

  @override
  String get replySentSuccessfully => 'जवाब सफलतापूर्वक भेजा गया';

  @override
  String failedToSendReply(String error) {
    return 'जवाब भेजने में विफल: $error';
  }

  @override
  String get send => 'भेजें';

  @override
  String starFilter(int count) {
    return '$count स्टार';
  }

  @override
  String get noReviewsFound => 'कोई समीक्षा नहीं मिली';

  @override
  String get editReply => 'जवाब संपादित करें';

  @override
  String get reply => 'जवाब';

  @override
  String starFilterLabel(int count) {
    return '$count सितारा';
  }

  @override
  String get sharePublicLink => 'सार्वजनिक लिंक साझा करें';

  @override
  String get connectedKnowledgeData => 'कनेक्टेड ज्ञान डेटा';

  @override
  String get enterName => 'नाम दर्ज करें';

  @override
  String get goal => 'लक्ष्य';

  @override
  String get tapToTrackThisGoal => 'इस लक्ष्य को ट्रैक करने के लिए टैप करें';

  @override
  String get tapToSetAGoal => 'लक्ष्य सेट करने के लिए टैप करें';

  @override
  String get processedConversations => 'संसाधित वार्तालाप';

  @override
  String get updatedConversations => 'अपडेट की गई वार्तालाप';

  @override
  String get newConversations => 'नई वार्तालाप';

  @override
  String get summaryTemplate => 'सारांश टेम्पलेट';

  @override
  String get suggestedTemplates => 'सुझाए गए टेम्पलेट';

  @override
  String get otherTemplates => 'अन्य टेम्पलेट';

  @override
  String get availableTemplates => 'उपलब्ध टेम्पलेट';

  @override
  String get getCreative => 'रचनात्मक बनें';

  @override
  String get defaultLabel => 'डिफ़ॉल्ट';

  @override
  String get lastUsedLabel => 'अंतिम उपयोग';

  @override
  String get setDefaultApp => 'डिफ़ॉल्ट ऐप सेट करें';

  @override
  String setDefaultAppContent(String appName) {
    return 'क्या $appName को आपके डिफ़ॉल्ट सारांश ऐप के रूप में सेट करें?\n\nइस ऐप का उपयोग स्वचालित रूप से सभी भविष्य की बातचीत के सारांश के लिए किया जाएगा।';
  }

  @override
  String get setDefaultButton => 'डिफ़ॉल्ट सेट करें';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName को डिफ़ॉल्ट सारांश ऐप के रूप में सेट किया गया';
  }

  @override
  String get createCustomTemplate => 'कस्टम टेम्पलेट बनाएं';

  @override
  String get allTemplates => 'सभी टेम्पलेट';

  @override
  String failedToInstallApp(String appName) {
    return '$appName इंस्टॉल करने में विफल। कृपया पुनः प्रयास करें।';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return '$appName इंस्टॉल करने में त्रुटि: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'वक्ता $speakerId टैग करें';
  }

  @override
  String get personNameAlreadyExists => 'यह नाम पहले से मौजूद है';

  @override
  String get selectYouFromList => 'सूची से अपना नाम चुनें';

  @override
  String get enterPersonsName => 'व्यक्ति का नाम दर्ज करें';

  @override
  String get addPerson => 'व्यक्ति जोड़ें';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'इस वक्ता के अन्य खंड टैग करें ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'अन्य खंड टैग करें';

  @override
  String get managePeople => 'लोगों को प्रबंधित करें';

  @override
  String get shareViaSms => 'SMS के माध्यम से साझा करें';

  @override
  String get selectContactsToShareSummary => 'अपनी बातचीत का सारांश साझा करने के लिए संपर्क चुनें';

  @override
  String get searchContactsHint => 'संपर्क खोजें';

  @override
  String contactsSelectedCount(int count) {
    return '$count चयनित';
  }

  @override
  String get clearAllSelection => 'सभी साफ करें';

  @override
  String get selectContactsToShare => 'साझा करने के लिए संपर्क चुनें';

  @override
  String shareWithContactCount(int count) {
    return '$count संपर्क के साथ साझा करें';
  }

  @override
  String shareWithContactsCount(int count) {
    return '$count संपर्कों के साथ साझा करें';
  }

  @override
  String get contactsPermissionRequired => 'संपर्क अनुमति आवश्यक है';

  @override
  String get contactsPermissionRequiredForSms => 'SMS के माध्यम से साझा करने के लिए संपर्क अनुमति आवश्यक है';

  @override
  String get grantContactsPermissionForSms => 'कृपया SMS के माध्यम से साझा करने के लिए संपर्क अनुमति दें';

  @override
  String get noContactsWithPhoneNumbers => 'फ़ोन नंबर वाला कोई संपर्क नहीं मिला';

  @override
  String get noContactsMatchSearch => 'कोई संपर्क आपकी खोज से मेल नहीं खाता';

  @override
  String get failedToLoadContacts => 'संपर्क लोड करने में विफल';

  @override
  String get failedToPrepareConversationForSharing =>
      'साझा करने के लिए बातचीत तैयार करने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get couldNotOpenSmsApp => 'SMS ऐप नहीं खोला जा सका। कृपया पुनः प्रयास करें।';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'यहाँ हमने अभी जो चर्चा की वह है: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item क्लिपबोर्ड पर कॉपी किया गया';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return '$deviceName से कनेक्ट हो रहा है';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return '$deviceName से कनेक्ट करें';
  }

  @override
  String get recordingDetails => 'रिकॉर्डिंग विवरण';

  @override
  String get storageLocationSdCard => 'SD कार्ड';

  @override
  String get storageLocationLimitlessPendant => 'Limitless पेंडेंट';

  @override
  String get storageLocationPhone => 'फोन';

  @override
  String get storageLocationPhoneMemory => 'फोन मेमोरी';

  @override
  String storedOnDevice(String deviceName) {
    return '$deviceName पर संग्रहीत';
  }

  @override
  String get transferring => 'ट्रांसफर हो रहा है';

  @override
  String get transferRequired => 'ट्रांसफर आवश्यक';

  @override
  String get downloadingAudioFromSdCard => 'SD कार्ड से ऑडियो डाउनलोड हो रहा है';

  @override
  String get transferRequiredDescription => 'इस रिकॉर्डिंग को चलाने के लिए आपको इसे अपने फोन में ट्रांसफर करना होगा।';

  @override
  String get cancelTransfer => 'ट्रांसफर रद्द करें';

  @override
  String get transferToPhone => 'फोन में ट्रांसफर करें';

  @override
  String get privateAndSecureOnDevice => 'इस फ़ोन पर सेव है';

  @override
  String get recordingInfo => 'रिकॉर्डिंग जानकारी';

  @override
  String get transferInProgress => 'ट्रांसफर जारी है';

  @override
  String get shareRecording => 'रिकॉर्डिंग साझा करें';

  @override
  String get deleteRecordingConfirmation => 'यह पूर्ववत नहीं किया जा सकता।';

  @override
  String get recordingIdLabel => 'रिकॉर्डिंग ID';

  @override
  String get dateTimeLabel => 'दिनांक और समय';

  @override
  String get durationLabel => 'अवधि';

  @override
  String get audioFormatLabel => 'ऑडियो प्रारूप';

  @override
  String get storageLocationLabel => 'संग्रहण स्थान';

  @override
  String get estimatedSizeLabel => 'अनुमानित आकार';

  @override
  String get deviceModelLabel => 'डिवाइस मॉडल';

  @override
  String get deviceIdLabel => 'डिवाइस ID';

  @override
  String get statusLabel => 'स्थिति';

  @override
  String get statusProcessed => 'प्रोसेस किया गया';

  @override
  String get statusUnprocessed => 'प्रोसेस नहीं किया गया';

  @override
  String get transferCompleteMessage => 'ट्रांसफर पूर्ण। अब आप यह रिकॉर्डिंग चला सकते हैं।';

  @override
  String transferFailedMessage(String error) {
    return 'ट्रांसफर विफल: $error';
  }

  @override
  String get transferCancelled => 'ट्रांसफर रद्द कर दिया गया';

  @override
  String get bluetoothSyncEnabled => 'ब्लूटूथ सिंक सक्षम';

  @override
  String get bluetooth => 'ब्लूटूथ';

  @override
  String get bleSpeed => '~30 KB/s BLE के माध्यम से';

  @override
  String get bluetoothMethodDescription =>
      'मानक ब्लूटूथ लो एनर्जी कनेक्शन का उपयोग करता है। धीमा लेकिन आपके WiFi कनेक्शन को प्रभावित नहीं करता।';

  @override
  String get selected => 'चयनित';

  @override
  String get selectOption => 'चुनें';

  @override
  String get lowBatteryAlertTitle => 'कम बैटरी अलर्ट';

  @override
  String lowBatteryAlertBody(int level) {
    return 'आपकी बैटरी $level% पर है। रिचार्ज करने का समय! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi पूरी तरह चार्ज हो गया है';

  @override
  String get batteryFullyChargedBody => 'आपका Omi डिवाइस पूरी तरह चार्ज हो गया है। इसे अनप्लग कर सकते हैं!';

  @override
  String get deviceDisconnectedNotificationTitle => 'आपका Omi डिवाइस डिस्कनेक्ट हो गया';

  @override
  String get deviceDisconnectedNotificationBody => 'कृपया Omi का उपयोग जारी रखने के लिए पुनः कनेक्ट करें।';

  @override
  String get firmwareUpdateAvailable => 'फर्मवेयर अपडेट उपलब्ध';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'आपके Omi डिवाइस के लिए एक नया फर्मवेयर अपडेट ($version) उपलब्ध है। क्या आप अभी अपडेट करना चाहते हैं?';
  }

  @override
  String get later => 'बाद में';

  @override
  String get appDeletedSuccessfully => 'ऐप सफलतापूर्वक हटा दिया गया';

  @override
  String get appDeleteFailed => 'ऐप हटाने में विफल। कृपया बाद में पुन: प्रयास करें।';

  @override
  String get appVisibilityChangedSuccessfully =>
      'ऐप दृश्यता सफलतापूर्वक बदल दी गई। प्रतिबिंबित होने में कुछ मिनट लग सकते हैं।';

  @override
  String get errorActivatingAppIntegration =>
      'ऐप सक्रिय करने में त्रुटि। यदि यह एकीकरण ऐप है, तो सुनिश्चित करें कि सेटअप पूरा हो गया है।';

  @override
  String get errorUpdatingAppStatus => 'ऐप स्थिति अपडेट करते समय एक त्रुटि हुई।';

  @override
  String get calculatingETA => 'समय का अनुमान लगा रहे हैं…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'लगभग $minutes मिनट शेष';
  }

  @override
  String get aboutAMinuteRemaining => 'लगभग एक मिनट शेष';

  @override
  String get almostDone => 'लगभग पूर्ण';

  @override
  String get omiSays => 'Omi कहता है';

  @override
  String get analyzingYourData => 'आपके डेटा का विश्लेषण हो रहा है…';

  @override
  String migratingToProtection(String level) {
    return '$level सुरक्षा में माइग्रेट हो रहा है…';
  }

  @override
  String get noDataToMigrateFinalizing => 'माइग्रेट करने के लिए कोई डेटा नहीं, अंतिम चरण में…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return '$itemType माइग्रेट हो रहे हैं ($percentage%)';
  }

  @override
  String get allObjectsMigratedFinalizing => 'सभी ऑब्जेक्ट माइग्रेट हो गए, अंतिम चरण में…';

  @override
  String get migrationErrorOccurred => 'माइग्रेशन के दौरान त्रुटि हुई। कृपया पुनः प्रयास करें।';

  @override
  String get migrationComplete => 'माइग्रेशन पूर्ण';

  @override
  String dataProtectedWithSettings(String level) {
    return 'आपका डेटा अब नई $level सेटिंग्स से सुरक्षित है।';
  }

  @override
  String get chatsLowercase => 'चैट';

  @override
  String get dataLowercase => 'डेटा';

  @override
  String get fallNotificationTitle => 'गिरने का पता चला';

  @override
  String get fallNotificationBody => 'ऐसा लगता है कि आप गिर गए हैं। क्या आप ठीक हैं?';

  @override
  String get importantConversationTitle => 'महत्वपूर्ण बातचीत';

  @override
  String get importantConversationBody => 'आपकी अभी एक महत्वपूर्ण बातचीत हुई। सारांश साझा करने के लिए टैप करें।';

  @override
  String get templateName => 'टेम्पलेट नाम';

  @override
  String get templateNameHint => 'उदा. मीटिंग कार्य एक्सट्रैक्टर';

  @override
  String get nameMustBeAtLeast3Characters => 'नाम कम से कम 3 अक्षर का होना चाहिए';

  @override
  String get conversationPromptHint => 'उदा., दी गई बातचीत से कार्य, लिए गए निर्णय और मुख्य बिंदु निकालें।';

  @override
  String get pleaseEnterAppPrompt => 'कृपया अपने ऐप के लिए एक प्रॉम्प्ट दर्ज करें';

  @override
  String get promptMustBeAtLeast10Characters => 'प्रॉम्प्ट कम से कम 10 अक्षर का होना चाहिए';

  @override
  String get anyoneCanDiscoverTemplate => 'कोई भी आपका टेम्पलेट खोज सकता है';

  @override
  String get onlyYouCanUseTemplate => 'केवल आप इस टेम्पलेट का उपयोग कर सकते हैं';

  @override
  String get generatingDescription => 'विवरण जनरेट हो रहा है…';

  @override
  String get creatingAppIcon => 'ऐप आइकन बनाया जा रहा है…';

  @override
  String get installingApp => 'ऐप इंस्टॉल हो रहा है…';

  @override
  String get appCreatedAndInstalled => 'ऐप बनाया और इंस्टॉल किया गया!';

  @override
  String get appCreatedSuccessfully => 'ऐप सफलतापूर्वक बनाया गया!';

  @override
  String get failedToCreateApp => 'ऐप बनाने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get addAppSelectCoreCapability => 'कृपया अपने ऐप के लिए एक और मुख्य क्षमता चुनें';

  @override
  String get addAppSelectPaymentPlan => 'कृपया भुगतान योजना चुनें और अपने ऐप के लिए कीमत दर्ज करें';

  @override
  String get addAppSelectCapability => 'कृपया अपने ऐप के लिए कम से कम एक क्षमता चुनें';

  @override
  String get addAppSelectLogo => 'कृपया अपने ऐप के लिए एक लोगो चुनें';

  @override
  String get addAppEnterChatPrompt => 'कृपया अपने ऐप के लिए चैट प्रॉम्प्ट दर्ज करें';

  @override
  String get addAppEnterConversationPrompt => 'कृपया अपने ऐप के लिए वार्तालाप प्रॉम्प्ट दर्ज करें';

  @override
  String get addAppSelectTriggerEvent => 'कृपया अपने ऐप के लिए ट्रिगर इवेंट चुनें';

  @override
  String get addAppEnterWebhookUrl => 'कृपया अपने ऐप के लिए वेबहुक URL दर्ज करें';

  @override
  String get addAppSelectCategory => 'कृपया अपने ऐप के लिए एक श्रेणी चुनें';

  @override
  String get addAppFillRequiredFields => 'कृपया सभी आवश्यक फ़ील्ड सही ढंग से भरें';

  @override
  String get addAppUpdatedSuccess => 'ऐप सफलतापूर्वक अपडेट हुआ 🚀';

  @override
  String get addAppUpdateFailed => 'अपडेट विफल। कृपया बाद में पुनः प्रयास करें';

  @override
  String get addAppSubmittedSuccess => 'ऐप सफलतापूर्वक सबमिट हुआ 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'फ़ाइल पिकर खोलने में त्रुटि: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'छवि चुनने में त्रुटि: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'फ़ोटो अनुमति अस्वीकृत। कृपया फ़ोटो एक्सेस की अनुमति दें';

  @override
  String get addAppErrorSelectingImageRetry => 'छवि चुनने में त्रुटि। कृपया पुनः प्रयास करें।';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'थंबनेल चुनने में त्रुटि: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'थंबनेल चुनने में त्रुटि। कृपया पुनः प्रयास करें।';

  @override
  String get addAppCapabilityConflictWithPersona => 'पर्सोना के साथ अन्य क्षमताएं नहीं चुनी जा सकतीं';

  @override
  String get addAppPersonaConflictWithCapabilities => 'पर्सोना को अन्य क्षमताओं के साथ नहीं चुना जा सकता';

  @override
  String get paymentFailedToFetchCountries => 'समर्थित देश प्राप्त करने में विफल। कृपया बाद में पुनः प्रयास करें।';

  @override
  String get paymentFailedToSetDefault => 'डिफ़ॉल्ट भुगतान विधि सेट करने में विफल। कृपया बाद में पुनः प्रयास करें।';

  @override
  String get paymentFailedToSavePaypal => 'PayPal विवरण सहेजने में विफल। कृपया बाद में पुनः प्रयास करें।';

  @override
  String get paypalEmailHint => 'आपका PayPal ईमेल';

  @override
  String get paypalMeLinkHint => 'आपका PayPal.me लिंक';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'सक्रिय';

  @override
  String get paymentStatusConnected => 'कनेक्टेड';

  @override
  String get paymentStatusNotConnected => 'कनेक्ट नहीं';

  @override
  String get paymentAppCost => 'ऐप लागत';

  @override
  String get paymentEnterValidAmount => 'कृपया एक वैध राशि दर्ज करें';

  @override
  String get paymentEnterAmountGreaterThanZero => 'कृपया 0 से अधिक राशि दर्ज करें';

  @override
  String get paymentPlan => 'भुगतान योजना';

  @override
  String get paymentNoneSelected => 'कोई नहीं चुना';

  @override
  String get aiGenPleaseEnterDescription => 'कृपया अपने ऐप के लिए विवरण दर्ज करें';

  @override
  String get aiGenCreatingAppIcon => 'ऐप आइकन बनाया जा रहा है…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'एक त्रुटि हुई: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'ऐप सफलतापूर्वक बनाया गया!';

  @override
  String get aiGenFailedToCreateApp => 'ऐप बनाने में विफल';

  @override
  String get aiGenErrorWhileCreatingApp => 'ऐप बनाते समय एक त्रुटि हुई';

  @override
  String get aiGenFailedToGenerateApp => 'ऐप जनरेट करने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get aiGenFailedToRegenerateIcon => 'आइकन पुनः जनरेट करने में विफल';

  @override
  String get aiGenPleaseGenerateAppFirst => 'कृपया पहले एक ऐप जनरेट करें';

  @override
  String get nextButton => 'अगला';

  @override
  String get connectOmiDevice => 'Omi डिवाइस कनेक्ट करें';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'आप अपना Unlimited Plan $title में बदल रहे हैं।';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'आपका प्लान अपग्रेड शेड्यूल हो गया है और आपकी वर्तमान अवधि समाप्त होने पर सक्रिय होगा।';

  @override
  String get couldNotSchedulePlanChange => 'प्लान परिवर्तन शेड्यूल नहीं हो सका। कृपया पुनः प्रयास करें।';

  @override
  String get subscriptionReactivatedDefault =>
      'आपकी सदस्यता फिर से सक्रिय हो गई है। अभी कोई शुल्क नहीं - आपकी वर्तमान अवधि के अंत में बिल आएगा।';

  @override
  String get subscriptionSuccessfulCharged => 'सदस्यता सफल। आपसे शुल्क लिया गया है।';

  @override
  String get couldNotProcessSubscription => 'सदस्यता प्रोसेस नहीं हो सकी। कृपया पुनः प्रयास करें।';

  @override
  String get couldNotLaunchUpgradePage => 'अपग्रेड पेज खुल नहीं सका। कृपया पुनः प्रयास करें।';

  @override
  String get transcriptionJsonPlaceholder => 'JSON प्रतिलेख';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => 'मूल्य';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'फ़ाइल पिकर खोलने में त्रुटि: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'त्रुटि: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'वार्तालाप सफलतापूर्वक मर्ज किए गए';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count वार्तालाप सफलतापूर्वक मर्ज किए गए';
  }

  @override
  String get actionItemReminderTitle => 'Omi अनुस्मारक';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName डिस्कनेक्ट हो गया';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'कृपया अपने $deviceName का उपयोग जारी रखने के लिए फिर से कनेक्ट करें।';
  }

  @override
  String get onboardingSignIn => 'साइन इन करें';

  @override
  String get onboardingYourName => 'आपका नाम';

  @override
  String get onboardingLanguage => 'भाषा';

  @override
  String get onboardingPermissions => 'अनुमतियाँ';

  @override
  String get onboardingComplete => 'पूर्ण';

  @override
  String get onboardingWelcomeToOmi => 'Omi में आपका स्वागत है';

  @override
  String get onboardingTellUsAboutYourself => 'हमें अपने बारे में बताएं';

  @override
  String get onboardingYoureAllSet => 'आप तैयार हैं';

  @override
  String get searchTranscriptOrSummary => 'ट्रांसक्रिप्ट या सारांश में खोजें';

  @override
  String get appNotAvailable => 'उफ़! ऐसा लगता है कि आप जिस ऐप को खोज रहे हैं वह उपलब्ध नहीं है।';

  @override
  String get failedToConnectTodoist => 'Todoist से कनेक्ट करने में विफल';

  @override
  String get failedToConnectAsana => 'Asana से कनेक्ट करने में विफल';

  @override
  String get failedToConnectGoogleTasks => 'Google Tasks से कनेक्ट करने में विफल';

  @override
  String get failedToConnectClickUp => 'ClickUp से कनेक्ट करने में विफल';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return '$serviceName से कनेक्ट करने में विफल: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Todoist से सफलतापूर्वक कनेक्ट हो गया!';

  @override
  String get failedToConnectTodoistRetry => 'Todoist से कनेक्ट करने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get successfullyConnectedAsana => 'Asana से सफलतापूर्वक कनेक्ट हो गया!';

  @override
  String get failedToConnectAsanaRetry => 'Asana से कनेक्ट करने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get successfullyConnectedGoogleTasks => 'Google Tasks से सफलतापूर्वक कनेक्ट हो गया!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Google Tasks से कनेक्ट करने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get successfullyConnectedClickUp => 'ClickUp से सफलतापूर्वक कनेक्ट हो गया!';

  @override
  String get failedToConnectClickUpRetry => 'ClickUp से कनेक्ट करने में विफल। कृपया पुनः प्रयास करें।';

  @override
  String get successfullyConnectedNotion => 'Notion से सफलतापूर्वक कनेक्ट हो गया!';

  @override
  String get failedToRefreshNotionStatus => 'Notion कनेक्शन स्थिति रीफ़्रेश करने में विफल।';

  @override
  String get successfullyConnectedGoogle => 'Google से सफलतापूर्वक कनेक्ट हो गया!';

  @override
  String get failedToRefreshGoogleStatus => 'Google कनेक्शन स्थिति रीफ़्रेश करने में विफल।';

  @override
  String get successfullyConnectedWhoop => 'Whoop से सफलतापूर्वक कनेक्ट हो गया!';

  @override
  String get failedToRefreshWhoopStatus => 'Whoop कनेक्शन स्थिति रीफ़्रेश करने में विफल।';

  @override
  String get successfullyConnectedGitHub => 'GitHub से सफलतापूर्वक कनेक्ट हो गया!';

  @override
  String get failedToRefreshGitHubStatus => 'GitHub कनेक्शन स्थिति रीफ़्रेश करने में विफल।';

  @override
  String get authFailedToSignInWithGoogle => 'Google से साइन इन विफल, कृपया पुनः प्रयास करें।';

  @override
  String get authenticationFailed => 'प्रमाणीकरण विफल। कृपया पुनः प्रयास करें।';

  @override
  String get authFailedToSignInWithApple => 'Apple से साइन इन विफल, कृपया पुनः प्रयास करें।';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Apple से साइन इन नहीं हो पाया। फिर से कोशिश करें या Google के साथ जारी रखें।';

  @override
  String get authFailedToRetrieveToken => 'Firebase टोकन प्राप्त करने में विफल, कृपया पुनः प्रयास करें।';

  @override
  String get authUnexpectedErrorFirebase =>
      'साइन इन करते समय अप्रत्याशित त्रुटि, Firebase त्रुटि, कृपया पुनः प्रयास करें।';

  @override
  String get authUnexpectedError => 'साइन इन करते समय अप्रत्याशित त्रुटि, कृपया पुनः प्रयास करें';

  @override
  String get accountSignInMethods => 'साइन इन करने के तरीके';

  @override
  String get accountAddSignInMethod => 'साइन इन का तरीका जोड़ें';

  @override
  String get accountAddSignInMethodDetails =>
      'इस Omi खाते में साइन इन करने का एक तरीका जोड़ें। आपका प्लान, रिकॉर्डिंग और इंटीग्रेशन इसी खाते में बने रहेंगे।';

  @override
  String get accountSignInConflictTitle => 'साइन इन का यह तरीका किसी दूसरे खाते से जुड़ा है';

  @override
  String get accountSignInConflictDetails =>
      'आप अभी भी इसी खाते में साइन इन हैं। हर Omi खाते का प्लान, रिकॉर्डिंग और इंटीग्रेशन उसी खाते में रहते हैं।';

  @override
  String get accountSignInMethodAdded => 'साइन इन का तरीका जोड़ दिया गया';

  @override
  String get authFailedToLinkGoogle => 'Google से लिंक करने में विफल, कृपया पुनः प्रयास करें।';

  @override
  String get authFailedToLinkApple => 'Apple से लिंक करने में विफल, कृपया पुनः प्रयास करें।';

  @override
  String get onboardingBluetoothRequired => 'आपके डिवाइस से कनेक्ट करने के लिए ब्लूटूथ अनुमति आवश्यक है।';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'ब्लूटूथ अनुमति अस्वीकृत। कृपया सिस्टम प्राथमिकताओं में अनुमति प्रदान करें।';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'ब्लूटूथ अनुमति स्थिति: $status। कृपया सिस्टम प्राथमिकताएं जांचें।';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'ब्लूटूथ अनुमति जांचने में विफल: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'सूचना अनुमति अस्वीकृत। कृपया सिस्टम प्राथमिकताओं में अनुमति प्रदान करें।';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'सूचना अनुमति अस्वीकृत। कृपया सिस्टम प्राथमिकताएं > सूचनाएं में अनुमति प्रदान करें।';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'सूचना अनुमति स्थिति: $status। कृपया सिस्टम प्राथमिकताएं जांचें।';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'सूचना अनुमति जांचने में विफल: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'कृपया सेटिंग्स > गोपनीयता और सुरक्षा > स्थान सेवाओं में स्थान अनुमति प्रदान करें';

  @override
  String get onboardingMicrophoneRequired => 'रिकॉर्डिंग के लिए माइक्रोफ़ोन अनुमति आवश्यक है।';

  @override
  String get onboardingMicrophoneDenied =>
      'माइक्रोफ़ोन अनुमति अस्वीकृत। कृपया सिस्टम प्राथमिकताएं > गोपनीयता और सुरक्षा > माइक्रोफ़ोन में अनुमति प्रदान करें।';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'माइक्रोफ़ोन अनुमति स्थिति: $status। कृपया सिस्टम प्राथमिकताएं जांचें।';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'माइक्रोफ़ोन अनुमति जांचने में विफल: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'सिस्टम ऑडियो रिकॉर्डिंग के लिए स्क्रीन कैप्चर अनुमति आवश्यक है।';

  @override
  String get onboardingScreenCaptureDenied =>
      'स्क्रीन कैप्चर अनुमति अस्वीकृत। कृपया सिस्टम प्राथमिकताएं > गोपनीयता और सुरक्षा > स्क्रीन रिकॉर्डिंग में अनुमति प्रदान करें।';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'स्क्रीन कैप्चर अनुमति स्थिति: $status। कृपया सिस्टम प्राथमिकताएं जांचें।';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'स्क्रीन कैप्चर अनुमति जांचने में विफल: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'ब्राउज़र मीटिंग का पता लगाने के लिए एक्सेसिबिलिटी अनुमति आवश्यक है।';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'एक्सेसिबिलिटी अनुमति स्थिति: $status। कृपया सिस्टम प्राथमिकताएं जांचें।';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'एक्सेसिबिलिटी अनुमति जांचने में विफल: $error';
  }

  @override
  String get msgCameraNotAvailable => 'इस प्लेटफ़ॉर्म पर कैमरा कैप्चर उपलब्ध नहीं है';

  @override
  String get msgCameraPermissionDenied => 'कैमरा अनुमति अस्वीकृत। कृपया कैमरा एक्सेस की अनुमति दें';

  @override
  String msgCameraAccessError(String error) {
    return 'कैमरा एक्सेस करने में त्रुटि: $error';
  }

  @override
  String get msgPhotoError => 'फोटो लेने में त्रुटि। कृपया पुनः प्रयास करें।';

  @override
  String get msgMaxImagesLimit => 'आप केवल 4 छवियों का चयन कर सकते हैं';

  @override
  String msgFilePickerError(String error) {
    return 'फ़ाइल पिकर खोलने में त्रुटि: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'छवियों का चयन करने में त्रुटि: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'फोटो अनुमति अस्वीकृत। छवियों का चयन करने के लिए कृपया फ़ोटो एक्सेस की अनुमति दें';

  @override
  String get msgSelectImagesGenericError => 'छवियों का चयन करने में त्रुटि। कृपया पुनः प्रयास करें।';

  @override
  String get msgMaxFilesLimit => 'आप केवल 4 फ़ाइलों का चयन कर सकते हैं';

  @override
  String msgSelectFilesError(String error) {
    return 'फ़ाइलों का चयन करने में त्रुटि: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'फ़ाइलों का चयन करने में त्रुटि। कृपया पुनः प्रयास करें।';

  @override
  String get msgUploadFileFailed => 'फ़ाइल अपलोड विफल, कृपया बाद में पुनः प्रयास करें';

  @override
  String get msgReadingMemories => 'आपकी यादें पढ़ रहे हैं…';

  @override
  String get msgLearningMemories => 'आपकी यादों से सीख रहे हैं…';

  @override
  String get msgUploadAttachedFileFailed => 'संलग्न फ़ाइल अपलोड करने में विफल।';

  @override
  String captureRecordingError(String error) {
    return 'रिकॉर्डिंग के दौरान एक त्रुटि हुई: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'रिकॉर्डिंग रुक गई: $reason। आपको बाहरी डिस्प्ले को फिर से कनेक्ट करने या रिकॉर्डिंग पुनः आरंभ करने की आवश्यकता हो सकती है।';
  }

  @override
  String get captureMicrophonePermissionRequired => 'माइक्रोफ़ोन अनुमति आवश्यक है';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'सिस्टम वरीयताओं में माइक्रोफ़ोन अनुमति दें';

  @override
  String get captureScreenRecordingPermissionRequired => 'स्क्रीन रिकॉर्डिंग अनुमति आवश्यक है';

  @override
  String get captureDisplayDetectionFailed => 'डिस्प्ले पहचान विफल। रिकॉर्डिंग रुकी।';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'अमान्य ऑडियो बाइट्स वेबहुक URL';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'अमान्य रीयलटाइम ट्रांसक्रिप्ट वेबहुक URL';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'अमान्य वार्तालाप निर्मित वेबहुक URL';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'अमान्य दैनिक सारांश वेबहुक URL';

  @override
  String get devModeSettingsSaved => 'सेटिंग्स सहेजी गईं!';

  @override
  String get voiceFailedToTranscribe => 'ऑडियो ट्रांसक्राइब करने में विफल';

  @override
  String get pdfTranscriptExport => 'ट्रांसक्रिप्ट निर्यात';

  @override
  String get pdfConversationExport => 'वार्तालाप निर्यात';

  @override
  String pdfTitleLabel(String title) {
    return 'शीर्षक: $title';
  }

  @override
  String get conversationNewIndicator => 'नया';

  @override
  String conversationPhotosCount(int count) {
    return '$count तस्वीरें';
  }

  @override
  String get mergingStatus => 'मर्ज हो रहा है…';

  @override
  String timeSecsSingular(int count) {
    return '$count सेकंड';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count सेकंड';
  }

  @override
  String timeMinSingular(int count) {
    return '$count मिनट';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count मिनट';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins मिनट $secs सेकंड';
  }

  @override
  String timeHourSingular(int count) {
    return '$count घंटा';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count घंटे';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours घंटे $mins मिनट';
  }

  @override
  String timeDaySingular(int count) {
    return '$count दिन';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count दिन';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days दिन $hours घंटे';
  }

  @override
  String timeCompactSecs(int count) {
    return '$countसे';
  }

  @override
  String timeCompactMins(int count) {
    return '$countमि';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '$minsमि $secsसे';
  }

  @override
  String timeCompactHours(int count) {
    return '$countघं';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '$hoursघं $minsमि';
  }

  @override
  String get moveToFolder => 'फ़ोल्डर में ले जाएं';

  @override
  String get noFoldersAvailable => 'कोई फ़ोल्डर उपलब्ध नहीं';

  @override
  String get newFolder => 'नया फ़ोल्डर';

  @override
  String get color => 'रंग';

  @override
  String get waitingForDevice => 'डिवाइस की प्रतीक्षा…';

  @override
  String get saySomething => 'कुछ कहें…';

  @override
  String get initialisingSystemAudio => 'सिस्टम ऑडियो प्रारंभ हो रहा है';

  @override
  String get stopRecording => 'रिकॉर्डिंग रोकें';

  @override
  String get continueRecording => 'रिकॉर्डिंग जारी रखें';

  @override
  String get initialisingRecorder => 'रिकॉर्डर प्रारंभ हो रहा है';

  @override
  String get pauseRecording => 'रिकॉर्डिंग रोकें';

  @override
  String get resumeRecording => 'रिकॉर्डिंग फिर से शुरू करें';

  @override
  String get noDailyRecapsYet => 'अभी तक कोई दैनिक सारांश नहीं';

  @override
  String get dailyRecapsDescription => 'आपके दैनिक सारांश यहाँ दिखाई देंगे जब वे बन जाएंगे';

  @override
  String largeTimeGapDetected(String gap) {
    return 'बड़ा समय अंतराल पाया गया ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'बड़े समय अंतराल पाए गए ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'इस डिवाइस पर Apple Health उपलब्ध नहीं है';

  @override
  String get downloadAudio => 'ऑडियो डाउनलोड करें';

  @override
  String get audioDownloadSuccess => 'ऑडियो सफलतापूर्वक डाउनलोड हुआ';

  @override
  String get audioDownloadFailed => 'ऑडियो डाउनलोड विफल';

  @override
  String get downloadingAudio => 'ऑडियो डाउनलोड हो रहा है…';

  @override
  String get shareAudio => 'ऑडियो साझा करें';

  @override
  String get preparingAudio => 'ऑडियो तैयार हो रहा है';

  @override
  String get gettingAudioFiles => 'ऑडियो फाइलें प्राप्त हो रही हैं…';

  @override
  String get downloadingAudioProgress => 'ऑडियो डाउनलोड हो रहा है';

  @override
  String get processingAudio => 'ऑडियो संसाधित हो रहा है';

  @override
  String get combiningAudioFiles => 'ऑडियो फाइलें मिलाई जा रही हैं…';

  @override
  String get audioReady => 'ऑडियो तैयार है';

  @override
  String get openingShareSheet => 'साझा करने की शीट खुल रही है…';

  @override
  String get audioShareFailed => 'साझा करना विफल';

  @override
  String get dailyRecaps => 'दैनिक सारांश';

  @override
  String get removeFilter => 'फ़िल्टर हटाएं';

  @override
  String get categoryConversationAnalysis => 'वार्तालाप विश्लेषण';

  @override
  String get categoryHealth => 'स्वास्थ्य';

  @override
  String get categoryEducation => 'शिक्षा';

  @override
  String get categoryCommunication => 'संचार';

  @override
  String get categoryEmotionalSupport => 'भावनात्मक सहायता';

  @override
  String get categoryProductivity => 'उत्पादकता';

  @override
  String get categoryEntertainment => 'मनोरंजन';

  @override
  String get categoryFinancial => 'वित्तीय';

  @override
  String get categoryTravel => 'यात्रा';

  @override
  String get categorySafety => 'सुरक्षा';

  @override
  String get categoryShopping => 'खरीदारी';

  @override
  String get categorySocial => 'सामाजिक';

  @override
  String get categoryNews => 'समाचार';

  @override
  String get categoryUtilities => 'उपकरण';

  @override
  String get categoryOther => 'अन्य';

  @override
  String get capabilityChat => 'चैट';

  @override
  String get capabilityConversations => 'वार्तालाप';

  @override
  String get capabilityExternalIntegration => 'बाहरी एकीकरण';

  @override
  String get capabilityNotification => 'सूचना';

  @override
  String get triggerAudioBytes => 'ऑडियो बाइट्स';

  @override
  String get triggerConversationCreation => 'वार्तालाप निर्माण';

  @override
  String get triggerTranscriptProcessed => 'प्रतिलिपि संसाधित';

  @override
  String get actionCreateConversations => 'वार्तालाप बनाएं';

  @override
  String get actionCreateMemories => 'यादें बनाएं';

  @override
  String get actionReadConversations => 'वार्तालाप पढ़ें';

  @override
  String get actionReadMemories => 'यादें पढ़ें';

  @override
  String get actionReadTasks => 'कार्य पढ़ें';

  @override
  String get scopeUserName => 'उपयोगकर्ता नाम';

  @override
  String get scopeUserFacts => 'उपयोगकर्ता तथ्य';

  @override
  String get scopeUserConversations => 'उपयोगकर्ता वार्तालाप';

  @override
  String get scopeUserChat => 'उपयोगकर्ता चैट';

  @override
  String get capabilitySummary => 'सारांश';

  @override
  String get capabilityFeatured => 'विशेष रुप से प्रदर्शित';

  @override
  String get capabilityTasks => 'कार्य';

  @override
  String get capabilityIntegrations => 'एकीकरण';

  @override
  String get categoryProductivityLifestyle => 'उत्पादकता और जीवनशैली';

  @override
  String get categorySocialEntertainment => 'सामाजिक और मनोरंजन';

  @override
  String get categoryProductivityTools => 'उत्पादकता उपकरण';

  @override
  String get categoryPersonalWellness => 'व्यक्तिगत कल्याण';

  @override
  String get rating => 'रेटिंग';

  @override
  String get categories => 'श्रेणियाँ';

  @override
  String get sortBy => 'क्रमबद्ध करें';

  @override
  String get highestRating => 'उच्चतम रेटिंग';

  @override
  String get lowestRating => 'न्यूनतम रेटिंग';

  @override
  String get resetFilters => 'फ़िल्टर रीसेट करें';

  @override
  String get applyFilters => 'फ़िल्टर लागू करें';

  @override
  String get mostInstalls => 'सबसे अधिक इंस्टॉल';

  @override
  String get couldNotOpenUrl => 'URL खोला नहीं जा सका। कृपया पुनः प्रयास करें।';

  @override
  String get newTask => 'नया कार्य';

  @override
  String get viewAll => 'सभी देखें';

  @override
  String get expand => 'विस्तार करें';

  @override
  String get addTask => 'कार्य जोड़ें';

  @override
  String get addMcpServer => 'MCP सर्वर जोड़ें';

  @override
  String get connectExternalAiTools => 'बाहरी AI टूल कनेक्ट करें';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return '$count टूल सफलतापूर्वक कनेक्ट हुए';
  }

  @override
  String get mcpSignInNeeded => 'इस कनेक्शन के लिए फिर से साइन इन करना होगा।';

  @override
  String get mcpConnectionFailed => 'MCP सर्वर से कनेक्ट करने में विफल';

  @override
  String get authorizingMcpServer => 'अधिकृत किया जा रहा है…';

  @override
  String get whereDidYouHearAboutOmi => 'आपने हमें कैसे खोजा?';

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
  String get friendWordOfMouth => 'मित्र';

  @override
  String get otherSource => 'अन्य';

  @override
  String get pleaseSpecify => 'कृपया बताएं';

  @override
  String get event => 'कार्यक्रम';

  @override
  String get coworker => 'सहकर्मी';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'ऑडियो फ़ाइल प्लेबैक के लिए उपलब्ध नहीं है';

  @override
  String get audioPlaybackFailed => 'ऑडियो चलाने में असमर्थ। फ़ाइल दूषित या अनुपलब्ध हो सकती है।';

  @override
  String get connectionGuide => 'कनेक्शन गाइड';

  @override
  String get iveDoneThis => 'मैंने यह कर लिया';

  @override
  String get pairNewDevice => 'नया डिवाइस पेयर करें';

  @override
  String get dontSeeYourDevice => 'अपना डिवाइस नहीं दिख रहा?';

  @override
  String get reportAnIssue => 'समस्या की रिपोर्ट करें';

  @override
  String get pairingTitleOmi => 'Omi चालू करें';

  @override
  String get pairingDescOmi =>
      'बटन को तब तक दबाए रखें, जब तक Omi वाइब्रेट न करे। लाल बत्ती का मतलब है कि डिवाइस चालू है और पेयर होने के लिए तैयार है।';

  @override
  String get pairingTitleOmiDevkit => 'Omi DevKit को पेयरिंग मोड में डालें';

  @override
  String get pairingDescOmiDevkit =>
      'चालू करने के लिए बटन एक बार दबाएं। पेयरिंग मोड में LED बैंगनी रंग में ब्लिंक करेगी।';

  @override
  String get pairingTitleOmiGlass => 'Omi Glass चालू करें';

  @override
  String get pairingDescOmiGlass => 'चालू करने के लिए साइड बटन को 3 सेकंड तक दबाकर रखें।';

  @override
  String get pairingTitlePlaudNote => 'Plaud Note को पेयरिंग मोड में डालें';

  @override
  String get pairingDescPlaudNote =>
      'साइड बटन को 2 सेकंड तक दबाकर रखें। पेयर करने के लिए तैयार होने पर लाल LED ब्लिंक करेगी।';

  @override
  String get pairingTitleBee => 'Bee को पेयरिंग मोड में डालें';

  @override
  String get pairingDescBee => 'बटन को लगातार 5 बार दबाएं। लाइट नीले और हरे रंग में ब्लिंक करने लगेगी।';

  @override
  String get pairingTitleLimitless => 'Limitless को पेयरिंग मोड में डालें';

  @override
  String get pairingDescLimitless =>
      'जब कोई भी लाइट दिखाई दे, एक बार दबाएं और फिर दबाकर रखें जब तक डिवाइस गुलाबी लाइट न दिखाए, फिर छोड़ दें।';

  @override
  String get pairingTitleFriendPendant => 'Friend Pendant को पेयरिंग मोड में डालें';

  @override
  String get pairingDescFriendPendant =>
      'पेंडेंट पर बटन दबाकर इसे चालू करें। यह स्वचालित रूप से पेयरिंग मोड में प्रवेश करेगा।';

  @override
  String get pairingTitleFieldy => 'Fieldy को पेयरिंग मोड में डालें';

  @override
  String get pairingDescFieldy => 'डिवाइस को तब तक दबाकर रखें जब तक लाइट न दिखे।';

  @override
  String get pairingTitleAppleWatch => 'Apple Watch कनेक्ट करें';

  @override
  String get pairingDescAppleWatch =>
      'अपने Apple Watch पर Omi ऐप इंस्टॉल करें और खोलें, फिर ऐप में कनेक्ट पर टैप करें।';

  @override
  String get pairingTitleNeoOne => 'Neo One को पेयरिंग मोड में डालें';

  @override
  String get pairingDescNeoOne => 'पावर बटन को तब तक दबाकर रखें जब तक LED ब्लिंक न करे। डिवाइस खोजने योग्य होगा।';

  @override
  String get downloadingFromDevice => 'डिवाइस से डाउनलोड हो रहा है';

  @override
  String get reconnectingToInternet => 'इंटरनेट से पुनः कनेक्ट हो रहा है…';

  @override
  String uploadingToCloud(int current, int total) {
    return '$total में से $current अपलोड हो रहा है';
  }

  @override
  String get processingOnServer => 'सर्वर पर प्रोसेसिंग…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'प्रोसेसिंग… $current/$total सेगमेंट';
  }

  @override
  String get processedStatus => 'संसाधित';

  @override
  String get corruptedStatus => 'दूषित';

  @override
  String nPending(int count) {
    return '$count लंबित';
  }

  @override
  String nProcessed(int count) {
    return '$count संसाधित';
  }

  @override
  String get synced => 'सिंक हो गया';

  @override
  String get noPendingRecordings => 'कोई लंबित रिकॉर्डिंग नहीं';

  @override
  String get noProcessedRecordings => 'अभी तक कोई संसाधित रिकॉर्डिंग नहीं';

  @override
  String get pending => 'लंबित';

  @override
  String whatsNewInVersion(String version) {
    return '$version में नया क्या है';
  }

  @override
  String get addToYourTaskList => 'अपनी कार्य सूची में जोड़ें?';

  @override
  String get failedToCreateShareLink => 'शेयर लिंक बनाने में विफल';

  @override
  String get deleteGoal => 'लक्ष्य हटाएं';

  @override
  String get deviceUpToDate => 'आपका डिवाइस अप टू डेट है';

  @override
  String get wifiConfiguration => 'वाईफाई कॉन्फ़िगरेशन';

  @override
  String get wifiConfigurationSubtitle =>
      'डिवाइस को फ़र्मवेयर डाउनलोड करने देने के लिए अपने वाईफाई क्रेडेंशियल दर्ज करें।';

  @override
  String get networkNameSsid => 'नेटवर्क नाम (SSID)';

  @override
  String get enterWifiNetworkName => 'वाईफाई नेटवर्क का नाम दर्ज करें';

  @override
  String get enterWifiPassword => 'वाईफाई पासवर्ड दर्ज करें';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'मैं आपके बारे में यह जानता हूँ';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'यह मैप आपकी बातचीत से Omi सीखता है तो अपडेट होता है।';

  @override
  String get apiEnvironment => 'API वातावरण';

  @override
  String get production => 'प्रोडक्शन';

  @override
  String get staging => 'स्टेजिंग';

  @override
  String get switchRequiresRestart => 'बदलने के लिए ऐप रीस्टार्ट आवश्यक है';

  @override
  String get switchApiConfirmTitle => 'API वातावरण बदलें';

  @override
  String switchApiConfirmBody(String environment) {
    return '$environment पर स्विच करें? बदलाव लागू करने के लिए आपको ऐप बंद करके फिर से खोलना होगा।';
  }

  @override
  String get switchAndRestart => 'बदलें';

  @override
  String get stagingDisclaimer =>
      'स्टेजिंग अस्थिर हो सकता है, प्रदर्शन असंगत हो सकता है, और डेटा खो सकता है। केवल परीक्षण के लिए।';

  @override
  String get apiEnvSavedRestartRequired => 'सहेजा गया। बदलाव लागू करने के लिए ऐप बंद करें और फिर से खोलें।';

  @override
  String get shared => 'साझा';

  @override
  String get onlyYouCanSeeConversation => 'केवल आप ही इस बातचीत को देख सकते हैं';

  @override
  String get anyoneWithLinkCanView => 'लिंक वाला कोई भी व्यक्ति देख सकता है';

  @override
  String get tasksCleanTodayTitle => 'आज के कार्य साफ़ करें?';

  @override
  String get tasksCleanTodayMessage => 'यह केवल समय-सीमाएँ हटाएगा';

  @override
  String get tasksOverdue => 'अतिदेय';

  @override
  String get phoneCallsWithOmi => 'Omi के साथ कॉल';

  @override
  String get phoneCallsSubtitle => 'रीयल-टाइम ट्रांसक्रिप्शन के साथ कॉल करें';

  @override
  String get phoneSetupStep1Title => 'अपना फ़ोन नंबर सत्यापित करें';

  @override
  String get phoneSetupStep1Subtitle => 'हम पुष्टि के लिए आपको कॉल करेंगे';

  @override
  String get phoneSetupStep2Title => 'सत्यापन कोड दर्ज करें';

  @override
  String get phoneSetupStep2Subtitle => 'एक छोटा कोड जो आप कॉल पर टाइप करेंगे';

  @override
  String get phoneSetupStep3Title => 'अपने संपर्कों को कॉल करना शुरू करें';

  @override
  String get phoneSetupStep3Subtitle => 'बिल्ट-इन लाइव ट्रांसक्रिप्शन के साथ';

  @override
  String get phoneGetStarted => 'शुरू करें';

  @override
  String get callRecordingConsentDisclaimer => 'कॉल रिकॉर्डिंग के लिए आपके क्षेत्र में सहमति आवश्यक हो सकती है';

  @override
  String get enterYourNumber => 'अपना नंबर दर्ज करें';

  @override
  String get phoneNumberCallerIdHint => 'सत्यापन के बाद यह आपकी कॉलर आईडी बन जाएगी';

  @override
  String get phoneNumberHint => 'फ़ोन नंबर';

  @override
  String get failedToStartVerification => 'सत्यापन शुरू करने में विफल';

  @override
  String get phoneContinue => 'जारी रखें';

  @override
  String get verifyYourNumber => 'अपना नंबर सत्यापित करें';

  @override
  String get answerTheCallFrom => 'इस नंबर से आने वाली कॉल का जवाब दें';

  @override
  String get onTheCallEnterThisCode => 'कॉल पर यह कोड दर्ज करें';

  @override
  String get followTheVoiceInstructions => 'वॉइस निर्देशों का पालन करें';

  @override
  String get statusCalling => 'कॉल हो रहा है…';

  @override
  String get statusCallInProgress => 'कॉल चल रही है';

  @override
  String get statusVerifiedLabel => 'सत्यापित';

  @override
  String get statusCallMissed => 'मिस्ड कॉल';

  @override
  String get statusTimedOut => 'समय समाप्त';

  @override
  String get phoneTryAgain => 'पुनः प्रयास करें';

  @override
  String get phonePageTitle => 'फ़ोन';

  @override
  String get phoneContactsTab => 'संपर्क';

  @override
  String get phoneKeypadTab => 'कीपैड';

  @override
  String get grantContactsAccess => 'अपने संपर्कों तक पहुंच दें';

  @override
  String get phoneAllow => 'अनुमति दें';

  @override
  String get phoneSearchHint => 'खोजें';

  @override
  String get phoneNoContactsFound => 'कोई संपर्क नहीं मिला';

  @override
  String get phoneEnterNumber => 'नंबर दर्ज करें';

  @override
  String get failedToStartCall => 'कॉल शुरू करने में विफल';

  @override
  String get callStateConnecting => 'कनेक्ट हो रहा है…';

  @override
  String get callStateRinging => 'रिंग हो रहा है…';

  @override
  String get callStateEnded => 'कॉल समाप्त';

  @override
  String get callStateFailed => 'कॉल विफल';

  @override
  String get transcriptPlaceholder => 'ट्रांसक्रिप्ट यहां दिखाई देगा…';

  @override
  String get phoneUnmute => 'अनम्यूट';

  @override
  String get phoneMute => 'म्यूट';

  @override
  String get phoneSpeaker => 'स्पीकर';

  @override
  String get phoneEndCall => 'समाप्त';

  @override
  String get phoneCallSettingsTitle => 'कॉल सेटिंग्स';

  @override
  String get showPhoneCallButtonTitle => 'फ़ोन कॉल बटन दिखाएं';

  @override
  String get showPhoneCallButtonDesc => 'होम स्क्रीन पर फ़ोन कॉल बटन प्रदर्शित करें';

  @override
  String get yourVerifiedNumbers => 'आपके सत्यापित नंबर';

  @override
  String get verifiedNumbersDescription => 'जब आप किसी को कॉल करेंगे, उन्हें यह नंबर दिखेगा';

  @override
  String get noVerifiedNumbers => 'कोई सत्यापित नंबर नहीं';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return '$phoneNumber हटाएं?';
  }

  @override
  String get deletePhoneNumberWarning => 'कॉल करने के लिए आपको फिर से सत्यापित करना होगा';

  @override
  String get phoneDeleteButton => 'हटाएं';

  @override
  String verifiedMinutesAgo(int minutes) {
    return '$minutesमि पहले सत्यापित';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return '$hoursघं पहले सत्यापित';
  }

  @override
  String verifiedDaysAgo(int days) {
    return '$daysदिन पहले सत्यापित';
  }

  @override
  String verifiedOnDate(String date) {
    return '$date को सत्यापित';
  }

  @override
  String get verifiedFallback => 'सत्यापित';

  @override
  String get callAlreadyInProgress => 'एक कॉल पहले से चल रही है';

  @override
  String get failedToGetCallToken => 'टोकन प्राप्त करने में विफल। पहले अपना नंबर सत्यापित करें।';

  @override
  String get failedToInitializeCallService => 'कॉल सेवा आरंभ करने में विफल';

  @override
  String get speakerLabelYou => 'आप';

  @override
  String get speakerLabelUnknown => 'अज्ञात';

  @override
  String get showDailyScoreOnHomepage => 'होमपेज पर दैनिक स्कोर दिखाएं';

  @override
  String get showTasksOnHomepage => 'होमपेज पर कार्य दिखाएं';

  @override
  String get phoneCallsUnlimitedOnly => 'Omi से फ़ोन कॉल';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Omi से कॉल करें और रियल-टाइम ट्रांसक्रिप्शन, स्वचालित सारांश और बहुत कुछ पाएं।';

  @override
  String get phoneCallsUpsellFeature1 => 'हर कॉल की रियल-टाइम ट्रांसक्रिप्शन';

  @override
  String get phoneCallsUpsellFeature2 => 'स्वचालित कॉल सारांश और कार्य';

  @override
  String get phoneCallsUpsellFeature3 => 'प्राप्तकर्ता आपका असली नंबर देखते हैं, कोई रैंडम नंबर नहीं';

  @override
  String get phoneCallsUpgradeButton => 'अनलिमिटेड में अपग्रेड करें';

  @override
  String get phoneCallsMaybeLater => 'शायद बाद में';

  @override
  String get deleteSynced => 'सिंक किए गए हटाएं';

  @override
  String get deletePending => 'लंबित हटाएं';

  @override
  String get deleteAll => 'सब हटाएं';

  @override
  String nFiles(int count) {
    return '$count रिकॉर्डिंग';
  }

  @override
  String get manageStorage => 'स्टोरेज प्रबंधित करें';

  @override
  String get phoneKeypad => 'कीपैड';

  @override
  String get phoneHideKeypad => 'कीपैड छुपाएं';

  @override
  String get fairUsePolicy => 'उचित उपयोग';

  @override
  String get fairUseLoadError => 'उचित उपयोग की स्थिति लोड नहीं हो सकी। कृपया पुनः प्रयास करें।';

  @override
  String get fairUseStatusNormal => 'आपका उपयोग सामान्य सीमा के भीतर है।';

  @override
  String get fairUseStageNormal => 'सामान्य';

  @override
  String get fairUseStageWarning => 'चेतावनी';

  @override
  String get fairUseStageThrottle => 'सीमित';

  @override
  String get fairUseStageRestrict => 'प्रतिबंधित';

  @override
  String get fairUseSpeechUsage => 'वाक् उपयोग';

  @override
  String get fairUseToday => 'आज';

  @override
  String get fairUse3Day => '3-दिन की अवधि';

  @override
  String get fairUseWeekly => 'साप्ताहिक अवधि';

  @override
  String get fairUseAboutTitle => 'उचित उपयोग के बारे में';

  @override
  String get fairUseAboutBody =>
      'Omi व्यक्तिगत बातचीत, मीटिंग और लाइव इंटरैक्शन के लिए बनाया गया है। उपयोग को बोलने में बिताए समय से मापा जाता है, कनेक्ट रहने के समय से नहीं। अगर आपका उपयोग सामान्य व्यक्तिगत उपयोग से बहुत अधिक है, तो पहले आपको चेतावनी मिलेगी। लगातार भारी उपयोग से ट्रांसक्रिप्शन धीमा हो सकता है या सीमित किया जा सकता है।';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef कॉपी किया गया';
  }

  @override
  String get fairUseDailyTranscription => 'दैनिक ट्रांसक्रिप्शन';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '$usedमि / $limitमि';
  }

  @override
  String get fairUseBudgetExhausted => 'दैनिक ट्रांसक्रिप्शन सीमा पूरी हुई';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'रीसेट $time';
  }

  @override
  String get transcriptionPaused => 'रिकॉर्डिंग जारी, पुन: कनेक्ट हो रहा है';

  @override
  String get transcriptionPausedReconnecting => 'अभी भी रिकॉर्ड हो रहा है — ट्रांसक्रिप्शन से पुनः कनेक्ट हो रहा है…';

  @override
  String fairUseBannerStatus(String status) {
    return 'उचित उपयोग: $status';
  }

  @override
  String get improveConnectionTitle => 'कनेक्शन सुधारें';

  @override
  String get improveConnectionContent =>
      'हमने Omi के आपके डिवाइस से जुड़े रहने के तरीके में सुधार किया है। इसे सक्रिय करने के लिए, डिवाइस जानकारी पृष्ठ पर जाएं, \"डिवाइस डिस्कनेक्ट करें\" पर टैप करें, और अपने डिवाइस को फिर से पेयर करें।';

  @override
  String get improveConnectionAction => 'समझ गया';

  @override
  String clockSkewWarning(int minutes) {
    return 'आपके डिवाइस की घड़ी ~$minutes मिनट गलत है। अपनी तारीख और समय सेटिंग जांचें।';
  }

  @override
  String get omisStorage => 'Omi का स्टोरेज';

  @override
  String get phoneStorage => 'फ़ोन स्टोरेज';

  @override
  String get cloudStorage => 'क्लाउड स्टोरेज';

  @override
  String get howSyncingWorks => 'सिंक कैसे काम करता है';

  @override
  String get noSyncedRecordings => 'अभी तक कोई सिंक की गई रिकॉर्डिंग नहीं';

  @override
  String get recordingsSyncAutomatically => 'रिकॉर्डिंग अपने आप सिंक होती हैं — कोई कार्रवाई ज़रूरी नहीं।';

  @override
  String get filesDownloadedUploadedNextTime => 'पहले से डाउनलोड की गई फ़ाइलें अगली बार अपलोड होंगी।';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count बातचीत बनाई गईं',
      one: '1 बातचीत बनाई गई',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'देखने के लिए टैप करें';

  @override
  String get syncFailed => 'सिंक विफल';

  @override
  String get keepSyncing => 'सिंक जारी रखें';

  @override
  String get cancelSyncQuestion => 'सिंक रद्द करें?';

  @override
  String get phoneStorageDesc =>
      'जब Omi फिर से कनेक्ट होता है, रिकॉर्डिंग अपलोड से पहले आपके फ़ोन में ऑटो-ट्रांसफर होती हैं।';

  @override
  String get cloudStorageDesc =>
      'अपलोड होने के बाद, आपकी रिकॉर्डिंग प्रोसेस और ट्रांसक्राइब होती हैं। बातचीत एक मिनट में उपलब्ध होंगी।';

  @override
  String get tipKeepPhoneNearby => 'तेज़ सिंक के लिए अपना फ़ोन पास रखें';

  @override
  String get tipStableInternet => 'स्थिर इंटरनेट क्लाउड अपलोड तेज़ करता है';

  @override
  String get tipAutoSync => 'रिकॉर्डिंग अपने आप सिंक होती हैं';

  @override
  String get storageSection => 'स्टोरेज';

  @override
  String get permissions => 'अनुमतियाँ';

  @override
  String get permissionEnabled => 'सक्षम';

  @override
  String get permissionEnable => 'सक्षम करें';

  @override
  String get permissionsPageDescription =>
      'Omi इन अनुमतियों का उपयोग आपके डिवाइस से कनेक्ट होने, ऑडियो रिकॉर्ड करने, बैकग्राउंड में चलते रहने, रिमाइंडर भेजने और यह दर्ज करने के लिए करता है कि बातचीत कहाँ हुई।';

  @override
  String get permissionsRequiredDescription =>
      'Omi को ठीक से काम करने के लिए कुछ अनुमतियों की आवश्यकता है। कृपया जारी रखने के लिए उन्हें प्रदान करें।';

  @override
  String get permissionsSetupTitle => 'सर्वोत्तम अनुभव प्राप्त करें';

  @override
  String get permissionsChangeAnytime => 'आप इन्हें कभी भी सेटिंग्स > अनुमतियाँ में बदल सकते हैं';

  @override
  String get location => 'स्थान';

  @override
  String get microphone => 'माइक्रोफ़ोन';

  @override
  String get whyAreYouCanceling => 'आप रद्द क्यों कर रहे हैं?';

  @override
  String get cancelReasonSubtitle => 'क्या आप हमें बता सकते हैं कि आप क्यों जा रहे हैं?';

  @override
  String get cancelReasonTooExpensive => 'बहुत महंगा';

  @override
  String get cancelReasonNotUsing => 'पर्याप्त उपयोग नहीं कर रहा';

  @override
  String get cancelReasonMissingFeatures => 'लापता सुविधाएं';

  @override
  String get cancelReasonAudioQuality => 'ऑडियो/ट्रांसक्रिप्शन गुणवत्ता';

  @override
  String get cancelReasonBatteryDrain => 'बैटरी ड्रेन की चिंता';

  @override
  String get cancelReasonFoundAlternative => 'एक विकल्प मिला';

  @override
  String get cancelReasonOther => 'अन्य';

  @override
  String get tellUsMore => 'हमें और बताएं (वैकल्पिक)';

  @override
  String get cancelReasonDetailHint => 'हम किसी भी प्रतिक्रिया की सराहना करते हैं…';

  @override
  String get justAMoment => 'एक क्षण, कृपया';

  @override
  String get cancelConsequencesSubtitle =>
      'हम दृढ़ता से अनुशंसा करते हैं कि आप रद्द करने के बजाय अपने अन्य विकल्पों का पता लगाएं।';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'आपकी योजना $date तक सक्रिय रहेगी। उसके बाद, आपको सीमित सुविधाओं वाले मुफ्त संस्करण में स्थानांतरित कर दिया जाएगा।';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'आपका मुफ़्त ट्रायल $date तक चलेगा। उससे पहले आपसे कुछ नहीं लिया जाएगा।';
  }

  @override
  String get keepMyTrial => 'मेरा ट्रायल रखें';

  @override
  String get ifYouCancel => 'यदि आप रद्द करते हैं:';

  @override
  String get cancelConsequenceNoAccess => 'क्लाउड ट्रांसक्रिप्शन मुफ़्त प्लान के मासिक घंटों तक सीमित है।';

  @override
  String get cancelConsequenceBattery => 'मुफ़्त क्लाउड घंटों के बाद, आप समर्थित फ़ोन पर ट्रांसक्राइब कर सकते हैं।';

  @override
  String get cancelConsequenceSpeakers => 'दूसरे लोगों को आवाज़ से पहचान नहीं सकता।';

  @override
  String get confirmAndCancel => 'पुष्टि करें और रद्द करें';

  @override
  String get cancelConsequencePhoneCalls => 'रीयल-टाइम फोन कॉल ट्रांसक्रिप्शन नहीं';

  @override
  String get feedbackTitleTooExpensive => 'आपके लिए कौन सी कीमत उचित होगी?';

  @override
  String get feedbackTitleMissingFeatures => 'आपको किन सुविधाओं की कमी है?';

  @override
  String get feedbackTitleAudioQuality => 'आपने किन समस्याओं का अनुभव किया?';

  @override
  String get feedbackTitleBatteryDrain => 'बैटरी की समस्याओं के बारे में बताएं';

  @override
  String get feedbackTitleFoundAlternative => 'आप किसमें जा रहे हैं?';

  @override
  String get feedbackTitleNotUsing => 'आपको Omi का अधिक उपयोग करने के लिए क्या प्रेरित करेगा?';

  @override
  String get feedbackSubtitleTooExpensive => 'आपकी प्रतिक्रिया हमें सही संतुलन खोजने में मदद करती है।';

  @override
  String get feedbackSubtitleMissingFeatures =>
      'हम हमेशा निर्माण कर रहे हैं — इससे हमें प्राथमिकता तय करने में मदद मिलती है।';

  @override
  String get feedbackSubtitleAudioQuality => 'हम समझना चाहेंगे कि क्या गलत हुआ।';

  @override
  String get feedbackSubtitleBatteryDrain => 'इससे हमारी हार्डवेयर टीम को सुधार करने में मदद मिलती है।';

  @override
  String get feedbackSubtitleFoundAlternative => 'हम जानना चाहेंगे कि आपकी नज़र किसने खींची।';

  @override
  String get feedbackSubtitleNotUsing => 'हम Omi को आपके लिए अधिक उपयोगी बनाना चाहते हैं।';

  @override
  String get deviceDiagnostics => 'डिवाइस डायग्नोस्टिक्स';

  @override
  String get signalStrength => 'सिग्नल की शक्ति';

  @override
  String get connectionUptime => 'अपटाइम';

  @override
  String get reconnections => 'पुनः कनेक्शन';

  @override
  String get disconnectHistory => 'डिस्कनेक्ट इतिहास';

  @override
  String get noDisconnectsRecorded => 'कोई डिस्कनेक्ट दर्ज नहीं';

  @override
  String get diagnostics => 'डायग्नोस्टिक्स';

  @override
  String get waitingForData => 'डेटा की प्रतीक्षा…';

  @override
  String get liveRssiOverTime => 'समय के साथ लाइव RSSI';

  @override
  String get noRssiDataYet => 'अभी तक कोई RSSI डेटा नहीं';

  @override
  String get collectingData => 'डेटा एकत्र हो रहा है…';

  @override
  String get cleanDisconnect => 'स्वच्छ डिस्कनेक्ट';

  @override
  String get connectionTimeout => 'कनेक्शन टाइमआउट';

  @override
  String get remoteDeviceTerminated => 'रिमोट डिवाइस ने कनेक्शन समाप्त किया';

  @override
  String get pairedToAnotherPhone => 'दूसरे फोन से जुड़ा';

  @override
  String get linkKeyMismatch => 'लिंक कुंजी मेल नहीं खाती';

  @override
  String get connectionFailed => 'कनेक्शन विफल';

  @override
  String get appClosed => 'ऐप बंद';

  @override
  String get manualDisconnect => 'मैन्युअल डिस्कनेक्ट';

  @override
  String lastNEvents(int count) {
    return 'अंतिम $count इवेंट';
  }

  @override
  String get signal => 'सिग्नल';

  @override
  String get battery => 'बैटरी';

  @override
  String get excellent => 'उत्कृष्ट';

  @override
  String get good => 'अच्छा';

  @override
  String get fair => 'ठीक';

  @override
  String get weak => 'कमज़ोर';

  @override
  String gattError(String code) {
    return 'GATT त्रुटि ($code)';
  }

  @override
  String get batteryHistory => 'बैटरी';

  @override
  String get noBatteryDataYet => 'अभी तक कोई बैटरी डेटा नहीं';

  @override
  String get day => 'दिन';

  @override
  String get week => 'सप्ताह';

  @override
  String get rollbackToStableFirmware => 'स्थिर फ़र्मवेयर पर वापस जाएँ';

  @override
  String get rollbackConfirmTitle => 'फ़र्मवेयर वापस लाएँ?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'यह आपके वर्तमान फ़र्मवेयर को नवीनतम स्थिर संस्करण ($version) से बदल देगा। अपडेट के बाद आपका डिवाइस पुनः आरंभ होगा।';
  }

  @override
  String get stableFirmware => 'स्थिर फ़र्मवेयर';

  @override
  String get fetchingStableFirmware => 'नवीनतम स्थिर फ़र्मवेयर प्राप्त किया जा रहा है…';

  @override
  String get noStableFirmwareFound => 'आपके डिवाइस के लिए स्थिर फ़र्मवेयर संस्करण नहीं मिला।';

  @override
  String get installStableFirmware => 'स्थिर फ़र्मवेयर इंस्टॉल करें';

  @override
  String get alreadyOnStableFirmware => 'आप पहले से नवीनतम स्थिर संस्करण पर हैं।';

  @override
  String audioSavedLocally(String duration) {
    return '$duration ऑडियो स्थानीय रूप से सहेजा गया';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'ट्रांसक्रिप्शन के लिए $duration का ऑडियो अपलोड हो रहा है…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'अपलोड फिर से किया जा रहा है… $duration का ऑडियो आपके फ़ोन पर सुरक्षित है';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'अपलोड विफल रहा — $duration का ऑडियो आपके फ़ोन पर सुरक्षित है। फिर से कोशिश करने के लिए टैप करें।';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'अपलोड विफल रहा — $duration का ऑडियो आपके फ़ोन पर सुरक्षित है।';
  }

  @override
  String get listeningTranscriptWillAppear => 'सुन रहे हैं… ट्रांसक्रिप्ट यहाँ दिखाई देगा।';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'ऑफ़लाइन रिकॉर्डिंग — ऑनलाइन वापस आने पर ट्रांसक्रिप्ट अपडेट हो जाएगा।';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'ट्रांसक्रिप्शन उपलब्ध नहीं है — रिकॉर्डिंग जारी है और आपका ऑडियो सहेजा जा रहा है।';

  @override
  String get captureNoAudioFromPendant => 'पेंडेंट से कोई ऑडियो नहीं';

  @override
  String get capturing => 'कैप्चर हो रहा है';

  @override
  String get capturingPhotos => 'फ़ोटो कैप्चर हो रही हैं';

  @override
  String get willSyncAutomatically => 'स्वचालित रूप से सिंक होगा';

  @override
  String get enableLocationTitle => 'स्थान सक्षम करें';

  @override
  String get enableLocationDescription => 'पास के ब्लूटूथ डिवाइस खोजने के लिए स्थान अनुमति आवश्यक है।';

  @override
  String get voiceRecordingFound => 'रिकॉर्डिंग मिली';

  @override
  String get transcriptionConnecting => 'ट्रांसक्रिप्शन कनेक्ट हो रहा है…';

  @override
  String get transcriptionReconnecting => 'ट्रांसक्रिप्शन फिर से कनेक्ट हो रहा है…';

  @override
  String get transcriptionUnavailable => 'ट्रांसक्रिप्शन उपलब्ध नहीं है';

  @override
  String get audioOutput => 'ऑडियो आउटपुट';

  @override
  String get firmwareWarningTitle => 'महत्वपूर्ण: अपडेट करने से पहले पढ़ें';

  @override
  String get firmwareFormatWarning =>
      'यह फर्मवेयर SD कार्ड को फॉर्मेट करेगा। कृपया अपग्रेड करने से पहले सुनिश्चित करें कि सभी ऑफ़लाइन डेटा सिंक हो गया है।\n\nयदि इस संस्करण को इंस्टॉल करने के बाद लाल बत्ती चमकती दिखाई दे, तो चिंता न करें। बस डिवाइस को ऐप से कनेक्ट करें और यह नीला हो जाना चाहिए। लाल बत्ती का मतलब है कि डिवाइस की घड़ी अभी तक सिंक नहीं हुई है।';

  @override
  String get continueAnyway => 'जारी रखें';

  @override
  String get tasksClearCompleted => 'पूर्ण हटाएं';

  @override
  String get tasksSelectAll => 'सभी चुनें';

  @override
  String tasksDeleteSelected(int count) {
    return '$count कार्य हटाएं';
  }

  @override
  String get tasksMarkComplete => 'पूर्ण के रूप में चिह्नित';

  @override
  String get appleHealthManageNote =>
      'Omi Apple के HealthKit फ्रेमवर्क के माध्यम से Apple Health तक पहुँचता है। आप किसी भी समय iOS सेटिंग्स से एक्सेस रद्द कर सकते हैं।';

  @override
  String get appleHealthConnectCta => 'Apple Health से कनेक्ट करें';

  @override
  String get appleHealthDisconnectCta => 'Apple Health डिस्कनेक्ट करें';

  @override
  String get appleHealthConnectedBadge => 'कनेक्टेड';

  @override
  String get appleHealthFeatureChatTitle => 'अपने स्वास्थ्य के बारे में चैट करें';

  @override
  String get appleHealthFeatureChatDesc => 'Omi से अपने कदम, नींद, हृदय गति और वर्कआउट के बारे में पूछें।';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'केवल पढ़ने का एक्सेस';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi कभी Apple Health में नहीं लिखता या आपका डेटा नहीं बदलता।';

  @override
  String get appleHealthFeatureSecureTitle => 'सुरक्षित सिंक';

  @override
  String get appleHealthFeatureSecureDesc => 'आपका Apple Health डेटा निजी रूप से आपके Omi खाते से सिंक होता है।';

  @override
  String get appleHealthDeniedTitle => 'Apple Health एक्सेस अस्वीकृत';

  @override
  String get appleHealthDeniedBody =>
      'Omi के पास आपका Apple Health डेटा पढ़ने की अनुमति नहीं है। iOS सेटिंग्स → गोपनीयता और सुरक्षा → Health → Omi में इसे सक्षम करें।';

  @override
  String get deleteFlowReasonTitle => 'आप क्यों जा रहे हैं?';

  @override
  String get deleteFlowReasonSubtitle => 'आपकी प्रतिक्रिया हमें सभी के लिए Omi को बेहतर बनाने में मदद करती है।';

  @override
  String get deleteReasonPrivacy => 'गोपनीयता संबंधी चिंताएँ';

  @override
  String get deleteReasonNotUsing => 'पर्याप्त उपयोग नहीं कर रहा';

  @override
  String get deleteReasonMissingFeatures => 'ज़रूरी फ़ीचर उपलब्ध नहीं हैं';

  @override
  String get deleteReasonTechnicalIssues => 'बहुत ज़्यादा तकनीकी समस्याएँ';

  @override
  String get deleteReasonFoundAlternative => 'कुछ और इस्तेमाल कर रहा हूँ';

  @override
  String get deleteReasonTakingBreak => 'बस थोड़ा ब्रेक ले रहा हूँ';

  @override
  String get deleteReasonOther => 'अन्य';

  @override
  String get deletePauseInsteadTitle => 'इसके बजाय Omi को रोकें?';

  @override
  String get deletePauseInsteadSubtitle => 'रिकॉर्डिंग रोकें और सब कुछ सुरक्षित रखें। कभी भी वापस आएं।';

  @override
  String get deletePauseRecordingLine => 'रिकॉर्डिंग रुक जाएगी। आपकी गैरमौजूदगी में कुछ भी नया रिकॉर्ड नहीं होगा।';

  @override
  String get deletePauseKeepLine => 'आपकी यादें, बातचीत और ऐप्स जैसी हैं, वैसी ही रहेंगी।';

  @override
  String get deletePauseReturnLine =>
      'आप साइन इन रहेंगे। कभी भी रिकॉर्डिंग फिर से शुरू करें। आपकी सदस्यता पहले जैसी जारी रहेगी।';

  @override
  String get pauseOmiButton => 'Omi रोकें';

  @override
  String get continueDeletingButton => 'हटाना जारी रखें';

  @override
  String get deleteFlowFeedbackTitle => 'हमें और बताएँ';

  @override
  String get deleteFlowFeedbackSubtitle => 'क्या बात Omi को आपके लिए उपयोगी बनाती?';

  @override
  String get deleteFlowFeedbackHint => 'वैकल्पिक — आपके विचार हमें बेहतर उत्पाद बनाने में मदद करते हैं।';

  @override
  String get deleteFlowConfirmTitle => 'अपना खाता हटाएँ?';

  @override
  String get deleteFlowConfirmSubtitle => 'इसे पूर्ववत नहीं किया जा सकता, सपोर्ट द्वारा भी नहीं।';

  @override
  String get deleteConsequenceSubscription => 'कोई भी सक्रिय सदस्यता रद्द कर दी जाएगी।';

  @override
  String get deleteConsequenceNoRecovery => 'आपका खाता पुनर्स्थापित नहीं किया जा सकता — सहायता टीम भी नहीं कर सकती।';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग अभी प्रोसेस हो रही हैं। अभी हटाने पर ये खो जाएंगी।',
      one: 'आपकी 1 रिकॉर्डिंग अभी प्रोसेस हो रही है। अभी हटाने पर यह खो जाएगी।',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'अपना खाता बहाल करने के लिए $days दिनों के भीतर फिर से साइन इन करें।',
      one: 'अपना खाता बहाल करने के लिए 1 दिन के भीतर फिर से साइन इन करें।',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'पुष्टि के लिए DELETE लिखें';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'खाता स्थायी रूप से हटाएँ';

  @override
  String get keepMyAccount => 'मेरा खाता रखें';

  @override
  String get deleteAccountFailed => 'आपका खाता हटाया नहीं जा सका। कृपया पुनः प्रयास करें।';

  @override
  String get planUpdate => 'प्लान अपडेट';

  @override
  String get upgradeYourPlan => 'अपना प्लान अपग्रेड करें';

  @override
  String get youAreOnAPaidPlan => 'आप एक सशुल्क प्लान पर हैं।';

  @override
  String get chatTitle => 'चैट';

  @override
  String get chatMessages => 'संदेश';

  @override
  String get unlimitedChatThisMonth => 'इस महीने असीमित चैट संदेश';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used में से $limit कंप्यूट बजट उपयोग किया';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used में से $limit संदेश इस महीने उपयोग किए';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit उपयोग किया';
  }

  @override
  String get chatLimitReachedUpgrade => 'चैट सीमा पहुँच गई। अधिक संदेशों के लिए अपग्रेड करें।';

  @override
  String get chatLimitReachedTitle => 'चैट सीमा पहुँच गई';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'आपने $plan प्लान पर अपने $limitDisplay में से $used उपयोग किए हैं।';
  }

  @override
  String resetsInDays(int count) {
    return '$count दिनों में रीसेट होगा';
  }

  @override
  String resetsInHours(int count) {
    return '$count घंटों में रीसेट होगा';
  }

  @override
  String get resetsSoon => 'जल्द ही रीसेट होगा';

  @override
  String get upgradePlan => 'प्लान अपग्रेड करें';

  @override
  String get billingMonthly => 'मासिक';

  @override
  String get billingYearly => 'वार्षिक';

  @override
  String savePercent(int percent) {
    return '~$percent% बचाएं';
  }

  @override
  String get popular => 'लोकप्रिय';

  @override
  String get currentPlan => 'वर्तमान';

  @override
  String neoSubtitle(int count) {
    return 'प्रति माह $count प्रश्न';
  }

  @override
  String operatorSubtitle(int count) {
    return 'प्रति माह $count प्रश्न';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'चैट: $used / $limit इस महीने उपयोग किया';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'चैट: $used इस महीने उपयोग किया';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'चैट: $used / $limit संदेश इस महीने';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'चैट: $used संदेश इस महीने';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'आपने अपनी मासिक सीमा पूरी कर ली है। बिना प्रतिबंध के Omi से चैट जारी रखने के लिए अपग्रेड करें।';

  @override
  String get voiceResponseAudio => 'Omi का जवाब ज़ोर से पढ़ें';

  @override
  String get voiceResponseMode => 'वॉइस प्रतिक्रिया';

  @override
  String get voiceResponseModeTitle => 'उत्तर कब बोले जाएं';

  @override
  String get voiceResponseOff => 'बंद';

  @override
  String get voiceResponseHeadphonesOnly => 'केवल हेडफ़ोन';

  @override
  String get voiceResponseAlways => 'हमेशा';

  @override
  String get agreeAndContinue => 'सहमत हूँ और जारी रखें';

  @override
  String get startVoiceRecording => 'वॉइस रिकॉर्डिंग शुरू करें';

  @override
  String get startCallRecording => 'कॉल रिकॉर्डिंग शुरू करें';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'वॉयस मोड';

  @override
  String get quickActionAskOmi => 'Omi से कुछ भी पूछें';

  @override
  String get record => 'रिकॉर्ड करें';

  @override
  String get stop => 'रोकें';

  @override
  String get recordWithPhoneMic => 'फ़ोन माइक से रिकॉर्ड करें';

  @override
  String get recordWithPhoneMicSubtitle => 'इस फ़ोन के माइक्रोफ़ोन से रिकॉर्ड और ट्रांसक्राइब करें';

  @override
  String get phoneCall => 'फ़ोन कॉल';

  @override
  String get phoneCallSubtitle => 'लाइव ट्रांसक्रिप्शन के साथ कॉल रिकॉर्ड करें';

  @override
  String get searchActionItems => 'कार्य खोजें';

  @override
  String get selectActionItems => 'एकाधिक चुनें';

  @override
  String chooseExportDestination(int count) {
    return '$count आइटम निर्यात करें…';
  }

  @override
  String get bulkExportInProgress => 'निर्यात हो रहा है…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return '$count को $platform में निर्यात किया गया';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return '$total में से $success को $platform में निर्यात किया गया';
  }

  @override
  String get showCompletedTasks => 'पूर्ण दिखाएं';

  @override
  String get hideCompletedTasks => 'पूर्ण छिपाएं';

  @override
  String get selectAllTasksMenu => 'सभी चुनें';

  @override
  String get connectTaskAppToExport => 'निर्यात करने के लिए सेटिंग्स में एक टास्क ऐप कनेक्ट करें';

  @override
  String get connectAction => 'कनेक्ट करें';

  @override
  String get deselectAllTasksMenu => 'सभी का चयन हटाएं';

  @override
  String get bulkExportAlreadyExported => 'सभी चयनित कार्य पहले ही निर्यात किए जा चुके हैं';

  @override
  String get bulkDeleteFailed => 'कार्य हटाए नहीं जा सके। कृपया पुनः प्रयास करें।';

  @override
  String get deleteRecap => 'रीकैप हटाएँ';

  @override
  String get deleteRecapConfirmTitle => 'क्या यह रीकैप हटाना है?';

  @override
  String get deleteRecapConfirmBody =>
      'यह रीकैप स्थायी रूप से हटा दी जाएगी। उस दिन की मूल बातचीतें प्रभावित नहीं होंगी।';

  @override
  String get deleteRecapAction => 'हटाएँ';

  @override
  String get recapDeletedSnackbar => 'रीकैप हटा दी गई';

  @override
  String get recapDeleteFailed => 'रीकैप हटाई नहीं जा सकी। बाद में पुनः प्रयास करें।';

  @override
  String get syncStatusBackedUp => 'बैकअप हो गया';

  @override
  String get syncStatusBackingUp => 'सिंक हो रहा है…';

  @override
  String get syncStatusWaiting => 'सिंक होने की प्रतीक्षा';

  @override
  String get syncStatusAutoUploadOff => 'स्वचालित अपलोड बंद है';

  @override
  String get autoUploadOffCustomStt =>
      'स्वचालित अपलोड बंद है क्योंकि आप अपना स्वयं का ट्रांसक्रिप्शन प्रदाता उपयोग करते हैं। “सिंक” इन रिकॉर्डिंग को Omi पर भेजता है।';

  @override
  String get autoUploadOffAutoSync =>
      'स्वचालित अपलोड बंद है क्योंकि “स्वतः सिंक” बंद है। “सिंक” इन रिकॉर्डिंग को Omi पर भेजता है।';

  @override
  String get syncStatusRetrying => 'प्रोसेस नहीं हो सका — फिर कोशिश हो रही है';

  @override
  String get syncStatusFailed => 'अपलोड विफल रहा';

  @override
  String get syncStatusFileUnavailable => 'फ़ाइल उपलब्ध नहीं';

  @override
  String get noRecordingsYet => 'अभी तक कोई रिकॉर्डिंग नहीं';

  @override
  String get syncInProgress => 'सिंक जारी है';

  @override
  String get syncStatusUploaded => 'अपलोड हो गया · Omi पर प्रोसेस हो रहा है';

  @override
  String get deleteWhileProcessingTitle => 'अभी प्रोसेस हो रहा है';

  @override
  String get deleteWhileProcessingMessage =>
      'यह रिकॉर्डिंग पहले ही अपलोड हो चुकी है और Omi इसे प्रोसेस कर रहा है। यहाँ डिलीट करने से फ़ोन की कॉपी हट जाएगी। अगर प्रोसेसिंग विफल हुई, तो Omi इस फ़ोन से दोबारा कोशिश नहीं कर पाएगा।';

  @override
  String get syncCardAllBackedUp => 'सभी रिकॉर्डिंग सिंक हो गईं';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग सिंक के लिए तैयार',
      one: '1 रिकॉर्डिंग सिंक के लिए तैयार',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Omi पर प्रोसेस हो रहा है…';

  @override
  String get syncCardWaitingInternet => 'इंटरनेट का इंतज़ार';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग पर ध्यान देना ज़रूरी है',
      one: '1 रिकॉर्डिंग पर ध्यान देना ज़रूरी है',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'रिकॉर्डिंग आपके डिवाइस से इस फोन में स्थानांतरित होकर स्थानीय रूप से सहेजी जाती हैं, फिर Omi के सर्वर पर अपलोड की जाती हैं, जहाँ उन्हें ट्रांसक्राइब करके बातचीत में बदला जाता है।';

  @override
  String get syncStepUpload => 'सिंक';

  @override
  String get syncStepUploadDesc => 'आपकी रिकॉर्डिंग Omi के सर्वर पर भेजी जाती है';

  @override
  String get syncStepProcess => 'ट्रांसक्राइब';

  @override
  String get syncStepProcessDesc => 'Omi ऑडियो को बातचीत में बदल देता है';

  @override
  String get syncStepBackedUp => 'बातचीत तैयार';

  @override
  String get syncStepBackedUpDesc => 'इसे बातचीत में पाएँ';

  @override
  String get syncFailureFootnote =>
      'यदि प्रोसेसिंग विफल हो, तो अगले सिंक में रिकॉर्डिंग अपने आप दोबारा आज़माई जाती है।';

  @override
  String get syncStatusConversationCreated => 'बातचीत बन गई';

  @override
  String get syncCardUploadingTitle => 'Omi पर अपलोड हो रहा है';

  @override
  String get syncCardDownloadingTitle => 'आपके डिवाइस से डाउनलोड हो रहा है';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'आपके डिवाइस पर';

  @override
  String get syncStatusDownloadingFromDevice => 'आपके डिवाइस से डाउनलोड हो रहा है';

  @override
  String get noSyncedRecordingsYet => 'अभी तक कोई सिंक की गई रिकॉर्डिंग नहीं';

  @override
  String get morePaymentMethodsComingSoon => 'जल्द ही और भुगतान विकल्प';

  @override
  String get syncProcessingBackgroundHint => 'यह बैकग्राउंड में जारी रहता है — आप इस स्क्रीन से बाहर जा सकते हैं।';

  @override
  String get syncCardRateLimited => 'उचित उपयोग की सीमा पूरी हो गई — सिंक अपने आप फिर से शुरू हो जाएगा';

  @override
  String get syncCardThrottlePaused => 'सिंक थोड़ी देर के लिए रुका है — यह अपने आप फिर शुरू होगा';

  @override
  String get syncCardBackendBusy => 'अपलोड अभी रुके हैं';

  @override
  String get syncCardPausedOnPhone => 'आपका ऑडियो इस फ़ोन पर सेव है।';

  @override
  String get unableToDetermineFirmwareVersion => 'वर्तमान फ़र्मवेयर संस्करण निर्धारित नहीं किया जा सका';

  @override
  String get applyCodeToCurrentPlan => 'मौजूदा प्लान पर लागू करें';

  @override
  String get monthlyProCodeOnly => 'यह कोड Omi Pro के मासिक प्लान के लिए है।';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'कोड आपके मौजूदा प्लान पर लागू हो गया।',
        'refused': 'यह कोड लागू नहीं हो सकता। कोड और आवश्यक प्लान जाँचें।',
        'conflict': 'कोड पहले इस्तेमाल हो चुका है या आपके प्लान पर पहले से छूट है।',
        'rateLimited': 'बहुत अधिक प्रयास। प्रतीक्षा करें और बाद में फिर कोशिश करें।',
        'other': 'कोड लागू नहीं हुआ। फिर कोशिश करें।',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'प्रोमो कोड';

  @override
  String get enterPromoCode => 'प्रोमो कोड दर्ज करें';

  @override
  String get invalidPromotionCode => 'अमान्य प्रोमो कोड।';

  @override
  String get backgroundModeTitle => 'बैकग्राउंड मोड';

  @override
  String get backgroundModeDescription => 'ऐप पूरी तरह बंद होने पर भी अपने Omi की रिकॉर्डिंग जारी रखें।';

  @override
  String get backgroundModeUnavailable =>
      'बैकग्राउंड मोड उपलब्ध नहीं है क्योंकि कोई संगत डिवाइस कनेक्ट नहीं है। इस सुविधा का उपयोग करने के लिए Omi, OpenGlass या Friend Pendant डिवाइस कनेक्ट करें।';

  @override
  String get regenerateRecap => 'रीकैप पुनः बनाएं';

  @override
  String get recapRegeneratedSnackbar => 'रीकैप पुनः बनाया गया';

  @override
  String get recapRegenerateFailed => 'रीकैप पुनः नहीं बनाया जा सका। बाद में पुनः प्रयास करें।';

  @override
  String get recapRegenerateCooldown => 'पुनः बनाने से पहले कुछ सेकंड प्रतीक्षा करें।';

  @override
  String get recapRegenerateNoConversations => 'इस दिन के लिए सारांश बनाने के लिए कोई बातचीत नहीं है।';

  @override
  String get syncCustomSttWarningTitle => 'सिंक Omi ट्रांसक्रिप्शन का उपयोग करता है';

  @override
  String get syncCustomSttWarningMessage =>
      'आप अपना स्वयं का ट्रांसक्रिप्शन प्रदाता उपयोग करते हैं। इन रिकॉर्डिंग को सिंक करने पर ये Omi के सर्वर पर ट्रांसक्राइब होंगी और आपकी योजना की ट्रांसक्रिप्शन सीमा में गिनी जाएंगी।';

  @override
  String get transcribeLaterTitle => 'बाद में ट्रांसक्राइब करें';

  @override
  String get transcribeLaterDescription =>
      'अभी रिकॉर्ड करें, जब चाहें ट्रांसक्राइब करें। तब तक ऑडियो आपके फ़ोन पर रहता है।';

  @override
  String get transcribeLaterNote =>
      'यह फ़ोन के माइक्रोफ़ोन, Omi और Limitless डिवाइस के साथ काम करता है। जब तक आप अपलोड करना न चुनें, तब तक ऑडियो आपके फ़ोन में ही रहता है।';

  @override
  String get transcribeLaterStorageFull =>
      'आपके फ़ोन में स्टोरेज कम है, इसलिए रिकॉर्डिंग रोक दी गई है। कुछ जगह खाली करें या अपनी रिकॉर्डिंग अपलोड करें, फिर यह अपने आप दोबारा शुरू हो जाएगी।';

  @override
  String get recordingMode => 'रिकॉर्डिंग मोड';

  @override
  String get captureModeLater => 'बाद में';

  @override
  String get captureModeLiveDescription => 'बोलते समय रीयल-टाइम में ट्रांसक्राइब करें।';

  @override
  String get captureModeLaterDescription => 'अभी ऑडियो सहेजें और जब चाहें ट्रांसक्राइब करें।';

  @override
  String get unmute => 'अनम्यूट';

  @override
  String get newRecording => 'नई रिकॉर्डिंग';

  @override
  String get transcribeLaterPaused => 'रोका गया — ऑडियो रिकॉर्ड नहीं हो रहा है';

  @override
  String get memoryThisDevice => 'यह डिवाइस';

  @override
  String get memoryThisIphone => 'यह iPhone';

  @override
  String get memoryThisPhone => 'यह फ़ोन';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Omi का उपयोग कैसे करें';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Omi से कोई सवाल पूछें';

  @override
  String get deviceOnboardingAskQuestionSubtitle => 'बटन एक बार दबाएं, अपना सवाल बोलें, फिर हो जाने पर दोबारा दबाएं';

  @override
  String get deviceOnboardingProcessingQuestion => 'सोच रहा है…';

  @override
  String get deviceOnboardingListening => 'सुन रहा है…';

  @override
  String get deviceOnboardingTurnOffTitle => 'बंद करें';

  @override
  String get deviceOnboardingTurnOnTitle => 'चालू करें';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'बटन को 3 सेकंड तक दबाए रखें';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'इसे वापस चालू करने के लिए बटन दबाएं';

  @override
  String get deviceOnboardingHoldButtonHint => 'जब तक लाइट बंद न हो जाए, बटन को मजबूती से दबाए रखें';

  @override
  String get deviceOnboardingStatusConnected => 'कनेक्टेड';

  @override
  String get deviceOnboardingStatusConnectedDone => 'कनेक्ट हो गया!';

  @override
  String get deviceOnboardingStatusDisconnected => 'डिस्कनेक्टेड';

  @override
  String get deviceOnboardingStatusTurningOff => 'बंद हो रहा है…';

  @override
  String get deviceRecordingAfterSetup => 'सेटअप के बाद रिकॉर्डिंग शुरू करने के लिए Omi का बटन दो बार दबाएँ।';

  @override
  String get deviceRecordingAutomatic => 'हमेशा चालू';

  @override
  String get deviceRecordingAutomaticHint => 'Omi अपने आप रिकॉर्ड करता है।';

  @override
  String get deviceRecordingChoiceFailed =>
      'यह पुष्टि नहीं हो सकी कि Omi रिकॉर्डिंग कर रहा है या नहीं। अपना कनेक्शन जांचें और फिर से प्रयास करें।';

  @override
  String get deviceRecordingChoiceTitle => 'Omi कब रिकॉर्ड करे?';

  @override
  String get deviceRecordingOnDemand => 'ज़रूरत पर';

  @override
  String get deviceRecordingOnDemandHint =>
      'फ़ोन कनेक्ट होने पर रिकॉर्डिंग शुरू करने या विराम देने के लिए Omi का बटन दो बार दबाएँ।';

  @override
  String get deviceOnboardingDoubleTapTitle => 'डबल टैप कस्टमाइज़ करें';

  @override
  String get deviceOnboardingEndConversation => 'बातचीत समाप्त करें';

  @override
  String get deviceOnboardingEndConversationDesc => 'यह बातचीत सहेजकर नई बातचीत शुरू करता है';

  @override
  String get deviceOnboardingMuteUnmute => 'म्यूट / अनम्यूट';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'माइक्रोफ़ोन चालू या बंद करें';

  @override
  String get deviceOnboardingStarConversation => 'चल रही बातचीत स्टार करें';

  @override
  String get deviceOnboardingStarConversationDesc => 'बातचीत को महत्वपूर्ण के रूप में चिह्नित करें';

  @override
  String get deviceOnboardingSingleTapHint => 'वह सिंगल टैप था — दो बार जल्दी से टैप करके देखें!';

  @override
  String get deviceOnboardingTryDoubleTap => 'अभी आज़माएं! अपने Omi पर डबल टैप करें';

  @override
  String get deviceOnboardingContinue => 'जारी रखें';

  @override
  String get deviceOnboardingFinish => 'पूरा करें';

  @override
  String get deviceOnboardingIntroTitle => 'अपने Omi को जानें';

  @override
  String get deviceOnboardingIntroSubtitle => 'एक छोटा व्यावहारिक परिचय।';

  @override
  String get deviceOnboardingIntroDuration => 'लगभग 2 मिनट';

  @override
  String quoteJumpToTime(String duration) {
    return '$duration पर जाएँ';
  }

  @override
  String get quoteShowSources => 'स्रोत दिखाएँ';

  @override
  String get jumpToLatestMessage => 'नवीनतम संदेश पर जाएं';

  @override
  String get latest => 'नवीनतम';

  @override
  String get flashFirmware => 'फ़र्मवेयर फ़्लैश करें';

  @override
  String get pendantRecordingTitle => 'पेंडेंट पर रिकॉर्डिंग';

  @override
  String get pendantRecordingNote =>
      'आपका पेंडेंट अपने आप रिकॉर्ड कर रहा है। ऐप खुला रहने पर रिकॉर्डिंग आपके फ़ोन में सिंक होती हैं।';

  @override
  String get pendantSyncingRecordings => 'आपके पेंडेंट से रिकॉर्डिंग सिंक हो रही हैं…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes मिनट संग्रहीत';
  }

  @override
  String get pendantStorageAlmostFull => 'पेंडेंट का स्टोरेज लगभग भर गया है — सिंक करने के लिए ऐप खुला रखें।';

  @override
  String get connectRayBanMeta => 'Ray-Ban Meta कनेक्ट करें';

  @override
  String get raybanMetaSetupDescription =>
      'अपने Ray-Ban Meta ग्लासेस को बातचीत और विज़ुअल संदर्भ के लिए अपने Omi कैप्चर डिवाइस के रूप में उपयोग करें। Omi आपके ग्लासेस को लिंक करने के लिए Meta AI ऐप खोलेगा।';

  @override
  String get raybanMetaOpenMetaAI => 'Meta AI के माध्यम से कनेक्ट करें';

  @override
  String get raybanMetaWaitingForMetaAI => 'Meta AI ऐप में कनेक्ट करना पूरा करें, फिर यहाँ वापस आएँ।';

  @override
  String get raybanMetaCheckAgain => 'फिर से जाँचें';

  @override
  String get raybanMetaAllowCamera => 'ग्लासेस पर कैमरे की अनुमति दें';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi आपकी बातचीत में फ़ोटो जोड़ने के लिए आपके ग्लासेस के कैमरे का उपयोग करता है। आप इसे छोड़ सकते हैं और केवल ऑडियो का उपयोग कर सकते हैं।';

  @override
  String get raybanMetaSkipForNow => 'अभी के लिए छोड़ें';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta केवल-ऑडियो मोड';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Omi का यह संस्करण Bluetooth के माध्यम से आपके ग्लासेस के माइक्रोफ़ोन का उपयोग कर सकता है। फ़ोटो कैप्चर के लिए Omi का Meta डेवलपर बिल्ड आवश्यक है।';

  @override
  String get raybanMetaMusicPauseNote =>
      'जब ग्लासेस का माइक्रोफ़ोन उपयोग में होता है, तब आपके फ़ोन पर संगीत रुक जाता है।';

  @override
  String get raybanMetaContinue => 'जारी रखें';

  @override
  String get raybanMetaCapturePhoto => 'फ़ोटो कैप्चर करें';

  @override
  String get raybanMetaPhotoRequested => 'फ़ोटो का अनुरोध किया गया — यह आपकी बातचीत में दिखाई देगी।';

  @override
  String get raybanMetaMicrophoneReady => 'माइक्रोफ़ोन तैयार';

  @override
  String get raybanMetaImageCaptureReady => 'इमेज कैप्चर तैयार';

  @override
  String get raybanMetaImageCaptureUnavailable => 'केवल-ऑडियो मोड में अनुपलब्ध';

  @override
  String get raybanMetaCamera => 'कैमरा';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Ray-Ban Meta से कनेक्ट करने में त्रुटि: $error';
  }

  @override
  String get deviceStorageTitle => 'डिवाइस स्टोरेज';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% भरा';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$total में से $used उपयोग किया गया';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free खाली';
  }

  @override
  String get deviceStorageNearlyFull => 'डिवाइस लगभग भर गया है — स्थान खाली करने के लिए सिंक करें।';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'कोई कनेक्शन नहीं — स्थानीय रूप से रिकॉर्ड किया जा रहा है। ऑनलाइन वापस आने पर इसे ट्रांसक्राइब किया जाएगा।';

  @override
  String get dataEncryptedBanner =>
      'आपका डेटा डिफ़ॉल्ट रूप से मजबूत एन्क्रिप्शन से सुरक्षित है, और यह कैसे संग्रहीत और उपयोग किया जाता है इस पर आपका नियंत्रण रहता है।';

  @override
  String get sttModelAccuracy => 'सटीकता';

  @override
  String get whisperModelSizeBase => 'आधार';

  @override
  String get cloudTranscription => 'क्लाउड ट्रांसक्रिप्शन';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'मॉडल हटाएं';

  @override
  String get deleteOnDeviceModelConfirm => 'यह मॉडल हटाएं?';

  @override
  String get onDeviceModelDownloaded => 'डाउनलोड किया गया';

  @override
  String get sttModelFaster => 'तेज़';

  @override
  String get sttFilterAuto => 'स्वतः';

  @override
  String get sttModelHigher => 'अधिक';

  @override
  String get whisperModelSizeLarge => 'बड़ा';

  @override
  String get sttModelLower => 'कम';

  @override
  String get whisperModelSizeMedium => 'मध्यम';

  @override
  String get onDeviceModelDeleted => 'मॉडल हटा दिया गया';

  @override
  String get onDeviceModelDownloadFailed => 'मॉडल डाउनलोड विफल';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Whisper मॉडल डाउनलोड नहीं हो सका। कृपया पुनः प्रयास करें।';

  @override
  String get onDeviceModelDownloadSuccess => 'मॉडल डाउनलोड हो गया';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Whisper मॉडल सफलतापूर्वक डाउनलोड हो गया';

  @override
  String get onDeviceModelSize => 'मॉडल आकार';

  @override
  String get sttNone => 'कोई नहीं';

  @override
  String get onDeviceTranscription => 'डिवाइस पर ट्रांसक्रिप्शन';

  @override
  String get onDeviceTranscriptionDesc => 'ट्रांसक्रिप्शन आपके डिवाइस पर स्थानीय रूप से प्रोसेस किया जाता है';

  @override
  String get sttModelSlower => 'धीमा';

  @override
  String get whisperModelSizeSmall => 'छोटा';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'स्पीच-टू-टेक्स्ट प्रदाता';

  @override
  String get speechToTextProviderDesc => 'ट्रांसक्रिप्शन के लिए उपयोग की जाने वाली सेवा चुनें';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'गति';

  @override
  String get whisperModelSizeTiny => 'अति लघु';

  @override
  String get transcriptionLanguage => 'ट्रांसक्रिप्शन भाषा';

  @override
  String get transcriptionLanguageDesc => 'स्पीच ट्रांसक्रिप्शन के लिए भाषा चुनें';

  @override
  String get whisperModel => 'व्हिस्पर मॉडल';

  @override
  String get whisperModelDesc => 'डिवाइस पर ट्रांसक्रिप्शन के लिए मॉडल चुनें';

  @override
  String get downgradeToFreemiumTitle => 'निःशुल्क प्लान पर डाउनग्रेड करें?';

  @override
  String get downgradeLimitationsHeading => 'आपको ये सीमाएँ अनुभव होंगी:';

  @override
  String get downgradeLimitBattery => '7 गुना अधिक बैटरी खपत';

  @override
  String get downgradeLimitQuality => '30% कम ट्रांसक्रिप्शन गुणवत्ता';

  @override
  String get downgradeLimitDelay => '5-7 सेकंड की देरी';

  @override
  String get downgradeLimitSpeakers => 'वक्ताओं की पहचान नहीं हो पाएगी';

  @override
  String get downgradeAnyway => 'फिर भी डाउनग्रेड करें';

  @override
  String get googleCalendarNotConnected => 'Google कैलेंडर कनेक्ट नहीं है';

  @override
  String get googleCalendarConnectPrompt =>
      'बातचीत को कैलेंडर ईवेंट से लिंक करने के लिए अपना Google कैलेंडर कनेक्ट करें।';

  @override
  String linkedToEvent(String title) {
    return '“$title” से लिंक किया गया';
  }

  @override
  String get failedToLinkCalendarEvent => 'कैलेंडर ईवेंट लिंक करने में विफल';

  @override
  String get thanksForYourFeedback => 'आपकी प्रतिक्रिया के लिए धन्यवाद!';

  @override
  String get copyMessage => 'संदेश कॉपी करें';

  @override
  String get searchSettings => 'सेटिंग्स खोजें';

  @override
  String get errorLoadingAudio => 'ऑडियो लोड करने में त्रुटि';

  @override
  String get rayBanMetaMicPickerTitle => 'अपना Ray-Ban Meta माइक्रोफ़ोन चुनें';

  @override
  String get rayBanMetaMicPickerDescription =>
      'अपने चश्मे का Bluetooth माइक्रोफ़ोन चुनें। Omi के उपयोग के दौरान संगीत रुक जाता है।';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'कोई Bluetooth माइक्रोफ़ोन नहीं मिला। iPhone सेटिंग्स में चश्मा कनेक्ट करें, फिर दोबारा कोशिश करें।';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth माइक्रोफ़ोन लोड नहीं किए जा सके। जाँचें कि Bluetooth चालू है, फिर दोबारा कोशिश करें।';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'उस माइक्रोफ़ोन से कनेक्ट नहीं हो सके। सुनिश्चित करें कि वह iPhone सेटिंग्स में कनेक्ट है।';

  @override
  String get syncStatusTooOld => 'सिंक करने के लिए बहुत पुराना — Omi इसे स्वीकार नहीं कर सकता';

  @override
  String get planSheetChooseYourPlan => 'अपने लिए सही प्लान चुनें।';

  @override
  String get availableOnMacMobileWeb => 'Mac, मोबाइल और वेब पर उपलब्ध';

  @override
  String get popularBadge => 'लोकप्रिय';

  @override
  String get worksOnDesktop => 'डेस्कटॉप पर काम करता है';

  @override
  String get noDesktopAccess => 'डेस्कटॉप पर काम नहीं करता';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months महीने / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count महीने मुफ़्त',
      one: '1 महीना मुफ़्त',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi मुफ़्त है, लेकिन मुफ़्त संस्करण की कुछ सीमाएँ हैं जो आपके अनुभव को प्रभावित करती हैं:';

  @override
  String get downgradeLimitDelayNotRealTime => '5-7 सेकंड की देरी (रीयल-टाइम नहीं)';

  @override
  String get downgradeToFreemiumAction => 'मुफ़्त संस्करण पर जाएँ';

  @override
  String get getFreeUnlimitedAccess => 'Omi Pro मुफ़्त पाएँ';

  @override
  String get shareDataForTraining => 'प्रशिक्षण के लिए डेटा साझा करें';

  @override
  String get yourRequestUnderReview => 'आपका अनुरोध समीक्षाधीन है';

  @override
  String get accountCutoverUpdateRequiredTitle => 'अपडेट आवश्यक';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'खाता माइग्रेशन के बाद जारी रखने के लिए नवीनतम Omi ऐप इंस्टॉल करें।';

  @override
  String get accountCutoverMigrationInProgressTitle => 'माइग्रेशन जारी है';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'आपका खाता माइग्रेट हो रहा है। माइग्रेशन पूरा होने तक उत्पाद सुविधाएँ रुकी रहेंगी।';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'माइग्रेशन रोलबैक के बाद आपका खाता रखरखाव में है। कुछ नए डेटा अलग रह सकते हैं।';

  @override
  String get accountCutoverOpenStore => 'स्टोर खोलें';

  @override
  String chatScopeAbout(String title) {
    return 'इसके बारे में: $title';
  }

  @override
  String get askAboutThisConversation => 'इसके बारे में पूछें';

  @override
  String get sendRawAudioToOmi => 'Omi को कच्चा ऑडियो भेजें';

  @override
  String get sendRawAudioToOmiDescription =>
      'इसे बंद करने पर आपके सेवा प्रदाता के ट्रांसक्रिप्ट के साथ लाइव ऑडियो की कॉपी भेजना बंद हो जाता है। आवाज़ से पूछे गए सवाल और अन्य सुविधाएँ अब भी Omi को ऑडियो भेज सकती हैं।';

  @override
  String get findDevice => 'ढूँढें';

  @override
  String get diagnosticsShareFailed => 'डायग्नोस्टिक्स साझा नहीं किया जा सका। कृपया पुनः प्रयास करें।';

  @override
  String get appDisabledTitle => 'यह ऐप अक्षम है और इंस्टॉल नहीं किया जा सकता।';

  @override
  String get appDisabledWebhookFailures => 'इसका एंडपॉइंट लगातार 72 घंटे तक विफल रहा, इसलिए डिलीवरी रोक दी गई।';

  @override
  String get appDisabledGeneric => 'इसे Omi ने अक्षम कर दिया था।';

  @override
  String get appDisabledOwnerHint =>
      'पहले एंडपॉइंट ठीक करें — फिर से सक्षम करने पर हर कॉन्फ़िगर किया गया URL दोबारा जाँचा जाता है।';

  @override
  String get appReEnable => 'फिर से सक्षम करें';

  @override
  String get appReEnableFailedTitle => 'फिर से सक्षम नहीं हो सका';

  @override
  String get appReEnableFailedBody => 'इस ऐप को फिर से सक्षम नहीं किया जा सका। कृपया पुनः प्रयास करें।';

  @override
  String appDisabledOn(String date) {
    return '$date को अक्षम किया गया।';
  }

  @override
  String appDisabledLastError(String error) {
    return 'अंतिम त्रुटि: $error';
  }

  @override
  String get prerecordedTranscript => 'पूर्व-रिकॉर्डेड';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant अभी भी रिकॉर्ड कर रहा है, इसलिए उसमें संग्रहीत ऑडियो स्थानांतरित नहीं किया जा सकता। रिकॉर्डिंग रोकने के लिए Pendant का बटन दबाएँ, फिर दोबारा सिंक करें।';

  @override
  String get pendantFullSyncBlocked =>
      'Pendant का स्टोरेज भर गया है और यह अभी भी रिकॉर्डिंग मोड में है, इसलिए संग्रहीत ऑडियो स्थानांतरित नहीं किया जा सकता। रिकॉर्डिंग रोकने के लिए Pendant का बटन दबाएँ, फिर दोबारा सिंक करें।';

  @override
  String speechProfileOwnerTitle(String name) {
    return '$name की वॉइस प्रोफ़ाइल';
  }

  @override
  String get play => 'चलाएँ';

  @override
  String get redo => 'फिर से रिकॉर्ड करें';

  @override
  String get answerWithYourVoice => 'बोलकर जवाब दें:';

  @override
  String get speechProfileTopicLocation => 'आप कहाँ रहते हैं?';

  @override
  String get speechProfileTopicWork => 'आप क्या काम करते हैं?';

  @override
  String get speechProfileTopicGoal => 'आपका दीर्घकालिक लक्ष्य क्या है?';

  @override
  String get transcriptionNoAudio => 'ट्रांसक्रिप्शन ऑडियो प्राप्त नहीं कर रहा है';

  @override
  String get tapPlusToStartRecording => 'रिकॉर्डिंग शुरू करने के लिए रिकॉर्ड बटन टैप करें';

  @override
  String get chatBlockTask => 'कार्य';

  @override
  String get chatBlockGoal => 'लक्ष्य';

  @override
  String get chatBlockConversation => 'बातचीत';

  @override
  String get chatBlockMemory => 'स्मृति';

  @override
  String get chatBlockPerson => 'व्यक्ति';

  @override
  String get chatBlockUndone => 'पूर्ववत किया गया';

  @override
  String get chatBlockUndoFailed => 'यह बदलाव पूर्ववत नहीं हो सका';

  @override
  String get chatBlockQuestion => 'प्रश्न';

  @override
  String get chatBlockOpenInGoals => 'लक्ष्यों में खोलें';

  @override
  String get chatBlockOpenConversation => 'बातचीत खोलें';

  @override
  String get chatBlockOpenInMemories => 'स्मृतियों में खोलें';

  @override
  String get chatBlockUnavailable => 'अब उपलब्ध नहीं है';

  @override
  String get chatBlockRecommendedNextSteps => 'अनुशंसित अगले कदम';

  @override
  String get couldNotLoadMemories => 'यादें लोड नहीं हो सकीं';

  @override
  String get couldNotLoadKnowledgeGraph => 'नॉलेज ग्राफ़ लोड नहीं हो सका';

  @override
  String get speechToTextUnavailableDesc =>
      'अभी बोली को टेक्स्ट में बदलना उपलब्ध नहीं है। अपना इंटरनेट कनेक्शन और डिवाइस की वाक् पहचान सेटिंग जाँचें, फिर दोबारा कोशिश करें।';

  @override
  String get speechProfileEnrollmentPrompt => 'ताकि Omi आपकी आवाज़ पहचान सके — किसी भी विषय पर लगभग 5 सेकंड बोलें।';

  @override
  String get home => 'होम';

  @override
  String get failedToUpdateBaselineStatus => 'यह याद अपडेट नहीं हो सकी। दोबारा कोशिश करें।';

  @override
  String get unstarConversation => 'बातचीत से स्टार हटाएँ';

  @override
  String get moreOptions => 'और विकल्प';

  @override
  String get filterByDate => 'तारीख के अनुसार फ़िल्टर करें';

  @override
  String get memoryGraph => 'स्मृति ग्राफ़';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'आवाज़ पहचान के लिए तैयार है',
        'saved_sample_awaiting_embedding': 'नमूना सहेजा गया; आवाज़ संसाधन अभी बाकी है',
        'not_learned': 'आवाज़ सीखी नहीं गई',
        'other': 'आवाज़ की स्थिति अज्ञात है',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'इस वक्ता की बाद की बात भी टैग करें';

  @override
  String get updateSummaryWithNewNames => 'नए नामों के साथ सारांश अपडेट करें';

  @override
  String get syncStatusUnsupportedAudio => 'ऑडियो पढ़ा नहीं जा सका — सिंक नहीं हो सकता';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'तुम मेरे लिए क्या कर सकते हो?',
        'goal': 'मुझे एक लक्ष्य तय करने में मदद करो',
        'activity': 'मेरी हाल की गतिविधियों का सारांश दो',
        'improve': 'मैं कैसे सुधार कर सकता हूँ?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'अगले सप्ताह';

  @override
  String get clearSearch => 'खोज साफ़ करें';

  @override
  String get filterBySpeaker => 'वक्ता के अनुसार फ़िल्टर करें';

  @override
  String get notNow => 'अभी नहीं';

  @override
  String get discard => 'रद्द करें';

  @override
  String get keepEditing => 'संपादन जारी रखें';

  @override
  String get discardChangesTitle => 'बदलाव रद्द करें?';

  @override
  String get discardChangesMessage => 'आपके बिना सहेजे गए बदलाव खो जाएंगे।';

  @override
  String get pause => 'रोकें';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count बातचीत हटाएं?',
      one: '1 बातचीत हटाएं?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'इनसे जुड़े कार्य, ऑडियो और यादें भी हट जाएँगे। आपने जो यादें लिखी हैं या बदली हैं, वे बनी रहेंगी।';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count बातचीत हटाई गईं',
      one: '1 बातचीत हटाई गई',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count बातचीत ले जाई गईं',
      one: '1 बातचीत ले जाई गई',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'बातचीत को ले जाया नहीं जा सका';

  @override
  String discardedConversationTitle(String duration) {
    return 'खारिज · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'आपकी रिकॉर्ड की गई बातचीत यहाँ दिखती हैं। पहली रिकॉर्ड करने के लिए होम पर रिकॉर्ड बटन टैप करें।';

  @override
  String get conversationMap => 'बातचीत मानचित्र';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count बातचीत',
      one: '1 बातचीत',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count कार्य',
      one: '1 कार्य',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => '10 सेकंड पीछे';

  @override
  String get skipForward10Seconds => '10 सेकंड आगे';

  @override
  String get failedToShareRecap => 'सारांश साझा नहीं किया जा सका';

  @override
  String get captureOfflineBuffering => 'ऑफ़लाइन, बफ़र हो रहा है';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'ऑफ़लाइन, बफ़र हो रहा है · $minutes मिनट';
  }

  @override
  String get memoryDetailsTitle => 'स्मृति';

  @override
  String get editMemoryTitle => 'स्मृति संपादित करें';

  @override
  String get newMemoryTitle => 'नई स्मृति';

  @override
  String get memoryReadOnlyHint => 'यह स्मृति इतिहास के रूप में रखी गई है और इसे संपादित नहीं किया जा सकता।';

  @override
  String get openConversation => 'बातचीत खोलें';

  @override
  String get memoryGraphTitle => 'स्मृति ग्राफ़';

  @override
  String get memoryReviewTitle => 'आज मैंने क्या सीखा';

  @override
  String get memoryReviewRight => 'सही';

  @override
  String get memoryReviewWrong => 'गलत';

  @override
  String get memoryReviewFix => 'सुधारें';

  @override
  String get memoryReviewConfirmed => 'पुष्ट किया गया।';

  @override
  String get memoryReviewDropped => 'आपकी यादों से हटा दिया गया।';

  @override
  String get memoryReviewUpdated => 'अपडेट किया गया।';

  @override
  String get memoryReviewSaveFailed => 'सहेजा नहीं जा सका, फिर से कोशिश करें';

  @override
  String get indentTask => 'इंडेंट करें';

  @override
  String get outdentTask => 'आउटडेंट करें';

  @override
  String get goalDeleted => 'लक्ष्य हटाया गया';

  @override
  String get sharedTasksAcceptFailed =>
      'ये कार्य स्वीकार नहीं किए जा सके। शायद आप यह शेयर पहले ही स्वीकार कर चुके हैं।';

  @override
  String get pausePlayback => 'रोकें';

  @override
  String get deleteSample => 'नमूना हटाएँ';

  @override
  String get deletePersonTitle => 'व्यक्ति को हटाएँ?';

  @override
  String get deletePersonLabel => 'व्यक्ति हटाएँ';

  @override
  String get noPeopleYet => 'अभी कोई व्यक्ति नहीं';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count कार्य हटाएँ?',
      one: '1 कार्य हटाएँ?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count कार्य',
      one: '1 कार्य',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'आपके $count काम अधूरे हैं',
      one: 'आपका 1 काम अधूरा है',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'आपकी सूची में $count कार्य जोड़े गए',
      one: 'आपकी सूची में 1 कार्य जोड़ा गया',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count कार्य जोड़ें',
      one: '1 कार्य जोड़ें',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count कार्य साझा किए',
      one: '1 कार्य साझा किया',
    );
    return '$name ने $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return '$platform में निर्यात किया गया';
  }

  @override
  String taskDueDate(String date) {
    return 'देय $date';
  }

  @override
  String get linkEvent => 'इवेंट लिंक करें';

  @override
  String get noCalendarEventsNearby => 'इस समय के आसपास कोई कैलेंडर इवेंट नहीं मिला।';

  @override
  String get suggestedEvent => 'सुझाया गया';

  @override
  String get openInGoogleCalendar => 'Google Calendar में खोलें';

  @override
  String get shareWithAttendees => 'प्रतिभागियों के साथ साझा करें';

  @override
  String get unlinkCalendarEvent => 'कैलेंडर इवेंट अनलिंक करें';

  @override
  String meetingNotesSubject(String title) {
    return 'नोट्स: $title';
  }

  @override
  String get previousResult => 'पिछला परिणाम';

  @override
  String get nextResult => 'अगला परिणाम';

  @override
  String get playFromHere => 'यहाँ से चलाएँ';

  @override
  String get shareConversationQuestion => 'बातचीत साझा करें?';

  @override
  String get conversationTasksEmptyMessage => 'इस बातचीत के कार्य यहाँ दिखाई देंगे।';

  @override
  String get noPendingTasks => 'कोई लंबित कार्य नहीं';

  @override
  String nCompleted(int count) {
    return '$count पूरे';
  }

  @override
  String get identifySpeaker => 'वक्ता की पहचान करें';

  @override
  String get couldNotLoadCheckout => 'चेकआउट पेज लोड नहीं हो सका। अपना कनेक्शन जांचें और फिर से कोशिश करें।';

  @override
  String get phoneFreeCallLimitReached => 'मासिक मुफ़्त कॉल सीमा पूरी हो गई। यह अगले महीने रीसेट होगी।';

  @override
  String get couldNotLoadImportHistory => 'इम्पोर्ट इतिहास लोड नहीं हो सका';

  @override
  String get phoneCallButton => 'कॉल करें';

  @override
  String get searchContacts => 'संपर्क खोजें';

  @override
  String get phoneContactsAccessTitle => 'संपर्कों तक पहुँच की अनुमति दें';

  @override
  String get phoneSelectCountryTitle => 'देश चुनें';

  @override
  String get phoneNoVerifiedNumbersTitle => 'कोई सत्यापित नंबर नहीं';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Omi से कॉल करने के लिए अपना नंबर सत्यापित करें।';

  @override
  String get phoneDeleteNumberFailed => 'यह नंबर हटाया नहीं जा सका';

  @override
  String get forgetDeviceConfirmTitle => 'डिवाइस भूलें?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi इस डिवाइस से कनेक्ट होना बंद कर देगा।';

  @override
  String get deviceForgottenMessage => 'डिवाइस भुला दिया गया';

  @override
  String get unpairDeviceConfirmTitle => 'डिवाइस अनपेयर करें?';

  @override
  String get rollBack => 'रोल बैक करें';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Omi डिवाइस डायग्नोस्टिक्स';

  @override
  String get diagnosticsFailBadge => 'विफल';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return '$duration में फिर से जुड़ा';
  }

  @override
  String timeCompactDays(int count) {
    return '$countदि';
  }

  @override
  String durationAgo(String duration) {
    return '$duration पहले';
  }

  @override
  String get sttLanguageFollowsPrimary => 'आपकी प्राथमिक भाषा का पालन करता है';

  @override
  String get creatorPayouts => 'क्रिएटर भुगतान';

  @override
  String get sttLanguageOverride => 'बदलें';

  @override
  String get sttUsePrimaryLanguage => 'प्राथमिक भाषा का उपयोग करें';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'यह प्रदाता $language का समर्थन नहीं करता, इसलिए $fallback का उपयोग करता है।';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'पहचानी गई RAM: $ram GB. अनुशंसित न्यूनतम: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'पहचाना गया मॉडल: $model (iPhone XS से पुराना)। डिवाइस पर पहचान धीमी हो सकती है।';
  }

  @override
  String get copyLogs => 'लॉग कॉपी करें';

  @override
  String get openProviderDocs => 'दस्तावेज़ खोलें';

  @override
  String get getApiKey => 'API कुंजी पाएं';

  @override
  String get showApiKey => 'API कुंजी दिखाएं';

  @override
  String get hideApiKey => 'API कुंजी छिपाएं';

  @override
  String removeVocabularyWord(String word) {
    return '$word हटाएं';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count शब्द',
      one: '1 शब्द',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'इस महीने $remaining मुफ़्त कॉल बाकी हैं ($limit में से)';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'इस महीने $remaining मुफ़्त कॉल बाकी हैं ($limit में से) · प्रत्येक अधिकतम $minutes मिनट';
  }

  @override
  String get appCreators => 'ऐप क्रिएटर';

  @override
  String get homeScreen => 'होम स्क्रीन';

  @override
  String get phoneCalls => 'फ़ोन कॉल';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'लागत कम करने के लिए ट्रांसक्रिप्शन से पहले शांत ऑडियो छोड़ देता है।';

  @override
  String get flashCustomFirmware => 'कस्टम फ़र्मवेयर फ़्लैश करें';

  @override
  String get flashCustomFirmwareDescription => 'कस्टम फ़र्मवेयर बिल्ड फ़्लैश करें';

  @override
  String get selectFirmwareZip => 'फ़र्मवेयर ZIP फ़ाइल चुनें';

  @override
  String get customFirmwareWarning =>
      'कस्टम फ़र्मवेयर आपके डिवाइस को ख़राब कर सकता है। पक्का करें कि यह एक मान्य Omi फ़र्मवेयर बिल्ड है, और अपडेट के दौरान डिस्कनेक्ट न करें।';

  @override
  String get firmwareFlashed => 'फ़र्मवेयर फ़्लैश हो गया';

  @override
  String get deviceWillRestart => 'आपका डिवाइस रीस्टार्ट होगा।';

  @override
  String get exportFailedTryAgain => 'एक्सपोर्ट विफल रहा। कृपया फिर से कोशिश करें।';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'डिवाइस: $deviceName';
  }

  @override
  String get keepSubscription => 'सदस्यता रखें';

  @override
  String get couldNotLoadPage => 'यह पेज लोड नहीं हो सका। अपना कनेक्शन जांचें और फिर से कोशिश करें।';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'चरण $current / $total';
  }

  @override
  String get sharedTasksLinkExpired => 'ये साझा किए गए कार्य नहीं मिले, या लिंक की समय-सीमा समाप्त हो गई है।';

  @override
  String get sharedTasksUnknownSender => 'कोई';

  @override
  String get allow => 'अनुमति दें';

  @override
  String get permissionAllowed => 'अनुमति है';

  @override
  String get permissionBlockedHint => 'सेटिंग्स में बंद है। इसे इस्तेमाल करने के लिए वहाँ अनुमति दें।';

  @override
  String get useDifferentAccount => 'दूसरा खाता इस्तेमाल करें';

  @override
  String onboardingStepOf(int current, int total) {
    return 'चरण $current / $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Omi को कुछ दिनों तक चलने दें। आपकी बातचीत, यादें और काम की सूची भरने लगेंगी।';

  @override
  String get cantFindDeviceHint =>
      'अपना डिवाइस नहीं मिल रहा? पक्का करें कि वह चालू है और फ़ोन के पास है, फिर दोबारा स्कैन करें।';

  @override
  String get scanAgain => 'दोबारा स्कैन करें';

  @override
  String get howToPair => 'पेयर कैसे करें';

  @override
  String get contactSupportAction => 'सहायता से संपर्क करें';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName ऑफ़लाइन है। उसे जगाने के लिए उसका बटन दबाएँ, फिर दोबारा कोशिश करें।';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'बैटरी $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'OmiGlass फ़र्मवेयर अपडेट करें';

  @override
  String get deviceConnecting => 'कनेक्ट हो रहा है…';

  @override
  String get recordOptionsTip => 'सुझाव: फ़ोन कॉल रिकॉर्ड करने के लिए रिकॉर्ड बटन पर तीर टैप करें।';

  @override
  String get firmwareUpdateFailedTitle => 'अपडेट विफल रहा';

  @override
  String get firmwareUpdateFailedMessage =>
      'अपडेट पूरा नहीं हुआ। आपका डिवाइस अभी भी मौजूदा फ़र्मवेयर पर है और इस्तेमाल के लिए सुरक्षित है। उसे चार्ज और फ़ोन के पास रखें, फिर दोबारा कोशिश करें।';

  @override
  String get firmwareDownloadFailedMessage =>
      'अपडेट डाउनलोड नहीं हो सका और आपके डिवाइस में कोई बदलाव नहीं हुआ। इंटरनेट कनेक्शन जाँचें, फिर दोबारा कोशिश करें।';

  @override
  String get firmwareBatteryUnavailable =>
      'बैटरी का स्तर अभी उपलब्ध नहीं है। थोड़ा इंतज़ार करें और अगर ऐसा ही रहे तो फिर से कनेक्ट करें।';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'बैटरी $level% है। अपडेट से पहले डिवाइस को कम से कम 30% तक चार्ज करें।';
  }

  @override
  String get startUpdate => 'अपडेट शुरू करें';

  @override
  String get otaNotSupported => 'यह फ़र्मवेयर Wi-Fi से अपडेट नहीं हो सकता।';

  @override
  String otaConnectFailed(String deviceName) {
    return '$deviceName से कनेक्ट नहीं हो सका। उसे चालू और पास रखें, फिर दोबारा कोशिश करें।';
  }

  @override
  String get otaUpdateUnavailable => 'यह अपडेट अभी उपलब्ध नहीं है। बाद में फिर कोशिश करें।';

  @override
  String get otaStarting => 'अपडेट शुरू हो रहा है…';

  @override
  String get otaStartFailed => 'अपडेट शुरू नहीं हो सका। Wi-Fi का नाम और पासवर्ड जाँचें, फिर दोबारा कोशिश करें।';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName नए फ़र्मवेयर के साथ फिर से शुरू हो रहा है।';
  }

  @override
  String get otaUpdateCancelled => 'अपडेट रद्द किया गया';

  @override
  String get cancelUpdate => 'अपडेट रद्द करें';

  @override
  String get otaKeepNearby => 'अपडेट के दौरान डिवाइस को चालू और पास रखें, और ऐप बंद न करें।';

  @override
  String get otaWifiConnecting => 'Wi-Fi से कनेक्ट हो रहा है…';

  @override
  String get otaWifiConnected => 'Wi-Fi से कनेक्ट है';

  @override
  String get otaWifiFailed => 'Wi-Fi से नहीं जुड़ सका। नेटवर्क का नाम और पासवर्ड जाँचें।';

  @override
  String get otaDownloadFailed => 'फ़र्मवेयर डाउनलोड विफल रहा। Wi-Fi कनेक्शन जाँचें और दोबारा कोशिश करें।';

  @override
  String get otaInstallFailed => 'इंस्टॉल विफल रहा। आपका डिवाइस अभी भी मौजूदा फ़र्मवेयर पर है।';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName अपडेट हो गया है और अपने आप फिर से शुरू होगा।';
  }

  @override
  String get showPassword => 'पासवर्ड दिखाएँ';

  @override
  String get hidePassword => 'पासवर्ड छिपाएँ';

  @override
  String get appNotFoundOrRemoved => 'यह ऐप अब उपलब्ध नहीं है';

  @override
  String get startupFailedTitle => 'Omi शुरू नहीं हो सका';

  @override
  String get startupFailedMessage => 'Omi शुरू होते समय कुछ गड़बड़ी हुई। अपना कनेक्शन जांचें, फिर दोबारा प्रयास करें।';

  @override
  String get startupFailedConfigMessage =>
      'Omi के इस बिल्ड में एक कॉन्फ़िगरेशन समस्या है। यह आपके डिवाइस की समस्या नहीं है। सहायता से संपर्क करें और नीचे दिए गए विवरण शामिल करें।';

  @override
  String get discardRecordingTitle => 'रिकॉर्डिंग रद्द करें?';

  @override
  String get discardRecordingMessage =>
      'आपका वॉइस सैंपल अभी सेव नहीं हुआ है। अगर आप अभी बाहर जाते हैं, तो यह हट जाएगा।';

  @override
  String get keepRecording => 'रिकॉर्डिंग जारी रखें';

  @override
  String get view => 'देखें';

  @override
  String appDataAccessTitle(String appName) {
    return '$appName को एक्सेस दें?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName आपकी बातचीत, यादें और रिकॉर्डिंग अपने डेवलपर के सर्वर पर पाएगा। वहाँ इस डेटा के उपयोग के लिए Omi ज़िम्मेदार नहीं है।';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName बंद किया गया';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रेटिंग',
      one: '1 रेटिंग',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'स्क्रीनशॉट $index / $total';
  }

  @override
  String chatWithApp(String appName) {
    return '$appName से चैट करें';
  }

  @override
  String appSettingsLabel(String appName) {
    return '$appName सेटिंग्स';
  }

  @override
  String get appOptions => 'ऐप विकल्प';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'मौजूदा बिलिंग अवधि के अंत तक आपकी एक्सेस बनी रहेगी।';

  @override
  String get chatSendMessage => 'संदेश भेजें';

  @override
  String get chatAddAttachment => 'अटैचमेंट जोड़ें';

  @override
  String get removeAttachment => 'अटैचमेंट हटाएं';

  @override
  String get chatRemoveSelectedText => 'उद्धृत टेक्स्ट हटाएं';

  @override
  String get chatOfflineHint => 'आप ऑफ़लाइन हैं। संदेश भेजने के लिए फिर से कनेक्ट करें।';

  @override
  String get chatReplyFailed => 'Omi जवाब नहीं दे सका। अपना कनेक्शन जाँचें और फिर से कोशिश करें।';

  @override
  String disableAppNamed(String appName) {
    return '$appName बंद करें';
  }

  @override
  String get whatWentWrong => 'क्या गलत हुआ?';

  @override
  String get selectAReason => 'एक कारण चुनें';

  @override
  String get submit => 'सबमिट करें';

  @override
  String get feedbackReasonTooVerbose => 'बहुत लंबा';

  @override
  String get feedbackReasonIncorrect => 'गलत या मनगढ़ंत';

  @override
  String get feedbackReasonNotHelpful => 'मददगार नहीं या अप्रासंगिक';

  @override
  String get feedbackReasonIgnoredInstructions => 'निर्देशों का पालन नहीं किया';

  @override
  String get additionalFeedbackOptional => 'अतिरिक्त प्रतिक्रिया (वैकल्पिक)';

  @override
  String get helpful => 'मददगार';

  @override
  String daySummaryForDate(String date) {
    return 'दिन का सारांश · $date';
  }

  @override
  String get chatStarterYesterday => 'मैंने कल क्या किया?';

  @override
  String get chatStarterDoDifferently => 'आज मैं क्या अलग कर सकता हूँ?';

  @override
  String get chatStarterTeachMe => 'क्या तुम मुझे कुछ नया सिखा सकते हो?';

  @override
  String get thinking => 'सोच रहा है';

  @override
  String get couldNotLoadWhatsNew => 'नया क्या है, लोड नहीं हो सका';

  @override
  String get githubRepositoryUrl => 'GitHub रिपॉज़िटरी URL';

  @override
  String get githubRepositoryUrlHint => 'आपके ऐप के सोर्स कोड रिपॉज़िटरी का लिंक';

  @override
  String get triggerEvents => 'ट्रिगर इवेंट';

  @override
  String get noAppsInCategoryYet => 'इस श्रेणी में अभी कोई ऐप नहीं है';

  @override
  String get scopes => 'स्कोप';

  @override
  String get aiAppGeneratorBannerTitle => 'एक टैप में AI से ऐप बनाएं';

  @override
  String get refreshManifest => 'मैनिफ़ेस्ट रीफ़्रेश करें';

  @override
  String versionLabel(String version) {
    return 'संस्करण $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ उपयोगकर्ता';
  }

  @override
  String get discovery => 'खोज';

  @override
  String get chatBlockShowMore => 'और दिखाएं';

  @override
  String get chatBlockShowLess => 'कम दिखाएं';

  @override
  String get triggerEvent => 'ट्रिगर इवेंट';

  @override
  String get webhookUrl => 'वेबहुक URL';

  @override
  String get appHomeUrl => 'ऐप होम URL';

  @override
  String get authUrl => 'प्रमाणीकरण URL';

  @override
  String get setupCompletedUrl => 'सेटअप पूर्ण URL';

  @override
  String get chatToolsManifestUrl => 'चैट टूल्स मैनिफ़ेस्ट URL';

  @override
  String get invalidWebhookUrlError => 'कृपया एक मान्य वेबहुक URL दर्ज करें';

  @override
  String get githubRepositoryUrlRequired => 'GitHub रिपॉज़िटरी URL आवश्यक है';

  @override
  String get removeScreenshot => 'स्क्रीनशॉट हटाएं';

  @override
  String get addScreenshot => 'स्क्रीनशॉट जोड़ें';

  @override
  String get aiGenRegenerateIcon => 'आइकन फिर से बनाएं';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ऐप',
      one: '1 ऐप',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'विवरण जनरेट करें';

  @override
  String get selectImageFileTitle => 'एक इमेज फ़ाइल चुनें';

  @override
  String get selectThumbnailImageTitle => 'एक थंबनेल इमेज चुनें';

  @override
  String get appIdNotFoundError => 'ऐप ID नहीं मिली';

  @override
  String get manifestRefreshedSuccess => 'मैनिफ़ेस्ट सफलतापूर्वक रीफ़्रेश किया गया';

  @override
  String get manifestRefreshFailed => 'मैनिफ़ेस्ट रीफ़्रेश करने में विफल';

  @override
  String get captureRecordingsSheetTitle => 'इस बातचीत की रिकॉर्डिंग';

  @override
  String get captureRecordingSeparate => 'अलग करें…';

  @override
  String get captureRecordingSeparateTitle => 'इस रिकॉर्डिंग को अलग करें?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording एक अलग बातचीत के रूप में दिखेगा और इस इवेंट के साथ फिर से समूहित नहीं होगा।';
  }

  @override
  String get captureRecordingSeparateConfirm => 'अलग करें';

  @override
  String get captureRecordingSeparateFailed => 'अलग नहीं किया जा सका। फिर से कोशिश करें।';

  @override
  String get captureRecordingOpenFailed => 'यह रिकॉर्डिंग नहीं खुल सकी।';

  @override
  String get captureRecordingViewing => 'आप यह रिकॉर्डिंग देख रहे हैं';

  @override
  String captureRecordedBy(String devices) {
    return '$devices द्वारा रिकॉर्ड किया गया';
  }

  @override
  String get captureSourceDesktop => 'डेस्कटॉप';

  @override
  String get renameConversation => 'नाम बदलें';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग',
      one: '1 रिकॉर्डिंग',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'पेंडेंट';

  @override
  String get conversationDeveloperTools => 'बातचीत में डेवलपर टूल';

  @override
  String get conversationDeveloperToolsDescription =>
      'बातचीत के मेनू में बातचीत आईडी कॉपी करें और प्रॉम्प्ट टेस्ट करें दिखाएँ';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count अन्य',
      many: '$count अन्य',
      few: '$count अन्य',
      one: '1 अन्य',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'रिकॉर्डिंग और प्रतिलेखन';

  @override
  String get notificationsAndDisplay => 'सूचनाएं और डिस्प्ले';

  @override
  String get helpAndAbout => 'सहायता और जानकारी';

  @override
  String get speakerTagPromptTitle => 'Omi को आवाज़ें पहचानने में मदद करें';

  @override
  String get speakerTagPromptIsThisYou => 'क्या यह आप थे?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'क्या यह $name है?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'यह कौन है?';

  @override
  String get speakerTagPromptThatsMe => 'यह मैं हूँ';

  @override
  String get speakerTagPromptNotMe => 'मैं नहीं हूँ';

  @override
  String get speakerTagPromptSomeoneNew => 'कोई नया व्यक्ति';

  @override
  String get speakerTagPromptDontKnow => 'कोई जिसे मैं नहीं जानता';

  @override
  String get speakerTagPromptNotSure => 'पक्का नहीं';

  @override
  String get speakerTagPromptPlayClip => 'क्लिप चलाएँ';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'जिन लोगों का नाम आप बताएँ, उनकी आवाज़ याद रखें';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'अगली बार पहचानने के लिए Omi आवाज़ का एक छोटा नमूना रखता है। आप इसे कभी भी सेटिंग्स में बदल सकते हैं।';

  @override
  String get speakerTagPromptThanks => 'धन्यवाद! Omi आवाज़ें पहचानने में और बेहतर होगा।';

  @override
  String get speakerTagPromptNameHint => 'उनका नाम';

  @override
  String get speakerTagPromptClipUnavailable => 'यह क्लिप नहीं चल सकी';

  @override
  String get speakerTagPromptAnswerFailed => 'सहेजा नहीं जा सका। कृपया फिर से कोशिश करें।';

  @override
  String get voiceSettingsAskToTag => 'मुझसे आवाज़ें टैग करने को कहें';

  @override
  String get voiceSettingsAskToTagSubtitle => 'कभी-कभी Omi पूछेगा कि आपकी हाल की बातचीत में कौन बोल रहा था';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'जब आप किसी का नाम बताते हैं, तो अगली बार पहचानने के लिए Omi आवाज़ का एक छोटा नमूना रखता है';

  @override
  String get leaveBlank => 'खाली छोड़ें';

  @override
  String get mcpOAuthSetup =>
      'claude.ai पर एक कस्टम कनेक्टर जोड़ें और सर्वर URL पेस्ट करें। यदि Claude एक एडवांस्ड OAuth Client ID मांगता है, तो नीचे दिया गया मान उपयोग करें और सीक्रेट खाली छोड़ें — अपनी MCP API कुंजी को कभी भी OAuth सीक्रेट के रूप में उपयोग न करें।';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => '~/.claude.json में जोड़ें';

  @override
  String get claudeDesktopConnectorSetup =>
      'Claude Desktop → Settings → Connectors पर एक कस्टम कनेक्टर जोड़ें और सर्वर URL पेस्ट करें। यदि Claude एक एडवांस्ड OAuth Client ID मांगता है, तो नीचे दिया गया मान उपयोग करें और सीक्रेट खाली छोड़ें — अपनी MCP API कुंजी को कभी भी OAuth सीक्रेट के रूप में उपयोग न करें।';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'ट्रांसक्रिप्शन उपलब्ध नहीं हैं, रिकॉर्डिंग डिवाइस पर जारी है और बाद में प्रोसेस होगी';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'लंबित ट्रांसक्रिप्शन $pending/$total';
  }

  @override
  String get captureSourceCall => 'कॉल';

  @override
  String get captureSourcePhoneMic => 'फ़ोन माइक';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'फिर शुरू करें';

  @override
  String get finish => 'समाप्त करें';

  @override
  String get pendantPausedResumesWhenYouFinish => 'पेंडेंट रुका है · आपके खत्म करने पर फिर शुरू होगा';

  @override
  String get pendantIsListeningTitle => 'आपका पेंडेंट सुन रहा है';

  @override
  String get oneSourceAtATime => 'Omi एक समय में एक ही स्रोत से रिकॉर्ड करता है।';

  @override
  String get recordWithPhoneInstead => 'इसके बजाय फ़ोन से रिकॉर्ड करें';

  @override
  String get pendantPausesUntilYouFinish => 'आपके खत्म करने तक पेंडेंट रुका रहेगा';

  @override
  String get pendantPausesDuringCall => 'कॉल के दौरान पेंडेंट रुका रहेगा';

  @override
  String get keepUsingPendant => 'पेंडेंट ही इस्तेमाल करें';

  @override
  String get recordWith => 'रिकॉर्ड करने का तरीका';

  @override
  String get moreWaysToRecord => 'रिकॉर्ड करने के और तरीके';

  @override
  String get openCall => 'कॉल खोलें';

  @override
  String get captureRecoveryBannerTitle => 'Omi ऑडियो नहीं भेज रहा है';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'फ़ोन से रिकॉर्ड करने से पहले अपने पेंडेंट पर Transcribe Later बंद करें।';

  @override
  String get captureNotTranscribing => 'ट्रांसक्राइब नहीं हो रहा';

  @override
  String get captureAudioSavedTranscribesLater => 'ऑडियो सहेजा गया, बाद में ट्रांसक्राइब होगा';

  @override
  String get captureBannerTryReconnect => 'पुनः कनेक्ट करने का प्रयास करें';

  @override
  String get captureBannerRetrySync => 'सिंक पुनः प्रयास करें';

  @override
  String get captureWedgeBleExplanation =>
      'आपके Omi से ब्लूटूथ कनेक्शन रुक गया है, इसलिए ऑडियो ऐप तक नहीं पहुँच रहा है। Omi डिवाइस पर रिकॉर्डिंग जारी रखता है और कनेक्शन लौटते ही सिंक हो जाएगा। फिर से कोशिश करने पर कनेक्शन दोबारा जुड़ता है; अगर यह बार-बार विफल रहे, तो सेटिंग > डिवाइस में अपना डिवाइस जाँचें।';

  @override
  String get captureConnecting => 'कनेक्ट हो रहा है…';

  @override
  String get captureNoAudioDetail => 'पेंडेंट कनेक्ट है, लेकिन कोई ऑडियो आपके फ़ोन तक नहीं पहुँच रहा है';

  @override
  String get captureIngressNeedsReconnect => 'ऑडियो ऐप तक नहीं पहुँच रहा — अपना Omi फिर से कनेक्ट करें';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'ऐप अब Omi डिवाइस से ऑडियो नहीं ले पा रही है और कनेक्शन अपने आप बहाल नहीं हो सका। डिवाइस को डिस्कनेक्ट करके फिर से कनेक्ट करें — डिवाइस सेटिंग से, या उसे बंद करके चालू करके। डिवाइस पर सहेजा गया ऑडियो बाद में सिंक होगा।';

  @override
  String get captureStillRecording => 'अभी भी रिकॉर्ड हो रहा है';

  @override
  String get captureMicInUseElsewhere => 'माइक किसी और ऐप में इस्तेमाल हो रहा है';

  @override
  String get captureMicInterruptedDetail =>
      'किसी कॉल या दूसरे ऐप ने माइक्रोफ़ोन ले लिया है, इसलिए Omi अभी सुन नहीं पा रहा। माइक्रोफ़ोन खाली होते ही Omi अपने आप फिर शुरू हो जाएगा। इससे पहले रिकॉर्ड की गई हर चीज़ सुरक्षित है।';

  @override
  String get captureCustomSttUnreachableDetail =>
      'आपकी कस्टम स्पीच-टू-टेक्स्ट सेवा तक नहीं पहुँचा जा सकता। Omi ऑडियो को इसी फ़ोन पर रखता है और सेवा वापस आने पर भेज देगा। कुछ भी नहीं खोएगा।';

  @override
  String get captureStarting => 'शुरू हो रहा है…';

  @override
  String get capturePhoneStorageFull => 'फ़ोन स्टोरेज भर गया';

  @override
  String get captureStorageAlmostFull => 'स्टोरेज लगभग भर गया';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name और अन्य';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Omi के जवाब सुनें';

  @override
  String get deviceOnboardingVoiceReplySample => 'समझ गया। आपकी अगली मीटिंग बीस मिनट में शुरू होगी।';

  @override
  String get deviceOnboardingAllSetTitle => 'सब तैयार है';

  @override
  String get deviceOnboardingAllSetSubtitle => 'समीक्षा या बदलाव के लिए किसी पंक्ति पर टैप करें।';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'जब आप बटन से पूछते हैं, तो Omi उसका उत्तर ज़ोर से पढ़ सकता है।';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'अपना अंतिम उत्तर सुनें';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'आपका अंतिम उत्तर चलाया जा रहा है...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return '$device के माध्यम से';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'फ़ोन स्पीकर के माध्यम से';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'वर्तमान ऑडियो आउटपुट के माध्यम से';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'उत्तर स्क्रीन पर रहते हैं. कुछ भी नहीं बोला जाता.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'निजी. केवल AirPods, Bluetooth या वायर्ड हेडफ़ोन के माध्यम से बात करता है।';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'जब कोई हेडफ़ोन कनेक्ट न हो तो फ़ोन स्पीकर का उपयोग करता है।';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi चुप रहेगा. उत्तर अभी भी ऐप में दिखाई देते हैं.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device जुड़े। Omi यहां बोलेंगे.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'कोई हेडफ़ोन कनेक्ट नहीं है. जब तक आप कुछ कनेक्ट नहीं करते तब तक Omi चुप रहता है।';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return '$device के माध्यम से चलता है।';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'फ़ोन स्पीकर के माध्यम से ज़ोर से बजता है।';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'आप इसे $settings › $voiceResponse पर कभी भी बदल सकते हैं';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'इस दौरे को किसी भी समय $settings › $deviceSettings › $deviceTutorial पर दोबारा चलाएं';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'हेडफोन';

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
  String get usageMinutes => 'मिनट';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'कार्य';

  @override
  String get usageMonth => 'इस महीने';

  @override
  String get usageYear => 'इस साल';

  @override
  String get usageAll => 'अब तक';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'दिखावट';

  @override
  String get appearanceSystem => 'सिस्टम';

  @override
  String get appearanceLight => 'लाइट';

  @override
  String get appearanceDark => 'डार्क';

  @override
  String get chatDiscardRecording => 'रद्द करें';

  @override
  String get voiceQuestionNoSpeech => 'समझ नहीं आया — फिर से कोशिश करें';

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
  String get feedbackGiveFeedback => 'प्रतिक्रिया दें';

  @override
  String get feedbackAllGood => 'सब ठीक है';

  @override
  String get feedbackChatWithUs => 'और बताना है? हमसे चैट करें';

  @override
  String get feedbackReasonSummaryInaccurate => 'ग़लत';

  @override
  String get feedbackReasonSummaryIncomplete => 'अधूरा';

  @override
  String get feedbackReasonSummaryIrrelevant => 'अप्रासंगिक';

  @override
  String get feedbackReasonSummaryWrongContext => 'ग़लत संदर्भ';

  @override
  String get feedbackReasonSummaryOther => 'कुछ और';

  @override
  String get feedbackReasonRecordingMissingAudio => 'ऑडियो गायब';

  @override
  String get feedbackReasonRecordingPoorTranscription => 'ट्रांसक्रिप्शन खराब';

  @override
  String get feedbackReasonRecordingWrongSpeaker => 'ग़लत वक्ता';

  @override
  String get feedbackReasonRecordingDelayedOrStuck => 'देरी या अटकना';

  @override
  String get feedbackReasonRecordingFragmentedOrDuplicated => 'टुकड़ों में या डुप्लिकेट';

  @override
  String get feedbackReasonRecordingOther => 'कुछ और';

  @override
  String get searchPeople => 'लोगों को खोजें';

  @override
  String addQueryAsNewPerson(String query) {
    return '\"$query\" को नए व्यक्ति के रूप में जोड़ें';
  }

  @override
  String showAllPeople(int count) {
    return 'सभी $count लोग दिखाएँ';
  }

  @override
  String chatGreeting(String name) {
    return 'नमस्ते $name, कुछ भी पूछें';
  }

  @override
  String get activity => 'गतिविधि';

  @override
  String get places => 'स्थान';

  @override
  String get recaps => 'सारांश';

  @override
  String get recent => 'हाल के';

  @override
  String get searchPartialFailure => 'कुछ परिणाम लोड नहीं हो सके';

  @override
  String get peopleSearchPlaceholder => 'लोगों को खोजें';

  @override
  String get peopleNotHeardYet => 'अभी तक सुना नहीं गया';

  @override
  String get peopleRecent => 'हाल के';

  @override
  String get deletePeopleMessage =>
      'इससे उनके आवाज़ के नमूने हट जाएंगे और इसे पूर्ववत नहीं किया जा सकता। पिछली बातचीतों में उनकी बातें बिना नाम वाले वक्ता बन जाएंगी।';

  @override
  String get personTalkTime => 'बोलने का समय';

  @override
  String get personLastHeard => 'आखिरी बार सुना';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count लोगों को हटाएं?',
      one: '1 व्यक्ति को हटाएं?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'आवाज़ चाहिए';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count लोग',
      one: '1 व्यक्ति',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'कोई मेल खाता व्यक्ति नहीं';

  @override
  String get deselectAll => 'सभी अचयनित करें';

  @override
  String get voiceRecognitionSettings => 'आवाज़ पहचान';

  @override
  String get greetingMorning => 'सुप्रभात';

  @override
  String get greetingAfternoon => 'नमस्कार';

  @override
  String get greetingEvening => 'शुभ संध्या';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'आप क्या जानना चाहते हैं?';

  @override
  String get askSuggestDecide => 'आज मैंने क्या तय किया?';

  @override
  String get askSuggestOwe => 'मुझे अभी लोगों को क्या देना है?';

  @override
  String get askSuggestNotice => 'Omi ने क्या नोटिस किया?';

  @override
  String get pastChats => 'पिछली चैट';

  @override
  String get newChat => 'नई चैट';

  @override
  String get startFresh => 'नए सिरे से शुरू करें';

  @override
  String get noPastChats => 'Omi के साथ आपकी चैट यहाँ दिखेंगी।';

  @override
  String get deleteChatQuestion => 'यह चैट हटाएं?';

  @override
  String get deleteChatMessage => 'यह पिछली चैट से हमेशा के लिए हट जाएगी।';

  @override
  String get deleteChat => 'चैट हटाएं';

  @override
  String get appsAskWith => 'Omi से पूछें इनके साथ';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'आज $count बातचीत।',
      one: 'आज 1 बातचीत।',
      zero: 'आज कोई बातचीत नहीं।',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'स्क्रीन पर क्या था';

  @override
  String get meetingScreenshotFallbackCaption => 'इस मीटिंग का स्क्रीनशॉट';

  @override
  String get deleteMeetingScreenshotTitle => 'स्क्रीनशॉट हटाएं?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'यह इस मीटिंग के नोट से स्क्रीनशॉट हटा देगा। इसे पूर्ववत नहीं किया जा सकता।';

  @override
  String get conversationSummaryFailed => 'सारांश नहीं बन सका';

  @override
  String get reconnectionsRecent => 'पुनः कनेक्शन (पिछले 7 दिन)';

  @override
  String get failedConnections => 'विफल कनेक्शन';

  @override
  String get failedConnectionsRecent => 'विफल कनेक्शन (पिछले 7 दिन)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return 'पेयरिंग के बाद से $count';
  }

  @override
  String get peopleFilterLowConfidence => 'कम भरोसा';

  @override
  String get peopleFilterPinned => 'पिन किए गए';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count पिन किए गए',
      one: '1 पिन किया गया',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'पुष्ट';

  @override
  String get confidenceLikely => 'संभावित';

  @override
  String get confidenceUnverified => 'अपुष्ट';

  @override
  String confidenceMeterLabel(String level) {
    return 'भरोसा: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'आपने $count बार लेबल किया',
      one: 'आपने एक बार लेबल किया',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count सुझावों में चुना गया',
      one: '1 सुझाव में चुना गया',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'आपने $count स्वचालित लेबल की पुष्टि की',
      one: 'आपने 1 स्वचालित लेबल की पुष्टि की',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'अपने-आप लेबल हुआ, अभी पुष्ट नहीं';

  @override
  String get confidenceReasonNeverConfirmed => 'कभी पुष्टि नहीं हुई';

  @override
  String get confidenceReasonCorrected => 'आपने इसका मैच ठीक किया';

  @override
  String get confidenceReasonVoiceReady => 'आवाज़ सेव है';

  @override
  String get confidenceReasonNeedsVoice => 'अभी आवाज़ का नमूना नहीं';

  @override
  String get confidenceReasonNotHeard => 'अभी सुना नहीं गया';

  @override
  String get confidenceSheetTitle => 'भरोसा';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi $name की आवाज़ पहचानता है, और आपने इसकी पुष्टि की है।';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi आमतौर पर $name की आवाज़ पहचान लेता है, लेकिन आपने इसकी पुष्टि बस कुछ ही बार की है।';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'आपने $name को अभी तक लेबल या पुष्ट नहीं किया है, इसलिए Omi पक्का नहीं है कि वह उनकी आवाज़ पहचानता है।';
  }

  @override
  String get confidenceEvidenceHeader => 'आधार';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'आपने $count बातचीत में लेबल किया',
      one: 'आपने 1 बातचीत में लेबल किया',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count सुझावों पर हाँ',
      one: '1 सुझाव पर हाँ',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count सुझावों में चुना गया',
      one: '1 सुझाव में चुना गया',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'आपने $count स्वचालित लेबल की पुष्टि की',
      one: 'आपने 1 स्वचालित लेबल की पुष्टि की',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'आपने $count स्वचालित लेबल किसी और को सौंप दिए',
      one: 'आपने 1 स्वचालित लेबल किसी और को सौंप दिया',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'अपने-आप हुए $count लेबल, जिनकी अभी पुष्टि नहीं हुई',
      one: 'अपने-आप हुआ 1 लेबल, जिसकी अभी पुष्टि नहीं हुई',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'आवाज़ का नमूना तैयार';

  @override
  String get evidenceNoVoice => 'अभी आवाज़ का नमूना नहीं है';

  @override
  String get evidenceNotHeard => 'अभी किसी बातचीत में सुना नहीं गया';

  @override
  String get evidenceNothing => 'आपने इन्हें अभी तक लेबल या पुष्ट नहीं किया है';

  @override
  String get effectCountsALot => 'बहुत मदद करता है';

  @override
  String get effectCounts => 'मदद करता है';

  @override
  String get effectCountsALittle => 'थोड़ी मदद करता है';

  @override
  String get effectBarelyCounts => 'लगभग मदद नहीं करता';

  @override
  String get effectCountsAgainst => 'नुकसान करता है';

  @override
  String get effectNeeded => 'पुष्ट के लिए ज़रूरी';

  @override
  String get confidenceToReachConfirmed => 'पुष्ट होने के लिए';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi को $name की आवाज़ का नमूना भी चाहिए। \"आवाज़ें याद रखें\" चालू करके लेबल करें।';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name पुष्ट है। आपको और कुछ करने की ज़रूरत नहीं है।';
  }

  @override
  String get confidenceFootnote =>
      'आपके लेबल और पुष्टियाँ सबसे ज़्यादा मायने रखती हैं। स्वचालित लेबल तब तक कम मायने रखते हैं, जब तक आप उनकी पुष्टि न करें।';

  @override
  String get personWhyConfidence => 'क्यों?';

  @override
  String pinPersonTitle(String name) {
    return '$name को पिन करें';
  }

  @override
  String get pinAction => 'पिन करें';

  @override
  String get unpinAction => 'पिन हटाएं';

  @override
  String personPinnedToast(String name) {
    return '$name पिन हो गया';
  }

  @override
  String personUnpinnedToast(String name) {
    return '$name का पिन हट गया';
  }

  @override
  String whyConfidenceMenu(String level) {
    return '$level क्यों?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return '$name को हटाएं?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name पिन किया हुआ है। उनके आवाज़ के नमूने हटा दिए जाएंगे, Omi उन्हें पहचानना बंद कर देगा, और पुराने ट्रांसक्रिप्ट में वे बिना नाम वाले वक्ता के रूप में दिखेंगे। इसे पूर्ववत नहीं किया जा सकता।';
  }

  @override
  String deleteNamedPerson(String name) {
    return '$name को हटाएं';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count लोग जिनके बारे में Omi को पक्का नहीं पता',
      one: '1 व्यक्ति जिसके बारे में Omi को पक्का नहीं पता',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody =>
      'ज़्यादातर गलत सुने गए नाम हैं। उनकी समीक्षा करें और जो असली नहीं हैं उन्हें हटा दें।';

  @override
  String get reviewAction => 'समीक्षा करें';

  @override
  String get cleanUpTitle => 'सफ़ाई';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi को इन $count लोगों के बारे में पक्का नहीं पता। ज़्यादातर ट्रांसक्रिप्ट में गलत सुने गए नाम हैं। जिन्हें रखना चाहते हैं, उनका निशान हटाएं।',
      one: 'Omi को इस व्यक्ति के बारे में पक्का नहीं पता। रखने के लिए इनका निशान हटाएं।',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'पिन किए गए लोग सफ़ाई में कभी शामिल नहीं होते।';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count लोगों को हटाएं',
      one: '1 व्यक्ति को हटाएं',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count लोग हटाए गए',
      one: '1 व्यक्ति हटाया गया',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'सफ़ाई के लिए कुछ नहीं';

  @override
  String get cleanUpNothingMessage => 'Omi को अभी किसी के बारे में संदेह नहीं है।';

  @override
  String get selectAllSkipsPinned =>
      '\"सभी चुनें\" पिन किए गए लोगों को छोड़ देता है। उन्हें उनके पेज से एक-एक करके हटाएं।';

  @override
  String get pinnedNotSelectable => 'पिन किया हुआ, चुना नहीं जा सकता';

  @override
  String get ignoredVoicesTitle => 'अनदेखी की गई आवाज़ें';

  @override
  String get ignoredVoicesSubtitle => 'टीवी, पॉडकास्ट और दूसरी आवाज़ें जिन्हें आपने \"व्यक्ति नहीं\" चिह्नित किया';

  @override
  String get ignoredVoicesEmpty => 'कोई अनदेखी आवाज़ नहीं';

  @override
  String get restoreAction => 'वापस लाएं';

  @override
  String get voiceRestoredToast => 'Omi इस आवाज़ के बारे में फिर से पूछ सकता है';

  @override
  String get speakerTagPromptSomeoneElse => 'कोई और…';

  @override
  String get speakerTagPromptNotAPerson => 'व्यक्ति नहीं';

  @override
  String get speakerTagPromptNotSureAction => 'पक्का नहीं';

  @override
  String get speakerTagPromptThatsMeAction => 'यह मैं हूँ';

  @override
  String get speakerTagPromptClosestVoices => 'सबसे करीबी आवाज़ें';

  @override
  String get speakerTagPromptRecentPeople => 'हाल ही में जिनसे आपने बात की';

  @override
  String get voiceMatchClose => 'करीबी मैच';

  @override
  String get voiceMatchPossible => 'संभावित मैच';

  @override
  String get voiceMatchWeak => 'कमज़ोर मैच';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'आवाज़ मैच: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'आपका जवाब Omi को अगली बार यह आवाज़ पहचानने में मदद करता है।';

  @override
  String get speakerTagPromptHintOwner => 'आपका जवाब केवल चलाए गए अंश को लेबल करता है।';

  @override
  String speakerTagPromptSavedAs(String name) {
    return '$name के रूप में सहेजा गया';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'आपके रूप में सहेजा गया';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi इस आवाज़ के बारे में फिर नहीं पूछेगा';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return '$name के रूप में लेबल किया गया';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'आपके रूप में लेबल किया गया';

  @override
  String get speakerTagPromptNotAPersonToast => '\"व्यक्ति नहीं\" के रूप में चिह्नित किया गया';

  @override
  String get speakerTagPromptRejectedToast => 'लेबल हटाया गया';

  @override
  String get whoIsItTitle => 'यह कौन है?';

  @override
  String get newPersonEllipsis => 'नया व्यक्ति…';

  @override
  String addNamedPersonAction(String name) {
    return '“$name” जोड़ें';
  }

  @override
  String get everyoneHeader => 'सभी';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'इस वक्ता की हर पंक्ति पर लागू होता है';

  @override
  String get collapseAction => 'समेटें';

  @override
  String get speakerTagPromptNotMeAction => 'मैं नहीं हूँ';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'उन्हें $count और बातचीत में लेबल करें।',
      one: 'उन्हें 1 और बातचीत में लेबल करें।',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'शॉर्टकट → Siri में Omi चालू करें। “$askPhrase” या “$questionPhrase” कहकर अपना प्रश्न पूछें।';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' आप “$searchPhrase for what I did today” भी कह सकते हैं।';
  }

  @override
  String get updateOmi => 'Omi अपडेट करें';

  @override
  String updateVersionReady(String version) {
    return 'संस्करण $version तैयार है';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version तैयार है';
  }

  @override
  String get updateAvailableTitle => 'अपडेट उपलब्ध है';

  @override
  String get updateAvailableMessage => 'Omi का नया संस्करण तैयार है, सुधारों और बेहतरियों के साथ।';

  @override
  String get updateRequiredTitle => 'अपडेट ज़रूरी है';

  @override
  String get updateRequiredMessage =>
      'Omi का यह संस्करण अब समर्थित नहीं है। रिकॉर्डिंग और सिंक जारी रखने के लिए अपडेट करें।';

  @override
  String get exportingAllData =>
      'आपका डेटा निर्यात किया जा रहा है… Omi को खुला रखें; बड़े खातों में कई मिनट लग सकते हैं।';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count वक्ता',
      one: '1 वक्ता',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'सिंक की गई कॉपियाँ स्वतः हटाएँ';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'सिंक की गई कॉपियाँ $days दिनों बाद हटा दी जाती हैं';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'सिंक के $days दिन बाद लोकल कॉपियाँ हटा देता है। क्लाउड कॉपियाँ रखी जाती हैं।';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count लाइनों पर लेबल लगाया',
      one: '1 लाइन पर लेबल लगाया',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'आवाज़ सीख ली गई',
        'pending': 'आवाज़ सीखी जा रही है…',
        'disabled': 'आवाज़ सेव करना बंद है',
        'other': 'आवाज़ अभी सीखी नहीं गई',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi अगली बार $name को पहचान लेगा।',
        'pending': 'इसमें कुछ सेकंड लगते हैं।',
        'disabled': 'Omi $name को पहचान सके, इसके लिए सेटिंग्स में आवाज़ें सेव करना चालू करें।',
        'other': 'Omi को $name की और साफ़ आवाज़ चाहिए और वह कोशिश करता रहेगा।',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count पिछली बातचीतों में मिली',
      one: '1 पिछली बातचीत में मिली',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'संभावित',
        'soundsLike': '$name जैसी लग रही है',
        'notPerson': '$name नहीं',
        'alsoTitle': 'क्या यह भी $name है?',
        'alsoBody': 'Omi को यही आवाज़ पिछली बातचीतों में मिली।',
        'confirmed': 'आपने इस लेबल की पुष्टि की',
        'other': 'समीक्षा करें',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return 'इस आवाज़ का $duration';
  }

  @override
  String get findDeviceNoneTitle => 'हमें आपका Omi नहीं मिला';

  @override
  String get findDeviceNoneMessage => 'इसे चालू करें और अपने फ़ोन के पास रखें।';

  @override
  String get startupFailedDetails => 'विवरण';

  @override
  String get couldNotLoadApiKeys => 'API कुंजियाँ लोड नहीं हो सकीं।';

  @override
  String get speakerTagPromptNoAction => 'नहीं…';

  @override
  String get diagnosticsRightNow => 'अभी';

  @override
  String get diagnosticsLast7Days => 'पिछले 7 दिन';

  @override
  String get diagnosticsConnectedFor => 'कनेक्टेड समय';

  @override
  String get diagnosticsVerdictReconnects => 'अपने आप फिर से जुड़ जाता है';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'छोटी रुकावटें, हर बार लगभग $duration में वापस';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'इस सप्ताह कोई रुकावट नहीं';

  @override
  String get diagnosticsVerdictTrouble => 'कनेक्ट होने में समस्या';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'पिछले 24 घंटों में विफल कनेक्शन: $count';
  }

  @override
  String get diagnosticsDrops => 'रुकावटें';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'लगभग $count प्रति घंटा';
  }

  @override
  String get diagnosticsLongestGap => 'सबसे लंबा अंतराल';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'पेयरिंग के बाद से: $drops पुनः कनेक्शन, $failed असफल कनेक्शन।';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'पिछले $duration';
  }

  @override
  String get chatReplyOffline => 'कनेक्ट नहीं हो सका। अपना कनेक्शन जांचें और फिर से प्रयास करें।';

  @override
  String get chatReplyServerError => 'हमारी ओर से कुछ गड़बड़ हुई। कृपया फिर से प्रयास करें।';

  @override
  String get chatReplyTimeout => 'जवाब देने में बहुत समय लगा। कृपया फिर से प्रयास करें।';

  @override
  String get chatReplyNotSignedIn => 'आपने साइन इन नहीं किया है। साइन इन करें और फिर से प्रयास करें।';

  @override
  String get chatAppsLoadFailed => 'चैट ऐप लोड नहीं हो सके। कृपया फिर से प्रयास करें।';

  @override
  String get assistantVoiceSettingsTitle => 'आवाज़';

  @override
  String get assistantVoice => 'असिस्टेंट की आवाज़';

  @override
  String get voiceSharedAcrossDevices => 'आपकी चुनी हुई आवाज़ मोबाइल और डेस्कटॉप दोनों में साझा होती है।';

  @override
  String get readChatRepliesAloud => 'चैट के जवाब ज़ोर से पढ़ें';

  @override
  String get readChatRepliesAloudDescription => 'केवल तभी बोलता है जब वॉइस रिस्पॉन्स इसकी अनुमति दे।';

  @override
  String get voicePreviewSample => 'हाय, मैं Omi हूँ। यह मेरी आवाज़ है।';

  @override
  String get peopleStatsIncomplete => 'गिनती अधूरी हो सकती है।';

  @override
  String get previousDay => 'पिछला दिन';

  @override
  String get nextDay => 'अगला दिन';

  @override
  String noTasksOnDate(Object date) {
    return '$date को कोई कार्य नहीं';
  }

  @override
  String get reprocessingConversationProgress => 'बातचीत फिर से प्रोसेस हो रही है…';

  @override
  String get conversationReprocessed => 'बातचीत अपडेट हो गई';

  @override
  String get loadingTranscript => 'ट्रांसक्रिप्ट लोड हो रहा है…';

  @override
  String get transcriptLoadFailed => 'ट्रांसक्रिप्ट लोड नहीं हो सका।';

  @override
  String get processingConversationProgress => 'बातचीत प्रोसेस हो रही है…';

  @override
  String get conversationProcessingFailedMessage => 'इस बातचीत को प्रोसेस नहीं किया जा सका।';

  @override
  String get waitForReprocessing => 'दोबारा प्रोसेसिंग पूरी होने तक प्रतीक्षा करें।';

  @override
  String get unnamedSpeakerLabel => 'स्पीकर';

  @override
  String get unresolvedSpeakersNotice => 'इस बातचीत की रिकॉर्डिंग्स में वक्ता के लेबल एक-दूसरे से मेल नहीं खा सकते।';

  @override
  String get unresolvedSpeakersTitle => 'स्पीकर लेबल के बारे में';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi रिकॉर्डिंग में अन्य आवाज़ों को अलग नहीं कर सका। कौन बोल रहा है, यह नाम देने के लिए किसी स्पीकर लेबल पर टैप करें।';

  @override
  String get nameSpeakerTitle => 'वक्ता का नाम दें';

  @override
  String get playbackPreparingAudio => 'ऑडियो तैयार हो रहा है…';

  @override
  String get playbackBackToCurrent => 'वर्तमान पर वापस जाएँ';

  @override
  String get playbackAudioUnavailable => 'ऑडियो उपलब्ध नहीं है';

  @override
  String get playbackAudioLoadFailed => 'ऑडियो लोड नहीं हो सका';

  @override
  String get playbackAudioNetworkFailed => 'कनेक्शन जाँचें';

  @override
  String get dismiss => 'हटाएँ';

  @override
  String get showOnLockScreen => 'लॉक स्क्रीन पर दिखाएँ';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'यह खाता हटाया जा रहा है। किसी दूसरे खाते से साइन इन करें, या कुछ मिनट रुककर फिर से कोशिश करें।';

  @override
  String get onboardingSetupTitle => 'आपका Omi सेट हो रहा है';

  @override
  String get onboardingSetupSubtitle => 'Omi को पर्सनलाइज़ होने के लिए थोड़ा समय दें';

  @override
  String get onboardingSetupStepWorkspace => 'आपका वर्कस्पेस तैयार हो रहा है';

  @override
  String get onboardingSetupStepLanguage => 'आपकी भाषा के लिए ट्रांसक्रिप्शन ट्यून हो रहा है';

  @override
  String get onboardingSetupStepMemory => 'आपकी मेमोरी सेट हो रही है';

  @override
  String get onboardingSetupStepDevices => 'आपके डिवाइस कनेक्ट हो रहे हैं';

  @override
  String get onboardingSetupStepPersonalize => 'आपका अनुभव पर्सनलाइज़ हो रहा है';

  @override
  String get onboardingRatingPromptTitle => 'क्या आपको Omi पसंद आ रहा है?';

  @override
  String get onboardingRatingPromptYes => 'हाँ';

  @override
  String get onboardingRatingPromptNo => 'नहीं';

  @override
  String get partialRecording => 'आंशिक रिकॉर्डिंग';

  @override
  String get importTranscriptFiles => 'ट्रांसक्रिप्ट फ़ाइलें';

  @override
  String get importTranscriptFilesDescription => 'SRT, VTT या TXT ट्रांसक्रिप्ट, या उनकी ZIP फ़ाइल चुनें';

  @override
  String get importTooManyAttempts => 'अभी बहुत अधिक आयात हो रहे हैं। बाद में फिर से प्रयास करें।';

  @override
  String get importFileTooLarge => 'यह फ़ाइल आयात करने के लिए बहुत बड़ी है।';

  @override
  String get importUnsupportedFileType => 'इस प्रकार की फ़ाइल आयात नहीं की जा सकती।';

  @override
  String get reviewTitle => 'समीक्षा';

  @override
  String get reviewEntryTitle => 'आपके लिए सवाल';

  @override
  String reviewRemaining(int count) {
    return '$count बाकी';
  }

  @override
  String get reviewQuestionSpeaker => 'यह किसने कहा?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'क्या यह “$name” वही व्यक्ति है?';
  }

  @override
  String get reviewSpellingContext => 'बातचीत का संदर्भ';

  @override
  String get reviewQuestionSpelling => 'यह कैसे लिखा जाता है?';

  @override
  String get reviewPlayClip => 'क्लिप चलाएँ';

  @override
  String get reviewStopClip => 'क्लिप रोकें';

  @override
  String get reviewOpenDetailsHint => 'विवरण खोलता है';

  @override
  String get reviewAnswerMe => 'मैं';

  @override
  String get reviewAnswerOther => 'अन्य';

  @override
  String get reviewAddTask => 'टास्क जोड़ें';

  @override
  String get reviewAnswerFailed => 'आपका जवाब सहेजा नहीं जा सका। फिर कोशिश करें।';

  @override
  String reviewAnswersConversations(int count) {
    return 'यह जवाब $count बातचीत को लेबल करता है';
  }

  @override
  String get reviewUnknownSpeaker => 'अज्ञात वक्ता';

  @override
  String get reviewNewPersonName => 'उनका नाम';

  @override
  String get reviewSomeoneElse => 'कोई और…';

  @override
  String get reviewConfirm => 'पुष्टि करें';

  @override
  String reviewConfirmPerson(String name) {
    return '$name की पुष्टि करें';
  }

  @override
  String get reviewNotSure => 'पक्का नहीं';

  @override
  String get reviewOpenConversation => 'बातचीत';

  @override
  String get reviewTaskField => 'टास्क';

  @override
  String get reviewDue => 'नियत तारीख';

  @override
  String get reviewNoDate => 'कोई नहीं';

  @override
  String get reviewProject => 'प्रोजेक्ट';

  @override
  String get reviewReasonAlreadyDone => 'पहले ही हो चुका';

  @override
  String get reviewReasonNotMine => 'मेरा नहीं';

  @override
  String get reviewReasonNotUseful => 'काम का नहीं';

  @override
  String get reviewYesMerge => 'हाँ, मर्ज करें';

  @override
  String reviewConversationCount(int count) {
    return 'बातचीत: $count';
  }

  @override
  String get reviewSpellingCustom => 'खुद लिखें';

  @override
  String get reviewLoadFailed => 'आपके सवाल लोड नहीं हो सके।';

  @override
  String get reviewCaughtUpTitle => 'जवाब देने के लिए कुछ नहीं';

  @override
  String get reviewCaughtUpBody => 'Omi यहाँ तभी पूछेगा जब उसे आपकी ज़रूरत होगी।';

  @override
  String get reviewRecentChanges => 'हाल के बदलाव';

  @override
  String get reviewChangeAfter => 'बाद में';

  @override
  String get reviewChangeBefore => 'पहले';

  @override
  String get reviewChangeRemoved => 'सक्रिय सूची से हटाया गया';

  @override
  String get reviewChangesIntro => 'पिछले 30 दिनों में Omi ने खुद क्या बदला। जो गलत लगे उसे पूर्ववत करें।';

  @override
  String get reviewChangeUndone => 'पूर्ववत किया गया। Omi इसे खुद दोबारा नहीं करेगा।';

  @override
  String get reviewChangeFailed => 'यह बदलाव अपडेट नहीं हो सका। फिर कोशिश करें।';

  @override
  String get reviewChangesLoadFailed => 'हाल के बदलाव लोड नहीं हो सके।';

  @override
  String get reviewNoChangesTitle => 'अभी कोई बदलाव नहीं';

  @override
  String get reviewNoChangesBody => 'जब Omi आपके नोट्स व्यवस्थित करेगा, बदलाव यहाँ दिखेंगे।';

  @override
  String get reviewChangesSectionTerms => 'नाम और शब्द';

  @override
  String get reviewChangesSectionTitles => 'शीर्षक और सारांश';

  @override
  String get reviewChangesSectionOther => 'अन्य बदलाव';

  @override
  String get reviewChangeUndoAll => 'सभी पूर्ववत करें';

  @override
  String get reviewChangeViewConversation => 'बातचीत देखें';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'पूर्ववत नहीं हो सके: $failed/$total। फिर से कोशिश करें।';
  }

  @override
  String get reviewShowMore => 'और दिखाएँ';

  @override
  String get entityKeptCurrent => 'Omi द्वारा अद्यतन रखा गया';

  @override
  String get entityNotRight => 'सही नहीं है?';

  @override
  String get entityCorrectionTitle => 'क्या सही नहीं है?';

  @override
  String get entityCorrectionHint => 'Omi को बताएँ क्या ठीक करना है';

  @override
  String get entityCorrectionSaved => 'धन्यवाद। Omi इसे ठीक करेगा।';

  @override
  String get entityCorrectionFailed => 'आपका सुधार भेजा नहीं जा सका। फिर कोशिश करें।';

  @override
  String get entityLoadFailed => 'यह पेज लोड नहीं हो सका।';

  @override
  String get entityProject => 'प्रोजेक्ट';

  @override
  String get entityProjects => 'प्रोजेक्ट';

  @override
  String get entityDecisions => 'फ़ैसले';

  @override
  String get entityOpenTasks => 'खुले टास्क';

  @override
  String get entityOpenThreads => 'खुले मुद्दे';

  @override
  String entityWaitingOn(String name) {
    return '$name का इंतज़ार';
  }

  @override
  String entityDue(String date) {
    return 'नियत तारीख $date';
  }

  @override
  String get entityWhatOmiKnows => 'Omi क्या जानता है';

  @override
  String get entityRecentConversations => 'हाल की बातचीत';

  @override
  String get tasksNoProject => 'कोई प्रोजेक्ट नहीं';

  @override
  String get tasksGroupByProject => 'प्रोजेक्ट के अनुसार समूहित करें';

  @override
  String get tasksGroupByDate => 'तारीख़ के अनुसार समूहित करें';

  @override
  String get dreamReportTitle => 'Dream रिपोर्ट';

  @override
  String get dreamReportLiveBanner =>
      'Dream ये बदलाव खुद लागू करता है। किसी भी बदलाव को हाल के बदलाव में पूर्ववत करें।';

  @override
  String get dreamReportRunNow => 'अभी चलाएँ';

  @override
  String get dreamReportRunLimit => 'आज कोई मैन्युअल रन नहीं बचा';

  @override
  String get dreamReportRunInProgress => 'एक पास पहले से चल रहा है। एक मिनट बाद फिर कोशिश करें।';

  @override
  String get dreamReportRunFailed => 'Dream नहीं चल सका। फिर कोशिश करें।';

  @override
  String get dreamReportIdle => 'देखने के लिए अभी कुछ नया नहीं है।';

  @override
  String get dreamReportLoadFailed => 'Dream रिपोर्ट लोड नहीं हो सकी।';

  @override
  String get dreamReportEmptyTitle => 'अभी कोई पास नहीं';

  @override
  String get dreamReportEmptyBody =>
      'जैसे ही नई गतिविधि जमा होती है, Dream बैकग्राउंड में एक पास चलाता है, या जब भी आप \"अभी चलाएँ\" टैप करते हैं।';

  @override
  String get dreamReportScheduled => 'शेड्यूल किया गया';

  @override
  String get dreamReportManual => 'मैन्युअल';

  @override
  String dreamReportFailed(String error) {
    return 'विफल ($error)';
  }

  @override
  String get dreamReportTimedOut => 'समय सीमा पर रुका';

  @override
  String get dreamReportNothingFound => 'ठीक करने के लिए कुछ नहीं';

  @override
  String get dreamReportWouldFix => 'ठीक करता';

  @override
  String get dreamReportFixed => 'ठीक किया गया';

  @override
  String get dreamReportWouldAsk => 'आपसे पूछता';

  @override
  String get dreamReportWouldSuggestTasks => 'कार्य सुझाता';

  @override
  String get dreamReportLearnedWords => 'सीखे गए शब्द';

  @override
  String get dreamReportDeletedItem => 'हटाया गया आइटम';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'आज $count मैन्युअल रन बचे हैं',
      one: 'आज 1 मैन्युअल रन बचा है',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes सुधार',
      one: '1 सुधार',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks सुझाव',
      one: '1 सुझाव',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'इस अंश के लिए जवाब सहेजा गया।';

  @override
  String get pinPersonDescription => 'पिन किए गए लोग आपकी «लोग» सूची में सबसे ऊपर रहते हैं और «सफ़ाई» से नहीं हटते।';

  @override
  String get chatAppsProblemFailed => 'कुछ गड़बड़ हो गई। फिर से कोशिश करें।';

  @override
  String chatAppsIsConnected(String app) {
    return '$app कनेक्ट हो गया है';
  }

  @override
  String get chatAppsRefreshFailed => 'रीफ़्रेश नहीं हो सका। पिछली बार की जानकारी दिखाई जा रही है।';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'रीड-ओनली। $app में Omi को जवाब दें।';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'धन्यवाद। WhatsApp तैयार होते ही यहाँ दिखेगा।';

  @override
  String get chatAppsUseTelegramForNow => 'अभी के लिए Telegram इस्तेमाल करें';

  @override
  String chatAppsCouldNotOpen(String app) {
    return '$app नहीं खुल सका। देखें कि वह इंस्टॉल है और फिर से कोशिश करें।';
  }

  @override
  String get chatAppsTryPromise => 'मैंने कल सैम से क्या वादा किया था?';

  @override
  String get chatAppsDoesSave => 'मेमोरी सेव करता है और आपके टास्क मैनेज करता है';

  @override
  String get chatAppsOnTheList => 'सूची में हैं';

  @override
  String get chatAppsNoChatsTitle => 'अभी तक कोई चैट नहीं';

  @override
  String chatAppsInChannel(String app) {
    return '$app में';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi एक निजी लिंक के साथ Telegram खोलेगा, जो सिर्फ़ आपके लिए है।';

  @override
  String get chatAppsOpenMessages => 'संदेश खोलें';

  @override
  String chatAppsDisconnectTitle(String app) {
    return '$app डिसकनेक्ट करें?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'सेहत, पैसे और जो कुछ भी आपने निजी चिह्नित किया है, वह चैट ऐप्स से बाहर रहता है।';

  @override
  String get chatAppsConnectIMessageMessage =>
      'जिस नंबर का इस्तेमाल करना चाहते हैं, उससे Omi को एक मैसेज भेजें। उसमें मौजूद कोड उस नंबर को आपके खाते से जोड़ देता है।';

  @override
  String get chatAppsWhatsAppMessage => 'हम Omi को WhatsApp पर लाने पर काम कर रहे हैं। तैयार होते ही यह यहाँ दिखेगा।';

  @override
  String chatAppsNoChatsMessage(String app) {
    return '$app में Omi के साथ आपकी चैट यहाँ दिखती हैं।';
  }

  @override
  String get chatAppsViewChats => 'चैट देखें';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi $app में जवाब देना बंद कर देगा और उसके लिए रखी चैट हिस्ट्री डिलीट कर देगा। $app में पहले से मौजूद मैसेज वहीं रहेंगे।';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'ये चैट यहाँ रीड-ओनली हैं। $app में जवाब दें।';
  }

  @override
  String get chatAppsAddToContacts => 'Omi को संपर्कों में जोड़ें';

  @override
  String get chatAppsProPerkContext => 'Omi हर ऐप में संदर्भ याद रखता है';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram और iMessage आज ही काम करते हैं, उन्हीं मेमोरी और टास्क के साथ।';

  @override
  String get chatAppsComingLater => 'बाद में आएगा';

  @override
  String get chatAppsProblemRateLimited => 'बहुत ज़्यादा कोशिशें हो गईं। एक मिनट रुकें और फिर से कोशिश करें।';

  @override
  String get chatAppsMessage => 'संदेश';

  @override
  String chatAppsOpenApp(String app) {
    return '$app खोलें';
  }

  @override
  String get chatAppsTelegramSubtitle => 'सिर्फ़ दो टैप में सेटअप';

  @override
  String get chatAppsLoadFailedTitle => 'चैट ऐप्स लोड नहीं हो सके';

  @override
  String get chatAppsInsights => 'Omi की अंतर्दृष्टि';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'बंद: आप इन्हें सिर्फ़ $app में देखते हैं।';
  }

  @override
  String get chatAppsProPerkText => 'Telegram और iMessage से Omi को मैसेज करें';

  @override
  String get chatAppsVoiceNotesSubtitle => 'वॉइस नोट भेजें और Omi उसका जवाब देगा।';

  @override
  String get chatAppsPartOfPro => 'चैट ऐप्स Omi Pro का हिस्सा हैं';

  @override
  String get chatAppsMessagesApp => 'संदेश';

  @override
  String get chatAppsTelegramOtherDevice => 'किसी दूसरे डिवाइस पर Telegram है?';

  @override
  String get chatAppsHeroMessage =>
      'Telegram या iMessage से अपने दिन के बारे में पूछें, मेमोरी सेव करें और टास्क मैनेज करें। आपकी चैट उसी ऐप में रहती हैं जिसे आप इस्तेमाल करते हैं, और Omi हर जगह याद रखता है कि आपने क्या बात की थी।';

  @override
  String get chatAppsTryRemind => 'रविवार को मम्मी को कॉल करने की याद दिलाओ';

  @override
  String get chatAppsChannelsTitle => 'चैट ऐप्स';

  @override
  String get chatAppsDoesAnswer => 'आपकी बातचीत और मेमोरी के बारे में सवालों के जवाब देता है';

  @override
  String chatAppsChannelChats(String app) {
    return '$app चैट';
  }

  @override
  String get chatAppsIncludedWithPro => 'OMI PRO के साथ शामिल';

  @override
  String get chatAppsLink => 'लिंक';

  @override
  String get chatAppsNeverMessagesOthers => 'आपकी ओर से कभी दूसरे लोगों को मैसेज नहीं करता';

  @override
  String get chatAppsNotConnectedTitle => 'कनेक्टेड नहीं';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Omi के साथ आपकी चैट Telegram पर भी सेव होती हैं। Omi सिर्फ़ आपको जवाब देता है, दूसरों को कभी नहीं, और आप कभी भी डिसकनेक्ट कर सकते हैं।';

  @override
  String get chatAppsProblemOffline => 'आप ऑफ़लाइन हैं। अपना कनेक्शन जाँचें और फिर से कोशिश करें।';

  @override
  String get chatAppsIMessageSubtitle => 'अपने फ़ोन नंबर से Omi को मैसेज करें';

  @override
  String get chatAppsPrivateMemories => 'निजी मेमोरी ऐप में ही रखें';

  @override
  String get chatAppsConnectTelegramTitle => 'Telegram कनेक्ट करें';

  @override
  String get chatAppsInsightsSubtitle => 'Omi को यहाँ आपको रीकैप या अंतर्दृष्टि भेजने दें।';

  @override
  String get chatAppsTelegramWaiting => 'आपके Telegram में शुरू करें पर टैप करने का इंतज़ार है…';

  @override
  String get chatAppsEntrySubtitle => 'हर दिन इस्तेमाल होने वाले ऐप्स से Omi से बात करें।';

  @override
  String chatAppsConnectedAs(String handle) {
    return '$handle के रूप में कनेक्टेड';
  }

  @override
  String get chatAppsProPerkSave => 'चैट से ही मेमोरी सेव करें और टास्क मैनेज करें';

  @override
  String get chatAppsConnectIMessageTitle => 'कनेक्ट करने के लिए Omi को टेक्स्ट करें';

  @override
  String get chatAppsWaitingMessage => 'संदेश ऐप में मैसेज भेजें। Omi को मिलते ही यह स्क्रीन अपडेट हो जाएगी।';

  @override
  String get chatAppsShowInApp => 'ये चैट Omi ऐप में दिखाएँ';

  @override
  String get chatAppsCodeExpiredMessage => 'नया कोड लें और उसे संदेश ऐप से भेजें।';

  @override
  String get chatAppsNoMessages => 'कोई मैसेज नहीं';

  @override
  String get chatAppsHeroTitle => 'जहाँ आप पहले से चैट करते हैं, वहीं Omi से चैट करें';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage और भी बहुत कुछ';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'कोड $time में एक्सपायर होगा';
  }

  @override
  String get chatAppsNotConnectedMessage => 'यह चैट ऐप डिसकनेक्ट कर दिया गया था।';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi सिर्फ़ आपको जवाब देता है। वह कभी पहले टेक्स्ट नहीं करता।';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'डिसकनेक्ट करने से वह हिस्ट्री डिलीट हो जाती है जो Omi $app के लिए रखता है।';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return '$app में कभी भी Omi को मैसेज करें।';
  }

  @override
  String get chatAppsTryAsking => 'पूछकर देखें';

  @override
  String get chatAppsTelegramStepReturn => 'यहाँ वापस आएँ। हम पुष्टि करेंगे कि यह काम कर गया।';

  @override
  String get chatAppsDoesFiles => 'फ़ाइलें, फ़ोटो और वॉइस नोट भेजता और पाता है';

  @override
  String get chatAppsTryWeek => 'मेरे हफ़्ते का तीन लाइनों में सारांश दो';

  @override
  String chatAppsChannelFooter(String app) {
    return 'आपकी $app चैट $app में ही रहती हैं। Omi फिर भी जानता है कि आपने उस ऐप और अपने दूसरे चैट ऐप्स में क्या बात की।';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp जल्द आ रहा है';

  @override
  String get chatAppsCodeExpiredTitle => 'यह कोड एक्सपायर हो गया';

  @override
  String get chatAppsProblemUnavailable => 'चैट ऐप्स अभी आपके खाते के लिए उपलब्ध नहीं हैं।';

  @override
  String get chatAppsWhatOmiDoes => 'चैट ऐप्स में Omi क्या करता है';

  @override
  String get chatAppsVoiceNotes => 'वॉइस नोट';

  @override
  String get chatAppsNotAvailableYet => 'अभी उपलब्ध नहीं है';

  @override
  String get chatAppsOpenMessagesAgain => 'संदेश फिर से खोलें';

  @override
  String chatAppsConnectedOn(String date) {
    return '$date को कनेक्ट किया';
  }

  @override
  String get chatAppsWaitingTitle => 'आपके टेक्स्ट का इंतज़ार है';

  @override
  String get chatAppsEntryTitle => 'Omi से चैट करें';

  @override
  String get chatAppsTelegramStepOpen => 'नीचे Telegram खोलें पर टैप करें';

  @override
  String get chatAppsShowInAppOn => 'चालू: ये Omi ऐप में रीड-ओनली चैट के रूप में दिखती हैं।';

  @override
  String chatAppsDisconnectChannel(String app) {
    return '$app डिसकनेक्ट करें';
  }

  @override
  String get chatAppsTelegramStepStart => 'Omi के साथ अपनी चैट में शुरू करें पर टैप करें';

  @override
  String get chatAppsLocked => 'Omi Pro ज़रूरी है';

  @override
  String chatAppsIMessageBody(String code) {
    return 'हाय Omi, लिंक कोड $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return '$app में चैट';
  }

  @override
  String get chatAppsContactsApp => 'संपर्क';

  @override
  String get chatAppsCodeNote => 'कोड सिर्फ़ एक बार काम करता है और 10 मिनट में एक्सपायर हो जाता है।';

  @override
  String get chatAppsMoreComing => 'और ऐप्स जल्द आ रहे हैं।';

  @override
  String get chatAppsInTheMeantime => 'तब तक';

  @override
  String get chatAppsGetNewCode => 'नया कोड पाएँ';

  @override
  String get chatAppsNotifyMe => 'मुझे सूचित करें';

  @override
  String get chatAppsPrefilled => 'पहले से भरा हुआ';

  @override
  String chatAppsTextThisTo(String address) {
    return 'नहीं खुला? यह $address पर टेक्स्ट करें';
  }

  @override
  String get chatAppsLinkExpired => 'वह लिंक एक्सपायर हो गया। नया लिंक पाने के लिए Telegram खोलें पर टैप करें।';

  @override
  String chatAppsIMessageTo(String address) {
    return 'प्रति: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return '“$task” को पूरा हुआ चिह्नित करें?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'कार्य “$task” हटाएँ?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'क्या “$name” और “$other” एक ही व्यक्ति हैं?';
  }

  @override
  String get reviewProposalMergeMemories => 'दो डुप्लिकेट यादें मिलाएँ?';

  @override
  String get reviewProposalMemory => 'यह याद अपडेट करें?';

  @override
  String reviewProposalEntitySummary(String name) {
    return '“$name” का सारांश अपडेट करें?';
  }

  @override
  String get reviewProposalGeneric => 'यह सुझाया गया सुधार लागू करें?';

  @override
  String get reviewProposalApply => 'लागू करें';

  @override
  String get reviewProposalSuggested => 'सुझाया गया';

  @override
  String get reviewQuestionOutOfDate => 'यह सवाल पुराना हो गया है, इसलिए कुछ नहीं बदला।';

  @override
  String get reviewProposalConflict => 'Dream के सुझाव के बाद यह बदल गया, इसलिए कुछ भी लागू नहीं किया गया।';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count आइटम',
      one: '1 आइटम',
      zero: 'कोई आइटम नहीं',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'सुझाया गया';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'सभी योजनाएं देखें';

  @override
  String get paywallComparePlans => 'प्लान देखें';

  @override
  String get paywallYourPlan => 'आपकी योजना';

  @override
  String get paywallNotNow => 'अभी नहीं';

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
  String get firstCaptureOmi => 'मेरे पास Omi है';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'अपने Omi को कनेक्ट करें';

  @override
  String get firstCaptureConnectDescription =>
      'अपने Omi को पेयर करें और यह पूरे दिन आपकी बातचीत को हैंड्स-फ्री कैप्चर करता है।';

  @override
  String get firstCaptureConnect => 'मेरे Omi को कनेक्ट करें';

  @override
  String get firstCaptureNoDevice => 'मेरे पास अभी तक Omi नहीं है';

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
      'जांचें कि आपका Omi चार्ज है और उसकी लाइट लाल है। उसे अपने फ़ोन के पास रखें और फिर से प्रयास करें।';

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
  String get paywallOutlineHeadline => 'अब एक भी शब्द न छूटे।';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/वर्ष',
        'other': '/माह',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/वर्ष',
        'other': '/माह',
      },
    );
    return '$days दिन मुफ़्त, फिर $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Omi के साथ अपने फ़ोन कॉल रिकॉर्ड करें';

  @override
  String get paywallTrialHeadline => 'आपका मुफ़्त ट्रायल ऐसे काम करता है।';

  @override
  String get paywallTrialSlideSummariesTitle => 'असीमित सारांश, Pro पर हमेशा खुले';

  @override
  String get paywallTrialSlideSummariesBody =>
      'हर बातचीत अगले कदमों के साथ एक साफ़ सारांश बन जाती है, ताकि कुछ भी छूटे नहीं।';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'सर्वोत्तम ट्रांसक्रिप्शन';

  @override
  String get paywallTrialChipDetails => 'अधिक विवरण कैप्चर करता है';

  @override
  String get paywallTrialChipSpeakers => 'वक्ताओं को अलग-अलग पहचानता है';

  @override
  String get paywallTrialChipNoise => 'शोरगुल वाले कमरों में भी काम करता है';

  @override
  String get paywallTrialChipAccents => 'उच्चारणों को संभालता है';

  @override
  String get paywallTrialChipJargon => 'आपकी शब्दावली और नामों को जानता है';

  @override
  String get paywallTrialSlideSpeakersTitle => 'वक्ताओं के नाम, स्वचालित रूप से पहचाने गए';

  @override
  String get paywallTrialSlideAskTitle => 'हर महीने 1,000 सवाल, हर बातचीत के बारे में';

  @override
  String get paywallTrialBubbleFollowUp => 'इस मीटिंग से एक फॉलो-अप ईमेल ड्राफ्ट करें।';

  @override
  String get paywallTrialBubbleConflicts => 'क्या जॉन ने मंगलवार को जो कहा था, उससे कोई विरोधाभास है?';

  @override
  String get paywallTrialBubbleBlockers => 'ऐसी कोई भी चीज़ ढूंढें जो हमें धीमा कर सकती है।';

  @override
  String get paywallTrialSlideAppsTitle => 'आपके पसंदीदा ऐप्स के साथ काम करता है';

  @override
  String get paywallTrialTodayTitle => 'आज';

  @override
  String get paywallTrialTodayBody => 'Pro में सब कुछ अनलॉक है।';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days दिन मुफ़्त';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days दिनों के लिए Omi Pro, हमारी तरफ से।';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return '$days दिनों में';
  }

  @override
  String get paywallTrialEndsBody => 'ट्रायल समाप्त। रद्द न करने पर आपसे शुल्क लिया जाएगा।';

  @override
  String get paywallTrialFeatureModels => 'नवीनतम AI मॉडल';

  @override
  String get paywallTrialProofLabel => 'लोग क्या कहते हैं';

  @override
  String get paywallTrialFeatureAsk => 'हर महीने Omi से 1,000 सवाल';

  @override
  String get paywallTrialBilledMonthly => 'मासिक बिलिंग';

  @override
  String get paywallTrialBilledYearly => 'वार्षिक बिलिंग';

  @override
  String paywallTrialCta(String price) {
    return '$price में शुरू करें';
  }

  @override
  String get paywallTrialCodeHint => 'Omi Pro कोड है? अगली स्क्रीन पर उसे डालें।';

  @override
  String get paywallTrialCancelNote => 'कभी भी रद्द करें। कोई शुल्क नहीं, कोई जुर्माना नहीं।';

  @override
  String get paywallMonthlyFallbackTitle => 'पूरे साल के लिए अभी तैयार नहीं?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'इसके बजाय मासिक से शुरू करें। वही $days दिन मुफ़्त, फिर $price प्रति माह। कभी भी रद्द करें।';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'मासिक मुफ़्त में आज़माएँ';

  @override
  String paywallTrialStarted(int days) {
    return 'आपका Omi Pro का $days-दिन का मुफ़्त परीक्षण शुरू हो गया है।';
  }

  @override
  String get paywallCancelAnytime => 'कभी भी रद्द करें।';

  @override
  String get connectAnAgent => 'एजेंट कनेक्ट करें';

  @override
  String syncCardSyncingAmount(String amount) {
    return '$amount का ऑडियो सिंक हो रहा है';
  }

  @override
  String get syncCardSyncingTitle => 'आपकी रिकॉर्डिंग सिंक हो रही हैं';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'आपके Omi से डाउनलोड · $done / $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'अपलोड · $done / $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount सिंक के लिए तैयार';
  }

  @override
  String get syncDetailsTitle => 'सिंक विवरण';

  @override
  String get syncDetailsRightNow => 'अभी';

  @override
  String get syncDetailsYourOmi => 'आपका Omi';

  @override
  String get syncDetailsTransferSpeed => 'ट्रांसफ़र गति';

  @override
  String get syncDetailsWaitingOnOmi => 'Omi पर प्रतीक्षारत';

  @override
  String get syncDetailsWaitingOnPhone => 'इस फ़ोन पर प्रतीक्षारत';

  @override
  String get syncDetailsTranscribing => 'ट्रांसक्राइब हो रहा है';

  @override
  String get syncDetailsAudioFiles => 'ऑडियो फ़ाइलें';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'नतीजों की प्रतीक्षा में अपलोड की गई फ़ाइलें';

  @override
  String get syncDetailsCopy => 'सपोर्ट के लिए विवरण कॉपी करें';

  @override
  String get chatAppsChannelPlanRequired => 'Omi Pro पर उपलब्ध';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app की क्षमता पूरी हो गई है';
  }

  @override
  String get chatAppsJoinWaitlist => 'प्रतीक्षा सूची में शामिल हों';

  @override
  String get chatAppsOnWaitlist => 'आप प्रतीक्षा सूची में हैं';

  @override
  String get chatAppsWaitlistJoined => 'आप प्रतीक्षा सूची में हैं। जगह होने पर हम आपको बताएंगे।';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'सब तैयार है, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'सैम के साथ लंच, जो जून में लिस्बन जा रही है। आपको शुक्रवार तक टीम को डेक भेजना है और घर लौटते हुए दूध लेना है।';

  @override
  String get onboardingActDemoTask1 => 'शुक्रवार तक टीम को डेक भेजना';

  @override
  String get onboardingActDemoTask2 => 'घर लौटते हुए दूध लेना';

  @override
  String get onboardingActDemoTitle => 'सैम के साथ लंच';

  @override
  String get onboardingActDictateBody => 'अपने अंदाज़ में कहिए। बाकी Omi संभाल लेगा।';

  @override
  String get onboardingActDictateBodyOmi => 'बस बोलिए। आपका Omi सुन रहा है।';

  @override
  String get onboardingActDictateExample =>
      'अभी सैम के साथ लंच किया, वो जून में लिस्बन जा रही है! याद दिलाना कि शुक्रवार तक टीम को डेक भेजना है, और घर लौटते हुए दूध लेना है।';

  @override
  String get onboardingActDictateHint => 'हो जाने पर टिक पर टैप करें';

  @override
  String get onboardingActDictateTitle => 'Omi को अपने दिन के बारे में बताएँ';

  @override
  String get onboardingActIntro => 'चलिए Omi आज़माएं।';

  @override
  String get onboardingActJustNow => 'अभी-अभी';

  @override
  String get onboardingActMicAllow => 'माइक्रोफ़ोन की अनुमति दें';

  @override
  String get onboardingActMicBody => 'ताकि आप बात करें तो Omi सुन सके।';

  @override
  String get onboardingActMicFallbackBody => 'आपका Omi अभी ऑडियो नहीं भेज रहा। फ़िलहाल अपना फ़ोन इस्तेमाल करें।';

  @override
  String get onboardingActMicTitle => 'Omi को आपका माइक्रोफ़ोन चाहिए';

  @override
  String get onboardingActNoAudioOmi => 'आपका Omi सुनाई नहीं दे रहा। देखें कि वह चालू है और पास है।';

  @override
  String get onboardingActNoAudioPhone => 'अभी आपकी आवाज़ नहीं आ रही। थोड़ा ज़ोर से बोलकर देखें।';

  @override
  String get onboardingActNotesLabel => 'आपका दिन, संक्षेप में';

  @override
  String get onboardingActPhoneMic => 'फ़ोन माइक्रोफ़ोन';

  @override
  String get onboardingActRateTitle => 'अब तक Omi कैसा लगा?';

  @override
  String get onboardingActRemembers => 'Omi याद रखता है, ताकि आपको न रखना पड़े';

  @override
  String get onboardingActSavedToTasks => 'आपके कामों में सहेजा गया';

  @override
  String get onboardingActTasksLabel => 'Omi ने आपके काम पकड़ लिए';

  @override
  String get onboardingActWriting => 'सारांश बन रहा है…';

  @override
  String get onboardingActYourWords => 'आपने यह कहा';

  @override
  String get onboardingConnectOmi => 'Omi कनेक्ट करें';

  @override
  String get onboardingConnectTapToConnect => 'कनेक्ट करने के लिए अपने Omi पर टैप करें।';

  @override
  String get waitingRoomTitle => 'शुरू करने के लिए आपको Omi चाहिए';

  @override
  String get waitingRoomBody =>
      'यह एक छोटा पेंडेंट है जिसे आप पहनते हैं। यह आपकी बातचीत को सारांश और कार्यों में बदल देता है।';

  @override
  String get waitingRoomOrderedTitle => 'आपका Omi रास्ते में है';

  @override
  String get waitingRoomOrderedBody => 'जब यह आ जाए, तो यहाँ वापस आकर इसे कनेक्ट करें। इसमें लगभग एक मिनट लगता है।';

  @override
  String get waitingRoomArrived => 'मेरा Omi आ गया';

  @override
  String get waitingRoomStepOrdered => 'ऑर्डर किया गया';

  @override
  String get waitingRoomTrackOrder => 'ऑर्डर ट्रैक करें';

  @override
  String get waitingRoomTrackOrderDetail => 'उसी ईमेल से साइन इन करें जिससे आपने ऑर्डर किया था';

  @override
  String get onboardingNoOmiYet => 'अभी तक आपका Omi नहीं आया?';

  @override
  String get onboardingOmiNotOrdered => 'अभी ऑर्डर नहीं किया';

  @override
  String get onboardingOmiOrdered => 'मैंने ऑर्डर कर दिया है';

  @override
  String get onboardingPermissionTapToFix => 'ठीक करने के लिए टैप करें';

  @override
  String get onTheWayTitle => 'रास्ते में';

  @override
  String get onTheWayAlmostReady => 'लगभग तैयार';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग',
      one: '1 रिकॉर्डिंग',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'अभी तक कोई गतिविधि नहीं';

  @override
  String get activityNewSemantics => 'गतिविधि, नए आइटम';

  @override
  String get activityLoadFailed => 'आपकी पूरी गतिविधि लोड नहीं हो सकी';

  @override
  String get activityNewItem => 'नया';

  @override
  String get activityNeedsAttention => 'ध्यान देने की ज़रूरत';

  @override
  String get activityRetryAll => 'सभी को फिर से आज़माएँ';

  @override
  String get activityAttentionStorageUnknownTitle => 'स्टोरेज की जाँच संभव नहीं';

  @override
  String get activityAttentionStorageSubtitle => 'रिकॉर्डिंग रोक दी गई हैं';

  @override
  String get activityAttentionUploadStalledTitle => 'अपलोड रुक गया है';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग प्रतीक्षारत',
      one: '1 रिकॉर्डिंग प्रतीक्षारत',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'नोट्स फिर से बनाएँ';

  @override
  String get attentionSummaryFailed => 'इस बातचीत का सारांश नहीं बन सका';

  @override
  String get activityAttentionSemantics => 'गतिविधि, ध्यान देना ज़रूरी';

  @override
  String connectAgentLastUsed(String time) {
    return 'पिछला उपयोग $time';
  }

  @override
  String get connectAgentDevelopers => 'डेवलपर्स के लिए MCP और API कुंजियाँ';

  @override
  String get connectAgentLoadFailed => 'आपके कनेक्शन लोड नहीं हो सके।';

  @override
  String get connectAgentActionFailed => 'कुछ गलत हो गया। फिर से कोशिश करें।';

  @override
  String get connectChatGptTitle => 'ChatGPT कनेक्ट करें';

  @override
  String get connectChatGptStepApprove => '\"कनेक्ट करें\" पर टैप करें, फिर Omi में साइन इन करें';

  @override
  String get connectChatGptStepSend => 'हमने आपके लिए जो संदेश लिखा है, उसे भेजें';

  @override
  String get openChatGpt => 'ChatGPT खोलें';

  @override
  String get chatGptConnectedEverywhere => 'फ़ोन और कंप्यूटर पर कनेक्टेड';

  @override
  String get tryAskingChatGpt => 'ChatGPT से पूछकर देखें';

  @override
  String get tryAskingChatGptFooter => 'किसी एक पर टैप करें, ChatGPT उसे भरकर खुल जाएगा।';

  @override
  String get chatGptExampleMeetings => 'कल की मीटिंग्स में मैंने किन बातों पर सहमति दी थी?';

  @override
  String get chatGptExampleTasks => 'मेरे खुले Omi कार्यों को इस हफ़्ते की योजना में बदलो।';

  @override
  String get chatGptExampleGoals => 'Omi मेरे लक्ष्यों के बारे में क्या जानता है?';

  @override
  String get disconnectChatGpt => 'ChatGPT डिस्कनेक्ट करें';

  @override
  String get disconnectChatGptQuestion => 'ChatGPT डिस्कनेक्ट करें?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT अब आपकी Omi यादें, बातचीत या कार्य नहीं पढ़ पाएगा।';

  @override
  String connectAgentNamed(String name) {
    return '$name कनेक्ट करें';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'कुंजी “$name” बनाई गई';
  }

  @override
  String get connectAgentPrepareFailed => 'कुंजी नहीं बन सकी। अपना कनेक्शन जाँचें और फिर से कोशिश करें।';

  @override
  String get copyPrompt => 'प्रॉम्प्ट कॉपी करें';

  @override
  String revokeAgentKeyQuestion(String name) {
    return '$name की कुंजी रद्द करें?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name तुरंत आपकी Omi मेमोरी तक पहुँच खो देगा।';
  }

  @override
  String get reconnect => 'फिर से कनेक्ट करें';

  @override
  String get chatGptNeedsReconnect => 'अधिक एक्सेस की ज़रूरत है। ठीक करने के लिए फिर से कनेक्ट करें।';

  @override
  String get summaryNotSummarizedYet => 'अभी तक सारांश नहीं बना';

  @override
  String get summaryEmptyStateBody => 'Omi इस बातचीत को एक अवलोकन, मुख्य बिंदुओं और कार्यों में बदल सकता है।';

  @override
  String get summaryWithOmi => 'Omi से सारांश बनाएं';

  @override
  String summaryWithTemplate(String name) {
    return '$name से सारांश बनाएं';
  }

  @override
  String get summaryUseDifferentTemplate => 'दूसरा टेम्पलेट इस्तेमाल करें';

  @override
  String get summaryFromTheTranscript => 'ट्रांसक्रिप्ट से';

  @override
  String get summaryReadFullTranscript => 'पूरा ट्रांसक्रिप्ट पढ़ें';

  @override
  String get summarySheetTitle => 'इससे सारांश बनाएं';

  @override
  String get summaryOmiTemplateSubtitle => 'अवलोकन, मुख्य बिंदु और कार्य';

  @override
  String get summaryYourTemplates => 'आपके टेम्पलेट';

  @override
  String get summarySuggestedTemplates => 'इस बातचीत के लिए सुझाए गए';

  @override
  String get summaryBrowseTemplates => 'टेम्पलेट देखें';

  @override
  String get summaryCreateYourOwn => 'अपना खुद का बनाएं';

  @override
  String get summaryUseForNewConversations => 'इसे मेरा डिफ़ॉल्ट बनाएं';

  @override
  String get summaryTemplatesLoadFailed => 'आपके टेम्पलेट लोड नहीं हो सके। Omi अब भी काम करता है।';

  @override
  String get summaryNoTemplatesYet => 'आपने अभी तक कोई टेम्पलेट नहीं जोड़ा है। कुछ देखें या अपना खुद का बनाएं।';

  @override
  String summarySummarizingWith(String name) {
    return '$name से सारांश बनाया जा रहा है…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name पूरा नहीं कर सका';
  }

  @override
  String get summaryTemplateFailedBody => 'टेम्पलेट ने इस बातचीत के लिए कोई सारांश नहीं दिया।';

  @override
  String get summaryWithOmiInstead => 'इसके बजाय Omi से सारांश बनाएं';

  @override
  String get summaryBusyTitle => 'अभी भी प्रोसेस हो रहा है';

  @override
  String get summaryBusyBody => 'Omi पहले से ही इस बातचीत पर काम कर रहा है। पूरा होने पर सारांश यहां दिखाई देगा।';

  @override
  String get summaryTranscriptionPendingTitle => 'अभी तक ट्रांसक्राइब नहीं हुआ';

  @override
  String get summaryTranscriptionPendingBody => 'ट्रांसक्रिप्ट तैयार होने पर सारांश दिखाई देगा।';

  @override
  String get summaryCheckAgain => 'फिर से जांचें';

  @override
  String get summaryLimitTitle => 'सारांश की सीमा पूरी हो गई';

  @override
  String get summaryLimitBody => 'आपने पिछले एक घंटे में कई सारांश दोबारा बनाए हैं। बाद में फिर से कोशिश करें।';

  @override
  String get summaryFailedTitle => 'सारांश नहीं बन सका';

  @override
  String get summaryProviderQuota => 'अपने एआई प्रदाता के खाते में बैलेंस जोड़ें या उसका कोटा देखें।';

  @override
  String get summaryProviderRateLimit => 'आपका एआई प्रदाता अनुरोधों की दर सीमित कर रहा है। बाद में फिर कोशिश करें।';

  @override
  String get summaryProviderInvalidKey => 'सेटिंग में अपने एआई प्रदाता की API कुंजी अपडेट करें।';

  @override
  String get summaryFailedBody => 'इस बातचीत का सारांश बनाते समय कुछ गलत हो गया।';

  @override
  String get noContentToDisplay => 'दिखाने के लिए कोई सामग्री नहीं';

  @override
  String get processingTakingLonger => 'अभी भी काम हो रहा है — इसमें सामान्य से ज़्यादा समय लग रहा है।';

  @override
  String get onDeviceAtCapTitle => 'आप इस महीने की सीमा तक पहुँच गए हैं';

  @override
  String get onDeviceAtCapBody => 'Omi अभी भी रिकॉर्ड कर रहा है। चुनें कि महीने के बाकी समय का ट्रांसक्रिप्शन कैसे हो।';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'आपका उपयोग $date को रीसेट होगा।';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'इसी फ़ोन पर ट्रांसक्राइब करें';

  @override
  String get onDeviceIncluded => 'शामिल';

  @override
  String get onDeviceOptionChargingBody => 'फ़ोन चार्ज होते समय चलता है।';

  @override
  String get onDeviceUpgradeBody => 'वक्ताओं को अलग पहचानने और अधिक सटीकता के लिए Omi Pro में अपग्रेड करें';

  @override
  String get onDeviceAtCapFooter =>
      'दोनों में से किसी भी तरह कुछ नहीं खोएगा। आप इसे सेटिंग्स › प्रतिलेखन में बदल सकते हैं।';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'चरण $step / $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi एक बार स्पीच मॉडल डाउनलोड करता है। उसके बाद आपकी रिकॉर्डिंग यहीं टेक्स्ट में बदल जाती हैं, आपके उपयोग में गिने बिना।';

  @override
  String get onDeviceSpeechModel => 'स्पीच मॉडल';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Wi-Fi पर डाउनलोड हो रहा है · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'डाउनलोड हो रहा है · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'लगभग $time बाकी';
  }

  @override
  String get onDeviceWaitingForWifi => 'Wi-Fi का इंतज़ार';

  @override
  String get onDeviceDownloadFailed => 'डाउनलोड पूरा नहीं हुआ';

  @override
  String get onDeviceModelNotDownloaded => 'डाउनलोड नहीं हुआ';

  @override
  String onDeviceModelInstalled(String size) {
    return 'इंस्टॉल है · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'इस फ़ोन पर अभी उपलब्ध नहीं';

  @override
  String get onDeviceSetupKeepRecording =>
      'डाउनलोड के दौरान रिकॉर्डिंग जारी रखें। किसी चीज़ को इसका इंतज़ार नहीं करना पड़ता।';

  @override
  String get onDeviceSetupAudioStays => 'ट्रांसक्राइब होने तक ऑडियो आपके फ़ोन पर ही रहता है।';

  @override
  String get onDeviceWifiOnly => 'सिर्फ़ Wi-Fi पर डाउनलोड करें';

  @override
  String get onDeviceDownloadModel => 'स्पीच मॉडल डाउनलोड करें';

  @override
  String get onDeviceScheduleTitle => 'कब ट्रांसक्राइब करें';

  @override
  String get onDeviceScheduleHeadline => 'Omi कब ट्रांसक्राइब करे?';

  @override
  String get onDeviceScheduleBody => 'आप इसे कभी भी बदल सकते हैं।';

  @override
  String get onDeviceScheduleCharging => 'चार्ज होते समय';

  @override
  String get onDeviceScheduleChargingBody => 'चार्जर लगाने के बाद ट्रांसक्रिप्ट दिखते हैं, आमतौर पर रात भर में।';

  @override
  String get onDeviceBatteryAlmostNone => 'बैटरी: लगभग नहीं';

  @override
  String get onDeviceScheduleHours => 'हर कुछ घंटों में';

  @override
  String get onDeviceScheduleHoursBody =>
      'बैटरी पर छोटे-छोटे दौर में काम पूरा करता है, इसलिए ट्रांसक्रिप्ट शायद ही कुछ घंटों से ज़्यादा पीछे रहते हैं।';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'बैटरी: लगभग $percent% प्रतिदिन';
  }

  @override
  String get onDeviceScheduleLive => 'बोलते समय';

  @override
  String get onDeviceScheduleLiveBody => 'Omi खुला होने पर नियमित रूप से लिखित प्रतिलिपि बनाता है।';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'बैटरी: बातचीत के प्रति घंटे लगभग $percent%';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration ट्रांसक्रिप्शन के इंतज़ार में';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'फ़ोन चार्जर पर लगाने के बाद ये तैयार हो जाएंगे। रिकॉर्डिंग सामान्य रूप से जारी है।';

  @override
  String get onDeviceQueueHoursBody => 'Omi हर कुछ घंटों में बाकी काम पूरा करता है। रिकॉर्डिंग सामान्य रूप से जारी है।';

  @override
  String get onDeviceQueueLowBatteryBody =>
      'बैटरी कम है, इसलिए चार्जर का इंतज़ार है। रिकॉर्डिंग सामान्य रूप से जारी है।';

  @override
  String get onDeviceTranscribeNow => 'अभी ट्रांसक्राइब करें';

  @override
  String get onDeviceUsesBattery => 'बैटरी खर्च होती है';

  @override
  String get onDeviceTranscribing => 'ट्रांसक्राइब हो रहा है…';

  @override
  String get onDeviceWaitingForCharger => 'चार्जर का इंतज़ार';

  @override
  String get onDeviceWaitingToTranscribe => 'ट्रांसक्रिप्शन का इंतज़ार';

  @override
  String get onDeviceWaitingForSetup => 'सेव है, सेटअप का इंतज़ार';

  @override
  String get onDeviceTranscribedOnIphone => 'इस iPhone पर ट्रांसक्राइब किया गया';

  @override
  String get onDeviceTranscribedOnPhone => 'इस फ़ोन पर ट्रांसक्राइब किया गया';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'इस iPhone पर ट्रांसक्राइब और सारांशित किया गया';

  @override
  String get onDeviceSummarizedByCloud => 'Omi Cloud द्वारा सारांशित';

  @override
  String get onDeviceWhyPhoneTitle => 'यह आपके फ़ोन पर क्यों हुआ';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'आप इस महीने की सीमा तक पहुँच गए, इसलिए Omi ने इसे आपके फ़ोन पर ट्रांसक्राइब किया।';

  @override
  String get onDeviceWhySavingLiveHours => 'उपयोग बचाने के लिए आपने इसी फ़ोन पर ट्रांसक्राइब करना चुना।';

  @override
  String get onDeviceWhySummaryOnPhone => 'सारांश भी इसी iPhone पर लिखा गया।';

  @override
  String get onDeviceWhyNoSummary => 'डिवाइस पर बने ट्रांसक्रिप्ट के लिए सारांश बंद हैं, इसलिए कोई सारांश नहीं है।';

  @override
  String get onDeviceWhyCloudTitle => 'Omi Cloud ने यह सारांश क्यों लिखा';

  @override
  String get onDeviceWhyCloudIphone =>
      'यह iPhone खुद सारांश नहीं बना सकता (इसके लिए iPhone 15 Pro या नया चाहिए)। ट्रांसक्रिप्ट आपके फ़ोन पर बना, और सारांश के लिए सिर्फ़ उसका टेक्स्ट Omi को भेजा गया। यह आपके उपयोग में नहीं गिना जाता।';

  @override
  String get onDeviceWhyCloudPhone =>
      'यह फ़ोन खुद सारांश नहीं बना सकता। ट्रांसक्रिप्ट आपके फ़ोन पर बना, और सारांश के लिए सिर्फ़ उसका टेक्स्ट Omi को भेजा गया। यह आपके उपयोग में नहीं गिना जाता।';

  @override
  String get onDeviceRedoWithCloud => 'Omi Cloud से दोबारा करें';

  @override
  String get onDeviceRedoHint => 'वक्ताओं को अलग पहचानने और अधिक सटीकता के लिए Omi Pro में अपग्रेड करें';

  @override
  String get onDeviceKeepEverything => 'डिवाइस पर बने ट्रांसक्रिप्ट का सारांश न बनाएँ';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'डिवाइस पर बने ट्रांसक्रिप्ट का सारांश अपने आप नहीं बनता। Omi को लाइव ट्रांसक्रिप्शन और क्लाउड सिंक से अब भी ऑडियो मिल सकता है। चैट या बदलाव करते समय या यह सेटिंग बंद करने के बाद Omi को टेक्स्ट भी मिल सकता है।';

  @override
  String get onDeviceAfterLiveHours => 'जब आप अपनी सीमा तक पहुँचें';

  @override
  String get onDeviceWhen => 'कब';

  @override
  String get onDeviceSummaries => 'सारांश';

  @override
  String get onDeviceSummariesOnIphone => 'इस iPhone पर';

  @override
  String get onDeviceSummariesCloud => 'Omi Cloud द्वारा';

  @override
  String get onDeviceSaveLiveHours => 'हमेशा इसी फ़ोन पर ट्रांसक्राइब करें';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'आपका उपयोग बचाता है। स्पीकर लेबल नहीं।';

  @override
  String get onDeviceOnThisPhone => 'इस फ़ोन पर';

  @override
  String get onDeviceAudioWaiting => 'फ़ोन पर इंतज़ार कर रहा ऑडियो';

  @override
  String get onDeviceRemoveModel => 'स्पीच मॉडल हटाएं';

  @override
  String get onDeviceRemoveModelTitle => 'स्पीच मॉडल हटाएं?';

  @override
  String get onDeviceRemoveModelMessage =>
      'रिकॉर्डिंग इस फ़ोन पर तब तक रुकेंगी जब तक आप इसे फिर से डाउनलोड नहीं करते या आपका उपयोग रीसेट नहीं होता।';

  @override
  String get onDeviceRemove => 'हटाएं';

  @override
  String get onDeviceFinishSetupTitle => 'अपने ट्रांसक्रिप्ट देखने के लिए सेटअप पूरा करें';

  @override
  String get onDeviceFinishSetupBody =>
      'आप इस महीने की सीमा तक पहुँच गए हैं। Omi अभी भी आपके फ़ोन पर ऑडियो रिकॉर्ड और सेव कर रहा है। स्पीच मॉडल डाउनलोड करें, वह पीछे का काम पूरा कर लेगा।';

  @override
  String onDeviceDownloadSize(String size) {
    return '$size डाउनलोड';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'यह फ़ोन अभी स्पीच मॉडल नहीं चला सकता। ऑडियो तब तक सेव रहता है जब तक आपका उपयोग रीसेट न हो या आप अपग्रेड न करें।';

  @override
  String get onDeviceEntrySubtitle => 'सीमा तक पहुँचने पर, इसी फ़ोन पर ट्रांसक्राइब करें';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% उपयोग हुआ · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% उपयोग हुआ · लगभग $hours घंटे की रिकॉर्डिंग बची है · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'और उपयोग पाएँ';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'बोली तैयार हो रही है · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'रिकॉर्डिंग, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · लिखे जाने की प्रतीक्षा';
  }

  @override
  String get heldAudioLiveTitle => 'क्लाउड ट्रांसक्रिप्शन रुका हुआ है';

  @override
  String get heldAudioLiveBody => 'आप इस महीने की सीमा तक पहुँच गए हैं। Omi रिकॉर्ड करना जारी रखता है।';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return 'सीमा के बाद $minutes मिनट रिकॉर्ड हुए';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration प्रतीक्षा में';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration ट्रांसक्रिप्शन के इंतज़ार में';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'और $count अन्य',
      one: 'और 1 अन्य',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'आपकी प्रतीक्षारत रिकॉर्डिंग का लिप्यंतरण हो रहा है';

  @override
  String get processingPaused => 'प्रोसेसिंग रुकी हुई है। आप इस महीने की सीमा तक पहुँच गए हैं।';

  @override
  String get processingStored => 'आपकी रिकॉर्डिंग बाद के लिए सेव रहेंगी।';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, इस महीने के समय का $percent%।';
  }

  @override
  String get processingNewestFirst =>
      'हम उपलब्ध कोटे में सबसे नई रिकॉर्डिंग पहले प्रोसेस करेंगे। बाकी प्रतीक्षा में रहेंगी।';

  @override
  String get processingProgress => 'आपकी प्रतीक्षारत रिकॉर्डिंग प्रोसेस हो रही हैं…';

  @override
  String get waitingForTranscriptionAllowance => 'ट्रांसक्रिप्शन कोटा उपलब्ध होने की प्रतीक्षा है';

  @override
  String get processingDeferred => 'प्रोसेसिंग की प्रतीक्षा में';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count बातचीत प्रतीक्षा में',
      one: '1 बातचीत प्रतीक्षा में',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return '$saved ऑडियो सहेजा गया, कुल $total';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi पर रिकॉर्डिंग जारी है';

  @override
  String get episodeNow => 'अभी';

  @override
  String episodeLiveFor(String duration) {
    return 'लाइव · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count पल',
      one: '1 पल',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'पल';

  @override
  String get episodeFollowUps => 'आगे के कदम';

  @override
  String get episodeOpenTranscript => 'ट्रांस्क्रिप्ट खोलें';

  @override
  String get episodeSoFar => 'अब तक';

  @override
  String get episodeUpdatedJustNow => 'अभी अपडेट हुआ · पूरे नोट्स अंत में';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return '$minutes मिनट पहले अपडेट हुआ · पूरे नोट्स अंत में';
  }

  @override
  String get episodeNotesUnavailable => 'चल रहे नोट अपडेट नहीं हो रहे हैं। अभी ट्रांसक्रिप्ट देखें।';

  @override
  String episodeCaptureFor(String duration) {
    return 'रिकॉर्डिंग · $duration';
  }

  @override
  String get episodePrevious => 'पिछला एपिसोड';

  @override
  String captureChunksPending(int pending) {
    return 'लंबित खंड: $pending';
  }

  @override
  String get episodeNotesSoon => 'बातचीत के पहले कुछ मिनटों के बाद नोट्स दिखेंगे।';

  @override
  String get episodeWrapUpNow => 'अभी समाप्त करें';

  @override
  String get episodeWrapsUpHint => 'आपके आगे बढ़ने पर Omi इसे समाप्त कर देगा';

  @override
  String episodeTaskCaptured(String text) {
    return 'कार्य पकड़ा गया: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'रिमाइंडर पकड़ा गया: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'कार्य सहेजा गया: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'आपके Omi से $duration जोड़ा जा रहा है';
  }

  @override
  String get episodeListeningNow => 'अभी सुन रहा है';

  @override
  String get deviceHeardToday => 'आज सुना';

  @override
  String get deviceToSync => 'सिंक बाकी';

  @override
  String get deviceRightNow => 'अभी';

  @override
  String deviceLiveEpisode(String duration) {
    return 'लाइव एपिसोड · $duration';
  }

  @override
  String get deviceCatchingUp => 'बाकी जोड़ा जा रहा है';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done/$total मिनट';
  }

  @override
  String get deviceControls => 'नियंत्रण';

  @override
  String homeBackgroundLine(String items) {
    return 'साथ ही: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'अपने Omi का बटन दबाएँ';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'एक छोटा सा प्रेस। फिर कुछ भी पूछें।';

  @override
  String get deviceOnboardingAskNowTitle => 'अपना सवाल पूछें';

  @override
  String get deviceOnboardingAskNowSubtitle => 'ज़ोर से बोलें। Omi सुन रहा है।';

  @override
  String get deviceOnboardingPressAgainHint => 'हो गया? भेजने के लिए बटन फिर दबाएँ।';

  @override
  String trialUpsellTitle(int days) {
    return 'Omi Pro को $days दिन मुफ़्त आज़माएँ';
  }

  @override
  String get trialUpsellCardNote => 'शुरू करने के लिए कार्ड जोड़ें। आज आपको कुछ नहीं देना है।';

  @override
  String trialUpsellRenewalTerms(int days) {
    return '$days दिन बाद आपका पेड प्लान नीचे दी गई कीमत पर शुरू होगा, जब तक आप पहले रद्द न करें। सेटिंग्स > योजना और उपयोग में रद्द करें।';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'मेरा $days दिन का ट्रायल लें';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'अपना $days दिन का मुफ़्त ट्रायल शुरू करें';
  }

  @override
  String get pairingPowerOnTitle => 'अपना Omi चालू करें';

  @override
  String get pairingPowerOnSubtitle => 'बटन एक बार दबाएँ और फ़ोन के पास रखें।';

  @override
  String get walkthroughBackgroundRecordingNote => 'बस इतना ही। Omi बैकग्राउंड में आपकी बातचीत रिकॉर्ड करता रहेगा।';

  @override
  String get noThanks => 'नहीं, धन्यवाद';

  @override
  String get recapInTheBackground => 'पृष्ठभूमि में';

  @override
  String retentionOfferAccept(int percent) {
    return '$percent% छूट के साथ बने रहें';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'बने रहें और हर महीने $price दें, अगले $months महीनों तक।';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'हो गया। $percent% छूट, अगले $months महीनों तक।';
  }

  @override
  String get othersSpeakerLabel => 'अन्य';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'पूर्ण';

  @override
  String get openLoopAnswerRemind => 'बाद में याद दिलाएँ';

  @override
  String get openLoopAnswerDrop => 'इसे छोड़ दें';

  @override
  String get syncRejectionInvalidDate => 'अमान्य रिकॉर्डिंग तिथि';

  @override
  String get syncDeleteKeptUploading => 'कुछ हिस्से अभी भी अपलोड हो रहे हैं और रख लिए गए हैं';

  @override
  String get syncRejectionServer => 'सर्वर ने अस्वीकार किया';

  @override
  String get syncRejectionTooLarge => 'बहुत बड़ा';

  @override
  String get syncCardUploadsPaused => 'अपलोड एक पल के लिए रुके हैं। ये अपने आप फिर शुरू होंगे।';

  @override
  String episodeContinues(Object title) {
    return '“$title” जारी है';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· $time से';
  }

  @override
  String get episodeNotesStartWithTranscript => 'अंतिम ट्रांस्क्रिप्ट आने पर नोट्स शुरू होंगे।';

  @override
  String livePreviewBehind(Object duration) {
    return 'अंतिम ट्रांस्क्रिप्ट लगभग $duration पीछे है';
  }

  @override
  String get livePreviewCatchingUp => 'अंतिम ट्रांस्क्रिप्ट पहुँच रहा है';

  @override
  String get livePreviewNoEngineBody => 'आपके शब्द बोलने के एक या दो मिनट बाद यहाँ दिखते हैं।';

  @override
  String get livePreviewOnPhoneDivider => 'अभी, इस फ़ोन पर';

  @override
  String get livePreviewTurnOnLiveText => 'लाइव टेक्स्ट चालू करें';

  @override
  String get onTheWayUploadsByItself => 'अपने आप अपलोड हो जाता है। आने के साथ-साथ बातचीत पूरी होती जाती है।';

  @override
  String get onTheWayUploadsWhenOnline =>
      'आपके दोबारा ऑनलाइन आने पर अपने आप अपलोड हो जाता है। आने के साथ-साथ बातचीत पूरी होती जाती है।';

  @override
  String get onTheWayDayUploading => 'अपलोड हो रहा है';

  @override
  String get onTheWayDayNext => 'इसके बाद';

  @override
  String get onTheWayDayQueued => 'कतार में';

  @override
  String get onTheWayNoDate => 'कोई तारीख नहीं';

  @override
  String get onTheWayFootnote =>
      'जो रिकॉर्डिंग विफल होती हैं, वे बैकग्राउंड में दोबारा कोशिश करती रहती हैं। जो हम ट्रांसक्राइब नहीं कर पाते, वह अपने आप हमें रिपोर्ट हो जाता है।';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग अभी अपलोड नहीं हुई हैं। अभी हटाने पर ये खो जाएंगी — अपलोड पूरा होने तक ऐप खुला रखें।',
      one: '1 रिकॉर्डिंग अभी अपलोड नहीं हुई है। अभी हटाने पर यह खो जाएगी — अपलोड पूरा होने तक ऐप खुला रखें।',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'जाने से पहले देखें कि आपके डेटा का क्या होगा।';

  @override
  String get deletePauseConfirmation => 'Omi रोक दिया गया है। कभी भी रिकॉर्डिंग फिर से शुरू करें।';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग अभी प्रोसेस हो रही हैं। इन्हें आपके खाते में अगले ',
      one: '1 रिकॉर्डिंग अभी प्रोसेस हो रही है। इसे आपके खाते में अगले ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days दिन तक रखा जाएगा।',
      one: '1 दिन तक रखा जाएगा।',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'आपकी यादें और बातचीत $days दिनों बाद मिटा दी जाएंगी।',
      one: 'आपकी यादें और बातचीत 1 दिन बाद मिटा दी जाएंगी।',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'आपके ऐप्स और इंटीग्रेशन तुरंत डिस्कनेक्ट हो जाएंगे।';

  @override
  String get deleteSubscriptionImmediately => 'आपकी सदस्यता तुरंत रद्द कर दी जाएगी।';

  @override
  String get deleteRestoreTitle => 'आपका खाता हटाने के लिए लंबित है';

  @override
  String get deleteRestoreSubtitle => 'क्या आपका मन बदल गया? मिटाए जाने से पहले अपना खाता बहाल करें।';

  @override
  String get deleteRestoreKeepData => 'अपनी यादें और बातचीत बहाल करें।';

  @override
  String get deleteRestoreBillingNotice =>
      'आपकी सदस्यता रद्द ही रहेगी। बहाली के बाद ऐप्स और इंटीग्रेशन फिर से कनेक्ट करें।';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'आपका खाता रिस्टोर करने के लिए $days दिन बाकी है।',
      one: 'आपका खाता रिस्टोर करने के लिए 1 दिन बाकी है।',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'मेरा खाता बहाल करें';

  @override
  String get deleteFinishButton => 'हटाना पूरा करें';

  @override
  String get deleteFinishNowButton => 'मेरा खाता अभी मिटाएं';

  @override
  String get deleteFinishNowWarning =>
      'इससे बहाली की अवधि समाप्त हो जाएगी। आपका खाता और उसकी रिकॉर्डिंग हमेशा के लिए मिटा दी जाएंगी।';

  @override
  String get deleteRestoreLessThanDayRemaining => 'आपका खाता रिस्टोर करने के लिए एक दिन से कम समय बाकी है।';

  @override
  String get deleteFinishNowTitle => 'अपना खाता मिटाएं?';

  @override
  String get syncHealthAlerts => 'सिंक स्वास्थ्य अलर्ट';

  @override
  String get syncHealthAlertsDescription =>
      'अगर Omi एक दिन से ज़्यादा समय से रिकॉर्डिंग सिंक नहीं कर रहा है तो अलर्ट दें';

  @override
  String get syncStallAlertTitle => 'Omi सिंक नहीं हो रहा है';

  @override
  String syncStallAlertBody(int hours) {
    return 'आपके Omi से $hours घंटे से ज़्यादा समय से कोई रिकॉर्डिंग सिंक नहीं हुई है। अपने डिवाइस का कनेक्शन जाँचने के लिए Omi खोलें।';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi सिंक नहीं हो रहा है';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return '$hours घंटे से ज़्यादा समय से कोई रिकॉर्डिंग सिंक नहीं हुई';
  }

  @override
  String get yearlySwitchTitle => 'सालाना पर स्विच करें';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'साल में $amount बचाएं';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'सालाना भुगतान से साल में $amount बचाएं';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'सालाना: पहले साल $monthly/माह';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'सालाना बिलिंग: पहले साल $price, फिर $yearly प्रति वर्ष';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'वही प्लान, साल में एक बार भुगतान';

  @override
  String get yearlySwitchPlanLabel => 'प्लान';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price प्रति वर्ष';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'पहला साल';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/माह, $price सालाना';
  }

  @override
  String get yearlySwitchDueToday => 'आज देय';

  @override
  String get yearlySwitchRenews => 'नवीनीकरण';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date को $price';
  }

  @override
  String get yearlySwitchCreditNote => 'इस महीने के बचे समय का क्रेडिट शामिल है।';

  @override
  String get yearlySwitchDeclined => 'भुगतान अस्वीकार हुआ। आप अभी भी मासिक प्लान पर हैं।';

  @override
  String get yearlySwitchFailed => 'स्विच नहीं हो सका। आप अभी भी मासिक प्लान पर हैं।';

  @override
  String get yearlySwitchPreviewFailed => 'आपकी कीमत लोड नहीं हो सकी।';

  @override
  String get yearlySwitchUnavailable => 'अभी आपके प्लान के लिए सालाना बिलिंग उपलब्ध नहीं है।';

  @override
  String get yearlySwitchDoneTitle => 'अब आप सालाना प्लान पर हैं';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'आज $amount चार्ज किए गए। नवीनीकरण $date को।';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return '$app ऐप में मैसेज भेजें। Omi को मिलते ही यह स्क्रीन अपडेट हो जाएगी।';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'नया कोड लें और उसे $app ऐप से भेजें।';
  }

  @override
  String get episodeWritingNotes => 'नोट्स लिखे जा रहे हैं…';

  @override
  String get homeStepTranscribing => 'ट्रांस्क्राइब हो रहा है…';

  @override
  String get episodeWritingNotesDetail => 'पहले ट्रांसक्रिप्ट पूरी हो रही है। आप यह पेज छोड़ सकते हैं।';

  @override
  String episodeCoversUpTo(Object time) {
    return '$time तक · समाप्त होने पर पूरे नोट्स';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return '$time तक ट्रांसक्राइब हुआ';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration सहेजा गया';
  }

  @override
  String get liveAudioSavedDetail => 'अपलोड के साथ वक्ता और अंतिम ट्रांसक्रिप्ट यहाँ दिखेंगे।';

  @override
  String get searchNoiseFilter => 'छोटी क्लिप';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count बातचीत',
      one: '1 बातचीत',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count जगहें',
      one: '1 जगह',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'सभी $count दिखाएँ';
  }

  @override
  String get reviewChangeSeeEvidence => 'सबूत देखें';

  @override
  String get reviewChangeViewTask => 'कार्य देखें';

  @override
  String get dreamReportShadowBanner =>
      'प्रीव्यू मोड: Dream दिखाता है कि वह क्या बदलता, लेकिन अभी आपके खाते में कुछ नहीं बदलता।';

  @override
  String dreamReportStats(int records, int tokens) {
    return '$records आइटम पढ़े · $tokens टोकन';
  }

  @override
  String get dreamReportFeedback => 'Omi टीम को बताया गया';

  @override
  String dreamReportPasses(int count, int limit) {
    return 'आज $count/$limit पास';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count बदलाव प्रतीक्षा में',
      one: '1 बदलाव प्रतीक्षा में',
      zero: 'कोई बदलाव प्रतीक्षा में नहीं',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count पुराने बदलाव छोड़े गए',
      one: '1 पुराना बदलाव छोड़ा गया',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'गोपनीयता के लिए $count रिपोर्ट रोकी गईं',
      one: 'गोपनीयता के लिए 1 रिपोर्ट रोकी गई',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → फ़ोन';

  @override
  String get syncStepLabelUpload => 'अपलोड';

  @override
  String get syncStepLabelTranscribe => 'ट्रांसक्राइब';

  @override
  String get syncDetailsForSupport => 'सपोर्ट के लिए';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'आप बोलते समय ये आपके फ़ोन पर तैयार होती हैं। पूरे नोट्स अंतिम ट्रांस्क्रिप्ट के साथ आएँगे।';

  @override
  String get episodeOnThisPhone => 'इस फ़ोन पर';

  @override
  String get livePreviewNoEngineTitle => 'सुरक्षित रिकॉर्ड हो रहा है';

  @override
  String get onTheWayDetailsForSupport => 'सपोर्ट के लिए विवरण';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count छोटी क्लिप छिपाई गईं',
      one: '1 छोटी क्लिप छिपाई गई',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'दिखाएं';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count छोटी क्लिप छिपाएं',
      one: '1 छोटी क्लिप छिपाएं',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'पूरी रिकॉर्डिंग पर लागू करें';

  @override
  String get speakerSelectionChanged => 'वक्ता बदल गया है। पंक्तियाँ फिर से चुनें।';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'रिकॉर्डिंग बहुत बड़ी है। एक बातचीत में कम पंक्तियाँ चुनें।',
        'partial': 'कुछ पंक्तियाँ सहेजी गईं। बाकी पंक्तियाँ चुनकर फिर कोशिश करें।',
        'other': 'कुछ पंक्तियाँ सहेजी गईं। बाकी पंक्तियाँ चुनकर फिर कोशिश करें।',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'केवल उपलब्ध बातचीत में $count पंक्तियों का नाम बदला गया।',
      one: 'केवल उपलब्ध बातचीत में 1 पंक्तियों का नाम बदला गया।',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'इस आवाज़ की अन्य पंक्तियाँ (रिकॉर्डिंग का दायरा अपुष्ट)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'पूरा किया जा रहा है…';

  @override
  String get buildAndShareApp => 'अपना खुद का ऐप बनाएं और साझा करें';

  @override
  String get membersAndCounting => '8000+ सदस्य और गिनती जारी है।';

  @override
  String get privacyIntro =>
      'Omi में, हम आपकी गोपनीयता की रक्षा के लिए प्रतिबद्ध हैं। यह पृष्ठ आपको यह नियंत्रित करने की अनुमति देता है कि आपका डेटा कैसे सहेजा और उपयोग किया जाता है।';

  @override
  String get dataProtectionDesc => 'डिफ़ॉल्ट रूप से, आपका डेटा मजबूत एन्क्रिप्शन द्वारा सुरक्षित है।';

  @override
  String get transcriptionConfig => 'STT प्रदाता कॉन्फ़िगर करें';

  @override
  String get importDataConfig => 'अन्य स्रोतों से डेटा आयात करें';

  @override
  String get understandingSubtitle => 'आपकी बातचीत से समझे गए शब्द।';

  @override
  String get rememberingSubtitle => 'तथ्य और विवरण आपके लिए याद रखे गए।';

  @override
  String get debugLogsDesc => 'समस्याओं का निदान करने में मदद करता है';

  @override
  String get deleteKnowledgeGraphMessage =>
      'यह सभी व्युत्पन्न ग्राफ़ डेटा (नोड्स और कनेक्शन) को हटा देगा। आपकी मूल यादें सुरक्षित रहती हैं।';

  @override
  String get deleteKnowledgeGraphDesc => 'सभी नोड्स और कनेक्शन हटा दें';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'जैसे-जैसे हमारा मॉडल सुधरता है, हम आपकी रिकॉर्डिंग के लिए बेहतर ट्रांसक्रिप्ट प्रदान कर सकते हैं।';

  @override
  String get bestInClassTranscription => 'सर्वोत्तम श्रेणी का प्रतिलेखन';

  @override
  String get optimizedForConversation => 'बातचीत के लिए अनुकूलित';

  @override
  String get highAccuracy => 'उच्च सटीकता';

  @override
  String get privacyFirst => 'गोपनीयता पहले';

  @override
  String get keepGoing => 'जारी रखें';

  @override
  String get personalGrowthJourney => 'आपकी व्यक्तिगत विकास यात्रा AI के साथ जो आपके हर शब्द को सुनता है।';

  @override
  String get memoryAllowUse => 'उपयोग की अनुमति दें';

  @override
  String get memoryDontUse => 'उपयोग न करें';

  @override
  String get alwaysInContext => 'हमेशा संदर्भ में';

  @override
  String get firmwareBatteryAbove15 => 'बैटरी 15% से अधिक';

  @override
  String get configureSttProvider => 'STT प्रदाता कॉन्फ़िगर करें';

  @override
  String get clearAllNodesAndConnections => 'सभी नोड्स और कनेक्शन साफ़ करें';

  @override
  String get welcomeToOmiDescription =>
      'Omi में आपका स्वागत है! आपका AI साथी बातचीत, कार्यों और अधिक में आपकी सहायता के लिए तैयार है।';

  @override
  String get conversationsProcessedAutomatically => 'बातचीत स्वचालित रूप से प्रोसेस की जाती है';

  @override
  String get getInsightsInstantly => 'तुरंत जानकारी और सारांश प्राप्त करें';

  @override
  String get dailyScoreDescription =>
      'एक स्कोर जो आपको बेहतर तरीके से\nनिष्पादन पर ध्यान केंद्रित करने में मदद करता है।';

  @override
  String get startConversation => 'बातचीत शुरू करें और जादू शुरू होने दें';

  @override
  String get wearableAiCompanion => 'पहनने योग्य AI साथी';

  @override
  String get organizeAndControlMemories => 'अपनी यादों को व्यवस्थित और नियंत्रित करें';

  @override
  String get setAllMemoriesToPrivate => 'सभी यादों को निजी दृश्यता पर सेट करें';

  @override
  String get setAllMemoriesToPublic => 'सभी यादों को सार्वजनिक दृश्यता पर सेट करें';

  @override
  String get selectPreferredLanguageForBestExperience => 'सर्वोत्तम Omi अनुभव के लिए अपनी पसंदीदा भाषा चुनें';

  @override
  String get enableFeaturesForBestExperience => 'अपने डिवाइस पर सर्वोत्तम Omi अनुभव के लिए सुविधाएं सक्षम करें।';

  @override
  String get deliveryTimeDescription => 'अपना दैनिक सारांश कब प्राप्त करें';

  @override
  String get configureSTTProvider => 'STT प्रदाता कॉन्फ़िगर करें';

  @override
  String get setConversationEndDescription => 'सेट करें कि बातचीत कब स्वतः समाप्त होती है';

  @override
  String get clearNodesDescription => 'सभी नोड्स और कनेक्शन साफ़ करें';

  @override
  String get deleteKnowledgeGraphWarning =>
      'यह सभी व्युत्पन्न ज्ञान ग्राफ डेटा हटा देगा। आपकी मूल यादें सुरक्षित रहती हैं।';

  @override
  String get createAndShareYourApp => 'अपना ऐप बनाएं और साझा करें';

  @override
  String get e2eeDescription =>
      'एंड-टू-एंड एन्क्रिप्शन गोपनीयता का स्वर्ण मानक है। सक्षम होने पर, आपका डेटा हमारे सर्वर पर भेजे जाने से पहले आपके डिवाइस पर एन्क्रिप्ट किया जाता है। इसका मतलब है कि कोई भी, यहां तक कि Omi भी, आपकी सामग्री तक नहीं पहुंच सकता।';

  @override
  String get secureEncryptionDescription =>
      'आपका डेटा हमारे सर्वर पर आपके लिए एक अद्वितीय कुंजी के साथ एन्क्रिप्ट किया गया है, जो Google Cloud पर होस्ट किया गया है। इसका मतलब है कि आपकी कच्ची सामग्री किसी के लिए भी अप्राप्य है, जिसमें Omi स्टाफ या Google शामिल हैं, सीधे डेटाबेस से।';

  @override
  String get e2eeCardDescription =>
      'अधिकतम सुरक्षा के लिए सक्षम करें जहां केवल आप अपना डेटा एक्सेस कर सकते हैं। अधिक जानने के लिए टैप करें।';

  @override
  String get yourOmiUnleashed => 'आपका Omi, मुक्त। असीमित संभावनाओं के लिए अनलिमिटेड हो जाएं।';

  @override
  String get privacyIntroText =>
      'Omi में, हम आपकी गोपनीयता को बहुत गंभीरता से लेते हैं। हम उन डेटा के बारे में पारदर्शी रहना चाहते हैं जो हम एकत्र करते हैं और उनका उपयोग कैसे करते हैं। यहाँ आपको क्या जानना चाहिए:';

  @override
  String get commitmentText =>
      'हम केवल Omi को आपके लिए बेहतर उत्पाद बनाने के लिए एकत्र किए गए डेटा का उपयोग करने के लिए प्रतिबद्ध हैं। आपकी गोपनीयता और विश्वास हमारे लिए सर्वोपरि हैं।';

  @override
  String get thankYouText =>
      'Omi के एक मूल्यवान उपयोगकर्ता होने के लिए धन्यवाद। यदि आपके कोई प्रश्न या चिंताएं हैं, तो team@basedhardware.com पर हमसे संपर्क करें।';

  @override
  String get knowledgeGraphDeleteDescription =>
      'यह सभी व्युत्पन्न नॉलेज ग्राफ डेटा (नोड्स और कनेक्शन) को हटा देगा। आपकी मूल यादें सुरक्षित रहेंगी। ग्राफ समय के साथ या अगले अनुरोध पर पुनर्निर्मित होगा।';

  @override
  String get howPeopleWorks =>
      'एक बार व्यक्ति बन जाने के बाद, आप बातचीत के ट्रांसक्रिप्ट में जा सकते हैं और उन्हें उनके संबंधित सेगमेंट असाइन कर सकते हैं, इस तरह Omi उनकी आवाज़ को भी पहचान पाएगा!';

  @override
  String get buildAndShareYourCustomApp => 'अपना कस्टम ऐप बनाएं और साझा करें';

  @override
  String get onboardingChooseYourPreference => 'अपनी पसंद चुनें';

  @override
  String get onboardingGrantRequiredAccess => 'आवश्यक पहुँच प्रदान करें';

  @override
  String get apiEnvironmentDescription => 'कनेक्ट करने के लिए सर्वर चुनें';

  @override
  String get phoneCallsUpsellFeature4 => 'आपकी कॉल निजी और सुरक्षित रहती हैं';

  @override
  String get omisStorageDesc =>
      'जब आपका Omi फ़ोन से कनेक्ट नहीं होता, तो यह ऑडियो को अपनी बिल्ट-इन मेमोरी में स्टोर करता है। आप कभी कोई रिकॉर्डिंग नहीं खोएंगे।';

  @override
  String get permissionsSetupDescription => 'कुछ अनुमतियाँ सक्षम करें ताकि Omi अपना जादू दिखा सके।';

  @override
  String get architectSubtitle => 'पावर-यूजर AI — हज़ारों चैट + एजेंटिक ऑटोमेशन';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$total में से $current';
  }

  @override
  String get newestFirst => 'सबसे नई पहले';

  @override
  String get backgroundModeNote => 'फ़िलहाल केवल Omi डिवाइस के साथ काम करता है और इसे लगातार बेहतर बनाया जा रहा है।';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'रिकॉर्ड नहीं हुआ ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'पिछले दो दिनों की आवाज़ों की एक झटपट जाँच';

  @override
  String transcriptionsPendingCount(int count) {
    return 'लंबित ट्रांसक्रिप्शन $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi ऑडियो नहीं भेज रहा है — फिर से कनेक्ट करने के लिए टैप करें';

  @override
  String get capturePendantDisconnectedDetail =>
      'आपके पेंडेंट का इस फ़ोन से कनेक्शन टूट गया। पेंडेंट चालू और पास होने पर Omi अपने आप फिर से कनेक्ट हो जाएगा। इससे पहले रिकॉर्ड की गई हर चीज़ सुरक्षित है।';

  @override
  String get capturePendantDisconnectedShort => 'Omi अपने आप फिर से कनेक्ट हो जाएगा';

  @override
  String pinPersonSubtitle(String name) {
    return '$name को रखें, और अपनी बातचीत में उनके होने की उम्मीद रखें';
  }

  @override
  String get pinPersonHonestLine => 'मिलती-जुलती आवाज़ों का मिलान करने से पहले Omi पूछता है।';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return '\"हाँ\" से $name पर भरोसा बढ़ता है।';
  }

  @override
  String get localCopiesSection => 'लोकल कॉपियाँ';

  @override
  String get forYou => 'आपके लिए';

  @override
  String get stopThese => 'इन्हें रोकें';

  @override
  String get addToTasks => 'टास्क में जोड़ें';

  @override
  String get showInTranscript => 'ट्रांसक्रिप्ट में दिखाएँ';

  @override
  String tentativeTaskDueDate(String date) {
    return 'संभावित समय-सीमा $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'अनुमानित समय-सीमा $date';
  }

  @override
  String get openTask => 'टास्क खोलें';

  @override
  String get completeTask => 'टास्क पूरा करें';

  @override
  String get reopenTask => 'टास्क फिर खोलें';

  @override
  String get addingToTasks => 'टास्क में जोड़ा जा रहा है';

  @override
  String get taskAddedToTasks => 'कार्य बनाया गया';

  @override
  String get completedStatus => 'पूर्ण';

  @override
  String get notCompletedStatus => 'लंबित';

  @override
  String get referralAffiliate => 'एफ़िलिएट प्रोग्राम';

  @override
  String get referralCampaignTerms =>
      'दोस्तों को Omi डिवाइस पर 10% छूट मिलती है। पहले 2 दोस्तों की खरीद से 2 महीने Pro और अगले 3 से 3 महीने और मिलते हैं। अधिकतम 5 दोस्त और कुल 5 महीने।';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months महीने Pro · $count/$target खरीद';
  }

  @override
  String get referralClaim => 'इनाम लें';

  @override
  String referralClaimed(int months) {
    return '$months महीने Pro लिए गए';
  }

  @override
  String get referralRewardPending => 'आपकी सशुल्क सदस्यता समाप्त होने तक इनाम सुरक्षित है।';

  @override
  String get referralCampaignTitle => 'Omi की सिफारिश करें। मुफ़्त Pro पाएं।';

  @override
  String get referralCampaignSubtitle => 'उनके लिए Omi पर 10% छूट। आपके लिए 5 महीने तक Pro।';

  @override
  String get referralShareInvite => 'आमंत्रण शेयर करें';

  @override
  String get referralYourRewards => 'आपके इनाम';

  @override
  String get referralRewardFirstTitle => '2 महीने का Pro';

  @override
  String get referralRewardFirstDetail => 'जब 2 दोस्त Omi खरीदें';

  @override
  String get referralRewardSecondTitle => '3 और महीने';

  @override
  String get referralRewardSecondDetail => 'जब 3 और दोस्त खरीदें';

  @override
  String get referralClaimShort => 'पाएं';

  @override
  String get paymentDeclinedTitle => 'आपका कार्ड अस्वीकार हो गया';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'कार्ड अपडेट करें, या $plan वापस पाएं $price प्रति माह में';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'आपका $yearly का वार्षिक भुगतान नहीं हो सका। $date को या उसके बाद हम आपको $monthly प्रति माह वाले मासिक प्लान पर ले जाएंगे। वार्षिक प्लान पर बने रहने के लिए अपना कार्ड अपडेट करें, या $settings में रद्द करें।';
  }

  @override
  String get monthlyMoveTitle => 'अब आप मासिक प्लान पर हैं';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date को $price चार्ज किया गया और यह हर महीने रिन्यू होता है। $settings में रद्द करें। रिफंड के लिए $email पर लिखें।';
  }

  @override
  String get trialChargeDeclinedMessage => 'आपका Omi प्लान शुरू नहीं हुआ। इसे चालू करने के लिए अपना कार्ड अपडेट करें।';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return '$plan जारी रखने के लिए कार्ड अपडेट करें';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return '$plan वापस पाने के लिए कार्ड अपडेट करें';
  }

  @override
  String get hasLinkedTasksLabel => 'लिंक किए गए कार्य हैं';

  @override
  String get hasTasksFilter => 'कार्य वाले';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'अपडेट इंस्टॉल नहीं हुआ। आपका पेंडेंट मौजूदा फ़र्मवेयर ($version) पर काम कर रहा है। अपडेट दोबारा आज़माने के बजाय कृपया सपोर्ट से संपर्क करें।';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'मासिक पर स्विच करें';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price प्रति माह';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return '$yearly के बकाया सालाना शुल्क की जगह लेता है। हर महीने रिन्यू होता है। कभी भी रद्द करें।';
  }

  @override
  String get monthlySwitchDeclined => 'भुगतान अस्वीकार हुआ। आपका प्लान नहीं बदला।';

  @override
  String get monthlySwitchUnavailable => 'अभी स्विच उपलब्ध नहीं है। इसके बजाय कार्ड अपडेट करें।';

  @override
  String get monthlySwitchDoneTitle => 'अब आप मासिक प्लान पर हैं';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'आज $price का भुगतान हुआ। हर महीने रिन्यू होता है।';
  }

  @override
  String get processingDeleteScopeChanged => 'प्रोसेसिंग की सूची बदल गई है। सूची देखें और फिर कोशिश करें।';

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
      other: '$limitString मुफ़्त मिनट',
      one: '$limitString मुफ़्त मिनट',
    );
    return '$usedString/$_temp0 इस्तेमाल हुए';
  }

  @override
  String freeMinutesResets(String date) {
    return '$date को रीसेट';
  }

  @override
  String get freeCapBody => 'आपका मुफ़्त क्लाउड ट्रांसक्रिप्शन फ़िलहाल रुका हुआ है।';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'असीमित क्लाउड ट्रांसक्रिप्शन';

  @override
  String get freeCapProAccuracy => 'सबसे अच्छी सटीकता';

  @override
  String get freeCapProWaiting => 'आपकी प्रतीक्षारत रिकॉर्डिंग ट्रांसक्राइब करता है';

  @override
  String get planChoiceRowTitle => 'चुनें कि ट्रांसक्रिप्शन कैसे जारी रखें';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro या इस फ़ोन पर';

  @override
  String get freeCapPhoneSubtitle => 'मुफ़्त। जब तक आप वापस न बदलें, चालू रहता है।';

  @override
  String get transcribingOnThisPhone => 'इस फ़ोन पर ट्रांसक्राइब हो रहा है';

  @override
  String get getPro => 'Pro लें';

  @override
  String get unlock => 'अनलॉक करें';

  @override
  String get transcribeWith => 'इससे ट्रांसक्राइब करें';

  @override
  String get omiCloud => 'Omi क्लाउड';

  @override
  String get thisPhone => 'यह फ़ोन';

  @override
  String get onDeviceReady => 'तैयार';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return '$left/$limit मिनट बाकी · $date को रीसेट';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes क्लाउड मिनट उपलब्ध';
  }

  @override
  String get switchBack => 'वापस बदलें';

  @override
  String get setUpThisPhone => 'यह फ़ोन सेट अप करें';

  @override
  String get speechRecognition => 'वाक् पहचान';

  @override
  String get audioStaysOnPhone => 'ऑडियो आपके फ़ोन पर ही रहता है';

  @override
  String onDeviceModelDownloadSize(int size) {
    return '$size MB डाउनलोड';
  }

  @override
  String get downloadNow => 'अभी डाउनलोड करें';

  @override
  String get onWifiLater => 'बाद में Wi-Fi पर';

  @override
  String get conversationWritingSummary => 'आपका सारांश लिखा जा रहा है…';

  @override
  String get onTheWayServerWork => 'सर्वर द्वारा बताया गया काम';

  @override
  String get finishNothingToProcess => 'अभी प्रोसेस करने के लिए कुछ नहीं है।';

  @override
  String get finishStillProcessing => 'अभी प्रोसेस हो रहा है। यह होम पर दिखेगा।';

  @override
  String get finishBackToHome => 'होम पर वापस जाएं';

  @override
  String get conversationSummaryWhenItEnds => 'यह बातचीत खत्म होने पर सारांश';

  @override
  String get deviceUploadsWaitingOnServer => 'सर्वर पर प्रतीक्षारत अपलोड';

  @override
  String get syncSectionUploaded => 'अपलोड हो गईं';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'आपका ऑडियो आपके डिवाइस या फ़ोन पर सुरक्षित है';

  @override
  String conversationSummaryThrough(String time) {
    return '$time तक का सारांश';
  }

  @override
  String get conversationRecentTranscript => 'हालिया ट्रांसक्रिप्ट';

  @override
  String get finishAlreadySaved => 'पहले ही सहेजा जा चुका है। यह होम पर है।';

  @override
  String get finishAudioNotReceived => 'ऑडियो अभी रास्ते में है।';

  @override
  String get finishFailedOffline => 'अनुरोध पूरा नहीं हो सका। आपका ऑडियो सुरक्षित है।';

  @override
  String get finishFailed => 'अनुरोध पूरा नहीं हो सका। आपका ऑडियो सुरक्षित है।';

  @override
  String get micBlockedCannotRecord => 'रिकॉर्ड करने के लिए माइक को अनुमति दें।';

  @override
  String get couldNotStartRecording => 'रिकॉर्डिंग शुरू नहीं हो सकी।';

  @override
  String get restorePurchasesFailed => 'आपका प्लान जांचा नहीं जा सका।';

  @override
  String get firmwareCheckFailed => 'अपडेट की जांच नहीं हो सकी।';

  @override
  String get conversationStillPublic => 'यह अभी भी लिंक से साझा किया गया है।';

  @override
  String get goalSaveFailed => 'आपका लक्ष्य सहेजा नहीं जा सका।';

  @override
  String get goalDeleteFailed => 'हटाया नहीं जा सका। लक्ष्य वापस आ गया है।';

  @override
  String get goalsLoadFailed => 'आपके लक्ष्य लोड नहीं हो सके।';

  @override
  String get missingTargetEndedRecording => 'यह रिकॉर्डिंग समाप्त हो चुकी है।';

  @override
  String get missingTargetMemory => 'यह याद अब मौजूद नहीं है।';

  @override
  String get missingTargetTask => 'यह कार्य अब मौजूद नहीं है।';

  @override
  String get missingTargetConversation => 'यह बातचीत नहीं खोली जा सकी।';

  @override
  String get couldNotRefreshConversations => 'रिफ्रेश नहीं हो सका।';

  @override
  String get connectDeviceForOfflineSync => 'सिंक करने के लिए अपना Omi कनेक्ट करें।';

  @override
  String get useDifferentAccountMessage => 'आप साइन आउट हो जाएंगे, और इस फ़ोन की Omi सेटिंग्स रीसेट हो जाएंगी।';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'चश्मा नहीं मिला। क्या वह चालू है?';

  @override
  String get couldNotMoveTask => 'कार्य को दूसरी जगह नहीं ले जाया जा सका।';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'हटा दिया गया। $count लॉक किए गए कार्य रखे गए।',
      one: 'हटा दिया गया। 1 लॉक किया गया कार्य रखा गया।',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'यह बदलाव सहेजा नहीं जा सका।';

  @override
  String get couldNotLoadNotificationSettings => 'आपकी सेटिंग्स लोड नहीं हो सकीं।';

  @override
  String get waitForOmiToFinish => 'Omi के पूरा होने तक इंतज़ार करें।';

  @override
  String get voiceNoteTooShort => 'बहुत छोटा है। रिकॉर्ड करने के लिए दबाकर रखें।';

  @override
  String get submitAppMissingFields => 'सबमिट करने के लिए नाम, विवरण, इमेज, श्रेणी और क्षमता जोड़ें।';

  @override
  String get appSetupNotFinished => 'सेटअप अभी पूरा नहीं हुआ है।';

  @override
  String get finishNothingKeptTitle => 'रखने के लिए कुछ नहीं';

  @override
  String get submitAppFinishDetails => 'सबमिट करने के लिए ऊपर क्षमता और कीमत की जानकारी पूरी करें।';

  @override
  String get finishNothingNew => 'अभी कुछ नया नहीं है।';

  @override
  String get takingLongerThanUsual => 'आम से ज़्यादा समय लग रहा है। यह होम पर आ जाएगा।';

  @override
  String get couldNotCheckOnIt => 'इसे जांचा नहीं जा सका। फिर से कोशिश करें।';

  @override
  String get upgradeToOpenThisOne => 'इसे खोलने के लिए अपग्रेड करें।';

  @override
  String get missingTargetConversationGone => 'यह बातचीत हटा दी गई है।';

  @override
  String get cantConnectRightNow => 'अभी कनेक्ट नहीं किया जा सकता।';

  @override
  String get loadOlderFailed => 'पुराने आइटम लोड नहीं हो सके। फिर से कोशिश करने के लिए टैप करें।';

  @override
  String listeningWithDuration(String duration) {
    return 'सुन रहा है · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'बदलने से पहले इसके समाप्त होने का इंतज़ार करें।';

  @override
  String get finishedSummaryReady => 'सारांश तैयार है';

  @override
  String get writingSummaryStatus => 'सारांश लिखा जा रहा है…';

  @override
  String get stillWorkingOnIt => 'अभी भी इस पर काम चल रहा है।';

  @override
  String get deviceReadyToUse => 'उपयोग के लिए तैयार';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'इस अपडेट के लिए आपके डिवाइस का फ़र्मवेयर बहुत पुराना है। डिवाइस अपडेट करने में मदद के लिए सहायता टीम से संपर्क करें।';

  @override
  String get firmwareUpdateAppRequired =>
      'इस फ़र्मवेयर अपडेट के लिए Omi ऐप के नए संस्करण की ज़रूरत है। अपने ऐप स्टोर से ऐप अपडेट करें, फिर दोबारा जाँचें।';

  @override
  String get quietPayerTitle => '5 दिनों से कोई रिकॉर्डिंग नहीं';

  @override
  String get quietPayerMessage => 'अपना Omi जांचें।';

  @override
  String get quietPayerCheck => 'जांचें';

  @override
  String get playManageSubscription => 'सदस्यता प्रबंधित करें';

  @override
  String get playBilledByGoogle => 'Google Play द्वारा बिल किया जाता है';

  @override
  String get playPurchasePending => 'आपका भुगतान लंबित है। Google Play की पुष्टि होते ही Omi Pro शुरू होगा।';

  @override
  String get playRestoreOtherSignIn =>
      'आपका Omi Pro दूसरे खाते में है। खरीदारी वाले खाते से साइन इन करें या सहायता टीम से संपर्क करें।';

  @override
  String get playRestoreUnavailable =>
      'आपकी खरीदारी की पुष्टि नहीं हो सकी। फिर कोशिश करें या सहायता टीम से संपर्क करें।';

  @override
  String get playRestoreSwitch => 'खाता बदलें';

  @override
  String get playRestoreSupport => 'सहायता से संपर्क करें';

  @override
  String get playPurchaseOtherAccount => 'यह Google Play खरीदारी किसी दूसरे Omi खाते की है।';

  @override
  String get playPurchaseNotConfirmed => 'हम अभी आपकी खरीदारी की पुष्टि नहीं कर सके। हम अपने आप फिर कोशिश करेंगे।';

  @override
  String get playRenewalTerms =>
      'रद्द करने तक दिखाई गई कीमत पर अपने आप नवीनीकृत होता है। Google Play में कभी भी प्रबंधित या रद्द करें।';

  @override
  String get playPaidAppUnavailable => 'Android पर उपलब्ध नहीं';

  @override
  String get pageNotAvailableInApp => 'यह पेज ऐप में उपलब्ध नहीं है।';

  @override
  String get shopOrderPlacedCheckEmail => 'ऑर्डर हो गया। पुष्टि के लिए अपना ईमेल देखें।';

  @override
  String get prepaidCodeOnlyEntry => 'प्रीपेड कोड इस्तेमाल करें';

  @override
  String get prepaidCodeOnlyDiscountError => 'यहाँ केवल पूरी तरह से पहले भुगतान किए गए कोड इस्तेमाल किए जा सकते हैं।';

  @override
  String get prepaidCodeEntry => 'कोड है?';

  @override
  String get prepaidCodeTitle => 'कोड रिडीम करें';

  @override
  String get prepaidCodeFieldHint => 'अपना कोड दर्ज करें';

  @override
  String get prepaidCodeRedeem => 'रिडीम करें';

  @override
  String get prepaidCodeRedeemed => 'कोड रिडीम हो गया';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'यह कोड मान्य नहीं है। जांचें और फिर से कोशिश करें।',
        'used': 'यह कोड पहले ही इस्तेमाल हो चुका है।',
        'expired': 'इस कोड की अवधि समाप्त हो गई है।',
        'hasPlan': 'आपके पास पहले से एक प्लान है। आपका कोड इस्तेमाल नहीं हुआ। प्लान खत्म होने के बाद इसे रिडीम करें।',
        'notPrepaid': 'यह कोड यहां रिडीम नहीं हो सकता। प्लान चुनते समय इसका इस्तेमाल करें।',
        'notEligible': 'यह कोड इस खाते पर इस्तेमाल नहीं हो सकता।',
        'rateLimited': 'बहुत ज़्यादा कोशिशें। बाद में फिर कोशिश करें।',
        'other': 'कुछ गलत हो गया। कृपया फिर से कोशिश करें।',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'omi.me के ज़रिए बिल किया जाता है। यहाँ कभी भी रद्द करें।';

  @override
  String get playStripeBilledOnWebShort => 'omi.me के ज़रिए बिल किया जाता है।';

  @override
  String playStripePlanPaused(String plan) {
    return 'आपका $plan प्लान रुका हुआ है।';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'आपका डिवाइस पहले से ही नवीनतम समर्थित फर्मवेयर संस्करण पर है';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'पहले अपनी रिकॉर्डिंग सिंक करें';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'कुछ रिकॉर्डिंग अभी भी आपके डिवाइस पर हैं। उन्हें आपके फ़ोन पर सिंक होने दें, फिर अपडेट शुरू करें।';

  @override
  String get deleteFromServerTitle => 'हर जगह से हटाएं?';

  @override
  String get deleteFromServerMessage =>
      'यह रिकॉर्डिंग अपलोड हो गई है लेकिन अभी तक ट्रांसक्राइब नहीं हुई है। इसे हटाने से Omi के सर्वर पर मौजूद कॉपी भी हमेशा के लिए मिट जाएगी, इसलिए यह कभी ट्रांसक्राइब नहीं होगी। इसे पूर्ववत नहीं किया जा सकता।';

  @override
  String get deletedRecordingAlreadyTranscribed =>
      'पहले ही ट्रांसक्राइब हो चुकी है। इसे हटाने के लिए इसकी बातचीत हटाएं।';

  @override
  String get deletedRecordingWillBeProcessed =>
      'इस रिकॉर्डिंग की प्रोसेसिंग जारी रहेगी। बातचीत दिखने पर आप उसे हटा सकते हैं।';

  @override
  String get deleteRecordingKeepsConversation =>
      'यहाँ हटाने से फ़ोन की कॉपी हट जाती है। जिन रिकॉर्डिंग का लिप्यंतरण हो चुका है, उनकी बातचीत बनी रहेगी।';

  @override
  String get batteryRestartToRefresh => 'रीफ़्रेश करने के लिए Omi पुनः प्रारंभ करें';

  @override
  String get transcriptHoldLineHint => 'कौन बोल रहा है, उसका नाम देने के लिए किसी पंक्ति को दबाकर रखें।';

  @override
  String get experimentalDesign => 'प्रायोगिक डिज़ाइन';

  @override
  String get experimentalDesignDescription => 'रिलीज़ से पहले नया डिज़ाइन आज़माएँ।';

  @override
  String get endConversationShort => 'समाप्त';

  @override
  String get storageUploadedTitle => 'पहले ही अपलोड हो चुका है';

  @override
  String get storageUploadedSubtitle => 'ट्रांसक्राइब हो चुका है। फ़ोन कॉपी हटाने से कुछ नहीं खोया जाएगा।';

  @override
  String get storageFreeUpSpace => 'जगह खाली करें';

  @override
  String get storageNotUploadedTitle => 'अभी तक अपलोड नहीं हुआ';

  @override
  String get storageNotUploadedWarning => 'हटाने से यह ऑडियो हमेशा के लिए खो जाएगा।';

  @override
  String get storageDeleteEverything => 'सब कुछ हटाएं';

  @override
  String storageFreeUpTitle(String duration) {
    return '$duration जगह खाली करें?';
  }

  @override
  String get storageFreeUpMessage =>
      'ट्रांसक्राइब हो चुके ऑडियो की इस फ़ोन वाली कॉपी हटा दी जाएगी। आपकी बातचीत बनी रहेगी।';

  @override
  String get storageDeletePendingMessage =>
      'यह ऑडियो अपलोड नहीं हुआ है, इसलिए इसे वापस नहीं पाया जा सकता। हटाने के दौरान सिंकिंग रुक जाती है।';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'पूरे $duration का ऑडियो हटाएं?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'इसमें $duration ऑडियो शामिल है जो अपलोड नहीं हुआ और वापस नहीं आ सकता। हटाने के दौरान सिंकिंग रुक जाती है।';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'इस फ़ोन पर सेव की गई सभी रिकॉर्डिंग हटा दी जाएंगी। आपकी बातचीत बनी रहेगी।';

  @override
  String get storageClearStopping => 'सिंक रोका जा रहा है…';

  @override
  String storageClearDeleting(String progress) {
    return 'हटाया जा रहा है… $progress';
  }

  @override
  String get storageClearVerifying => 'जांचा जा रहा है कि क्या बचा है…';

  @override
  String storageClearDone(String duration) {
    return '$duration हटा दिया गया';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return '$deleted हटा दिया गया। $remaining हटाया नहीं जा सका।';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration अभी भी आपके Omi पर है। इसे कनेक्ट करें और पुनः प्रयास करें।';
  }

  @override
  String get storageClearFailed => 'हटाया नहीं जा सका। पुनः प्रयास करें।';

  @override
  String get syncDetailsBeingChecked => 'सेव की गई बातचीत की बैकअप कॉपी';

  @override
  String get consentPromisesTitle => 'आपकी बातचीत आपकी ही रहती है';

  @override
  String get consentPromiseEncrypted => 'भेजते और सेव करते समय डेटा एन्क्रिप्टेड रहता है।';

  @override
  String get consentPromiseOpenSource => 'Omi ओपन सोर्स है, इसलिए कोई भी देख सकता है कि यह क्या करता है।';

  @override
  String get consentPromiseDeleteAnytime => 'आप जब चाहें कोई भी बातचीत या अपना सारा डेटा हटा सकते हैं।';

  @override
  String get consentPromiseNoTraining => 'हमारे AI पार्टनर आपकी बातचीत से अपने मॉडल को ट्रेन नहीं करते।';

  @override
  String get permissionPrimingBlocked =>
      'यह सेटिंग बंद है। इसका इस्तेमाल करने के लिए इसे फ़ोन की सेटिंग में चालू करें।';

  @override
  String get permissionPrimingNotificationsTitle => 'आपके फ़ॉलो-अप तैयार होते ही पाएँ';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi बातचीत के सारांश, काम के रिमाइंडर और आपके ऐप्स के जवाब भेजता है। आप इसे कभी भी सेटिंग में बदल सकते हैं।';

  @override
  String get permissionPrimingNotificationsCta => 'नोटिफ़िकेशन की अनुमति दें';

  @override
  String get permissionPrimingNotificationsSample => 'Sam के साथ आपकी बातचीत: भेजने के लिए 3 फ़ॉलो-अप';

  @override
  String get permissionPrimingLocationTitle => 'याद रखें कि बातें कहाँ हुई थीं';

  @override
  String get permissionPrimingLocationBody =>
      'Omi आपकी लोकेशन का उपयोग करके यह नोट करता है कि बातचीत कहाँ हुई, और AI तथा वेब सर्च की मदद से चैट में स्थानीय जवाब (जैसे मौसम और आस-पास की जगहें) देता है। आप इसे कभी भी सेटिंग्स में बदल सकते हैं।';

  @override
  String get permissionPrimingLocationCta => 'लोकेशन की अनुमति दें';

  @override
  String get permissionPrimingLocationSample => 'Sam के साथ कॉफ़ी · डाउनटाउन';

  @override
  String get permissionPrimingBackgroundTitle => 'Omi को बैकग्राउंड में काम करते रहने दें';

  @override
  String get pairingHavingTrouble => 'कोई समस्या आ रही है?';

  @override
  String get pairingHoldCloseTitle => 'Omi को फ़ोन के पास रखें';

  @override
  String get pairingLookingForOmi => 'आपका Omi ढूँढ रहे हैं…';

  @override
  String get pairingConnecting => 'कनेक्ट हो रहा है…';

  @override
  String get pairingConnected => 'कनेक्ट हो गया';

  @override
  String get pairingClosedCheckLight => 'कोई लाइट नहीं? इसे चालू करने के लिए बटन एक बार दबाएं।';

  @override
  String get pairingClosedCheckCharge => 'अब भी लाइट नहीं? इसे कुछ मिनट चार्ज करें।';

  @override
  String get pairingClosedCheckNear => 'अपने डिवाइस को फ़ोन के पास रखें, फिर दोबारा कोशिश करें।';

  @override
  String get pairingPickerClosed => 'कोई डिवाइस नहीं चुना गया।';

  @override
  String get pairingReadyTitle => 'आपका Omi तैयार है';

  @override
  String get firstMemoryListeningDevice => 'आपके Omi से सुन रहा है';

  @override
  String get firstMemoryListeningPhone => 'आपके फ़ोन से सुन रहा है';

  @override
  String get firstMemoryMicrophoneNeeded => 'आपकी आवाज़ सुनने के लिए Omi को माइक्रोफ़ोन चाहिए।';

  @override
  String get firstMemoryAllowMicrophone => 'माइक्रोफ़ोन की अनुमति दें';

  @override
  String get firstMemoryCouldNotStart => 'Omi सुनना शुरू नहीं कर पाया। आप अभी इस चरण को छोड़ सकते हैं।';

  @override
  String get firstMemoryFreeTalkTitle => 'Omi को अपने हफ़्ते के बारे में बताएँ';

  @override
  String get firstMemoryFreeTalkDevice => 'बस बोलें। आपका Omi पहले से सुन रहा है, बटन दबाने की ज़रूरत नहीं।';

  @override
  String get firstMemoryFreeTalkPhone => 'बस बोलें। फ़िलहाल Omi आपके फ़ोन से सुन रहा है।';

  @override
  String get firstMemoryFreeTalkHints =>
      'जैसे: आप किस काम पर लगे हैं, मनोरंजन के लिए क्या करते हैं या इस हफ़्ते किससे मिलेंगे।';

  @override
  String get firstMemoryTranscriptPlaceholder => 'बोलते समय आपके शब्द यहाँ दिखेंगे।';

  @override
  String get pairingAddDevice => 'डिवाइस जोड़ें';

  @override
  String get pairingAddDeviceHint => 'अपना डिवाइस चालू करके फ़ोन के पास रखें, फिर डिवाइस जोड़ें पर टैप करें।';

  @override
  String get pairingLookingForDevice => 'आपका डिवाइस ढूँढ रहे हैं…';

  @override
  String get pairingConnectFailed =>
      'कनेक्ट नहीं हो पाया। जाँचें कि बत्ती लाल है और डिवाइस आपके फ़ोन के पास है, या कोई दूसरा डिवाइस चुनें।';

  @override
  String get pairingPickerUnavailable => 'कनेक्ट करना शुरू नहीं किया जा सका। थोड़ी देर बाद फिर से प्रयास करें।';

  @override
  String get pairingSetupFailed => 'सेटअप पूरा नहीं हुआ। डिवाइस को फ़ोन के पास रखें और फिर कोशिश करें।';

  @override
  String get deviceOnboardingSkipStep => 'यह चरण छोड़ें';

  @override
  String get voiceProfileNotesOnTheWay => 'आपके नोट्स होम पर आ रहे हैं';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi अभी बातचीत रिकॉर्ड कर रहा है। होम में सबसे ऊपर उसे खोलें और “बातचीत समाप्त करें” पर टैप करें, फिर Omi को अपनी आवाज़ सिखाने के लिए वापस आएँ।';

  @override
  String playbackSkipBack(String seconds) {
    return '$seconds सेकंड पीछे';
  }

  @override
  String playbackSkipForward(String seconds) {
    return '$seconds सेकंड आगे';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'बोलने का समय $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return '$time पर क्लिप चलाएं';
  }

  @override
  String get speakerClipStop => 'क्लिप रोकें';

  @override
  String playbackSpeedChange(String speed) {
    return 'गति $speed पर बदलें';
  }

  @override
  String get deviceCatchUpFromOmi => 'आपके Omi से';

  @override
  String get deviceNotUploading => 'अपलोड नहीं हो रहा';

  @override
  String get deviceSafeOnPhone => 'इस फ़ोन पर सुरक्षित';

  @override
  String deviceUploadingQueue(String duration) {
    return '$duration अपलोड हो रहा है';
  }

  @override
  String get onTheWayMovingFromOmi => 'आपके Omi से इस फ़ोन पर ऑडियो आ रहा है। ऑडियो पहुँचते ही बातचीत पूरी होती जाएगी।';

  @override
  String get uploadsNotGoingThrough => 'अपलोड नहीं हो पा रहे';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग इस फ़ोन पर सुरक्षित हैं। Omi अपने आप फिर कोशिश करता रहेगा।',
      one: '1 रिकॉर्डिंग इस फ़ोन पर सुरक्षित है। Omi अपने आप फिर कोशिश करता रहेगा।',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'अपलोड नहीं हो सका';

  @override
  String get localAudioKeepRecent => 'पिछले 7 दिन';

  @override
  String get localAudioKeepAlways => 'हमेशा';

  @override
  String get localAudioKeepRecentSubtitle => 'हाल की बातचीत तुरंत चलती है। अधिकतम 2 GB।';

  @override
  String get localAudioKeepAlwaysSubtitle => 'हर रिकॉर्डिंग इस फ़ोन पर रहती है।';

  @override
  String get syncCardNoNewRecordings => 'सिंक करने के लिए कोई नई रिकॉर्डिंग नहीं';

  @override
  String get deviceAlsoCatchingUp => 'आपके Omi से आ रहा है';

  @override
  String localAudioKeepDays(int days) {
    return '$days दिन';
  }

  @override
  String get localAudioKeepUntilDeleted => 'जब तक आप इसे हटाएँ';

  @override
  String get localAudioKeepCurrentSubtitle => 'आपकी मौजूदा सेटिंग। इसे बदलने के लिए नीचे कोई विकल्प चुनें।';

  @override
  String get localAudioKeepRecentConfirmTitle => 'सिर्फ़ पिछले 7 दिन रखें?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      '7 दिन से पुराना ऑडियो इस फ़ोन से हटा दिया जाएगा। आपकी बातचीत बनी रहेगी और Omi के क्लाउड में रखा ऑडियो भी वहीं रहेगा।';

  @override
  String get localAudioKeepRecentConfirmAction => 'पुराना ऑडियो हटाएँ';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग प्रतीक्षा पर हैं',
      one: '1 रिकॉर्डिंग प्रतीक्षा पर है',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'सुरक्षित रखी गई · पढ़ने के लिए अनलॉक करें';

  @override
  String get homeLockedSubtitleNoPlans => 'सुरक्षित हैं · प्रोसेसिंग रुकी हुई है';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count पुराने नोट',
      one: '1 पुराना नोट',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => '30 दिन से ज़्यादा पुराना · हटाया नहीं गया';

  @override
  String get olderNotesTitle => '30 दिन से ज़्यादा पुराने';

  @override
  String get olderNotesPlan => 'मुफ़्त प्लान पिछले 30 दिनों के नोट दिखाता है। Pro पुराने नोट फिर से दिखाता है।';

  @override
  String get freeHistoryNoticeTitle => 'पुराने नोट के लिए Pro चाहिए होगा';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return '$date से मुफ़्त प्लान पिछले $days दिनों के नोट दिखाएगा। पुराने नोट छिपाए जाते हैं, हटाए नहीं जाते। Pro उन सभी को फिर से दिखाता है। आप कभी भी सेटिंग में $page से सब कुछ एक्सपोर्ट कर सकते हैं।';
  }

  @override
  String olderNotesSafe(String page) {
    return 'कुछ भी हटाया नहीं गया है। आप सेटिंग में $page से सब कुछ एक्सपोर्ट कर सकते हैं।';
  }

  @override
  String get homeTakingLonger => 'सामान्य से ज़्यादा समय लग रहा है';

  @override
  String get homeFinishingOpensWhenReady => 'तैयार होते ही खुल जाएगी';

  @override
  String get activityOnThisPhone => 'इस फ़ोन पर';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'इस फ़ोन पर $count रिकॉर्डिंग किस खाते से की गईं, इसका पता नहीं चला। ये इसी फ़ोन पर रहेंगी।',
      many: 'इस फ़ोन पर $count रिकॉर्डिंग किस खाते से की गईं, इसका पता नहीं चला। ये इसी फ़ोन पर रहेंगी।',
      few: 'इस फ़ोन पर $count रिकॉर्डिंग किस खाते से की गईं, इसका पता नहीं चला। ये इसी फ़ोन पर रहेंगी।',
      one: 'इस फ़ोन पर $count रिकॉर्डिंग किस खाते से की गई, इसका पता नहीं चला। यह इसी फ़ोन पर रहेगी।',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग, केवल इस फ़ोन पर सहेजी गईं',
      one: '1 रिकॉर्डिंग, केवल इस फ़ोन पर सहेजी गई',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'सभी ट्रांसक्राइब करें';

  @override
  String homeRowCouldNotFinish(String title) {
    return '“$title” पूरा नहीं हो सका';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'एक बातचीत पूरी नहीं हो सकी';

  @override
  String get homeRecordingCouldNotSend => 'एक रिकॉर्डिंग नहीं भेजी जा सकी';

  @override
  String get cancelCheckMyOmi => 'मेरा Omi जांचें';

  @override
  String get firstMemoryKeepTalking => 'बोलते रहें…';

  @override
  String get firstMemoryGotYourVoice => 'आपकी आवाज़ पहचान ली';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/माह';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return '$percent% की बचत करें';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'सहेजा गया। नई बातचीत शुरू हुई।';

  @override
  String get deviceOnboardingDoubleTapMute => 'म्यूट / अनम्यूट';

  @override
  String get pairingWakeStepPress => 'बटन को तब तक दबाए रखें, जब तक Omi वाइब्रेट न करे।';

  @override
  String get pairingWakeStepLight =>
      'लाल बत्ती देखें; यह लगातार जल सकती है या टिमटिमा सकती है। लाल बत्ती का मतलब है कि डिवाइस चालू है और पेयर होने के लिए तैयार है। बत्ती पहले से लाल है? तो सब तैयार है।';

  @override
  String get pairingWakeStepClose => 'इसे अपने फ़ोन के पास रखें, फिर जारी रखें पर टैप करें।';

  @override
  String get pairingChooseDifferentDevice => 'दूसरा डिवाइस चुनें';

  @override
  String get pairingStillConnecting => 'कनेक्ट हो रहा है… जाँचें कि बत्ती लाल है और डिवाइस आपके फ़ोन के ठीक पास है।';

  @override
  String get pairingSwitchingDevice => 'यह कनेक्शन समाप्त किया जा रहा है…';

  @override
  String get pairingHelpTitle => 'पेयर करने में मदद';

  @override
  String get pairingHelpLightTitle => 'बत्ती का मतलब';

  @override
  String get pairingHelpLightRed => 'लाल: चालू है और पेयर होने के लिए तैयार है';

  @override
  String get pairingHelpLightBlinking =>
      'टिमटिमाती लाल: चालू है और आपके फ़ोन द्वारा इसकी घड़ी सेट करने का इंतज़ार कर रहा है';

  @override
  String get pairingHelpLightBlue => 'नीली: आपके फ़ोन से कनेक्ट है';

  @override
  String get pairingHelpLightOff => 'बत्ती नहीं जल रही: डिवाइस बंद है या बैटरी खाली है। इसे कुछ मिनट चार्ज करें।';

  @override
  String get pairingHelpPowerTitle => 'चालू और बंद करना';

  @override
  String get pairingHelpTurnOn => 'चालू करें: बटन को तब तक दबाए रखें, जब तक Omi वाइब्रेट न करे।';

  @override
  String get pairingHelpTurnOff => 'बंद करें: बटन को 3 सेकंड तक दबाए रखें।';

  @override
  String get pairingHelpWaitAfterOff => 'अभी-अभी बंद किया? दोबारा चालू करने से पहले कुछ सेकंड इंतज़ार करें।';

  @override
  String get pairingHelpStillTitle => 'अब भी कनेक्ट नहीं हो रहा?';

  @override
  String get pairingHelpKeepClose => 'Omi को अपने फ़ोन के ठीक पास रखें और Bluetooth चालू रखें।';

  @override
  String get pairingHelpRestart => 'Omi को बंद करके फिर चालू करें, फिर दोबारा कोशिश करें।';

  @override
  String get pairingHelpOtherDevices => 'दूसरा डिवाइस इस्तेमाल कर रहे हैं? सभी समर्थित डिवाइस देखें';

  @override
  String get connectClaudeTitle => 'Claude कनेक्ट करें';

  @override
  String get connectClaudeStepCopy => 'हम Omi का सर्वर लिंक कॉपी करते हैं';

  @override
  String get connectClaudeStepAdd => 'इसे कस्टम कनेक्टर में पेस्ट करें';

  @override
  String get connectClaudeStepApprove => 'जोड़ें, फिर कनेक्ट करें पर टैप करें और Omi में साइन इन करें';

  @override
  String get connectClaudeStepRoutine => 'इसका नाम Omi रखें और हमने जो कॉपी किया है, उसे पेस्ट करें';

  @override
  String get connectClaudeStepApi => 'API, फिर बनाएँ पर टैप करें';

  @override
  String get connectClaudeStepToken => 'टोकन कॉपी करें, वापस आएँ और उसे पेस्ट करें';

  @override
  String get connectClaudePasteEmpty => 'पेस्ट करने के लिए कुछ नहीं है। पहले उसे Claude में कॉपी करें।';

  @override
  String get connectClaudeTokenMissing => 'यह टोकन नहीं है। उसे Claude में कॉपी करें और यहाँ पेस्ट करें।';

  @override
  String get connectClaudeRejected => 'Claude ने यह टोकन स्वीकार नहीं किया। Claude में नया बनाएँ और उसे पेस्ट करें।';

  @override
  String get connectClaudeStepLink => 'हो गया पर टैप करें, API लिंक कॉपी करें, वापस आएँ और उसे पेस्ट करें';

  @override
  String get connectClaudeLinkMissing => 'यह API लिंक नहीं है। उसे Claude में कॉपी करें और यहाँ पेस्ट करें।';

  @override
  String get connectClaudeOpen => 'लिंक कॉपी करें और Claude खोलें';

  @override
  String get disconnectClaude => 'Claude डिस्कनेक्ट करें';

  @override
  String get disconnectClaudeQuestion => 'Claude डिस्कनेक्ट करें?';

  @override
  String get disconnectClaudeMessage => 'Claude अब आपकी Omi यादें, बातचीत या कार्य नहीं पढ़ पाएगा।';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'अगर Claude OAuth Client ID मांगे, तो $clientId डालें और client secret खाली छोड़ दें।';
  }

  @override
  String get connectAiPromptGearHint => 'सेटिंग्स में कभी भी ChatGPT, Claude या अपने एजेंट कनेक्ट करें।';

  @override
  String get recapNotifyTitle => 'आपका दैनिक सारांश तैयार है';

  @override
  String get recapNotifyBody =>
      'Omi आपके दिन का सार बताता है: खास बातें, फैसले और काम। हर सारांश तैयार होते ही पाने के लिए नोटिफ़िकेशन चालू करें।';

  @override
  String get recapNotifyAllow => 'नोटिफ़िकेशन चालू करें';

  @override
  String get livePreviewLiveTextReason => 'बात करते समय अपने शब्दों को सामने आते देखें।';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'आज शुरू करने पर, पहला शुल्क लगभग $date को';
  }

  @override
  String get storageDeleteFromPhone => 'इस फ़ोन से हटाएं';

  @override
  String get storageDeleteFromOmi => 'अपने Omi से हटाएं';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'इस फ़ोन से $duration हटाएं?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'अपने Omi से $duration हटाएं?';
  }

  @override
  String get pairingYourDevices => 'आपके डिवाइस';

  @override
  String get pairingYourDevicesHint => 'जिस डिवाइस को कनेक्ट करना है, उस पर टैप करें।';

  @override
  String get pairingDeviceNearby => 'पास में';

  @override
  String get pairingDeviceNotNearby => 'पास में नहीं';

  @override
  String get pairingDeviceChecking => 'जाँच हो रही है…';

  @override
  String get pairingDeviceCurrent => 'वर्तमान डिवाइस';

  @override
  String get pairingDeviceCouldNotConnect => 'कनेक्ट नहीं हो सका';

  @override
  String get pairingDeviceOptions => 'डिवाइस के विकल्प';

  @override
  String get pairingRemoveDevice => 'Omi से हटाएँ';

  @override
  String get pairingRemoveDeviceFailed =>
      'यह डिवाइस नहीं हटाया जा सका। फिर से कोशिश करें या इसे सेटिंग्स > Omi > एक्सेसरीज़ में जाकर हटाएँ।';

  @override
  String get pairingPairNewDevice => 'नया डिवाइस पेयर करें';

  @override
  String get pairingNewDeviceHint =>
      'पहले कनेक्ट कर चुके हैं? ऊपर से चुनें। नए डिवाइस के लिए, उसे चालू करें और अपने फ़ोन के पास रखें।';

  @override
  String get voiceSetupTitle => 'Omi को आवाज़ें पहचानना सिखाएं';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total पूरे';
  }

  @override
  String get voiceSetupReadyTitle => 'आवाज़ पहचान चालू है';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Omi जिन आवाज़ों को पहचानता है: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'आपकी आवाज़';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi आपकी आवाज़ पहचानता है';

  @override
  String get voiceSetupOwnVoiceTodo => 'ताकि Omi आपको किसी और से न समझे';

  @override
  String get voiceSetupCloudAudio => 'क्लाउड ऑडियो';

  @override
  String get voiceSetupCloudAudioDone => 'रिकॉर्डिंग सेव होती हैं, ताकि Omi उनसे सीख सके';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi सेव की गई रिकॉर्डिंग से हर आवाज़ सीखता है';

  @override
  String get voiceSetupRemember => 'नाम बताए गए लोगों की आवाज़ें याद रखें';

  @override
  String get voiceSetupRememberDone => 'Omi आपके नाम बताए हर व्यक्ति की आवाज़ का छोटा नमूना रखता है';

  @override
  String get voiceSetupRememberTodo => 'किसी का नाम लेने पर Omi उसकी आवाज़ का छोटा नमूना रखता है';

  @override
  String get voiceSetupTurnOn => 'चालू करें';

  @override
  String get voiceSetupTeach => 'Omi को सिखाएं';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'इसे चालू करें, ताकि Omi अगली बार $name को पहचान सके।';
  }

  @override
  String get voiceBlockerCloudTitle => 'क्लाउड ऑडियो बंद है';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi सेव की गई रिकॉर्डिंग से आवाज़ें सीखता है। $name को पहचानने के लिए क्लाउड ऑडियो चालू करें।';
  }

  @override
  String get voiceNotSaved => 'आवाज़ सेव नहीं हुई';

  @override
  String get personVoiceSection => 'आवाज़';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi $name की आवाज़ पहचानता है';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi $name की आवाज़ सीख रहा है…';
  }

  @override
  String get personVoiceNoSample => 'अभी आवाज़ का कोई नमूना नहीं';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'बातचीत में $name को टैग करें, ताकि Omi उसकी आवाज़ का एक छोटा नमूना सहेज सके।';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'लगभग $seconds s और $name की साफ़ बातचीत काफ़ी होगी।';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi को $name की आवाज़ का नमूना भी चाहिए। पहले लोग में आवाज़ सेटअप पूरा करें।';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi को $name की आवाज़ का नमूना भी चाहिए। बातचीत में उन्हें टैग करें।';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'सभी को हटाया नहीं जा सका: $deleted/$total हटाए गए। बाकी के लिए फिर से कोशिश करें।';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi अभी बातचीत रिकॉर्ड कर रहा है। इसे समाप्त करें; Omi इसे हमेशा की तरह सेव करेगा, फिर आपकी आवाज़ सुनेगा।';

  @override
  String get voiceProfileEndAndTeach => 'बातचीत समाप्त करें और सिखाएं';

  @override
  String get voiceProfileOmiPaused =>
      'आपका Omi रुका हुआ है। Omi को अपनी आवाज़ सिखाने के लिए रिकॉर्डिंग फिर से शुरू करें।';

  @override
  String get voiceProfileCouldNotResume => 'रिकॉर्डिंग फिर से शुरू नहीं हो सकी। फिर से कोशिश करें।';

  @override
  String get voiceProfileCouldNotEnd => 'बातचीत समाप्त नहीं हो सकी। फिर से कोशिश करें।';

  @override
  String get voiceSetupReadyEmpty => 'बातचीत में किसी व्यक्ति का नाम बताएं और Omi उस आवाज़ को पहचानना सीख जाएगा';

  @override
  String get storageOnThisPhone => 'इस फ़ोन पर';

  @override
  String get storageOnYourOmi => 'आपके Omi पर';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'इस फ़ोन पर $phone · आपके Omi पर $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return '$duration का ऑडियो हटाएं?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return 'आपके फ़ोन पर $duration';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi ने इसे आपके फ़ोन पर रखा है। चार्ज होते समय आपका फ़ोन इसका मुफ़्त में प्रतिलेख बनाता है।';

  @override
  String get phoneKeptAudioTranscribing => 'इस फ़ोन पर ट्रांसक्राइब हो रहा है…';

  @override
  String get phoneKeptAudioSettingUp => 'फ़ोन पर ट्रांसक्रिप्शन तैयार हो रहा है';

  @override
  String get phoneKeptAudioWaitingForWifi => 'फ़ोन पर ट्रांसक्रिप्शन सेट अप करने के लिए Wi-Fi से कनेक्ट करें';

  @override
  String get phoneKeptAudioUnsupported =>
      'यह फ़ोन डिवाइस पर प्रतिलेख नहीं बना सकता। क्लाउड प्रतिलेखन के लिए Omi Pro में अपग्रेड करें।';

  @override
  String get processOnPhoneNow => 'इस फ़ोन पर प्रतिलेख बनाएं';

  @override
  String get useThisMonthsMinutes => 'इस महीने के मिनट इस्तेमाल करें';

  @override
  String get phoneKeptUploadStarted => 'इस महीने के मिनटों से अपलोड हो रहा है';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration इंतज़ार में';
  }

  @override
  String get heldAudioWaitingTitle => 'प्रोसेसिंग की प्रतीक्षा में';

  @override
  String get heldAudioWaitingStatus => 'प्रोसेसिंग की प्रतीक्षा में';

  @override
  String get heldAudioKeptNotice => 'आपके फ़ोन पर सहेजा गया। हमारे सर्वर इसे 60 दिनों तक रखते हैं।';

  @override
  String get heldAudioUpgradeToProcess => 'अभी प्रोसेस करने के लिए अपग्रेड करें';

  @override
  String get cloudHeldAudioBody => 'अभी प्रोसेस करने पर इस महीने के मिनट इस्तेमाल होंगे, सबसे नई रिकॉर्डिंग पहले।';

  @override
  String get cloudHeldAudioProcessing => 'प्रोसेस हो रहा है';

  @override
  String heldProcessStarted(String duration) {
    return '$duration प्रोसेस हो रहा है';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return '$processed प्रोसेस हो रहा है। $left इस महीने के मिनटों में नहीं समा पाया।';
  }

  @override
  String get heldProcessNoMinutes => 'इस महीने के मिनट बाकी नहीं हैं';

  @override
  String get heldProcessNothingWaiting => 'प्रोसेस करने के लिए कुछ भी इंतज़ार में नहीं है';

  @override
  String get onDeviceChargingOnly => 'सिर्फ़ चार्ज करते समय डाउनलोड करें';

  @override
  String get onDeviceModelChoice => 'मॉडल';

  @override
  String get onDeviceModelChoiceBody =>
      'हर मॉडल अलग-अलग भाषाओं को सपोर्ट करता है। सिर्फ़ इस्तेमाल किया जाने वाला मॉडल डाउनलोड होता है।';

  @override
  String get onDeviceModelAuto => 'अपने-आप';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'अपने-आप ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'आपकी ट्रांसक्रिप्शन भाषा के लिए मॉडल चुनता है। आपके लिए $model इस्तेमाल होता है।';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 यूरोपीय भाषाएँ, जिनमें अंग्रेज़ी, स्पैनिश, फ़्रेंच, जर्मन, इतालवी, पुर्तगाली, पोलिश, डच, रूसी और यूक्रेनी शामिल हैं।';

  @override
  String get onDeviceModelSenseVoiceBody => 'चीनी, कैंटोनीज़, जापानी, कोरियाई और अंग्रेज़ी।';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'लगभग 100 भाषाएँ। जब दूसरे मॉडल आपकी भाषा को सपोर्ट न करें, तब इसका इस्तेमाल करें।';

  @override
  String get onDeviceModelWhisperBaseBody => 'लगभग 100 भाषाएँ। छोटा और तेज़, लेकिन कम सटीक।';

  @override
  String get onDeviceModelLowMemory =>
      'इस फ़ोन में 6 GB से कम मेमोरी है, इसलिए यह बड़े मॉडल के बजाय Whisper base इस्तेमाल करता है।';

  @override
  String get onDeviceModelSwitchTitle => 'स्पीच मॉडल बदलें?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'मौजूदा मॉडल इस फ़ोन से हटा दिया जाएगा और $model ($size) डाउनलोड होगा।';
  }

  @override
  String get onDeviceModelSwitch => 'बदलें';

  @override
  String get firmwareBatteryNeedsCharger =>
      'अपडेट के लिए Omi को उसके चार्जर पर रखें। इसकी बैटरी की रीडिंग पुरानी हो सकती है।';

  @override
  String get pairingDeviceStillConnecting => 'अभी भी कनेक्ट हो रहा है · इसे अपने फ़ोन के पास रखें';

  @override
  String get pairingDeviceTapToRetry => 'फिर से प्रयास करने के लिए टैप करें';

  @override
  String get pairingStopConnecting => 'कनेक्ट करना रोकें';

  @override
  String pairingNotNearbyCount(int count) {
    return 'पास में नहीं ($count)';
  }

  @override
  String get recapRecordedTitle => 'रिकॉर्ड किया गया';

  @override
  String get recapRecordedExplainer => 'इस सारांश की बातचीत में रिकॉर्ड की गई आवाज़।';

  @override
  String get recapScreenTimeTitle => 'स्क्रीन टाइम';

  @override
  String get recapScreenTimeExplainer => 'Omi for Mac से। 5 मिनट से लंबे ब्रेक गिने नहीं जाते।';

  @override
  String get recapNoMemories => 'इस सारांश में कोई नई याद नहीं।';

  @override
  String get recapNoTasks => 'इस सारांश में कोई नया कार्य नहीं।';

  @override
  String get newOwnerOfferTitle => 'जाने से पहले';

  @override
  String get newOwnerOfferSubtitle => 'नए मालिकों के लिए एक बार मिलने वाली कीमत पर Omi Pro का पहला साल पाएँ।';

  @override
  String get newOwnerOfferPeriod => 'पहले साल के लिए';

  @override
  String newOwnerOfferThen(String regular) {
    return 'फिर $regular/वर्ष। कभी भी रद्द करें।';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'ऑफ़र $date को खत्म होगा';
  }

  @override
  String get newOwnerOfferCta => 'ऑफ़र पाएँ';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'आज $price चार्ज होगा। जब तक आप सेटिंग्स > योजना और उपयोग में रद्द न करें, प्लान $regular/वर्ष पर रिन्यू होगा।';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Pro का पहला साल $price में, $date तक';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'नए मालिक वाली कीमत का आखिरी दिन';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Pro के पहले साल की $price वाली कीमत $date को खत्म होगी';
  }

  @override
  String get connectAgentAdd => 'एजेंट जोड़ें';

  @override
  String get connectAgentAddTitle => 'एजेंट जोड़ें';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, मेरा असिस्टेंट…';

  @override
  String get connectAgentAddNameEmpty => 'एजेंट के लिए एक नाम दर्ज करें।';

  @override
  String connectAgentAddNameTooLong(int max) {
    return '$max या उससे कम अक्षर उपयोग करें।';
  }

  @override
  String get connectAgentAddNameReserved => '“(Omi app)” के बिना नाम उपयोग करें।';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'आपने पहले ही $name नाम का एजेंट कनेक्ट कर लिया है। इसके बजाय उसे सूची से खोलें।';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'कुंजी कॉपी हो गई। उसे केवल अपने एजेंट के सीक्रेट वॉल्ट में पेस्ट करें, फिर अपना क्लिपबोर्ड साफ़ कर दें।';

  @override
  String get connectAgentCopyKeyQuestion => 'क्या कुंजी ही कॉपी करनी है?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'इस कुंजी वाला कोई भी व्यक्ति तब तक आपकी यादों और बातचीत को Omi से पढ़ सकता है जब तक आप उसे रद्द नहीं करते। उसे केवल $name के सीक्रेट वॉल्ट में पेस्ट करें, कभी भी चैट में नहीं।';
  }

  @override
  String get connectAgentCopyKey => 'कुंजी कॉपी करें';

  @override
  String get connectAgentKeyWhat => 'कुंजी';

  @override
  String disconnectAgentQuestion(String name) {
    return 'क्या $name को डिस्कनेक्ट करना है?';
  }

  @override
  String get connectMuseStepPrompt => 'प्रॉम्प्ट को Muse में पेस्ट करें';

  @override
  String get connectMuseStepClientId => 'Omi का क्लाइंट ID दर्ज करें';

  @override
  String get connectMuseStepApprove => 'लिंक खोलें और Omi में साइन इन करें';

  @override
  String get connectMuseCopyClientId => 'क्लाइंट ID कॉपी करें';

  @override
  String get connectMuseClientIdWhat => 'क्लाइंट ID';

  @override
  String get homeAgentCardTitle => 'जिन AI टूल्स का आप पहले से इस्तेमाल करते हैं, उन्हें Omi से कनेक्ट करें';

  @override
  String get onboardingAiToolsTitle => 'आप कौन सा AI उपयोग करते हैं?';

  @override
  String get onboardingAiToolsOther => 'अन्य';

  @override
  String get moreAgents => 'और एजेंट';

  @override
  String get moreApps => 'और ऐप्स';

  @override
  String get connectAgentAgents => 'एजेंट';

  @override
  String get connectAgentWaitingToConnect => 'कनेक्ट होने का इंतज़ार';

  @override
  String get connectAgentLinkOnce => 'यह लिंक केवल एक बार काम करता है और 1 घंटे में एक्सपायर हो जाता है।';

  @override
  String get connectAgentNewLinkShort => 'नया लिंक';

  @override
  String get onboardingAiToolsNone => 'मैं AI टूल्स का उपयोग नहीं करता';

  @override
  String get onboardingAiToolsPick => 'उसे Omi से कनेक्ट करने के लिए एक चुनें।';

  @override
  String get deviceLinkNotConnected => 'कनेक्ट नहीं है';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return '$time से कनेक्ट नहीं है';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device आस-पास नहीं है';
  }

  @override
  String get deviceLinkNotNearbyHint => 'इसे पास लाएँ या जांचें कि यह चार्ज है';

  @override
  String get yourDaysTitle => 'आपके दिन';

  @override
  String get yourDaysPreviousWeek => 'पिछला सप्ताह';

  @override
  String get yourDaysNextWeek => 'अगला सप्ताह';

  @override
  String get yourDaysPreviousMonth => 'पिछला महीना';

  @override
  String get yourDaysNextMonth => 'अगला महीना';

  @override
  String get yourDaysLoadFailed => 'आपके दिन लोड नहीं हो सके';

  @override
  String get yourDaysCountsPartial => 'इन गिनतियों में कुछ बातचीत शामिल नहीं हो सकती हैं';

  @override
  String get yourDaysAskAboutWeek => 'इस सप्ताह के बारे में पूछें';

  @override
  String get yourDaysTodaySoFar => 'आज अब तक';

  @override
  String yourDaysRecapTonight(String time) {
    return 'सारांश आज रात $time बजे';
  }

  @override
  String get yourDaysNoRecapYet => 'अभी कोई सारांश नहीं';

  @override
  String get yourDaysWriteRecap => 'सारांश लिखें';

  @override
  String get yourDaysWriting => 'लिखा जा रहा है…';

  @override
  String get yourDaysNothingRecorded => 'कुछ भी रिकॉर्ड नहीं हुआ';

  @override
  String get yourDaysLight => 'कम';

  @override
  String get yourDaysBusy => 'ज़्यादा';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count दिन',
      one: '1 दिन',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'इन दिनों का सारांश बनाएं';

  @override
  String get yourDaysAsk => 'इनके बारे में पूछें';

  @override
  String get yourDaysSeeConversations => 'बातचीत देखें';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'मेरे दिनों ($range) का सारांश बनाएं: क्या हुआ, मैंने क्या तय किया और क्या अभी बाकी है।';
  }

  @override
  String get activityLogTitle => 'गतिविधि लॉग';

  @override
  String get activityLogChangesTitle => 'Omi द्वारा किए गए बदलाव';

  @override
  String get activityLogHistoryTitle => 'प्रोसेसिंग इतिहास';

  @override
  String get activityLogHistoryEmpty => 'दिखाने के लिए कुछ नहीं';

  @override
  String get activityLogAllChanges => 'सभी बदलाव';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count व्यक्तियों को व्यवस्थित किया',
      one: '1 व्यक्ति को व्यवस्थित किया',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count यादें अपडेट की गईं',
      one: '1 याद अपडेट की गई',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count कार्य अपडेट किए गए',
      one: '1 कार्य अपडेट किया गया',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count स्पेलिंग ठीक की गईं',
      one: '1 स्पेलिंग ठीक की गई',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count बातचीतें अपडेट की गईं',
      one: '1 बातचीत अपडेट की गई',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count बदलाव किए गए',
      one: '1 बदलाव किया गया',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'रिकॉर्डिंग · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream ने $count व्यक्तियों को व्यवस्थित किया',
      one: 'Dream ने 1 व्यक्ति को व्यवस्थित किया',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream ने $count बदलाव किए',
      one: 'Dream ने 1 बदलाव किया',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग सिर्फ़ इस फ़ोन पर',
      one: 'सिर्फ़ 1 रिकॉर्डिंग इस फ़ोन पर',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return '$date से पहले भेजें';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'फिर से कोशिश करने के लिए टैप करें';

  @override
  String get phoneOnlyRecordingPaused => 'रिकॉर्डिंग अस्थायी रूप से रुकी हुई है';

  @override
  String get phoneOnlySheetTitle => 'सिर्फ़ इस फ़ोन पर';

  @override
  String get phoneOnlySheetBody => 'Omi 60 दिनों तक पुराना ऑडियो ट्रांसक्राइब कर सकता है।';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count दिन बाक़ी',
      one: '1 दिन बाक़ी',
      zero: 'आख़िरी दिन',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'सभी ट्रांसक्राइब करें';

  @override
  String get phoneOnlyTranscribeBoth => 'दोनों ट्रांसक्राइब करें';

  @override
  String get phoneOnlyRemindLater => '3 दिन बाद मुझे याद दिलाएं';

  @override
  String get phoneOnlySaveAudio => 'ऑडियो सहेजें';

  @override
  String get phoneOnlySaveAll => 'सभी सहेजें';

  @override
  String get phoneOnlySaveFailed => 'ऑडियो सहेजने में विफल।';

  @override
  String get phoneOnlyTooOld => 'ट्रांसक्राइब करने के लिए बहुत पुराना';

  @override
  String get yourDaysAskWeekDraft => 'इस हफ़्ते का सारांश बनाएं';

  @override
  String get yourDaysAskDaysDraft => 'इन दिनों का सारांश बनाएं';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count और',
      one: '+1 और',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Omi को अपने AI एजेंटों से जोड़ें';

  @override
  String get onboardingAiToolsMemoryTitle => 'अपने AI को याद रखने की क्षमता दें';

  @override
  String get onboardingAgentExample1 => 'प्रिया को गुरुवार तक हाल्वर्सन का बिल चाहिए। ड्राफ़्ट बनाऊँ?';

  @override
  String get onboardingAgentExample2 => 'मार्कस को कीमतों पर मंगलवार 10 बजे कॉल चाहिए। न्योता भेजूँ?';

  @override
  String get onboardingAgentExample3 => 'डेना ने कहा, रिन्यूअल के लिए ऑनबोर्डिंग ठीक करनी होगी। जवाब लिखूँ?';

  @override
  String get onboardingAgentExample4 => 'लीना ने कहा, टीम की मीटिंग अब ऐशविल में है। होटल फिर से बुक करूँ?';

  @override
  String get onboardingAgentExample5 => 'जून को ऐक्मी की कॉल से पहले सुरक्षा की प्रश्नावली चाहिए। भरना शुरू करूँ?';

  @override
  String get onboardingAgentExample6 =>
      'इनेस ने कहा, बोर्ड को राजस्व नहीं, ग्राहक छोड़ने के आँकड़े चाहिए। रिपोर्ट बदलूँ?';

  @override
  String get onboardingAgentExample7 => 'टॉम ने आपकी 1:1 मीटिंग बुधवार को रखी है। रोडमैप का मसौदा पहले चाहिए।';

  @override
  String get onboardingAgentExample8 => 'केंजी को 14 तक इंटरव्यू के लिए सिर्फ़ पाँच नाम चाहिए। सूची छोटी करूँ?';

  @override
  String get onboardingAgentExample9 => 'आपने बेन को कॉल के बाद पायलट की कीमत बताने का वादा किया। जवाब लिखूँ?';

  @override
  String get onboardingAgentExample10 => 'रोज़ा की टीम को सोमवार की समीक्षा से पहले लिखित माइग्रेशन प्लान चाहिए।';

  @override
  String get onboardingAgentExample11 => 'शनिवार को मिया का जन्मदिन है। उसने नीली जैकेट का ज़िक्र किया था। ढूँढूँ?';

  @override
  String get onboardingAgentExample12 => 'जून में दादी 90 की होंगी। उसी हफ़्ते उन्हें फ़ोन करने की याद दिलाऊँ?';

  @override
  String get onboardingAgentExample13 => 'जोना को जन्मदिन पर लाल रोबोट की किट चाहिए। एक ढूँढूँ?';

  @override
  String get onboardingAgentExample14 => 'केको की प्रस्तुति गुरुवार शाम 6 बजे है। उसी समय की आपकी कॉल खिसका दूँ?';

  @override
  String get onboardingAgentExample15 => 'रवि की बहन शुक्रवार को आ रही हैं। चार लोगों के खाने के सुझाव दूँ?';

  @override
  String get onboardingAgentExample16 => 'आपकी सालगिरह 14 को है। आपने कहा था कि मैरन को रिकॉर्ड प्लेयर चाहिए।';

  @override
  String get onboardingAgentExample17 => 'हाना ने आपके सावरडो स्टार्टर की रेसिपी माँगी। भेज दूँ?';

  @override
  String get onboardingAgentExample18 => 'अप्रैल में आपकी माँ 60 की होंगी। क्योटो की यात्रा का प्लान बनाना शुरू करूँ?';

  @override
  String get onboardingAgentExample19 => 'आपने नूर को ईद की फ़ोटो भेजने का वादा किया था। अभी भेज दूँ?';

  @override
  String get onboardingAgentExample20 => 'देव शुक्रवार 9:40 पर उतरेगा। आपने उसे लेने को कहा था। कैलेंडर में डालूँ?';

  @override
  String get onboardingAgentExample21 => 'प्लंबर मंगलवार सुबह 8 से 12 के बीच आएगा। कैलेंडर में सुबह का समय रोक दूँ?';

  @override
  String get onboardingAgentExample22 => 'मैकेनिक के मुताबिक मार्च तक ब्रेक का काम कराना है, खर्च \$640। याद दिलाऊँ?';

  @override
  String get onboardingAgentExample23 => 'मैम ओकाफ़ोर ने कहा, स्कूल ट्रिप का फ़ॉर्म सोमवार तक देना है। याद दिलाऊँ?';

  @override
  String get onboardingAgentExample24 => 'मकान मालिक ने कहा, 1 फ़रवरी से किराया \$1,850 होगा। नोटिस की तारीख देखूँ?';

  @override
  String get onboardingAgentExample25 => 'आपने कहा, अंडे और ओट मिल्क ख़त्म हैं। दोनों सूची में डालूँ?';

  @override
  String get onboardingAgentExample26 => 'क्लर्क ने कहा, आपका पासपोर्ट मई में एक्सपायर होगा। रिन्यूअल शुरू करूँ?';

  @override
  String get onboardingAgentExample27 => 'पियानो क्लास अब हर गुरुवार 4:15 पर है। माया को लेने का समय बदल दूँ?';

  @override
  String get onboardingAgentExample28 => 'पशु चिकित्सक ने कहा, बिस्किट का टीका 3 मार्च को लगना है। अपॉइंटमेंट लूँ?';

  @override
  String get onboardingAgentExample29 => 'परमिट दफ़्तर शुक्रवार को 4 बजे बंद होता है। गुरुवार को जाएँ?';

  @override
  String get onboardingAgentExample30 => 'अकाउंटेंट को 31 जनवरी तक रसीदें चाहिए। एक फ़ोल्डर बनाऊँ?';

  @override
  String get onboardingAgentExample31 => 'आपने पुर्तगाली सीखने की बात की थी। रोज़ 10 मिनट रखूँ?';

  @override
  String get onboardingAgentExample32 => 'आपने 5वीं एवेन्यू वाले रेमन को शहर में सबसे अच्छा बताया। जगह सेव कर ली।';

  @override
  String get onboardingAgentExample33 => 'इस हफ़्ते आपने तीन बार मैराथन का ज़िक्र किया। ट्रेनिंग प्लान बनाऊँ?';

  @override
  String get onboardingAgentExample34 => 'तीन लोगों ने क्योटो पर वही किताब सुझाई। वह आपकी पढ़ने की सूची में है।';

  @override
  String get onboardingAgentExample35 => 'पापा को वापस फ़ोन करना था। रविवार को 20 मिनट का समय रखूँ?';

  @override
  String get onboardingAgentExample36 => 'घर पैदल लौटते वक्त का आपका आइडिया सेव कर लिया: लॉबी में छोटी लाइब्रेरी।';

  @override
  String get onboardingAgentExample37 => 'गुरुवार को माया से नौकरी के बारे में पूछना है। तैयारी के लिए नोट्स बनाऊँ?';

  @override
  String get onboardingAgentExample38 => 'लेक्चर के सार में तीन मुख्य बातें और आपका सवाल है। भेज दूँ?';

  @override
  String get onboardingAgentExample39 => 'खाने पर आपने कहा था कि लिस्बन का सफ़र 2019 में था, 2018 में नहीं। जाँचूँ?';

  @override
  String get onboardingAgentExample40 => 'टहलते वक्त आपने जेन को रेसिपी भेजने का वादा किया था। अभी भेज दूँ?';

  @override
  String get onboardingAgentExample41 => 'आपकी बेटी ने चाँद के बारे में तीन बार पूछा। उसके लिए आसान जवाब बनाऊँ?';

  @override
  String get onboardingAgentExample42 => 'आपने ठेकेदार को “वैन वाला” कहा था। उसका नंबर चाहिए?';

  @override
  String get onboardingAgentExample43 => 'गलियारे में आपने कहा, “गुरुवार को बजट फिर देखें।” कैलेंडर में डालूँ?';

  @override
  String get onboardingAgentExample44 => 'शनिवार की 5 किमी दौड़ का इरादा अब भी है? 6:30 पर याद दिलाऊँ?';

  @override
  String get onboardingAgentExample45 => 'आपने आना से कहा कि बर्लिन का सफ़र रद्द है। होटल की अस्थायी बुकिंग रद्द करूँ?';

  @override
  String get onboardingAgentExample46 =>
      'आपने कहा था कि थाई रेस्तराँ 10 बजे बंद होता है। अभी 9:40 बजे हैं। पहले फ़ोन करूँ?';

  @override
  String get onboardingAgentExample47 => 'आपने कहा था कि बेसिल मुरझा रहा है। पानी देने की याद दिलाऊँ?';

  @override
  String get homeListeningHintMessage => 'हमेशा की तरह बात करें। आपके खत्म करने के कुछ मिनट बाद सारांश दिखेगा।';

  @override
  String get homeSampleConversationTitle => 'Omi के साथ आपका पहला दिन';

  @override
  String get homeSampleConversationLabel => 'नमूना';

  @override
  String get homeSampleConversationSummary =>
      'डेंटल क्लिनिक को आपकी गुरुवार की दांतों की सफाई का समय बदलना है। उन्होंने शुक्रवार 10 बजे का समय दिया है और बुधवार तक कॉल करने पर उसे रखेंगे।';

  @override
  String get homeSampleConversationTask => 'शुक्रवार 10 बजे पक्का करने के लिए बुधवार तक डेंटल क्लिनिक को कॉल करें';

  @override
  String get homeSampleConversationLine1 =>
      'नमस्ते, डेंटल क्लिनिक से बोल रहे हैं। हमें आपकी गुरुवार की सफाई का समय बदलना होगा।';

  @override
  String get homeSampleConversationLine2 => 'शुक्रवार चल सकता है। मैं देखकर आपको वापस कॉल करता हूं।';

  @override
  String get homeSampleConversationLine3 => 'ठीक है। शुक्रवार 10 बजे खाली है। बुधवार तक कॉल करें, हम इसे रख लेंगे।';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'तैयार हो रहा है $doneString/$totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'सेव की गईं: $savedString/$totalString फ़ाइलें। पढ़ी नहीं जा सकीं: $failedString।';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'पर्याप्त खाली जगह नहीं है। इस ऑडियो को सेव करने के लिए लगभग $gigabytesString GB खाली जगह चाहिए।';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग आपके खाते से मेल नहीं खातीं',
      one: '1 रिकॉर्डिंग आपके खाते से मेल नहीं खाती',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ये इस फ़ोन पर इस्तेमाल हुए किसी दूसरे खाते की हो सकती हैं।',
      one: 'यह इस फ़ोन पर इस्तेमाल हुए किसी दूसरे खाते की हो सकती है।',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'सभी डाउनलोड करें';

  @override
  String get captureCheckSttKey => 'API कुंजी जांचें';

  @override
  String get captureSttAudioRefused => 'कुछ ऑडियो का प्रतिलेख नहीं बना';

  @override
  String get capturePhoneWarm => 'फ़ोन गर्म, रुका हुआ';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return '$days दिन और मुफ़्त पाएं। आपका ट्रायल अब $date तक चलेगा।';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return '$days दिन और मुफ़्त पाएं';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'हो गया। आपका मुफ़्त ट्रायल अब $date तक चलेगा।';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return 'पहले साल $price/माह';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return 'अगले साल $price/माह';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'साल में एक बार बिल: $amount ($date को), फिर हर साल $renewal। आज आपसे कुछ नहीं लिया जाएगा।';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'आपकी योजना सालाना हो जाएगी। साल में एक बार बिल: $amount ($date को), फिर हर साल $renewal। आज आपसे कुछ नहीं लिया जाएगा।';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return '$price/माह पर बने रहें';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'हो गया। $amount का शुल्क $date को लिया जाएगा।';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount का बिल $date को';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'यानी साल भर $price/माह, फिर हर साल $renewal। आज आपसे कुछ नहीं लिया जाएगा।';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'आपकी योजना सालाना हो जाएगी। यानी साल भर $price/माह, फिर हर साल $renewal। आज आपसे कुछ नहीं लिया जाएगा।';
  }

  @override
  String get cancelOfferConfirmKeep => 'मेरी योजना रखें';

  @override
  String get cancelTrialTitle30 => '30 दिन लें, मुफ़्त';

  @override
  String get cancelTrialTitle45 => '15 दिन और लें, मुफ़्त';

  @override
  String get cancelTrialSub30 => 'एक हफ़्ता जल्दी बीत जाता है। पूरा महीना हमारी तरफ़ से।';

  @override
  String get cancelTrialSub45 => 'अभी पक्का नहीं? आराम से सोचें, यह हमारी तरफ़ से है।';

  @override
  String get cancelTrialBadge => 'एक बार का ऑफ़र';

  @override
  String get cancelTrialWas7 => '7 दिन';

  @override
  String get cancelTrialWas30 => '30 दिन';

  @override
  String get cancelTrialFree30 => '30 दिन\nमुफ़्त';

  @override
  String get cancelTrialFree45 => '45 दिन\nमुफ़्त';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => 'आज \$0';

  @override
  String get cancelTrialTodayBody => 'Pro की हर सुविधा चालू रहेगी।';

  @override
  String get cancelTrialReminder => 'कोई चौंकाने वाली बात नहीं';

  @override
  String get cancelTrialReminderBody => 'खत्म होने से 3 दिन पहले हम याद दिलाएंगे।';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return '$date तक मुफ़्त, फिर $price प्रति वर्ष। उससे पहले कभी भी रद्द करें।';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return '$date तक मुफ़्त, फिर $price प्रति माह। उससे पहले कभी भी रद्द करें।';
  }

  @override
  String get cancelTrialAccept30 => '30 मुफ़्त दिन पाएं';

  @override
  String get cancelTrialAccept45 => '15 और मुफ़्त दिन पाएं';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'अगला महीना सिर्फ़ $price में';
  }

  @override
  String get cancelPaidTitleYear => 'अगले साल का आधा खर्च हमारा';

  @override
  String get cancelPaidSubtitle => 'Omi Pro के साथ बने रहें और सभी फ़ायदे पाते रहें।';

  @override
  String cancelPaidAcceptMonth(String price) {
    return '$price में एक महीना लें';
  }

  @override
  String get cancelPaidAcceptYear => '6 महीने मुफ़्त पाएं';

  @override
  String get cancelPaidFreeYear => '6 महीने\nमुफ़्त';

  @override
  String get cancelPaidUnitYear => 'अगले साल के सब्सक्रिप्शन पर';

  @override
  String get cancelPaidUnitMonth => 'पूरे एक महीने के Omi Pro के लिए';

  @override
  String cancelPaidTodayYear(String date) {
    return 'आपका सब्सक्रिप्शन $date तक चालू है।';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'आपका $price वाला महीना $date से शुरू होगा।';
  }

  @override
  String get cancelPaidFact => 'सभी सुविधाएँ चालू रहेंगी';

  @override
  String get cancelPaidFactBody => 'Omi Pro के सभी फ़ायदे पाते रहें।';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price का शुल्क $date को लगेगा, फिर हर महीने $renewal का शुल्क $renewalDate से लगेगा। कभी भी रद्द करें।';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return 'साल भर के लिए $price का शुल्क $date को लगेगा, फिर हर साल $renewal का शुल्क $renewalDate से लगेगा। कभी भी रद्द करें।';
  }

  @override
  String get deviceCalendarTitle => 'डिवाइस कैलेंडर';

  @override
  String get deviceCalendarConnectBody => 'मीटिंग नोट्स और चैट के लिए इस डिवाइस के कैलेंडर सिंक करें।';

  @override
  String get deviceCalendarAccessOff => 'कैलेंडर एक्सेस बंद है। इसे सेटिंग्स में चालू करें।';

  @override
  String get deviceCalendarNoCalendars => 'इस डिवाइस पर कोई कैलेंडर नहीं है।';

  @override
  String get deviceCalendarOnThisDevice => 'इस डिवाइस पर';

  @override
  String get deviceCalendarSynced => 'कैलेंडर सिंक हो गया';

  @override
  String get paywallTrialMonthlyNoTrial => 'कोई फ्री ट्रायल नहीं';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, आज चार्ज होगा';
  }

  @override
  String get paywallPlanHeadline => 'Omi Pro के साथ आपको यह मिलता है।';

  @override
  String get syncWaitingAutoRetry =>
      'आपका ऑडियो इस फ़ोन पर सहेजा गया है। Omi इसे स्वतः अपलोड करने की कोशिश करता रहेगा।';

  @override
  String get syncBackupChecking => 'Omi जाँच कर रहा है कि सर्वर को लाइव रिकॉर्ड किया गया सारा ऑडियो मिला है या नहीं।';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'इससे इस रिकॉर्डिंग की सभी $count ऑडियो फ़ाइलें हटा दी जाएंगी।';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration इस फ़ोन पर बिना पुष्ट ट्रांसक्रिप्शन के';
  }

  @override
  String get syncReviewRecordings => 'रिकॉर्डिंग की समीक्षा करें';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'इस फ़ोन की $duration रिकॉर्डिंग ट्रांसक्रिप्शन के लिए Omi को भेजें? इससे क्लाउड मिनट खर्च होंगे।';
  }

  @override
  String get syncSendToCloud => 'क्लाउड पर भेजें';

  @override
  String get syncKeepOnPhone => 'फ़ोन पर रखें';

  @override
  String get syncPhoneReviewFailed =>
      'ये रिकॉर्डिंग अभी क्लाउड ट्रांसक्रिप्शन के लिए उपलब्ध नहीं हैं। कृपया बाद में पुनः प्रयास करें।';

  @override
  String get checkingRecording => 'रिकॉर्डिंग की जाँच हो रही है…';

  @override
  String get noFailedRecordings => 'कोई विफल रिकॉर्डिंग नहीं';

  @override
  String get reprocessShort => 'पुनः संसाधित करें';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count स्रोत',
      one: '1 स्रोत',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'प्रोजेक्ट';

  @override
  String get taskProjectUnknown => 'प्रोजेक्ट उपलब्ध नहीं है';

  @override
  String get taskProjectNew => 'नया प्रोजेक्ट';

  @override
  String get taskProjectRename => 'प्रोजेक्ट का नाम बदलें';

  @override
  String get taskProjectArchive => 'प्रोजेक्ट आर्काइव करें';

  @override
  String get taskProjectRestore => 'प्रोजेक्ट पुनर्स्थापित करें';

  @override
  String get taskProjectAnchor => 'इस प्रोजेक्ट को शुरू करने के लिए कोई बिना असाइन किया गया कार्य चुनें।';

  @override
  String get taskProjectName => 'प्रोजेक्ट का नाम';

  @override
  String get taskProjectMove => 'प्रोजेक्ट में ले जाएँ';

  @override
  String get taskProjectError => 'प्रोजेक्ट अपडेट नहीं हो सका। पुनः प्रयास करें।';

  @override
  String get taskProjectLoadError => 'प्रोजेक्ट लोड नहीं हो सके।';

  @override
  String get taskProjectPartial =>
      'कुछ कार्यों को ले जाया नहीं जा सका। जाँचें कि प्रोजेक्ट और कार्यों का लक्ष्य समान हो।';

  @override
  String get taskProjectArchived => 'आर्काइव किया गया';

  @override
  String get taskProjectMismatch => 'समान लक्ष्य वाला कोई खुला प्रोजेक्ट चुनें।';

  @override
  String taskProjectAuto(String name) {
    return '$name में जोड़ा गया';
  }

  @override
  String get taskProjectCreateFailed =>
      'नया प्रोजेक्ट नहीं बनाया जा सका। संभव है कि इस कार्य का पहले से कोई प्रोजेक्ट हो।';

  @override
  String get projectCreateAction => 'प्रोजेक्ट बनाएं';

  @override
  String get projectFirstTask => 'पहला कार्य';

  @override
  String get projectChooseTask => 'कोई मौजूदा कार्य चुनें';

  @override
  String get projectNoProjects => 'अभी कोई प्रोजेक्ट नहीं है';

  @override
  String get projectEmptyHint => 'संबंधित कार्यों को एक प्रोजेक्ट में समूहित करें ताकि वे एक साथ रहें।';

  @override
  String get projectAlreadyExists => 'इस नाम का प्रोजेक्ट पहले से मौजूद है।';

  @override
  String get projectArchivedHint => 'कार्य जोड़ने से पहले इस प्रोजेक्ट को पुनर्स्थापित करें।';

  @override
  String get projectSavedTaskRetry => 'कार्य सहेज लिया गया। प्रोजेक्ट बनाना पूरा करने के लिए फिर से प्रयास करें।';

  @override
  String get projectUseTask => 'इस कार्य का उपयोग करें';

  @override
  String get projectChooseTitle => 'कार्य चुनें';

  @override
  String get projectCreatedFeedback => 'प्रोजेक्ट बनाया गया';

  @override
  String get taskProjectPickerTitle => 'प्रोजेक्ट';

  @override
  String get syncDetailsWaitingToUpload => 'अपलोड होने की प्रतीक्षा में';

  @override
  String get syncDetailsOnDeviceOnly => 'केवल डिवाइस पर';

  @override
  String get dreamReportExplainer =>
      'Dream आपका खाता बैकग्राउंड में व्यवस्थित करता है। यह आपकी बातचीत में टाइपो की गलतियाँ और गलत सुने गए नाम ठीक करता है, डुप्लिकेट मिलाता है, और आप जिन चीज़ों के बारे में बात करते हैं उन्हें यादों और सुझाए गए कार्यों में बदल देता है।';

  @override
  String get dreamReportPassExplainer =>
      'हर रन एक पास होता है: पिछले पास के बाद से आपके खाते में जो बदला है, उसकी एक जाँच। Dream द्वारा किए गए किसी भी बदलाव को आप \"हाल के बदलाव\" में पूर्ववत कर सकते हैं।';

  @override
  String get googleTasksDueDateOnly =>
      'आपके कार्य आपके Google Tasks खाते में सिंक होते हैं। Google Tasks देय तिथि रखता है पर समय नहीं, इसलिए Omi के अपने रिमाइंडर आपको फिर भी आपके तय किए गए समय पर अलर्ट करते हैं।';

  @override
  String get phoneRecordingsPickerTitle => 'डिवाइस पर मौजूद रिकॉर्डिंग';

  @override
  String get phoneRecordingsPickerHint =>
      'क्लाउड पर ट्रांसक्राइब करने के लिए रिकॉर्डिंग चुनें। पुष्टि करने तक कुछ भी नहीं भेजा जाएगा।';

  @override
  String get phoneRecordingsSearch => 'दिन या समय से खोजें';

  @override
  String get phoneRecordingFromOmi => 'Omi से';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग चुनी गईं',
      one: '1 रिकॉर्डिंग चुनी गई',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return '$duration क्लाउड पर भेजें';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count रिकॉर्डिंग क्लाउड पर भेजें?',
      one: '1 रिकॉर्डिंग क्लाउड पर भेजें?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'सहेजी गई बातचीत के बैकअप';

  @override
  String get storageSavedBackupsSubtitle =>
      'आपकी बातचीत पहले से सहेजी गई है। फ़ोन पर रखी इन कॉपियों को हटाने से जगह खाली हो जाएगी, लेकिन डिवाइस पर हुई ट्रांसक्रिप्शन में छूटे हुए छोटे अंतराल वापस नहीं मिल सकेंगे।';

  @override
  String get storageDeleteBackups => 'इस फ़ोन से बैकअप हटाएं';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'बातचीत के बैकअप का $duration हटाएं?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'आपकी सहेजी गई बातचीत बनी रहेगी। डिवाइस पर हुई ट्रांसक्रिप्शन में छूटे हुए छोटे अंतराल बाद में इन कॉपियों से वापस नहीं मिल सकेंगे। हटाने के दौरान सिंक रुक जाएगा।';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'सहेजी गई बातचीत के बैकअप का $duration भी हट जाएगा। डिवाइस पर हुई ट्रांसक्रिप्शन में छूटे हुए छोटे अंतराल बाद में वापस नहीं मिल सकेंगे।';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'कनेक्शन इतिहास उपलब्ध नहीं है';

  @override
  String get beeAudioKeyTitle => 'Bee ऑडियो कुंजी';

  @override
  String get beeAudioKeyIntro =>
      'Bee फ़र्मवेयर 0.6.1 और बाद के संस्करण ऑडियो एन्क्रिप्ट करते हैं। Omi आपके ब्रेसलेट की कुंजी से इसी फ़ोन पर उसे डिक्रिप्ट करता है। जिस ब्रेसलेट में पहले से कुंजी है, वह नई कुंजी स्वीकार नहीं करता, इसलिए Omi को वही कुंजी चाहिए जो वह पहले से उपयोग कर रहा है। इसे अपने Bee लॉगिन से प्राप्त करें, या अगर आपके पास है तो पेस्ट करें। कुंजी केवल एक बार प्राप्त करनी होती है और उसके बाद दोबारा उपयोग होती है।';

  @override
  String get beeAudioKeyStoredNone => 'इस ब्रेसलेट के लिए कोई कुंजी सहेजी नहीं गई है';

  @override
  String get beeAudioKeyStoredToken => 'सहेजा गया: पूरा Bee कुंजी टोकन';

  @override
  String get beeAudioKeyStoredBareKey => 'सहेजा गया: 16-बाइट ऑडियो कुंजी';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'पिछला कनेक्शन: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'अपने Bee लॉगिन से कुंजी प्राप्त करें';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi वही अनुरोध भेजता है जो Bee ऐप भेजता है। अपना सेशन टोकन (Bee ऐप के किसी अनुरोध का x-bee-token हेडर) और रिकवरी पासफ़्रेज़ पेस्ट करें, या उसी अनुरोध के x-bee-proof और x-bee-secret मान दें। ये केवल Bee के सर्वर पर जाते हैं और सहेजे नहीं जाते। केवल प्राप्त की गई कुंजी इस फ़ोन के सुरक्षित स्टोरेज में रखी जाती है।';

  @override
  String get beeAudioKeyConnectFirst => 'पहले ब्रेसलेट कनेक्ट करें ताकि Omi उसकी डिवाइस आईडी पढ़ सके।';

  @override
  String get beeAudioKeySessionTokenLabel => 'सेशन टोकन (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'रिकवरी पासफ़्रेज़';

  @override
  String get beeAudioKeyOrProofSecret => 'या, पासफ़्रेज़ के बजाय:';

  @override
  String get beeAudioKeyProofLabel => 'प्रूफ़ (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'सीक्रेट (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'कुंजी प्राप्त करें';

  @override
  String get beeAudioKeyFetching => 'प्राप्त किया जा रहा है...';

  @override
  String get beeAudioKeyPasteTitle => 'पहले से मौजूद कुंजी पेस्ट करें';

  @override
  String get beeAudioKeyPasteBody =>
      '16-बाइट ऑडियो कुंजी या पूरा 108-बाइट Bee कुंजी टोकन hex या base64 के रूप में पेस्ट करें। पूरा कुंजी इंस्टॉल फ़्रेम भी चलेगा, शुरुआत का 18 C0 अपने आप हटा दिया जाएगा।';

  @override
  String get beeAudioKeyPasteLabel => 'कुंजी या कुंजी टोकन';

  @override
  String get beeAudioKeyInvalid => 'hex या base64 में 16-बाइट कुंजी या 108-बाइट Bee कुंजी टोकन अपेक्षित है।';

  @override
  String get beeAudioKeyWrongBracelet => 'यह कुंजी टोकन किसी दूसरे ब्रेसलेट के लिए जारी किया गया था।';

  @override
  String get beeAudioKeySave => 'कुंजी सहेजें';

  @override
  String get beeAudioKeyReplace => 'कुंजी बदलें';

  @override
  String get beeAudioKeyCopy => 'कुंजी कॉपी करें';

  @override
  String get beeAudioKeyRemove => 'कुंजी हटाएं';

  @override
  String get beeAudioKeyRemoveTitle => 'Bee ऑडियो कुंजी हटाएं?';

  @override
  String get beeAudioKeyRemoveBody =>
      'जब तक आप कुंजी दोबारा नहीं जोड़ते, Omi इस ब्रेसलेट का ऑडियो डिक्रिप्ट नहीं कर पाएगा। ब्रेसलेट पर मौजूद कुंजी नहीं बदलती। अगर आप कुंजी रखना चाहते हैं तो पहले उसे कॉपी कर लें।';

  @override
  String get beeAudioKeySaved =>
      'कुंजी सहेज ली गई। इसका उपयोग करने के लिए ब्रेसलेट को डिस्कनेक्ट करके फिर से कनेक्ट करें।';

  @override
  String get beeAudioKeyCopied => 'कुंजी कॉपी हो गई। इसे किसी निजी जगह पर रखें।';

  @override
  String get beeAudioKeySaveFailed => 'कुंजी सहेजी नहीं जा सकी।';

  @override
  String get beeAudioKeyFetchFailed => 'कुंजी प्राप्त नहीं की जा सकी। फिर से कोशिश करें।';

  @override
  String get beeFetchSessionRejected => 'Bee ने सेशन टोकन स्वीकार नहीं किया। नया टोकन कॉपी करें और फिर से कोशिश करें।';

  @override
  String get beeFetchRecoveryNotFound => 'Bee ने इस खाते के लिए कोई रिकवरी कुंजी नहीं लौटाई।';

  @override
  String get beeFetchWrongPassphrase => 'रिकवरी पासफ़्रेज़ मेल नहीं खाया। शब्द जांचें और फिर से कोशिश करें।';

  @override
  String get beeFetchCredentialsRejected => 'Bee ने प्रूफ़ और सीक्रेट स्वीकार नहीं किए।';

  @override
  String get beeFetchUnreadableResponse => 'Bee के जवाब में इस ब्रेसलेट के लिए कोई कुंजी टोकन नहीं था।';

  @override
  String get beeFetchNetwork => 'Bee के सर्वर तक नहीं पहुंच सके। अपना कनेक्शन जांचें और फिर से कोशिश करें।';

  @override
  String get beeFetchServerError => 'Bee के सर्वर ने एक त्रुटि लौटाई। बाद में फिर से कोशिश करें।';

  @override
  String get beeEncryptionReady => 'एन्क्रिप्टेड ऑडियो काम कर रहा है।';

  @override
  String get beeEncryptionAwaitingAudio => 'कुंजी सेट है। इसकी पुष्टि के लिए ब्रेसलेट से ऑडियो की प्रतीक्षा है।';

  @override
  String get beeEncryptionOpus => 'ब्रेसलेट Opus ऑडियो भेजता है, जिसे Omi अभी Bee से डिकोड नहीं करता।';

  @override
  String get beeEncryptionNoSecureIds => 'ब्रेसलेट ने सुरक्षित आईडी अनुरोध का जवाब नहीं दिया।';

  @override
  String get beeEncryptionSealedNoKey =>
      'ब्रेसलेट में पहले से कुंजी है। उसे यहां प्राप्त करें या पेस्ट करें, फिर दोबारा कनेक्ट करें।';

  @override
  String get beeEncryptionNeedsFullToken =>
      'ब्रेसलेट में अभी कोई कुंजी नहीं है और उसे पूरा 108-बाइट Bee कुंजी टोकन चाहिए। इसे अपने Bee लॉगिन से प्राप्त करें।';

  @override
  String get beeEncryptionInstallNoReply => 'ब्रेसलेट ने कुंजी इंस्टॉल का जवाब नहीं दिया।';

  @override
  String get beeEncryptionInstallRejected => 'ब्रेसलेट ने कुंजी टोकन अस्वीकार कर दिया।';

  @override
  String get beeEncryptionNoSessionNonce => 'ब्रेसलेट ने सेशन nonce नहीं भेजा।';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'ऑडियो आ रहा है लेकिन डिक्रिप्ट नहीं हो रहा। सहेजी गई कुंजी शायद इस ब्रेसलेट की नहीं है।';

  @override
  String get beeEncryptionSetupFailed =>
      'एन्क्रिप्टेड ऑडियो सेटअप विफल रहा। फिर से कोशिश करने के लिए दोबारा कनेक्ट करें।';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'आपका $name फ़र्मवेयर v$version चला रहा है, जो इसके ऑडियो को एन्क्रिप्ट करता है।\n\nब्रेसलेट की ऑडियो कुंजी मिलने पर Omi इसे डिकोड कर सकता है: डिवाइस सेटिंग्स खोलें, Bee ऑडियो कुंजी पर टैप करें, अपने Bee लॉगिन से कुंजी प्राप्त करें या पहले से मौजूद कुंजी पेस्ट करें, फिर दोबारा कनेक्ट करें।\n\nजब तक कुंजी नहीं जोड़ी जाती, इस फ़र्मवेयर के साथ ऑडियो कैप्चर काम नहीं करेगा।';
  }

  @override
  String get beeAudioKeyCopyTitle => 'कुंजी कॉपी करें?';

  @override
  String get beeAudioKeyCopyBody =>
      'जिसके पास भी यह कुंजी है, वह आपके ब्रेसलेट का ऑडियो डिक्रिप्ट कर सकता है, और दूसरे ऐप क्लिपबोर्ड पढ़ सकते हैं। इसे तुरंत किसी निजी जगह पर पेस्ट करें। Omi 1 मिनट बाद क्लिपबोर्ड साफ़ कर देता है।';

  @override
  String get restoreNoPlanHint =>
      'कोई सक्रिय प्लान नहीं मिला। क्या आपकी खरीद में Pro शामिल था? लिंक या कोड के लिए अपना ऑर्डर ईमेल देखें।';

  @override
  String get restoreEnterCode => 'कोड दर्ज करें';

  @override
  String get shopifyClaimUsed => 'यह ऑफ़र पहले ही क्लेम किया जा चुका है।';

  @override
  String get shopifyClaimHasPlan => 'आपके पास पहले से एक सक्रिय प्लान है।';

  @override
  String get shopifyClaimRevoked => 'यह ऑफ़र अब उपलब्ध नहीं है।';

  @override
  String get shopifyClaimInvalid => 'यह लिंक अमान्य है। मूल लिंक के लिए अपना ऑर्डर ईमेल देखें।';

  @override
  String get shopifyClaimFailed => 'Omi Pro को क्लेम नहीं किया जा सका। कृपया पुनः प्रयास करें।';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro $date तक सक्रिय है।';
  }

  @override
  String get playRestoreOtherSignInTitle => 'हमें आपका Omi Pro मिल गया है';

  @override
  String get playRestoreUnavailableTitle => 'रीस्टोर पूरा नहीं हुआ';

  @override
  String get summaryReadingTranscript => 'ट्रांसक्रिप्ट पढ़ी जा रही है…';

  @override
  String get summaryGeneratingTitle => 'शीर्षक बनाया जा रहा है…';

  @override
  String get summarySafeToLeave => 'बैकग्राउंड में चल रहा है · जाना सुरक्षित है';

  @override
  String get summaryStageTranscriptReady => 'ट्रांसक्रिप्ट तैयार है';

  @override
  String get summaryStageTitleAndActionItems => 'शीर्षक और कार्य';

  @override
  String get freePlanPhoneOnlyDesc =>
      'आपका मुफ़्त प्लान आपके फ़ोन पर प्रतिलेख बनाता है। क्लाउड में प्रतिलेख के लिए अपग्रेड करें।';

  @override
  String get cloudHeldAudioBodyFree =>
      'हर टैप, इस महीने के मिनट का उपयोग करके, एक रिकॉर्डिंग को बिना सारांश के प्रतिलेख में बदल देता है।';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'यह ऑडियो सहेजी गई बातचीत से संबंधित है, इसलिए आपका फ़ोन इसका प्रतिलेख नहीं बना सकता। क्लाउड प्रतिलेखन के लिए Omi Pro में अपग्रेड करें।';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'चार्ज होते समय आपका फ़ोन $freeAmount का मुफ़्त में प्रतिलेख बनाता है। बाकी $linkedAmount सहेजी गई बातचीत से संबंधित है और उसके लिए Omi Pro चाहिए।';
  }

  @override
  String get continueOnThisPhone => 'इस फ़ोन पर जारी रखें';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'क्लाउड प्रतिलेखन $date को समाप्त हो जाएगा';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'क्लाउड प्रतिलेखन $date तक';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Omi Pro के साथ तुरंत क्लाउड प्रतिलेख पाएं। अन्यथा Omi डिवाइस पर असीमित मुफ़्त प्रतिलेखन पर स्विच हो जाएगा — रात में आपके फ़ोन के चार्ज होते समय स्वचालित रूप से, या कभी भी मांग पर (बैटरी का उपयोग होता है)।';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'यह फ़ोन डिवाइस पर प्रतिलेख नहीं बना सकता। $date के बाद प्रतिलेखन जारी रखने के लिए Omi Pro में अपग्रेड करें।';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'यह फ़ोन प्रतिलेख क्यों नहीं बना सकता';

  @override
  String get phoneHelpAndroid17Body =>
      'Android 17 पर क्रैश रोकने के लिए ऑफ़लाइन प्रतिलेखन अस्थायी रूप से रोक दिया गया है। आपकी रिकॉर्डिंग सुरक्षित रूप से आपके फ़ोन पर रहती हैं — या तुरंत क्लाउड प्रतिलेखन के लिए Omi Pro में अपग्रेड करें।';

  @override
  String get phoneHelpProcessorBody =>
      'डिवाइस पर प्रतिलेखन के लिए समर्थित 64-बिट फ़ोन प्रोसेसर चाहिए। आपकी रिकॉर्डिंग सुरक्षित रूप से आपके फ़ोन पर रहती हैं — या तुरंत क्लाउड प्रतिलेखन के लिए Omi Pro में अपग्रेड करें।';

  @override
  String get phoneHelpUnavailableBody =>
      'डिवाइस पर प्रतिलेखन अभी इस फ़ोन या भाषा के लिए उपलब्ध नहीं है। आपकी रिकॉर्डिंग सुरक्षित रूप से आपके फ़ोन पर रहती हैं — या तुरंत क्लाउड प्रतिलेखन के लिए Omi Pro में अपग्रेड करें।';

  @override
  String get phoneHelpLinkedTitle => 'आपका फ़ोन इसका प्रतिलेख क्यों नहीं बना सकता';

  @override
  String get phoneHelpLinkedBody =>
      'यह ऑडियो क्लाउड में पहले से सहेजी गई बातचीत का अतिरिक्त बोल है। आपके फ़ोन पर इसका प्रतिलेख बनाने से डुप्लिकेट बातचीत बन जाएंगी। इसे स्वचालित रूप से अपनी सहेजी गई बातचीत में मिलाने के लिए Omi Pro में अपग्रेड करें।';

  @override
  String get phoneHelpHowTitle => 'फ़ोन प्रतिलेखन कैसे काम करता है';

  @override
  String get phoneHelpChargingTitle => 'चार्ज होते समय रातभर मुफ़्त';

  @override
  String get phoneHelpChargingBody =>
      'चार्जर पर लगे होने पर Omi रखी गई रिकॉर्डिंग का स्वचालित रूप से प्रतिलेख बनाता है (स्पीच मॉडल डाउनलोड करने के लिए एक बार Wi-Fi चाहिए)।';

  @override
  String get phoneHelpOnDemandTitle => 'कभी भी मांग पर';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'तुरंत प्रोसेस करने के लिए $button टैप करें (बैटरी का उपयोग होता है)।';
  }

  @override
  String get phoneHelpProTitle => 'Omi Pro के साथ तुरंत';

  @override
  String get phoneHelpProBody =>
      'चार्जर का इंतज़ार किए बिना रीयल-टाइम क्लाउड प्रतिलेख और स्पीकर लेबल पाने के लिए अपग्रेड करें।';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name ने अभी तक वॉइस सेट अप नहीं किया है। यह प्रॉम्प्ट कॉपी करें और $name को पेस्ट करें ताकि वह आपके पेंडेंट बटन का जवाब दे सके।';
  }

  @override
  String get leadAgentCopySetupPrompt => 'वॉइस सेटअप प्रॉम्प्ट कॉपी करें';

  @override
  String leadAgentSentTo(String name) {
    return '$name को भेजा गया';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return '$name को भेजा गया · पहुँच गया';
  }

  @override
  String leadAgentSentQueued(String name) {
    return '$name को भेजा गया · कतार में';
  }

  @override
  String get personaSourcesTitle => 'अपनी पर्सना को प्राइवेट डेटा इस्तेमाल करने दें?';

  @override
  String get personaSourcesPublishTitle => 'अपनी पर्सना को सार्वजनिक बनाएं?';

  @override
  String personaSourcesPublicBody(String name) {
    return '“$name” सार्वजनिक है। इससे चैट करने वाले लोग, यह जिन चीज़ों का इस्तेमाल करती है उनसे सीख सकते हैं।';
  }

  @override
  String get personaSourcesNow => 'इस समय इसमें आपकी प्राइवेट यादें और हाल की बातचीत शामिल हो सकती हैं।';

  @override
  String personaSourcesPublishBody(String name) {
    return 'जब “$name” सार्वजनिक हो जाएगी, तो इससे चैट करने वाले लोग यह जिन चीज़ों का इस्तेमाल करती है उनसे सीख सकेंगे। चुनें कि वे चीज़ें क्या हों।';
  }

  @override
  String get personaSourcesPublicOnly => 'केवल सार्वजनिक डेटा इस्तेमाल करें';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'केवल सार्वजनिक के रूप में सेट की गई यादें और आपके कनेक्ट किए गए X पोस्ट। Omi आपकी पर्सना और उसके विवरण को उसी के अनुसार फिर से लिखता है।';

  @override
  String get personaSourcesAllow => 'प्राइवेट डेटा की अनुमति दें';

  @override
  String get personaSourcesAllowDetail =>
      'साथ ही आपकी प्राइवेट यादें और हाल की बातचीत। दूसरे लोग जान सकते हैं कि उनमें क्या है।';

  @override
  String get personaSourcesLater =>
      'जब तक आप चुनाव नहीं करते, कुछ नहीं बदलता। आप सेटिंग्स में, डेटा और प्राइवेसी के अंतर्गत इसका उत्तर दे सकते हैं या इसे बदल सकते हैं।';

  @override
  String get personaSourcesChangeLater => 'आप इसे बाद में सेटिंग्स में, डेटा और प्राइवेसी के अंतर्गत बदल सकते हैं।';

  @override
  String get personaSourcesSavedPublicOnly => 'सेव हो गया। Omi आपकी पर्सना को फिर से लिख रहा है।';

  @override
  String get personaSourcesSavedAllowed => 'सेव हो गया। आपकी पर्सना प्राइवेट डेटा इस्तेमाल कर सकती है।';

  @override
  String get personaSourcesSetting => 'सार्वजनिक पर्सना';

  @override
  String get personaSourcesSettingDetail => 'लोग आपकी पर्सना से क्या सीख सकते हैं';

  @override
  String get personaSourcesStatePublicOnly => 'केवल सार्वजनिक यादें और X पोस्ट इस्तेमाल करती है';

  @override
  String get personaSourcesStateAllowed => 'प्राइवेट यादें और बातचीत इस्तेमाल कर सकती है';

  @override
  String get personaSourcesStateUnanswered => 'अभी तक चुना नहीं गया। हाल की बातचीत इस्तेमाल कर सकती है';

  @override
  String get freshNoOmiGetOne => 'Omi नहीं है? अभी लें';

  @override
  String get freshKickerPrivacy => 'प्राइवेसी';

  @override
  String get freshDataEncrypted => 'एन्क्रिप्टेड';

  @override
  String get freshDataEncryptedDetail => 'भेजते और सेव करते समय';

  @override
  String get freshDataOpenSource => 'ओपन सोर्स';

  @override
  String get freshDataOpenSourceDetail => 'कोई भी देख सकता है कि यह क्या करता है';

  @override
  String get freshDataDelete => 'कभी भी डिलीट करें';

  @override
  String get freshDataDeleteDetail => 'कोई भी बातचीत या अपना सारा डेटा';

  @override
  String get freshKickerImportant => 'ज़रूरी';

  @override
  String get freshPermissionsTitle => 'सूचनाएं और लोकेशन चालू करें';

  @override
  String get freshPermissionsNoteIphone => 'आपका iPhone हर एक के लिए अनुमति मांगेगा।';

  @override
  String get freshPermissionsNotePhone => 'आपका फ़ोन हर एक के लिए अनुमति मांगेगा।';

  @override
  String get freshSampleNotification => 'Sam के साथ बातचीत: 3 फ़ॉलो-अप';

  @override
  String get freshSamplePlace => 'Sam के साथ कॉफ़ी';

  @override
  String get freshSamplePlaceDetail => 'डाउनटाउन · सुबह 10:30';

  @override
  String get freshNotificationsOffTitle => 'सूचनाएं बंद हैं';

  @override
  String get freshNotificationsOffBody => 'सारांश या कार्य तैयार होने पर आपको अलर्ट नहीं मिलेंगे।';

  @override
  String get freshLocationOffTitle => 'लोकेशन बंद है';

  @override
  String get freshLocationOffBody => 'आपकी बातचीत में यह नहीं दिखेगा कि वह कहां हुई।';

  @override
  String get freshTurnOnInSettings => 'सेटिंग्स में चालू करें';

  @override
  String get freshContinueWithout => 'फिर भी जारी रखें';

  @override
  String get freshMoreLanguages => 'और भाषाएं';

  @override
  String get freshRedLightReady => 'लाल लाइट का मतलब है कि यह कनेक्ट होने के लिए तैयार है।';

  @override
  String get freshKickerTour => 'टूर';

  @override
  String get freshTourBody => 'खुद आज़माकर सीखें। करीब 2 मिनट।';

  @override
  String get freshKickerAsk => 'पूछें';

  @override
  String get freshAskTitle => 'Omi आपके सवालों के जवाब दे सकता है';

  @override
  String get freshOneShortPress => 'एक बार हल्के से दबाएं';

  @override
  String get freshAskOutLoud => 'कुछ भी बोलकर पूछें';

  @override
  String get freshPressAgain => 'हो जाने पर बटन दोबारा दबाएं';

  @override
  String get freshVoiceOffDetail => 'जवाब सिर्फ़ स्क्रीन पर दिखेंगे';

  @override
  String get freshVoiceHeadphonesDetail => 'प्राइवेट, सिर्फ़ आपके कानों में';

  @override
  String get freshVoiceAlwaysDetail => 'हेडफ़ोन न होने पर फ़ोन स्पीकर';

  @override
  String get freshKickerPower => 'चालू/बंद';

  @override
  String get freshTurnOffTitle => 'अपना Omi बंद करें';

  @override
  String get freshTurnOffDetail => 'लाइट बुझ जाती है और Omi बंद हो जाता है';

  @override
  String get freshTurnOnTitle => 'अपना Omi दोबारा चालू करें';

  @override
  String get freshTurnOnPress => 'बटन एक बार दबाएं';

  @override
  String get freshTurnOnDetail => 'Omi वाइब्रेट करके फिर से रिकॉर्डिंग शुरू करता है';

  @override
  String get freshLightBlue => 'नीली';

  @override
  String get freshLightRed => 'लाल';

  @override
  String get freshLightNone => 'लाइट बंद';

  @override
  String get freshLightReady => 'कनेक्ट होने के लिए तैयार';

  @override
  String get freshDoubleTapTitle => 'चुनें कि डबल टैप से क्या हो';

  @override
  String get freshMuteDetail => 'जब प्राइवेसी चाहिए, रिकॉर्डिंग रोकें';

  @override
  String get freshEndDetail => 'इसे सेव करें और नई शुरू करें';

  @override
  String get freshStarDetail => 'इसे ज़रूरी के तौर पर मार्क करें';

  @override
  String get freshAskSummary => 'दबाएं, बोलें, फिर दबाएं';

  @override
  String get freshVoiceAnswers => 'आवाज़ में जवाब';

  @override
  String get freshHoldButton => 'बटन दबाए रखें';

  @override
  String get freshReplay => 'यह टूर सेटिंग्स में कभी भी दोबारा देखें।';

  @override
  String get freshKickerFirstRecording => 'पहली रिकॉर्डिंग';

  @override
  String get freshWorkTitle => 'आप क्या काम करते हैं?';

  @override
  String get freshWorkFounder => 'फ़ाउंडर';

  @override
  String get freshWorkManager => 'मैनेजर';

  @override
  String get freshWorkEngineer => 'इंजीनियर';

  @override
  String get freshWhyTitle => 'Omi क्यों?';

  @override
  String get freshChooseAny => 'एक या ज़्यादा चुनें';

  @override
  String get freshWhyMeetings => 'मीटिंग';

  @override
  String get freshWhyStudying => 'पढ़ाई';

  @override
  String get freshKickerOneQuestion => 'एक सवाल';

  @override
  String get freshKickerAiTools => 'AI टूल';

  @override
  String get freshAiToolsTitle => 'अपने AI को सुनने की ताकत दें';

  @override
  String freshAiToolsConnect(String app) {
    return '$app कनेक्ट करें';
  }

  @override
  String get freshKickerAlmostThere => 'बस थोड़ा और';

  @override
  String get freshUseOnMac => 'अपने Mac पर Omi इस्तेमाल करें';

  @override
  String get freshWhileYouWait => 'इंतज़ार के दौरान';

  @override
  String get freshTrialReminder => 'आपका ट्रायल खत्म होने से पहले हम आपको याद दिलाएँगे।';

  @override
  String get doubleTapAskOmi => 'Omi से पूछें (सिंगल टैप बंद)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'सारांश बदल गया है, इसलिए आपका संपादन सहेजा नहीं गया। अपना टेक्स्ट देखने के लिए सारांश पर दो बार टैप करें।';

  @override
  String taskAppNotDefault(String appName) {
    return 'आपकी पसंद सहेज ली गई है, लेकिन $appName को अभी आपके कार्य नहीं मिल रहे हैं।';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName ने अपडेट पूरा होने की पुष्टि नहीं की। थोड़ा रुकें, फिर उसका वर्शन जाँचने के लिए दोबारा कोशिश करें।';
  }

  @override
  String get omiStillPaused => 'Omi अभी भी रुका हुआ है';

  @override
  String get phoneCallNumberInvalid => 'यह फ़ोन नंबर सही नहीं लगता। इसे जाँचें, या देश का कोड जोड़ें।';

  @override
  String get planChangedNowMessage => 'आपका नया प्लान अब चालू है।';

  @override
  String get planChangedAfterTrialMessage =>
      'आपका मुफ़्त ट्रायल जारी रहेगा। आपका नया प्लान उसके खत्म होने पर शुरू होगा।';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'बदलाव शेड्यूल हो गया! आपका सालाना प्लान आपकी बिलिंग अवधि के अंत तक जारी रहेगा, फिर अपने आप मासिक में बदल जाएगा।';

  @override
  String get transcriptLineChanged => 'आपके संपादन के दौरान यह लाइन बदल गई। इसे ठीक करने के लिए इसे दोबारा खोलें।';

  @override
  String get aiGenIconFailedSendAgain =>
      'आपका ऐप तैयार है, लेकिन उसका आइकन बन नहीं पाया। सिर्फ़ आइकन को दोबारा बनाने के लिए अपना प्रॉम्प्ट फिर से भेजें।';

  @override
  String get summaryTranscriptionFailedTitle => 'ट्रांसक्राइब नहीं हो सका';

  @override
  String get tasksLoadFailed => 'आपके कार्य लोड नहीं हो सके।';

  @override
  String get couldNotLoadTask => 'यह कार्य लोड नहीं हो सका';

  @override
  String get homeLockedProcess => 'प्रोसेस करने के लिए टैप करें';

  @override
  String get processingLimitReached => 'मासिक सीमा पूरी हो गई';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'क्या $count रिकॉर्डिंग प्रोसेस करें?',
      one: 'क्या $count रिकॉर्डिंग प्रोसेस करें?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'लगभग $count मिनट',
      one: 'लगभग $count मिनट',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'लगभग $hours घंटे',
      one: 'लगभग $hours घंटा',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'ऑडियो की प्रतीक्षा';

  @override
  String get agentHandoffNotDelivered => 'डिलीवर नहीं हुआ';

  @override
  String get agentHandoffUnconfirmedTitle => 'पुष्टि नहीं हुई';

  @override
  String agentHandoffUnconfirmed(String name) {
    return 'हो सकता है कि $name को यह पहले ही मिल गया हो। दोबारा कहने से पहले $name देखें।';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name की सीमा पूरी हो गई है';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name कनेक्ट नहीं है';
  }

  @override
  String get agentHandoffDeclined => 'नहीं भेजा गया। Omi यह खुद नहीं कर सकता।';

  @override
  String get agentHandoffEarlierMessages => 'हाल के चैट संदेश भी साथ जाएंगे।';

  @override
  String get agentHandoffIncluded => 'बाद के एक अनुरोध में शामिल किया गया।';

  @override
  String get agentHandoffAsksOnce => 'अगली बार Omi सीधे भेज देगा, ज़रूरत होने पर हाल के संदेशों के साथ।';

  @override
  String agentHandoffTakesButton(String name) {
    return 'Omi की जगह $name आपके पेंडेंट बटन का भी जवाब देगा। इसे आप एकीकरण में बदल सकते हैं।';
  }

  @override
  String get pendantButtonTitle => 'पेंडेंट बटन';

  @override
  String get pendantButtonOmiDetail => 'आपके पेंडेंट बटन का जवाब देता है';

  @override
  String pendantButtonPressOnce(String name) {
    return '$name से बात करने के लिए एक बार दबाएँ';
  }

  @override
  String get pendantButtonNeedsSetup => 'वॉइस सेटअप की ज़रूरत है';

  @override
  String get pendantButtonSendTest => 'टेस्ट भेजें';

  @override
  String get pendantButtonTestDelivered => 'डिलीवर हो गया';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return '$latencyMs मिलीसेकंड में डिलीवर हुआ';
  }

  @override
  String get pendantButtonTestNotConfigured => 'वॉइस इनबॉक्स अभी तक कॉन्फ़िगर नहीं किया गया है';

  @override
  String get pendantButtonTestNotListening => 'एजेंट अभी सुन नहीं रहा है';

  @override
  String get pendantButtonTestWakeUnavailable => 'वेक सर्विस उपलब्ध नहीं है — फिर से प्रयास करें';

  @override
  String get pendantButtonTestTimeout => 'Webhook का इंतज़ार करते हुए टाइम आउट हो गया';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL अस्वीकार किया गया';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook ने $code लौटाया';
  }

  @override
  String get pendantButtonTestRateLimited => 'बहुत ज़्यादा टेस्ट। एक मिनट प्रतीक्षा करें और फिर से प्रयास करें।';

  @override
  String get pendantButtonTestFailed => 'टेस्ट नहीं भेजा जा सका। फिर से प्रयास करें।';

  @override
  String get updatePaymentMethod => 'भुगतान विधि अपडेट करें';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'बिना पुष्ट किए गए बैकअप ($duration) वाला ऑडियो स्थायी रूप से खो सकता है।';
  }

  @override
  String get exportIncomplete => 'Omi आपका सारा डेटा शामिल नहीं कर सका। कोई फ़ाइल साझा नहीं की गई।';

  @override
  String get exportSaveFailed => 'इस डिवाइस पर निर्यात सहेजा नहीं जा सका। उपलब्ध स्टोरेज जांचें और पुनः प्रयास करें।';

  @override
  String get syncInvalidFile => 'Omi इस फ़ॉर्मैट की फ़ाइल अपलोड नहीं कर सका। मदद के लिए सपोर्ट से संपर्क करें।';

  @override
  String get transcriptReadUnavailable => 'हम अभी यह प्रतिलेख लोड नहीं कर पा रहे हैं।';

  @override
  String get connectDotStepPaste => 'कॉपी किया गया संदेश अपने Dot में पेस्ट करें';

  @override
  String get connectDotSetUp => 'Dot में सेट अप करें';

  @override
  String homeOfflineUpdated(String time) {
    return 'ऑफ़लाइन · $time को अपडेट किया गया';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'रीफ्रेश नहीं हो सका · $time को अपडेट किया गया';
  }

  @override
  String homeLastUpdated(String time) {
    return 'आखिरी बार $time को अपडेट किया गया';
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
  String get batteryAfterFirstCharge => 'पहले चार्ज के बाद बैटरी दिखती है (~20–30 मिनट)';

  @override
  String get batteryChargingFirstReading => 'बैटरी चार्ज हो रही है · रीडिंग ~20–30 मिनट में';

  @override
  String get batteryFirstChargeFullLabel => 'पूरा चार्ज';

  @override
  String get batteryFirstChargeFullValue => 'लगभग 45–60 मिनट';

  @override
  String get batteryFirstChargeReliableLabel => 'भरोसेमंद रीडिंग';

  @override
  String get batteryFirstChargeReliableValue => 'चार्जर पर लगभग 20–30 मिनट';

  @override
  String get batteryFirstChargeSheetBody =>
      'आपके Omi की बैटरी का प्रतिशत पहले चार्ज के बाद भरोसेमंद हो जाता है। उससे पहले हम इसे छिपा देते हैं ताकि आपको गलत संख्या न दिखे।';

  @override
  String get batteryFirstChargeSheetTitle => 'बैटरी रीडिंग';

  @override
  String get batteryFirstChargeUnplugTip =>
      'चार्ज करते समय, जब तक आप Omi को थोड़ी देर के लिए चार्जर से नहीं निकालते, रीडिंग छिपी रह सकती है।';

  @override
  String get pairingEmptyBlue => 'नीली लाइट? Omi को अपने दूसरे फ़ोन से डिसकनेक्ट करें।';

  @override
  String get pairingEmptyRed => 'लाल लाइट स्थिर है या टिमटिमा रही है? Omi को अपने iPhone के पास रखें।';

  @override
  String get pairingEmptyWake => 'लाइट नहीं आ रही? Omi का बटन एक बार दबाएं। फिर भी बंद है? इसे चार्ज करें।';

  @override
  String get useLocationInChat => 'चैट में लोकेशन का उपयोग करें';

  @override
  String get useLocationInChatDesc =>
      'मौसम और आस-पास की जगहों जैसे स्थानीय जवाबों के लिए Omi चैट और वेब सर्च के साथ अपनी लोकेशन साझा करें।';

  @override
  String get pairingTurnBluetoothOn => 'ब्लूटूथ चालू करें';

  @override
  String get pairingAndroidBluetoothOff => 'ब्लूटूथ बंद है. अपना Omi खोजने के लिए इसे चालू करें.';

  @override
  String get pairingBluetoothWaiting => 'ब्लूटूथ तैयार होते ही Omi खोज शुरू कर देगा।';

  @override
  String get pairingBluetoothUnavailable => 'अपने फ़ोन की ब्लूटूथ सेटिंग्स जांचें और पुनः प्रयास करें.';

  @override
  String get pairingNearbyDevices => 'आस-पास के डिवाइसों को अनुमति दें';

  @override
  String get pairingNearbyReason =>
      'Omi को आपका पहनने योग्य डिवाइस खोजने और उससे कनेक्ट करने के लिए इस अनुमति की आवश्यकता है.';

  @override
  String get pairingLocationReason => 'आपका Omi खोजने के लिए Android के इस वर्शन को लोकेशन एक्सेस की आवश्यकता है.';

  @override
  String get pairingNearbySettings =>
      'सेटिंग्स में, अनुमतियां पर टैप करें और Omi के लिए आस-पास के डिवाइसों को अनुमति दें.';

  @override
  String get pairingLocationSettings =>
      'सेटिंग्स में, अनुमतियां पर टैप करें और ऐप का उपयोग करते समय Omi के लिए लोकेशन की अनुमति दें.';

  @override
  String get pairingBluetoothOffTitle => 'ब्लूटूथ चालू करें';

  @override
  String get pairingBluetoothWaitingTitle => 'ब्लूटूथ की प्रतीक्षा में';

  @override
  String get pairingBluetoothUnavailableTitle => 'ब्लूटूथ उपलब्ध नहीं है';

  @override
  String get setupGetOmiDevice => 'Omi प्राप्त करें';

  @override
  String get pairingErrorTryAgain => 'कनेक्ट नहीं हो सका। आइए फिर से प्रयास करें।';
}
