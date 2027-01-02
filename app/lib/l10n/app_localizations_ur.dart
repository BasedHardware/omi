// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Urdu (`ur`).
class AppLocalizationsUr extends AppLocalizations {
  AppLocalizationsUr([String locale = 'ur']) : super(locale);

  @override
  String get chunkTimelineSharing => 'ریکارڈنگ کی قابلِ اعتماد کارکردگی کی رپورٹیں شیئر کریں';

  @override
  String get chunkTimelineSharingDescription =>
      'گمشدہ ریکارڈنگز کی جانچ کے لیے ریکارڈنگ کے اوقات، اپ لوڈ کی کیفیت اور ڈیوائس کی حالت Omi سپورٹ کو بھیجیں۔ رپورٹس میں آڈیو یا گفتگو کی نقل شامل نہیں ہوتی۔';

  @override
  String get sessionExpiredSignInAgain => 'سیشن کی میعاد ختم ہو گئی — دوبارہ سائن ان کریں۔';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'بات چیت';

  @override
  String get transcriptTab => 'ٹرانسکرپٹ';

  @override
  String get actionItemsTab => 'کام';

  @override
  String get deleteConversationTitle => 'بات چیت حذف کریں؟';

  @override
  String get conversationDeleteCloudWarning =>
      'کلاؤڈ کی نقول آپ کے اکاؤنٹ اور تمام مطابقت پذیر آلات سے حذف ہو جائیں گی۔ کارروائی واپس لینے کا وقت ختم ہونے پر یہ حذف مستقل ہو جائے گا۔';

  @override
  String get deleteConversationMessage =>
      'متعلقہ کام، آڈیو اور یادیں بھی حذف ہو جائیں گے۔ جو یادیں آپ نے لکھی ہیں یا جن میں ترمیم کی ہے وہ محفوظ رہیں گی۔';

  @override
  String get confirm => 'تصدیق کریں';

  @override
  String get cancel => 'منسوخ کریں';

  @override
  String get ok => 'ٹھیک ہے';

  @override
  String get delete => 'حذف کریں';

  @override
  String get add => 'شامل کریں';

  @override
  String get update => 'اپڈیٹ کریں';

  @override
  String get save => 'محفوظ کریں';

  @override
  String get edit => 'ترمیم کریں';

  @override
  String get close => 'بند کریں';

  @override
  String get clear => 'صاف کریں';

  @override
  String get copyTranscript => 'ٹرانسکرپٹ کاپی کریں';

  @override
  String get copySummary => 'خلاصہ کاپی کریں';

  @override
  String get copyConversationId => 'گفتگو کی ID کاپی کریں';

  @override
  String get conversationIdCopied => 'گفتگو کی ID کلپ بورڈ پر کاپی ہو گئی';

  @override
  String get testPrompt => 'ٹیسٹ پروپٹ';

  @override
  String get reprocessConversation => 'بات چیت دوبارہ پروسیس کریں';

  @override
  String get deleteConversation => 'بات چیت حذف کریں';

  @override
  String get contentCopied => 'مواد کلپ بورڈ پر کاپی ہو گیا';

  @override
  String get failedToUpdateStarred => 'اسٹار شدہ حالت اپڈیٹ نہیں ہو سکی۔';

  @override
  String get conversationUrlNotShared => 'بات چیت کا URL شیئر نہیں کیا جا سکا۔';

  @override
  String get errorProcessingConversation => 'بات چیت کو پروسیس کرتے ہوئے خرابی۔ براہ کرم بعد میں دوبارہ کوشش کریں۔';

  @override
  String get noInternetConnection => 'انٹرنیٹ کنکشن نہیں';

  @override
  String get unableToDeleteConversation => 'بات چیت حذف نہیں کی جا سکی';

  @override
  String get somethingWentWrong => 'کچھ غلط ہو گیا! براہ کرم بعد میں دوبارہ کوشش کریں۔';

  @override
  String get copyErrorMessage => 'خرابی کا پیغام کاپی کریں';

  @override
  String get errorCopied => 'خرابی کا پیغام کلپ بورڈ پر کاپی ہو گیا';

  @override
  String get remaining => 'باقی';

  @override
  String get loading => 'لوڈ ہو رہا ہے…';

  @override
  String get loadingDuration => 'مدت لوڈ ہو رہی ہے…';

  @override
  String secondsCount(int count) {
    return '$count سیکنڈ';
  }

  @override
  String get people => 'لوگ';

  @override
  String get addNewPerson => 'نیا شخص شامل کریں';

  @override
  String get editPerson => 'شخص میں ترمیم کریں';

  @override
  String get createPersonHint => 'ایک نیا شخص بنائیں اور Omi کو ان کی بات کو سمجھنے کی تربیت دیں!';

  @override
  String get speechProfile => 'وائس پروفائل';

  @override
  String sampleNumber(int number) {
    return 'نمونہ $number';
  }

  @override
  String get settings => 'ترتیبات';

  @override
  String get language => 'زبان';

  @override
  String get selectLanguage => 'زبان منتخب کریں';

  @override
  String get deleting => 'حذف ہو رہا ہے…';

  @override
  String get pleaseCompleteAuthentication =>
      'براہ کرم اپنے براؤزر میں تصدیق مکمل کریں۔ مکمل ہونے کے بعد، ایپ پر واپس جائیں۔';

  @override
  String get failedToStartAuthentication => 'تصدیق شروع نہیں ہو سکی';

  @override
  String get importStarted => 'درآمد شروع ہو گئی! مکمل ہونے پر آپ کو مطلع کیا جائے گا۔';

  @override
  String get failedToStartImport => 'درآمد شروع نہیں ہو سکی۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get couldNotAccessFile => 'منتخب فائل تک رسائی نہیں ہو سکی';

  @override
  String get askOmi => 'Omi سے پوچھیں';

  @override
  String get done => 'مکمل';

  @override
  String get disconnected => 'منقطع';

  @override
  String get searching => 'تلاش ہو رہی ہے';

  @override
  String get connectDevice => 'ڈیوائس سے جڑیں';

  @override
  String get monthlyLimitReached => 'آپ نے اپنی ماہانہ حد پوری کر دی۔';

  @override
  String get checkUsage => 'استعمال دیکھیں';

  @override
  String get syncingRecordings => 'ریکارڈنگز ہم وقت میں لائے جا رہے ہیں';

  @override
  String get recordingsToSync => 'ہم وقت میں لانے کے لیے ریکارڈنگز';

  @override
  String get allCaughtUp => 'سب کچھ اپڈیٹ ہے';

  @override
  String get sync => 'ہم وقت';

  @override
  String get pendantUpToDate => 'پینڈنٹ تازہ ترین ہے';

  @override
  String get allRecordingsSynced => 'تمام ریکارڈنگز ہم وقت میں ہیں';

  @override
  String get syncingInProgress => 'ہم وقت میں لانا جاری ہے';

  @override
  String get readyToSync => 'ہم وقت میں لانے کے لیے تیار';

  @override
  String get tapSyncToStart => 'شروع کرنے کے لیے ہم وقت تھپتھپائیں';

  @override
  String get pendantStopQuestionTitle => 'آپ نے اپنا پینڈنٹ پہننا کیوں چھوڑ دیا؟';

  @override
  String get pendantStopReasonUncomfortable => 'پہننے میں تکلیف دہ';

  @override
  String get pendantStopReasonHabit => 'بھول جانا یا عادت کبھی نہ بننا';

  @override
  String get pendantStopReasonCharging => 'چارج کرنا دقت طلب ہے';

  @override
  String get pendantStopReasonValue => 'اتنا مفید نہیں';

  @override
  String get pendantStopReasonDevice => 'ڈیوائس کا مسئلہ';

  @override
  String get pendantStopReasonOther => 'دیگر';

  @override
  String get pendantStopOptionalNote => 'نوٹ شامل کریں (اختیاری)';

  @override
  String get pendantStopSendNote => 'نوٹ بھیجیں';

  @override
  String get pendantStopQuestionThanks => 'اپنے فیڈبیک شیئر کرنے کا شکریہ';

  @override
  String get pendantNotConnected => 'پینڈنٹ متصل نہیں۔ ہم وقت کے لیے جڑیں۔';

  @override
  String get everythingSynced => 'سب کچھ پہلے سے ہم وقت میں ہے۔';

  @override
  String get recordingsNotSynced => 'آپ کے پاس ریکارڈنگز ہیں جو ابھی ہم وقت میں نہیں ہیں۔';

  @override
  String get syncingBackground => 'ہم آپ کی ریکارڈنگز کو پس منظر میں ہم وقت میں لاتے رہیں گے۔';

  @override
  String get noConversationsYet => 'ابھی کوئی بات چیت نہیں';

  @override
  String get noStarredConversations => 'کوئی اسٹار شدہ بات چیت نہیں';

  @override
  String get starConversationHint => 'بات چیت کو اسٹار کرنے کے لیے، اسے کھولیں اور ہیڈر میں ستارے کی علامت تھپتھپائیں۔';

  @override
  String get searchConversations => 'بات چیتوں کو تلاش کریں';

  @override
  String selectedCount(int count) {
    return '$count منتخب';
  }

  @override
  String get merge => 'ملائیں';

  @override
  String get mergeConversations => 'بات چیتیں ملائیں';

  @override
  String mergeConversationsMessage(int count) {
    return 'یہ $count بات چیتوں کو ایک میں ملاتا ہے۔ اصل بات چیتیں حذف کر دی جائیں گی اور انہیں بحال نہیں کیا جا سکے گا۔';
  }

  @override
  String get mergingInBackground => 'پس منظر میں ملایا جا رہا ہے۔ اس میں کچھ لمحے لگ سکتے ہیں۔';

  @override
  String get failedToStartMerge => 'ملانا شروع نہیں ہو سکا';

  @override
  String get askAnything => 'کچھ بھی پوچھیں';

  @override
  String get noMessagesYet => 'ابھی کوئی پیغام نہیں!\nکیا آپ بات چیت شروع نہیں کریں گے?';

  @override
  String get deletingMessages => 'اپنے پیغامات کو Omi کی یادوں سے حذف کیا جا رہا ہے…';

  @override
  String get messageCopied => '✨ پیغام کلپ بورڈ پر کاپی ہو گیا';

  @override
  String get cannotReportOwnMessage => 'آپ اپنے پیغامات کی اطلاع نہیں دے سکتے۔';

  @override
  String get reportMessage => 'پیغام کی اطلاع دیں';

  @override
  String get reportMessageConfirm => 'اس پیغام کی اطلاع دیں؟';

  @override
  String get messageReported => 'پیغام کی کامیابی سے اطلاع دی گئی۔';

  @override
  String get thankYouFeedback => 'آپ کے فیڈبیک کے لیے شکریہ!';

  @override
  String get clearChat => 'بات چیت صاف کریں';

  @override
  String get clearChatConfirm => 'اس چیٹ کے تمام پیغامات حذف ہو جائیں گے۔ یہ کالعدم نہیں ہو سکتا۔';

  @override
  String get maxFilesLimit => 'آپ ایک وقت میں صرف 4 فائلیں اپ لوڈ کر سکتے ہیں';

  @override
  String get chatWithOmi => 'Omi کے ساتھ بات چیت کریں';

  @override
  String get apps => 'ایپلیکیشنز';

  @override
  String get noAppsFound => 'کوئی ایپلیکیشن نہیں ملی';

  @override
  String get tryAdjustingSearch => 'اپنی تلاش یا فلٹرز میں ترمیم کرنے کی کوشش کریں';

  @override
  String get createYourOwnApp => 'اپنی خود کی ایپلیکیشن بنائیں';

  @override
  String get searchApps => 'ایپلیکیشنز تلاش کریں';

  @override
  String get myApps => 'میری بنائی ہوئی';

  @override
  String get installedApps => 'انسٹال شدہ ایپلیکیشنز';

  @override
  String get unableToFetchApps => 'ایپلیکیشنز حاصل نہیں کر سکے :(\n\nاپنا انٹرنیٹ کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get aboutOmi => 'Omi کے بارے میں';

  @override
  String get privacyPolicy => 'رازداری کی پالیسی';

  @override
  String get visitWebsite => 'ویب سائٹ دیکھیں';

  @override
  String get helpOrInquiries => 'مدد یا سوالات؟';

  @override
  String get joinCommunity => 'کمیونٹی میں شامل ہوں!';

  @override
  String get deleteAccountTitle => 'اکاؤنٹ حذف کریں';

  @override
  String get deleteAccountConfirm => 'کیا آپ واقعی اپنا اکاؤنٹ حذف کرنا چاہتے ہیں؟';

  @override
  String get cannotBeUndone => 'یہ واپس نہیں کیا جا سکتا۔';

  @override
  String get allDataErased => 'آپ کی یادیں اور گفتگوئیں مٹا دی جائیں گی۔';

  @override
  String get appsDisconnected => 'آپ کی ایپس اور انٹیگریشنز منقطع ہو جائیں گی۔';

  @override
  String get exportBeforeDelete =>
      'آپ اپنا اکاؤنٹ حذف کرنے سے پہلے اپنا ڈیٹا ایکسپورٹ کر سکتے ہیں، لیکن ایک بار حذف ہونے کے بعد، اسے بحال نہیں کیا جا سکتا۔';

  @override
  String get deleteAccountCheckbox =>
      'میں سمجھتا ہوں کہ میرے اکاؤنٹ کو حذف کرنا مستقل ہے اور تمام ڈیٹا، بشمول یادیں اور بات چیتیں، کھو جائیں گے اور بحال نہیں ہو سکیں گے۔';

  @override
  String get areYouSure => 'کیا آپ یقین ہیں؟';

  @override
  String get deleteAccountFinal =>
      'یہ عمل ناقابل واپسی ہے اور آپ کے اکاؤنٹ اور تمام منسلکہ ڈیٹا کو مستقل طور پر حذف کر دے گا۔ کیا آپ آگے بڑھنا چاہتے ہیں؟';

  @override
  String get deleteNow => 'اب حذف کریں';

  @override
  String get goBack => 'واپس جائیں';

  @override
  String get checkBoxToConfirm =>
      'تصدیق کے لیے باکس چیک کریں کہ آپ سمجھتے ہیں کہ اپنے اکاؤنٹ کو حذف کرنا مستقل اور ناقابل واپسی ہے۔';

  @override
  String get profile => 'پروفائل';

  @override
  String get name => 'نام';

  @override
  String get email => 'ای میل';

  @override
  String get customVocabulary => 'حسب ضرورت الفاظ';

  @override
  String get identifyingOthers => 'دوسروں کی شناخت';

  @override
  String get paymentMethods => 'ادائیگی کے طریقے';

  @override
  String get conversationDisplay => 'بات چیت کی نمائش';

  @override
  String get dataPrivacy => 'ڈیٹا کی رازداری';

  @override
  String get userId => 'صارف کی نشانی';

  @override
  String get notSet => 'مقرر نہیں';

  @override
  String get userIdCopied => 'صارف کی نشانی کلپ بورڈ پر کاپی ہو گئی';

  @override
  String get systemDefault => 'نظام کا ڈیفالٹ';

  @override
  String get planAndUsage => 'منصوبہ اور استعمال';

  @override
  String get offlineSync => 'آفلائن ہم وقت';

  @override
  String get autoSync => 'خودکار مطابقت';

  @override
  String get autoSyncDescription => 'جب آپ کا آلہ منسلک ہو تو آف لائن ریکارڈنگز کو خودکار طور پر سنک کریں';

  @override
  String get omiButtonActions => 'Omi بٹن کے اعمال';

  @override
  String get deviceSettings => 'ڈیوائس کی ترتیبات';

  @override
  String get integrations => 'انضمام';

  @override
  String get suggestFeature => 'کوئی فیچر تجویز کریں';

  @override
  String get helpCenter => 'مدد کا مرکز';

  @override
  String get developerSettings => 'ڈیولپر ترتیبات';

  @override
  String get getOmiForMac => 'Mac کے لیے Omi حاصل کریں';

  @override
  String get referralProgram => 'حوالہ دینے والے پروگرام';

  @override
  String get signOut => 'سائن آؤٹ کریں';

  @override
  String get appAndDeviceCopied => 'ایپلیکیشن اور ڈیوائس کی تفصیلات کاپی ہو گئیں';

  @override
  String get wrapped2025 => 'Wrapped 2025';

  @override
  String get yourPrivacyYourControl => 'آپ کی رازداری، آپ کا کنٹرول';

  @override
  String get learnMore => 'مزید جانیں…';

  @override
  String get dataProtectionLevel => 'ڈیٹا تحفظ کی سطح';

  @override
  String get appAccess => 'ایپلیکیشن تک رسائی';

  @override
  String get appAccessDesc =>
      'درج ذیل ایپلیکیشنز آپ کے ڈیٹا تک رسائی کر سکتی ہیں۔ اس کے اذن کو سنبھالنے کے لیے کسی ایپلیکیشن پر تھپتھپائیں۔';

  @override
  String get noAppsExternalAccess => 'کوئی بھی انسٹال شدہ ایپلیکیشن آپ کے ڈیٹا تک بیرونی رسائی نہیں رکھتی۔';

  @override
  String get deviceName => 'ڈیوائس کا نام';

  @override
  String get deviceId => 'ڈیوائس کی نشانی';

  @override
  String get firmware => 'فرم ویئر';

  @override
  String get sdCardSync => 'SD کارڈ ہم وقت';

  @override
  String get hardwareRevision => 'ہارڈ ویئر کی تبدیلی';

  @override
  String get modelNumber => 'ماڈل نمبر';

  @override
  String get manufacturer => 'تیاری کنندہ';

  @override
  String get doubleTap => 'دوگنا تھپتھپائیں';

  @override
  String get ledBrightness => 'LED روشنی';

  @override
  String get micGain => 'مائک کا حصول';

  @override
  String get disconnect => 'منقطع کریں';

  @override
  String get forgetDevice => 'ڈیوائس بھول جائیں';

  @override
  String get chargingIssues => 'چارج کرنے میں مسائل';

  @override
  String get disconnectDevice => 'ڈیوائس منقطع کریں';

  @override
  String get unpairDevice => 'ڈیوائس سے جوڑی کو ہٹائیں';

  @override
  String get unpairAndForget => 'ڈیوائس سے جوڑی کو ہٹائیں اور بھول جائیں';

  @override
  String get deviceDisconnectedMessage => 'آپ کا Omi منقطع ہو گیا ہے 😔';

  @override
  String get deviceUnpairedMessage =>
      'ڈیوائس سے جوڑی ہٹائی گئی۔ ترتیبات > Bluetooth پر جائیں اور جوڑی ہٹانا مکمل کرنے کے لیے ڈیوائس بھول جائیں۔';

  @override
  String get unpairDialogTitle => 'ڈیوائس سے جوڑی ہٹائیں';

  @override
  String get unpairDialogMessage =>
      'یہ ڈیوائس کو جوڑی سے ہٹا دے گا تاکہ اسے دوسرے فون سے جڑا جا سکے۔ آپ کو ترتیبات > Bluetooth پر جانا ہوگا اور عمل کو مکمل کرنے کے لیے ڈیوائس بھول جانا ہوگا۔';

  @override
  String get deviceLastKnownLocation => 'آخری معلوم مقام';

  @override
  String get deviceApproximateLocation => 'تقریبی آخری مقام';

  @override
  String deviceLastSeenWhen(String when) {
    return 'آخری بار $when دیکھا گیا';
  }

  @override
  String get deviceLastSeenJustNow => 'آخری بار ابھی دیکھا گیا';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'مقام $when محفوظ کر لیا گیا، منقطع ہونے سے پہلے';
  }

  @override
  String get openInMaps => 'Maps میں کھولیں';

  @override
  String get deviceSaveLastLocation => 'آخری مقام محفوظ کریں';

  @override
  String get deviceSaveLastLocationDesc =>
      'یہ دیکھنے کے لیے کہ اگلی بار آپ کی ڈیوائس کہاں منقطع ہوگی، مقام تک رسائی کی اجازت دیں۔';

  @override
  String get deviceNotConnected => 'ڈیوائس متصل نہیں';

  @override
  String get connectDeviceMessage =>
      'اپنے Omi ڈیوائس کو جڑیں\nڈیوائس کی ترتیبات اور حسب ضرورت تک رسائی حاصل کرنے کے لیے';

  @override
  String get deviceInfoSection => 'ڈیوائس کی معلومات';

  @override
  String get customizationSection => 'حسب ضرورت';

  @override
  String get hardwareSection => 'ہارڈ ویئر';

  @override
  String get v2Undetected => 'آف لائن سنک دستیاب نہیں ہے';

  @override
  String get v2UndetectedMessage =>
      'آف لائن سنک کے لیے SD کارڈ اسٹوریج والے منسلک Omi ڈیوائس کی ضرورت ہے۔ آپ کا موجودہ ڈیوائس اسے سپورٹ نہیں کرتا۔';

  @override
  String get endConversation => 'بات چیت ختم کریں';

  @override
  String get pauseResume => 'موقوف/دوبارہ شروع کریں';

  @override
  String get starConversation => 'بات چیت کو اسٹار کریں';

  @override
  String get doubleTapAction => 'دوگنا تھپتھپانے کا عمل';

  @override
  String get endAndProcess => 'بات چیت ختم اور پروسیس کریں';

  @override
  String get pauseResumeRecording => 'ریکارڈنگ موقوف/دوبارہ شروع کریں';

  @override
  String get starOngoing => 'جاری بات چیت کو اسٹار کریں';

  @override
  String get off => 'بند';

  @override
  String get max => 'زیادہ سے زیادہ';

  @override
  String get mute => 'خاموشی کریں';

  @override
  String get quiet => 'خاموش';

  @override
  String get normal => 'عام';

  @override
  String get high => 'اونچا';

  @override
  String get micGainDescMuted => 'مائک خاموش ہے';

  @override
  String get micGainDescLow => 'بہت خاموش - اونچے ماحول کے لیے';

  @override
  String get micGainDescModerate => 'خاموش - اعتدال پسند شور کے لیے';

  @override
  String get micGainDescNeutral => 'غیر جانبدار - متوازن ریکارڈنگ';

  @override
  String get micGainDescSlightlyBoosted => 'تھوڑا بہتر - معمولی استعمال';

  @override
  String get micGainDescBoosted => 'بہتر - خاموش ماحول کے لیے';

  @override
  String get micGainDescHigh => 'اونچا - دور یا نرم آوازوں کے لیے';

  @override
  String get micGainDescVeryHigh => 'بہت اونچا - بہت خاموش ذرائع کے لیے';

  @override
  String get micGainDescMax => 'زیادہ سے زیادہ - احتیاط کے ساتھ استعمال کریں';

  @override
  String get developerSettingsTitle => 'ڈیولپر ترتیبات';

  @override
  String get saving => 'محفوظ ہو رہا ہے…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'تحریری شکل میں تبدیلی';

  @override
  String get conversationTimeout => 'بات چیت کا وقت ختم ہونا';

  @override
  String get conversationTimeoutConfig => 'کسی بات چیت کو ختم کرنے سے پہلے Omi خاموشی میں کتنا انتظار کرتا ہے';

  @override
  String get importData => 'ڈیٹا درآمد کریں';

  @override
  String get debugDiagnostics => 'ڈیبگ اور تشخیص';

  @override
  String get endpointUrl => 'اختتام نقطہ URL';

  @override
  String get noApiKeys => 'ابھی کوئی API کلیدیں نہیں';

  @override
  String get createKeyToStart => 'شروع کرنے کے لیے کلید بنائیں';

  @override
  String get createKey => 'کلید بنائیں';

  @override
  String get docs => 'دستاویزات';

  @override
  String get yourOmiInsights => 'آپ کے Omi اندرونی خیالات';

  @override
  String get today => 'آج';

  @override
  String get thisMonth => 'اس ماہ';

  @override
  String get thisYear => 'اس سال';

  @override
  String get allTime => 'ہر وقت';

  @override
  String get noActivityYet => 'ابھی کوئی سرگرمی نہیں';

  @override
  String get startConversationToSeeInsights =>
      'Omi کے ساتھ بات چیت شروع کریں\nاپنے استعمال کے اندرونی خیالات یہاں دیکھنے کے لیے۔';

  @override
  String get listening => 'سن رہا ہے';

  @override
  String get listeningSubtitle => 'کل وقت Omi نے فعال طور پر سنا۔';

  @override
  String get understanding => 'سمجھنا';

  @override
  String get providing => 'فراہم کرنا';

  @override
  String get providingSubtitle => 'کام اور نوٹس، خود بخود محفوظ کیے گئے۔';

  @override
  String get remembering => 'یاد رکھنا';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'منصوبہ منیج کریں';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'آپ کا منصوبہ $date پر منسوخ ہو جائے گا۔';
  }

  @override
  String get basicPlan => 'مفت منصوبہ';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used کے $limit منٹ استعمال کیے گئے';
  }

  @override
  String get upgrade => 'اپ گریڈ کریں';

  @override
  String get upgradeToUnlimited => 'Omi Pro میں اپ گریڈ کریں';

  @override
  String basicPlanDesc(int limit) {
    return 'آپ کے منصوبے میں $limit مفت منٹ فی ماہ شامل ہیں۔ غیر محدود جانے کے لیے اپ گریڈ کریں۔';
  }

  @override
  String get shareStatsMessage => 'اپنے Omi کے اعدادوشمار شیئر کر رہے ہیں! (omi.me - آپ کا ہمیشہ چالو AI معاون)';

  @override
  String get sharePeriodToday => 'آج، Omi نے:';

  @override
  String get sharePeriodMonth => 'اس ماہ، Omi نے:';

  @override
  String get sharePeriodYear => 'اس سال، Omi نے:';

  @override
  String get sharePeriodAllTime => 'ابھی تک، Omi نے:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 $minutes منٹ سنے';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 $words الفاظ سمجھے';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ $count اندرونی خیالات فراہم کیے';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 $count یادیں یادوں میں رکھیں';
  }

  @override
  String get debugLogs => 'ڈیبگ لاگز';

  @override
  String get debugLogsAutoDelete => '3 دن کے بعد خود بخود حذف ہو جاتے ہیں۔';

  @override
  String get noLogFilesFound => 'کوئی لاگ فائلیں نہیں ملیں۔';

  @override
  String get omiDebugLog => 'Omi ڈیبگ لاگ';

  @override
  String get logShared => 'لاگ شیئر کیا گیا';

  @override
  String get selectLogFile => 'لاگ فائل منتخب کریں';

  @override
  String get shareLogs => 'لاگز شیئر کریں';

  @override
  String get debugLogCleared => 'ڈیبگ لاگ صاف ہو گیا';

  @override
  String get exportStarted => 'برآمد شروع ہو گیا۔ یہ کچھ سیکنڈ لگ سکتے ہیں…';

  @override
  String get exportAllData => 'تمام ڈیٹا برآمد کریں';

  @override
  String get exportDataDesc => 'بات چیتوں کو JSON فائل میں برآمد کریں';

  @override
  String get exportedConversations => 'Omi سے برآمد شدہ بات چیتیں';

  @override
  String get exportShared => 'برآمد شیئر کیا گیا';

  @override
  String get deleteKnowledgeGraphTitle => 'علم کے گراف کو حذف کریں؟';

  @override
  String get knowledgeGraphDeleted => 'علم کا گراف حذف ہو گیا';

  @override
  String deleteGraphFailed(String error) {
    return 'گراف حذف کرنے میں ناکام: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'علم کے گراف کو حذف کریں';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP سرور';

  @override
  String get mcpServerDesc => 'AI معاونین کو اپنے ڈیٹا سے جوڑیں';

  @override
  String get serverUrl => 'سرور URL';

  @override
  String get urlCopied => 'URL کاپی ہو گیا';

  @override
  String get apiKeyAuth => 'API کلید کی تصدیق';

  @override
  String get header => 'ہیڈر';

  @override
  String get authorizationBearer => 'اختیار: بیئر <کلید>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'کلائنٹ ID';

  @override
  String get clientSecret => 'کلائنٹ خفیہ';

  @override
  String get useMcpApiKey => 'اپنی MCP API کلید استعمال کریں';

  @override
  String get webhooks => 'ویب ہکس';

  @override
  String get conversationEvents => 'بات چیت کے واقعات';

  @override
  String get newConversationCreated => 'نئی بات چیت بنائی گئی';

  @override
  String get realtimeTranscript => 'حقیقی وقتی ٹرانسکرپٹ';

  @override
  String get transcriptReceived => 'ٹرانسکرپٹ موصول ہوا';

  @override
  String get audioBytes => 'آڈیو بائٹس';

  @override
  String get audioDataReceived => 'آڈیو ڈیٹا موصول ہوا';

  @override
  String get intervalSeconds => 'وقفہ (سیکنڈ)';

  @override
  String get daySummary => 'روزانہ خلاصہ';

  @override
  String get summaryGenerated => 'خلاصہ تیار کیا گیا';

  @override
  String get claudeDesktop => 'Claude ڈیسک ٹاپ';

  @override
  String get copyConfig => 'ترتیب کاپی کریں';

  @override
  String get configCopied => 'ترتیب کلپ بورڈ پر کاپی ہو گئی';

  @override
  String get listeningMins => 'سن رہا ہے (منٹ)';

  @override
  String get understandingWords => 'سمجھنا (الفاظ)';

  @override
  String get insights => 'اندرونی خیالات';

  @override
  String get memories => 'یادیں';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return 'اس ماہ $used کے $limit منٹ استعمال کیے گئے';
  }

  @override
  String get visibility => 'نمائش';

  @override
  String get visibilitySubtitle => 'کنٹرول کریں کہ کون سی بات چیتیں آپ کی فہرست میں نظر آتی ہیں';

  @override
  String get showShortConversations => 'مختصر بات چیتیں دکھائیں';

  @override
  String get showShortConversationsDesc => 'حد سے کم بات چیتیں دکھائیں';

  @override
  String get showDiscardedConversations => 'فلٹر شدہ بات چیتیں دکھائیں';

  @override
  String get showDiscardedConversationsDesc => 'ہوم پر فلٹر شدہ اور پس منظر شور والی بات چیتیں شامل کریں';

  @override
  String get shortConversationThreshold => 'مختصر بات چیت کی حد';

  @override
  String get shortConversationThresholdSubtitle => 'اس سے کم بات چیتیں پوشیدہ ہوں گی جب تک اوپر فعال نہ ہو';

  @override
  String get durationThreshold => 'مدت کی حد';

  @override
  String get durationThresholdDesc => 'اس سے کم بات چیتیں چھپائیں';

  @override
  String minLabel(int count) {
    return '$count منٹ';
  }

  @override
  String get customVocabularyTitle => 'حسب ضرورت الفاظ';

  @override
  String get addWords => 'الفاظ شامل کریں';

  @override
  String get addWordsDesc => 'نام، شرائط، یا غیر معمولی الفاظ';

  @override
  String get vocabularyHint => 'Omi، کالی، OpenAI';

  @override
  String get connect => 'جڑیں';

  @override
  String get comingSoon => 'جلد آنے والا';

  @override
  String get integrationsFooter => 'اپنی ایپلیکیشنز کو جوڑیں تاکہ بات چیت میں ڈیٹا اور میٹرکس دیکھیں۔';

  @override
  String get completeAuthInBrowser => 'براہ کرم اپنے براؤزر میں تصدیق مکمل کریں۔ مکمل ہونے کے بعد، ایپ پر واپس جائیں۔';

  @override
  String failedToStartAuth(String appName) {
    return '$appName تصدیق شروع نہیں ہو سکی';
  }

  @override
  String disconnectAppTitle(String appName) {
    return '$appName سے منقطع کریں؟';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'آپ کسی بھی وقت $appName کو دوبارہ جوڑ سکتے ہیں۔';
  }

  @override
  String disconnectedFrom(String appName) {
    return '$appName سے منقطع ہو گیا';
  }

  @override
  String get failedToDisconnect => 'منقطع کرنے میں ناکام';

  @override
  String connectTo(String appName) {
    return '$appName سے جڑیں';
  }

  @override
  String authAccessMessage(String appName) {
    return 'آپ کو Omi کو اپنے $appName ڈیٹا تک رسائی حاصل کرنے کی اجازت دینی ہوگی۔ یہ تصدیق کے لیے آپ کے براؤزر کو کھولے گا۔';
  }

  @override
  String get continueAction => 'جاری رکھیں';

  @override
  String get languageTitle => 'زبان';

  @override
  String get primaryLanguage => 'بنیادی زبان';

  @override
  String get automaticTranslation => 'خودکار ترجمہ';

  @override
  String get detectLanguages => '10+ زبانوں کو شناخت کریں';

  @override
  String get authorizeSavingRecordings => 'ریکارڈنگز محفوظ کرنے کی اجازت دیں';

  @override
  String get thanksForAuthorizing => 'اجازت دینے کے لیے شکریہ!';

  @override
  String get needYourPermission => 'ہمیں آپ کی اجازت کی ضرورت ہے';

  @override
  String get alreadyGavePermission =>
      'آپ نے پہلے سے ہمیں اپنی ریکارڈنگز محفوظ کرنے کی اجازت دی ہے۔ یہاں یاد دہانی ہے کہ ہمیں یہ کیوں چاہیے:';

  @override
  String get wouldLikePermission => 'ہم آپ کی آواز کی ریکارڈنگز محفوظ کرنے کی اجازت چاہتے ہیں۔ یہاں وجہ ہے:';

  @override
  String get improveSpeechProfile => 'اپنی تقریری پروفائل بہتر بنائیں';

  @override
  String get improveSpeechProfileDesc =>
      'ہم ریکارڈنگز استعمال کرتے ہوئے اپنی ذاتی تقریری پروفائل کو مزید تربیت اور بہتری دیتے ہیں۔';

  @override
  String get trainFamilyProfiles => 'دوستوں اور خاندان کے لیے پروفائلز تربیت دیں';

  @override
  String get trainFamilyProfilesDesc =>
      'آپ کی ریکارڈنگز ہمیں اپنے دوستوں اور خاندان کو سمجھنے اور پروفائلز بنانے میں مدد کرتے ہیں۔';

  @override
  String get enhanceTranscriptAccuracy => 'ٹرانسکرپٹ کی درستگی میں اضافہ کریں';

  @override
  String get legalNotice =>
      'قانونی نوٹس: آڈیو ڈیٹا ریکارڈ اور محفوظ کرنے کی قانونی حیثیت آپ کے مقام اور اس خصوصیت کو کس طریقے سے استعمال کرتے ہیں اس پر منحصر ہو سکتی ہے۔ یہ آپ کی ذمہ داری ہے کہ مقامی قوانین اور ضوابط کی تعریف کو یقینی بنائیں۔';

  @override
  String get alreadyAuthorized => 'پہلے سے اجازت دی گئی';

  @override
  String get authorize => 'اجازت دیں';

  @override
  String get revokeAuthorization => 'اجازت منسوخ کریں';

  @override
  String get authorizationSuccessful => 'اجازت کامیاب رہی!';

  @override
  String get failedToAuthorize => 'اختیار دینا ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get authorizationRevoked => 'اختیار منسوخ کر دیا گیا۔';

  @override
  String get recordingsDeleted => 'ریکارڈنگز حذف کر دی گئی ہیں۔';

  @override
  String get failedToRevoke => 'اختیار منسوخ کرنا ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get permissionRevokedTitle => 'اختیار منسوخ کر دیا گیا';

  @override
  String get permissionRevokedMessage => 'کیا آپ چاہتے ہیں کہ ہم آپ کی تمام موجودہ ریکارڈنگز بھی ہٹا دیں؟';

  @override
  String get yes => 'جی ہاں';

  @override
  String get editName => 'نام میں ترمیم کریں';

  @override
  String get howShouldOmiCallYou => 'Omi آپ کو کیا کہہ کر پکارے؟';

  @override
  String get enterYourName => 'اپنا نام درج کریں';

  @override
  String get nameCannotBeEmpty => 'نام خالی نہیں ہو سکتا';

  @override
  String get nameUpdatedSuccessfully => 'نام کامیابی سے اپ ڈیٹ ہو گیا!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'منتخب کیلنڈرز پڑھیں۔ نئے ایونٹس $calendar استعمال کریں گے۔';
  }

  @override
  String get calendarSettings => 'کیلنڈر کی ترتیبات';

  @override
  String get calendarProviders => 'کیلنڈر فراہم کنندگان';

  @override
  String get macOsCalendar => 'macOS کیلنڈر';

  @override
  String get connectMacOsCalendar => 'اپنے مقامی macOS کیلنڈر سے جڑیں';

  @override
  String get googleCalendar => 'Google کیلنڈر';

  @override
  String get syncGoogleAccount => 'اپنے Google اکاؤنٹ کے ساتھ ہم آہنگ کریں';

  @override
  String get showMeetingsMenuBar => 'مینو بار میں آنے والی میٹنگز دکھائیں';

  @override
  String get showMeetingsMenuBarDesc => 'macOS مینو بار میں اپنی اگلی میٹنگ اور اس کے شروع ہونے تک کا وقت دکھائیں';

  @override
  String get showEventsNoParticipants => 'بغیر شرکاء کے ایونٹس دکھائیں';

  @override
  String get showEventsNoParticipantsDesc =>
      'جب فعال ہو تو Coming Up شرکاء کے بغیر یا ویڈیو لنک کے بغیر ایونٹس دکھاتا ہے۔';

  @override
  String get yourMeetings => 'آپ کی میٹنگز';

  @override
  String get refresh => 'تازہ کریں';

  @override
  String get noUpcomingMeetings => 'کوئی آنے والی میٹنگز نہیں';

  @override
  String get checkingNextDays => 'اگلے 30 دن چیک کیے جا رہے ہیں';

  @override
  String get tomorrow => 'کل';

  @override
  String get googleCalendarComingSoon => 'Google کیلنڈر انضمام جلد آ رہا ہے!';

  @override
  String connectedAsUser(String userId) {
    return 'صارف کے طور پر جڑا ہوا ہے: $userId';
  }

  @override
  String get defaultWorkspace => 'ڈیفالٹ ورک اسپیس';

  @override
  String get tasksCreatedInWorkspace => 'کام اس ورک اسپیس میں بنائے جائیں گے';

  @override
  String get defaultProjectOptional => 'ڈیفالٹ منصوبہ (اختیاری)';

  @override
  String get leaveUnselectedTasks => 'کام کو بغیر منصوبے کے بنانے کے لیے منتخب نہ کریں';

  @override
  String get noProjectsInWorkspace => 'اس ورک اسپیس میں کوئی منصوبے نہیں ملے';

  @override
  String get conversationTimeoutDesc => 'خاموشی میں کتنی دیر انتظار کریں اس سے پہلے خودکار طور پر بات چیت ختم کریں:';

  @override
  String get timeout2Minutes => '2 منٹ';

  @override
  String get timeout2MinutesDesc => '2 منٹ کی خاموشی کے بعد بات چیت ختم کریں';

  @override
  String get timeout5Minutes => '5 منٹ';

  @override
  String get timeout5MinutesDesc => '5 منٹ کی خاموشی کے بعد بات چیت ختم کریں';

  @override
  String get timeout10Minutes => '10 منٹ';

  @override
  String get timeout10MinutesDesc => '10 منٹ کی خاموشی کے بعد بات چیت ختم کریں';

  @override
  String get timeout30Minutes => '30 منٹ';

  @override
  String get timeout30MinutesDesc => '30 منٹ کی خاموشی کے بعد بات چیت ختم کریں';

  @override
  String get timeout4Hours => '4 گھنٹے';

  @override
  String get timeout4HoursDesc => '4 گھنٹے کی خاموشی کے بعد بات چیت ختم کریں';

  @override
  String get conversationEndAfterHours => 'بات چیت اب 4 گھنٹے کی خاموشی کے بعد ختم ہوگی';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'بات چیت اب $minutes منٹ کی خاموشی کے بعد ختم ہوگی';
  }

  @override
  String get tellUsPrimaryLanguage => 'ہمیں اپنی بنیادی زبان بتائیں';

  @override
  String get languageForTranscription => 'Omi اس زبان کو ٹرانسکرپشن، خلاصوں اور یادوں کے لیے استعمال کرتا ہے۔';

  @override
  String get singleLanguageModeInfo => 'سنگل لینگویج موڈ فعال ہے۔ اعلیٰ درستگی کے لیے ترجمہ غیر فعال ہے۔';

  @override
  String get searchLanguageHint => 'نام یا کوڈ کے لحاظ سے زبان تلاش کریں';

  @override
  String get noLanguagesFound => 'کوئی زبان نہیں ملی';

  @override
  String get skip => 'چھوڑ دیں';

  @override
  String languageSetTo(String language) {
    return 'زبان $language پر مقرر کی گئی';
  }

  @override
  String get failedToSetLanguage => 'زبان مقرر کرنا ناکام';

  @override
  String appSettings(String appName) {
    return '$appName ترتیبات';
  }

  @override
  String disconnectFromApp(String appName) {
    return '$appName سے منقطع کریں؟';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'یہ آپ کی $appName تصدیق کو ہٹا دے گا۔ اسے دوبارہ استعمال کرنے کے لیے آپ کو دوبارہ جڑنا ہوگا۔';
  }

  @override
  String connectedToApp(String appName) {
    return '$appName سے جڑا ہوا';
  }

  @override
  String get account => 'اکاؤنٹ';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'آپ کے کام آپ کے $appName اکاؤنٹ میں ہم آہنگ ہوں گے';
  }

  @override
  String get defaultSpace => 'ڈیفالٹ اسپیس';

  @override
  String get selectSpaceInWorkspace => 'اپنے ورک اسپیس میں ایک اسپیس منتخب کریں';

  @override
  String get noSpacesInWorkspace => 'اس ورک اسپیس میں کوئی اسپیسز نہیں ملے';

  @override
  String get defaultList => 'ڈیفالٹ فہرست';

  @override
  String get tasksAddedToList => 'کام اس فہرست میں شامل کیے جائیں گے';

  @override
  String get noListsInSpace => 'اس اسپیس میں کوئی فہرستیں نہیں ملیں';

  @override
  String failedToLoadRepos(String error) {
    return 'ذخائر لوڈ کرنا ناکام: $error';
  }

  @override
  String get defaultRepoSaved => 'ڈیفالٹ ذخیرہ محفوظ ہو گیا';

  @override
  String get failedToSaveDefaultRepo => 'ڈیفالٹ ذخیرہ محفوظ کرنا ناکام';

  @override
  String get defaultRepository => 'ڈیفالٹ ذخیرہ';

  @override
  String get selectDefaultRepoDesc =>
      'مسائل بنانے کے لیے ایک ڈیفالٹ ذخیرہ منتخب کریں۔ آپ مسائل بناتے وقت ایک مختلف ذخیرہ بھی متعین کر سکتے ہیں۔';

  @override
  String get noReposFound => 'کوئی ذخائر نہیں ملے';

  @override
  String get private => 'نجی';

  @override
  String updatedDate(String date) {
    return '$date کو اپ ڈیٹ کیا';
  }

  @override
  String get yesterday => 'کل';

  @override
  String daysAgo(int count) {
    return '$count دن پہلے';
  }

  @override
  String get oneWeekAgo => '1 ہفتہ پہلے';

  @override
  String weeksAgo(int count) {
    return '$count ہفتے پہلے';
  }

  @override
  String get oneMonthAgo => '1 ماہ پہلے';

  @override
  String monthsAgo(int count) {
    return '$count مہینے پہلے';
  }

  @override
  String get issuesCreatedInRepo => 'مسائل آپ کے ڈیفالٹ ذخیرے میں بنائے جائیں گے';

  @override
  String get taskIntegrations => 'کام انضمام';

  @override
  String get configureSettings => 'ترتیبات ترتیب دیں';

  @override
  String get completeAuthBrowser => 'براہ کرم اپنے براؤزر میں تصدیق مکمل کریں۔ ہو جانے کے بعد ایپ پر واپس آئیں۔';

  @override
  String failedToStartAppAuth(String appName) {
    return '$appName تصدیق شروع کرنا ناکام';
  }

  @override
  String connectToAppTitle(String appName) {
    return '$appName سے جڑیں';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'آپ کو Omi کو اپنے $appName اکاؤنٹ میں کام بنانے کا اختیار دینا ہوگا۔ یہ تصدیق کے لیے آپ کے براؤزر کو کھولے گا۔';
  }

  @override
  String get continueButton => 'جاری رکھیں';

  @override
  String appIntegration(String appName) {
    return '$appName انضمام';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName ابھی تک تعاون یافتہ نہیں ہے۔';
  }

  @override
  String get gotIt => 'سمجھ گئے';

  @override
  String get tasksExportedOneApp => 'کام ایک وقت میں ایک ایپ میں برآمد کیے جا سکتے ہیں۔';

  @override
  String get completeYourUpgrade => 'اپنی ترقی مکمل کریں';

  @override
  String get importConfiguration => 'ترتیب درآمد کریں';

  @override
  String get exportConfiguration => 'ترتیب برآمد کریں';

  @override
  String get bringYourOwn => 'اپنا لے کر آئیں';

  @override
  String get payYourSttProvider => 'Omi میں مفت۔ آپ براہ راست اپنے ٹرانسکرپشن فراہم کنندہ کو ادائیگی کرتے ہیں۔';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'میزبان درکار ہے';

  @override
  String get validPortRequired => 'درست پورٹ درکار ہے';

  @override
  String get validWebsocketUrlRequired => 'درست WebSocket URL درکار ہے (wss://)';

  @override
  String get apiUrlRequired => 'API URL درکار ہے';

  @override
  String get apiKeyRequired => 'API کلید درکار ہے';

  @override
  String get invalidJsonConfig => 'غلط JSON ترتیب';

  @override
  String errorSaving(String error) {
    return 'محفوظ کرتے وقت خرابی: $error';
  }

  @override
  String get configCopiedToClipboard => 'ترتیب کلپ بورڈ میں نقل کی گئی';

  @override
  String get pasteJsonConfig => 'اپنی JSON ترتیب یہاں پیسٹ کریں:';

  @override
  String get addApiKeyAfterImport => 'درآمد کے بعد آپ کو اپنی API کلید شامل کرنی ہوگی';

  @override
  String get paste => 'پیسٹ کریں';

  @override
  String get import => 'درآمد کریں';

  @override
  String get invalidProviderInConfig => 'ترتیب میں غلط فراہم کنندہ';

  @override
  String importedConfig(String providerName) {
    return '$providerName ترتیب درآمد کی گئی';
  }

  @override
  String invalidJson(String error) {
    return 'غلط JSON: $error';
  }

  @override
  String get provider => 'فراہم کنندہ';

  @override
  String get live => 'براہ راست';

  @override
  String get onDevice => 'آلے پر';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'اپنا STT HTTP اختتام پوائنٹ درج کریں';

  @override
  String get websocketUrl => 'WebSocket URL';

  @override
  String get enterLiveSttWebsocket => 'اپنا براہ راست STT WebSocket اختتام پوائنٹ درج کریں';

  @override
  String get apiKey => 'API کلید';

  @override
  String get enterApiKey => 'اپنی API کلید درج کریں';

  @override
  String get storedLocallyNeverShared =>
      'API کلید اس فون پر محفوظ ہوتی ہے اور آپ کے ٹرانسکرپشن سروس فراہم کنندہ کو بھیجی جاتی ہے۔';

  @override
  String get host => 'میزبان';

  @override
  String get port => 'پورٹ';

  @override
  String get advanced => 'اعلیٰ';

  @override
  String get configuration => 'ترتیب';

  @override
  String get requestConfiguration => 'درخواست ترتیب';

  @override
  String get responseSchema => 'جواب سکیما';

  @override
  String get modified => 'ترمیم شدہ';

  @override
  String get resetRequestConfig => 'درخواست ترتیب کو ڈیفالٹ میں ری سیٹ کریں';

  @override
  String get logs => 'لاگز';

  @override
  String get logsCopied => 'لاگز نقل کیے گئے';

  @override
  String get noLogsYet =>
      'ابھی کوئی لاگز نہیں۔ اپنے ٹرانسکرپشن فراہم کنندہ کو بھیجی گئی درخواستیں دیکھنے کے لیے کچھ ریکارڈ کریں۔';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device ایسے فارمیٹ میں ریکارڈ کرتا ہے جسے یہ فراہم کنندہ نہیں پڑھ سکتا ($reason)، اس لیے اس کے بجائے Omi کی ٹرانسکرپشن استعمال ہو گی۔';
  }

  @override
  String get omiTranscription => 'Omi ٹرانسکرپشن';

  @override
  String get instantSpeakerLabels => 'فوری سپیکر لیبلز';

  @override
  String get languageTranslation => '100+ زبانوں میں ترجمہ';

  @override
  String get autoLanguageDetection => 'خودکار زبان کی شناخت';

  @override
  String get saveChanges => 'تبدیلیوں کو محفوظ کریں';

  @override
  String get resetToDefault => 'ڈیفالٹ میں ری سیٹ کریں';

  @override
  String get viewTemplate => 'ٹیمپلیٹ دیکھیں';

  @override
  String get trySomethingLike => 'کچھ اس طرح کریں…';

  @override
  String get tryIt => 'کوشش کریں';

  @override
  String get creatingPlan => 'منصوبہ بنایا جا رہا ہے';

  @override
  String get developingLogic => 'منطق تیار کی جا رہی ہے';

  @override
  String get designingApp => 'ایپ ڈیزائن کیا جا رہا ہے';

  @override
  String get generatingIconStep => 'آئیکن تیار کیا جا رہا ہے';

  @override
  String get finalTouches => 'حتمی نکات';

  @override
  String get processing => 'پروسیسنگ';

  @override
  String get features => 'خصوصیات';

  @override
  String get creatingYourApp => 'آپ کی ایپ بن رہی ہے…';

  @override
  String get generatingIcon => 'آئیکن تیار ہو رہا ہے…';

  @override
  String get whatShouldWeMake => 'ہمیں کیا بنانا چاہیے؟';

  @override
  String get appName => 'ایپ کا نام';

  @override
  String get description => 'تفصیل';

  @override
  String get publicLabel => 'عوامی';

  @override
  String get privateLabel => 'نجی';

  @override
  String get free => 'مفت';

  @override
  String get perMonth => '/ ماہ';

  @override
  String get tailoredConversationSummaries => 'حسب ضرورت بات چیت کے خلاصے';

  @override
  String get customChatbotPersonality => 'حسب ضرورت چیٹ بوٹ شخصیت';

  @override
  String get makePublic => 'عوامی بنائیں';

  @override
  String get anyoneCanDiscover => 'کوئی بھی آپ کی ایپ تلاش کر سکتا ہے';

  @override
  String get onlyYouCanUse => 'صرف آپ اس ایپ کو استعمال کر سکتے ہیں';

  @override
  String get paidApp => 'ادا شدہ ایپ';

  @override
  String get usersPayToUse => 'صارفین آپ کی ایپ استعمال کرنے کے لیے ادا کریں';

  @override
  String get freeForEveryone => 'سب کے لیے مفت';

  @override
  String get perMonthLabel => '/ ماہ';

  @override
  String get creating => 'بنایا جا رہا ہے…';

  @override
  String get createApp => 'ایپ بنائیں';

  @override
  String get searchingForDevices => 'آلے تلاش کیے جا رہے ہیں';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ڈیوائسز',
      one: 'ڈیوائس',
    );
    return '$count $_temp0 قریب موجود ہیں';
  }

  @override
  String get pairingSuccessful => 'آپ کنیکٹ ہو گئے ہیں!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Apple Watch سے جڑنے میں خرابی: $error';
  }

  @override
  String get dontShowAgain => 'دوبارہ نہ دکھائیں';

  @override
  String get iUnderstand => 'میں سمجھتا ہوں';

  @override
  String get enableBluetooth => 'Bluetooth فعال کریں';

  @override
  String get bluetoothNeeded =>
      'Omi کو اپنے قابل پہننے کے آلے سے جڑنے کے لیے Bluetooth کی ضرورت ہے۔ براہ کرم Bluetooth فعال کریں اور دوبارہ کوشش کریں۔';

  @override
  String get contactSupport => 'معاونت سے رابطہ کریں؟';

  @override
  String get connectLater => 'بعد میں جڑیں';

  @override
  String get grantPermissions => 'اختیارات دیں';

  @override
  String get backgroundActivity => 'پس منظر کی سرگرمی';

  @override
  String get backgroundActivityDesc =>
      'Omi آپ کی اسکرین بند ہونے یا دوسری ایپ استعمال کرتے وقت بھی ریکارڈنگ جاری رکھ سکتا ہے۔';

  @override
  String get locationAccess => 'مقام رسائی';

  @override
  String get locationAccessDesc => 'تاکہ Omi نوٹ کر سکے کہ آپ کی گفتگو کہاں ہوئی۔';

  @override
  String get notifications => 'اطلاعات';

  @override
  String get notificationsDesc =>
      'تاکہ Omi آپ کو گفتگو کے خلاصے، کام کی یاد دہانیاں اور آپ کی ایپس کے جوابات بھیج سکے۔';

  @override
  String get locationServiceDisabled => 'مقام کی خدمت غیر فعال ہے';

  @override
  String get locationServiceDisabledDesc => 'اس ڈیوائس پر لوکیشن سروسز بند ہیں۔ انہیں سیٹنگز میں آن کریں۔';

  @override
  String get backgroundLocationDenied => 'پس منظر مقام رسائی مسترد کی گئی';

  @override
  String get backgroundLocationDeniedDesc =>
      'براہ کرم آلے کی ترتیبات میں جائیں اور مقام کی اجازت کو \"ہمیشہ اجازت دیں\" میں سیٹ کریں';

  @override
  String get lovingOmi => 'Omi سے محبت ہے؟';

  @override
  String get maybeLater => 'شاید بعد میں';

  @override
  String get speechProfileIntro =>
      'Omi کو آپ کے مقاصد اور آپ کی آواز سے سیکھنے کی ضرورت ہے۔ آپ اسے بعد میں ترمیم کر سکیں گے۔';

  @override
  String get getStarted => 'شروع کریں';

  @override
  String get allDone => 'ہو گیا!';

  @override
  String get skipThisQuestion => 'اس سوال کو چھوڑ دیں';

  @override
  String get skipForNow => 'ابھی کے لیے چھوڑ دیں';

  @override
  String get connectionError => 'کنکشن خرابی';

  @override
  String get connectionErrorDesc => 'سرور سے جڑنا ناکام۔ براہ کرم اپنی انٹرنیٹ کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get invalidRecordingMultipleSpeakers => 'غلط ریکارڈنگ شدہ';

  @override
  String get multipleSpeakersDesc =>
      'ایسا لگتا ہے کہ ریکارڈنگ میں متعدد سپیکر ہیں۔ براہ کرم یقینی بنائیں کہ آپ خاموش جگہ میں ہیں اور دوبارہ کوشش کریں۔';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'کافی تقریر شدہ نہیں ہے۔ براہ کرم زیادہ بول کر دوبارہ کوشش کریں۔';

  @override
  String get invalidRecordingDesc => 'براہ کرم یقینی بنائیں کہ آپ کم از کم 5 سیکنڈ اور 90 سے زیادہ نہیں بول رہے ہیں۔';

  @override
  String get areYouThere => 'آپ ہیں؟';

  @override
  String get noSpeechDesc =>
      'ہم کوئی تقریر معلوم نہیں کر سکے۔ براہ کرم کم از کم 10 سیکنڈ اور 3 منٹ سے کم نہ بول کر یقینی بنائیں۔';

  @override
  String get connectionLost => 'کنکشن ٹوٹ گیا';

  @override
  String get connectionLostDesc => 'کنکشن میں خلل پڑا۔ براہ کرم اپنی انٹرنیٹ کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get tryAgain => 'دوبارہ کوشش کریں';

  @override
  String get connectOmiOmiGlass => 'Omi / OmiGlass سے جڑیں';

  @override
  String get continueWithoutDevice => 'آلے کے بغیر جاری رکھیں';

  @override
  String get permissionsRequired => 'اختیارات درکار ہیں';

  @override
  String get permissionsRequiredDesc =>
      'اس ایپ کو صحیح طریقے سے کام کرنے کے لیے Bluetooth اور Location کی اختیارات کی ضرورت ہے۔ براہ کرم انہیں ترتیبات میں فعال کریں۔';

  @override
  String get openSettings => 'ترتیبات کھولیں';

  @override
  String get whatsYourName => 'آپ کا نام کیا ہے؟';

  @override
  String get speakTranscribeSummarize => 'آپ بولیں۔ Omi نوٹس لے گا۔';

  @override
  String get signInWithApple => 'Apple کے ساتھ سائن ان کریں';

  @override
  String get signInWithGoogle => 'Google کے ساتھ سائن ان کریں';

  @override
  String get byContinuingAgree => 'جاری رکھ کر، آپ ہمارے سے متفق ہیں ';

  @override
  String get termsOfUse => 'استعمال کی شرائط';

  @override
  String get omiYourAiCompanion => 'Omi – آپ کا AI ساتھی';

  @override
  String get captureEveryMoment => 'Omi آپ کی بات چیتیں ریکارڈ کرتا ہے اور آپ کے لیے\nخلاصہ اور کرنے کے کام لکھتا ہے۔';

  @override
  String get appleWatchSetup => 'Apple Watch سیٹ اپ';

  @override
  String get permissionRequestedExclaim => 'واپس اپنی Apple Watch پر جائیں';

  @override
  String get microphonePermission => 'Omi کو آپ کی آواز سننے دیں';

  @override
  String get permissionGrantedNow => 'اپنی Apple Watch پر Omi کھولیں، پھر یہاں جاری رکھیں پر ٹیپ کریں۔';

  @override
  String get needMicrophonePermission =>
      'Omi کو بات چیت ریکارڈ کرنے کے لیے مائیکروفون کی اجازت درکار ہے۔ جاری رکھیں پر ٹیپ کریں، پھر اپنے iPhone پر اجازت دینی ہے یا نہیں، اس کا انتخاب کریں۔ اگر Omi آپ کی واچ پر بند ہو جائے تو اسے دوبارہ کھولیں۔';

  @override
  String get grantPermissionButton => 'جاری رکھیں';

  @override
  String get needHelp => 'مدد کی ضرورت ہے؟';

  @override
  String get troubleshootingSteps =>
      'اپنی واچ پر Omi انسٹال کر کے کھولیں۔ اگر آپ ریکارڈ کرنا چاہتے ہیں تو مائیکروفون کی اجازت دیں۔ اگر ایپ بند ہو جائے تو اسے دوبارہ کھولیں۔ پھر اپنے iPhone پر جاری رکھیں پر ٹیپ کریں۔';

  @override
  String get recordingStartedSuccessfully => 'ریکارڈنگ کامیابی سے شروع ہو گئی!';

  @override
  String get permissionNotGrantedYet =>
      'Omi کو ابھی بھی مائیکروفون کی اجازت درکار ہے۔ اپنی ترتیبات چیک کریں، پھر اپنی واچ پر Omi دوبارہ کھولیں۔';

  @override
  String get errorRequestingPermission => 'مائیکروفون کی اجازت کی درخواست نہیں کر سکے۔ دوبارہ کوشش کریں۔';

  @override
  String get errorStartingRecording => 'ہم آپ کے Apple Watch کا کنکشن چیک نہیں کر سکے۔ دوبارہ کوشش کریں۔';

  @override
  String get selectPrimaryLanguage => 'اپنی بنیادی زبان منتخب کریں';

  @override
  String get languageBenefits => 'Omi آپ کی کہی ہوئی بات لکھے گا اور خلاصے اور یادیں اسی زبان میں بنائے گا۔';

  @override
  String get whatsYourPrimaryLanguage => 'آپ کی بنیادی زبان کیا ہے؟';

  @override
  String get selectYourLanguage => 'اپنی زبان منتخب کریں';

  @override
  String get actionItemsTitle => 'کام';

  @override
  String get actionItemsDescription =>
      'ترمیم کرنے کے لیے ٹیپ کریں • منتخب کرنے کے لیے لمبی دبائیں • اقدامات کے لیے سوائپ کریں';

  @override
  String get tabToDo => 'کریں';

  @override
  String get tabDone => 'مکمل';

  @override
  String get tabOld => 'پرانا';

  @override
  String get emptyTodoMessage => '🎉 سب ختم!\nکوئی زیر التوا کام نہیں';

  @override
  String get emptyDoneMessage => 'ابھی کوئی مکمل شدہ چیز نہیں';

  @override
  String get emptyOldMessage => '✅ کوئی پرانا کام نہیں';

  @override
  String get noItems => 'کوئی چیزیں نہیں';

  @override
  String get actionItemMarkedIncomplete => 'کام نامکمل کے طور پر نشان زد کیا گیا';

  @override
  String get actionItemCompleted => 'کام مکمل ہو گیا';

  @override
  String get deleteActionItemTitle => 'کام حذف کریں';

  @override
  String get deleteActionItemMessage => 'یہ کام حذف کریں؟';

  @override
  String get deleteSelectedItemsTitle => 'منتخب شدہ چیزیں حذف کریں';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return '$count منتخب کام$s حذف کریں؟';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'کام \"$description\" حذف ہو گیا';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count کام$s حذف ہو گئے';
  }

  @override
  String get failedToDeleteItem => 'کام حذف کرنا ناکام';

  @override
  String get failedToDeleteItems => 'چیزیں حذف کرنا ناکام';

  @override
  String get failedToDeleteSomeItems => 'کچھ چیزیں حذف کرنا ناکام';

  @override
  String get welcomeActionItemsTitle => 'کام کے لیے تیار ہیں';

  @override
  String get welcomeActionItemsDescription =>
      'آپ کا AI خودکار طور پر آپ کی بات چیت سے کام نکالے گا۔ وہ بنائے جانے پر یہاں ظاہر ہوں گے۔';

  @override
  String get autoExtractionFeature => 'بات چیت سے خودکار طور پر نکالا گیا';

  @override
  String get editSwipeFeature => 'ترمیم کے لیے ٹیپ کریں، مکمل یا حذف کرنے کے لیے سوائپ کریں';

  @override
  String itemsSelected(int count) {
    return '$count منتخب';
  }

  @override
  String get selectAll => 'تمام منتخب کریں';

  @override
  String get deleteSelected => 'منتخب شدہ حذف کریں';

  @override
  String get searchMemories => 'یادوں میں تلاش کریں';

  @override
  String get memoryDeleted => 'یاد حذف ہو گئی۔';

  @override
  String get memoryHistoryPartial =>
      'یادوں کی تاریخ کا کچھ حصہ دستیاب نہیں ہے۔ اب تک موصول ہونے والی تاریخ دکھائی جا رہی ہے۔';

  @override
  String get memoryHistory => 'تاریخ';

  @override
  String get recordingWithYourPhone => 'آپ کے فون سے ریکارڈنگ ہو رہی ہے';

  @override
  String get wrapUp => 'ختم کریں';

  @override
  String get recordingDiscarded => 'ریکارڈنگ رد کر دی گئی';

  @override
  String get undo => 'واپس لیں';

  @override
  String get noMemoriesYet => 'ابھی کوئی یادیں نہیں';

  @override
  String get noAutoMemories => 'ابھی کوئی خودکار نکالی گئی یادیں نہیں';

  @override
  String get noManualMemories => 'ابھی کوئی دستی یادیں نہیں';

  @override
  String get noMemoriesInCategories => 'ان اقسام میں کوئی یادیں نہیں';

  @override
  String get noMemoriesFound => 'کوئی یادیں نہیں ملیں';

  @override
  String get addFirstMemory => 'اپنی پہلی یاد شامل کریں';

  @override
  String get clearMemoryTitle => 'Omi کی میموری صاف کریں';

  @override
  String get clearMemoryMessage => 'آپ کی تمام یادیں حذف ہو جائیں گی۔ یہ کالعدم نہیں ہو سکتا۔';

  @override
  String get clearMemoryButton => 'میموری صاف کریں';

  @override
  String get memoryClearedSuccess => 'آپ کے بارے میں Omi کی میموری صاف ہو گئی';

  @override
  String get noMemoriesToDelete => 'حذف کرنے کے لیے کوئی یادیں نہیں';

  @override
  String get createMemoryTooltip => 'نئی یاد بنائیں';

  @override
  String get createActionItemTooltip => 'نیا کام بنائیں';

  @override
  String get memoryManagement => 'یاد کی تدبیر';

  @override
  String get filterMemories => 'یادوں میں فلٹر کریں';

  @override
  String totalMemoriesCount(int count) {
    return 'آپ کے پاس $count کل یادیں ہیں';
  }

  @override
  String get publicMemories => 'عوامی یادیں';

  @override
  String get privateMemories => 'نجی یادیں';

  @override
  String get makeAllPrivate => 'تمام یادوں کو نجی بنائیں';

  @override
  String get makeAllPublic => 'تمام یادوں کو عوامی بنائیں';

  @override
  String get deleteAllMemories => 'تمام یادیں حذف کریں';

  @override
  String get allMemoriesPrivateResult => 'تمام یادیں اب نجی ہیں';

  @override
  String get allMemoriesPublicResult => 'تمام یادیں اب عوامی ہیں';

  @override
  String get newMemory => '✨ نئی یاد';

  @override
  String get editMemory => '✏️ یاد میں ترمیم کریں';

  @override
  String get pinAsBaseline => 'بنیاد کے طور پر پن کریں';

  @override
  String get unpinAsBaseline => 'بنیاد سے ان پن کریں';

  @override
  String get baselineMemory => 'بنیادی یادداشت';

  @override
  String get memoryContentHint => 'مجھے صبح کی میٹنگز پسند ہیں۔';

  @override
  String get failedToSaveMemory => 'محفوظ کرنا ناکام۔ براہ کرم اپنی کنکشن چیک کریں۔';

  @override
  String get saveMemory => 'یاد محفوظ کریں';

  @override
  String get retry => 'دوبارہ کوشش کریں';

  @override
  String get createActionItem => 'کام بنائیں';

  @override
  String get editActionItem => 'کام میں ترمیم کریں';

  @override
  String get actionItemDescriptionHint => 'کیا کرنے کی ضرورت ہے؟';

  @override
  String get actionItemDescriptionEmpty => 'کام کی تفصیل خالی نہیں ہو سکتی۔';

  @override
  String get actionItemUpdated => 'کام اپ ڈیٹ ہو گیا';

  @override
  String get failedToUpdateActionItem => 'کام اپ ڈیٹ کرنا ناکام';

  @override
  String get actionItemCreated => 'کام بنایا گیا';

  @override
  String get failedToCreateActionItem => 'کام بنانا ناکام';

  @override
  String get dueDate => 'مقررہ تاریخ';

  @override
  String get time => 'وقت';

  @override
  String get addDueDate => 'مقررہ تاریخ شامل کریں';

  @override
  String get pressDoneToSave => 'محفوظ کرنے کے لیے مکمل دبائیں';

  @override
  String get pressDoneToCreate => 'بنانے کے لیے مکمل دبائیں';

  @override
  String get filterAll => 'تمام';

  @override
  String get filterSystem => 'آپ کے بارے میں';

  @override
  String get filterInteresting => 'بصیرتیں';

  @override
  String get filterManual => 'دستی';

  @override
  String get completed => 'مکمل';

  @override
  String get markComplete => 'مکمل کے طور پر نشان زد کریں';

  @override
  String get actionItemDeleted => 'کام حذف ہو گیا';

  @override
  String get failedToDeleteActionItem => 'کام حذف کرنا ناکام';

  @override
  String get deleteActionItemConfirmTitle => 'کام حذف کریں';

  @override
  String get deleteActionItemConfirmMessage => 'یہ کام حذف کریں؟';

  @override
  String get appLanguage => 'ایپ کی زبان';

  @override
  String get appInterfaceSectionTitle => 'ایپ انٹرفیس';

  @override
  String get speechTranscriptionSectionTitle => 'تقریر اور ٹرانسکرپشن';

  @override
  String get languageSettingsHelperText =>
      'ایپ کی زبان مینوز اور بٹن بدلتی ہے۔ بنیادی زبان آپ کی ریکارڈنگز کی ٹرانسکرپشن کو متاثر کرتی ہے۔';

  @override
  String get translationNotice => 'ترجمے کا نوٹس';

  @override
  String get translationNoticeMessage =>
      'Omi آپ کی بات چیت کو اپنی بنیادی زبان میں ترجمہ کرتا ہے۔ Settings → Profiles میں کسی بھی وقت اپ ڈیٹ کریں۔';

  @override
  String get pleaseCheckInternetConnection => 'براہ کرم اپنی انٹرنیٹ کنکشن چیک کریں اور دوبارہ کوشش کریں';

  @override
  String get pleaseSelectReason => 'براہ کرم ایک وجہ منتخب کریں';

  @override
  String get tellUsMoreWhatWentWrong => 'ہمیں مزید بتائیں کہ کیا غلط ہوا…';

  @override
  String get selectText => 'متن منتخب کریں';

  @override
  String maximumGoalsAllowed(int count) {
    return 'زیادہ سے زیادہ $count مقاصد کی اجازت ہے';
  }

  @override
  String get conversationCannotBeMerged => 'یہ بات چیت ملائی نہیں جا سکتی (بند یا پہلے سے ملایا جا رہا ہے)';

  @override
  String get pleaseEnterFolderName => 'براہ کرم فوڈر کا نام درج کریں';

  @override
  String get failedToCreateFolder => 'فوڈر بنانا ناکام';

  @override
  String get failedToUpdateFolder => 'فوڈر اپ ڈیٹ کرنا ناکام';

  @override
  String get folderName => 'فوڈر کا نام';

  @override
  String get descriptionOptional => 'تفصیل (اختیاری)';

  @override
  String get failedToDeleteFolder => 'فولڈر کو حذف کرنے میں ناکام';

  @override
  String get editFolder => 'فولڈر میں ترمیم کریں';

  @override
  String get deleteFolder => 'فولڈر حذف کریں';

  @override
  String get transcriptCopiedToClipboard => 'ٹرانسکرپٹ کلپ بورڈ پر کاپی ہو گیا';

  @override
  String get summaryCopiedToClipboard => 'خلاصہ کلپ بورڈ پر کاپی ہو گیا';

  @override
  String get conversationUrlCouldNotBeShared => 'بات چیت کا URL شیئر نہیں کیا جا سکا۔';

  @override
  String get urlCopiedToClipboard => 'URL کلپ بورڈ پر کاپی ہو گیا';

  @override
  String get exportTranscript => 'ٹرانسکرپٹ برائے';

  @override
  String get exportSummary => 'خلاصہ برائے';

  @override
  String get exportButton => 'برائے';

  @override
  String get actionItemsCopiedToClipboard => 'کام کلپ بورڈ پر کاپی ہو گئے';

  @override
  String get summarize => 'خلاصہ';

  @override
  String get generateSummary => 'خلاصہ بنائیں';

  @override
  String get conversationNotFoundOrDeleted => 'بات چیت نہیں ملی یا حذف ہو گئی ہے';

  @override
  String get deleteMemory => 'یادوں کو حذف کریں';

  @override
  String get thisActionCannotBeUndone => 'یہ کالعدم نہیں ہو سکتا۔';

  @override
  String memoriesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count memories',
      one: '1 memory',
      zero: '0 memories',
    );
    return '$_temp0';
  }

  @override
  String get noMemoriesInCategory => 'ابھی اس زمرے میں کوئی یادیں نہیں ہیں';

  @override
  String get addYourFirstMemory => 'اپنی پہلی یاد شامل کریں';

  @override
  String get firmwareDisconnectUsb => 'USB کو الگ کریں';

  @override
  String get firmwareUsbWarning => 'اپ ڈیٹ کے دوران USB کنکشن آپ کے ڈیوائس کو نقصان پہنچا سکتا ہے۔';

  @override
  String get firmwareBatteryRequirement => 'بیٹری 30 فیصد سے اوپر';

  @override
  String get firmwareEnsureBattery => 'یقینی بنائیں کہ آپ کے ڈیوائس میں 30 فیصد بیٹری ہے۔';

  @override
  String get firmwareStableConnection => 'مستحکم کنکشن';

  @override
  String get firmwareConnectWifi => 'Wi-Fi یا سیلولر سے منسلک کریں۔';

  @override
  String failedToStartUpdate(String error) {
    return 'اپ ڈیٹ شروع کرنے میں ناکام: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'اپ ڈیٹ سے پہلے یقینی بنائیں:';

  @override
  String get confirmed => 'تصدیق ہو گئی!';

  @override
  String get release => 'جاری کریں';

  @override
  String get slideToUpdate => 'اپ ڈیٹ کے لیے سلائڈ کریں';

  @override
  String copiedToClipboard(String title) {
    return '$title کلپ بورڈ پر کاپی ہو گیا';
  }

  @override
  String get batteryLevel => 'بیٹری کی سطح';

  @override
  String get charging => 'چارج ہو رہا ہے';

  @override
  String get productUpdate => 'مصنوع کی اپ ڈیٹ';

  @override
  String get offline => 'آن لائن نہیں';

  @override
  String get available => 'دستیاب';

  @override
  String get unpairDeviceDialogTitle => 'ڈیوائس کو الگ کریں';

  @override
  String get unpairDeviceDialogMessage =>
      'یہ ڈیوائس کو الگ کر دے گا تاکہ یہ دوسرے فون سے منسلک ہو سکے۔ اس عمل کو مکمل کرنے کے لیے آپ کو Settings > Bluetooth میں جانا ہوگا اور ڈیوائس کو بھول جانا ہوگا۔';

  @override
  String get unpair => 'الگ کریں';

  @override
  String get unpairAndForgetDevice => 'ڈیوائس کو الگ اور بھول جائیں';

  @override
  String get unknownDevice => 'نامعلوم';

  @override
  String get unknown => 'نامعلوم';

  @override
  String get productName => 'مصنوع کا نام';

  @override
  String get serialNumber => 'سیریل نمبر';

  @override
  String get connected => 'منسلک';

  @override
  String get privacyPolicyTitle => 'رازداری کی پالیسی';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label کاپی کیا گیا';
  }

  @override
  String get noApiKeysYet => 'ابھی کوئی API کلیدیں نہیں ہیں';

  @override
  String get createKeyToGetStarted => 'شروع کرنے کے لیے کلید بنائیں';

  @override
  String get setWhenConversationsAutoEnd => 'کسی بات چیت کو ختم کرنے سے پہلے Omi خاموشی میں کتنا انتظار کرتا ہے';

  @override
  String get importDataFromOtherSources => 'دوسری ذرائع سے ڈیٹا درآمد کریں';

  @override
  String get debugAndDiagnostics => 'ڈیبگ اور تشخیص';

  @override
  String get autoDeletesAfter3Days => '3 دن کے بعد خود حذف ہو جاتا ہے۔';

  @override
  String get helpsDiagnoseIssues => 'مسائل کی تشخیص میں مدد کرتا ہے';

  @override
  String get exportStartedMessage => 'برائے شروع ہو گیا۔ یہ کچھ سیکنڈ لگ سکتے ہیں…';

  @override
  String get exportConversationsToJson => 'بات چیتوں کو JSON فائل میں برائے کریں';

  @override
  String get knowledgeGraphDeletedSuccess => 'علم کا گراف کامیابی سے حذف ہو گیا';

  @override
  String failedToDeleteGraph(String error) {
    return 'گراف حذف کرنے میں ناکام: $error';
  }

  @override
  String get connectAiAssistantsToData => 'AI معاونین کو اپنے ڈیٹا سے منسلک کریں';

  @override
  String get realTimeTranscript => 'حقیقی وقت میں ٹرانسکرپٹ';

  @override
  String get experimental => 'تجرباتی';

  @override
  String get transcriptionDiagnostics => 'ٹرانسکریشن تشخیص';

  @override
  String get detailedDiagnosticMessages => 'تفصیلی تشخیصی پیغامات';

  @override
  String get followUpQuestions => 'فالو اپ سوالات';

  @override
  String get suggestQuestionsAfterConversations => 'بات چیت کے بعد سوالات کی تجویز دیں';

  @override
  String get goalTracker => 'مقصد کا ٹریکر';

  @override
  String get trackPersonalGoalsOnHomepage => 'ہوم پیج پر اپنے ذاتی مقاصد کو ٹریک کریں';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'کام کی تفصیل خالی نہیں ہو سکتی';

  @override
  String get saved => 'محفوظ کیا گیا';

  @override
  String get overdue => 'مقررہ سے زیادہ';

  @override
  String get failedToUpdateDueDate => 'مقررہ تاریخ اپ ڈیٹ کرنے میں ناکام';

  @override
  String get markIncomplete => 'نامکمل کے طور پر نشان زد کریں';

  @override
  String get editDueDate => 'مقررہ تاریخ میں ترمیم کریں';

  @override
  String get setDueDate => 'مقررہ تاریخ سیٹ کریں';

  @override
  String get clearDueDate => 'مقررہ تاریخ صاف کریں';

  @override
  String get failedToClearDueDate => 'مقررہ تاریخ صاف کرنے میں ناکام';

  @override
  String get mondayAbbr => 'پیر';

  @override
  String get tuesdayAbbr => 'منگل';

  @override
  String get wednesdayAbbr => 'بدھ';

  @override
  String get thursdayAbbr => 'جمعرات';

  @override
  String get fridayAbbr => 'جمعہ';

  @override
  String get saturdayAbbr => 'ہفتہ';

  @override
  String get sundayAbbr => 'اتوار';

  @override
  String get howDoesItWork => 'یہ کیسے کام کرتا ہے؟';

  @override
  String get sdCardSyncDescription => 'SD کارڈ Sync آپ کی یادوں کو SD کارڈ سے ایپ میں درآمد کرے گا';

  @override
  String get checksForAudioFiles => 'SD کارڈ پر آڈیو فائلوں کی جانچ کرتا ہے';

  @override
  String get omiSyncsAudioFiles => 'Omi پھر آڈیو فائلوں کو سرور کے ساتھ Sync کرتا ہے';

  @override
  String get serverProcessesAudio => 'سرور آڈیو فائلوں کو پروسیس کرتا ہے اور یادیں بناتا ہے';

  @override
  String get youreAllSet => 'آپ تیار ہیں!';

  @override
  String get startUsingOmi => 'Omi استعمال کرنا شروع کریں';

  @override
  String get back => 'واپس';

  @override
  String get keyboardShortcuts => 'کی بورڈ کے اختصارات';

  @override
  String get toggleControlBar => 'کنٹرول بار کو ٹوگل کریں';

  @override
  String get pressKeys => 'کلیدیں دبائیں…';

  @override
  String get cmdRequired => '⌘ ضروری';

  @override
  String get invalidKey => 'غلط کلید';

  @override
  String get space => 'Space';

  @override
  String get search => 'تلاش کریں';

  @override
  String get searchPlaceholder => 'تلاش کریں';

  @override
  String get untitledConversation => 'بغیر عنوان کی بات چیت';

  @override
  String countRemaining(String count) {
    return '$count باقی';
  }

  @override
  String get addGoal => 'مقصد شامل کریں';

  @override
  String get editGoal => 'مقصد میں ترمیم کریں';

  @override
  String get icon => 'شبیہ';

  @override
  String get goalTitle => 'مقصد کا عنوان';

  @override
  String get current => 'موجودہ';

  @override
  String get target => 'مقصد';

  @override
  String get saveGoal => 'محفوظ کریں';

  @override
  String get goals => 'مقاصد';

  @override
  String get tapToAddGoal => 'مقصد شامل کرنے کے لیے تھپتھپائیں';

  @override
  String welcomeBack(String name) {
    return 'خوش آمدید $name';
  }

  @override
  String get yourConversations => 'آپ کی بات چیتیں';

  @override
  String get reviewAndManageConversations => 'اپنی پکڑی گئی بات چیتوں کا جائزہ لیں اور انتظام کریں';

  @override
  String get useMobileAppToCapture => 'آڈیو پکڑنے کے لیے اپنی موبائل ایپ استعمال کریں';

  @override
  String get showAll => 'تمام دیکھیں';

  @override
  String get noTasksForToday => 'آج کے لیے کوئی کام نہیں۔\nOmi سے مزید کام مانگیں یا دستی طور پر بنائیں۔';

  @override
  String get dailyScore => 'روز مرہ کا اسکور';

  @override
  String get searchResults => 'تلاش کے نتائج';

  @override
  String get actionItems => 'کام';

  @override
  String get tasksToday => 'آج';

  @override
  String get tasksTomorrow => 'کل';

  @override
  String get tasksNoDeadline => 'کوئی مقررہ نہیں';

  @override
  String get tasksLater => 'بعد میں';

  @override
  String get loadingTasks => 'کام لوڈ ہو رہے ہیں…';

  @override
  String get tasks => 'کام';

  @override
  String get swipeTasksToIndent => 'کام داخل کرنے کے لیے سوائپ کریں، زمرے کے درمیان گھسیٹیں';

  @override
  String get create => 'بنائیں';

  @override
  String get noTasksYet => 'ابھی کوئی کام نہیں';

  @override
  String get tasksFromConversationsWillAppear =>
      'آپ کی بات چیتوں سے کام یہاں ظاہر ہوں گے۔\nدستی طور پر شامل کرنے کے لیے بنائیں پر کلک کریں۔';

  @override
  String get monthJan => 'جنوری';

  @override
  String get monthFeb => 'فروری';

  @override
  String get monthMar => 'مارچ';

  @override
  String get monthApr => 'اپریل';

  @override
  String get monthMay => 'مئی';

  @override
  String get monthJun => 'جون';

  @override
  String get monthJul => 'جولائی';

  @override
  String get monthAug => 'اگست';

  @override
  String get monthSep => 'ستمبر';

  @override
  String get monthOct => 'اکتوبر';

  @override
  String get monthNov => 'نومبر';

  @override
  String get monthDec => 'دسمبر';

  @override
  String get timePM => 'PM';

  @override
  String get timeAM => 'AM';

  @override
  String get actionItemUpdatedSuccessfully => 'کام کامیابی سے اپ ڈیٹ ہو گیا';

  @override
  String get actionItemCreatedSuccessfully => 'کام کامیابی سے بنایا گیا';

  @override
  String get actionItemDeletedSuccessfully => 'کام کامیابی سے حذف ہو گیا';

  @override
  String get deleteActionItem => 'کام حذف کریں';

  @override
  String get deleteActionItemConfirmation => 'یہ کام حذف کریں؟ یہ کالعدم نہیں ہو سکتا۔';

  @override
  String get enterActionItemDescription => 'کام کی تفصیل درج کریں';

  @override
  String get markAsCompleted => 'مکمل کے طور پر نشان زد کریں';

  @override
  String get setDueDateAndTime => 'مقررہ تاریخ اور وقت سیٹ کریں';

  @override
  String get reloadingApps => 'ایپس دوبارہ لوڈ ہو رہی ہیں…';

  @override
  String get loadingApps => 'ایپس لوڈ ہو رہی ہیں…';

  @override
  String get browseInstallCreateApps => 'ایپس براؤز، انسٹال اور بنائیں';

  @override
  String get all => 'تمام';

  @override
  String get open => 'کھولیں';

  @override
  String get install => 'انسٹال کریں';

  @override
  String get noAppsAvailable => 'کوئی ایپس دستیاب نہیں ہیں';

  @override
  String get unableToLoadApps => 'ایپس لوڈ کرنے میں ناکام';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'اپنی تلاش کی شرائط یا فلٹرز میں ترمیم کرنے کی کوشش کریں';

  @override
  String get checkBackLaterForNewApps => 'نئی ایپس کے لیے بعد میں واپس چیک کریں';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain =>
      'براہ کرم اپنے انٹرنیٹ کنکشن کی جانچ کریں اور دوبارہ کوشش کریں';

  @override
  String get createNewApp => 'نئی ایپ بنائیں';

  @override
  String get buildSubmitCustomOmiApp => 'اپنی کسٹم Omi ایپ بنائیں اور جمع کریں';

  @override
  String get submittingYourApp => 'اپنی ایپ جمع کی جا رہی ہے…';

  @override
  String get preparingFormForYou => 'آپ کے لیے فارم تیار کیا جا رہا ہے…';

  @override
  String get appDetails => 'ایپ کی تفصیلات';

  @override
  String get paymentDetails => 'ادائیگی کی تفصیلات';

  @override
  String get previewAndScreenshots => 'پریویو اور اسکرین شاٹس';

  @override
  String get appCapabilities => 'ایپ کی صلاحیتیں';

  @override
  String get aiPrompts => 'AI اشارات';

  @override
  String get chatPrompt => 'چیٹ کا اشارہ';

  @override
  String get chatPromptPlaceholder =>
      'آپ ایک بہترین ایپ ہیں، آپ کا کام صارف کی سوالات کا جواب دینا اور انہیں خوش محسوس کرانا ہے…';

  @override
  String get conversationPrompt => 'بات چیت کا اشارہ';

  @override
  String get conversationPromptPlaceholder =>
      'آپ ایک بہترین ایپ ہیں، آپ کو بات چیت کا ٹرانسکرپٹ اور خلاصہ دیا جائے گا…';

  @override
  String get notificationScopes => 'اطلاع کے دائرے';

  @override
  String get appPrivacyAndTerms => 'ایپ کی رازداری اور شرائط';

  @override
  String get makeMyAppPublic => 'میری ایپ کو عوامی بنائیں';

  @override
  String get submitAppTermsAgreement =>
      'اس ایپ کو جمع کر کے، میں Omi AI کی خدمات کی شرائط اور رازداری کی پالیسی سے متفق ہوں';

  @override
  String get submitApp => 'ایپ جمع کریں';

  @override
  String get needHelpGettingStarted => 'شروع کرنے میں مدد کی ضرورت ہے؟';

  @override
  String get clickHereForAppBuildingGuides => 'ایپ بنانے کی رہنمائی اور دستاویزات کے لیے یہاں کلک کریں';

  @override
  String get submitAppQuestion => 'ایپ جمع کریں؟';

  @override
  String get submitAppPublicDescription =>
      'آپ کی ایپ کا جائزہ لیا جائے گا اور عوامی بنایا جائے گا۔ جائزے کے دوران بھی آپ فوری طور پر اس کا استعمال شروع کر سکتے ہیں!';

  @override
  String get submitAppPrivateDescription =>
      'آپ کی ایپ کا جائزہ لیا جائے گا اور آپ کے لیے نجی طور پر دستیاب بنایا جائے گا۔ جائزے کے دوران بھی آپ فوری طور پر اس کا استعمال شروع کر سکتے ہیں!';

  @override
  String get startEarning => 'کمائی شروع کریں! 💰';

  @override
  String get connectStripeOrPayPal => 'Stripe یا PayPal سے منسلک کریں اپنی ایپ کے لیے ادائیگی وصول کرنے کے لیے۔';

  @override
  String get connectNow => 'اب منسلک کریں';

  @override
  String get installsCount => 'انسٹالز';

  @override
  String get uninstallApp => 'ایپ انسٹال کریں';

  @override
  String get subscribe => 'رکنیت حاصل کریں';

  @override
  String get dataAccessNotice => 'ڈیٹا کی رسائی کا نوٹس';

  @override
  String get dataAccessWarning =>
      'یہ ایپ آپ کے ڈیٹا کو رسائی حاصل کرے گی۔ Omi AI اس بات کے لیے ذمہ دار نہیں ہے کہ یہ ایپ آپ کے ڈیٹا کو کیسے استعمال، تبدیل یا حذف کرتا ہے';

  @override
  String get installApp => 'ایپ انسٹال کریں';

  @override
  String get betaTesterNotice =>
      'آپ اس ایپ کے لیے بیٹا ٹیسٹر ہیں۔ یہ ابھی عوامی نہیں ہے۔ یہ منظور ہونے کے بعد عوامی ہوگا۔';

  @override
  String get appUnderReviewOwner => 'آپ کی ایپ جائزے میں ہے اور صرف آپ کو نظر آتی ہے۔ یہ منظور ہونے کے بعد عوامی ہوگی۔';

  @override
  String get appRejectedNotice =>
      'آپ کی ایپ مسترد کر دی گئی ہے۔ براہ کرم ایپ کی تفصیلات میں ترمیم کریں اور دوبارہ جائزے کے لیے جمع کریں۔';

  @override
  String get setupSteps => 'سیٹ اپ کے اقدامات';

  @override
  String get setupInstructions => 'سیٹ اپ کی ہدایات';

  @override
  String get integrationInstructions => 'انضمام کی ہدایات';

  @override
  String get preview => 'پریویو';

  @override
  String get aboutTheApp => 'ایپ کے بارے میں';

  @override
  String get chatPersonality => 'چیٹ کی شخصیت';

  @override
  String get ratingsAndReviews => 'درجہ بندی اور جائزے';

  @override
  String get noRatings => 'کوئی درجہ بندی نہیں';

  @override
  String ratingsCount(String count) {
    return '$count+ درجہ بندیاں';
  }

  @override
  String get errorActivatingApp => 'ایپ کو فعال کرنے میں خرابی';

  @override
  String get integrationSetupRequired => 'اگر یہ ایک انضمام ایپ ہے، تو یقینی بنائیں کہ سیٹ اپ مکمل ہو گیا ہے۔';

  @override
  String get installed => 'انسٹال شدہ';

  @override
  String get appIdLabel => 'ایپ ID';

  @override
  String get appNameLabel => 'ایپ کا نام';

  @override
  String get appNamePlaceholder => 'میری بہترین ایپ';

  @override
  String get pleaseEnterAppName => 'براہ کرم ایپ کا نام درج کریں';

  @override
  String get categoryLabel => 'زمرہ';

  @override
  String get selectCategory => 'زمرہ منتخب کریں';

  @override
  String get descriptionLabel => 'تفصیل';

  @override
  String get appDescriptionPlaceholder =>
      'میری بہترین ایپ ایک بہترین ایپ ہے جو حیرت انگیز چیزیں کرتی ہے۔ یہ سب سے بہترین ایپ ہے!';

  @override
  String get pleaseProvideValidDescription => 'براہ کرم درست تفصیل فراہم کریں';

  @override
  String get appPricingLabel => 'ایپ کی قیمت';

  @override
  String get noneSelected => 'کوئی منتخب نہیں';

  @override
  String get appIdCopiedToClipboard => 'ایپ ID کلپ بورڈ پر کاپی ہو گیا';

  @override
  String get appCategoryModalTitle => 'ایپ کا زمرہ';

  @override
  String get pricingFree => 'مفت';

  @override
  String get pricingPaid => 'معاوضہ';

  @override
  String get loadingCapabilities => 'صلاحیتیں لوڈ ہو رہی ہیں…';

  @override
  String get filterInstalled => 'انسٹال شدہ';

  @override
  String get filterMyApps => 'میری ایپس';

  @override
  String get clearSelection => 'انتخاب صاف کریں';

  @override
  String get filterCategory => 'زمرہ';

  @override
  String get rating4PlusStars => '4+ ستارے';

  @override
  String get rating3PlusStars => '3+ ستارے';

  @override
  String get rating2PlusStars => '2+ ستارے';

  @override
  String get rating1PlusStars => '1+ ستارہ';

  @override
  String get filterRating => 'درجہ بندی';

  @override
  String get filterCapabilities => 'صلاحیتیں';

  @override
  String get noNotificationScopesAvailable => 'کوئی اطلاع کے دائرے دستیاب نہیں ہیں';

  @override
  String get popularApps => 'مشہور ایپس';

  @override
  String get pleaseProvidePrompt => 'براہ کرم اشارہ فراہم کریں';

  @override
  String chatWithAppName(String appName) {
    return '$appName کے ساتھ چیٹ کریں';
  }

  @override
  String get defaultAiAssistant => 'ڈیفالٹ AI معاون';

  @override
  String get readyToChat => '✨ چیٹ کے لیے تیار!';

  @override
  String get connectionNeeded => '🌐 کنکشن درکار ہے';

  @override
  String get checkInternetConnection => 'براہ کرم اپنے انٹرنیٹ کنکشن کی جانچ کریں';

  @override
  String get wasThisHelpful => 'کیا یہ مفید تھا؟';

  @override
  String get thankYouForFeedback => 'آپ کی رائے کے لیے شکریہ!';

  @override
  String get maxFilesUploadError => 'آپ ایک وقت میں صرف 4 فائلیں اپ لوڈ کر سکتے ہیں';

  @override
  String get attachedFiles => '📎 منسلک فائلیں';

  @override
  String get takePhoto => 'تصویر لیں';

  @override
  String get captureWithCamera => 'کیمرے سے کیپچر کریں';

  @override
  String get selectImages => 'تصویریں منتخب کریں';

  @override
  String get chooseFromGallery => 'گیلری سے منتخب کریں';

  @override
  String get selectFile => 'ایک فائل منتخب کریں';

  @override
  String get chooseAnyFileType => 'کوئی بھی فائل کی قسم منتخب کریں';

  @override
  String get cannotReportOwnMessages => 'آپ اپنے پیغامات کی رپورٹ نہیں کر سکتے';

  @override
  String get messageReportedSuccessfully => '✅ پیغام کامیابی سے رپورٹ ہوا';

  @override
  String get confirmReportMessage => 'اس پیغام کی اطلاع دیں؟';

  @override
  String get selectChatAssistant => 'چیٹ معاون منتخب کریں';

  @override
  String get enableMoreApps => 'مزید ایپس فعال کریں';

  @override
  String get chatCleared => 'چیٹ صاف ہو گئی';

  @override
  String get clearChatTitle => 'چیٹ صاف کریں؟';

  @override
  String get confirmClearChat => 'یہ چیٹ صاف کریں؟ یہ کالعدم نہیں ہو سکتا۔';

  @override
  String get copy => 'کاپی کریں';

  @override
  String get share => 'شیئر کریں';

  @override
  String get report => 'رپورٹ کریں';

  @override
  String get microphonePermissionRequired => 'کالز بنانے کے لیے مائیکروفون کی اجازت ضروری ہے';

  @override
  String get microphonePermissionDenied =>
      'مائیکروفون کی اجازت مسترد کر دی گئی۔ براہ کرم System Preferences > Privacy & Security > Microphone میں اجازت دیں۔';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'مائیکروفون کی اجازت کی جانچ میں ناکام: $error';
  }

  @override
  String get failedToTranscribeAudio => 'آڈیو کو ٹرانسکرائب کرنے میں ناکام';

  @override
  String get transcribing => 'ٹرانسکرائب کیا جا رہا ہے…';

  @override
  String get discardedConversation => 'مسترد شدہ بات چیت';

  @override
  String get at => 'میں';

  @override
  String get from => 'سے';

  @override
  String get copied => 'کاپی ہو گیا';

  @override
  String get copyLink => 'لنک کاپی کریں';

  @override
  String get hideTranscript => 'ٹرانسکرپٹ چھپائیں';

  @override
  String get viewTranscript => 'ٹرانسکرپٹ دیکھیں';

  @override
  String get conversationDetails => 'بات چیت کی تفصیلات';

  @override
  String get transcript => 'ٹرانسکرپٹ';

  @override
  String segmentsCount(int count) {
    return '$count حصے';
  }

  @override
  String get noTranscriptAvailable => 'کوئی ٹرانسکرپٹ دستیاب نہیں ہے';

  @override
  String get noTranscriptMessage => 'اس بات چیت میں کوئی ٹرانسکرپٹ نہیں ہے۔';

  @override
  String get conversationUrlCouldNotBeGenerated => 'بات چیت کا URL نہیں بنایا جا سکا۔';

  @override
  String get failedToGenerateConversationLink => 'بات چیت کی لنک بنانے میں ناکام';

  @override
  String get failedToGenerateShareLink => 'شیئر لنک بنانے میں ناکام';

  @override
  String get reloadingConversations => 'بات چیتیں دوبارہ لوڈ ہو رہی ہیں…';

  @override
  String get user => 'صارف';

  @override
  String get starred => 'ستارہ شدہ';

  @override
  String get date => 'تاریخ';

  @override
  String get noResultsFound => 'کوئی نتیجہ نہیں ملا';

  @override
  String get tryAdjustingSearchTerms => 'اپنی تلاش کی شرائط میں ترمیم کرنے کی کوشش کریں';

  @override
  String get starConversationsToFindQuickly => 'بات چیتوں کو ستارہ کریں تاکہ انہیں یہاں جلدی تلاش کریں';

  @override
  String noConversationsOnDate(String date) {
    return '$date کو کوئی بات چیتیں نہیں ہیں';
  }

  @override
  String get trySelectingDifferentDate => 'مختلف تاریخ منتخب کرنے کی کوشش کریں';

  @override
  String get conversations => 'بات چیتیں';

  @override
  String get chat => 'چیٹ';

  @override
  String get actions => 'کارروائیاں';

  @override
  String get syncAvailable => 'Sync دستیاب ہے';

  @override
  String get referAFriend => 'دوست کو ریفر کریں';

  @override
  String get help => 'مدد';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Omi Pro میں اپ گریڈ کریں';

  @override
  String get getOmiDevice => 'Omi ڈیوائس حاصل کریں';

  @override
  String get loadingMemories => 'یادیں لوڈ ہو رہی ہیں…';

  @override
  String get allMemories => 'تمام یادیں';

  @override
  String get aboutYou => 'آپ کے بارے میں';

  @override
  String get manual => 'دستی';

  @override
  String get loadingYourMemories => 'آپ کی یادیں لوڈ ہو رہی ہیں…';

  @override
  String get createYourFirstMemory => 'شروع کرنے کے لیے اپنی پہلی یاد بنائیں';

  @override
  String get tryAdjustingFilter => 'اپنی تلاش یا فلٹر میں ترمیم کرنے کی کوشش کریں';

  @override
  String get whatWouldYouLikeToRemember => 'آپ کیا یاد رکھنا چاہتے ہیں؟';

  @override
  String get category => 'زمرہ';

  @override
  String get public => 'عوامی';

  @override
  String get transcriptEditLimitReached => 'اس ٹرانسکرپٹ میں ترمیم کی حد پوری ہو گئی ہے۔ آپ کی تبدیلی محفوظ نہیں ہوئی۔';

  @override
  String get failedToSaveCheckConnection => 'محفوظ کرنے میں ناکام۔ براہ کرم اپنے کنکشن کی جانچ کریں۔';

  @override
  String get createMemory => 'یاد بنائیں';

  @override
  String get deleteMemoryConfirmation => 'یہ یاد حذف کریں؟ یہ کالعدم نہیں ہو سکتا۔';

  @override
  String get makePrivate => 'نجی بنائیں';

  @override
  String get total => 'کل';

  @override
  String get makeAllMemoriesPrivate => 'تمام یادوں کو نجی بنائیں';

  @override
  String get makeAllMemoriesPublic => 'تمام یادوں کو عوامی بنائیں';

  @override
  String get permanentlyRemoveAllMemories => 'Omi سے تمام یادوں کو مستقل طور پر ہٹائیں';

  @override
  String get allMemoriesAreNowPrivate => 'تمام یادیں اب نجی ہیں';

  @override
  String get allMemoriesAreNowPublic => 'تمام یادیں اب عوامی ہیں';

  @override
  String get clearOmisMemory => 'Omi کی یاد صاف کریں';

  @override
  String clearMemoryConfirmation(int count) {
    return 'تمام $count یادیں حذف ہو جائیں گی۔ یہ کالعدم نہیں ہو سکتا۔';
  }

  @override
  String get omisMemoryCleared => 'Omi کی آپ کے بارے میں یاد صاف ہو گئی';

  @override
  String get welcomeToOmi => 'Omi میں خوش آمدید';

  @override
  String get continueWithApple => 'Apple کے ساتھ جاری رکھیں';

  @override
  String get continueWithGoogle => 'Google کے ساتھ جاری رکھیں';

  @override
  String get byContinuingYouAgree => 'جاری رکھنے سے آپ ہماری ';

  @override
  String get termsOfService => 'خدمات کی شرائط';

  @override
  String get and => ' اور ';

  @override
  String get dataAndPrivacy => 'ڈیٹا اور رازداری';

  @override
  String get secureAuthViaAppleId => 'Apple ID کے ذریعے محفوظ تصدیق';

  @override
  String get secureAuthViaGoogleAccount => 'Google اکاؤنٹ کے ذریعے محفوظ تصدیق';

  @override
  String get whatWeCollect => 'ہم کیا جمع کرتے ہیں';

  @override
  String get dataCollectionMessage =>
      'جاری رکھنے سے آپ کی بات چیت، ریکارڈنگز، اور ذاتی معلومات ہماری سرورز پر محفوظ طریقے سے محفوظ ہوں گی تاکہ AI کی طاقتور بصیرت فراہم کی جا سکے اور تمام ایپ کی خصوصیات فعال ہوں۔';

  @override
  String get dataProtection => 'ڈیٹا کی حفاظت';

  @override
  String get yourDataIsProtected => 'آپ کا ڈیٹا محفوظ ہے اور ہماری ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'براہ کرم اپنی بنیادی زبان منتخب کریں';

  @override
  String get chooseYourLanguage => 'اپنی زبان منتخب کریں';

  @override
  String get searchLanguages => 'زبانوں میں تلاش کریں';

  @override
  String get selectALanguage => 'کوئی زبان منتخب کریں';

  @override
  String get tryDifferentSearchTerm => 'کوئی مختلف تلاش کی اصطلاح آزمائیں';

  @override
  String get pleaseEnterYourName => 'براہ کرم اپنا نام درج کریں';

  @override
  String get nameMustBeAtLeast2Characters => 'نام میں کم از کم 2 حروف ہونے چاہیں';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'ہمیں بتائیں کہ آپ کو کیسے پکارا جائے۔ یہ آپ کے Omi تجربے کو ذاتی نوعیت سے تبدیل کرنے میں مدد کرتا ہے۔';

  @override
  String charactersCount(int count) {
    return '$count حروف';
  }

  @override
  String get microphoneAccess => 'مائیکروفون کی رسائی';

  @override
  String get recordAudioConversations => 'آڈیو کی بات چیت ریکارڈ کریں';

  @override
  String get screenRecording => 'اسکرین ریکارڈنگ';

  @override
  String get captureSystemAudioFromMeetings => 'میٹنگز سے سسٹم آڈیو کیپچر کریں';

  @override
  String get screenRecordingDescription =>
      'Omi کو اپنے براؤزر پر مبنی میٹنگز سے سسٹم آڈیو کیپچر کرنے کے لیے اسکرین ریکارڈنگ کی اجازت کی ضرورت ہے۔';

  @override
  String get accessibility => 'رسائی';

  @override
  String get detectBrowserBasedMeetings => 'براؤزر پر مبنی میٹنگز کا پتہ لگائیں';

  @override
  String get accessibilityDescription =>
      'Omi کو جب آپ اپنے براؤزر میں Zoom، Meet، یا Teams میٹنگز میں شامل ہوں تب ان کا پتہ لگانے کے لیے رسائی کی اجازت کی ضرورت ہے۔';

  @override
  String get pleaseWait => 'براہ کرم انتظار کریں…';

  @override
  String get joinTheCommunity => 'کمیونٹی میں شامل ہوں!';

  @override
  String get loadingProfile => 'پروفائل لوڈ ہو رہا ہے…';

  @override
  String get profileSettings => 'پروفائل کی ترتیبات';

  @override
  String get noEmailSet => 'کوئی ای میل سیٹ نہیں';

  @override
  String get userIdCopiedToClipboard => 'صارف ID کلپ بورڈ میں کاپی ہو گیا';

  @override
  String get yourInformation => 'آپ کی معلومات';

  @override
  String get setYourName => 'اپنا نام سیٹ کریں';

  @override
  String get changeYourName => 'اپنا نام تبدیل کریں';

  @override
  String get voiceAndPeople => 'آواز اور لوگ';

  @override
  String get teachOmiYourVoice => 'Omi کو اپنی آواز سکھائیں';

  @override
  String get tellOmiWhoSaidIt => 'Omi کو بتائیں کہ کس نے کہا ہے 🗣️';

  @override
  String get payment => 'ادائیگی';

  @override
  String get addOrChangeYourPaymentMethod => 'اپنا ادائیگی کا طریقہ شامل یا تبدیل کریں';

  @override
  String get preferences => 'ترجیحات';

  @override
  String get helpImproveOmiBySharing => 'Omi کو بہتر بنانے میں مدد کریں اور گمنام تجزیات کا ڈیٹا شیئر کریں';

  @override
  String get deleteAccount => 'اکاؤنٹ حذف کریں';

  @override
  String get deleteYourAccountAndAllData => 'اپنے اکاؤنٹ اور تمام ڈیٹا کو حذف کریں';

  @override
  String get clearLogs => 'لاگز صاف کریں';

  @override
  String get debugLogsCleared => 'ڈیبگ لاگز صاف کر دیے گئے';

  @override
  String get exportConversations => 'بات چیت برآمد کریں';

  @override
  String get exportAllConversationsToJson => 'اپنی تمام بات چیت کو JSON فائل میں برآمد کریں۔';

  @override
  String get conversationsExportStarted =>
      'بات چیت کی برآمدگی شروع ہو گئی۔ یہ کچھ سیکنڈ لے سکتا ہے، براہ کرم انتظار کریں۔';

  @override
  String get mcpDescription =>
      'Omi کو دوسری ایپلیکیشنز کے ساتھ جڑنے کے لیے تاکہ آپ اپنی یادوں اور بات چیت کو پڑھ، تلاش، اور منظم کر سکیں۔ شروعات کرنے کے لیے کلید بنائیں۔';

  @override
  String get apiKeys => 'API کلیدیں';

  @override
  String errorLabel(String error) {
    return 'خرابی: $error';
  }

  @override
  String get noApiKeysFound => 'کوئی API کلیدیں نہیں ملیں۔ شروعات کرنے کے لیے کوئی بنائیں۔';

  @override
  String get advancedSettings => 'اعلیٰ ترتیبات';

  @override
  String get triggersWhenNewConversationCreated => 'جب نئی بات چیت بنائی جائے تو چلتا ہے۔';

  @override
  String get triggersWhenNewTranscriptReceived => 'جب نئی نقل موصول ہو تو چلتا ہے۔';

  @override
  String get realtimeAudioBytes => 'حقیقی وقت میں آڈیو بائٹس';

  @override
  String get triggersWhenAudioBytesReceived => 'جب آڈیو بائٹس موصول ہوں تو چلتا ہے۔';

  @override
  String get everyXSeconds => 'ہر x سیکنڈ';

  @override
  String get triggersWhenDaySummaryGenerated => 'جب دن کا خلاصہ بنایا جائے تو چلتا ہے۔';

  @override
  String get tryLatestExperimentalFeatures => 'Omi ٹیم کی تازہ ترین آزمائشی خصوصیات آزمائیں۔';

  @override
  String get transcriptionServiceDiagnosticStatus => 'نقل کی خدمت کی تشخیصی حالت';

  @override
  String get enableDetailedDiagnosticMessages => 'نقل کی خدمت سے تفصیلی تشخیصی پیغام فعال کریں';

  @override
  String get autoCreateAndTagNewSpeakers => 'نے مقررین کو خودکار طور پر بنائیں اور ٹیگ کریں';

  @override
  String get automaticallyCreateNewPerson => 'جب نام نقل میں معلوم ہو تو خودکار طور پر نیا شخص بنائیں۔';

  @override
  String get pilotFeatures => 'ٹیسٹ کی خصوصیات';

  @override
  String get pilotFeaturesDescription => 'یہ خصوصیات ٹیسٹ ہیں اور کوئی معاونت کی ضمانت نہیں ہے۔';

  @override
  String get suggestFollowUpQuestion => 'فالو اپ سوال تجویز کریں';

  @override
  String get saveSettings => 'ترتیبات محفوظ کریں';

  @override
  String get syncingDeveloperSettings => 'ڈیولپر کی ترتیبات کو ہم آہنگ کیا جا رہا ہے…';

  @override
  String get summary => 'خلاصہ';

  @override
  String get auto => 'خودکار';

  @override
  String get noSummaryForApp => 'اس ایپ کے لیے کوئی خلاصہ دستیاب نہیں۔ بہتر نتائج کے لیے کوئی اور ایپ آزمائیں۔';

  @override
  String get tryAnotherApp => 'کوئی اور ایپ آزمائیں';

  @override
  String generatedBy(String appName) {
    return '$appName نے بنایا ہوا';
  }

  @override
  String get overview => 'جائزہ';

  @override
  String get otherAppResults => 'دوسری ایپ کے نتائج';

  @override
  String get unknownApp => 'نامعلوم ایپ';

  @override
  String get noSummaryAvailable => 'کوئی خلاصہ دستیاب نہیں';

  @override
  String get conversationNoSummaryYet => 'اس بات چیت کے لیے ابھی کوئی خلاصہ نہیں۔';

  @override
  String get chooseSummarizationApp => 'خلاصہ کرنے والی ایپ منتخب کریں';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName کو ڈیفالٹ خلاصہ کرنے والی ایپ کے طور پر سیٹ کیا گیا';
  }

  @override
  String get letOmiChooseAutomatically => 'Omi کو بہترین ایپ خودکار طور پر منتخب کرنے دیں';

  @override
  String get deleteConversationConfirmation => 'یہ گفتگو حذف کریں؟ یہ کالعدم نہیں ہو سکتا۔';

  @override
  String get conversationDeleted => 'بات چیت حذف ہو گئی';

  @override
  String get generatingLink => 'لنک بنایا جا رہا ہے…';

  @override
  String get editConversation => 'بات چیت میں ترمیم کریں';

  @override
  String get conversationLinkCopiedToClipboard => 'بات چیت کا لنک کلپ بورڈ میں کاپی ہو گیا';

  @override
  String get conversationTranscriptCopiedToClipboard => 'بات چیت کی نقل کلپ بورڈ میں کاپی ہو گئی';

  @override
  String get editConversationDialogTitle => 'بات چیت میں ترمیم کریں';

  @override
  String get changeTheConversationTitle => 'بات چیت کے عنوان کو تبدیل کریں';

  @override
  String get conversationTitle => 'بات چیت کا عنوان';

  @override
  String get enterConversationTitle => 'بات چیت کا عنوان درج کریں…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'بات چیت کا عنوان کامیابی سے اپ ڈیٹ ہو گیا';

  @override
  String get failedToUpdateConversationTitle => 'بات چیت کے عنوان کو اپ ڈیٹ کرنا ناکام';

  @override
  String get errorUpdatingConversationTitle => 'بات چیت کے عنوان کو اپ ڈیٹ کرتے ہوئے خرابی';

  @override
  String get settingUp => 'ترتیب دی جا رہی ہے…';

  @override
  String get startYourFirstRecording => 'اپنی پہلی ریکارڈنگ شروع کریں';

  @override
  String get preparingSystemAudioCapture => 'سسٹم آڈیو کیپچر کی تیاری ہو رہی ہے';

  @override
  String get reconnecting => 'دوبارہ جڑ رہے ہیں…';

  @override
  String get recordingActive => 'ریکارڈنگ فعال';

  @override
  String get startRecording => 'ریکارڈنگ شروع کریں';

  @override
  String resumingInCountdown(String countdown) {
    return '${countdown}s میں دوبارہ شروع ہو رہا ہے…';
  }

  @override
  String get tapPlayToResume => 'دوبارہ شروع کرنے کے لیے پلے پر ٹیپ کریں';

  @override
  String get listeningForAudio => 'آڈیو سن رہا ہے…';

  @override
  String get preparingAudioCapture => 'آڈیو کیپچر کی تیاری ہو رہی ہے';

  @override
  String get clickToBeginRecording => 'ریکارڈنگ شروع کرنے کے لیے کلک کریں';

  @override
  String get translated => 'ترجمہ شدہ';

  @override
  String get liveTranscript => 'براہ راست نقل';

  @override
  String segmentsSingular(String count) {
    return '$count حصہ';
  }

  @override
  String segmentsPlural(String count) {
    return '$count حصے';
  }

  @override
  String get paused => 'موقوف';

  @override
  String get initializing => 'شروع کیا جا رہا ہے…';

  @override
  String get recording => 'ریکارڈنگ';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'مائیکروفون تبدیل ہو گیا۔ ${countdown}s میں دوبارہ شروع ہو رہا ہے';
  }

  @override
  String get clickPlayToResumeOrStop => 'دوبارہ شروع کرنے یا ختم کرنے کے لیے پلے پر کلک کریں';

  @override
  String get settingUpSystemAudioCapture => 'سسٹم آڈیو کیپچر ترتیب دی جا رہی ہے';

  @override
  String get clickToBeginRecordingSystemAudio => 'سسٹم آڈیو ریکارڈ کرنا شروع کرنے کے لیے کلک کریں';

  @override
  String get you => 'آپ';

  @override
  String speakerWithId(String speakerId) {
    return 'مقرر $speakerId';
  }

  @override
  String get translatedByOmi => 'Omi نے ترجمہ کیا ہوا';

  @override
  String get backToConversations => 'بات چیت پر واپس جائیں';

  @override
  String get systemAudio => 'نظام';

  @override
  String get mic => 'مائیک';

  @override
  String audioInputSetTo(String deviceName) {
    return 'آڈیو ان پٹ $deviceName پر سیٹ ہے';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'آڈیو ڈیوائس سوئچ کرتے ہوئے خرابی: $error';
  }

  @override
  String get selectAudioInput => 'آڈیو ان پٹ منتخب کریں';

  @override
  String get loadingDevices => 'ڈیوائسز لوڈ ہو رہے ہیں…';

  @override
  String get settingsHeader => 'ترتیبات';

  @override
  String get plansAndBilling => 'منصوبے اور بلنگ';

  @override
  String get calendarIntegration => 'کیلنڈر کا انضمام';

  @override
  String get dailySummary => 'روزانہ کا خلاصہ';

  @override
  String get developer => 'ڈیولپر';

  @override
  String get about => 'کے بارے میں';

  @override
  String get selectTime => 'وقت منتخب کریں';

  @override
  String get accountGroup => 'اکاؤنٹ';

  @override
  String get signOutQuestion => 'سائن آؤٹ کریں؟';

  @override
  String get signOutConfirmation =>
      'اپنی گفتگو دیکھنے کے لیے آپ کو دوبارہ سائن ان کرنا ہوگا۔ جوڑی گئی ڈیوائس اور ایپ کی ترجیحات اسی فون پر رہیں گی۔';

  @override
  String get customVocabularyHeader => 'اپنی زبان';

  @override
  String get addWordsDescription => 'وہ الفاظ شامل کریں جن کو Omi نقل کے دوران تسلیم کرے۔';

  @override
  String get enterWordsHint => 'الفاظ درج کریں (کوما سے الگ)';

  @override
  String get dailySummaryHeader => 'روزانہ کا خلاصہ';

  @override
  String get dailySummaryTitle => 'روزانہ کا خلاصہ';

  @override
  String get dailySummaryDescription => 'اپنے دن کی بات چیت کا ایک ذاتی خلاصہ حاصل کریں جو اطلاع کے طور پر پہنچے۔';

  @override
  String get deliveryTime => 'ترسیل کا وقت';

  @override
  String get subscription => 'رکنیت';

  @override
  String get viewPlansAndUsage => 'منصوبوں اور استعمال کو دیکھیں';

  @override
  String get viewPlansDescription => 'اپنی رکنیت کو منظم کریں اور استعمال کے اعدادوشمار دیکھیں';

  @override
  String get addOrChangePaymentMethod => 'اپنا ادائیگی کا طریقہ شامل یا تبدیل کریں';

  @override
  String get displayOptions => 'نمائش کے اختیارات';

  @override
  String get showMeetingsInMenuBar => 'مینو بار میں میٹنگز دکھائیں';

  @override
  String get displayUpcomingMeetingsDescription => 'مینو بار میں آنے والی میٹنگز دکھائیں';

  @override
  String get showEventsWithoutParticipants => 'بغیر شرکاء کے ایونٹس دکھائیں';

  @override
  String get includePersonalEventsDescription => 'کوئی شرکاء نہیں کے ساتھ ذاتی ایونٹس شامل کریں';

  @override
  String get upcomingMeetings => 'آنے والی میٹنگز';

  @override
  String get checkingNext7Days => 'اگلے 7 دن کی جانچ کی جا رہی ہے';

  @override
  String get shortcuts => 'شارٹ کٹس';

  @override
  String get shortcutChangeInstruction =>
      'شارٹ کٹ کو تبدیل کرنے کے لیے اس پر کلک کریں۔ منسوخ کرنے کے لیے Escape دبائیں۔';

  @override
  String get importDataDescription => 'دوسری جگہوں سے ڈیٹا درآمد کریں';

  @override
  String get exportConversationsDescription => 'JSON میں بات چیت برآمد کریں';

  @override
  String get exportingConversations => 'بات چیت برآمد کی جا رہی ہے…';

  @override
  String get deleteKnowledgeGraphQuestion => 'علم کا گراف حذف کریں؟';

  @override
  String get connectOmiWithAI => 'Omi کو AI معاونین کے ساتھ جوڑیں';

  @override
  String get noAPIKeys => 'کوئی API کلیدیں نہیں۔ شروعات کرنے کے لیے کوئی بنائیں۔';

  @override
  String get autoCreateWhenDetected => 'جب نام پایا جائے تو خود بنائیں';

  @override
  String get trackPersonalGoals => 'ہوم پیج پر ذاتی اہداف کو ٹریک کریں';

  @override
  String get endpointURL => 'اختتام پوائنٹ URL';

  @override
  String get links => 'لنکس';

  @override
  String get discordMemberCount => 'Discord پر 8000+ اراکین';

  @override
  String get userInformation => 'صارف کی معلومات';

  @override
  String get capabilities => 'صلاحیتیں';

  @override
  String get previewScreenshots => 'پریویو اسکرین شاٹس';

  @override
  String get holdOnPreparingForm => 'رکیں، ہم آپ کے لیے فارم تیار کر رہے ہیں';

  @override
  String get bySubmittingYouAgreeToOmi => 'جمع کرتے ہوئے آپ Omi ';

  @override
  String get termsAndPrivacyPolicy => 'شرائط اور رازداری کی پالیسی';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'مسائل کی تشخیص میں مدد کرتا ہے۔ 3 دن بعد خود حذف ہو جاتا ہے۔';

  @override
  String get manageYourApp => 'اپنی ایپ کو منظم کریں';

  @override
  String get updatingYourApp => 'آپ کی ایپ اپ ڈیٹ ہو رہی ہے';

  @override
  String get fetchingYourAppDetails => 'آپ کی ایپ کی تفصیلات حاصل کی جا رہی ہیں';

  @override
  String get updateAppQuestion => 'ایپ اپ ڈیٹ کریں؟';

  @override
  String get updateAppConfirmation => 'ہماری ٹیم کے جائزے کے بعد تبدیلیاں نافذ ہو جائیں گی۔';

  @override
  String get updateApp => 'ایپ اپ ڈیٹ کریں';

  @override
  String get createAndSubmitNewApp => 'نئی ایپ بنائیں اور جمع کریں';

  @override
  String appsCount(String count) {
    return 'ایپس ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'نجی ایپس ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'عوامی ایپس ($count)';
  }

  @override
  String get no => 'نہیں';

  @override
  String get subscriptionCancelledSuccessfully =>
      'رکنیت کامیابی سے منسوخ کر دی گئی۔ یہ موجودہ بلنگ مدت کے اختتام تک فعال رہے گی۔';

  @override
  String get failedToCancelSubscription => 'رکنیت منسوخ کرنا ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get invalidPaymentUrl => 'غلط ادائیگی URL';

  @override
  String get permissionsAndTriggers => 'اجازتیں اور ٹریگرز';

  @override
  String get chatFeatures => 'بات چیت کی خصوصیات';

  @override
  String get uninstall => 'ہٹائیں';

  @override
  String get installs => 'انسٹالیشنز';

  @override
  String get priceLabel => 'قیمت';

  @override
  String get updatedLabel => 'اپ ڈیٹ شدہ';

  @override
  String get createdLabel => 'بنایا گیا';

  @override
  String get featuredLabel => 'نمایاں';

  @override
  String get cancelSubscriptionQuestion => 'رکنیت منسوخ کریں؟';

  @override
  String get cancelSubscriptionConfirmation => 'آپ اپنی موجودہ بلنگ مدت کے اختتام تک رسائی میں رہیں گے۔';

  @override
  String get cancelSubscriptionButton => 'رکنیت منسوخ کریں';

  @override
  String get cancelling => 'منسوخ کیا جا رہا ہے…';

  @override
  String get betaTesterMessage =>
      'آپ اس ایپ کے بیٹا ٹیسٹر ہیں۔ ابھی یہ عوامی نہیں ہے۔ منظوری کے بعد یہ عوامی ہو جائے گی۔';

  @override
  String get appUnderReviewMessage =>
      'آپ کی ایپ جائزہ میں ہے اور صرف آپ کو نظر آتی ہے۔ منظوری کے بعد یہ عوامی ہو جائے گی۔';

  @override
  String get appRejectedMessage =>
      'آپ کی ایپ مسترد کر دی گئی ہے۔ براہ کرم ایپ کی تفصیلات اپ ڈیٹ کریں اور دوبارہ جائزہ کے لیے جمع کریں۔';

  @override
  String get invalidIntegrationUrl => 'غلط انضمام URL';

  @override
  String get tapToComplete => 'مکمل کرنے کے لیے ٹیپ کریں';

  @override
  String get invalidSetupInstructionsUrl => 'غلط ترتیب کی ہدایات URL';

  @override
  String get pushToTalk => 'بات کرنے کے لیے دبائیں';

  @override
  String get summaryPrompt => 'خلاصہ سوال';

  @override
  String get pleaseSelectARating => 'براہ کرم کوئی درجہ بندی منتخب کریں';

  @override
  String get reviewAddedSuccessfully => 'جائزہ کامیابی سے شامل کیا گیا 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'جائزہ کامیابی سے اپ ڈیٹ کیا گیا 🚀';

  @override
  String get failedToSubmitReview => 'جائزہ جمع کرنا ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get addYourReview => 'اپنا جائزہ شامل کریں';

  @override
  String get editYourReview => 'اپنا جائزہ میں ترمیم کریں';

  @override
  String get writeAReviewOptional => 'جائزہ لکھیں (اختیاری)';

  @override
  String get submitReview => 'جائزہ جمع کریں';

  @override
  String get updateReview => 'جائزہ اپ ڈیٹ کریں';

  @override
  String get yourReview => 'آپ کا جائزہ';

  @override
  String get anonymousUser => 'نام نہاد صارف';

  @override
  String get issueActivatingApp => 'اس ایپ کو فعال کرنے میں مسئلہ ہوا۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get dataAccessNoticeDescription =>
      'یہ ایپ آپ کے ڈیٹا تک رسائی حاصل کرے گی۔ Omi AI اس بات کے لیے ذمہ دار نہیں کہ آپ کا ڈیٹا اس ایپ نے کیسے استعمال، تبدیل یا حذف کیا ہے';

  @override
  String get copyUrl => 'URL کاپی کریں';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'سوموار';

  @override
  String get weekdayTue => 'منگل';

  @override
  String get weekdayWed => 'بدھ';

  @override
  String get weekdayThu => 'جمعرات';

  @override
  String get weekdayFri => 'جمعہ';

  @override
  String get weekdaySat => 'ہفتہ';

  @override
  String get weekdaySun => 'اتوار';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return '$serviceName انضمام جلد آنے والا ہے';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'پہلے سے $platform میں برآمد ہو چکا ہے';
  }

  @override
  String get anotherPlatform => 'دوسرا پلیٹ فارم';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'براہ کرم ترتیبات میں $serviceName کے ساتھ تصدیق کریں > کام کے انضمام';
  }

  @override
  String addingToService(String serviceName) {
    return '$serviceName میں شامل کیا جا رہا ہے…';
  }

  @override
  String addedToService(String serviceName) {
    return '$serviceName میں شامل کیا گیا';
  }

  @override
  String failedToAddToService(String serviceName) {
    return '$serviceName میں شامل کرنا ناکام';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Apple Reminders کے لیے اجازت مسترد کر دی گئی';

  @override
  String failedToCreateApiKey(String error) {
    return 'فراہم کنندہ API کلید بنانا ناکام: $error';
  }

  @override
  String get createAKey => 'کلید بنائیں';

  @override
  String get apiKeyRevokedSuccessfully => 'API کلید کامیابی سے منسوخ کر دی گئی';

  @override
  String failedToRevokeApiKey(String error) {
    return 'API کلید منسوخ کرنا ناکام: $error';
  }

  @override
  String get omiApiKeys => 'Omi API کلیدیں';

  @override
  String get apiKeysDescription =>
      'API کلیدیں تصدیق کے لیے استعمال ہوتی ہیں جب آپ کی ایپ Omi سرور سے بات کرے۔ یہ آپ کی ایپ کو یادوں بنانے اور دوسری Omi خدمات تک محفوظ طریقے سے رسائی حاصل کرنے دیتی ہے۔';

  @override
  String get aboutOmiApiKeys => 'Omi API کلیدوں کے بارے میں';

  @override
  String get yourNewKey => 'آپ کی نئی کلید:';

  @override
  String get copyToClipboard => 'کلپ بورڈ میں کاپی کریں';

  @override
  String get pleaseCopyKeyNow => 'براہ کرم اسے اب کاپی کریں اور کسی محفوظ جگہ لکھ لیں۔ ';

  @override
  String get willNotSeeAgain => 'آپ اسے دوبارہ نہیں دیکھ سکیں گے۔';

  @override
  String get revokeKey => 'کلید منسوخ کریں';

  @override
  String get revokeApiKeyQuestion => 'API کلید منسوخ کریں؟';

  @override
  String get revokeApiKeyWarning =>
      'اس کلید کو استعمال کرنے والی ایپس API تک رسائی کھو دیں گی۔ یہ کالعدم نہیں ہو سکتا۔';

  @override
  String get revoke => 'منسوخ کریں';

  @override
  String get whatWouldYouLikeToCreate => 'آپ کیا بنانا چاہتے ہیں؟';

  @override
  String get createAnApp => 'ایپ بنائیں';

  @override
  String get itemApp => 'ایپ';

  @override
  String keepItemPublic(String item) {
    return '$item کو عوامی رکھیں';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return '$item کو عوامی بنائیں؟';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return '$item کو نجی بنائیں؟';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'اگر آپ $item کو عوامی بناتے ہیں تو یہ سب کی طرف سے استعمال کیا جا سکتا ہے';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'اگر آپ $item کو ابھی نجی بناتے ہیں تو یہ سب کے لیے کام کرنا بند کر دے گا اور صرف آپ کو نظر آئے گا';
  }

  @override
  String get manageApp => 'ایپ کا انتظام کریں';

  @override
  String deleteItemTitle(String item) {
    return '$item حذف کریں';
  }

  @override
  String deleteItemQuestion(String item) {
    return '$item حذف کریں؟';
  }

  @override
  String deleteItemConfirmation(String item) {
    return 'اس $item کو حذف کرنا واپس نہیں ہو سکتا۔';
  }

  @override
  String get revokeKeyQuestion => 'کلید منسوخ کریں؟';

  @override
  String revokeKeyConfirmation(String keyName) {
    return '\"$keyName\" استعمال کرنے والی ہر چیز رسائی کھو دے گی۔ یہ کالعدم نہیں ہو سکتا۔';
  }

  @override
  String get createNewKey => 'نئی کلید بنائیں';

  @override
  String get keyNameHint => 'مثال کے طور پر Claude Desktop';

  @override
  String get pleaseEnterAName => 'براہ کرم نام درج کریں۔';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'کلید بنانا ناکام: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'کلید بنانا ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get keyCreated => 'کلید بنائی گئی';

  @override
  String get keyCreatedMessage =>
      'آپ کی نئی کلید بنا دی گئی ہے۔ براہ کرم اسے اب کاپی کریں۔ آپ اسے دوبارہ نہیں دیکھ سکیں گے۔';

  @override
  String get keyWord => 'کلید';

  @override
  String get externalAppAccess => 'بیرونی ایپ کی رسائی';

  @override
  String get externalAppAccessDescription =>
      'مندرجہ ذیل انسٹال شدہ ایپس میں بیرونی انضمام ہے اور آپ کے ڈیٹا تک رسائی حاصل کر سکتے ہیں، جیسے بات چیت اور یادیں۔';

  @override
  String get noExternalAppsHaveAccess => 'کوئی بیرونی ایپ آپ کے ڈیٹا تک رسائی نہیں کر سکتی۔';

  @override
  String get maximumSecurityE2ee => 'زیادہ سے زیادہ سیکیورٹی (E2EE)';

  @override
  String get importantTradeoffs => 'اہم تبادلے:';

  @override
  String get e2eeTradeoff1 => '• کچھ خصوصیات جیسے بیرونی ایپ انضمام غیر فعال ہو سکتے ہیں۔';

  @override
  String get e2eeTradeoff2 => '• اگر آپ اپنا پاس ورڈ بھول جاتے ہیں تو آپ کا ڈیٹا بحال نہیں ہو سکتا۔';

  @override
  String get featureComingSoon => 'یہ خصوصیت جلد آنے والی ہے!';

  @override
  String get migrationInProgressMessage => 'منتقلی جاری ہے۔ آپ اسے مکمل ہونے تک حفاظت کی سطح تبدیل نہیں کر سکتے۔';

  @override
  String get migrationFailed => 'منتقلی ناکام';

  @override
  String migratingFromTo(String source, String target) {
    return '$source سے $target میں منتقل کیا جا رہا ہے';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total اشیاء';
  }

  @override
  String get secureEncryption => 'محفوظ مشفر کاری';

  @override
  String get endToEndEncryption => 'اختتام سے اختتام تک مشفر کاری';

  @override
  String get dataAlwaysEncrypted => 'سطح کے قطع نظر، آپ کا ڈیٹا ہمیشہ باقی اور ترسیل میں مشفر ہوتا ہے۔';

  @override
  String get readOnlyScope => 'صرف پڑھیں';

  @override
  String get fullAccessScope => 'مکمل رسائی';

  @override
  String get readScope => 'پڑھیں';

  @override
  String get writeScope => 'لکھیں';

  @override
  String get apiKeyCreated => 'API کلید بنائی گئی!';

  @override
  String get saveKeyWarning => 'یہ کلید ابھی محفوظ کریں! آپ اسے دوبارہ نہیں دیکھ سکیں گے۔';

  @override
  String get yourApiKey => 'آپ کی API کلید';

  @override
  String get tapToCopy => 'کاپی کرنے کے لیے ٹیپ کریں';

  @override
  String get copyKey => 'کلید کاپی کریں';

  @override
  String get createApiKey => 'API کلید بنائیں';

  @override
  String get accessDataProgrammatically => 'اپنے ڈیٹا تک بروگرام سے رسائی حاصل کریں';

  @override
  String get keyNameLabel => 'کلید کا نام';

  @override
  String get keyNamePlaceholder => 'مثال کے طور پر میری ایپ کا انضمام';

  @override
  String get permissionsLabel => 'اجازتیں';

  @override
  String get permissionsInfoNote => 'R = پڑھیں، W = لکھیں۔ اگر کوئی بھی منتخب نہیں ہو تو صرف پڑھیں پر ڈیفالٹ۔';

  @override
  String get developerApi => 'ڈیولپر API';

  @override
  String get createAKeyToGetStarted => 'شروعات کرنے کے لیے کلید بنائیں';

  @override
  String errorWithMessage(String error) {
    return 'خرابی: $error';
  }

  @override
  String get omiTraining => 'Omi تربیت';

  @override
  String get trainingDataProgram => 'تربیت کا ڈیٹا پروگرام';

  @override
  String get getOmiUnlimitedFree => 'اپنے ڈیٹا کو AI ماڈلز کی تربیت کے لیے شراکت کر کے Omi Pro مفت حاصل کریں۔';

  @override
  String get trainingDataBullets =>
      '• آپ کا ڈیٹا AI ماڈلز کو بہتر بنانے میں مدد کرتا ہے\n• صرف غیر حساس ڈیٹا شیئر کیا جاتا ہے';

  @override
  String get learnMoreAtOmiTraining => 'omi.me/training پر مزید جانیں';

  @override
  String get agreeToContributeData => 'میں سمجھتا ہوں اور AI تربیت کے لیے اپنے ڈیٹا میں شراکت کے لیے اتفاق کرتا ہوں';

  @override
  String get submitRequest => 'درخواست جمع کریں';

  @override
  String get thankYouRequestUnderReview => 'شکریہ! آپ کی درخواست جائزہ میں ہے۔ منظوری کے بعد ہم آپ کو مطلع کریں گے۔';

  @override
  String planRemainsActiveUntil(String date) {
    return 'آپ کا منصوبہ $date تک فعال رہے گا۔ اس کے بعد آپ اپنی لامحدود خصوصیات تک رسائی سے محروم ہو جائیں گے۔';
  }

  @override
  String get confirmCancellation => 'منسوخ کرنے کی تصدیق کریں';

  @override
  String get keepMyPlan => 'اپنے منصوبے کو رکھیں';

  @override
  String get subscriptionSetToCancel => 'آپ کی رکنیت مدت کے اختتام پر منسوخ ہونے کے لیے سیٹ ہے۔';

  @override
  String get switchedToOnDevice => 'آن ڈیوائس نقل میں تبدیل ہو گیا';

  @override
  String get couldNotSwitchToFreePlan => 'مفت منصوبہ پر منتقل نہیں ہو سکے۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get couldNotLoadPlans => 'دستیاب منصوبے لوڈ نہیں ہو سکے۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get selectedPlanNotAvailable => 'منتخب منصوبہ دستیاب نہیں ہے۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get upgradeToAnnualPlan => 'سالانہ منصوبے میں اپ گریڈ کریں';

  @override
  String get importantBillingInfo => 'اہم بلنگ کی معلومات:';

  @override
  String get monthlyPlanContinues => 'آپ کا موجودہ ماہانہ منصوبہ آپ کی بلنگ مدت کے اختتام تک جاری رہے گا';

  @override
  String get paymentMethodCharged =>
      'آپ کے موجودہ ادائیگی کے طریقے سے خود کار طریقے سے چارج کیا جائے گا جب آپ کا ماہانہ منصوبہ ختم ہوگا';

  @override
  String get annualSubscriptionStarts => 'آپ کی 12 ماہ کی سالانہ رکنیت خود کار طریقے سے چارج کے بعد شروع ہوگی';

  @override
  String get thirteenMonthsCoverage => 'آپ کو کل 13 ماہ کا احاطہ ملے گا (موجودہ ماہ + 12 ماہ سالانہ)';

  @override
  String get confirmUpgrade => 'اپ گریڈ کی تصدیق کریں';

  @override
  String get confirmPlanChange => 'منصوبہ کی تبدیلی کی تصدیق کریں';

  @override
  String get confirmAndProceed => 'تصدیق کریں اور آگے بڑھیں';

  @override
  String get upgradeScheduled => 'اپ گریڈ طے شدہ ہے';

  @override
  String get changePlan => 'منصوبہ تبدیل کریں';

  @override
  String get upgradeAlreadyScheduled => 'سالانہ منصوبے میں آپ کی اپ گریڈ پہلے سے طے شدہ ہے';

  @override
  String get youAreOnUnlimitedPlan => 'آپ لامحدود منصوبے پر ہیں۔';

  @override
  String planEndedOn(String date) {
    return 'آپ کا منصوبہ $date کو ختم ہو گیا۔\nاب دوبارہ رکنیت حاصل کریں - نیا بلنگ مدت کے لیے فوری طور پر چارج کیا جائے گا۔';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'آپ کا $plan پلان $date کو ختم ہوگا۔';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'اپنے فوائل کو برقرار رکھنے کے لیے اب دوبارہ رکنیت حاصل کریں - $date تک کوئی چارج نہیں۔';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'آپ کا منصوبہ $date کو منسوخ ہونے کے لیے طے شدہ ہے۔\nاپنے فوائل کو برقرار رکھنے کے لیے اب دوبارہ رکنیت حاصل کریں - $date تک کوئی چارج نہیں۔';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'آپ کی سالانہ رکنیت خود کار طریقے سے شروع ہوگی جب آپ کا ماہانہ منصوبہ ختم ہوگا۔';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'آپ کا $plan پلان $date کو تجدید ہوگا۔';
  }

  @override
  String planRenewsOn(String date) {
    return 'آپ کا منصوبہ $date کو تازہ ہوگا۔';
  }

  @override
  String get unlimitedConversations => 'لامحدود گفتگو';

  @override
  String get askOmiAnything => 'اپنی زندگی کے بارے میں Omi سے کچھ بھی پوچھیں';

  @override
  String get unlockOmiInfiniteMemory => 'لامحدود یادیں';

  @override
  String get youreOnAnnualPlan => 'آپ سالانہ منصوبے پر ہیں';

  @override
  String get alreadyBestValuePlan => 'آپ کے پاس پہلے سے بہترین قدر والا منصوبہ ہے۔ کوئی تبدیلی درکار نہیں۔';

  @override
  String get unableToLoadPlans => 'پلان لوڈ نہیں ہو سکے';

  @override
  String get checkConnectionTryAgain => 'اپنا کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get useFreePlan => 'مفت منصوبہ استعمال کریں';

  @override
  String get continueText => 'جاری رکھیں';

  @override
  String get checkoutExistingSubscription =>
      'آپ کے پاس پہلے سے سبسکرپشن ہے۔ نئی شروع کرنے کے بجائے اپنی موجودہ سبسکرپشن کا نظم کریں۔';

  @override
  String get resubscribeFirstToChangePlans => 'پلان بدلنے کے لیے پہلے دوبارہ رکنیت حاصل کریں۔';

  @override
  String get resubscribe => 'دوبارہ رکنیت حاصل کریں';

  @override
  String get couldNotOpenPaymentSettings => 'ادائیگی کی ترتیبات نہیں کھول سکے۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get managePaymentMethod => 'ادائیگی کا طریقہ منظم کریں';

  @override
  String get cancelSubscription => 'رکنیت منسوخ کریں';

  @override
  String endsOnDate(String date) {
    return '$date کو ختم ہوتا ہے';
  }

  @override
  String get active => 'فعال';

  @override
  String get freePlan => 'مفت منصوبہ';

  @override
  String get configure => 'ترتیب دیں';

  @override
  String get privacyInformation => 'رازداری کی معلومات';

  @override
  String get yourPrivacyMattersToUs => 'آپ کی رازداری ہمارے لیے اہم ہے';

  @override
  String get whatWeTrack => 'ہم کیا ٹریک کرتے ہیں';

  @override
  String get anonymityAndPrivacy => 'گمنامی اور رازداری';

  @override
  String get optInAndOptOutOptions => 'آپٹ ان اور آپٹ آؤٹ کے اختیارات';

  @override
  String get ourCommitment => 'ہماری پابندی';

  @override
  String get password => 'پاس ورڈ';

  @override
  String get saveCredentials => 'شناخت محفوظ کریں';

  @override
  String get clearCredentials => 'شناخت صاف کریں';

  @override
  String summaryGeneratedForDate(String date) {
    return '$date کے لیے خلاصہ تیار کیا گیا';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'خلاصہ تیار کرنے میں ناکام۔ یقینی بنائیں کہ آپ کے پاس اس دن کی گفتگو ہے۔';

  @override
  String get summaryNotFound => 'خلاصہ نہیں ملا';

  @override
  String get yourDaysJourney => 'آپ کے دن کا سفر';

  @override
  String get highlights => 'اہم نکات';

  @override
  String get unresolvedQuestions => 'حل نہ شدہ سوالات';

  @override
  String get decisions => 'فیصلے';

  @override
  String get learnings => 'سیکھیں';

  @override
  String get autoDeletesAfterThreeDays => '3 دن کے بعد خود کار طریقے سے حذف ہوتا ہے۔';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'علم کے گراف کو کامیابی سے حذف کیا گیا';

  @override
  String get exportStartedMayTakeFewSeconds => 'برآمدگی شروع ہو گئی۔ اس میں کچھ سیکنڈ لگ سکتے ہیں…';

  @override
  String get configureDailySummaryDigest => 'اپنے روزانہ کاموں کا خلاصہ ترتیب دیں';

  @override
  String accessesDataTypes(String dataTypes) {
    return '$dataTypes تک رسائی حاصل کرتا ہے';
  }

  @override
  String triggeredByType(String triggerType) {
    return '$triggerType سے متحرک ہے';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription اور $triggerDescription سے متحرک ہے۔';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return '$triggerDescription سے متحرک ہے۔';
  }

  @override
  String get noSpecificDataAccessConfigured => 'کوئی مخصوص ڈیٹا رسائی ترتیب نہیں دی گئی ہے۔';

  @override
  String get minutes => 'منٹ';

  @override
  String get omiHas => 'Omi کے پاس ہے:';

  @override
  String get premiumMinutesUsed => 'پریمیم منٹ استعمال کیے گئے۔';

  @override
  String get setupOnDevice => 'آن ڈیوائس پر سیٹ اپ کریں';

  @override
  String get forUnlimitedFreeTranscription => 'لامحدود مفت ٹرانسکرپشن کے لیے۔';

  @override
  String premiumMinsLeft(int count) {
    return '$count پریمیم منٹ باقی رہے۔';
  }

  @override
  String get alwaysAvailable => 'ہمیشہ دستیاب۔';

  @override
  String get importHistory => 'درآمد کی تاریخ';

  @override
  String get noImportsYet => 'ابھی کوئی درآمد نہیں';

  @override
  String get selectZipFileToImport => 'درآمد کے لیے .zip فائل منتخب کریں!';

  @override
  String get otherDevicesComingSoon => 'دوسری ڈیوائسز جلد آئیں گی';

  @override
  String get deleteAllLimitlessConversations => 'تمام Limitless کی گفتگو حذف کریں؟';

  @override
  String get deleteAllLimitlessWarning =>
      'Limitless سے درآمد کی گئی تمام گفتگو حذف ہو جائے گی۔ یہ کالعدم نہیں ہو سکتا۔';

  @override
  String deletedLimitlessConversations(int count) {
    return '$count Limitless کی گفتگو حذف کی گئی';
  }

  @override
  String get failedToDeleteConversations => 'گفتگو حذف کرنے میں ناکام';

  @override
  String get deleteImportedData => 'درآمد شدہ ڈیٹا حذف کریں';

  @override
  String get statusPending => 'زیر التوا';

  @override
  String get statusProcessing => 'پروسیسنگ';

  @override
  String get statusCompleted => 'مکمل ہو گیا';

  @override
  String get statusFailed => 'ناکام';

  @override
  String nConversations(int count) {
    return '$count گفتگو';
  }

  @override
  String get pleaseEnterName => 'براہ کرم نام درج کریں';

  @override
  String get nameMustBeBetweenCharacters => 'نام 2 سے 40 حروف کے درمیان ہونا چاہیے';

  @override
  String get deleteSampleQuestion => 'نمونہ حذف کریں؟';

  @override
  String deleteSampleConfirmation(String name) {
    return '$name کا آواز کا نمونہ ہٹا دیا جائے گا۔ یہ کالعدم نہیں ہو سکتا۔';
  }

  @override
  String get confirmDeletion => 'حذف کرنے کی تصدیق کریں';

  @override
  String deletePersonConfirmation(String name) {
    return 'یہ $name کے آواز کے نمونے ہٹا دیتا ہے اور اسے واپس نہیں کیا جا سکتا۔ ماضی کی گفتگوؤں میں ان کے جملے بے نام مقررین بن جاتے ہیں۔';
  }

  @override
  String get howItWorksTitle => 'یہ کیسے کام کرتا ہے؟';

  @override
  String get tapToDelete => 'حذف کرنے کے لیے ٹیپ کریں';

  @override
  String get newTag => 'نیا';

  @override
  String get needHelpChatWithUs => 'مدد درکار ہے؟ ہمارے ساتھ بات کریں';

  @override
  String get localStorageEnabled => 'مقامی اسٹوریج فعال کیا گیا';

  @override
  String get localStorageDisabled => 'مقامی اسٹوریج غیر فعال کیا گیا';

  @override
  String failedToUpdateSettings(String error) {
    return 'ترتیبات اپڈیٹ کرنے میں ناکام: $error';
  }

  @override
  String get privacyNotice => 'رازداری کی نوٹس';

  @override
  String get recordingsMayCaptureOthers =>
      'ریکارڈنگز دوسروں کی آوازیں پکڑ سکتی ہیں۔ فعال کرنے سے پہلے تمام شرکاء سے رضامندی یقینی بنائیں۔';

  @override
  String get enable => 'فعال کریں';

  @override
  String get storeAudioOnPhone => 'آڈیو فون پر رکھیں';

  @override
  String get on => 'آن';

  @override
  String get storeAudioDescription =>
      'حالیہ گفتگوئیں آپ کے فون سے فوراً چلتی ہیں۔ Omi گزشتہ 7 دن کا آڈیو، 2 GB تک، رکھتا ہے اور جو آڈیو ابھی اپ لوڈ نہیں ہوا اسے ہمیشہ رکھتا ہے۔ سب کچھ رکھنے کے لیے ہمیشہ منتخب کریں۔';

  @override
  String get cloudStorageEnabled => 'کلاؤڈ اسٹوریج فعال کیا گیا';

  @override
  String get cloudStorageDisabled => 'کلاؤڈ اسٹوریج غیر فعال کیا گیا';

  @override
  String get enableCloudStorage => 'کلاؤڈ اسٹوریج فعال کریں';

  @override
  String get storeAudioOnCloud => 'کلاؤڈ پر آڈیو محفوظ کریں';

  @override
  String get cloudStorageDialogMessage =>
      'آپ کی حقیقی وقت کی ریکارڈنگز جیسے جیسے آپ بولتے ہیں نجی کلاؤڈ اسٹوریج میں محفوظ کی جائیں گی۔';

  @override
  String get storeAudioCloudDescription =>
      'آپ کے بولتے ہوئے ریکارڈنگز اپ لوڈ کرتا ہے تاکہ آپ بعد میں انہیں دوبارہ چلا سکیں۔';

  @override
  String get downloadingFirmware => 'فرم وئیئر ڈاؤن لوڈ کیا جا رہا ہے';

  @override
  String get installingFirmware => 'فرم وئیئر انسٹال کیا جا رہا ہے';

  @override
  String get firmwareUpdateWarning => 'ایپ بند نہ کریں یا ڈیوائس بند نہ کریں۔ اس سے آپ کی ڈیوائس خراب ہو سکتی ہے۔';

  @override
  String get firmwareUpdated => 'فرم وئیئر اپڈیٹ ہو گیا';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'براہ کرم اپنے $deviceName کو اپ ڈیٹ مکمل کرنے کے لیے دوبارہ شروع کریں۔';
  }

  @override
  String get yourDeviceIsUpToDate => 'آپ کی ڈیوائس اپ ڈیٹ ہے';

  @override
  String get currentVersion => 'موجودہ ورژن';

  @override
  String get latestVersion => 'تازہ ترین ورژن';

  @override
  String get whatsNew => 'کیا نیا ہے';

  @override
  String get installUpdate => 'اپ ڈیٹ انسٹال کریں';

  @override
  String get updateNow => 'اب اپ ڈیٹ کریں';

  @override
  String get updateGuide => 'اپ ڈیٹ گائیڈ';

  @override
  String get checkingForUpdates => 'اپ ڈیٹس کے لیے چیک کیا جا رہا ہے';

  @override
  String get checkingFirmwareVersion => 'فرم وئیئر ورژن چیک کیا جا رہا ہے…';

  @override
  String get firmwareUpdate => 'فرم وئیئر اپ ڈیٹ';

  @override
  String get payments => 'ادائیگیاں';

  @override
  String get connectPaymentMethodInfo =>
      'اپنی ایپس کے لیے ادائیگیاں وصول کرنا شروع کرنے کے لیے نیچے ادائیگی کا طریقہ منسلک کریں۔';

  @override
  String get selectedPaymentMethod => 'منتخب ادائیگی کا طریقہ';

  @override
  String get availablePaymentMethods => 'دستیاب ادائیگی کے طریقے';

  @override
  String get activeStatus => 'فعال';

  @override
  String get connectedStatus => 'منسلک';

  @override
  String get notConnectedStatus => 'منسلک نہیں';

  @override
  String get setActive => 'فعال سیٹ کریں';

  @override
  String get getPaidThroughStripe => 'Stripe کے ذریعے اپنی ایپ کی فروخت کے لیے ادائیگی حاصل کریں';

  @override
  String get monthlyPayouts => 'ماہانہ ادائیگیاں';

  @override
  String get monthlyPayoutsDescription =>
      'جب آپ \$10 کی کمائی حاصل کریں تو براہ راست اپنے اکاؤنٹ میں ماہانہ ادائیگیاں وصول کریں';

  @override
  String get secureAndReliable => 'محفوظ اور قابل اعتماد';

  @override
  String get stripeSecureDescription => 'Stripe آپ کی ایپ کی آمدنی کی محفوظ اور بروقت منتقلی کو یقینی بناتا ہے';

  @override
  String get selectYourCountry => 'اپنا ملک منتخب کریں';

  @override
  String get countrySelectionPermanent => 'آپ کا ملک کا انتخاب مستقل ہے اور بعد میں تبدیل نہیں کیا جا سکتا۔';

  @override
  String get byClickingConnectNow => '\"اب منسلک کریں\" پر کلک کر کے آپ اتفاق کرتے ہیں';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe منسلک اکاؤنٹ معاہدہ';

  @override
  String get errorConnectingToStripe => 'Stripe سے منسلک کرنے میں خرابی! براہ کرم بعد میں دوبارہ کوشش کریں۔';

  @override
  String get connectingYourStripeAccount => 'اپنے Stripe اکاؤنٹ کو منسلک کیا جا رہا ہے';

  @override
  String get stripeOnboardingInstructions =>
      'براہ کرم اپنے براؤزر میں Stripe آن بورڈنگ عمل مکمل کریں۔ یہ صفحہ مکمل ہونے کے بعد خود کار طریقے سے اپڈیٹ ہوگا۔';

  @override
  String get failedTryAgain => 'ناکام؟ دوبارہ کوشش کریں';

  @override
  String get illDoItLater => 'میں بعد میں کروں گا';

  @override
  String get successfullyConnected => 'کامیابی سے منسلک!';

  @override
  String get stripeReadyForPayments =>
      'آپ کا Stripe اکاؤنٹ اب ادائیگیاں وصول کرنے کے لیے تیار ہے۔ آپ اپنی ایپ کی فروخت سے فوری ہی کمانا شروع کر سکتے ہیں۔';

  @override
  String get updateStripeDetails => 'Stripe کی تفصیلات اپڈیٹ کریں';

  @override
  String get errorUpdatingStripeDetails => 'Stripe کی تفصیلات اپڈیٹ کرنے میں خرابی! براہ کرم بعد میں دوبارہ کوشش کریں۔';

  @override
  String get updatePayPal => 'PayPal اپڈیٹ کریں';

  @override
  String get setUpPayPal => 'PayPal سیٹ اپ کریں';

  @override
  String get updatePayPalAccountDetails => 'اپنے PayPal اکاؤنٹ کی تفصیلات اپڈیٹ کریں';

  @override
  String get connectPayPalToReceivePayments => 'ادائیگیاں وصول کرنا شروع کرنے کے لیے اپنے PayPal اکاؤنٹ کو منسلک کریں';

  @override
  String get paypalEmail => 'PayPal کی ای میل';

  @override
  String get paypalMeLink => 'PayPal.me لنک';

  @override
  String get stripeRecommendation =>
      'اگر Stripe آپ کے ملک میں دستیاب ہے تو ہم تیزی اور آسان ادائیگیوں کے لیے اسے استعمال کرنے کی سفارش کرتے ہیں۔';

  @override
  String get updatePayPalDetails => 'PayPal کی تفصیلات اپڈیٹ کریں';

  @override
  String get savePayPalDetails => 'PayPal کی تفصیلات محفوظ کریں';

  @override
  String get pleaseEnterPayPalEmail => 'براہ کرم PayPal کی ای میل درج کریں';

  @override
  String get pleaseEnterPayPalMeLink => 'براہ کرم PayPal.me لنک درج کریں';

  @override
  String get doNotIncludeHttpInLink => 'لنک میں http یا https یا www شامل نہ کریں';

  @override
  String get pleaseEnterValidPayPalMeLink => 'براہ کرم درست PayPal.me لنک درج کریں';

  @override
  String get pleaseEnterValidEmail => 'براہ کرم درست ای میل ایڈریس درج کریں';

  @override
  String get syncingYourRecordings => 'آپ کی ریکارڈنگز سنک کی جا رہی ہیں';

  @override
  String get syncYourRecordings => 'اپنی ریکارڈنگز سنک کریں';

  @override
  String get syncNow => 'اب سنک کریں';

  @override
  String get error => 'خرابی';

  @override
  String get speechSamples => 'صوتی نمونے';

  @override
  String additionalSampleIndex(String index) {
    return 'اضافی نمونہ $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'مدت: $seconds سیکنڈ';
  }

  @override
  String get additionalSpeechSampleRemoved => 'اضافی صوتی نمونہ ہٹایا گیا';

  @override
  String get consentDataMessage =>
      'جاری رکھ کر، آپ کی بات چیت، ریکارڈنگز اور ذاتی معلومات ہمارے سرورز پر محفوظ طریقے سے ذخیرہ کی جائیں گی۔ آپ کی آڈیو ریکارڈنگز اور ٹرانسکرپٹس تھرڈ پارٹی AI سروسز کے ذریعے پراسیس کی جاتی ہیں (بشمول ٹرانسکرپشن کے لیے Deepgram اور تجزیے کے لیے OpenAI) تاکہ آپ کو AI سے چلنے والی بصیرتیں فراہم کی جا سکیں اور ایپ کی تمام خصوصیات کو فعال کیا جا سکے۔';

  @override
  String get tasksEmptyStateMessage => 'ٹاسک بنانے کے لیے گفتگو شروع کریں۔';

  @override
  String get clearChatAction => 'بات کو صاف کریں';

  @override
  String get enableApps => 'ایپس فعال کریں';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'مزید دکھائیں ↓';

  @override
  String get showLess => 'کم دکھائیں ↑';

  @override
  String get loadingYourRecording => 'آپ کی ریکارڈنگ لوڈ ہو رہی ہے…';

  @override
  String get photoDiscardedMessage => 'یہ تصویر اس لیے ہٹا دی گئی کیونکہ یہ نمایاں نہیں تھی۔';

  @override
  String get analyzing => 'تجزیہ کیا جا رہا ہے…';

  @override
  String get searchCountries => 'ممالک تلاش کریں';

  @override
  String get checkingAppleWatch => 'Apple Watch چیک کیا جا رہا ہے…';

  @override
  String get installOmiOnAppleWatch => 'Omi کو اپنے\nApple Watch پر انسٹال کریں';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Omi کے ساتھ اپنے Apple Watch کو استعمال کرنے کے لیے آپ کو پہلے اپنی گھڑی پر Omi ایپ انسٹال کرنی ہوگی۔';

  @override
  String get openOmiOnAppleWatch => 'Omi کو اپنے\nApple Watch پر کھولیں';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Omi ایپ آپ کی Apple Watch پر انسٹال ہے۔ اسے کھولیں اور شروع کرنے کے لیے شروع ٹیپ کریں۔';

  @override
  String get openWatchApp => 'گھڑی کی ایپ کھولیں';

  @override
  String get iveInstalledAndOpenedTheApp => 'میں نے ایپ انسٹال اور کھول دی';

  @override
  String get unableToOpenWatchApp =>
      'اپنے iPhone پر Watch ایپ کھولیں۔ Available Apps میں Omi تلاش کریں اور انسٹال پر ٹیپ کریں۔';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch کامیابی سے منسلک!';

  @override
  String get appleWatchNotReachable =>
      'ہم آپ کی Apple Watch سے کنیکٹ نہیں ہو سکے۔ اپنی واچ پر Omi کھول کر دوبارہ کوشش کریں۔';

  @override
  String errorCheckingConnection(String error) {
    return 'کنکشن چیک کرتے ہوئے خرابی: $error';
  }

  @override
  String get muted => 'خاموش';

  @override
  String get processNow => 'اب پروسیس کریں';

  @override
  String get finishedConversation => 'گفتگو مختتم کر دی؟';

  @override
  String get stopRecordingConfirmation => 'ریکارڈنگ روک کر ابھی گفتگو کا خلاصہ بنائیں؟';

  @override
  String get conversationEndsManually => 'گفتگو صرف دستی طور پر ختم ہوگی۔';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'گفتگو کو $minutes منٹ$suffix خاموشی کے بعد خلاصہ کیا جاتا ہے۔';
  }

  @override
  String get dontAskAgain => 'دوبارہ مت پوچھیں';

  @override
  String get waitingForTranscriptOrPhotos => 'ٹرانسکرپٹ یا تصاویر کا انتظار کیا جا رہا ہے…';

  @override
  String get noSummaryYet => 'ابھی کوئی خلاصہ نہیں';

  @override
  String hints(String text) {
    return 'اشارے: $text';
  }

  @override
  String get testConversationPrompt => 'گفتگو کی ترغیب آزمائیں';

  @override
  String get prompt => 'ترغیب';

  @override
  String get result => 'نتیجہ:';

  @override
  String get compareTranscripts => 'ٹرانسکرپٹس کا موازنہ کریں';

  @override
  String get notHelpful => 'مفید نہیں';

  @override
  String get exportTasksWithOneTap => 'ایک ٹیپ سے کام کی چیزیں برآمد کریں!';

  @override
  String get inProgress => 'جاری ہے';

  @override
  String get photos => 'تصاویر';

  @override
  String get rawData => 'خام ڈیٹا';

  @override
  String get content => 'مواد';

  @override
  String get noSummary => 'کوئی خلاصہ نہیں';

  @override
  String get updateOmiFirmware => 'Omi فرم وئیئر اپڈیٹ کریں';

  @override
  String get anErrorOccurredTryAgain => 'ایک خرابی ہو گئی۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get welcomeBackSimple => 'دوبارہ خوش آمدید';

  @override
  String get addVocabularyDescription => 'وہ الفاظ شامل کریں جو Omi کو ٹرانسکرپشن کے دوران شناخت کرنی چاہیے۔';

  @override
  String get enterWordsCommaSeparated => 'الفاظ درج کریں (کوما سے الگ)';

  @override
  String get whenToReceiveDailySummary => 'اپنے روزانہ خلاصے کو کب وصول کریں';

  @override
  String get checkingNextSevenDays => 'اگلے 7 دن چیک کیے جا رہے ہیں';

  @override
  String failedToDeleteError(String error) {
    return 'حذف کرنے میں ناکام: $error';
  }

  @override
  String get developerApiKeys => 'ڈیولپر API کلیدیں';

  @override
  String get noApiKeysCreateOne => 'کوئی API کلیدی نہیں۔ شروع کرنے کے لیے ایک بنائیں۔';

  @override
  String get commandRequired => '⌘ درکار ہے';

  @override
  String get spaceKey => 'اسپیس';

  @override
  String loadMoreRemaining(String count) {
    return 'مزید لوڈ کریں ($count باقی)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'اہم $percentile% صارف';
  }

  @override
  String get wrappedMinutes => 'منٹ';

  @override
  String get wrappedConversations => 'گفتگو';

  @override
  String get wrappedDaysActive => 'فعال دن';

  @override
  String get wrappedYouTalkedAbout => 'آپ نے اس کے بارے میں بات کی';

  @override
  String get wrappedActionItems => 'کام';

  @override
  String get wrappedTasksCreated => 'کام بنائے گئے';

  @override
  String get wrappedCompleted => 'مکمل';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% مکمل شدگی کی شرح';
  }

  @override
  String get wrappedYourTopDays => 'آپ کے بہترین دن';

  @override
  String get wrappedBestMoments => 'بہترین لمحے';

  @override
  String get wrappedMyBuddies => 'میرے دوست';

  @override
  String get wrappedCouldntStopTalkingAbout => 'اس کے بارے میں بات کرنا رک نہیں سکے';

  @override
  String get wrappedShow => 'شو';

  @override
  String get wrappedMovie => 'فلم';

  @override
  String get wrappedBook => 'کتاب';

  @override
  String get wrappedCelebrity => 'سیلیبرٹی';

  @override
  String get wrappedFood => 'کھانا';

  @override
  String get wrappedMovieRecs => 'دوستوں کے لیے فلم کی سفارشیں';

  @override
  String get wrappedBiggest => 'سب سے بڑا';

  @override
  String get wrappedStruggle => 'جدوجہد';

  @override
  String get wrappedButYouPushedThrough => 'لیکن آپ نے اسے آگے بڑھایا 💪';

  @override
  String get wrappedWin => 'جیت';

  @override
  String get wrappedYouDidIt => 'آپ نے کیا! 🎉';

  @override
  String get wrappedTopPhrases => 'اہم 5 فقرے';

  @override
  String get wrappedMins => 'منٹ';

  @override
  String get wrappedConvos => 'گفتگو';

  @override
  String get wrappedDays => 'دن';

  @override
  String get wrappedMyBuddiesLabel => 'میرے دوست';

  @override
  String get wrappedObsessionsLabel => 'پریشانی';

  @override
  String get wrappedStruggleLabel => 'جدوجہد';

  @override
  String get wrappedWinLabel => 'جیت';

  @override
  String get wrappedTopPhrasesLabel => 'اہم فقرے';

  @override
  String get wrappedLetsHitRewind => 'آئیے اپنے کی ریونڈ بجائیں';

  @override
  String get wrappedGenerateMyWrapped => 'میرا Wrapped بنائیں';

  @override
  String get wrappedProcessingDefault => 'پروسیس کیا جا رہا ہے…';

  @override
  String get wrappedCreatingYourStory => 'آپ کی\n2025 کی کہانی بنائی جا رہی ہے…';

  @override
  String get wrappedSomethingWentWrong => 'کچھ\nغلط ہوگیا';

  @override
  String get wrappedAnErrorOccurred => 'ایک خرابی ہو گئی';

  @override
  String get wrappedTryAgain => 'دوبارہ کوشش کریں';

  @override
  String get wrappedNoDataAvailable => 'کوئی ڈیٹا دستیاب نہیں';

  @override
  String get wrappedOmiLifeRecap => 'Omi کے ساتھ زندگی کا خلاصہ';

  @override
  String get wrappedSwipeUpToBegin => 'شروع کرنے کے لیے اوپر سوائپ کریں';

  @override
  String get wrappedShareText => 'میرا 2025، Omi کی یاد میں ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'شیئر کرنے میں ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get wrappedFailedToStartGeneration => 'تخلیق شروع کرنے میں ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get wrappedStarting => 'شروع ہو رہا ہے…';

  @override
  String get wrappedShare => 'شیئر کریں';

  @override
  String get wrappedShareYourWrapped => 'اپنا Wrapped شیئر کریں';

  @override
  String get wrappedMy2025 => 'میرا 2025';

  @override
  String get wrappedRememberedByOmi => 'Omi کی یاد میں';

  @override
  String get wrappedMostFunDay => 'سب سے زیادہ مزہ';

  @override
  String get wrappedMostProductiveDay => 'سب سے زیادہ پروڈکٹو';

  @override
  String get wrappedMostIntenseDay => 'سب سے زیادہ شدید';

  @override
  String get wrappedFunniestMoment => 'سب سے مضحکہ';

  @override
  String get wrappedMostCringeMoment => 'سب سے زیادہ شرمناک';

  @override
  String get wrappedMinutesLabel => 'منٹ';

  @override
  String get wrappedConversationsLabel => 'گفتگو';

  @override
  String get wrappedDaysActiveLabel => 'فعال دن';

  @override
  String get wrappedTasksGenerated => 'کام بنائے گئے';

  @override
  String get wrappedTasksCompleted => 'کام مکمل کیے گئے';

  @override
  String get wrappedTopFivePhrases => 'اہم 5 فقرے';

  @override
  String get wrappedAGreatDay => 'ایک بہترین دن';

  @override
  String get wrappedGettingItDone => 'اسے مکمل کرنا';

  @override
  String get wrappedAChallenge => 'ایک چیلنج';

  @override
  String get wrappedAHilariousMoment => 'ایک مضحکہ خیز لمحہ';

  @override
  String get wrappedThatAwkwardMoment => 'وہ شرمناک لمحہ';

  @override
  String get wrappedYouHadFunnyMoments => 'آپ کے پاس اس سال کچھ مضحکہ خیز لمحے تھے!';

  @override
  String get wrappedWeveAllBeenThere => 'ہم سب وہاں گئے ہیں!';

  @override
  String get wrappedFriend => 'دوست';

  @override
  String get wrappedYourBuddy => 'آپ کا ساتھی!';

  @override
  String get wrappedNotMentioned => 'ذکر نہیں کیا گیا';

  @override
  String get wrappedTheHardPart => 'مشکل حصہ';

  @override
  String get wrappedPersonalGrowth => 'ذاتی ترقی';

  @override
  String get wrappedFunDay => 'مزہ';

  @override
  String get wrappedProductiveDay => 'پروڈکٹو';

  @override
  String get wrappedIntenseDay => 'شدید';

  @override
  String get wrappedFunnyMomentTitle => 'مضحکہ خیز لمحہ';

  @override
  String get wrappedCringeMomentTitle => 'شرمناک لمحہ';

  @override
  String get wrappedYouTalkedAboutBadge => 'آپ نے اس کے بارے میں بات کی';

  @override
  String get wrappedCompletedLabel => 'مکمل';

  @override
  String get wrappedMyBuddiesCard => 'میرے دوست';

  @override
  String get wrappedBuddiesLabel => 'دوست';

  @override
  String get wrappedObsessionsLabelUpper => 'پریشانی';

  @override
  String get wrappedStruggleLabelUpper => 'جدوجہد';

  @override
  String get wrappedWinLabelUpper => 'جیت';

  @override
  String get wrappedTopPhrasesLabelUpper => 'اہم فقرے';

  @override
  String get wrappedYourHeader => 'آپ کا';

  @override
  String get wrappedTopDaysHeader => 'بہترین دن';

  @override
  String get wrappedYourTopDaysBadge => 'آپ کے بہترین دن';

  @override
  String get wrappedBestHeader => 'بہترین';

  @override
  String get wrappedMomentsHeader => 'لمحے';

  @override
  String get wrappedBestMomentsBadge => 'بہترین لمحے';

  @override
  String get wrappedBiggestHeader => 'سب سے بڑا';

  @override
  String get wrappedStruggleHeader => 'جدوجہد';

  @override
  String get wrappedWinHeader => 'جیت';

  @override
  String get wrappedButYouPushedThroughEmoji => 'لیکن آپ نے اسے آگے بڑھایا 💪';

  @override
  String get wrappedYouDidItEmoji => 'آپ نے کیا! 🎉';

  @override
  String get wrappedHours => 'گھنٹے';

  @override
  String get wrappedActions => 'کام';

  @override
  String get multipleSpeakersDetected => 'متعدد اسپیکرز شناخت کیے گئے';

  @override
  String get multipleSpeakersDescription =>
      'ایسا لگتا ہے کہ ریکارڈنگ میں متعدد اسپیکرز ہیں۔ براہ کرم یقینی بنائیں کہ آپ خاموش جگہ میں ہیں اور دوبارہ کوشش کریں۔';

  @override
  String get invalidRecordingDetected => 'غلط ریکارڈنگ شناخت کی گئی';

  @override
  String get notEnoughSpeechDescription => 'کافی تقریر کی شناخت نہیں ہے۔ براہ کرم مزید بولیں اور دوبارہ کوشش کریں۔';

  @override
  String get speechDurationDescription => 'براہ کرم یقینی بنائیں کہ آپ کم از کم 5 سیکنڈ اور 90 سے زیادہ نہ بولیں۔';

  @override
  String get connectionLostDescription =>
      'کنکشن میں خلل پڑا۔ براہ کرم اپنی انٹرنیٹ کنکشن کی جانچ کریں اور دوبارہ کوشش کریں۔';

  @override
  String get howToTakeGoodSample => 'اچھا نمونہ کیسے لیں؟';

  @override
  String get goodSampleInstructions =>
      '1. یقینی بنائیں کہ آپ کسی خاموش جگہ میں ہیں۔\n2. واضح طور سے اور قدرتی انداز میں بولیں۔\n3. یقینی بنائیں کہ آپ کا ڈیوائس اپنی قدرتی پوزیشن میں، آپ کی گردن پر ہے۔\n\nایک بار بننے کے بعد، آپ اسے ہمیشہ بہتر بنا سکتے ہیں یا دوبارہ کر سکتے ہیں۔';

  @override
  String get noDeviceConnectedUseMic => 'کوئی ڈیوائس متصل نہیں۔ فون مائیکروفون استعمال کیا جائے گا۔';

  @override
  String get doItAgain => 'دوبارہ کریں';

  @override
  String get listenToSpeechProfile => 'میرا سپیچ پروفائل سنیں ➡️';

  @override
  String get recognizingOthers => 'دوسروں کو پہچاننا 👀';

  @override
  String get keepGoingGreat => 'جاری رکھیں، آپ بہترین کر رہے ہیں';

  @override
  String get somethingWentWrongTryAgain => 'کچھ غلط ہو گیا! براہ کرم بعد میں دوبارہ کوشش کریں۔';

  @override
  String get uploadingVoiceProfile => 'آپ کا وائس پروفائل اپ لوڈ کیا جا رہا ہے….';

  @override
  String get memorizingYourVoice => 'آپ کی آواز یاد کی جا رہی ہے…';

  @override
  String get personalizingExperience => 'آپ کے تجربے کو ذاتی بنایا جا رہا ہے…';

  @override
  String get keepSpeakingUntil100 => '100% تک پہنچنے تک بولتے رہیں۔';

  @override
  String get greatJobAlmostThere => 'بہترین کام، آپ تقریباً وہاں ہیں';

  @override
  String get soCloseJustLittleMore => 'بہت قریب، صرف تھوڑا سا مزید';

  @override
  String get notificationFrequency => 'اطلاع کی تعداد';

  @override
  String get controlNotificationFrequency => 'یہ کنٹرول کریں کہ Omi آپ کو کتنی بار فعال طریقے سے مطلع کرتا ہے۔';

  @override
  String get yourScore => 'آپ کا سکور';

  @override
  String get dailyScoreBreakdown => 'روزانہ سکور کی تفصیل';

  @override
  String get todaysScore => 'آج کا سکور';

  @override
  String get tasksCompleted => 'مکمل شدہ کام';

  @override
  String get completionRate => 'مکمل کرنے کی شرح';

  @override
  String get howItWorks => 'یہ کیسے کام کرتا ہے';

  @override
  String get dailyScoreExplanation =>
      'آپ کا روزانہ سکور کام مکمل کرنے پر مبنی ہے۔ اپنا سکور بہتر بنانے کے لیے اپنے کام مکمل کریں!';

  @override
  String get notificationFrequencyDescription =>
      'یہ کنٹرول کریں کہ Omi آپ کو کتنی بار فعال طریقے سے مطلع کرتا ہے اور یاد دہانی دیتا ہے۔';

  @override
  String get sliderOff => 'بند';

  @override
  String get sliderMax => 'زیادہ سے زیادہ';

  @override
  String summaryGeneratedFor(String date) {
    return '$date کے لیے خلاصہ تیار کیا گیا';
  }

  @override
  String get failedToGenerateSummary => 'خلاصہ تیار کرنے میں ناکام۔ یقینی بنائیں کہ آپ کے پاس اس دن کے لیے بات چیت ہے۔';

  @override
  String get recap => 'خلاصہ';

  @override
  String deleteQuoted(String name) {
    return '\"$name\" حذف کریں';
  }

  @override
  String moveConversationsTo(int count) {
    return '$count بات چیت یہاں منتقل کریں:';
  }

  @override
  String get noFolder => 'کوئی فولڈر نہیں';

  @override
  String get removeFromAllFolders => 'تمام فولڈرز سے ہٹائیں';

  @override
  String get searchAppsPlaceholder => '1500+ ایپس تلاش کریں';

  @override
  String get filters => 'فلٹرز';

  @override
  String get frequencyOff => 'بند';

  @override
  String get frequencyMinimal => 'کم سے کم';

  @override
  String get frequencyLow => 'کم';

  @override
  String get frequencyBalanced => 'متوازن';

  @override
  String get frequencyHigh => 'زیادہ';

  @override
  String get frequencyMaximum => 'زیادہ سے زیادہ';

  @override
  String get frequencyDescOff => 'کوئی فعال اطلاعات نہیں';

  @override
  String get frequencyDescMinimal => 'صرف فوری باتیں، تقریباً روزانہ 1–3';

  @override
  String get frequencyDescLow => 'صرف اہم باتیں، تقریباً روزانہ 3–5';

  @override
  String get frequencyDescBalanced => 'مفید تجاویز، تقریباً روزانہ 5–8';

  @override
  String get frequencyDescHigh => 'زیادہ تجاویز، تقریباً روزانہ 6–9';

  @override
  String get frequencyDescMaximum => 'ہر مفید ربط، روزانہ 9 تک';

  @override
  String get clearChatQuestion => 'چیٹ صاف کریں؟';

  @override
  String get syncingMessages => 'سرور کے ساتھ پیغامات کو ہم آہنگ کیا جا رہا ہے…';

  @override
  String get chatAppsTitle => 'چیٹ ایپس';

  @override
  String get selectApp => 'ایپ منتخب کریں';

  @override
  String get noChatAppsEnabled => 'کوئی چیٹ ایپ فعال نہیں۔\n\"ایپس فعال کریں\" پر ٹیپ کریں کچھ شامل کرنے کے لیے۔';

  @override
  String get disable => 'غیر فعال کریں';

  @override
  String get photoLibrary => 'فوٹو لائبریری';

  @override
  String get chooseFile => 'فائل منتخب کریں';

  @override
  String get connectAiAssistantsToYourData => 'AI معاونین کو اپنے ڈیٹا سے منسلک کریں';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'ہوم پیج پر اپنے ذاتی اہداف کو ٹریک کریں';

  @override
  String get deleteRecording => 'ریکارڈنگ حذف کریں';

  @override
  String get thisCannotBeUndone => 'یہ کالعدم نہیں ہو سکتا۔';

  @override
  String get sdCard => 'SD کارڈ';

  @override
  String get fromSd => 'SD سے';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'ہم آہنگ کیا جا رہا ہے';

  @override
  String get failedStatus => 'ناکام';

  @override
  String etaLabel(String time) {
    return 'تخمینہ: $time';
  }

  @override
  String get phone => 'فون';

  @override
  String get cancelSync => 'ہم آہنگی منسوخ کریں';

  @override
  String get cancelSyncMessage => 'پہلے سے ڈاؤن لوڈ شدہ ڈیٹا محفوظ ہوگا۔ آپ بعد میں شروع کر سکتے ہیں۔';

  @override
  String get syncCancelled => 'ہم آہنگی منسوخ کر دی گئی';

  @override
  String get deleteProcessedFiles => 'پروسیس شدہ فائلیں حذف کریں';

  @override
  String get processedFilesDeleted => 'پروسیس شدہ فائلیں حذف کر دی گئیں';

  @override
  String get deviceNotResponding => 'ڈیوائس نے جواب نہیں دیا۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get sdCardProcessing => 'SD کارڈ پروسیسنگ';

  @override
  String sdCardProcessingMessage(int count) {
    return '$count ریکارڈنگ پروسیس کی جا رہی ہے۔ فائلیں بعد میں SD کارڈ سے ہٹا دی جائیں گی۔';
  }

  @override
  String get process => 'پروسیس کریں';

  @override
  String get processingFailed => 'پروسیسنگ ناکام';

  @override
  String get downloadingFromSdCard => 'SD کارڈ سے ڈاؤن لوڈ کیا جا رہا ہے';

  @override
  String conversationsCreated(int count) {
    return '$count بات چیت بنائی گئی';
  }

  @override
  String get internetRequired => 'انٹرنیٹ درکار ہے';

  @override
  String get processAudio => 'آڈیو پروسیس کریں';

  @override
  String get start => 'شروع کریں';

  @override
  String get noRecordings => 'کوئی ریکارڈنگ نہیں';

  @override
  String get audioFromOmiWillAppearHere => 'آپ کے Omi ڈیوائس سے آڈیو یہاں ظاہر ہوگی';

  @override
  String get deleteProcessed => 'پروسیس شدہ حذف کریں';

  @override
  String get tryDifferentFilter => 'مختلف فلٹر آزمائیں';

  @override
  String get recordings => 'ریکارڈنگز';

  @override
  String get enableRemindersAccess =>
      'Apple Reminders استعمال کرنے کے لیے براہ کرم سیٹنگز میں Reminders رسائی فعال کریں';

  @override
  String todayAtTime(String time) {
    return 'آج $time کو';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'کل $time کو';
  }

  @override
  String get lessThanAMinute => 'ایک منٹ سے کم';

  @override
  String estimatedMinutes(int count) {
    return '~$count منٹ';
  }

  @override
  String estimatedHours(int count) {
    return '~$count گھنٹے';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'تخمینہ: $time باقی';
  }

  @override
  String get summarizingConversation => 'بات چیت کو خلاصہ کیا جا رہا ہے…\nاس میں چند سیکنڈ لگ سکتے ہیں';

  @override
  String get resummarizingConversation => 'بات چیت کو دوبارہ خلاصہ کیا جا رہا ہے…\nاس میں چند سیکنڈ لگ سکتے ہیں';

  @override
  String get nothingInterestingRetry => 'کچھ دلچسپ نہیں ملا،\nکیا آپ دوبارہ کوشش کرنا چاہتے ہیں؟';

  @override
  String get noSummaryForConversation => 'اس بات چیت کے لیے کوئی خلاصہ دستیاب نہیں۔';

  @override
  String get unknownLocation => 'نامعلوم مقام';

  @override
  String get couldNotLoadMap => 'نقشہ لوڈ نہیں کر سکا';

  @override
  String get triggerConversationIntegration => 'بات چیت بنائی گئی انٹیگریشن کو ٹریگر کریں';

  @override
  String get webhookUrlNotSet => 'ویب ہک URL سیٹ نہیں ہے';

  @override
  String get setWebhookUrlInSettings =>
      'براہ کرم اس خصوصیت کو استعمال کرنے کے لیے ڈیولپر سیٹنگز میں ویب ہک URL سیٹ کریں۔';

  @override
  String get sendWebUrl => 'ویب URL بھیجیں';

  @override
  String get sendTranscript => 'ٹرانسکرپٹ بھیجیں';

  @override
  String get sendSummary => 'خلاصہ بھیجیں';

  @override
  String get debugModeDetected => 'ڈیبگ موڈ دریافت ہوا';

  @override
  String get performanceReduced => 'کارکردگی میں 5-10 گنا کمی۔ Release موڈ استعمال کریں۔';

  @override
  String autoClosingInSeconds(int seconds) {
    return '${seconds}s میں خودکار طور پر بند ہو رہا ہے';
  }

  @override
  String get modelRequired => 'ماڈل درکار ہے';

  @override
  String get downloadWhisperModel => 'براہ کرم محفوظ کرنے سے پہلے ایک Whisper ماڈل ڈاؤن لوڈ کریں۔';

  @override
  String get deviceNotCompatible => 'ڈیوائس مطابقت نہیں رکھتا';

  @override
  String get deviceRequirements => 'آپ کا ڈیوائس On-Device ٹرانسکریپشن کی ضروریات پوری نہیں کرتا۔';

  @override
  String get willLikelyCrash => 'یہ فعال کرنے سے ایپ شاید کریش ہو جائے یا فریز ہو جائے۔';

  @override
  String get transcriptionSlowerLessAccurate => 'ٹرانسکریپشن نمایاں طور پر سست ہوگی اور کم درست ہوگی۔';

  @override
  String get proceedAnyway => 'بہرحال آگے بڑھیں';

  @override
  String get olderDeviceDetected => 'پرانا ڈیوائس دریافت ہوا';

  @override
  String get onDeviceSlower => 'On-device ٹرانسکریپشن اس ڈیوائس پر سست ہو سکتی ہے۔';

  @override
  String get batteryUsageHigher => 'بیٹری کا استعمال کلاؤڈ ٹرانسکریپشن سے زیادہ ہوگا۔';

  @override
  String get considerOmiCloud => 'بہتر کارکردگی کے لیے Omi Cloud استعمال کرنے پر غور کریں۔';

  @override
  String get highResourceUsage => 'زیادہ وسائل کا استعمال';

  @override
  String get onDeviceIntensive => 'On-Device ٹرانسکریپشن حسابی لحاظ سے شدید ہے۔';

  @override
  String get batteryDrainIncrease => 'بیٹری کی ڈرین میں نمایاں اضافہ ہوگا۔';

  @override
  String get deviceMayWarmUp => 'طویل استعمال کے دوران ڈیوائس گرم ہو سکتا ہے۔';

  @override
  String get speedAccuracyLower => 'رفتار اور درستگی کلاؤڈ ماڈلز سے کم ہو سکتی ہے۔';

  @override
  String get cloudProvider => 'کلاؤڈ فراہم کنندہ';

  @override
  String get viewUsage => 'استعمال دیکھیں';

  @override
  String get localProcessingInfo =>
      'آڈیو مقامی طور پر پروسیس کیا جاتا ہے۔ آف لائن کام کرتا ہے، زیادہ نجی، لیکن زیادہ بیٹری استعمال کرتا ہے۔';

  @override
  String get model => 'ماڈل';

  @override
  String get performanceWarning => 'کارکردگی انتباہ';

  @override
  String get largeModelWarning =>
      'یہ ماڈل بڑا ہے اور موبائل ڈیوائسز پر ایپ کو کریش کر سکتا ہے یا بہت سست چل سکتا ہے۔\n\n\"small\" یا \"base\" کی سفارش کی جاتی ہے۔';

  @override
  String get usingNativeIosSpeech => 'Native iOS Speech Recognition استعمال کیا جا رہا ہے';

  @override
  String get noModelDownloadRequired =>
      'آپ کے ڈیوائس کے native speech engine کا استعمال کیا جائے گا۔ کوئی ماڈل ڈاؤن لوڈ درکار نہیں۔';

  @override
  String get modelReady => 'ماڈل تیار ہے';

  @override
  String get redownload => 'دوبارہ ڈاؤن لوڈ کریں';

  @override
  String get doNotCloseApp => 'براہ کرم ایپ بند نہ کریں۔';

  @override
  String get downloading => 'ڈاؤن لوڈ کیا جا رہا ہے…';

  @override
  String get downloadModel => 'ماڈل ڈاؤن لوڈ کریں';

  @override
  String estimatedSize(String size) {
    return 'تخمینہ حجم: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'دستیاب جگہ: $space';
  }

  @override
  String get notEnoughSpace => 'انتباہ: کافی جگہ نہیں!';

  @override
  String get download => 'ڈاؤن لوڈ کریں';

  @override
  String downloadError(String error) {
    return 'ڈاؤن لوڈ خرابی: $error';
  }

  @override
  String get cancelled => 'منسوخ کیا گیا';

  @override
  String get deviceNotCompatibleTitle => 'ڈیوائس مطابقت نہیں رکھتا';

  @override
  String get deviceNotMeetRequirements => 'آپ کا ڈیوائس On-Device ٹرانسکریپشن کی ضروریات پوری نہیں کرتا۔';

  @override
  String get transcriptionSlowerOnDevice => 'On-device ٹرانسکریپشن اس ڈیوائس پر سست ہو سکتی ہے۔';

  @override
  String get computationallyIntensive => 'On-Device ٹرانسکریپشن حسابی لحاظ سے شدید ہے۔';

  @override
  String get batteryDrainSignificantly => 'بیٹری کی ڈرین میں نمایاں اضافہ ہوگا۔';

  @override
  String get audioProcessedLocally =>
      'آڈیو مقامی طور پر پروسیس کیا جاتا ہے۔ آف لائن کام کرتا ہے، زیادہ نجی، لیکن زیادہ بیٹری استعمال کرتا ہے۔';

  @override
  String get languageLabel => 'زبان';

  @override
  String get modelLabel => 'ماڈل';

  @override
  String get modelTooLargeWarning =>
      'یہ ماڈل بڑا ہے اور موبائل ڈیوائسز پر ایپ کو کریش کر سکتا ہے یا بہت سست چل سکتا ہے۔\n\n\"small\" یا \"base\" کی سفارش کی جاتی ہے۔';

  @override
  String get nativeEngineNoDownload =>
      'آپ کے ڈیوائس کے native speech engine کا استعمال کیا جائے گا۔ کوئی ماڈل ڈاؤن لوڈ درکار نہیں۔';

  @override
  String modelReadyWithName(String model) {
    return 'ماڈل تیار ہے ($model)';
  }

  @override
  String get reDownload => 'دوبارہ ڈاؤن لوڈ کریں';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return '$model ڈاؤن لوڈ کیا جا رہا ہے: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return '$model تیار کیا جا رہا ہے…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'ڈاؤن لوڈ خرابی: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'تخمینہ حجم: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'دستیاب جگہ: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Omi کی لائیو ٹرانسکرپشن ریئل ٹائم گفتگو کے لیے بنائی گئی ہے اور بتاتی ہے کہ کس نے کیا کہا۔';

  @override
  String get reset => 'دوبارہ سیٹ کریں';

  @override
  String get useTemplateFrom => 'اس سے ٹیمپلیٹ استعمال کریں';

  @override
  String get selectProviderTemplate => 'ایک فراہم کنندہ ٹیمپلیٹ منتخب کریں…';

  @override
  String get quicklyPopulateResponse => 'معروف فراہم کنندہ کے جواب کی شکل سے تیزی سے بھریں';

  @override
  String get quicklyPopulateRequest => 'معروف فراہم کنندہ کی درخواست کی شکل سے تیزی سے بھریں';

  @override
  String get invalidJsonError => 'غلط JSON';

  @override
  String downloadModelWithName(String model) {
    return 'ماڈل ڈاؤن لوڈ کریں ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'ماڈل: $model';
  }

  @override
  String get device => 'ڈیوائس';

  @override
  String get chatAssistantsTitle => 'چیٹ معاونین';

  @override
  String get permissionReadConversations => 'بات چیت پڑھیں';

  @override
  String get permissionReadMemories => 'یادیں پڑھیں';

  @override
  String get permissionReadTasks => 'کام پڑھیں';

  @override
  String get permissionCreateConversations => 'بات چیت بنائیں';

  @override
  String get permissionCreateMemories => 'یادیں بنائیں';

  @override
  String get permissionTypeAccess => 'رسائی';

  @override
  String get permissionTypeCreate => 'بنائیں';

  @override
  String get permissionTypeTrigger => 'ٹریگر';

  @override
  String get permissionDescReadConversations => 'یہ ایپ آپ کی بات چیت تک رسائی حاصل کر سکتی ہے۔';

  @override
  String get permissionDescReadMemories => 'یہ ایپ آپ کی یادوں تک رسائی حاصل کر سکتی ہے۔';

  @override
  String get permissionDescReadTasks => 'یہ ایپ آپ کے کام تک رسائی حاصل کر سکتی ہے۔';

  @override
  String get permissionDescCreateConversations => 'یہ ایپ نئی بات چیت بنا سکتی ہے۔';

  @override
  String get permissionDescCreateMemories => 'یہ ایپ نئی یادیں بنا سکتی ہے۔';

  @override
  String get realtimeListening => 'Real-time Listening';

  @override
  String get setupCompleted => 'مکمل';

  @override
  String get pleaseSelectRating => 'براہ کرم ایک درجہ بندی منتخب کریں';

  @override
  String get writeReviewOptional => 'ایک جائزہ لکھیں (اختیاری)';

  @override
  String get setupQuestionsIntro => 'کچھ سوالات کے جوابات دے کر Omi کو بہتر بنانے میں ہماری مدد کریں۔  🫶 💜';

  @override
  String get setupQuestionProfession => '1. آپ کیا کرتے ہیں؟';

  @override
  String get setupQuestionUsage => '2. آپ اپنے Omi کو کہاں استعمال کرنے کا منصوبہ بناتے ہیں؟';

  @override
  String get setupQuestionAge => '3. آپ کی عمر کی حد کیا ہے؟';

  @override
  String get setupAnswerAllQuestions => 'آپ نے ابھی تک تمام سوالات کا جواب نہیں دیا! 🥺';

  @override
  String get setupSkipHelp => 'چھوڑ دیں، میں مدد نہیں کرنا چاہتا :C';

  @override
  String get professionEntrepreneur => 'سرمایہ کار';

  @override
  String get professionSoftwareEngineer => 'سافٹ ویئر انجینئر';

  @override
  String get professionProductManager => 'پروڈکٹ منیجر';

  @override
  String get professionExecutive => 'ایگزیکٹو';

  @override
  String get professionSales => 'فروخت';

  @override
  String get professionStudent => 'طالب علم';

  @override
  String get usageAtWork => 'کام میں';

  @override
  String get usageIrlEvents => 'IRL ایونٹس';

  @override
  String get usageOnline => 'آن لائن';

  @override
  String get usageSocialSettings => 'سماجی ترتیبات میں';

  @override
  String get usageEverywhere => 'ہر جگہ';

  @override
  String get customBackendUrlTitle => 'کسٹم Backend URL';

  @override
  String get backendUrlLabel => 'Backend URL';

  @override
  String get saveUrlButton => 'URL محفوظ کریں';

  @override
  String get enterBackendUrlError => 'براہ کرم backend URL درج کریں';

  @override
  String get urlMustEndWithSlashError => 'URL کو \"/\" کے ساتھ ختم ہونا چاہیے';

  @override
  String get invalidUrlError => 'براہ کرم ایک درست URL درج کریں';

  @override
  String get backendUrlSavedSuccess => 'Backend URL کامیابی سے محفوظ ہوگیا!';

  @override
  String get signInTitle => 'سائن ان کریں';

  @override
  String get signInButton => 'سائن ان کریں';

  @override
  String get enterEmailError => 'براہ کرم اپنی ای میل درج کریں';

  @override
  String get invalidEmailError => 'براہ کرم ایک درست ای میل درج کریں';

  @override
  String get enterPasswordError => 'براہ کرم اپنا پاس ورڈ درج کریں';

  @override
  String get passwordMinLengthError => 'پاس ورڈ کم از کم 8 حروف طویل ہونا چاہیے';

  @override
  String get signInSuccess => 'سائن ان کامیاب!';

  @override
  String get alreadyHaveAccountLogin => 'پہلے سے اکاؤنٹ ہے؟ لاگ ان کریں';

  @override
  String get emailLabel => 'ای میل';

  @override
  String get passwordLabel => 'پاس ورڈ';

  @override
  String get createAccountTitle => 'اکاؤنٹ بنائیں';

  @override
  String get nameLabel => 'نام';

  @override
  String get repeatPasswordLabel => 'پاس ورڈ دہرائیں';

  @override
  String get signUpButton => 'سائن اپ کریں';

  @override
  String get enterNameError => 'براہ کرم اپنا نام درج کریں';

  @override
  String get passwordsDoNotMatch => 'پاس ورڈز ملتے نہیں ہیں';

  @override
  String get signUpSuccess => 'سائن اپ کامیاب!';

  @override
  String get loadingKnowledgeGraph => 'Knowledge Graph لوڈ کیا جا رہا ہے…';

  @override
  String get noKnowledgeGraphYet => 'ابھی کوئی knowledge graph نہیں';

  @override
  String get buildingKnowledgeGraphFromMemories => 'یادوں سے آپ کا knowledge graph بنایا جا رہا ہے…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'جیسے ہی آپ نئی یادیں بنائیں گے آپ کا knowledge graph خود بخود بنایا جائے گا۔';

  @override
  String get buildGraphButton => 'گراف بنائیں';

  @override
  String get checkOutMyMemoryGraph => 'میرا memory graph دیکھیں!';

  @override
  String get getButton => 'حاصل کریں';

  @override
  String openingApp(String appName) {
    return '$appName کھولا جا رہا ہے…';
  }

  @override
  String get writeSomething => 'کچھ لکھیں';

  @override
  String get submitReply => 'جواب جمع کریں';

  @override
  String get editYourReply => 'اپنا جواب ترمیم کریں';

  @override
  String get replyToReview => 'جائزے کا جواب دیں';

  @override
  String get rateAndReviewThisApp => 'اس ایپ کو ریٹ اور جائزہ لیں';

  @override
  String get noChangesInReview => 'جائزے میں کوئی تبدیلی نہیں ہے۔';

  @override
  String get cantRateWithoutInternet => 'انٹرنیٹ کنکشن کے بغیر ایپ کو ریٹ نہیں کر سکتے۔';

  @override
  String get appAnalytics => 'ایپ تجزیات';

  @override
  String get learnMoreLink => 'مزید جانیں';

  @override
  String get moneyEarned => 'کمائی ہوئی رقم';

  @override
  String get writeYourReply => 'اپنا جواب لکھیں…';

  @override
  String get replySentSuccessfully => 'جواب کامیابی سے بھیجا گیا';

  @override
  String failedToSendReply(String error) {
    return 'جواب بھیجنے میں ناکام: $error';
  }

  @override
  String get send => 'بھیجیں';

  @override
  String starFilter(int count) {
    return '$count سٹار';
  }

  @override
  String get noReviewsFound => 'کوئی جائزہ نہیں ملا';

  @override
  String get editReply => 'جواب ترمیم کریں';

  @override
  String get reply => 'جواب دیں';

  @override
  String starFilterLabel(int count) {
    return '$count سٹار';
  }

  @override
  String get sharePublicLink => 'عوامی لنک شیئر کریں';

  @override
  String get connectedKnowledgeData => 'منسلک Knowledge ڈیٹا';

  @override
  String get enterName => 'نام درج کریں';

  @override
  String get goal => 'مقصد';

  @override
  String get tapToTrackThisGoal => 'اس مقصد کو ٹریک کرنے کے لیے ٹیپ کریں';

  @override
  String get tapToSetAGoal => 'مقصد سیٹ کرنے کے لیے ٹیپ کریں';

  @override
  String get processedConversations => 'پروسیس شدہ بات چیت';

  @override
  String get updatedConversations => 'اپ ڈیٹ شدہ بات چیت';

  @override
  String get newConversations => 'نئی بات چیت';

  @override
  String get summaryTemplate => 'خلاصہ ٹیمپلیٹ';

  @override
  String get suggestedTemplates => 'تجویز شدہ ٹیمپلیٹس';

  @override
  String get otherTemplates => 'دوسرے ٹیمپلیٹس';

  @override
  String get availableTemplates => 'دستیاب ٹیمپلیٹس';

  @override
  String get getCreative => 'تخلیقی بنیں';

  @override
  String get defaultLabel => 'ڈیفالٹ';

  @override
  String get lastUsedLabel => 'آخری استعمال';

  @override
  String get setDefaultApp => 'ڈیفالٹ ایپ سیٹ کریں';

  @override
  String setDefaultAppContent(String appName) {
    return '$appName کو اپنی ڈیفالٹ خلاصہ کاری ایپ کے طور پر سیٹ کریں؟\n\nیہ ایپ تمام مستقبل کی بات چیت کے خلاصوں کے لیے خودکار طور پر استعمال کی جائے گی۔';
  }

  @override
  String get setDefaultButton => 'ڈیفالٹ سیٹ کریں';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName ڈیفالٹ خلاصہ کاری ایپ کے طور پر سیٹ کیا گیا';
  }

  @override
  String get createCustomTemplate => 'کسٹم ٹیمپلیٹ بنائیں';

  @override
  String get allTemplates => 'تمام ٹیمپلیٹس';

  @override
  String failedToInstallApp(String appName) {
    return '$appName انسٹال کرنے میں ناکام۔ براہ کرم دوبارہ کوشش کریں۔';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return '$appName انسٹال کرنے میں خرابی: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Speaker $speakerId کو ٹیگ کریں';
  }

  @override
  String get personNameAlreadyExists => 'اس نام کا شخص پہلے سے موجود ہے۔';

  @override
  String get selectYouFromList => 'اپنے آپ کو ٹیگ کرنے کے لیے، براہ کرم فہرست سے \"آپ\" منتخب کریں۔';

  @override
  String get enterPersonsName => 'شخص کا نام درج کریں';

  @override
  String get addPerson => 'شخص شامل کریں';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'اس speaker سے دوسرے حصے کو ٹیگ کریں ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'دوسرے حصوں کو ٹیگ کریں';

  @override
  String get managePeople => 'لوگوں کو منیج کریں';

  @override
  String get shareViaSms => 'SMS کے ذریعے شیئر کریں';

  @override
  String get selectContactsToShareSummary => 'اپنی بات چیت کا خلاصہ شیئر کرنے کے لیے رابطے منتخب کریں';

  @override
  String get searchContactsHint => 'رابطے تلاش کریں';

  @override
  String contactsSelectedCount(int count) {
    return '$count منتخب';
  }

  @override
  String get clearAllSelection => 'تمام صاف کریں';

  @override
  String get selectContactsToShare => 'شیئر کرنے کے لیے رابطے منتخب کریں';

  @override
  String shareWithContactCount(int count) {
    return '$count رابطے کے ساتھ شیئر کریں';
  }

  @override
  String shareWithContactsCount(int count) {
    return '$count رابطوں کے ساتھ شیئر کریں';
  }

  @override
  String get contactsPermissionRequired => 'رابطوں کی اجازت درکار ہے';

  @override
  String get contactsPermissionRequiredForSms => 'SMS کے ذریعے شیئر کرنے کے لیے رابطوں کی اجازت درکار ہے';

  @override
  String get grantContactsPermissionForSms => 'براہ کرم SMS کے ذریعے شیئر کرنے کے لیے رابطوں کی اجازت دیں';

  @override
  String get noContactsWithPhoneNumbers => 'فون نمبروں والے کوئی رابطے نہیں ملے';

  @override
  String get noContactsMatchSearch => 'آپ کی تلاش سے کوئی رابطے نہیں ملے';

  @override
  String get failedToLoadContacts => 'رابطے لوڈ کرنے میں ناکام';

  @override
  String get failedToPrepareConversationForSharing =>
      'شیئرنگ کے لیے بات چیت کی تیاری میں ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get couldNotOpenSmsApp => 'SMS ایپ نہیں کھول سکا۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'یہاں وہ ہے جس پر ہم نے ابھی بات کی: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item کلپ بورڈ میں کاپی کیا گیا';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return '$deviceName سے متصل ہو رہے ہیں';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return '$deviceName سے متصل کریں';
  }

  @override
  String get recordingDetails => 'ریکارڈنگ کی تفصیلات';

  @override
  String get storageLocationSdCard => 'SD کارڈ';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'فون';

  @override
  String get storageLocationPhoneMemory => 'فون (میموری)';

  @override
  String storedOnDevice(String deviceName) {
    return '$deviceName پر محفوظ';
  }

  @override
  String get transferring => 'منتقل کیا جا رہا ہے…';

  @override
  String get transferRequired => 'منتقلی درکار ہے';

  @override
  String get downloadingAudioFromSdCard => 'آپ کے ڈیوائس کے SD کارڈ سے آڈیو ڈاؤن لوڈ کیا جا رہا ہے';

  @override
  String get transferRequiredDescription =>
      'یہ ریکارڈنگ آپ کے ڈیوائس کے SD کارڈ پر محفوظ ہے۔ اسے اپنے فون میں منتقل کریں تاکہ اسے چلا سکیں یا شیئر کر سکیں۔';

  @override
  String get cancelTransfer => 'منتقلی منسوخ کریں';

  @override
  String get transferToPhone => 'فون میں منتقل کریں';

  @override
  String get privateAndSecureOnDevice => 'اس فون پر محفوظ';

  @override
  String get recordingInfo => 'ریکارڈنگ کی معلومات';

  @override
  String get transferInProgress => 'ٹرانسفر جاری ہے…';

  @override
  String get shareRecording => 'ریکارڈنگ شیئر کریں';

  @override
  String get deleteRecordingConfirmation => 'یہ کالعدم نہیں ہو سکتا۔';

  @override
  String get recordingIdLabel => 'ریکارڈنگ ID';

  @override
  String get dateTimeLabel => 'تاریخ اور وقت';

  @override
  String get durationLabel => 'مدت';

  @override
  String get audioFormatLabel => 'آڈیو فارمیٹ';

  @override
  String get storageLocationLabel => 'اسٹوریج کی جگہ';

  @override
  String get estimatedSizeLabel => 'تخمینہ سائز';

  @override
  String get deviceModelLabel => 'ڈیوائس ماڈل';

  @override
  String get deviceIdLabel => 'ڈیوائس ID';

  @override
  String get statusLabel => 'حالت';

  @override
  String get statusProcessed => 'پروسیس شدہ';

  @override
  String get statusUnprocessed => 'غیر پروسیس شدہ';

  @override
  String get transferCompleteMessage => 'ٹرانسفر مکمل! اب آپ یہ ریکارڈنگ چلا سکتے ہیں۔';

  @override
  String transferFailedMessage(String error) {
    return 'ٹرانسفر ناکام: $error';
  }

  @override
  String get transferCancelled => 'ٹرانسفر منسوخ کیا گیا';

  @override
  String get bluetoothSyncEnabled => 'Bluetooth ہم آہنگی فعال کی گئی';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => 'BLE کے ذریعے ~30 KB/s';

  @override
  String get bluetoothMethodDescription =>
      'معیاری Bluetooth Low Energy کنکشن استعمال کرتا ہے۔ سست ہے لیکن آپ کے WiFi کنکشن کو متاثر نہیں کرتا۔';

  @override
  String get selected => 'منتخب';

  @override
  String get selectOption => 'منتخب کریں';

  @override
  String get lowBatteryAlertTitle => 'کم بیٹری الرٹ';

  @override
  String lowBatteryAlertBody(int level) {
    return 'آپ کی بیٹری $level٪ پر ہے۔ دوبارہ چارج کرنے کا وقت! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi مکمل طور پر چارج ہو گیا';

  @override
  String get batteryFullyChargedBody => 'آپ کا Omi ڈیوائس مکمل طور پر چارج ہو گئی ہے۔ اسے ان پلگ کر سکتے ہیں!';

  @override
  String get deviceDisconnectedNotificationTitle => 'آپ کا Omi ڈیوائس منقطع ہو گیا';

  @override
  String get deviceDisconnectedNotificationBody => 'براہ کرم اپنے Omi کو استعمال جاری رکھنے کے لیے دوبارہ منسلک کریں۔';

  @override
  String get firmwareUpdateAvailable => 'فرم ویئر اپڈیٹ دستیاب ہے';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'آپ کے Omi ڈیوائس کے لیے ایک نیا فرم ویئر اپڈیٹ ($version) دستیاب ہے۔ کیا آپ ابھی اپڈیٹ کرنا چاہتے ہیں؟';
  }

  @override
  String get later => 'بعد میں';

  @override
  String get appDeletedSuccessfully => 'ایپ کامیابی سے حذف کر دی گئی';

  @override
  String get appDeleteFailed => 'ایپ حذف کرنے میں ناکام۔ براہ کرم بعد میں دوبارہ کوشش کریں۔';

  @override
  String get appVisibilityChangedSuccessfully =>
      'ایپ کی نمائندگی کامیابی سے تبدیل کر دی گئی۔ اس میں کچھ منٹ لگ سکتے ہیں۔';

  @override
  String get errorActivatingAppIntegration =>
      'ایپ کو فعال کرنے میں خرابی۔ اگر یہ انضمام ایپ ہے، تو اس بات کو یقینی بنائیں کہ سیٹ اپ مکمل ہو گیا ہے۔';

  @override
  String get errorUpdatingAppStatus => 'ایپ کی حالت کو اپڈیٹ کرتے ہوئے ایک خرابی واقع ہوئی۔';

  @override
  String get calculatingETA => 'شمار ہو رہا ہے…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'تقریباً $minutes منٹ باقی ہے';
  }

  @override
  String get aboutAMinuteRemaining => 'تقریباً ایک منٹ باقی ہے';

  @override
  String get almostDone => 'تقریباً ختم ہو گیا…';

  @override
  String get omiSays => 'Omi کہتا ہے';

  @override
  String get analyzingYourData => 'آپ کے ڈیٹا کا تجزیہ جاری ہے…';

  @override
  String migratingToProtection(String level) {
    return '$level حفاظت میں منتقل کیا جا رہا ہے…';
  }

  @override
  String get noDataToMigrateFinalizing => 'منتقل کرنے کے لیے کوئی ڈیٹا نہیں۔ حتمی کیا جا رہا ہے…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return '$itemType منتقل کیا جا رہا ہے… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'تمام اشیاء منتقل کر دی گئی ہیں۔ حتمی کیا جا رہا ہے…';

  @override
  String get migrationErrorOccurred => 'منتقلی کے دوران ایک خرابی واقع ہوئی۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get migrationComplete => 'منتقلی مکمل!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'آپ کا ڈیٹا اب نئی $level ترتیبات کے ساتھ محفوظ ہے۔';
  }

  @override
  String get chatsLowercase => 'بات چیت';

  @override
  String get dataLowercase => 'ڈیٹا';

  @override
  String get fallNotificationTitle => 'آؤ';

  @override
  String get fallNotificationBody => 'کیا آپ گر گئے؟';

  @override
  String get importantConversationTitle => 'اہم بات چیت';

  @override
  String get importantConversationBody =>
      'آپ نے ابھی اہم بات چیت کی۔ دوسروں کے ساتھ خلاصہ شیئر کرنے کے لیے تھپتھپائیں۔';

  @override
  String get templateName => 'ٹیمپلیٹ کا نام';

  @override
  String get templateNameHint => 'مثال کے طور پر، میٹنگ کام نکالنے والا';

  @override
  String get nameMustBeAtLeast3Characters => 'نام کم از کم 3 حروف ہونا چاہیے';

  @override
  String get conversationPromptHint => 'مثال کے طور پر، فراہم کردہ بات چیت سے کام، فیصلے، اور اہم نکات نکالیں۔';

  @override
  String get pleaseEnterAppPrompt => 'براہ کرم اپنی ایپ کے لیے ایک اشارہ درج کریں';

  @override
  String get promptMustBeAtLeast10Characters => 'اشارہ کم از کم 10 حروف ہونا چاہیے';

  @override
  String get anyoneCanDiscoverTemplate => 'کوئی بھی آپ کی ٹیمپلیٹ کو دریافت کر سکتا ہے';

  @override
  String get onlyYouCanUseTemplate => 'صرف آپ اس ٹیمپلیٹ کو استعمال کر سکتے ہیں';

  @override
  String get generatingDescription => 'تفصیل تیار کی جا رہی ہے…';

  @override
  String get creatingAppIcon => 'ایپ کا آئکن بنایا جا رہا ہے…';

  @override
  String get installingApp => 'ایپ انسٹال کی جا رہی ہے…';

  @override
  String get appCreatedAndInstalled => 'ایپ بنائی گئی اور انسٹال کی گئی!';

  @override
  String get appCreatedSuccessfully => 'ایپ کامیابی سے بنائی گئی!';

  @override
  String get failedToCreateApp => 'ایپ بنانے میں ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get addAppSelectCoreCapability => 'براہ کرم اپنی ایپ کو آگے بڑھانے کے لیے ایک اور بنیادی صلاحیت منتخب کریں';

  @override
  String get addAppSelectPaymentPlan => 'براہ کرم اپنی ایپ کے لیے ایک ادائیگی کا منصوبہ منتخب کریں اور قیمت درج کریں';

  @override
  String get addAppSelectCapability => 'براہ کرم اپنی ایپ کے لیے کم از کم ایک صلاحیت منتخب کریں';

  @override
  String get addAppSelectLogo => 'براہ کرم اپنی ایپ کے لیے ایک لوگو منتخب کریں';

  @override
  String get addAppEnterChatPrompt => 'براہ کرم اپنی ایپ کے لیے ایک چیٹ اشارہ درج کریں';

  @override
  String get addAppEnterConversationPrompt => 'براہ کرم اپنی ایپ کے لیے ایک بات چیت کا اشارہ درج کریں';

  @override
  String get addAppSelectTriggerEvent => 'براہ کرم اپنی ایپ کے لیے ایک ٹریگر ایونٹ منتخب کریں';

  @override
  String get addAppEnterWebhookUrl => 'براہ کرم اپنی ایپ کے لیے ایک webhook URL درج کریں';

  @override
  String get addAppSelectCategory => 'براہ کرم اپنی ایپ کے لیے ایک زمرہ منتخب کریں';

  @override
  String get addAppFillRequiredFields => 'براہ کرم تمام ضروری فیلڈز کو صحیح طریقے سے بھریں';

  @override
  String get addAppUpdatedSuccess => 'ایپ کامیابی سے اپڈیٹ کی گئی 🚀';

  @override
  String get addAppUpdateFailed => 'ایپ اپڈیٹ میں ناکام۔ براہ کرم بعد میں دوبارہ کوشش کریں';

  @override
  String get addAppSubmittedSuccess => 'ایپ کامیابی سے جمع کی گئی 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'فائل پیکر کھولنے میں خرابی: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'تصویر منتخب کرنے میں خرابی: $error';
  }

  @override
  String get addAppPhotosPermissionDenied =>
      'فوٹوز کی اجازت مسترد کر دی گئی۔ براہ کرم تصویر منتخب کرنے کے لیے فوٹوز تک رسائی کی اجازت دیں';

  @override
  String get addAppErrorSelectingImageRetry => 'تصویر منتخب کرنے میں خرابی۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'تھمب نیل منتخب کرنے میں خرابی: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'تھمب نیل منتخب کرنے میں خرابی۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get addAppCapabilityConflictWithPersona => 'Persona کے ساتھ دوسری صلاحیتوں کو منتخب نہیں کیا جا سکتا';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona کو دوسری صلاحیتوں کے ساتھ منتخب نہیں کیا جا سکتا';

  @override
  String get paymentFailedToFetchCountries => 'معاون ممالک حاصل کرنے میں ناکام۔ براہ کرم بعد میں دوبارہ کوشش کریں۔';

  @override
  String get paymentFailedToSetDefault =>
      'ڈیفالٹ ادائیگی کا طریقہ سیٹ کرنے میں ناکام۔ براہ کرم بعد میں دوبارہ کوشش کریں۔';

  @override
  String get paymentFailedToSavePaypal => 'PayPal تفصیلات محفوظ کرنے میں ناکام۔ براہ کرم بعد میں دوبارہ کوشش کریں۔';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'فعال';

  @override
  String get paymentStatusConnected => 'منسلک';

  @override
  String get paymentStatusNotConnected => 'منسلک نہیں';

  @override
  String get paymentAppCost => 'ایپ کی لاگت';

  @override
  String get paymentEnterValidAmount => 'براہ کرم ایک درست رقم درج کریں';

  @override
  String get paymentEnterAmountGreaterThanZero => 'براہ کرم 0 سے زیادہ رقم درج کریں';

  @override
  String get paymentPlan => 'ادائیگی کا منصوبہ';

  @override
  String get paymentNoneSelected => 'کوئی منتخب نہیں';

  @override
  String get aiGenPleaseEnterDescription => 'براہ کرم اپنی ایپ کے لیے ایک تفصیل درج کریں';

  @override
  String get aiGenCreatingAppIcon => 'ایپ کا آئکن بنایا جا رہا ہے…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'ایک خرابی واقع ہوئی: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'ایپ کامیابی سے بنائی گئی!';

  @override
  String get aiGenFailedToCreateApp => 'ایپ بنانے میں ناکام';

  @override
  String get aiGenErrorWhileCreatingApp => 'ایپ بنانے میں خرابی واقع ہوئی';

  @override
  String get aiGenFailedToGenerateApp => 'ایپ بنانے میں ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get aiGenFailedToRegenerateIcon => 'آئکن دوبارہ تیار کرنے میں ناکام';

  @override
  String get aiGenPleaseGenerateAppFirst => 'براہ کرم پہلے ایک ایپ تیار کریں';

  @override
  String get nextButton => 'اگلا';

  @override
  String get connectOmiDevice => 'Omi ڈیوائس سے منسلک ہوں';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'آپ اپنا Unlimited منصوبہ $title میں تبدیل کر رہے ہیں۔';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'اپ گریڈ شیڈول کیا گیا! آپ کا ماہانہ منصوبہ آپ کی بلنگ مدت کے آخر تک جاری رہتا ہے، پھر خودکار طریقے سے سالانہ میں تبدیل ہو جاتا ہے۔';

  @override
  String get couldNotSchedulePlanChange => 'منصوبے کی تبدیلی شیڈول نہیں کی جا سکی۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get subscriptionReactivatedDefault =>
      'آپ کی رکنیت دوبارہ فعال کر دی گئی ہے! ابھی کوئی خرچ نہیں - آپ کو اپنی موجودہ مدت کے آخر میں بل دیا جائے گا۔';

  @override
  String get subscriptionSuccessfulCharged => 'سبسکرپشن کامیاب! آپ سے نئی بلنگ مدت کے لیے چارج کیا گیا ہے۔';

  @override
  String get couldNotProcessSubscription => 'سبسکرپشن پروسیس نہیں کیا جا سکا۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get couldNotLaunchUpgradePage => 'اپ گریڈ صفحہ شروع نہیں کیا جا سکا۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get transcriptionJsonPlaceholder => 'اپنی JSON ترتیب یہاں پیسٹ کریں…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'فائل پیکر کھولنے میں خرابی: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'خرابی: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'بات چیتیں کامیابی سے ملائی گئیں';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count بات چیتیں کامیابی سے ملائی گئیں';
  }

  @override
  String get actionItemReminderTitle => 'Omi یادگار';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName منقطع ہو گیا';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'براہ کرم اپنے $deviceName کو استعمال جاری رکھنے کے لیے دوبارہ منسلک کریں۔';
  }

  @override
  String get onboardingSignIn => 'سائن ان کریں';

  @override
  String get onboardingYourName => 'آپ کا نام';

  @override
  String get onboardingLanguage => 'زبان';

  @override
  String get onboardingPermissions => 'اجازتیں';

  @override
  String get onboardingComplete => 'مکمل';

  @override
  String get onboardingWelcomeToOmi => 'Omi میں خوش آمدید';

  @override
  String get onboardingTellUsAboutYourself => 'ہمیں اپنے بارے میں بتائیں';

  @override
  String get onboardingYoureAllSet => 'آپ تیار ہیں';

  @override
  String get searchTranscriptOrSummary => 'ٹرانسکرپٹ یا خلاصہ تلاش کریں';

  @override
  String get appNotAvailable => 'افسوس! ایسا لگتا ہے کہ جو ایپ آپ تلاش کر رہے ہیں وہ دستیاب نہیں ہے۔';

  @override
  String get failedToConnectTodoist => 'Todoist سے منسلک ہونے میں ناکام';

  @override
  String get failedToConnectAsana => 'Asana سے منسلک ہونے میں ناکام';

  @override
  String get failedToConnectGoogleTasks => 'Google Tasks سے منسلک ہونے میں ناکام';

  @override
  String get failedToConnectClickUp => 'ClickUp سے منسلک ہونے میں ناکام';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return '$serviceName سے منسلک ہونے میں ناکام: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Todoist سے کامیابی سے منسلک!';

  @override
  String get failedToConnectTodoistRetry => 'Todoist سے منسلک ہونے میں ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get successfullyConnectedAsana => 'Asana سے کامیابی سے منسلک!';

  @override
  String get failedToConnectAsanaRetry => 'Asana سے منسلک ہونے میں ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get successfullyConnectedGoogleTasks => 'Google Tasks سے کامیابی سے منسلک!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Google Tasks سے منسلک ہونے میں ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get successfullyConnectedClickUp => 'ClickUp سے کامیابی سے منسلک!';

  @override
  String get failedToConnectClickUpRetry => 'ClickUp سے منسلک ہونے میں ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get successfullyConnectedNotion => 'Notion سے کامیابی سے منسلک!';

  @override
  String get failedToRefreshNotionStatus => 'Notion کنکشن کی حالت تازہ کرنے میں ناکام۔';

  @override
  String get successfullyConnectedGoogle => 'Google سے کامیابی سے منسلک!';

  @override
  String get failedToRefreshGoogleStatus => 'Google کنکشن کی حالت تازہ کرنے میں ناکام۔';

  @override
  String get successfullyConnectedWhoop => 'Whoop سے کامیابی سے منسلک!';

  @override
  String get failedToRefreshWhoopStatus => 'Whoop کنکشن کی حالت تازہ کرنے میں ناکام۔';

  @override
  String get successfullyConnectedGitHub => 'GitHub سے کامیابی سے منسلک!';

  @override
  String get failedToRefreshGitHubStatus => 'GitHub کنکشن کی حالت تازہ کرنے میں ناکام۔';

  @override
  String get authFailedToSignInWithGoogle => 'Google کے ساتھ سائن ان میں ناکام، براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get authenticationFailed => 'تصدیق ناکام۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get authFailedToSignInWithApple => 'Apple کے ساتھ سائن ان میں ناکام، براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Apple کے ساتھ سائن ان نہیں ہو سکا۔ دوبارہ کوشش کریں یا Google کے ساتھ جاری رکھیں۔';

  @override
  String get authFailedToRetrieveToken => 'Firebase ٹوکن حاصل کرنے میں ناکام، براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get authUnexpectedErrorFirebase => 'سائن ان میں غیر متوقع خرابی، Firebase خرابی، براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get authUnexpectedError => 'سائن ان میں غیر متوقع خرابی، براہ کرم دوبارہ کوشش کریں';

  @override
  String get accountSignInMethods => 'سائن اِن کے طریقے';

  @override
  String get accountAddSignInMethod => 'سائن اِن کا طریقہ شامل کریں';

  @override
  String get accountAddSignInMethodDetails =>
      'اس Omi اکاؤنٹ میں سائن اِن کا ایک طریقہ شامل کریں۔ آپ کا پلان، ریکارڈنگز اور انٹیگریشنز اسی اکاؤنٹ کے ساتھ رہیں گی۔';

  @override
  String get accountSignInConflictTitle => 'سائن اِن کا یہ طریقہ کسی دوسرے اکاؤنٹ سے منسلک ہے';

  @override
  String get accountSignInConflictDetails =>
      'آپ اب بھی اسی اکاؤنٹ میں سائن اِن ہیں۔ ہر Omi اکاؤنٹ کا اپنا پلان، ریکارڈنگز اور انٹیگریشنز برقرار رہتی ہیں۔';

  @override
  String get accountSignInMethodAdded => 'سائن اِن کا طریقہ شامل ہو گیا';

  @override
  String get authFailedToLinkGoogle => 'Google سے لنک کرنے میں ناکام، براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get authFailedToLinkApple => 'Apple سے لنک کرنے میں ناکام، براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get onboardingBluetoothRequired => 'آپ کے ڈیوائس سے منسلک ہونے کے لیے Bluetooth اجازت ضروری ہے۔';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Bluetooth اجازت مسترد کر دی گئی۔ براہ کرم سسٹم ترجیحات میں اجازت دیں۔';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Bluetooth اجازت کی حالت: $status۔ براہ کرم سسٹم ترجیحات چیک کریں۔';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Bluetooth اجازت چیک کرنے میں ناکام: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'اطلاع اجازت مسترد کر دی گئی۔ براہ کرم سسٹم ترجیحات میں اجازت دیں۔';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'اطلاع اجازت مسترد کر دی گئی۔ براہ کرم سسٹم ترجیحات > اطلاعات میں اجازت دیں۔';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'اطلاع اجازت کی حالت: $status۔ براہ کرم سسٹم ترجیحات چیک کریں۔';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'اطلاع اجازت چیک کرنے میں ناکام: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'براہ کرم ترتیبات > رازداری اور سیکیورٹی > مقام کی خدمات میں مقام کی اجازت دیں';

  @override
  String get onboardingMicrophoneRequired => 'ریکارڈنگ کے لیے مائیکروفون اجازت ضروری ہے۔';

  @override
  String get onboardingMicrophoneDenied =>
      'مائیکروفون اجازت مسترد کر دی گئی۔ براہ کرم سسٹم ترجیحات > رازداری اور سیکیورٹی > مائیکروفون میں اجازت دیں۔';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'مائیکروفون اجازت کی حالت: $status۔ براہ کرم سسٹم ترجیحات چیک کریں۔';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'مائیکروفون اجازت چیک کرنے میں ناکام: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'سسٹم آڈیو ریکارڈنگ کے لیے اسکرین کیپچر اجازت ضروری ہے۔';

  @override
  String get onboardingScreenCaptureDenied =>
      'اسکرین کیپچر اجازت مسترد کر دی گئی۔ براہ کرم سسٹم ترجیحات > رازداری اور سیکیورٹی > اسکرین ریکارڈنگ میں اجازت دیں۔';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'اسکرین کیپچر اجازت کی حالت: $status۔ براہ کرم سسٹم ترجیحات چیک کریں۔';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'اسکرین کیپچر اجازت چیک کرنے میں ناکام: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'براؤزر میٹنگز کا پتہ لگانے کے لیے رسائی کی اجازت ضروری ہے۔';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'رسائی اجازت کی حالت: $status۔ براہ کرم سسٹم ترجیحات چیک کریں۔';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'رسائی اجازت چیک کرنے میں ناکام: $error';
  }

  @override
  String get msgCameraNotAvailable => 'اس پلیٹ فارم پر کیمرہ کیپچر دستیاب نہیں ہے';

  @override
  String get msgCameraPermissionDenied => 'کیمرہ اجازت مسترد کر دی گئی۔ براہ کرم کیمرے تک رسائی کی اجازت دیں';

  @override
  String msgCameraAccessError(String error) {
    return 'کیمرہ تک رسائی میں خرابی: $error';
  }

  @override
  String get msgPhotoError => 'فوٹو لینے میں خرابی۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get msgMaxImagesLimit => 'آپ صرف 4 تصاویر تک منتخب کر سکتے ہیں';

  @override
  String msgFilePickerError(String error) {
    return 'فائل پیکر کھولنے میں خرابی: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'تصاویر منتخب کرنے میں خرابی: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'فوٹوز کی اجازت مسترد کر دی گئی۔ براہ کرم تصاویر منتخب کرنے کے لیے فوٹوز تک رسائی کی اجازت دیں';

  @override
  String get msgSelectImagesGenericError => 'تصاویر منتخب کرنے میں خرابی۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get msgMaxFilesLimit => 'آپ صرف 4 فائلیں تک منتخب کر سکتے ہیں';

  @override
  String msgSelectFilesError(String error) {
    return 'فائلیں منتخب کرنے میں خرابی: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'فائلیں منتخب کرنے میں خرابی۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get msgUploadFileFailed => 'فائل اپ لوڈ میں ناکام، براہ کرم بعد میں دوبارہ کوشش کریں';

  @override
  String get msgReadingMemories => 'آپ کی یادوں کو پڑھا جا رہا ہے…';

  @override
  String get msgLearningMemories => 'آپ کی یادوں سے سیکھا جا رہا ہے…';

  @override
  String get msgUploadAttachedFileFailed => 'منسلک فائل اپ لوڈ میں ناکام۔';

  @override
  String captureRecordingError(String error) {
    return 'ریکارڈنگ کے دوران ایک خرابی واقع ہوئی: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'ریکارڈنگ بند ہو گئی: $reason۔ آپ کو بیرونی ڈسپلے دوبارہ منسلک کرنے یا ریکارڈنگ دوبارہ شروع کرنے کی ضرورت ہو سکتی ہے۔';
  }

  @override
  String get captureMicrophonePermissionRequired => 'مائیکروفون اجازت ضروری ہے';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'سسٹم ترجیحات میں مائیکروفون اجازت دیں';

  @override
  String get captureScreenRecordingPermissionRequired => 'اسکرین ریکارڈنگ کی اجازت ضروری ہے';

  @override
  String get captureDisplayDetectionFailed => 'ڈسپلے کی شناخت ناکام۔ ریکارڈنگ بند ہو گئی۔';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'غلط آڈیو بائٹس webhook URL';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'غلط حقیقی وقت کے ٹرانسکرپٹ webhook URL';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'غلط بات چیت بنائی گئی webhook URL';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'غلط دن کا خلاصہ webhook URL';

  @override
  String get devModeSettingsSaved => 'ترتیبات محفوظ!';

  @override
  String get voiceFailedToTranscribe => 'آڈیو کو ٹرانسکرائب کرنے میں ناکام';

  @override
  String get pdfTranscriptExport => 'ٹرانسکرپٹ برآمد';

  @override
  String get pdfConversationExport => 'بات چیت برآمد';

  @override
  String pdfTitleLabel(String title) {
    return 'عنوان: $title';
  }

  @override
  String get conversationNewIndicator => 'نیا';

  @override
  String conversationPhotosCount(int count) {
    return '$count فوٹوز';
  }

  @override
  String get mergingStatus => 'ملایا جا رہا ہے…';

  @override
  String timeSecsSingular(int count) {
    return '$count سیکنڈ';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count سیکنڈ';
  }

  @override
  String timeMinSingular(int count) {
    return '$count منٹ';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count منٹ';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins منٹ $secs سیکنڈ';
  }

  @override
  String timeHourSingular(int count) {
    return '$count گھنٹہ';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count گھنٹے';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours گھنٹے $mins منٹ';
  }

  @override
  String timeDaySingular(int count) {
    return '$count دن';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count دن';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days دن $hours گھنٹے';
  }

  @override
  String timeCompactSecs(int count) {
    return '$countس';
  }

  @override
  String timeCompactMins(int count) {
    return '$countم';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '$minsم $secsس';
  }

  @override
  String timeCompactHours(int count) {
    return '$countگ';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '$hoursگ $minsم';
  }

  @override
  String get moveToFolder => 'فولڈر میں منتقل کریں';

  @override
  String get noFoldersAvailable => 'کوئی فولڈر دستیاب نہیں';

  @override
  String get newFolder => 'نیا فولڈر';

  @override
  String get color => 'رنگ';

  @override
  String get waitingForDevice => 'ڈیوائس کی انتظار ہو رہی ہے…';

  @override
  String get saySomething => 'کچھ کہیں…';

  @override
  String get initialisingSystemAudio => 'سسٹم آڈیو شروع کیا جا رہا ہے';

  @override
  String get stopRecording => 'ریکارڈنگ روکیں';

  @override
  String get continueRecording => 'ریکارڈنگ جاری رکھیں';

  @override
  String get initialisingRecorder => 'ریکارڈر شروع کیا جا رہا ہے';

  @override
  String get pauseRecording => 'ریکارڈنگ موقوف کریں';

  @override
  String get resumeRecording => 'ریکارڈنگ دوبارہ شروع کریں';

  @override
  String get noDailyRecapsYet => 'ابھی کوئی روزانہ خلاصہ نہیں';

  @override
  String get dailyRecapsDescription => 'آپ کے روزانہ خلاصے یہاں ظاہر ہوں گے جب تیار ہو جائیں';

  @override
  String largeTimeGapDetected(String gap) {
    return 'بڑے وقت کا فاصلہ دیکھا گیا ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'بڑے وقت کے فاصلے دیکھے گئے ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health اس ڈیوائس پر دستیاب نہیں ہے';

  @override
  String get downloadAudio => 'آڈیو ڈاؤن لوڈ کریں';

  @override
  String get audioDownloadSuccess => 'آڈیو کامیابی سے ڈاؤن لوڈ ہو گیا';

  @override
  String get audioDownloadFailed => 'آڈیو ڈاؤن لوڈ میں ناکام';

  @override
  String get downloadingAudio => 'آڈیو ڈاؤن لوڈ کیا جا رہا ہے…';

  @override
  String get shareAudio => 'آڈیو شیئر کریں';

  @override
  String get preparingAudio => 'آڈیو تیار کیا جا رہا ہے';

  @override
  String get gettingAudioFiles => 'آڈیو فائلیں حاصل کی جا رہی ہیں…';

  @override
  String get downloadingAudioProgress => 'آڈیو ڈاؤن لوڈ کیا جا رہا ہے';

  @override
  String get processingAudio => 'آڈیو پروسیس کیا جا رہا ہے';

  @override
  String get combiningAudioFiles => 'آڈیو فائلیں ملائی جا رہی ہیں…';

  @override
  String get audioReady => 'آڈیو تیار ہے';

  @override
  String get openingShareSheet => 'شیئر شیٹ کھولی جا رہی ہے…';

  @override
  String get audioShareFailed => 'شیئر ناکام';

  @override
  String get dailyRecaps => 'روزانہ خلاصے';

  @override
  String get removeFilter => 'فلٹر ہٹائیں';

  @override
  String get categoryConversationAnalysis => 'بات چیت کا تجزیہ';

  @override
  String get categoryHealth => 'صحت';

  @override
  String get categoryEducation => 'تعلیم';

  @override
  String get categoryCommunication => 'رابطہ';

  @override
  String get categoryEmotionalSupport => 'جذباتی معاونت';

  @override
  String get categoryProductivity => 'پروڈکٹیویٹی';

  @override
  String get categoryEntertainment => 'تفریح';

  @override
  String get categoryFinancial => 'مالیاتی';

  @override
  String get categoryTravel => 'سفر';

  @override
  String get categorySafety => 'حفاظت';

  @override
  String get categoryShopping => 'خریداری';

  @override
  String get categorySocial => 'سوشل';

  @override
  String get categoryNews => 'خبریں';

  @override
  String get categoryUtilities => 'یوٹیلٹیز';

  @override
  String get categoryOther => 'دیگر';

  @override
  String get capabilityChat => 'چیٹ';

  @override
  String get capabilityConversations => 'بات چیتیں';

  @override
  String get capabilityExternalIntegration => 'بیرونی انضمام';

  @override
  String get capabilityNotification => 'اطلاع';

  @override
  String get triggerAudioBytes => 'آڈیو بائٹس';

  @override
  String get triggerConversationCreation => 'بات چیت کی تخلیق';

  @override
  String get triggerTranscriptProcessed => 'ٹرانسکرپٹ پروسیس شدہ';

  @override
  String get actionCreateConversations => 'بات چیتیں بنائیں';

  @override
  String get actionCreateMemories => 'یادیں بنائیں';

  @override
  String get actionReadConversations => 'بات چیتیں پڑھیں';

  @override
  String get actionReadMemories => 'یادیں پڑھیں';

  @override
  String get actionReadTasks => 'کام پڑھیں';

  @override
  String get scopeUserName => 'صارف کا نام';

  @override
  String get scopeUserFacts => 'صارف کے حقائق';

  @override
  String get scopeUserConversations => 'صارف کی بات چیتیں';

  @override
  String get scopeUserChat => 'صارف کی چیٹ';

  @override
  String get capabilitySummary => 'خلاصہ';

  @override
  String get capabilityFeatured => 'خصوصی';

  @override
  String get capabilityTasks => 'کام';

  @override
  String get capabilityIntegrations => 'انضمامات';

  @override
  String get categoryProductivityLifestyle => 'پروڈکٹیویٹی اور طرز زندگی';

  @override
  String get categorySocialEntertainment => 'سوشل اور تفریح';

  @override
  String get categoryProductivityTools => 'پروڈکٹیویٹی اور ٹولز';

  @override
  String get categoryPersonalWellness => 'ذاتی اور طرز زندگی';

  @override
  String get rating => 'ریٹنگ';

  @override
  String get categories => 'زمرے';

  @override
  String get sortBy => 'ترتیب دیں';

  @override
  String get highestRating => 'سب سے زیادہ ریٹنگ';

  @override
  String get lowestRating => 'سب سے کم ریٹنگ';

  @override
  String get resetFilters => 'فلٹرز ری سیٹ کریں';

  @override
  String get applyFilters => 'فلٹرز لاگو کریں';

  @override
  String get mostInstalls => 'سب سے زیادہ انسٹالز';

  @override
  String get couldNotOpenUrl => 'URL کھول نہیں سکے۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get newTask => 'نیا کام';

  @override
  String get viewAll => 'سب دیکھیں';

  @override
  String get expand => 'پھیلائیں';

  @override
  String get addTask => 'کام شامل کریں';

  @override
  String get addMcpServer => 'MCP سرور شامل کریں';

  @override
  String get connectExternalAiTools => 'بیرونی AI ٹولز کو منسلک کریں';

  @override
  String get mcpServerUrl => 'MCP سرور URL';

  @override
  String mcpServerConnected(int count) {
    return '$count ٹولز کامیابی سے منسلک ہو گئے';
  }

  @override
  String get mcpSignInNeeded => 'اس کنکشن کے لیے دوبارہ سائن ان کرنا ہوگا۔';

  @override
  String get mcpConnectionFailed => 'MCP سرور سے منسلک ہونا ناکام';

  @override
  String get authorizingMcpServer => 'اختیار دیا جا رہا ہے…';

  @override
  String get whereDidYouHearAboutOmi => 'آپ نے ہم سے کہاں سنا؟';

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
  String get friendWordOfMouth => 'دوست';

  @override
  String get otherSource => 'دیگر';

  @override
  String get pleaseSpecify => 'براہ کرم واضح کریں';

  @override
  String get event => 'پروگرام';

  @override
  String get coworker => 'کام کے ساتھی';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google تلاش';

  @override
  String get audioPlaybackUnavailable => 'آڈیو فائل چلانے کے لیے دستیاب نہیں ہے';

  @override
  String get audioPlaybackFailed => 'آڈیو چلانے میں ناکام۔ فائل خراب ہو سکتی ہے یا غائب ہو سکتی ہے۔';

  @override
  String get connectionGuide => 'منسلکی گائیڈ';

  @override
  String get iveDoneThis => 'میں نے یہ کیا ہے';

  @override
  String get pairNewDevice => 'نیا ڈیوائس جوڑیں';

  @override
  String get dontSeeYourDevice => 'اپنا ڈیوائس نہیں دیکھ رہے؟';

  @override
  String get reportAnIssue => 'مسئلہ رپورٹ کریں';

  @override
  String get pairingTitleOmi => 'Omi کو چلائیں';

  @override
  String get pairingDescOmi =>
      'بٹن کو دبائے رکھیں، یہاں تک کہ Omi وائبریٹ کرے۔ سرخ روشنی کا مطلب ہے کہ یہ آن ہے اور جوڑنے کے لیے تیار ہے۔';

  @override
  String get pairingTitleOmiDevkit => 'Omi DevKit کو جوڑنے کی حالت میں رکھیں';

  @override
  String get pairingDescOmiDevkit =>
      'چلانے کے لیے بٹن کو ایک بار دبائیں۔ جوڑنے کی حالت میں LED بنفشی رنگ میں جھلکے گی۔';

  @override
  String get pairingTitleOmiGlass => 'Omi Glass کو چلائیں';

  @override
  String get pairingDescOmiGlass => 'سائیڈ بٹن کو 3 سیکنڈ کے لیے دبا کر چلائیں۔';

  @override
  String get pairingTitlePlaudNote => 'Plaud Note کو جوڑنے کی حالت میں رکھیں';

  @override
  String get pairingDescPlaudNote =>
      'سائیڈ بٹن کو 2 سیکنڈ کے لیے دبائے رکھیں۔ جوڑنے کے لیے تیار ہونے پر سرخ LED جھلکے گی۔';

  @override
  String get pairingTitleBee => 'Bee کو جوڑنے کی حالت میں رکھیں';

  @override
  String get pairingDescBee => 'بٹن کو 5 بار لگاتار دبائیں۔ روشنی نیلے اور سبز رنگ میں جھلکنا شروع ہوگی۔';

  @override
  String get pairingTitleLimitless => 'Limitless کو جوڑنے کی حالت میں رکھیں';

  @override
  String get pairingDescLimitless =>
      'جب کوئی روشنی نظر آئے تو ایک بار دبائیں اور پھر دبائے رکھیں جب تک ڈیوائس گلابی روشنی نہ دکھائے، پھر چھوڑیں۔';

  @override
  String get pairingTitleFriendPendant => 'Friend Pendant کو جوڑنے کی حالت میں رکھیں';

  @override
  String get pairingDescFriendPendant =>
      'لاکیٹ پر بٹن دبائیں تاکہ یہ چلے۔ یہ خودکار طور پر جوڑنے کی حالت میں داخل ہوگا۔';

  @override
  String get pairingTitleFieldy => 'Fieldy کو جوڑنے کی حالت میں رکھیں';

  @override
  String get pairingDescFieldy => 'روشنی ظاہر ہونے تک ڈیوائس کو دبائے رکھیں تاکہ یہ چلے۔';

  @override
  String get pairingTitleAppleWatch => 'Apple Watch کو منسلک کریں';

  @override
  String get pairingDescAppleWatch =>
      'اپنی Apple Watch پر Omi ایپ کو انسٹال اور کھولیں، پھر ایپ میں Connect کو ٹیپ کریں۔';

  @override
  String get pairingTitleNeoOne => 'Neo One کو جوڑنے کی حالت میں رکھیں';

  @override
  String get pairingDescNeoOne => 'پاور بٹن کو دبائے رکھیں جب تک LED جھلکے۔ ڈیوائس دریافت ہونے کے قابل ہوگا۔';

  @override
  String get downloadingFromDevice => 'ڈیوائس سے ڈاؤن لوڈ ہو رہا ہے';

  @override
  String get reconnectingToInternet => 'انٹرنیٹ سے دوبارہ منسلک ہو رہے ہیں…';

  @override
  String uploadingToCloud(int current, int total) {
    return '$current میں سے $total اپ لوڈ ہو رہے ہیں';
  }

  @override
  String get processingOnServer => 'سرور پر پروسیس ہو رہا ہے…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'پروسیس ہو رہا ہے… $current/$total حصے';
  }

  @override
  String get processedStatus => 'پروسیس شدہ';

  @override
  String get corruptedStatus => 'خراب';

  @override
  String nPending(int count) {
    return '$count زیرِ التوا';
  }

  @override
  String nProcessed(int count) {
    return '$count پروسیس شدہ';
  }

  @override
  String get synced => 'ہم آہنگ';

  @override
  String get noPendingRecordings => 'کوئی زیرِ التوا ریکارڈنگ نہیں';

  @override
  String get noProcessedRecordings => 'ابھی کوئی پروسیس شدہ ریکارڈنگ نہیں';

  @override
  String get pending => 'زیرِ التوا';

  @override
  String whatsNewInVersion(String version) {
    return '$version میں کیا نیا ہے';
  }

  @override
  String get addToYourTaskList => 'اپنی ٹاسک فہرست میں شامل کریں؟';

  @override
  String get failedToCreateShareLink => 'شیئر لنک بنانا ناکام';

  @override
  String get deleteGoal => 'مقصد حذف کریں';

  @override
  String get deviceUpToDate => 'آپ کا ڈیوائس جدید ہے';

  @override
  String get wifiConfiguration => 'WiFi کنفیگریشن';

  @override
  String get wifiConfigurationSubtitle => 'فرم ویئر ڈاؤن لوڈ کرنے کی اجازت دینے کے لیے اپنے WiFi کی اعتبارات درج کریں۔';

  @override
  String get networkNameSsid => 'نیٹ ورک کا نام (SSID)';

  @override
  String get enterWifiNetworkName => 'WiFi نیٹ ورک کا نام درج کریں';

  @override
  String get enterWifiPassword => 'WiFi پاس ورڈ درج کریں';

  @override
  String get appIconLabel => 'ایپ آئیکن';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'یہاں ہے جو میں آپ کے بارے میں جانتا ہوں';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'یہ نقشہ اپڈیٹ ہوتا ہے جب Omi آپ کی بات چیت سے سیکھتا ہے۔';

  @override
  String get apiEnvironment => 'API ماحول';

  @override
  String get production => 'پروڈکشن';

  @override
  String get staging => 'اسٹیجنگ';

  @override
  String get switchRequiresRestart => 'سوئچ کرنے کے لیے ایپ ری سٹارٹ ضروری ہے';

  @override
  String get switchApiConfirmTitle => 'API ماحول سوئچ کریں';

  @override
  String switchApiConfirmBody(String environment) {
    return '$environment میں سوئچ کریں؟ تبدیلیوں کو نافذ کرنے کے لیے آپ کو ایپ کو بند اور دوبارہ کھولنا ہوگا۔';
  }

  @override
  String get switchAndRestart => 'سوئچ';

  @override
  String get stagingDisclaimer =>
      'اسٹیجنگ خرابیوں سے بھرپور ہو سکتی ہے، غیر مستقل کارکردگی رکھتی ہے، اور ڈیٹا کھو سکتا ہے۔ صرف ٹیسٹنگ کے لیے استعمال کریں۔';

  @override
  String get apiEnvSavedRestartRequired => 'محفوظ ہو گیا۔ لاگو کرنے کے لیے ایپ کو بند اور دوبارہ کھولیں۔';

  @override
  String get shared => 'شیئر شدہ';

  @override
  String get onlyYouCanSeeConversation => 'صرف آپ یہ بات چیت دیکھ سکتے ہیں';

  @override
  String get anyoneWithLinkCanView => 'لنک والا کوئی بھی دیکھ سکتا ہے';

  @override
  String get tasksCleanTodayTitle => 'آج کے ٹاسکس صاف کریں؟';

  @override
  String get tasksCleanTodayMessage => 'یہ صرف مہلت ہٹائے گا';

  @override
  String get tasksOverdue => 'تاخیر سے';

  @override
  String get phoneCallsWithOmi => 'Omi کے ساتھ فون کالیں';

  @override
  String get phoneCallsSubtitle => 'حقیقی وقت میں نسخہ کے ساتھ کالیں کریں';

  @override
  String get phoneSetupStep1Title => 'اپنا فون نمبر تصدیق کریں';

  @override
  String get phoneSetupStep1Subtitle => 'ہم آپ کو کال کریں گے تاکہ اس کی تصدیق کر سکیں کہ یہ آپ کا ہے';

  @override
  String get phoneSetupStep2Title => 'تصدیق کوڈ درج کریں';

  @override
  String get phoneSetupStep2Subtitle => 'ایک مختصر کوڈ جو آپ کال پر درج کریں گے';

  @override
  String get phoneSetupStep3Title => 'اپنے رابطوں کو کال کرنا شروع کریں';

  @override
  String get phoneSetupStep3Subtitle => 'حقیقی وقت میں نسخہ کے ساتھ';

  @override
  String get phoneGetStarted => 'شروع کریں';

  @override
  String get callRecordingConsentDisclaimer => 'کال ریکارڈنگ کے لیے آپ کے علاقے میں رضامندی کی ضرورت ہو سکتی ہے';

  @override
  String get enterYourNumber => 'اپنا نمبر درج کریں';

  @override
  String get phoneNumberCallerIdHint => 'تصدیق ہونے کے بعد، یہ آپ کا کال کنندہ ID بن جاتا ہے';

  @override
  String get phoneNumberHint => 'فون نمبر';

  @override
  String get failedToStartVerification => 'تصدیق شروع کرنا ناکام';

  @override
  String get phoneContinue => 'جاری رکھیں';

  @override
  String get verifyYourNumber => 'اپنا نمبر تصدیق کریں';

  @override
  String get answerTheCallFrom => 'سے آنے والی کال کا جواب دیں';

  @override
  String get onTheCallEnterThisCode => 'کال پر یہ کوڈ درج کریں';

  @override
  String get followTheVoiceInstructions => 'آواز کی ہدایات پر عمل کریں';

  @override
  String get statusCalling => 'کال ہو رہی ہے…';

  @override
  String get statusCallInProgress => 'کال جاری ہے';

  @override
  String get statusVerifiedLabel => 'تصدیق شدہ';

  @override
  String get statusCallMissed => 'کال مسڑ ہو گئی';

  @override
  String get statusTimedOut => 'وقت ختم ہو گیا';

  @override
  String get phoneTryAgain => 'دوبارہ کوشش کریں';

  @override
  String get phonePageTitle => 'فون';

  @override
  String get phoneContactsTab => 'رابطے';

  @override
  String get phoneKeypadTab => 'کی پیڈ';

  @override
  String get grantContactsAccess => 'اپنے رابطوں تک رسائی کی اجازت دیں';

  @override
  String get phoneAllow => 'اجازت دیں';

  @override
  String get phoneSearchHint => 'تلاش';

  @override
  String get phoneNoContactsFound => 'کوئی رابطہ نہیں ملا';

  @override
  String get phoneEnterNumber => 'نمبر درج کریں';

  @override
  String get failedToStartCall => 'کال شروع کرنا ناکام';

  @override
  String get callStateConnecting => 'منسلک ہو رہے ہیں…';

  @override
  String get callStateRinging => 'بجائی جا رہی ہے…';

  @override
  String get callStateEnded => 'کال ختم ہو گئی';

  @override
  String get callStateFailed => 'کال ناکام';

  @override
  String get transcriptPlaceholder => 'نسخہ یہاں ظاہر ہوگا…';

  @override
  String get phoneUnmute => 'آواز کھولیں';

  @override
  String get phoneMute => 'خاموش کریں';

  @override
  String get phoneSpeaker => 'اسپیکر';

  @override
  String get phoneEndCall => 'ختم کریں';

  @override
  String get phoneCallSettingsTitle => 'فون کال کی ترتیبات';

  @override
  String get showPhoneCallButtonTitle => 'فون کال بٹن دکھائیں';

  @override
  String get showPhoneCallButtonDesc => 'ہوم اسکرین پر فون کال بٹن دکھائیں';

  @override
  String get yourVerifiedNumbers => 'آپ کے تصدیق شدہ نمبر';

  @override
  String get verifiedNumbersDescription => 'جب آپ کسی کو کال کریں گے، تو وہ اپنے فون پر یہ نمبر دیکھے گا';

  @override
  String get noVerifiedNumbers => 'کوئی تصدیق شدہ نمبر نہیں';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return '$phoneNumber حذف کریں؟';
  }

  @override
  String get deletePhoneNumberWarning => 'کالیں کرنے کے لیے دوبارہ تصدیق کرنی ہوگی';

  @override
  String get phoneDeleteButton => 'حذف';

  @override
  String verifiedMinutesAgo(int minutes) {
    return '${minutes}m پہلے تصدیق شدہ';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return '${hours}h پہلے تصدیق شدہ';
  }

  @override
  String verifiedDaysAgo(int days) {
    return '${days}d پہلے تصدیق شدہ';
  }

  @override
  String verifiedOnDate(String date) {
    return '$date کو تصدیق شدہ';
  }

  @override
  String get verifiedFallback => 'تصدیق شدہ';

  @override
  String get callAlreadyInProgress => 'پہلے سے ایک کال جاری ہے';

  @override
  String get failedToGetCallToken => 'کال ٹوکن حاصل کرنا ناکام۔ پہلے اپنا فون نمبر تصدیق کریں۔';

  @override
  String get failedToInitializeCallService => 'کال سروس شروع کرنا ناکام';

  @override
  String get speakerLabelYou => 'آپ';

  @override
  String get speakerLabelUnknown => 'نامعلوم';

  @override
  String get showDailyScoreOnHomepage => 'ہوم پیج پر روزانہ کا اسکور دکھائیں';

  @override
  String get showTasksOnHomepage => 'ہوم پیج پر ٹاسکس دکھائیں';

  @override
  String get phoneCallsUnlimitedOnly => 'Omi کے ذریعے فون کالیں';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Omi کے ذریعے کالیں کریں اور حقیقی وقت میں نسخہ، خودکار خلاصے، اور بہت کچھ حاصل کریں۔ صرف غیر محدود منصوبے کے صارفین کے لیے دستیاب۔';

  @override
  String get phoneCallsUpsellFeature1 => 'ہر کال کی حقیقی وقت میں نقل';

  @override
  String get phoneCallsUpsellFeature2 => 'خودکار کال خلاصے اور کام';

  @override
  String get phoneCallsUpsellFeature3 => 'وصول کنندگان آپ کا اصل نمبر دیکھتے ہیں، بے ترتیب نہیں';

  @override
  String get phoneCallsUpgradeButton => 'غیر محدود میں اپ گریڈ کریں';

  @override
  String get phoneCallsMaybeLater => 'شاید بعد میں';

  @override
  String get deleteSynced => 'ہم آہنگ حذف کریں';

  @override
  String get deletePending => 'زیرِ التوا حذف کریں';

  @override
  String get deleteAll => 'سب حذف کریں';

  @override
  String nFiles(int count) {
    return '$count ریکارڈنگز';
  }

  @override
  String get manageStorage => 'اسٹوریج منظم کریں';

  @override
  String get phoneKeypad => 'کی پیڈ';

  @override
  String get phoneHideKeypad => 'کی پیڈ چھپائیں';

  @override
  String get fairUsePolicy => 'منصفانہ استعمال';

  @override
  String get fairUseLoadError => 'منصفانہ استعمال کی حالت لوڈ نہیں کر سکے۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get fairUseStatusNormal => 'آپ کا استعمال عام حدود میں ہے۔';

  @override
  String get fairUseStageNormal => 'عام';

  @override
  String get fairUseStageWarning => 'انتباہ';

  @override
  String get fairUseStageThrottle => 'موڑا گیا';

  @override
  String get fairUseStageRestrict => 'محدود';

  @override
  String get fairUseSpeechUsage => 'تقریر کا استعمال';

  @override
  String get fairUseToday => 'آج';

  @override
  String get fairUse3Day => '3 دن کی رولنگ';

  @override
  String get fairUseWeekly => 'ہفتہ وار رولنگ';

  @override
  String get fairUseAboutTitle => 'منصفانہ استعمال کے بارے میں';

  @override
  String get fairUseAboutBody =>
      'Omi ذاتی بات چیت، میٹنگز اور لائیو تعاملات کے لیے بنایا گیا ہے۔ استعمال کو بولنے میں صرف ہونے والے وقت سے ماپا جاتا ہے، جڑے رہنے کے وقت سے نہیں۔ اگر آپ کا استعمال عام ذاتی استعمال سے کہیں زیادہ ہو، تو پہلے آپ کو انتباہ ملے گا۔ مسلسل بھاری استعمال ٹرانسکرپشن کو سست یا محدود کر سکتا ہے۔';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef کاپی ہو گیا';
  }

  @override
  String get fairUseDailyTranscription => 'روزانہ کی نقل';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '${used}m / ${limit}m';
  }

  @override
  String get fairUseBudgetExhausted => 'روزانہ کی نقل کی حد پوری ہو گئی';

  @override
  String fairUseBudgetResetsAt(String time) {
    return '$time پر دوبارہ سیٹ ہوتا ہے';
  }

  @override
  String get transcriptionPaused => 'ریکارڈ ہو رہا ہے، دوبارہ منسلک ہو رہے ہیں';

  @override
  String get transcriptionPausedReconnecting => 'ابھی ریکارڈ ہو رہا ہے — نقل سے دوبارہ منسلک ہو رہے ہیں…';

  @override
  String fairUseBannerStatus(String status) {
    return 'منصفانہ استعمال: $status';
  }

  @override
  String get improveConnectionTitle => 'منسلکی بہتر بنائیں';

  @override
  String get improveConnectionContent =>
      'ہم نے بہتر بنایا ہے کہ Omi آپ کے ڈیوائس سے کیسے منسلک رہتا ہے۔ اس کو فعال کرنے کے لیے، براہ کرم ڈیوائس معلومات کے صفحے پر جائیں، \"ڈیوائس کو ڈسکنیکٹ کریں\" کو ٹیپ کریں، اور پھر اپنے ڈیوائس کو دوبارہ جوڑیں۔';

  @override
  String get improveConnectionAction => 'سمجھ گئے';

  @override
  String clockSkewWarning(int minutes) {
    return 'آپ کی ڈیوائس کی گھڑی ~$minutes منٹ کی غلطی سے ہے۔ اپنی تاریخ اور وقت کی ترتیبات کو چیک کریں۔';
  }

  @override
  String get omisStorage => 'Omi کی اسٹوریج';

  @override
  String get phoneStorage => 'فون کی اسٹوریج';

  @override
  String get cloudStorage => 'کلاؤڈ اسٹوریج';

  @override
  String get howSyncingWorks => 'ہم آہنگی کیسے کام کرتی ہے';

  @override
  String get noSyncedRecordings => 'ابھی کوئی ہم آہنگ ریکارڈنگ نہیں';

  @override
  String get recordingsSyncAutomatically => 'ریکارڈنگز خودکار طور پر ہم آہنگ ہوتی ہیں — کوئی کارروائی کی ضرورت نہیں۔';

  @override
  String get filesDownloadedUploadedNextTime => 'پہلے سے ڈاؤن لوڈ کی گئی فائلیں اگلی بار اپ لوڈ ہوں گی۔';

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
  String get tapToView => 'دیکھنے کے لیے ٹیپ کریں';

  @override
  String get syncFailed => 'ہم آہنگی ناکام';

  @override
  String get keepSyncing => 'ہم آہنگی جاری رکھیں';

  @override
  String get cancelSyncQuestion => 'ہم آہنگی منسوخ کریں؟';

  @override
  String get phoneStorageDesc =>
      'جب Omi دوبارہ منسلک ہوتا ہے، تو ریکارڈنگز خودکار طور پر آپ کے فون میں منتقل ہوتی ہیں اپ لوڈ کرنے سے پہلے ایک عارضی رکھنے والے علاقے کے طور پر۔';

  @override
  String get cloudStorageDesc =>
      'اپ لوڈ ہونے کے بعد، آپ کی ریکارڈنگز پروسیس اور نقل ہوتی ہیں۔ بات چیت ایک منٹ میں دستیاب ہوں گی۔';

  @override
  String get tipKeepPhoneNearby => 'تیز ہم آہنگی کے لیے اپنے فون کو قریب رکھیں';

  @override
  String get tipStableInternet => 'مستحکم انٹرنیٹ کلاؤڈ اپ لوڈز کو تیز کرتا ہے';

  @override
  String get tipAutoSync => 'ریکارڈنگز خودکار طور پر ہم آہنگ ہوتی ہیں';

  @override
  String get storageSection => 'اسٹوریج';

  @override
  String get permissions => 'اجازتیں';

  @override
  String get permissionEnabled => 'فعال';

  @override
  String get permissionEnable => 'فعال کریں';

  @override
  String get permissionsPageDescription =>
      'Omi ان اجازتوں کو آپ کے ڈیوائس سے جڑنے، آڈیو ریکارڈ کرنے، پس منظر میں کام جاری رکھنے، یاد دہانیاں بھیجنے اور یہ نوٹ کرنے کے لیے استعمال کرتا ہے کہ بات چیتیں کہاں ہوئیں۔';

  @override
  String get permissionsRequiredDescription =>
      'Omi کو صحیح طریقے سے کام کرنے کے لیے کچھ اجازتوں کی ضرورت ہے۔ براہ کرم جاری رکھنے کے لیے انہیں منظور کریں۔';

  @override
  String get permissionsSetupTitle => 'بہترین تجربہ حاصل کریں';

  @override
  String get permissionsChangeAnytime => 'آپ یہ ترتیبات میں کسی بھی وقت تبدیل کر سکتے ہیں > اجازتیں';

  @override
  String get location => 'مقام';

  @override
  String get microphone => 'مائکروفون';

  @override
  String get whyAreYouCanceling => 'آپ منسوخ کیوں کر رہے ہیں؟';

  @override
  String get cancelReasonSubtitle => 'کیا آپ ہمیں بتا سکتے ہیں کہ آپ کیوں جا رہے ہیں؟';

  @override
  String get cancelReasonTooExpensive => 'بہت مہنگا';

  @override
  String get cancelReasonNotUsing => 'اتنا استعمال نہیں';

  @override
  String get cancelReasonMissingFeatures => 'خصوصیات نہیں ہیں';

  @override
  String get cancelReasonAudioQuality => 'آڈیو/نقل کی معیار';

  @override
  String get cancelReasonBatteryDrain => 'بیٹری کی کھپت کی فکر';

  @override
  String get cancelReasonFoundAlternative => 'متبادل ڈھونڈا';

  @override
  String get cancelReasonOther => 'دیگر';

  @override
  String get tellUsMore => 'ہمیں مزید بتائیں (اختیاری)';

  @override
  String get cancelReasonDetailHint => 'ہم کسی بھی رائے کی تعریف کرتے ہیں…';

  @override
  String get justAMoment => 'برائے کرم ایک لمحہ انتظار کریں';

  @override
  String get cancelConsequencesSubtitle =>
      'ہم منسوخ کرنے کی بجائے اپنی دوسری اختیارات کی تلاش کرنے کی سختی سے سفارش کرتے ہیں۔';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'آپ کا منصوبہ $date تک فعال رہے گا۔ اس کے بعد، آپ کو محدود خصوصیات کے ساتھ مفت ورژن میں منتقل کیا جائے گا۔';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'آپ کا مفت ٹرائل $date تک چلے گا۔ اس سے پہلے آپ کچھ ادا نہیں کرتے۔';
  }

  @override
  String get keepMyTrial => 'میرا ٹرائل رکھیں';

  @override
  String get ifYouCancel => 'اگر آپ منسوخ کریں:';

  @override
  String get cancelConsequenceNoAccess => 'کلاؤڈ ٹرانسکرپشن مفت پلان کے ماہانہ گھنٹوں تک محدود ہے۔';

  @override
  String get cancelConsequenceBattery => 'مفت کلاؤڈ گھنٹوں کے بعد، آپ معاون فون پر ٹرانسکرائب کر سکتے ہیں۔';

  @override
  String get cancelConsequenceSpeakers => 'دوسرے لوگوں کو آواز سے نہیں پہچان سکتا۔';

  @override
  String get confirmAndCancel => 'تصدیق اور منسوخ کریں';

  @override
  String get cancelConsequencePhoneCalls => 'فون کال میں حقیقی وقت میں نقل نہیں';

  @override
  String get feedbackTitleTooExpensive => 'آپ کے لیے کون سی قیمت کام کرے گی؟';

  @override
  String get feedbackTitleMissingFeatures => 'آپ کو کون سی خصوصیات نہیں ہیں؟';

  @override
  String get feedbackTitleAudioQuality => 'آپ نے کون سے مسائل کا سامنا کیا؟';

  @override
  String get feedbackTitleBatteryDrain => 'ہمیں بیٹری کے مسائل کے بارے میں بتائیں';

  @override
  String get feedbackTitleFoundAlternative => 'آپ کس چیز میں تبدیل ہو رہے ہیں؟';

  @override
  String get feedbackTitleNotUsing => 'Omi کو کیا زیادہ استعمال کرے گا؟';

  @override
  String get feedbackSubtitleTooExpensive => 'آپ کی رائے ہمیں صحیح توازن تلاش کرنے میں مدد دیتی ہے۔';

  @override
  String get feedbackSubtitleMissingFeatures => 'ہم ہمیشہ بناتے ہیں — یہ ہمیں ترجیح دینے میں مدد دیتا ہے۔';

  @override
  String get feedbackSubtitleAudioQuality => 'ہم یہ سمجھنا چاہتے ہیں کہ کیا غلط ہوا۔';

  @override
  String get feedbackSubtitleBatteryDrain => 'یہ ہمارے ہارڈ ویئر ٹیم کو بہتر بنانے میں مدد دیتا ہے۔';

  @override
  String get feedbackSubtitleFoundAlternative => 'ہم یہ سیکھنا چاہتے ہیں کہ آپ کو کیا متاثر کیا۔';

  @override
  String get feedbackSubtitleNotUsing => 'ہم Omi کو آپ کے لیے زیادہ مفید بنانا چاہتے ہیں۔';

  @override
  String get deviceDiagnostics => 'ڈیوائس کی تشخیص';

  @override
  String get signalStrength => 'سگنل کی طاقت';

  @override
  String get connectionUptime => 'اپ ٹائم';

  @override
  String get reconnections => 'دوبارہ منسلکی';

  @override
  String get disconnectHistory => 'ڈسکنیکٹ کی تاریخ';

  @override
  String get noDisconnectsRecorded => 'کوئی ڈسکنیکٹ ریکارڈ نہیں ہوا';

  @override
  String get diagnostics => 'تشخیص';

  @override
  String get waitingForData => 'ڈیٹا کے انتظار میں…';

  @override
  String get liveRssiOverTime => 'وقت کے ساتھ RSSI کی زندگی';

  @override
  String get noRssiDataYet => 'ابھی کوئی RSSI ڈیٹا نہیں';

  @override
  String get collectingData => 'ڈیٹا جمع ہو رہا ہے…';

  @override
  String get cleanDisconnect => 'صاف ڈسکنیکٹ';

  @override
  String get connectionTimeout => 'منسلکی ختم ہو گئی';

  @override
  String get remoteDeviceTerminated => 'دور ڈیوائس ختم ہو گیا';

  @override
  String get pairedToAnotherPhone => 'دوسرے فون سے جوڑے گئے';

  @override
  String get linkKeyMismatch => 'لنک کی غلط مماثلت';

  @override
  String get connectionFailed => 'منسلکی ناکام';

  @override
  String get appClosed => 'ایپ بند ہو گئی';

  @override
  String get manualDisconnect => 'دستی ڈسکنیکٹ';

  @override
  String lastNEvents(int count) {
    return 'آخری $count واقعات';
  }

  @override
  String get signal => 'سگنل';

  @override
  String get battery => 'بیٹری';

  @override
  String get excellent => 'بہترین';

  @override
  String get good => 'اچھا';

  @override
  String get fair => 'منصفانہ';

  @override
  String get weak => 'کمزور';

  @override
  String gattError(String code) {
    return 'GATT خرابی ($code)';
  }

  @override
  String get batteryHistory => 'بیٹری';

  @override
  String get noBatteryDataYet => 'ابھی تک کوئی بیٹری ڈیٹا نہیں';

  @override
  String get day => 'دن';

  @override
  String get week => 'ہفتہ';

  @override
  String get rollbackToStableFirmware => 'مستحکم فرم ویئر پر واپس لیں';

  @override
  String get rollbackConfirmTitle => 'فرم ویئر واپس لیں؟';

  @override
  String rollbackConfirmMessage(String version) {
    return 'یہ آپ کے موجودہ فرم ویئر کو تازہ ترین مستحکم ورژن ($version) سے بدل دے گا۔ اپ ڈیٹ کے بعد آپ کا ڈیوائس دوبارہ شروع ہوگا۔';
  }

  @override
  String get stableFirmware => 'مستحکم فرم ویئر';

  @override
  String get fetchingStableFirmware => 'تازہ ترین مستحکم فرم ویئر حاصل ہو رہا ہے…';

  @override
  String get noStableFirmwareFound => 'آپ کے ڈیوائس کے لیے مستحکم فرم ویئر ورژن نہیں مل سکا۔';

  @override
  String get installStableFirmware => 'مستحکم فرم ویئر انسٹال کریں';

  @override
  String get alreadyOnStableFirmware => 'آپ پہلے سے تازہ ترین مستحکم ورژن پر ہیں۔';

  @override
  String audioSavedLocally(String duration) {
    return '$duration آڈیو مقامی طور پر محفوظ ہے';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'ٹرانسکرپشن کے لیے $duration کا آڈیو اپ لوڈ ہو رہا ہے…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'اپ لوڈ دوبارہ کیا جا رہا ہے… $duration کا آڈیو آپ کے فون پر محفوظ ہے';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'اپ لوڈ ناکام ہو گیا — $duration کا آڈیو آپ کے فون پر محفوظ ہے۔ دوبارہ کوشش کرنے کے لیے تھپتھپائیں۔';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'اپ لوڈ ناکام ہو گیا — $duration کا آڈیو آپ کے فون پر محفوظ ہے۔';
  }

  @override
  String get listeningTranscriptWillAppear => 'سن رہے ہیں… ٹرانسکرپٹ یہاں ظاہر ہوگا۔';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'آف لائن ریکارڈنگ — آپ کے دوبارہ آن لائن آنے پر ٹرانسکرپٹ اپ ڈیٹ ہو جائے گا۔';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'ٹرانسکرپشن دستیاب نہیں — ریکارڈنگ جاری ہے اور آپ کا آڈیو محفوظ ہو رہا ہے۔';

  @override
  String get captureNoAudioFromPendant => 'پینڈنٹ سے کوئی آڈیو نہیں';

  @override
  String get capturing => 'کیپچر ہو رہا ہے';

  @override
  String get capturingPhotos => 'تصاویر کیپچر ہو رہی ہیں';

  @override
  String get willSyncAutomatically => 'خودکار طور پر ہم آہنگ ہوگا';

  @override
  String get enableLocationTitle => 'مقام فعال کریں';

  @override
  String get enableLocationDescription => 'قریبی بلیو ٹوتھ ڈیوائسز تلاش کرنے کے لیے مقام کی اجازت ضروری ہے۔';

  @override
  String get voiceRecordingFound => 'ریکارڈنگ ملی';

  @override
  String get transcriptionConnecting => 'نقل منسلک ہو رہی ہے…';

  @override
  String get transcriptionReconnecting => 'نقل دوبارہ منسلک ہو رہی ہے…';

  @override
  String get transcriptionUnavailable => 'نقل دستیاب نہیں';

  @override
  String get audioOutput => 'آڈیو آؤٹ پٹ';

  @override
  String get firmwareWarningTitle => 'اہم: اپ ڈیٹ سے پہلے پڑھیں';

  @override
  String get firmwareFormatWarning =>
      'یہ فرم ویئر SD کارڈ کو فارمیٹ کرے گا۔ براہ کرم اپ گریڈ کرنے سے پہلے یقینی بنائیں کہ تمام آف لائن ڈیٹا مطابقت پذیر ہو چکا ہے۔\n\nاگر اس ورژن کو انسٹال کرنے کے بعد سرخ روشنی چمکتی نظر آئے تو پریشان نہ ہوں۔ بس آلے کو ایپ سے جوڑیں اور یہ نیلا ہو جانا چاہیے۔ سرخ روشنی کا مطلب ہے کہ آلے کی گھڑی ابھی تک مطابقت پذیر نہیں ہوئی۔';

  @override
  String get continueAnyway => 'جاری رکھیں';

  @override
  String get tasksClearCompleted => 'مکمل کو صاف کریں';

  @override
  String get tasksSelectAll => 'سب منتخب کریں';

  @override
  String tasksDeleteSelected(int count) {
    return '$count کام حذف کریں';
  }

  @override
  String get tasksMarkComplete => 'مکمل کے طور پر نشان زد';

  @override
  String get appleHealthManageNote =>
      'Omi، Apple کے HealthKit فریم ورک کے ذریعے Apple Health تک رسائی حاصل کرتا ہے۔ آپ کسی بھی وقت iOS کی ترتیبات سے رسائی منسوخ کر سکتے ہیں۔';

  @override
  String get appleHealthConnectCta => 'Apple Health سے منسلک کریں';

  @override
  String get appleHealthDisconnectCta => 'Apple Health منقطع کریں';

  @override
  String get appleHealthConnectedBadge => 'منسلک';

  @override
  String get appleHealthFeatureChatTitle => 'اپنی صحت کے بارے میں گفتگو کریں';

  @override
  String get appleHealthFeatureChatDesc => 'Omi سے اپنے قدم، نیند، دل کی دھڑکن اور ورزشوں کے بارے میں پوچھیں۔';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'صرف پڑھنے کی رسائی';

  @override
  String get appleHealthFeatureReadOnlyDesc =>
      'Omi کبھی Apple Health میں نہیں لکھتا اور نہ ہی آپ کا ڈیٹا تبدیل کرتا ہے۔';

  @override
  String get appleHealthFeatureSecureTitle => 'محفوظ ہم وقت سازی';

  @override
  String get appleHealthFeatureSecureDesc =>
      'آپ کا Apple Health ڈیٹا نجی طور پر آپ کے Omi اکاؤنٹ کے ساتھ ہم وقت ہوتا ہے۔';

  @override
  String get appleHealthDeniedTitle => 'Apple Health تک رسائی مسترد';

  @override
  String get appleHealthDeniedBody =>
      'Omi کو آپ کا Apple Health ڈیٹا پڑھنے کی اجازت نہیں ہے۔ اسے iOS ترتیبات ← پرائیویسی اور سیکیورٹی ← Health ← Omi میں فعال کریں۔';

  @override
  String get deleteFlowReasonTitle => 'آپ کیوں جا رہے ہیں؟';

  @override
  String get deleteFlowReasonSubtitle => 'آپ کا فیڈ بیک ہمیں Omi کو سب کے لیے بہتر بنانے میں مدد کرتا ہے۔';

  @override
  String get deleteReasonPrivacy => 'رازداری کے خدشات';

  @override
  String get deleteReasonNotUsing => 'اتنا زیادہ استعمال نہیں کرتا';

  @override
  String get deleteReasonMissingFeatures => 'جن فیچرز کی ضرورت ہے وہ موجود نہیں';

  @override
  String get deleteReasonTechnicalIssues => 'بہت زیادہ تکنیکی مسائل';

  @override
  String get deleteReasonFoundAlternative => 'کچھ اور استعمال کر رہا ہوں';

  @override
  String get deleteReasonTakingBreak => 'بس تھوڑا وقفہ لے رہا ہوں';

  @override
  String get deleteReasonOther => 'دیگر';

  @override
  String get deletePauseInsteadTitle => 'اس کے بجائے Omi کو روک دیں؟';

  @override
  String get deletePauseInsteadSubtitle => 'ریکارڈنگ روکیں اور سب کچھ محفوظ رکھیں۔ جب چاہیں واپس آئیں۔';

  @override
  String get deletePauseRecordingLine => 'ریکارڈنگ رک جائے گی۔ آپ کی غیر موجودگی میں کچھ نیا ریکارڈ نہیں ہوگا۔';

  @override
  String get deletePauseKeepLine => 'آپ کی یادیں، گفتگوئیں اور ایپس بالکل ویسی ہی رہیں گی۔';

  @override
  String get deletePauseReturnLine =>
      'آپ سائن اِن رہیں گے۔ جب چاہیں ریکارڈنگ دوبارہ شروع کریں۔ آپ کی سبسکرپشن میں کوئی تبدیلی نہیں ہوگی۔';

  @override
  String get pauseOmiButton => 'Omi روک دیں';

  @override
  String get continueDeletingButton => 'حذف کرنا جاری رکھیں';

  @override
  String get deleteFlowFeedbackTitle => 'مزید بتائیں';

  @override
  String get deleteFlowFeedbackSubtitle => 'کس چیز سے Omi آپ کے لیے کام کرتا؟';

  @override
  String get deleteFlowFeedbackHint => 'اختیاری — آپ کے خیالات ہمیں بہتر پروڈکٹ بنانے میں مدد دیتے ہیں۔';

  @override
  String get deleteFlowConfirmTitle => 'اپنا اکاؤنٹ حذف کریں؟';

  @override
  String get deleteFlowConfirmSubtitle => 'اسے واپس نہیں کیا جا سکتا، سپورٹ کے ذریعے بھی نہیں۔';

  @override
  String get deleteConsequenceSubscription => 'کوئی بھی فعال سبسکرپشن منسوخ کر دی جائے گی۔';

  @override
  String get deleteConsequenceNoRecovery => 'آپ کا اکاؤنٹ بحال نہیں ہو سکتا — سپورٹ بھی نہیں کر سکتی۔';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'آپ کی $count ریکارڈنگز ابھی پراسیس ہو رہی ہیں۔ اب حذف کرنے سے یہ ضائع ہو جائیں گی۔',
      one: 'آپ کی 1 ریکارڈنگ ابھی پراسیس ہو رہی ہے۔ اب حذف کرنے سے یہ ضائع ہو جائے گی۔',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'اپنا اکاؤنٹ بحال کرنے کے لیے $days دن کے اندر دوبارہ سائن اِن کریں۔',
      one: 'اپنا اکاؤنٹ بحال کرنے کے لیے 1 دن کے اندر دوبارہ سائن اِن کریں۔',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'تصدیق کے لیے DELETE ٹائپ کریں';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'اکاؤنٹ مستقل طور پر حذف کریں';

  @override
  String get keepMyAccount => 'میرا اکاؤنٹ برقرار رکھیں';

  @override
  String get deleteAccountFailed => 'آپ کا اکاؤنٹ حذف نہیں ہو سکا۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get planUpdate => 'پلان اپ ڈیٹ';

  @override
  String get upgradeYourPlan => 'اپنا پلان اپ گریڈ کریں';

  @override
  String get youAreOnAPaidPlan => 'آپ ایک ادا شدہ پلان پر ہیں۔';

  @override
  String get chatTitle => 'چیٹ';

  @override
  String get chatMessages => 'پیغامات';

  @override
  String get unlimitedChatThisMonth => 'اس مہینے لامحدود چیٹ پیغامات';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used / $limit کمپیوٹ بجٹ استعمال ہوا';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return 'اس مہینے $used / $limit پیغامات استعمال ہوئے';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit استعمال ہوا';
  }

  @override
  String get chatLimitReachedUpgrade => 'چیٹ کی حد پوری ہو گئی۔ مزید پیغامات کے لیے اپ گریڈ کریں۔';

  @override
  String get chatLimitReachedTitle => 'چیٹ کی حد پوری ہو گئی';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'آپ نے $plan پلان پر $limitDisplay میں سے $used استعمال کیے ہیں۔';
  }

  @override
  String resetsInDays(int count) {
    return '$count دنوں میں ری سیٹ ہوگا';
  }

  @override
  String resetsInHours(int count) {
    return '$count گھنٹوں میں ری سیٹ ہوگا';
  }

  @override
  String get resetsSoon => 'جلد ری سیٹ ہوگا';

  @override
  String get upgradePlan => 'پلان اپ گریڈ کریں';

  @override
  String get billingMonthly => 'ماہانہ';

  @override
  String get billingYearly => 'سالانہ';

  @override
  String savePercent(int percent) {
    return '~$percent% بچائیں';
  }

  @override
  String get popular => 'مقبول';

  @override
  String get currentPlan => 'موجودہ';

  @override
  String neoSubtitle(int count) {
    return 'ماہانہ $count سوالات';
  }

  @override
  String operatorSubtitle(int count) {
    return 'ماہانہ $count سوالات';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'چیٹ: $used / $limit اس مہینے استعمال ہوا';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'چیٹ: $used اس مہینے استعمال ہوا';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'چیٹ: $used / $limit پیغامات اس مہینے';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'چیٹ: $used پیغامات اس مہینے';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'آپ اپنی ماہانہ حد تک پہنچ گئے ہیں۔ بغیر کسی پابندی کے Omi کے ساتھ چیٹ جاری رکھنے کے لیے اپ گریڈ کریں۔';

  @override
  String get voiceResponseAudio => 'Omi کا جواب بلند آواز میں پڑھیں';

  @override
  String get voiceResponseMode => 'آواز کا جواب';

  @override
  String get voiceResponseModeTitle => 'جواب کب پڑھے جائیں';

  @override
  String get voiceResponseOff => 'بند';

  @override
  String get voiceResponseHeadphonesOnly => 'صرف ہیڈ فون';

  @override
  String get voiceResponseAlways => 'ہمیشہ';

  @override
  String get agreeAndContinue => 'اتفاق اور جاری رکھیں';

  @override
  String get startVoiceRecording => 'وائس ریکارڈنگ شروع کریں';

  @override
  String get startCallRecording => 'کال ریکارڈنگ شروع کریں';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'آواز موڈ';

  @override
  String get quickActionAskOmi => 'Omi سے کچھ بھی پوچھیں';

  @override
  String get record => 'ریکارڈ کریں';

  @override
  String get stop => 'روکیں';

  @override
  String get recordWithPhoneMic => 'فون مائیک سے ریکارڈ کریں';

  @override
  String get recordWithPhoneMicSubtitle => 'اس فون کے مائیکروفون سے ریکارڈ اور ٹرانسکرائب کریں';

  @override
  String get phoneCall => 'فون کال';

  @override
  String get phoneCallSubtitle => 'لائیو ٹرانسکرپشن کے ساتھ کال ریکارڈ کریں';

  @override
  String get searchActionItems => 'کام تلاش کریں';

  @override
  String get selectActionItems => 'متعدد منتخب کریں';

  @override
  String chooseExportDestination(int count) {
    return '$count آئٹم ایکسپورٹ کریں…';
  }

  @override
  String get bulkExportInProgress => 'ایکسپورٹ ہو رہا ہے…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return '$count کو $platform میں ایکسپورٹ کیا گیا';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return '$total میں سے $success کو $platform میں ایکسپورٹ کیا گیا';
  }

  @override
  String get showCompletedTasks => 'مکمل شدہ دکھائیں';

  @override
  String get hideCompletedTasks => 'مکمل شدہ چھپائیں';

  @override
  String get selectAllTasksMenu => 'سب منتخب کریں';

  @override
  String get connectTaskAppToExport => 'ایکسپورٹ کے لیے ترتیبات میں ٹاسک ایپ جوڑیں';

  @override
  String get connectAction => 'جوڑیں';

  @override
  String get deselectAllTasksMenu => 'تمام کا انتخاب ختم کریں';

  @override
  String get bulkExportAlreadyExported => 'منتخب کردہ تمام کام پہلے ہی برآمد کیے جا چکے ہیں';

  @override
  String get bulkDeleteFailed => 'کام حذف نہیں کیے جا سکے۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get deleteRecap => 'خلاصہ حذف کریں';

  @override
  String get deleteRecapConfirmTitle => 'یہ خلاصہ حذف کریں؟';

  @override
  String get deleteRecapConfirmBody =>
      'یہ خلاصہ مستقل طور پر حذف کر دیا جائے گا۔ اس دن کی اصل گفتگوئیں متاثر نہیں ہوں گی۔';

  @override
  String get deleteRecapAction => 'حذف';

  @override
  String get recapDeletedSnackbar => 'خلاصہ حذف ہو گیا';

  @override
  String get recapDeleteFailed => 'خلاصہ حذف نہیں ہو سکا۔ بعد میں دوبارہ کوشش کریں۔';

  @override
  String get syncStatusBackedUp => 'بیک اپ ہو گیا';

  @override
  String get syncStatusBackingUp => 'ہم آہنگ کیا جا رہا ہے…';

  @override
  String get syncStatusWaiting => 'سنک ہونے کا منتظر';

  @override
  String get syncStatusAutoUploadOff => 'خودکار اپ لوڈ بند ہے';

  @override
  String get autoUploadOffCustomStt =>
      'خودکار اپ لوڈ بند ہے کیونکہ آپ اپنا ذاتی ٹرانسکرپشن فراہم کنندہ استعمال کرتے ہیں۔ ”ہم وقت“ ان ریکارڈنگز کو Omi پر بھیجتا ہے۔';

  @override
  String get autoUploadOffAutoSync =>
      'خودکار اپ لوڈ بند ہے کیونکہ ”خودکار مطابقت“ بند ہے۔ ”ہم وقت“ ان ریکارڈنگز کو Omi پر بھیجتا ہے۔';

  @override
  String get syncStatusRetrying => 'پروسیس نہیں ہو سکا — دوبارہ کوشش';

  @override
  String get syncStatusFailed => 'اپ لوڈ ناکام ہو گیا';

  @override
  String get syncStatusFileUnavailable => 'فائل دستیاب نہیں';

  @override
  String get noRecordingsYet => 'ابھی تک کوئی ریکارڈنگ نہیں';

  @override
  String get syncInProgress => 'سینک جاری ہے';

  @override
  String get syncStatusUploaded => 'اپ لوڈ ہو گیا · Omi پر پروسیسنگ جاری';

  @override
  String get deleteWhileProcessingTitle => 'ابھی پروسیسنگ جاری ہے';

  @override
  String get deleteWhileProcessingMessage =>
      'یہ ریکارڈنگ پہلے ہی اپ لوڈ ہو چکی ہے اور Omi اس پر کارروائی کر رہا ہے۔ یہاں حذف کرنے سے فون کی کاپی ہٹ جاتی ہے۔ اگر کارروائی ناکام ہوئی تو Omi اس فون سے دوبارہ کوشش نہیں کر سکے گا۔';

  @override
  String get syncCardAllBackedUp => 'تمام ریکارڈنگز سنک ہو گئیں';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ریکارڈنگز سنک کے لیے تیار',
      one: '1 ریکارڈنگ سنک کے لیے تیار',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Omi پر پروسیس ہو رہا ہے…';

  @override
  String get syncCardWaitingInternet => 'انٹرنیٹ کا انتظار';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ریکارڈنگز پر توجہ درکار ہے',
      one: '1 ریکارڈنگ پر توجہ درکار ہے',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'ریکارڈنگز آپ کی ڈیوائس سے اس فون پر منتقل ہو کر مقامی طور پر محفوظ ہوتی ہیں، پھر Omi کے سرور پر اپ لوڈ کی جاتی ہیں جہاں انہیں نقل کر کے گفتگو میں تبدیل کیا جاتا ہے۔';

  @override
  String get syncStepUpload => 'سنک';

  @override
  String get syncStepUploadDesc => 'آپ کی ریکارڈنگ Omi کے سرور پر بھیجی جاتی ہے';

  @override
  String get syncStepProcess => 'نقل';

  @override
  String get syncStepProcessDesc => 'Omi آڈیو کو بات چیت میں بدل دیتا ہے';

  @override
  String get syncStepBackedUp => 'بات چیت تیار';

  @override
  String get syncStepBackedUpDesc => 'اسے بات چیتیں میں تلاش کریں';

  @override
  String get syncFailureFootnote =>
      'اگر پروسیسنگ ناکام ہو، تو اگلی سنک پر ریکارڈنگ خودکار طور پر دوبارہ آزمائی جائے گی۔';

  @override
  String get syncStatusConversationCreated => 'گفتگو بن گئی';

  @override
  String get syncCardUploadingTitle => 'Omi پر اپ لوڈ ہو رہا ہے';

  @override
  String get syncCardDownloadingTitle => 'آپ کی ڈیوائس سے ڈاؤن لوڈ ہو رہا ہے';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'آپ کی ڈیوائس پر';

  @override
  String get syncStatusDownloadingFromDevice => 'آپ کی ڈیوائس سے ڈاؤن لوڈ ہو رہا ہے';

  @override
  String get noSyncedRecordingsYet => 'ابھی تک کوئی سنک شدہ ریکارڈنگ نہیں';

  @override
  String get morePaymentMethodsComingSoon => 'مزید ادائیگی کے طریقے جلد آرہے ہیں';

  @override
  String get syncProcessingBackgroundHint => 'یہ پس منظر میں جاری رہتا ہے — آپ اس اسکرین سے باہر جا سکتے ہیں۔';

  @override
  String get syncCardRateLimited => 'منصفانہ استعمال کی حد پوری ہو گئی — ہم آہنگی خودکار طور پر دوبارہ شروع ہو جائے گی';

  @override
  String get syncCardThrottlePaused => 'سنک تھوڑی دیر کے لیے روک دیا گیا ہے — یہ خود بخود دوبارہ شروع ہوگا';

  @override
  String get syncCardBackendBusy => 'اپلوڈز فی الحال رکے ہوئے ہیں';

  @override
  String get syncCardPausedOnPhone => 'آپ کی آڈیو اس فون پر محفوظ ہے۔';

  @override
  String get unableToDetermineFirmwareVersion => 'موجودہ فرم ویئر ورژن کا تعین نہیں کیا جا سکا';

  @override
  String get applyCodeToCurrentPlan => 'موجودہ پلان پر لاگو کریں';

  @override
  String get monthlyProCodeOnly => 'یہ کوڈ Omi Pro کے ماہانہ پلان کے لیے ہے۔';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'کوڈ آپ کے موجودہ پلان پر لاگو ہو گیا۔',
        'refused': 'یہ کوڈ لاگو نہیں ہو سکتا۔ کوڈ اور مطلوبہ پلان چیک کریں۔',
        'conflict': 'کوڈ پہلے استعمال ہو چکا ہے یا آپ کے پلان پر پہلے سے رعایت ہے۔',
        'rateLimited': 'بہت زیادہ کوششیں۔ انتظار کریں اور بعد میں دوبارہ کوشش کریں۔',
        'other': 'کوڈ لاگو نہیں ہو سکا۔ دوبارہ کوشش کریں۔',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'پرومو کوڈ';

  @override
  String get enterPromoCode => 'پرومو کوڈ درج کریں';

  @override
  String get invalidPromotionCode => 'غلط پرومو کوڈ۔';

  @override
  String get backgroundModeTitle => 'بیک گراؤنڈ موڈ';

  @override
  String get backgroundModeDescription => 'ایپ مکمل طور پر بند ہونے پر بھی اپنے Omi کی ریکارڈنگ جاری رکھیں۔';

  @override
  String get backgroundModeUnavailable =>
      'پس منظر موڈ دستیاب نہیں ہے کیونکہ کوئی مطابقت رکھنے والا آلہ منسلک نہیں ہے۔ اس خصوصیت کو استعمال کرنے کے لیے Omi، OpenGlass یا Friend Pendant ڈیوائس منسلک کریں۔';

  @override
  String get regenerateRecap => 'خلاصہ دوبارہ بنائیں';

  @override
  String get recapRegeneratedSnackbar => 'خلاصہ دوبارہ بن گیا';

  @override
  String get recapRegenerateFailed => 'خلاصہ دوبارہ نہیں بنایا جا سکا۔ بعد میں دوبارہ کوشش کریں۔';

  @override
  String get recapRegenerateCooldown => 'دوبارہ بنانے سے پہلے براہ کرم چند سیکنڈ انتظار کریں۔';

  @override
  String get recapRegenerateNoConversations => 'اس دن کے لیے خلاصہ کرنے کے لیے کوئی گفتگو نہیں ہے۔';

  @override
  String get syncCustomSttWarningTitle => 'سنک Omi کی ٹرانسکرپشن استعمال کرتا ہے';

  @override
  String get syncCustomSttWarningMessage =>
      'آپ اپنا ذاتی ٹرانسکرپشن فراہم کنندہ استعمال کرتے ہیں۔ ان ریکارڈنگز کو سنک کرنے پر یہ Omi کے سرورز پر ٹرانسکرائب ہوں گی اور آپ کے پلان کی ٹرانسکرپشن حد میں شمار ہوں گی۔';

  @override
  String get transcribeLaterTitle => 'بعد میں ٹرانسکرائب کریں';

  @override
  String get transcribeLaterDescription =>
      'ابھی ریکارڈ کریں، جب چاہیں ٹرانسکرائب کریں۔ تب تک آڈیو آپ کے فون پر رہتا ہے۔';

  @override
  String get transcribeLaterNote =>
      'فون کے مائیکروفون، Omi اور Limitless ڈیوائسز کے ساتھ کام کرتا ہے۔ آڈیو آپ کے فون ہی پر رہتا ہے جب تک آپ اسے اپ لوڈ کرنے کا فیصلہ نہ کریں۔';

  @override
  String get transcribeLaterStorageFull =>
      'آپ کے فون میں جگہ کم ہے، اس لیے ریکارڈنگ روک دی گئی ہے۔ کچھ جگہ خالی کریں یا اپنی ریکارڈنگز اپ لوڈ کریں، پھر یہ خود بخود دوبارہ شروع ہو جائے گی۔';

  @override
  String get recordingMode => 'ریکارڈنگ موڈ';

  @override
  String get captureModeLater => 'بعد میں';

  @override
  String get captureModeLiveDescription => 'بولتے وقت حقیقی وقت میں ٹرانسکرائب کریں۔';

  @override
  String get captureModeLaterDescription => 'ابھی آڈیو محفوظ کریں اور جب چاہیں ٹرانسکرائب کریں۔';

  @override
  String get unmute => 'آواز چالو کریں';

  @override
  String get newRecording => 'نئی ریکارڈنگ';

  @override
  String get transcribeLaterPaused => 'روکا گیا — آڈیو ریکارڈ نہیں ہو رہی';

  @override
  String get memoryThisDevice => 'یہ ڈیوائس';

  @override
  String get memoryThisIphone => 'یہ iPhone';

  @override
  String get memoryThisPhone => 'یہ فون';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Omi کیسے استعمال کریں';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Omi سے سوال پوچھیں';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'بٹن ایک بار دبائیں، اپنا سوال بولیں، اور مکمل ہونے پر دوبارہ دبائیں';

  @override
  String get deviceOnboardingProcessingQuestion => 'سوچ رہا ہے…';

  @override
  String get deviceOnboardingListening => 'سن رہا ہوں…';

  @override
  String get deviceOnboardingTurnOffTitle => 'بند کریں';

  @override
  String get deviceOnboardingTurnOnTitle => 'آن کریں';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'بٹن کو 3 سیکنڈ تک دبائے رکھیں';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'دوبارہ آن کرنے کے لیے بٹن دبائیں';

  @override
  String get deviceOnboardingHoldButtonHint => 'بٹن کو مضبوطی سے دبائے رکھیں جب تک روشنی بند نہ ہو جائے';

  @override
  String get deviceOnboardingStatusConnected => 'منسلک';

  @override
  String get deviceOnboardingStatusConnectedDone => 'منسلک ہو گیا!';

  @override
  String get deviceOnboardingStatusDisconnected => 'منقطع';

  @override
  String get deviceOnboardingStatusTurningOff => 'بند ہو رہا ہے…';

  @override
  String get deviceRecordingAfterSetup => 'سیٹ اپ کے بعد ریکارڈنگ شروع کرنے کے لیے Omi کا بٹن دو بار دبائیں۔';

  @override
  String get deviceRecordingAutomatic => 'ہمیشہ آن';

  @override
  String get deviceRecordingAutomaticHint => 'Omi خود بخود ریکارڈ کرتا ہے۔';

  @override
  String get deviceRecordingChoiceFailed =>
      'ہمیں تصدیق نہیں ہو سکی کہ Omi ریکارڈ کر رہا ہے یا نہیں۔ اپنا کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get deviceRecordingChoiceTitle => 'Omi کب ریکارڈ کرے؟';

  @override
  String get deviceRecordingOnDemand => 'ضرورت پر';

  @override
  String get deviceRecordingOnDemandHint =>
      'فون منسلک ہونے پر ریکارڈنگ شروع کرنے یا عارضی طور پر روکنے کے لیے Omi کا بٹن دو بار دبائیں۔';

  @override
  String get deviceOnboardingDoubleTapTitle => 'ڈبل ٹیپ حسبِ ضرورت ترتیب دیں';

  @override
  String get deviceOnboardingEndConversation => 'گفتگو ختم کریں';

  @override
  String get deviceOnboardingEndConversationDesc => 'اس گفتگو کو محفوظ کر کے نئی گفتگو شروع کرتا ہے';

  @override
  String get deviceOnboardingMuteUnmute => 'میوٹ / ان میوٹ';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'مائیکروفون آن یا آف کریں';

  @override
  String get deviceOnboardingStarConversation => 'جاری گفتگو کو سٹار کریں';

  @override
  String get deviceOnboardingStarConversationDesc => 'گفتگو کو اہم کے طور پر نشان زد کریں';

  @override
  String get deviceOnboardingSingleTapHint => 'یہ سنگل ٹیپ تھا — جلدی سے دو بار ٹیپ کرنے کی کوشش کریں!';

  @override
  String get deviceOnboardingTryDoubleTap => 'ابھی آزمائیں! اپنے Omi کو ڈبل ٹیپ کریں';

  @override
  String get deviceOnboardingContinue => 'جاری رکھیں';

  @override
  String get deviceOnboardingFinish => 'مکمل کریں';

  @override
  String get deviceOnboardingIntroTitle => 'اپنے Omi کو جانیں';

  @override
  String get deviceOnboardingIntroSubtitle => 'ایک مختصر عملی تعارف۔';

  @override
  String get deviceOnboardingIntroDuration => 'تقریباً 2 منٹ';

  @override
  String quoteJumpToTime(String duration) {
    return '$duration پر جائیں';
  }

  @override
  String get quoteShowSources => 'ذرائع دکھائیں';

  @override
  String get jumpToLatestMessage => 'تازہ ترین پیغام پر جائیں';

  @override
  String get latest => 'تازہ ترین';

  @override
  String get flashFirmware => 'فرم ویئر فلیش کریں';

  @override
  String get pendantRecordingTitle => 'پینڈنٹ پر ریکارڈنگ جاری ہے';

  @override
  String get pendantRecordingNote =>
      'آپ کا پینڈنٹ خود بخود ریکارڈ کر رہا ہے۔ ایپ کھلی ہونے کے دوران ریکارڈنگز آپ کے فون سے سنک ہوتی ہیں۔';

  @override
  String get pendantSyncingRecordings => 'آپ کے پینڈنٹ سے ریکارڈنگز سنک ہو رہی ہیں…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes منٹ محفوظ';
  }

  @override
  String get pendantStorageAlmostFull => 'پینڈنٹ کا اسٹوریج تقریباً بھر چکا ہے — سنک کے لیے ایپ کھلی رکھیں۔';

  @override
  String get connectRayBanMeta => 'Ray-Ban Meta جوڑیں';

  @override
  String get raybanMetaSetupDescription =>
      'گفتگو اور بصری سیاق و سباق کے لیے اپنی Ray-Ban Meta عینک کو اپنے Omi کیپچر ڈیوائس کے طور پر استعمال کریں۔ Omi آپ کی عینک کو منسلک کرنے کے لیے Meta AI ایپ کھولے گا۔';

  @override
  String get raybanMetaOpenMetaAI => 'Meta AI کے ذریعے جڑیں';

  @override
  String get raybanMetaWaitingForMetaAI => 'Meta AI ایپ میں کنکشن مکمل کریں، پھر یہاں واپس آئیں۔';

  @override
  String get raybanMetaCheckAgain => 'دوبارہ چیک کریں';

  @override
  String get raybanMetaAllowCamera => 'عینک پر کیمرے کی اجازت دیں';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi آپ کی گفتگو میں تصاویر شامل کرنے کے لیے آپ کی عینک کا کیمرہ استعمال کرتا ہے۔ آپ اسے چھوڑ کر صرف آڈیو استعمال کر سکتے ہیں۔';

  @override
  String get raybanMetaSkipForNow => 'ابھی کے لیے چھوڑ دیں';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta صرف آڈیو موڈ';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Omi کا یہ ورژن Bluetooth کے ذریعے آپ کی عینک کا مائیکروفون استعمال کر سکتا ہے۔ تصویر کیپچر کے لیے Omi کا Meta ڈیولپر بلڈ درکار ہے۔';

  @override
  String get raybanMetaMusicPauseNote => 'جب عینک کا مائیکروفون استعمال میں ہو تو آپ کے فون پر موسیقی رک جاتی ہے۔';

  @override
  String get raybanMetaContinue => 'جاری رکھیں';

  @override
  String get raybanMetaCapturePhoto => 'تصویر لیں';

  @override
  String get raybanMetaPhotoRequested => 'تصویر کی درخواست کی گئی — یہ آپ کی گفتگو میں ظاہر ہوگی۔';

  @override
  String get raybanMetaMicrophoneReady => 'مائیکروفون تیار ہے';

  @override
  String get raybanMetaImageCaptureReady => 'تصویر کیپچر تیار ہے';

  @override
  String get raybanMetaImageCaptureUnavailable => 'صرف آڈیو موڈ میں دستیاب نہیں';

  @override
  String get raybanMetaCamera => 'کیمرہ';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Ray-Ban Meta سے جڑنے میں خرابی: $error';
  }

  @override
  String get deviceStorageTitle => 'آلے کا اسٹوریج';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% بھرا';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$total میں سے $used استعمال شدہ';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free خالی';
  }

  @override
  String get deviceStorageNearlyFull => 'آلہ تقریباً بھر چکا ہے — جگہ خالی کرنے کے لیے سنک کریں۔';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'کوئی کنکشن نہیں — مقامی طور پر ریکارڈنگ ہو رہی ہے۔ جب آپ دوبارہ آن لائن ہوں گے تو اسے نقل کر دیا جائے گا۔';

  @override
  String get dataEncryptedBanner =>
      'آپ کا ڈیٹا بطورِ ڈیفالٹ مضبوط خفیہ کاری سے محفوظ ہے، اور یہ کیسے محفوظ اور استعمال کیا جاتا ہے اس پر آپ کا کنٹرول رہتا ہے۔';

  @override
  String get sttModelAccuracy => 'درستگی';

  @override
  String get whisperModelSizeBase => 'بنیادی';

  @override
  String get cloudTranscription => 'کلاؤڈ ٹرانسکرپشن';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'ماڈل حذف کریں';

  @override
  String get deleteOnDeviceModelConfirm => 'یہ ماڈل حذف کریں؟';

  @override
  String get onDeviceModelDownloaded => 'ڈاؤن لوڈ شدہ';

  @override
  String get sttModelFaster => 'تیز تر';

  @override
  String get sttFilterAuto => 'خودکار';

  @override
  String get sttModelHigher => 'زیادہ';

  @override
  String get whisperModelSizeLarge => 'بڑا';

  @override
  String get sttModelLower => 'کم';

  @override
  String get whisperModelSizeMedium => 'درمیانہ';

  @override
  String get onDeviceModelDeleted => 'ماڈل حذف ہو گیا';

  @override
  String get onDeviceModelDownloadFailed => 'ماڈل ڈاؤن لوڈ ناکام';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Whisper ماڈل ڈاؤن لوڈ کرنے میں ناکامی۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get onDeviceModelDownloadSuccess => 'ماڈل ڈاؤن لوڈ ہو گیا';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Whisper ماڈل کامیابی سے ڈاؤن لوڈ ہو گیا';

  @override
  String get onDeviceModelSize => 'ماڈل کا سائز';

  @override
  String get sttNone => 'کوئی نہیں';

  @override
  String get onDeviceTranscription => 'ڈیوائس پر ٹرانسکرپشن';

  @override
  String get onDeviceTranscriptionDesc => 'ٹرانسکرپشن آپ کی ڈیوائس پر مقامی طور پر ہوتی ہے';

  @override
  String get sttModelSlower => 'سست تر';

  @override
  String get whisperModelSizeSmall => 'چھوٹا';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'آواز سے متن کا فراہم کنندہ';

  @override
  String get speechToTextProviderDesc => 'ٹرانسکرپشن کے لیے استعمال ہونے والی سروس منتخب کریں';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'رفتار';

  @override
  String get whisperModelSizeTiny => 'بہت چھوٹا';

  @override
  String get transcriptionLanguage => 'ٹرانسکرپشن کی زبان';

  @override
  String get transcriptionLanguageDesc => 'تقریر کی ٹرانسکرپشن کے لیے زبان منتخب کریں';

  @override
  String get whisperModel => 'Whisper ماڈل';

  @override
  String get whisperModelDesc => 'ڈیوائس پر ٹرانسکرپشن کے لیے ماڈل منتخب کریں';

  @override
  String get downgradeToFreemiumTitle => 'مفت منصوبے پر ڈاؤن گریڈ کریں؟';

  @override
  String get downgradeLimitationsHeading => 'آپ کو یہ حدود درپیش ہوں گی:';

  @override
  String get downgradeLimitBattery => '7 گنا زیادہ بیٹری کی کھپت';

  @override
  String get downgradeLimitQuality => '30% کم ٹرانسکرپشن معیار';

  @override
  String get downgradeLimitDelay => '5-7 سیکنڈ کی تاخیر';

  @override
  String get downgradeLimitSpeakers => 'بولنے والوں کی شناخت ممکن نہیں';

  @override
  String get downgradeAnyway => 'پھر بھی ڈاؤن گریڈ کریں';

  @override
  String get googleCalendarNotConnected => 'Google کیلنڈر منسلک نہیں ہے';

  @override
  String get googleCalendarConnectPrompt =>
      'بات چیتوں کو کیلنڈر ایونٹس سے منسلک کرنے کے لیے اپنا Google کیلنڈر منسلک کریں۔';

  @override
  String linkedToEvent(String title) {
    return '\"$title\" سے منسلک کر دیا گیا';
  }

  @override
  String get failedToLinkCalendarEvent => 'کیلنڈر ایونٹ منسلک کرنے میں ناکامی';

  @override
  String get thanksForYourFeedback => 'آپ کی رائے کا شکریہ!';

  @override
  String get copyMessage => 'پیغام کاپی کریں';

  @override
  String get searchSettings => 'ترتیبات تلاش کریں';

  @override
  String get errorLoadingAudio => 'آڈیو لوڈ کرنے میں خرابی';

  @override
  String get rayBanMetaMicPickerTitle => 'اپنا Ray-Ban Meta مائیکروفون منتخب کریں';

  @override
  String get rayBanMetaMicPickerDescription =>
      'اپنے چشمے کا Bluetooth مائیکروفون منتخب کریں۔ Omi کے استعمال کے دوران موسیقی رک جاتی ہے۔';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'کوئی Bluetooth مائیکروفون نہیں ملا۔ iPhone کی ترتیبات میں چشمہ منسلک کریں، پھر دوبارہ کوشش کریں۔';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth مائیکروفون لوڈ نہیں ہو سکے۔ چیک کریں کہ Bluetooth آن ہے، پھر دوبارہ کوشش کریں۔';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'اس مائیکروفون سے منسلک نہیں ہو سکے۔ یقینی بنائیں کہ یہ iPhone کی ترتیبات میں منسلک ہے۔';

  @override
  String get syncStatusTooOld => 'ہم آہنگ کرنے کے لیے بہت پرانا — Omi اسے قبول نہیں کر سکتا';

  @override
  String get planSheetChooseYourPlan => 'اپنے لیے موزوں پلان منتخب کریں۔';

  @override
  String get availableOnMacMobileWeb => 'Mac، موبائل اور ویب پر دستیاب';

  @override
  String get popularBadge => 'مقبول';

  @override
  String get worksOnDesktop => 'ڈیسک ٹاپ پر کام کرتا ہے';

  @override
  String get noDesktopAccess => 'ڈیسک ٹاپ پر کام نہیں کرتا';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months ماہ / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ماہ مفت',
      one: '1 ماہ مفت',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro => 'Omi مفت ہے، لیکن مفت ورژن میں ایسی حدود ہیں جو آپ کے تجربے پر اثر ڈالتی ہیں:';

  @override
  String get downgradeLimitDelayNotRealTime => '5-7 سیکنڈ کی تاخیر (ریئل ٹائم نہیں)';

  @override
  String get downgradeToFreemiumAction => 'مفت ورژن پر جائیں';

  @override
  String get getFreeUnlimitedAccess => 'Omi Pro مفت حاصل کریں';

  @override
  String get shareDataForTraining => 'تربیت کے لیے ڈیٹا شیئر کریں';

  @override
  String get yourRequestUnderReview => 'آپ کی درخواست زیرِ غور ہے';

  @override
  String get accountCutoverUpdateRequiredTitle => 'التحديث مطلوب';

  @override
  String get accountCutoverUpdateRequiredMessage => 'ثبّت أحدث تطبيق Omi للمتابعة بعد ترحيل الحساب.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'الترحيل قيد التقدم';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'حسابك قيد الترحيل. ميزات المنتج متوقفة مؤقتًا حتى انتهاء الترحيل.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'حسابك قيد الصيانة بعد التراجع عن الترحيل. قد تُعزل بعض البيانات الأحدث.';

  @override
  String get accountCutoverOpenStore => 'فتح المتجر';

  @override
  String chatScopeAbout(String title) {
    return '$title کے بارے میں';
  }

  @override
  String get askAboutThisConversation => 'اس کے بارے میں پوچھیں';

  @override
  String get sendRawAudioToOmi => 'خام آڈیو Omi کو بھیجیں';

  @override
  String get sendRawAudioToOmiDescription =>
      'اسے بند کرنے سے آپ کے فراہم کنندہ کی نقلِ تحریر کے ساتھ براہِ راست آڈیو کی کاپی بھیجنا بند ہو جاتا ہے۔ صوتی سوالات اور دیگر خصوصیات اب بھی Omi کو آڈیو بھیج سکتی ہیں۔';

  @override
  String get findDevice => 'تلاش کریں';

  @override
  String get diagnosticsShareFailed => 'تشخیصی معلومات شیئر نہیں کی جا سکیں۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get appDisabledTitle => 'یہ ایپ غیر فعال ہے اور اسے انسٹال نہیں کیا جا سکتا۔';

  @override
  String get appDisabledWebhookFailures => 'اس کا اینڈ پوائنٹ مسلسل 72 گھنٹے ناکام رہا، اس لیے ترسیل روک دی گئی۔';

  @override
  String get appDisabledGeneric => 'اسے Omi نے غیر فعال کیا تھا۔';

  @override
  String get appDisabledOwnerHint =>
      'پہلے اینڈ پوائنٹ درست کریں — دوبارہ فعال کرنے پر ہر ترتیب شدہ URL دوبارہ جانچا جاتا ہے۔';

  @override
  String get appReEnable => 'دوبارہ فعال کریں';

  @override
  String get appReEnableFailedTitle => 'دوبارہ فعال نہیں ہو سکا';

  @override
  String get appReEnableFailedBody => 'اس ایپ کو دوبارہ فعال نہیں کیا جا سکا۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String appDisabledOn(String date) {
    return '$date کو غیر فعال کیا گیا۔';
  }

  @override
  String appDisabledLastError(String error) {
    return 'آخری خرابی: $error';
  }

  @override
  String get prerecordedTranscript => 'پہلے سے ریکارڈ شدہ';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant ابھی بھی ریکارڈ کر رہا ہے، اس لیے محفوظ شدہ آڈیو منتقل نہیں کی جا سکتی۔ ریکارڈنگ روکنے کے لیے Pendant کا بٹن دبائیں، پھر دوبارہ مطابقت پذیری کریں۔';

  @override
  String get pendantFullSyncBlocked =>
      'Pendant کی اسٹوریج بھر گئی ہے اور یہ ابھی بھی ریکارڈنگ موڈ میں ہے، اس لیے محفوظ شدہ آڈیو منتقل نہیں کی جا سکتی۔ ریکارڈنگ روکنے کے لیے Pendant کا بٹن دبائیں، پھر دوبارہ مطابقت پذیری کریں۔';

  @override
  String speechProfileOwnerTitle(String name) {
    return '$name کی صوتی پروفائل';
  }

  @override
  String get play => 'چلائیں';

  @override
  String get redo => 'دوبارہ ریکارڈ کریں';

  @override
  String get answerWithYourVoice => 'اپنی آواز میں جواب دیں:';

  @override
  String get speechProfileTopicLocation => 'آپ کہاں رہتے ہیں؟';

  @override
  String get speechProfileTopicWork => 'آپ کیا کام کرتے ہیں؟';

  @override
  String get speechProfileTopicGoal => 'آپ کا طویل مدتی مقصد کیا ہے؟';

  @override
  String get transcriptionNoAudio => 'ٹرانسکرپشن آڈیو وصول نہیں کر رہی';

  @override
  String get tapPlusToStartRecording => 'ریکارڈنگ شروع کرنے کے لیے ریکارڈ بٹن پر ٹیپ کریں';

  @override
  String get chatBlockTask => 'کام';

  @override
  String get chatBlockGoal => 'ہدف';

  @override
  String get chatBlockConversation => 'گفتگو';

  @override
  String get chatBlockMemory => 'یاد';

  @override
  String get chatBlockPerson => 'شخص';

  @override
  String get chatBlockUndone => 'کالعدم کر دیا گیا';

  @override
  String get chatBlockUndoFailed => 'یہ تبدیلی کالعدم نہیں ہو سکی';

  @override
  String get chatBlockQuestion => 'سوال';

  @override
  String get chatBlockOpenInGoals => 'اہداف میں کھولیں';

  @override
  String get chatBlockOpenConversation => 'گفتگو کھولیں';

  @override
  String get chatBlockOpenInMemories => 'یادوں میں کھولیں';

  @override
  String get chatBlockUnavailable => 'اب دستیاب نہیں';

  @override
  String get chatBlockRecommendedNextSteps => 'تجویز کردہ اگلے اقدامات';

  @override
  String get couldNotLoadMemories => 'یادیں لوڈ نہیں ہو سکیں';

  @override
  String get couldNotLoadKnowledgeGraph => 'نالج گراف لوڈ نہیں ہو سکا';

  @override
  String get speechToTextUnavailableDesc =>
      'اس وقت آواز کو متن میں تبدیل کرنے کی سہولت دستیاب نہیں ہے۔ اپنا انٹرنیٹ کنکشن اور آلے کی آواز پہچاننے کی ترتیبات چیک کریں، پھر دوبارہ کوشش کریں۔';

  @override
  String get speechProfileEnrollmentPrompt =>
      'تاکہ Omi آپ کی آواز پہچان سکے — کسی بھی موضوع پر تقریباً 5 سیکنڈ بات کریں۔';

  @override
  String get home => 'ہوم';

  @override
  String get failedToUpdateBaselineStatus => 'یہ یاد اپ ڈیٹ نہیں ہو سکی۔ دوبارہ کوشش کریں۔';

  @override
  String get unstarConversation => 'گفتگو سے ستارہ ہٹائیں';

  @override
  String get moreOptions => 'مزید اختیارات';

  @override
  String get filterByDate => 'تاریخ کے مطابق فلٹر کریں';

  @override
  String get memoryGraph => 'یادداشت کا گراف';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'آواز شناخت کے لیے تیار ہے',
        'saved_sample_awaiting_embedding': 'نمونہ محفوظ ہے؛ آواز کی پروسیسنگ ابھی درکار ہے',
        'not_learned': 'آواز سیکھی نہیں گئی',
        'other': 'آواز کی حالت نامعلوم ہے',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'اس اسپیکر کی بعد کی گفتگو بھی ٹیگ کریں';

  @override
  String get updateSummaryWithNewNames => 'نئے ناموں کے ساتھ خلاصہ اپ ڈیٹ کریں';

  @override
  String get syncStatusUnsupportedAudio => 'آڈیو پڑھی نہیں جا سکی — سنک نہیں ہو سکتی';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'تم میرے لیے کیا کر سکتے ہو؟',
        'goal': 'مجھے ایک مقصد طے کرنے میں مدد کرو',
        'activity': 'میری حالیہ سرگرمیوں کا خلاصہ دو',
        'improve': 'میں کیسے بہتر ہو سکتا ہوں؟',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'اگلے ہفتے';

  @override
  String get clearSearch => 'تلاش صاف کریں';

  @override
  String get filterBySpeaker => 'بولنے والے کے لحاظ سے فلٹر کریں';

  @override
  String get notNow => 'ابھی نہیں';

  @override
  String get discard => 'رد کریں';

  @override
  String get keepEditing => 'ترمیم جاری رکھیں';

  @override
  String get discardChangesTitle => 'تبدیلیاں رد کریں؟';

  @override
  String get discardChangesMessage => 'آپ کی غیر محفوظ شدہ تبدیلیاں ضائع ہو جائیں گی۔';

  @override
  String get pause => 'روکیں';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگوئیں حذف کریں؟',
      one: '1 گفتگو حذف کریں؟',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'متعلقہ کام، آڈیو اور یادیں بھی حذف ہو جائیں گے۔ جو یادیں آپ نے لکھی ہیں یا جن میں ترمیم کی ہے وہ محفوظ رہیں گی۔';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگوئیں حذف ہو گئیں',
      one: '1 گفتگو حذف ہو گئی',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگوئیں منتقل ہو گئیں',
      one: '1 گفتگو منتقل ہو گئی',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'گفتگوئیں منتقل نہیں ہو سکیں';

  @override
  String discardedConversationTitle(String duration) {
    return 'مسترد · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'آپ کی ریکارڈ کی گئی گفتگوئیں یہاں دکھائی دیتی ہیں۔ پہلی ریکارڈ کرنے کے لیے ہوم پر ریکارڈ بٹن دبائیں۔';

  @override
  String get conversationMap => 'گفتگو کا نقشہ';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگوئیں',
      one: '1 گفتگو',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ٹاسک',
      one: '1 ٹاسک',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => '10 سیکنڈ پیچھے';

  @override
  String get skipForward10Seconds => '10 سیکنڈ آگے';

  @override
  String get failedToShareRecap => 'خلاصہ شیئر نہیں ہو سکا';

  @override
  String get captureOfflineBuffering => 'آف لائن، بفر ہو رہا ہے';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'آف لائن، بفر ہو رہا ہے · $minutes منٹ';
  }

  @override
  String get memoryDetailsTitle => 'یاد';

  @override
  String get editMemoryTitle => 'یاد میں ترمیم کریں';

  @override
  String get newMemoryTitle => 'نئی یاد';

  @override
  String get memoryReadOnlyHint => 'یہ یاد تاریخ کے طور پر رکھی گئی ہے اور اس میں ترمیم نہیں ہو سکتی۔';

  @override
  String get openConversation => 'گفتگو کھولیں';

  @override
  String get memoryGraphTitle => 'یادوں کا گراف';

  @override
  String get memoryReviewTitle => 'آج میں نے کیا سیکھا';

  @override
  String get memoryReviewRight => 'درست';

  @override
  String get memoryReviewWrong => 'غلط';

  @override
  String get memoryReviewFix => 'درست کریں';

  @override
  String get memoryReviewConfirmed => 'تصدیق ہو گئی۔';

  @override
  String get memoryReviewDropped => 'آپ کی یادوں سے ہٹا دیا گیا۔';

  @override
  String get memoryReviewUpdated => 'اپ ڈیٹ ہو گیا۔';

  @override
  String get memoryReviewSaveFailed => 'محفوظ نہیں ہو سکا، دوبارہ کوشش کریں';

  @override
  String get indentTask => 'انڈینٹ کریں';

  @override
  String get outdentTask => 'آؤٹ ڈینٹ کریں';

  @override
  String get goalDeleted => 'ہدف حذف کر دیا گیا';

  @override
  String get sharedTasksAcceptFailed => 'یہ کام قبول نہیں ہو سکے۔ شاید آپ یہ شیئر پہلے ہی قبول کر چکے ہیں۔';

  @override
  String get pausePlayback => 'روکیں';

  @override
  String get deleteSample => 'نمونہ حذف کریں';

  @override
  String get deletePersonTitle => 'شخص حذف کریں؟';

  @override
  String get deletePersonLabel => 'شخص حذف کریں';

  @override
  String get noPeopleYet => 'ابھی کوئی شخص نہیں';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count کام حذف کریں؟',
      one: '1 کام حذف کریں؟',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count کام',
      one: '1 کام',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'آپ کے $count کام نامکمل ہیں',
      one: 'آپ کا 1 کام نامکمل ہے',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'آپ کی فہرست میں $count کام شامل کیے گئے',
      one: 'آپ کی فہرست میں 1 کام شامل کیا گیا',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count کام شامل کریں',
      one: '1 کام شامل کریں',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count کام شیئر کیے',
      one: '1 کام شیئر کیا',
    );
    return '$name نے $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return '$platform میں ایکسپورٹ کیا گیا';
  }

  @override
  String taskDueDate(String date) {
    return 'آخری تاریخ $date';
  }

  @override
  String get linkEvent => 'ایونٹ لنک کریں';

  @override
  String get noCalendarEventsNearby => 'اس وقت کے آس پاس کیلنڈر کا کوئی ایونٹ نہیں ملا۔';

  @override
  String get suggestedEvent => 'تجویز کردہ';

  @override
  String get openInGoogleCalendar => 'Google Calendar میں کھولیں';

  @override
  String get shareWithAttendees => 'شرکاء کے ساتھ شیئر کریں';

  @override
  String get unlinkCalendarEvent => 'کیلنڈر ایونٹ کا لنک ہٹائیں';

  @override
  String meetingNotesSubject(String title) {
    return 'نوٹس: $title';
  }

  @override
  String get previousResult => 'پچھلا نتیجہ';

  @override
  String get nextResult => 'اگلا نتیجہ';

  @override
  String get playFromHere => 'یہاں سے چلائیں';

  @override
  String get shareConversationQuestion => 'گفتگو شیئر کریں؟';

  @override
  String get conversationTasksEmptyMessage => 'اس گفتگو کے کام یہاں ظاہر ہوں گے۔';

  @override
  String get noPendingTasks => 'کوئی زیر التواء کام نہیں';

  @override
  String nCompleted(int count) {
    return '$count مکمل';
  }

  @override
  String get identifySpeaker => 'بولنے والے کی شناخت کریں';

  @override
  String get couldNotLoadCheckout => 'چیک آؤٹ صفحہ لوڈ نہیں ہو سکا۔ اپنا کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get phoneFreeCallLimitReached => 'ماہانہ مفت کال کی حد پوری ہو گئی۔ یہ اگلے مہینے ری سیٹ ہو گی۔';

  @override
  String get couldNotLoadImportHistory => 'امپورٹ کی تاریخ لوڈ نہیں ہو سکی';

  @override
  String get phoneCallButton => 'کال کریں';

  @override
  String get searchContacts => 'رابطے تلاش کریں';

  @override
  String get phoneContactsAccessTitle => 'رابطوں تک رسائی کی اجازت دیں';

  @override
  String get phoneSelectCountryTitle => 'ملک منتخب کریں';

  @override
  String get phoneNoVerifiedNumbersTitle => 'کوئی تصدیق شدہ نمبر نہیں';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Omi کے ذریعے کال کرنے کے لیے اپنا نمبر تصدیق کریں۔';

  @override
  String get phoneDeleteNumberFailed => 'یہ نمبر حذف نہیں ہو سکا';

  @override
  String get forgetDeviceConfirmTitle => 'ڈیوائس بھول جائیں؟';

  @override
  String get forgetDeviceConfirmMessage => 'Omi اس ڈیوائس سے جڑنا بند کر دے گا۔';

  @override
  String get deviceForgottenMessage => 'ڈیوائس بھلا دی گئی';

  @override
  String get unpairDeviceConfirmTitle => 'ڈیوائس کو ان پیئر کریں؟';

  @override
  String get rollBack => 'واپس لائیں';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Omi ڈیوائس کی تشخیص';

  @override
  String get diagnosticsFailBadge => 'ناکام';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return '$duration میں دوبارہ منسلک';
  }

  @override
  String timeCompactDays(int count) {
    return '$countد';
  }

  @override
  String durationAgo(String duration) {
    return '$duration پہلے';
  }

  @override
  String get sttLanguageFollowsPrimary => 'آپ کی بنیادی زبان کی پیروی کرتا ہے';

  @override
  String get creatorPayouts => 'تخلیق کاروں کی ادائیگیاں';

  @override
  String get sttLanguageOverride => 'تبدیل کریں';

  @override
  String get sttUsePrimaryLanguage => 'بنیادی زبان استعمال کریں';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'یہ فراہم کنندہ $language کو سپورٹ نہیں کرتا، اس لیے $fallback استعمال کرتا ہے۔';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'شناخت شدہ RAM: $ram GB۔ تجویز کردہ کم از کم: 4 GB۔';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'شناخت شدہ ماڈل: $model (iPhone XS سے پرانا)۔ ڈیوائس پر شناخت سست ہو سکتی ہے۔';
  }

  @override
  String get copyLogs => 'لاگز کاپی کریں';

  @override
  String get openProviderDocs => 'دستاویزات کھولیں';

  @override
  String get getApiKey => 'API کلید حاصل کریں';

  @override
  String get showApiKey => 'API کلید دکھائیں';

  @override
  String get hideApiKey => 'API کلید چھپائیں';

  @override
  String removeVocabularyWord(String word) {
    return '$word ہٹائیں';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count الفاظ',
      one: '1 لفظ',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'اس مہینے $remaining مفت کالز باقی ہیں ($limit میں سے)';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'اس مہینے $remaining مفت کالز باقی ہیں ($limit میں سے) · ہر ایک $minutes منٹ تک';
  }

  @override
  String get appCreators => 'ایپ تخلیق کار';

  @override
  String get homeScreen => 'ہوم اسکرین';

  @override
  String get phoneCalls => 'فون کالز';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'لاگت کم کرنے کے لیے ٹرانسکرپشن سے پہلے خاموش آڈیو چھوڑ دیتا ہے۔';

  @override
  String get flashCustomFirmware => 'حسب ضرورت فرم ویئر فلیش کریں';

  @override
  String get flashCustomFirmwareDescription => 'حسب ضرورت فرم ویئر بلڈز فلیش کریں';

  @override
  String get selectFirmwareZip => 'فرم ویئر ZIP فائل منتخب کریں';

  @override
  String get customFirmwareWarning =>
      'حسب ضرورت فرم ویئر آپ کی ڈیوائس کو ناکارہ بنا سکتا ہے۔ یقینی بنائیں کہ یہ Omi کا درست فرم ویئر بلڈ ہے، اور اپ ڈیٹ کے دوران کنکشن منقطع نہ کریں۔';

  @override
  String get firmwareFlashed => 'فرم ویئر فلیش ہو گیا';

  @override
  String get deviceWillRestart => 'آپ کی ڈیوائس دوبارہ شروع ہوگی۔';

  @override
  String get exportFailedTryAgain => 'ایکسپورٹ ناکام ہو گیا۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'ڈیوائس: $deviceName';
  }

  @override
  String get keepSubscription => 'سبسکرپشن برقرار رکھیں';

  @override
  String get couldNotLoadPage => 'یہ صفحہ لوڈ نہیں ہو سکا۔ اپنا کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'مرحلہ $current از $total';
  }

  @override
  String get sharedTasksLinkExpired => 'یہ شیئر کیے گئے کام نہیں ملے، یا لنک کی میعاد ختم ہو گئی ہے۔';

  @override
  String get sharedTasksUnknownSender => 'کوئی';

  @override
  String get allow => 'اجازت دیں';

  @override
  String get permissionAllowed => 'اجازت ہے';

  @override
  String get permissionBlockedHint => 'سیٹنگز میں بند ہے۔ اسے استعمال کرنے کے لیے وہاں اجازت دیں۔';

  @override
  String get useDifferentAccount => 'دوسرا اکاؤنٹ استعمال کریں';

  @override
  String onboardingStepOf(int current, int total) {
    return 'مرحلہ $current از $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Omi کو چند دن چلنے دیں۔ آپ کی بات چیتیں، یادیں اور کرنے کے کام بھرنا شروع ہو جائیں گے۔';

  @override
  String get cantFindDeviceHint =>
      'اپنی ڈیوائس نہیں مل رہی؟ یقینی بنائیں کہ وہ آن ہے اور فون کے قریب ہے، پھر دوبارہ اسکین کریں۔';

  @override
  String get scanAgain => 'دوبارہ اسکین کریں';

  @override
  String get howToPair => 'جوڑنے کا طریقہ';

  @override
  String get contactSupportAction => 'سپورٹ سے رابطہ کریں';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName آف لائن ہے۔ جگانے کے لیے اس کا بٹن دبائیں، پھر دوبارہ کوشش کریں۔';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'بیٹری $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'OmiGlass فرم ویئر اپ ڈیٹ کریں';

  @override
  String get deviceConnecting => 'منسلک ہو رہا ہے…';

  @override
  String get recordOptionsTip => 'مشورہ: فون کال ریکارڈ کرنے کے لیے ریکارڈ بٹن پر تیر کو ٹیپ کریں۔';

  @override
  String get firmwareUpdateFailedTitle => 'اپ ڈیٹ ناکام';

  @override
  String get firmwareUpdateFailedMessage =>
      'اپ ڈیٹ مکمل نہیں ہوئی۔ آپ کی ڈیوائس ابھی بھی موجودہ فرم ویئر پر ہے اور استعمال کے لیے محفوظ ہے۔ اسے چارج اور فون کے قریب رکھیں، پھر دوبارہ کوشش کریں۔';

  @override
  String get firmwareDownloadFailedMessage =>
      'اپ ڈیٹ ڈاؤن لوڈ نہیں ہو سکی اور آپ کی ڈیوائس تبدیل نہیں ہوئی۔ انٹرنیٹ کنکشن چیک کریں، پھر دوبارہ کوشش کریں۔';

  @override
  String get firmwareBatteryUnavailable =>
      'بیٹری کی سطح ابھی دستیاب نہیں ہے۔ کچھ دیر انتظار کریں اور اگر یہی حالت رہے تو دوبارہ منسلک ہوں۔';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'بیٹری $level% ہے۔ اپ ڈیٹ سے پہلے ڈیوائس کو کم از کم 30% تک چارج کریں۔';
  }

  @override
  String get startUpdate => 'اپ ڈیٹ شروع کریں';

  @override
  String get otaNotSupported => 'یہ فرم ویئر Wi-Fi کے ذریعے اپ ڈیٹ نہیں ہو سکتا۔';

  @override
  String otaConnectFailed(String deviceName) {
    return '$deviceName سے منسلک نہیں ہو سکا۔ اسے آن اور قریب رکھیں، پھر دوبارہ کوشش کریں۔';
  }

  @override
  String get otaUpdateUnavailable => 'یہ اپ ڈیٹ ابھی دستیاب نہیں ہے۔ بعد میں دوبارہ کوشش کریں۔';

  @override
  String get otaStarting => 'اپ ڈیٹ شروع ہو رہی ہے…';

  @override
  String get otaStartFailed => 'اپ ڈیٹ شروع نہیں ہو سکی۔ Wi-Fi کا نام اور پاس ورڈ چیک کریں، پھر دوبارہ کوشش کریں۔';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName نئے فرم ویئر کے ساتھ دوبارہ شروع ہو رہا ہے۔';
  }

  @override
  String get otaUpdateCancelled => 'اپ ڈیٹ منسوخ ہو گئی';

  @override
  String get cancelUpdate => 'اپ ڈیٹ منسوخ کریں';

  @override
  String get otaKeepNearby => 'اپ ڈیٹ کے دوران ڈیوائس کو آن اور قریب رکھیں، اور ایپ بند نہ کریں۔';

  @override
  String get otaWifiConnecting => 'Wi-Fi سے منسلک ہو رہا ہے…';

  @override
  String get otaWifiConnected => 'Wi-Fi سے منسلک';

  @override
  String get otaWifiFailed => 'Wi-Fi میں شامل نہیں ہو سکا۔ نیٹ ورک کا نام اور پاس ورڈ چیک کریں۔';

  @override
  String get otaDownloadFailed => 'فرم ویئر ڈاؤن لوڈ ناکام رہا۔ Wi-Fi کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get otaInstallFailed => 'انسٹال ناکام رہا۔ آپ کی ڈیوائس ابھی بھی موجودہ فرم ویئر پر ہے۔';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName اپ ڈیٹ ہو گیا ہے اور خود ہی دوبارہ شروع ہو جائے گا۔';
  }

  @override
  String get showPassword => 'پاس ورڈ دکھائیں';

  @override
  String get hidePassword => 'پاس ورڈ چھپائیں';

  @override
  String get appNotFoundOrRemoved => 'یہ ایپ اب دستیاب نہیں ہے';

  @override
  String get startupFailedTitle => 'Omi شروع نہ ہو سکا';

  @override
  String get startupFailedMessage => 'Omi شروع ہوتے وقت کچھ غلط ہو گیا۔ اپنا کنکشن چیک کریں، پھر دوبارہ کوشش کریں۔';

  @override
  String get startupFailedConfigMessage =>
      'Omi کے اس بلڈ میں کنفیگریشن کا مسئلہ ہے۔ یہ آپ کے ڈیوائس کا مسئلہ نہیں ہے۔ سپورٹ سے رابطہ کریں اور نیچے دی گئی تفصیلات شامل کریں۔';

  @override
  String get discardRecordingTitle => 'ریکارڈنگ رد کریں؟';

  @override
  String get discardRecordingMessage =>
      'آپ کا وائس سیمپل ابھی محفوظ نہیں ہوا۔ اگر آپ ابھی چلے گئے، تو یہ رد کر دیا جائے گا۔';

  @override
  String get keepRecording => 'ریکارڈنگ جاری رکھیں';

  @override
  String get view => 'دیکھیں';

  @override
  String appDataAccessTitle(String appName) {
    return '$appName کو رسائی دیں؟';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName آپ کی گفتگو، یادیں اور ریکارڈنگز اپنے ڈویلپر کے سرور پر وصول کرے گا۔ وہاں اس ڈیٹا کے استعمال کی ذمہ داری Omi پر نہیں ہے۔';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName غیر فعال کر دی گئی';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ریٹنگز',
      one: '1 ریٹنگ',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'اسکرین شاٹ $index از $total';
  }

  @override
  String chatWithApp(String appName) {
    return '$appName سے چیٹ کریں';
  }

  @override
  String appSettingsLabel(String appName) {
    return '$appName کی ترتیبات';
  }

  @override
  String get appOptions => 'ایپ کے اختیارات';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'موجودہ بلنگ مدت کے اختتام تک آپ کی رسائی برقرار رہے گی۔';

  @override
  String get chatSendMessage => 'پیغام بھیجیں';

  @override
  String get chatAddAttachment => 'اٹیچمنٹ شامل کریں';

  @override
  String get removeAttachment => 'اٹیچمنٹ ہٹائیں';

  @override
  String get chatRemoveSelectedText => 'اقتباس شدہ متن ہٹائیں';

  @override
  String get chatOfflineHint => 'آپ آف لائن ہیں۔ پیغامات بھیجنے کے لیے دوبارہ جڑیں۔';

  @override
  String get chatReplyFailed => 'Omi جواب نہیں دے سکا۔ اپنا کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String disableAppNamed(String appName) {
    return '$appName غیر فعال کریں';
  }

  @override
  String get whatWentWrong => 'کیا غلط ہوا؟';

  @override
  String get selectAReason => 'ایک وجہ منتخب کریں';

  @override
  String get submit => 'جمع کرائیں';

  @override
  String get feedbackReasonTooVerbose => 'بہت طویل';

  @override
  String get feedbackReasonIncorrect => 'غلط یا من گھڑت';

  @override
  String get feedbackReasonNotHelpful => 'مددگار نہیں یا غیر متعلق';

  @override
  String get feedbackReasonIgnoredInstructions => 'ہدایات پر عمل نہیں کیا';

  @override
  String get additionalFeedbackOptional => 'اضافی رائے (اختیاری)';

  @override
  String get helpful => 'مددگار';

  @override
  String daySummaryForDate(String date) {
    return 'دن کا خلاصہ · $date';
  }

  @override
  String get chatStarterYesterday => 'میں نے کل کیا کیا؟';

  @override
  String get chatStarterDoDifferently => 'آج میں کیا مختلف کر سکتا ہوں؟';

  @override
  String get chatStarterTeachMe => 'کیا تم مجھے کچھ نیا سکھا سکتے ہو؟';

  @override
  String get thinking => 'سوچ رہا ہے';

  @override
  String get couldNotLoadWhatsNew => 'نیا کیا ہے لوڈ نہیں ہو سکا';

  @override
  String get githubRepositoryUrl => 'GitHub ریپوزیٹری URL';

  @override
  String get githubRepositoryUrlHint => 'آپ کی ایپ کے سورس کوڈ ریپوزیٹری کا لنک';

  @override
  String get triggerEvents => 'ٹرگر ایونٹس';

  @override
  String get noAppsInCategoryYet => 'اس زمرے میں ابھی کوئی ایپ نہیں';

  @override
  String get scopes => 'دائرہ کار';

  @override
  String get aiAppGeneratorBannerTitle => 'ایک ٹیپ میں AI سے ایپ بنائیں';

  @override
  String get refreshManifest => 'مینی فیسٹ ریفریش کریں';

  @override
  String versionLabel(String version) {
    return 'ورژن $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ صارفین';
  }

  @override
  String get discovery => 'دریافت';

  @override
  String get chatBlockShowMore => 'مزید دکھائیں';

  @override
  String get chatBlockShowLess => 'کم دکھائیں';

  @override
  String get triggerEvent => 'ٹرگر ایونٹ';

  @override
  String get webhookUrl => 'ویب ہک URL';

  @override
  String get appHomeUrl => 'ایپ ہوم URL';

  @override
  String get authUrl => 'تصدیقی URL';

  @override
  String get setupCompletedUrl => 'سیٹ اپ مکمل URL';

  @override
  String get chatToolsManifestUrl => 'چیٹ ٹولز مینی فیسٹ URL';

  @override
  String get invalidWebhookUrlError => 'براہ کرم درست ویب ہک URL درج کریں';

  @override
  String get githubRepositoryUrlRequired => 'GitHub ریپوزٹری URL درکار ہے';

  @override
  String get removeScreenshot => 'اسکرین شاٹ ہٹائیں';

  @override
  String get addScreenshot => 'اسکرین شاٹ شامل کریں';

  @override
  String get aiGenRegenerateIcon => 'آئیکن دوبارہ بنائیں';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ایپس',
      one: '1 ایپ',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'تفصیل تیار کریں';

  @override
  String get selectImageFileTitle => 'ایک تصویری فائل منتخب کریں';

  @override
  String get selectThumbnailImageTitle => 'ایک تھمب نیل تصویر منتخب کریں';

  @override
  String get appIdNotFoundError => 'ایپ ID نہیں ملی';

  @override
  String get manifestRefreshedSuccess => 'مینی فیسٹ کامیابی سے ریفریش ہو گیا';

  @override
  String get manifestRefreshFailed => 'مینی فیسٹ ریفریش کرنے میں ناکام';

  @override
  String get captureRecordingsSheetTitle => 'اس گفتگو کی ریکارڈنگز';

  @override
  String get captureRecordingSeparate => 'الگ کریں…';

  @override
  String get captureRecordingSeparateTitle => 'اس ریکارڈنگ کو الگ کریں؟';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording ایک الگ گفتگو کے طور پر دکھائی دے گی اور اس ایونٹ کے ساتھ دوبارہ گروپ نہیں ہوگی۔';
  }

  @override
  String get captureRecordingSeparateConfirm => 'الگ کریں';

  @override
  String get captureRecordingSeparateFailed => 'الگ نہیں ہو سکا۔ دوبارہ کوشش کریں۔';

  @override
  String get captureRecordingOpenFailed => 'یہ ریکارڈنگ نہیں کھل سکی۔';

  @override
  String get captureRecordingViewing => 'آپ یہ ریکارڈنگ دیکھ رہے ہیں';

  @override
  String captureRecordedBy(String devices) {
    return '$devices نے ریکارڈ کیا';
  }

  @override
  String get captureSourceDesktop => 'ڈیسک ٹاپ';

  @override
  String get renameConversation => 'نام تبدیل کریں';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ریکارڈنگز',
      one: '1 ریکارڈنگ',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'پینڈنٹ';

  @override
  String get conversationDeveloperTools => 'گفتگو میں ڈویلپر ٹولز';

  @override
  String get conversationDeveloperToolsDescription =>
      'گفتگو کے مینو میں گفتگو آئی ڈی کاپی کریں اور پرامپٹ ٹیسٹ کریں دکھائیں';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count دیگر',
      many: '$count دیگر',
      few: '$count دیگر',
      one: '1 دیگر',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'ریکارڈنگ اور ٹرانسکرپشن';

  @override
  String get notificationsAndDisplay => 'اطلاعات اور ڈسپلے';

  @override
  String get helpAndAbout => 'مدد اور تعارف';

  @override
  String get speakerTagPromptTitle => 'Omi کو آوازیں پہچاننے میں مدد کریں';

  @override
  String get speakerTagPromptIsThisYou => 'کیا یہ آپ تھے؟';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'کیا یہ $name ہیں؟';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'یہ کون ہے؟';

  @override
  String get speakerTagPromptThatsMe => 'یہ میں ہوں';

  @override
  String get speakerTagPromptNotMe => 'میں نہیں';

  @override
  String get speakerTagPromptSomeoneNew => 'کوئی نیا شخص';

  @override
  String get speakerTagPromptDontKnow => 'کوئی جسے میں نہیں جانتا';

  @override
  String get speakerTagPromptNotSure => 'یقین نہیں';

  @override
  String get speakerTagPromptPlayClip => 'کلپ چلائیں';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'جن لوگوں کا نام آپ دیں ان کی آوازیں یاد رکھیں';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi اگلی بار پہچاننے کے لیے آواز کا ایک مختصر نمونہ رکھتا ہے۔ آپ اسے کسی بھی وقت ترتیبات میں تبدیل کر سکتے ہیں۔';

  @override
  String get speakerTagPromptThanks => 'شکریہ! Omi آوازیں پہچاننے میں مزید بہتر ہو جائے گا۔';

  @override
  String get speakerTagPromptNameHint => 'ان کا نام';

  @override
  String get speakerTagPromptClipUnavailable => 'یہ کلپ نہیں چل سکی';

  @override
  String get speakerTagPromptAnswerFailed => 'محفوظ نہیں ہو سکا۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get voiceSettingsAskToTag => 'مجھ سے آوازیں ٹیگ کرنے کو کہیں';

  @override
  String get voiceSettingsAskToTagSubtitle => 'کبھی کبھار Omi پوچھے گا کہ آپ کی حالیہ گفتگو میں کون بول رہا تھا';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'جب آپ کسی کا نام دیتے ہیں تو Omi اگلی بار پہچاننے کے لیے آواز کا ایک مختصر نمونہ رکھتا ہے';

  @override
  String get leaveBlank => 'خالی چھوڑیں';

  @override
  String get mcpOAuthSetup =>
      'claude.ai پر ایک کسٹم کنیکٹر شامل کریں اور سرور URL پیسٹ کریں۔ اگر Claude ایک ایڈوانسڈ OAuth Client ID مانگے تو نیچے دی گئی قدر استعمال کریں اور سیکریٹ خالی چھوڑیں — اپنی MCP API کلید کو کبھی بھی OAuth سیکریٹ کے طور پر استعمال نہ کریں۔';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => '~/.claude.json میں شامل کریں';

  @override
  String get claudeDesktopConnectorSetup =>
      'Claude Desktop → Settings → Connectors پر ایک کسٹم کنیکٹر شامل کریں اور سرور URL پیسٹ کریں۔ اگر Claude ایک ایڈوانسڈ OAuth Client ID مانگے تو نیچے دی گئی قدر استعمال کریں اور سیکریٹ خالی چھوڑیں — اپنی MCP API کلید کو کبھی بھی OAuth سیکریٹ کے طور پر استعمال نہ کریں۔';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'ٹرانسکرپشن دستیاب نہیں، ریکارڈنگ ڈیوائس پر جاری ہے اور بعد میں پروسیس ہوگی';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'زیرِ التوا ٹرانسکرپشن $pending/$total';
  }

  @override
  String get captureSourceCall => 'کال';

  @override
  String get captureSourcePhoneMic => 'فون مائیک';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'دوبارہ شروع کریں';

  @override
  String get finish => 'ختم کریں';

  @override
  String get pendantPausedResumesWhenYouFinish => 'پینڈنٹ موقوف · آپ کے ختم کرنے پر دوبارہ شروع ہوگا';

  @override
  String get pendantIsListeningTitle => 'آپ کا پینڈنٹ سن رہا ہے';

  @override
  String get oneSourceAtATime => 'Omi ایک وقت میں ایک ہی ذریعے سے ریکارڈ کرتا ہے۔';

  @override
  String get recordWithPhoneInstead => 'اس کے بجائے فون سے ریکارڈ کریں';

  @override
  String get pendantPausesUntilYouFinish => 'آپ کے ختم کرنے تک پینڈنٹ موقوف رہے گا';

  @override
  String get pendantPausesDuringCall => 'کال کے دوران پینڈنٹ موقوف رہے گا';

  @override
  String get keepUsingPendant => 'پینڈنٹ ہی استعمال کریں';

  @override
  String get recordWith => 'ریکارڈ کرنے کا ذریعہ';

  @override
  String get moreWaysToRecord => 'ریکارڈ کرنے کے مزید طریقے';

  @override
  String get openCall => 'کال کھولیں';

  @override
  String get captureRecoveryBannerTitle => 'Omi آڈیو نہیں بھیج رہا';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'فون سے ریکارڈ کرنے سے پہلے اپنے لاکٹ پر Transcribe Later بند کریں۔';

  @override
  String get captureNotTranscribing => 'ٹرانسکرپشن نہیں ہو رہی';

  @override
  String get captureAudioSavedTranscribesLater => 'آڈیو محفوظ، بعد میں ٹرانسکرائب ہوگی';

  @override
  String get captureBannerTryReconnect => 'دوبارہ کنیکٹ کرنے کی کوشش کریں';

  @override
  String get captureBannerRetrySync => 'ہم وقت کرنے کی دوبارہ کوشش کریں';

  @override
  String get captureWedgeBleExplanation =>
      'آپ کے Omi سے بلوٹوتھ کنکشن رکاوٹ کا شکار ہے، اس لیے آڈیو ایپ تک نہیں پہنچ رہا۔ Omi ڈیوائس پر ریکارڈنگ جاری رکھتا ہے اور کنکشن بحال ہوتے ہی سنک ہو جائے گا۔ دوبارہ کوشش کرنے سے کنکشن دوبارہ قائم ہوتا ہے؛ اگر یہ بار بار ناکام ہو، تو سیٹنگز > ڈیوائس میں اپنا ڈیوائس چیک کریں۔';

  @override
  String get captureConnecting => 'کنیکٹ ہو رہا ہے…';

  @override
  String get captureNoAudioDetail => 'پینڈنٹ منسلک ہے، لیکن کوئی آڈیو آپ کے فون تک نہیں پہنچ رہا';

  @override
  String get captureIngressNeedsReconnect => 'آڈیو ایپ تک نہیں پہنچ رہا — اپنا Omi دوبارہ جوڑیں';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'ایپ اب Omi ڈیوائس سے آڈیو حاصل نہیں کر سکتی اور کنکشن خودکار طور پر بحال نہیں ہو سکا۔ ڈیوائس کو غیر منسلک کر کے دوبارہ جوڑیں — ڈیوائس کی ترتیبات سے، یا اسے بند کر کے چالو کر کے۔ ڈیوائس پر محفوظ آڈیو بعد میں سنک ہوگا۔';

  @override
  String get captureStillRecording => 'ریکارڈنگ جاری ہے';

  @override
  String get captureMicInUseElsewhere => 'مائیک کسی اور ایپ کے استعمال میں ہے';

  @override
  String get captureMicInterruptedDetail =>
      'کسی کال یا دوسری ایپ نے مائیکروفون لے لیا ہے، اس لیے Omi ابھی سن نہیں سکتا۔ مائیکروفون خالی ہوتے ہی Omi خود دوبارہ شروع ہو جائے گا۔ اس سے پہلے ریکارڈ ہونے والی ہر چیز محفوظ ہے۔';

  @override
  String get captureCustomSttUnreachableDetail =>
      'آپ کی کسٹم اسپیچ ٹو ٹیکسٹ سروس تک رسائی نہیں ہو رہی۔ Omi آڈیو اسی فون پر رکھتا ہے اور سروس واپس آنے پر بھیج دے گا۔ کچھ ضائع نہیں ہوگا۔';

  @override
  String get captureStarting => 'شروع ہو رہا ہے…';

  @override
  String get capturePhoneStorageFull => 'فون اسٹوریج بھر گئی';

  @override
  String get captureStorageAlmostFull => 'اسٹوریج تقریباً بھر گئی';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name اور دیگر';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Omi کے جوابات سنیں';

  @override
  String get deviceOnboardingVoiceReplySample => 'سمجھ گیا۔ آپ کی اگلی میٹنگ بیس منٹ میں شروع ہوگی۔';

  @override
  String get deviceOnboardingAllSetTitle => 'سب تیار ہے';

  @override
  String get deviceOnboardingAllSetSubtitle => 'جائزہ لینے یا تبدیل کرنے کے لیے کسی قطار پر ٹیپ کریں۔';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'جب آپ بٹن سے پوچھتے ہیں تو Omi اس کا جواب بلند آواز میں پڑھ سکتا ہے۔';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'اپنا آخری جواب سنیں۔';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'آپ کا آخری جواب چل رہا ہے...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return '$device کے ذریعے';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'فون اسپیکر کے ذریعے';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'موجودہ آڈیو آؤٹ پٹ کے ذریعے';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'جوابات اسکرین پر رہتے ہیں۔ کچھ بولا نہیں جاتا۔';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'نجی۔ صرف AirPods، Bluetooth یا وائرڈ ہیڈ فون کے ذریعے بات کرتا ہے۔';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'جب کوئی ہیڈ فون منسلک نہ ہو تو فون اسپیکر استعمال کرتا ہے۔';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi خاموش رہیں گے۔ جوابات اب بھی ایپ میں نظر آتے ہیں۔';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device منسلک ہے۔ Omi یہاں بات کریں گے۔';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'کوئی ہیڈ فون منسلک نہیں ہے۔ Omi اس وقت تک خاموش رہتا ہے جب تک آپ کچھ کو جوڑ نہیں لیتے۔';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return '$device کے ذریعے کھیلتا ہے۔';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'فون اسپیکر کے ذریعے اونچی آواز میں چلاتا ہے۔';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'آپ اسے کسی بھی وقت $settings › $voiceResponse میں تبدیل کر سکتے ہیں۔';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'اس ٹور کو کسی بھی وقت $settings › $deviceSettings › $deviceTutorial میں دوبارہ چلائیں۔';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'ہیڈ فون';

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
  String get usageMinutes => 'منٹ';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'کام';

  @override
  String get usageMonth => 'اس ماہ';

  @override
  String get usageYear => 'اس سال';

  @override
  String get usageAll => 'ہر وقت';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'ظاہری شکل';

  @override
  String get appearanceSystem => 'سسٹم';

  @override
  String get appearanceLight => 'روشن';

  @override
  String get appearanceDark => 'گہرا';

  @override
  String get chatDiscardRecording => 'رد کریں';

  @override
  String get voiceQuestionNoSpeech => 'سمجھ نہیں آیا — دوبارہ کوشش کریں';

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
  String get searchPeople => 'لوگوں کو تلاش کریں';

  @override
  String addQueryAsNewPerson(String query) {
    return '\"$query\" کو نیے شخص کے طور پر شامل کریں';
  }

  @override
  String showAllPeople(int count) {
    return 'تمام ($count) افراد دکھائیں';
  }

  @override
  String chatGreeting(String name) {
    return 'ہیلو $name، کچھ بھی پوچھیں';
  }

  @override
  String get activity => 'سرگرمی';

  @override
  String get places => 'مقامات';

  @override
  String get recaps => 'خلاصے';

  @override
  String get recent => 'حالیہ';

  @override
  String get searchPartialFailure => 'کچھ نتائج لوڈ نہیں ہو سکے';

  @override
  String get peopleSearchPlaceholder => 'لوگوں کو تلاش کریں';

  @override
  String get peopleNotHeardYet => 'ابھی تک نہیں سنا گیا';

  @override
  String get peopleRecent => 'حالیہ';

  @override
  String get deletePeopleMessage =>
      'یہ ان کے آواز کے نمونے ہٹا دیتا ہے اور اسے واپس نہیں کیا جا سکتا۔ ماضی کی گفتگوؤں میں ان کے جملے بے نام مقررین بن جاتے ہیں۔';

  @override
  String get personTalkTime => 'بولنے کا وقت';

  @override
  String get personLastHeard => 'آخری بار سنا';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count لوگوں کو حذف کریں؟',
      one: '1 شخص کو حذف کریں؟',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'آواز درکار';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count افراد',
      one: '1 شخص',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'کوئی مماثل شخص نہیں';

  @override
  String get deselectAll => 'سب کا انتخاب ختم کریں';

  @override
  String get voiceRecognitionSettings => 'آواز کی شناخت';

  @override
  String get greetingMorning => 'صبح بخیر';

  @override
  String get greetingAfternoon => 'سہ پہر بخیر';

  @override
  String get greetingEvening => 'شام بخیر';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting، $name';
  }

  @override
  String get whatDoYouWantToKnow => 'آپ کیا جاننا چاہتے ہیں؟';

  @override
  String get askSuggestDecide => 'آج میں نے کیا فیصلہ کیا؟';

  @override
  String get askSuggestOwe => 'میں ابھی لوگوں کا کیا دینا ہوں؟';

  @override
  String get askSuggestNotice => 'Omi نے کیا نوٹ کیا؟';

  @override
  String get pastChats => 'پچھلی چیٹس';

  @override
  String get newChat => 'نئی چیٹ';

  @override
  String get startFresh => 'نئے سرے سے شروع کریں';

  @override
  String get noPastChats => 'Omi کے ساتھ آپ کی چیٹس یہاں نظر آئیں گی۔';

  @override
  String get deleteChatQuestion => 'یہ چیٹ حذف کریں؟';

  @override
  String get deleteChatMessage => 'یہ پچھلی چیٹس سے ہمیشہ کے لیے ہٹ جائے گی۔';

  @override
  String get deleteChat => 'چیٹ حذف کریں';

  @override
  String get appsAskWith => 'اس کے ساتھ Omi سے پوچھیں';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'آج $count گفتگوئیں۔',
      one: 'آج 1 گفتگو۔',
      zero: 'آج کوئی گفتگو نہیں۔',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'اسکرین پر کیا تھا';

  @override
  String get meetingScreenshotFallbackCaption => 'اس میٹنگ کا اسکرین شاٹ';

  @override
  String get deleteMeetingScreenshotTitle => 'اسکرین شاٹ حذف کریں؟';

  @override
  String get deleteMeetingScreenshotMessage => 'یہ اس میٹنگ کے نوٹ سے اسکرین شاٹ ہٹا دے گا۔ اسے واپس نہیں کیا جا سکتا۔';

  @override
  String get conversationSummaryFailed => 'خلاصہ ناکام ہو گیا';

  @override
  String get reconnectionsRecent => 'دوبارہ کنکشن (پچھلے 7 دن)';

  @override
  String get failedConnections => 'ناکام کنکشن';

  @override
  String get failedConnectionsRecent => 'ناکام کنکشن (پچھلے 7 دن)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return 'جوڑنے کے بعد سے $count';
  }

  @override
  String get peopleFilterLowConfidence => 'کم اعتماد';

  @override
  String get peopleFilterPinned => 'پن کیے گئے';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count پن کیے گئے',
      one: '1 پن کیا گیا',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'تصدیق شدہ';

  @override
  String get confidenceLikely => 'غالباً';

  @override
  String get confidenceUnverified => 'غیر تصدیق شدہ';

  @override
  String confidenceMeterLabel(String level) {
    return 'اعتماد: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'آپ نے $count بار لیبل کیا',
      one: 'آپ نے ایک بار لیبل کیا',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count تجاویز میں منتخب کیا گیا',
      one: '1 تجویز میں منتخب کیا گیا',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'آپ نے $count خودکار لیبلز کی تصدیق کی',
      one: 'آپ نے 1 خودکار لیبل کی تصدیق کی',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'خودکار طور پر لیبل کیا گیا، ابھی تصدیق نہیں ہوئی';

  @override
  String get confidenceReasonNeverConfirmed => 'کبھی تصدیق نہیں ہوئی';

  @override
  String get confidenceReasonCorrected => 'آپ نے اس کا میچ درست کیا';

  @override
  String get confidenceReasonVoiceReady => 'آواز محفوظ ہے';

  @override
  String get confidenceReasonNeedsVoice => 'ابھی آواز کا نمونہ نہیں';

  @override
  String get confidenceReasonNotHeard => 'ابھی تک سنا نہیں گیا';

  @override
  String get confidenceSheetTitle => 'اعتماد';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi $name کی آواز پہچانتا ہے، اور آپ نے اس کی تصدیق کی ہے۔';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi عموماً $name کی آواز پہچان لیتا ہے، لیکن آپ نے اس کی تصدیق صرف چند بار کی ہے۔';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'آپ نے ابھی تک $name کو لیبل یا تصدیق نہیں کیا، اس لیے Omi کو یقین نہیں کہ وہ ان کی آواز پہچانتا ہے۔';
  }

  @override
  String get confidenceEvidenceHeader => 'شواہد';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'آپ نے $count گفتگوؤں میں لیبل کیا',
      one: 'آپ نے 1 گفتگو میں لیبل کیا',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count تجاویز پر ہاں',
      one: '1 تجویز پر ہاں',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count تجاویز میں منتخب کیا گیا',
      one: '1 تجویز میں منتخب کیا گیا',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'آپ نے $count خودکار لیبلز کی تصدیق کی',
      one: 'آپ نے 1 خودکار لیبل کی تصدیق کی',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'آپ نے $count خودکار لیبلز کسی اور کو تبدیل کیے',
      one: 'آپ نے 1 خودکار لیبل کسی اور کو تبدیل کیا',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count خودکار لیبلز ابھی تصدیق نہیں ہوئے',
      one: '1 خودکار لیبل ابھی تصدیق نہیں ہوا',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'آواز کا نمونہ تیار ہے';

  @override
  String get evidenceNoVoice => 'ابھی آواز کا نمونہ نہیں ہے';

  @override
  String get evidenceNotHeard => 'ابھی تک کسی گفتگو میں سنا نہیں گیا';

  @override
  String get evidenceNothing => 'آپ نے ابھی تک انہیں لیبل یا تصدیق نہیں کیا';

  @override
  String get effectCountsALot => 'بہت مدد کرتا ہے';

  @override
  String get effectCounts => 'مدد کرتا ہے';

  @override
  String get effectCountsALittle => 'تھوڑی مدد کرتا ہے';

  @override
  String get effectBarelyCounts => 'بمشکل مدد کرتا ہے';

  @override
  String get effectCountsAgainst => 'نقصان کرتا ہے';

  @override
  String get effectNeeded => '«تصدیق شدہ» کے لیے ضروری';

  @override
  String get confidenceToReachConfirmed => '«تصدیق شدہ» تک پہنچنے کے لیے';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi کو $name کی آواز کا نمونہ بھی درکار ہے۔ «آوازیں یاد رکھیں» آن کر کے لیبل کریں۔';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name تصدیق شدہ ہے۔ آپ کو اور کچھ کرنے کی ضرورت نہیں۔';
  }

  @override
  String get confidenceFootnote =>
      'آپ کے دیے گئے لیبلز اور تصدیقات سب سے زیادہ اہم ہیں۔ خودکار لیبلز اس وقت تک کم اہمیت رکھتے ہیں جب تک آپ ان کی تصدیق نہ کریں۔';

  @override
  String get personWhyConfidence => 'کیوں؟';

  @override
  String pinPersonTitle(String name) {
    return '$name کو پن کریں';
  }

  @override
  String get pinAction => 'پن کریں';

  @override
  String get unpinAction => 'پن ہٹائیں';

  @override
  String personPinnedToast(String name) {
    return '$name کو پن کر دیا گیا';
  }

  @override
  String personUnpinnedToast(String name) {
    return '$name کا پن ہٹا دیا گیا';
  }

  @override
  String whyConfidenceMenu(String level) {
    return '$level کیوں؟';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return '$name کو حذف کریں؟';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name پن کیا گیا ہے۔ ان کی آواز کے نمونے ہٹا دیے جائیں گے، Omi انہیں پہچاننا بند کر دے گا، اور پرانے ٹرانسکرپٹس میں وہ بے نام اسپیکر کے طور پر نظر آئیں گے۔ اسے واپس نہیں کیا جا سکتا۔';
  }

  @override
  String deleteNamedPerson(String name) {
    return '$name کو حذف کریں';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count لوگ جن کے بارے میں Omi کو یقین نہیں',
      one: '1 شخص جس کے بارے میں Omi کو یقین نہیں',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'زیادہ تر غلط سنے گئے نام ہیں۔ انہیں دیکھیں اور جو اصلی نہیں ہیں انہیں ہٹا دیں۔';

  @override
  String get reviewAction => 'جائزہ لیں';

  @override
  String get cleanUpTitle => 'صفائی';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi کو ان $count لوگوں کے بارے میں یقین نہیں ہے۔ زیادہ تر نام ٹرانسکرپٹس سے غلط سنے گئے ہیں۔ جسے رکھنا چاہتے ہیں اس کا نشان ہٹا دیں۔',
      one: 'Omi کو اس شخص کے بارے میں یقین نہیں ہے۔ رکھنے کے لیے نشان ہٹا دیں۔',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'پن کیے گئے لوگ صفائی میں کبھی شامل نہیں ہوتے۔';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count لوگوں کو حذف کریں',
      one: '1 شخص کو حذف کریں',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count لوگ حذف ہو گئے',
      one: '1 شخص حذف ہو گیا',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'صاف کرنے کو کچھ نہیں';

  @override
  String get cleanUpNothingMessage => 'Omi کو ابھی کسی کے بارے میں شک نہیں ہے۔';

  @override
  String get selectAllSkipsPinned =>
      '«سب منتخب کریں» پن کیے گئے لوگوں کو چھوڑ دیتا ہے۔ انہیں ان کے صفحے سے ایک ایک کر کے حذف کریں۔';

  @override
  String get pinnedNotSelectable => 'پن کیا گیا، منتخب نہیں ہو سکتا';

  @override
  String get ignoredVoicesTitle => 'نظر انداز کی گئی آوازیں';

  @override
  String get ignoredVoicesSubtitle => 'ٹی وی، پوڈکاسٹس اور دیگر آوازیں جنہیں آپ نے «شخص نہیں» کے طور پر نشان زد کیا';

  @override
  String get ignoredVoicesEmpty => 'کوئی نظر انداز کی گئی آواز نہیں';

  @override
  String get restoreAction => 'بحال کریں';

  @override
  String get voiceRestoredToast => 'Omi اس آواز کے بارے میں دوبارہ پوچھ سکتا ہے';

  @override
  String get speakerTagPromptSomeoneElse => 'کوئی اور…';

  @override
  String get speakerTagPromptNotAPerson => 'شخص نہیں';

  @override
  String get speakerTagPromptNotSureAction => 'پتا نہیں';

  @override
  String get speakerTagPromptThatsMeAction => 'یہ میں ہوں';

  @override
  String get speakerTagPromptClosestVoices => 'قریب ترین آوازیں';

  @override
  String get speakerTagPromptRecentPeople => 'جن لوگوں سے آپ نے حال ہی میں بات کی';

  @override
  String get voiceMatchClose => 'قریبی میچ';

  @override
  String get voiceMatchPossible => 'ممکنہ میچ';

  @override
  String get voiceMatchWeak => 'کمزور میچ';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'آواز کا میچ: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'آپ کا جواب اگلی بار Omi کو یہ آواز پہچاننے میں مدد دیتا ہے۔';

  @override
  String get speakerTagPromptHintOwner => 'آپ کا جواب صرف چلائے گئے اقتباس کو لیبل کرتا ہے۔';

  @override
  String speakerTagPromptSavedAs(String name) {
    return '$name کے طور پر محفوظ کیا گیا';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'آپ کے طور پر محفوظ کیا گیا';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi اس آواز کے بارے میں دوبارہ نہیں پوچھے گا';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return '$name کے طور پر لیبل کیا گیا';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'آپ کے طور پر لیبل کیا گیا';

  @override
  String get speakerTagPromptNotAPersonToast => 'شخص نہیں کے طور پر نشان زد کیا گیا';

  @override
  String get speakerTagPromptRejectedToast => 'لیبل ہٹا دیا گیا';

  @override
  String get whoIsItTitle => 'یہ کون ہے؟';

  @override
  String get newPersonEllipsis => 'نیا شخص…';

  @override
  String addNamedPersonAction(String name) {
    return '«$name» شامل کریں';
  }

  @override
  String get everyoneHeader => 'سب';

  @override
  String speakerSuggestionChip(String name) {
    return '$name؟';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'اس اسپیکر کی ہر سطر پر لاگو ہوتا ہے';

  @override
  String get collapseAction => 'سمیٹیں';

  @override
  String get speakerTagPromptNotMeAction => 'میں نہیں';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'انہیں مزید $count گفتگوؤں میں لیبل کریں۔',
      one: 'انہیں مزید 1 گفتگو میں لیبل کریں۔',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'شارٹ کٹس ← Siri میں Omi آن کریں۔ “$askPhrase” یا “$questionPhrase” کہیں، پھر اپنا سوال پوچھیں۔';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' آپ “$searchPhrase for what I did today” بھی کہہ سکتے ہیں۔';
  }

  @override
  String get updateOmi => 'Omi اپڈیٹ کریں';

  @override
  String updateVersionReady(String version) {
    return 'ورژن $version تیار ہے';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version تیار ہے';
  }

  @override
  String get updateAvailableTitle => 'اپ ڈیٹ دستیاب ہے';

  @override
  String get updateAvailableMessage => 'Omi کا نیا ورژن تیار ہے، اصلاحات اور بہتریوں کے ساتھ۔';

  @override
  String get updateRequiredTitle => 'اپ ڈیٹ ضروری ہے';

  @override
  String get updateRequiredMessage =>
      'Omi کا یہ ورژن اب تعاون یافتہ نہیں ہے۔ ریکارڈنگ اور سنک جاری رکھنے کے لیے اپ ڈیٹ کریں۔';

  @override
  String get exportingAllData =>
      'آپ کا ڈیٹا ایکسپورٹ ہو رہا ہے… Omi کو کھلا رکھیں؛ بڑے اکاؤنٹس میں کئی منٹ لگ سکتے ہیں۔';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count مقررین',
      one: '1 مقرر',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'سنک کی گئی کاپیاں خودکار طور پر ہٹائیں';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'سنک کی گئی کاپیاں $days دن بعد حذف ہو جاتی ہیں';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'سنک کے $days دن بعد مقامی کاپیاں حذف کر دیتا ہے۔ کلاؤڈ کاپیاں محفوظ رہتی ہیں۔';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count لائنوں پر لیبل لگا دیا گیا',
      one: '1 لائن پر لیبل لگا دیا گیا',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'آواز سیکھ لی گئی',
        'pending': 'آواز سیکھی جا رہی ہے…',
        'disabled': 'آواز محفوظ کرنا بند ہے',
        'other': 'آواز ابھی نہیں سیکھی گئی',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi اگلی بار $name کو پہچان لے گا۔',
        'pending': 'اس میں چند سیکنڈ لگتے ہیں۔',
        'disabled': 'ترتیبات میں آوازیں محفوظ کرنا آن کریں تاکہ Omi $name کو پہچان سکے۔',
        'other': 'Omi کو $name کی مزید واضح گفتگو درکار ہے اور وہ کوشش جاری رکھے گا۔',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count پچھلی گفتگوؤں میں ملا',
      one: '1 پچھلی گفتگو میں ملا',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'ممکنہ',
        'soundsLike': '$name جیسی لگتی ہے',
        'notPerson': '$name نہیں',
        'alsoTitle': 'کیا یہ بھی $name ہیں؟',
        'alsoBody': 'Omi کو یہی آواز پچھلی گفتگوؤں میں ملی۔',
        'confirmed': 'آپ نے اس لیبل کی تصدیق کی',
        'other': 'جائزہ لیں',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return 'اس آواز کا $duration';
  }

  @override
  String get findDeviceNoneTitle => 'آپ کا Omi نہیں ملا';

  @override
  String get findDeviceNoneMessage => 'اسے آن کریں اور اپنے فون کے قریب رکھیں۔';

  @override
  String get startupFailedDetails => 'تفصیلات';

  @override
  String get couldNotLoadApiKeys => 'API کلیدیں لوڈ نہیں ہو سکیں۔';

  @override
  String get speakerTagPromptNoAction => 'نہیں…';

  @override
  String get diagnosticsRightNow => 'ابھی';

  @override
  String get diagnosticsLast7Days => 'پچھلے 7 دن';

  @override
  String get diagnosticsConnectedFor => 'منسلک رہنے کا وقت';

  @override
  String get diagnosticsVerdictReconnects => 'خود بخود دوبارہ جڑ جاتا ہے';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'مختصر رکاوٹیں، ہر بار تقریباً $duration میں واپس';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'اس ہفتے کوئی رکاوٹ نہیں';

  @override
  String get diagnosticsVerdictTrouble => 'جڑنے میں مسئلہ';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'پچھلے 24 گھنٹوں میں ناکام کنکشن: $count';
  }

  @override
  String get diagnosticsDrops => 'رکاوٹیں';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'تقریباً $count فی گھنٹہ';
  }

  @override
  String get diagnosticsLongestGap => 'طویل ترین وقفہ';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'پیئرنگ کے بعد سے: $drops دوبارہ کنکشن، $failed ناکام کنکشن۔';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'پچھلے $duration';
  }

  @override
  String get chatReplyOffline => 'منسلک نہیں ہو سکا۔ اپنا کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get chatReplyServerError => 'ہماری طرف سے کچھ غلط ہوا۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get chatReplyTimeout => 'جواب میں بہت زیادہ وقت لگا۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get chatReplyNotSignedIn => 'آپ نے سائن ان نہیں کیا۔ سائن ان کریں اور دوبارہ کوشش کریں۔';

  @override
  String get chatAppsLoadFailed => 'چیٹ ایپس لوڈ نہیں ہو سکیں۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get assistantVoiceSettingsTitle => 'آواز';

  @override
  String get assistantVoice => 'اسسٹنٹ کی آواز';

  @override
  String get voiceSharedAcrossDevices => 'آپ کی منتخب آواز موبائل اور ڈیسک ٹاپ دونوں میں مشترک ہے۔';

  @override
  String get readChatRepliesAloud => 'چیٹ جوابات بلند آواز میں پڑھیں';

  @override
  String get readChatRepliesAloudDescription => 'صرف تب بولتا ہے جب وائس رسپانس اجازت دے۔';

  @override
  String get voicePreviewSample => 'ہیلو، میں Omi ہوں۔ یہ میری آواز ہے۔';

  @override
  String get peopleStatsIncomplete => 'گنتی نامکمل ہو سکتی ہے۔';

  @override
  String get previousDay => 'پچھلا دن';

  @override
  String get nextDay => 'اگلا دن';

  @override
  String noTasksOnDate(Object date) {
    return '$date کو کوئی کام نہیں';
  }

  @override
  String get reprocessingConversationProgress => 'گفتگو کو دوبارہ پروسیس کیا جا رہا ہے…';

  @override
  String get conversationReprocessed => 'گفتگو اپ ڈیٹ ہو گئی';

  @override
  String get loadingTranscript => 'ٹرانسکرپٹ لوڈ ہو رہی ہے…';

  @override
  String get transcriptLoadFailed => 'ٹرانسکرپٹ لوڈ نہیں ہو سکی۔';

  @override
  String get processingConversationProgress => 'گفتگو پروسیس ہو رہی ہے…';

  @override
  String get conversationProcessingFailedMessage => 'اس گفتگو کو پروسیس نہیں کیا جا سکا۔';

  @override
  String get waitForReprocessing => 'دوبارہ پروسیسنگ مکمل ہونے کا انتظار کریں۔';

  @override
  String get unnamedSpeakerLabel => 'مقرر';

  @override
  String get unresolvedSpeakersNotice => 'اس بات چیت کی ریکارڈنگز میں مقررین کے لیبلز آپس میں نہیں ملتے ہوں گے۔';

  @override
  String get unresolvedSpeakersTitle => 'مقرر لیبلز کے بارے میں';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi ریکارڈنگز میں دوسری آوازوں کو الگ نہیں کر سکا۔ کون بات کر رہا ہے اسے نام دینے کے لیے اسپیکر لیبل پر ٹیپ کریں۔';

  @override
  String get nameSpeakerTitle => 'مقرر کا نام رکھیں';

  @override
  String get playbackPreparingAudio => 'آڈیو تیار ہو رہا ہے…';

  @override
  String get playbackBackToCurrent => 'موجودہ پر واپس جائیں';

  @override
  String get playbackAudioUnavailable => 'آڈیو دستیاب نہیں';

  @override
  String get playbackAudioLoadFailed => 'آڈیو لوڈ نہیں ہو سکا';

  @override
  String get playbackAudioNetworkFailed => 'کنکشن چیک کریں';

  @override
  String get dismiss => 'چھپائیں';

  @override
  String get showOnLockScreen => 'لاک اسکرین پر دکھائیں';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'یہ اکاؤنٹ حذف کیا جا رہا ہے۔ کسی دوسرے اکاؤنٹ سے سائن ان کریں، یا چند منٹ انتظار کر کے دوبارہ کوشش کریں۔';

  @override
  String get onboardingSetupTitle => 'آپ کا Omi سیٹ اپ ہو رہا ہے';

  @override
  String get onboardingSetupSubtitle => 'Omi کو ذاتی بنانے کے لیے ذرا سا وقت دیں';

  @override
  String get onboardingSetupStepWorkspace => 'آپ کا ورک اسپیس تیار کیا جا رہا ہے';

  @override
  String get onboardingSetupStepLanguage => 'ٹرانسکرپشن کو آپ کی زبان کے مطابق بنایا جا رہا ہے';

  @override
  String get onboardingSetupStepMemory => 'آپ کی میموری سیٹ اپ ہو رہی ہے';

  @override
  String get onboardingSetupStepDevices => 'آپ کے آلات کنیکٹ کیے جا رہے ہیں';

  @override
  String get onboardingSetupStepPersonalize => 'آپ کے تجربے کو ذاتی بنایا جا رہا ہے';

  @override
  String get onboardingRatingPromptTitle => 'کیا آپ Omi سے لطف اندوز ہو رہے ہیں؟';

  @override
  String get onboardingRatingPromptYes => 'ہاں';

  @override
  String get onboardingRatingPromptNo => 'نہیں';

  @override
  String get partialRecording => 'جزوی ریکارڈنگ';

  @override
  String get importTranscriptFiles => 'ٹرانسکرپٹ فائلیں';

  @override
  String get importTranscriptFilesDescription => 'SRT، VTT یا TXT ٹرانسکرپٹس، یا ان کی ZIP فائل منتخب کریں';

  @override
  String get importTooManyAttempts => 'اس وقت بہت زیادہ درآمدات جاری ہیں۔ بعد میں دوبارہ کوشش کریں۔';

  @override
  String get importFileTooLarge => 'یہ فائل درآمد کرنے کے لیے بہت بڑی ہے۔';

  @override
  String get importUnsupportedFileType => 'اس قسم کی فائل درآمد نہیں کی جا سکتی۔';

  @override
  String get reviewTitle => 'جائزہ';

  @override
  String get reviewEntryTitle => 'آپ کے لیے سوالات';

  @override
  String reviewRemaining(int count) {
    return '$count باقی';
  }

  @override
  String get reviewQuestionSpeaker => 'یہ کس نے کہا؟';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'کیا یہ “$name” والا ہی شخص ہے؟';
  }

  @override
  String get reviewSpellingContext => 'گفتگو کا سیاق و سباق';

  @override
  String get reviewQuestionSpelling => 'یہ کیسے لکھا جاتا ہے؟';

  @override
  String get reviewPlayClip => 'کلپ چلائیں';

  @override
  String get reviewStopClip => 'کلپ روکیں';

  @override
  String get reviewOpenDetailsHint => 'تفصیلات کھولتا ہے';

  @override
  String get reviewAnswerMe => 'میں';

  @override
  String get reviewAnswerOther => 'دیگر';

  @override
  String get reviewAddTask => 'ٹاسک شامل کریں';

  @override
  String get reviewAnswerFailed => 'آپ کا جواب محفوظ نہیں ہو سکا۔ دوبارہ کوشش کریں۔';

  @override
  String reviewAnswersConversations(int count) {
    return 'یہ جواب $count گفتگوؤں پر لیبل لگاتا ہے';
  }

  @override
  String get reviewUnknownSpeaker => 'نامعلوم مقرر';

  @override
  String get reviewNewPersonName => 'ان کا نام';

  @override
  String get reviewSomeoneElse => 'کوئی اور…';

  @override
  String get reviewConfirm => 'تصدیق کریں';

  @override
  String reviewConfirmPerson(String name) {
    return '$name کی تصدیق کریں';
  }

  @override
  String get reviewNotSure => 'یقین نہیں';

  @override
  String get reviewOpenConversation => 'گفتگو';

  @override
  String get reviewTaskField => 'ٹاسک';

  @override
  String get reviewDue => 'آخری تاریخ';

  @override
  String get reviewNoDate => 'کوئی نہیں';

  @override
  String get reviewProject => 'پروجیکٹ';

  @override
  String get reviewReasonAlreadyDone => 'پہلے ہی ہو چکا';

  @override
  String get reviewReasonNotMine => 'میرا نہیں';

  @override
  String get reviewReasonNotUseful => 'مفید نہیں';

  @override
  String get reviewYesMerge => 'ہاں، ضم کریں';

  @override
  String reviewConversationCount(int count) {
    return 'گفتگوئیں: $count';
  }

  @override
  String get reviewSpellingCustom => 'ٹائپ کریں';

  @override
  String get reviewLoadFailed => 'آپ کے سوالات لوڈ نہیں ہو سکے۔';

  @override
  String get reviewCaughtUpTitle => 'جواب دینے کے لیے کچھ نہیں';

  @override
  String get reviewCaughtUpBody => 'Omi یہاں صرف تب پوچھے گا جب اسے آپ کی ضرورت ہوگی۔';

  @override
  String get reviewRecentChanges => 'حالیہ تبدیلیاں';

  @override
  String get reviewChangeAfter => 'بعد میں';

  @override
  String get reviewChangeBefore => 'پہلے';

  @override
  String get reviewChangeRemoved => 'فعال فہرست سے ہٹا دیا گیا';

  @override
  String get reviewChangesIntro => 'پچھلے 30 دنوں میں Omi نے خود کیا بدلا۔ جو غلط لگے اسے واپس کریں۔';

  @override
  String get reviewChangeUndone => 'واپس کر دیا گیا۔ Omi اسے خود دوبارہ نہیں کرے گا۔';

  @override
  String get reviewChangeFailed => 'یہ تبدیلی اپ ڈیٹ نہیں ہو سکی۔ دوبارہ کوشش کریں۔';

  @override
  String get reviewChangesLoadFailed => 'حالیہ تبدیلیاں لوڈ نہیں ہو سکیں۔';

  @override
  String get reviewNoChangesTitle => 'ابھی تک کوئی تبدیلی نہیں';

  @override
  String get reviewNoChangesBody => 'جب Omi آپ کے نوٹس ترتیب دے گا تو تبدیلیاں یہاں نظر آئیں گی۔';

  @override
  String get reviewChangesSectionTerms => 'نام اور اصطلاحات';

  @override
  String get reviewChangesSectionTitles => 'عنوانات اور خلاصے';

  @override
  String get reviewChangesSectionOther => 'دیگر تبدیلیاں';

  @override
  String get reviewChangeUndoAll => 'سب کالعدم کریں';

  @override
  String get reviewChangeViewConversation => 'گفتگو دیکھیں';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'کالعدم نہیں ہو سکے: $failed/$total۔ دوبارہ کوشش کریں۔';
  }

  @override
  String get reviewShowMore => 'مزید دکھائیں';

  @override
  String get entityKeptCurrent => 'Omi کی طرف سے تازہ رکھا گیا';

  @override
  String get entityNotRight => 'درست نہیں؟';

  @override
  String get entityCorrectionTitle => 'کیا درست نہیں ہے؟';

  @override
  String get entityCorrectionHint => 'Omi کو بتائیں کیا ٹھیک کرنا ہے';

  @override
  String get entityCorrectionSaved => 'شکریہ۔ Omi اسے ٹھیک کر دے گا۔';

  @override
  String get entityCorrectionFailed => 'آپ کی اصلاح نہیں بھیجی جا سکی۔ دوبارہ کوشش کریں۔';

  @override
  String get entityLoadFailed => 'یہ صفحہ لوڈ نہیں ہو سکا۔';

  @override
  String get entityProject => 'پروجیکٹ';

  @override
  String get entityProjects => 'پروجیکٹس';

  @override
  String get entityDecisions => 'فیصلے';

  @override
  String get entityOpenTasks => 'کھلے ٹاسک';

  @override
  String get entityOpenThreads => 'کھلے معاملات';

  @override
  String entityWaitingOn(String name) {
    return '$name کا انتظار';
  }

  @override
  String entityDue(String date) {
    return 'آخری تاریخ $date';
  }

  @override
  String get entityWhatOmiKnows => 'Omi کیا جانتا ہے';

  @override
  String get entityRecentConversations => 'حالیہ گفتگوئیں';

  @override
  String get tasksNoProject => 'کوئی پروجیکٹ نہیں';

  @override
  String get tasksGroupByProject => 'پروجیکٹ کے لحاظ سے گروپ کریں';

  @override
  String get tasksGroupByDate => 'تاریخ کے لحاظ سے گروپ کریں';

  @override
  String get dreamReportTitle => 'Dream رپورٹ';

  @override
  String get dreamReportLiveBanner =>
      'Dream یہ تبدیلیاں خود لاگو کرتا ہے۔ کسی بھی تبدیلی کو حالیہ تبدیلیاں میں واپس کریں۔';

  @override
  String get dreamReportRunNow => 'ابھی چلائیں';

  @override
  String get dreamReportRunLimit => 'آج کوئی دستی رن باقی نہیں';

  @override
  String get dreamReportRunInProgress => 'ایک رن پہلے سے چل رہا ہے۔ ایک منٹ بعد دوبارہ کوشش کریں۔';

  @override
  String get dreamReportRunFailed => 'Dream نہیں چلایا جا سکا۔ دوبارہ کوشش کریں۔';

  @override
  String get dreamReportIdle => 'ابھی دیکھنے کے لیے کچھ نیا نہیں ہے۔';

  @override
  String get dreamReportLoadFailed => 'Dream رپورٹ لوڈ نہیں ہو سکی۔';

  @override
  String get dreamReportEmptyTitle => 'ابھی تک کوئی رن نہیں';

  @override
  String get dreamReportEmptyBody =>
      'جب کافی نئی سرگرمی جمع ہو جائے یا آپ ”ابھی چلائیں“ تھپتھپائیں تو Dream پس منظر میں ایک پاس چلاتا ہے۔';

  @override
  String get dreamReportScheduled => 'شیڈول شدہ';

  @override
  String get dreamReportManual => 'دستی';

  @override
  String dreamReportFailed(String error) {
    return 'ناکام ($error)';
  }

  @override
  String get dreamReportTimedOut => 'وقت کی حد پر رک گیا';

  @override
  String get dreamReportNothingFound => 'ٹھیک کرنے کو کچھ نہیں';

  @override
  String get dreamReportWouldFix => 'ٹھیک کرتا';

  @override
  String get dreamReportFixed => 'ٹھیک کر دیا گیا';

  @override
  String get dreamReportWouldAsk => 'آپ سے پوچھتا';

  @override
  String get dreamReportWouldSuggestTasks => 'ٹاسکس تجویز کرتا';

  @override
  String get dreamReportLearnedWords => 'سیکھے گئے الفاظ';

  @override
  String get dreamReportDeletedItem => 'حذف شدہ آئٹم';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'آج $count دستی رنز باقی ہیں',
      one: 'آج 1 دستی رن باقی ہے',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes اصلاحات',
      one: '1 اصلاح',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks تجاویز',
      one: '1 تجویز',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'اس اقتباس کے لیے جواب محفوظ ہو گیا۔';

  @override
  String get pinPersonDescription =>
      'پن کیے گئے لوگ آپ کی لوگوں کی فہرست میں سب سے اوپر رہتے ہیں اور صفائی سے نہیں ہٹتے۔';

  @override
  String get chatAppsProblemFailed => 'کچھ غلط ہو گیا۔ دوبارہ کوشش کریں۔';

  @override
  String chatAppsIsConnected(String app) {
    return '$app منسلک ہو گیا';
  }

  @override
  String get chatAppsRefreshFailed => 'ریفریش نہیں ہو سکا۔ آخری معلوم معلومات دکھائی جا رہی ہیں۔';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'صرف پڑھنے کے لیے۔ Omi کو $app میں جواب دیں۔';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'شکریہ۔ WhatsApp تیار ہوتے ہی یہاں نظر آئے گا۔';

  @override
  String get chatAppsUseTelegramForNow => 'فی الحال Telegram استعمال کریں';

  @override
  String chatAppsCouldNotOpen(String app) {
    return '$app نہیں کھل سکا۔ یقینی بنائیں کہ یہ انسٹال ہے اور دوبارہ کوشش کریں۔';
  }

  @override
  String get chatAppsTryPromise => 'کل میں نے سام سے کیا وعدہ کیا تھا؟';

  @override
  String get chatAppsDoesSave => 'یادیں محفوظ کرتا ہے اور آپ کے کام منظم کرتا ہے';

  @override
  String get chatAppsOnTheList => 'فہرست میں ہیں';

  @override
  String get chatAppsNoChatsTitle => 'ابھی کوئی چیٹ نہیں';

  @override
  String chatAppsInChannel(String app) {
    return '$app میں';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi ایک نجی لنک کے ساتھ Telegram کھولے گا جو صرف آپ کے لیے ہے۔';

  @override
  String get chatAppsOpenMessages => 'پیغامات کھولیں';

  @override
  String chatAppsDisconnectTitle(String app) {
    return '$app منقطع کریں؟';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'صحت، پیسہ اور جو کچھ بھی آپ نے نجی نشان زد کیا ہو، چیٹ ایپس سے باہر رہتا ہے۔';

  @override
  String get chatAppsConnectIMessageMessage =>
      'جس نمبر کو استعمال کرنا چاہتے ہیں اس سے Omi کو ایک پیغام بھیجیں۔ اس میں موجود کوڈ اس نمبر کو آپ کے اکاؤنٹ سے جوڑ دیتا ہے۔';

  @override
  String get chatAppsWhatsAppMessage =>
      'ہم Omi کو WhatsApp پر لانے پر کام کر رہے ہیں۔ تیار ہوتے ہی یہ یہاں نظر آئے گا۔';

  @override
  String chatAppsNoChatsMessage(String app) {
    return '$app میں Omi کے ساتھ آپ کی چیٹس یہاں نظر آئیں گی۔';
  }

  @override
  String get chatAppsViewChats => 'چیٹس دیکھیں';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi $app میں جواب دینا بند کر دے گا اور اس کے لیے رکھی گئی چیٹ کی تاریخ حذف کر دے گا۔ $app میں پہلے سے موجود پیغامات وہیں رہیں گے۔';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'یہ چیٹس یہاں صرف پڑھنے کے لیے ہیں۔ $app میں جواب دیں۔';
  }

  @override
  String get chatAppsAddToContacts => 'Omi کو رابطوں میں شامل کریں';

  @override
  String get chatAppsProPerkContext => 'Omi ہر ایپ میں سیاق و سباق یاد رکھتا ہے';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram اور iMessage آج ہی کام کرتے ہیں، انہی یادوں اور کاموں کے ساتھ۔';

  @override
  String get chatAppsComingLater => 'بعد میں آئے گا';

  @override
  String get chatAppsProblemRateLimited => 'بہت زیادہ کوششیں۔ ایک منٹ انتظار کریں اور دوبارہ کوشش کریں۔';

  @override
  String get chatAppsMessage => 'پیغام';

  @override
  String chatAppsOpenApp(String app) {
    return '$app کھولیں';
  }

  @override
  String get chatAppsTelegramSubtitle => 'صرف دو ٹیپ میں سیٹ اپ کریں';

  @override
  String get chatAppsLoadFailedTitle => 'چیٹ ایپس لوڈ نہیں ہو سکیں';

  @override
  String get chatAppsInsights => 'Omi کی بصیرتیں';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'بند: آپ انہیں صرف $app میں دیکھیں گے۔';
  }

  @override
  String get chatAppsProPerkText => 'Telegram اور iMessage سے Omi کو ٹیکسٹ کریں';

  @override
  String get chatAppsVoiceNotesSubtitle => 'وائس نوٹ بھیجیں اور Omi جواب دے گا۔';

  @override
  String get chatAppsPartOfPro => 'چیٹ ایپس Omi Pro کا حصہ ہیں';

  @override
  String get chatAppsMessagesApp => 'پیغامات';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram کسی اور ڈیوائس پر ہے؟';

  @override
  String get chatAppsHeroMessage =>
      'Telegram یا iMessage سے اپنے دن کے بارے میں پوچھیں، یادیں محفوظ کریں اور کام منظم کریں۔ آپ کی چیٹس اسی ایپ میں رہتی ہیں جو آپ استعمال کرتے ہیں، اور Omi ہر جگہ یاد رکھتا ہے کہ آپ نے کیا بات کی۔';

  @override
  String get chatAppsTryRemind => 'مجھے اتوار کو امی کو فون کرنے کی یاد دہانی کراؤ';

  @override
  String get chatAppsChannelsTitle => 'چیٹ ایپس';

  @override
  String get chatAppsDoesAnswer => 'آپ کی گفتگو اور یادوں کے بارے میں سوالوں کے جواب دیتا ہے';

  @override
  String chatAppsChannelChats(String app) {
    return '$app چیٹس';
  }

  @override
  String get chatAppsIncludedWithPro => 'OMI PRO کے ساتھ شامل';

  @override
  String get chatAppsLink => 'لنک';

  @override
  String get chatAppsNeverMessagesOthers => 'آپ کی طرف سے دوسروں کو کبھی پیغام نہیں بھیجتا';

  @override
  String get chatAppsNotConnectedTitle => 'منسلک نہیں';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Omi کے ساتھ آپ کی چیٹس Telegram پر بھی محفوظ ہوتی ہیں۔ Omi صرف آپ کو جواب دیتا ہے، دوسروں کو کبھی نہیں، اور آپ جب چاہیں منقطع کر سکتے ہیں۔';

  @override
  String get chatAppsProblemOffline => 'آپ آف لائن ہیں۔ اپنا کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get chatAppsIMessageSubtitle => 'اپنے فون نمبر سے Omi کو ٹیکسٹ کریں';

  @override
  String get chatAppsPrivateMemories => 'نجی یادیں ایپ میں رکھیں';

  @override
  String get chatAppsConnectTelegramTitle => 'Telegram منسلک کریں';

  @override
  String get chatAppsInsightsSubtitle => 'Omi کو یہاں آپ کو خلاصہ یا بصیرت بھیجنے دیں۔';

  @override
  String get chatAppsTelegramWaiting => 'آپ کے Telegram میں شروع کریں پر ٹیپ کرنے کا انتظار ہے…';

  @override
  String get chatAppsEntrySubtitle => 'ان ایپس میں Omi سے بات کریں جو آپ روزانہ استعمال کرتے ہیں۔';

  @override
  String chatAppsConnectedAs(String handle) {
    return '$handle کے طور پر منسلک';
  }

  @override
  String get chatAppsProPerkSave => 'چیٹ ہی سے یادیں محفوظ کریں اور کام منظم کریں';

  @override
  String get chatAppsConnectIMessageTitle => 'منسلک کرنے کے لیے Omi کو ٹیکسٹ کریں';

  @override
  String get chatAppsWaitingMessage => 'پیغام کو پیغامات میں بھیجیں۔ Omi کو ملتے ہی یہ اسکرین اپ ڈیٹ ہو جائے گی۔';

  @override
  String get chatAppsShowInApp => 'یہ چیٹس Omi ایپ میں دکھائیں';

  @override
  String get chatAppsCodeExpiredMessage => 'نیا کوڈ حاصل کریں اور اسے پیغامات سے بھیجیں۔';

  @override
  String get chatAppsNoMessages => 'کوئی پیغام نہیں';

  @override
  String get chatAppsHeroTitle => 'Omi سے وہیں چیٹ کریں جہاں آپ پہلے ہی چیٹ کرتے ہیں';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram، iMessage اور مزید';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'کوڈ $time میں ختم ہو جائے گا';
  }

  @override
  String get chatAppsNotConnectedMessage => 'یہ چیٹ ایپ منقطع کر دی گئی تھی۔';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi صرف آپ کو جواب دیتا ہے۔ وہ کبھی پہلے ٹیکسٹ نہیں کرتا۔';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'منقطع کرنے سے وہ تاریخ حذف ہو جاتی ہے جو Omi $app کے لیے رکھتا ہے۔';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'جب چاہیں $app میں Omi کو پیغام بھیجیں۔';
  }

  @override
  String get chatAppsTryAsking => 'پوچھ کر دیکھیں';

  @override
  String get chatAppsTelegramStepReturn => 'یہاں واپس آئیں۔ ہم تصدیق کر دیں گے کہ کام ہو گیا۔';

  @override
  String get chatAppsDoesFiles => 'فائلیں، تصاویر اور وائس نوٹس بھیجتا اور وصول کرتا ہے';

  @override
  String get chatAppsTryWeek => 'میرے ہفتے کا خلاصہ تین سطروں میں بتاؤ';

  @override
  String chatAppsChannelFooter(String app) {
    return 'آپ کی $app چیٹس $app ہی میں رہتی ہیں۔ Omi پھر بھی جانتا ہے کہ آپ نے ایپ اور اپنی دوسری چیٹ ایپس میں کیا بات کی۔';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp آ رہا ہے';

  @override
  String get chatAppsCodeExpiredTitle => 'یہ کوڈ ختم ہو گیا';

  @override
  String get chatAppsProblemUnavailable => 'چیٹ ایپس ابھی آپ کے اکاؤنٹ کے لیے دستیاب نہیں ہیں۔';

  @override
  String get chatAppsWhatOmiDoes => 'چیٹ ایپس میں Omi کیا کرتا ہے';

  @override
  String get chatAppsVoiceNotes => 'وائس نوٹس';

  @override
  String get chatAppsNotAvailableYet => 'ابھی دستیاب نہیں';

  @override
  String get chatAppsOpenMessagesAgain => 'پیغامات دوبارہ کھولیں';

  @override
  String chatAppsConnectedOn(String date) {
    return '$date کو منسلک ہوا';
  }

  @override
  String get chatAppsWaitingTitle => 'آپ کے ٹیکسٹ کا انتظار ہے';

  @override
  String get chatAppsEntryTitle => 'Omi سے چیٹ کریں';

  @override
  String get chatAppsTelegramStepOpen => 'نیچے Telegram کھولیں پر ٹیپ کریں';

  @override
  String get chatAppsShowInAppOn => 'آن: یہ Omi ایپ میں صرف پڑھنے والی چیٹس کے طور پر نظر آتی ہیں۔';

  @override
  String chatAppsDisconnectChannel(String app) {
    return '$app منقطع کریں';
  }

  @override
  String get chatAppsTelegramStepStart => 'Omi کے ساتھ اپنی چیٹ میں شروع کریں پر ٹیپ کریں';

  @override
  String get chatAppsLocked => 'Omi Pro درکار ہے';

  @override
  String chatAppsIMessageBody(String code) {
    return 'ہیلو Omi، لنک کوڈ $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return '$app میں چیٹ';
  }

  @override
  String get chatAppsContactsApp => 'رابطے';

  @override
  String get chatAppsCodeNote => 'کوڈ صرف ایک بار کام کرتا ہے اور 10 منٹ میں ختم ہو جاتا ہے۔';

  @override
  String get chatAppsMoreComing => 'مزید ایپس آ رہی ہیں۔';

  @override
  String get chatAppsInTheMeantime => 'فی الحال';

  @override
  String get chatAppsGetNewCode => 'نیا کوڈ حاصل کریں';

  @override
  String get chatAppsNotifyMe => 'مجھے مطلع کریں';

  @override
  String get chatAppsPrefilled => 'پہلے سے بھرا ہوا';

  @override
  String chatAppsTextThisTo(String address) {
    return 'نہیں کھلا؟ یہ $address کو ٹیکسٹ کریں';
  }

  @override
  String get chatAppsLinkExpired => 'وہ لنک ختم ہو گیا۔ نئے کے لیے Telegram کھولیں پر ٹیپ کریں۔';

  @override
  String chatAppsIMessageTo(String address) {
    return 'بنام: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return '“$task” کو مکمل نشان زد کریں؟';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'کام “$task” ہٹا دیں؟';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'کیا “$name” اور “$other” ایک ہی شخص ہیں؟';
  }

  @override
  String get reviewProposalMergeMemories => 'دو دہری یادیں ضم کریں؟';

  @override
  String get reviewProposalMemory => 'یہ یاد اپ ڈیٹ کریں؟';

  @override
  String reviewProposalEntitySummary(String name) {
    return '“$name” کا خلاصہ اپ ڈیٹ کریں؟';
  }

  @override
  String get reviewProposalGeneric => 'یہ تجویز کردہ درستی لاگو کریں؟';

  @override
  String get reviewProposalApply => 'لاگو کریں';

  @override
  String get reviewProposalSuggested => 'تجویز کردہ';

  @override
  String get reviewQuestionOutOfDate => 'یہ سوال پرانا ہو گیا ہے، اس لیے کچھ بھی تبدیل نہیں ہوا۔';

  @override
  String get reviewProposalConflict => 'Dream کی تجویز کے بعد یہ بدل گیا، اس لیے کچھ بھی لاگو نہیں کیا گیا۔';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count آئٹمز',
      one: '1 آئٹم',
      zero: 'کوئی آئٹم نہیں',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'تجویز کردہ';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'تمام پلان دیکھیں';

  @override
  String get paywallComparePlans => 'پلان دیکھیں';

  @override
  String get paywallYourPlan => 'آپ کا پلان';

  @override
  String get paywallNotNow => 'ابھی نہیں';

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
  String get firstCaptureOmi => 'میرے پاس Omi ہے';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'اپنی اومی کو جوڑیں';

  @override
  String get firstCaptureConnectDescription => 'اومی کو جوڑیں اور یہ دن بھر آپ کی گفتگو کو ہینڈز فری ریکارڈ کرے گی۔';

  @override
  String get firstCaptureConnect => 'میری اومی کو جوڑیں';

  @override
  String get firstCaptureNoDevice => 'میرے پاس ابھی اومی نہیں ہے۔';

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
      'چیک کریں کہ آپ کا Omi چارجڈ ہے اور اس کی لائٹ سرخ ہے۔ اسے اپنے فون کے قریب رکھیں اور دوبارہ کوشش کریں۔';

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
  String get paywallOutlineHeadline => 'اب ایک لفظ بھی نہ چھوڑیں۔';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/سال',
        'other': '/مہینہ',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/سال',
        'other': '/مہینہ',
      },
    );
    return '$days دن مفت، پھر $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Omi کے ساتھ اپنی فون کالز ریکارڈ کریں';

  @override
  String get paywallTrialHeadline => 'آپ کا مفت ٹرائل کیسے کام کرتا ہے یہ یہاں ہے۔';

  @override
  String get paywallTrialSlideSummariesTitle => 'Unlimited خلاصے، Pro پر ہمیشہ کھلے';

  @override
  String get paywallTrialSlideSummariesBody =>
      'ہر گفتگو اگلے اقدامات کے ساتھ ایک صاف خلاصہ بن جاتی ہے، تاکہ کچھ بھی چھوٹ نہ جائے۔';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'بہترین ٹرانسکرپشن';

  @override
  String get paywallTrialChipDetails => 'مزید تفصیلات پکڑتا ہے';

  @override
  String get paywallTrialChipSpeakers => 'بولنے والوں کی پہچان کرتا ہے';

  @override
  String get paywallTrialChipNoise => 'شور والے کمروں میں کام کرتا ہے';

  @override
  String get paywallTrialChipAccents => 'لہجوں کو سنبھالتا ہے';

  @override
  String get paywallTrialChipJargon => 'آپ کی اصطلاحات اور ناموں کو جانتا ہے';

  @override
  String get paywallTrialSlideSpeakersTitle => 'بولنے والوں کے نام، خودکار طور پر پتہ لگائے گئے';

  @override
  String get paywallTrialSlideAskTitle => 'ہر ماہ 1,000 سوالات، ہر گفتگو میں';

  @override
  String get paywallTrialBubbleFollowUp => 'اس میٹنگ سے ایک فالو اپ ای میل کا مسودہ تیار کریں۔';

  @override
  String get paywallTrialBubbleConflicts => 'کیا منگل کو جان نے جو کہا اس سے کوئی تضاد ہے؟';

  @override
  String get paywallTrialBubbleBlockers => 'ایسی کوئی بھی چیز تلاش کریں جو ہمیں سست کر سکتی ہے۔';

  @override
  String get paywallTrialSlideAppsTitle => 'آپ کی پسندیدہ ایپس کے ساتھ کام کرتا ہے';

  @override
  String get paywallTrialTodayTitle => 'آج';

  @override
  String get paywallTrialTodayBody => 'Pro میں سب کچھ کھلا ہے۔';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days دن مفت';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days دن Omi Pro، ہماری طرف سے۔';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return '$days دنوں میں';
  }

  @override
  String get paywallTrialEndsBody => 'ٹرائل ختم ہو جائے گا۔ اگر آپ منسوخ نہیں کرتے تو آپ سے چارج کیا جائے گا۔';

  @override
  String get paywallTrialFeatureModels => 'جدید ترین AI ماڈلز';

  @override
  String get paywallTrialProofLabel => 'لوگ کیا کہتے ہیں';

  @override
  String get paywallTrialFeatureAsk => 'ہر ماہ Omi سے 1,000 سوالات';

  @override
  String get paywallTrialBilledMonthly => 'ماہانہ بل کیا جائے گا';

  @override
  String get paywallTrialBilledYearly => 'سالانہ بل کیا جائے گا';

  @override
  String paywallTrialCta(String price) {
    return '$price میں شروع کریں';
  }

  @override
  String get paywallTrialCodeHint => 'Omi Pro کوڈ ہے؟ اسے اگلی اسکرین پر درج کریں۔';

  @override
  String get paywallTrialCancelNote => 'کسی بھی وقت منسوخ کریں۔ کوئی فیس نہیں، کوئی جرمانہ نہیں۔';

  @override
  String get paywallMonthlyFallbackTitle => 'پورے سال کے لیے ابھی تیار نہیں؟';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'اس کے بجائے ماہانہ سے شروع کریں۔ وہی $days دن مفت، پھر $price ماہانہ۔ کسی بھی وقت منسوخ کریں۔';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'ماہانہ مفت آزمائیں';

  @override
  String paywallTrialStarted(int days) {
    return 'Omi Pro کا آپ کا $days روزہ مفت ٹرائل شروع ہو گیا ہے۔';
  }

  @override
  String get paywallCancelAnytime => 'کسی بھی وقت منسوخ کریں۔';

  @override
  String get connectAnAgent => 'ایجنٹ کو جوڑیں';

  @override
  String syncCardSyncingAmount(String amount) {
    return '$amount آڈیو سنک ہو رہا ہے';
  }

  @override
  String get syncCardSyncingTitle => 'آپ کی ریکارڈنگز سنک ہو رہی ہیں';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'آپ کے Omi سے ڈاؤن لوڈ · $done / $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'اپ لوڈ · $done / $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount سنک کے لیے تیار';
  }

  @override
  String get syncDetailsTitle => 'سنک کی تفصیلات';

  @override
  String get syncDetailsRightNow => 'ابھی';

  @override
  String get syncDetailsYourOmi => 'آپ کا Omi';

  @override
  String get syncDetailsTransferSpeed => 'منتقلی کی رفتار';

  @override
  String get syncDetailsWaitingOnOmi => 'Omi پر منتظر';

  @override
  String get syncDetailsWaitingOnPhone => 'اس فون پر منتظر';

  @override
  String get syncDetailsTranscribing => 'ٹرانسکرائب ہو رہا ہے';

  @override
  String get syncDetailsAudioFiles => 'آڈیو فائلیں';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'نتائج کے منتظر اپ لوڈ شدہ فائلیں';

  @override
  String get syncDetailsCopy => 'سپورٹ کے لیے تفصیلات کاپی کریں';

  @override
  String get chatAppsChannelPlanRequired => 'Omi Pro پر دستیاب';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app کی گنجائش پوری ہو گئی ہے';
  }

  @override
  String get chatAppsJoinWaitlist => 'ویٹ لسٹ میں شامل ہوں';

  @override
  String get chatAppsOnWaitlist => 'آپ ویٹ لسٹ میں ہیں';

  @override
  String get chatAppsWaitlistJoined => 'آپ ویٹ لسٹ میں ہیں۔ جگہ ملنے پر ہم آپ کو بتائیں گے۔';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'سب تیار ہے، $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'سام کے ساتھ لنچ، جو جون میں لزبن جا رہی ہے۔ آپ کو جمعہ تک ٹیم کو ڈیک بھیجنا ہے اور گھر جاتے ہوئے دودھ لینا ہے۔';

  @override
  String get onboardingActDemoTask1 => 'جمعہ تک ٹیم کو ڈیک بھیجنا';

  @override
  String get onboardingActDemoTask2 => 'گھر جاتے ہوئے دودھ لینا';

  @override
  String get onboardingActDemoTitle => 'سیم کے ساتھ لنچ';

  @override
  String get onboardingActDictateBody => 'اپنے انداز میں کہیں۔ باقی Omi سنبھال لے گا۔';

  @override
  String get onboardingActDictateBodyOmi => 'بس بولیں۔ آپ کا Omi سن رہا ہے۔';

  @override
  String get onboardingActDictateExample =>
      'ابھی سیم کے ساتھ لنچ کیا، وہ جون میں لزبن جا رہی ہے! مجھے یاد دلانا کہ جمعہ تک ٹیم کو ڈیک بھیجنا ہے، اور گھر جاتے ہوئے دودھ لینا ہے۔';

  @override
  String get onboardingActDictateHint => 'ختم ہونے پر ٹک پر ٹیپ کریں';

  @override
  String get onboardingActDictateTitle => 'Omi کو اپنے دن کے بارے میں بتائیں';

  @override
  String get onboardingActIntro => 'آئیے Omi آزمائیں۔';

  @override
  String get onboardingActJustNow => 'ابھی ابھی';

  @override
  String get onboardingActMicAllow => 'مائیکروفون کی اجازت دیں';

  @override
  String get onboardingActMicBody => 'تاکہ جب آپ بات کریں تو Omi سن سکے۔';

  @override
  String get onboardingActMicFallbackBody => 'آپ کا Omi ابھی آڈیو نہیں بھیج رہا۔ فی الحال اپنا فون استعمال کریں۔';

  @override
  String get onboardingActMicTitle => 'Omi کو آپ کا مائیکروفون چاہیے';

  @override
  String get onboardingActNoAudioOmi => 'آپ کا Omi سنائی نہیں دے رہا۔ دیکھیں کہ وہ آن اور قریب ہو۔';

  @override
  String get onboardingActNoAudioPhone => 'ابھی آپ کی آواز نہیں آ رہی۔ تھوڑا اونچا بول کر دیکھیں۔';

  @override
  String get onboardingActNotesLabel => 'آپ کا دن، مختصراً';

  @override
  String get onboardingActPhoneMic => 'فون کا مائیکروفون';

  @override
  String get onboardingActRateTitle => 'اب تک Omi پسند آیا؟';

  @override
  String get onboardingActRemembers => 'Omi یاد رکھتا ہے تاکہ آپ کو نہ رکھنا پڑے';

  @override
  String get onboardingActSavedToTasks => 'آپ کے کاموں میں محفوظ';

  @override
  String get onboardingActTasksLabel => 'Omi نے آپ کے کام پکڑ لیے';

  @override
  String get onboardingActWriting => 'خلاصہ بن رہا ہے…';

  @override
  String get onboardingActYourWords => 'آپ نے یہ کہا';

  @override
  String get onboardingConnectOmi => 'Omi کو جوڑیں';

  @override
  String get onboardingConnectTapToConnect => 'کنیکٹ کرنے کے لیے اپنے Omi پر ٹیپ کریں۔';

  @override
  String get waitingRoomTitle => 'شروع کرنے کے لیے آپ کو Omi چاہیے';

  @override
  String get waitingRoomBody =>
      'یہ ایک چھوٹا پینڈنٹ ہے جو آپ پہنتے ہیں۔ یہ آپ کی گفتگو کو خلاصوں اور کاموں میں بدل دیتا ہے۔';

  @override
  String get waitingRoomOrderedTitle => 'آپ کا Omi راستے میں ہے';

  @override
  String get waitingRoomOrderedBody => 'جب یہ پہنچ جائے تو یہاں واپس آ کر اسے جوڑیں۔ تقریباً ایک منٹ لگتا ہے۔';

  @override
  String get waitingRoomArrived => 'میرا Omi پہنچ گیا';

  @override
  String get waitingRoomStepOrdered => 'آرڈر ہو گیا';

  @override
  String get waitingRoomTrackOrder => 'آرڈر ٹریک کریں';

  @override
  String get waitingRoomTrackOrderDetail => 'اسی ای میل سے سائن ان کریں جس سے آپ نے آرڈر کیا تھا';

  @override
  String get onboardingNoOmiYet => 'ابھی تک Omi نہیں ہے؟';

  @override
  String get onboardingOmiNotOrdered => 'ابھی آرڈر نہیں کیا';

  @override
  String get onboardingOmiOrdered => 'میں نے آرڈر کر دیا ہے';

  @override
  String get onboardingPermissionTapToFix => 'ٹھیک کرنے کے لیے ٹیپ کریں';

  @override
  String get onTheWayTitle => 'راستے میں';

  @override
  String get onTheWayAlmostReady => 'تقریباً تیار';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ریکارڈنگز',
      one: '1 ریکارڈنگ',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'ابھی تک کوئی سرگرمی نہیں';

  @override
  String get activityNewSemantics => 'سرگرمی، نئے آئٹمز';

  @override
  String get activityLoadFailed => 'آپ کی تمام سرگرمی لوڈ نہیں ہو سکی';

  @override
  String get activityNewItem => 'نیا';

  @override
  String get activityNeedsAttention => 'توجہ درکار ہے';

  @override
  String get activityRetryAll => 'سب دوبارہ کوشش کریں';

  @override
  String get activityAttentionStorageUnknownTitle => 'اسٹوریج کی جانچ ممکن نہیں';

  @override
  String get activityAttentionStorageSubtitle => 'ریکارڈنگز روک دی گئی ہیں';

  @override
  String get activityAttentionUploadStalledTitle => 'اپ لوڈ رک گیا ہے';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ریکارڈنگز انتظار میں ہیں',
      one: '1 ریکارڈنگ انتظار میں ہے',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'نوٹس دوبارہ بنائیں';

  @override
  String get attentionSummaryFailed => 'اس گفتگو کا خلاصہ نہیں بن سکا';

  @override
  String get activityAttentionSemantics => 'ایکٹیویٹی، توجہ درکار ہے';

  @override
  String connectAgentLastUsed(String time) {
    return 'آخری استعمال $time';
  }

  @override
  String get connectAgentDevelopers => 'ڈویلپرز کے لیے MCP اور API کلیدیں';

  @override
  String get connectAgentLoadFailed => 'آپ کے کنکشنز لوڈ نہیں ہو سکے۔';

  @override
  String get connectAgentActionFailed => 'کچھ غلط ہو گیا۔ دوبارہ کوشش کریں۔';

  @override
  String get connectChatGptTitle => 'ChatGPT جوڑیں';

  @override
  String get connectChatGptStepApprove => '\"کنیکٹ\" پر ٹیپ کریں، پھر Omi میں سائن ان کریں';

  @override
  String get connectChatGptStepSend => 'جو پیغام ہم نے آپ کے لیے لکھا ہے اسے بھیجیں';

  @override
  String get openChatGpt => 'ChatGPT کھولیں';

  @override
  String get chatGptConnectedEverywhere => 'فون اور کمپیوٹر پر منسلک';

  @override
  String get tryAskingChatGpt => 'ChatGPT سے پوچھ کر دیکھیں';

  @override
  String get tryAskingChatGptFooter => 'کسی ایک پر ٹیپ کریں تاکہ ChatGPT اسے بھر کر کھل جائے۔';

  @override
  String get chatGptExampleMeetings => 'کل کی میٹنگز میں میں نے کس بات پر اتفاق کیا؟';

  @override
  String get chatGptExampleTasks => 'میرے Omi کے زیرِ التوا کاموں کو اس ہفتے کے منصوبے میں بدل دو۔';

  @override
  String get chatGptExampleGoals => 'Omi میرے اہداف کے بارے میں کیا جانتا ہے؟';

  @override
  String get disconnectChatGpt => 'ChatGPT منقطع کریں';

  @override
  String get disconnectChatGptQuestion => 'ChatGPT منقطع کریں؟';

  @override
  String get disconnectChatGptMessage => 'ChatGPT اب آپ کی Omi یادیں، بات چیت یا کام نہیں پڑھ سکے گا۔';

  @override
  String connectAgentNamed(String name) {
    return '$name جوڑیں';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'کلید “$name” بن گئی';
  }

  @override
  String get connectAgentPrepareFailed => 'کلید نہیں بن سکی۔ اپنا کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get copyPrompt => 'پرامپٹ کاپی کریں';

  @override
  String revokeAgentKeyQuestion(String name) {
    return '$name کی کلید منسوخ کریں؟';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name فوراً آپ کی Omi میموری تک رسائی کھو دیتا ہے۔';
  }

  @override
  String get reconnect => 'دوبارہ کنیکٹ کریں';

  @override
  String get chatGptNeedsReconnect => 'مزید رسائی درکار ہے۔ درست کرنے کے لیے دوبارہ کنیکٹ کریں۔';

  @override
  String get summaryNotSummarizedYet => 'ابھی تک خلاصہ نہیں کیا گیا';

  @override
  String get summaryEmptyStateBody => 'Omi اس گفتگو کو جائزے، اہم نکات اور کرنے کے کاموں میں بدل سکتا ہے۔';

  @override
  String get summaryWithOmi => 'Omi سے خلاصہ کریں';

  @override
  String summaryWithTemplate(String name) {
    return '$name سے خلاصہ کریں';
  }

  @override
  String get summaryUseDifferentTemplate => 'دوسرا ٹیمپلیٹ استعمال کریں';

  @override
  String get summaryFromTheTranscript => 'ٹرانسکرپٹ سے';

  @override
  String get summaryReadFullTranscript => 'مکمل ٹرانسکرپٹ پڑھیں';

  @override
  String get summarySheetTitle => 'اس سے خلاصہ کریں';

  @override
  String get summaryOmiTemplateSubtitle => 'جائزہ، اہم نکات اور کرنے کے کام';

  @override
  String get summaryYourTemplates => 'آپ کے ٹیمپلیٹس';

  @override
  String get summarySuggestedTemplates => 'اس گفتگو کے لیے تجویز کردہ';

  @override
  String get summaryBrowseTemplates => 'ٹیمپلیٹس براؤز کریں';

  @override
  String get summaryCreateYourOwn => 'اپنا بنائیں';

  @override
  String get summaryUseForNewConversations => 'اسے میرا ڈیفالٹ بنائیں';

  @override
  String get summaryTemplatesLoadFailed => 'آپ کے ٹیمپلیٹس لوڈ نہیں ہو سکے۔ Omi اب بھی کام کر رہا ہے۔';

  @override
  String get summaryNoTemplatesYet => 'آپ نے ابھی تک کوئی ٹیمپلیٹ شامل نہیں کیا۔ کچھ براؤز کریں یا اپنا بنائیں۔';

  @override
  String summarySummarizingWith(String name) {
    return '$name سے خلاصہ کیا جا رہا ہے…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name مکمل نہیں کر سکا';
  }

  @override
  String get summaryTemplateFailedBody => 'ٹیمپلیٹ نے اس گفتگو کا کوئی خلاصہ نہیں دیا۔';

  @override
  String get summaryWithOmiInstead => 'اس کے بجائے Omi سے خلاصہ کریں';

  @override
  String get summaryBusyTitle => 'ابھی کارروائی جاری ہے';

  @override
  String get summaryBusyBody => 'Omi پہلے ہی اس گفتگو پر کام کر رہا ہے۔ مکمل ہونے پر خلاصہ یہاں ظاہر ہوگا۔';

  @override
  String get summaryTranscriptionPendingTitle => 'ابھی تک ٹرانسکرائب نہیں ہوا';

  @override
  String get summaryTranscriptionPendingBody => 'ٹرانسکرپٹ تیار ہونے پر خلاصہ ظاہر ہوگا۔';

  @override
  String get summaryCheckAgain => 'دوبارہ چیک کریں';

  @override
  String get summaryLimitTitle => 'خلاصے کی حد پوری ہو گئی';

  @override
  String get summaryLimitBody => 'آپ نے پچھلے ایک گھنٹے میں کئی خلاصے دوبارہ بنائے ہیں۔ بعد میں دوبارہ کوشش کریں۔';

  @override
  String get summaryFailedTitle => 'خلاصہ نہیں ہو سکا';

  @override
  String get summaryProviderQuota => 'اپنے اے آئی فراہم کنندہ کے اکاؤنٹ میں رقم ڈالیں یا اس کا کوٹا دیکھیں۔';

  @override
  String get summaryProviderRateLimit =>
      'آپ کا اے آئی فراہم کنندہ درخواستوں کی شرح محدود کر رہا ہے۔ بعد میں دوبارہ کوشش کریں۔';

  @override
  String get summaryProviderInvalidKey => 'سیٹنگز میں اپنے اے آئی فراہم کنندہ کی API کلید اپ ڈیٹ کریں۔';

  @override
  String get summaryFailedBody => 'اس گفتگو کا خلاصہ کرتے وقت کچھ غلط ہو گیا۔';

  @override
  String get noContentToDisplay => 'دکھانے کے لیے کوئی مواد نہیں';

  @override
  String get processingTakingLonger => 'ابھی کام جاری ہے — اس میں معمول سے زیادہ وقت لگ رہا ہے۔';

  @override
  String get onDeviceAtCapTitle => 'آپ اس مہینے کی حد تک پہنچ گئے ہیں';

  @override
  String get onDeviceAtCapBody => 'Omi اب بھی ریکارڈ کر رہا ہے۔ منتخب کریں کہ اس ماہ کا باقی حصہ کیسے ٹرانسکرائب ہو۔';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'آپ کا استعمال $date کو ری سیٹ ہوگا۔';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'اسی فون پر ٹرانسکرائب کریں';

  @override
  String get onDeviceIncluded => 'شامل';

  @override
  String get onDeviceOptionChargingBody => 'فون چارج ہوتے ہوئے چلتا ہے۔';

  @override
  String get onDeviceUpgradeBody => 'بولنے والوں کو الگ پہچاننے اور زیادہ درستگی کے لیے Omi Pro میں اپ گریڈ کریں';

  @override
  String get onDeviceAtCapFooter =>
      'دونوں صورتوں میں کچھ ضائع نہیں ہوتا۔ آپ اسے ترتیبات › تحریری شکل میں تبدیلی میں بدل سکتے ہیں۔';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'مرحلہ $step از $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi اسپیچ ماڈل ایک بار ڈاؤن لوڈ کرتا ہے۔ اس کے بعد آپ کی ریکارڈنگز یہیں متن بن جاتی ہیں، آپ کے استعمال میں شمار کیے بغیر۔';

  @override
  String get onDeviceSpeechModel => 'اسپیچ ماڈل';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Wi-Fi پر ڈاؤن لوڈ ہو رہا ہے · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'ڈاؤن لوڈ ہو رہا ہے · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'تقریباً $time باقی';
  }

  @override
  String get onDeviceWaitingForWifi => 'Wi-Fi کا انتظار ہے';

  @override
  String get onDeviceDownloadFailed => 'ڈاؤن لوڈ مکمل نہیں ہوا';

  @override
  String get onDeviceModelNotDownloaded => 'ڈاؤن لوڈ نہیں ہوا';

  @override
  String onDeviceModelInstalled(String size) {
    return 'انسٹال شدہ · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'اس فون پر ابھی دستیاب نہیں';

  @override
  String get onDeviceSetupKeepRecording => 'ڈاؤن لوڈ کے دوران ریکارڈنگ جاری رکھیں۔ کچھ بھی اس کا انتظار نہیں کرتا۔';

  @override
  String get onDeviceSetupAudioStays => 'ٹرانسکرائب ہونے تک آڈیو آپ کے فون پر ہی رہتی ہے۔';

  @override
  String get onDeviceWifiOnly => 'صرف Wi-Fi پر ڈاؤن لوڈ کریں';

  @override
  String get onDeviceDownloadModel => 'اسپیچ ماڈل ڈاؤن لوڈ کریں';

  @override
  String get onDeviceScheduleTitle => 'کب ٹرانسکرائب کریں';

  @override
  String get onDeviceScheduleHeadline => 'Omi کب ٹرانسکرائب کرے؟';

  @override
  String get onDeviceScheduleBody => 'آپ اسے کسی بھی وقت بدل سکتے ہیں۔';

  @override
  String get onDeviceScheduleCharging => 'چارجنگ کے دوران';

  @override
  String get onDeviceScheduleChargingBody => 'چارجر لگانے کے بعد، عموماً رات بھر میں، ٹرانسکرپٹس نظر آتے ہیں۔';

  @override
  String get onDeviceBatteryAlmostNone => 'بیٹری: تقریباً نہیں';

  @override
  String get onDeviceScheduleHours => 'ہر چند گھنٹے بعد';

  @override
  String get onDeviceScheduleHoursBody =>
      'بیٹری پر مختصر وقفوں میں کام مکمل کرتا ہے، اس لیے ٹرانسکرپٹس شاذ و نادر ہی چند گھنٹوں سے زیادہ پیچھے ہوتے ہیں۔';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'بیٹری: روزانہ تقریباً $percent%';
  }

  @override
  String get onDeviceScheduleLive => 'بولتے وقت';

  @override
  String get onDeviceScheduleLiveBody => 'Omi کھلا ہونے کے دوران باقاعدگی سے نقل نویسی کرتا ہے۔';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'بیٹری: فی گھنٹہ گفتگو تقریباً $percent%';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration ٹرانسکرپشن کے انتظار میں';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'فون کو چارجر لگانے کے بعد یہ تیار ہو جائیں گی۔ ریکارڈنگ معمول کے مطابق جاری ہے۔';

  @override
  String get onDeviceQueueHoursBody => 'Omi ہر چند گھنٹے بعد کام مکمل کرتا ہے۔ ریکارڈنگ معمول کے مطابق جاری ہے۔';

  @override
  String get onDeviceQueueLowBatteryBody =>
      'بیٹری کم ہونے کی وجہ سے چارجر کا انتظار ہے۔ ریکارڈنگ معمول کے مطابق جاری ہے۔';

  @override
  String get onDeviceTranscribeNow => 'ابھی ٹرانسکرائب کریں';

  @override
  String get onDeviceUsesBattery => 'بیٹری استعمال ہوتی ہے';

  @override
  String get onDeviceTranscribing => 'ٹرانسکرائب ہو رہا ہے…';

  @override
  String get onDeviceWaitingForCharger => 'چارجر کا انتظار ہے';

  @override
  String get onDeviceWaitingToTranscribe => 'ٹرانسکرپشن کا انتظار ہے';

  @override
  String get onDeviceWaitingForSetup => 'محفوظ ہو گیا، سیٹ اپ کا انتظار ہے';

  @override
  String get onDeviceTranscribedOnIphone => 'اس iPhone پر ٹرانسکرائب کیا گیا';

  @override
  String get onDeviceTranscribedOnPhone => 'اس فون پر ٹرانسکرائب کیا گیا';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'اس iPhone پر ٹرانسکرائب اور خلاصہ کیا گیا';

  @override
  String get onDeviceSummarizedByCloud => 'Omi Cloud نے خلاصہ کیا';

  @override
  String get onDeviceWhyPhoneTitle => 'یہ آپ کے فون پر کیوں کیا گیا';

  @override
  String get onDeviceWhyLiveHoursUsed => 'آپ اس مہینے کی حد تک پہنچ گئے، اس لیے Omi نے اسے آپ کے فون پر نقل کیا۔';

  @override
  String get onDeviceWhySavingLiveHours => 'استعمال بچانے کے لیے آپ نے اس فون پر نقل کا انتخاب کیا۔';

  @override
  String get onDeviceWhySummaryOnPhone => 'خلاصہ بھی اسی iPhone پر لکھا گیا۔';

  @override
  String get onDeviceWhyNoSummary => 'ڈیوائس پر تیار کردہ تحریروں کے خلاصے بند ہیں، اس لیے کوئی خلاصہ نہیں ہے۔';

  @override
  String get onDeviceWhyCloudTitle => 'یہ خلاصہ Omi Cloud نے کیوں لکھا';

  @override
  String get onDeviceWhyCloudIphone =>
      'یہ iPhone خود خلاصہ نہیں بنا سکتا (اس کے لیے iPhone 15 Pro یا جدید تر درکار ہے)۔ ٹرانسکرپٹ آپ کے فون پر بنایا گیا، اور خلاصے کے لیے صرف اس کا متن Omi کو بھیجا گیا۔ یہ آپ کے استعمال میں شمار نہیں ہوتا۔';

  @override
  String get onDeviceWhyCloudPhone =>
      'یہ فون خود خلاصہ نہیں بنا سکتا۔ ٹرانسکرپٹ آپ کے فون پر بنایا گیا، اور خلاصے کے لیے صرف اس کا متن Omi کو بھیجا گیا۔ یہ آپ کے استعمال میں شمار نہیں ہوتا۔';

  @override
  String get onDeviceRedoWithCloud => 'Omi Cloud سے دوبارہ کریں';

  @override
  String get onDeviceRedoHint => 'بولنے والوں کو الگ پہچاننے اور زیادہ درستگی کے لیے Omi Pro میں اپ گریڈ کریں';

  @override
  String get onDeviceKeepEverything => 'ڈیوائس پر تیار کردہ تحریروں کے خلاصے چھوڑ دیں';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'ڈیوائس پر تیار کردہ تحریروں کا خلاصہ خودکار طور پر نہیں بنتا۔ Omi کو براہ راست نقل نویسی اور کلاؤڈ کی مطابقت پذیری سے اب بھی آڈیو مل سکتی ہے۔ چیٹ یا ترمیم کرتے وقت یا یہ سیٹنگ بند کرنے کے بعد Omi کو متن بھی مل سکتا ہے۔';

  @override
  String get onDeviceAfterLiveHours => 'جب آپ اپنی حد تک پہنچیں';

  @override
  String get onDeviceWhen => 'کب';

  @override
  String get onDeviceSummaries => 'خلاصے';

  @override
  String get onDeviceSummariesOnIphone => 'اس iPhone پر';

  @override
  String get onDeviceSummariesCloud => 'Omi Cloud کے ذریعے';

  @override
  String get onDeviceSaveLiveHours => 'ہمیشہ اس فون پر نقل کریں';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'آپ کا استعمال بچاتا ہے۔ بولنے والے کے لیبل نہیں۔';

  @override
  String get onDeviceOnThisPhone => 'اس فون پر';

  @override
  String get onDeviceAudioWaiting => 'فون پر منتظر آڈیو';

  @override
  String get onDeviceRemoveModel => 'اسپیچ ماڈل ہٹائیں';

  @override
  String get onDeviceRemoveModelTitle => 'اسپیچ ماڈل ہٹائیں؟';

  @override
  String get onDeviceRemoveModelMessage =>
      'ریکارڈنگز اس فون پر تب تک رکیں گی جب تک آپ اسے دوبارہ ڈاؤن لوڈ نہیں کرتے یا استعمال ری سیٹ نہیں ہوتا۔';

  @override
  String get onDeviceRemove => 'ہٹائیں';

  @override
  String get onDeviceFinishSetupTitle => 'اپنے ٹرانسکرپٹس دیکھنے کے لیے سیٹ اپ مکمل کریں';

  @override
  String get onDeviceFinishSetupBody =>
      'آپ اس مہینے کی حد تک پہنچ گئے ہیں۔ Omi اب بھی آپ کے فون پر آڈیو ریکارڈ اور محفوظ کر رہا ہے۔ اسپیچ ماڈل ڈاؤن لوڈ کریں، وہ پیچھے رہ گیا کام پورا کر لے گا۔';

  @override
  String onDeviceDownloadSize(String size) {
    return '$size ڈاؤن لوڈ';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'یہ فون ابھی اسپیچ ماڈل نہیں چلا سکتا۔ آڈیو اس وقت تک محفوظ رہتا ہے جب تک استعمال ری سیٹ نہ ہو یا آپ اپ گریڈ نہ کریں۔';

  @override
  String get onDeviceEntrySubtitle => 'حد تک پہنچنے پر اس فون پر نقل کریں';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% استعمال ہوا · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% استعمال ہوا · تقریباً $hours گھنٹے ریکارڈنگ باقی · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'مزید استعمال حاصل کریں';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'تقریر تیار ہو رہی ہے · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'ریکارڈنگ، $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · نقل کے انتظار میں';
  }

  @override
  String get heldAudioLiveTitle => 'کلاؤڈ نقل نویسی رکی ہوئی ہے';

  @override
  String get heldAudioLiveBody => 'آپ اس مہینے کی حد تک پہنچ گئے ہیں۔ Omi ریکارڈنگ جاری رکھتا ہے۔';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return 'حد کے بعد $minutes منٹ ریکارڈ ہوئے';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration انتظار میں';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration ٹرانسکرپشن کے انتظار میں';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'اور $count مزید',
      one: 'اور 1 مزید',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'آپ کی منتظر ریکارڈنگز کو متن میں بدلا جا رہا ہے';

  @override
  String get processingPaused => 'پروسیسنگ روک دی گئی ہے۔ آپ اس مہینے کی حد تک پہنچ گئے ہیں۔';

  @override
  String get processingStored => 'آپ کی ریکارڈنگز بعد کے لیے محفوظ ہیں۔';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration، اس ماہ کے وقت کا $percent%۔';
  }

  @override
  String get processingNewestFirst => 'ہم دستیاب کوٹے میں تازہ ترین ریکارڈنگز پہلے پروسیس کریں گے۔ باقی منتظر رہیں گی۔';

  @override
  String get processingProgress => 'آپ کی منتظر ریکارڈنگز پروسیس ہو رہی ہیں…';

  @override
  String get waitingForTranscriptionAllowance => 'آڈیو کی تحریری نقل کے کوٹے کا انتظار ہے';

  @override
  String get processingDeferred => 'پروسیسنگ کی منتظر';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگوئیں منتظر',
      one: '1 گفتگو منتظر',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return '$saved آڈیو محفوظ ہوا، کل $total';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi پر ریکارڈنگ جاری ہے';

  @override
  String get episodeNow => 'ابھی';

  @override
  String episodeLiveFor(String duration) {
    return 'لائیو · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count لمحات',
      one: '1 لمحہ',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'لمحات';

  @override
  String get episodeFollowUps => 'اگلے اقدامات';

  @override
  String get episodeOpenTranscript => 'نقل کھولیں';

  @override
  String get episodeSoFar => 'اب تک';

  @override
  String get episodeUpdatedJustNow => 'ابھی اپ ڈیٹ ہوا · آخر میں مکمل نوٹس';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return '$minutes منٹ پہلے اپ ڈیٹ ہوا · آخر میں مکمل نوٹس';
  }

  @override
  String get episodeNotesUnavailable => 'جاری نوٹس اپ ڈیٹ نہیں ہو رہے۔ فی الحال متن دیکھیں۔';

  @override
  String episodeCaptureFor(String duration) {
    return 'ریکارڈنگ · $duration';
  }

  @override
  String get episodePrevious => 'پچھلی قسط';

  @override
  String captureChunksPending(int pending) {
    return 'زیرِ التوا حصے: $pending';
  }

  @override
  String get episodeNotesSoon => 'گفتگو کے پہلے چند منٹ بعد نوٹس ظاہر ہوں گے۔';

  @override
  String get episodeWrapUpNow => 'ابھی ختم کریں';

  @override
  String get episodeWrapsUpHint => 'جب آپ آگے بڑھیں گے تو Omi اسے ختم کر دے گا';

  @override
  String episodeTaskCaptured(String text) {
    return 'کام نوٹ کیا گیا: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'یاد دہانی نوٹ کی گئی: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'کام محفوظ ہو گیا: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'آپ کے Omi سے $duration شامل ہو رہا ہے';
  }

  @override
  String get episodeListeningNow => 'ابھی سن رہا ہے';

  @override
  String get deviceHeardToday => 'آج سنا گیا';

  @override
  String get deviceToSync => 'سنک باقی';

  @override
  String get deviceRightNow => 'اس وقت';

  @override
  String deviceLiveEpisode(String duration) {
    return 'لائیو قسط · $duration';
  }

  @override
  String get deviceCatchingUp => 'پیچھے رہ جانے والا شامل ہو رہا ہے';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done/$total منٹ';
  }

  @override
  String get deviceControls => 'کنٹرولز';

  @override
  String homeBackgroundLine(String items) {
    return 'نیز: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'اپنے Omi کا بٹن دبائیں';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'ایک مختصر دباؤ۔ پھر کچھ بھی پوچھیں۔';

  @override
  String get deviceOnboardingAskNowTitle => 'اپنا سوال پوچھیں';

  @override
  String get deviceOnboardingAskNowSubtitle => 'بلند آواز میں کہیں۔ Omi سن رہا ہے۔';

  @override
  String get deviceOnboardingPressAgainHint => 'ہو گیا؟ بھیجنے کے لیے بٹن دوبارہ دبائیں۔';

  @override
  String trialUpsellTitle(int days) {
    return 'Omi Pro کو $days دن مفت آزمائیں';
  }

  @override
  String get trialUpsellCardNote => 'شروع کرنے کے لیے کارڈ شامل کریں۔ آج آپ کچھ ادا نہیں کریں گے۔';

  @override
  String trialUpsellRenewalTerms(int days) {
    return '$days دن بعد، اگر آپ پہلے منسوخ نہ کریں تو نیچے دی گئی قیمت پر آپ کا ادا شدہ منصوبہ شروع ہو جائے گا۔ ترتیبات میں، پھر منصوبہ اور استعمال میں منسوخ کریں۔';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'میرا $days دن کا ٹرائل لیں';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'اپنا $days دن کا مفت ٹرائل شروع کریں';
  }

  @override
  String get pairingPowerOnTitle => 'اپنے Omi کو آن کریں';

  @override
  String get pairingPowerOnSubtitle => 'بٹن ایک بار دبائیں اور فون کے قریب رکھیں۔';

  @override
  String get walkthroughBackgroundRecordingNote => 'بس اتنا ہی۔ Omi پس منظر میں آپ کی گفتگو ریکارڈ کرتا رہے گا۔';

  @override
  String get noThanks => 'نہیں، شکریہ';

  @override
  String get recapInTheBackground => 'پس منظر میں';

  @override
  String retentionOfferAccept(int percent) {
    return '$percent% رعایت کے ساتھ رہیں';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'رہیں اور ہر ماہ $price ادا کریں، اگلے $months مہینے۔';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'ہو گیا۔ $percent% رعایت، اگلے $months مہینے۔';
  }

  @override
  String get othersSpeakerLabel => 'دیگر';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'مکمل';

  @override
  String get openLoopAnswerRemind => 'بعد میں یاد دلائیں';

  @override
  String get openLoopAnswerDrop => 'چھوڑ دیں';

  @override
  String get syncRejectionInvalidDate => 'غلط ریکارڈنگ کی تاریخ';

  @override
  String get syncDeleteKeptUploading => 'کچھ حصے اب بھی اپلوڈ ہو رہے ہیں اور محفوظ رکھے گئے ہیں';

  @override
  String get syncRejectionServer => 'سرور نے مسترد کیا';

  @override
  String get syncRejectionTooLarge => 'بہت بڑا';

  @override
  String get syncCardUploadsPaused => 'اپلوڈز چند لمحے کے لیے روک دیے گئے ہیں۔ یہ خودکار طور پر دوبارہ شروع ہوں گے۔';

  @override
  String episodeContinues(Object title) {
    return '“$title” جاری ہے';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· $time سے';
  }

  @override
  String get episodeNotesStartWithTranscript => 'نوٹس حتمی نقل کے پہنچنے پر شروع ہوں گے۔';

  @override
  String livePreviewBehind(Object duration) {
    return 'حتمی نقل تقریباً $duration پیچھے ہے';
  }

  @override
  String get livePreviewCatchingUp => 'حتمی نقل پہنچ رہا ہے';

  @override
  String get livePreviewNoEngineBody => 'آپ کے الفاظ کہنے کے ایک دو منٹ بعد یہاں ظاہر ہوتے ہیں۔';

  @override
  String get livePreviewOnPhoneDivider => 'ابھی، اس فون پر';

  @override
  String get livePreviewTurnOnLiveText => 'براہِ راست متن آن کریں';

  @override
  String get onTheWayUploadsByItself => 'خود بخود اپ لوڈ ہو جاتا ہے۔ جیسے ہی یہ پہنچتا ہے، بات چیتیں بنتی جاتی ہیں۔';

  @override
  String get onTheWayUploadsWhenOnline =>
      'جیسے ہی آپ دوبارہ آن لائن ہوں گے، خود بخود اپ لوڈ ہو جائے گا۔ جیسے ہی یہ پہنچتا ہے، بات چیتیں بنتی جاتی ہیں۔';

  @override
  String get onTheWayDayUploading => 'اپ لوڈ ہو رہا ہے';

  @override
  String get onTheWayDayNext => 'اگلا';

  @override
  String get onTheWayDayQueued => 'قطار میں';

  @override
  String get onTheWayNoDate => 'کوئی تاریخ نہیں';

  @override
  String get onTheWayFootnote =>
      'ناکام ہونے والی ریکارڈنگز پس منظر میں دوبارہ کوشش کرتی رہتی ہیں۔ جو ہم ٹرانسکرائب نہیں کر سکتے وہ خود بخود ہمیں رپورٹ ہو جاتا ہے۔';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count ریکارڈنگز ابھی اپ لوڈ نہیں ہوئیں۔ اب حذف کرنے سے یہ ضائع ہو جائیں گی — اپ لوڈ مکمل ہونے تک ایپ کھلی رکھیں۔',
      one: '1 ریکارڈنگ ابھی اپ لوڈ نہیں ہوئی۔ اب حذف کرنے سے یہ ضائع ہو جائے گی — اپ لوڈ مکمل ہونے تک ایپ کھلی رکھیں۔',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'جانے سے پہلے دیکھیں کہ آپ کے ڈیٹا کے ساتھ کیا ہوگا۔';

  @override
  String get deletePauseConfirmation => 'Omi روک دیا گیا ہے۔ جب چاہیں ریکارڈنگ دوبارہ شروع کریں۔';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ریکارڈنگز پر ابھی کارروائی جاری ہے۔ یہ آپ کے اکاؤنٹ میں مزید ',
      one: '1 ریکارڈنگ پر ابھی کارروائی جاری ہے۔ یہ آپ کے اکاؤنٹ میں مزید ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days دن.',
      one: '1 دن.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'آپ کی یادیں اور گفتگوئیں $days دن بعد مٹا دی جائیں گی۔',
      one: 'آپ کی یادیں اور گفتگوئیں 1 دن بعد مٹا دی جائیں گی۔',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'آپ کی ایپس اور انٹیگریشنز فوراً منقطع ہو جائیں گی۔';

  @override
  String get deleteSubscriptionImmediately => 'آپ کی سبسکرپشن فوراً منسوخ ہو جائے گی۔';

  @override
  String get deleteRestoreTitle => 'آپ کا اکاؤنٹ حذف ہونے کا منتظر ہے';

  @override
  String get deleteRestoreSubtitle => 'ارادہ بدل گیا؟ مٹائے جانے سے پہلے اپنا اکاؤنٹ بحال کریں۔';

  @override
  String get deleteRestoreKeepData => 'اپنی یادیں اور گفتگوئیں بحال کریں۔';

  @override
  String get deleteRestoreBillingNotice =>
      'آپ کی سبسکرپشن منسوخ ہی رہے گی۔ بحالی کے بعد ایپس اور انٹیگریشنز دوبارہ منسلک کریں۔';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'اپنا اکاؤنٹ بحال کرنے کے لیے آپ کے پاس $days دن باقی ہیں۔',
      one: 'اپنا اکاؤنٹ بحال کرنے کے لیے آپ کے پاس 1 دن باقی ہے۔',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'میرا اکاؤنٹ بحال کریں';

  @override
  String get deleteFinishButton => 'حذف کرنا مکمل کریں';

  @override
  String get deleteFinishNowButton => 'میرا اکاؤنٹ ابھی مٹا دیں';

  @override
  String get deleteFinishNowWarning =>
      'اس سے بحالی کی مہلت ختم ہو جائے گی۔ آپ کا اکاؤنٹ اور اس کی ریکارڈنگز مستقل طور پر مٹا دی جائیں گی۔';

  @override
  String get deleteRestoreLessThanDayRemaining => 'اپنا اکاؤنٹ بحال کرنے کے لیے آپ کے پاس ایک دن سے کم وقت باقی ہے۔';

  @override
  String get deleteFinishNowTitle => 'اپنا اکاؤنٹ حذف کریں؟';

  @override
  String get syncHealthAlerts => 'سنک ہیلتھ الرٹس';

  @override
  String get syncHealthAlertsDescription => 'اگر Omi ایک دن سے زیادہ ریکارڈنگز سنک نہ کرے تو الرٹ دیں';

  @override
  String get syncStallAlertTitle => 'Omi سنک نہیں ہو رہا';

  @override
  String syncStallAlertBody(int hours) {
    return 'آپ کے Omi سے $hours گھنٹوں سے زیادہ کوئی ریکارڈنگ سنک نہیں ہوئی۔ اپنے ڈیوائس کا کنکشن چیک کرنے کے لیے Omi کھولیں۔';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi سنک نہیں ہو رہا';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return '$hours گھنٹوں سے زیادہ کوئی ریکارڈنگ سنک نہیں ہوئی';
  }

  @override
  String get yearlySwitchTitle => 'سالانہ پر منتقل کریں';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'سال میں $amount بچائیں';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'سالانہ ادائیگی سے سال میں $amount بچائیں';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'سالانہ: پہلے سال $monthly ماہانہ';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'سالانہ بل: پہلے سال $price، پھر سالانہ $yearly';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'وہی پلان، سال میں ایک بار ادائیگی';

  @override
  String get yearlySwitchPlanLabel => 'پلان';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan، سالانہ $price';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'پہلا سال';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly ماہانہ، $price سالانہ';
  }

  @override
  String get yearlySwitchDueToday => 'آج واجب الادا';

  @override
  String get yearlySwitchRenews => 'تجدید';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date کو $price';
  }

  @override
  String get yearlySwitchCreditNote => 'اس مہینے کے باقی دنوں کا کریڈٹ شامل ہے۔';

  @override
  String get yearlySwitchDeclined => 'ادائیگی مسترد ہو گئی۔ آپ اب بھی ماہانہ پلان پر ہیں۔';

  @override
  String get yearlySwitchFailed => 'تبدیلی نہیں ہو سکی۔ آپ اب بھی ماہانہ پلان پر ہیں۔';

  @override
  String get yearlySwitchPreviewFailed => 'آپ کی قیمت لوڈ نہیں ہو سکی۔';

  @override
  String get yearlySwitchUnavailable => 'اس وقت آپ کے پلان کے لیے سالانہ بلنگ دستیاب نہیں ہے۔';

  @override
  String get yearlySwitchDoneTitle => 'اب آپ سالانہ پلان پر ہیں';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'آج $amount وصول کیے گئے۔ تجدید $date کو۔';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'پیغام کو $app میں بھیجیں۔ Omi کو ملتے ہی یہ اسکرین اپ ڈیٹ ہو جائے گی۔';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'نیا کوڈ حاصل کریں اور اسے $app سے بھیجیں۔';
  }

  @override
  String get episodeWritingNotes => 'نوٹس لکھے جا رہے ہیں…';

  @override
  String get homeStepTranscribing => 'ٹرانسکرائب ہو رہا ہے…';

  @override
  String get episodeWritingNotesDetail => 'پہلے ٹرانسکرپٹ مکمل کر رہے ہیں۔ آپ یہ صفحہ چھوڑ سکتے ہیں۔';

  @override
  String episodeCoversUpTo(Object time) {
    return '$time تک · ختم ہونے پر مکمل نوٹس';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return '$time تک ٹرانسکرائب ہوا';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration محفوظ';
  }

  @override
  String get liveAudioSavedDetail => 'اپ لوڈ کے ساتھ مقررین اور حتمی ٹرانسکرپٹ یہاں آئیں گے۔';

  @override
  String get searchNoiseFilter => 'مختصر کلپس';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگوئیں',
      one: '1 گفتگو',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count جگہیں',
      one: '1 جگہ',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'تمام $count دکھائیں';
  }

  @override
  String get reviewChangeSeeEvidence => 'ثبوت دیکھیں';

  @override
  String get reviewChangeViewTask => 'کام دیکھیں';

  @override
  String get dreamReportShadowBanner =>
      'پیش منظر موڈ: Dream دکھاتا ہے کہ وہ کیا تبدیل کرتا، لیکن ابھی آپ کے اکاؤنٹ میں کچھ نہیں بدلتا۔';

  @override
  String dreamReportStats(int records, int tokens) {
    return '$records آئٹمز پڑھے گئے · $tokens ٹوکنز';
  }

  @override
  String get dreamReportFeedback => 'Omi ٹیم کو رپورٹ کیا گیا';

  @override
  String dreamReportPasses(int count, int limit) {
    return 'آج $count/$limit رنز';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count تبدیلیاں منتظر ہیں',
      one: '1 تبدیلی منتظر ہے',
      zero: 'کوئی تبدیلی منتظر نہیں',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count پرانی تبدیلیاں چھوڑ دی گئیں',
      one: '1 پرانی تبدیلی چھوڑ دی گئی',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count رپورٹس رازداری کے لیے روک لی گئیں',
      one: '1 رپورٹ رازداری کے لیے روک لی گئی',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → فون';

  @override
  String get syncStepLabelUpload => 'اپ لوڈ';

  @override
  String get syncStepLabelTranscribe => 'ٹرانسکرپشن';

  @override
  String get syncDetailsForSupport => 'سپورٹ کے لیے';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'آپ بولتے وقت آپ کے فون پر تیار ہوتی ہیں۔ مکمل نوٹس حتمی نقل کے ساتھ آئیں گے۔';

  @override
  String get episodeOnThisPhone => 'اس فون پر';

  @override
  String get livePreviewNoEngineTitle => 'محفوظ طریقے سے ریکارڈ ہو رہا ہے';

  @override
  String get onTheWayDetailsForSupport => 'سپورٹ کے لیے تفصیلات';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count مختصر کلپس چھپائے گئے',
      one: '1 مختصر کلپ چھپایا گیا',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'دکھائیں';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count مختصر کلپس چھپائیں',
      one: '1 مختصر کلپ چھپائیں',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'پوری ریکارڈنگ پر لاگو کریں';

  @override
  String get speakerSelectionChanged => 'بولنے والا بدل گیا ہے۔ سطریں دوبارہ منتخب کریں۔';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'ریکارڈنگ بہت بڑی ہے۔ ایک گفتگو میں کم سطریں منتخب کریں۔',
        'partial': 'کچھ سطریں محفوظ ہوگئیں۔ باقی سطریں منتخب کرکے دوبارہ کوشش کریں۔',
        'other': 'کچھ سطریں محفوظ ہوگئیں۔ باقی سطریں منتخب کرکے دوبارہ کوشش کریں۔',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'صرف دستیاب گفتگو میں $count سطروں کا نام بدلا گیا۔',
      one: 'صرف دستیاب گفتگو میں 1 سطروں کا نام بدلا گیا۔',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'اس آواز کی دوسری سطریں (ریکارڈنگ کا دائرہ غیر مصدقہ)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'مکمل کیا جا رہا ہے…';

  @override
  String get buildAndShareApp => 'اپنی حسب ضرورت ایپلیکیشن بنائیں اور شیئر کریں';

  @override
  String get membersAndCounting => '8000+ اراکین اور بڑھ رہے ہیں۔';

  @override
  String get privacyIntro =>
      'Omi میں، ہم آپ کی رازداری کی حفاظت کے لیے پرتوشامل ہیں۔ یہ صفحہ آپ کو اپنے ڈیٹا کو کیسے محفوظ اور استعمال کیا جاتا ہے اس پر کنٹرول کرنے کی اجازت دیتا ہے۔';

  @override
  String get dataProtectionDesc =>
      'آپ کا ڈیٹا مضبوط انکوڈنگ کے ساتھ ڈیفالٹ طور پر محفوظ ہے۔ اپنی ترتیبات اور نیچے کی مستقبل کی رازداری کے اختیارات کا جائزہ لیں۔';

  @override
  String get transcriptionConfig => 'STT فراہم کنندہ ترتیب دیں';

  @override
  String get importDataConfig => 'دوسری جگہوں سے ڈیٹا درآمد کریں';

  @override
  String get understandingSubtitle => 'آپ کی بات چیتوں سے سمجھے گئے الفاظ۔';

  @override
  String get rememberingSubtitle => 'حقائق اور تفصیلات آپ کے لیے یاد رکھی گئیں۔';

  @override
  String get debugLogsDesc => 'مسائل کی تشخیص میں مدد کرتا ہے';

  @override
  String get deleteKnowledgeGraphMessage =>
      'یہ تمام اخذ شدہ علم کے گراف کا ڈیٹا (نوڈز اور تعلقات) حذف کر دے گا۔ آپ کی اصل یادیں محفوظ رہیں گی۔ گراف وقت کے ساتھ یا اگلی درخواست پر دوبارہ تیار ہو گا۔';

  @override
  String get deleteKnowledgeGraphDesc => 'تمام نوڈز اور تعلقات صاف کریں';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'جیسے جیسے ہماری ماڈل بہتر ہوتی ہے، ہم آپ کی ریکارڈنگز کے لیے بہتر تحریری شکل میں تبدیلی کی نتائج فراہم کر سکتے ہیں۔';

  @override
  String get bestInClassTranscription => 'صفر سیٹ اپ کے ساتھ بہترین درجے کی ٹرانسکرپشن';

  @override
  String get optimizedForConversation => 'بات چیت کے لیے بہتر بنایا گیا';

  @override
  String get highAccuracy => 'اعلیٰ درستگی';

  @override
  String get privacyFirst => 'رازداری پہلے';

  @override
  String get keepGoing => 'جاری رکھیں، آپ بہترین کام کر رہے ہیں';

  @override
  String get personalGrowthJourney => 'AI کے ساتھ آپ کا ذاتی نشوونما کا سفر جو آپ کے ہر لفظ کو سنتا ہے۔';

  @override
  String get memoryAllowUse => 'استعمال کی اجازت دیں';

  @override
  String get memoryDontUse => 'استعمال نہ کریں';

  @override
  String get alwaysInContext => 'ہمیشہ سیاق میں';

  @override
  String get firmwareBatteryAbove15 => 'بیٹری 15 فیصد سے اوپر';

  @override
  String get configureSttProvider => 'STT فراہم کنندہ کنفیگر کریں';

  @override
  String get clearAllNodesAndConnections => 'تمام نوڈز اور کنکشنز کو صاف کریں';

  @override
  String get welcomeToOmiDescription =>
      'Omi میں خوش آمدید! آپ کا AI ساتھی بات چیت، کاموں اور بہت کچھ میں آپ کی مدد کے لیے تیار ہے۔';

  @override
  String get conversationsProcessedAutomatically => 'بات چیتوں کو خود کار طور پر پروسیس کیا جاتا ہے';

  @override
  String get getInsightsInstantly => 'فوری طور پر بصیرت اور خلاصے حاصل کریں';

  @override
  String get dailyScoreDescription => 'ایک اسکور جو آپ کو بہتر طریقے سے\nعمل پر توجہ مرکوز کرنے میں مدد کرتا ہے۔';

  @override
  String get startConversation => 'ایک بات چیت شروع کریں اور جادو شروع ہونے دیں';

  @override
  String get wearableAiCompanion => 'قابل فراغ AI ساتھی';

  @override
  String get organizeAndControlMemories => 'اپنی یادوں کو منظم اور کنٹرول کریں';

  @override
  String get setAllMemoriesToPrivate => 'تمام یادوں کو نجی رویہ پر سیٹ کریں';

  @override
  String get setAllMemoriesToPublic => 'تمام یادوں کو عوامی رویہ پر سیٹ کریں';

  @override
  String get selectPreferredLanguageForBestExperience => 'بہترین Omi تجربے کے لیے اپنی پسندیدہ زبان منتخب کریں';

  @override
  String get enableFeaturesForBestExperience => 'اپنے ڈیوائس پر بہترین Omi تجربے کے لیے خصوصیات فعال کریں۔';

  @override
  String get deliveryTimeDescription => 'اپنا روزانہ کا خلاصہ کب حاصل کریں';

  @override
  String get configureSTTProvider => 'STT فراہم کنندہ کو ترتیب دیں';

  @override
  String get setConversationEndDescription => 'سیٹ کریں کہ بات چیت کب خود ختم ہو';

  @override
  String get clearNodesDescription => 'تمام نوڈس اور تعلقات صاف کریں';

  @override
  String get deleteKnowledgeGraphWarning =>
      'یہ تمام حاصل شدہ علم کے گراف کو حذف کرے گا۔ آپ کی اصل یادیں محفوظ رہیں گی۔';

  @override
  String get createAndShareYourApp => 'اپنی ایپ بنائیں اور شیئر کریں';

  @override
  String get e2eeDescription =>
      'اختتام سے اختتام تک مشفر کاری رازداری کا سونے کا معیار ہے۔ جب فعال ہو تو آپ کا ڈیٹا آپ کے ڈیوائس پر مشفر ہو جاتا ہے اس سے پہلے کہ یہ ہماری سرورز پر بھیجا جائے۔ اس کا مطلب یہ ہے کہ کوئی بھی، یہاں تک کہ Omi، آپ کے مواد تک رسائی حاصل نہیں کر سکتا۔';

  @override
  String get secureEncryptionDescription =>
      'آپ کا ڈیٹا ہماری سرورز پر آپ کے لیے منفرد کلید کے ساتھ مشفر ہے، Google Cloud پر میزبان ہے۔ اس کا مطلب یہ ہے کہ آپ کا خام مواد ڈیٹا بیس سے براہ راست کسی کے لیے بھی رسائی سے دور ہے، بشمول Omi اسٹاف یا Google۔';

  @override
  String get e2eeCardDescription =>
      'زیادہ سے زیادہ سیکیورٹی کے لیے فعال کریں جہاں صرف آپ اپنے ڈیٹا تک رسائی حاصل کر سکتے ہوں۔ مزید جاننے کے لیے ٹیپ کریں۔';

  @override
  String get yourOmiUnleashed => 'آپ کا Omi، بیکل ہو گیا۔ لامحدود کے لیے جائیں لامحدود امکانات کے لیے۔';

  @override
  String get privacyIntroText =>
      'Omi میں، ہم آپ کی رازداری کو بہت سنجیدگی سے لیتے ہیں۔ ہم ہماری جمع کردہ ڈیٹا اور اسے آپ کے لیے ہماری پروڈکٹ بہتر بنانے میں کیسے استعمال کرتے ہیں اس کے بارے میں شفاف رہنا چاہتے ہیں۔ یہاں وہ ہے جو آپ کو معلوم ہونے کی ضرورت ہے:';

  @override
  String get commitmentText =>
      'ہم ہماری جمع کردہ ڈیٹا کو صرف Omi کو آپ کے لیے بہتر پروڈکٹ بنانے کے لیے استعمال کرنے کے لیے پابند ہیں۔ آپ کی رازداری اور اعتماد ہمارے لیے سب سے اہم ہے۔';

  @override
  String get thankYouText =>
      'Omi کے قدری صارف ہونے کے لیے آپ کا شکریہ۔ اگر آپ کے کوئی سوالات یا خدشات ہیں تو براہ کرم ہم سے رابطہ کریں team@basedhardware.com۔';

  @override
  String get knowledgeGraphDeleteDescription =>
      'اس سے تمام اخذ شدہ علم کے گراف ڈیٹا (نوڈس اور کنکشنز) حذف ہوں گے۔ آپ کی اصل یادیں محفوظ رہیں گی۔ گراف وقت کے ساتھ یا اگلی درخواست پر دوبارہ بنایا جائے گا۔';

  @override
  String get howPeopleWorks =>
      'ایک بار جب کوئی شخص بنایا جاتا ہے تو آپ کسی گفتگو کے ٹرانسکرپٹ پر جا سکتے ہیں اور انہیں ان کے متعلقہ حصے تفویض کر سکتے ہیں، اس طریقے سے Omi ان کی بھی تشخیص کرنے کے قابل ہوگا!';

  @override
  String get buildAndShareYourCustomApp => 'اپنی کسٹم ایپ بنائیں اور شیئر کریں';

  @override
  String get onboardingChooseYourPreference => 'اپنی پسند منتخب کریں';

  @override
  String get onboardingGrantRequiredAccess => 'ضروری رسائی دیں';

  @override
  String get apiEnvironmentDescription => 'منتخب کریں کہ کس بیک اینڈ سے منسلک کریں';

  @override
  String get phoneCallsUpsellFeature4 => 'آپ کی کالیں نجی اور محفوظ رہتی ہیں';

  @override
  String get omisStorageDesc =>
      'جب آپ کا Omi آپ کے فون سے منسلک نہ ہو، تو یہ آڈیو کو اپنی بنی ہوئی میموری میں مقامی طور پر محفوظ کرتا ہے۔ آپ کبھی بھی ریکارڈنگ نہیں کھوتے۔';

  @override
  String get permissionsSetupDescription => 'کچھ اجازتیں فعال کریں تاکہ Omi اپنا جادو دکھا سکے۔';

  @override
  String get architectSubtitle => 'پاور یوزر AI — ہزاروں چیٹس + ایجنٹک آٹومیشن';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$total میں سے $current';
  }

  @override
  String get newestFirst => 'پہلے نئی ترین';

  @override
  String get backgroundModeNote => 'فی الحال صرف Omi آلات کے ساتھ کام کرتا ہے اور مسلسل بہتر بنایا جا رہا ہے۔';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'ریکارڈ نہیں ہوا ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'پچھلے دو دنوں کی آوازوں کا فوری جائزہ';

  @override
  String transcriptionsPendingCount(int count) {
    return 'زیرِ التوا ٹرانسکرپشن $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi آڈیو نہیں بھیج رہا — دوبارہ منسلک ہونے کے لیے ٹیپ کریں';

  @override
  String get capturePendantDisconnectedDetail =>
      'آپ کے پینڈنٹ کا اس فون سے رابطہ ٹوٹ گیا۔ پینڈنٹ آن اور قریب ہونے پر Omi خود دوبارہ جڑ جائے گا۔ اس سے پہلے ریکارڈ ہونے والی ہر چیز محفوظ ہے۔';

  @override
  String get capturePendantDisconnectedShort => 'Omi خود دوبارہ جڑ جائے گا';

  @override
  String pinPersonSubtitle(String name) {
    return '$name کو رکھیں، اور اپنی گفتگو میں ان کی توقع رکھیں';
  }

  @override
  String get pinPersonHonestLine => 'ملتی جلتی آوازوں کو ملانے سے پہلے Omi پوچھتا ہے۔';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'ہاں کہنے سے $name کا اعتماد بڑھتا ہے۔';
  }

  @override
  String get localCopiesSection => 'مقامی کاپیاں';

  @override
  String get forYou => 'آپ کے لیے';

  @override
  String get stopThese => 'یہ روکیں';

  @override
  String get addToTasks => 'ٹاسکس میں شامل کریں';

  @override
  String get showInTranscript => 'ٹرانسکرپٹ میں دکھائیں';

  @override
  String tentativeTaskDueDate(String date) {
    return 'ممکنہ آخری تاریخ $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'اندازاً آخری تاریخ $date';
  }

  @override
  String get openTask => 'ٹاسک کھولیں';

  @override
  String get completeTask => 'ٹاسک مکمل کریں';

  @override
  String get reopenTask => 'ٹاسک دوبارہ کھولیں';

  @override
  String get addingToTasks => 'ٹاسکس میں شامل کیا جا رہا ہے';

  @override
  String get taskAddedToTasks => 'کام بنایا گیا';

  @override
  String get completedStatus => 'مکمل';

  @override
  String get notCompletedStatus => 'زیرِ التوا';

  @override
  String get referralAffiliate => 'افیلیئیٹ پروگرام';

  @override
  String get referralCampaignTerms =>
      'دوستوں کو Omi آلات پر 10% رعایت ملتی ہے۔ پہلے 2 مختلف دوستوں کی خریداریوں سے 2 ماہ Pro، اگلے 3 مختلف دوستوں کی خریداریوں سے مزید 3 ماہ ملتے ہیں۔ زیادہ سے زیادہ 5 دوست اور کل 5 ماہ۔';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months ماہ Pro · $count/$target خریداریاں';
  }

  @override
  String get referralClaim => 'انعام لیں';

  @override
  String referralClaimed(int months) {
    return '$months ماہ Pro لیے گئے';
  }

  @override
  String get referralRewardPending => 'آپ کی ادا شدہ رکنیت ختم ہونے تک انعام محفوظ ہے۔';

  @override
  String get referralCampaignTitle => 'Omi کی سفارش کریں۔ مفت Pro پائیں۔';

  @override
  String get referralCampaignSubtitle => 'ان کے لیے Omi پر 10% رعایت۔ آپ کے لیے 5 ماہ تک Pro۔';

  @override
  String get referralShareInvite => 'دعوت شیئر کریں';

  @override
  String get referralYourRewards => 'آپ کے انعامات';

  @override
  String get referralRewardFirstTitle => '2 ماہ کا Pro';

  @override
  String get referralRewardFirstDetail => 'جب 2 دوست Omi خریدیں';

  @override
  String get referralRewardSecondTitle => 'مزید 3 ماہ';

  @override
  String get referralRewardSecondDetail => 'جب مزید 3 دوست خریدیں';

  @override
  String get referralClaimShort => 'حاصل کریں';

  @override
  String get paymentDeclinedTitle => 'آپ کا کارڈ مسترد ہو گیا';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'کارڈ اپ ڈیٹ کریں، یا $plan ماہانہ $price میں واپس حاصل کریں';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'آپ کی $yearly کی سالانہ ادائیگی مکمل نہیں ہو سکی۔ $date کو یا اس کے بعد ہم آپ کو $monthly ماہانہ والے ماہانہ پلان پر منتقل کر دیں گے۔ سالانہ پلان پر رہنے کے لیے اپنا کارڈ اپ ڈیٹ کریں، یا $settings میں منسوخ کریں۔';
  }

  @override
  String get monthlyMoveTitle => 'اب آپ ماہانہ پلان پر ہیں';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date کو $price چارج کیے گئے اور یہ ہر ماہ تجدید ہوتا ہے۔ $settings میں منسوخ کریں۔ رقم کی واپسی کے لیے $email پر لکھیں۔';
  }

  @override
  String get trialChargeDeclinedMessage => 'آپ کا Omi پلان شروع نہیں ہوا۔ اسے آن کرنے کے لیے اپنا کارڈ اپ ڈیٹ کریں۔';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return '$plan جاری رکھنے کے لیے کارڈ اپ ڈیٹ کریں';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return '$plan واپس حاصل کرنے کے لیے کارڈ اپ ڈیٹ کریں';
  }

  @override
  String get hasLinkedTasksLabel => 'منسلک کام موجود ہیں';

  @override
  String get hasTasksFilter => 'کام والے';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'اپ ڈیٹ انسٹال نہیں ہوئی۔ آپ کا پینڈنٹ موجودہ فرم ویئر ($version) پر کام کر رہا ہے۔ اپ ڈیٹ دوبارہ آزمانے کے بجائے براہ کرم سپورٹ سے رابطہ کریں۔';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'ماہانہ پر منتقل کریں';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan، ماہانہ $price';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return '$yearly کی غیر ادا شدہ سالانہ فیس کی جگہ۔ ہر ماہ تجدید ہوتی ہے۔ کسی بھی وقت منسوخ کریں۔';
  }

  @override
  String get monthlySwitchDeclined => 'ادائیگی مسترد ہو گئی۔ آپ کا پلان تبدیل نہیں ہوا۔';

  @override
  String get monthlySwitchUnavailable => 'اس وقت تبدیلی دستیاب نہیں۔ اس کے بجائے کارڈ اپ ڈیٹ کریں۔';

  @override
  String get monthlySwitchDoneTitle => 'اب آپ ماہانہ پلان پر ہیں';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'آج $price ادا ہو گئے۔ ہر ماہ تجدید ہوتی ہے۔';
  }

  @override
  String get processingDeleteScopeChanged => 'پروسیسنگ کی فہرست بدل گئی ہے۔ فہرست دیکھیں اور دوبارہ کوشش کریں۔';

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
      other: '$limitString مفت منٹ',
      one: '$limitString مفت منٹ',
    );
    return '$usedString/$_temp0 استعمال ہو چکے';
  }

  @override
  String freeMinutesResets(String date) {
    return '$date کو ری سیٹ';
  }

  @override
  String get freeCapBody => 'آپ کی مفت کلاؤڈ ٹرانسکرپشن عارضی طور پر رک گئی ہے۔';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'لامحدود کلاؤڈ ٹرانسکرپشن';

  @override
  String get freeCapProAccuracy => 'بہترین درستگی';

  @override
  String get freeCapProWaiting => 'آپ کی منتظر ریکارڈنگز ٹرانسکرائب کرتا ہے';

  @override
  String get planChoiceRowTitle => 'منتخب کریں کہ ٹرانسکرپشن کیسے جاری رکھیں';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro یا اس فون پر';

  @override
  String get freeCapPhoneSubtitle => 'مفت۔ واپس تبدیل کرنے تک آن رہتا ہے۔';

  @override
  String get transcribingOnThisPhone => 'اس فون پر ٹرانسکرائب ہو رہا ہے';

  @override
  String get getPro => 'Pro حاصل کریں';

  @override
  String get unlock => 'ان لاک کریں';

  @override
  String get transcribeWith => 'اس کے ساتھ ٹرانسکرائب کریں';

  @override
  String get omiCloud => 'Omi کلاؤڈ';

  @override
  String get thisPhone => 'یہ فون';

  @override
  String get onDeviceReady => 'تیار';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return '$left/$limit منٹ باقی · $date کو ری سیٹ';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes کلاؤڈ منٹ دستیاب ہیں';
  }

  @override
  String get switchBack => 'واپس جائیں';

  @override
  String get setUpThisPhone => 'یہ فون سیٹ اپ کریں';

  @override
  String get speechRecognition => 'اسپیچ ریکگنیشن';

  @override
  String get audioStaysOnPhone => 'آڈیو آپ کے فون پر ہی رہتا ہے';

  @override
  String onDeviceModelDownloadSize(int size) {
    return '$size MB ڈاؤن لوڈ';
  }

  @override
  String get downloadNow => 'ابھی ڈاؤن لوڈ کریں';

  @override
  String get onWifiLater => 'بعد میں Wi-Fi پر';

  @override
  String get conversationWritingSummary => 'آپ کا خلاصہ لکھا جا رہا ہے…';

  @override
  String get onTheWayServerWork => 'سرور کی بتائی ہوئی کارروائی';

  @override
  String get finishNothingToProcess => 'ابھی پروسیس کرنے کے لیے کچھ نہیں ہے۔';

  @override
  String get finishStillProcessing => 'ابھی پروسیس ہو رہا ہے۔ یہ ہوم پر نظر آئے گا۔';

  @override
  String get finishBackToHome => 'ہوم پر واپس جائیں';

  @override
  String get conversationSummaryWhenItEnds => 'یہ گفتگو ختم ہونے پر خلاصہ';

  @override
  String get deviceUploadsWaitingOnServer => 'اپ لوڈز سرور پر انتظار میں ہیں';

  @override
  String get syncSectionUploaded => 'اپ لوڈ ہو گئیں';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'آپ کا آڈیو آپ کی ڈیوائس یا فون پر محفوظ ہے';

  @override
  String conversationSummaryThrough(String time) {
    return '$time تک کا خلاصہ';
  }

  @override
  String get conversationRecentTranscript => 'حالیہ ٹرانسکرپٹ';

  @override
  String get finishAlreadySaved => 'پہلے ہی محفوظ ہو چکی ہے۔ یہ ہوم پر موجود ہے۔';

  @override
  String get finishAudioNotReceived => 'آڈیو ابھی آ رہی ہے۔';

  @override
  String get finishFailedOffline => 'درخواست مکمل نہیں ہو سکی۔ آپ کی آڈیو محفوظ ہے۔';

  @override
  String get finishFailed => 'درخواست مکمل نہیں ہو سکی۔ آپ کی آڈیو محفوظ ہے۔';

  @override
  String get micBlockedCannotRecord => 'ریکارڈ کرنے کے لیے مائیکروفون کی اجازت دیں۔';

  @override
  String get couldNotStartRecording => 'ریکارڈنگ شروع نہیں ہو سکی۔';

  @override
  String get restorePurchasesFailed => 'آپ کے پلان کی تصدیق نہیں ہو سکی۔';

  @override
  String get firmwareCheckFailed => 'اپ ڈیٹ کی جانچ نہیں ہو سکی۔';

  @override
  String get conversationStillPublic => 'یہ ابھی بھی لنک کے ذریعے شیئر ہے۔';

  @override
  String get goalSaveFailed => 'آپ کا ہدف محفوظ نہیں ہو سکا۔';

  @override
  String get goalDeleteFailed => 'حذف نہیں ہو سکا۔ ہدف بحال کر دیا گیا ہے۔';

  @override
  String get goalsLoadFailed => 'آپ کے اہداف لوڈ نہیں ہو سکے۔';

  @override
  String get missingTargetEndedRecording => 'وہ ریکارڈنگ ختم ہو چکی ہے۔';

  @override
  String get missingTargetMemory => 'وہ یاد اب موجود نہیں ہے۔';

  @override
  String get missingTargetTask => 'وہ کام اب موجود نہیں ہے۔';

  @override
  String get missingTargetConversation => 'یہ بات چیت کھولی نہیں جا سکی۔';

  @override
  String get couldNotRefreshConversations => 'ریفریش نہیں ہو سکا۔';

  @override
  String get connectDeviceForOfflineSync => 'سنک کے لیے اپنا Omi جوڑیں۔';

  @override
  String get useDifferentAccountMessage => 'آپ سائن آؤٹ ہو جائیں گے اور اس فون کی Omi ترتیبات ری سیٹ ہو جائیں گی۔';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'چشمے نہیں ملے۔ کیا یہ آن ہیں؟';

  @override
  String get couldNotMoveTask => 'کام کو منتقل نہیں کیا جا سکا۔';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'حذف ہو گئے۔ $count مقفل کام محفوظ رکھے گئے۔',
      one: 'حذف ہو گئے۔ 1 مقفل کام محفوظ رکھا گیا۔',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'یہ تبدیلی محفوظ نہیں ہو سکی۔';

  @override
  String get couldNotLoadNotificationSettings => 'آپ کی ترتیبات لوڈ نہیں ہو سکیں۔';

  @override
  String get waitForOmiToFinish => 'Omi کے مکمل ہونے کا انتظار کریں۔';

  @override
  String get voiceNoteTooShort => 'بہت مختصر ہے۔ ریکارڈ کرنے کے لیے دبائے رکھیں۔';

  @override
  String get submitAppMissingFields => 'جمع کرانے کے لیے نام، تفصیل، تصویر، زمرہ اور صلاحیت شامل کریں۔';

  @override
  String get appSetupNotFinished => 'سیٹ اپ ابھی مکمل نہیں ہوا۔';

  @override
  String get finishNothingKeptTitle => 'محفوظ رکھنے کے لیے کچھ نہیں';

  @override
  String get submitAppFinishDetails => 'جمع کرانے کے لیے اوپر صلاحیت اور قیمت کی تفصیلات مکمل کریں۔';

  @override
  String get finishNothingNew => 'ابھی کچھ نیا نہیں۔';

  @override
  String get takingLongerThanUsual => 'عام وقت سے زیادہ لگ رہا ہے۔ یہ ہوم پر آ جائے گا۔';

  @override
  String get couldNotCheckOnIt => 'اس کی جانچ نہیں ہو سکی۔ دوبارہ کوشش کریں۔';

  @override
  String get upgradeToOpenThisOne => 'اسے کھولنے کے لیے اپ گریڈ کریں۔';

  @override
  String get missingTargetConversationGone => 'یہ بات چیت حذف ہو چکی ہے۔';

  @override
  String get cantConnectRightNow => 'ابھی رابطہ نہیں ہو سکتا۔';

  @override
  String get loadOlderFailed => 'پرانے آئٹم لوڈ نہیں ہو سکے۔ دوبارہ کوشش کے لیے ٹیپ کریں۔';

  @override
  String listeningWithDuration(String duration) {
    return 'سن رہا ہے · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'تبدیلی کے لیے اس کے ختم ہونے تک انتظار کریں۔';

  @override
  String get finishedSummaryReady => 'خلاصہ تیار ہے';

  @override
  String get writingSummaryStatus => 'خلاصہ لکھا جا رہا ہے…';

  @override
  String get stillWorkingOnIt => 'ابھی کام جاری ہے۔';

  @override
  String get deviceReadyToUse => 'استعمال کے لیے تیار';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'آپ کے آلے کا فرم ویئر اس اپ ڈیٹ کے لیے بہت پرانا ہے۔ آلے کو اپ ڈیٹ کرنے میں مدد کے لیے سپورٹ سے رابطہ کریں۔';

  @override
  String get firmwareUpdateAppRequired =>
      'اس فرم ویئر اپ ڈیٹ کے لیے Omi ایپ کا نیا ورژن درکار ہے۔ اپنے ایپ اسٹور سے ایپ کو اپ ڈیٹ کریں، پھر دوبارہ چیک کریں۔';

  @override
  String get quietPayerTitle => '5 دن سے کوئی ریکارڈنگ نہیں';

  @override
  String get quietPayerMessage => 'اپنا Omi چیک کریں۔';

  @override
  String get quietPayerCheck => 'چیک کریں';

  @override
  String get playManageSubscription => 'سبسکرپشن کا انتظام کریں';

  @override
  String get playBilledByGoogle => 'Google Play کے ذریعے بل کیا جاتا ہے';

  @override
  String get playPurchasePending =>
      'آپ کی ادائیگی زیر التواء ہے۔ Google Play کی تصدیق ہوتے ہی Omi Pro شروع ہو جائے گا۔';

  @override
  String get playRestoreOtherSignIn =>
      'آپ کا Omi Pro دوسرے اکاؤنٹ پر ہے۔ خریداری والے اکاؤنٹ سے سائن ان کریں یا سپورٹ سے رابطہ کریں۔';

  @override
  String get playRestoreUnavailable => 'آپ کی خریداری کی تصدیق نہیں ہو سکی۔ دوبارہ کوشش کریں یا سپورٹ سے رابطہ کریں۔';

  @override
  String get playRestoreSwitch => 'اکاؤنٹ تبدیل کریں';

  @override
  String get playRestoreSupport => 'سپورٹ سے رابطہ کریں';

  @override
  String get playPurchaseOtherAccount => 'یہ Google Play خریداری کسی دوسرے Omi اکاؤنٹ کی ہے۔';

  @override
  String get playPurchaseNotConfirmed => 'ہم ابھی آپ کی خریداری کی تصدیق نہیں کر سکے۔ ہم خود بخود دوبارہ کوشش کریں گے۔';

  @override
  String get playRenewalTerms =>
      'منسوخ کرنے تک دکھائی گئی قیمت پر خودکار طور پر تجدید ہوتی ہے۔ Google Play میں کسی بھی وقت انتظام یا منسوخ کریں۔';

  @override
  String get playPaidAppUnavailable => 'Android پر دستیاب نہیں';

  @override
  String get pageNotAvailableInApp => 'یہ صفحہ ایپ میں دستیاب نہیں ہے۔';

  @override
  String get shopOrderPlacedCheckEmail => 'آرڈر دے دیا گیا۔ تصدیق کے لیے اپنی ای میل دیکھیں۔';

  @override
  String get prepaidCodeOnlyEntry => 'پری پیڈ کوڈ استعمال کریں';

  @override
  String get prepaidCodeOnlyDiscountError => 'یہاں صرف مکمل طور پر پیشگی ادا شدہ کوڈ استعمال کیے جا سکتے ہیں۔';

  @override
  String get prepaidCodeEntry => 'کوڈ ہے؟';

  @override
  String get prepaidCodeTitle => 'کوڈ ریڈیم کریں';

  @override
  String get prepaidCodeFieldHint => 'اپنا کوڈ درج کریں';

  @override
  String get prepaidCodeRedeem => 'ریڈیم کریں';

  @override
  String get prepaidCodeRedeemed => 'کوڈ ریڈیم ہو گیا';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'یہ کوڈ درست نہیں ہے۔ اسے چیک کریں اور دوبارہ کوشش کریں۔',
        'used': 'یہ کوڈ پہلے ہی استعمال ہو چکا ہے۔',
        'expired': 'اس کوڈ کی میعاد ختم ہو گئی ہے۔',
        'hasPlan': 'آپ کے پاس پہلے سے پلان ہے۔ آپ کا کوڈ استعمال نہیں ہوا۔ پلان ختم ہونے کے بعد اسے ریڈیم کریں۔',
        'notPrepaid': 'یہ کوڈ یہاں ریڈیم نہیں ہو سکتا۔ پلان منتخب کرتے وقت اسے استعمال کریں۔',
        'notEligible': 'یہ کوڈ اس اکاؤنٹ پر استعمال نہیں ہو سکتا۔',
        'rateLimited': 'بہت زیادہ کوششیں۔ بعد میں دوبارہ کوشش کریں۔',
        'other': 'کچھ غلط ہو گیا۔ براہ کرم دوبارہ کوشش کریں۔',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'omi.me کے ذریعے بل کیا جاتا ہے۔ کسی بھی وقت یہاں سے منسوخ کریں۔';

  @override
  String get playStripeBilledOnWebShort => 'omi.me کے ذریعے بل کیا جاتا ہے۔';

  @override
  String playStripePlanPaused(String plan) {
    return 'آپ کا $plan پلان روک دیا گیا ہے۔';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'آپ کا ڈیوائس پہلے ہی سپورٹ شدہ تازہ ترین فرم ویئر ورژن پر ہے';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'پہلے اپنی ریکارڈنگز سنک کریں';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'کچھ ریکارڈنگز ابھی آپ کے ڈیوائس پر ہیں۔ انہیں فون پر سنک ہونے دیں، پھر اپڈیٹ شروع کریں۔';

  @override
  String get deleteFromServerTitle => 'ہر جگہ سے حذف کریں؟';

  @override
  String get deleteFromServerMessage =>
      'یہ ریکارڈنگ اپ لوڈ ہو چکی ہے لیکن ابھی تک ٹرانسکرائب نہیں ہوئی۔ اسے حذف کرنے سے Omi کے سرورز پر موجود کاپی بھی ہمیشہ کے لیے مٹ جائے گی، اس لیے یہ کبھی ٹرانسکرائب نہیں ہوگی۔ اسے واپس نہیں کیا جا سکتا۔';

  @override
  String get deletedRecordingAlreadyTranscribed =>
      'پہلے ہی ٹرانسکرائب ہو چکی ہے۔ اسے ہٹانے کے لیے اس کی گفتگو حذف کریں۔';

  @override
  String get deletedRecordingWillBeProcessed =>
      'اس ریکارڈنگ پر کارروائی جاری رہے گی۔ گفتگو ظاہر ہونے پر آپ اسے حذف کر سکتے ہیں۔';

  @override
  String get deleteRecordingKeepsConversation =>
      'یہاں حذف کرنے سے فون پر موجود کاپی ہٹ جاتی ہے۔ جن ریکارڈنگز کو پہلے ہی متن میں تبدیل کیا جا چکا ہے ان کی گفتگو برقرار رہے گی۔';

  @override
  String get batteryRestartToRefresh => 'ریفریش کرنے کے لیے Omi کو دوبارہ شروع کریں';

  @override
  String get transcriptHoldLineHint => 'بولنے والے کا نام رکھنے کے لیے کسی سطر کو دبا کر رکھیں۔';

  @override
  String get experimentalDesign => 'تجرباتی ڈیزائن';

  @override
  String get experimentalDesignDescription => 'ریلیز سے پہلے نیا ڈیزائن آزمائیں۔';

  @override
  String get endConversationShort => 'ختم';

  @override
  String get storageUploadedTitle => 'پہلے ہی اپ لوڈ ہو چکا ہے';

  @override
  String get storageUploadedSubtitle => 'ٹرانسکرپٹ ہو چکا ہے۔ فون سے کاپی ہٹانے پر کچھ بھی ضائع نہیں ہوگا۔';

  @override
  String get storageFreeUpSpace => 'جگہ خالی کریں';

  @override
  String get storageNotUploadedTitle => 'ابھی اپ لوڈ نہیں ہوا';

  @override
  String get storageNotUploadedWarning => 'حذف کرنے سے یہ آڈیو ہمیشہ کے لیے ختم ہو جائے گا۔';

  @override
  String get storageDeleteEverything => 'سب کچھ حذف کریں';

  @override
  String storageFreeUpTitle(String duration) {
    return '$duration کی جگہ خالی کریں؟';
  }

  @override
  String get storageFreeUpMessage =>
      'جو آڈیو پہلے ہی ٹرانسکرپٹ ہو چکا ہے اس کی اس فون والی کاپی حذف ہو جائے گی۔ آپ کی بات چیتیں باقی رہیں گی۔';

  @override
  String get storageDeletePendingMessage =>
      'یہ آڈیو اپ لوڈ نہیں ہوا، اس لیے اسے واپس حاصل نہیں کیا جا سکتا۔ حذف ہونے کے دوران سنکنگ رک جائے گی۔';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'تمام $duration آڈیو حذف کریں؟';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'اس میں $duration شامل ہے جو اپ لوڈ نہیں ہوا اور واپس حاصل نہیں ہو سکتا۔ حذف ہونے کے دوران سنکنگ رک جائے گی۔';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'اس فون پر محفوظ ہر ریکارڈنگ حذف ہو جائے گی۔ آپ کی بات چیتیں باقی رہیں گی۔';

  @override
  String get storageClearStopping => 'سنکنگ روکی جا رہی ہے…';

  @override
  String storageClearDeleting(String progress) {
    return 'حذف کیا جا رہا ہے… $progress';
  }

  @override
  String get storageClearVerifying => 'چیک کیا جا رہا ہے کہ کیا باقی ہے…';

  @override
  String storageClearDone(String duration) {
    return '$duration حذف ہو گیا';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return '$deleted حذف ہو گیا۔ $remaining حذف نہیں ہو سکا۔';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration ابھی بھی آپ کے Omi پر ہے۔ اسے کنیکٹ کریں اور دوبارہ کوشش کریں۔';
  }

  @override
  String get storageClearFailed => 'حذف نہیں ہو سکا۔ دوبارہ کوشش کریں۔';

  @override
  String get syncDetailsBeingChecked => 'محفوظ شدہ گفتگوؤں کی بیک اپ کاپیاں';

  @override
  String get consentPromisesTitle => 'آپ کی گفتگو آپ ہی کی رہتی ہے';

  @override
  String get consentPromiseEncrypted => 'منتقلی اور محفوظ ہونے کے دوران خفیہ کردہ۔';

  @override
  String get consentPromiseOpenSource => 'Omi اوپن سورس ہے، اس لیے کوئی بھی دیکھ سکتا ہے کہ یہ کیا کرتا ہے۔';

  @override
  String get consentPromiseDeleteAnytime => 'کسی بھی گفتگو یا اپنا تمام ڈیٹا کسی بھی وقت حذف کریں۔';

  @override
  String get consentPromiseNoTraining => 'ہمارے AI پارٹنرز آپ کی گفتگو سے اپنے ماڈلز کو تربیت نہیں دیتے۔';

  @override
  String get permissionPrimingBlocked => 'یہ سیٹنگز میں بند ہے۔ اسے استعمال کرنے کے لیے وہاں آن کریں۔';

  @override
  String get permissionPrimingNotificationsTitle => 'تیار ہوتے ہی فالو اپس حاصل کریں';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi گفتگو کے خلاصے، کاموں کی یاددہانیاں اور آپ کی ایپس کے جوابات بھیجتا ہے۔ آپ اسے کسی بھی وقت سیٹنگز میں تبدیل کر سکتے ہیں۔';

  @override
  String get permissionPrimingNotificationsCta => 'اطلاعات کی اجازت دیں';

  @override
  String get permissionPrimingNotificationsSample => 'Sam کے ساتھ آپ کی چیٹ: بھیجنے کے لیے 3 فالو اپس';

  @override
  String get permissionPrimingLocationTitle => 'یاد رکھیں کہ باتیں کہاں ہوئیں';

  @override
  String get permissionPrimingLocationBody =>
      'Omi آپ کی لوکیشن کا استعمال یہ نوٹ کرنے کے لیے کرتا ہے کہ بات چیتیں کہاں ہوئیں، اور AI اور ویب سرچ کے ذریعے چیٹ میں مقامی جوابات (جیسے موسم اور قریبی جگہیں) فراہم کرتا ہے۔ آپ اسے کسی بھی وقت ترتیبات میں تبدیل کر سکتے ہیں۔';

  @override
  String get permissionPrimingLocationCta => 'لوکیشن کی اجازت دیں';

  @override
  String get permissionPrimingLocationSample => 'Sam کے ساتھ کافی · شہر کا مرکز';

  @override
  String get permissionPrimingBackgroundTitle => 'Omi کو پس منظر میں کام کرنے دیں';

  @override
  String get pairingHavingTrouble => 'پریشانی ہو رہی ہے؟';

  @override
  String get pairingHoldCloseTitle => 'Omi کو اپنے فون کے قریب رکھیں';

  @override
  String get pairingLookingForOmi => 'آپ کا Omi تلاش کیا جا رہا ہے…';

  @override
  String get pairingConnecting => 'کنیکٹ ہو رہا ہے…';

  @override
  String get pairingConnected => 'کنیکٹ ہو گیا';

  @override
  String get pairingClosedCheckLight => 'روشنی نہیں؟ آن کرنے کے لیے بٹن ایک بار دبائیں۔';

  @override
  String get pairingClosedCheckCharge => 'اب بھی روشنی نہیں؟ اسے چند منٹ چارج کریں۔';

  @override
  String get pairingClosedCheckNear => 'اپنے آلے کو فون کے پاس رکھیں، پھر دوبارہ کوشش کریں۔';

  @override
  String get pairingPickerClosed => 'کوئی ڈیوائس منتخب نہیں ہوئی۔';

  @override
  String get pairingReadyTitle => 'آپ کا Omi تیار ہے';

  @override
  String get firstMemoryListeningDevice => 'آپ کے Omi کے ذریعے سن رہا ہے';

  @override
  String get firstMemoryListeningPhone => 'آپ کے فون کے ذریعے سن رہا ہے';

  @override
  String get firstMemoryMicrophoneNeeded => 'آپ کو سننے کے لیے Omi کو مائیکروفون درکار ہے۔';

  @override
  String get firstMemoryAllowMicrophone => 'مائیکروفون کی اجازت دیں';

  @override
  String get firstMemoryCouldNotStart => 'Omi سننا شروع نہیں کر سکا۔ آپ ابھی اسے چھوڑ سکتے ہیں۔';

  @override
  String get firstMemoryFreeTalkTitle => 'Omi کو اپنے ہفتے کے بارے میں بتائیں';

  @override
  String get firstMemoryFreeTalkDevice => 'بس بات کریں۔ آپ کا Omi پہلے ہی سن رہا ہے، کسی بٹن کی ضرورت نہیں۔';

  @override
  String get firstMemoryFreeTalkPhone => 'بس بات کریں۔ فی الحال Omi آپ کے فون کے ذریعے سن رہا ہے۔';

  @override
  String get firstMemoryFreeTalkHints =>
      'مثال کے طور پر: آپ کس کام پر ہیں، تفریح کے لیے کیا کرتے ہیں، یا اس ہفتے کس سے ملیں گے۔';

  @override
  String get firstMemoryTranscriptPlaceholder => 'آپ کی باتیں بولتے وقت یہاں نظر آئیں گی۔';

  @override
  String get pairingAddDevice => 'ڈیوائس شامل کریں';

  @override
  String get pairingAddDeviceHint => 'اپنی ڈیوائس آن کریں اور اسے فون کے قریب رکھیں، پھر ڈیوائس شامل کریں پر ٹیپ کریں۔';

  @override
  String get pairingLookingForDevice => 'آپ کی ڈیوائس تلاش کی جا رہی ہے…';

  @override
  String get pairingConnectFailed =>
      'کنیکٹ نہیں ہو سکا۔ دیکھیں کہ اس کی روشنی سرخ ہے اور یہ فون کے پاس ہے، یا کوئی دوسرا آلہ منتخب کریں۔';

  @override
  String get pairingPickerUnavailable => 'کنیکٹ شروع نہیں کر سکے۔ کچھ دیر بعد دوبارہ کوشش کریں۔';

  @override
  String get pairingSetupFailed => 'سیٹ اپ مکمل نہیں ہوا۔ اپنی ڈیوائس کو فون کے قریب رکھیں اور دوبارہ کوشش کریں۔';

  @override
  String get deviceOnboardingSkipStep => 'یہ مرحلہ چھوڑ دیں';

  @override
  String get voiceProfileNotesOnTheWay => 'آپ کے نوٹس ہوم پر جا رہے ہیں';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi ابھی ایک گفتگو ریکارڈ کر رہا ہے۔ ہوم کے سب سے اوپر اسے کھولیں اور “بات چیت ختم کریں” پر ٹیپ کریں، پھر Omi کو اپنی آواز سکھانے کے لیے واپس آئیں۔';

  @override
  String playbackSkipBack(String seconds) {
    return '$seconds سیکنڈ پیچھے';
  }

  @override
  String playbackSkipForward(String seconds) {
    return '$seconds سیکنڈ آگے';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'بات کرنے کا وقت $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return '$time پر کلپ چلائیں';
  }

  @override
  String get speakerClipStop => 'کلپ روکیں';

  @override
  String playbackSpeedChange(String speed) {
    return 'رفتار کو $speed پر تبدیل کریں';
  }

  @override
  String get deviceCatchUpFromOmi => 'آپ کے Omi سے';

  @override
  String get deviceNotUploading => 'اپ لوڈ نہیں ہو رہا';

  @override
  String get deviceSafeOnPhone => 'اس فون پر محفوظ';

  @override
  String deviceUploadingQueue(String duration) {
    return '$duration اپ لوڈ ہو رہا ہے';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'آڈیو آپ کے Omi سے اس فون پر منتقل ہو رہا ہے۔ آڈیو پہنچتے ہی گفتگوئیں ظاہر ہوتی جائیں گی۔';

  @override
  String get uploadsNotGoingThrough => 'اپ لوڈ نہیں ہو رہے';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ریکارڈنگز اس فون پر محفوظ ہیں۔ Omi خودکار طور پر دوبارہ کوشش کرے گا۔',
      one: '1 ریکارڈنگ اس فون پر محفوظ ہے۔ Omi خودکار طور پر دوبارہ کوشش کرے گا۔',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'اپ لوڈ نہیں ہو سکا';

  @override
  String get localAudioKeepRecent => 'گزشتہ 7 دن';

  @override
  String get localAudioKeepAlways => 'ہمیشہ';

  @override
  String get localAudioKeepRecentSubtitle => 'حالیہ گفتگوئیں فوراً چلتی ہیں۔ 2 GB تک۔';

  @override
  String get localAudioKeepAlwaysSubtitle => 'ہر ریکارڈنگ اس فون پر رہتی ہے۔';

  @override
  String get syncCardNoNewRecordings => 'سنک کرنے کے لیے کوئی نئی ریکارڈنگ نہیں';

  @override
  String get deviceAlsoCatchingUp => 'آپ کے Omi سے بھی منتقل ہو رہا ہے';

  @override
  String localAudioKeepDays(int days) {
    return '$days دن';
  }

  @override
  String get localAudioKeepUntilDeleted => 'جب تک آپ حذف نہ کریں';

  @override
  String get localAudioKeepCurrentSubtitle => 'آپ کی موجودہ سیٹنگ۔ اسے تبدیل کرنے کے لیے نیچے ایک انتخاب کریں۔';

  @override
  String get localAudioKeepRecentConfirmTitle => 'صرف گزشتہ 7 دن رکھیں؟';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      '7 دن سے پرانا آڈیو اس فون سے ہٹا دیا جائے گا۔ آپ کی گفتگوئیں برقرار رہیں گی، اور Omi کے کلاؤڈ میں محفوظ آڈیو بھی وہیں رہے گا۔';

  @override
  String get localAudioKeepRecentConfirmAction => 'پرانا آڈیو ہٹائیں';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ریکارڈنگز انتظار میں ہیں',
      one: '1 ریکارڈنگ انتظار میں ہے',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'محفوظ رکھی گئی · پڑھنے کے لیے ان لاک کریں';

  @override
  String get homeLockedSubtitleNoPlans => 'محفوظ ہیں · پروسیسنگ رکی ہوئی ہے';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count پرانے نوٹس',
      one: '1 پرانا نوٹ',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => '30 دن سے زیادہ پرانا · حذف نہیں ہوا';

  @override
  String get olderNotesTitle => '30 دن سے زیادہ پرانے';

  @override
  String get olderNotesPlan => 'مفت پلان پچھلے 30 دنوں کے نوٹس دکھاتا ہے۔ Pro پرانے نوٹس دوبارہ دکھاتا ہے۔';

  @override
  String get freeHistoryNoticeTitle => 'پرانے نوٹس کے لیے Pro درکار ہوگا';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return '$date سے مفت پلان پچھلے $days دنوں کے نوٹس دکھائے گا۔ پرانے نوٹس چھپائے جاتے ہیں، حذف نہیں کیے جاتے۔ Pro ان سب کو دوبارہ دکھاتا ہے۔ آپ کسی بھی وقت ترتیبات میں $page کے تحت سب کچھ ایکسپورٹ کر سکتے ہیں۔';
  }

  @override
  String olderNotesSafe(String page) {
    return 'کچھ بھی حذف نہیں ہوا۔ آپ ترتیبات میں $page کے تحت سب کچھ ایکسپورٹ کر سکتے ہیں۔';
  }

  @override
  String get homeTakingLonger => 'عام طور سے زیادہ وقت لگ رہا ہے';

  @override
  String get homeFinishingOpensWhenReady => 'تیار ہوتے ہی کھل جائے گی';

  @override
  String get activityOnThisPhone => 'اس فون پر';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'یہ معلوم نہیں ہو سکا کہ اس فون پر $count ریکارڈنگز کس اکاؤنٹ سے کی گئیں۔ یہ اسی فون پر رہیں گی۔',
      many: 'یہ معلوم نہیں ہو سکا کہ اس فون پر $count ریکارڈنگز کس اکاؤنٹ سے کی گئیں۔ یہ اسی فون پر رہیں گی۔',
      few: 'یہ معلوم نہیں ہو سکا کہ اس فون پر $count ریکارڈنگز کس اکاؤنٹ سے کی گئیں۔ یہ اسی فون پر رہیں گی۔',
      one: 'یہ معلوم نہیں ہو سکا کہ اس فون پر $count ریکارڈنگ کس اکاؤنٹ سے کی گئی۔ یہ اسی فون پر رہے گی۔',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ریکارڈنگز، صرف اس فون پر محفوظ ہیں',
      one: '1 ریکارڈنگ، صرف اس فون پر محفوظ ہے',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'سب ٹرانسکرائب کریں';

  @override
  String homeRowCouldNotFinish(String title) {
    return '“$title” مکمل نہیں ہو سکی';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'ایک بات چیت مکمل نہیں ہو سکی';

  @override
  String get homeRecordingCouldNotSend => 'ایک ریکارڈنگ بھیجی نہیں جا سکی';

  @override
  String get cancelCheckMyOmi => 'میرا Omi چیک کریں';

  @override
  String get firstMemoryKeepTalking => 'بات کرتے رہیں…';

  @override
  String get firstMemoryGotYourVoice => 'آپ کی آواز پہچان لی گئی';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/ماہ';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return '$percent% بچائیں';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'محفوظ ہو گیا۔ نئی گفتگو شروع ہو گئی۔';

  @override
  String get deviceOnboardingDoubleTapMute => 'میوٹ / ان میوٹ';

  @override
  String get pairingWakeStepPress => 'بٹن کو دبائے رکھیں، یہاں تک کہ Omi وائبریٹ کرے۔';

  @override
  String get pairingWakeStepLight =>
      'سرخ روشنی دیکھیں، جو مسلسل جل رہی ہو یا جھپک رہی ہو۔ سرخ روشنی کا مطلب ہے کہ یہ آن ہے اور جوڑنے کے لیے تیار ہے۔ پہلے سے سرخ ہے؟ آپ تیار ہیں۔';

  @override
  String get pairingWakeStepClose => 'اسے اپنے فون کے پاس رکھیں، پھر جاری رکھیں پر ٹیپ کریں۔';

  @override
  String get pairingChooseDifferentDevice => 'کوئی دوسرا آلہ منتخب کریں';

  @override
  String get pairingStillConnecting =>
      'ابھی بھی کنیکٹ ہو رہا ہے… دیکھیں کہ اس کی روشنی سرخ ہے اور یہ فون کے بالکل پاس ہے۔';

  @override
  String get pairingSwitchingDevice => 'یہ کنکشن ختم کیا جا رہا ہے…';

  @override
  String get pairingHelpTitle => 'جوڑنے میں مدد';

  @override
  String get pairingHelpLightTitle => 'روشنی کا مطلب';

  @override
  String get pairingHelpLightRed => 'سرخ: آن ہے اور جوڑنے کے لیے تیار ہے';

  @override
  String get pairingHelpLightBlinking => 'جھپکتی سرخ: آن ہے اور فون کے گھڑی سیٹ کرنے کا انتظار کر رہا ہے';

  @override
  String get pairingHelpLightBlue => 'نیلی: فون سے کنیکٹ ہے';

  @override
  String get pairingHelpLightOff => 'کوئی روشنی نہیں: بند ہے یا بیٹری خالی ہے۔ اسے چند منٹ چارج کریں۔';

  @override
  String get pairingHelpPowerTitle => 'آن اور آف کرنا';

  @override
  String get pairingHelpTurnOn => 'آن کرنے کے لیے: بٹن کو دبائے رکھیں، یہاں تک کہ Omi وائبریٹ کرے۔';

  @override
  String get pairingHelpTurnOff => 'آف کرنے کے لیے: بٹن کو 3 سیکنڈ تک دبائے رکھیں۔';

  @override
  String get pairingHelpWaitAfterOff => 'ابھی ابھی آف کیا ہے؟ دوبارہ آن کرنے سے پہلے چند سیکنڈ انتظار کریں۔';

  @override
  String get pairingHelpStillTitle => 'ابھی بھی کنیکٹ نہیں ہو رہا؟';

  @override
  String get pairingHelpKeepClose => 'Omi کو فون کے بالکل پاس رکھیں اور بلوٹوتھ آن رکھیں۔';

  @override
  String get pairingHelpRestart => 'Omi کو آف کرکے دوبارہ آن کریں، پھر دوبارہ کوشش کریں۔';

  @override
  String get pairingHelpOtherDevices => 'کوئی دوسرا آلہ استعمال کر رہے ہیں؟ تمام معاون آلات دیکھیں';

  @override
  String get connectClaudeTitle => 'Claude کو کنیکٹ کریں';

  @override
  String get connectClaudeStepCopy => 'ہم Omi کا سرور لنک کاپی کریں گے';

  @override
  String get connectClaudeStepAdd => 'اسے کسٹم کنیکٹر میں پیسٹ کریں';

  @override
  String get connectClaudeStepApprove => 'Add پر ٹیپ کریں، پھر Connect پر، اور Omi میں سائن اِن کریں';

  @override
  String get connectClaudeStepRoutine => 'اس کا نام Omi رکھیں اور جو ہم نے کاپی کیا ہے اسے پیسٹ کریں';

  @override
  String get connectClaudeStepApi => 'API پر ٹیپ کریں، پھر Create پر';

  @override
  String get connectClaudeStepToken => 'ٹوکن کاپی کریں، واپس آئیں اور اسے پیسٹ کریں';

  @override
  String get connectClaudePasteEmpty => 'پیسٹ کرنے کے لیے کچھ نہیں ہے۔ پہلے اسے Claude میں کاپی کریں۔';

  @override
  String get connectClaudeTokenMissing => 'یہ ٹوکن نہیں ہے۔ اسے Claude میں کاپی کریں اور یہاں پیسٹ کریں۔';

  @override
  String get connectClaudeRejected => 'Claude نے یہ ٹوکن قبول نہیں کیا۔ Claude میں نیا بنائیں اور اسے پیسٹ کریں۔';

  @override
  String get connectClaudeStepLink => 'Done پر ٹیپ کریں، API لنک کاپی کریں، واپس آئیں اور اسے پیسٹ کریں';

  @override
  String get connectClaudeLinkMissing => 'یہ API لنک نہیں ہے۔ اسے Claude میں کاپی کریں اور یہاں پیسٹ کریں۔';

  @override
  String get connectClaudeOpen => 'لنک کاپی کریں اور Claude کھولیں';

  @override
  String get disconnectClaude => 'Claude کو ڈس کنیکٹ کریں';

  @override
  String get disconnectClaudeQuestion => 'Claude کو ڈس کنیکٹ کریں؟';

  @override
  String get disconnectClaudeMessage => 'Claude اب آپ کی Omi یادیں، گفتگوئیں یا کام نہیں پڑھ سکے گا۔';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'اگر Claude OAuth Client ID مانگے تو $clientId درج کریں اور client secret خالی چھوڑ دیں۔';
  }

  @override
  String get connectAiPromptGearHint => 'ChatGPT، Claude یا اپنے ایجنٹس کو ترتیبات میں کسی بھی وقت کنیکٹ کریں۔';

  @override
  String get recapNotifyTitle => 'آپ کا روزانہ کا خلاصہ تیار ہے';

  @override
  String get recapNotifyBody =>
      'Omi آپ کے دن کا خلاصہ پیش کرتا ہے: اہم لمحات، فیصلے اور کام۔ ہر خلاصہ تیار ہوتے ہی موصول کرنے کے لیے اطلاعات آن کریں۔';

  @override
  String get recapNotifyAllow => 'نوٹیفکیشنز آن کریں';

  @override
  String get livePreviewLiveTextReason => 'جب آپ بولتے ہیں تو اپنے الفاظ کو ظاہر ہوتے دیکھیں۔';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'آج شروع کرنے پر، پہلی ادائیگی تقریباً $date';
  }

  @override
  String get storageDeleteFromPhone => 'اس فون سے حذف کریں';

  @override
  String get storageDeleteFromOmi => 'اپنے Omi سے حذف کریں';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'اس فون سے $duration حذف کریں؟';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'اپنے Omi سے $duration حذف کریں؟';
  }

  @override
  String get pairingYourDevices => 'آپ کے ڈیوائسز';

  @override
  String get pairingYourDevicesHint => 'جس ڈیوائس کو جوڑنا چاہتے ہیں، اس پر ٹیپ کریں۔';

  @override
  String get pairingDeviceNearby => 'قریب';

  @override
  String get pairingDeviceNotNearby => 'قریب نہیں';

  @override
  String get pairingDeviceChecking => 'جانچ جاری ہے…';

  @override
  String get pairingDeviceCurrent => 'موجودہ ڈیوائس';

  @override
  String get pairingDeviceCouldNotConnect => 'کنیکٹ نہیں ہو سکا';

  @override
  String get pairingDeviceOptions => 'ڈیوائس کے اختیارات';

  @override
  String get pairingRemoveDevice => 'Omi سے ہٹائیں';

  @override
  String get pairingRemoveDeviceFailed =>
      'یہ ڈیوائس ہٹائی نہیں جا سکی۔ دوبارہ کوشش کریں، یا ترتیبات > Omi > لوازمات میں جا کر اسے ہٹائیں۔';

  @override
  String get pairingPairNewDevice => 'نئی ڈیوائس جوڑیں';

  @override
  String get pairingNewDeviceHint =>
      'پہلے کبھی کنیکٹ کیا ہے؟ اسے اوپر سے منتخب کریں۔ نئے ڈیوائس کے لیے اسے آن کریں اور اپنے فون کے قریب رکھیں۔';

  @override
  String get voiceSetupTitle => 'Omi کو آوازیں پہچاننا سکھائیں';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total مکمل';
  }

  @override
  String get voiceSetupReadyTitle => 'آواز کی شناخت آن ہے';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Omi جن آوازوں کو پہچانتا ہے: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'آپ کی آواز';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi آپ کی آواز پہچانتا ہے';

  @override
  String get voiceSetupOwnVoiceTodo => 'تاکہ Omi آپ کو کسی اور سے نہ ملائے';

  @override
  String get voiceSetupCloudAudio => 'کلاؤڈ آڈیو';

  @override
  String get voiceSetupCloudAudioDone => 'ریکارڈنگز محفوظ ہوتی ہیں تاکہ Omi ان سے سیکھ سکے';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi ہر آواز محفوظ شدہ ریکارڈنگز سے سیکھتا ہے';

  @override
  String get voiceSetupRemember => 'آپ کے نام لینے پر آوازیں یاد رکھیں';

  @override
  String get voiceSetupRememberDone => 'Omi ہر اس شخص کی آواز کا مختصر نمونہ رکھتا ہے جس کا آپ نام لیتے ہیں';

  @override
  String get voiceSetupRememberTodo => 'جب آپ کسی کا نام لیتے ہیں تو Omi آواز کا مختصر نمونہ رکھتا ہے';

  @override
  String get voiceSetupTurnOn => 'آن کریں';

  @override
  String get voiceSetupTeach => 'Omi کو سکھائیں';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'اسے آن کریں تاکہ اگلی بار Omi $name کو پہچان سکے۔';
  }

  @override
  String get voiceBlockerCloudTitle => 'کلاؤڈ آڈیو آف ہے';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi محفوظ شدہ ریکارڈنگز سے آوازیں سیکھتا ہے۔ $name کو پہچاننے کے لیے کلاؤڈ آڈیو آن کریں۔';
  }

  @override
  String get voiceNotSaved => 'آواز محفوظ نہیں ہوئی';

  @override
  String get personVoiceSection => 'آواز';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi، $name کی آواز پہچانتا ہے';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi، $name کی آواز سیکھ رہا ہے…';
  }

  @override
  String get personVoiceNoSample => 'ابھی آواز کا کوئی نمونہ نہیں';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'گفتگو میں $name کو لیبل کریں اور Omi آواز کا مختصر نمونہ محفوظ کر لے گا۔';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'تقریباً $seconds s کی مزید صاف گفتگو $name کی طرف سے کافی ہوگی۔';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi کو $name کی آواز کا نمونہ بھی چاہیے۔ پہلے لوگ میں آواز کی سیٹ اپ مکمل کریں۔';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi کو $name کی آواز کا نمونہ بھی چاہیے۔ انہیں کسی گفتگو میں لیبل کریں۔';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'سب کو حذف نہیں کیا جا سکا: $deleted/$total حذف ہوئے۔ باقی کے لیے دوبارہ کوشش کریں۔';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi ابھی ایک گفتگو ریکارڈ کر رہا ہے۔ اسے ختم کریں؛ Omi اسے معمول کے مطابق محفوظ کرے گا، پھر آپ کی آواز سنے گا۔';

  @override
  String get voiceProfileEndAndTeach => 'گفتگو ختم کریں اور سکھائیں';

  @override
  String get voiceProfileOmiPaused => 'آپ کا Omi رکا ہوا ہے۔ Omi کو اپنی آواز سکھانے کے لیے ریکارڈنگ دوبارہ شروع کریں۔';

  @override
  String get voiceProfileCouldNotResume => 'ریکارڈنگ دوبارہ شروع نہیں ہو سکی۔ دوبارہ کوشش کریں۔';

  @override
  String get voiceProfileCouldNotEnd => 'گفتگو ختم نہیں ہو سکی۔ دوبارہ کوشش کریں۔';

  @override
  String get voiceSetupReadyEmpty => 'گفتگو میں کسی کا نام لیں، Omi اس شخص کی آواز سیکھے گا';

  @override
  String get storageOnThisPhone => 'اس فون پر';

  @override
  String get storageOnYourOmi => 'آپ کے Omi پر';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'اس فون پر $phone · آپ کے Omi پر $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return '$duration آڈیو حذف کریں؟';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration آپ کے فون پر';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi نے یہ آپ کے فون پر رکھا ہے۔ آپ کا فون چارجنگ کے دوران اسے مفت ٹرانسکرپٹ بنا دیتا ہے۔';

  @override
  String get phoneKeptAudioTranscribing => 'اس فون پر ٹرانسکرائب ہو رہا ہے…';

  @override
  String get phoneKeptAudioSettingUp => 'فون پر ٹرانسکرپشن تیار کی جا رہی ہے';

  @override
  String get phoneKeptAudioWaitingForWifi => 'فون پر ٹرانسکرپشن سیٹ اپ کرنے کے لیے Wi-Fi سے جڑیں';

  @override
  String get phoneKeptAudioUnsupported =>
      'یہ فون ڈیوائس پر ٹرانسکرپٹ نہیں بنا سکتا۔ کلاؤڈ ٹرانسکرپشن کے لیے Omi Pro میں اپ گریڈ کریں۔';

  @override
  String get processOnPhoneNow => 'اس فون پر ٹرانسکرپٹ بنائیں';

  @override
  String get useThisMonthsMinutes => 'اس ماہ کے منٹس استعمال کریں';

  @override
  String get phoneKeptUploadStarted => 'اس ماہ کے منٹس استعمال کرتے ہوئے اپ لوڈ ہو رہا ہے';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration زیرِ انتظار';
  }

  @override
  String get heldAudioWaitingTitle => 'پروسیسنگ کا انتظار';

  @override
  String get heldAudioWaitingStatus => 'پروسیسنگ کا انتظار';

  @override
  String get heldAudioKeptNotice => 'آپ کے فون پر محفوظ ہے۔ ہمارے سرورز اسے 60 دن رکھتے ہیں۔';

  @override
  String get heldAudioUpgradeToProcess => 'ابھی پروسیسنگ کے لیے اپ گریڈ کریں';

  @override
  String get cloudHeldAudioBody => 'ابھی پروسیس کرنے سے اس ماہ کے منٹس استعمال ہوں گے، پہلے سب سے نئی ریکارڈنگز۔';

  @override
  String get cloudHeldAudioProcessing => 'پروسیس ہو رہا ہے';

  @override
  String heldProcessStarted(String duration) {
    return '$duration پروسیس ہو رہا ہے';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return '$processed پروسیس ہو چکا ہے۔ اس ماہ کے منٹس میں $left کی گنجائش نہیں تھی۔';
  }

  @override
  String get heldProcessNoMinutes => 'اس ماہ کے منٹس ختم ہو گئے';

  @override
  String get heldProcessNothingWaiting => 'پروسیس کرنے کے لیے کچھ انتظار میں نہیں';

  @override
  String get onDeviceChargingOnly => 'صرف چارجنگ کے دوران ڈاؤن لوڈ کریں';

  @override
  String get onDeviceModelChoice => 'ماڈل';

  @override
  String get onDeviceModelChoiceBody =>
      'ہر ماڈل مختلف زبانوں کو سپورٹ کرتا ہے۔ صرف وہی ماڈل ڈاؤن لوڈ ہوتا ہے جسے آپ استعمال کرتے ہیں۔';

  @override
  String get onDeviceModelAuto => 'خودکار';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'خودکار ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'آپ کی ٹرانسکرپشن کی زبان کے لیے ماڈل منتخب کرتا ہے۔ آپ $model استعمال کرتے ہیں۔';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 یورپی زبانیں، جن میں انگریزی، ہسپانوی، فرانسیسی، جرمن، اطالوی، پرتگالی، پولش، ڈچ، روسی اور یوکرینی شامل ہیں۔';

  @override
  String get onDeviceModelSenseVoiceBody => 'چینی، کینٹونیز، جاپانی، کوریائی اور انگریزی۔';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'تقریباً 100 زبانیں۔ جب دوسرے ماڈلز آپ کی زبان کو سپورٹ نہ کریں تو اسے استعمال کریں۔';

  @override
  String get onDeviceModelWhisperBaseBody => 'تقریباً 100 زبانیں۔ سائز میں چھوٹا اور تیز، لیکن کم درست۔';

  @override
  String get onDeviceModelLowMemory =>
      'اس فون میں 6 GB سے کم میموری ہے، اس لیے یہ بڑے ماڈلز کے بجائے Whisper base استعمال کرتا ہے۔';

  @override
  String get onDeviceModelSwitchTitle => 'اسپیچ ماڈل تبدیل کریں؟';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'موجودہ ماڈل اس فون سے حذف ہو جائے گا، اور $model ($size) ڈاؤن لوڈ ہوگا۔';
  }

  @override
  String get onDeviceModelSwitch => 'تبدیل کریں';

  @override
  String get firmwareBatteryNeedsCharger =>
      'اپڈیٹ کے لیے Omi کو اس کے چارجر پر رکھیں۔ اس کی بیٹری کی ریڈنگ پرانی ہو سکتی ہے۔';

  @override
  String get pairingDeviceStillConnecting => 'جوڑنے کی کوشش جاری ہے · اسے اپنے فون کے پاس رکھیں';

  @override
  String get pairingDeviceTapToRetry => 'دوبارہ کوشش کرنے کے لیے ٹیپ کریں';

  @override
  String get pairingStopConnecting => 'جوڑنا بند کریں';

  @override
  String pairingNotNearbyCount(int count) {
    return 'قریب میں نہیں ($count)';
  }

  @override
  String get recapRecordedTitle => 'ریکارڈ شدہ';

  @override
  String get recapRecordedExplainer => 'اس خلاصے کی بات چیتوں میں ریکارڈ کی گئی گفتگو۔';

  @override
  String get recapScreenTimeTitle => 'اسکرین ٹائم';

  @override
  String get recapScreenTimeExplainer => 'Mac کے لیے Omi سے۔ 5 منٹ سے زیادہ کے وقفے شمار نہیں ہوتے۔';

  @override
  String get recapNoMemories => 'اس خلاصے میں کوئی نئی یادیں نہیں۔';

  @override
  String get recapNoTasks => 'اس خلاصے میں کوئی نیا کام نہیں۔';

  @override
  String get newOwnerOfferTitle => 'جانے سے پہلے';

  @override
  String get newOwnerOfferSubtitle => 'نئے مالکان کے لیے ایک بار کی قیمت پر Omi Pro کا پہلا سال حاصل کریں۔';

  @override
  String get newOwnerOfferPeriod => 'پہلے سال کے لیے';

  @override
  String newOwnerOfferThen(String regular) {
    return 'پھر $regular/سال۔ کسی بھی وقت منسوخ کریں۔';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'پیشکش $date کو ختم ہوگی';
  }

  @override
  String get newOwnerOfferCta => 'پیشکش حاصل کریں';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'آج $price وصول کیے جائیں گے۔ اگر آپ ترتیبات میں، پھر منصوبہ اور استعمال میں منسوخ نہ کریں تو $regular/سال پر تجدید ہو جائے گی۔';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Pro کا پہلا سال $price میں، $date تک';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'نئے مالک کی قیمت کا آخری دن';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return '$price میں Pro کے پہلے سال کی پیشکش $date کو ختم ہوگی';
  }

  @override
  String get connectAgentAdd => 'ایجنٹ شامل کریں';

  @override
  String get connectAgentAddTitle => 'ایجنٹ شامل کریں';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, میرا اسسٹنٹ…';

  @override
  String get connectAgentAddNameEmpty => 'ایجنٹ کے لیے کوئی نام درج کریں۔';

  @override
  String connectAgentAddNameTooLong(int max) {
    return '$max حروف یا اس سے کم استعمال کریں۔';
  }

  @override
  String get connectAgentAddNameReserved => 'ایسا نام استعمال کریں جس میں “(Omi app)” نہ ہو۔';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'آپ پہلے ہی $name نام کا ایجنٹ کنیکٹ کر چکے ہیں۔ اس کی بجائے فہرست سے اسے کھولیں۔';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'کلید کاپی ہو گئی۔ اسے صرف اپنے ایجنٹ کے خفیہ والٹ میں پیسٹ کریں، پھر اپنا کلپ بورڈ صاف کر دیں۔';

  @override
  String get connectAgentCopyKeyQuestion => 'کیا خود کلید کاپی کریں؟';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'اس کلید والا کوئی بھی شخص، جب تک آپ اسے واپس نہیں لے لیتے، آپ کی Omi یادوں اور گفتگو پڑھ سکتا ہے۔ اسے صرف $name کے خفیہ والٹ میں پیسٹ کریں، کبھی بھی چیٹ میں نہیں۔';
  }

  @override
  String get connectAgentCopyKey => 'کلید کاپی کریں';

  @override
  String get connectAgentKeyWhat => 'کلید';

  @override
  String disconnectAgentQuestion(String name) {
    return 'کیا $name کو منقطع کریں؟';
  }

  @override
  String get connectMuseStepPrompt => 'پروپٹ کو Muse میں پیسٹ کریں';

  @override
  String get connectMuseStepClientId => 'Omi کی کلائنٹ ID درج کریں';

  @override
  String get connectMuseStepApprove => 'لنک کھولیں اور Omi میں سائن ان کریں';

  @override
  String get connectMuseCopyClientId => 'کلائنٹ ID کاپی کریں';

  @override
  String get connectMuseClientIdWhat => 'کلائنٹ ID';

  @override
  String get homeAgentCardTitle => 'وہ AI ٹولز جو آپ پہلے سے استعمال کر رہے ہیں، Omi سے جوڑیں';

  @override
  String get onboardingAiToolsTitle => 'آپ کون سا AI استعمال کرتے ہیں؟';

  @override
  String get onboardingAiToolsOther => 'دیگر';

  @override
  String get moreAgents => 'مزید ایجنٹس';

  @override
  String get moreApps => 'مزید ایپلیکیشنز';

  @override
  String get connectAgentAgents => 'ایجنٹس';

  @override
  String get connectAgentWaitingToConnect => 'جڑنے کا انتظار کر رہا ہے';

  @override
  String get connectAgentLinkOnce => 'یہ لنک صرف ایک بار کام کرتا ہے اور 1 گھنٹے بعد میعاد ختم ہو جاتی ہے۔';

  @override
  String get connectAgentNewLinkShort => 'نیا لنک';

  @override
  String get onboardingAiToolsNone => 'میں AI ٹولز استعمال نہیں کرتا';

  @override
  String get onboardingAiToolsPick => 'Omi سے جوڑنے کے لیے ایک کو منتخب کریں۔';

  @override
  String get deviceLinkNotConnected => 'متصل نہیں';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return '$time سے متصل نہیں';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device قریب نہیں ہے';
  }

  @override
  String get deviceLinkNotNearbyHint => 'اسے قریب لائیں، یا چیک کریں کہ یہ چارج ہے';

  @override
  String get yourDaysTitle => 'آپ کے دن';

  @override
  String get yourDaysPreviousWeek => 'پچھلا ہفتہ';

  @override
  String get yourDaysNextWeek => 'اگلا ہفتہ';

  @override
  String get yourDaysPreviousMonth => 'پچھلا مہینہ';

  @override
  String get yourDaysNextMonth => 'اگلا مہینہ';

  @override
  String get yourDaysLoadFailed => 'آپ کے دن لوڈ نہیں ہو سکے';

  @override
  String get yourDaysCountsPartial => 'ہو سکتا ہے کچھ بات چیتیں ان گنتیوں میں شامل نہ ہوں';

  @override
  String get yourDaysAskAboutWeek => 'اس ہفتے کے بارے میں پوچھیں';

  @override
  String get yourDaysTodaySoFar => 'آج اب تک';

  @override
  String yourDaysRecapTonight(String time) {
    return 'خلاصہ آج رات $time بجے';
  }

  @override
  String get yourDaysNoRecapYet => 'ابھی کوئی خلاصہ نہیں';

  @override
  String get yourDaysWriteRecap => 'خلاصہ لکھیں';

  @override
  String get yourDaysWriting => 'لکھا جا رہا ہے…';

  @override
  String get yourDaysNothingRecorded => 'کچھ ریکارڈ نہیں ہوا';

  @override
  String get yourDaysLight => 'کم';

  @override
  String get yourDaysBusy => 'زیادہ';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count دن',
      one: '1 دن',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'ان دنوں کا خلاصہ کریں';

  @override
  String get yourDaysAsk => 'ان کے بارے میں پوچھیں';

  @override
  String get yourDaysSeeConversations => 'بات چیتیں دیکھیں';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'میرے دنوں کا خلاصہ کریں ($range): کیا ہوا، میں نے کیا فیصلے کیے، اور کیا ابھی باقی ہے۔';
  }

  @override
  String get activityLogTitle => 'سرگرمی لاگ';

  @override
  String get activityLogChangesTitle => 'Omi کی کردہ تبدیلیاں';

  @override
  String get activityLogHistoryTitle => 'پروسیسنگ ہسٹری';

  @override
  String get activityLogHistoryEmpty => 'دکھانے کے لیے کچھ نہیں';

  @override
  String get activityLogAllChanges => 'تمام تبدیلیاں';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count افراد کو مرتب کیا',
      one: '1 شخص کو مرتب کیا',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count یادیں اپ ڈیٹ کیں',
      one: '1 یاد اپ ڈیٹ کی',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count کام اپ ڈیٹ کیے',
      one: '1 کام اپ ڈیٹ کیا',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ہجے درست کیے',
      one: '1 ہجے درست کیا',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count بات چیتیں اپ ڈیٹ کیں',
      one: '1 بات چیت اپ ڈیٹ کی',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count تبدیلیاں کیں',
      one: '1 تبدیلی کی',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'ریکارڈنگ · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream نے $count افراد کو مرتب کیا',
      one: 'Dream نے 1 شخص کو مرتب کیا',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream نے $count تبدیلیاں کیں',
      one: 'Dream نے 1 تبدیلی کی',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'صرف اس فون پر $count ریکارڈنگ',
      one: 'صرف اس فون پر 1 ریکارڈنگ',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return '$date سے پہلے بھیجیں';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'دوبارہ کوشش کے لیے ٹیپ کریں';

  @override
  String get phoneOnlyRecordingPaused => 'ریکارڈنگ عارضی طور پر روک دی گئی ہے';

  @override
  String get phoneOnlySheetTitle => 'صرف اس فون پر';

  @override
  String get phoneOnlySheetBody => 'Omi 60 دن تک پرانے آڈیو کی ٹرانسکرپٹ کر سکتا ہے۔';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count دن باقی',
      one: '1 دن باقی',
      zero: 'آخری دن',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'سب کی ٹرانسکرپٹ کریں';

  @override
  String get phoneOnlyTranscribeBoth => 'دونوں کی ٹرانسکرپٹ کریں';

  @override
  String get phoneOnlyRemindLater => '3 دن بعد یاد دلائیں';

  @override
  String get phoneOnlySaveAudio => 'آڈیو محفوظ کریں';

  @override
  String get phoneOnlySaveAll => 'تمام محفوظ کریں';

  @override
  String get phoneOnlySaveFailed => 'آڈیو محفوظ نہیں ہو سکا۔';

  @override
  String get phoneOnlyTooOld => 'ٹرانسکرائب کرنے کے لیے بہت پرانا ہے';

  @override
  String get yourDaysAskWeekDraft => 'اس ہفتے کا خلاصہ کریں';

  @override
  String get yourDaysAskDaysDraft => 'ان دنوں کا خلاصہ کریں';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count مزید',
      one: '+1 مزید',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Omi کو اپنے AI ایجنٹس سے جوڑیں';

  @override
  String get onboardingAiToolsMemoryTitle => 'اپنے اے آئی کو یادداشت دیں';

  @override
  String get onboardingAgentExample1 => 'پریا کو جمعرات تک ہالورسن کا بل چاہیے۔ مسودہ بنا دوں؟';

  @override
  String get onboardingAgentExample2 => 'مارکس قیمتوں پر منگل کو 10 بجے بات کرنا چاہتے ہیں۔ دعوت بھیج دوں؟';

  @override
  String get onboardingAgentExample3 =>
      'ڈینا کے مطابق تجدید کا دارومدار آن بورڈنگ کی خرابی دور کرنے پر ہے۔ جواب لکھ دوں؟';

  @override
  String get onboardingAgentExample4 => 'لینا نے کہا، ٹیم کی ملاقات اب ایش ویل میں ہے۔ ہوٹل دوبارہ بک کر دوں؟';

  @override
  String get onboardingAgentExample5 => 'جون کو ایکمی کی کال سے پہلے سیکیورٹی سوالنامہ چاہیے۔ شروع کر دوں؟';

  @override
  String get onboardingAgentExample6 => 'انیس کے مطابق بورڈ کو آمدنی نہیں، گاہک چھوڑنے کی شرح چاہیے۔ رپورٹ بدل دوں؟';

  @override
  String get onboardingAgentExample7 => 'ٹام نے آپ کی ون آن ون ملاقات بدھ کو کر دی۔ پہلے روڈ میپ کا مسودہ چاہیے۔';

  @override
  String get onboardingAgentExample8 => 'کینجی کو 14 تاریخ تک انٹرویو کے لیے صرف پانچ نام چاہییں۔ چن دوں؟';

  @override
  String get onboardingAgentExample9 => 'آپ نے بین کو کال کے بعد پائلٹ کی قیمت بتانے کا وعدہ کیا تھا۔ مسودہ بنا دوں؟';

  @override
  String get onboardingAgentExample10 => 'روزا کی ٹیم کو پیر کے جائزے سے پہلے منتقلی کا تحریری منصوبہ چاہیے۔';

  @override
  String get onboardingAgentExample11 => 'میا کی سالگرہ ہفتے کو ہے۔ اس نے نیلی جیکٹ کا ذکر کیا تھا۔ ڈھونڈ دوں؟';

  @override
  String get onboardingAgentExample12 => 'دادی جون میں 90 سال کی ہو جائیں گی۔ اسی ہفتے انہیں فون کرنا یاد دلا دوں؟';

  @override
  String get onboardingAgentExample13 => 'جونا کو سالگرہ پر سرخ روبوٹ کِٹ چاہیے۔ ڈھونڈ دوں؟';

  @override
  String get onboardingAgentExample14 => 'کیکو کی پرفارمنس جمعرات شام 6 بجے ہے۔ آپ کی 6 بجے کی کال کا وقت بدل دوں؟';

  @override
  String get onboardingAgentExample15 => 'روی کی بہن جمعے کو آ رہی ہیں۔ چار لوگوں کے کھانے کی تجاویز دوں؟';

  @override
  String get onboardingAgentExample16 => 'آپ کی سالگرۂ شادی 14 تاریخ کو ہے۔ آپ نے کہا تھا مارن کو ریکارڈ پلیئر چاہیے۔';

  @override
  String get onboardingAgentExample17 => 'ہانا نے آپ سے ساورڈو اسٹارٹر بنانے کی ترکیب مانگی ہے۔ بھیج دوں؟';

  @override
  String get onboardingAgentExample18 =>
      'آپ کی امی اپریل میں 60 سال کی ہو جائیں گی۔ کیوٹو کے سفر کی منصوبہ بندی شروع کروں؟';

  @override
  String get onboardingAgentExample19 => 'آپ نے نور کو عید کی تصویریں بھیجنے کا وعدہ کیا تھا۔ ابھی بھیج دوں؟';

  @override
  String get onboardingAgentExample20 => 'دیو جمعے کو 9:40 پر پہنچیں گے۔ آپ انہیں لینے والے تھے۔ کیلنڈر میں ڈال دوں؟';

  @override
  String get onboardingAgentExample21 => 'پلمبر منگل کو 8 سے 12 کے بیچ آئے گا۔ وہ صبح خالی رکھ دوں؟';

  @override
  String get onboardingAgentExample22 => 'مکینک کے مطابق بریک مارچ تک بنوانے ہیں، خرچ 640 ڈالر ہے۔ یاد دلا دوں؟';

  @override
  String get onboardingAgentExample23 => 'مس اوکافور نے کہا، سیر کا فارم پیر تک جمع کرانا ہے۔ یاد دلا دوں؟';

  @override
  String get onboardingAgentExample24 => 'مالک مکان کے مطابق یکم فروری سے کرایہ 1,850 ڈالر ہوگا۔ نوٹس کی تاریخ دیکھوں؟';

  @override
  String get onboardingAgentExample25 => 'آپ نے کہا انڈے اور اوٹ ملک ختم ہیں۔ دونوں فہرست میں ڈال دوں؟';

  @override
  String get onboardingAgentExample26 => 'کلرک نے کہا، پاسپورٹ مئی میں ختم ہو رہا ہے۔ تجدید شروع کروں؟';

  @override
  String get onboardingAgentExample27 => 'پیانو کی کلاس اب ہر جمعرات 4:15 پر ہے۔ مایا کو لینے کا وقت بدل دوں؟';

  @override
  String get onboardingAgentExample28 => 'ویٹ نے کہا بسکٹ کو 3 مارچ کو ویکسین لگنی ہے۔ وقت لے لوں؟';

  @override
  String get onboardingAgentExample29 => 'پرمٹ کا دفتر جمعے کو 4 بجے بند ہو جاتا ہے۔ جمعرات کو جائیں؟';

  @override
  String get onboardingAgentExample30 => 'اکاؤنٹنٹ کو 31 جنوری تک رسیدیں چاہییں۔ فولڈر بنا دوں؟';

  @override
  String get onboardingAgentExample31 => 'آپ پرتگالی سیکھنا چاہتے تھے۔ روزانہ 10 منٹ رکھ دوں؟';

  @override
  String get onboardingAgentExample32 => 'آپ نے ففتھ ایونیو کے رامن کو شہر کا سب سے اچھا کہا تھا۔ جگہ محفوظ کر لی۔';

  @override
  String get onboardingAgentExample33 => 'آپ نے اس ہفتے میراتھن کا تین بار ذکر کیا۔ تربیت کا پلان بنا دوں؟';

  @override
  String get onboardingAgentExample34 =>
      'تین لوگوں نے کیوٹو پر ایک ہی کتاب بتائی۔ اسے آپ کی پڑھنے کی فہرست میں ڈال دیا۔';

  @override
  String get onboardingAgentExample35 => 'آپ ابو کو واپس فون کرنے والے تھے۔ اتوار کو 20 منٹ رکھ دوں؟';

  @override
  String get onboardingAgentExample36 => 'گھر جاتے ہوئے آپ کا خیال محفوظ کر لیا: لابی میں ایک چھوٹی سی لائبریری۔';

  @override
  String get onboardingAgentExample37 =>
      'آپ جمعرات کو مایا سے نوکری کے بارے میں پوچھنا چاہتے تھے۔ تیاری کے نوٹس بنا دوں؟';

  @override
  String get onboardingAgentExample38 => 'لیکچر کا خلاصہ: تین اہم باتیں اور آپ کا سوال۔ دکھا دوں؟';

  @override
  String get onboardingAgentExample39 => 'کھانے پر آپ نے کہا لزبن کا سفر 2018 میں نہیں، 2019 میں تھا۔ تصدیق کر لوں؟';

  @override
  String get onboardingAgentExample40 => 'چہل قدمی پر آپ نے جین کو ترکیب بھیجنے کا کہا تھا۔ ابھی بھیج دوں؟';

  @override
  String get onboardingAgentExample41 => 'آپ کی بیٹی نے چاند کے بارے میں تین بار پوچھا۔ بچوں کے لیے آسان جواب لکھ دوں؟';

  @override
  String get onboardingAgentExample42 => 'آپ نے ٹھیکیدار کو ”وین والا آدمی“ کہا تھا۔ اس کا نمبر دکھا دوں؟';

  @override
  String get onboardingAgentExample43 => 'راہداری میں آپ نے کہا ”جمعرات کو بجٹ پھر دیکھتے ہیں۔“ کیلنڈر میں ڈال دوں؟';

  @override
  String get onboardingAgentExample44 => 'آپ نے ہفتے کو 5 کلومیٹر دوڑنا تھا۔ ارادہ اب بھی ہے؟ 6:30 پر یاد دلا دوں؟';

  @override
  String get onboardingAgentExample45 => 'آپ نے آنا سے کہا برلن کا سفر منسوخ ہے۔ ہوٹل کی بکنگ ختم کر دوں؟';

  @override
  String get onboardingAgentExample46 => 'آپ نے کہا تھائی ریسٹورنٹ 10 بجے بند ہوتا ہے۔ 9:40 ہو گئے۔ فون کر لوں؟';

  @override
  String get onboardingAgentExample47 => 'آپ نے کہا تلسی مرجھا رہی ہے۔ پانی دینا یاد دلا دوں؟';

  @override
  String get homeListeningHintMessage => 'معمول کے مطابق بات کریں۔ آپ کے ختم کرنے کے چند منٹ بعد خلاصہ دکھائی دے گا۔';

  @override
  String get homeSampleConversationTitle => 'Omi کے ساتھ آپ کا پہلا دن';

  @override
  String get homeSampleConversationLabel => 'نمونہ';

  @override
  String get homeSampleConversationSummary =>
      'ڈینٹل کلینک کو آپ کی جمعرات کی دانتوں کی صفائی کا وقت بدلنا ہے۔ انہوں نے جمعہ 10 بجے کا وقت دیا ہے اور بدھ تک واپس کال کرنے پر اسے رکھیں گے۔';

  @override
  String get homeSampleConversationTask => 'جمعہ 10 بجے کی تصدیق کے لیے بدھ تک ڈینٹل کلینک کو کال کریں';

  @override
  String get homeSampleConversationLine1 =>
      'السلام علیکم، ڈینٹل کلینک سے بات کر رہے ہیں۔ ہمیں آپ کی جمعرات کی صفائی کا وقت بدلنا ہوگا۔';

  @override
  String get homeSampleConversationLine2 => 'جمعہ ہو سکتا ہے۔ میں دیکھ کر آپ کو واپس کال کرتا ہوں۔';

  @override
  String get homeSampleConversationLine3 => 'ٹھیک ہے۔ جمعہ 10 بجے خالی ہے۔ بدھ تک کال کریں تو ہم اسے رکھ لیں گے۔';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'تیار ہو رہا ہے $doneString/$totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'محفوظ کی گئیں: $savedString/$totalString فائلیں۔ نہیں پڑھی جا سکیں: $failedString۔';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'کافی خالی جگہ نہیں ہے۔ اس آڈیو کو محفوظ کرنے کے لیے تقریباً $gigabytesString GB خالی جگہ درکار ہے۔';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ریکارڈنگز آپ کے اکاؤنٹ سے میل نہیں کھاتیں',
      one: '1 ریکارڈنگ آپ کے اکاؤنٹ سے میل نہیں کھاتی',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'یہ اس فون پر استعمال ہونے والے کسی دوسرے اکاؤنٹ کی ہو سکتی ہیں۔',
      one: 'یہ اس فون پر استعمال ہونے والے کسی دوسرے اکاؤنٹ کی ہو سکتی ہے۔',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'تمام ڈاؤن لوڈ کریں';

  @override
  String get captureCheckSttKey => 'API کی چیک کریں';

  @override
  String get captureSttAudioRefused => 'کچھ آڈیو ٹرانسکرپٹ نہیں ہوئی';

  @override
  String get capturePhoneWarm => 'فون گرم ہے، عارضی وقفہ';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'مزید $days دن مفت حاصل کریں۔ آپ کا ٹرائل اب $date تک چلے گا۔';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'مزید $days دن مفت حاصل کریں';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'ہو گیا۔ آپ کا مفت ٹرائل اب $date تک چلے گا۔';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return 'پہلے سال کے لیے $price/ماہ';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return 'اگلے سال کے لیے $price/ماہ';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'سال میں ایک بار بل: $amount ($date کو)، پھر ہر سال $renewal۔ آج آپ سے کچھ نہیں لیا جائے گا۔';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'آپ کا منصوبہ سالانہ ہو جائے گا۔ سال میں ایک بار بل: $amount ($date کو)، پھر ہر سال $renewal۔ آج آپ سے کچھ نہیں لیا جائے گا۔';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return '$price/ماہ پر رہیں';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'ہو گیا۔ $amount کی رقم $date کو لی جائے گی۔';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount کی ادائیگی $date کو';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'یعنی سال بھر $price/ماہ، پھر ہر سال $renewal۔ آج آپ سے کچھ نہیں لیا جائے گا۔';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'آپ کا منصوبہ سالانہ ہو جائے گا۔ یعنی سال بھر $price/ماہ، پھر ہر سال $renewal۔ آج آپ سے کچھ نہیں لیا جائے گا۔';
  }

  @override
  String get cancelOfferConfirmKeep => 'میرا منصوبہ برقرار رکھیں';

  @override
  String get cancelTrialTitle30 => '30 دن لیں، مفت';

  @override
  String get cancelTrialTitle45 => 'مزید 15 دن لیں، مفت';

  @override
  String get cancelTrialSub30 => 'ایک ہفتہ جلدی گزر جاتا ہے۔ پورا مہینہ ہماری طرف سے۔';

  @override
  String get cancelTrialSub45 => 'ابھی یقین نہیں؟ آرام سے سوچیں، یہ ہماری طرف سے ہے۔';

  @override
  String get cancelTrialBadge => 'ایک بار کی پیشکش';

  @override
  String get cancelTrialWas7 => '7 دن';

  @override
  String get cancelTrialWas30 => '30 دن';

  @override
  String get cancelTrialFree30 => '30 دن\nمفت';

  @override
  String get cancelTrialFree45 => '45 دن\nمفت';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => 'آج \$0';

  @override
  String get cancelTrialTodayBody => 'Pro کی ہر سہولت کھلی رہے گی۔';

  @override
  String get cancelTrialReminder => 'کوئی حیرانی نہیں';

  @override
  String get cancelTrialReminderBody => 'ختم ہونے سے 3 دن پہلے ہم یاد دلائیں گے۔';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return '$date تک مفت، پھر $price سالانہ۔ اس سے پہلے کسی بھی وقت منسوخ کریں۔';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return '$date تک مفت، پھر $price ماہانہ۔ اس سے پہلے کسی بھی وقت منسوخ کریں۔';
  }

  @override
  String get cancelTrialAccept30 => '30 مفت دن حاصل کریں';

  @override
  String get cancelTrialAccept45 => 'مزید 15 مفت دن حاصل کریں';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'اگلا مہینہ صرف $price میں';
  }

  @override
  String get cancelPaidTitleYear => 'اگلے سال کا آدھا خرچ ہمارا';

  @override
  String get cancelPaidSubtitle => 'Omi Pro کے ساتھ رہیں اور اپنی تمام سہولتیں برقرار رکھیں۔';

  @override
  String cancelPaidAcceptMonth(String price) {
    return '$price میں ایک مہینہ حاصل کریں';
  }

  @override
  String get cancelPaidAcceptYear => '6 ماہ مفت حاصل کریں';

  @override
  String get cancelPaidFreeYear => '6 ماہ\nمفت';

  @override
  String get cancelPaidUnitYear => 'آپ کی اگلے سال کی سبسکرپشن پر';

  @override
  String get cancelPaidUnitMonth => 'پورے ایک ماہ کے لیے Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'آپ کی سبسکرپشن $date تک فعال ہے۔';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'آپ کا $price والا مہینہ $date سے شروع ہوگا۔';
  }

  @override
  String get cancelPaidFact => 'تمام سہولتیں دستیاب رہیں گی';

  @override
  String get cancelPaidFactBody => 'Omi Pro کی تمام سہولتیں برقرار رکھیں۔';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price کی رقم $date کو وصول کی جائے گی، پھر ماہانہ $renewal کی شرح $renewalDate سے لاگو ہوگی۔ کسی بھی وقت منسوخ کریں۔';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return 'سال بھر کے $price کی رقم $date کو وصول کی جائے گی، پھر سالانہ $renewal کی شرح $renewalDate سے لاگو ہوگی۔ کسی بھی وقت منسوخ کریں۔';
  }

  @override
  String get deviceCalendarTitle => 'ڈیوائس کیلنڈر';

  @override
  String get deviceCalendarConnectBody => 'میٹنگ نوٹس اور چیٹ کے لیے اس ڈیوائس کے کیلنڈرز کی ہم وقت سازی کریں۔';

  @override
  String get deviceCalendarAccessOff => 'کیلنڈر تک رسائی بند ہے۔ ترتیبات میں اسے آن کریں۔';

  @override
  String get deviceCalendarNoCalendars => 'اس ڈیوائس پر کوئی کیلنڈر نہیں ہے۔';

  @override
  String get deviceCalendarOnThisDevice => 'اس ڈیوائس پر';

  @override
  String get deviceCalendarSynced => 'کیلنڈر کی ہم وقت سازی مکمل ہو گئی';

  @override
  String get paywallTrialMonthlyNoTrial => 'کوئی مفت ٹرائل نہیں';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price، آج چارج ہوگا';
  }

  @override
  String get paywallPlanHeadline => 'Omi Pro کے ساتھ آپ کو یہ ملتا ہے۔';

  @override
  String get syncWaitingAutoRetry =>
      'آپ کا آڈیو اس فون پر محفوظ ہے۔ Omi اسے خودکار طور پر اپ لوڈ کرنے کی کوشش جاری رکھے گا۔';

  @override
  String get syncBackupChecking =>
      'Omi چیک کر رہا ہے کہ آیا سرور نے لائیو ریکارڈ کیا گیا تمام آڈیو وصول کیا ہے یا نہیں۔';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'یہ اس ریکارڈنگ کی تمام $count آڈیو فائلوں کو حذف کر دے گا۔';
  }

  @override
  String syncPhonePending(String duration) {
    return 'اس فون پر $duration تصدیق شدہ ٹرانسکرپشن کے بغیر';
  }

  @override
  String get syncReviewRecordings => 'ریکارڈنگز کا جائزہ لیں';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'کیا اس فون سے $duration ریکارڈنگز ٹرانسکرپشن کے لیے Omi کو بھیجیں؟ اس میں کلاؤڈ منٹ استعمال ہوں گے۔';
  }

  @override
  String get syncSendToCloud => 'کلاؤڈ پر بھیجیں';

  @override
  String get syncKeepOnPhone => 'فون پر رکھیں';

  @override
  String get syncPhoneReviewFailed =>
      'ان ریکارڈنگز کے لیے کلاؤڈ ٹرانسکرپشن اس وقت دستیاب نہیں ہے۔ براہ کرم بعد میں دوبارہ کوشش کریں۔';

  @override
  String get checkingRecording => 'ریکارڈنگ کی جانچ ہو رہی ہے…';

  @override
  String get noFailedRecordings => 'کوئی ناکام ریکارڈنگ نہیں';

  @override
  String get reprocessShort => 'دوبارہ پروسیس کریں';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ذرائع',
      one: '1 ذریعہ',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'پروجیکٹس';

  @override
  String get taskProjectUnknown => 'پروجیکٹ دستیاب نہیں';

  @override
  String get taskProjectNew => 'نیا پروجیکٹ';

  @override
  String get taskProjectRename => 'پروجیکٹ کا نام تبدیل کریں';

  @override
  String get taskProjectArchive => 'پروجیکٹ آرکائیو کریں';

  @override
  String get taskProjectRestore => 'پروجیکٹ بحال کریں';

  @override
  String get taskProjectAnchor => 'یہ پروجیکٹ شروع کرنے کے لیے کوئی غیر مختص ٹاسک منتخب کریں۔';

  @override
  String get taskProjectName => 'پروجیکٹ کا نام';

  @override
  String get taskProjectMove => 'پروجیکٹ میں منتقل کریں';

  @override
  String get taskProjectError => 'پروجیکٹ اپڈیٹ نہیں ہو سکا۔ دوبارہ کوشش کریں۔';

  @override
  String get taskProjectLoadError => 'پروجیکٹس لوڈ نہیں ہو سکیں۔';

  @override
  String get taskProjectPartial => 'کچھ ٹاسک منتقل نہیں ہو سکے۔ چیک کریں کہ پروجیکٹ اور ٹاسک کا ہدف ایک ہی ہو۔';

  @override
  String get taskProjectArchived => 'آرکائیو شدہ';

  @override
  String get taskProjectMismatch => 'ایک ہی ہدف والا کھلا پروجیکٹ منتخب کریں۔';

  @override
  String taskProjectAuto(String name) {
    return '$name میں شامل کر دیا گیا';
  }

  @override
  String get taskProjectCreateFailed => 'نیا پروجیکٹ نہیں بن سکا۔ ممکن ہے اس ٹاسک کا پہلے سے کوئی پروجیکٹ موجود ہو۔';

  @override
  String get projectCreateAction => 'پروجیکٹ بنائیں';

  @override
  String get projectFirstTask => 'پہلا کام';

  @override
  String get projectChooseTask => 'موجودہ کام منتخب کریں';

  @override
  String get projectNoProjects => 'ابھی کوئی پروجیکٹ نہیں ہے';

  @override
  String get projectEmptyHint => 'متعلقہ کاموں کو ایک پروجیکٹ میں گروپ کریں تاکہ وہ ایک ساتھ رہیں۔';

  @override
  String get projectAlreadyExists => 'اس نام کا ایک پروجیکٹ پہلے سے موجود ہے۔';

  @override
  String get projectArchivedHint => 'کام شامل کرنے سے پہلے اس پروجیکٹ کو بحال کریں۔';

  @override
  String get projectSavedTaskRetry => 'کام محفوظ ہو گیا۔ پروجیکٹ بنانا مکمل کرنے کے لیے دوبارہ کوشش کریں۔';

  @override
  String get projectUseTask => 'اس کام کا استعمال کریں';

  @override
  String get projectChooseTitle => 'کام منتخب کریں';

  @override
  String get projectCreatedFeedback => 'پروجیکٹ بنا دیا گیا';

  @override
  String get taskProjectPickerTitle => 'پروجیکٹ';

  @override
  String get syncDetailsWaitingToUpload => 'اپ لوڈ کا انتظار';

  @override
  String get syncDetailsOnDeviceOnly => 'صرف ڈیوائس پر';

  @override
  String get dreamReportExplainer =>
      'Dream آپ کے اکاؤنٹ کو پس منظر میں مرتب رکھتا ہے۔ یہ آپ کی گفتگوؤں میں ٹائپو کی غلطیاں اور غلط سنے گئے نام درست کرتا ہے، ڈپلیکیٹس کو یکجا کرتا ہے، اور آپ جو باتیں کرتے ہیں انہیں یادوں اور تجویز کردہ کاموں میں بدل دیتا ہے۔';

  @override
  String get dreamReportPassExplainer =>
      'ہر رن ایک پاس ہے: گزشتہ پاس کے بعد آپ کے اکاؤنٹ میں جو کچھ بدلا ہے، اس کی ایک جانچ۔ Dream کی جانب سے کی گئی کسی بھی تبدیلی کو آپ حالیہ تبدیلیوں میں کالعدم کر سکتے ہیں۔';

  @override
  String get googleTasksDueDateOnly =>
      'آپ کے کام آپ کے Google Tasks اکاؤنٹ میں ہم وقت ہوتے ہیں۔ Google Tasks آخری تاریخ تو رکھتا ہے مگر وقت نہیں، اس لیے Omi کی اپنی یاد دہانیاں بھی آپ کو آپ کے مقرر کردہ وقت پر خبردار کرتی رہیں گی۔';

  @override
  String get phoneRecordingsPickerTitle => 'ڈیوائس پر ریکارڈنگز';

  @override
  String get phoneRecordingsPickerHint =>
      'کلاؤڈ پر ٹرانسکرائب کرنے کے لیے ریکارڈنگز منتخب کریں۔ آپ کی تصدیق سے پہلے کچھ بھی نہیں بھیجا جائے گا۔';

  @override
  String get phoneRecordingsSearch => 'دن یا وقت سے تلاش کریں';

  @override
  String get phoneRecordingFromOmi => 'Omi سے';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ریکارڈنگز منتخب ہیں',
      one: '1 ریکارڈنگ منتخب ہے',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return '$duration کلاؤڈ پر بھیجیں';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'کیا $count ریکارڈنگز کلاؤڈ پر بھیجی جائیں؟',
      one: 'کیا 1 ریکارڈنگ کلاؤڈ پر بھیجی جائے؟',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'محفوظ شدہ بات چیت کے بیک اپ';

  @override
  String get storageSavedBackupsSubtitle =>
      'آپ کی بات چیتیں پہلے ہی محفوظ ہیں۔ فون پر موجود یہ کاپیاں حذف کرنے سے جگہ خالی ہو جائے گی، لیکن ڈیوائس ٹرانسکرپشن سے چھوٹ جانے والے مختصر وقفے دوبارہ حاصل نہیں ہو سکتے۔';

  @override
  String get storageDeleteBackups => 'اس فون سے بیک اپ حذف کریں';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'کیا $duration بات چیت کے بیک اپ حذف کریں؟';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'آپ کی محفوظ شدہ بات چیتیں ویسے ہی رہیں گی۔ ڈیوائس ٹرانسکرپشن سے چھوٹ جانے والے مختصر وقفے اس کے بعد ان کاپیوں سے دوبارہ حاصل نہیں ہو سکتے۔ حذف کیے جانے کے دوران سنکنگ رک جائے گی۔';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'محفوظ شدہ بات چیت کے $duration بیک اپ بھی حذف ہو جائیں گے۔ ڈیوائس ٹرانسکرپشن سے چھوٹ جانے والے مختصر وقفے اس کے بعد دوبارہ حاصل نہیں ہو سکتے۔';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'کنکشن کی تاریخ دستیاب نہیں ہے';

  @override
  String get beeAudioKeyTitle => 'Bee آڈیو کلید';

  @override
  String get beeAudioKeyIntro =>
      'Bee فرم ویئر 0.6.1 اور اس کے بعد کے ورژن آڈیو کو انکرپٹ کرتے ہیں۔ Omi آپ کے بریسلیٹ کی کلید سے اسی فون پر اسے ڈیکرپٹ کرتا ہے۔ جس بریسلیٹ میں پہلے سے کلید ہو وہ نئی کلید قبول نہیں کرتا، اس لیے Omi کو وہی کلید چاہیے جو وہ پہلے سے استعمال کر رہا ہے۔ اسے اپنے Bee لاگ ان سے حاصل کریں، یا اگر آپ کے پاس ہے تو پیسٹ کریں۔ کلید صرف ایک بار حاصل کرنی ہوتی ہے اور اس کے بعد دوبارہ استعمال ہوتی ہے۔';

  @override
  String get beeAudioKeyStoredNone => 'اس بریسلیٹ کے لیے کوئی کلید محفوظ نہیں ہے';

  @override
  String get beeAudioKeyStoredToken => 'محفوظ: مکمل Bee کلید ٹوکن';

  @override
  String get beeAudioKeyStoredBareKey => 'محفوظ: 16 بائٹ آڈیو کلید';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'آخری کنکشن: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'اپنے Bee لاگ ان سے کلید حاصل کریں';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi وہی درخواستیں بھیجتا ہے جو Bee ایپ بھیجتی ہے۔ اپنا سیشن ٹوکن (Bee ایپ کی کسی درخواست کا x-bee-token ہیڈر) اور ریکوری پاس فریز پیسٹ کریں، یا اسی درخواست کی x-bee-proof اور x-bee-secret قدریں دیں۔ یہ صرف Bee کے سرورز پر جاتی ہیں اور محفوظ نہیں کی جاتیں۔ صرف حاصل کی گئی کلید اس فون کے محفوظ اسٹوریج میں رکھی جاتی ہے۔';

  @override
  String get beeAudioKeyConnectFirst => 'پہلے بریسلیٹ کو کنیکٹ کریں تاکہ Omi اس کی ڈیوائس آئی ڈی پڑھ سکے۔';

  @override
  String get beeAudioKeySessionTokenLabel => 'سیشن ٹوکن (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'ریکوری پاس فریز';

  @override
  String get beeAudioKeyOrProofSecret => 'یا، پاس فریز کے بجائے:';

  @override
  String get beeAudioKeyProofLabel => 'ثبوت (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'خفیہ قدر (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'کلید حاصل کریں';

  @override
  String get beeAudioKeyFetching => 'حاصل کیا جا رہا ہے...';

  @override
  String get beeAudioKeyPasteTitle => 'پہلے سے موجود کلید پیسٹ کریں';

  @override
  String get beeAudioKeyPasteBody =>
      '16 بائٹ آڈیو کلید یا مکمل 108 بائٹ Bee کلید ٹوکن hex یا base64 کی صورت میں پیسٹ کریں۔ مکمل کلید انسٹال فریم بھی چلے گا، شروع کا 18 C0 خود بخود ہٹا دیا جاتا ہے۔';

  @override
  String get beeAudioKeyPasteLabel => 'کلید یا کلید ٹوکن';

  @override
  String get beeAudioKeyInvalid => 'hex یا base64 کی صورت میں 16 بائٹ کلید یا 108 بائٹ Bee کلید ٹوکن درکار ہے۔';

  @override
  String get beeAudioKeyWrongBracelet => 'یہ کلید ٹوکن کسی دوسرے بریسلیٹ کے لیے جاری کیا گیا تھا۔';

  @override
  String get beeAudioKeySave => 'کلید محفوظ کریں';

  @override
  String get beeAudioKeyReplace => 'کلید تبدیل کریں';

  @override
  String get beeAudioKeyCopy => 'کلید کاپی کریں';

  @override
  String get beeAudioKeyRemove => 'کلید ہٹائیں';

  @override
  String get beeAudioKeyRemoveTitle => 'Bee آڈیو کلید ہٹائیں؟';

  @override
  String get beeAudioKeyRemoveBody =>
      'جب تک آپ کلید دوبارہ شامل نہیں کرتے، Omi اس بریسلیٹ کا آڈیو ڈیکرپٹ نہیں کر سکے گا۔ بریسلیٹ پر موجود کلید تبدیل نہیں ہوتی۔ اگر آپ کلید رکھنا چاہتے ہیں تو پہلے اسے کاپی کر لیں۔';

  @override
  String get beeAudioKeySaved =>
      'کلید محفوظ ہو گئی۔ اسے استعمال کرنے کے لیے بریسلیٹ کو ڈس کنیکٹ کر کے دوبارہ کنیکٹ کریں۔';

  @override
  String get beeAudioKeyCopied => 'کلید کاپی ہو گئی۔ اسے کسی نجی جگہ پر رکھیں۔';

  @override
  String get beeAudioKeySaveFailed => 'کلید محفوظ نہیں ہو سکی۔';

  @override
  String get beeAudioKeyFetchFailed => 'کلید حاصل نہیں ہو سکی۔ دوبارہ کوشش کریں۔';

  @override
  String get beeFetchSessionRejected => 'Bee نے سیشن ٹوکن قبول نہیں کیا۔ نیا ٹوکن کاپی کریں اور دوبارہ کوشش کریں۔';

  @override
  String get beeFetchRecoveryNotFound => 'Bee نے اس اکاؤنٹ کے لیے کوئی ریکوری کلید واپس نہیں کی۔';

  @override
  String get beeFetchWrongPassphrase => 'ریکوری پاس فریز میل نہیں کھایا۔ الفاظ چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get beeFetchCredentialsRejected => 'Bee نے ثبوت اور خفیہ قدر قبول نہیں کی۔';

  @override
  String get beeFetchUnreadableResponse => 'Bee کے جواب میں اس بریسلیٹ کے لیے کلید ٹوکن نہیں تھا۔';

  @override
  String get beeFetchNetwork => 'Bee کے سرورز تک رسائی نہیں ہو سکی۔ اپنا کنکشن چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get beeFetchServerError => 'Bee کے سرور نے خرابی لوٹائی۔ بعد میں دوبارہ کوشش کریں۔';

  @override
  String get beeEncryptionReady => 'انکرپٹڈ آڈیو کام کر رہا ہے۔';

  @override
  String get beeEncryptionAwaitingAudio => 'کلید سیٹ ہو گئی۔ تصدیق کے لیے بریسلیٹ سے آڈیو کا انتظار ہے۔';

  @override
  String get beeEncryptionOpus => 'بریسلیٹ Opus آڈیو بھیجتا ہے، جسے Omi ابھی Bee سے ڈی کوڈ نہیں کرتا۔';

  @override
  String get beeEncryptionNoSecureIds => 'بریسلیٹ نے محفوظ آئی ڈی کی درخواست کا جواب نہیں دیا۔';

  @override
  String get beeEncryptionSealedNoKey =>
      'بریسلیٹ میں پہلے سے کلید موجود ہے۔ اسے یہاں حاصل کریں یا پیسٹ کریں، پھر دوبارہ کنیکٹ کریں۔';

  @override
  String get beeEncryptionNeedsFullToken =>
      'بریسلیٹ میں ابھی کوئی کلید نہیں ہے اور اسے مکمل 108 بائٹ Bee کلید ٹوکن درکار ہے۔ اسے اپنے Bee لاگ ان سے حاصل کریں۔';

  @override
  String get beeEncryptionInstallNoReply => 'بریسلیٹ نے کلید انسٹال کا جواب نہیں دیا۔';

  @override
  String get beeEncryptionInstallRejected => 'بریسلیٹ نے کلید ٹوکن مسترد کر دیا۔';

  @override
  String get beeEncryptionNoSessionNonce => 'بریسلیٹ نے سیشن nonce نہیں بھیجا۔';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'آڈیو آ رہا ہے لیکن ڈیکرپٹ نہیں ہو رہا۔ محفوظ کلید غالباً اس بریسلیٹ کی نہیں ہے۔';

  @override
  String get beeEncryptionSetupFailed => 'انکرپٹڈ آڈیو کا سیٹ اپ ناکام رہا۔ دوبارہ کوشش کرنے کے لیے دوبارہ کنیکٹ کریں۔';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'آپ کا $name فرم ویئر v$version پر چل رہا ہے، جو اس کے آڈیو کو انکرپٹ کرتا ہے۔\n\nبریسلیٹ کی آڈیو کلید ملنے کے بعد Omi اسے ڈی کوڈ کر سکتا ہے: ڈیوائس کی ترتیبات کھولیں، Bee آڈیو کلید پر ٹیپ کریں، اپنے Bee لاگ ان سے کلید حاصل کریں یا پہلے سے موجود کلید پیسٹ کریں، پھر دوبارہ کنیکٹ کریں۔\n\nجب تک کلید شامل نہیں کی جاتی، اس فرم ویئر کے ساتھ آڈیو ریکارڈنگ کام نہیں کرے گی۔';
  }

  @override
  String get beeAudioKeyCopyTitle => 'کلید کاپی کریں؟';

  @override
  String get beeAudioKeyCopyBody =>
      'جس کسی کے پاس یہ کلید ہو وہ آپ کے بریسلیٹ کا آڈیو ڈیکرپٹ کر سکتا ہے، اور دوسری ایپس کلپ بورڈ پڑھ سکتی ہیں۔ اسے فوراً کسی نجی جگہ پر پیسٹ کریں۔ Omi ایک منٹ بعد کلپ بورڈ صاف کر دیتا ہے۔';

  @override
  String get restoreNoPlanHint =>
      'کوئی فعال پلان نہیں ملا۔ کیا آپ کی خریداری میں Pro شامل تھا؟ لنک یا کوڈ کے لیے اپنا آرڈر ای میل دیکھیں۔';

  @override
  String get restoreEnterCode => 'کوڈ درج کریں';

  @override
  String get shopifyClaimUsed => 'یہ آفر پہلے ہی حاصل کر لی گئی ہے۔';

  @override
  String get shopifyClaimHasPlan => 'آپ کے پاس پہلے ہی ایک فعال پلان ہے۔';

  @override
  String get shopifyClaimRevoked => 'یہ آفر اب دستیاب نہیں ہے۔';

  @override
  String get shopifyClaimInvalid => 'یہ لنک درست نہیں ہے۔ اصل لنک کے لیے اپنا آرڈر ای میل دیکھیں۔';

  @override
  String get shopifyClaimFailed => 'Omi Pro حاصل نہیں ہو سکا۔ براہ کرم دوبارہ کوشش کریں۔';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro $date تک فعال ہے۔';
  }

  @override
  String get playRestoreOtherSignInTitle => 'ہمیں آپ کا Omi Pro مل گیا';

  @override
  String get playRestoreUnavailableTitle => 'بحالی مکمل نہیں ہو سکی';

  @override
  String get summaryReadingTranscript => 'ٹرانسکرپٹ پڑھا جا رہا ہے…';

  @override
  String get summaryGeneratingTitle => 'عنوان تیار کیا جا رہا ہے…';

  @override
  String get summarySafeToLeave => 'پس منظر میں چل رہا ہے · چھوڑ جانا محفوظ ہے';

  @override
  String get summaryStageTranscriptReady => 'ٹرانسکرپٹ تیار ہے';

  @override
  String get summaryStageTitleAndActionItems => 'عنوان & ایکشن آئٹمز';

  @override
  String get freePlanPhoneOnlyDesc =>
      'آپ کا مفت پلان آپ کے فون پر ہی ٹرانسکرپٹ بناتا ہے۔ کلاؤڈ پر ٹرانسکرپٹ بنانے کے لیے اپ گریڈ کریں۔';

  @override
  String get cloudHeldAudioBodyFree =>
      'ہر کلک اس ماہ کے منٹ استعمال کر کے ایک ریکارڈنگ کو بغیر خلاصے کے ٹرانسکرپٹ میں بدل دیتا ہے۔';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'یہ آڈیو محفوظ کردہ بات چیت سے تعلق رکھتا ہے، اس لیے آپ کا فون اسے ٹرانسکرپٹ نہیں بنا سکتا۔ کلاؤڈ ٹرانسکرپشن کے لیے Omi Pro میں اپ گریڈ کریں۔';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'آپ کا فون چارجنگ کے دوران $freeAmount مفت ٹرانسکرپٹ بنا دیتا ہے۔ باقی $linkedAmount محفوظ کردہ بات چیت سے تعلق رکھتا ہے اور اس کے لیے Omi Pro درکار ہے۔';
  }

  @override
  String get continueOnThisPhone => 'اس فون پر جاری رکھیں';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'کلاؤڈ ٹرانسکرپشن $date کو ختم ہو جائے گی';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'کلاؤڈ ٹرانسکرپشن $date تک';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Omi Pro کے ساتھ فوری کلاؤڈ ٹرانسکرپٹس برقرار رکھیں۔ بصورت دیگر Omi غیر محدود مفت ڈیوائس پر ٹرانسکرپشن پر سوئچ ہو جائے گا — آپ کا فون چارج ہوتے وقت رات بھر خودبخود، یا کسی بھی وقت طلب پر (بیٹری استعمال کرتا ہے)۔';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'یہ فون ڈیوائس پر ٹرانسکرپٹ نہیں بنا سکتا۔ $date کے بعد بھی ٹرانسکرپٹ جاری رکھنے کے لیے Omi Pro میں اپ گریڈ کریں۔';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'یہ فون ٹرانسکرپٹ کیوں نہیں بنا سکتا';

  @override
  String get phoneHelpAndroid17Body =>
      'کریش سے بچانے کے لیے Android 17 پر آف لائن ٹرانسکرپشن عارضی طور پر روک دیا گیا ہے۔ آپ کی ریکارڈنگز آپ کے فون پر محفوظ طریقے سے رہتی ہیں — یا فوری کلاؤڈ ٹرانسکرپشن کے لیے Omi Pro میں اپ گریڈ کریں۔';

  @override
  String get phoneHelpProcessorBody =>
      'ڈیوائس پر ٹرانسکرپشن کے لیے سپورٹڈ 64-bit فون پروسیسر درکار ہے۔ آپ کی ریکارڈنگز آپ کے فون پر محفوظ طریقے سے رہتی ہیں — یا فوری کلاؤڈ ٹرانسکرپشن کے لیے Omi Pro میں اپ گریڈ کریں۔';

  @override
  String get phoneHelpUnavailableBody =>
      'ڈیوائس پر ٹرانسکرپشن اس فون یا اس زبان کے لیے ابھی دستیاب نہیں۔ آپ کی ریکارڈنگز آپ کے فون پر محفوظ طریقے سے رہتی ہیں — یا فوری کلاؤڈ ٹرانسکرپشن کے لیے Omi Pro میں اپ گریڈ کریں۔';

  @override
  String get phoneHelpLinkedTitle => 'آپ کا فون یہ ٹرانسکرپٹ کیوں نہیں بنا سکتا';

  @override
  String get phoneHelpLinkedBody =>
      'یہ آڈیو کلاؤڈ میں پہلے سے محفوظ بات چیت کی اضافی گفتگو ہے۔ اسے آپ کے فون پر ٹرانسکرپٹ بنانے سے ڈپلیکیٹ بات چیت بن جائیں گی۔ اسے خودکار طور پر اپنی محفوظ کردہ بات چیت میں ضم کرنے کے لیے Omi Pro میں اپ گریڈ کریں۔';

  @override
  String get phoneHelpHowTitle => 'فون پر ٹرانسکرپشن کیسے کام کرتی ہے';

  @override
  String get phoneHelpChargingTitle => 'چارجنگ کے دوران رات بھر مفت';

  @override
  String get phoneHelpChargingBody =>
      'Omi فون چارج ہوتے وقت رکھی گئی ریکارڈنگز خودبخود ٹرانسکرپٹ بنا دیتا ہے (اسپیچ ماڈل ڈاؤن لوڈ کرنے کے لیے ایک بار Wi-Fi درکار ہے)۔';

  @override
  String get phoneHelpOnDemandTitle => 'کسی بھی وقت، طلب پر';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'فوری پروسیس کرنے کے لیے $button پر ٹیپ کریں (بیٹری استعمال کرتا ہے)۔';
  }

  @override
  String get phoneHelpProTitle => 'Omi Pro کے ساتھ فوری';

  @override
  String get phoneHelpProBody =>
      'چارجر کا انتظار کیے بغیر ریئل ٹائم کلاؤڈ ٹرانسکرپٹس اور اسپیکر لیبلز کے لیے اپ گریڈ کریں۔';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name نے ابھی وائس سیٹ اپ نہیں کیا۔ یہ پرامپٹ کاپی کریں اور $name کو پیسٹ کریں تاکہ وہ آپ کے پینڈنٹ کے بٹن کا جواب دے سکے۔';
  }

  @override
  String get leadAgentCopySetupPrompt => 'وائس سیٹ اپ پروپٹ کاپی کریں';

  @override
  String leadAgentSentTo(String name) {
    return '$name کو بھیجا گیا';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return '$name کو بھیجا گیا · ڈیلیور ہو گیا';
  }

  @override
  String leadAgentSentQueued(String name) {
    return '$name کو بھیجا گیا · قطار میں';
  }

  @override
  String get personaSourcesTitle => 'اپنے پرسونا کو نجی ڈیٹا استعمال کرنے دیں؟';

  @override
  String get personaSourcesPublishTitle => 'اپنے پرسونا کو عوامی بنائیں؟';

  @override
  String personaSourcesPublicBody(String name) {
    return '“$name” عوامی ہے۔ جو لوگ اس سے چیٹ کرتے ہیں وہ اس کے استعمال کردہ کسی بھی چیز سے سیکھ سکتے ہیں۔';
  }

  @override
  String get personaSourcesNow => 'اس وقت اس میں آپ کی نجی یادیں اور حالیہ گفتگیاں بھی شامل ہو سکتی ہیں۔';

  @override
  String personaSourcesPublishBody(String name) {
    return '“$name” کے عوامی ہونے کے بعد، جو لوگ اس سے چیٹ کرتے ہیں وہ اس کے استعمال کردہ کسی بھی چیز سے سیکھ سکتے ہیں۔ آپ خود منتخب کریں کہ وہ کیا ہو۔';
  }

  @override
  String get personaSourcesPublicOnly => 'صرف عوامی ڈیٹا استعمال کریں';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'صرف وہی یادیں جو عوامی مقرر کی گئی ہیں اور آپ کے منسلکہ X پوسٹس۔ Omi آپ کے پرسونا اور اس کی تفصیل کو اس کے مطابق دوبارہ لکھ دے گا۔';

  @override
  String get personaSourcesAllow => 'نجی ڈیٹا کی اجازت دیں';

  @override
  String get personaSourcesAllowDetail =>
      'نیز آپ کی نجی یادیں اور حالیہ گفتگیاں۔ دوسرے لوگ جان سکتے ہیں کہ ان میں کیا ہے۔';

  @override
  String get personaSourcesLater =>
      'آپ کے انتخاب تک کچھ نہیں بدلے گا۔ آپ ترتیبات میں، ڈیٹا اور پرائیویسی کے تحت اس کا جواب دے سکتے ہیں یا اسے بدل سکتے ہیں۔';

  @override
  String get personaSourcesChangeLater => 'آپ یہ بعد میں ترتیبات میں، ڈیٹا اور پرائیویسی کے تحت بدل سکتے ہیں۔';

  @override
  String get personaSourcesSavedPublicOnly => 'محفوظ ہو گیا۔ Omi آپ کے پرسونا کو دوبارہ لکھ رہا ہے۔';

  @override
  String get personaSourcesSavedAllowed => 'محفوظ ہو گیا۔ آپ کا پرسونا نجی ڈیٹا استعمال کر سکتا ہے۔';

  @override
  String get personaSourcesSetting => 'عوامی پرسونا';

  @override
  String get personaSourcesSettingDetail => 'لوگ آپ کے پرسونا سے کیا سیکھ سکتے ہیں';

  @override
  String get personaSourcesStatePublicOnly => 'صرف عوامی یادوں اور X پوسٹس کو استعمال کرتا ہے';

  @override
  String get personaSourcesStateAllowed => 'نجی یادوں اور گفتگوؤں کو استعمال کر سکتا ہے';

  @override
  String get personaSourcesStateUnanswered => 'ابھی منتخب نہیں کیا گیا۔ حالیہ گفتگوؤں کو استعمال کر سکتا ہے';

  @override
  String get freshNoOmiGetOne => 'Omi نہیں ہے؟ ابھی حاصل کریں';

  @override
  String get freshKickerPrivacy => 'رازداری';

  @override
  String get freshDataEncrypted => 'انکرپٹڈ';

  @override
  String get freshDataEncryptedDetail => 'بھیجتے وقت بھی اور محفوظ حالت میں بھی';

  @override
  String get freshDataOpenSource => 'اوپن سورس';

  @override
  String get freshDataOpenSourceDetail => 'کوئی بھی دیکھ سکتا ہے کہ یہ کیا کرتا ہے';

  @override
  String get freshDataDelete => 'کبھی بھی حذف کریں';

  @override
  String get freshDataDeleteDetail => 'کوئی بھی بات چیت، یا اپنا سارا ڈیٹا';

  @override
  String get freshKickerImportant => 'اہم';

  @override
  String get freshPermissionsTitle => 'اطلاعات اور مقام آن کریں';

  @override
  String get freshPermissionsNoteIphone => 'آپ کا iPhone ہر ایک کے لیے الگ پوچھے گا۔';

  @override
  String get freshPermissionsNotePhone => 'آپ کا فون ہر ایک کے لیے الگ پوچھے گا۔';

  @override
  String get freshSampleNotification => 'Sam سے بات چیت: 3 اگلے کام';

  @override
  String get freshSamplePlace => 'Sam کے ساتھ کافی';

  @override
  String get freshSamplePlaceDetail => 'شہر کا مرکز · صبح 10:30';

  @override
  String get freshNotificationsOffTitle => 'اطلاعات بند ہیں';

  @override
  String get freshNotificationsOffBody => 'خلاصے یا کام تیار ہونے پر آپ کو اطلاع نہیں ملے گی۔';

  @override
  String get freshLocationOffTitle => 'مقام بند ہے';

  @override
  String get freshLocationOffBody => 'یہ نظر نہیں آئے گا کہ آپ کی بات چیت کہاں ہوئی۔';

  @override
  String get freshTurnOnInSettings => 'ترتیبات میں آن کریں';

  @override
  String get freshContinueWithout => 'پھر بھی جاری رکھیں';

  @override
  String get freshMoreLanguages => 'مزید زبانیں';

  @override
  String get freshRedLightReady => 'سرخ روشنی کا مطلب ہے کہ یہ جڑنے کے لیے تیار ہے۔';

  @override
  String get freshKickerTour => 'تعارف';

  @override
  String get freshTourBody => 'خود آزما کر سیکھیں۔ تقریباً 2 منٹ۔';

  @override
  String get freshKickerAsk => 'پوچھیں';

  @override
  String get freshAskTitle => 'Omi آپ کے سوالوں کے جواب دے سکتا ہے';

  @override
  String get freshOneShortPress => 'ایک بار ہلکا سا دبائیں';

  @override
  String get freshAskOutLoud => 'کچھ بھی بول کر پوچھیں';

  @override
  String get freshPressAgain => 'بات ختم ہونے پر بٹن دوبارہ دبائیں';

  @override
  String get freshVoiceOffDetail => 'جوابات اسکرین پر ہی رہتے ہیں';

  @override
  String get freshVoiceHeadphonesDetail => 'نجی، صرف آپ کے کانوں میں';

  @override
  String get freshVoiceAlwaysDetail => 'ہیڈ فون نہ ہوں تو فون کا اسپیکر';

  @override
  String get freshKickerPower => 'آن اور آف';

  @override
  String get freshTurnOffTitle => 'اپنے Omi کو آف کریں';

  @override
  String get freshTurnOffDetail => 'روشنی بجھ جاتی ہے اور Omi بند ہو جاتا ہے';

  @override
  String get freshTurnOnTitle => 'اپنے Omi کو دوبارہ آن کریں';

  @override
  String get freshTurnOnPress => 'بٹن ایک بار دبائیں';

  @override
  String get freshTurnOnDetail => 'Omi وائبریٹ کرتا ہے اور دوبارہ ریکارڈنگ شروع کرتا ہے';

  @override
  String get freshLightBlue => 'نیلی';

  @override
  String get freshLightRed => 'سرخ';

  @override
  String get freshLightNone => 'کوئی روشنی نہیں';

  @override
  String get freshLightReady => 'جڑنے کے لیے تیار';

  @override
  String get freshDoubleTapTitle => 'منتخب کریں کہ ڈبل ٹیپ سے کیا ہو';

  @override
  String get freshMuteDetail => 'جب رازداری چاہیں تو ریکارڈنگ روک دیں';

  @override
  String get freshEndDetail => 'اسے محفوظ کریں اور نئی شروع کریں';

  @override
  String get freshStarDetail => 'اسے اہم کے طور پر نشان زد کریں';

  @override
  String get freshAskSummary => 'دبائیں، بولیں، دوبارہ دبائیں';

  @override
  String get freshVoiceAnswers => 'آواز میں جوابات';

  @override
  String get freshHoldButton => 'بٹن دبائے رکھیں';

  @override
  String get freshReplay => 'یہ تعارف ترتیبات میں کبھی بھی دوبارہ دیکھیں۔';

  @override
  String get freshKickerFirstRecording => 'پہلی ریکارڈنگ';

  @override
  String get freshWorkTitle => 'آپ کیا کام کرتے ہیں؟';

  @override
  String get freshWorkFounder => 'بانی';

  @override
  String get freshWorkManager => 'مینیجر';

  @override
  String get freshWorkEngineer => 'انجینئر';

  @override
  String get freshWhyTitle => 'Omi کیوں؟';

  @override
  String get freshChooseAny => 'ایک یا زیادہ منتخب کریں';

  @override
  String get freshWhyMeetings => 'میٹنگز';

  @override
  String get freshWhyStudying => 'پڑھائی';

  @override
  String get freshKickerOneQuestion => 'ایک سوال';

  @override
  String get freshKickerAiTools => 'AI ٹولز';

  @override
  String get freshAiToolsTitle => 'اپنے AI کو کان دیں';

  @override
  String freshAiToolsConnect(String app) {
    return '$app کو جوڑیں';
  }

  @override
  String get freshKickerAlmostThere => 'بس تھوڑا سا باقی ہے';

  @override
  String get freshUseOnMac => 'اپنے Mac پر Omi استعمال کریں';

  @override
  String get freshWhileYouWait => 'جب تک آپ انتظار کریں';

  @override
  String get freshTrialReminder => 'آپ کا ٹرائل ختم ہونے سے پہلے ہم آپ کو یاد دلائیں گے۔';

  @override
  String get doubleTapAskOmi => 'Omi سے پوچھیں (سنگل ٹیپ آف)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'خلاصہ بدل گیا ہے، اس لیے آپ کی ترمیم محفوظ نہیں ہوئی۔ اپنا متن دیکھنے کے لیے خلاصے پر دو بار ٹیپ کریں۔';

  @override
  String taskAppNotDefault(String appName) {
    return 'آپ کا انتخاب محفوظ ہو گیا ہے، لیکن $appName کو ابھی آپ کے کام نہیں مل رہے۔';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName نے اپ ڈیٹ مکمل ہونے کی تصدیق نہیں کی۔ تھوڑا انتظار کریں، پھر اس کا ورژن چیک کرنے کے لیے دوبارہ کوشش کریں۔';
  }

  @override
  String get omiStillPaused => 'Omi ابھی تک رکا ہوا ہے';

  @override
  String get phoneCallNumberInvalid => 'یہ فون نمبر درست نہیں لگ رہا۔ اسے چیک کریں یا ملکی کوڈ شامل کریں۔';

  @override
  String get planChangedNowMessage => 'آپ کا نیا پلان اب فعال ہے۔';

  @override
  String get planChangedAfterTrialMessage =>
      'آپ کی مفت آزمائش جاری رہے گی۔ آپ کا نیا پلان اس کے ختم ہونے پر شروع ہو گا۔';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'تبدیلی شیڈول ہو گئی! آپ کا سالانہ پلان آپ کے بلنگ دور کے اختتام تک جاری رہے گا، پھر خود بخود ماہانہ میں تبدیل ہو جائے گا۔';

  @override
  String get transcriptLineChanged => 'آپ کی تدوین کے دوران یہ سطر بدل گئی۔ اسے درست کرنے کے لیے دوبارہ کھولیں۔';

  @override
  String get aiGenIconFailedSendAgain =>
      'آپ کی ایپ تیار ہے، لیکن اس کا آئیکن نہیں بن سکا۔ صرف آئیکن دوبارہ بنانے کے لیے اپنا پرامپٹ دوبارہ بھیجیں۔';

  @override
  String get summaryTranscriptionFailedTitle => 'ٹرانسکرائب نہیں ہو سکا';

  @override
  String get tasksLoadFailed => 'آپ کے کام لوڈ نہیں ہو سکے۔';

  @override
  String get couldNotLoadTask => 'یہ کام لوڈ نہیں ہو سکا';

  @override
  String get homeLockedProcess => 'پروسیس کرنے کے لیے ٹیپ کریں';

  @override
  String get processingLimitReached => 'ماہانہ حد مکمل ہو گئی';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'کیا $count ریکارڈنگ پروسیس کریں؟',
      one: 'کیا $count ریکارڈنگ پروسیس کریں؟',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'تقریباً $count منٹ',
      one: 'تقریباً $count منٹ',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'تقریباً $hours گھنٹے',
      one: 'تقریباً $hours گھنٹے',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'آواز کا انتظار';

  @override
  String get agentHandoffNotDelivered => 'نہیں پہنچا';

  @override
  String get agentHandoffUnconfirmedTitle => 'تصدیق نہیں ہوئی';

  @override
  String agentHandoffUnconfirmed(String name) {
    return 'ہو سکتا ہے $name کو یہ پہلے ہی مل چکا ہو۔ دوبارہ کہنے سے پہلے $name دیکھ لیں۔';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name اپنی حد تک پہنچ گیا ہے';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name منسلک نہیں ہے';
  }

  @override
  String get agentHandoffDeclined => 'نہیں بھیجا گیا۔ Omi یہ خود نہیں کر سکتا۔';

  @override
  String get agentHandoffEarlierMessages => 'حالیہ چیٹ پیغامات بھی ساتھ جائیں گے۔';

  @override
  String get agentHandoffIncluded => 'بعد کی ایک درخواست میں شامل کیا گیا۔';

  @override
  String get agentHandoffAsksOnce => 'اگلی بار Omi فوراً بھیج دے گا، ضرورت ہو تو حالیہ پیغامات کے ساتھ۔';

  @override
  String agentHandoffTakesButton(String name) {
    return 'Omi کی جگہ $name آپ کے پینڈنٹ کے بٹن کا بھی جواب دے گا۔ آپ اسے انضمام میں تبدیل کر سکتے ہیں۔';
  }

  @override
  String get pendantButtonTitle => 'پینڈنٹ کا بٹن';

  @override
  String get pendantButtonOmiDetail => 'آپ کے پینڈنٹ کے بٹن کا جواب دیتا ہے';

  @override
  String pendantButtonPressOnce(String name) {
    return '$name سے بات کرنے کے لیے ایک بار دبائیں';
  }

  @override
  String get pendantButtonNeedsSetup => 'وائس سیٹ اپ درکار ہے';

  @override
  String get pendantButtonSendTest => 'ٹیسٹ بھیجیں';

  @override
  String get pendantButtonTestDelivered => 'ڈیلیور ہو گیا';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return '$latencyMs ms میں ڈیلیور ہو گیا';
  }

  @override
  String get pendantButtonTestNotConfigured => 'وائس اِن باکس ابھی ترتیب نہیں دیا گیا';

  @override
  String get pendantButtonTestNotListening => 'ایجنٹ اس وقت سن نہیں رہا';

  @override
  String get pendantButtonTestWakeUnavailable => 'ایجنٹ کو جگانے کی سروس دستیاب نہیں — دوبارہ کوشش کریں';

  @override
  String get pendantButtonTestTimeout => 'Webhook کا انتظار کرتے ہوئے وقت ختم ہو گیا';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL مسترد کر دیا گیا';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook نے $code واپس کیا';
  }

  @override
  String get pendantButtonTestRateLimited => 'بہت زیادہ ٹیسٹ۔ ایک منٹ انتظار کریں اور دوبارہ کوشش کریں۔';

  @override
  String get pendantButtonTestFailed => 'ٹیسٹ بھیجا نہیں جا سکا۔ دوبارہ کوشش کریں۔';

  @override
  String get updatePaymentMethod => 'ادائیگی کا طریقہ اپڈیٹ کریں';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'تصدیق شدہ بیک اپ کے بغیر آڈیو ($duration) مستقل طور پر کھو سکتی ہے۔';
  }

  @override
  String get exportIncomplete => 'Omi آپ کا تمام ڈیٹا شامل نہیں کر سکا۔ کوئی فائل شیئر نہیں کی گئی۔';

  @override
  String get exportSaveFailed =>
      'ایکسپورٹ اس ڈیوائس پر محفوظ نہیں ہو سکا۔ دستیاب اسٹوریج چیک کریں اور براہ کرم دوبارہ کوشش کریں۔';

  @override
  String get syncInvalidFile => 'Omi اس فارمیٹ کی فائل اپ لوڈ نہیں کر سکا۔ مدد کے لیے سپورٹ سے رابطہ کریں۔';

  @override
  String get transcriptReadUnavailable => 'ہم اس ٹرانسکرپٹ کو فی الحال لوڈ نہیں کر سکتے۔';

  @override
  String get connectDotStepPaste => 'کاپی کیا گیا پیغام اپنے Dot میں پیسٹ کریں';

  @override
  String get connectDotSetUp => 'Dot میں سیٹ اپ کریں';

  @override
  String homeOfflineUpdated(String time) {
    return 'آفلائن · $time کو اپ ڈیٹ ہوا';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'تازہ کاری نہیں ہو سکی · $time کو اپ ڈیٹ ہوا';
  }

  @override
  String homeLastUpdated(String time) {
    return 'آخری اپ ڈیٹ $time';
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
  String get batteryAfterFirstCharge => 'پہلی چارجنگ کے بعد بیٹری دکھائی دے گی (~20–30 منٹ)';

  @override
  String get batteryChargingFirstReading => 'بیٹری چارج ہو رہی ہے · ریڈنگ ~20–30 منٹ میں';

  @override
  String get batteryFirstChargeFullLabel => 'مکمل چارج';

  @override
  String get batteryFirstChargeFullValue => 'تقریباً 45–60 منٹ';

  @override
  String get batteryFirstChargeReliableLabel => 'قابل اعتماد ریڈنگ';

  @override
  String get batteryFirstChargeReliableValue => 'چارجر پر تقریباً 20–30 منٹ';

  @override
  String get batteryFirstChargeSheetBody =>
      'آپ کے Omi کی بیٹری کا فیصد پہلی چارجنگ کے بعد قابل اعتماد ہو جاتا ہے۔ اس سے پہلے ہم اسے چھپا لیتے ہیں تاکہ آپ کو غلط نمبر نہ دکھے۔';

  @override
  String get batteryFirstChargeSheetTitle => 'بیٹری ریڈنگ';

  @override
  String get batteryFirstChargeUnplugTip =>
      'چارجنگ کے دوران ریڈنگ چھپی رہ سکتی ہے، جب تک کہ آپ Omi کو کچھ دیر کے لیے چارجر سے اتار نہ لیں۔';

  @override
  String get pairingEmptyBlue => 'نیلی روشنی؟ Omi کو اپنے دوسرے فون سے ڈس کنیکٹ کریں۔';

  @override
  String get pairingEmptyRed => 'مستقل یا جھلملاتی سرخ روشنی؟ Omi کو اپنے iPhone کے قریب رکھیں۔';

  @override
  String get pairingEmptyWake => 'کوئی روشنی نہیں؟ Omi کا بٹن ایک بار دبائیں۔ اب بھی بند ہے؟ چارج کریں۔';

  @override
  String get useLocationInChat => 'چیٹ میں لوکیشن استعمال کریں';

  @override
  String get useLocationInChatDesc =>
      'موسم اور قریبی جگہوں جیسے مقامی جوابات کے لیے اپنی لوکیشن Omi چیٹ اور ویب سرچ کے ساتھ شیئر کریں۔';

  @override
  String get pairingTurnBluetoothOn => 'بلوٹوتھ آن کریں';

  @override
  String get pairingAndroidBluetoothOff => 'بلوٹوتھ بند ہے۔ اپنا Omi تلاش کرنے کے لیے اسے آن کریں۔';

  @override
  String get pairingBluetoothWaiting => 'بلوٹوتھ تیار ہوتے ہی Omi تلاش شروع کر دے گا۔';

  @override
  String get pairingBluetoothUnavailable => 'اپنے فون کی بلوٹوتھ ترتیبات چیک کریں اور دوبارہ کوشش کریں۔';

  @override
  String get pairingNearbyDevices => 'قریبی ڈیوائسز کی اجازت دیں';

  @override
  String get pairingNearbyReason => 'آپ کے ویئر ایبل کو تلاش کرنے اور اس سے جڑنے کے لیے Omi کو اس اجازت کی ضرورت ہے۔';

  @override
  String get pairingLocationReason => 'اپنا Omi تلاش کرنے کے لیے Android کے اس ورژن کو لوکیشن تک رسائی کی ضرورت ہے۔';

  @override
  String get pairingNearbySettings => 'ترتیبات میں اجازتیں پر ٹیپ کریں اور Omi کے لیے قریبی ڈیوائسز کی اجازت دیں۔';

  @override
  String get pairingLocationSettings =>
      'ترتیبات میں اجازتیں پر ٹیپ کریں اور ایپ استعمال کرتے وقت Omi کے لیے لوکیشن کی اجازت دیں۔';

  @override
  String get pairingBluetoothOffTitle => 'بلوٹوتھ آن کریں';

  @override
  String get pairingBluetoothWaitingTitle => 'بلوٹوتھ کا انتظار';

  @override
  String get pairingBluetoothUnavailableTitle => 'بلوٹوتھ دستیاب نہیں';

  @override
  String get setupGetOmiDevice => 'Omi حاصل کریں';

  @override
  String get pairingErrorTryAgain => 'کنیکٹ نہیں ہو سکا۔ آئیے دوبارہ کوشش کریں۔';
}
