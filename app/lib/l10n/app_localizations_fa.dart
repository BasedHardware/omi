// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Persian (`fa`).
class AppLocalizationsFa extends AppLocalizations {
  AppLocalizationsFa([String locale = 'fa']) : super(locale);

  @override
  String get chunkTimelineSharing => 'اشتراک‌گذاری گزارش‌های قابلیت اطمینان ضبط';

  @override
  String get chunkTimelineSharingDescription =>
      'برای بررسی ضبط‌های ناپدیدشده، زمان ضبط، وضعیت بارگذاری و وضعیت دستگاه را برای پشتیبانی Omi بفرستید. گزارش‌ها شامل صدا یا متن پیاده‌شده نیستند.';

  @override
  String get sessionExpiredSignInAgain => 'جلسه منقضی شد — دوباره وارد شوید.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'گفتگو';

  @override
  String get transcriptTab => 'متن مکالمه';

  @override
  String get actionItemsTab => 'وظایف';

  @override
  String get deleteConversationTitle => 'حذف گفتگو؟';

  @override
  String get conversationDeleteCloudWarning =>
      'نسخه‌های ابری از حساب شما و همه دستگاه‌های همگام‌سازی‌شده حذف می‌شوند. پس از پایان مهلت بازگشت، حذف دائمی است.';

  @override
  String get deleteConversationMessage =>
      'وظایف، فایل‌های صوتی و یادداشت‌های مرتبط هم حذف می‌شوند. یادداشت‌هایی که نوشته یا ویرایش کرده‌اید باقی می‌مانند.';

  @override
  String get confirm => 'تایید';

  @override
  String get cancel => 'لغو';

  @override
  String get ok => 'تایید';

  @override
  String get delete => 'حذف';

  @override
  String get add => 'افزودن';

  @override
  String get update => 'بروزرسانی';

  @override
  String get save => 'ذخیره';

  @override
  String get edit => 'ویرایش';

  @override
  String get close => 'بستن';

  @override
  String get clear => 'پاک کردن';

  @override
  String get copyTranscript => 'کپی متن مکالمه';

  @override
  String get copySummary => 'کپی خلاصه';

  @override
  String get copyConversationId => 'کپی شناسه مکالمه';

  @override
  String get conversationIdCopied => 'شناسه مکالمه در کلیپ‌بورد کپی شد';

  @override
  String get testPrompt => 'تست موضوع';

  @override
  String get reprocessConversation => 'پردازش مجدد گفتگو';

  @override
  String get deleteConversation => 'حذف گفتگو';

  @override
  String get contentCopied => 'محتوا به تخته گذاشته شد';

  @override
  String get failedToUpdateStarred => 'ناتوان در به‌روزرسانی وضعیت ستاره.';

  @override
  String get conversationUrlNotShared => 'آدرس گفتگو قابل اشتراک‌گذاری نیست.';

  @override
  String get errorProcessingConversation => 'خطا در پردازش گفتگو. لطفاً بعداً دوباره تلاش کنید.';

  @override
  String get noInternetConnection => 'بدون اتصال اینترنت';

  @override
  String get unableToDeleteConversation => 'ناتوان در حذف گفتگو';

  @override
  String get somethingWentWrong => 'مشکلی پیش آمد! لطفاً بعداً دوباره تلاش کنید.';

  @override
  String get copyErrorMessage => 'کپی پیام خطا';

  @override
  String get errorCopied => 'پیام خطا به تخته گذاشته شد';

  @override
  String get remaining => 'باقی‌مانده';

  @override
  String get loading => 'درحال بارگذاری…';

  @override
  String get loadingDuration => 'درحال بارگذاری مدت‌زمان…';

  @override
  String secondsCount(int count) {
    return '$count ثانیه';
  }

  @override
  String get people => 'افراد';

  @override
  String get addNewPerson => 'افزودن فرد جدید';

  @override
  String get editPerson => 'ویرایش فرد';

  @override
  String get createPersonHint => 'فردی جدید ایجاد کنید و Omi را آموزش دهید تا صدای آن‌ها را نیز شناسایی کند!';

  @override
  String get speechProfile => 'نمایه صوتی';

  @override
  String sampleNumber(int number) {
    return 'نمونه $number';
  }

  @override
  String get settings => 'تنظیمات';

  @override
  String get language => 'زبان';

  @override
  String get selectLanguage => 'انتخاب زبان';

  @override
  String get deleting => 'درحال حذف…';

  @override
  String get pleaseCompleteAuthentication =>
      'لطفاً احراز هویت را در مرورگر خود تکمیل کنید. پس از انجام، به اپلیکیشن بازگردید.';

  @override
  String get failedToStartAuthentication => 'ناتوان در شروع احراز هویت';

  @override
  String get importStarted => 'وارد کردن شروع شد! هنگام تکمیل به شما اطلاع داده خواهد شد.';

  @override
  String get failedToStartImport => 'ناتوان در شروع وارد کردن. لطفاً دوباره تلاش کنید.';

  @override
  String get couldNotAccessFile => 'ناتوان در دسترسی به فایل انتخاب‌شده';

  @override
  String get askOmi => 'از Omi بپرسید';

  @override
  String get done => 'انجام شد';

  @override
  String get disconnected => 'قطع‌شده';

  @override
  String get searching => 'درحال جستجو';

  @override
  String get connectDevice => 'اتصال دستگاه';

  @override
  String get monthlyLimitReached => 'شما به حد ماهانه خود رسیده‌اید.';

  @override
  String get checkUsage => 'بررسی استفاده';

  @override
  String get syncingRecordings => 'درحال همگام‌سازی ضبط‌ها';

  @override
  String get recordingsToSync => 'ضبط‌هایی برای همگام‌سازی';

  @override
  String get allCaughtUp => 'همه چیز بروز است';

  @override
  String get sync => 'همگام‌سازی';

  @override
  String get pendantUpToDate => 'پنجره به‌روز است';

  @override
  String get allRecordingsSynced => 'تمام ضبط‌ها همگام‌سازی شده‌اند';

  @override
  String get syncingInProgress => 'همگام‌سازی درجریان است';

  @override
  String get readyToSync => 'آماده برای همگام‌سازی';

  @override
  String get tapSyncToStart => 'برای شروع روی دکمه همگام‌سازی ضربه بزنید';

  @override
  String get pendantStopQuestionTitle => 'چرا استفاده از آویز را متوقف کردید؟';

  @override
  String get pendantStopReasonUncomfortable => 'استفاده از آن ناراحت‌کننده است';

  @override
  String get pendantStopReasonHabit => 'فراموشش می‌کردم یا هرگز عادت نکردم';

  @override
  String get pendantStopReasonCharging => 'شارژ کردن آن دردسر دارد';

  @override
  String get pendantStopReasonValue => 'به اندازه کافی مفید نبود';

  @override
  String get pendantStopReasonDevice => 'وجود مشکل در دستگاه';

  @override
  String get pendantStopReasonOther => 'سایر';

  @override
  String get pendantStopOptionalNote => 'افزودن یادداشت (اختیاری)';

  @override
  String get pendantStopSendNote => 'ارسال یادداشت';

  @override
  String get pendantStopQuestionThanks => 'از اینکه بازخوردتان را با ما در میان گذاشتید، سپاسگزاریم';

  @override
  String get pendantNotConnected => 'پنجره متصل نیست. برای همگام‌سازی متصل کنید.';

  @override
  String get everythingSynced => 'همه چیز قبلاً همگام‌سازی شده است.';

  @override
  String get recordingsNotSynced => 'شما ضبط‌هایی دارید که هنوز همگام‌سازی نشده‌اند.';

  @override
  String get syncingBackground => 'ما ضبط‌های شما را در پس‌زمینه همگام‌سازی می‌کنیم.';

  @override
  String get noConversationsYet => 'هنوز گفتگویی وجود ندارد';

  @override
  String get noStarredConversations => 'گفتگوی ستاره‌دار وجود ندارد';

  @override
  String get starConversationHint => 'برای ستاره‌دار کردن گفتگو، آن را باز کنید و روی آیکن ستاره در سرصفحه ضربه بزنید.';

  @override
  String get searchConversations => 'جستجوی گفتگوها';

  @override
  String selectedCount(int count) {
    return '$count انتخاب‌شده';
  }

  @override
  String get merge => 'ادغام';

  @override
  String get mergeConversations => 'ادغام گفتگوها';

  @override
  String mergeConversationsMessage(int count) {
    return 'این $count گفتگو را در یکی ادغام خواهد کرد. گفتگوهای اصلی حذف می‌شوند و قابل بازیابی نیستند.';
  }

  @override
  String get mergingInBackground => 'درحال ادغام در پس‌زمینه. این ممکن است کمی زمان ببرد.';

  @override
  String get failedToStartMerge => 'ناتوان در شروع ادغام';

  @override
  String get askAnything => 'هر چیزی بپرسید';

  @override
  String get noMessagesYet => 'هنوز پیامی وجود ندارد!\nچرا یک گفتگو شروع نمی‌کنید؟';

  @override
  String get deletingMessages => 'درحال حذف پیام‌های شما از حافظه Omi…';

  @override
  String get messageCopied => '✨ پیام به تخته گذاشته شد';

  @override
  String get cannotReportOwnMessage => 'نمی‌توانید پیام‌های خود را گزارش کنید.';

  @override
  String get reportMessage => 'گزارش پیام';

  @override
  String get reportMessageConfirm => 'این پیام گزارش شود؟';

  @override
  String get messageReported => 'پیام با موفقیت گزارش شد.';

  @override
  String get thankYouFeedback => 'از نظر شما سپاسگزاریم!';

  @override
  String get clearChat => 'پاک کردن چت';

  @override
  String get clearChatConfirm => 'همه پیام‌های این گفتگو حذف می‌شوند. این کار قابل بازگشت نیست.';

  @override
  String get maxFilesLimit => 'شما می‌توانید تنها 4 فایل را در یک‌بار آپلود کنید';

  @override
  String get chatWithOmi => 'چت کردن با Omi';

  @override
  String get apps => 'اپلیکیشن‌ها';

  @override
  String get noAppsFound => 'اپلیکیشنی یافت نشد';

  @override
  String get tryAdjustingSearch => 'سعی کنید جستجو یا فیلترهای خود را تنظیم کنید';

  @override
  String get createYourOwnApp => 'اپلیکیشن خود را بسازید';

  @override
  String get searchApps => 'جستجوی اپلیکیشن‌ها';

  @override
  String get myApps => 'ساخته‌شده توسط من';

  @override
  String get installedApps => 'اپلیکیشن‌های نصب‌شده';

  @override
  String get unableToFetchApps =>
      'ناتوان در دریافت اپلیکیشن‌ها :(\n\nلطفاً اتصال اینترنت خود را بررسی کنید و دوباره تلاش کنید.';

  @override
  String get aboutOmi => 'درباره Omi';

  @override
  String get privacyPolicy => 'سیاست حریم خصوصی';

  @override
  String get visitWebsite => 'بازدید از وب‌سایت';

  @override
  String get helpOrInquiries => 'کمک یا پرسش؟';

  @override
  String get joinCommunity => 'به جامعه بپیوندید!';

  @override
  String get deleteAccountTitle => 'حذف حساب';

  @override
  String get deleteAccountConfirm => 'آیا مطمئن هستید که می‌خواهید حساب خود را حذف کنید؟';

  @override
  String get cannotBeUndone => 'این عمل قابل بازگشت نیست.';

  @override
  String get allDataErased => 'یادداشت‌ها و گفتگوهای شما پاک می‌شوند.';

  @override
  String get appsDisconnected => 'اتصال برنامه‌ها و یکپارچه‌سازی‌های شما قطع می‌شود.';

  @override
  String get exportBeforeDelete =>
      'شما می‌توانید داده‌های خود را قبل از حذف حساب صادر کنید، اما پس از حذف، نمی‌توان آن را بازیابی کرد.';

  @override
  String get deleteAccountCheckbox =>
      'درک می‌کنم که حذف حساب من دائمی است و تمام داده‌ها، شامل یادداشت‌ها و گفتگوها، برای همیشه حذف خواهند شد و نمی‌توان آن‌ها را بازیابی کرد.';

  @override
  String get areYouSure => 'آیا مطمئن هستید؟';

  @override
  String get deleteAccountFinal =>
      'این عمل برگشت‌ناپذیر است و حساب شما و تمام داده‌های مرتبط را برای همیشه حذف خواهد کرد. آیا مطمئن هستید که می‌خواهید ادامه دهید؟';

  @override
  String get deleteNow => 'همین‌الان حذف کن';

  @override
  String get goBack => 'بازگشت';

  @override
  String get checkBoxToConfirm =>
      'جعبه را علامت‌گذاری کنید تا تایید کنید که درک می‌کنید حذف حساب دائمی و برگشت‌ناپذیر است.';

  @override
  String get profile => 'پروفایل';

  @override
  String get name => 'نام';

  @override
  String get email => 'ایمیل';

  @override
  String get customVocabulary => 'واژگان سفارشی';

  @override
  String get identifyingOthers => 'شناسایی دیگران';

  @override
  String get paymentMethods => 'روش‌های پرداخت';

  @override
  String get conversationDisplay => 'نمایش گفتگو';

  @override
  String get dataPrivacy => 'حریم خصوصی داده‌ها';

  @override
  String get userId => 'شناسه کاربر';

  @override
  String get notSet => 'تنظیم‌نشده';

  @override
  String get userIdCopied => 'شناسه کاربر به تخته گذاشته شد';

  @override
  String get systemDefault => 'پیش‌فرض سیستم';

  @override
  String get planAndUsage => 'طرح و استفاده';

  @override
  String get offlineSync => 'همگام‌سازی آفلاین';

  @override
  String get autoSync => 'همگام‌سازی خودکار';

  @override
  String get autoSyncDescription => 'هنگام اتصال دستگاه، ضبط‌های آفلاین به‌طور خودکار همگام‌سازی شوند';

  @override
  String get omiButtonActions => 'عملکردهای دکمه Omi';

  @override
  String get deviceSettings => 'تنظیمات دستگاه';

  @override
  String get integrations => 'ادغام‌ها';

  @override
  String get suggestFeature => 'پیشنهاد یک قابلیت';

  @override
  String get helpCenter => 'مرکز کمک';

  @override
  String get developerSettings => 'تنظیمات توسعه‌دهنده';

  @override
  String get getOmiForMac => 'Omi برای Mac را دریافت کنید';

  @override
  String get referralProgram => 'برنامه معرفی';

  @override
  String get signOut => 'خروج';

  @override
  String get appAndDeviceCopied => 'جزئیات اپلیکیشن و دستگاه کپی شد';

  @override
  String get wrapped2025 => 'Wrapped 2025';

  @override
  String get yourPrivacyYourControl => 'حریم خصوصی شما، کنترل شما';

  @override
  String get learnMore => 'اطلاعات بیشتر…';

  @override
  String get dataProtectionLevel => 'سطح حفاظت داده‌ها';

  @override
  String get appAccess => 'دسترسی اپلیکیشن';

  @override
  String get appAccessDesc =>
      'اپلیکیشن‌های زیر می‌توانند به داده‌های شما دسترسی داشته باشند. برای مدیریت اجازه‌های آن روی اپلیکیشن ضربه بزنید.';

  @override
  String get noAppsExternalAccess => 'هیچ اپلیکیشن نصب‌شده‌ای دسترسی خارجی به داده‌های شما ندارد.';

  @override
  String get deviceName => 'نام دستگاه';

  @override
  String get deviceId => 'شناسه دستگاه';

  @override
  String get firmware => 'فیرم‌ور';

  @override
  String get sdCardSync => 'همگام‌سازی کارت SD';

  @override
  String get hardwareRevision => 'نسخه سخت‌افزار';

  @override
  String get modelNumber => 'شماره مدل';

  @override
  String get manufacturer => 'سازنده';

  @override
  String get doubleTap => 'دو ضربه';

  @override
  String get ledBrightness => 'روشنایی LED';

  @override
  String get micGain => 'بهره میکروفن';

  @override
  String get disconnect => 'قطع‌کردن';

  @override
  String get forgetDevice => 'فراموش کردن دستگاه';

  @override
  String get chargingIssues => 'مشکلات شارژ';

  @override
  String get disconnectDevice => 'قطع‌کردن دستگاه';

  @override
  String get unpairDevice => 'جدا کردن دستگاه';

  @override
  String get unpairAndForget => 'جدا کردن و فراموش کردن دستگاه';

  @override
  String get deviceDisconnectedMessage => 'Omi شما قطع شده است 😔';

  @override
  String get deviceUnpairedMessage =>
      'دستگاه جدا شد. به تنظیمات > Bluetooth بروید و دستگاه را فراموش کنید تا جدایی تکمیل شود.';

  @override
  String get unpairDialogTitle => 'جدا کردن دستگاه';

  @override
  String get unpairDialogMessage =>
      'این دستگاه را جدا می‌کند تا بتوان آن را به تلفن دیگری متصل کرد. شما باید به تنظیمات > Bluetooth بروید و دستگاه را فراموش کنید تا فرایند تکمیل شود.';

  @override
  String get deviceLastKnownLocation => 'آخرین موقعیت شناخته‌شده';

  @override
  String get deviceApproximateLocation => 'آخرین موقعیت تقریبی';

  @override
  String deviceLastSeenWhen(String when) {
    return 'آخرین بار $when دیده شد';
  }

  @override
  String get deviceLastSeenJustNow => 'آخرین بار همین حالا دیده شد';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'موقعیت $when ذخیره شد، پیش از قطع‌شدن';
  }

  @override
  String get openInMaps => 'باز کردن در نقشه‌ها';

  @override
  String get deviceSaveLastLocation => 'ذخیره آخرین موقعیت';

  @override
  String get deviceSaveLastLocationDesc =>
      'برای دیدن اینکه دفعه بعد دستگاه‌تان کجا قطع می‌شود، اجازه دسترسی به موقعیت را بدهید.';

  @override
  String get deviceNotConnected => 'دستگاه متصل نیست';

  @override
  String get connectDeviceMessage =>
      'دستگاه Omi خود را متصل کنید تا\nبه تنظیمات و سفارشی‌سازی دستگاه دسترسی داشته باشید';

  @override
  String get deviceInfoSection => 'اطلاعات دستگاه';

  @override
  String get customizationSection => 'سفارشی‌سازی';

  @override
  String get hardwareSection => 'سخت‌افزار';

  @override
  String get v2Undetected => 'همگام‌سازی آفلاین در دسترس نیست';

  @override
  String get v2UndetectedMessage =>
      'برای Offline Sync به یک دستگاه Omi متصل با حافظه SD نیاز است. دستگاه فعلی شما از آن پشتیبانی نمی‌کند.';

  @override
  String get endConversation => 'پایان‌دادن به گفتگو';

  @override
  String get pauseResume => 'مکث/ادامه';

  @override
  String get starConversation => 'ستاره‌دار کردن گفتگو';

  @override
  String get doubleTapAction => 'عمل دو ضربه';

  @override
  String get endAndProcess => 'پایان‌دادن و پردازش گفتگو';

  @override
  String get pauseResumeRecording => 'مکث/ادامه ضبط';

  @override
  String get starOngoing => 'ستاره‌دار کردن گفتگوی جاری';

  @override
  String get off => 'خاموش';

  @override
  String get max => 'حداکثر';

  @override
  String get mute => 'بی‌صدا';

  @override
  String get quiet => 'آرام';

  @override
  String get normal => 'عادی';

  @override
  String get high => 'بالا';

  @override
  String get micGainDescMuted => 'میکروفن بی‌صدا است';

  @override
  String get micGainDescLow => 'بسیار آرام - برای محیط‌های پرسروصدا';

  @override
  String get micGainDescModerate => 'آرام - برای نویز متوسط';

  @override
  String get micGainDescNeutral => 'بی‌طرف - ضبط متعادل';

  @override
  String get micGainDescSlightlyBoosted => 'کمی تقویت‌شده - استفاده عادی';

  @override
  String get micGainDescBoosted => 'تقویت‌شده - برای محیط‌های ساکت';

  @override
  String get micGainDescHigh => 'بالا - برای صدای دور یا آهسته';

  @override
  String get micGainDescVeryHigh => 'بسیار بالا - برای منابع بسیار آرام';

  @override
  String get micGainDescMax => 'حداکثر - با احتیاط استفاده کنید';

  @override
  String get developerSettingsTitle => 'تنظیمات توسعه‌دهنده';

  @override
  String get saving => 'درحال ذخیره…';

  @override
  String get beta => 'بتا';

  @override
  String get transcription => 'رونویسی';

  @override
  String get conversationTimeout => 'مهلت گفتگو';

  @override
  String get conversationTimeoutConfig => 'Omi چقدر در سکوت صبر کند پیش از پایان دادن به گفتگو';

  @override
  String get importData => 'وارد کردن داده‌ها';

  @override
  String get debugDiagnostics => 'اشکال‌زدایی و تشخیص';

  @override
  String get endpointUrl => 'URL نقطه‌انجام';

  @override
  String get noApiKeys => 'هنوز کلید API وجود ندارد';

  @override
  String get createKeyToStart => 'برای شروع کلیدی ایجاد کنید';

  @override
  String get createKey => 'ایجاد کلید';

  @override
  String get docs => 'اسناد';

  @override
  String get yourOmiInsights => 'بینش‌های Omi شما';

  @override
  String get today => 'امروز';

  @override
  String get thisMonth => 'این ماه';

  @override
  String get thisYear => 'این سال';

  @override
  String get allTime => 'همه‌زمان';

  @override
  String get noActivityYet => 'هنوز فعالیتی وجود ندارد';

  @override
  String get startConversationToSeeInsights => 'یک گفتگو با Omi شروع کنید\nتا بینش‌های استفاده خود را اینجا ببینید.';

  @override
  String get listening => 'گوش دادن';

  @override
  String get listeningSubtitle => 'کل زمانی که Omi به فعالیت گوش داده است.';

  @override
  String get understanding => 'درک';

  @override
  String get providing => 'ارائه';

  @override
  String get providingSubtitle => 'وظایف و یادداشت‌ها، به‌طور خودکار ثبت‌شده.';

  @override
  String get remembering => 'یادآوری';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'مدیریت طرح';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'طرح شما در تاریخ $date لغو خواهد شد.';
  }

  @override
  String get basicPlan => 'طرح رایگان';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used از $limit دقیقه استفاده‌شده است';
  }

  @override
  String get upgrade => 'ارتقا';

  @override
  String get upgradeToUnlimited => 'ارتقا به Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'طرح شما شامل $limit دقیقه رایگان در ماه است. برای نامحدود ارتقا دهید.';
  }

  @override
  String get shareStatsMessage => 'از آمار Omi من استفاده می‌کنم! (omi.me - دستیار هوشمند همیشه‌فعال شما)';

  @override
  String get sharePeriodToday => 'امروز، Omi:';

  @override
  String get sharePeriodMonth => 'این ماه، Omi:';

  @override
  String get sharePeriodYear => 'این سال، Omi:';

  @override
  String get sharePeriodAllTime => 'تاکنون، Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 برای $minutes دقیقه گوش داد';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 $words کلمه را درک کرد';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ $count بینش ارائه کرد';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 $count یادداشت یادآوری کرد';
  }

  @override
  String get debugLogs => 'گزارش‌های اشکال‌زدایی';

  @override
  String get debugLogsAutoDelete => 'بعد از 3 روز خودکار حذف می‌شود.';

  @override
  String get noLogFilesFound => 'هیچ فایل گزارشی یافت نشد.';

  @override
  String get omiDebugLog => 'گزارش اشکال‌زدایی Omi';

  @override
  String get logShared => 'گزارش اشتراک‌گذاری شد';

  @override
  String get selectLogFile => 'انتخاب فایل گزارش';

  @override
  String get shareLogs => 'اشتراک‌گذاری گزارش‌ها';

  @override
  String get debugLogCleared => 'گزارش اشکال‌زدایی پاک شد';

  @override
  String get exportStarted => 'صادر کردن شروع شد. این ممکن است چند ثانیه طول بکشد…';

  @override
  String get exportAllData => 'صادر کردن تمام داده‌ها';

  @override
  String get exportDataDesc => 'صادر کردن گفتگوها به فایل JSON';

  @override
  String get exportedConversations => 'گفتگوهای صادر‌شده از Omi';

  @override
  String get exportShared => 'صادرات اشتراک‌گذاری شد';

  @override
  String get deleteKnowledgeGraphTitle => 'حذف گراف دانش؟';

  @override
  String get knowledgeGraphDeleted => 'گراف دانش حذف شد';

  @override
  String deleteGraphFailed(String error) {
    return 'ناتوان در حذف گراف: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'حذف گراف دانش';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'سرور MCP';

  @override
  String get mcpServerDesc => 'دستیارهای هوشمند را به داده‌های خود وصل کنید';

  @override
  String get serverUrl => 'URL سرور';

  @override
  String get urlCopied => 'URL کپی شد';

  @override
  String get apiKeyAuth => 'احراز هویت کلید API';

  @override
  String get header => 'سرصفحه';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'شناسه کلاینت';

  @override
  String get clientSecret => 'رمز کلاینت';

  @override
  String get useMcpApiKey => 'از کلید API MCP خود استفاده کنید';

  @override
  String get webhooks => 'Webhooks';

  @override
  String get conversationEvents => 'رویدادهای گفتگو';

  @override
  String get newConversationCreated => 'گفتگوی جدید ایجاد شد';

  @override
  String get realtimeTranscript => 'رونویسی بلادرنگ';

  @override
  String get transcriptReceived => 'رونویسی دریافت شد';

  @override
  String get audioBytes => 'بایت‌های صوتی';

  @override
  String get audioDataReceived => 'داده صوتی دریافت شد';

  @override
  String get intervalSeconds => 'فاصله (ثانیه)';

  @override
  String get daySummary => 'خلاصه روز';

  @override
  String get summaryGenerated => 'خلاصه تولید شد';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'کپی پیکربندی';

  @override
  String get configCopied => 'پیکربندی به تخته گذاشته شد';

  @override
  String get listeningMins => 'گوش دادن (دقیقه)';

  @override
  String get understandingWords => 'درک (کلمات)';

  @override
  String get insights => 'بینش‌ها';

  @override
  String get memories => 'یادداشت‌ها';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used از $limit دقیقه این ماه استفاده‌شده است';
  }

  @override
  String get visibility => 'دید';

  @override
  String get visibilitySubtitle => 'کنترل کنید کدام گفتگوها در لیست شما نمایش داده شوند';

  @override
  String get showShortConversations => 'نمایش گفتگوهای کوتاه';

  @override
  String get showShortConversationsDesc => 'نمایش گفتگوهای کوتاه‌تر از آستانه';

  @override
  String get showDiscardedConversations => 'نمایش گفتگوهای فیلترشده';

  @override
  String get showDiscardedConversationsDesc => 'نمایش گفتگوهای فیلترشده و نویز پس‌زمینه در صفحه اصلی';

  @override
  String get shortConversationThreshold => 'آستانه گفتگوی کوتاه';

  @override
  String get shortConversationThresholdSubtitle => 'گفتگوهای کوتاه‌تر از این مخفی خواهند شد مگر اینکه بالا فعال باشند';

  @override
  String get durationThreshold => 'آستانه مدت‌زمان';

  @override
  String get durationThresholdDesc => 'مخفی‌کردن گفتگوهای کوتاه‌تر از این';

  @override
  String minLabel(int count) {
    return '$count دقیقه';
  }

  @override
  String get customVocabularyTitle => 'واژگان سفارشی';

  @override
  String get addWords => 'افزودن کلمات';

  @override
  String get addWordsDesc => 'نام‌ها، اصطلاحات یا کلمات نادر';

  @override
  String get vocabularyHint => 'Omi، Callie، OpenAI';

  @override
  String get connect => 'اتصال';

  @override
  String get comingSoon => 'به‌زودی';

  @override
  String get integrationsFooter => 'اپلیکیشن‌های خود را وصل کنید تا داده‌ها و معیارها را در چت مشاهده کنید.';

  @override
  String get completeAuthInBrowser =>
      'لطفاً احراز هویت را در مرورگر خود تکمیل کنید. پس از انجام، به اپلیکیشن بازگردید.';

  @override
  String failedToStartAuth(String appName) {
    return 'ناتوان در شروع احراز هویت $appName';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'قطع‌کردن $appName؟';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'می‌توانید هر زمان $appName را دوباره متصل کنید.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'قطع شده از $appName';
  }

  @override
  String get failedToDisconnect => 'ناتوان در قطع‌کردن';

  @override
  String connectTo(String appName) {
    return 'اتصال به $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'شما باید Omi را مجاز کنید تا به داده‌های $appName شما دسترسی داشته باشد. این مرورگر شما را برای احراز هویت باز خواهد کرد.';
  }

  @override
  String get continueAction => 'ادامه';

  @override
  String get languageTitle => 'زبان';

  @override
  String get primaryLanguage => 'زبان اصلی';

  @override
  String get automaticTranslation => 'ترجمه خودکار';

  @override
  String get detectLanguages => 'تشخیص 10+ زبان';

  @override
  String get authorizeSavingRecordings => 'مجاز کردن ذخیره ضبط‌ها';

  @override
  String get thanksForAuthorizing => 'سپاس برای مجاز کردن!';

  @override
  String get needYourPermission => 'ما نیاز به اجازه شما داریم';

  @override
  String get alreadyGavePermission =>
      'شما قبلاً اجازه‌ای برای ذخیره ضبط‌های صوتی شما داده‌اید. اینجا یادآوری دلیل نیاز ما است:';

  @override
  String get wouldLikePermission => 'ما می‌خواهیم اجازه شما را برای ذخیره ضبط‌های صوتی خود بگیریم. دلیل این است:';

  @override
  String get improveSpeechProfile => 'بهبود پروفایل صوتی شما';

  @override
  String get improveSpeechProfileDesc => 'ما از ضبط‌ها برای آموزش و بهبود پروفایل صوتی شخصی شما استفاده می‌کنیم.';

  @override
  String get trainFamilyProfiles => 'آموزش پروفایل‌ها برای دوستان و خانواده';

  @override
  String get trainFamilyProfilesDesc =>
      'ضبط‌های شما کمک می‌کند ما دوستان و خانواده شما را شناسایی و پروفایل ایجاد کنیم.';

  @override
  String get enhanceTranscriptAccuracy => 'بهبود دقت رونویسی';

  @override
  String get legalNotice =>
      'اخطار قانونی: قانونی بودن ضبط و ذخیره داده‌های صوتی ممکن است بسته به موقعیت مکانی شما و نحوه استفاده از این ویژگی متفاوت باشد. شما مسئول اطمینان از انطباق با قوانین و مقررات محلی هستید.';

  @override
  String get alreadyAuthorized => 'قبلاً مجاز';

  @override
  String get authorize => 'مجاز کردن';

  @override
  String get revokeAuthorization => 'لغو مجوز';

  @override
  String get authorizationSuccessful => 'مجوز موفق!';

  @override
  String get failedToAuthorize => 'خطا در تأیید هویت. لطفاً دوباره تلاش کنید.';

  @override
  String get authorizationRevoked => 'تأیید هویت لغو شد.';

  @override
  String get recordingsDeleted => 'ضبط‌ها حذف شدند.';

  @override
  String get failedToRevoke => 'خطا در لغو تأیید هویت. لطفاً دوباره تلاش کنید.';

  @override
  String get permissionRevokedTitle => 'اجازه لغو شد';

  @override
  String get permissionRevokedMessage => 'آیا می‌خواهید تمام ضبط‌های موجود خود را نیز حذف کنیم؟';

  @override
  String get yes => 'بلی';

  @override
  String get editName => 'ویرایش نام';

  @override
  String get howShouldOmiCallYou => 'Omi باید چطور شما را صدا بزند؟';

  @override
  String get enterYourName => 'نام خود را وارد کنید';

  @override
  String get nameCannotBeEmpty => 'نام نمی‌تواند خالی باشد';

  @override
  String get nameUpdatedSuccessfully => 'نام با موفقیت به‌روزرسانی شد!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'تقویم‌های انتخاب‌شده خوانده می‌شوند. رویدادهای جدید از $calendar استفاده می‌کنند.';
  }

  @override
  String get calendarSettings => 'تنظیمات تقویم';

  @override
  String get calendarProviders => 'ارائه‌دهندگان تقویم';

  @override
  String get macOsCalendar => 'تقویم macOS';

  @override
  String get connectMacOsCalendar => 'تقویم محلی macOS خود را متصل کنید';

  @override
  String get googleCalendar => 'Google Calendar';

  @override
  String get syncGoogleAccount => 'با حساب Google خود همگام‌سازی کنید';

  @override
  String get showMeetingsMenuBar => 'نمایش جلسات آینده در نوار منو';

  @override
  String get showMeetingsMenuBarDesc => 'جلسه بعدی و مدت زمان تا شروع آن را در نوار منو macOS نمایش دهید';

  @override
  String get showEventsNoParticipants => 'نمایش رویدادهایی بدون شرکت‌کننده';

  @override
  String get showEventsNoParticipantsDesc =>
      'هنگام فعال‌سازی، Coming Up رویدادهایی بدون شرکت‌کننده یا پیوند ویدیویی را نمایش می‌دهد.';

  @override
  String get yourMeetings => 'جلسات شما';

  @override
  String get refresh => 'بازخوانی';

  @override
  String get noUpcomingMeetings => 'جلسه آینده‌ای نیست';

  @override
  String get checkingNextDays => 'بررسی 30 روز بعدی';

  @override
  String get tomorrow => 'فردا';

  @override
  String get googleCalendarComingSoon => 'یکپارچگی Google Calendar به‌زودی!';

  @override
  String connectedAsUser(String userId) {
    return 'به‌عنوان کاربر متصل شده: $userId';
  }

  @override
  String get defaultWorkspace => 'فضای کاری پیش‌فرض';

  @override
  String get tasksCreatedInWorkspace => 'وظایف در این فضای کاری ایجاد خواهند شد';

  @override
  String get defaultProjectOptional => 'پروژه پیش‌فرض (اختیاری)';

  @override
  String get leaveUnselectedTasks => 'برای ایجاد وظایف بدون پروژه، آن را انتخاب نکنید';

  @override
  String get noProjectsInWorkspace => 'هیچ پروژه‌ای در این فضای کاری یافت نشد';

  @override
  String get conversationTimeoutDesc =>
      'انتخاب کنید که چقدر زمان در سکوت منتظر بمانید تا گفتگو به‌طور خودکار پایان یابد:';

  @override
  String get timeout2Minutes => '2 دقیقه';

  @override
  String get timeout2MinutesDesc => 'گفتگو پس از 2 دقیقه سکوت پایان می‌یابد';

  @override
  String get timeout5Minutes => '5 دقیقه';

  @override
  String get timeout5MinutesDesc => 'گفتگو پس از 5 دقیقه سکوت پایان می‌یابد';

  @override
  String get timeout10Minutes => '10 دقیقه';

  @override
  String get timeout10MinutesDesc => 'گفتگو پس از 10 دقیقه سکوت پایان می‌یابد';

  @override
  String get timeout30Minutes => '30 دقیقه';

  @override
  String get timeout30MinutesDesc => 'گفتگو پس از 30 دقیقه سکوت پایان می‌یابد';

  @override
  String get timeout4Hours => '4 ساعت';

  @override
  String get timeout4HoursDesc => 'گفتگو پس از 4 ساعت سکوت پایان می‌یابد';

  @override
  String get conversationEndAfterHours => 'گفتگو‌ها اکنون پس از 4 ساعت سکوت پایان می‌یابند';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'گفتگو‌ها اکنون پس از $minutes دقیقه سکوت پایان می‌یابند';
  }

  @override
  String get tellUsPrimaryLanguage => 'زبان اصلی خود را به ما بگویید';

  @override
  String get languageForTranscription => 'Omi از این زبان برای رونویسی، خلاصه‌ها و یادداشت‌ها استفاده می‌کند.';

  @override
  String get singleLanguageModeInfo => 'حالت زبان تکی فعال شده است. ترجمه برای دقت بالاتر غیرفعال است.';

  @override
  String get searchLanguageHint => 'زبان را بر اساس نام یا کد جستجو کنید';

  @override
  String get noLanguagesFound => 'هیچ زبانی یافت نشد';

  @override
  String get skip => 'رد کردن';

  @override
  String languageSetTo(String language) {
    return 'زبان تنظیم شد به $language';
  }

  @override
  String get failedToSetLanguage => 'خطا در تنظیم زبان';

  @override
  String appSettings(String appName) {
    return 'تنظیمات $appName';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'از $appName قطع‌کردن؟';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'این تأیید هویت $appName را حذف می‌کند. برای استفاده دوباره، باید دوباره متصل شوید.';
  }

  @override
  String connectedToApp(String appName) {
    return 'به $appName متصل شده';
  }

  @override
  String get account => 'حساب';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'وظایف شما با حساب $appName شما همگام‌سازی خواهد شد';
  }

  @override
  String get defaultSpace => 'فضای پیش‌فرض';

  @override
  String get selectSpaceInWorkspace => 'فضایی در فضای کاری خود را انتخاب کنید';

  @override
  String get noSpacesInWorkspace => 'هیچ فضایی در این فضای کاری یافت نشد';

  @override
  String get defaultList => 'فهرست پیش‌فرض';

  @override
  String get tasksAddedToList => 'وظایف به این فهرست اضافه خواهد شد';

  @override
  String get noListsInSpace => 'هیچ فهرستی در این فضا یافت نشد';

  @override
  String failedToLoadRepos(String error) {
    return 'خطا در بارگیری مخازن: $error';
  }

  @override
  String get defaultRepoSaved => 'مخزن پیش‌فرض ذخیره شد';

  @override
  String get failedToSaveDefaultRepo => 'خطا در ذخیره مخزن پیش‌فرض';

  @override
  String get defaultRepository => 'مخزن پیش‌فرض';

  @override
  String get selectDefaultRepoDesc =>
      'مخزنی پیش‌فرض برای ایجاد مسائل را انتخاب کنید. هنگام ایجاد مسائل، همچنان می‌توانید مخزن متفاوتی را مشخص کنید.';

  @override
  String get noReposFound => 'هیچ مخزنی یافت نشد';

  @override
  String get private => 'خصوصی';

  @override
  String updatedDate(String date) {
    return '$date به‌روزرسانی شد';
  }

  @override
  String get yesterday => 'دیروز';

  @override
  String daysAgo(int count) {
    return '$count روز پیش';
  }

  @override
  String get oneWeekAgo => '1 هفته پیش';

  @override
  String weeksAgo(int count) {
    return '$count هفته پیش';
  }

  @override
  String get oneMonthAgo => '1 ماه پیش';

  @override
  String monthsAgo(int count) {
    return '$count ماه پیش';
  }

  @override
  String get issuesCreatedInRepo => 'مسائل در مخزن پیش‌فرض شما ایجاد خواهند شد';

  @override
  String get taskIntegrations => 'یکپارچگی‌های وظیفه';

  @override
  String get configureSettings => 'تنظیمات پیکربندی';

  @override
  String get completeAuthBrowser => 'لطفاً تأیید هویت را در مرورگر خود تکمیل کنید. پس از اتمام، به برنامه بازگردید.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'خطا در شروع تأیید هویت $appName';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'اتصال به $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'باید Omi را برای ایجاد وظایف در حساب $appName خود مجاز کنید. این کار مرورگر شما را برای تأیید هویت باز می‌کند.';
  }

  @override
  String get continueButton => 'ادامه';

  @override
  String appIntegration(String appName) {
    return 'یکپارچگی $appName';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName هنوز پشتیبانی نمی‌شود.';
  }

  @override
  String get gotIt => 'فهمیدم';

  @override
  String get tasksExportedOneApp => 'وظایف را می‌توان یک باره فقط به یک برنامه صادر کرد.';

  @override
  String get completeYourUpgrade => 'ارتقا خود را تکمیل کنید';

  @override
  String get importConfiguration => 'وارد کردن پیکربندی';

  @override
  String get exportConfiguration => 'صادر کردن پیکربندی';

  @override
  String get bringYourOwn => 'خود را بیاورید';

  @override
  String get payYourSttProvider => 'در Omi رایگان است. هزینه را مستقیماً به ارائه‌دهنده رونویسی می‌پردازید.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'میزبان ضروری است';

  @override
  String get validPortRequired => 'پورت معتبر ضروری است';

  @override
  String get validWebsocketUrlRequired => 'URL معتبر WebSocket ضروری است (wss://)';

  @override
  String get apiUrlRequired => 'URL API ضروری است';

  @override
  String get apiKeyRequired => 'کلید API ضروری است';

  @override
  String get invalidJsonConfig => 'پیکربندی JSON نامعتبر';

  @override
  String errorSaving(String error) {
    return 'خطا در ذخیره: $error';
  }

  @override
  String get configCopiedToClipboard => 'پیکربندی به کلیپ‌بورد کپی شد';

  @override
  String get pasteJsonConfig => 'پیکربندی JSON خود را در زیر بچسبانید:';

  @override
  String get addApiKeyAfterImport => 'پس از وارد کردن، باید کلید API خود را اضافه کنید';

  @override
  String get paste => 'چسباندن';

  @override
  String get import => 'وارد کردن';

  @override
  String get invalidProviderInConfig => 'ارائه‌دهنده نامعتبر در پیکربندی';

  @override
  String importedConfig(String providerName) {
    return 'پیکربندی $providerName وارد شد';
  }

  @override
  String invalidJson(String error) {
    return 'JSON نامعتبر: $error';
  }

  @override
  String get provider => 'ارائه‌دهنده';

  @override
  String get live => 'زنده';

  @override
  String get onDevice => 'روی دستگاه';

  @override
  String get apiUrl => 'URL API';

  @override
  String get enterSttHttpEndpoint => 'نقطه پایانی HTTP STT خود را وارد کنید';

  @override
  String get websocketUrl => 'URL WebSocket';

  @override
  String get enterLiveSttWebsocket => 'نقطه پایانی WebSocket STT زنده خود را وارد کنید';

  @override
  String get apiKey => 'کلید API';

  @override
  String get enterApiKey => 'کلید API خود را وارد کنید';

  @override
  String get storedLocallyNeverShared =>
      'کلید API در این گوشی ذخیره و برای ارائه‌دهندهٔ خدمات تبدیل گفتار به متن شما ارسال می‌شود.';

  @override
  String get host => 'میزبان';

  @override
  String get port => 'درگاه';

  @override
  String get advanced => 'پیشرفته';

  @override
  String get configuration => 'پیکربندی';

  @override
  String get requestConfiguration => 'پیکربندی درخواست';

  @override
  String get responseSchema => 'طرح پاسخ';

  @override
  String get modified => 'تغییر یافته';

  @override
  String get resetRequestConfig => 'تنظیم مجدد پیکربندی درخواست به پیش‌فرض';

  @override
  String get logs => 'گزارش‌ها';

  @override
  String get logsCopied => 'گزارش‌ها کپی شدند';

  @override
  String get noLogsYet => 'هنوز گزارشی نیست. چیزی ضبط کنید تا درخواست‌ها به ارائه‌دهنده رونویسی را ببینید.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device در قالبی ضبط می‌کند که این ارائه‌دهنده نمی‌تواند بخواند ($reason)، بنابراین به‌جای آن از رونویسی Omi استفاده می‌شود.';
  }

  @override
  String get omiTranscription => 'رونویسی Omi';

  @override
  String get instantSpeakerLabels => 'برچسب‌های فوری سخنران';

  @override
  String get languageTranslation => 'ترجمه 100+ زبان';

  @override
  String get autoLanguageDetection => 'تشخیص خودکار زبان';

  @override
  String get saveChanges => 'ذخیره تغییرات';

  @override
  String get resetToDefault => 'بازنشانی به پیش‌فرض';

  @override
  String get viewTemplate => 'مشاهده الگو';

  @override
  String get trySomethingLike => 'چیزی مانند این را امتحان کنید…';

  @override
  String get tryIt => 'امتحان کنید';

  @override
  String get creatingPlan => 'ایجاد طرح';

  @override
  String get developingLogic => 'توسعه منطق';

  @override
  String get designingApp => 'طراحی برنامه';

  @override
  String get generatingIconStep => 'تولید آیکون';

  @override
  String get finalTouches => 'لمسات نهایی';

  @override
  String get processing => 'در حال پردازش';

  @override
  String get features => 'ویژگی‌ها';

  @override
  String get creatingYourApp => 'در حال ایجاد برنامه شما…';

  @override
  String get generatingIcon => 'در حال تولید آیکون…';

  @override
  String get whatShouldWeMake => 'چه چیزی را باید ایجاد کنیم؟';

  @override
  String get appName => 'نام برنامه';

  @override
  String get description => 'توصیف';

  @override
  String get publicLabel => 'عمومی';

  @override
  String get privateLabel => 'خصوصی';

  @override
  String get free => 'رایگان';

  @override
  String get perMonth => '/ ماه';

  @override
  String get tailoredConversationSummaries => 'خلاصه‌های گفتگو شخصی‌سازی‌شده';

  @override
  String get customChatbotPersonality => 'شخصیت چت‌بات سفارشی';

  @override
  String get makePublic => 'عمومی کنید';

  @override
  String get anyoneCanDiscover => 'هر کسی می‌تواند برنامه شما را کشف کند';

  @override
  String get onlyYouCanUse => 'فقط شما می‌توانید از این برنامه استفاده کنید';

  @override
  String get paidApp => 'برنامه پولی';

  @override
  String get usersPayToUse => 'کاربران برای استفاده از برنامه شما پرداخت می‌کنند';

  @override
  String get freeForEveryone => 'برای همه رایگان';

  @override
  String get perMonthLabel => '/ ماه';

  @override
  String get creating => 'در حال ایجاد…';

  @override
  String get createApp => 'ایجاد برنامه';

  @override
  String get searchingForDevices => 'در حال جستجو برای دستگاه‌ها';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'دستگاه',
      one: 'دستگاه',
    );
    return '$count $_temp0 در نزدیکی';
  }

  @override
  String get pairingSuccessful => 'متصل شدید!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'خطا در اتصال به Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'دوباره نمایش ندهید';

  @override
  String get iUnderstand => 'متوجه شدم';

  @override
  String get enableBluetooth => 'فعال‌سازی Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi نیاز به Bluetooth برای اتصال به دستگاه پوشیدنی دارد. لطفاً Bluetooth را فعال کنید و دوباره تلاش کنید.';

  @override
  String get contactSupport => 'تماس با پشتیبانی؟';

  @override
  String get connectLater => 'اتصال بعداً';

  @override
  String get grantPermissions => 'اعطای اجازات';

  @override
  String get backgroundActivity => 'فعالیت پس‌زمینه';

  @override
  String get backgroundActivityDesc =>
      'Omi می‌تواند وقتی صفحه‌تان خاموش است یا از برنامه دیگری استفاده می‌کنید، به ضبط ادامه دهد.';

  @override
  String get locationAccess => 'دسترسی به مکان';

  @override
  String get locationAccessDesc => 'تا Omi بتواند محل انجام گفتگوهایتان را ثبت کند.';

  @override
  String get notifications => 'اطلاع‌رسانی‌ها';

  @override
  String get notificationsDesc =>
      'تا Omi بتواند خلاصه گفتگوها، یادآوری کارها و پاسخ‌های برنامه‌هایتان را برایتان بفرستد.';

  @override
  String get locationServiceDisabled => 'سرویس مکان غیرفعال است';

  @override
  String get locationServiceDisabledDesc => 'خدمات موقعیت‌یابی روی این دستگاه خاموش است. آن را در تنظیمات روشن کنید.';

  @override
  String get backgroundLocationDenied => 'دسترسی مکان پس‌زمینه رد شد';

  @override
  String get backgroundLocationDeniedDesc =>
      'لطفاً به تنظیمات دستگاه بروید و مجوز مکان را روی \"Always Allow\" تنظیم کنید';

  @override
  String get lovingOmi => 'Omi را دوست داشتید؟';

  @override
  String get maybeLater => 'شاید بعداً';

  @override
  String get speechProfileIntro => 'Omi نیاز دارد اهداف و صدای شما را یاد بگیرد. بعداً می‌توانید آن را تغییر دهید.';

  @override
  String get getStarted => 'شروع کنید';

  @override
  String get allDone => 'همه کار تمام شد!';

  @override
  String get skipThisQuestion => 'این سؤال را رد کنید';

  @override
  String get skipForNow => 'ابتدا رد کنید';

  @override
  String get connectionError => 'خطای اتصال';

  @override
  String get connectionErrorDesc => 'خطا در اتصال به سرور. لطفاً اتصال اینترنت خود را بررسی کنید و دوباره تلاش کنید.';

  @override
  String get invalidRecordingMultipleSpeakers => 'ضبط نامعتبر تشخیص داده شد';

  @override
  String get multipleSpeakersDesc =>
      'به نظر می‌رسد چندین سخنران در ضبط وجود دارند. لطفاً اطمینان حاصل کنید که در مکانی ساکت هستید و دوباره تلاش کنید.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'سخن کافی تشخیص داده نشده است. لطفاً بیشتر صحبت کنید و دوباره تلاش کنید.';

  @override
  String get invalidRecordingDesc => 'لطفاً اطمینان حاصل کنید که حداقل 5 ثانیه و حداکثر 90 ثانیه صحبت می‌کنید.';

  @override
  String get areYouThere => 'آیا آنجایی؟';

  @override
  String get noSpeechDesc => 'ما نتوانستیم سخنی را تشخیص دهیم. لطفاً حداقل 10 ثانیه و حداکثر 3 دقیقه صحبت کنید.';

  @override
  String get connectionLost => 'اتصال قطع شد';

  @override
  String get connectionLostDesc => 'اتصال قطع شده است. لطفاً اتصال اینترنت خود را بررسی کنید و دوباره تلاش کنید.';

  @override
  String get tryAgain => 'دوباره تلاش کنید';

  @override
  String get connectOmiOmiGlass => 'اتصال Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'ادامه بدون دستگاه';

  @override
  String get permissionsRequired => 'اجازات ضروری';

  @override
  String get permissionsRequiredDesc =>
      'این برنامه نیاز به اجازات Bluetooth و Location برای کارکرد صحیح دارد. لطفاً آنها را در تنظیمات فعال کنید.';

  @override
  String get openSettings => 'باز کردن تنظیمات';

  @override
  String get whatsYourName => 'نام شما چیست؟';

  @override
  String get speakTranscribeSummarize => 'شما صحبت می‌کنید. Omi یادداشت‌برداری می‌کند.';

  @override
  String get signInWithApple => 'ورود با Apple';

  @override
  String get signInWithGoogle => 'ورود با Google';

  @override
  String get byContinuingAgree => 'با ادامه، موافقت می‌کنید با ';

  @override
  String get termsOfUse => 'شرایط استفاده';

  @override
  String get omiYourAiCompanion => 'Omi – همراه هوش مصنوعی شما';

  @override
  String get captureEveryMoment => 'Omi گفتگوهای شما را ضبط می‌کند و\nخلاصه و کارهایشان را برای شما می‌نویسد.';

  @override
  String get appleWatchSetup => 'راه‌اندازی Apple Watch';

  @override
  String get permissionRequestedExclaim => 'به اپل واچ خود برگردید';

  @override
  String get microphonePermission => 'اجازه دهید Omi صدای شما را بشنود';

  @override
  String get permissionGrantedNow => 'Omi را روی اپل واچ خود باز کنید، سپس همین‌جا روی ادامه بزنید.';

  @override
  String get needMicrophonePermission =>
      'Omi برای ضبط گفتگوها به دسترسی میکروفون نیاز دارد. روی ادامه بزنید و سپس انتخاب کنید که در آیفون خود اجازه دسترسی می‌دهید یا خیر. اگر Omi روی ساعت شما بسته شد، دوباره بازش کنید.';

  @override
  String get grantPermissionButton => 'ادامه';

  @override
  String get needHelp => 'کمک نیاز دارید؟';

  @override
  String get troubleshootingSteps =>
      'Omi را روی ساعت خود نصب و باز کنید. اگر می‌خواهید ضبط کنید، اجازه دسترسی به میکروفون را بدهید. اگر برنامه بسته شد، دوباره بازش کنید. سپس روی iPhone خود روی ادامه بزنید.';

  @override
  String get recordingStartedSuccessfully => 'ضبط با موفقیت شروع شد!';

  @override
  String get permissionNotGrantedYet =>
      'Omi همچنان به دسترسی میکروفون نیاز دارد. تنظیمات خود را بررسی کنید و سپس Omi را روی ساعت خود دوباره باز کنید.';

  @override
  String get errorRequestingPermission => 'درخواست دسترسی میکروفون ممکن نشد. دوباره تلاش کنید.';

  @override
  String get errorStartingRecording => 'نتوانستیم اتصال اپل واچ شما را بررسی کنیم. دوباره تلاش کنید.';

  @override
  String get selectPrimaryLanguage => 'زبان اصلی خود را انتخاب کنید';

  @override
  String get languageBenefits => 'Omi آنچه می‌گویید را می‌نویسد و در این زبان خلاصه‌ها و خاطرات ایجاد می‌کند.';

  @override
  String get whatsYourPrimaryLanguage => 'زبان اصلی شما چیست؟';

  @override
  String get selectYourLanguage => 'زبان خود را انتخاب کنید';

  @override
  String get actionItemsTitle => 'وظایف';

  @override
  String get actionItemsDescription => 'برای ویرایش ضربه بزنید • برای انتخاب فشار طولانی کنید • برای اقدام بکشید';

  @override
  String get tabToDo => 'برای انجام';

  @override
  String get tabDone => 'انجام شد';

  @override
  String get tabOld => 'قدیمی';

  @override
  String get emptyTodoMessage => '🎉 همه تمام شد!\nهیچ وظیفه‌ای در انتظار نیست';

  @override
  String get emptyDoneMessage => 'هیچ موارد تکمیل شده‌ای هنوز نیست';

  @override
  String get emptyOldMessage => '✅ هیچ وظیفه قدیمی‌ای نیست';

  @override
  String get noItems => 'هیچ موردی نیست';

  @override
  String get actionItemMarkedIncomplete => 'وظیفه به‌عنوان ناتکمیل علامت‌گذاری شد';

  @override
  String get actionItemCompleted => 'وظیفه تکمیل شد';

  @override
  String get deleteActionItemTitle => 'حذف وظیفه';

  @override
  String get deleteActionItemMessage => 'این وظیفه حذف شود؟';

  @override
  String get deleteSelectedItemsTitle => 'حذف موارد انتخاب شده';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return '$count وظیفه$s انتخاب‌شده حذف شود؟';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'وظیفه \"$description\" حذف شد';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count وظیفه$s حذف شد';
  }

  @override
  String get failedToDeleteItem => 'خطا در حذف وظیفه';

  @override
  String get failedToDeleteItems => 'خطا در حذف موارد';

  @override
  String get failedToDeleteSomeItems => 'خطا در حذف برخی موارد';

  @override
  String get welcomeActionItemsTitle => 'آماده برای وظایف';

  @override
  String get welcomeActionItemsDescription =>
      'هوش مصنوعی شما به‌طور خودکار وظایف را از گفتگوهای شما استخراج می‌کند. آنها پس از ایجاد در اینجا ظاهر می‌شوند.';

  @override
  String get autoExtractionFeature => 'به‌طور خودکار از گفتگو‌ها استخراج شده';

  @override
  String get editSwipeFeature => 'برای ویرایش ضربه بزنید، برای تکمیل یا حذف بکشید';

  @override
  String itemsSelected(int count) {
    return '$count انتخاب شده';
  }

  @override
  String get selectAll => 'انتخاب همه';

  @override
  String get deleteSelected => 'حذف انتخاب شده';

  @override
  String get searchMemories => 'جستجو خاطرات';

  @override
  String get memoryDeleted => 'خاطره حذف شد';

  @override
  String get memoryHistoryPartial =>
      'بخشی از تاریخچهٔ خاطرات در دسترس نیست. تاریخچهٔ دریافت‌شده تا این لحظه نمایش داده می‌شود.';

  @override
  String get memoryHistory => 'تاریخچه';

  @override
  String get recordingWithYourPhone => 'در حال ضبط با تلفن شما';

  @override
  String get wrapUp => 'جمع‌بندی';

  @override
  String get recordingDiscarded => 'ضبط حذف شد';

  @override
  String get undo => 'بازگشت';

  @override
  String get noMemoriesYet => 'هیچ خاطره‌ای هنوز نیست';

  @override
  String get noAutoMemories => 'هیچ خاطره‌ای استخراج شده‌ای هنوز نیست';

  @override
  String get noManualMemories => 'هیچ خاطره‌ای دستی‌ای هنوز نیست';

  @override
  String get noMemoriesInCategories => 'هیچ خاطره‌ای در این دسته‌بندی‌ها نیست';

  @override
  String get noMemoriesFound => 'هیچ خاطره‌ای یافت نشد';

  @override
  String get addFirstMemory => 'اولین خاطره خود را اضافه کنید';

  @override
  String get clearMemoryTitle => 'پاک کردن حافظه Omi';

  @override
  String get clearMemoryMessage => 'همه خاطرات شما حذف می‌شوند. این کار قابل بازگشت نیست.';

  @override
  String get clearMemoryButton => 'پاک کردن حافظه';

  @override
  String get memoryClearedSuccess => 'خاطره Omi در مورد شما پاک شده است';

  @override
  String get noMemoriesToDelete => 'هیچ خاطره‌ای برای حذف نیست';

  @override
  String get createMemoryTooltip => 'ایجاد خاطره جدید';

  @override
  String get createActionItemTooltip => 'ایجاد وظیفه جدید';

  @override
  String get memoryManagement => 'مدیریت خاطره';

  @override
  String get filterMemories => 'فیلتر کردن خاطرات';

  @override
  String totalMemoriesCount(int count) {
    return 'شما $count خاطره کل دارید';
  }

  @override
  String get publicMemories => 'خاطرات عمومی';

  @override
  String get privateMemories => 'خاطرات خصوصی';

  @override
  String get makeAllPrivate => 'تمام خاطرات را خصوصی کنید';

  @override
  String get makeAllPublic => 'تمام خاطرات را عمومی کنید';

  @override
  String get deleteAllMemories => 'حذف تمام خاطرات';

  @override
  String get allMemoriesPrivateResult => 'تمام خاطرات اکنون خصوصی هستند';

  @override
  String get allMemoriesPublicResult => 'تمام خاطرات اکنون عمومی هستند';

  @override
  String get newMemory => '✨ خاطره جدید';

  @override
  String get editMemory => '✏️ ویرایش خاطره';

  @override
  String get pinAsBaseline => 'سنجاق به‌عنوان مبنا';

  @override
  String get unpinAsBaseline => 'برداشتن سنجاق از مبنا';

  @override
  String get baselineMemory => 'حافظه مبنا';

  @override
  String get memoryContentHint => 'جلسه‌های صبح را ترجیح می‌دهم.';

  @override
  String get failedToSaveMemory => 'خطا در ذخیره. لطفاً اتصال خود را بررسی کنید.';

  @override
  String get saveMemory => 'ذخیره خاطره';

  @override
  String get retry => 'تلاش دوباره';

  @override
  String get createActionItem => 'ایجاد وظیفه';

  @override
  String get editActionItem => 'ویرایش وظیفه';

  @override
  String get actionItemDescriptionHint => 'چه چیزی باید انجام شود؟';

  @override
  String get actionItemDescriptionEmpty => 'توضیح وظیفه نمی‌تواند خالی باشد.';

  @override
  String get actionItemUpdated => 'وظیفه به‌روزرسانی شد';

  @override
  String get failedToUpdateActionItem => 'خطا در به‌روزرسانی وظیفه';

  @override
  String get actionItemCreated => 'وظیفه ایجاد شد';

  @override
  String get failedToCreateActionItem => 'خطا در ایجاد وظیفه';

  @override
  String get dueDate => 'تاریخ سررسید';

  @override
  String get time => 'زمان';

  @override
  String get addDueDate => 'افزودن تاریخ سررسید';

  @override
  String get pressDoneToSave => 'برای ذخیره، Done را فشار دهید';

  @override
  String get pressDoneToCreate => 'برای ایجاد، Done را فشار دهید';

  @override
  String get filterAll => 'همه';

  @override
  String get filterSystem => 'درباره شما';

  @override
  String get filterInteresting => 'بینش‌ها';

  @override
  String get filterManual => 'دستی';

  @override
  String get completed => 'تکمیل شده';

  @override
  String get markComplete => 'علامت‌گذاری به‌عنوان تکمیل شده';

  @override
  String get actionItemDeleted => 'وظیفه حذف شد';

  @override
  String get failedToDeleteActionItem => 'خطا در حذف وظیفه';

  @override
  String get deleteActionItemConfirmTitle => 'حذف وظیفه';

  @override
  String get deleteActionItemConfirmMessage => 'این وظیفه حذف شود؟';

  @override
  String get appLanguage => 'زبان برنامه';

  @override
  String get appInterfaceSectionTitle => 'رابط برنامه';

  @override
  String get speechTranscriptionSectionTitle => 'سخن و رونویسی';

  @override
  String get languageSettingsHelperText =>
      'زبان برنامه منوها و دکمه‌ها را تغییر می‌دهد. زبان اصلی بر نحوه رونویسی ضبط‌های شما تأثیر می‌گذارد.';

  @override
  String get translationNotice => 'اطلاع ترجمه';

  @override
  String get translationNoticeMessage =>
      'Omi گفتگو‌های شما را به زبان اصلی شما ترجمه می‌کند. هر زمانی در Settings → Profiles آن را به‌روزرسانی کنید.';

  @override
  String get pleaseCheckInternetConnection => 'لطفاً اتصال اینترنت خود را بررسی کنید و دوباره تلاش کنید';

  @override
  String get pleaseSelectReason => 'لطفاً دلیلی را انتخاب کنید';

  @override
  String get tellUsMoreWhatWentWrong => 'بیشتر در مورد آنچه اشتباه رفته است به ما بگویید…';

  @override
  String get selectText => 'انتخاب متن';

  @override
  String maximumGoalsAllowed(int count) {
    return 'حداکثر $count اهداف مجاز است';
  }

  @override
  String get conversationCannotBeMerged => 'این گفتگو نمی‌تواند ادغام شود (قفل شده یا در حال ادغام)';

  @override
  String get pleaseEnterFolderName => 'لطفاً نام پوشه را وارد کنید';

  @override
  String get failedToCreateFolder => 'خطا در ایجاد پوشه';

  @override
  String get failedToUpdateFolder => 'خطا در به‌روزرسانی پوشه';

  @override
  String get folderName => 'نام پوشه';

  @override
  String get descriptionOptional => 'توضیح (اختیاری)';

  @override
  String get failedToDeleteFolder => 'حذف پوشه ناموفق بود';

  @override
  String get editFolder => 'ویرایش پوشه';

  @override
  String get deleteFolder => 'حذف پوشه';

  @override
  String get transcriptCopiedToClipboard => 'رونوشت به کلیپ بورد کپی شد';

  @override
  String get summaryCopiedToClipboard => 'خلاصه به کلیپ بورد کپی شد';

  @override
  String get conversationUrlCouldNotBeShared => 'URL گفتگو را نتوانستیم اشتراک‌گذاری کنیم.';

  @override
  String get urlCopiedToClipboard => 'URL به کلیپ بورد کپی شد';

  @override
  String get exportTranscript => 'صادرات رونوشت';

  @override
  String get exportSummary => 'صادرات خلاصه';

  @override
  String get exportButton => 'صادرات';

  @override
  String get actionItemsCopiedToClipboard => 'وظایف در کلیپ‌بورد کپی شد';

  @override
  String get summarize => 'خلاصه سازی';

  @override
  String get generateSummary => 'تولید خلاصه';

  @override
  String get conversationNotFoundOrDeleted => 'گفتگو یافت نشد یا حذف شده است';

  @override
  String get deleteMemory => 'حذف یادآوری';

  @override
  String get thisActionCannotBeUndone => 'این کار قابل بازگشت نیست.';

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
  String get noMemoriesInCategory => 'هیچ یادآوری در این دسته‌بندی وجود ندارد';

  @override
  String get addYourFirstMemory => 'اولین یادآوری خود را اضافه کنید';

  @override
  String get firmwareDisconnectUsb => 'قطع اتصال USB';

  @override
  String get firmwareUsbWarning => 'اتصال USB در حین بروزرسانی ممکن است دستگاه شما را آسیب برساند.';

  @override
  String get firmwareBatteryRequirement => 'شارژ باتری بالای 30 درصد';

  @override
  String get firmwareEnsureBattery => 'مطمئن شوید دستگاه شما 30 درصد شارژ دارد.';

  @override
  String get firmwareStableConnection => 'اتصال پایدار';

  @override
  String get firmwareConnectWifi => 'به Wi-Fi یا شبکه محمول متصل شوید.';

  @override
  String failedToStartUpdate(String error) {
    return 'شروع بروزرسانی ناموفق بود: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'قبل از بروزرسانی، مطمئن شوید:';

  @override
  String get confirmed => 'تأیید شد!';

  @override
  String get release => 'انتشار';

  @override
  String get slideToUpdate => 'برای بروزرسانی بکشید';

  @override
  String copiedToClipboard(String title) {
    return '$title به کلیپ بورد کپی شد';
  }

  @override
  String get batteryLevel => 'سطح باتری';

  @override
  String get charging => 'در حال شارژ';

  @override
  String get productUpdate => 'بروزرسانی محصول';

  @override
  String get offline => 'آفلاین';

  @override
  String get available => 'دستیاب';

  @override
  String get unpairDeviceDialogTitle => 'جدا کردن دستگاه';

  @override
  String get unpairDeviceDialogMessage =>
      'این کار دستگاه را جدا می‌کند تا بتوان آن را به تلفن دیگری متصل کرد. برای تکمیل فرآیند، باید به تنظیمات > Bluetooth رفته و دستگاه را فراموش کنید.';

  @override
  String get unpair => 'جدا کردن';

  @override
  String get unpairAndForgetDevice => 'جدا کردن و فراموش کردن دستگاه';

  @override
  String get unknownDevice => 'نامشخص';

  @override
  String get unknown => 'نامشخص';

  @override
  String get productName => 'نام محصول';

  @override
  String get serialNumber => 'شماره سریال';

  @override
  String get connected => 'متصل';

  @override
  String get privacyPolicyTitle => 'سیاست حریم خصوصی';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label کپی شد';
  }

  @override
  String get noApiKeysYet => 'هیچ کلید API وجود ندارد';

  @override
  String get createKeyToGetStarted => 'کلید را برای شروع ایجاد کنید';

  @override
  String get setWhenConversationsAutoEnd => 'Omi چقدر در سکوت صبر کند پیش از پایان دادن به گفتگو';

  @override
  String get importDataFromOtherSources => 'واردات داده از منابع دیگر';

  @override
  String get debugAndDiagnostics => 'اشکال‌زدایی و تشخیص';

  @override
  String get autoDeletesAfter3Days => 'به‌طور خودکار بعد از 3 روز حذف می‌شود.';

  @override
  String get helpsDiagnoseIssues => 'کمک به تشخیص مشکلات';

  @override
  String get exportStartedMessage => 'صادرات شروع شد. این کار ممکن است چند ثانیه طول بکشد…';

  @override
  String get exportConversationsToJson => 'صادرات گفتگوها به فایل JSON';

  @override
  String get knowledgeGraphDeletedSuccess => 'نمودار دانش با موفقیت حذف شد';

  @override
  String failedToDeleteGraph(String error) {
    return 'حذف نمودار ناموفق بود: $error';
  }

  @override
  String get connectAiAssistantsToData => 'دستیارهای هوش مصنوعی را به داده‌های خود متصل کنید';

  @override
  String get realTimeTranscript => 'رونوشت بلادرنگ';

  @override
  String get experimental => 'تجربی';

  @override
  String get transcriptionDiagnostics => 'تشخیص تبدیل گفتار به متن';

  @override
  String get detailedDiagnosticMessages => 'پیام‌های تشخیص تفصیلی';

  @override
  String get followUpQuestions => 'سؤالات دنبال‌کننده';

  @override
  String get suggestQuestionsAfterConversations => 'پیشنهاد سؤالات بعد از گفتگوها';

  @override
  String get goalTracker => 'ردیاب اهداف';

  @override
  String get trackPersonalGoalsOnHomepage => 'ردیابی اهداف شخصی خود در صفحه اصلی';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'توضیح وظیفه نمی‌تواند خالی باشد';

  @override
  String get saved => 'ذخیره شد';

  @override
  String get overdue => 'تأخیری';

  @override
  String get failedToUpdateDueDate => 'بروزرسانی تاریخ سررسید ناموفق بود';

  @override
  String get markIncomplete => 'علامت‌گذاری به‌عنوان ناتمام';

  @override
  String get editDueDate => 'ویرایش تاریخ سررسید';

  @override
  String get setDueDate => 'تنظیم تاریخ سررسید';

  @override
  String get clearDueDate => 'پاک کردن تاریخ سررسید';

  @override
  String get failedToClearDueDate => 'پاک کردن تاریخ سررسید ناموفق بود';

  @override
  String get mondayAbbr => 'د';

  @override
  String get tuesdayAbbr => 'س';

  @override
  String get wednesdayAbbr => 'چ';

  @override
  String get thursdayAbbr => 'پ';

  @override
  String get fridayAbbr => 'ج';

  @override
  String get saturdayAbbr => 'ش';

  @override
  String get sundayAbbr => 'ی';

  @override
  String get howDoesItWork => 'چگونه کار می‌کند؟';

  @override
  String get sdCardSyncDescription => 'همگام‌سازی کارت SD، یادآوری‌های شما را از کارت SD به برنامه وارد می‌کند';

  @override
  String get checksForAudioFiles => 'بررسی فایل‌های صوتی در کارت SD';

  @override
  String get omiSyncsAudioFiles => 'سپس Omi فایل‌های صوتی را با سرور همگام می‌کند';

  @override
  String get serverProcessesAudio => 'سرور فایل‌های صوتی را پردازش می‌کند و یادآوری‌ها را ایجاد می‌کند';

  @override
  String get youreAllSet => 'شما آماده‌اید!';

  @override
  String get startUsingOmi => 'شروع استفاده از Omi';

  @override
  String get back => 'بازگشت';

  @override
  String get keyboardShortcuts => 'میانبرهای صفحه‌کلید';

  @override
  String get toggleControlBar => 'تبدیل نوار کنترل';

  @override
  String get pressKeys => 'کلیدها را فشار دهید…';

  @override
  String get cmdRequired => '⌘ مورد نیاز است';

  @override
  String get invalidKey => 'کلید نامعتبر';

  @override
  String get space => 'فاصله';

  @override
  String get search => 'جستجو';

  @override
  String get searchPlaceholder => 'جستجو';

  @override
  String get untitledConversation => 'گفتگوی بدون عنوان';

  @override
  String countRemaining(String count) {
    return '$count باقی‌مانده';
  }

  @override
  String get addGoal => 'افزودن هدف';

  @override
  String get editGoal => 'ویرایش هدف';

  @override
  String get icon => 'نماد';

  @override
  String get goalTitle => 'عنوان هدف';

  @override
  String get current => 'فعلی';

  @override
  String get target => 'هدف';

  @override
  String get saveGoal => 'ذخیره';

  @override
  String get goals => 'اهداف';

  @override
  String get tapToAddGoal => 'برای افزودن هدف ضربه بزنید';

  @override
  String welcomeBack(String name) {
    return 'خوش‌آمدید، $name';
  }

  @override
  String get yourConversations => 'گفتگوهای شما';

  @override
  String get reviewAndManageConversations => 'بررسی و مدیریت گفتگوهای ضبط‌شده خود';

  @override
  String get useMobileAppToCapture => 'برای ضبط صوت از برنامه موبایل خود استفاده کنید';

  @override
  String get showAll => 'نمایش همه';

  @override
  String get noTasksForToday => 'امروز هیچ وظیفه‌ای وجود ندارد.\nاز Omi وظایف بیشتری بخواهید یا به‌صورت دستی بسازید.';

  @override
  String get dailyScore => 'امتیاز روزانه';

  @override
  String get searchResults => 'نتایج جستجو';

  @override
  String get actionItems => 'وظایف';

  @override
  String get tasksToday => 'امروز';

  @override
  String get tasksTomorrow => 'فردا';

  @override
  String get tasksNoDeadline => 'بدون سررسید';

  @override
  String get tasksLater => 'بعدتر';

  @override
  String get loadingTasks => 'در حال بارگذاری وظایف…';

  @override
  String get tasks => 'وظایف';

  @override
  String get swipeTasksToIndent => 'برای تورفتگی وظایف را بکشید، بین دسته‌بندی‌ها بکشید';

  @override
  String get create => 'ایجاد';

  @override
  String get noTasksYet => 'هیچ وظیفه‌ای وجود ندارد';

  @override
  String get tasksFromConversationsWillAppear =>
      'وظایف از گفتگوهای شما در اینجا ظاهر می‌شوند.\nبرای افزودن دستی بر روی ایجاد کلیک کنید.';

  @override
  String get monthJan => 'ژان';

  @override
  String get monthFeb => 'فور';

  @override
  String get monthMar => 'مار';

  @override
  String get monthApr => 'آپر';

  @override
  String get monthMay => 'می';

  @override
  String get monthJun => 'ژوئ';

  @override
  String get monthJul => 'جول';

  @override
  String get monthAug => 'اوت';

  @override
  String get monthSep => 'سپت';

  @override
  String get monthOct => 'اکت';

  @override
  String get monthNov => 'نوا';

  @override
  String get monthDec => 'دسا';

  @override
  String get timePM => 'بعدازظهر';

  @override
  String get timeAM => 'قبل‌ازظهر';

  @override
  String get actionItemUpdatedSuccessfully => 'وظیفه با موفقیت به‌روزرسانی شد';

  @override
  String get actionItemCreatedSuccessfully => 'وظیفه با موفقیت ایجاد شد';

  @override
  String get actionItemDeletedSuccessfully => 'وظیفه با موفقیت حذف شد';

  @override
  String get deleteActionItem => 'حذف وظیفه';

  @override
  String get deleteActionItemConfirmation => 'این وظیفه حذف شود؟ این کار قابل بازگشت نیست.';

  @override
  String get enterActionItemDescription => 'توضیح وظیفه را وارد کنید';

  @override
  String get markAsCompleted => 'علامت‌گذاری به‌عنوان تکمیل‌شده';

  @override
  String get setDueDateAndTime => 'تنظیم تاریخ و زمان سررسید';

  @override
  String get reloadingApps => 'در حال بارگذاری مجدد برنامه‌ها…';

  @override
  String get loadingApps => 'در حال بارگذاری برنامه‌ها…';

  @override
  String get browseInstallCreateApps => 'جستجو، نصب و ایجاد برنامه‌ها';

  @override
  String get all => 'همه';

  @override
  String get open => 'باز کردن';

  @override
  String get install => 'نصب';

  @override
  String get noAppsAvailable => 'هیچ برنامه‌ای در دسترس نیست';

  @override
  String get unableToLoadApps => 'نتوانستیم برنامه‌ها را بارگذاری کنیم';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'سعی کنید شرایط جستجو یا فیلترها را تنظیم کنید';

  @override
  String get checkBackLaterForNewApps => 'بعدتر برای برنامه‌های جدید بازگردید';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'لطفا اتصال اینترنت خود را بررسی کنید و دوباره تلاش کنید';

  @override
  String get createNewApp => 'ایجاد برنامه جدید';

  @override
  String get buildSubmitCustomOmiApp => 'ساخت و ارسال برنامه Omi سفارشی خود';

  @override
  String get submittingYourApp => 'درحال ارسال برنامه شما…';

  @override
  String get preparingFormForYou => 'فرم را برای شما آماده می‌کنیم…';

  @override
  String get appDetails => 'جزئیات برنامه';

  @override
  String get paymentDetails => 'جزئیات پرداخت';

  @override
  String get previewAndScreenshots => 'پیش‌نمایش و عکس‌های صفحه';

  @override
  String get appCapabilities => 'توانایی‌های برنامه';

  @override
  String get aiPrompts => 'دستورالعمل‌های هوش مصنوعی';

  @override
  String get chatPrompt => 'دستورالعمل چت';

  @override
  String get chatPromptPlaceholder =>
      'شما یک برنامه عالی هستید، کار شما پاسخ‌دهی به سؤالات کاربر و خوب احساس کردن آنها است…';

  @override
  String get conversationPrompt => 'دستورالعمل گفتگو';

  @override
  String get conversationPromptPlaceholder => 'شما یک برنامه عالی هستید، رونوشت و خلاصه یک گفتگو را دریافت خواهید کرد…';

  @override
  String get notificationScopes => 'محدوده‌های اطلاع‌رسانی';

  @override
  String get appPrivacyAndTerms => 'حریم خصوصی و شرایط برنامه';

  @override
  String get makeMyAppPublic => 'برنامه خود را عمومی کنید';

  @override
  String get submitAppTermsAgreement =>
      'با ارسال این برنامه، من با شرایط خدمات و سیاست حریم خصوصی Omi AI موافقت می‌کنم';

  @override
  String get submitApp => 'ارسال برنامه';

  @override
  String get needHelpGettingStarted => 'برای شروع کمک نیاز دارید؟';

  @override
  String get clickHereForAppBuildingGuides => 'برای راهنماهای ساخت برنامه و مستندات اینجا کلیک کنید';

  @override
  String get submitAppQuestion => 'ارسال برنامه؟';

  @override
  String get submitAppPublicDescription =>
      'برنامه شما بررسی می‌شود و عمومی می‌شود. می‌توانید بلافاصله از آن استفاده کنید، حتی در حین بررسی!';

  @override
  String get submitAppPrivateDescription =>
      'برنامه شما بررسی می‌شود و به‌صورت خصوصی برای شما در دسترس قرار می‌گیرد. می‌توانید بلافاصله از آن استفاده کنید، حتی در حین بررسی!';

  @override
  String get startEarning => 'شروع به درآمد! 💰';

  @override
  String get connectStripeOrPayPal => 'Stripe یا PayPal را متصل کنید تا برای برنامه خود پرداخت دریافت کنید.';

  @override
  String get connectNow => 'اتصال کنید';

  @override
  String get installsCount => 'نصب‌ها';

  @override
  String get uninstallApp => 'حذف نصب برنامه';

  @override
  String get subscribe => 'اشتراک';

  @override
  String get dataAccessNotice => 'اطلاع دسترسی به داده';

  @override
  String get dataAccessWarning =>
      'این برنامه به داده‌های شما دسترسی خواهد داشت. Omi AI مسئول نحوه استفاده، تغییر یا حذف داده‌های شما توسط این برنامه نیست';

  @override
  String get installApp => 'نصب برنامه';

  @override
  String get betaTesterNotice =>
      'شما یک آزمایشگر بتا برای این برنامه هستید. هنوز عمومی نیست. پس از تأیید عمومی می‌شود.';

  @override
  String get appUnderReviewOwner =>
      'برنامه شما در حال بررسی است و تنها برای شما قابل مشاهده است. پس از تأیید عمومی می‌شود.';

  @override
  String get appRejectedNotice =>
      'برنامه شما رد شده است. لطفا جزئیات برنامه را به‌روز کنید و برای بررسی مجدد ارسال کنید.';

  @override
  String get setupSteps => 'مراحل راه‌اندازی';

  @override
  String get setupInstructions => 'دستورالعمل‌های راه‌اندازی';

  @override
  String get integrationInstructions => 'دستورالعمل‌های یکپارچگی';

  @override
  String get preview => 'پیش‌نمایش';

  @override
  String get aboutTheApp => 'درباره برنامه';

  @override
  String get chatPersonality => 'شخصیت چت';

  @override
  String get ratingsAndReviews => 'امتیازات و نظرات';

  @override
  String get noRatings => 'بدون امتیاز';

  @override
  String ratingsCount(String count) {
    return '$count+ امتیاز';
  }

  @override
  String get errorActivatingApp => 'خطا در فعال‌سازی برنامه';

  @override
  String get integrationSetupRequired => 'اگر این یک برنامه یکپارچگی است، مطمئن شوید که راه‌اندازی تکمیل شده است.';

  @override
  String get installed => 'نصب‌شده';

  @override
  String get appIdLabel => 'شناسه برنامه';

  @override
  String get appNameLabel => 'نام برنامه';

  @override
  String get appNamePlaceholder => 'برنامه فوق‌العاده من';

  @override
  String get pleaseEnterAppName => 'لطفا نام برنامه را وارد کنید';

  @override
  String get categoryLabel => 'دسته‌بندی';

  @override
  String get selectCategory => 'انتخاب دسته‌بندی';

  @override
  String get descriptionLabel => 'توضیح';

  @override
  String get appDescriptionPlaceholder =>
      'برنامه فوق‌العاده من یک برنامه عالی است که کارهای فوق‌العاده انجام می‌دهد. این بهترین برنامه است!';

  @override
  String get pleaseProvideValidDescription => 'لطفا توضیح معتبری بدهید';

  @override
  String get appPricingLabel => 'قیمت برنامه';

  @override
  String get noneSelected => 'هیچ کدام انتخاب نشده';

  @override
  String get appIdCopiedToClipboard => 'شناسه برنامه به کلیپ بورد کپی شد';

  @override
  String get appCategoryModalTitle => 'دسته‌بندی برنامه';

  @override
  String get pricingFree => 'رایگان';

  @override
  String get pricingPaid => 'پولی';

  @override
  String get loadingCapabilities => 'در حال بارگذاری توانایی‌ها…';

  @override
  String get filterInstalled => 'نصب‌شده';

  @override
  String get filterMyApps => 'برنامه‌های من';

  @override
  String get clearSelection => 'پاک کردن انتخاب';

  @override
  String get filterCategory => 'دسته‌بندی';

  @override
  String get rating4PlusStars => '4+ ستاره';

  @override
  String get rating3PlusStars => '3+ ستاره';

  @override
  String get rating2PlusStars => '2+ ستاره';

  @override
  String get rating1PlusStars => '1+ ستاره';

  @override
  String get filterRating => 'امتیاز';

  @override
  String get filterCapabilities => 'توانایی‌ها';

  @override
  String get noNotificationScopesAvailable => 'هیچ محدوده اطلاع‌رسانی در دسترس نیست';

  @override
  String get popularApps => 'برنامه‌های محبوب';

  @override
  String get pleaseProvidePrompt => 'لطفا دستورالعمل بدهید';

  @override
  String chatWithAppName(String appName) {
    return 'چت با $appName';
  }

  @override
  String get defaultAiAssistant => 'دستیار هوش مصنوعی پیش‌فرض';

  @override
  String get readyToChat => '✨ آماده برای چت!';

  @override
  String get connectionNeeded => '🌐 اتصال لازم است';

  @override
  String get checkInternetConnection => 'لطفا اتصال اینترنت خود را بررسی کنید';

  @override
  String get wasThisHelpful => 'آیا این مفید بود؟';

  @override
  String get thankYouForFeedback => 'از بازخورد شما سپاسگزاریم!';

  @override
  String get maxFilesUploadError => 'شما می‌توانید فقط 4 فایل را همزمان آپلود کنید';

  @override
  String get attachedFiles => '📎 فایل‌های پیوست‌شده';

  @override
  String get takePhoto => 'گرفتن عکس';

  @override
  String get captureWithCamera => 'ضبط با دوربین';

  @override
  String get selectImages => 'انتخاب تصاویر';

  @override
  String get chooseFromGallery => 'انتخاب از گالری';

  @override
  String get selectFile => 'انتخاب یک فایل';

  @override
  String get chooseAnyFileType => 'انتخاب هر نوع فایل';

  @override
  String get cannotReportOwnMessages => 'نمی‌توانید پیام‌های خود را گزارش کنید';

  @override
  String get messageReportedSuccessfully => '✅ پیام با موفقیت گزارش شد';

  @override
  String get confirmReportMessage => 'این پیام گزارش شود؟';

  @override
  String get selectChatAssistant => 'انتخاب دستیار چت';

  @override
  String get enableMoreApps => 'فعال‌سازی برنامه‌های بیشتر';

  @override
  String get chatCleared => 'چت پاک شد';

  @override
  String get clearChatTitle => 'پاک کردن چت؟';

  @override
  String get confirmClearChat => 'این گفتگو پاک شود؟ این کار قابل بازگشت نیست.';

  @override
  String get copy => 'کپی';

  @override
  String get share => 'اشتراک‌گذاری';

  @override
  String get report => 'گزارش';

  @override
  String get microphonePermissionRequired => 'برای تماس، اجازه میکروفون لازم است';

  @override
  String get microphonePermissionDenied =>
      'اجازه میکروفون رد شد. لطفا اجازه را در تنظیمات سیستم > حریم خصوصی و امنیت > میکروفون بدهید.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'بررسی اجازه میکروفون ناموفق بود: $error';
  }

  @override
  String get failedToTranscribeAudio => 'تبدیل صوت به متن ناموفق بود';

  @override
  String get transcribing => 'درحال تبدیل…';

  @override
  String get discardedConversation => 'گفتگوی دورریخته‌شده';

  @override
  String get at => 'در';

  @override
  String get from => 'از';

  @override
  String get copied => 'کپی شد';

  @override
  String get copyLink => 'کپی پیوند';

  @override
  String get hideTranscript => 'پنهان کردن رونوشت';

  @override
  String get viewTranscript => 'مشاهده رونوشت';

  @override
  String get conversationDetails => 'جزئیات گفتگو';

  @override
  String get transcript => 'رونوشت';

  @override
  String segmentsCount(int count) {
    return '$count بخش';
  }

  @override
  String get noTranscriptAvailable => 'رونوشتی در دسترس نیست';

  @override
  String get noTranscriptMessage => 'این گفتگو رونوشت ندارد.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'URL گفتگو را نتوانستیم ایجاد کنیم.';

  @override
  String get failedToGenerateConversationLink => 'ایجاد پیوند گفتگو ناموفق بود';

  @override
  String get failedToGenerateShareLink => 'ایجاد پیوند اشتراک‌گذاری ناموفق بود';

  @override
  String get reloadingConversations => 'در حال بارگذاری مجدد گفتگوها…';

  @override
  String get user => 'کاربر';

  @override
  String get starred => 'ستاره‌دار';

  @override
  String get date => 'تاریخ';

  @override
  String get noResultsFound => 'نتیجه‌ای یافت نشد';

  @override
  String get tryAdjustingSearchTerms => 'سعی کنید شرایط جستجو را تنظیم کنید';

  @override
  String get starConversationsToFindQuickly => 'گفتگوها را ستاره‌دار کنید تا بتوانید به سرعت آنها را اینجا پیدا کنید';

  @override
  String noConversationsOnDate(String date) {
    return 'گفتگویی در $date وجود ندارد';
  }

  @override
  String get trySelectingDifferentDate => 'سعی کنید تاریخ متفاوتی را انتخاب کنید';

  @override
  String get conversations => 'گفتگوها';

  @override
  String get chat => 'چت';

  @override
  String get actions => 'اقدامات';

  @override
  String get syncAvailable => 'همگام‌سازی در دسترس';

  @override
  String get referAFriend => 'معرفی یک دوست';

  @override
  String get help => 'کمک';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'ارتقا به Omi Pro';

  @override
  String get getOmiDevice => 'دستگاه Omi را بگیرید';

  @override
  String get loadingMemories => 'در حال بارگذاری یادآوری‌ها…';

  @override
  String get allMemories => 'تمام یادآوری‌ها';

  @override
  String get aboutYou => 'درباره شما';

  @override
  String get manual => 'دستی';

  @override
  String get loadingYourMemories => 'در حال بارگذاری یادآوری‌های شما…';

  @override
  String get createYourFirstMemory => 'اولین یادآوری خود را ایجاد کنید تا شروع کنید';

  @override
  String get tryAdjustingFilter => 'سعی کنید جستجو یا فیلتر خود را تنظیم کنید';

  @override
  String get whatWouldYouLikeToRemember => 'می‌خواهید چه چیزی را یاد بگیرید؟';

  @override
  String get category => 'دسته‌بندی';

  @override
  String get public => 'عمومی';

  @override
  String get transcriptEditLimitReached => 'این رونوشت به سقف تعداد ویرایش‌ها رسیده است. تغییر شما ذخیره نشد.';

  @override
  String get failedToSaveCheckConnection => 'ذخیره ناموفق بود. لطفا اتصال خود را بررسی کنید.';

  @override
  String get createMemory => 'ایجاد یادآوری';

  @override
  String get deleteMemoryConfirmation => 'این خاطره حذف شود؟ این کار قابل بازگشت نیست.';

  @override
  String get makePrivate => 'خصوصی کردن';

  @override
  String get total => 'کل';

  @override
  String get makeAllMemoriesPrivate => 'تمام یادآوری‌ها را خصوصی کنید';

  @override
  String get makeAllMemoriesPublic => 'تمام یادآوری‌ها را عمومی کنید';

  @override
  String get permanentlyRemoveAllMemories => 'حذف دائمی تمام یادآوری‌ها از Omi';

  @override
  String get allMemoriesAreNowPrivate => 'تمام یادآوری‌ها اکنون خصوصی هستند';

  @override
  String get allMemoriesAreNowPublic => 'تمام یادآوری‌ها اکنون عمومی هستند';

  @override
  String get clearOmisMemory => 'پاک کردن حافظه Omi';

  @override
  String clearMemoryConfirmation(int count) {
    return 'همه $count خاطره حذف می‌شوند. این کار قابل بازگشت نیست.';
  }

  @override
  String get omisMemoryCleared => 'حافظه Omi درباره شما پاک شده است';

  @override
  String get welcomeToOmi => 'خوش‌آمدید به Omi';

  @override
  String get continueWithApple => 'ادامه با Apple';

  @override
  String get continueWithGoogle => 'ادامه با Google';

  @override
  String get byContinuingYouAgree => 'با ادامه، شما موافقت می‌کنید با ';

  @override
  String get termsOfService => 'شرایط خدمات';

  @override
  String get and => ' و ';

  @override
  String get dataAndPrivacy => 'داده‌ها و حریم‌خصوصی';

  @override
  String get secureAuthViaAppleId => 'احراز هویت امن از طریق Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'احراز هویت امن از طریق حساب Google';

  @override
  String get whatWeCollect => 'آنچه ما جمع‌آوری می‌کنیم';

  @override
  String get dataCollectionMessage =>
      'با ادامه، گفتگوهای شما، ضبط‌ها و اطلاعات شخصی به‌طور ایمن در سرورهای ما ذخیره می‌شوند تا بینش‌های مبتنی بر هوش مصنوعی ارائه دهند و تمام ویژگی‌های برنامه را فعال کنند.';

  @override
  String get dataProtection => 'محافظت از داده‌ها';

  @override
  String get yourDataIsProtected => 'داده‌های شما محافظت شده و تحت حاکمیت ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'لطفاً زبان اصلی خود را انتخاب کنید';

  @override
  String get chooseYourLanguage => 'زبان خود را انتخاب کنید';

  @override
  String get searchLanguages => 'جستجو زبان‌ها';

  @override
  String get selectALanguage => 'یک زبان را انتخاب کنید';

  @override
  String get tryDifferentSearchTerm => 'یک واژه جستجویی متفاوت را امتحان کنید';

  @override
  String get pleaseEnterYourName => 'لطفاً نام خود را وارد کنید';

  @override
  String get nameMustBeAtLeast2Characters => 'نام باید حداقل ۲ کاراکتر باشد';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'به ما بگویید چگونه می‌خواهید صدا زده شوید. این به شخصی‌سازی تجربه Omi شما کمک می‌کند.';

  @override
  String charactersCount(int count) {
    return '$count کاراکتر';
  }

  @override
  String get microphoneAccess => 'دسترسی میکروفن';

  @override
  String get recordAudioConversations => 'ضبط گفتگوهای صوتی';

  @override
  String get screenRecording => 'ضبط صفحه';

  @override
  String get captureSystemAudioFromMeetings => 'ثبت صوت سیستم از جلسات';

  @override
  String get screenRecordingDescription =>
      'Omi برای ثبت صوت سیستم از جلسات مبتنی بر مرورگر شما به مجوز ضبط صفحه نیاز دارد.';

  @override
  String get accessibility => 'دسترسی‌پذیری';

  @override
  String get detectBrowserBasedMeetings => 'تشخیص جلسات مبتنی بر مرورگر';

  @override
  String get accessibilityDescription =>
      'Omi برای تشخیص زمانی که به جلسات Zoom، Meet یا Teams در مرورگر خود پیوند می‌زنید به مجوز دسترسی‌پذیری نیاز دارد.';

  @override
  String get pleaseWait => 'لطفاً منتظر بمانید…';

  @override
  String get joinTheCommunity => 'به جامعه بپیوندید!';

  @override
  String get loadingProfile => 'در حال بارگذاری پروفایل…';

  @override
  String get profileSettings => 'تنظیمات پروفایل';

  @override
  String get noEmailSet => 'ایمیلی تنظیم نشده';

  @override
  String get userIdCopiedToClipboard => 'ID کاربر در کلیپ‌بورد کپی شد';

  @override
  String get yourInformation => 'اطلاعات شما';

  @override
  String get setYourName => 'نام خود را تنظیم کنید';

  @override
  String get changeYourName => 'نام خود را تغییر دهید';

  @override
  String get voiceAndPeople => 'صوت و افراد';

  @override
  String get teachOmiYourVoice => 'Omi را صدای خود را یاد دهید';

  @override
  String get tellOmiWhoSaidIt => 'به Omi بگویید کی آن را گفت 🗣️';

  @override
  String get payment => 'پرداخت';

  @override
  String get addOrChangeYourPaymentMethod => 'روش پرداخت خود را اضافه یا تغییر دهید';

  @override
  String get preferences => 'ترجیحات';

  @override
  String get helpImproveOmiBySharing => 'با اشتراک‌گذاری داده‌های تحلیلی ناشناس به بهبود Omi کمک کنید';

  @override
  String get deleteAccount => 'حذف حساب';

  @override
  String get deleteYourAccountAndAllData => 'حساب خود و تمام داده‌های خود را حذف کنید';

  @override
  String get clearLogs => 'پاک کردن گزارش‌ها';

  @override
  String get debugLogsCleared => 'گزارش‌های اشکال‌زدایی پاک شدند';

  @override
  String get exportConversations => 'صادر کردن گفتگوها';

  @override
  String get exportAllConversationsToJson => 'تمام گفتگوهای خود را به یک فایل JSON صادر کنید.';

  @override
  String get conversationsExportStarted =>
      'صادرات گفتگوها آغاز شد. این ممکن است چند ثانیه طول بکشد، لطفاً منتظر بمانید.';

  @override
  String get mcpDescription =>
      'برای اتصال Omi به برنامه‌های دیگر برای خواندن، جستجو و مدیریت خاطرات و گفتگوهای خود. یک کلید ایجاد کنید تا شروع کنید.';

  @override
  String get apiKeys => 'کلیدهای API';

  @override
  String errorLabel(String error) {
    return 'خطا: $error';
  }

  @override
  String get noApiKeysFound => 'کلید API پیدا نشد. یکی ایجاد کنید تا شروع کنید.';

  @override
  String get advancedSettings => 'تنظیمات پیشرفته';

  @override
  String get triggersWhenNewConversationCreated => 'زمانی که یک گفتگوی جدید ایجاد شود فعال می‌شود.';

  @override
  String get triggersWhenNewTranscriptReceived => 'زمانی که رونوشت جدیدی دریافت شود فعال می‌شود.';

  @override
  String get realtimeAudioBytes => 'بایت‌های صوتی بلادرنگ';

  @override
  String get triggersWhenAudioBytesReceived => 'زمانی که بایت‌های صوتی دریافت شوند فعال می‌شود.';

  @override
  String get everyXSeconds => 'هر x ثانیه';

  @override
  String get triggersWhenDaySummaryGenerated => 'زمانی که خلاصه روزانه ایجاد شود فعال می‌شود.';

  @override
  String get tryLatestExperimentalFeatures => 'آخرین ویژگی‌های آزمایشی را از تیم Omi امتحان کنید.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'وضعیت تشخیصی سرویس رونویسی';

  @override
  String get enableDetailedDiagnosticMessages => 'پیام‌های تشخیصی دقیق از سرویس رونویسی را فعال کنید';

  @override
  String get autoCreateAndTagNewSpeakers => 'ایجاد و برچسب‌گذاری خودکار سخنرانان جدید';

  @override
  String get automaticallyCreateNewPerson => 'زمانی که نام در رونوشت تشخیص داده شود، یک فرد جدید ایجاد کنید.';

  @override
  String get pilotFeatures => 'ویژگی‌های آزمایشی';

  @override
  String get pilotFeaturesDescription => 'این ویژگی‌ها آزمایشات هستند و هیچ پشتیبانی تضمین نشده است.';

  @override
  String get suggestFollowUpQuestion => 'سؤال پیگیری را پیشنهاد کنید';

  @override
  String get saveSettings => 'ذخیره تنظیمات';

  @override
  String get syncingDeveloperSettings => 'در حال همگام‌سازی تنظیمات توسعه‌دهنده…';

  @override
  String get summary => 'خلاصه';

  @override
  String get auto => 'خودکار';

  @override
  String get noSummaryForApp => 'خلاصه‌ای برای این برنامه دردسترس نیست. برنامه دیگری را امتحان کنید برای نتایج بهتر.';

  @override
  String get tryAnotherApp => 'برنامه دیگر را امتحان کنید';

  @override
  String generatedBy(String appName) {
    return 'تولید شده توسط $appName';
  }

  @override
  String get overview => 'نمای کلی';

  @override
  String get otherAppResults => 'نتایج برنامه دیگر';

  @override
  String get unknownApp => 'برنامه نامشخص';

  @override
  String get noSummaryAvailable => 'خلاصه‌ای دردسترس نیست';

  @override
  String get conversationNoSummaryYet => 'این گفتگو هنوز خلاصه‌ای ندارد.';

  @override
  String get chooseSummarizationApp => 'برنامه خلاصه‌سازی را انتخاب کنید';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName به عنوان برنامه خلاصه‌سازی پیش‌فرض تنظیم شد';
  }

  @override
  String get letOmiChooseAutomatically => 'اجازه دهید Omi بهترین برنامه را به طور خودکار انتخاب کند';

  @override
  String get deleteConversationConfirmation => 'این گفتگو حذف شود؟ این کار قابل بازگشت نیست.';

  @override
  String get conversationDeleted => 'گفتگو حذف شد';

  @override
  String get generatingLink => 'در حال ایجاد پیوند…';

  @override
  String get editConversation => 'ویرایش گفتگو';

  @override
  String get conversationLinkCopiedToClipboard => 'پیوند گفتگو در کلیپ‌بورد کپی شد';

  @override
  String get conversationTranscriptCopiedToClipboard => 'رونوشت گفتگو در کلیپ‌بورد کپی شد';

  @override
  String get editConversationDialogTitle => 'ویرایش گفتگو';

  @override
  String get changeTheConversationTitle => 'عنوان گفتگو را تغییر دهید';

  @override
  String get conversationTitle => 'عنوان گفتگو';

  @override
  String get enterConversationTitle => 'عنوان گفتگو را وارد کنید…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'عنوان گفتگو با موفقیت به‌روز شد';

  @override
  String get failedToUpdateConversationTitle => 'به‌روزرسانی عنوان گفتگو ناموفق بود';

  @override
  String get errorUpdatingConversationTitle => 'خطا در به‌روزرسانی عنوان گفتگو';

  @override
  String get settingUp => 'در حال تنظیم…';

  @override
  String get startYourFirstRecording => 'اولین ضبط خود را شروع کنید';

  @override
  String get preparingSystemAudioCapture => 'در حال آماده‌سازی ثبت صوت سیستم';

  @override
  String get reconnecting => 'در حال اتصال مجدد…';

  @override
  String get recordingActive => 'ضبط فعال است';

  @override
  String get startRecording => 'شروع ضبط';

  @override
  String resumingInCountdown(String countdown) {
    return 'ادامه در ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'برای ادامه دادن روی پخش کلیک کنید';

  @override
  String get listeningForAudio => 'در حال گوش دادن برای صوت…';

  @override
  String get preparingAudioCapture => 'در حال آماده‌سازی ثبت صوت';

  @override
  String get clickToBeginRecording => 'برای شروع ضبط کلیک کنید';

  @override
  String get translated => 'ترجمه‌شده';

  @override
  String get liveTranscript => 'رونوشت زنده';

  @override
  String segmentsSingular(String count) {
    return '$count بخش';
  }

  @override
  String segmentsPlural(String count) {
    return '$count بخش';
  }

  @override
  String get paused => 'متوقف شد';

  @override
  String get initializing => 'در حال مقدار‌دهی اولیه…';

  @override
  String get recording => 'در حال ضبط';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'میکروفن تغییر یافت. ادامه در ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'برای ادامه دادن روی پخش یا برای پایان دادن روی توقف کلیک کنید';

  @override
  String get settingUpSystemAudioCapture => 'در حال تنظیم ثبت صوت سیستم';

  @override
  String get clickToBeginRecordingSystemAudio => 'برای شروع ضبط صوت سیستم کلیک کنید';

  @override
  String get you => 'شما';

  @override
  String speakerWithId(String speakerId) {
    return 'سخنران $speakerId';
  }

  @override
  String get translatedByOmi => 'ترجمه‌شده توسط Omi';

  @override
  String get backToConversations => 'بازگشت به گفتگوها';

  @override
  String get systemAudio => 'سیستم';

  @override
  String get mic => 'میک';

  @override
  String audioInputSetTo(String deviceName) {
    return 'ورودی صوت تنظیم شده بر روی $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'خطا در تبدیل دستگاه صوتی: $error';
  }

  @override
  String get selectAudioInput => 'انتخاب ورودی صوت';

  @override
  String get loadingDevices => 'در حال بارگذاری دستگاه‌ها…';

  @override
  String get settingsHeader => 'تنظیمات';

  @override
  String get plansAndBilling => 'طرح‌ها و صورت‌حساب';

  @override
  String get calendarIntegration => 'یکپارچگی تقویم';

  @override
  String get dailySummary => 'خلاصه روزانه';

  @override
  String get developer => 'توسعه‌دهنده';

  @override
  String get about => 'درباره';

  @override
  String get selectTime => 'انتخاب زمان';

  @override
  String get accountGroup => 'حساب';

  @override
  String get signOutQuestion => 'خروج؟';

  @override
  String get signOutConfirmation =>
      'برای دیدن گفتگوهایتان باید دوباره وارد شوید. دستگاه جفت‌شده و تنظیمات برنامه روی این گوشی باقی می‌مانند.';

  @override
  String get customVocabularyHeader => 'واژگان سفارشی';

  @override
  String get addWordsDescription => 'کلماتی را اضافه کنید که Omi باید آنها را در طول رونویسی تشخیص دهد.';

  @override
  String get enterWordsHint => 'کلمات را وارد کنید (جدا شده با ویرگول)';

  @override
  String get dailySummaryHeader => 'خلاصه روزانه';

  @override
  String get dailySummaryTitle => 'خلاصه روزانه';

  @override
  String get dailySummaryDescription => 'خلاصه شخصی‌شده‌ای از گفتگوهای روز خود را به عنوان اطلاع‌رسانی دریافت کنید.';

  @override
  String get deliveryTime => 'زمان تحویل';

  @override
  String get subscription => 'اشتراک';

  @override
  String get viewPlansAndUsage => 'مشاهده طرح‌ها و استفاده';

  @override
  String get viewPlansDescription => 'اشتراک و آمار استفاده خود را مدیریت کنید';

  @override
  String get addOrChangePaymentMethod => 'روش پرداخت خود را اضافه یا تغییر دهید';

  @override
  String get displayOptions => 'گزینه‌های نمایش';

  @override
  String get showMeetingsInMenuBar => 'نمایش جلسات در نوار منو';

  @override
  String get displayUpcomingMeetingsDescription => 'نمایش جلسات آتی در نوار منو';

  @override
  String get showEventsWithoutParticipants => 'نمایش رویدادهای بدون شرکت‌کنندگان';

  @override
  String get includePersonalEventsDescription => 'شامل رویدادهای شخصی بدون حضور';

  @override
  String get upcomingMeetings => 'جلسات آتی';

  @override
  String get checkingNext7Days => 'بررسی ۷ روز بعد';

  @override
  String get shortcuts => 'میانبرها';

  @override
  String get shortcutChangeInstruction => 'برای تغییر میانبر، روی آن کلیک کنید. برای انصراف، Escape را فشار دهید.';

  @override
  String get importDataDescription => 'داده‌ها را از منابع دیگر وارد کنید';

  @override
  String get exportConversationsDescription => 'گفتگوها را به JSON صادر کنید';

  @override
  String get exportingConversations => 'در حال صادر کردن گفتگوها…';

  @override
  String get deleteKnowledgeGraphQuestion => 'نمودار دانش را حذف کنید؟';

  @override
  String get connectOmiWithAI => 'Omi را با دستیاران هوش مصنوعی متصل کنید';

  @override
  String get noAPIKeys => 'کلید API نیست. یکی ایجاد کنید تا شروع کنید.';

  @override
  String get autoCreateWhenDetected => 'ایجاد خودکار زمانی که نام تشخیص داده شود';

  @override
  String get trackPersonalGoals => 'پیگیری اهداف شخصی در صفحه اصلی';

  @override
  String get endpointURL => 'URL نقطه پایانی';

  @override
  String get links => 'پیوندها';

  @override
  String get discordMemberCount => '۸۰۰۰+ عضو بر روی Discord';

  @override
  String get userInformation => 'اطلاعات کاربر';

  @override
  String get capabilities => 'توانایی‌ها';

  @override
  String get previewScreenshots => 'نمایش پیش‌نمایش اسکریوت‌شات';

  @override
  String get holdOnPreparingForm => 'منتظر باشید، ما فرم را برای شما آماده می‌کنیم';

  @override
  String get bySubmittingYouAgreeToOmi => 'با تقدیم، شما موافقت می‌کنید با Omi ';

  @override
  String get termsAndPrivacyPolicy => 'شرایط و سیاست حریم‌خصوصی';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'کمک برای تشخیص مشکلات. حذف خودکار پس از ۳ روز.';

  @override
  String get manageYourApp => 'برنامه خود را مدیریت کنید';

  @override
  String get updatingYourApp => 'در حال به‌روزرسانی برنامه شما';

  @override
  String get fetchingYourAppDetails => 'در حال واکشی جزئیات برنامه شما';

  @override
  String get updateAppQuestion => 'برنامه را به‌روز کنید؟';

  @override
  String get updateAppConfirmation => 'تغییرات پس از بررسی تیم ما اعمال می‌شوند.';

  @override
  String get updateApp => 'به‌روزرسانی برنامه';

  @override
  String get createAndSubmitNewApp => 'یک برنامه جدید ایجاد و تقدیم کنید';

  @override
  String appsCount(String count) {
    return 'برنامه‌ها ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'برنامه‌های خصوصی ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'برنامه‌های عمومی ($count)';
  }

  @override
  String get no => 'نه';

  @override
  String get subscriptionCancelledSuccessfully => 'اشتراک با موفقیت لغو شد. تا پایان دوره صورت‌حساب جاری فعال می‌ماند.';

  @override
  String get failedToCancelSubscription => 'لغو اشتراک ناموفق بود. لطفاً دوباره تلاش کنید.';

  @override
  String get invalidPaymentUrl => 'URL پرداخت نامعتبر';

  @override
  String get permissionsAndTriggers => 'مجوزها و فعال‌کننده‌ها';

  @override
  String get chatFeatures => 'ویژگی‌های گپ';

  @override
  String get uninstall => 'حذف نصب';

  @override
  String get installs => 'نصب‌ها';

  @override
  String get priceLabel => 'قیمت';

  @override
  String get updatedLabel => 'به‌روزشده';

  @override
  String get createdLabel => 'ایجادشده';

  @override
  String get featuredLabel => 'برجسته';

  @override
  String get cancelSubscriptionQuestion => 'اشتراک را لغو کنید؟';

  @override
  String get cancelSubscriptionConfirmation => 'تا پایان دوره صورت‌حساب جاری دسترسی خواهید داشت.';

  @override
  String get cancelSubscriptionButton => 'لغو اشتراک';

  @override
  String get cancelling => 'در حال لغو…';

  @override
  String get betaTesterMessage =>
      'شما یک آزمایشگر بتا برای این برنامه هستید. هنوز عمومی نیست. پس از تایید عمومی خواهد شد.';

  @override
  String get appUnderReviewMessage =>
      'برنامه شما در حال بررسی است و فقط برای شما قابل مشاهده است. پس از تایید عمومی خواهد شد.';

  @override
  String get appRejectedMessage =>
      'برنامه شما رد شده است. لطفاً جزئیات برنامه را به‌روز کنید و دوباره برای بررسی تقدیم کنید.';

  @override
  String get invalidIntegrationUrl => 'URL یکپارچگی نامعتبر';

  @override
  String get tapToComplete => 'برای تکمیل لمس کنید';

  @override
  String get invalidSetupInstructionsUrl => 'URL دستورالعمل راه‌اندازی نامعتبر';

  @override
  String get pushToTalk => 'فشار برای صحبت';

  @override
  String get summaryPrompt => 'فشار خلاصه';

  @override
  String get pleaseSelectARating => 'لطفاً یک رتبه‌بندی را انتخاب کنید';

  @override
  String get reviewAddedSuccessfully => 'نظر با موفقیت اضافه شد 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'نظر با موفقیت به‌روز شد 🚀';

  @override
  String get failedToSubmitReview => 'تقدیم نظر ناموفق بود. لطفاً دوباره تلاش کنید.';

  @override
  String get addYourReview => 'نظر خود را اضافه کنید';

  @override
  String get editYourReview => 'نظر خود را ویرایش کنید';

  @override
  String get writeAReviewOptional => 'نظر بنویسید (اختیاری)';

  @override
  String get submitReview => 'تقدیم نظر';

  @override
  String get updateReview => 'به‌روزرسانی نظر';

  @override
  String get yourReview => 'نظر شما';

  @override
  String get anonymousUser => 'کاربر ناشناس';

  @override
  String get issueActivatingApp => 'مشکلی در فعال‌سازی این برنامه وجود داشت. لطفاً دوباره تلاش کنید.';

  @override
  String get dataAccessNoticeDescription =>
      'این برنامه به داده‌های شما دسترسی خواهد داشت. Omi AI برای نحوه استفاده، تغییر یا حذف داده‌های شما توسط این برنامه مسئول نیست';

  @override
  String get copyUrl => 'کپی URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'دوشنبه';

  @override
  String get weekdayTue => 'سه‌شنبه';

  @override
  String get weekdayWed => 'چهارشنبه';

  @override
  String get weekdayThu => 'پنج‌شنبه';

  @override
  String get weekdayFri => 'جمعه';

  @override
  String get weekdaySat => 'شنبه';

  @override
  String get weekdaySun => 'یکشنبه';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'یکپارچگی $serviceName به زودی';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'قبلاً به $platform صادرشده';
  }

  @override
  String get anotherPlatform => 'پلتفرم دیگر';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'لطفاً در تنظیمات > یکپارچگی‌های وظیفه با $serviceName احراز هویت کنید';
  }

  @override
  String addingToService(String serviceName) {
    return 'در حال اضافه کردن به $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'به $serviceName اضافه شد';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'اضافه کردن به $serviceName ناموفق بود';
  }

  @override
  String get permissionDeniedForAppleReminders => 'مجوز رد شده برای Apple Reminders';

  @override
  String failedToCreateApiKey(String error) {
    return 'ایجاد کلید API ارائه‌دهنده ناموفق بود: $error';
  }

  @override
  String get createAKey => 'یک کلید ایجاد کنید';

  @override
  String get apiKeyRevokedSuccessfully => 'کلید API با موفقیت لغو شد';

  @override
  String failedToRevokeApiKey(String error) {
    return 'لغو کلید API ناموفق بود: $error';
  }

  @override
  String get omiApiKeys => 'کلیدهای API Omi';

  @override
  String get apiKeysDescription =>
      'کلیدهای API برای احراز هویت زمانی که برنامه شما با سرور Omi ارتباط برقرار می‌کند استفاده می‌شوند. آنها به برنامه شما اجازه می‌دهند خاطرات ایجاد کنید و سایر سرویس‌های Omi را به طور ایمن دسترسی کنید.';

  @override
  String get aboutOmiApiKeys => 'درباره کلیدهای API Omi';

  @override
  String get yourNewKey => 'کلید جدید شما:';

  @override
  String get copyToClipboard => 'کپی به کلیپ‌بورد';

  @override
  String get pleaseCopyKeyNow => 'لطفاً آن را اکنون کپی کنید و در جایی امن بنویسید. ';

  @override
  String get willNotSeeAgain => 'شما دیگر نخواهید توانست آن را ببینید.';

  @override
  String get revokeKey => 'کلید را لغو کنید';

  @override
  String get revokeApiKeyQuestion => 'کلید API را لغو کنید؟';

  @override
  String get revokeApiKeyWarning =>
      'برنامه‌هایی که از این کلید استفاده می‌کنند دسترسی به API را از دست می‌دهند. این کار قابل بازگشت نیست.';

  @override
  String get revoke => 'لغو';

  @override
  String get whatWouldYouLikeToCreate => 'آنچه که می‌خواهید ایجاد کنید چیست؟';

  @override
  String get createAnApp => 'یک برنامه ایجاد کنید';

  @override
  String get itemApp => 'برنامه';

  @override
  String keepItemPublic(String item) {
    return '$item را عمومی نگه دارید';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return '$item را عمومی کنید؟';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return '$item را خصوصی کنید؟';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'اگر $item را عمومی کنید، می‌تواند توسط همه استفاده شود';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'اگر اکنون $item را خصوصی کنید، برای همه کار کردن متوقف می‌شود و فقط برای شما قابل مشاهده خواهد بود';
  }

  @override
  String get manageApp => 'مدیریت برنامه';

  @override
  String deleteItemTitle(String item) {
    return 'حذف $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return '$item را حذف کنید؟';
  }

  @override
  String deleteItemConfirmation(String item) {
    return 'حذف این $item قابل بازگشت نیست.';
  }

  @override
  String get revokeKeyQuestion => 'کلید را لغو کنید؟';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'هر چیزی که از \"$keyName\" استفاده می‌کند دسترسی را از دست می‌دهد. این کار قابل بازگشت نیست.';
  }

  @override
  String get createNewKey => 'کلید جدید ایجاد کنید';

  @override
  String get keyNameHint => 'به عنوان مثال، Claude Desktop';

  @override
  String get pleaseEnterAName => 'لطفاً نام وارد کنید.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'ایجاد کلید ناموفق بود: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'ایجاد کلید ناموفق بود. لطفاً دوباره تلاش کنید.';

  @override
  String get keyCreated => 'کلید ایجادشده';

  @override
  String get keyCreatedMessage =>
      'کلید جدید شما ایجاد شده است. لطفاً آن را اکنون کپی کنید. شما دیگر نخواهید توانست آن را ببینید.';

  @override
  String get keyWord => 'کلید';

  @override
  String get externalAppAccess => 'دسترسی برنامه خارجی';

  @override
  String get externalAppAccessDescription =>
      'برنامه‌های نصب‌شده زیر دارای یکپارچگی‌های خارجی هستند و می‌توانند داده‌های شما، مانند گفتگوها و خاطرات را دسترسی کنند.';

  @override
  String get noExternalAppsHaveAccess => 'هیچ برنامه خارجی به داده‌های شما دسترسی ندارد.';

  @override
  String get maximumSecurityE2ee => 'حداکثر امنیت (E2EE)';

  @override
  String get importantTradeoffs => 'معامله‌های مهم:';

  @override
  String get e2eeTradeoff1 => '• برخی ویژگی‌ها مانند یکپارچگی‌های برنامه خارجی ممکن است غیرفعال باشند.';

  @override
  String get e2eeTradeoff2 => '• اگر گذرواژه خود را گم کنید، داده‌های شما قابل بازیابی نیستند.';

  @override
  String get featureComingSoon => 'این ویژگی به زودی می‌آید!';

  @override
  String get migrationInProgressMessage =>
      'مهاجرت در حال انجام است. تا زمانی که تکمیل نشود نمی‌توانید سطح حفاظت را تغییر دهید.';

  @override
  String get migrationFailed => 'مهاجرت ناموفق';

  @override
  String migratingFromTo(String source, String target) {
    return 'مهاجرت از $source به $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total objects';
  }

  @override
  String get secureEncryption => 'رمزگذاری ایمن';

  @override
  String get endToEndEncryption => 'رمزگذاری از سر به سر';

  @override
  String get dataAlwaysEncrypted => 'صرف‌نظر از سطح، داده‌های شما همیشه در حالت سکون و در حین انتقال رمزگذاری شده است.';

  @override
  String get readOnlyScope => 'فقط خواندن';

  @override
  String get fullAccessScope => 'دسترسی کامل';

  @override
  String get readScope => 'خواندن';

  @override
  String get writeScope => 'نوشتن';

  @override
  String get apiKeyCreated => 'کلید API ایجادشده!';

  @override
  String get saveKeyWarning => 'این کلید را اکنون ذخیره کنید! شما دیگر نخواهید توانست آن را ببینید.';

  @override
  String get yourApiKey => 'کلید API شما';

  @override
  String get tapToCopy => 'برای کپی لمس کنید';

  @override
  String get copyKey => 'کپی کلید';

  @override
  String get createApiKey => 'ایجاد کلید API';

  @override
  String get accessDataProgrammatically => 'داده‌های خود را به‌طور برنامه‌ریزی دسترسی کنید';

  @override
  String get keyNameLabel => 'نام کلید';

  @override
  String get keyNamePlaceholder => 'به عنوان مثال، یکپارچگی برنامه من';

  @override
  String get permissionsLabel => 'مجوزها';

  @override
  String get permissionsInfoNote => 'R = خواندن، W = نوشتن. اگر چیزی انتخاب نشود، پیش‌فرض فقط‌خواندن است.';

  @override
  String get developerApi => 'API توسعه‌دهنده';

  @override
  String get createAKeyToGetStarted => 'یک کلید ایجاد کنید تا شروع کنید';

  @override
  String errorWithMessage(String error) {
    return 'خطا: $error';
  }

  @override
  String get omiTraining => 'آموزش Omi';

  @override
  String get trainingDataProgram => 'برنامه داده‌های آموزشی';

  @override
  String get getOmiUnlimitedFree =>
      'Omi Pro را برای رایگان دریافت کنید با مشارکت داده‌های خود برای آموزش مدل‌های هوش مصنوعی.';

  @override
  String get trainingDataBullets =>
      '• داده‌های شما به بهبود مدل‌های هوش مصنوعی کمک می‌کند\n• فقط داده‌های غیرحساس به اشتراک گذاشته می‌شوند';

  @override
  String get learnMoreAtOmiTraining => 'اطلاعات بیشتر را در omi.me/training بیابید';

  @override
  String get agreeToContributeData => 'من درک می‌کنم و موافق‌ام داده‌های خود را برای آموزش هوش مصنوعی مشارکت کنم';

  @override
  String get submitRequest => 'تقدیم درخواست';

  @override
  String get thankYouRequestUnderReview => 'متشکرم! درخواست شما در حال بررسی است. پس از تایید به شما اطلاع خواهیم داد.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'طرح شما تا $date فعال می‌ماند. پس از آن، دسترسی به ویژگی‌های نامحدود خود را از دست خواهید داد.';
  }

  @override
  String get confirmCancellation => 'تایید لغو';

  @override
  String get keepMyPlan => 'طرح خود را نگه دارید';

  @override
  String get subscriptionSetToCancel => 'اشتراک شما برای لغو در پایان دوره تنظیم شده است.';

  @override
  String get switchedToOnDevice => 'به رونویسی بر روی دستگاه تغییر کرد';

  @override
  String get couldNotSwitchToFreePlan => 'نتوانستیم شما را به طرح رایگان تغییر دهیم. لطفا دوباره تلاش کنید.';

  @override
  String get couldNotLoadPlans => 'نتوانستیم طرح‌های موجود را بارگذاری کنیم. لطفا دوباره تلاش کنید.';

  @override
  String get selectedPlanNotAvailable => 'طرح انتخاب شده در دسترس نیست. لطفا دوباره تلاش کنید.';

  @override
  String get upgradeToAnnualPlan => 'ارتقا به طرح سالانه';

  @override
  String get importantBillingInfo => 'اطلاعات مهم صورت‌حساب:';

  @override
  String get monthlyPlanContinues => 'طرح ماهانه فعلی شما تا پایان دوره صورت‌حساب ادامه خواهد داشت';

  @override
  String get paymentMethodCharged => 'روش پرداخت موجود شما به‌طور خودکار هنگام پایان طرح ماهانه شما شارژ می‌شود';

  @override
  String get annualSubscriptionStarts => 'اشتراک 12 ماهه سالانه شما به‌طور خودکار پس از شارژ شروع خواهد شد';

  @override
  String get thirteenMonthsCoverage => 'شما 13 ماه پوشش کل خواهید داشت (ماه فعلی + 12 ماه سالانه)';

  @override
  String get confirmUpgrade => 'تأیید ارتقا';

  @override
  String get confirmPlanChange => 'تأیید تغییر طرح';

  @override
  String get confirmAndProceed => 'تأیید و ادامه';

  @override
  String get upgradeScheduled => 'ارتقا برنامه‌ریزی شده است';

  @override
  String get changePlan => 'تغییر طرح';

  @override
  String get upgradeAlreadyScheduled => 'ارتقای شما به طرح سالانه قبلا برنامه‌ریزی شده است';

  @override
  String get youAreOnUnlimitedPlan => 'شما در طرح نامحدود هستید.';

  @override
  String planEndedOn(String date) {
    return 'طرح شما در تاریخ $date پایان یافت.\nهمین الآن مجددا مشترک شوید - برای یک دوره صورت‌حساب جدید بلافاصله شارژ خواهید شد.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'طرح $plan شما در $date به پایان می‌رسد.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'همین الآن مجددا مشترک شوید تا از مزایای خود محروم نشوید - تا $date هیچ هزینه‌ای نخواهید داشت.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'طرح شما برای لغو در تاریخ $date برنامه‌ریزی شده است.\nهمین الآن مجددا مشترک شوید تا از مزایای خود محروم نشوید - تا $date هیچ هزینه‌ای نخواهید داشت.';
  }

  @override
  String get annualPlanStartsAutomatically => 'طرح سالانه شما به‌طور خودکار هنگام پایان طرح ماهانه شما شروع خواهد شد.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'طرح $plan شما در $date تمدید می‌شود.';
  }

  @override
  String planRenewsOn(String date) {
    return 'طرح شما در تاریخ $date تمدید خواهد شد.';
  }

  @override
  String get unlimitedConversations => 'مکالمات نامحدود';

  @override
  String get askOmiAnything => 'از Omi در مورد زندگی خود هر چیزی بپرسید';

  @override
  String get unlockOmiInfiniteMemory => 'یادداشت‌های نامحدود';

  @override
  String get youreOnAnnualPlan => 'شما در طرح سالانه هستید';

  @override
  String get alreadyBestValuePlan => 'شما قبلا بهترین طرح ارزش را دارید. نیاز به تغییری نیست.';

  @override
  String get unableToLoadPlans => 'بارگذاری طرح‌ها ممکن نشد';

  @override
  String get checkConnectionTryAgain => 'اتصال خود را بررسی کنید و دوباره امتحان کنید.';

  @override
  String get useFreePlan => 'استفاده از طرح رایگان';

  @override
  String get continueText => 'ادامه';

  @override
  String get checkoutExistingSubscription =>
      'شما از قبل اشتراک دارید. به‌جای شروع اشتراک جدید، اشتراک فعلی خود را مدیریت کنید.';

  @override
  String get resubscribeFirstToChangePlans => 'برای تغییر طرح، ابتدا دوباره مشترک شوید.';

  @override
  String get resubscribe => 'مجددا مشترک شوید';

  @override
  String get couldNotOpenPaymentSettings => 'نتوانستیم تنظیمات پرداخت را باز کنیم. لطفا دوباره تلاش کنید.';

  @override
  String get managePaymentMethod => 'مدیریت روش پرداخت';

  @override
  String get cancelSubscription => 'لغو اشتراک';

  @override
  String endsOnDate(String date) {
    return 'پایان می‌یابد در $date';
  }

  @override
  String get active => 'فعال';

  @override
  String get freePlan => 'طرح رایگان';

  @override
  String get configure => 'تنظیم';

  @override
  String get privacyInformation => 'اطلاعات حریم خصوصی';

  @override
  String get yourPrivacyMattersToUs => 'حریم خصوصی شما برای ما مهم است';

  @override
  String get whatWeTrack => 'آنچه ما ردیابی می‌کنیم';

  @override
  String get anonymityAndPrivacy => 'ناشناسی و حریم خصوصی';

  @override
  String get optInAndOptOutOptions => 'گزینه‌های فعال‌سازی و غیرفعال‌سازی';

  @override
  String get ourCommitment => 'تعهد ما';

  @override
  String get password => 'رمز عبور';

  @override
  String get saveCredentials => 'ذخیره اطلاعات اعتباری';

  @override
  String get clearCredentials => 'پاک‌کردن اطلاعات اعتباری';

  @override
  String summaryGeneratedForDate(String date) {
    return 'خلاصه برای $date تولید شد';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'نتوانستیم خلاصه را تولید کنیم. مطمئن شوید که برای آن روز مکالمات دارید.';

  @override
  String get summaryNotFound => 'خلاصه یافت نشد';

  @override
  String get yourDaysJourney => 'سفر روز شما';

  @override
  String get highlights => 'نکات برجسته';

  @override
  String get unresolvedQuestions => 'سؤالات حل‌نشده';

  @override
  String get decisions => 'تصمیمات';

  @override
  String get learnings => 'یادگیری‌ها';

  @override
  String get autoDeletesAfterThreeDays => 'به‌طور خودکار پس از 3 روز حذف می‌شود.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'نمودار دانش با موفقیت حذف شد';

  @override
  String get exportStartedMayTakeFewSeconds => 'صادرات شروع شد. این ممکن است چند ثانیه طول بکشد…';

  @override
  String get configureDailySummaryDigest => 'تنظیم خلاصه روزانه وظایف خود';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'دسترسی به $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'فعال‌شده توسط $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription و $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'است $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'هیچ دسترسی داده خاصی تنظیم‌نشده است.';

  @override
  String get minutes => 'دقیقه';

  @override
  String get omiHas => 'Omi دارای:';

  @override
  String get premiumMinutesUsed => 'دقایق حرفه‌ای استفاده‌شده.';

  @override
  String get setupOnDevice => 'تنظیم روی‌دستگاه';

  @override
  String get forUnlimitedFreeTranscription => 'برای رونویسی رایگان نامحدود.';

  @override
  String premiumMinsLeft(int count) {
    return '$count دقیقه حرفه‌ای باقی‌مانده.';
  }

  @override
  String get alwaysAvailable => 'همیشه در دسترس.';

  @override
  String get importHistory => 'تاریخ واردات';

  @override
  String get noImportsYet => 'هنوز واردات‌ای نشده است';

  @override
  String get selectZipFileToImport => 'فایل .zip را برای واردات انتخاب کنید!';

  @override
  String get otherDevicesComingSoon => 'دستگاه‌های دیگر به‌زودی می‌آیند';

  @override
  String get deleteAllLimitlessConversations => 'تمام مکالمات Limitless حذف شود؟';

  @override
  String get deleteAllLimitlessWarning => 'همه گفتگوهای واردشده از Limitless حذف می‌شوند. این کار قابل بازگشت نیست.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'حذف $count مکالمه Limitless';
  }

  @override
  String get failedToDeleteConversations => 'نتوانستیم مکالمات را حذف کنیم';

  @override
  String get deleteImportedData => 'حذف داده‌های واردشده';

  @override
  String get statusPending => 'در انتظار';

  @override
  String get statusProcessing => 'در حال پردازش';

  @override
  String get statusCompleted => 'تکمیل‌شده';

  @override
  String get statusFailed => 'ناموفق';

  @override
  String nConversations(int count) {
    return '$count مکالمه';
  }

  @override
  String get pleaseEnterName => 'لطفا نام را وارد کنید';

  @override
  String get nameMustBeBetweenCharacters => 'نام باید بین 2 تا 40 کاراکتر باشد';

  @override
  String get deleteSampleQuestion => 'نمونه حذف شود؟';

  @override
  String deleteSampleConfirmation(String name) {
    return 'نمونه صدای $name حذف می‌شود. این کار قابل بازگشت نیست.';
  }

  @override
  String get confirmDeletion => 'تأیید حذف';

  @override
  String deletePersonConfirmation(String name) {
    return 'این کار نمونه‌های صدای $name را حذف می‌کند و قابل بازگشت نیست. گفته‌های او در گفتگوهای قبلی به گوینده‌های بی‌نام تبدیل می‌شود.';
  }

  @override
  String get howItWorksTitle => 'چگونه کار می‌کند؟';

  @override
  String get tapToDelete => 'برای حذف ضربه بزنید';

  @override
  String get newTag => 'نو';

  @override
  String get needHelpChatWithUs => 'به کمک نیاز دارید؟ با ما چت کنید';

  @override
  String get localStorageEnabled => 'ذخیره‌سازی محلی فعال شد';

  @override
  String get localStorageDisabled => 'ذخیره‌سازی محلی غیرفعال شد';

  @override
  String failedToUpdateSettings(String error) {
    return 'نتوانستیم تنظیمات را به‌روزرسانی کنیم: $error';
  }

  @override
  String get privacyNotice => 'اطلاعیه حریم خصوصی';

  @override
  String get recordingsMayCaptureOthers =>
      'ضبط‌ها ممکن است صدای دیگران را ضبط کنند. قبل از فعال‌سازی مطمئن شوید که رضایت تمام شرکت‌کنندگان را دارید.';

  @override
  String get enable => 'فعال‌سازی';

  @override
  String get storeAudioOnPhone => 'نگه‌داشتن صدا در گوشی';

  @override
  String get on => 'روشن';

  @override
  String get storeAudioDescription =>
      'گفتگوهای اخیر فوراً از گوشی شما پخش می‌شوند. Omi صدای ۷ روز اخیر را تا سقف ۲ گیگابایت نگه می‌دارد و همیشه صدایی را که هنوز بارگذاری نشده حفظ می‌کند. برای نگه‌داشتن همه‌چیز، «همیشه» را انتخاب کنید.';

  @override
  String get cloudStorageEnabled => 'ذخیره‌سازی ابری فعال شد';

  @override
  String get cloudStorageDisabled => 'ذخیره‌سازی ابری غیرفعال شد';

  @override
  String get enableCloudStorage => 'فعال‌سازی ذخیره‌سازی ابری';

  @override
  String get storeAudioOnCloud => 'ذخیره صوت در ابر';

  @override
  String get cloudStorageDialogMessage => 'ضبط‌های بلادرنگ شما در ذخیره‌سازی ابری خصوصی ذخیره خواهند شد.';

  @override
  String get storeAudioCloudDescription => 'ضبط‌هایتان را هنگام صحبت آپلود می‌کند تا بعداً بتوانید دوباره پخشش کنید.';

  @override
  String get downloadingFirmware => 'بارگیری نرم‌افزار';

  @override
  String get installingFirmware => 'نصب نرم‌افزار';

  @override
  String get firmwareUpdateWarning =>
      'برنامه را بسته نکنید یا دستگاه را خاموش نکنید. این می‌تواند دستگاه شما را خراب کند.';

  @override
  String get firmwareUpdated => 'نرم‌افزار به‌روزرسانی شد';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'لطفا $deviceName خود را دوباره راه‌اندازی کنید تا به‌روزرسانی تکمیل شود.';
  }

  @override
  String get yourDeviceIsUpToDate => 'دستگاه شما به‌روزترین است';

  @override
  String get currentVersion => 'نسخه فعلی';

  @override
  String get latestVersion => 'آخرین نسخه';

  @override
  String get whatsNew => 'چه جدیدی است';

  @override
  String get installUpdate => 'نصب به‌روزرسانی';

  @override
  String get updateNow => 'اکنون به‌روزرسانی کنید';

  @override
  String get updateGuide => 'راهنمای به‌روزرسانی';

  @override
  String get checkingForUpdates => 'بررسی به‌روزرسانی‌ها';

  @override
  String get checkingFirmwareVersion => 'بررسی نسخه نرم‌افزار…';

  @override
  String get firmwareUpdate => 'به‌روزرسانی نرم‌افزار';

  @override
  String get payments => 'پرداخت‌ها';

  @override
  String get connectPaymentMethodInfo =>
      'یک روش پرداخت در زیر متصل کنید تا برای برنامه‌های خود پرداخت‌های خود را دریافت کنید.';

  @override
  String get selectedPaymentMethod => 'روش پرداخت انتخاب‌شده';

  @override
  String get availablePaymentMethods => 'روش‌های پرداخت موجود';

  @override
  String get activeStatus => 'فعال';

  @override
  String get connectedStatus => 'متصل';

  @override
  String get notConnectedStatus => 'متصل‌نشده';

  @override
  String get setActive => 'تعیین فعال';

  @override
  String get getPaidThroughStripe => 'برای فروش برنامه خود از طریق Stripe پرداخت دریافت کنید';

  @override
  String get monthlyPayouts => 'پرداخت‌های ماهانه';

  @override
  String get monthlyPayoutsDescription => 'وقتی به 10 دلار درآمد برسید، هر ماه پرداخت‌های مستقیم را دریافت کنید';

  @override
  String get secureAndReliable => 'ایمن و قابل‌اعتماد';

  @override
  String get stripeSecureDescription => 'Stripe انتقال ایمن و به‌موقع درآمد برنامه شما را تضمین می‌کند';

  @override
  String get selectYourCountry => 'کشور خود را انتخاب کنید';

  @override
  String get countrySelectionPermanent => 'انتخاب کشور شما دائمی است و بعدا نمی‌تواند تغییر کند.';

  @override
  String get byClickingConnectNow => 'با کلیک بر روی \"اتصال اکنون\" موافقت می‌کنید';

  @override
  String get stripeConnectedAccountAgreement => 'موافقت‌نامه حساب متصل Stripe';

  @override
  String get errorConnectingToStripe => 'خطا در اتصال به Stripe! لطفا بعدا دوباره تلاش کنید.';

  @override
  String get connectingYourStripeAccount => 'اتصال حساب Stripe شما';

  @override
  String get stripeOnboardingInstructions =>
      'لطفا فرایند راه‌اندازی Stripe را در مرورگر خود تکمیل کنید. این صفحه به‌طور خودکار به‌روزرسانی خواهد شد.';

  @override
  String get failedTryAgain => 'ناموفق؟ دوباره تلاش کنید';

  @override
  String get illDoItLater => 'بعدا انجام خواهم داد';

  @override
  String get successfullyConnected => 'با موفقیت متصل!';

  @override
  String get stripeReadyForPayments =>
      'حساب Stripe شما اکنون برای دریافت پرداخت آماده است. می‌توانید بلافاصله از فروش برنامه شود درآمد کسب کنید.';

  @override
  String get updateStripeDetails => 'به‌روزرسانی جزئیات Stripe';

  @override
  String get errorUpdatingStripeDetails => 'خطا در به‌روزرسانی جزئیات Stripe! لطفا بعدا دوباره تلاش کنید.';

  @override
  String get updatePayPal => 'به‌روزرسانی PayPal';

  @override
  String get setUpPayPal => 'تنظیم PayPal';

  @override
  String get updatePayPalAccountDetails => 'به‌روزرسانی جزئیات حساب PayPal خود';

  @override
  String get connectPayPalToReceivePayments =>
      'حساب PayPal خود را متصل کنید تا برای برنامه‌های خود پرداخت‌های خود را دریافت کنید';

  @override
  String get paypalEmail => 'رایانامه PayPal';

  @override
  String get paypalMeLink => 'پیوند PayPal.me';

  @override
  String get stripeRecommendation =>
      'اگر Stripe در کشور شما موجود است، ما بسیار توصیه می‌کنیم که آن را برای پرداخت‌های سریع‌تر و آسان‌تر استفاده کنید.';

  @override
  String get updatePayPalDetails => 'به‌روزرسانی جزئیات PayPal';

  @override
  String get savePayPalDetails => 'ذخیره جزئیات PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'لطفا رایانامه PayPal خود را وارد کنید';

  @override
  String get pleaseEnterPayPalMeLink => 'لطفا پیوند PayPal.me خود را وارد کنید';

  @override
  String get doNotIncludeHttpInLink => 'http یا https یا www را در پیوند شامل نکنید';

  @override
  String get pleaseEnterValidPayPalMeLink => 'لطفا پیوند PayPal.me معتبر را وارد کنید';

  @override
  String get pleaseEnterValidEmail => 'لطفا رایانامه معتبری را وارد کنید';

  @override
  String get syncingYourRecordings => 'هم‌راه‌سازی ضبط‌های شما';

  @override
  String get syncYourRecordings => 'هم‌راه‌سازی ضبط‌های خود';

  @override
  String get syncNow => 'اکنون هم‌راه‌سازی کنید';

  @override
  String get error => 'خطا';

  @override
  String get speechSamples => 'نمونه‌های صوتی';

  @override
  String additionalSampleIndex(String index) {
    return 'نمونه اضافی $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'مدت: $seconds ثانیه';
  }

  @override
  String get additionalSpeechSampleRemoved => 'نمونه صوتی اضافی حذف‌شد';

  @override
  String get consentDataMessage =>
      'با ادامه دادن، مکالمات، ضبط‌ها و اطلاعات شخصی شما به طور ایمن در سرورهای ما ذخیره می‌شود. ضبط‌های صوتی و رونوشت‌های شما توسط سرویس‌های هوش مصنوعی شخص ثالث (از جمله Deepgram برای رونویسی و OpenAI برای تحلیل) پردازش می‌شوند تا بینش‌های مبتنی بر هوش مصنوعی را به شما ارائه دهند و تمام ویژگی‌های برنامه را فعال کنند.';

  @override
  String get tasksEmptyStateMessage => 'برای ایجاد یک کار، گفتگو را شروع کنید.';

  @override
  String get clearChatAction => 'پاک‌کردن چت';

  @override
  String get enableApps => 'فعال‌سازی برنامه‌ها';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'نمایش بیشتر ↓';

  @override
  String get showLess => 'نمایش کمتر ↑';

  @override
  String get loadingYourRecording => 'بارگیری ضبط شما…';

  @override
  String get photoDiscardedMessage => 'این عکس به‌دلیل اینکه معنی‌دار نبود کنار گذاشته شد.';

  @override
  String get analyzing => 'تجزیه و تحلیل…';

  @override
  String get searchCountries => 'جستجوی کشورها';

  @override
  String get checkingAppleWatch => 'بررسی Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'نصب Omi روی\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'برای استفاده از Apple Watch با Omi، شما باید ابتدا برنامه Omi را روی ساعت نصب کنید.';

  @override
  String get openOmiOnAppleWatch => 'باز کردن Omi روی\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'برنامه Omi روی Apple Watch نصب‌شده است. آن را باز کنید و Start را ضربه بزنید تا شروع کنید.';

  @override
  String get openWatchApp => 'باز کردن برنامه ساعت';

  @override
  String get iveInstalledAndOpenedTheApp => 'نصب و باز کردم برنامه را';

  @override
  String get unableToOpenWatchApp =>
      'برنامه Watch را روی آیفون خود باز کنید. Omi را در بخش برنامه‌های در دسترس پیدا کنید و روی نصب بزنید.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch با موفقیت متصل شد!';

  @override
  String get appleWatchNotReachable =>
      'نتوانستیم به اپل واچ شما متصل شویم. Omi را روی ساعت خود باز کنید و دوباره تلاش کنید.';

  @override
  String errorCheckingConnection(String error) {
    return 'خطا در بررسی اتصال: $error';
  }

  @override
  String get muted => 'بی‌صدا شده';

  @override
  String get processNow => 'فوری پردازش کنید';

  @override
  String get finishedConversation => 'مکالمه تکمیل شد؟';

  @override
  String get stopRecordingConfirmation => 'ضبط متوقف شود و گفتگو اکنون خلاصه شود؟';

  @override
  String get conversationEndsManually => 'مکالمه تنها به‌صورت دستی پایان خواهد یافت.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'مکالمه پس از $minutes دقیقه$suffix بدون صحبت خلاصه می‌شود.';
  }

  @override
  String get dontAskAgain => 'دوباره از من نپرس';

  @override
  String get waitingForTranscriptOrPhotos => 'انتظار برای رونویس یا عکس‌ها…';

  @override
  String get noSummaryYet => 'هنوز خلاصه‌ای نیست';

  @override
  String hints(String text) {
    return 'راهنمایی‌ها: $text';
  }

  @override
  String get testConversationPrompt => 'آزمایش پیشنهاد مکالمه';

  @override
  String get prompt => 'پیشنهاد';

  @override
  String get result => 'نتیجه:';

  @override
  String get compareTranscripts => 'مقایسه رونویس‌ها';

  @override
  String get notHelpful => 'کمکی نکرد';

  @override
  String get exportTasksWithOneTap => 'صادرات وظایف با یک ضربه!';

  @override
  String get inProgress => 'در حال انجام';

  @override
  String get photos => 'عکس‌ها';

  @override
  String get rawData => 'داده‌های خام';

  @override
  String get content => 'محتوا';

  @override
  String get noSummary => 'بدون خلاصه';

  @override
  String get updateOmiFirmware => 'به‌روزرسانی نرم‌افزار Omi';

  @override
  String get anErrorOccurredTryAgain => 'خطایی رخ داده است. لطفا دوباره تلاش کنید.';

  @override
  String get welcomeBackSimple => 'خوش بازگشتید';

  @override
  String get addVocabularyDescription => 'کلماتی اضافه کنید که Omi باید در طول رونویسی آن‌ها را تشخیص دهد.';

  @override
  String get enterWordsCommaSeparated => 'کلمات را وارد کنید (با کاما جداشده)';

  @override
  String get whenToReceiveDailySummary => 'چه وقت خلاصه روزانه خود را دریافت کنید';

  @override
  String get checkingNextSevenDays => 'بررسی 7 روز بعد';

  @override
  String failedToDeleteError(String error) {
    return 'نتوانستیم حذف کنیم: $error';
  }

  @override
  String get developerApiKeys => 'کلیدهای API توسعه‌دهنده';

  @override
  String get noApiKeysCreateOne => 'بدون کلیدهای API. یکی ایجاد کنید تا شروع کنید.';

  @override
  String get commandRequired => '⌘ الزامی';

  @override
  String get spaceKey => 'فضا';

  @override
  String loadMoreRemaining(String count) {
    return 'بارگذاری بیشتر ($count باقی‌مانده)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'کاربر $percentile% برتر';
  }

  @override
  String get wrappedMinutes => 'دقیقه';

  @override
  String get wrappedConversations => 'مکالمات';

  @override
  String get wrappedDaysActive => 'روزهای فعال';

  @override
  String get wrappedYouTalkedAbout => 'شما درمورد صحبت کردید';

  @override
  String get wrappedActionItems => 'وظایف';

  @override
  String get wrappedTasksCreated => 'وظایف ایجادشده';

  @override
  String get wrappedCompleted => 'تکمیل‌شده';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% نرخ تکمیل';
  }

  @override
  String get wrappedYourTopDays => 'بهترین روزهای شما';

  @override
  String get wrappedBestMoments => 'بهترین لحظات';

  @override
  String get wrappedMyBuddies => 'دوستان من';

  @override
  String get wrappedCouldntStopTalkingAbout => 'نتوانستند صحبت درمورد آن را متوقف کنند';

  @override
  String get wrappedShow => 'سریال';

  @override
  String get wrappedMovie => 'فیلم';

  @override
  String get wrappedBook => 'کتاب';

  @override
  String get wrappedCelebrity => 'سلبریتی';

  @override
  String get wrappedFood => 'غذا';

  @override
  String get wrappedMovieRecs => 'سفارش‌های فیلم برای دوستان';

  @override
  String get wrappedBiggest => 'بزرگ‌ترین';

  @override
  String get wrappedStruggle => 'مبارزه';

  @override
  String get wrappedButYouPushedThrough => 'اما شما ادامه دادید 💪';

  @override
  String get wrappedWin => 'پیروزی';

  @override
  String get wrappedYouDidIt => 'شما موفق شدید! 🎉';

  @override
  String get wrappedTopPhrases => '5 عبارت برتر';

  @override
  String get wrappedMins => 'دقیقه';

  @override
  String get wrappedConvos => 'مکالمات';

  @override
  String get wrappedDays => 'روزها';

  @override
  String get wrappedMyBuddiesLabel => 'دوستان من';

  @override
  String get wrappedObsessionsLabel => 'وسواس‌ها';

  @override
  String get wrappedStruggleLabel => 'مبارزه';

  @override
  String get wrappedWinLabel => 'پیروزی';

  @override
  String get wrappedTopPhrasesLabel => 'عبارات برتر';

  @override
  String get wrappedLetsHitRewind => 'بیایید بازگردید به';

  @override
  String get wrappedGenerateMyWrapped => 'تولید Wrapped من';

  @override
  String get wrappedProcessingDefault => 'پردازش…';

  @override
  String get wrappedCreatingYourStory => 'ایجاد\nداستان 2025 شما…';

  @override
  String get wrappedSomethingWentWrong => 'چیز\nاشتباهی رخ داد';

  @override
  String get wrappedAnErrorOccurred => 'خطایی رخ داده است';

  @override
  String get wrappedTryAgain => 'دوباره تلاش کنید';

  @override
  String get wrappedNoDataAvailable => 'داده‌ای در دسترس نیست';

  @override
  String get wrappedOmiLifeRecap => 'خلاصه زندگی Omi';

  @override
  String get wrappedSwipeUpToBegin => 'برای شروع به‌بالا بکشید';

  @override
  String get wrappedShareText => '2025 من، به‌خاطر سپردهً توسط Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'نتوانستیم اشتراک بگذاریم. لطفا دوباره تلاش کنید.';

  @override
  String get wrappedFailedToStartGeneration => 'نتوانستیم تولید را شروع کنیم. لطفا دوباره تلاش کنید.';

  @override
  String get wrappedStarting => 'شروع…';

  @override
  String get wrappedShare => 'اشتراک';

  @override
  String get wrappedShareYourWrapped => 'اشتراک Wrapped شما';

  @override
  String get wrappedMy2025 => '2025 من';

  @override
  String get wrappedRememberedByOmi => 'به‌خاطر سپردهً توسط Omi';

  @override
  String get wrappedMostFunDay => 'بیشترین سرگرمی';

  @override
  String get wrappedMostProductiveDay => 'بیشترین بهره‌وری';

  @override
  String get wrappedMostIntenseDay => 'بیشترین شدت';

  @override
  String get wrappedFunniestMoment => 'طنز‌آمیز‌ترین';

  @override
  String get wrappedMostCringeMoment => 'بیشترین احساس عجیب';

  @override
  String get wrappedMinutesLabel => 'دقیقه';

  @override
  String get wrappedConversationsLabel => 'مکالمات';

  @override
  String get wrappedDaysActiveLabel => 'روزهای فعال';

  @override
  String get wrappedTasksGenerated => 'وظایف تولیدشده';

  @override
  String get wrappedTasksCompleted => 'وظایف تکمیل‌شده';

  @override
  String get wrappedTopFivePhrases => '5 عبارت برتر';

  @override
  String get wrappedAGreatDay => 'روز بسیار خوبی';

  @override
  String get wrappedGettingItDone => 'انجام دادن کار';

  @override
  String get wrappedAChallenge => 'یک چالش';

  @override
  String get wrappedAHilariousMoment => 'یک لحظه خنده‌دار';

  @override
  String get wrappedThatAwkwardMoment => 'آن لحظه ناخوشایند';

  @override
  String get wrappedYouHadFunnyMoments => 'شما برخی لحظات خنده‌دار داشتید این سال!';

  @override
  String get wrappedWeveAllBeenThere => 'ما همه آنجا بوده‌ایم!';

  @override
  String get wrappedFriend => 'دوست';

  @override
  String get wrappedYourBuddy => 'دوست شما!';

  @override
  String get wrappedNotMentioned => 'ذکر نشده';

  @override
  String get wrappedTheHardPart => 'قسمت سخت';

  @override
  String get wrappedPersonalGrowth => 'رشد شخصی';

  @override
  String get wrappedFunDay => 'سرگرمی';

  @override
  String get wrappedProductiveDay => 'بهره‌وری';

  @override
  String get wrappedIntenseDay => 'شدت';

  @override
  String get wrappedFunnyMomentTitle => 'لحظه خنده‌دار';

  @override
  String get wrappedCringeMomentTitle => 'لحظه عجیب';

  @override
  String get wrappedYouTalkedAboutBadge => 'شما درمورد صحبت کردید';

  @override
  String get wrappedCompletedLabel => 'تکمیل‌شده';

  @override
  String get wrappedMyBuddiesCard => 'دوستان من';

  @override
  String get wrappedBuddiesLabel => 'دوستان';

  @override
  String get wrappedObsessionsLabelUpper => 'وسواس‌ها';

  @override
  String get wrappedStruggleLabelUpper => 'مبارزه';

  @override
  String get wrappedWinLabelUpper => 'پیروزی';

  @override
  String get wrappedTopPhrasesLabelUpper => 'عبارات برتر';

  @override
  String get wrappedYourHeader => 'شما';

  @override
  String get wrappedTopDaysHeader => 'بهترین روزها';

  @override
  String get wrappedYourTopDaysBadge => 'بهترین روزهای شما';

  @override
  String get wrappedBestHeader => 'بهترین';

  @override
  String get wrappedMomentsHeader => 'لحظات';

  @override
  String get wrappedBestMomentsBadge => 'بهترین لحظات';

  @override
  String get wrappedBiggestHeader => 'بزرگ‌ترین';

  @override
  String get wrappedStruggleHeader => 'مبارزه';

  @override
  String get wrappedWinHeader => 'پیروزی';

  @override
  String get wrappedButYouPushedThroughEmoji => 'اما شما ادامه دادید 💪';

  @override
  String get wrappedYouDidItEmoji => 'شما موفق شدید! 🎉';

  @override
  String get wrappedHours => 'ساعات';

  @override
  String get wrappedActions => 'اقدامات';

  @override
  String get multipleSpeakersDetected => 'چند گوینده تشخیص‌داده‌شد';

  @override
  String get multipleSpeakersDescription =>
      'به نظر می‌رسد که در ضبط چند گوینده وجود دارند. لطفا مطمئن شوید که در مکانی ساکت هستید و دوباره تلاش کنید.';

  @override
  String get invalidRecordingDetected => 'ضبط نامعتبر تشخیص‌داده‌شد';

  @override
  String get notEnoughSpeechDescription => 'صحبت کافی تشخیص‌داده نشده است. لطفا بیشتر صحبت کنید و دوباره تلاش کنید.';

  @override
  String get speechDurationDescription => 'لطفاً مطمئن شوید که حداقل 5 ثانیه و حداکثر 90 ثانیه صحبت می کنید.';

  @override
  String get connectionLostDescription => 'اتصال قطع شد. لطفاً اتصال اینترنت خود را بررسی کنید و دوباره تلاش کنید.';

  @override
  String get howToTakeGoodSample => 'چگونه نمونه خوبی بگیریم؟';

  @override
  String get goodSampleInstructions =>
      '1. مطمئن شوید که در مکانی آرام قرار دارید.\n2. واضح و طبیعی صحبت کنید.\n3. مطمئن شوید که دستگاه شما در موضع طبیعی خود قرار دارد، روی گردن شما.\n\nپس از ایجاد، می توانید آن را بهبود بخشید یا دوباره انجام دهید.';

  @override
  String get noDeviceConnectedUseMic => 'هیچ دستگاهی متصل نشده است. از میکروفن تلفن استفاده خواهد شد.';

  @override
  String get doItAgain => 'دوباره انجام دهید';

  @override
  String get listenToSpeechProfile => 'گوش دادن به نمایه صدای من ➡️';

  @override
  String get recognizingOthers => 'شناخت افراد دیگر 👀';

  @override
  String get keepGoingGreat => 'ادامه دهید، عملکرد خوبی دارید';

  @override
  String get somethingWentWrongTryAgain => 'مشکلی پیش آمد! لطفاً بعداً دوباره تلاش کنید.';

  @override
  String get uploadingVoiceProfile => 'در حال آپلود نمایه صدای شما…';

  @override
  String get memorizingYourVoice => 'در حال حفظ صدای شما…';

  @override
  String get personalizingExperience => 'در حال شخصی سازی تجربه شما…';

  @override
  String get keepSpeakingUntil100 => 'تا زمانی که به 100٪ برسید ادامه دهید.';

  @override
  String get greatJobAlmostThere => 'کار خوبی انجام دادید، تقریباً به انجام رسیده است';

  @override
  String get soCloseJustLittleMore => 'خیلی نزدیک، فقط یکم دیگر';

  @override
  String get notificationFrequency => 'فرکانس اعلان';

  @override
  String get controlNotificationFrequency => 'کنترل کنید که Omi چند بار اعلانات پیشفعال ارسال می کند.';

  @override
  String get yourScore => 'امتیاز شما';

  @override
  String get dailyScoreBreakdown => 'تفکیک امتیاز روزانه';

  @override
  String get todaysScore => 'امتیاز امروز';

  @override
  String get tasksCompleted => 'تکالیف انجام شده';

  @override
  String get completionRate => 'نسبت تکمیل';

  @override
  String get howItWorks => 'چگونه کار می کند';

  @override
  String get dailyScoreExplanation =>
      'امتیاز روزانه شما بر اساس تکمیل تکالیف است. تکالیف خود را تکمیل کنید تا امتیاز خود را بهبود بخشید!';

  @override
  String get notificationFrequencyDescription => 'کنترل کنید که Omi چند بار اعلانات پیشفعال و یادآوری ارسال می کند.';

  @override
  String get sliderOff => 'خاموش';

  @override
  String get sliderMax => 'حداکثر';

  @override
  String summaryGeneratedFor(String date) {
    return 'خلاصه برای $date تولید شد';
  }

  @override
  String get failedToGenerateSummary => 'خلاصه را نتوانستم تولید کنم. مطمئن شوید که برای آن روز مکالمات دارید.';

  @override
  String get recap => 'خلاصه';

  @override
  String deleteQuoted(String name) {
    return 'حذف \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'انتقال $count مکالمه به:';
  }

  @override
  String get noFolder => 'بدون پوشه';

  @override
  String get removeFromAllFolders => 'حذف از تمام پوشه ها';

  @override
  String get searchAppsPlaceholder => 'جستجو 1500+ برنامه';

  @override
  String get filters => 'فیلترها';

  @override
  String get frequencyOff => 'خاموش';

  @override
  String get frequencyMinimal => 'حداقل';

  @override
  String get frequencyLow => 'کم';

  @override
  String get frequencyBalanced => 'متعادل';

  @override
  String get frequencyHigh => 'زیاد';

  @override
  String get frequencyMaximum => 'حداکثر';

  @override
  String get frequencyDescOff => 'بدون اعلانات پیشفعال';

  @override
  String get frequencyDescMinimal => 'فقط موارد فوری، حدود 1–3 در روز';

  @override
  String get frequencyDescLow => 'فقط موارد مهم، حدود 3–5 در روز';

  @override
  String get frequencyDescBalanced => 'پیشنهادهای مفید، حدود 5–8 در روز';

  @override
  String get frequencyDescHigh => 'پیشنهادهای بیشتر، حدود 6–9 در روز';

  @override
  String get frequencyDescMaximum => 'هر ارتباط مفید، تا 9 در روز';

  @override
  String get clearChatQuestion => 'پاک کردن چت؟';

  @override
  String get syncingMessages => 'هماهنگ سازی پیام ها با سرور…';

  @override
  String get chatAppsTitle => 'برنامه های چت';

  @override
  String get selectApp => 'انتخاب برنامه';

  @override
  String get noChatAppsEnabled =>
      'هیچ برنامه چت فعال نشده است.\nبرای افزودن برنامه ها \"برنامه های فعال کن\" را ضربه بزنید.';

  @override
  String get disable => 'غیرفعال کن';

  @override
  String get photoLibrary => 'کتابخانه عکس';

  @override
  String get chooseFile => 'انتخاب فایل';

  @override
  String get connectAiAssistantsToYourData => 'کمک دستیاران هوش مصنوعی را به داده های خود متصل کنید';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'اهداف شخصی خود را در صفحه اصلی ردیابی کنید';

  @override
  String get deleteRecording => 'حذف ضبط';

  @override
  String get thisCannotBeUndone => 'این کار قابل بازگشت نیست.';

  @override
  String get sdCard => 'کارت SD';

  @override
  String get fromSd => 'از SD';

  @override
  String get limitless => 'بی محدود';

  @override
  String get syncingStatus => 'هماهنگ سازی';

  @override
  String get failedStatus => 'ناموفق';

  @override
  String etaLabel(String time) {
    return 'ETA: $time';
  }

  @override
  String get phone => 'تلفن';

  @override
  String get cancelSync => 'لغو هماهنگ سازی';

  @override
  String get cancelSyncMessage => 'داده های دانلود شده ذخیره خواهند شد. می توانید بعداً ادامه دهید.';

  @override
  String get syncCancelled => 'هماهنگ سازی لغو شد';

  @override
  String get deleteProcessedFiles => 'حذف فایل های پردازش شده';

  @override
  String get processedFilesDeleted => 'فایل های پردازش شده حذف شدند';

  @override
  String get deviceNotResponding => 'دستگاه پاسخ نداد. لطفاً دوباره تلاش کنید.';

  @override
  String get sdCardProcessing => 'پردازش کارت SD';

  @override
  String sdCardProcessingMessage(int count) {
    return 'پردازش $count ضبط. فایل ها پس از آن از کارت SD حذف خواهند شد.';
  }

  @override
  String get process => 'پردازش';

  @override
  String get processingFailed => 'پردازش ناموفق بود';

  @override
  String get downloadingFromSdCard => 'دانلود از کارت SD';

  @override
  String conversationsCreated(int count) {
    return '$count مکالمه ایجاد شد';
  }

  @override
  String get internetRequired => 'اینترنت مورد نیاز است';

  @override
  String get processAudio => 'پردازش صوت';

  @override
  String get start => 'شروع';

  @override
  String get noRecordings => 'بدون ضبط';

  @override
  String get audioFromOmiWillAppearHere => 'صوت از دستگاه Omi شما در اینجا ظاهر خواهد شد';

  @override
  String get deleteProcessed => 'حذف پردازش شده';

  @override
  String get tryDifferentFilter => 'فیلتر متفاوتی را امتحان کنید';

  @override
  String get recordings => 'ضبط ها';

  @override
  String get enableRemindersAccess =>
      'لطفاً دسترسی Reminders را در تنظیمات فعال کنید تا از Apple Reminders استفاده کنید';

  @override
  String todayAtTime(String time) {
    return 'امروز در $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'دیروز در $time';
  }

  @override
  String get lessThanAMinute => 'کمتر از یک دقیقه';

  @override
  String estimatedMinutes(int count) {
    return '~$count دقیقه';
  }

  @override
  String estimatedHours(int count) {
    return '~$count ساعت';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'تخمینی: $time باقی مانده';
  }

  @override
  String get summarizingConversation => 'خلاصه کردن مکالمه…\nاین ممکن است چند ثانیه طول بکشد';

  @override
  String get resummarizingConversation => 'بازخلاصه کردن مکالمه…\nاین ممکن است چند ثانیه طول بکشد';

  @override
  String get nothingInterestingRetry => 'هیچ چیز جالب یافت نشد،\nمی خواهید دوباره تلاش کنید؟';

  @override
  String get noSummaryForConversation => 'خلاصه ای موجود نیست\nبرای این مکالمه.';

  @override
  String get unknownLocation => 'مکان نامشخص';

  @override
  String get couldNotLoadMap => 'نتوانستم نقشه را بارگذاری کنم';

  @override
  String get triggerConversationIntegration => 'فعال کردن یکپارچگی مکالمه ایجاد شده';

  @override
  String get webhookUrlNotSet => 'URL Webhook تنظیم نشده است';

  @override
  String get setWebhookUrlInSettings =>
      'لطفاً برای استفاده از این ویژگی URL webhook را در تنظیمات توسعه دهنده تنظیم کنید.';

  @override
  String get sendWebUrl => 'ارسال URL وب';

  @override
  String get sendTranscript => 'ارسال رونوشت';

  @override
  String get sendSummary => 'ارسال خلاصه';

  @override
  String get debugModeDetected => 'حالت اشکال زدایی شناسایی شد';

  @override
  String get performanceReduced => 'عملکرد 5-10 برابر کاهش یافته است. از حالت Release استفاده کنید.';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'بسته شدن خودکار در ${seconds}s';
  }

  @override
  String get modelRequired => 'مدل مورد نیاز است';

  @override
  String get downloadWhisperModel => 'لطفاً قبل از ذخیره یک مدل Whisper دانلود کنید.';

  @override
  String get deviceNotCompatible => 'دستگاه سازگار نیست';

  @override
  String get deviceRequirements => 'دستگاه شما الزامات On-Device transcription را برآورده نمی کند.';

  @override
  String get willLikelyCrash => 'فعال کردن این احتمالاً باعث سقوط یا معلق شدن برنامه خواهد شد.';

  @override
  String get transcriptionSlowerLessAccurate => 'رونویسی به طور قابل توجهی کندتر و کمتر دقیق خواهد بود.';

  @override
  String get proceedAnyway => 'هر چه باشد ادامه دهید';

  @override
  String get olderDeviceDetected => 'دستگاه قدیمی تر شناسایی شد';

  @override
  String get onDeviceSlower => 'رونویسی On-device ممکن است در این دستگاه کندتر باشد.';

  @override
  String get batteryUsageHigher => 'مصرف باتری بیشتر از رونویسی ابری خواهد بود.';

  @override
  String get considerOmiCloud => 'برای عملکرد بهتر از Omi Cloud استفاده کنید.';

  @override
  String get highResourceUsage => 'مصرف منابع زیاد';

  @override
  String get onDeviceIntensive => 'رونویسی On-Device از لحاظ محاسباتی فشرده است.';

  @override
  String get batteryDrainIncrease => 'تخلیه باتری به طور قابل توجهی افزایش خواهد یافت.';

  @override
  String get deviceMayWarmUp => 'دستگاه ممکن است در هنگام استفاده طولانی مدت گرم شود.';

  @override
  String get speedAccuracyLower => 'سرعت و دقت ممکن است کمتر از مدل های ابری باشد.';

  @override
  String get cloudProvider => 'ارائه دهنده ابری';

  @override
  String get viewUsage => 'مشاهده استفاده';

  @override
  String get localProcessingInfo =>
      'صوت به صورت محلی پردازش می شود. بدون اینترنت کار می کند، خصوصی تر است، اما باتری بیشتری مصرف می کند.';

  @override
  String get model => 'مدل';

  @override
  String get performanceWarning => 'هشدار عملکرد';

  @override
  String get largeModelWarning =>
      'این مدل بزرگ است و ممکن است برنامه را سقوط دهد یا بسیار آهسته اجرا شود.\n\n\"small\" یا \"base\" توصیه می شود.';

  @override
  String get usingNativeIosSpeech => 'استفاده از شناخت گفتار بومی iOS';

  @override
  String get noModelDownloadRequired => 'موتور گفتار بومی دستگاه شما استفاده خواهد شد. بدون دانلود مدل مورد نیاز.';

  @override
  String get modelReady => 'مدل آماده است';

  @override
  String get redownload => 'دوباره دانلود کنید';

  @override
  String get doNotCloseApp => 'لطفاً برنامه را بسته نکنید.';

  @override
  String get downloading => 'در حال دانلود…';

  @override
  String get downloadModel => 'دانلود مدل';

  @override
  String estimatedSize(String size) {
    return 'اندازه تخمینی: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'فضای دسترسی: $space';
  }

  @override
  String get notEnoughSpace => 'هشدار: فضای کافی نیست!';

  @override
  String get download => 'دانلود';

  @override
  String downloadError(String error) {
    return 'خطای دانلود: $error';
  }

  @override
  String get cancelled => 'لغو شد';

  @override
  String get deviceNotCompatibleTitle => 'دستگاه سازگار نیست';

  @override
  String get deviceNotMeetRequirements => 'دستگاه شما الزامات On-Device transcription را برآورده نمی کند.';

  @override
  String get transcriptionSlowerOnDevice => 'رونویسی On-device ممکن است در این دستگاه کندتر باشد.';

  @override
  String get computationallyIntensive => 'رونویسی On-Device از لحاظ محاسباتی فشرده است.';

  @override
  String get batteryDrainSignificantly => 'تخلیه باتری به طور قابل توجهی افزایش خواهد یافت.';

  @override
  String get audioProcessedLocally =>
      'صوت به صورت محلی پردازش می شود. بدون اینترنت کار می کند، خصوصی تر است، اما باتری بیشتری مصرف می کند.';

  @override
  String get languageLabel => 'زبان';

  @override
  String get modelLabel => 'مدل';

  @override
  String get modelTooLargeWarning =>
      'این مدل بزرگ است و ممکن است برنامه را سقوط دهد یا بسیار آهسته اجرا شود.\n\n\"small\" یا \"base\" توصیه می شود.';

  @override
  String get nativeEngineNoDownload => 'موتور گفتار بومی دستگاه شما استفاده خواهد شد. بدون دانلود مدل مورد نیاز.';

  @override
  String modelReadyWithName(String model) {
    return 'مدل آماده ($model)';
  }

  @override
  String get reDownload => 'دوباره دانلود کنید';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'دانلود $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'آماده سازی $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'خطای دانلود: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'اندازه تخمینی: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'فضای دسترسی: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'رونویسی زنده Omi برای گفتگوهای هم‌زمان ساخته شده و مشخص می‌کند چه کسی چه گفت.';

  @override
  String get reset => 'بازنشانی';

  @override
  String get useTemplateFrom => 'استفاده از الگو از';

  @override
  String get selectProviderTemplate => 'الگوی ارائه دهنده را انتخاب کنید…';

  @override
  String get quicklyPopulateResponse => 'به سرعت با فرمت پاسخ یک ارائه دهنده شناخته شده پر کنید';

  @override
  String get quicklyPopulateRequest => 'به سرعت با فرمت درخواست یک ارائه دهنده شناخته شده پر کنید';

  @override
  String get invalidJsonError => 'JSON نامعتبر';

  @override
  String downloadModelWithName(String model) {
    return 'دانلود مدل ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'مدل: $model';
  }

  @override
  String get device => 'دستگاه';

  @override
  String get chatAssistantsTitle => 'دستیاران چت';

  @override
  String get permissionReadConversations => 'خواندن مکالمات';

  @override
  String get permissionReadMemories => 'خواندن خاطرات';

  @override
  String get permissionReadTasks => 'خواندن تکالیف';

  @override
  String get permissionCreateConversations => 'ایجاد مکالمات';

  @override
  String get permissionCreateMemories => 'ایجاد خاطرات';

  @override
  String get permissionTypeAccess => 'دسترسی';

  @override
  String get permissionTypeCreate => 'ایجاد';

  @override
  String get permissionTypeTrigger => 'فعال کردن';

  @override
  String get permissionDescReadConversations => 'این برنامه می تواند مکالمات شما را بخواند.';

  @override
  String get permissionDescReadMemories => 'این برنامه می تواند خاطرات شما را بخواند.';

  @override
  String get permissionDescReadTasks => 'این برنامه می تواند تکالیف شما را بخواند.';

  @override
  String get permissionDescCreateConversations => 'این برنامه می تواند مکالمات جدید ایجاد کند.';

  @override
  String get permissionDescCreateMemories => 'این برنامه می تواند خاطرات جدید ایجاد کند.';

  @override
  String get realtimeListening => 'شنیدن بلادرنگ';

  @override
  String get setupCompleted => 'انجام شده';

  @override
  String get pleaseSelectRating => 'لطفاً رتبه بندی را انتخاب کنید';

  @override
  String get writeReviewOptional => 'نوشتن نقد (اختیاری)';

  @override
  String get setupQuestionsIntro => 'برای بهبود Omi با پاسخ دادن به چند سؤال کمک کنید. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. شما چه کار می کنید؟';

  @override
  String get setupQuestionUsage => '2. در کجا قصد دارید از Omi خود استفاده کنید؟';

  @override
  String get setupQuestionAge => '3. محدوده سنی شما چیست؟';

  @override
  String get setupAnswerAllQuestions => 'هنوز به تمام سؤالات پاسخ ندادید! 🥺';

  @override
  String get setupSkipHelp => 'رد کن، من نمی خواهم کمک کنم :C';

  @override
  String get professionEntrepreneur => 'کارآفرین';

  @override
  String get professionSoftwareEngineer => 'مهندس نرم افزار';

  @override
  String get professionProductManager => 'مدیر محصول';

  @override
  String get professionExecutive => 'مدیر اجرایی';

  @override
  String get professionSales => 'فروش';

  @override
  String get professionStudent => 'دانشجو';

  @override
  String get usageAtWork => 'در کار';

  @override
  String get usageIrlEvents => 'رویدادهای IRL';

  @override
  String get usageOnline => 'آنلاین';

  @override
  String get usageSocialSettings => 'در تنظیمات اجتماعی';

  @override
  String get usageEverywhere => 'همه جا';

  @override
  String get customBackendUrlTitle => 'URL پایگاه داده سفارشی';

  @override
  String get backendUrlLabel => 'URL پایگاه داده';

  @override
  String get saveUrlButton => 'ذخیره URL';

  @override
  String get enterBackendUrlError => 'لطفاً URL پایگاه داده را وارد کنید';

  @override
  String get urlMustEndWithSlashError => 'URL باید با \"/\" پایان یابد';

  @override
  String get invalidUrlError => 'لطفاً URL معتبری را وارد کنید';

  @override
  String get backendUrlSavedSuccess => 'URL پایگاه داده با موفقیت ذخیره شد!';

  @override
  String get signInTitle => 'ورود';

  @override
  String get signInButton => 'ورود';

  @override
  String get enterEmailError => 'لطفاً ایمیل خود را وارد کنید';

  @override
  String get invalidEmailError => 'لطفاً ایمیل معتبری را وارد کنید';

  @override
  String get enterPasswordError => 'لطفاً کلمه عبور خود را وارد کنید';

  @override
  String get passwordMinLengthError => 'کلمه عبور باید حداقل 8 کاراکتر باشد';

  @override
  String get signInSuccess => 'ورود موفق!';

  @override
  String get alreadyHaveAccountLogin => 'از قبل حساب دارید؟ وارد شوید';

  @override
  String get emailLabel => 'ایمیل';

  @override
  String get passwordLabel => 'کلمه عبور';

  @override
  String get createAccountTitle => 'ایجاد حساب';

  @override
  String get nameLabel => 'نام';

  @override
  String get repeatPasswordLabel => 'تکرار کلمه عبور';

  @override
  String get signUpButton => 'ثبت نام';

  @override
  String get enterNameError => 'لطفاً نام خود را وارد کنید';

  @override
  String get passwordsDoNotMatch => 'کلمه های عبور مطابقت ندارند';

  @override
  String get signUpSuccess => 'ثبت نام موفق!';

  @override
  String get loadingKnowledgeGraph => 'بارگذاری نمودار دانش…';

  @override
  String get noKnowledgeGraphYet => 'هیچ نمودار دانش هنوز نیست';

  @override
  String get buildingKnowledgeGraphFromMemories => 'ساخت نمودار دانش شما از خاطرات…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'نمودار دانش شما به طور خودکار با ایجاد خاطرات جدید ساخته خواهد شد.';

  @override
  String get buildGraphButton => 'ساخت نمودار';

  @override
  String get checkOutMyMemoryGraph => 'نمودار خاطرات من را بررسی کنید!';

  @override
  String get getButton => 'دریافت';

  @override
  String openingApp(String appName) {
    return 'بازکردن $appName…';
  }

  @override
  String get writeSomething => 'چیزی بنویسید';

  @override
  String get submitReply => 'ارسال پاسخ';

  @override
  String get editYourReply => 'ویرایش پاسخ خود';

  @override
  String get replyToReview => 'پاسخ به نقد';

  @override
  String get rateAndReviewThisApp => 'رتبه بندی و نقد این برنامه';

  @override
  String get noChangesInReview => 'هیچ تغییری در نقد برای به روز رسانی وجود ندارد.';

  @override
  String get cantRateWithoutInternet => 'نمی توانید بدون اتصال اینترنت برنامه را رتبه بندی کنید.';

  @override
  String get appAnalytics => 'تحلیل برنامه';

  @override
  String get learnMoreLink => 'اطلاعات بیشتر';

  @override
  String get moneyEarned => 'درآمد کسب شده';

  @override
  String get writeYourReply => 'پاسخ خود را بنویسید…';

  @override
  String get replySentSuccessfully => 'پاسخ با موفقیت ارسال شد';

  @override
  String failedToSendReply(String error) {
    return 'ارسال پاسخ ناموفق: $error';
  }

  @override
  String get send => 'ارسال';

  @override
  String starFilter(int count) {
    return '$count ستاره';
  }

  @override
  String get noReviewsFound => 'هیچ نقد یافت نشد';

  @override
  String get editReply => 'ویرایش پاسخ';

  @override
  String get reply => 'پاسخ';

  @override
  String starFilterLabel(int count) {
    return '$count ستاره';
  }

  @override
  String get sharePublicLink => 'اشتراک گذاری پیوند عمومی';

  @override
  String get connectedKnowledgeData => 'داده های دانش متصل شده';

  @override
  String get enterName => 'نام را وارد کنید';

  @override
  String get goal => 'هدف';

  @override
  String get tapToTrackThisGoal => 'برای ردیابی این هدف ضربه بزنید';

  @override
  String get tapToSetAGoal => 'برای تعیین هدف ضربه بزنید';

  @override
  String get processedConversations => 'مکالمات پردازش شده';

  @override
  String get updatedConversations => 'مکالمات به روز شده';

  @override
  String get newConversations => 'مکالمات جدید';

  @override
  String get summaryTemplate => 'الگوی خلاصه';

  @override
  String get suggestedTemplates => 'الگوهای پیشنهادی';

  @override
  String get otherTemplates => 'الگوهای دیگر';

  @override
  String get availableTemplates => 'الگوهای موجود';

  @override
  String get getCreative => 'خلاقانه شوید';

  @override
  String get defaultLabel => 'پیش فرض';

  @override
  String get lastUsedLabel => 'آخرین استفاده';

  @override
  String get setDefaultApp => 'تنظیم برنامه پیش فرض';

  @override
  String setDefaultAppContent(String appName) {
    return 'تنظیم $appName به عنوان برنامه خلاصه سازی پیش فرض شما؟\n\nاین برنامه به طور خودکار برای تمام خلاصه های مکالمه آینده استفاده خواهد شد.';
  }

  @override
  String get setDefaultButton => 'تنظیم پیش فرض';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName به عنوان برنامه خلاصه سازی پیش فرض تنظیم شد';
  }

  @override
  String get createCustomTemplate => 'ایجاد الگوی سفارشی';

  @override
  String get allTemplates => 'تمام الگوها';

  @override
  String failedToInstallApp(String appName) {
    return 'نتوانستم $appName را نصب کنم. لطفاً دوباره تلاش کنید.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'خطا در نصب $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'برچسب گذاری گوینده $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'فردی با این نام از قبل وجود دارد.';

  @override
  String get selectYouFromList => 'برای برچسب گذاری خود، لطفاً \"شما\" را از فهرست انتخاب کنید.';

  @override
  String get enterPersonsName => 'نام فرد را وارد کنید';

  @override
  String get addPerson => 'اضافه کردن فرد';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'برچسب گذاری سایر بخش ها از این گوینده ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'برچسب گذاری سایر بخش ها';

  @override
  String get managePeople => 'مدیریت افراد';

  @override
  String get shareViaSms => 'اشتراک گذاری از طریق SMS';

  @override
  String get selectContactsToShareSummary => 'برای اشتراک گذاری خلاصه مکالمه خود مخاطبین را انتخاب کنید';

  @override
  String get searchContactsHint => 'جستجو مخاطبین';

  @override
  String contactsSelectedCount(int count) {
    return '$count انتخاب شده';
  }

  @override
  String get clearAllSelection => 'حذف تمام';

  @override
  String get selectContactsToShare => 'برای اشتراک گذاری مخاطبین را انتخاب کنید';

  @override
  String shareWithContactCount(int count) {
    return 'اشتراک گذاری با $count مخاطب';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'اشتراک گذاری با $count مخاطبین';
  }

  @override
  String get contactsPermissionRequired => 'اجازه مخاطبین مورد نیاز است';

  @override
  String get contactsPermissionRequiredForSms => 'برای اشتراک گذاری از طریق SMS نیاز به اجازه مخاطبین است';

  @override
  String get grantContactsPermissionForSms => 'لطفاً برای اشتراک گذاری از طریق SMS اجازه مخاطبین را بدهید';

  @override
  String get noContactsWithPhoneNumbers => 'هیچ مخاطبی با شماره تلفن یافت نشد';

  @override
  String get noContactsMatchSearch => 'هیچ مخاطبی با جستجوی شما مطابقت ندارد';

  @override
  String get failedToLoadContacts => 'بارگذاری مخاطبین ناموفق بود';

  @override
  String get failedToPrepareConversationForSharing =>
      'آماده سازی مکالمه برای اشتراک گذاری ناموفق بود. لطفاً دوباره تلاش کنید.';

  @override
  String get couldNotOpenSmsApp => 'نتوانستم برنامه SMS را باز کنم. لطفاً دوباره تلاش کنید.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'در اینجا آنچه تازه بحث کردیم: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item در کلیپ بورد کپی شد';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'اتصال به $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'اتصال به $deviceName';
  }

  @override
  String get recordingDetails => 'جزئیات ضبط';

  @override
  String get storageLocationSdCard => 'کارت SD';

  @override
  String get storageLocationLimitlessPendant => 'آویز بی محدود';

  @override
  String get storageLocationPhone => 'تلفن';

  @override
  String get storageLocationPhoneMemory => 'تلفن (حافظه)';

  @override
  String storedOnDevice(String deviceName) {
    return 'ذخیره شده در $deviceName';
  }

  @override
  String get transferring => 'در حال انتقال…';

  @override
  String get transferRequired => 'انتقال مورد نیاز است';

  @override
  String get downloadingAudioFromSdCard => 'دانلود صوت از کارت SD دستگاه';

  @override
  String get transferRequiredDescription =>
      'این ضبط روی کارت SD دستگاه شما ذخیره شده است. آن را به تلفن خود منتقل کنید تا بتوانید پخش یا اشتراک گذاری کنید.';

  @override
  String get cancelTransfer => 'لغو انتقال';

  @override
  String get transferToPhone => 'انتقال به تلفن';

  @override
  String get privateAndSecureOnDevice => 'روی این گوشی ذخیره شده است';

  @override
  String get recordingInfo => 'اطلاعات ضبط';

  @override
  String get transferInProgress => 'در حال انتقال…';

  @override
  String get shareRecording => 'اشتراک‌گذاری ضبط‌شده';

  @override
  String get deleteRecordingConfirmation => 'این کار قابل بازگشت نیست.';

  @override
  String get recordingIdLabel => 'شناسه ضبط';

  @override
  String get dateTimeLabel => 'تاریخ و زمان';

  @override
  String get durationLabel => 'مدت زمان';

  @override
  String get audioFormatLabel => 'فرمت صدا';

  @override
  String get storageLocationLabel => 'مکان ذخیره‌سازی';

  @override
  String get estimatedSizeLabel => 'اندازه تخمینی';

  @override
  String get deviceModelLabel => 'مدل دستگاه';

  @override
  String get deviceIdLabel => 'شناسه دستگاه';

  @override
  String get statusLabel => 'وضعیت';

  @override
  String get statusProcessed => 'پردازش‌شده';

  @override
  String get statusUnprocessed => 'پردازش‌نشده';

  @override
  String get transferCompleteMessage => 'انتقال تکمیل شد! اکنون می‌توانید این ضبط را پخش کنید.';

  @override
  String transferFailedMessage(String error) {
    return 'انتقال ناموفق بود: $error';
  }

  @override
  String get transferCancelled => 'انتقال لغو شد';

  @override
  String get bluetoothSyncEnabled => 'هماهنگ‌سازی Bluetooth فعال شد';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => 'تقریباً 30 کیلوبایت بر ثانیه از طریق BLE';

  @override
  String get bluetoothMethodDescription =>
      'از اتصال استاندارد Bluetooth Low Energy استفاده می‌کند. کندتر اما اتصال Wi-Fi شما را تحت تأثیر قرار نمی‌دهد.';

  @override
  String get selected => 'انتخاب‌شده';

  @override
  String get selectOption => 'انتخاب کنید';

  @override
  String get lowBatteryAlertTitle => 'هشدار باتری کم';

  @override
  String lowBatteryAlertBody(int level) {
    return 'باتری شما $level٪ است. وقت شارژ کردن است! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi کاملاً شارژ شد';

  @override
  String get batteryFullyChargedBody => 'دستگاه Omi شما کاملاً شارژ شده است. می‌توانید آن را جدا کنید!';

  @override
  String get deviceDisconnectedNotificationTitle => 'دستگاه Omi شما قطع شد';

  @override
  String get deviceDisconnectedNotificationBody => 'برای ادامه استفاده از Omi خود دوباره متصل شوید.';

  @override
  String get firmwareUpdateAvailable => 'به‌روزرسانی فیرم‌ور در دسترس است';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'به‌روزرسانی فیرم‌ور جدید ($version) برای دستگاه Omi شما در دسترس است. آیا می‌خواهید اکنون به‌روز رسانی کنید؟';
  }

  @override
  String get later => 'بعداً';

  @override
  String get appDeletedSuccessfully => 'برنامه با موفقیت حذف شد';

  @override
  String get appDeleteFailed => 'حذف برنامه ناموفق بود. لطفاً بعداً دوباره تلاش کنید.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'دید برنامه با موفقیت تغییر کرد. ممکن است چند دقیقه طول بکشد تا منعکس شود.';

  @override
  String get errorActivatingAppIntegration =>
      'خطا در فعال‌کردن برنامه. اگر این یک برنامه یکپارچگی است، مطمئن شوید که تنظیم تکمیل شده است.';

  @override
  String get errorUpdatingAppStatus => 'خطایی هنگام به‌روزرسانی وضعیت برنامه رخ داد.';

  @override
  String get calculatingETA => 'در حال محاسبه…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'تقریباً $minutes دقیقه مانده';
  }

  @override
  String get aboutAMinuteRemaining => 'تقریباً یک دقیقه مانده';

  @override
  String get almostDone => 'تقریباً تکمیل…';

  @override
  String get omiSays => 'Omi می‌گوید';

  @override
  String get analyzingYourData => 'در حال تجزیه و تحلیل داده‌های شما…';

  @override
  String migratingToProtection(String level) {
    return 'مهاجرت به حفاظت $level…';
  }

  @override
  String get noDataToMigrateFinalizing => 'هیچ داده‌ای برای مهاجرت وجود ندارد. نهایی‌سازی…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'مهاجرت $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'تمام اشیاء مهاجرت کردند. نهایی‌سازی…';

  @override
  String get migrationErrorOccurred => 'خطایی هنگام مهاجرت رخ داد. لطفاً دوباره تلاش کنید.';

  @override
  String get migrationComplete => 'مهاجرت تکمیل شد!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'داده‌های شما اکنون با تنظیمات جدید $level محفوظ هستند.';
  }

  @override
  String get chatsLowercase => 'چت‌ها';

  @override
  String get dataLowercase => 'داده';

  @override
  String get fallNotificationTitle => 'آوچ';

  @override
  String get fallNotificationBody => 'آیا افتادید؟';

  @override
  String get importantConversationTitle => 'گفتگوی مهم';

  @override
  String get importantConversationBody => 'تازه یک گفتگوی مهم داشتید. برای اشتراک‌گذاری خلاصه با دیگران ضربه بزنید.';

  @override
  String get templateName => 'نام الگو';

  @override
  String get templateNameHint => 'برای مثال، استخراج‌کننده وظایف جلسه';

  @override
  String get nameMustBeAtLeast3Characters => 'نام باید حداقل 3 کاراکتر باشد';

  @override
  String get conversationPromptHint =>
      'برای مثال، وظایف، تصمیمات گرفته‌شده و نکات کلیدی را از گفتگوی ارائه‌شده استخراج کنید.';

  @override
  String get pleaseEnterAppPrompt => 'لطفاً دستور برای برنامه خود را وارد کنید';

  @override
  String get promptMustBeAtLeast10Characters => 'دستور باید حداقل 10 کاراکتر باشد';

  @override
  String get anyoneCanDiscoverTemplate => 'هر کسی می‌تواند الگوی شما را کشف کند';

  @override
  String get onlyYouCanUseTemplate => 'تنها شما می‌توانید این الگو را استفاده کنید';

  @override
  String get generatingDescription => 'در حال تولید توضیح…';

  @override
  String get creatingAppIcon => 'در حال ایجاد نماد برنامه…';

  @override
  String get installingApp => 'در حال نصب برنامه…';

  @override
  String get appCreatedAndInstalled => 'برنامه ایجاد و نصب شد!';

  @override
  String get appCreatedSuccessfully => 'برنامه با موفقیت ایجاد شد!';

  @override
  String get failedToCreateApp => 'ایجاد برنامه ناموفق بود. لطفاً دوباره تلاش کنید.';

  @override
  String get addAppSelectCoreCapability => 'لطفاً یک تواناییِ اصلی دیگر برای برنامه خود انتخاب کنید تا ادامه دهید';

  @override
  String get addAppSelectPaymentPlan => 'لطفاً یک نقشه پرداخت انتخاب کنید و قیمتی برای برنامه خود وارد کنید';

  @override
  String get addAppSelectCapability => 'لطفاً حداقل یک تواناییِ برای برنامه خود انتخاب کنید';

  @override
  String get addAppSelectLogo => 'لطفاً یک لوگو برای برنامه خود انتخاب کنید';

  @override
  String get addAppEnterChatPrompt => 'لطفاً یک دستور چت برای برنامه خود وارد کنید';

  @override
  String get addAppEnterConversationPrompt => 'لطفاً یک دستور گفتگو برای برنامه خود وارد کنید';

  @override
  String get addAppSelectTriggerEvent => 'لطفاً یک رویداد ماشین‌راه برای برنامه خود انتخاب کنید';

  @override
  String get addAppEnterWebhookUrl => 'لطفاً یک URL webhook برای برنامه خود وارد کنید';

  @override
  String get addAppSelectCategory => 'لطفاً یک دسته برای برنامه خود انتخاب کنید';

  @override
  String get addAppFillRequiredFields => 'لطفاً تمام فیلدهای مورد نیاز را به‌درستی پر کنید';

  @override
  String get addAppUpdatedSuccess => 'برنامه با موفقیت به‌روز شد 🚀';

  @override
  String get addAppUpdateFailed => 'به‌روزرسانی برنامه ناموفق بود. لطفاً بعداً دوباره تلاش کنید';

  @override
  String get addAppSubmittedSuccess => 'برنامه با موفقیت ارسال شد 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'خطا در باز کردن انتخاب‌کننده فایل: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'خطا در انتخاب تصویر: $error';
  }

  @override
  String get addAppPhotosPermissionDenied =>
      'اجازه عکس‌ها رد شد. لطفاً برای انتخاب تصویر دسترسی به عکس‌ها را مجاز کنید';

  @override
  String get addAppErrorSelectingImageRetry => 'خطا در انتخاب تصویر. لطفاً دوباره تلاش کنید.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'خطا در انتخاب تصویر کوچک: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'خطا در انتخاب تصویر کوچک. لطفاً دوباره تلاش کنید.';

  @override
  String get addAppCapabilityConflictWithPersona => 'سایر توانایی‌ها نمی‌توانند با Persona انتخاب شوند';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona نمی‌تواند با سایر توانایی‌ها انتخاب شود';

  @override
  String get paymentFailedToFetchCountries => 'دریافت کشورهای پشتیبانی‌شده ناموفق بود. لطفاً بعداً دوباره تلاش کنید.';

  @override
  String get paymentFailedToSetDefault => 'تنظیم روش پرداخت پیش‌فرض ناموفق بود. لطفاً بعداً دوباره تلاش کنید.';

  @override
  String get paymentFailedToSavePaypal => 'ذخیره جزئیات PayPal ناموفق بود. لطفاً بعداً دوباره تلاش کنید.';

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
  String get paymentStatusConnected => 'متصل';

  @override
  String get paymentStatusNotConnected => 'متصل نشده';

  @override
  String get paymentAppCost => 'هزینه برنامه';

  @override
  String get paymentEnterValidAmount => 'لطفاً یک مبلغ معتبر وارد کنید';

  @override
  String get paymentEnterAmountGreaterThanZero => 'لطفاً مبلغی بیش از 0 وارد کنید';

  @override
  String get paymentPlan => 'نقشه پرداخت';

  @override
  String get paymentNoneSelected => 'هیچ کس انتخاب نشده';

  @override
  String get aiGenPleaseEnterDescription => 'لطفاً یک توضیح برای برنامه خود وارد کنید';

  @override
  String get aiGenCreatingAppIcon => 'در حال ایجاد نماد برنامه…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'خطایی رخ داد: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'برنامه با موفقیت ایجاد شد!';

  @override
  String get aiGenFailedToCreateApp => 'ایجاد برنامه ناموفق بود';

  @override
  String get aiGenErrorWhileCreatingApp => 'خطایی هنگام ایجاد برنامه رخ داد';

  @override
  String get aiGenFailedToGenerateApp => 'تولید برنامه ناموفق بود. لطفاً دوباره تلاش کنید.';

  @override
  String get aiGenFailedToRegenerateIcon => 'تولید مجدد نماد ناموفق بود';

  @override
  String get aiGenPleaseGenerateAppFirst => 'لطفاً ابتدا یک برنامه تولید کنید';

  @override
  String get nextButton => 'بعدی';

  @override
  String get connectOmiDevice => 'دستگاه Omi را متصل کنید';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'شما طرح نامحدود خود را به $title تغییر می‌دهید.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'ارتقا زمان‌بندی شد! نقشهِ ماهانهِ شما تا پایان دورهِ صورت‌حسابِ شما ادامه می‌یابد، سپس به‌طور خودکار به نقشهِ سالانه تغییر می‌کند.';

  @override
  String get couldNotSchedulePlanChange => 'نتوانست تغییر نقشه را زمان‌بندی کند. لطفاً دوباره تلاش کنید.';

  @override
  String get subscriptionReactivatedDefault =>
      'اشتراک شما دوباره فعال شد! هیچ شارژی در حال حاضر وجود ندارد - شما در پایان دورهِ فعلیِ خود شارژ شده‌اید.';

  @override
  String get subscriptionSuccessfulCharged => 'اشتراک موفق بود! برای دورهِ صورت‌حساب جدید شارژ شده‌اید.';

  @override
  String get couldNotProcessSubscription => 'نتوانست اشتراک را پردازش کند. لطفاً دوباره تلاش کنید.';

  @override
  String get couldNotLaunchUpgradePage => 'نتوانست صفحهِ ارتقا را راه‌اندازی کند. لطفاً دوباره تلاش کنید.';

  @override
  String get transcriptionJsonPlaceholder => 'تنظیم JSON خود را اینجا بچسبانید…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'خطا در باز کردن انتخاب‌کننده فایل: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'خطا: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'گفتگو‌ها با موفقیت ادغام شدند';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count گفتگو با موفقیت ادغام شدند';
  }

  @override
  String get actionItemReminderTitle => 'یادآور Omi';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName قطع شد';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'برای ادامه استفاده از $deviceName خود دوباره متصل شوید.';
  }

  @override
  String get onboardingSignIn => 'ورود';

  @override
  String get onboardingYourName => 'نام شما';

  @override
  String get onboardingLanguage => 'زبان';

  @override
  String get onboardingPermissions => 'اجازه‌ها';

  @override
  String get onboardingComplete => 'تکمیل';

  @override
  String get onboardingWelcomeToOmi => 'به Omi خوش آمدید';

  @override
  String get onboardingTellUsAboutYourself => 'درباره خود به ما بگویید';

  @override
  String get onboardingYoureAllSet => 'همه چیز آماده است';

  @override
  String get searchTranscriptOrSummary => 'رونوشت یا خلاصه را جستجو کنید';

  @override
  String get appNotAvailable => 'افسوس! به نظر می‌رسد برنامه‌ای که به دنبال آن هستید در دسترس نیست.';

  @override
  String get failedToConnectTodoist => 'اتصال به Todoist ناموفق بود';

  @override
  String get failedToConnectAsana => 'اتصال به Asana ناموفق بود';

  @override
  String get failedToConnectGoogleTasks => 'اتصال به Google Tasks ناموفق بود';

  @override
  String get failedToConnectClickUp => 'اتصال به ClickUp ناموفق بود';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'اتصال به $serviceName ناموفق بود: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'اتصال به Todoist با موفقیت برقرار شد!';

  @override
  String get failedToConnectTodoistRetry => 'اتصال به Todoist ناموفق بود. لطفاً دوباره تلاش کنید.';

  @override
  String get successfullyConnectedAsana => 'اتصال به Asana با موفقیت برقرار شد!';

  @override
  String get failedToConnectAsanaRetry => 'اتصال به Asana ناموفق بود. لطفاً دوباره تلاش کنید.';

  @override
  String get successfullyConnectedGoogleTasks => 'اتصال به Google Tasks با موفقیت برقرار شد!';

  @override
  String get failedToConnectGoogleTasksRetry => 'اتصال به Google Tasks ناموفق بود. لطفاً دوباره تلاش کنید.';

  @override
  String get successfullyConnectedClickUp => 'اتصال به ClickUp با موفقیت برقرار شد!';

  @override
  String get failedToConnectClickUpRetry => 'اتصال به ClickUp ناموفق بود. لطفاً دوباره تلاش کنید.';

  @override
  String get successfullyConnectedNotion => 'اتصال به Notion با موفقیت برقرار شد!';

  @override
  String get failedToRefreshNotionStatus => 'بازخوانی وضعیت اتصال Notion ناموفق بود.';

  @override
  String get successfullyConnectedGoogle => 'اتصال به Google با موفقیت برقرار شد!';

  @override
  String get failedToRefreshGoogleStatus => 'بازخوانی وضعیت اتصال Google ناموفق بود.';

  @override
  String get successfullyConnectedWhoop => 'اتصال به Whoop با موفقیت برقرار شد!';

  @override
  String get failedToRefreshWhoopStatus => 'بازخوانی وضعیت اتصال Whoop ناموفق بود.';

  @override
  String get successfullyConnectedGitHub => 'اتصال به GitHub با موفقیت برقرار شد!';

  @override
  String get failedToRefreshGitHubStatus => 'بازخوانی وضعیت اتصال GitHub ناموفق بود.';

  @override
  String get authFailedToSignInWithGoogle => 'ورود با Google ناموفق بود، لطفاً دوباره تلاش کنید.';

  @override
  String get authenticationFailed => 'احراز هویت ناموفق بود. لطفاً دوباره تلاش کنید.';

  @override
  String get authFailedToSignInWithApple => 'ورود با Apple ناموفق بود، لطفاً دوباره تلاش کنید.';

  @override
  String get authAppleSignInFailedUseGoogle => 'ورود با Apple انجام نشد. دوباره امتحان کنید یا با Google ادامه دهید.';

  @override
  String get authFailedToRetrieveToken => 'بازیابی نشانهِ Firebase ناموفق بود، لطفاً دوباره تلاش کنید.';

  @override
  String get authUnexpectedErrorFirebase => 'خطای غیرمنتظره در ورود، خطای Firebase، لطفاً دوباره تلاش کنید.';

  @override
  String get authUnexpectedError => 'خطای غیرمنتظره در ورود، لطفاً دوباره تلاش کنید';

  @override
  String get accountSignInMethods => 'روش‌های ورود';

  @override
  String get accountAddSignInMethod => 'افزودن روش ورود';

  @override
  String get accountAddSignInMethodDetails =>
      'یک روش ورود به این حساب Omi اضافه کنید. طرح، ضبط‌ها و سرویس‌های متصل شما در همین حساب باقی می‌مانند.';

  @override
  String get accountSignInConflictTitle => 'این روش ورود به حساب دیگری متصل است';

  @override
  String get accountSignInConflictDetails =>
      'هنوز وارد همین حساب هستید. هر حساب Omi طرح، ضبط‌ها و سرویس‌های متصل خودش را حفظ می‌کند.';

  @override
  String get accountSignInMethodAdded => 'روش ورود اضافه شد';

  @override
  String get authFailedToLinkGoogle => 'پیوند با Google ناموفق بود، لطفاً دوباره تلاش کنید.';

  @override
  String get authFailedToLinkApple => 'پیوند با Apple ناموفق بود، لطفاً دوباره تلاش کنید.';

  @override
  String get onboardingBluetoothRequired => 'اجازهِ Bluetooth برای اتصال به دستگاه ضروری است.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'اجازهِ Bluetooth رد شد. لطفاً اجازه را در تنظیمات سیستم اعطا کنید.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'وضعیت اجازهِ Bluetooth: $status. لطفاً تنظیمات سیستم را بررسی کنید.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'بررسی اجازهِ Bluetooth ناموفق بود: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'اجازهِ اطلاع رسانی رد شد. لطفاً اجازه را در تنظیمات سیستم اعطا کنید.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'اجازهِ اطلاع رسانی رد شد. لطفاً اجازه را در تنظیمات سیستم > اطلاع رسانی اعطا کنید.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'وضعیت اجازهِ اطلاع رسانی: $status. لطفاً تنظیمات سیستم را بررسی کنید.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'بررسی اجازهِ اطلاع رسانی ناموفق بود: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'لطفاً اجازهِ مکان را در تنظیمات > حریم خصوصی و امنیت > خدمات مکان اعطا کنید';

  @override
  String get onboardingMicrophoneRequired => 'اجازهِ میکروفن برای ضبط ضروری است.';

  @override
  String get onboardingMicrophoneDenied =>
      'اجازهِ میکروفن رد شد. لطفاً اجازه را در تنظیمات سیستم > حریم خصوصی و امنیت > میکروفن اعطا کنید.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'وضعیت اجازهِ میکروفن: $status. لطفاً تنظیمات سیستم را بررسی کنید.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'بررسی اجازهِ میکروفن ناموفق بود: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'اجازهِ ضبطِ صفحهِ نمایش برای ضبط صدای سیستم ضروری است.';

  @override
  String get onboardingScreenCaptureDenied =>
      'اجازهِ ضبطِ صفحهِ نمایش رد شد. لطفاً اجازه را در تنظیمات سیستم > حریم خصوصی و امنیت > ضبط صفحه اعطا کنید.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'وضعیت اجازهِ ضبطِ صفحهِ نمایش: $status. لطفاً تنظیمات سیستم را بررسی کنید.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'بررسی اجازهِ ضبطِ صفحهِ نمایش ناموفق بود: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'اجازهِ دسترسی برای تشخیص جلسات مرورگر ضروری است.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'وضعیت اجازهِ دسترسی: $status. لطفاً تنظیمات سیستم را بررسی کنید.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'بررسی اجازهِ دسترسی ناموفق بود: $error';
  }

  @override
  String get msgCameraNotAvailable => 'ضبطِ دوربین در این پلتفرم در دسترس نیست';

  @override
  String get msgCameraPermissionDenied => 'اجازهِ دوربین رد شد. لطفاً دسترسی به دوربین را مجاز کنید';

  @override
  String msgCameraAccessError(String error) {
    return 'خطا در دسترسی به دوربین: $error';
  }

  @override
  String get msgPhotoError => 'خطا در گرفتن عکس. لطفاً دوباره تلاش کنید.';

  @override
  String get msgMaxImagesLimit => 'می‌توانید تا 4 عکس انتخاب کنید';

  @override
  String msgFilePickerError(String error) {
    return 'خطا در باز کردن انتخاب‌کننده فایل: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'خطا در انتخاب عکس‌ها: $error';
  }

  @override
  String get msgPhotosPermissionDenied => 'اجازهِ عکس‌ها رد شد. لطفاً برای انتخاب عکس‌ها دسترسی به عکس‌ها را مجاز کنید';

  @override
  String get msgSelectImagesGenericError => 'خطا در انتخاب عکس‌ها. لطفاً دوباره تلاش کنید.';

  @override
  String get msgMaxFilesLimit => 'می‌توانید تا 4 فایل انتخاب کنید';

  @override
  String msgSelectFilesError(String error) {
    return 'خطا در انتخاب فایل‌ها: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'خطا در انتخاب فایل‌ها. لطفاً دوباره تلاش کنید.';

  @override
  String get msgUploadFileFailed => 'بارگذاری فایل ناموفق بود، لطفاً بعداً دوباره تلاش کنید';

  @override
  String get msgReadingMemories => 'در حال خواندن خاطراتِ شما…';

  @override
  String get msgLearningMemories => 'یادگیری از خاطراتِ شما…';

  @override
  String get msgUploadAttachedFileFailed => 'بارگذاری فایل پیوست‌شده ناموفق بود.';

  @override
  String captureRecordingError(String error) {
    return 'خطایی هنگام ضبط رخ داد: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'ضبط متوقف شد: $reason. ممکن است نیاز باشد نمایشگرهای خارجی را دوباره متصل کنید یا ضبط را دوباره شروع کنید.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'اجازهِ میکروفن مورد نیاز است';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'اجازهِ میکروفن را در تنظیمات سیستم اعطا کنید';

  @override
  String get captureScreenRecordingPermissionRequired => 'اجازهِ ضبطِ صفحه مورد نیاز است';

  @override
  String get captureDisplayDetectionFailed => 'تشخیص نمایشگر ناموفق بود. ضبط متوقف شد.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'URL webhook بایت‌های صدا نامعتبر است';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'URL webhook رونوشتِ بلادرنگ نامعتبر است';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'URL webhook ایجاد گفتگو نامعتبر است';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'URL webhook خلاصهِ روز نامعتبر است';

  @override
  String get devModeSettingsSaved => 'تنظیمات ذخیره شد!';

  @override
  String get voiceFailedToTranscribe => 'رونوشت صدا ناموفق بود';

  @override
  String get pdfTranscriptExport => 'صادرات رونوشت';

  @override
  String get pdfConversationExport => 'صادرات گفتگو';

  @override
  String pdfTitleLabel(String title) {
    return 'عنوان: $title';
  }

  @override
  String get conversationNewIndicator => 'جدید';

  @override
  String conversationPhotosCount(int count) {
    return '$count عکس';
  }

  @override
  String get mergingStatus => 'در حال ادغام…';

  @override
  String timeSecsSingular(int count) {
    return '$count ثانیه';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count ثانیه';
  }

  @override
  String timeMinSingular(int count) {
    return '$count دقیقه';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count دقیقه';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins دقیقه $secs ثانیه';
  }

  @override
  String timeHourSingular(int count) {
    return '$count ساعت';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count ساعت';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours ساعت $mins دقیقه';
  }

  @override
  String timeDaySingular(int count) {
    return '$count روز';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count روز';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days روز $hours ساعت';
  }

  @override
  String timeCompactSecs(int count) {
    return '$countث';
  }

  @override
  String timeCompactMins(int count) {
    return '$countد';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '$minsد $secsث';
  }

  @override
  String timeCompactHours(int count) {
    return '$countس';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '$hoursس $minsد';
  }

  @override
  String get moveToFolder => 'منتقل به پوشه';

  @override
  String get noFoldersAvailable => 'هیچ پوشه‌ای در دسترس نیست';

  @override
  String get newFolder => 'پوشه جدید';

  @override
  String get color => 'رنگ';

  @override
  String get waitingForDevice => 'در انتظار دستگاه…';

  @override
  String get saySomething => 'چیزی بگویید…';

  @override
  String get initialisingSystemAudio => 'مقدارِ اولیهِ صدای سیستم';

  @override
  String get stopRecording => 'ضبط را متوقف کنید';

  @override
  String get continueRecording => 'ادامهِ ضبط';

  @override
  String get initialisingRecorder => 'مقدارِ اولیهِ ضبط‌کننده';

  @override
  String get pauseRecording => 'ضبط را مکث کنید';

  @override
  String get resumeRecording => 'ادامهِ ضبط';

  @override
  String get noDailyRecapsYet => 'هنوز هیچ خلاصهِ روزانه‌ای وجود ندارد';

  @override
  String get dailyRecapsDescription => 'خلاصه‌های روزانهِ شما پس از تولید در اینجا ظاهر خواهد شد';

  @override
  String largeTimeGapDetected(String gap) {
    return 'فاصلهِ زمانیِ بزرگ تشخیص داده شد ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'فاصله‌های زمانیِ بزرگ تشخیص داده شدند ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health در این دستگاه در دسترس نیست';

  @override
  String get downloadAudio => 'دانلود صدا';

  @override
  String get audioDownloadSuccess => 'صدا با موفقیت دانلود شد';

  @override
  String get audioDownloadFailed => 'دانلود صدا ناموفق بود';

  @override
  String get downloadingAudio => 'در حال دانلود صدا…';

  @override
  String get shareAudio => 'اشتراک‌گذاری صدا';

  @override
  String get preparingAudio => 'آماده‌سازی صدا';

  @override
  String get gettingAudioFiles => 'در حال دریافت فایل‌های صدا…';

  @override
  String get downloadingAudioProgress => 'در حال دانلود صدا';

  @override
  String get processingAudio => 'پردازش صدا';

  @override
  String get combiningAudioFiles => 'در حال ترکیب فایل‌های صدا…';

  @override
  String get audioReady => 'صدا آماده است';

  @override
  String get openingShareSheet => 'در حال باز کردن برگ اشتراک‌گذاری…';

  @override
  String get audioShareFailed => 'اشتراک‌گذاری ناموفق بود';

  @override
  String get dailyRecaps => 'خلاصه‌های روزانه';

  @override
  String get removeFilter => 'حذف فیلتر';

  @override
  String get categoryConversationAnalysis => 'تجزیه و تحلیل گفتگو';

  @override
  String get categoryHealth => 'سلامت';

  @override
  String get categoryEducation => 'آموزش';

  @override
  String get categoryCommunication => 'ارتباط';

  @override
  String get categoryEmotionalSupport => 'پشتیبانی عاطفی';

  @override
  String get categoryProductivity => 'بهره‌وری';

  @override
  String get categoryEntertainment => 'سرگرمی';

  @override
  String get categoryFinancial => 'مالی';

  @override
  String get categoryTravel => 'سفر';

  @override
  String get categorySafety => 'ایمنی';

  @override
  String get categoryShopping => 'خرید';

  @override
  String get categorySocial => 'اجتماعی';

  @override
  String get categoryNews => 'اخبار';

  @override
  String get categoryUtilities => 'ابزارها';

  @override
  String get categoryOther => 'دیگر';

  @override
  String get capabilityChat => 'چت';

  @override
  String get capabilityConversations => 'گفتگو‌ها';

  @override
  String get capabilityExternalIntegration => 'یکپارچگی خارجی';

  @override
  String get capabilityNotification => 'اطلاع رسانی';

  @override
  String get triggerAudioBytes => 'بایت‌های صدا';

  @override
  String get triggerConversationCreation => 'ایجاد گفتگو';

  @override
  String get triggerTranscriptProcessed => 'رونوشت پردازش‌شده';

  @override
  String get actionCreateConversations => 'ایجاد گفتگو‌ها';

  @override
  String get actionCreateMemories => 'ایجاد خاطرات';

  @override
  String get actionReadConversations => 'خواندن گفتگو‌ها';

  @override
  String get actionReadMemories => 'خواندن خاطرات';

  @override
  String get actionReadTasks => 'خواندن وظایف';

  @override
  String get scopeUserName => 'نام کاربر';

  @override
  String get scopeUserFacts => 'حقایق کاربر';

  @override
  String get scopeUserConversations => 'گفتگو‌های کاربر';

  @override
  String get scopeUserChat => 'چتِ کاربر';

  @override
  String get capabilitySummary => 'خلاصه';

  @override
  String get capabilityFeatured => 'برگزیده';

  @override
  String get capabilityTasks => 'وظایف';

  @override
  String get capabilityIntegrations => 'یکپارچگی‌ها';

  @override
  String get categoryProductivityLifestyle => 'بهره‌وری و سبک زندگی';

  @override
  String get categorySocialEntertainment => 'شبکه‌های اجتماعی و سرگرمی';

  @override
  String get categoryProductivityTools => 'ابزارهای بهره‌وری و ابزارها';

  @override
  String get categoryPersonalWellness => 'فردی و سبک زندگی';

  @override
  String get rating => 'امتیاز';

  @override
  String get categories => 'دسته‌بندی‌ها';

  @override
  String get sortBy => 'ترتیب';

  @override
  String get highestRating => 'بالاترین امتیاز';

  @override
  String get lowestRating => 'پایین‌ترین امتیاز';

  @override
  String get resetFilters => 'بازنشانی فیلترها';

  @override
  String get applyFilters => 'اعمال فیلترها';

  @override
  String get mostInstalls => 'بیشترین نصب';

  @override
  String get couldNotOpenUrl => 'نتوانست URL را باز کند. لطفا دوباره تلاش کنید.';

  @override
  String get newTask => 'کار جدید';

  @override
  String get viewAll => 'مشاهده همه';

  @override
  String get expand => 'گسترش';

  @override
  String get addTask => 'افزودن کار';

  @override
  String get addMcpServer => 'افزودن سرور MCP';

  @override
  String get connectExternalAiTools => 'اتصال ابزارهای هوش مصنوعی خارجی';

  @override
  String get mcpServerUrl => 'آدرس سرور MCP';

  @override
  String mcpServerConnected(int count) {
    return '$count ابزار با موفقیت متصل شد';
  }

  @override
  String get mcpSignInNeeded => 'این اتصال به ورود دوباره نیاز دارد.';

  @override
  String get mcpConnectionFailed => 'اتصال به سرور MCP ناموفق بود';

  @override
  String get authorizingMcpServer => 'تأیید هویت…';

  @override
  String get whereDidYouHearAboutOmi => 'چگونه ما را پیدا کردید؟';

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
  String get otherSource => 'سایر';

  @override
  String get pleaseSpecify => 'لطفا مشخص کنید';

  @override
  String get event => 'رویداد';

  @override
  String get coworker => 'همکار';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'جستجوی Google';

  @override
  String get audioPlaybackUnavailable => 'فایل صوتی برای پخش دسترسی‌پذیر نیست';

  @override
  String get audioPlaybackFailed => 'نتوانست صوت را پخش کند. فایل ممکن است خراب یا حذف شده باشد.';

  @override
  String get connectionGuide => 'راهنمای اتصال';

  @override
  String get iveDoneThis => 'این کار را انجام داده‌ام';

  @override
  String get pairNewDevice => 'جفت کردن دستگاه جدید';

  @override
  String get dontSeeYourDevice => 'دستگاه خود را نمی‌بینید؟';

  @override
  String get reportAnIssue => 'گزارش یک مشکل';

  @override
  String get pairingTitleOmi => 'روشن کردن Omi';

  @override
  String get pairingDescOmi =>
      'دکمه را آن‌قدر فشار دهید تا Omi بلرزد. چراغ قرمز یعنی دستگاه روشن و آمادهٔ جفت‌شدن است.';

  @override
  String get pairingTitleOmiDevkit => 'قرار دادن Omi DevKit در حالت جفت‌کردن';

  @override
  String get pairingDescOmiDevkit => 'دکمه را یک بار فشار دهید تا روشن شود. LED هنگام جفت‌کردن بنفش خواهد چشمک زد.';

  @override
  String get pairingTitleOmiGlass => 'روشن کردن Omi Glass';

  @override
  String get pairingDescOmiGlass => 'با فشار دادن دکمه کناری برای 3 ثانیه خاموشی را روشن کنید.';

  @override
  String get pairingTitlePlaudNote => 'قرار دادن Plaud Note در حالت جفت‌کردن';

  @override
  String get pairingDescPlaudNote =>
      'دکمه کناری را برای 2 ثانیه فشار دهید و نگاه دارید. LED قرمز هنگام آماده‌باش برای جفت‌کردن چشمک خواهد زد.';

  @override
  String get pairingTitleBee => 'قرار دادن Bee در حالت جفت‌کردن';

  @override
  String get pairingDescBee => 'دکمه را 5 بار متوالی فشار دهید. نور آبی و سبز خواهد چشمک زد.';

  @override
  String get pairingTitleLimitless => 'قرار دادن Limitless در حالت جفت‌کردن';

  @override
  String get pairingDescLimitless =>
      'هنگامی که چراغی دیده شود، یک بار فشار دهید و سپس فشار دهید و نگاه دارید تا دستگاه نور صورتی نشان دهد، سپس رها کنید.';

  @override
  String get pairingTitleFriendPendant => 'قرار دادن Friend Pendant در حالت جفت‌کردن';

  @override
  String get pairingDescFriendPendant =>
      'دکمه روی مدال را فشار دهید تا روشن شود. به‌طور خودکار وارد حالت جفت‌کردن خواهد شد.';

  @override
  String get pairingTitleFieldy => 'قرار دادن Fieldy در حالت جفت‌کردن';

  @override
  String get pairingDescFieldy => 'دستگاه را فشار دهید و نگاه دارید تا نور ظاهر شود.';

  @override
  String get pairingTitleAppleWatch => 'اتصال Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'برنامه Omi را روی Apple Watch نصب و باز کنید، سپس در برنامه روی Connect ضربه بزنید.';

  @override
  String get pairingTitleNeoOne => 'قرار دادن Neo One در حالت جفت‌کردن';

  @override
  String get pairingDescNeoOne => 'دکمه برق را فشار دهید و نگاه دارید تا LED چشمک بزند. دستگاه قابل کشف خواهد بود.';

  @override
  String get downloadingFromDevice => 'دانلود از دستگاه';

  @override
  String get reconnectingToInternet => 'بازاتصال به اینترنت…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'آپلود $current از $total';
  }

  @override
  String get processingOnServer => 'پردازش روی سرور…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'پردازش… $current/$total بخش';
  }

  @override
  String get processedStatus => 'پردازش شده';

  @override
  String get corruptedStatus => 'خراب';

  @override
  String nPending(int count) {
    return '$count در انتظار';
  }

  @override
  String nProcessed(int count) {
    return '$count پردازش شده';
  }

  @override
  String get synced => 'همگام‌سازی شده';

  @override
  String get noPendingRecordings => 'بدون ضبط‌های در انتظار';

  @override
  String get noProcessedRecordings => 'هنوز بدون ضبط‌های پردازش شده';

  @override
  String get pending => 'در انتظار';

  @override
  String whatsNewInVersion(String version) {
    return 'جدیدترین‌های نسخه $version';
  }

  @override
  String get addToYourTaskList => 'افزودن به فهرست کارهای شما؟';

  @override
  String get failedToCreateShareLink => 'انشاء لینک اشتراک ناموفق بود';

  @override
  String get deleteGoal => 'حذف هدف';

  @override
  String get deviceUpToDate => 'دستگاه شما به‌روز است';

  @override
  String get wifiConfiguration => 'تنظیم WiFi';

  @override
  String get wifiConfigurationSubtitle => 'مختصات WiFi خود را وارد کنید تا دستگاه بتواند فیرم‌ور را دانلود کند.';

  @override
  String get networkNameSsid => 'نام شبکه (SSID)';

  @override
  String get enterWifiNetworkName => 'نام شبکه WiFi را وارد کنید';

  @override
  String get enterWifiPassword => 'رمز WiFi را وارد کنید';

  @override
  String get appIconLabel => 'نماد برنامه';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'این چیزهایی هستند که درباره شما می‌دانم';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'این نقشه با یادگیری Omi از گفتگوهای شما به‌روز شود.';

  @override
  String get apiEnvironment => 'محیط API';

  @override
  String get production => 'تولید';

  @override
  String get staging => 'انتقالی';

  @override
  String get switchRequiresRestart => 'تغییر نیاز به راه‌اندازی مجدد برنامه دارد';

  @override
  String get switchApiConfirmTitle => 'تبدیل محیط API';

  @override
  String switchApiConfirmBody(String environment) {
    return 'تغییر به $environment؟ برای اعمال تغییرات باید برنامه را ببندید و دوباره باز کنید.';
  }

  @override
  String get switchAndRestart => 'تغییر';

  @override
  String get stagingDisclaimer =>
      'انتقالی ممکن است دارای اشکال باشد، عملکرد نامتناسب داشته باشد و داده‌ها ممکن است از دست برود. فقط برای آزمایش استفاده کنید.';

  @override
  String get apiEnvSavedRestartRequired => 'ذخیره شد. برنامه را ببندید و دوباره باز کنید تا اعمال شود.';

  @override
  String get shared => 'اشتراک شده';

  @override
  String get onlyYouCanSeeConversation => 'فقط شما می‌توانید این گفتگو را ببینید';

  @override
  String get anyoneWithLinkCanView => 'هر کسی با لینک می‌تواند ببیند';

  @override
  String get tasksCleanTodayTitle => 'کارهای امروز را پاک کنید؟';

  @override
  String get tasksCleanTodayMessage => 'این فقط ددلاین‌ها را حذف خواهد کرد';

  @override
  String get tasksOverdue => 'تاخیری';

  @override
  String get phoneCallsWithOmi => 'تماس‌های تلفنی با Omi';

  @override
  String get phoneCallsSubtitle => 'تماس بگیرید با رونویسی زمان‌حقیقی';

  @override
  String get phoneSetupStep1Title => 'تأیید شماره تلفن خود';

  @override
  String get phoneSetupStep1Subtitle => 'ما برای تأیید این‌که متعلق به شما است تماس خواهیم گرفت';

  @override
  String get phoneSetupStep2Title => 'وارد کردن کد تأیید';

  @override
  String get phoneSetupStep2Subtitle => 'کد کوتاهی که در طول تماس تایپ خواهید کرد';

  @override
  String get phoneSetupStep3Title => 'شروع به تماس با مخاطبین خود کنید';

  @override
  String get phoneSetupStep3Subtitle => 'با رونویسی زمان‌حقیقی درون‌ساخت';

  @override
  String get phoneGetStarted => 'شروع کنید';

  @override
  String get callRecordingConsentDisclaimer => 'ضبط تماس ممکن است نیاز به رضایت در حوزه قانونی شما داشته باشد';

  @override
  String get enterYourNumber => 'شماره خود را وارد کنید';

  @override
  String get phoneNumberCallerIdHint => 'پس از تأیید، این شماره شناسه تماس‌گیرنده شما خواهد شد';

  @override
  String get phoneNumberHint => 'شماره تلفن';

  @override
  String get failedToStartVerification => 'شروع تأیید ناموفق بود';

  @override
  String get phoneContinue => 'ادامه';

  @override
  String get verifyYourNumber => 'شماره خود را تأیید کنید';

  @override
  String get answerTheCallFrom => 'به تماس از جواب دهید';

  @override
  String get onTheCallEnterThisCode => 'در طول تماس، این کد را وارد کنید';

  @override
  String get followTheVoiceInstructions => 'دستورالعمل‌های صدایی را دنبال کنید';

  @override
  String get statusCalling => 'درحال تماس…';

  @override
  String get statusCallInProgress => 'تماس جاری است';

  @override
  String get statusVerifiedLabel => 'تأیید شده';

  @override
  String get statusCallMissed => 'تماس غفلت‌زده';

  @override
  String get statusTimedOut => 'مهلت زمانی تمام شد';

  @override
  String get phoneTryAgain => 'دوباره تلاش کنید';

  @override
  String get phonePageTitle => 'تلفن';

  @override
  String get phoneContactsTab => 'مخاطبین';

  @override
  String get phoneKeypadTab => 'صفحه کلید';

  @override
  String get grantContactsAccess => 'اجازه دسترسی به مخاطبین خود را بدهید';

  @override
  String get phoneAllow => 'اجازه دهید';

  @override
  String get phoneSearchHint => 'جستجو';

  @override
  String get phoneNoContactsFound => 'هیچ مخاطب پیدا نشد';

  @override
  String get phoneEnterNumber => 'شماره را وارد کنید';

  @override
  String get failedToStartCall => 'شروع تماس ناموفق بود';

  @override
  String get callStateConnecting => 'در حال اتصال…';

  @override
  String get callStateRinging => 'درحال زنگ خوردن…';

  @override
  String get callStateEnded => 'تماس پایان یافت';

  @override
  String get callStateFailed => 'تماس ناموفق بود';

  @override
  String get transcriptPlaceholder => 'رونویسی در اینجا ظاهر خواهد شد…';

  @override
  String get phoneUnmute => 'بی‌سکوت کردن';

  @override
  String get phoneMute => 'سکوت';

  @override
  String get phoneSpeaker => 'بلندگو';

  @override
  String get phoneEndCall => 'پایان';

  @override
  String get phoneCallSettingsTitle => 'تنظیمات تماس تلفنی';

  @override
  String get showPhoneCallButtonTitle => 'نمایش دکمه تماس';

  @override
  String get showPhoneCallButtonDesc => 'نمایش دکمه تماس تلفنی در صفحه اصلی';

  @override
  String get yourVerifiedNumbers => 'شماره‌های تأیید شده شما';

  @override
  String get verifiedNumbersDescription => 'هنگامی که شما تماس می‌گیرید، طرف مقابل این شماره را روی تلفن خود خواهد دید';

  @override
  String get noVerifiedNumbers => 'بدون شماره تأیید شده';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return '$phoneNumber را حذف کنید؟';
  }

  @override
  String get deletePhoneNumberWarning => 'برای تماس‌گیری باید دوباره تأیید کنید';

  @override
  String get phoneDeleteButton => 'حذف';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'تأیید شده $minutesد پیش';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'تأیید شده $hoursس پیش';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'تأیید شده $daysر پیش';
  }

  @override
  String verifiedOnDate(String date) {
    return 'تأیید شده در $date';
  }

  @override
  String get verifiedFallback => 'تأیید شده';

  @override
  String get callAlreadyInProgress => 'تماس دیگری در حال انجام است';

  @override
  String get failedToGetCallToken => 'دریافت توکن تماس ناموفق بود. ابتدا شماره تلفن خود را تأیید کنید.';

  @override
  String get failedToInitializeCallService => 'اولیه‌سازی سرویس تماس ناموفق بود';

  @override
  String get speakerLabelYou => 'شما';

  @override
  String get speakerLabelUnknown => 'نامشخص';

  @override
  String get showDailyScoreOnHomepage => 'نمایش امتیاز روزانه در صفحه اصلی';

  @override
  String get showTasksOnHomepage => 'نمایش کارها در صفحه اصلی';

  @override
  String get phoneCallsUnlimitedOnly => 'تماس‌های تلفنی از طریق Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'از طریق Omi تماس بگیرید و رونویسی زمان‌حقیقی، خلاصه‌های خودکار و موارد دیگر را دریافت کنید. منحصراً برای مشترکین نسخه Unlimited در دسترس است.';

  @override
  String get phoneCallsUpsellFeature1 => 'رونویسی زمان‌حقیقی هر تماس';

  @override
  String get phoneCallsUpsellFeature2 => 'خلاصه‌های خودکار تماس و وظایف';

  @override
  String get phoneCallsUpsellFeature3 => 'گیرندگان شماره واقعی شما را می‌بینند، نه یک عدد تصادفی';

  @override
  String get phoneCallsUpgradeButton => 'ارتقا به Unlimited';

  @override
  String get phoneCallsMaybeLater => 'شاید بعدا';

  @override
  String get deleteSynced => 'حذف همگام‌سازی شده';

  @override
  String get deletePending => 'حذف در انتظار';

  @override
  String get deleteAll => 'حذف همه';

  @override
  String nFiles(int count) {
    return '$count ضبط';
  }

  @override
  String get manageStorage => 'مدیریت فضای ذخیره‌سازی';

  @override
  String get phoneKeypad => 'صفحه کلید';

  @override
  String get phoneHideKeypad => 'پنهان کردن صفحه کلید';

  @override
  String get fairUsePolicy => 'استفاده منصفانه';

  @override
  String get fairUseLoadError => 'بارگذاری وضعیت استفاده منصفانه ناموفق بود. لطفا دوباره تلاش کنید.';

  @override
  String get fairUseStatusNormal => 'میزان استفاده شما در حدود معمول است.';

  @override
  String get fairUseStageNormal => 'عادی';

  @override
  String get fairUseStageWarning => 'هشدار';

  @override
  String get fairUseStageThrottle => 'محدود شده';

  @override
  String get fairUseStageRestrict => 'محدود';

  @override
  String get fairUseSpeechUsage => 'استفاده از گفتار';

  @override
  String get fairUseToday => 'امروز';

  @override
  String get fairUse3Day => 'غلتش 3 روزه';

  @override
  String get fairUseWeekly => 'غلتش هفتگی';

  @override
  String get fairUseAboutTitle => 'درباره استفاده منصفانه';

  @override
  String get fairUseAboutBody =>
      'Omi برای گفتگوهای شخصی، جلسات و تعاملات زنده طراحی شده است. میزان استفاده بر اساس مدت زمان صحبت سنجیده می‌شود، نه مدت زمان اتصال. اگر استفاده شما خیلی بیشتر از استفاده شخصی معمول باشد، ابتدا هشدار دریافت می‌کنید. استفاده سنگین مداوم ممکن است رونویسی را کند یا محدود کند.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef کپی شد';
  }

  @override
  String get fairUseDailyTranscription => 'رونویسی روزانه';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '$usedد / $limitد';
  }

  @override
  String get fairUseBudgetExhausted => 'محدودیت رونویسی روزانه به پایان رسید';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'بازنشانی $time';
  }

  @override
  String get transcriptionPaused => 'ضبط، بازاتصال';

  @override
  String get transcriptionPausedReconnecting => 'هنوز ضبط می‌شود — دوباره اتصال به رونویسی…';

  @override
  String fairUseBannerStatus(String status) {
    return 'استفاده منصفانه: $status';
  }

  @override
  String get improveConnectionTitle => 'بهبود اتصال';

  @override
  String get improveConnectionContent =>
      'ما نحوه اتصال Omi به دستگاه شما را بهبود دادیم. برای فعال کردن آن، لطفا به صفحه اطلاعات دستگاه بروید، روی \"قطع دستگاه\" ضربه بزنید و سپس دستگاه خود را دوباره جفت کنید.';

  @override
  String get improveConnectionAction => 'فهمیدم';

  @override
  String clockSkewWarning(int minutes) {
    return 'ساعت دستگاه شما تقریبا $minutes دقیقه جلو یا عقب است. تنظیمات تاریخ و ساعت را بررسی کنید.';
  }

  @override
  String get omisStorage => 'فضای ذخیره‌سازی Omi';

  @override
  String get phoneStorage => 'فضای ذخیره‌سازی تلفن';

  @override
  String get cloudStorage => 'فضای ذخیره‌سازی ابری';

  @override
  String get howSyncingWorks => 'نحوه کار همگام‌سازی';

  @override
  String get noSyncedRecordings => 'هنوز بدون ضبط‌های همگام‌سازی شده';

  @override
  String get recordingsSyncAutomatically => 'ضبط‌ها به‌طور خودکار همگام‌سازی می‌شوند — هیچ اقدامی لازم نیست.';

  @override
  String get filesDownloadedUploadedNextTime => 'فایل‌های بارگذاری‌شده قبلا در دفعه بعد بارگذاری خواهند شد.';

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
  String get tapToView => 'برای مشاهده ضربه بزنید';

  @override
  String get syncFailed => 'همگام‌سازی ناموفق بود';

  @override
  String get keepSyncing => 'همگام‌سازی را ادامه دهید';

  @override
  String get cancelSyncQuestion => 'همگام‌سازی را لغو کنید؟';

  @override
  String get phoneStorageDesc =>
      'هنگامی که Omi دوباره متصل شود، ضبط‌ها به‌طور خودکار به تلفن شما به‌عنوان یک ناحیه نگهداری موقت قبل از بارگذاری منتقل می‌شوند.';

  @override
  String get cloudStorageDesc =>
      'پس از بارگذاری، ضبط‌های شما پردازش و رونویسی می‌شوند. گفتگوها در عرض یک دقیقه در دسترس خواهند بود.';

  @override
  String get tipKeepPhoneNearby => 'تلفن خود را نزدیک نگاه دارید تا همگام‌سازی سریع‌تر شود';

  @override
  String get tipStableInternet => 'سرعات اینترنت پایدار بارگذاری ابری را تسریع می‌کند';

  @override
  String get tipAutoSync => 'ضبط‌ها به‌طور خودکار همگام‌سازی می‌شوند';

  @override
  String get storageSection => 'فضای ذخیره‌سازی';

  @override
  String get permissions => 'مجوزها';

  @override
  String get permissionEnabled => 'فعال شده';

  @override
  String get permissionEnable => 'فعال کردن';

  @override
  String get permissionsPageDescription =>
      'Omi از این‌ها استفاده می‌کند تا به دستگاهتان متصل شود، صدا ضبط کند، در پس‌زمینه کار کند، یادآوری بفرستد و محل گفتگوها را ثبت کند.';

  @override
  String get permissionsRequiredDescription =>
      'Omi برای کار صحیح به چند مجوز نیاز دارد. برای ادامه لطفا آن‌ها را اعطا کنید.';

  @override
  String get permissionsSetupTitle => 'بهترین تجربه را بدست آورید';

  @override
  String get permissionsChangeAnytime => 'می‌توانید این مجوزها را هر زمان در تنظیمات > مجوزها تغییر دهید';

  @override
  String get location => 'مکان';

  @override
  String get microphone => 'میکروفن';

  @override
  String get whyAreYouCanceling => 'چرا لغو می‌کنید؟';

  @override
  String get cancelReasonSubtitle => 'می‌توانید بگویید چرا می‌روید؟';

  @override
  String get cancelReasonTooExpensive => 'بیش از حد گران است';

  @override
  String get cancelReasonNotUsing => 'به‌اندازه کافی از آن استفاده نمی‌کنم';

  @override
  String get cancelReasonMissingFeatures => 'ویژگی‌های گمشده';

  @override
  String get cancelReasonAudioQuality => 'کیفیت صوت/رونویسی';

  @override
  String get cancelReasonBatteryDrain => 'نگرانی‌های تخلیه باتری';

  @override
  String get cancelReasonFoundAlternative => 'یک جایگزین پیدا کردم';

  @override
  String get cancelReasonOther => 'سایر';

  @override
  String get tellUsMore => 'بیشتر بگویید (اختیاری)';

  @override
  String get cancelReasonDetailHint => 'ما از هر نظری قدردان هستیم…';

  @override
  String get justAMoment => 'لطفا صبر کنید';

  @override
  String get cancelConsequencesSubtitle => 'ما به شدت توصیه می‌کنیم گزینه‌های دیگر را کاوش کنید به جای لغو.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'نسخه شما تا $date فعال خواهد ماند. پس از آن، به نسخه رایگان با ویژگی‌های محدود منتقل خواهید شد.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'دوره آزمایشی رایگان شما تا $date ادامه دارد. تا آن زمان هیچ هزینه‌ای نمی‌پردازید.';
  }

  @override
  String get keepMyTrial => 'حفظ دوره آزمایشی';

  @override
  String get ifYouCancel => 'اگر لغو کنید:';

  @override
  String get cancelConsequenceNoAccess => 'رونویسی ابری به ساعت‌های ماهانهٔ طرح رایگان محدود است.';

  @override
  String get cancelConsequenceBattery =>
      'پس از پایان ساعت‌های ابری رایگان، می‌توانید روی یک گوشی پشتیبانی‌شده رونویسی کنید.';

  @override
  String get cancelConsequenceSpeakers => 'نمی‌تواند افراد دیگر را از روی صدا تشخیص دهد.';

  @override
  String get confirmAndCancel => 'تأیید و لغو';

  @override
  String get cancelConsequencePhoneCalls => 'بدون رونویسی تماس تلفنی زمان‌حقیقی';

  @override
  String get feedbackTitleTooExpensive => 'چه قیمتی برای شما مناسب است؟';

  @override
  String get feedbackTitleMissingFeatures => 'چه ویژگی‌هایی را از دست دادید؟';

  @override
  String get feedbackTitleAudioQuality => 'چه مشکلاتی را تجربه کردید؟';

  @override
  String get feedbackTitleBatteryDrain => 'درباره مشکلات باتری بگویید';

  @override
  String get feedbackTitleFoundAlternative => 'به چه چیز روی می‌آورید؟';

  @override
  String get feedbackTitleNotUsing => 'چه چیز Omi را برای شما مفید‌تر می‌کند؟';

  @override
  String get feedbackSubtitleTooExpensive => 'نظر شما به ما در یافتن تعادل صحیح کمک می‌کند.';

  @override
  String get feedbackSubtitleMissingFeatures => 'ما همیشه در حال ساخت هستیم — این به ما کمک می‌کند اولویت بندی کنیم.';

  @override
  String get feedbackSubtitleAudioQuality => 'ما دوست داریم بفهمیم چه چیز غلط شد.';

  @override
  String get feedbackSubtitleBatteryDrain => 'این به تیم سخت‌افزار ما کمک می‌کند تا بهبود کند.';

  @override
  String get feedbackSubtitleFoundAlternative => 'ما دوست داریم بدانیم که چه چیز توجه شما را جلب کرد.';

  @override
  String get feedbackSubtitleNotUsing => 'ما می‌خواهیم Omi را برای شما مفید‌تر کنیم.';

  @override
  String get deviceDiagnostics => 'تشخیص دستگاه';

  @override
  String get signalStrength => 'قوت سیگنال';

  @override
  String get connectionUptime => 'وقت‌فعال';

  @override
  String get reconnections => 'باز اتصال‌ها';

  @override
  String get disconnectHistory => 'سابقه قطع';

  @override
  String get noDisconnectsRecorded => 'بدون قطع ثبت شده';

  @override
  String get diagnostics => 'تشخیص';

  @override
  String get waitingForData => 'درانتظار داده‌ها…';

  @override
  String get liveRssiOverTime => 'RSSI زنده در طول زمان';

  @override
  String get noRssiDataYet => 'هنوز داده RSSI نیست';

  @override
  String get collectingData => 'جمع‌آوری داده‌ها…';

  @override
  String get cleanDisconnect => 'قطع تمیز';

  @override
  String get connectionTimeout => 'مهلت زمانی اتصال';

  @override
  String get remoteDeviceTerminated => 'دستگاه دور خاتمه یافت';

  @override
  String get pairedToAnotherPhone => 'جفت شده با تلفن دیگری';

  @override
  String get linkKeyMismatch => 'عدم تطابق کلید پیوند';

  @override
  String get connectionFailed => 'اتصال ناموفق بود';

  @override
  String get appClosed => 'برنامه بسته شد';

  @override
  String get manualDisconnect => 'قطع دستی';

  @override
  String lastNEvents(int count) {
    return 'آخرین $count رویداد';
  }

  @override
  String get signal => 'سیگنال';

  @override
  String get battery => 'باتری';

  @override
  String get excellent => 'عالی';

  @override
  String get good => 'خوب';

  @override
  String get fair => 'قابل قبول';

  @override
  String get weak => 'ضعیف';

  @override
  String gattError(String code) {
    return 'خطای GATT ($code)';
  }

  @override
  String get batteryHistory => 'باتری';

  @override
  String get noBatteryDataYet => 'هنوز داده‌ای از باتری موجود نیست';

  @override
  String get day => 'روز';

  @override
  String get week => 'هفته';

  @override
  String get rollbackToStableFirmware => 'برگشت به فیرم‌ور پایدار';

  @override
  String get rollbackConfirmTitle => 'فیرم‌ور را برگرداند؟';

  @override
  String rollbackConfirmMessage(String version) {
    return 'این فیرم‌ور فعلی شما را با آخرین نسخه پایدار ($version) جایگزین خواهد کرد. دستگاه شما پس از به‌روز‌رسانی راه‌اندازی مجدد خواهد شد.';
  }

  @override
  String get stableFirmware => 'فیرم‌ور پایدار';

  @override
  String get fetchingStableFirmware => 'بازیافت آخرین فیرم‌ور پایدار…';

  @override
  String get noStableFirmwareFound => 'نتوانست نسخه فیرم‌ور پایدار برای دستگاه شما پیدا کند.';

  @override
  String get installStableFirmware => 'نصب فیرم‌ور پایدار';

  @override
  String get alreadyOnStableFirmware => 'شما قبلا در آخرین نسخه پایدار هستید.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration صوت ذخیره شده محلی';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'در حال بارگذاری $duration صدا برای پیاده‌سازی متن…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'تلاش دوباره برای بارگذاری… $duration صدا روی گوشی شما نگه داشته شده است';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'بارگذاری ناموفق بود — $duration صدا روی گوشی شما نگه داشته شد. برای تلاش دوباره ضربه بزنید.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'بارگذاری ناموفق بود — $duration صدا روی گوشی شما نگه داشته شد.';
  }

  @override
  String get listeningTranscriptWillAppear => 'در حال گوش دادن… متن پیاده‌شده اینجا نمایش داده می‌شود.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'ضبط آفلاین — وقتی دوباره آنلاین شوید، متن پیاده‌شده به‌روز می‌شود.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'پیاده‌سازی متن در دسترس نیست — ضبط ادامه دارد و صدای شما ذخیره می‌شود.';

  @override
  String get captureNoAudioFromPendant => 'صدایی از آویز نمی‌رسد';

  @override
  String get capturing => 'در حال ضبط';

  @override
  String get capturingPhotos => 'در حال گرفتن عکس';

  @override
  String get willSyncAutomatically => 'به‌طور خودکار همگام‌سازی خواهد شد';

  @override
  String get enableLocationTitle => 'فعال کردن مکان';

  @override
  String get enableLocationDescription => 'مجوز مکان برای یافتن دستگاه‌های Bluetooth نزدیک لازم است.';

  @override
  String get voiceRecordingFound => 'ضبط پیدا شد';

  @override
  String get transcriptionConnecting => 'اتصال رونویسی…';

  @override
  String get transcriptionReconnecting => 'باز اتصال رونویسی…';

  @override
  String get transcriptionUnavailable => 'رونویسی در دسترس نیست';

  @override
  String get audioOutput => 'خروجی صوت';

  @override
  String get firmwareWarningTitle => 'مهم: قبل از به‌روزرسانی بخوانید';

  @override
  String get firmwareFormatWarning =>
      'این فریمور کارت SD را فرمت می‌کند. لطفاً قبل از ارتقا مطمئن شوید که تمام داده‌های آفلاین همگام‌سازی شده‌اند.\n\nاگر بعد از نصب این نسخه چراغ قرمز چشمک‌زن دیدید، نگران نشوید. کافی است دستگاه را به برنامه متصل کنید و باید آبی شود. چراغ قرمز به این معنی است که ساعت دستگاه هنوز همگام‌سازی نشده است.';

  @override
  String get continueAnyway => 'ادامه';

  @override
  String get tasksClearCompleted => 'پاک کردن تکمیل‌شده‌ها';

  @override
  String get tasksSelectAll => 'انتخاب همه';

  @override
  String tasksDeleteSelected(int count) {
    return 'حذف $count وظیفه';
  }

  @override
  String get tasksMarkComplete => 'به عنوان تکمیل‌شده علامت‌گذاری شد';

  @override
  String get appleHealthManageNote =>
      'Omi از طریق چارچوب HealthKit اپل به Apple Health دسترسی دارد. در هر زمان می‌توانید دسترسی را از تنظیمات iOS لغو کنید.';

  @override
  String get appleHealthConnectCta => 'اتصال به Apple Health';

  @override
  String get appleHealthDisconnectCta => 'قطع اتصال از Apple Health';

  @override
  String get appleHealthConnectedBadge => 'متصل';

  @override
  String get appleHealthFeatureChatTitle => 'درباره سلامتی خود گفتگو کنید';

  @override
  String get appleHealthFeatureChatDesc => 'از Omi درباره قدم‌ها، خواب، ضربان قلب و تمرین‌های خود بپرسید.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'دسترسی فقط خواندنی';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi هرگز در Apple Health نمی‌نویسد و داده‌های شما را تغییر نمی‌دهد.';

  @override
  String get appleHealthFeatureSecureTitle => 'همگام‌سازی امن';

  @override
  String get appleHealthFeatureSecureDesc => 'داده‌های Apple Health شما به‌صورت خصوصی با حساب Omi همگام می‌شوند.';

  @override
  String get appleHealthDeniedTitle => 'دسترسی به Apple Health رد شد';

  @override
  String get appleHealthDeniedBody =>
      'Omi مجوز خواندن داده‌های Apple Health شما را ندارد. آن را در تنظیمات iOS ← حریم خصوصی و امنیت ← Health ← Omi فعال کنید.';

  @override
  String get deleteFlowReasonTitle => 'چرا می‌روید؟';

  @override
  String get deleteFlowReasonSubtitle => 'بازخورد شما به ما کمک می‌کند Omi را برای همه بهتر کنیم.';

  @override
  String get deleteReasonPrivacy => 'نگرانی‌های حریم خصوصی';

  @override
  String get deleteReasonNotUsing => 'به اندازه کافی استفاده نمی‌کنم';

  @override
  String get deleteReasonMissingFeatures => 'ویژگی‌هایی که نیاز دارم وجود ندارد';

  @override
  String get deleteReasonTechnicalIssues => 'مشکلات فنی زیاد';

  @override
  String get deleteReasonFoundAlternative => 'از چیز دیگری استفاده می‌کنم';

  @override
  String get deleteReasonTakingBreak => 'فقط کمی استراحت می‌کنم';

  @override
  String get deleteReasonOther => 'دیگر';

  @override
  String get deletePauseInsteadTitle => 'به‌جای حذف، Omi را موقتاً متوقف می‌کنید؟';

  @override
  String get deletePauseInsteadSubtitle => 'ضبط را متوقف کنید و همه‌چیز را نگه دارید. هر زمان خواستید برگردید.';

  @override
  String get deletePauseRecordingLine => 'ضبط متوقف می‌شود. در زمان نبودنتان، مورد جدیدی ضبط نمی‌شود.';

  @override
  String get deletePauseKeepLine => 'خاطرات، گفتگوها و برنامه‌های شما بدون تغییر حفظ می‌شوند.';

  @override
  String get deletePauseReturnLine =>
      'از حساب خارج نمی‌شوید. هر زمان خواستید ضبط را از سر بگیرید. اشتراک شما بدون تغییر ادامه می‌یابد.';

  @override
  String get pauseOmiButton => 'توقف موقت Omi';

  @override
  String get continueDeletingButton => 'ادامه حذف';

  @override
  String get deleteFlowFeedbackTitle => 'بیشتر بگویید';

  @override
  String get deleteFlowFeedbackSubtitle => 'چه چیزی باعث می‌شد Omi برای شما مفید باشد؟';

  @override
  String get deleteFlowFeedbackHint => 'اختیاری — نظرات شما به ما کمک می‌کند محصول بهتری بسازیم.';

  @override
  String get deleteFlowConfirmTitle => 'حساب خود را حذف می‌کنید؟';

  @override
  String get deleteFlowConfirmSubtitle => 'این کار قابل بازگشت نیست، حتی توسط پشتیبانی.';

  @override
  String get deleteConsequenceSubscription => 'هرگونه اشتراک فعال لغو خواهد شد.';

  @override
  String get deleteConsequenceNoRecovery => 'حساب شما قابل بازیابی نیست — حتی توسط پشتیبانی.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط هنوز در حال پردازش هستند. اگر اکنون حذف کنید، از دست می‌روند.',
      one: 'یک ضبط هنوز در حال پردازش است. اگر اکنون حذف کنید، از دست می‌رود.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'برای بازیابی حساب، تا $days روز دیگر دوباره وارد شوید.',
      one: 'برای بازیابی حساب، تا ۱ روز دیگر دوباره وارد شوید.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'برای تأیید، DELETE را تایپ کنید';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'حذف دائمی حساب';

  @override
  String get keepMyAccount => 'حفظ حساب من';

  @override
  String get deleteAccountFailed => 'حذف حساب شما ممکن نشد. لطفاً دوباره تلاش کنید.';

  @override
  String get planUpdate => 'به‌روزرسانی طرح';

  @override
  String get upgradeYourPlan => 'طرح خود را ارتقا دهید';

  @override
  String get youAreOnAPaidPlan => 'شما در یک طرح پولی هستید.';

  @override
  String get chatTitle => 'چت';

  @override
  String get chatMessages => 'پیام';

  @override
  String get unlimitedChatThisMonth => 'پیام‌های چت نامحدود این ماه';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used از $limit بودجه محاسباتی استفاده شده';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used از $limit پیام این ماه استفاده شده';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit استفاده شده';
  }

  @override
  String get chatLimitReachedUpgrade => 'سقف چت تمام شد. برای پیام‌های بیشتر ارتقا دهید.';

  @override
  String get chatLimitReachedTitle => 'سقف چت تمام شد';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'شما $used از $limitDisplay را در طرح $plan استفاده کرده‌اید.';
  }

  @override
  String resetsInDays(int count) {
    return 'بازنشانی در $count روز';
  }

  @override
  String resetsInHours(int count) {
    return 'بازنشانی در $count ساعت';
  }

  @override
  String get resetsSoon => 'به‌زودی بازنشانی می‌شود';

  @override
  String get upgradePlan => 'ارتقای طرح';

  @override
  String get billingMonthly => 'ماهانه';

  @override
  String get billingYearly => 'سالانه';

  @override
  String savePercent(int percent) {
    return '~$percent% صرفه‌جویی';
  }

  @override
  String get popular => 'محبوب';

  @override
  String get currentPlan => 'فعلی';

  @override
  String neoSubtitle(int count) {
    return '$count پرسش در ماه';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count پرسش در ماه';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'چت: $used / $limit مصرف‌شده این ماه';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'چت: $used مصرف‌شده این ماه';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'چت: $used / $limit پیام این ماه';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'چت: $used پیام این ماه';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'شما به حد ماهانه خود رسیده‌اید. برای ادامه گفتگو با Omi بدون محدودیت ارتقا دهید.';

  @override
  String get voiceResponseAudio => 'خواندن پاسخ Omi با صدای بلند';

  @override
  String get voiceResponseMode => 'پاسخ صوتی';

  @override
  String get voiceResponseModeTitle => 'چه زمانی پاسخ‌ها خوانده شوند';

  @override
  String get voiceResponseOff => 'خاموش';

  @override
  String get voiceResponseHeadphonesOnly => 'فقط هدفون';

  @override
  String get voiceResponseAlways => 'همیشه';

  @override
  String get agreeAndContinue => 'موافقم و ادامه';

  @override
  String get startVoiceRecording => 'شروع ضبط صدا';

  @override
  String get startCallRecording => 'شروع ضبط تماس';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'حالت صوتی';

  @override
  String get quickActionAskOmi => 'از Omi هر چیزی بپرسید';

  @override
  String get record => 'ضبط';

  @override
  String get stop => 'توقف';

  @override
  String get recordWithPhoneMic => 'ضبط با میکروفون تلفن';

  @override
  String get recordWithPhoneMicSubtitle => 'با میکروفون این گوشی ضبط و رونویسی کنید';

  @override
  String get phoneCall => 'تماس تلفنی';

  @override
  String get phoneCallSubtitle => 'یک تماس را با رونویسی زنده ضبط کنید';

  @override
  String get searchActionItems => 'جستجوی وظایف';

  @override
  String get selectActionItems => 'انتخاب چندگانه';

  @override
  String chooseExportDestination(int count) {
    return 'صادرات $count مورد به…';
  }

  @override
  String get bulkExportInProgress => 'در حال صادرات…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return '$count به $platform صادر شد';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return '$success از $total به $platform صادر شد';
  }

  @override
  String get showCompletedTasks => 'نمایش انجام‌شده‌ها';

  @override
  String get hideCompletedTasks => 'پنهان کردن انجام‌شده‌ها';

  @override
  String get selectAllTasksMenu => 'انتخاب همه';

  @override
  String get connectTaskAppToExport => 'برای صادرات، یک برنامه وظایف را در تنظیمات متصل کنید';

  @override
  String get connectAction => 'اتصال';

  @override
  String get deselectAllTasksMenu => 'لغو انتخاب همه';

  @override
  String get bulkExportAlreadyExported => 'همهٔ کارهای انتخاب‌شده قبلاً صادر شده‌اند';

  @override
  String get bulkDeleteFailed => 'حذف کارها ممکن نشد. لطفاً دوباره تلاش کنید.';

  @override
  String get deleteRecap => 'حذف خلاصه';

  @override
  String get deleteRecapConfirmTitle => 'این خلاصه حذف شود؟';

  @override
  String get deleteRecapConfirmBody =>
      'این خلاصه برای همیشه حذف خواهد شد. مکالمات اصلی آن روز تحت تأثیر قرار نمی‌گیرند.';

  @override
  String get deleteRecapAction => 'حذف';

  @override
  String get recapDeletedSnackbar => 'خلاصه حذف شد';

  @override
  String get recapDeleteFailed => 'حذف خلاصه ممکن نشد. بعداً دوباره تلاش کنید.';

  @override
  String get syncStatusBackedUp => 'پشتیبان‌گیری شد';

  @override
  String get syncStatusBackingUp => 'در حال هماهنگ‌سازی…';

  @override
  String get syncStatusWaiting => 'در انتظار همگام‌سازی';

  @override
  String get syncStatusAutoUploadOff => 'بارگذاری خودکار خاموش است';

  @override
  String get autoUploadOffCustomStt =>
      'بارگذاری خودکار خاموش است چون از سرویس رونویسی خودتان استفاده می‌کنید. «همگام‌سازی» این ضبط‌ها را به Omi می‌فرستد.';

  @override
  String get autoUploadOffAutoSync =>
      'بارگذاری خودکار خاموش است چون «همگام‌سازی خودکار» خاموش است. «همگام‌سازی» این ضبط‌ها را به Omi می‌فرستد.';

  @override
  String get syncStatusRetrying => 'پردازش ناموفق — تلاش مجدد';

  @override
  String get syncStatusFailed => 'بارگذاری ناموفق بود';

  @override
  String get syncStatusFileUnavailable => 'فایل در دسترس نیست';

  @override
  String get noRecordingsYet => 'هنوز ضبطی وجود ندارد';

  @override
  String get syncInProgress => 'همگام‌سازی در حال انجام است';

  @override
  String get syncStatusUploaded => 'بارگذاری شد · در حال پردازش در Omi';

  @override
  String get deleteWhileProcessingTitle => 'هنوز در حال پردازش';

  @override
  String get deleteWhileProcessingMessage =>
      'این ضبط قبلاً آپلود شده و Omi در حال پردازش آن است. حذف در اینجا نسخهٔ روی گوشی را پاک می‌کند. اگر پردازش ناموفق باشد، Omi نمی‌تواند از این گوشی دوباره تلاش کند.';

  @override
  String get syncCardAllBackedUp => 'همهٔ ضبط‌ها همگام شدند';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط آمادهٔ همگام‌سازی',
      one: '1 ضبط آمادهٔ همگام‌سازی',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'در حال پردازش در Omi…';

  @override
  String get syncCardWaitingInternet => 'در انتظار اتصال به اینترنت';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط نیازمند توجه است',
      one: '۱ ضبط نیازمند توجه است',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'ضبط‌ها از دستگاه شما به این تلفن منتقل و به‌صورت محلی ذخیره می‌شوند، سپس به سرور Omi بارگذاری می‌شوند تا رونویسی و به گفت‌وگو تبدیل شوند.';

  @override
  String get syncStepUpload => 'همگام‌سازی';

  @override
  String get syncStepUploadDesc => 'ضبط شما به سرور Omi فرستاده می‌شود';

  @override
  String get syncStepProcess => 'رونویسی';

  @override
  String get syncStepProcessDesc => 'Omi صدا را به یک گفتگو تبدیل می‌کند';

  @override
  String get syncStepBackedUp => 'گفتگو آماده است';

  @override
  String get syncStepBackedUpDesc => 'آن را در گفتگوها بیابید';

  @override
  String get syncFailureFootnote =>
      'اگر پردازش ناموفق باشد، ضبط در همگام‌سازی بعدی به‌صورت خودکار دوباره امتحان می‌شود.';

  @override
  String get syncStatusConversationCreated => 'مکالمه ایجاد شد';

  @override
  String get syncCardUploadingTitle => 'در حال بارگذاری در Omi';

  @override
  String get syncCardDownloadingTitle => 'در حال دانلود از دستگاه شما';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'روی دستگاه شما';

  @override
  String get syncStatusDownloadingFromDevice => 'در حال دانلود از دستگاه شما';

  @override
  String get noSyncedRecordingsYet => 'هنوز ضبط همگام‌سازی‌شده‌ای وجود ندارد';

  @override
  String get morePaymentMethodsComingSoon => 'روش‌های پرداخت بیشتر به‌زودی';

  @override
  String get syncProcessingBackgroundHint => 'این کار در پس‌زمینه ادامه می‌یابد — می‌توانید این صفحه را ترک کنید.';

  @override
  String get syncCardRateLimited =>
      'محدودیت استفاده منصفانه به پایان رسید — همگام‌سازی به‌طور خودکار از سر گرفته می‌شود';

  @override
  String get syncCardThrottlePaused => 'همگام‌سازی برای مدت کوتاهی متوقف شده — به‌طور خودکار از سر گرفته می‌شود';

  @override
  String get syncCardBackendBusy => 'بارگذاری فعلاً متوقف است';

  @override
  String get syncCardPausedOnPhone => 'صدای شما در این گوشی ذخیره شده است.';

  @override
  String get unableToDetermineFirmwareVersion => 'تعیین نسخه فعلی سفت‌افزار امکان‌پذیر نیست';

  @override
  String get applyCodeToCurrentPlan => 'اعمال روی طرح فعلی';

  @override
  String get monthlyProCodeOnly => 'این کد برای اشتراک ماهانهٔ Omi Pro است.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'کد روی طرح فعلی شما اعمال شد.',
        'refused': 'این کد قابل اعمال نیست. کد و طرح مورد نیاز را بررسی کنید.',
        'conflict': 'کد قبلاً استفاده شده یا طرح شما از قبل تخفیف دارد.',
        'rateLimited': 'تلاش‌های بیش از حد. صبر کنید و بعداً دوباره امتحان کنید.',
        'other': 'کد اعمال نشد. دوباره امتحان کنید.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'کد تخفیف';

  @override
  String get enterPromoCode => 'کد تخفیف را وارد کنید';

  @override
  String get invalidPromotionCode => 'کد تخفیف نامعتبر.';

  @override
  String get backgroundModeTitle => 'حالت پس‌زمینه';

  @override
  String get backgroundModeDescription => 'حتی وقتی برنامه کاملاً بسته است، ضبط Omi شما را ادامه دهید.';

  @override
  String get backgroundModeUnavailable =>
      'حالت پس‌زمینه در دسترس نیست چون هیچ دستگاه سازگاری متصل نیست. برای استفاده از این ویژگی، یک دستگاه Omi، OpenGlass یا Friend Pendant وصل کنید.';

  @override
  String get regenerateRecap => 'بازسازی خلاصه';

  @override
  String get recapRegeneratedSnackbar => 'خلاصه دوباره ساخته شد';

  @override
  String get recapRegenerateFailed => 'بازسازی خلاصه ممکن نشد. بعداً دوباره تلاش کنید.';

  @override
  String get recapRegenerateCooldown => 'لطفاً چند ثانیه قبل از بازسازی مجدد صبر کنید.';

  @override
  String get recapRegenerateNoConversations => 'هیچ مکالمه‌ای برای خلاصه‌سازی این روز وجود ندارد.';

  @override
  String get syncCustomSttWarningTitle => 'همگام‌سازی از رونویسی Omi استفاده می‌کند';

  @override
  String get syncCustomSttWarningMessage =>
      'شما از سرویس رونویسی خودتان استفاده می‌کنید. همگام‌سازی این ضبط‌ها آن‌ها را روی سرورهای Omi رونویسی می‌کند و در سقف رونویسی پلن شما محاسبه می‌شوند.';

  @override
  String get transcribeLaterTitle => 'رونویسی در زمان دلخواه';

  @override
  String get transcribeLaterDescription =>
      'اکنون ضبط کنید و هر زمان خواستید رونویسی کنید. تا آن موقع صدا روی تلفن شما می‌ماند.';

  @override
  String get transcribeLaterNote =>
      'با میکروفون گوشی و دستگاه‌های Omi و Limitless کار می‌کند. صدا تا زمانی که خودتان بارگذاری را انتخاب نکنید، روی گوشی شما باقی می‌ماند.';

  @override
  String get transcribeLaterStorageFull =>
      'فضای ذخیره‌سازی گوشی شما کم است، بنابراین ضبط متوقف شده است. کمی فضا خالی کنید یا ضبط‌هایتان را بارگذاری کنید تا به‌طور خودکار از سر گرفته شود.';

  @override
  String get recordingMode => 'حالت ضبط';

  @override
  String get captureModeLater => 'بعداً';

  @override
  String get captureModeLiveDescription => 'رونویسی همزمان هنگام صحبت کردن.';

  @override
  String get captureModeLaterDescription => 'صدا را اکنون ذخیره کنید و هر وقت خواستید رونویسی کنید.';

  @override
  String get unmute => 'باصدا کردن';

  @override
  String get newRecording => 'ضبط جدید';

  @override
  String get transcribeLaterPaused => 'متوقف شد — صدا ضبط نمی‌شود';

  @override
  String get memoryThisDevice => 'این دستگاه';

  @override
  String get memoryThisIphone => 'این iPhone';

  @override
  String get memoryThisPhone => 'این تلفن';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'نحوه استفاده از Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'از Omi سؤالی بپرسید';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'یک‌بار دکمه را فشار دهید، سؤالتان را بگویید و پس از پایان دوباره فشار دهید';

  @override
  String get deviceOnboardingProcessingQuestion => 'در حال فکر کردن…';

  @override
  String get deviceOnboardingListening => 'در حال شنیدن…';

  @override
  String get deviceOnboardingTurnOffTitle => 'خاموش کردن';

  @override
  String get deviceOnboardingTurnOnTitle => 'روشن کردن';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'دکمه را ۳ ثانیه نگه دارید';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'برای روشن کردن دوباره، دکمه را فشار دهید';

  @override
  String get deviceOnboardingHoldButtonHint => 'دکمه را محکم نگه دارید تا چراغ خاموش شود';

  @override
  String get deviceOnboardingStatusConnected => 'متصل';

  @override
  String get deviceOnboardingStatusConnectedDone => 'متصل شد!';

  @override
  String get deviceOnboardingStatusDisconnected => 'قطع شد';

  @override
  String get deviceOnboardingStatusTurningOff => 'در حال خاموش شدن…';

  @override
  String get deviceRecordingAfterSetup => 'پس از راه‌اندازی، برای شروع ضبط دو بار دکمهٔ Omi را فشار دهید.';

  @override
  String get deviceRecordingAutomatic => 'همیشه روشن';

  @override
  String get deviceRecordingAutomaticHint => 'Omi خودکار ضبط می‌کند.';

  @override
  String get deviceRecordingChoiceFailed =>
      'نتوانستیم تأیید کنیم که آیا Omi در حال ضبط است یا خیر. اتصال خود را بررسی کنید و دوباره تلاش کنید.';

  @override
  String get deviceRecordingChoiceTitle => 'Omi چه زمانی ضبط کند؟';

  @override
  String get deviceRecordingOnDemand => 'در صورت نیاز';

  @override
  String get deviceRecordingOnDemandHint => 'وقتی تلفن متصل است، برای شروع یا مکث ضبط، دکمهٔ Omi را دو بار فشار دهید.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'سفارشی‌سازی دو ضربه';

  @override
  String get deviceOnboardingEndConversation => 'پایان گفتگو';

  @override
  String get deviceOnboardingEndConversationDesc => 'این گفتگو را ذخیره می‌کند و گفتگوی جدیدی را آغاز می‌کند';

  @override
  String get deviceOnboardingMuteUnmute => 'بی‌صدا / باصدا';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'روشن یا خاموش کردن میکروفون';

  @override
  String get deviceOnboardingStarConversation => 'ستاره‌دار کردن گفتگوی جاری';

  @override
  String get deviceOnboardingStarConversationDesc => 'علامت‌گذاری گفتگو به‌عنوان مهم';

  @override
  String get deviceOnboardingSingleTapHint => 'آن یک ضربه بود — دو بار سریع ضربه بزنید!';

  @override
  String get deviceOnboardingTryDoubleTap => 'همین حالا امتحان کنید! روی Omi خود دو ضربه بزنید';

  @override
  String get deviceOnboardingContinue => 'ادامه';

  @override
  String get deviceOnboardingFinish => 'پایان';

  @override
  String get deviceOnboardingIntroTitle => 'با Omi خود آشنا شوید';

  @override
  String get deviceOnboardingIntroSubtitle => 'آشنایی سریع و عملی.';

  @override
  String get deviceOnboardingIntroDuration => 'حدود ۲ دقیقه';

  @override
  String quoteJumpToTime(String duration) {
    return 'رفتن به $duration';
  }

  @override
  String get quoteShowSources => 'نمایش منابع';

  @override
  String get jumpToLatestMessage => 'پرش به آخرین پیام';

  @override
  String get latest => 'آخرین';

  @override
  String get flashFirmware => 'فلش کردن میان‌افزار';

  @override
  String get pendantRecordingTitle => 'در حال ضبط روی آویز';

  @override
  String get pendantRecordingNote =>
      'آویز شما به‌صورت مستقل ضبط می‌کند. تا وقتی برنامه باز است، ضبط‌ها با گوشی شما همگام‌سازی می‌شوند.';

  @override
  String get pendantSyncingRecordings => 'در حال همگام‌سازی ضبط‌ها از آویز شما…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes دقیقه ذخیره شده';
  }

  @override
  String get pendantStorageAlmostFull => 'حافظه آویز تقریباً پر است — برای همگام‌سازی، برنامه را باز نگه دارید.';

  @override
  String get connectRayBanMeta => 'اتصال Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'از عینک Ray-Ban Meta خود به‌عنوان دستگاه ضبط Omi برای گفتگوها و زمینه‌ی بصری استفاده کنید. Omi برنامه‌ی Meta AI را باز می‌کند تا عینک شما را متصل کند.';

  @override
  String get raybanMetaOpenMetaAI => 'اتصال از طریق Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'اتصال را در برنامه‌ی Meta AI کامل کنید، سپس به اینجا بازگردید.';

  @override
  String get raybanMetaCheckAgain => 'بررسی دوباره';

  @override
  String get raybanMetaAllowCamera => 'اجازه‌ی دوربین روی عینک';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi از دوربین عینک شما برای افزودن عکس به گفتگوهای شما استفاده می‌کند. می‌توانید از این مرحله صرف‌نظر کنید و فقط از صدا استفاده کنید.';

  @override
  String get raybanMetaSkipForNow => 'فعلاً رد شود';

  @override
  String get raybanMetaAudioOnlyTitle => 'حالت فقط صوتی Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'این نسخه از Omi می‌تواند از میکروفون عینک شما از طریق Bluetooth استفاده کند. ضبط عکس به نسخه‌ی توسعه‌دهنده‌ی Meta از Omi نیاز دارد.';

  @override
  String get raybanMetaMusicPauseNote => 'موسیقی روی تلفن شما هنگام استفاده از میکروفون عینک متوقف می‌شود.';

  @override
  String get raybanMetaContinue => 'ادامه';

  @override
  String get raybanMetaCapturePhoto => 'گرفتن عکس';

  @override
  String get raybanMetaPhotoRequested => 'عکس درخواست شد — در گفتگوی شما نمایش داده خواهد شد.';

  @override
  String get raybanMetaMicrophoneReady => 'میکروفون آماده است';

  @override
  String get raybanMetaImageCaptureReady => 'ضبط تصویر آماده است';

  @override
  String get raybanMetaImageCaptureUnavailable => 'در حالت فقط صوتی در دسترس نیست';

  @override
  String get raybanMetaCamera => 'دوربین';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'خطا در اتصال به Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'فضای ذخیره‌سازی دستگاه';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent٪ پر';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used از $total استفاده‌شده';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free آزاد';
  }

  @override
  String get deviceStorageNearlyFull => 'دستگاه تقریباً پر است — برای آزادسازی فضا همگام‌سازی کنید.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'اتصالی نیست — به‌صورت محلی ضبط می‌شود. وقتی دوباره آنلاین شوید رونویسی می‌شود.';

  @override
  String get dataEncryptedBanner =>
      'داده‌های شما به‌طور پیش‌فرض با رمزگذاری قوی محافظت می‌شوند و شما کنترل می‌کنید که چگونه ذخیره و استفاده شوند.';

  @override
  String get sttModelAccuracy => 'دقت';

  @override
  String get whisperModelSizeBase => 'پایه';

  @override
  String get cloudTranscription => 'رونویسی ابری';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'حذف مدل';

  @override
  String get deleteOnDeviceModelConfirm => 'این مدل حذف شود؟';

  @override
  String get onDeviceModelDownloaded => 'دانلود شده';

  @override
  String get sttModelFaster => 'سریع‌تر';

  @override
  String get sttFilterAuto => 'خودکار';

  @override
  String get sttModelHigher => 'بالاتر';

  @override
  String get whisperModelSizeLarge => 'بزرگ';

  @override
  String get sttModelLower => 'پایین‌تر';

  @override
  String get whisperModelSizeMedium => 'متوسط';

  @override
  String get onDeviceModelDeleted => 'مدل حذف شد';

  @override
  String get onDeviceModelDownloadFailed => 'دانلود مدل ناموفق بود';

  @override
  String get onDeviceModelDownloadFailedDesc => 'دانلود مدل Whisper ناموفق بود. لطفاً دوباره تلاش کنید.';

  @override
  String get onDeviceModelDownloadSuccess => 'مدل دانلود شد';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'مدل Whisper با موفقیت دانلود شد';

  @override
  String get onDeviceModelSize => 'اندازه مدل';

  @override
  String get sttNone => 'هیچ‌کدام';

  @override
  String get onDeviceTranscription => 'رونویسی روی دستگاه';

  @override
  String get onDeviceTranscriptionDesc => 'رونویسی به صورت محلی روی دستگاه شما پردازش می‌شود';

  @override
  String get sttModelSlower => 'کندتر';

  @override
  String get whisperModelSizeSmall => 'کوچک';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'ارائه‌دهنده تبدیل گفتار به متن';

  @override
  String get speechToTextProviderDesc => 'سرویس مورد استفاده برای رونویسی را انتخاب کنید';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'سرعت';

  @override
  String get whisperModelSizeTiny => 'خیلی کوچک';

  @override
  String get transcriptionLanguage => 'زبان رونویسی';

  @override
  String get transcriptionLanguageDesc => 'زبان رونویسی گفتار را انتخاب کنید';

  @override
  String get whisperModel => 'مدل Whisper';

  @override
  String get whisperModelDesc => 'مدل مورد استفاده برای رونویسی روی دستگاه را انتخاب کنید';

  @override
  String get downgradeToFreemiumTitle => 'تنزل به طرح رایگان؟';

  @override
  String get downgradeLimitationsHeading => 'با این محدودیت‌ها مواجه خواهید شد:';

  @override
  String get downgradeLimitBattery => '۷ برابر مصرف باتری';

  @override
  String get downgradeLimitQuality => '۳۰٪ کیفیت رونویسی کمتر';

  @override
  String get downgradeLimitDelay => '۵ تا ۷ ثانیه تأخیر';

  @override
  String get downgradeLimitSpeakers => 'عدم امکان شناسایی گویندگان';

  @override
  String get downgradeAnyway => 'با این حال تنزل بده';

  @override
  String get googleCalendarNotConnected => 'Google Calendar متصل نیست';

  @override
  String get googleCalendarConnectPrompt =>
      'برای پیوند دادن گفتگوها به رویدادهای تقویم، Google Calendar خود را متصل کنید.';

  @override
  String linkedToEvent(String title) {
    return 'به «$title» پیوند داده شد';
  }

  @override
  String get failedToLinkCalendarEvent => 'پیوند دادن رویداد تقویم ناموفق بود';

  @override
  String get thanksForYourFeedback => 'از بازخورد شما متشکریم!';

  @override
  String get copyMessage => 'کپی پیام';

  @override
  String get searchSettings => 'جستجوی تنظیمات';

  @override
  String get errorLoadingAudio => 'خطا در بارگذاری صدا';

  @override
  String get rayBanMetaMicPickerTitle => 'میکروفون Ray-Ban Meta را انتخاب کنید';

  @override
  String get rayBanMetaMicPickerDescription =>
      'میکروفون Bluetooth عینک خود را انتخاب کنید. هنگام استفاده Omi از آن، موسیقی متوقف می‌شود.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'هیچ میکروفون Bluetooth پیدا نشد. عینک را در تنظیمات iPhone متصل کنید و دوباره امتحان کنید.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'میکروفون‌های Bluetooth بارگیری نشدند. روشن بودن Bluetooth را بررسی کنید و دوباره امتحان کنید.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'اتصال به این میکروفون ممکن نشد. مطمئن شوید در تنظیمات iPhone متصل است.';

  @override
  String get syncStatusTooOld => 'برای همگام‌سازی خیلی قدیمی است — Omi نمی‌تواند آن را بپذیرد';

  @override
  String get planSheetChooseYourPlan => 'طرحی را انتخاب کنید که مناسب شماست.';

  @override
  String get availableOnMacMobileWeb => 'در دسترس روی Mac، موبایل و وب';

  @override
  String get popularBadge => 'محبوب';

  @override
  String get worksOnDesktop => 'روی دسکتاپ کار می‌کند';

  @override
  String get noDesktopAccess => 'روی دسکتاپ کار نمی‌کند';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months ماه / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ماه رایگان',
      one: '۱ ماه رایگان',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro => 'Omi رایگان است، اما نسخه رایگان محدودیت‌هایی دارد که بر تجربه شما اثر می‌گذارد:';

  @override
  String get downgradeLimitDelayNotRealTime => '۵ تا ۷ ثانیه تأخیر (بلادرنگ نیست)';

  @override
  String get downgradeToFreemiumAction => 'بازگشت به نسخه رایگان';

  @override
  String get getFreeUnlimitedAccess => 'Omi Pro را رایگان بگیرید';

  @override
  String get shareDataForTraining => 'اشتراک‌گذاری داده برای آموزش';

  @override
  String get yourRequestUnderReview => 'درخواست شما در حال بررسی است';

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
    return 'درباره: $title';
  }

  @override
  String get askAboutThisConversation => 'درباره این بپرسید';

  @override
  String get sendRawAudioToOmi => 'ارسال صدای خام به Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'با خاموش کردن این گزینه، دیگر نسخه‌ای از صدای زنده همراه با متن پیاده‌شدهٔ ارائه‌دهندهٔ شما ارسال نمی‌شود. پرسش‌های صوتی و قابلیت‌های دیگر همچنان می‌توانند صدا را به Omi بفرستند.';

  @override
  String get findDevice => 'پیدا کردن';

  @override
  String get diagnosticsShareFailed => 'اشتراک‌گذاری اطلاعات تشخیصی ممکن نشد. لطفاً دوباره تلاش کنید.';

  @override
  String get appDisabledTitle => 'این برنامه غیرفعال است و نمی‌توان آن را نصب کرد.';

  @override
  String get appDisabledWebhookFailures => 'نقطه پایانی آن ۷۲ ساعت پیاپی ناموفق بود، بنابراین ارسال‌ها متوقف شد.';

  @override
  String get appDisabledGeneric => 'توسط Omi غیرفعال شد.';

  @override
  String get appDisabledOwnerHint =>
      'ابتدا نقطه پایانی را درست کنید — فعال‌سازی مجدد هر نشانی اینترنتی پیکربندی‌شده را دوباره بررسی می‌کند.';

  @override
  String get appReEnable => 'فعال‌سازی مجدد';

  @override
  String get appReEnableFailedTitle => 'فعال‌سازی مجدد ممکن نشد';

  @override
  String get appReEnableFailedBody => 'این برنامه دوباره فعال نشد. لطفاً دوباره تلاش کنید.';

  @override
  String appDisabledOn(String date) {
    return 'در $date غیرفعال شد.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'آخرین خطا: $error';
  }

  @override
  String get prerecordedTranscript => 'از پیش ضبط‌شده';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant هنوز در حال ضبط است، بنابراین صدای ذخیره‌شده قابل انتقال نیست. دکمه Pendant را فشار دهید تا ضبط متوقف شود، سپس دوباره همگام‌سازی کنید.';

  @override
  String get pendantFullSyncBlocked =>
      'حافظه Pendant پر است و همچنان در حالت ضبط قرار دارد، بنابراین صدای ذخیره‌شده قابل انتقال نیست. دکمه Pendant را فشار دهید تا ضبط متوقف شود، سپس دوباره همگام‌سازی کنید.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'نمایهٔ صوتی $name';
  }

  @override
  String get play => 'پخش';

  @override
  String get redo => 'ضبط دوباره';

  @override
  String get answerWithYourVoice => 'با صدای خود پاسخ دهید:';

  @override
  String get speechProfileTopicLocation => 'کجا زندگی می‌کنید؟';

  @override
  String get speechProfileTopicWork => 'شغل شما چیست؟';

  @override
  String get speechProfileTopicGoal => 'هدف بلندمدت شما چیست؟';

  @override
  String get transcriptionNoAudio => 'رونویسی صدا دریافت نمی‌کند';

  @override
  String get tapPlusToStartRecording => 'برای شروع ضبط روی دکمه ضبط بزنید';

  @override
  String get chatBlockTask => 'وظیفه';

  @override
  String get chatBlockGoal => 'هدف';

  @override
  String get chatBlockConversation => 'گفتگو';

  @override
  String get chatBlockMemory => 'خاطره';

  @override
  String get chatBlockPerson => 'شخص';

  @override
  String get chatBlockUndone => 'لغو شد';

  @override
  String get chatBlockUndoFailed => 'لغو این تغییر ممکن نشد';

  @override
  String get chatBlockQuestion => 'پرسش';

  @override
  String get chatBlockOpenInGoals => 'باز کردن در اهداف';

  @override
  String get chatBlockOpenConversation => 'باز کردن گفتگو';

  @override
  String get chatBlockOpenInMemories => 'باز کردن در خاطرات';

  @override
  String get chatBlockUnavailable => 'دیگر در دسترس نیست';

  @override
  String get chatBlockRecommendedNextSteps => 'گام‌های بعدی پیشنهادی';

  @override
  String get couldNotLoadMemories => 'بارگذاری خاطرات ممکن نشد';

  @override
  String get couldNotLoadKnowledgeGraph => 'بارگذاری گراف دانش ممکن نشد';

  @override
  String get speechToTextUnavailableDesc =>
      'تبدیل گفتار به نوشتار در حال حاضر در دسترس نیست. اتصال اینترنت و تنظیمات تشخیص گفتار دستگاه خود را بررسی کنید و دوباره تلاش کنید.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'برای اینکه Omi بداند کدام صدا متعلق به شماست — حدود ۵ ثانیه درباره هر چیزی صحبت کنید.';

  @override
  String get home => 'خانه';

  @override
  String get failedToUpdateBaselineStatus => 'این یادداشت به‌روز نشد. دوباره امتحان کنید.';

  @override
  String get unstarConversation => 'برداشتن ستاره از گفتگو';

  @override
  String get moreOptions => 'گزینه‌های بیشتر';

  @override
  String get filterByDate => 'فیلتر بر اساس تاریخ';

  @override
  String get memoryGraph => 'نمودار خاطرات';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'صدا آمادهٔ شناسایی است',
        'saved_sample_awaiting_embedding': 'نمونه ذخیره شد؛ پردازش صدا هنوز لازم است',
        'not_learned': 'صدا یاد گرفته نشده است',
        'other': 'وضعیت صدا نامشخص است',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'گفتار بعدی این گوینده را هم برچسب بزن';

  @override
  String get updateSummaryWithNewNames => 'به‌روزرسانی خلاصه با نام‌های جدید';

  @override
  String get syncStatusUnsupportedAudio => 'صدا خوانده نشد — قابل همگام‌سازی نیست';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'چه کاری می‌توانی برایم انجام دهی؟',
        'goal': 'کمکم کن هدفی تعیین کنم',
        'activity': 'فعالیت‌های اخیرم را خلاصه کن',
        'improve': 'چطور می‌توانم بهتر شوم؟',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'هفتهٔ آینده';

  @override
  String get clearSearch => 'پاک کردن جستجو';

  @override
  String get filterBySpeaker => 'فیلتر بر اساس گوینده';

  @override
  String get notNow => 'اکنون نه';

  @override
  String get discard => 'دور انداختن';

  @override
  String get keepEditing => 'ادامه ویرایش';

  @override
  String get discardChangesTitle => 'تغییرات دور انداخته شود؟';

  @override
  String get discardChangesMessage => 'تغییرات ذخیره‌نشده شما از بین خواهد رفت.';

  @override
  String get pause => 'توقف';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگو حذف شود؟',
      one: '۱ گفتگو حذف شود؟',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'وظایف، فایل‌های صوتی و یادداشت‌های مرتبط هم حذف می‌شوند. یادداشت‌هایی که نوشته یا ویرایش کرده‌اید باقی می‌مانند.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگو حذف شد',
      one: '۱ گفتگو حذف شد',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگو منتقل شد',
      one: '۱ گفتگو منتقل شد',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'انتقال گفتگوها ممکن نشد';

  @override
  String discardedConversationTitle(String duration) {
    return 'کنارگذاشته · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'گفتگوهایی که ضبط می‌کنید اینجا نمایش داده می‌شوند. برای ضبط اولین گفتگو در خانه روی دکمه ضبط بزنید.';

  @override
  String get conversationMap => 'نقشه گفتگوها';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگو',
      one: '۱ گفتگو',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count وظیفه',
      one: '۱ وظیفه',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => '۱۰ ثانیه عقب';

  @override
  String get skipForward10Seconds => '۱۰ ثانیه جلو';

  @override
  String get failedToShareRecap => 'اشتراک‌گذاری خلاصه ممکن نشد';

  @override
  String get captureOfflineBuffering => 'آفلاین، در حال ذخیره موقت';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'آفلاین، در حال ذخیره موقت · $minutes دقیقه';
  }

  @override
  String get memoryDetailsTitle => 'خاطره';

  @override
  String get editMemoryTitle => 'ویرایش خاطره';

  @override
  String get newMemoryTitle => 'خاطره جدید';

  @override
  String get memoryReadOnlyHint => 'این خاطره به‌عنوان سابقه نگه داشته می‌شود و قابل ویرایش نیست.';

  @override
  String get openConversation => 'باز کردن گفتگو';

  @override
  String get memoryGraphTitle => 'نمودار خاطرات';

  @override
  String get memoryReviewTitle => 'چیزهایی که امروز یاد گرفتم';

  @override
  String get memoryReviewRight => 'درست';

  @override
  String get memoryReviewWrong => 'نادرست';

  @override
  String get memoryReviewFix => 'اصلاح';

  @override
  String get memoryReviewConfirmed => 'تأیید شد.';

  @override
  String get memoryReviewDropped => 'از یادداشت‌های شما حذف شد.';

  @override
  String get memoryReviewUpdated => 'به‌روز شد.';

  @override
  String get memoryReviewSaveFailed => 'ذخیره نشد، دوباره تلاش کنید';

  @override
  String get indentTask => 'تورفتگی';

  @override
  String get outdentTask => 'حذف تورفتگی';

  @override
  String get goalDeleted => 'هدف حذف شد';

  @override
  String get sharedTasksAcceptFailed => 'پذیرش این کارها ممکن نشد. شاید قبلاً این اشتراک را پذیرفته باشید.';

  @override
  String get pausePlayback => 'مکث';

  @override
  String get deleteSample => 'حذف نمونه';

  @override
  String get deletePersonTitle => 'شخص حذف شود؟';

  @override
  String get deletePersonLabel => 'حذف شخص';

  @override
  String get noPeopleYet => 'هنوز شخصی نیست';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count کار حذف شود؟',
      one: '۱ کار حذف شود؟',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count کار',
      one: '۱ کار',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count کار ناتمام دارید',
      one: '۱ کار ناتمام دارید',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count کار به فهرست شما اضافه شد',
      one: '۱ کار به فهرست شما اضافه شد',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'افزودن $count کار',
      one: 'افزودن ۱ کار',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count کار را هم‌رسانی کرد',
      one: '۱ کار را هم‌رسانی کرد',
    );
    return '$name $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'به $platform صادر شد';
  }

  @override
  String taskDueDate(String date) {
    return 'سررسید $date';
  }

  @override
  String get linkEvent => 'پیوند رویداد';

  @override
  String get noCalendarEventsNearby => 'هیچ رویداد تقویمی در حدود این زمان پیدا نشد.';

  @override
  String get suggestedEvent => 'پیشنهادی';

  @override
  String get openInGoogleCalendar => 'باز کردن در تقویم Google';

  @override
  String get shareWithAttendees => 'اشتراک‌گذاری با شرکت‌کنندگان';

  @override
  String get unlinkCalendarEvent => 'لغو پیوند رویداد تقویم';

  @override
  String meetingNotesSubject(String title) {
    return 'یادداشت‌ها: $title';
  }

  @override
  String get previousResult => 'نتیجهٔ قبلی';

  @override
  String get nextResult => 'نتیجهٔ بعدی';

  @override
  String get playFromHere => 'پخش از اینجا';

  @override
  String get shareConversationQuestion => 'گفتگو به اشتراک گذاشته شود؟';

  @override
  String get conversationTasksEmptyMessage => 'وظایف این گفتگو اینجا نمایش داده می‌شوند.';

  @override
  String get noPendingTasks => 'وظیفهٔ در انتظاری نیست';

  @override
  String nCompleted(int count) {
    return '$count انجام‌شده';
  }

  @override
  String get identifySpeaker => 'شناسایی گوینده';

  @override
  String get couldNotLoadCheckout => 'صفحه پرداخت بارگیری نشد. اتصال خود را بررسی کنید و دوباره امتحان کنید.';

  @override
  String get phoneFreeCallLimitReached => 'به سقف ماهانه تماس‌های رایگان رسیده‌اید. ماه بعد بازنشانی می‌شود.';

  @override
  String get couldNotLoadImportHistory => 'بارگیری تاریخچه واردکردن ممکن نشد';

  @override
  String get phoneCallButton => 'تماس';

  @override
  String get searchContacts => 'جستجوی مخاطبین';

  @override
  String get phoneContactsAccessTitle => 'اجازه دسترسی به مخاطبین';

  @override
  String get phoneSelectCountryTitle => 'انتخاب کشور';

  @override
  String get phoneNoVerifiedNumbersTitle => 'هیچ شماره تأییدشده‌ای وجود ندارد';

  @override
  String get phoneNoVerifiedNumbersMessage => 'برای تماس از طریق Omi، شماره خود را تأیید کنید.';

  @override
  String get phoneDeleteNumberFailed => 'حذف این شماره ممکن نشد';

  @override
  String get forgetDeviceConfirmTitle => 'دستگاه فراموش شود؟';

  @override
  String get forgetDeviceConfirmMessage => 'Omi دیگر به این دستگاه وصل نمی‌شود.';

  @override
  String get deviceForgottenMessage => 'دستگاه فراموش شد';

  @override
  String get unpairDeviceConfirmTitle => 'جفت‌سازی دستگاه لغو شود؟';

  @override
  String get rollBack => 'بازگرداندن';

  @override
  String dataRateKbps(String rate) {
    return '$rate کیلوبیت/ثانیه';
  }

  @override
  String get diagnosticsExportTitle => 'تشخیص دستگاه Omi';

  @override
  String get diagnosticsFailBadge => 'ناموفق';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'اتصال مجدد در $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '$countر';
  }

  @override
  String durationAgo(String duration) {
    return '$duration پیش';
  }

  @override
  String get sttLanguageFollowsPrimary => 'از زبان اصلی شما پیروی می‌کند';

  @override
  String get creatorPayouts => 'پرداخت‌های سازندگان';

  @override
  String get sttLanguageOverride => 'تغییر';

  @override
  String get sttUsePrimaryLanguage => 'استفاده از زبان اصلی';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'این ارائه‌دهنده از $language پشتیبانی نمی‌کند، بنابراین از $fallback استفاده می‌کند.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'RAM شناسایی‌شده: $ram گیگابایت. حداقل توصیه‌شده: ۴ گیگابایت.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'مدل شناسایی‌شده: $model (قدیمی‌تر از iPhone XS). تشخیص روی دستگاه ممکن است کندتر باشد.';
  }

  @override
  String get copyLogs => 'کپی گزارش‌ها';

  @override
  String get openProviderDocs => 'باز کردن مستندات';

  @override
  String get getApiKey => 'دریافت کلید API';

  @override
  String get showApiKey => 'نمایش کلید API';

  @override
  String get hideApiKey => 'پنهان کردن کلید API';

  @override
  String removeVocabularyWord(String word) {
    return 'حذف $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count واژه',
      one: '۱ واژه',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return '$remaining از $limit تماس رایگان این ماه باقی مانده است';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return '$remaining از $limit تماس رایگان این ماه باقی مانده است · هر کدام تا $minutes دقیقه';
  }

  @override
  String get appCreators => 'سازندگان برنامه';

  @override
  String get homeScreen => 'صفحه اصلی';

  @override
  String get phoneCalls => 'تماس‌های تلفنی';

  @override
  String get vadGate => 'دروازه VAD';

  @override
  String get vadGateDescription => 'قبل از رونویسی بخش‌های بی‌صدا را حذف می‌کند تا هزینه کم شود.';

  @override
  String get flashCustomFirmware => 'نصب فریم‌ور سفارشی';

  @override
  String get flashCustomFirmwareDescription => 'نسخه‌های سفارشی فریم‌ور را نصب کنید';

  @override
  String get selectFirmwareZip => 'فایل ZIP فریم‌ور را انتخاب کنید';

  @override
  String get customFirmwareWarning =>
      'نصب فریم‌ور سفارشی ممکن است دستگاه شما را از کار بیندازد. مطمئن شوید این یک نسخه معتبر فریم‌ور Omi است و در حین به‌روزرسانی اتصال را قطع نکنید.';

  @override
  String get firmwareFlashed => 'فریم‌ور نصب شد';

  @override
  String get deviceWillRestart => 'دستگاه شما دوباره راه‌اندازی می‌شود.';

  @override
  String get exportFailedTryAgain => 'برون‌بری ناموفق بود. دوباره تلاش کنید.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'دستگاه: $deviceName';
  }

  @override
  String get keepSubscription => 'حفظ اشتراک';

  @override
  String get couldNotLoadPage => 'این صفحه بارگیری نشد. اتصال خود را بررسی کنید و دوباره امتحان کنید.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'مرحله $current از $total';
  }

  @override
  String get sharedTasksLinkExpired => 'این وظایف اشتراکی پیدا نشدند یا لینک منقضی شده است.';

  @override
  String get sharedTasksUnknownSender => 'کسی';

  @override
  String get allow => 'اجازه دادن';

  @override
  String get permissionAllowed => 'مجاز';

  @override
  String get permissionBlockedHint => 'در تنظیمات خاموش است. برای استفاده، آن را آنجا مجاز کنید.';

  @override
  String get useDifferentAccount => 'استفاده از حساب دیگر';

  @override
  String onboardingStepOf(int current, int total) {
    return 'مرحله $current از $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Omi را چند روز در حال اجرا نگه دارید. گفتگوها، یادداشت‌ها و کارهای شما کم‌کم پر می‌شوند.';

  @override
  String get cantFindDeviceHint =>
      'دستگاهتان را پیدا نمی‌کنید؟ مطمئن شوید روشن و نزدیک تلفن است، سپس دوباره جستجو کنید.';

  @override
  String get scanAgain => 'جستجوی دوباره';

  @override
  String get howToPair => 'نحوه جفت‌سازی';

  @override
  String get contactSupportAction => 'تماس با پشتیبانی';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName آفلاین است. دکمه آن را فشار دهید تا بیدار شود، سپس دوباره امتحان کنید.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'باتری $level٪';
  }

  @override
  String get updateOmiGlassFirmware => 'به‌روزرسانی میان‌افزار OmiGlass';

  @override
  String get deviceConnecting => 'در حال اتصال…';

  @override
  String get recordOptionsTip => 'نکته: برای ضبط تماس تلفنی، روی فلش دکمه ضبط بزنید.';

  @override
  String get firmwareUpdateFailedTitle => 'به‌روزرسانی ناموفق بود';

  @override
  String get firmwareUpdateFailedMessage =>
      'به‌روزرسانی کامل نشد. دستگاه شما همچنان میان‌افزار فعلی را دارد و استفاده از آن امن است. آن را شارژ و نزدیک تلفن نگه دارید، سپس دوباره امتحان کنید.';

  @override
  String get firmwareDownloadFailedMessage =>
      'به‌روزرسانی دانلود نشد و دستگاه شما تغییری نکرد. اتصال اینترنت را بررسی کنید و دوباره امتحان کنید.';

  @override
  String get firmwareBatteryUnavailable =>
      'سطح باتری هنوز در دسترس نیست. کمی صبر کنید و اگر وضعیت همین‌طور ماند، دوباره متصل شوید.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'باتری $level٪ است. پیش از به‌روزرسانی، دستگاه را دست‌کم تا ۳۰٪ شارژ کنید.';
  }

  @override
  String get startUpdate => 'شروع به‌روزرسانی';

  @override
  String get otaNotSupported => 'این میان‌افزار از طریق Wi-Fi به‌روز نمی‌شود.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'اتصال به $deviceName ممکن نشد. آن را روشن و نزدیک نگه دارید و دوباره امتحان کنید.';
  }

  @override
  String get otaUpdateUnavailable => 'این به‌روزرسانی اکنون در دسترس نیست. بعداً دوباره امتحان کنید.';

  @override
  String get otaStarting => 'در حال شروع به‌روزرسانی…';

  @override
  String get otaStartFailed => 'شروع به‌روزرسانی ممکن نشد. نام و رمز Wi-Fi را بررسی کنید و دوباره امتحان کنید.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName با میان‌افزار جدید در حال راه‌اندازی مجدد است.';
  }

  @override
  String get otaUpdateCancelled => 'به‌روزرسانی لغو شد';

  @override
  String get cancelUpdate => 'لغو به‌روزرسانی';

  @override
  String get otaKeepNearby => 'در طول به‌روزرسانی، دستگاه را روشن و نزدیک نگه دارید و برنامه را نبندید.';

  @override
  String get otaWifiConnecting => 'در حال اتصال به Wi-Fi…';

  @override
  String get otaWifiConnected => 'به Wi-Fi متصل شد';

  @override
  String get otaWifiFailed => 'اتصال به Wi-Fi ممکن نشد. نام شبکه و رمز را بررسی کنید.';

  @override
  String get otaDownloadFailed => 'دانلود میان‌افزار ناموفق بود. اتصال Wi-Fi را بررسی کنید و دوباره امتحان کنید.';

  @override
  String get otaInstallFailed => 'نصب ناموفق بود. دستگاه شما همچنان میان‌افزار فعلی را دارد.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName به‌روز شد و خودکار راه‌اندازی مجدد می‌شود.';
  }

  @override
  String get showPassword => 'نمایش رمز عبور';

  @override
  String get hidePassword => 'پنهان کردن رمز عبور';

  @override
  String get appNotFoundOrRemoved => 'این برنامه دیگر در دسترس نیست';

  @override
  String get startupFailedTitle => 'Omi راه‌اندازی نشد';

  @override
  String get startupFailedMessage =>
      'هنگام راه‌اندازی Omi مشکلی پیش آمد. اتصال خود را بررسی کنید، سپس دوباره تلاش کنید.';

  @override
  String get startupFailedConfigMessage =>
      'این نسخه از Omi مشکل پیکربندی دارد. این مشکل دستگاه شما نیست. با پشتیبانی تماس بگیرید و جزئیات زیر را ضمیمه کنید.';

  @override
  String get discardRecordingTitle => 'ضبط دور انداخته شود؟';

  @override
  String get discardRecordingMessage => 'نمونه صدای شما هنوز ذخیره نشده است. اگر اکنون خارج شوید، دور انداخته می‌شود.';

  @override
  String get keepRecording => 'ادامه ضبط';

  @override
  String get view => 'مشاهده';

  @override
  String appDataAccessTitle(String appName) {
    return 'به $appName دسترسی داده شود؟';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName گفتگوها، خاطرات و ضبط‌های شما را روی سرور توسعه‌دهنده‌اش دریافت می‌کند. Omi مسئول نحوه استفاده از این داده‌ها در آنجا نیست.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName غیرفعال شد';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count امتیاز',
      one: '۱ امتیاز',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'نماگرفت $index از $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'گفتگو با $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'تنظیمات $appName';
  }

  @override
  String get appOptions => 'گزینه‌های برنامه';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'تا پایان دوره صورتحساب فعلی دسترسی شما حفظ می‌شود.';

  @override
  String get chatSendMessage => 'ارسال پیام';

  @override
  String get chatAddAttachment => 'افزودن پیوست';

  @override
  String get removeAttachment => 'حذف پیوست';

  @override
  String get chatRemoveSelectedText => 'حذف متن نقل‌قول‌شده';

  @override
  String get chatOfflineHint => 'آفلاین هستید. برای ارسال پیام دوباره وصل شوید.';

  @override
  String get chatReplyFailed => 'Omi نتوانست پاسخ دهد. اتصال خود را بررسی کنید و دوباره امتحان کنید.';

  @override
  String disableAppNamed(String appName) {
    return 'غیرفعال کردن $appName';
  }

  @override
  String get whatWentWrong => 'چه مشکلی پیش آمد؟';

  @override
  String get selectAReason => 'یک دلیل انتخاب کنید';

  @override
  String get submit => 'ارسال';

  @override
  String get feedbackReasonTooVerbose => 'بیش از حد طولانی';

  @override
  String get feedbackReasonIncorrect => 'نادرست یا ساختگی';

  @override
  String get feedbackReasonNotHelpful => 'بی‌فایده یا نامرتبط';

  @override
  String get feedbackReasonIgnoredInstructions => 'دستورالعمل‌ها را رعایت نکرد';

  @override
  String get additionalFeedbackOptional => 'بازخورد بیشتر (اختیاری)';

  @override
  String get helpful => 'مفید';

  @override
  String daySummaryForDate(String date) {
    return 'خلاصه روز · $date';
  }

  @override
  String get chatStarterYesterday => 'دیروز چه کار کردم؟';

  @override
  String get chatStarterDoDifferently => 'امروز چه کاری را می‌توانم متفاوت انجام دهم؟';

  @override
  String get chatStarterTeachMe => 'می‌توانی چیز جدیدی به من یاد بدهی؟';

  @override
  String get thinking => 'در حال فکر';

  @override
  String get couldNotLoadWhatsNew => 'بارگیری تازه‌ها ممکن نشد';

  @override
  String get githubRepositoryUrl => 'نشانی مخزن GitHub';

  @override
  String get githubRepositoryUrlHint => 'پیوند مخزن کد منبع برنامه شما';

  @override
  String get triggerEvents => 'رویدادهای راه‌انداز';

  @override
  String get noAppsInCategoryYet => 'هنوز برنامه‌ای در این دسته نیست';

  @override
  String get scopes => 'دامنه‌ها';

  @override
  String get aiAppGeneratorBannerTitle => 'با یک ضربه با هوش مصنوعی برنامه بسازید';

  @override
  String get refreshManifest => 'به‌روزرسانی مانیفست';

  @override
  String versionLabel(String version) {
    return 'نسخه $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ کاربر';
  }

  @override
  String get discovery => 'کشف';

  @override
  String get chatBlockShowMore => 'نمایش بیشتر';

  @override
  String get chatBlockShowLess => 'نمایش کمتر';

  @override
  String get triggerEvent => 'رویداد راه‌انداز';

  @override
  String get webhookUrl => 'نشانی وب‌هوک';

  @override
  String get appHomeUrl => 'نشانی صفحهٔ اصلی برنامه';

  @override
  String get authUrl => 'نشانی احراز هویت';

  @override
  String get setupCompletedUrl => 'نشانی تکمیل راه‌اندازی';

  @override
  String get chatToolsManifestUrl => 'نشانی مانیفست ابزارهای گفتگو';

  @override
  String get invalidWebhookUrlError => 'لطفاً یک نشانی وب‌هوک معتبر وارد کنید';

  @override
  String get githubRepositoryUrlRequired => 'نشانی مخزن GitHub الزامی است';

  @override
  String get removeScreenshot => 'حذف نماگرفت';

  @override
  String get addScreenshot => 'افزودن نماگرفت';

  @override
  String get aiGenRegenerateIcon => 'ساخت دوباره نماد';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count اپلیکیشن',
      one: '۱ اپلیکیشن',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'تولید توضیح';

  @override
  String get selectImageFileTitle => 'یک فایل تصویر انتخاب کنید';

  @override
  String get selectThumbnailImageTitle => 'یک تصویر بندانگشتی انتخاب کنید';

  @override
  String get appIdNotFoundError => 'شناسه برنامه یافت نشد';

  @override
  String get manifestRefreshedSuccess => 'مانیفست با موفقیت به‌روزرسانی شد';

  @override
  String get manifestRefreshFailed => 'به‌روزرسانی مانیفست ناموفق بود';

  @override
  String get captureRecordingsSheetTitle => 'ضبط‌های این گفتگو';

  @override
  String get captureRecordingSeparate => 'جدا کردن…';

  @override
  String get captureRecordingSeparateTitle => 'این ضبط جدا شود؟';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording به‌عنوان یک گفتگوی جداگانه نمایش داده می‌شود و دیگر با این رویداد گروه‌بندی نمی‌شود.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'جدا کردن';

  @override
  String get captureRecordingSeparateFailed => 'جدا کردن انجام نشد. دوباره تلاش کنید.';

  @override
  String get captureRecordingOpenFailed => 'این ضبط باز نشد.';

  @override
  String get captureRecordingViewing => 'در حال مشاهده این ضبط هستید';

  @override
  String captureRecordedBy(String devices) {
    return 'ضبط‌شده توسط $devices';
  }

  @override
  String get captureSourceDesktop => 'دسکتاپ';

  @override
  String get renameConversation => 'تغییر نام';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط',
      one: '۱ ضبط',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'آویز';

  @override
  String get conversationDeveloperTools => 'ابزارهای توسعه‌دهنده در گفتگوها';

  @override
  String get conversationDeveloperToolsDescription => 'نمایش «کپی شناسه گفتگو» و «آزمایش پرامپت» در منوی گفتگو';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count نفر دیگر',
      many: '$count نفر دیگر',
      few: '$count نفر دیگر',
      one: '1 نفر دیگر',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'ضبط و رونویسی';

  @override
  String get notificationsAndDisplay => 'اطلاع‌رسانی‌ها و نمایش';

  @override
  String get helpAndAbout => 'راهنما و درباره';

  @override
  String get speakerTagPromptTitle => 'به Omi در شناختن صداها کمک کنید';

  @override
  String get speakerTagPromptIsThisYou => 'این صدای شما بود؟';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'این $name است؟';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'این کیست؟';

  @override
  String get speakerTagPromptThatsMe => 'این من هستم';

  @override
  String get speakerTagPromptNotMe => 'من نیستم';

  @override
  String get speakerTagPromptSomeoneNew => 'فردی جدید';

  @override
  String get speakerTagPromptDontKnow => 'کسی که نمی‌شناسم';

  @override
  String get speakerTagPromptNotSure => 'مطمئن نیستم';

  @override
  String get speakerTagPromptPlayClip => 'پخش کلیپ';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'صدای افرادی را که نام می‌برید به خاطر بسپار';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi یک نمونه کوتاه از صدا نگه می‌دارد تا دفعه بعد آن‌ها را بشناسد. هر زمان می‌توانید این را در تنظیمات تغییر دهید.';

  @override
  String get speakerTagPromptThanks => 'ممنون! Omi در شناختن صداها بهتر خواهد شد.';

  @override
  String get speakerTagPromptNameHint => 'نام او';

  @override
  String get speakerTagPromptClipUnavailable => 'پخش این کلیپ ممکن نشد';

  @override
  String get speakerTagPromptAnswerFailed => 'ذخیره نشد. لطفاً دوباره تلاش کنید.';

  @override
  String get voiceSettingsAskToTag => 'از من بخواه صداها را برچسب بزنم';

  @override
  String get voiceSettingsAskToTagSubtitle => 'گاهی Omi می‌پرسد چه کسی در گفتگوهای اخیر شما صحبت می‌کرد';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'وقتی کسی را نام‌گذاری می‌کنید، Omi یک نمونه کوتاه از صدا نگه می‌دارد تا دفعه بعد او را بشناسد';

  @override
  String get leaveBlank => 'خالی بگذارید';

  @override
  String get mcpOAuthSetup =>
      'در claude.ai یک کانکتور سفارشی اضافه کنید و URL سرور را جای‌گذاری کنید. اگر Claude یک Client ID پیشرفته OAuth خواست، از مقدار زیر استفاده کنید و secret را خالی بگذارید — هرگز کلید MCP API خود را به‌عنوان secret OAuth استفاده نکنید.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'افزودن به ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'در Claude Desktop → Settings → Connectors یک کانکتور سفارشی اضافه کنید و URL سرور را جای‌گذاری کنید. اگر Claude یک Client ID پیشرفته OAuth خواست، از مقدار زیر استفاده کنید و secret را خالی بگذارید — هرگز کلید MCP API خود را به‌عنوان secret OAuth استفاده نکنید.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'رونویسی‌ها در دسترس نیستند، ضبط در دستگاه ادامه دارد و بعداً پردازش می‌شود';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'رونویسی‌های در انتظار $pending/$total';
  }

  @override
  String get captureSourceCall => 'تماس';

  @override
  String get captureSourcePhoneMic => 'میکروفون تلفن';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'ادامه';

  @override
  String get finish => 'پایان';

  @override
  String get pendantPausedResumesWhenYouFinish => 'آویز متوقف است · پس از پایان ادامه می‌یابد';

  @override
  String get pendantIsListeningTitle => 'آویز شما در حال گوش دادن است';

  @override
  String get oneSourceAtATime => 'Omi هر بار فقط از یک منبع ضبط می‌کند.';

  @override
  String get recordWithPhoneInstead => 'به‌جای آن با تلفن ضبط کنید';

  @override
  String get pendantPausesUntilYouFinish => 'آویز تا پایان کار شما متوقف می‌ماند';

  @override
  String get pendantPausesDuringCall => 'آویز در طول تماس متوقف می‌ماند';

  @override
  String get keepUsingPendant => 'ادامه با آویز';

  @override
  String get recordWith => 'ضبط با';

  @override
  String get moreWaysToRecord => 'روش‌های دیگر ضبط';

  @override
  String get openCall => 'باز کردن تماس';

  @override
  String get captureRecoveryBannerTitle => 'Omi صدا ارسال نمی‌کند';

  @override
  String get phoneRecordingBlockedByPendantBatch => 'قبل از ضبط با گوشی، Transcribe Later را روی آویز خود متوقف کنید.';

  @override
  String get captureNotTranscribing => 'رونویسی انجام نمی‌شود';

  @override
  String get captureAudioSavedTranscribesLater => 'صدا ذخیره شد، بعداً رونویسی می‌شود';

  @override
  String get captureBannerTryReconnect => 'تلاش برای اتصال مجدد';

  @override
  String get captureBannerRetrySync => 'تلاش برای همگام‌سازی مجدد';

  @override
  String get captureWedgeBleExplanation =>
      'اتصال بلوتوث با Omi شما قطع شده است، بنابراین صدا به برنامه نمی‌رسد. Omi همچنان روی دستگاه ضبط می‌کند و پس از بازگشت اتصال همگام‌سازی می‌شود. تلاش دوباره اتصال را دوباره برقرار می‌کند؛ اگر همچنان ناموفق بود، دستگاه خود را در تنظیمات > دستگاه بررسی کنید.';

  @override
  String get captureConnecting => 'در حال اتصال…';

  @override
  String get captureNoAudioDetail => 'آویز متصل است، اما هیچ صدایی به تلفن شما نمی‌رسد';

  @override
  String get captureIngressNeedsReconnect => 'صدا به برنامه نمی‌رسد — Omi را دوباره وصل کنید';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'برنامه دیگر نمی‌تواند صدا را از دستگاه Omi دریافت کند و نتوانست اتصال را به‌طور خودکار بازیابی کند. دستگاه را قطع و دوباره وصل کنید — از تنظیمات دستگاه یا با خاموش و روشن کردن آن. صدای ذخیره‌شده روی دستگاه بعداً همگام‌سازی می‌شود.';

  @override
  String get captureStillRecording => 'ضبط ادامه دارد';

  @override
  String get captureMicInUseElsewhere => 'میکروفون در اختیار برنامه دیگری است';

  @override
  String get captureMicInterruptedDetail =>
      'یک تماس یا برنامه دیگر میکروفون را گرفته است، بنابراین Omi اکنون نمی‌شنود. وقتی میکروفون آزاد شود، Omi خودش ادامه می‌دهد. هر آنچه پیش از این ضبط شده محفوظ است.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'به سرویس سفارشی تبدیل گفتار به متن شما دسترسی نیست. Omi صدا را روی همین تلفن نگه می‌دارد و وقتی سرویس برگشت آن را ارسال می‌کند. چیزی از دست نمی‌رود.';

  @override
  String get captureStarting => 'در حال شروع…';

  @override
  String get capturePhoneStorageFull => 'حافظه تلفن پر است';

  @override
  String get captureStorageAlmostFull => 'حافظه تقریباً پر است';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name و دیگران';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'پاسخ‌های Omi را بشنوید';

  @override
  String get deviceOnboardingVoiceReplySample => 'انجام شد. جلسه بعدی شما بیست دقیقه دیگر شروع می‌شود.';

  @override
  String get deviceOnboardingAllSetTitle => 'همه‌چیز آماده است';

  @override
  String get deviceOnboardingAllSetSubtitle => 'برای بررسی یا تغییر، روی یک ردیف بزنید.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'وقتی با دکمه سوال می کنید، Omi می تواند پاسخ آن را با صدای بلند بخواند.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'آخرین پاسخ خود را بشنوید';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'در حال پخش آخرین پاسخ شما...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'از طریق $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'از طریق بلندگوی تلفن';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'از طریق خروجی صوتی فعلی';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'پاسخ ها روی صفحه می ماند. چیزی گفته نمی شود.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'خصوصی. فقط از طریق AirPods، Bluetooth یا هدفون سیمی صحبت می کند.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription => 'هنگامی که هدفونی وصل نیست از بلندگوی تلفن استفاده می کند.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi ساکت خواهد ماند. پاسخ ها همچنان در برنامه ظاهر می شوند.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device متصل. Omi اینجا صحبت خواهد کرد.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'هدفون وصل نیست Omi بی صدا می ماند تا زمانی که تعدادی را وصل کنید.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'از طریق $device پخش می شود.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'با صدای بلند از طریق بلندگوی تلفن پخش می شود.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'شما می توانید این را در هر زمان تغییر دهید در $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'این تور را هر زمان خواستید در $settings › $deviceSettings › $deviceTutorial تکرار کنید';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'هدفون';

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
  String get usageMinutes => 'دقیقه';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'وظایف';

  @override
  String get usageMonth => 'این ماه';

  @override
  String get usageYear => 'این سال';

  @override
  String get usageAll => 'همه‌زمان';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'ظاهر';

  @override
  String get appearanceSystem => 'سیستم';

  @override
  String get appearanceLight => 'روشن';

  @override
  String get appearanceDark => 'تیره';

  @override
  String get chatDiscardRecording => 'دور انداختن';

  @override
  String get voiceQuestionNoSpeech => 'متوجه نشدم — دوباره تلاش کنید';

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
  String get searchPeople => 'جستجوی افراد';

  @override
  String addQueryAsNewPerson(String query) {
    return 'افزودن \"$query\" به عنوان فرد جدید';
  }

  @override
  String showAllPeople(int count) {
    return 'نمایش همه افراد ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'سلام $name، هر چه می‌خواهی بپرس';
  }

  @override
  String get activity => 'فعالیت';

  @override
  String get places => 'مکان‌ها';

  @override
  String get recaps => 'خلاصه‌ها';

  @override
  String get recent => 'اخیر';

  @override
  String get searchPartialFailure => 'برخی نتایج بارگیری نشد';

  @override
  String get peopleSearchPlaceholder => 'جستجوی افراد';

  @override
  String get peopleNotHeardYet => 'هنوز شنیده نشده';

  @override
  String get peopleRecent => 'اخیر';

  @override
  String get deletePeopleMessage =>
      'این کار نمونه‌های صدای آن‌ها را حذف می‌کند و قابل بازگشت نیست. گفته‌های آن‌ها در گفتگوهای قبلی به گوینده‌های بی‌نام تبدیل می‌شود.';

  @override
  String get personTalkTime => 'زمان صحبت';

  @override
  String get personLastHeard => 'آخرین شنیده‌شدن';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'حذف $count نفر؟',
      one: 'حذف ۱ نفر؟',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'نیاز به صدا';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count نفر',
      one: '۱ نفر',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'فردی مطابق یافت نشد';

  @override
  String get deselectAll => 'لغو انتخاب همه';

  @override
  String get voiceRecognitionSettings => 'تشخیص صدا';

  @override
  String get greetingMorning => 'صبح بخیر';

  @override
  String get greetingAfternoon => 'بعدازظهر بخیر';

  @override
  String get greetingEvening => 'عصر بخیر';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting، $name';
  }

  @override
  String get whatDoYouWantToKnow => 'چه می‌خواهید بدانید؟';

  @override
  String get askSuggestDecide => 'امروز چه تصمیمی گرفتم؟';

  @override
  String get askSuggestOwe => 'هنوز به چه کسانی چه بدهکارم؟';

  @override
  String get askSuggestNotice => 'Omi متوجه چه شد؟';

  @override
  String get pastChats => 'گفتگوهای قبلی';

  @override
  String get newChat => 'گفتگوی جدید';

  @override
  String get startFresh => 'از نو شروع کنید';

  @override
  String get noPastChats => 'گفتگوهای شما با Omi اینجا نشان داده می‌شود.';

  @override
  String get deleteChatQuestion => 'این گفتگو حذف شود؟';

  @override
  String get deleteChatMessage => 'برای همیشه از گفتگوهای قبلی حذف می‌شود.';

  @override
  String get deleteChat => 'حذف گفتگو';

  @override
  String get appsAskWith => 'از Omi بپرسید با';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگو امروز.',
      one: '۱ گفتگو امروز.',
      zero: 'امروز گفتگویی نبوده.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'آنچه روی صفحه بود';

  @override
  String get meetingScreenshotFallbackCaption => 'اسکرین‌شات از این جلسه';

  @override
  String get deleteMeetingScreenshotTitle => 'اسکرین‌شات حذف شود؟';

  @override
  String get deleteMeetingScreenshotMessage =>
      'این کار اسکرین‌شات را از یادداشت این جلسه حذف می‌کند. قابل بازگشت نیست.';

  @override
  String get conversationSummaryFailed => 'خلاصه ایجاد نشد';

  @override
  String get reconnectionsRecent => 'اتصال مجدد (7 روز گذشته)';

  @override
  String get failedConnections => 'اتصالات ناموفق';

  @override
  String get failedConnectionsRecent => 'اتصالات ناموفق (7 روز گذشته)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count از زمان جفت‌سازی';
  }

  @override
  String get peopleFilterLowConfidence => 'اطمینان کم';

  @override
  String get peopleFilterPinned => 'سنجاق‌شده';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count سنجاق‌شده',
      one: '1 سنجاق‌شده',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'تأییدشده';

  @override
  String get confidenceLikely => 'محتمل';

  @override
  String get confidenceUnverified => 'تأییدنشده';

  @override
  String confidenceMeterLabel(String level) {
    return 'اطمینان: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count بار برچسب زدید',
      one: 'یک بار برچسب زدید',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'در $count پیشنهاد انتخاب شد',
      one: 'در 1 پیشنهاد انتخاب شد',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'شما $count برچسب خودکار را تأیید کردید',
      one: 'شما 1 برچسب خودکار را تأیید کردید',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'به‌طور خودکار برچسب خورده، هنوز تأیید نشده';

  @override
  String get confidenceReasonNeverConfirmed => 'هرگز تأیید نشده';

  @override
  String get confidenceReasonCorrected => 'تطبیق آن را اصلاح کردید';

  @override
  String get confidenceReasonVoiceReady => 'صدا ذخیره شد';

  @override
  String get confidenceReasonNeedsVoice => 'هنوز نمونه صدایی ذخیره نشده';

  @override
  String get confidenceReasonNotHeard => 'هنوز شنیده نشده';

  @override
  String get confidenceSheetTitle => 'اطمینان';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi صدای $name را تشخیص می‌دهد و شما آن را تأیید کرده‌اید.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi معمولاً صدای $name را تشخیص می‌دهد، اما شما فقط چند بار آن را تأیید کرده‌اید.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'هنوز $name را برچسب‌گذاری یا تأیید نکرده‌اید، پس Omi مطمئن نیست صدای او را می‌شناسد.';
  }

  @override
  String get confidenceEvidenceHeader => 'شواهد';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'در $count گفتگو توسط شما برچسب خورده',
      one: 'در 1 گفتگو توسط شما برچسب خورده',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'بله در $count پیشنهاد',
      one: 'بله در 1 پیشنهاد',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'در $count پیشنهاد انتخاب شد',
      one: 'در 1 پیشنهاد انتخاب شد',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'شما $count برچسب خودکار را تأیید کردید',
      one: 'شما 1 برچسب خودکار را تأیید کردید',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'شما $count برچسب خودکار را به شخص دیگری تغییر دادید',
      one: 'شما ۱ برچسب خودکار را به شخص دیگری تغییر دادید',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count برچسب خودکار هنوز تأیید نشده',
      one: '1 برچسب خودکار هنوز تأیید نشده',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'نمونه صدا آماده است';

  @override
  String get evidenceNoVoice => 'هنوز نمونه صدا وجود ندارد';

  @override
  String get evidenceNotHeard => 'هنوز در هیچ گفتگویی شنیده نشده';

  @override
  String get evidenceNothing => 'هنوز آن را برچسب نزده یا تأیید نکرده‌اید';

  @override
  String get effectCountsALot => 'خیلی کمک می‌کند';

  @override
  String get effectCounts => 'کمک می‌کند';

  @override
  String get effectCountsALittle => 'کمی کمک می‌کند';

  @override
  String get effectBarelyCounts => 'تقریباً کمکی نمی‌کند';

  @override
  String get effectCountsAgainst => 'ضرر دارد';

  @override
  String get effectNeeded => 'برای «تأییدشده» لازم است';

  @override
  String get confidenceToReachConfirmed => 'برای رسیدن به «تأییدشده»';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi به یک نمونه صدای $name هم نیاز دارد. با روشن بودن «به خاطر سپردن صداها» او را برچسب بزنید.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name تأییدشده است. کار دیگری لازم نیست انجام دهید.';
  }

  @override
  String get confidenceFootnote =>
      'برچسب‌ها و تأییدهای شما بیشترین وزن را دارند. برچسب‌های خودکار تا زمانی که تأیید نکنید، ارزش کمی دارند.';

  @override
  String get personWhyConfidence => 'چرا؟';

  @override
  String pinPersonTitle(String name) {
    return 'سنجاق کردن $name';
  }

  @override
  String get pinAction => 'سنجاق';

  @override
  String get unpinAction => 'برداشتن سنجاق';

  @override
  String personPinnedToast(String name) {
    return '$name سنجاق شد';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'سنجاق $name برداشته شد';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'چرا $level؟';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'حذف $name؟';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name سنجاق شده است. نمونه‌های صدای او حذف می‌شود، Omi دیگر او را تشخیص نمی‌دهد و در متن گفتگوهای قبلی به‌عنوان گوینده‌ی بی‌نام نمایش داده می‌شود. این کار قابل بازگشت نیست.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'حذف $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count فرد که Omi درباره‌شان مطمئن نیست',
      one: '1 فرد که Omi درباره‌اش مطمئن نیست',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody =>
      'بیشتر نام‌هایی هستند که اشتباه شنیده شده‌اند. آن‌ها را بررسی کنید و موارد نادرست را حذف کنید.';

  @override
  String get reviewAction => 'بررسی';

  @override
  String get cleanUpTitle => 'پاک‌سازی';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi درباره این $count فرد مطمئن نیست. بیشترشان نام‌هایی هستند که از متن‌ها اشتباه شنیده شده‌اند. تیک هر کسی را که می‌خواهید نگه دارید بردارید.',
      one: 'Omi درباره این فرد مطمئن نیست. برای نگه داشتن او، تیکش را بردارید.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'افراد سنجاق‌شده هرگز در پاک‌سازی گنجانده نمی‌شوند.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'حذف $count فرد',
      one: 'حذف 1 فرد',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count فرد حذف شد',
      one: '1 فرد حذف شد',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'چیزی برای پاک‌سازی نیست';

  @override
  String get cleanUpNothingMessage => 'Omi فعلاً درباره هیچ‌کس مطمئن نیست.';

  @override
  String get selectAllSkipsPinned =>
      '«انتخاب همه» افراد سنجاق‌شده را رد می‌کند. آن‌ها را یکی‌یکی از صفحه‌شان حذف کنید.';

  @override
  String get pinnedNotSelectable => 'سنجاق‌شده، غیرقابل انتخاب';

  @override
  String get ignoredVoicesTitle => 'صداهای نادیده‌گرفته‌شده';

  @override
  String get ignoredVoicesSubtitle => 'تلویزیون، پادکست‌ها و صداهای دیگری که «فرد نیست» علامت زدید';

  @override
  String get ignoredVoicesEmpty => 'صدای نادیده‌گرفته‌شده‌ای وجود ندارد';

  @override
  String get restoreAction => 'بازگردانی';

  @override
  String get voiceRestoredToast => 'Omi ممکن است دوباره درباره این صدا بپرسد';

  @override
  String get speakerTagPromptSomeoneElse => 'شخص دیگر…';

  @override
  String get speakerTagPromptNotAPerson => 'فرد نیست';

  @override
  String get speakerTagPromptNotSureAction => 'مطمئن نیستم';

  @override
  String get speakerTagPromptThatsMeAction => 'خودم هستم';

  @override
  String get speakerTagPromptClosestVoices => 'نزدیک‌ترین صداها';

  @override
  String get speakerTagPromptRecentPeople => 'افرادی که اخیراً با آن‌ها صحبت کرده‌اید';

  @override
  String get voiceMatchClose => 'تطبیق نزدیک';

  @override
  String get voiceMatchPossible => 'تطبیق احتمالی';

  @override
  String get voiceMatchWeak => 'تطبیق ضعیف';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'تطبیق صدا: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'پاسخ شما به Omi کمک می‌کند این صدا را دفعه بعد تشخیص دهد.';

  @override
  String get speakerTagPromptHintOwner => 'پاسخ شما فقط بخش پخش‌شده را برچسب‌گذاری می‌کند.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'به‌عنوان $name ذخیره شد';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'به‌عنوان شما ذخیره شد';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi دیگر درباره این صدا نمی‌پرسد';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'به‌عنوان $name برچسب خورد';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'به‌عنوان شما برچسب خورد';

  @override
  String get speakerTagPromptNotAPersonToast => 'به‌عنوان «فرد نیست» علامت‌گذاری شد';

  @override
  String get speakerTagPromptRejectedToast => 'برچسب حذف شد';

  @override
  String get whoIsItTitle => 'این کیست؟';

  @override
  String get newPersonEllipsis => 'فرد جدید…';

  @override
  String addNamedPersonAction(String name) {
    return 'افزودن «$name»';
  }

  @override
  String get everyoneHeader => 'همه';

  @override
  String speakerSuggestionChip(String name) {
    return '$name؟';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'برای همه‌ی جمله‌های این گوینده اعمال می‌شود';

  @override
  String get collapseAction => 'جمع کردن';

  @override
  String get speakerTagPromptNotMeAction => 'من نیستم';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'آن‌ها را در $count گفتگوی دیگر برچسب بزنید.',
      one: 'آن‌ها را در 1 گفتگوی دیگر برچسب بزنید.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Omi را در میان‌برها ← Siri روشن کنید. «$askPhrase» یا «$questionPhrase» بگویید و سپس سؤال خود را بپرسید.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' همچنین می‌توانید بگویید «$searchPhrase for what I did today».';
  }

  @override
  String get updateOmi => 'بروزرسانی Omi';

  @override
  String updateVersionReady(String version) {
    return 'نسخه $version آماده است';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version آماده است';
  }

  @override
  String get updateAvailableTitle => 'به‌روزرسانی در دسترس است';

  @override
  String get updateAvailableMessage => 'نسخهٔ جدید Omi آماده است، همراه با رفع اشکال‌ها و بهبودها.';

  @override
  String get updateRequiredTitle => 'به‌روزرسانی لازم است';

  @override
  String get updateRequiredMessage =>
      'این نسخه از Omi دیگر پشتیبانی نمی‌شود. برای ادامهٔ ضبط و همگام‌سازی، به‌روزرسانی کنید.';

  @override
  String get exportingAllData =>
      'در حال خروج گرفتن از داده‌های شما… Omi را باز نگه دارید؛ حساب‌های بزرگ ممکن است چند دقیقه طول بکشند.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گوینده',
      one: '۱ گوینده',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'حذف خودکار نسخه‌های همگام‌شده';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'نسخه‌های همگام‌شده پس از $days روز حذف می‌شوند';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'نسخه‌های محلی را $days روز پس از همگام‌سازی حذف می‌کند. نسخه‌های ابری حفظ می‌شوند.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count خط برچسب خورد',
      one: '1 خط برچسب خورد',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'صدا یاد گرفته شد',
        'pending': 'در حال یادگیری صدا…',
        'disabled': 'ذخیره صدا خاموش است',
        'other': 'صدا هنوز یاد گرفته نشده',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi دفعه بعد $name را تشخیص می‌دهد.',
        'pending': 'این کار چند ثانیه طول می‌کشد.',
        'disabled': 'ذخیره صداها را در تنظیمات روشن کنید تا Omi بتواند $name را تشخیص دهد.',
        'other': 'Omi به گفتار واضح‌تری از $name نیاز دارد و به تلاش ادامه می‌دهد.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'در $count گفتگوی قبلی پیدا شد',
      one: 'در 1 گفتگوی قبلی پیدا شد',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'احتمالاً',
        'soundsLike': 'شبیه $name است',
        'notPerson': '$name نیست',
        'alsoTitle': 'آیا این هم $name است؟',
        'alsoBody': 'Omi همین صدا را در گفتگوهای قبلی پیدا کرد.',
        'confirmed': 'شما این برچسب را تأیید کردید',
        'other': 'بررسی',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration از این صدا';
  }

  @override
  String get findDeviceNoneTitle => 'نتوانستیم Omi شما را پیدا کنیم';

  @override
  String get findDeviceNoneMessage => 'آن را روشن کنید و نزدیک تلفن خود نگه دارید.';

  @override
  String get startupFailedDetails => 'جزئیات';

  @override
  String get couldNotLoadApiKeys => 'بارگیری کلیدهای API ممکن نشد.';

  @override
  String get speakerTagPromptNoAction => 'نه…';

  @override
  String get diagnosticsRightNow => 'هم‌اکنون';

  @override
  String get diagnosticsLast7Days => '۷ روز گذشته';

  @override
  String get diagnosticsConnectedFor => 'مدت اتصال';

  @override
  String get diagnosticsVerdictReconnects => 'خودکار دوباره وصل می‌شود';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'قطعی‌های کوتاه، هر بار در حدود $duration برمی‌گردد';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'این هفته قطعی نداشته';

  @override
  String get diagnosticsVerdictTrouble => 'در اتصال مشکل دارد';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'اتصالات ناموفق در ۲۴ ساعت گذشته: $count';
  }

  @override
  String get diagnosticsDrops => 'قطعی‌ها';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'حدود $count در ساعت';
  }

  @override
  String get diagnosticsLongestGap => 'طولانی‌ترین وقفه';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'از زمان جفت‌سازی: $drops اتصال مجدد، $failed اتصال ناموفق.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return '$duration گذشته';
  }

  @override
  String get chatReplyOffline => 'اتصال برقرار نشد. اتصال خود را بررسی کنید و دوباره تلاش کنید.';

  @override
  String get chatReplyServerError => 'مشکلی از سمت ما پیش آمد. لطفاً دوباره تلاش کنید.';

  @override
  String get chatReplyTimeout => 'پاسخ بیش از حد طول کشید. لطفاً دوباره تلاش کنید.';

  @override
  String get chatReplyNotSignedIn => 'شما وارد نشده‌اید. وارد شوید و دوباره تلاش کنید.';

  @override
  String get chatAppsLoadFailed => 'بارگیری برنامه‌های گفتگو ممکن نشد. لطفاً دوباره تلاش کنید.';

  @override
  String get assistantVoiceSettingsTitle => 'صدا';

  @override
  String get assistantVoice => 'صدای دستیار';

  @override
  String get voiceSharedAcrossDevices => 'صدای انتخابی شما در موبایل و دسکتاپ مشترک است.';

  @override
  String get readChatRepliesAloud => 'خواندن پاسخ‌های گفتگو با صدای بلند';

  @override
  String get readChatRepliesAloudDescription => 'فقط زمانی صحبت می‌کند که «پاسخ صوتی» اجازه دهد.';

  @override
  String get voicePreviewSample => 'سلام، من Omi هستم. این صدای من است.';

  @override
  String get peopleStatsIncomplete => 'شمارش‌ها ممکن است ناقص باشند.';

  @override
  String get previousDay => 'روز قبل';

  @override
  String get nextDay => 'روز بعد';

  @override
  String noTasksOnDate(Object date) {
    return 'هیچ وظیفه‌ای در $date نیست';
  }

  @override
  String get reprocessingConversationProgress => 'در حال پردازش دوبارهٔ گفتگو…';

  @override
  String get conversationReprocessed => 'گفتگو به‌روز شد';

  @override
  String get loadingTranscript => 'در حال بارگیری متن…';

  @override
  String get transcriptLoadFailed => 'بارگیری متن ممکن نشد.';

  @override
  String get processingConversationProgress => 'در حال پردازش گفتگو…';

  @override
  String get conversationProcessingFailedMessage => 'پردازش این گفتگو ممکن نشد.';

  @override
  String get waitForReprocessing => 'صبر کنید تا پردازش دوباره تمام شود.';

  @override
  String get unnamedSpeakerLabel => 'سخنران';

  @override
  String get unresolvedSpeakersNotice => 'برچسب‌های گوینده ممکن است در ضبط‌های این گفتگو با هم مطابقت نداشته باشند.';

  @override
  String get unresolvedSpeakersTitle => 'درباره برچسب‌های گوینده';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi نتوانست صداهای دیگر را در سراسر ضبط‌ها از هم تشخیص دهد. برای نام‌گذاری گوینده، روی برچسب گوینده بزنید.';

  @override
  String get nameSpeakerTitle => 'نام‌گذاری گوینده';

  @override
  String get playbackPreparingAudio => 'در حال آماده‌سازی صدا…';

  @override
  String get playbackBackToCurrent => 'بازگشت به مورد فعلی';

  @override
  String get playbackAudioUnavailable => 'صدا در دسترس نیست';

  @override
  String get playbackAudioLoadFailed => 'بارگیری صدا ممکن نشد';

  @override
  String get playbackAudioNetworkFailed => 'اتصال را بررسی کنید';

  @override
  String get dismiss => 'رد کردن';

  @override
  String get showOnLockScreen => 'نمایش در صفحهٔ قفل';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'این حساب در حال حذف است. با حساب دیگری وارد شوید یا چند دقیقه صبر کنید و دوباره امتحان کنید.';

  @override
  String get onboardingSetupTitle => 'در حال راه‌اندازی Omi شما';

  @override
  String get onboardingSetupSubtitle => 'کمی به Omi فرصت دهید تا شخصی‌سازی شود';

  @override
  String get onboardingSetupStepWorkspace => 'آماده‌سازی فضای کاری شما';

  @override
  String get onboardingSetupStepLanguage => 'تنظیم رونویسی برای زبان شما';

  @override
  String get onboardingSetupStepMemory => 'راه‌اندازی حافظه شما';

  @override
  String get onboardingSetupStepDevices => 'اتصال دستگاه‌های شما';

  @override
  String get onboardingSetupStepPersonalize => 'شخصی‌سازی تجربه شما';

  @override
  String get onboardingRatingPromptTitle => 'آیا از Omi لذت می‌برید؟';

  @override
  String get onboardingRatingPromptYes => 'بله';

  @override
  String get onboardingRatingPromptNo => 'خیر';

  @override
  String get partialRecording => 'ضبط ناقص';

  @override
  String get importTranscriptFiles => 'فایل‌های رونوشت';

  @override
  String get importTranscriptFilesDescription => 'رونوشت‌های SRT، VTT یا TXT یا یک فایل ZIP از آن‌ها را انتخاب کنید';

  @override
  String get importTooManyAttempts => 'در حال حاضر تعداد وارد کردن‌ها بیش از حد است. بعداً دوباره تلاش کنید.';

  @override
  String get importFileTooLarge => 'این فایل برای وارد کردن بیش از حد بزرگ است.';

  @override
  String get importUnsupportedFileType => 'این نوع فایل را نمی‌توان وارد کرد.';

  @override
  String get reviewTitle => 'بازبینی';

  @override
  String get reviewEntryTitle => 'پرسش‌هایی برای شما';

  @override
  String reviewRemaining(int count) {
    return '$count مانده';
  }

  @override
  String get reviewQuestionSpeaker => 'این را چه کسی گفت؟';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'همان شخصِ «$name» است؟';
  }

  @override
  String get reviewSpellingContext => 'زمینهٔ گفتگو';

  @override
  String get reviewQuestionSpelling => 'این چطور نوشته می‌شود؟';

  @override
  String get reviewPlayClip => 'پخش کلیپ';

  @override
  String get reviewStopClip => 'توقف کلیپ';

  @override
  String get reviewOpenDetailsHint => 'جزئیات را باز می‌کند';

  @override
  String get reviewAnswerMe => 'من';

  @override
  String get reviewAnswerOther => 'دیگر';

  @override
  String get reviewAddTask => 'افزودن وظیفه';

  @override
  String get reviewAnswerFailed => 'پاسخ شما ذخیره نشد. دوباره تلاش کنید.';

  @override
  String reviewAnswersConversations(int count) {
    return 'این پاسخ $count گفتگو را برچسب می‌زند';
  }

  @override
  String get reviewUnknownSpeaker => 'گوینده نامشخص';

  @override
  String get reviewNewPersonName => 'نام او';

  @override
  String get reviewSomeoneElse => 'شخص دیگری…';

  @override
  String get reviewConfirm => 'تأیید';

  @override
  String reviewConfirmPerson(String name) {
    return 'تأیید $name';
  }

  @override
  String get reviewNotSure => 'مطمئن نیستم';

  @override
  String get reviewOpenConversation => 'گفتگو';

  @override
  String get reviewTaskField => 'وظیفه';

  @override
  String get reviewDue => 'سررسید';

  @override
  String get reviewNoDate => 'هیچ';

  @override
  String get reviewProject => 'پروژه';

  @override
  String get reviewReasonAlreadyDone => 'قبلاً انجام شده';

  @override
  String get reviewReasonNotMine => 'مال من نیست';

  @override
  String get reviewReasonNotUseful => 'مفید نیست';

  @override
  String get reviewYesMerge => 'بله، ادغام کن';

  @override
  String reviewConversationCount(int count) {
    return 'گفتگوها: $count';
  }

  @override
  String get reviewSpellingCustom => 'تایپ کنید';

  @override
  String get reviewLoadFailed => 'پرسش‌های شما بارگذاری نشد.';

  @override
  String get reviewCaughtUpTitle => 'چیزی برای پاسخ نیست';

  @override
  String get reviewCaughtUpBody => 'Omi فقط وقتی به شما نیاز داشته باشد اینجا می‌پرسد.';

  @override
  String get reviewRecentChanges => 'تغییرات اخیر';

  @override
  String get reviewChangeAfter => 'بعد';

  @override
  String get reviewChangeBefore => 'قبل';

  @override
  String get reviewChangeRemoved => 'از فهرست فعال حذف شد';

  @override
  String get reviewChangesIntro =>
      'آنچه Omi در ۳۰ روز گذشته خودش تغییر داده است. هر چیزی که اشتباه به نظر می‌رسد را برگردانید.';

  @override
  String get reviewChangeUndone => 'برگردانده شد. Omi این کار را خودش تکرار نمی‌کند.';

  @override
  String get reviewChangeFailed => 'این تغییر به‌روزرسانی نشد. دوباره تلاش کنید.';

  @override
  String get reviewChangesLoadFailed => 'تغییرات اخیر بارگذاری نشد.';

  @override
  String get reviewNoChangesTitle => 'هنوز تغییری نیست';

  @override
  String get reviewNoChangesBody => 'وقتی Omi یادداشت‌های شما را مرتب کند، تغییرات اینجا نمایش داده می‌شود.';

  @override
  String get reviewChangesSectionTerms => 'نام‌ها و اصطلاحات';

  @override
  String get reviewChangesSectionTitles => 'عنوان‌ها و خلاصه‌ها';

  @override
  String get reviewChangesSectionOther => 'تغییرات دیگر';

  @override
  String get reviewChangeUndoAll => 'لغو همه';

  @override
  String get reviewChangeViewConversation => 'مشاهده گفتگو';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'لغو $failed از $total ممکن نشد. دوباره امتحان کنید.';
  }

  @override
  String get reviewShowMore => 'نمایش بیشتر';

  @override
  String get entityKeptCurrent => 'به‌روز نگه‌داشته‌شده توسط Omi';

  @override
  String get entityNotRight => 'درست نیست؟';

  @override
  String get entityCorrectionTitle => 'چه چیزی درست نیست؟';

  @override
  String get entityCorrectionHint => 'به Omi بگویید چه چیزی را اصلاح کند';

  @override
  String get entityCorrectionSaved => 'ممنون. Omi آن را اصلاح می‌کند.';

  @override
  String get entityCorrectionFailed => 'اصلاحیه شما ارسال نشد. دوباره تلاش کنید.';

  @override
  String get entityLoadFailed => 'این صفحه بارگذاری نشد.';

  @override
  String get entityProject => 'پروژه';

  @override
  String get entityProjects => 'پروژه‌ها';

  @override
  String get entityDecisions => 'تصمیم‌ها';

  @override
  String get entityOpenTasks => 'وظایف باز';

  @override
  String get entityOpenThreads => 'موضوعات باز';

  @override
  String entityWaitingOn(String name) {
    return 'در انتظار $name';
  }

  @override
  String entityDue(String date) {
    return 'سررسید $date';
  }

  @override
  String get entityWhatOmiKnows => 'آنچه Omi می‌داند';

  @override
  String get entityRecentConversations => 'گفتگوهای اخیر';

  @override
  String get tasksNoProject => 'بدون پروژه';

  @override
  String get tasksGroupByProject => 'گروه‌بندی بر اساس پروژه';

  @override
  String get tasksGroupByDate => 'گروه‌بندی بر اساس تاریخ';

  @override
  String get dreamReportTitle => 'گزارش Dream';

  @override
  String get dreamReportLiveBanner =>
      'Dream این تغییرات را خودش اعمال می‌کند. هر کدام را می‌توانید در تغییرات اخیر واگرد کنید.';

  @override
  String get dreamReportRunNow => 'اجرا کن';

  @override
  String get dreamReportRunLimit => 'امروز اجرای دستی باقی نمانده';

  @override
  String get dreamReportRunInProgress => 'یک اجرا از قبل در حال انجام است. یک دقیقه دیگر دوباره امتحان کنید.';

  @override
  String get dreamReportRunFailed => 'اجرای Dream ممکن نشد. دوباره امتحان کنید.';

  @override
  String get dreamReportIdle => 'هنوز چیز تازه‌ای برای بررسی نیست.';

  @override
  String get dreamReportLoadFailed => 'بارگیری گزارش Dream ممکن نشد.';

  @override
  String get dreamReportEmptyTitle => 'هنوز اجرایی انجام نشده';

  @override
  String get dreamReportEmptyBody =>
      'Dream به‌محض جمع شدن فعالیت جدید در پس‌زمینه یک دور اجرا می‌کند، یا هر زمان که روی «هم‌اکنون اجرا کن» ضربه بزنید.';

  @override
  String get dreamReportScheduled => 'زمان‌بندی‌شده';

  @override
  String get dreamReportManual => 'دستی';

  @override
  String dreamReportFailed(String error) {
    return 'ناموفق ($error)';
  }

  @override
  String get dreamReportTimedOut => 'در حد زمانی متوقف شد';

  @override
  String get dreamReportNothingFound => 'چیزی برای رفع نیست';

  @override
  String get dreamReportWouldFix => 'اصلاح می‌کرد';

  @override
  String get dreamReportFixed => 'اصلاح شد';

  @override
  String get dreamReportWouldAsk => 'از شما می‌پرسید';

  @override
  String get dreamReportWouldSuggestTasks => 'وظایفی پیشنهاد می‌کرد';

  @override
  String get dreamReportLearnedWords => 'واژه‌های یادگرفته‌شده';

  @override
  String get dreamReportDeletedItem => 'مورد حذف‌شده';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'امروز $count اجرای دستی باقی مانده',
      one: 'امروز ۱ اجرای دستی باقی مانده',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes اصلاح',
      one: '۱ اصلاح',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks پیشنهاد',
      one: '۱ پیشنهاد',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'پاسخ برای این بخش ذخیره شد.';

  @override
  String get pinPersonDescription => 'افرادِ سنجاق‌شده بالای فهرست افراد شما می‌مانند و با پاک‌سازی حذف نمی‌شوند.';

  @override
  String get chatAppsProblemFailed => 'مشکلی پیش آمد. دوباره تلاش کنید.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app متصل شد';
  }

  @override
  String get chatAppsRefreshFailed => 'تازه‌سازی ممکن نشد. آخرین اطلاعات ذخیره‌شده نمایش داده می‌شود.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'فقط‌خواندنی. در $app به Omi پاسخ دهید.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'متشکریم. وقتی WhatsApp آماده شد اینجا نمایش داده می‌شود.';

  @override
  String get chatAppsUseTelegramForNow => 'فعلاً از Telegram استفاده کنید';

  @override
  String chatAppsCouldNotOpen(String app) {
    return '$app باز نشد. مطمئن شوید نصب است و دوباره تلاش کنید.';
  }

  @override
  String get chatAppsTryPromise => 'دیروز به سم چه قولی دادم؟';

  @override
  String get chatAppsDoesSave => 'خاطرات را ذخیره می‌کند و کارهای شما را مدیریت می‌کند';

  @override
  String get chatAppsOnTheList => 'در فهرست هستید';

  @override
  String get chatAppsNoChatsTitle => 'هنوز چتی نیست';

  @override
  String chatAppsInChannel(String app) {
    return 'در $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi با یک پیوند خصوصی که فقط برای شماست، Telegram را باز می‌کند.';

  @override
  String get chatAppsOpenMessages => 'باز کردن پیام‌ها';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'اتصال $app قطع شود؟';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'سلامت، پول و هر چیزی که خصوصی علامت زده‌اید از برنامه‌های چت دور می‌ماند.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'از شماره‌ای که می‌خواهید استفاده کنید یک پیام به Omi بفرستید. کد داخل آن، این شماره را به حساب شما پیوند می‌دهد.';

  @override
  String get chatAppsWhatsAppMessage => 'ما در حال آوردن Omi به WhatsApp هستیم. وقتی آماده شد اینجا نمایش داده می‌شود.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'چت‌هایی که با Omi در $app دارید اینجا نمایش داده می‌شوند.';
  }

  @override
  String get chatAppsViewChats => 'مشاهده چت‌ها';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi پاسخ دادن در $app را متوقف می‌کند و تاریخچه چتی را که برای آن نگه می‌دارد حذف می‌کند. پیام‌هایی که از قبل در $app هستند همان‌جا می‌مانند.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'این چت‌ها اینجا فقط‌خواندنی هستند. در $app پاسخ دهید.';
  }

  @override
  String get chatAppsAddToContacts => 'افزودن Omi به مخاطبین';

  @override
  String get chatAppsProPerkContext => 'Omi زمینه گفتگو را در همه برنامه‌ها به یاد دارد';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram و iMessage همین حالا با همان خاطرات و کارها کار می‌کنند.';

  @override
  String get chatAppsComingLater => 'بعداً می‌آید';

  @override
  String get chatAppsProblemRateLimited => 'تعداد تلاش‌ها زیاد بود. یک دقیقه صبر کنید و دوباره تلاش کنید.';

  @override
  String get chatAppsMessage => 'پیام';

  @override
  String chatAppsOpenApp(String app) {
    return 'باز کردن $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'راه‌اندازی با دو ضربه';

  @override
  String get chatAppsLoadFailedTitle => 'بارگیری برنامه‌های چت ممکن نشد';

  @override
  String get chatAppsInsights => 'بینش‌های Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'خاموش: فقط در $app آن‌ها را می‌بینید.';
  }

  @override
  String get chatAppsProPerkText => 'از Telegram و iMessage به Omi پیام بدهید';

  @override
  String get chatAppsVoiceNotesSubtitle => 'یک پیام صوتی بفرستید تا Omi پاسخ دهد.';

  @override
  String get chatAppsPartOfPro => 'برنامه‌های چت بخشی از Omi Pro هستند';

  @override
  String get chatAppsMessagesApp => 'پیام‌ها';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram روی دستگاه دیگری است؟';

  @override
  String get chatAppsHeroMessage =>
      'درباره روزتان بپرسید، خاطرات را ذخیره کنید و کارها را از Telegram یا iMessage مدیریت کنید. چت‌های شما در همان برنامه‌ای که استفاده می‌کنید می‌مانند و Omi هر چه را که گفته‌اید در همه‌جا به یاد دارد.';

  @override
  String get chatAppsTryRemind => 'یادآوری کن یکشنبه به مامان زنگ بزنم';

  @override
  String get chatAppsChannelsTitle => 'برنامه‌های چت';

  @override
  String get chatAppsDoesAnswer => 'به پرسش‌ها درباره گفتگوها و خاطرات شما پاسخ می‌دهد';

  @override
  String chatAppsChannelChats(String app) {
    return 'چت‌های $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'همراه با OMI PRO';

  @override
  String get chatAppsLink => 'پیوند';

  @override
  String get chatAppsNeverMessagesOthers => 'هرگز از طرف شما به دیگران پیام نمی‌دهد';

  @override
  String get chatAppsNotConnectedTitle => 'متصل نیست';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'چت‌های شما با Omi در Telegram هم ذخیره می‌شوند. Omi فقط به شما پاسخ می‌دهد، نه به دیگران، و هر زمان بخواهید می‌توانید اتصال را قطع کنید.';

  @override
  String get chatAppsProblemOffline => 'آفلاین هستید. اتصال خود را بررسی کنید و دوباره تلاش کنید.';

  @override
  String get chatAppsIMessageSubtitle => 'از شماره تلفن خود به Omi پیام بدهید';

  @override
  String get chatAppsPrivateMemories => 'نگه‌داشتن خاطرات خصوصی در برنامه';

  @override
  String get chatAppsConnectTelegramTitle => 'اتصال Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'اجازه دهید Omi یک مرور یا بینش را اینجا برای شما بفرستد.';

  @override
  String get chatAppsTelegramWaiting => 'در انتظار ضربه شما روی شروع در Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'از برنامه‌هایی که هر روز استفاده می‌کنید با Omi صحبت کنید.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'متصل به‌عنوان $handle';
  }

  @override
  String get chatAppsProPerkSave => 'خاطرات را ذخیره و کارها را مستقیم از چت مدیریت کنید';

  @override
  String get chatAppsConnectIMessageTitle => 'برای اتصال به Omi پیام بدهید';

  @override
  String get chatAppsWaitingMessage => 'پیام را در پیام‌ها ارسال کنید. به‌محض دریافت توسط Omi، این صفحه به‌روز می‌شود.';

  @override
  String get chatAppsShowInApp => 'نمایش این چت‌ها در برنامه Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'کد جدید بگیرید و از پیام‌ها ارسال کنید.';

  @override
  String get chatAppsNoMessages => 'پیامی نیست';

  @override
  String get chatAppsHeroTitle => 'همان‌جا که چت می‌کنید با Omi چت کنید';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram، iMessage و بیشتر';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'کد تا $time دیگر منقضی می‌شود';
  }

  @override
  String get chatAppsNotConnectedMessage => 'اتصال این برنامه چت قطع شده است.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi فقط به شما پاسخ می‌دهد. هرگز اول پیام نمی‌دهد.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'با قطع اتصال، تاریخچه‌ای که Omi برای $app نگه می‌دارد حذف می‌شود.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'هر زمان در $app به Omi پیام بدهید.';
  }

  @override
  String get chatAppsTryAsking => 'این را بپرسید';

  @override
  String get chatAppsTelegramStepReturn => 'به اینجا برگردید. ما تأیید می‌کنیم که انجام شد.';

  @override
  String get chatAppsDoesFiles => 'فایل، عکس و پیام صوتی ارسال و دریافت می‌کند';

  @override
  String get chatAppsTryWeek => 'هفته‌ام را در سه خط خلاصه کن';

  @override
  String chatAppsChannelFooter(String app) {
    return 'چت‌های $app شما در $app می‌مانند. Omi همچنان می‌داند در این برنامه و دیگر برنامه‌های چت‌تان درباره چه صحبت کرده‌اید.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp به‌زودی می‌آید';

  @override
  String get chatAppsCodeExpiredTitle => 'این کد منقضی شد';

  @override
  String get chatAppsProblemUnavailable => 'برنامه‌های چت هنوز برای حساب شما در دسترس نیستند.';

  @override
  String get chatAppsWhatOmiDoes => 'کارهایی که Omi در برنامه‌های چت انجام می‌دهد';

  @override
  String get chatAppsVoiceNotes => 'پیام‌های صوتی';

  @override
  String get chatAppsNotAvailableYet => 'هنوز در دسترس نیست';

  @override
  String get chatAppsOpenMessagesAgain => 'باز کردن دوباره پیام‌ها';

  @override
  String chatAppsConnectedOn(String date) {
    return 'متصل‌شده در $date';
  }

  @override
  String get chatAppsWaitingTitle => 'در انتظار پیام شما';

  @override
  String get chatAppsEntryTitle => 'چت با Omi';

  @override
  String get chatAppsTelegramStepOpen => 'در پایین روی باز کردن Telegram ضربه بزنید';

  @override
  String get chatAppsShowInAppOn => 'روشن: در برنامه Omi به‌صورت چت فقط‌خواندنی نمایش داده می‌شوند.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'قطع اتصال $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'در چت خود با Omi روی شروع ضربه بزنید';

  @override
  String get chatAppsLocked => 'نیازمند Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'سلام Omi، کد پیوند $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'چت در $app';
  }

  @override
  String get chatAppsContactsApp => 'مخاطبین';

  @override
  String get chatAppsCodeNote => 'این کد فقط یک‌بار کار می‌کند و تا ۱۰ دقیقه دیگر منقضی می‌شود.';

  @override
  String get chatAppsMoreComing => 'برنامه‌های بیشتری در راه است.';

  @override
  String get chatAppsInTheMeantime => 'تا آن موقع';

  @override
  String get chatAppsGetNewCode => 'دریافت کد جدید';

  @override
  String get chatAppsNotifyMe => 'به من اطلاع بده';

  @override
  String get chatAppsPrefilled => 'از پیش پر شده';

  @override
  String chatAppsTextThisTo(String address) {
    return 'باز نشد؟ این را به $address پیامک کنید';
  }

  @override
  String get chatAppsLinkExpired => 'آن پیوند منقضی شد. برای دریافت پیوند جدید روی باز کردن Telegram ضربه بزنید.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'به: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return '«$task» به‌عنوان انجام‌شده علامت بخورد؟';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'وظیفهٔ «$task» حذف شود؟';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'آیا «$name» همان «$other» است؟';
  }

  @override
  String get reviewProposalMergeMemories => 'دو خاطرهٔ تکراری ادغام شوند؟';

  @override
  String get reviewProposalMemory => 'این خاطره به‌روزرسانی شود؟';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'خلاصهٔ «$name» به‌روزرسانی شود؟';
  }

  @override
  String get reviewProposalGeneric => 'این اصلاح پیشنهادی اعمال شود؟';

  @override
  String get reviewProposalApply => 'اعمال';

  @override
  String get reviewProposalSuggested => 'پیشنهادی';

  @override
  String get reviewQuestionOutOfDate => 'این پرسش دیگر به‌روز نیست، بنابراین چیزی تغییر نکرد.';

  @override
  String get reviewProposalConflict => 'این مورد پس از پیشنهاد Dream تغییر کرده است، بنابراین چیزی اعمال نشد.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count مورد',
      one: '۱ مورد',
      zero: 'هیچ موردی نیست',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'پیشنهادی';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'مشاهده همه طرح‌ها';

  @override
  String get paywallComparePlans => 'مشاهده طرح‌ها';

  @override
  String get paywallYourPlan => 'طرح شما';

  @override
  String get paywallNotNow => 'اکنون نه';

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
  String get firstCaptureOmi => 'من Omi دارم';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Omi خود را متصل کنید';

  @override
  String get firstCaptureConnectDescription =>
      'Omi خود را جفت کنید تا مکالمات شما را تمام روز و بدون نیاز به دست ضبط کند.';

  @override
  String get firstCaptureConnect => 'Omi من را متصل کن';

  @override
  String get firstCaptureNoDevice => 'هنوز Omi ندارم';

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
      'بررسی کنید که Omi شارژ داشته باشد و چراغش قرمز باشد. آن را نزدیک گوشی‌تان نگه دارید و دوباره تلاش کنید.';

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
  String get paywallOutlineHeadline => 'دیگر هیچ کلمه‌ای را از دست ندهید.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/سال',
        'other': '/ماه',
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
        'other': '/ماه',
      },
    );
    return '$days روز رایگان، سپس $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'تماس‌های تلفنی خود را با Omi ضبط کنید';

  @override
  String get paywallTrialHeadline => 'نحوه کارکرد دوره آزمایشی رایگان شما';

  @override
  String get paywallTrialSlideSummariesTitle => 'خلاصه‌های Unlimited، همیشه در دسترس با Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'هر مکالمه به یک خلاصه تمیز با مراحل بعدی تبدیل می‌شود تا چیزی از قلم نیفتد.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'رونویسی (ترنسکریپشن) بی‌نظیر';

  @override
  String get paywallTrialChipDetails => 'جزئیات بیشتری را ثبت می‌کند';

  @override
  String get paywallTrialChipSpeakers => 'سخنرانان را از هم تشخیص می‌دهد';

  @override
  String get paywallTrialChipNoise => 'در اتاق‌های پر سر و صدا کار می‌کند';

  @override
  String get paywallTrialChipAccents => 'لهجه‌ها را مدیریت می‌کند';

  @override
  String get paywallTrialChipJargon => 'اصطلاحات و نام‌های شما را می‌شناسد';

  @override
  String get paywallTrialSlideSpeakersTitle => 'نام سخنرانان، به صورت خودکار شناسایی می‌شوند';

  @override
  String get paywallTrialSlideAskTitle => '1,000 پرسش در ماه، درباره همه مکالمه‌ها';

  @override
  String get paywallTrialBubbleFollowUp => 'یک ایمیل پیگیری از این جلسه تهیه کنید.';

  @override
  String get paywallTrialBubbleConflicts => 'آیا با آنچه جان سه‌شنبه گفت، تضادی وجود دارد؟';

  @override
  String get paywallTrialBubbleBlockers => 'هر چیزی که ممکن است ما را کند کند، پیدا کنید.';

  @override
  String get paywallTrialSlideAppsTitle => 'با برنامه‌های مورد علاقه شما کار می‌کند';

  @override
  String get paywallTrialTodayTitle => 'امروز';

  @override
  String get paywallTrialTodayBody => 'همه چیز در Pro باز شده است.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days روز رایگان';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days روز Omi Pro، مهمان ما.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'در $days روز';
  }

  @override
  String get paywallTrialEndsBody => 'دوره آزمایشی به پایان می‌رسد. در صورت عدم لغو، هزینه از شما کسر خواهد شد.';

  @override
  String get paywallTrialFeatureModels => 'جدیدترین مدل‌های هوش مصنوعی';

  @override
  String get paywallTrialProofLabel => 'مردم چه می‌گویند';

  @override
  String get paywallTrialFeatureAsk => '1,000 پرسش از Omi در ماه';

  @override
  String get paywallTrialBilledMonthly => 'صورت‌حساب ماهانه';

  @override
  String get paywallTrialBilledYearly => 'صورت‌حساب سالانه';

  @override
  String paywallTrialCta(String price) {
    return 'شروع با $price';
  }

  @override
  String get paywallTrialCodeHint => 'کد Omi Pro دارید؟ آن را در صفحه بعد وارد کنید.';

  @override
  String get paywallTrialCancelNote => 'هر زمان خواستید لغو کنید. بدون کارمزد، بدون جریمه.';

  @override
  String get paywallMonthlyFallbackTitle => 'هنوز برای یک سال کامل آماده نیستید؟';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'به‌جای آن ماهانه شروع کنید. همان $days روز رایگان، سپس ماهی $price. هر زمان خواستید لغو کنید.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'ماهانه را رایگان امتحان کنید';

  @override
  String paywallTrialStarted(int days) {
    return 'دوره آزمایشی رایگان $days روزه Omi Pro شما آغاز شد.';
  }

  @override
  String get paywallCancelAnytime => 'هر زمان که بخواهید لغو کنید.';

  @override
  String get connectAnAgent => 'اتصال یک ایجنت';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'همگام‌سازی $amount صدا';
  }

  @override
  String get syncCardSyncingTitle => 'همگام‌سازی ضبط‌های شما';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'دریافت از Omi · $done / $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'آپلود · $done / $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount آماده همگام‌سازی';
  }

  @override
  String get syncDetailsTitle => 'جزئیات همگام‌سازی';

  @override
  String get syncDetailsRightNow => 'همین حالا';

  @override
  String get syncDetailsYourOmi => 'Omi شما';

  @override
  String get syncDetailsTransferSpeed => 'سرعت انتقال';

  @override
  String get syncDetailsWaitingOnOmi => 'در انتظار Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'در انتظار این گوشی';

  @override
  String get syncDetailsTranscribing => 'در حال تبدیل گفتار به متن';

  @override
  String get syncDetailsAudioFiles => 'فایل‌های صوتی';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'فایل‌های بارگذاری‌شده در انتظار نتیجه';

  @override
  String get syncDetailsCopy => 'کپی جزئیات برای پشتیبانی';

  @override
  String get chatAppsChannelPlanRequired => 'در Omi Pro در دسترس است';

  @override
  String chatAppsAtCapacity(String app) {
    return 'ظرفیت $app تکمیل است';
  }

  @override
  String get chatAppsJoinWaitlist => 'پیوستن به فهرست انتظار';

  @override
  String get chatAppsOnWaitlist => 'شما در فهرست انتظار هستید';

  @override
  String get chatAppsWaitlistJoined => 'شما در فهرست انتظار هستید. وقتی جا باز شود خبرتان می‌کنیم.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'همه چیز آماده است، $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'ناهار با سم که خرداد به لیسبون می‌رود. می‌خواهید تا جمعه ارائه را برای تیم بفرستید و سر راه خانه شیر بخرید.';

  @override
  String get onboardingActDemoTask1 => 'فرستادن ارائه برای تیم تا جمعه';

  @override
  String get onboardingActDemoTask2 => 'خریدن شیر سر راه خانه';

  @override
  String get onboardingActDemoTitle => 'ناهار با سم';

  @override
  String get onboardingActDictateBody => 'به روش خودتان بگویید. بقیه با Omi.';

  @override
  String get onboardingActDictateBodyOmi => 'فقط صحبت کنید. Omi گوش می‌دهد.';

  @override
  String get onboardingActDictateExample =>
      'همین الان با سم ناهار خوردم، خرداد به لیسبون می‌رود! یادم بینداز تا جمعه ارائه را برای تیم بفرستم و سر راه خانه شیر بخرم.';

  @override
  String get onboardingActDictateHint => 'وقتی تمام شد، روی تیک بزنید';

  @override
  String get onboardingActDictateTitle => 'از روزتان به Omi بگویید';

  @override
  String get onboardingActIntro => 'بیایید Omi را امتحان کنیم.';

  @override
  String get onboardingActJustNow => 'همین الان';

  @override
  String get onboardingActMicAllow => 'اجازهٔ میکروفون';

  @override
  String get onboardingActMicBody => 'تا Omi وقتی با او حرف می‌زنید صدایتان را بشنود.';

  @override
  String get onboardingActMicFallbackBody => 'Omi هنوز صدا نمی‌فرستد. فعلاً از گوشی خود استفاده کنید.';

  @override
  String get onboardingActMicTitle => 'Omi به میکروفون شما نیاز دارد';

  @override
  String get onboardingActNoAudioOmi => 'صدای Omi نمی‌آید. مطمئن شوید روشن و نزدیک است.';

  @override
  String get onboardingActNoAudioPhone => 'هنوز صدایتان نمی‌آید. کمی بلندتر صحبت کنید.';

  @override
  String get onboardingActNotesLabel => 'روز شما، خلاصه‌شده';

  @override
  String get onboardingActPhoneMic => 'میکروفون گوشی';

  @override
  String get onboardingActRateTitle => 'تا اینجا از Omi راضی هستید؟';

  @override
  String get onboardingActRemembers => 'Omi به خاطر می‌سپارد تا شما مجبور نباشید';

  @override
  String get onboardingActSavedToTasks => 'در کارهای شما ذخیره شد';

  @override
  String get onboardingActTasksLabel => 'Omi کارهای شما را پیدا کرد';

  @override
  String get onboardingActWriting => 'در حال خلاصه‌سازی…';

  @override
  String get onboardingActYourWords => 'این چیزی است که گفتید';

  @override
  String get onboardingConnectOmi => 'اتصال Omi';

  @override
  String get onboardingConnectTapToConnect => 'برای اتصال روی Omi خود ضربه بزنید.';

  @override
  String get waitingRoomTitle => 'برای شروع به یک Omi نیاز دارید';

  @override
  String get waitingRoomBody =>
      'یک آویز کوچک است که به گردن می‌اندازید. گفتگوهای شما را به خلاصه و وظیفه تبدیل می‌کند.';

  @override
  String get waitingRoomOrderedTitle => 'Omi شما در راه است';

  @override
  String get waitingRoomOrderedBody => 'وقتی رسید، به اینجا برگردید و آن را متصل کنید. حدود یک دقیقه طول می‌کشد.';

  @override
  String get waitingRoomArrived => 'Omi من رسید';

  @override
  String get waitingRoomStepOrdered => 'سفارش داده شد';

  @override
  String get waitingRoomTrackOrder => 'پیگیری سفارش';

  @override
  String get waitingRoomTrackOrderDetail => 'با ایمیلی که با آن سفارش داده‌اید وارد شوید';

  @override
  String get onboardingNoOmiYet => 'هنوز Omi ندارید؟';

  @override
  String get onboardingOmiNotOrdered => 'هنوز سفارش نداده‌ام';

  @override
  String get onboardingOmiOrdered => 'سفارش داده‌ام';

  @override
  String get onboardingPermissionTapToFix => 'برای رفع ضربه بزنید';

  @override
  String get onTheWayTitle => 'در راه';

  @override
  String get onTheWayAlmostReady => 'تقریباً آماده';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط',
      one: '۱ ضبط',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'هنوز فعالیتی نیست';

  @override
  String get activityNewSemantics => 'فعالیت، موارد جدید';

  @override
  String get activityLoadFailed => 'بارگیری همه فعالیت‌های شما ممکن نشد';

  @override
  String get activityNewItem => 'جدید';

  @override
  String get activityNeedsAttention => 'نیاز به توجه';

  @override
  String get activityRetryAll => 'تلاش دوباره برای همه';

  @override
  String get activityAttentionStorageUnknownTitle => 'امکان بررسی حافظه نیست';

  @override
  String get activityAttentionStorageSubtitle => 'ضبط‌ها متوقف شده‌اند';

  @override
  String get activityAttentionUploadStalledTitle => 'بارگذاری متوقف شده';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط در انتظار',
      one: '1 ضبط در انتظار',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'ایجاد دوباره یادداشت‌ها';

  @override
  String get attentionSummaryFailed => 'خلاصه‌سازی این گفتگو ممکن نشد';

  @override
  String get activityAttentionSemantics => 'فعالیت، نیاز به توجه';

  @override
  String connectAgentLastUsed(String time) {
    return 'آخرین استفاده: $time';
  }

  @override
  String get connectAgentDevelopers => 'کلیدهای MCP و API برای توسعه‌دهندگان';

  @override
  String get connectAgentLoadFailed => 'اتصال‌های شما بارگیری نشد.';

  @override
  String get connectAgentActionFailed => 'مشکلی پیش آمد. دوباره تلاش کنید.';

  @override
  String get connectChatGptTitle => 'اتصال ChatGPT';

  @override
  String get connectChatGptStepApprove => 'روی «اتصال» بزنید، سپس وارد Omi شوید';

  @override
  String get connectChatGptStepSend => 'پیامی را که برایتان نوشته‌ایم بفرستید';

  @override
  String get openChatGpt => 'باز کردن ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'روی تلفن و رایانه وصل است';

  @override
  String get tryAskingChatGpt => 'از ChatGPT بپرسید';

  @override
  String get tryAskingChatGptFooter => 'روی یکی بزنید تا ChatGPT با همان پرسش باز شود.';

  @override
  String get chatGptExampleMeetings => 'در جلسه‌های دیروز با چه چیزهایی موافقت کردم؟';

  @override
  String get chatGptExampleTasks => 'وظایف باز من در Omi را به یک برنامه برای این هفته تبدیل کن.';

  @override
  String get chatGptExampleGoals => 'Omi دربارهٔ اهداف من چه می‌داند؟';

  @override
  String get disconnectChatGpt => 'قطع اتصال ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'اتصال ChatGPT قطع شود؟';

  @override
  String get disconnectChatGptMessage => 'ChatGPT دیگر نمی‌تواند یادداشت‌ها، گفتگوها یا وظایف Omi شما را بخواند.';

  @override
  String connectAgentNamed(String name) {
    return 'اتصال $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'کلید «$name» ساخته شد';
  }

  @override
  String get connectAgentPrepareFailed => 'ساخت کلید ممکن نشد. اتصال خود را بررسی کنید و دوباره تلاش کنید.';

  @override
  String get copyPrompt => 'کپی پرامپت';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'کلید $name لغو شود؟';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name بلافاصله دسترسی به حافظهٔ Omi شما را از دست می‌دهد.';
  }

  @override
  String get reconnect => 'اتصال دوباره';

  @override
  String get chatGptNeedsReconnect => 'به دسترسی بیشتری نیاز دارد. برای رفع مشکل دوباره متصل شوید.';

  @override
  String get summaryNotSummarizedYet => 'هنوز خلاصه نشده است';

  @override
  String get summaryEmptyStateBody =>
      'Omi می‌تواند این گفتگو را به یک نمای کلی، نکات کلیدی و کارهای قابل انجام تبدیل کند.';

  @override
  String get summaryWithOmi => 'خلاصه‌سازی با Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'خلاصه‌سازی با $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'استفاده از الگوی دیگر';

  @override
  String get summaryFromTheTranscript => 'از رونوشت';

  @override
  String get summaryReadFullTranscript => 'خواندن رونوشت کامل';

  @override
  String get summarySheetTitle => 'خلاصه‌سازی با';

  @override
  String get summaryOmiTemplateSubtitle => 'نمای کلی، نکات کلیدی و کارهای قابل انجام';

  @override
  String get summaryYourTemplates => 'الگوهای شما';

  @override
  String get summarySuggestedTemplates => 'پیشنهادی برای این گفتگو';

  @override
  String get summaryBrowseTemplates => 'مرور الگوها';

  @override
  String get summaryCreateYourOwn => 'ساخت الگوی خودتان';

  @override
  String get summaryUseForNewConversations => 'این را پیش‌فرض من کن';

  @override
  String get summaryTemplatesLoadFailed => 'الگوهای شما بارگیری نشد. Omi همچنان کار می‌کند.';

  @override
  String get summaryNoTemplatesYet =>
      'هنوز هیچ الگویی اضافه نکرده‌اید. چند الگو را مرور کنید یا الگوی خودتان را بسازید.';

  @override
  String summarySummarizingWith(String name) {
    return 'در حال خلاصه‌سازی با $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name نتوانست کار را تمام کند';
  }

  @override
  String get summaryTemplateFailedBody => 'الگو برای این گفتگو خلاصه‌ای برنگرداند.';

  @override
  String get summaryWithOmiInstead => 'به‌جای آن با Omi خلاصه کنید';

  @override
  String get summaryBusyTitle => 'هنوز در حال پردازش';

  @override
  String get summaryBusyBody => 'Omi در حال حاضر روی این گفتگو کار می‌کند. خلاصه پس از اتمام اینجا نمایش داده می‌شود.';

  @override
  String get summaryTranscriptionPendingTitle => 'هنوز رونویسی نشده';

  @override
  String get summaryTranscriptionPendingBody => 'خلاصه پس از آماده شدن رونوشت نمایش داده می‌شود.';

  @override
  String get summaryCheckAgain => 'بررسی دوباره';

  @override
  String get summaryLimitTitle => 'به سقف خلاصه‌ها رسیدید';

  @override
  String get summaryLimitBody => 'در یک ساعت گذشته چندین خلاصه را دوباره ایجاد کرده‌اید. بعداً دوباره امتحان کنید.';

  @override
  String get summaryFailedTitle => 'خلاصه‌سازی انجام نشد';

  @override
  String get summaryProviderQuota => 'حساب ارائه‌دهندهٔ هوش مصنوعی خود را شارژ کنید یا سهمیهٔ آن را بررسی کنید.';

  @override
  String get summaryProviderRateLimit =>
      'ارائه‌دهندهٔ هوش مصنوعی شما نرخ درخواست‌ها را محدود کرده است. بعداً دوباره تلاش کنید.';

  @override
  String get summaryProviderInvalidKey => 'کلید API ارائه‌دهندهٔ هوش مصنوعی خود را در تنظیمات به‌روزرسانی کنید.';

  @override
  String get summaryFailedBody => 'هنگام خلاصه‌سازی این گفتگو مشکلی پیش آمد.';

  @override
  String get noContentToDisplay => 'محتوایی برای نمایش نیست';

  @override
  String get processingTakingLonger => 'هنوز در حال انجام است — بیشتر از حد معمول طول می‌کشد.';

  @override
  String get onDeviceAtCapTitle => 'به سقف این ماه رسیده‌اید';

  @override
  String get onDeviceAtCapBody => 'Omi همچنان در حال ضبط است. انتخاب کنید بقیهٔ این ماه چطور رونویسی شود.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'مصرف شما در $date بازنشانی می‌شود.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'رونویسی روی همین گوشی';

  @override
  String get onDeviceIncluded => 'شامل';

  @override
  String get onDeviceOptionChargingBody => 'هنگام شارژ شدن گوشی اجرا می‌شود.';

  @override
  String get onDeviceUpgradeBody => 'برای تفکیک گویندگان و دقت بیشتر به Omi Pro ارتقا دهید';

  @override
  String get onDeviceAtCapFooter => 'در هر صورت چیزی از دست نمی‌رود. می‌توانید این را در تنظیمات › رونویسی تغییر دهید.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'مرحلهٔ $step از $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi یک‌بار مدل گفتار را دانلود می‌کند. بعد از آن ضبط‌های شما همین‌جا به متن تبدیل می‌شوند، بدون اینکه در مصرف شما حساب شوند.';

  @override
  String get onDeviceSpeechModel => 'مدل گفتار';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'در حال دانلود با Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'در حال دانلود · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'حدود $time باقی مانده';
  }

  @override
  String get onDeviceWaitingForWifi => 'در انتظار Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'دانلود کامل نشد';

  @override
  String get onDeviceModelNotDownloaded => 'دانلود نشده';

  @override
  String onDeviceModelInstalled(String size) {
    return 'نصب‌شده · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'هنوز روی این گوشی در دسترس نیست';

  @override
  String get onDeviceSetupKeepRecording => 'در حین دانلود به ضبط ادامه دهید. هیچ چیز منتظر آن نمی‌ماند.';

  @override
  String get onDeviceSetupAudioStays => 'صدا تا زمان رونویسی روی گوشی شما می‌ماند.';

  @override
  String get onDeviceWifiOnly => 'دانلود فقط با Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'دانلود مدل گفتار';

  @override
  String get onDeviceScheduleTitle => 'زمان رونویسی';

  @override
  String get onDeviceScheduleHeadline => 'Omi چه زمانی رونویسی کند؟';

  @override
  String get onDeviceScheduleBody => 'هر زمان می‌توانید این را تغییر دهید.';

  @override
  String get onDeviceScheduleCharging => 'هنگام شارژ';

  @override
  String get onDeviceScheduleChargingBody => 'رونوشت‌ها پس از وصل‌کردن شارژر، معمولاً در طول شب، نمایش داده می‌شوند.';

  @override
  String get onDeviceBatteryAlmostNone => 'باتری: تقریباً هیچ';

  @override
  String get onDeviceScheduleHours => 'هر چند ساعت یک بار';

  @override
  String get onDeviceScheduleHoursBody =>
      'با باتری در نوبت‌های کوتاه عقب‌ماندگی را جبران می‌کند، پس رونوشت‌ها به‌ندرت بیش از چند ساعت عقب می‌مانند.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'باتری: حدود $percent% در روز';
  }

  @override
  String get onDeviceScheduleLive => 'همزمان با صحبت';

  @override
  String get onDeviceScheduleLiveBody => 'تا وقتی Omi باز است، مرتب رونویسی می‌کند.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'باتری: حدود $percent% به ازای هر ساعت گفت‌وگو';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration در انتظار رونویسی';
  }

  @override
  String get onDeviceQueueChargingBody => 'پس از وصل‌کردن گوشی به شارژر آماده می‌شوند. ضبط به‌طور عادی ادامه دارد.';

  @override
  String get onDeviceQueueHoursBody => 'Omi هر چند ساعت یک بار عقب‌ماندگی را جبران می‌کند. ضبط به‌طور عادی ادامه دارد.';

  @override
  String get onDeviceQueueLowBatteryBody => 'به‌دلیل کم بودن باتری در انتظار شارژر است. ضبط به‌طور عادی ادامه دارد.';

  @override
  String get onDeviceTranscribeNow => 'رونویسی همین حالا';

  @override
  String get onDeviceUsesBattery => 'باتری مصرف می‌کند';

  @override
  String get onDeviceTranscribing => 'در حال رونویسی…';

  @override
  String get onDeviceWaitingForCharger => 'در انتظار شارژر';

  @override
  String get onDeviceWaitingToTranscribe => 'در انتظار رونویسی';

  @override
  String get onDeviceWaitingForSetup => 'ذخیره شد، در انتظار راه‌اندازی';

  @override
  String get onDeviceTranscribedOnIphone => 'رونویسی‌شده روی همین iPhone';

  @override
  String get onDeviceTranscribedOnPhone => 'رونویسی‌شده روی همین گوشی';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'رونویسی و خلاصه‌شده روی همین iPhone';

  @override
  String get onDeviceSummarizedByCloud => 'خلاصه‌شده توسط Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'چرا این کار روی گوشی شما انجام شد';

  @override
  String get onDeviceWhyLiveHoursUsed => 'به سقف این ماه رسیدید، بنابراین Omi این را روی گوشی شما رونویسی کرد.';

  @override
  String get onDeviceWhySavingLiveHours => 'رونویسی روی این گوشی را انتخاب کردید تا مصرف ذخیره شود.';

  @override
  String get onDeviceWhySummaryOnPhone => 'خلاصه هم روی همین iPhone نوشته شد.';

  @override
  String get onDeviceWhyNoSummary => 'خلاصه‌ای وجود ندارد چون خلاصه‌سازی برای متن‌های پیاده‌شده روی دستگاه خاموش است.';

  @override
  String get onDeviceWhyCloudTitle => 'چرا Omi Cloud این خلاصه را نوشت';

  @override
  String get onDeviceWhyCloudIphone =>
      'این iPhone به‌تنهایی نمی‌تواند خلاصه بنویسد (برای این کار iPhone 15 Pro یا جدیدتر لازم است). رونوشت روی گوشی شما ساخته شد و فقط متن آن برای خلاصه‌سازی به Omi ارسال شد. در مصرف شما حساب نمی‌شود.';

  @override
  String get onDeviceWhyCloudPhone =>
      'این گوشی به‌تنهایی نمی‌تواند خلاصه بنویسد. رونوشت روی گوشی شما ساخته شد و فقط متن آن برای خلاصه‌سازی به Omi ارسال شد. در مصرف شما حساب نمی‌شود.';

  @override
  String get onDeviceRedoWithCloud => 'انجام دوباره با Omi Cloud';

  @override
  String get onDeviceRedoHint => 'برای تفکیک گویندگان و دقت بیشتر به Omi Pro ارتقا دهید';

  @override
  String get onDeviceKeepEverything => 'برای متن‌های پیاده‌شده روی دستگاه خلاصه نساز';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'برای متن‌های پیاده‌شده روی دستگاه خلاصهٔ خودکار ساخته نمی‌شود. Omi همچنان ممکن است هنگام پیاده‌سازی زنده و همگام‌سازی ابری صدا دریافت کند و هنگام گفت‌وگو، ویرایش یا پس از خاموش کردن این گزینه متن دریافت کند.';

  @override
  String get onDeviceAfterLiveHours => 'وقتی به سقف خود می‌رسید';

  @override
  String get onDeviceWhen => 'زمان';

  @override
  String get onDeviceSummaries => 'خلاصه‌ها';

  @override
  String get onDeviceSummariesOnIphone => 'روی همین iPhone';

  @override
  String get onDeviceSummariesCloud => 'توسط Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'همیشه روی این گوشی رونویسی کن';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'مصرف را ذخیره می‌کند. بدون برچسب گوینده.';

  @override
  String get onDeviceOnThisPhone => 'روی همین گوشی';

  @override
  String get onDeviceAudioWaiting => 'صدای در انتظار روی گوشی';

  @override
  String get onDeviceRemoveModel => 'حذف مدل گفتار';

  @override
  String get onDeviceRemoveModelTitle => 'مدل گفتار حذف شود؟';

  @override
  String get onDeviceRemoveModelMessage =>
      'ضبط‌ها روی این گوشی می‌مانند تا دوباره آن را دانلود کنید یا مصرف شما بازنشانی شود.';

  @override
  String get onDeviceRemove => 'حذف';

  @override
  String get onDeviceFinishSetupTitle => 'برای دیدن رونوشت‌ها راه‌اندازی را تمام کنید';

  @override
  String get onDeviceFinishSetupBody =>
      'به سقف این ماه رسیده‌اید. Omi همچنان صدا را روی گوشی شما ضبط و ذخیره می‌کند. مدل گفتار را دانلود کنید تا عقب‌ماندگی را جبران کند.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'دانلود $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'این گوشی هنوز نمی‌تواند مدل گفتار را اجرا کند. صدا ذخیره می‌ماند تا مصرف شما بازنشانی شود یا ارتقا دهید.';

  @override
  String get onDeviceEntrySubtitle => 'وقتی به سقف رسیدید، روی این گوشی رونویسی کنید';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% استفاده شده · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% استفاده شده · حدود $hours ساعت ضبط باقی مانده · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'استفادهٔ بیشتر بگیرید';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'آماده‌سازی گفتار · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'ضبط، $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · در انتظار پیاده سازی';
  }

  @override
  String get heldAudioLiveTitle => 'پیاده سازی ابری متوقف شد';

  @override
  String get heldAudioLiveBody => 'به سقف این ماه رسیده اید. Omi به ضبط ادامه می دهد.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes دقیقه از زمان رسیدن به سقف ضبط شده';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration در انتظار';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration در انتظار رونویسی';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'و $count مورد دیگر',
      one: 'و 1 مورد دیگر',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'در حال رونویسی ضبط‌های منتظر شما';

  @override
  String get processingPaused => 'پردازش متوقف شد. به سقف این ماه رسیده‌اید.';

  @override
  String get processingStored => 'ضبط‌های شما برای بعد ذخیره می‌مانند.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration، $percent% از زمان این ماه.';
  }

  @override
  String get processingNewestFirst =>
      'جدیدترین ضبط‌ها را ابتدا تا حد سهم باقی‌مانده پردازش می‌کنیم. بقیه در انتظار می‌مانند.';

  @override
  String get processingProgress => 'در حال پردازش ضبط‌های منتظر شما…';

  @override
  String get waitingForTranscriptionAllowance => 'در انتظار سهمیهٔ رونویسی صوت';

  @override
  String get processingDeferred => 'در انتظار پردازش';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگو در انتظار',
      one: '۱ گفتگو در انتظار',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return '$saved از $total صدا ذخیره شد';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi همچنان در حال ضبط است';

  @override
  String get episodeNow => 'اکنون';

  @override
  String episodeLiveFor(String duration) {
    return 'زنده · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count لحظه',
      one: '۱ لحظه',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'لحظه‌ها';

  @override
  String get episodeFollowUps => 'پیگیری‌ها';

  @override
  String get episodeOpenTranscript => 'باز کردن پی‌نوشت';

  @override
  String get episodeSoFar => 'تا اینجا';

  @override
  String get episodeUpdatedJustNow => 'همین حالا به‌روز شد · یادداشت کامل در پایان';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return '$minutes دقیقه پیش به‌روز شد · یادداشت کامل در پایان';
  }

  @override
  String get episodeNotesUnavailable => 'یادداشت‌های زنده به‌روز نمی‌شوند. فعلاً متن پیاده‌شده را ببینید.';

  @override
  String episodeCaptureFor(String duration) {
    return 'در حال ضبط · $duration';
  }

  @override
  String get episodePrevious => 'قسمت قبلی';

  @override
  String captureChunksPending(int pending) {
    return 'قطعه‌های در انتظار: $pending';
  }

  @override
  String get episodeNotesSoon => 'یادداشت‌ها پس از چند دقیقهٔ اول گفت‌وگو نمایش داده می‌شوند.';

  @override
  String get episodeWrapUpNow => 'اکنون جمع‌بندی کن';

  @override
  String get episodeWrapsUpHint => 'وقتی سراغ کار دیگری بروید، Omi این را جمع‌بندی می‌کند';

  @override
  String episodeTaskCaptured(String text) {
    return 'کار ثبت شد: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'یادآوری ثبت شد: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'کار ذخیره شد: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'در حال افزودن $duration از Omi شما';
  }

  @override
  String get episodeListeningNow => 'در حال گوش دادن';

  @override
  String get deviceHeardToday => 'شنیده‌شده امروز';

  @override
  String get deviceToSync => 'در انتظار همگام‌سازی';

  @override
  String get deviceRightNow => 'همین حالا';

  @override
  String deviceLiveEpisode(String duration) {
    return 'بخش زنده · $duration';
  }

  @override
  String get deviceCatchingUp => 'در حال همگام شدن';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done از $total دقیقه';
  }

  @override
  String get deviceControls => 'کنترل‌ها';

  @override
  String homeBackgroundLine(String items) {
    return 'همچنین: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'دکمه Omi را فشار دهید';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'یک فشار کوتاه. سپس هر چیزی بپرسید.';

  @override
  String get deviceOnboardingAskNowTitle => 'سؤال خود را بپرسید';

  @override
  String get deviceOnboardingAskNowSubtitle => 'بلند بگویید. Omi گوش می‌دهد.';

  @override
  String get deviceOnboardingPressAgainHint => 'تمام شد؟ برای ارسال دوباره دکمه را فشار دهید.';

  @override
  String trialUpsellTitle(int days) {
    return 'Omi Pro را $days روز رایگان امتحان کنید';
  }

  @override
  String get trialUpsellCardNote => 'برای شروع یک کارت اضافه کنید. امروز چیزی پرداخت نمی‌کنید.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'بعد از $days روز طرح پولی شما با قیمت زیر شروع می‌شود، مگر اینکه قبل از آن لغو کنید. لغو از تنظیمات، سپس طرح و استفاده.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'دریافت آزمایشی $days روزه';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'آزمایش رایگان $days روزه را شروع کنید';
  }

  @override
  String get pairingPowerOnTitle => 'Omi خود را روشن کنید';

  @override
  String get pairingPowerOnSubtitle => 'یک بار دکمه را فشار دهید و نزدیک گوشی نگه دارید.';

  @override
  String get walkthroughBackgroundRecordingNote => 'همین. Omi به ضبط مکالمات شما در پس‌زمینه ادامه می‌دهد.';

  @override
  String get noThanks => 'نه، ممنون';

  @override
  String get recapInTheBackground => 'در پس‌زمینه';

  @override
  String retentionOfferAccept(int percent) {
    return 'با $percent% تخفیف بمانید';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'بمانید و ماهانه $price بپردازید، برای $months ماه آینده.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'انجام شد. $percent% تخفیف برای $months ماه آینده.';
  }

  @override
  String get othersSpeakerLabel => 'دیگران';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'انجام شد';

  @override
  String get openLoopAnswerRemind => 'بعدً یادآوری کن';

  @override
  String get openLoopAnswerDrop => 'رهاش کن';

  @override
  String get syncRejectionInvalidDate => 'تاریخ ضبط نامعتبر';

  @override
  String get syncDeleteKeptUploading => 'برخی بخش‌ها هنوز در حال بارگذاری هستند و نگه داشته شدند';

  @override
  String get syncRejectionServer => 'سرور رد کرد';

  @override
  String get syncRejectionTooLarge => 'بیش از حد بزرگ';

  @override
  String get syncCardUploadsPaused => 'بارگذاری لحظه‌ای متوقف شد. به‌طور خودکار ادامه می‌یابد.';

  @override
  String episodeContinues(Object title) {
    return 'ادامه «$title»';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· از $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'یادداشت‌ها با رسیدن پی‌نوشت نهایی شروع می‌شوند.';

  @override
  String livePreviewBehind(Object duration) {
    return 'پی‌نوشت نهایی حدود $duration عقب است';
  }

  @override
  String get livePreviewCatchingUp => 'پی‌نوشت نهایی در حال رسیدن است';

  @override
  String get livePreviewNoEngineBody => 'حرف‌هایت یک تا دو دقیقه بعد از گفتن اینجا ظاهر می‌شود.';

  @override
  String get livePreviewOnPhoneDivider => 'همین الان، روی این تلفن';

  @override
  String get livePreviewTurnOnLiveText => 'روشن کردن متن زنده';

  @override
  String get onTheWayUploadsByItself => 'خودش بارگذاری می‌کند. با رسیدن آن‌ها، گفتگوها تکمیل می‌شوند.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'وقتی دوباره آنلاین باشید، خودش بارگذاری می‌کند. با رسیدن آن‌ها، گفتگوها تکمیل می‌شوند.';

  @override
  String get onTheWayDayUploading => 'درحال بارگذاری';

  @override
  String get onTheWayDayNext => 'بعدی';

  @override
  String get onTheWayDayQueued => 'در صف';

  @override
  String get onTheWayNoDate => 'بدون تاریخ';

  @override
  String get onTheWayFootnote =>
      'ضبط‌هایی که موفق نمی‌شوند، در پس‌زمینه دوباره تلاش می‌شوند. هر آنچه نتوانیم رونویسی کنیم، به‌طور خودکار به ما گزارش داده می‌شود.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count ضبط هنوز بارگذاری نشده‌اند. اگر اکنون حذف کنید، از دست می‌روند — برای پایان بارگذاری، برنامه را باز نگه دارید.',
      one:
          'یک ضبط هنوز بارگذاری نشده است. اگر اکنون حذف کنید، از دست می‌رود — برای پایان بارگذاری، برنامه را باز نگه دارید.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'پیش از رفتن، ببینید چه اتفاقی برای داده‌هایتان می‌افتد.';

  @override
  String get deletePauseConfirmation => 'Omi متوقف شده است. هر زمان خواستید ضبط را از سر بگیرید.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط هنوز در حال پردازش هستند. این ضبط‌ها به مدت ',
      one: '۱ ضبط هنوز در حال پردازش است. این ضبط به مدت ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days روز.',
      one: '۱ روز.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'خاطرات و گفتگوهای شما پس از $days روز پاک می‌شوند.',
      one: 'خاطرات و گفتگوهای شما پس از ۱ روز پاک می‌شوند.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'برنامه‌ها و یکپارچه‌سازی‌های شما فوراً قطع می‌شوند.';

  @override
  String get deleteSubscriptionImmediately => 'اشتراک شما فوراً لغو می‌شود.';

  @override
  String get deleteRestoreTitle => 'حساب شما در انتظار حذف است';

  @override
  String get deleteRestoreSubtitle => 'نظرتان عوض شد؟ پیش از پاک شدن حساب، آن را بازیابی کنید.';

  @override
  String get deleteRestoreKeepData => 'خاطرات و گفتگوهای خود را بازیابی کنید.';

  @override
  String get deleteRestoreBillingNotice =>
      'اشتراک شما همچنان لغوشده می‌ماند. پس از بازیابی، برنامه‌ها و یکپارچه‌سازی‌ها را دوباره وصل کنید.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'برای بازیابی حساب خود $days روز باقی مانده است.',
      one: 'برای بازیابی حساب خود ۱ روز باقی مانده است.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'بازیابی حساب من';

  @override
  String get deleteFinishButton => 'پایان حذف';

  @override
  String get deleteFinishNowButton => 'همین حالا حسابم را پاک کن';

  @override
  String get deleteFinishNowWarning =>
      'با این کار مهلت بازیابی پایان می‌یابد. حساب شما و ضبط‌های آن برای همیشه پاک خواهند شد.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'برای بازیابی حساب خود کمتر از یک روز باقی مانده است.';

  @override
  String get deleteFinishNowTitle => 'حساب خود را حذف می‌کنید؟';

  @override
  String get syncHealthAlerts => 'هشدارهای سلامت همگام‌سازی';

  @override
  String get syncHealthAlertsDescription => 'اگر Omi بیش از یک روز ضبط‌ها را همگام‌سازی نکرده باشد هشدار بده';

  @override
  String get syncStallAlertTitle => 'Omi همگام‌سازی نمی‌شود';

  @override
  String syncStallAlertBody(int hours) {
    return 'بیش از $hours ساعت هیچ ضبطی از Omi شما همگام‌سازی نشده است. برای بررسی اتصال دستگاهتان Omi را باز کنید.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi همگام‌سازی نمی‌شود';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'بیش از $hours ساعت هیچ ضبطی همگام‌سازی نشده است';
  }

  @override
  String get yearlySwitchTitle => 'تغییر به سالانه';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'سالانه $amount صرفه‌جویی کنید';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'با پرداخت سالانه، $amount در سال صرفه‌جویی کنید';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'سالانه: ماهی $monthly در سال اول';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'پرداخت سالانه: $price برای سال اول، سپس سالانه $yearly';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'همان طرح، سالی یک بار پرداخت';

  @override
  String get yearlySwitchPlanLabel => 'طرح';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan، سالانه $price';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'سال اول';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return 'ماهی $monthly، سالانه $price';
  }

  @override
  String get yearlySwitchDueToday => 'قابل پرداخت امروز';

  @override
  String get yearlySwitchRenews => 'تمدید';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date با $price';
  }

  @override
  String get yearlySwitchCreditNote => 'شامل اعتبار باقی‌ماندهٔ این ماه است.';

  @override
  String get yearlySwitchDeclined => 'پرداخت رد شد. همچنان ماهانه پرداخت می‌کنید.';

  @override
  String get yearlySwitchFailed => 'تغییر انجام نشد. همچنان ماهانه پرداخت می‌کنید.';

  @override
  String get yearlySwitchPreviewFailed => 'قیمت بارگیری نشد.';

  @override
  String get yearlySwitchUnavailable => 'پرداخت سالانه اکنون برای طرح شما در دسترس نیست.';

  @override
  String get yearlySwitchDoneTitle => 'اکنون سالانه پرداخت می‌کنید';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'امروز $amount کسر شد. تمدید در $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'پیام را در $app ارسال کنید. به‌محض دریافت توسط Omi، این صفحه به‌روز می‌شود.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'کد جدید بگیرید و از $app ارسال کنید.';
  }

  @override
  String get episodeWritingNotes => 'در حال نوشتن یادداشت‌ها…';

  @override
  String get homeStepTranscribing => 'در حال رونویسی…';

  @override
  String get episodeWritingNotesDetail => 'اول متن را کامل می‌کنیم. می‌توانید این صفحه را ترک کنید.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'تا $time · یادداشت‌های کامل در پایان';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'رونویسی تا $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration ذخیره شد';
  }

  @override
  String get liveAudioSavedDetail => 'گویندگان و متن نهایی هنگام بارگذاری اینجا نمایش داده می‌شوند.';

  @override
  String get searchNoiseFilter => 'کلیپ‌های کوتاه';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگو',
      one: '۱ گفتگو',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count مورد',
      one: '۱ مورد',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'نمایش همه ($count)';
  }

  @override
  String get reviewChangeSeeEvidence => 'مشاهده شواهد';

  @override
  String get reviewChangeViewTask => 'مشاهده کار';

  @override
  String get dreamReportShadowBanner =>
      'حالت پیش‌نمایش: Dream نشان می‌دهد چه چیزی را تغییر می‌داد، اما هنوز چیزی در حساب شما تغییر نمی‌کند.';

  @override
  String dreamReportStats(int records, int tokens) {
    return '$records مورد خوانده شد · $tokens توکن';
  }

  @override
  String get dreamReportFeedback => 'به تیم Omi گزارش شد';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count از $limit اجرا امروز';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count تغییر در انتظار',
      one: '۱ تغییر در انتظار',
      zero: 'تغییری در انتظار نیست',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count تغییر قدیمی‌تر نادیده گرفته شد',
      one: '۱ تغییر قدیمی‌تر نادیده گرفته شد',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گزارش به دلیل حریم خصوصی نگه داشته شد',
      one: '۱ گزارش به دلیل حریم خصوصی نگه داشته شد',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → گوشی';

  @override
  String get syncStepLabelUpload => 'آپلود';

  @override
  String get syncStepLabelTranscribe => 'رونویسی';

  @override
  String get syncDetailsForSupport => 'برای پشتیبانی';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'همان‌طور که حرف می‌زنی روی گوشی‌ات نوشته می‌شود. یادداشت‌های کامل همراه با پی‌نوشت نهایی می‌رسند.';

  @override
  String get episodeOnThisPhone => 'روی این گوشی';

  @override
  String get livePreviewNoEngineTitle => 'با امنیت ضبط می‌کند';

  @override
  String get onTheWayDetailsForSupport => 'جزئیات برای پشتیبانی';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count کلیپ کوتاه مخفی شده‌اند',
      one: '۱ کلیپ کوتاه مخفی شده',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'نمایش';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'مخفی‌کردن $count کلیپ کوتاه',
      one: 'مخفی‌کردن ۱ کلیپ کوتاه',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'اعمال به کل ضبط';

  @override
  String get speakerSelectionChanged => 'گوینده تغییر کرده است. خط‌ها را دوباره انتخاب کنید.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'ضبط خیلی بزرگ است. خط‌های کمتری از یک گفتگو انتخاب کنید.',
        'partial': 'بعضی خط‌ها ذخیره شدند. خط‌های باقی‌مانده را انتخاب و دوباره تلاش کنید.',
        'other': 'بعضی خط‌ها ذخیره شدند. خط‌های باقی‌مانده را انتخاب و دوباره تلاش کنید.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'نام $count خط فقط در گفتگوهای موجود تغییر کرد.',
      one: 'نام 1 خط فقط در گفتگوهای موجود تغییر کرد.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'خطوط دیگر این صدا (پوشش ضبط تأیید نشده)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'در حال اتمام…';

  @override
  String get buildAndShareApp => 'اپلیکیشن سفارشی خود را بسازید و اشتراک‌گذاری کنید';

  @override
  String get membersAndCounting => '8000+ اعضا و افزایش.';

  @override
  String get privacyIntro =>
      'در Omi، ما متعهد به حفاظت از حریم خصوصی شما هستیم. این صفحه به شما اجازه می‌دهد که کنترل کنید داده‌های شما چگونه ذخیره و استفاده می‌شوند.';

  @override
  String get dataProtectionDesc =>
      'داده‌های شما به‌طور پیش‌فرض با رمزگذاری قوی ایمن هستند. تنظیمات و گزینه‌های حریم خصوصی آینده خود را مرور کنید.';

  @override
  String get transcriptionConfig => 'پیکربندی ارائه‌دهنده STT';

  @override
  String get importDataConfig => 'وارد کردن داده‌ها از منابع دیگر';

  @override
  String get understandingSubtitle => 'کلمات درک‌شده از گفتگوهای شما.';

  @override
  String get rememberingSubtitle => 'واقعیات و جزئیات یادآوری‌شده برای شما.';

  @override
  String get debugLogsDesc => 'کمک به تشخیص مشکلات';

  @override
  String get deleteKnowledgeGraphMessage =>
      'این کار تمام داده‌های گراف دانش مشتق‌شده (گره‌ها و اتصالات) را حذف خواهد کرد. یادداشت‌های اصلی شما امن باقی خواهند ماند. گراف در طول زمان یا در درخواست بعدی بازسازی خواهد شد.';

  @override
  String get deleteKnowledgeGraphDesc => 'تمام گره‌ها و اتصالات را پاک کنید';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'هنگامی که مدل ما بهبود می‌یابد، می‌توانیم نتایج رونویسی بهتری برای ضبط‌های شما ارائه دهیم.';

  @override
  String get bestInClassTranscription => 'بهترین کلاس رونویسی بدون راه‌اندازی';

  @override
  String get optimizedForConversation => 'برای گفتگو بهینه‌سازی شده';

  @override
  String get highAccuracy => 'دقت بالا';

  @override
  String get privacyFirst => 'حریم خصوصی اول';

  @override
  String get keepGoing => 'ادامه دهید، خیلی خوب انجام می‌دهید';

  @override
  String get personalGrowthJourney => 'سفر رشد شخصی شما با هوش مصنوعی که به هر کلمه شما گوش می‌دهد.';

  @override
  String get memoryAllowUse => 'اجازه استفاده';

  @override
  String get memoryDontUse => 'استفاده نکن';

  @override
  String get alwaysInContext => 'همیشه در زمینه';

  @override
  String get firmwareBatteryAbove15 => 'شارژ باتری بالای 15 درصد';

  @override
  String get configureSttProvider => 'ارائه‌دهنده تبدیل گفتار به متن را پیکربندی کنید';

  @override
  String get clearAllNodesAndConnections => 'پاک کردن تمام گره‌ها و اتصالات';

  @override
  String get welcomeToOmiDescription =>
      'خوش‌آمدید به Omi! دستیار هوش مصنوعی شما آماده‌است تا در گفتگوها، وظایف و بسیاری مورد دیگر به شما کمک کند.';

  @override
  String get conversationsProcessedAutomatically => 'گفتگوها به‌طور خودکار پردازش می‌شوند';

  @override
  String get getInsightsInstantly => 'بلافاصله بینش‌ها و خلاصه‌ها را دریافت کنید';

  @override
  String get dailyScoreDescription => 'امتیازی برای کمک به شما\nدر تمرکز بر اجرا.';

  @override
  String get startConversation => 'یک گفتگو شروع کنید و بگذارید جادو شروع شود';

  @override
  String get wearableAiCompanion => 'دستیار هوش مصنوعی قابل پوشیدن';

  @override
  String get organizeAndControlMemories => 'تنظیم و کنترل یادآوری‌های خود';

  @override
  String get setAllMemoriesToPrivate => 'تنظیم تمام یادآوری‌ها به حالت خصوصی';

  @override
  String get setAllMemoriesToPublic => 'تنظیم تمام یادآوری‌ها به حالت عمومی';

  @override
  String get selectPreferredLanguageForBestExperience => 'زبان ترجیحی خود را برای بهترین تجربه Omi انتخاب کنید';

  @override
  String get enableFeaturesForBestExperience => 'ویژگی‌ها را برای بهترین تجربه Omi بر روی دستگاه خود فعال کنید.';

  @override
  String get deliveryTimeDescription => 'زمان دریافت خلاصه روزانه خود';

  @override
  String get configureSTTProvider => 'پیکربندی ارائه‌دهنده STT';

  @override
  String get setConversationEndDescription => 'تنظیم زمان خودکار پایان گفتگوها';

  @override
  String get clearNodesDescription => 'تمام گره‌ها و اتصالات را پاک کنید';

  @override
  String get deleteKnowledgeGraphWarning =>
      'این تمام داده‌های نمودار دانش مشتق‌شده را حذف می‌کند. خاطرات اصلی شما ایمن می‌مانند.';

  @override
  String get createAndShareYourApp => 'برنامه خود را ایجاد و اشتراک کنید';

  @override
  String get e2eeDescription =>
      'رمزگذاری از سر به سر استاندارد طلایی برای حریم‌خصوصی است. هنگامی که فعال باشد، داده‌های شما قبل از ارسال به سرورهای ما در دستگاه شما رمزگذاری می‌شوند. این بدان معناست که هیچ کس، حتی Omi، نمی‌تواند محتوای شما را دسترسی کند.';

  @override
  String get secureEncryptionDescription =>
      'داده‌های شما با کلیدی منحصر به فرد برای شما در سرورهای ما، میزبان‌شده در Google Cloud، رمزگذاری می‌شوند. این بدان معناست که محتوای خام شما برای هیچ کس، از جمله کارکنان Omi یا Google، مستقیماً از پایگاه داده قابل دسترسی نیست.';

  @override
  String get e2eeCardDescription =>
      'برای حداکثر امنیت فعال کنید جایی که فقط شما می‌توانید داده‌های خود را دسترسی کنید. برای اطلاعات بیشتر لمس کنید.';

  @override
  String get yourOmiUnleashed => 'Omi شما، آزاد شده. بی‌محدود بروید برای امکانات بی‌پایان.';

  @override
  String get privacyIntroText =>
      'در Omi، ما حریم خصوصی شما را بسیار جدی می‌گیریم. ما می‌خواهیم در مورد داده‌هایی که جمع‌آوری می‌کنیم و نحوه استفاده از آن برای بهبود محصول خود برای شما شفاف باشیم. در اینجا آنچه باید بدانید:';

  @override
  String get commitmentText =>
      'ما متعهد هستیم داده‌هایی که جمع‌آوری می‌کنیم را تنها برای بهتر کردن Omi برای شما استفاده کنیم. حریم خصوصی و اعتماد شما برای ما بسیار اهمیت دارند.';

  @override
  String get thankYouText =>
      'از اینکه کاربر ارزشمندی از Omi هستید تشکر می‌کنیم. اگر سؤالات یا نگرانی‌ای دارید، لطفا با ما تماس بگیرید team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'این تمام داده‌های نمودار دانش مشتق‌شده (گره‌ها و اتصالات) را حذف خواهد کرد. یادآوری‌های اصلی شما ایمن خواهند ماند. نمودار در طول زمان یا بعد از درخواست بعدی بازسازی خواهد شد.';

  @override
  String get howPeopleWorks =>
      'بعد از اینکه یک فرد ایجاد شود، می‌توانید به رونویس مکالمه بروید و بخش‌های مرتبط با آن‌ها را تعیین کنید، به این ترتیب Omi می‌تواند صوت آن‌ها را نیز تشخیص دهد!';

  @override
  String get buildAndShareYourCustomApp => 'برنامه سفارشی خود را بسازید و به اشتراک بگذارید';

  @override
  String get onboardingChooseYourPreference => 'ترجیح خود را انتخاب کنید';

  @override
  String get onboardingGrantRequiredAccess => 'دسترسی مورد نیاز را اعطا کنید';

  @override
  String get apiEnvironmentDescription => 'انتخاب کنید کدام سرویس‌گیر را مورد اتصال قرار دهید';

  @override
  String get phoneCallsUpsellFeature4 => 'تماس‌های شما خصوصی و ایمن هستند';

  @override
  String get omisStorageDesc =>
      'هنگامی که Omi به تلفن شما متصل نیست، صوت را به‌طور محلی روی حافظه داخلی‌اش ذخیره می‌کند. شما هرگز ضبط را از دست نمی‌دهید.';

  @override
  String get permissionsSetupDescription => 'چند مجوز را فعال کنید تا Omi بتواند جادو کند.';

  @override
  String get architectSubtitle => 'هوش مصنوعی پیشرفته — هزاران گفتگو + اتوماسیون عاملی';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current از $total';
  }

  @override
  String get newestFirst => 'ابتدا جدیدترین‌ها';

  @override
  String get backgroundModeNote => 'فعلاً فقط با دستگاه‌های Omi کار می‌کند و به‌طور مداوم در حال بهبود است.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'ثبت نشده ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'بررسی سریع صداهای دو روز گذشته';

  @override
  String transcriptionsPendingCount(int count) {
    return 'رونویسی‌های در انتظار $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi صدا ارسال نمی‌کند — برای اتصال دوباره ضربه بزنید';

  @override
  String get capturePendantDisconnectedDetail =>
      'آویز شما اتصالش را با این تلفن از دست داد. وقتی آویز روشن و نزدیک باشد، Omi خودش دوباره وصل می‌شود. هر آنچه پیش از این ضبط شده محفوظ است.';

  @override
  String get capturePendantDisconnectedShort => 'Omi خودش دوباره وصل می‌شود';

  @override
  String pinPersonSubtitle(String name) {
    return '$name را نگه دارید و حضورش را در گفتگوهایتان انتظار داشته باشید';
  }

  @override
  String get pinPersonHonestLine => 'Omi پیش از تطبیق صداهای مشابه از شما می‌پرسد.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'پاسخ «بله» اطمینان درباره $name را بالا می‌برد.';
  }

  @override
  String get localCopiesSection => 'نسخه‌های محلی';

  @override
  String get forYou => 'برای شما';

  @override
  String get stopThese => 'توقف این موارد';

  @override
  String get addToTasks => 'افزودن به وظایف';

  @override
  String get showInTranscript => 'نمایش رونوشت';

  @override
  String tentativeTaskDueDate(String date) {
    return 'سررسید حدود $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'سررسید احتمالی $date';
  }

  @override
  String get openTask => 'باز کردن وظیفه';

  @override
  String get completeTask => 'تکمیل وظیفه';

  @override
  String get reopenTask => 'بازگشایی وظیفه';

  @override
  String get addingToTasks => 'در حال افزودن به وظایف';

  @override
  String get taskAddedToTasks => 'وظیفه ایجاد شد';

  @override
  String get completedStatus => 'تکمیل شده';

  @override
  String get notCompletedStatus => 'در انتظار';

  @override
  String get referralAffiliate => 'برنامه همکاری در فروش';

  @override
  String get referralCampaignTerms =>
      'دوستان ۱۰٪ تخفیف دستگاه Omi می‌گیرند. خرید ۲ دوست متفاوت اول ۲ ماه Pro و خرید ۳ دوست متفاوت بعدی ۳ ماه دیگر باز می‌کند. حداکثر ۵ دوست و مجموعاً ۵ ماه.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months ماه Pro · $count/$target خرید';
  }

  @override
  String get referralClaim => 'دریافت پاداش';

  @override
  String referralClaimed(int months) {
    return '$months ماه Pro دریافت شد';
  }

  @override
  String get referralRewardPending => 'پاداش تا پایان اشتراک پولی شما ذخیره می‌شود.';

  @override
  String get referralCampaignTitle => 'Omi را معرفی کنید. Pro رایگان بگیرید.';

  @override
  String get referralCampaignSubtitle => '۱۰٪ تخفیف Omi برای آن‌ها. تا ۵ ماه Pro برای شما.';

  @override
  String get referralShareInvite => 'اشتراک‌گذاری دعوت';

  @override
  String get referralYourRewards => 'پاداش‌های شما';

  @override
  String get referralRewardFirstTitle => '۲ ماه Pro';

  @override
  String get referralRewardFirstDetail => 'وقتی ۲ دوست Omi بخرند';

  @override
  String get referralRewardSecondTitle => '۳ ماه دیگر';

  @override
  String get referralRewardSecondDetail => 'وقتی ۳ دوست دیگر بخرند';

  @override
  String get referralClaimShort => 'دریافت';

  @override
  String get paymentDeclinedTitle => 'کارت شما رد شد';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'کارت را به‌روزرسانی کنید یا $plan را با ماهانه $price برگردانید';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'پرداخت سالانهٔ شما به مبلغ $yearly انجام نشد. در $date یا پس از آن، شما را به طرح ماهانه با $monthly در ماه منتقل می‌کنیم. برای ماندن در طرح سالانه کارت خود را به‌روز کنید یا از $settings لغو کنید.';
  }

  @override
  String get monthlyMoveTitle => 'اکنون در طرح ماهانه هستید';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'در $date مبلغ $price کسر شد و اشتراک هر ماه تمدید می‌شود. از $settings لغو کنید. برای بازپرداخت به $email پیام بدهید.';
  }

  @override
  String get trialChargeDeclinedMessage => 'طرح Omi شما شروع نشد. برای فعال کردن آن، کارت خود را به‌روز کنید.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'برای حفظ $plan کارت را به‌روزرسانی کنید';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'برای بازگرداندن $plan کارت را به‌روزرسانی کنید';
  }

  @override
  String get hasLinkedTasksLabel => 'دارای کارهای مرتبط';

  @override
  String get hasTasksFilter => 'دارای کار';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'به‌روزرسانی نصب نشد. آویز شما همچنان با میان‌افزار فعلی ($version) کار می‌کند. لطفاً به‌جای تلاش دوباره برای به‌روزرسانی، با پشتیبانی تماس بگیرید.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'تغییر به ماهانه';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan، ماهانه $price';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'جایگزین هزینه سالانه پرداخت‌نشده $yearly می‌شود. ماهانه تمدید می‌شود. هر زمان لغو کنید.';
  }

  @override
  String get monthlySwitchDeclined => 'پرداخت رد شد. طرح شما تغییری نکرد.';

  @override
  String get monthlySwitchUnavailable => 'تغییر اکنون در دسترس نیست. به‌جای آن کارت را به‌روزرسانی کنید.';

  @override
  String get monthlySwitchDoneTitle => 'اکنون ماهانه پرداخت می‌کنید';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'امروز $price پرداخت شد. ماهانه تمدید می‌شود.';
  }

  @override
  String get processingDeleteScopeChanged => 'فهرست پردازش تغییر کرده است. فهرست را بررسی کنید و دوباره تلاش کنید.';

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
      other: '$limitString دقیقه رایگان',
      one: '$limitString دقیقه رایگان',
    );
    return '$usedString از $_temp0 استفاده شده';
  }

  @override
  String freeMinutesResets(String date) {
    return 'تمدید در $date';
  }

  @override
  String get freeCapBody => 'رونویسی رایگان شما در فضای ابری موقتاً متوقف شده است.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'رونویسی ابری نامحدود';

  @override
  String get freeCapProAccuracy => 'بهترین دقت';

  @override
  String get freeCapProWaiting => 'ضبط‌های در انتظار شما را رونویسی می‌کند';

  @override
  String get planChoiceRowTitle => 'انتخاب کنید رونویسی چگونه ادامه پیدا کند';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro یا روی این گوشی';

  @override
  String get freeCapPhoneSubtitle => 'رایگان. تا وقتی برنگردید روشن می‌ماند.';

  @override
  String get transcribingOnThisPhone => 'در حال رونویسی روی این تلفن';

  @override
  String get getPro => 'دریافت Pro';

  @override
  String get unlock => 'باز کردن';

  @override
  String get transcribeWith => 'رونویسی با';

  @override
  String get omiCloud => 'ابر Omi';

  @override
  String get thisPhone => 'این تلفن';

  @override
  String get onDeviceReady => 'آماده';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return '$left از $limit دقیقه باقی‌مانده · تمدید در $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes دقیقهٔ ابری در دسترس است';
  }

  @override
  String get switchBack => 'بازگشت';

  @override
  String get setUpThisPhone => 'راه‌اندازی این تلفن';

  @override
  String get speechRecognition => 'تشخیص گفتار';

  @override
  String get audioStaysOnPhone => 'صدا روی تلفن شما می‌ماند';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'دانلود $size مگابایت';
  }

  @override
  String get downloadNow => 'اکنون دانلود کن';

  @override
  String get onWifiLater => 'بعداً با Wi-Fi';

  @override
  String get conversationWritingSummary => 'در حال نوشتن خلاصه شما…';

  @override
  String get onTheWayServerWork => 'کار گزارش‌شده توسط سرور';

  @override
  String get finishNothingToProcess => 'هنوز چیزی برای پردازش نیست.';

  @override
  String get finishStillProcessing => 'هنوز در حال پردازش است. در صفحه اصلی نمایش داده می‌شود.';

  @override
  String get finishBackToHome => 'بازگشت به صفحه اصلی';

  @override
  String get conversationSummaryWhenItEnds => 'خلاصه پس از پایان این گفتگو';

  @override
  String get deviceUploadsWaitingOnServer => 'بارگذاری‌های در انتظار در سرور';

  @override
  String get syncSectionUploaded => 'بارگذاری‌شده';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'صدای شما روی دستگاه یا گوشی شما در امان است';

  @override
  String conversationSummaryThrough(String time) {
    return 'خلاصه تا $time';
  }

  @override
  String get conversationRecentTranscript => 'رونویسی اخیر';

  @override
  String get finishAlreadySaved => 'قبلاً ذخیره شد. در «خانه» است.';

  @override
  String get finishAudioNotReceived => 'صدا هنوز در راه است.';

  @override
  String get finishFailedOffline => 'انجام نشد. صدای شما در امان است.';

  @override
  String get finishFailed => 'انجام نشد. صدای شما در امان است.';

  @override
  String get micBlockedCannotRecord => 'برای ضبط، به میکروفون اجازه دهید.';

  @override
  String get couldNotStartRecording => 'ضبط شروع نشد.';

  @override
  String get restorePurchasesFailed => 'بررسی برنامهٔ شما ممکن نشد.';

  @override
  String get firmwareCheckFailed => 'بررسی به‌روزرسانی‌ها ممکن نشد.';

  @override
  String get conversationStillPublic => 'هنوز با پیوند به اشتراک گذاشته شده است.';

  @override
  String get goalSaveFailed => 'ذخیرهٔ هدف شما ممکن نشد.';

  @override
  String get goalDeleteFailed => 'حذف ممکن نشد. هدف بازیابی شد.';

  @override
  String get goalsLoadFailed => 'بارگذاری اهداف شما ممکن نشد.';

  @override
  String get missingTargetEndedRecording => 'آن ضبط به پایان رسیده است.';

  @override
  String get missingTargetMemory => 'این خاطره دیگر وجود ندارد.';

  @override
  String get missingTargetTask => 'آن وظیفه دیگر موجود نیست.';

  @override
  String get missingTargetConversation => 'باز کردن این گفتگو ممکن نشد.';

  @override
  String get couldNotRefreshConversations => 'نوسازی ممکن نشد.';

  @override
  String get connectDeviceForOfflineSync => 'برای همگام‌سازی، اومی خود را وصل کنید.';

  @override
  String get useDifferentAccountMessage => 'از حساب خود خارج می‌شوید و تنظیمات اومی این گوشی بازنشانی می‌شود.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'عینک پیدا نشد. آیا روشن است؟';

  @override
  String get couldNotMoveTask => 'جابه‌جایی وظیفه ممکن نشد.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'حذف شد. $count وظیفهٔ قفل‌شده نگه داشته شد.',
      one: 'حذف شد. ۱ وظیفهٔ قفل‌شده نگه داشته شد.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'ذخیرهٔ این تغییر ممکن نشد.';

  @override
  String get couldNotLoadNotificationSettings => 'بارگذاری تنظیمات شما ممکن نشد.';

  @override
  String get waitForOmiToFinish => 'صبر کنید اومی کارش را تمام کند.';

  @override
  String get voiceNoteTooShort => 'خیلی کوتاه است. برای ضبط نگه دارید.';

  @override
  String get submitAppMissingFields => 'برای ارسال، نام، توضیحات، تصویر، دسته و قابلیت را اضافه کنید.';

  @override
  String get appSetupNotFinished => 'راه‌اندازی هنوز کامل نشده است.';

  @override
  String get finishNothingKeptTitle => 'چیزی برای نگه‌داشتن نیست';

  @override
  String get submitAppFinishDetails => 'برای ارسال، جزئیات قابلیت و قیمت‌گذاری بالا را تکمیل کنید.';

  @override
  String get finishNothingNew => 'هنوز چیز جدیدی نیست.';

  @override
  String get takingLongerThanUsual => 'بیشتر از حالت عادی طول می‌کشد. در «خانه» در دسترس خواهد بود.';

  @override
  String get couldNotCheckOnIt => 'بررسی آن ممکن نشد. دوباره تلاش کنید.';

  @override
  String get upgradeToOpenThisOne => 'برای باز کردنش، برنامه را ارتقا دهید.';

  @override
  String get missingTargetConversationGone => 'آن گفتگو حذف شده است.';

  @override
  String get cantConnectRightNow => 'در حال حاضر امکان اتصال نیست.';

  @override
  String get loadOlderFailed => 'بارگذاری موارد قدیمی‌تر ممکن نشد. برای تلاش دوباره ضربه بزنید.';

  @override
  String listeningWithDuration(String duration) {
    return 'در حال گوش دادن · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'برای تغییر، صبر کنید تا تمام شود.';

  @override
  String get finishedSummaryReady => 'خلاصه آماده است';

  @override
  String get writingSummaryStatus => 'در حال نوشتن خلاصه…';

  @override
  String get stillWorkingOnIt => 'هنوز روی آن کار می‌کنیم.';

  @override
  String get deviceReadyToUse => 'آماده برای استفاده';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'میان‌افزار دستگاه شما برای این به‌روزرسانی خیلی قدیمی است. برای دریافت کمک در به‌روزرسانی دستگاه با پشتیبانی تماس بگیرید.';

  @override
  String get firmwareUpdateAppRequired =>
      'این به‌روزرسانی میان‌افزار به نسخه جدیدتری از برنامه Omi نیاز دارد. برنامه را از فروشگاه برنامه خود به‌روزرسانی کنید، سپس دوباره بررسی کنید.';

  @override
  String get quietPayerTitle => '۵ روز است که ضبطی نیست';

  @override
  String get quietPayerMessage => 'Omi خود را بررسی کنید.';

  @override
  String get quietPayerCheck => 'بررسی';

  @override
  String get playManageSubscription => 'مدیریت اشتراک';

  @override
  String get playBilledByGoogle => 'صورتحساب از طریق Google Play';

  @override
  String get playPurchasePending => 'پرداخت شما در انتظار است. Omi Pro پس از تأیید Google Play شروع می‌شود.';

  @override
  String get playRestoreOtherSignIn =>
      'اشتراک Omi Pro شما در حساب دیگری است. با حسابی که با آن خرید کردید وارد شوید یا با پشتیبانی تماس بگیرید.';

  @override
  String get playRestoreUnavailable => 'خرید شما تأیید نشد. دوباره تلاش کنید یا با پشتیبانی تماس بگیرید.';

  @override
  String get playRestoreSwitch => 'تغییر حساب';

  @override
  String get playRestoreSupport => 'تماس با پشتیبانی';

  @override
  String get playPurchaseOtherAccount => 'این خرید Google Play متعلق به حساب Omi دیگری است.';

  @override
  String get playPurchaseNotConfirmed => 'هنوز نتوانستیم خرید را تأیید کنیم. دوباره خودکار تلاش می‌کنیم.';

  @override
  String get playRenewalTerms =>
      'تا زمانی که لغو نکنید، با قیمت نمایش‌داده‌شده خودکار تمدید می‌شود. هر زمان در Google Play مدیریت یا لغو کنید.';

  @override
  String get playPaidAppUnavailable => 'در Android در دسترس نیست';

  @override
  String get pageNotAvailableInApp => 'این صفحه در برنامه در دسترس نیست.';

  @override
  String get shopOrderPlacedCheckEmail => 'سفارش ثبت شد. ایمیل خود را برای تأییدیه بررسی کنید.';

  @override
  String get prepaidCodeOnlyEntry => 'استفاده از کد پیش‌پرداخت';

  @override
  String get prepaidCodeOnlyDiscountError =>
      'اینجا فقط کدهایی قابل استفاده هستند که هزینهٔ آن‌ها کامل از قبل پرداخت شده است.';

  @override
  String get prepaidCodeEntry => 'کد دارید؟';

  @override
  String get prepaidCodeTitle => 'استفاده از کد';

  @override
  String get prepaidCodeFieldHint => 'کد خود را وارد کنید';

  @override
  String get prepaidCodeRedeem => 'استفاده';

  @override
  String get prepaidCodeRedeemed => 'کد اعمال شد';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'این کد معتبر نیست. آن را بررسی کنید و دوباره امتحان کنید.',
        'used': 'این کد قبلاً استفاده شده است.',
        'expired': 'این کد منقضی شده است.',
        'hasPlan': 'شما از قبل یک طرح دارید. کد شما استفاده نشد. پس از پایان طرحتان از آن استفاده کنید.',
        'notPrepaid': 'این کد اینجا قابل استفاده نیست. هنگام انتخاب طرح از آن استفاده کنید.',
        'notEligible': 'این کد در این حساب قابل استفاده نیست.',
        'rateLimited': 'تلاش‌های زیادی انجام شد. بعداً دوباره امتحان کنید.',
        'other': 'مشکلی پیش آمد. لطفاً دوباره امتحان کنید.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'صورتحساب از طریق omi.me. هر زمان از اینجا لغو کنید.';

  @override
  String get playStripeBilledOnWebShort => 'صورتحساب از طریق omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'طرح $plan شما متوقف شده است.';
  }

  @override
  String get firmwareNewestSupportedForDevice =>
      'دستگاه شما در حال حاضر روی جدیدترین نسخه فریم‌ور پشتیبانی‌شده قرار دارد';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'ابتدا ضبط‌های خود را همگام‌سازی کنید';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'برخی ضبط‌ها هنوز روی دستگاه شما هستند. اجازه دهید همگام‌سازی آن‌ها به گوشی شما کامل شود، سپس بروزرسانی را شروع کنید.';

  @override
  String get deleteFromServerTitle => 'همه‌جا حذف شود؟';

  @override
  String get deleteFromServerMessage =>
      'این ضبط بارگذاری شده اما هنوز رونویسی نشده است. با حذف آن، نسخه روی سرورهای Omi نیز برای همیشه پاک می‌شود و هرگز رونویسی نخواهد شد. این کار قابل بازگشت نیست.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'قبلاً رونویسی شده است. برای حذف آن، گفتگوی مربوط را حذف کنید.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'پردازش این ضبط ادامه خواهد یافت. وقتی گفتگو ظاهر شد، می‌توانید آن را حذف کنید.';

  @override
  String get deleteRecordingKeepsConversation =>
      'حذف از اینجا نسخهٔ روی تلفن را پاک می‌کند. گفتگوهای ضبط‌هایی که قبلاً به متن تبدیل شده‌اند باقی می‌مانند.';

  @override
  String get batteryRestartToRefresh => 'برای بازخوانی، Omi را دوباره راه‌اندازی کنید';

  @override
  String get transcriptHoldLineHint => 'برای نام‌گذاری گوینده، روی یک خط فشار دهید و نگه دارید.';

  @override
  String get experimentalDesign => 'طراحی آزمایشی';

  @override
  String get experimentalDesignDescription => 'طراحی جدید را پیش از انتشار امتحان کنید.';

  @override
  String get endConversationShort => 'پایان';

  @override
  String get storageUploadedTitle => 'قبلاً آپلود شده';

  @override
  String get storageUploadedSubtitle => 'رونویسی شده. با حذف نسخهٔ گوشی چیزی از دست نمی‌رود.';

  @override
  String get storageFreeUpSpace => 'آزادسازی فضا';

  @override
  String get storageNotUploadedTitle => 'هنوز آپلود نشده';

  @override
  String get storageNotUploadedWarning => 'با حذف، این فایل‌های صوتی برای همیشه از دست می‌روند.';

  @override
  String get storageDeleteEverything => 'حذف همه';

  @override
  String storageFreeUpTitle(String duration) {
    return 'آزادسازی $duration؟';
  }

  @override
  String get storageFreeUpMessage => 'نسخهٔ روی گوشی از صداهای رونویسی‌شده را حذف می‌کند. گفتگوهای شما باقی می‌مانند.';

  @override
  String get storageDeletePendingMessage =>
      'این فایل‌های صوتی آپلود نشده‌اند، بنابراین قابل بازیابی نیستند. همگام‌سازی تا پایان حذف متوقف می‌ماند.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'حذف تمام $duration فایل صوتی؟';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'شامل $duration است که هنوز آپلود نشده و قابل بازیابی نیست. همگام‌سازی تا پایان حذف متوقف می‌ماند.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'همهٔ ضبط‌های نگهداری‌شده روی این گوشی حذف می‌شوند. گفتگوهای شما باقی می‌مانند.';

  @override
  String get storageClearStopping => 'توقف همگام‌سازی…';

  @override
  String storageClearDeleting(String progress) {
    return 'در حال حذف… $progress';
  }

  @override
  String get storageClearVerifying => 'بررسی موارد باقی‌مانده…';

  @override
  String storageClearDone(String duration) {
    return '$duration حذف شد';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return '$deleted حذف شد. $remaining قابل حذف نبود.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration هنوز روی Omi شما است. آن را متصل کنید و دوباره تلاش کنید.';
  }

  @override
  String get storageClearFailed => 'حذف انجام نشد. دوباره تلاش کنید.';

  @override
  String get syncDetailsBeingChecked => 'نسخه‌های پشتیبان گفتگوهای ذخیره‌شده';

  @override
  String get consentPromisesTitle => 'گفتگوهای شما متعلق به خودتان می‌مانند';

  @override
  String get consentPromiseEncrypted => 'داده‌ها هنگام انتقال و ذخیره‌سازی رمزگذاری می‌شوند.';

  @override
  String get consentPromiseOpenSource => 'Omi متن‌باز است، پس همه می‌توانند ببینند چه کاری انجام می‌دهد.';

  @override
  String get consentPromiseDeleteAnytime => 'هر گفتگویی یا همه داده‌هایتان را هر زمان که بخواهید حذف کنید.';

  @override
  String get consentPromiseNoTraining => 'شرکای هوش مصنوعی ما مدل‌هایشان را با گفتگوهای شما آموزش نمی‌دهند.';

  @override
  String get permissionPrimingBlocked => 'این گزینه در تنظیمات خاموش است. برای استفاده، آن را از همان‌جا روشن کنید.';

  @override
  String get permissionPrimingNotificationsTitle => 'به‌محض آماده‌شدن، پیگیری‌هایتان را دریافت کنید';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi خلاصه گفتگوها، یادآوری کارها و پاسخ‌های برنامه‌هایتان را می‌فرستد. هر زمان بخواهید می‌توانید این گزینه را در تنظیمات تغییر دهید.';

  @override
  String get permissionPrimingNotificationsCta => 'اجازه دادن به اعلان‌ها';

  @override
  String get permissionPrimingNotificationsSample => 'گفتگوی شما با Sam: ۳ پیگیری برای ارسال';

  @override
  String get permissionPrimingLocationTitle => 'به خاطر بسپارید هر اتفاق کجا افتاد';

  @override
  String get permissionPrimingLocationBody =>
      'Omi از موقعیت مکان شما برای ثبت مکان گفتگوها و ارائه پاسخ‌های محلی در گفتگو (مانند آب‌وهوا و مکان‌های نزدیک) به کمک هوش مصنوعی و جستجوی وب استفاده می‌کند. می‌توانید این مورد را هر زمان در تنظیمات تغییر دهید.';

  @override
  String get permissionPrimingLocationCta => 'اجازه دسترسی به مکان';

  @override
  String get permissionPrimingLocationSample => 'قهوه با Sam · مرکز شهر';

  @override
  String get permissionPrimingBackgroundTitle => 'اجازه دهید Omi در پس‌زمینه کار کند';

  @override
  String get pairingHavingTrouble => 'مشکلی پیش آمده؟';

  @override
  String get pairingHoldCloseTitle => 'Omi را نزدیک گوشی‌تان نگه دارید';

  @override
  String get pairingLookingForOmi => 'در حال پیدا کردن Omi…';

  @override
  String get pairingConnecting => 'در حال اتصال…';

  @override
  String get pairingConnected => 'متصل شد';

  @override
  String get pairingClosedCheckLight => 'چراغی روشن نیست؟ یک بار دکمه را فشار دهید تا روشن شود.';

  @override
  String get pairingClosedCheckCharge => 'هنوز چراغ روشن نیست؟ چند دقیقه شارژش کنید.';

  @override
  String get pairingClosedCheckNear => 'دستگاهتان را کنار تلفن خود نگه دارید و دوباره امتحان کنید.';

  @override
  String get pairingPickerClosed => 'هیچ دستگاهی انتخاب نشد.';

  @override
  String get pairingReadyTitle => 'Omi شما آماده است';

  @override
  String get firstMemoryListeningDevice => 'در حال گوش‌دادن از طریق Omi';

  @override
  String get firstMemoryListeningPhone => 'در حال گوش‌دادن از طریق گوشی';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi برای شنیدن صدای شما به میکروفون نیاز دارد.';

  @override
  String get firstMemoryAllowMicrophone => 'اجازه دسترسی به میکروفون';

  @override
  String get firstMemoryCouldNotStart => 'Omi نتوانست گوش‌دادن را شروع کند. فعلاً می‌توانید از این مرحله رد شوید.';

  @override
  String get firstMemoryFreeTalkTitle => 'درباره هفته‌تان به Omi بگویید';

  @override
  String get firstMemoryFreeTalkDevice => 'فقط صحبت کنید. Omi شما از قبل گوش می‌دهد و نیازی به زدن دکمه نیست.';

  @override
  String get firstMemoryFreeTalkPhone => 'فقط صحبت کنید. فعلاً Omi از طریق گوشی‌تان گوش می‌دهد.';

  @override
  String get firstMemoryFreeTalkHints =>
      'مثلاً: روی چه چیزی کار می‌کنید، برای سرگرمی چه می‌کنید یا این هفته چه کسی را می‌بینید.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'هنگام صحبت، حرف‌هایتان اینجا نمایش داده می‌شوند.';

  @override
  String get pairingAddDevice => 'افزودن دستگاه';

  @override
  String get pairingAddDeviceHint => 'دستگاه را روشن کنید و نزدیک گوشی‌تان نگه دارید، سپس روی «افزودن دستگاه» بزنید.';

  @override
  String get pairingLookingForDevice => 'در حال پیدا کردن دستگاه…';

  @override
  String get pairingConnectFailed =>
      'اتصال برقرار نشد. بررسی کنید چراغ قرمز باشد و دستگاه کنار تلفنتان قرار داشته باشد، یا دستگاه دیگری انتخاب کنید.';

  @override
  String get pairingPickerUnavailable => 'شروع اتصال ممکن نشد. کمی بعد دوباره تلاش کنید.';

  @override
  String get pairingSetupFailed => 'راه‌اندازی کامل نشد. دستگاه را نزدیک گوشی‌تان نگه دارید و دوباره تلاش کنید.';

  @override
  String get deviceOnboardingSkipStep => 'رد کردن این مرحله';

  @override
  String get voiceProfileNotesOnTheWay => 'یادداشت‌هایتان در راه صفحه اصلی هستند';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi در حال ضبط گفتگو است. آن را از بالای «خانه» باز کنید و روی «پایان‌دادن به گفتگو» بزنید، سپس برای آموزش صدایتان به Omi برگردید.';

  @override
  String playbackSkipBack(String seconds) {
    return '$seconds ثانیه به عقب';
  }

  @override
  String playbackSkipForward(String seconds) {
    return '$seconds ثانیه به جلو';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'زمان صحبت $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'پخش کلیپ در $time';
  }

  @override
  String get speakerClipStop => 'توقف کلیپ';

  @override
  String playbackSpeedChange(String speed) {
    return 'سرعت را به $speed تغییر دهید';
  }

  @override
  String get deviceCatchUpFromOmi => 'از Omi شما';

  @override
  String get deviceNotUploading => 'بارگذاری نمی‌شود';

  @override
  String get deviceSafeOnPhone => 'در این گوشی محفوظ است';

  @override
  String deviceUploadingQueue(String duration) {
    return 'در حال بارگذاری $duration';
  }

  @override
  String get onTheWayMovingFromOmi => 'صدا از Omi شما به این گوشی منتقل می‌شود. گفتگوها با رسیدن صدا تکمیل می‌شوند.';

  @override
  String get uploadsNotGoingThrough => 'بارگذاری‌ها انجام نمی‌شوند';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط در این گوشی محفوظ است. Omi خودکار تلاش می‌کند.',
      one: '۱ ضبط در این گوشی محفوظ است. Omi خودکار تلاش می‌کند.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'بارگذاری نشد';

  @override
  String get localAudioKeepRecent => '۷ روز اخیر';

  @override
  String get localAudioKeepAlways => 'همیشه';

  @override
  String get localAudioKeepRecentSubtitle => 'گفتگوهای اخیر فوراً پخش می‌شوند. تا سقف ۲ گیگابایت.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'همه ضبط‌ها در این گوشی می‌مانند.';

  @override
  String get syncCardNoNewRecordings => 'ضبط جدیدی برای همگام‌سازی نیست';

  @override
  String get deviceAlsoCatchingUp => 'در حال انتقال از Omi شما';

  @override
  String localAudioKeepDays(int days) {
    return '‏$days روز';
  }

  @override
  String get localAudioKeepUntilDeleted => 'تا وقتی حذفش کنید';

  @override
  String get localAudioKeepCurrentSubtitle => 'تنظیم فعلی شماست. برای تغییر، یکی از گزینه‌های زیر را انتخاب کنید.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'فقط ۷ روز اخیر نگه داشته شود؟';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'صدای قدیمی‌تر از ۷ روز از این گوشی حذف می‌شود. گفتگوهایتان باقی می‌مانند و هر صدایی که Omi در فضای ابری نگه داشته نیز همان‌جا می‌ماند.';

  @override
  String get localAudioKeepRecentConfirmAction => 'حذف صداهای قدیمی‌تر';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط در انتظار',
      one: '1 ضبط در انتظار',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'ایمن نگهداری شده · برای خواندن باز کنید';

  @override
  String get homeLockedSubtitleNoPlans => 'در جای امن · پردازش موقتاً متوقف است';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count یادداشت قدیمی‌تر',
      one: '۱ یادداشت قدیمی‌تر',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'بیش از ۳۰ روز پیش · حذف نشده';

  @override
  String get olderNotesTitle => 'قدیمی‌تر از ۳۰ روز';

  @override
  String get olderNotesPlan =>
      'طرح رایگان یادداشت‌های ۳۰ روز گذشته را نشان می‌دهد. Pro یادداشت‌های قدیمی‌تر را دوباره نشان می‌دهد.';

  @override
  String get freeHistoryNoticeTitle => 'یادداشت‌های قدیمی‌تر به Pro نیاز خواهند داشت';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'از $date، طرح رایگان یادداشت‌های $days روز گذشته را نشان می‌دهد. یادداشت‌های قدیمی‌تر پنهان می‌شوند، نه حذف. Pro همه را دوباره نشان می‌دهد. می‌توانید هر زمان همه‌چیز را در تنظیمات، بخش $page، برون‌بری کنید.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'چیزی حذف نشده است. می‌توانید همه‌چیز را در تنظیمات، بخش $page، برون‌بری کنید.';
  }

  @override
  String get homeTakingLonger => 'بیشتر از معمول طول می‌کشد';

  @override
  String get homeFinishingOpensWhenReady => 'به محض آماده شدن باز می‌شود';

  @override
  String get activityOnThisPhone => 'روی این گوشی';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'مشخص نشد $count ضبط روی این گوشی با کدام حساب انجام شده‌اند. روی همین گوشی می‌مانند.',
      many: 'مشخص نشد $count ضبط روی این گوشی با کدام حساب انجام شده‌اند. روی همین گوشی می‌مانند.',
      few: 'مشخص نشد $count ضبط روی این گوشی با کدام حساب انجام شده‌اند. روی همین گوشی می‌مانند.',
      one: 'مشخص نشد $count ضبط روی این گوشی با کدام حساب انجام شده است. روی همین گوشی می‌ماند.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط، فقط روی این گوشی ذخیره شده‌اند',
      one: '1 ضبط، فقط روی این گوشی ذخیره شده',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'همه را رونویسی کنید';

  @override
  String homeRowCouldNotFinish(String title) {
    return '«$title» کامل نشد';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'یک گفتگو کامل نشد';

  @override
  String get homeRecordingCouldNotSend => 'یک ضبط ارسال نشد';

  @override
  String get cancelCheckMyOmi => 'بررسی Omi من';

  @override
  String get firstMemoryKeepTalking => 'به صحبت ادامه دهید…';

  @override
  String get firstMemoryGotYourVoice => 'صدایتان را شناختیم';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/ماه';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return '$percent٪ صرفه‌جویی';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'ذخیره شد. گفتگوی جدید آغاز شد.';

  @override
  String get deviceOnboardingDoubleTapMute => 'بی‌صدا / باصدا';

  @override
  String get pairingWakeStepPress => 'دکمه را آن‌قدر فشار دهید تا Omi بلرزد.';

  @override
  String get pairingWakeStepLight =>
      'به‌دنبال چراغ قرمز باشید؛ ممکن است ثابت باشد یا چشمک بزند. چراغ قرمز یعنی دستگاه روشن و آمادهٔ جفت‌شدن است. چراغ همین حالا قرمز است؟ پس آماده‌اید.';

  @override
  String get pairingWakeStepClose => 'آن را کنار تلفنتان نگه دارید و روی ادامه بزنید.';

  @override
  String get pairingChooseDifferentDevice => 'انتخاب دستگاهی دیگر';

  @override
  String get pairingStillConnecting =>
      'هنوز در حال اتصال است… بررسی کنید چراغ قرمز باشد و دستگاه درست کنار تلفنتان قرار داشته باشد.';

  @override
  String get pairingSwitchingDevice => 'در حال قطع این اتصال…';

  @override
  String get pairingHelpTitle => 'راهنمای جفت‌شدن';

  @override
  String get pairingHelpLightTitle => 'معنی چراغ';

  @override
  String get pairingHelpLightRed => 'قرمز: روشن و آمادهٔ جفت‌شدن';

  @override
  String get pairingHelpLightBlinking => 'قرمز چشمک‌زن: روشن است و منتظر است تلفنتان ساعتش را تنظیم کند';

  @override
  String get pairingHelpLightBlue => 'آبی: به تلفنتان وصل است';

  @override
  String get pairingHelpLightOff => 'بدون چراغ: دستگاه خاموش است یا باتری خالی است. چند دقیقه آن را شارژ کنید.';

  @override
  String get pairingHelpPowerTitle => 'روشن و خاموش کردن';

  @override
  String get pairingHelpTurnOn => 'روشن کردن: دکمه را آن‌قدر فشار دهید تا Omi بلرزد.';

  @override
  String get pairingHelpTurnOff => 'خاموش کردن: دکمه را ۳ ثانیه نگه دارید.';

  @override
  String get pairingHelpWaitAfterOff => 'تازه خاموشش کردید؟ چند ثانیه صبر کنید و بعد دوباره روشنش کنید.';

  @override
  String get pairingHelpStillTitle => 'هنوز وصل نمی‌شود؟';

  @override
  String get pairingHelpKeepClose => 'Omi را درست کنار تلفنتان نگه دارید و بلوتوث را روشن کنید.';

  @override
  String get pairingHelpRestart => 'Omi را خاموش و دوباره روشن کنید، سپس دوباره تلاش کنید.';

  @override
  String get pairingHelpOtherDevices => 'از دستگاه دیگری استفاده می‌کنید؟ همهٔ دستگاه‌های پشتیبانی‌شده را ببینید';

  @override
  String get connectClaudeTitle => 'اتصال به Claude';

  @override
  String get connectClaudeStepCopy => 'پیوند سرور Omi را کپی می‌کنیم';

  @override
  String get connectClaudeStepAdd => 'آن را در یک اتصال‌دهنده سفارشی جای‌گذاری کنید';

  @override
  String get connectClaudeStepApprove => 'روی «افزودن» و سپس «اتصال» بزنید و وارد Omi شوید';

  @override
  String get connectClaudeStepRoutine => 'نامش را Omi بگذارید و آنچه را کپی کرده‌ایم بچسبانید';

  @override
  String get connectClaudeStepApi => 'روی API و سپس «ایجاد» بزنید';

  @override
  String get connectClaudeStepToken => 'توکن را کپی کنید، برگردید و بچسبانید';

  @override
  String get connectClaudePasteEmpty => 'چیزی برای چسباندن نیست. ابتدا آن را در Claude کپی کنید.';

  @override
  String get connectClaudeTokenMissing => 'این توکن نیست. آن را در Claude کپی کنید و اینجا بچسبانید.';

  @override
  String get connectClaudeRejected => 'Claude این توکن را نپذیرفت. یک توکن جدید در Claude بسازید و بچسبانید.';

  @override
  String get connectClaudeStepLink => 'روی «انجام شد» بزنید، پیوند API را کپی کنید، برگردید و بچسبانید';

  @override
  String get connectClaudeLinkMissing => 'این پیوند API نیست. آن را در Claude کپی کنید و اینجا بچسبانید.';

  @override
  String get connectClaudeOpen => 'کپی پیوند و باز کردن Claude';

  @override
  String get disconnectClaude => 'قطع اتصال Claude';

  @override
  String get disconnectClaudeQuestion => 'اتصال Claude قطع شود؟';

  @override
  String get disconnectClaudeMessage => 'Claude دیگر نمی‌تواند به خاطرات، گفتگوها یا وظایف Omi شما دسترسی داشته باشد.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'اگر Claude شناسه کلاینت OAuth را خواست، $clientId را وارد کنید و فیلد رمز کلاینت را خالی بگذارید.';
  }

  @override
  String get connectAiPromptGearHint => 'هر زمان می‌توانید ChatGPT، Claude یا ایجنت‌هایتان را در تنظیمات متصل کنید.';

  @override
  String get recapNotifyTitle => 'خلاصه روزانه‌تان آماده است';

  @override
  String get recapNotifyBody =>
      'Omi خلاصه‌ای از روزتان را آماده می‌کند: نکات برجسته، تصمیم‌ها و وظایف. اعلان‌ها را روشن کنید تا هر خلاصه را به‌محض آماده‌شدن دریافت کنید.';

  @override
  String get recapNotifyAllow => 'روشن کردن اعلان‌ها';

  @override
  String get livePreviewLiveTextReason => 'ببینید کلمات شما همزمان با صحبت کردن ظاهر می‌شوند.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'اگر امروز شروع کنید، اولین پرداخت حدود $date';
  }

  @override
  String get storageDeleteFromPhone => 'حذف از این گوشی';

  @override
  String get storageDeleteFromOmi => 'حذف از Omi شما';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'حذف $duration از این گوشی؟';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'حذف $duration از Omi شما؟';
  }

  @override
  String get pairingYourDevices => 'دستگاه‌های شما';

  @override
  String get pairingYourDevicesHint => 'روی دستگاهی که می‌خواهید وصل کنید بزنید.';

  @override
  String get pairingDeviceNearby => 'نزدیک';

  @override
  String get pairingDeviceNotNearby => 'نزدیک نیست';

  @override
  String get pairingDeviceChecking => 'در حال بررسی…';

  @override
  String get pairingDeviceCurrent => 'دستگاه فعلی';

  @override
  String get pairingDeviceCouldNotConnect => 'اتصال برقرار نشد';

  @override
  String get pairingDeviceOptions => 'گزینه‌های دستگاه';

  @override
  String get pairingRemoveDevice => 'حذف از Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'حذف این دستگاه ممکن نشد. دوباره تلاش کنید یا آن را از تنظیمات > Omi > لوازم جانبی حذف کنید.';

  @override
  String get pairingPairNewDevice => 'جفت‌سازی دستگاه جدید';

  @override
  String get pairingNewDeviceHint =>
      'قبلاً این دستگاه را متصل کرده‌اید؟ آن را از فهرست بالا انتخاب کنید. برای دستگاه جدید، آن را روشن کنید و نزدیک گوشی‌تان نگه دارید.';

  @override
  String get voiceSetupTitle => 'به Omi یاد بدهید صداها را تشخیص دهد';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total انجام‌شده';
  }

  @override
  String get voiceSetupReadyTitle => 'تشخیص صدا روشن است';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'صداهایی که Omi می‌شناسد: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'صدای شما';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi صدای شما را می‌شناسد';

  @override
  String get voiceSetupOwnVoiceTodo => 'تا Omi شما را با شخص دیگری اشتباه نگیرد';

  @override
  String get voiceSetupCloudAudio => 'ذخیره‌سازی صدا در فضای ابری';

  @override
  String get voiceSetupCloudAudioDone => 'ضبط‌ها ذخیره می‌شوند تا Omi بتواند از آن‌ها یاد بگیرد';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi هر صدا را از ضبط‌های ذخیره‌شده یاد می‌گیرد';

  @override
  String get voiceSetupRemember => 'به خاطر سپردن صداهایی که نام می‌برید';

  @override
  String get voiceSetupRememberDone => 'Omi از صدای هر کسی که نام می‌برید نمونه کوتاهی نگه می‌دارد';

  @override
  String get voiceSetupRememberTodo => 'Omi وقتی نام کسی را می‌برید نمونه کوتاهی نگه می‌دارد';

  @override
  String get voiceSetupTurnOn => 'روشن کردن';

  @override
  String get voiceSetupTeach => 'آموزش به Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'آن را روشن کنید تا Omi دفعه بعد $name را بشناسد.';
  }

  @override
  String get voiceBlockerCloudTitle => 'ذخیره‌سازی صدا در فضای ابری خاموش است';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi صداها را از ضبط‌های ذخیره‌شده یاد می‌گیرد. ذخیره‌سازی صدا در فضای ابری را روشن کنید تا Omi بتواند $name را بشناسد.';
  }

  @override
  String get voiceNotSaved => 'صدا ذخیره نشد';

  @override
  String get personVoiceSection => 'صدا';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi صدای $name را می‌شناسد';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi در حال یادگیری صدای $name است…';
  }

  @override
  String get personVoiceNoSample => 'هنوز نمونه صدایی نیست';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'در یک گفتگو به $name برچسب بزنید تا Omi نمونه کوتاهی از صدایش نگه دارد.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'حدود $seconds s گفتار واضح دیگر از $name کافی است.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi به نمونه صدای $name هم نیاز دارد. ابتدا تنظیم صدا را در بخش افراد کامل کنید.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi به نمونه صدای $name هم نیاز دارد. در یک گفتگو به او برچسب بزنید.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'حذف همه ممکن نشد: $deleted/$total حذف شدند. برای بقیه دوباره تلاش کنید.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi همین حالا در حال ضبط یک گفتگو است. آن را تمام کنید تا Omi مثل همیشه ذخیره‌اش کند و بعد به صدای شما گوش دهد.';

  @override
  String get voiceProfileEndAndTeach => 'پایان گفتگو و آموزش';

  @override
  String get voiceProfileOmiPaused => 'دستگاه Omi شما متوقف شده است. برای آموزش صدایتان به Omi، ضبط را ادامه دهید.';

  @override
  String get voiceProfileCouldNotResume => 'ضبط ادامه نیافت. دوباره تلاش کنید.';

  @override
  String get voiceProfileCouldNotEnd => 'گفتگو تمام نشد. دوباره تلاش کنید.';

  @override
  String get voiceSetupReadyEmpty => 'در یک گفتگو نام کسی را بگویید تا Omi یاد بگیرد صدای او را تشخیص دهد';

  @override
  String get storageOnThisPhone => 'روی این گوشی';

  @override
  String get storageOnYourOmi => 'روی Omi شما';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'روی این گوشی $phone · روی Omi شما $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'حذف $duration فایل صوتی؟';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration در تلفن شما';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi این را روی گوشی شما نگه داشته است. گوشی شما هنگام شارژ شدن، آن را رایگان متن‌نگاری می‌کند.';

  @override
  String get phoneKeptAudioTranscribing => 'در حال رونویسی در این تلفن…';

  @override
  String get phoneKeptAudioSettingUp => 'آماده‌سازی رونویسی روی تلفن';

  @override
  String get phoneKeptAudioWaitingForWifi => 'برای راه‌اندازی رونویسی روی تلفن به Wi-Fi وصل شوید';

  @override
  String get phoneKeptAudioUnsupported =>
      'این گوشی نمی‌تواند روی خود دستگاه متن‌نگاری کند. برای متن‌نگاری ابری، به Omi Pro ارتقا دهید.';

  @override
  String get processOnPhoneNow => 'متن‌نگاری روی این گوشی';

  @override
  String get useThisMonthsMinutes => 'استفاده از دقایق این ماه';

  @override
  String get phoneKeptUploadStarted => 'در حال بارگذاری با دقایق این ماه';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration در انتظار';
  }

  @override
  String get heldAudioWaitingTitle => 'در انتظار پردازش';

  @override
  String get heldAudioWaitingStatus => 'در انتظار پردازش';

  @override
  String get heldAudioKeptNotice => 'روی گوشی شما ذخیره شده است. سرورهای ما آن را ۶۰ روز نگه می‌دارند.';

  @override
  String get heldAudioUpgradeToProcess => 'برای پردازش فوری ارتقا دهید';

  @override
  String get cloudHeldAudioBody => 'پردازش همین حالا از دقایق این ماه استفاده می‌کند؛ ابتدا جدیدترین‌ها.';

  @override
  String get cloudHeldAudioProcessing => 'در حال پردازش';

  @override
  String heldProcessStarted(String duration) {
    return 'در حال پردازش $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'در حال پردازش $processed. $left در دقایق این ماه جا نشد.';
  }

  @override
  String get heldProcessNoMinutes => 'دقیقه‌ای برای این ماه باقی نمانده';

  @override
  String get heldProcessNothingWaiting => 'چیزی برای پردازش در انتظار نیست';

  @override
  String get onDeviceChargingOnly => 'فقط هنگام شارژ دانلود شود';

  @override
  String get onDeviceModelChoice => 'مدل';

  @override
  String get onDeviceModelChoiceBody =>
      'هر مدل زبان‌های متفاوتی را پوشش می‌دهد. فقط مدلی که استفاده می‌کنید دانلود می‌شود.';

  @override
  String get onDeviceModelAuto => 'خودکار';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'خودکار ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'مدل را بر اساس زبان رونویسی شما انتخاب می‌کند. مدل شما $model است.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '۲۵ زبان اروپایی، از جمله انگلیسی، اسپانیایی، فرانسوی، آلمانی، ایتالیایی، پرتغالی، لهستانی، هلندی، روسی و اوکراینی.';

  @override
  String get onDeviceModelSenseVoiceBody => 'چینی، کانتونی، ژاپنی، کره‌ای و انگلیسی.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'نزدیک به ۱۰۰ زبان. وقتی مدل‌های دیگر زبان شما را پوشش نمی‌دهند از این مدل استفاده کنید.';

  @override
  String get onDeviceModelWhisperBaseBody => 'نزدیک به ۱۰۰ زبان. کوچک‌تر و سریع‌تر است، اما دقت کمتری دارد.';

  @override
  String get onDeviceModelLowMemory =>
      'حافظه این تلفن کمتر از ۶ گیگابایت است، بنابراین به‌جای مدل‌های بزرگ‌تر از Whisper base استفاده می‌کند.';

  @override
  String get onDeviceModelSwitchTitle => 'مدل گفتار عوض شود؟';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'مدل فعلی از این تلفن حذف می‌شود و $model ($size) دانلود خواهد شد.';
  }

  @override
  String get onDeviceModelSwitch => 'تعویض';

  @override
  String get firmwareBatteryNeedsCharger =>
      'برای به‌روزرسانی، Omi را روی شارژر قرار دهید. ممکن است شارژ نمایش‌داده‌شده باتری به‌روز نباشد.';

  @override
  String get pairingDeviceStillConnecting => 'همچنان در حال اتصال · آن را کنار گوشی خود نگه دارید';

  @override
  String get pairingDeviceTapToRetry => 'برای تلاش دوباره ضربه بزنید';

  @override
  String get pairingStopConnecting => 'توقف اتصال';

  @override
  String pairingNotNearbyCount(int count) {
    return 'نزدیک نیست ($count)';
  }

  @override
  String get recapRecordedTitle => 'ضبط‌شده';

  @override
  String get recapRecordedExplainer => 'صدای ضبط‌شده در گفتگوهای این خلاصه.';

  @override
  String get recapScreenTimeTitle => 'زمان استفاده از صفحه‌نمایش';

  @override
  String get recapScreenTimeExplainer => 'از Omi برای Mac. وقفه‌های بیش از ۵ دقیقه محاسبه نمی‌شوند.';

  @override
  String get recapNoMemories => 'در این خلاصه خاطرهٔ جدیدی وجود ندارد.';

  @override
  String get recapNoTasks => 'وظیفه جدیدی در این خلاصه وجود ندارد.';

  @override
  String get newOwnerOfferTitle => 'پیش از رفتن';

  @override
  String get newOwnerOfferSubtitle => 'سال اول Omi Pro را با قیمت ویژه و یک‌باره مالکان جدید بگیرید.';

  @override
  String get newOwnerOfferPeriod => 'برای سال اول';

  @override
  String newOwnerOfferThen(String regular) {
    return 'سپس $regular/سال. هر زمان که بخواهید لغو کنید.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'پیشنهاد در $date تمام می‌شود';
  }

  @override
  String get newOwnerOfferCta => 'دریافت پیشنهاد';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'امروز $price پرداخت می‌شود. با قیمت $regular/سال تمدید می‌شود، مگر اینکه از تنظیمات، سپس طرح و استفاده لغو کنید.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'سال اول Pro با $price تا $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'آخرین روز قیمت ویژه مالکان جدید';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'قیمت $price برای سال اول Pro در $date تمام می‌شود';
  }

  @override
  String get connectAgentAdd => 'افزودن ایجنت';

  @override
  String get connectAgentAddTitle => 'افزودن ایجنت';

  @override
  String get connectAgentAddHint => 'Claude Code، Codex، دستیار من…';

  @override
  String get connectAgentAddNameEmpty => 'یک نام برای ایجنت وارد کنید.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'از حداکثر $max کاراکتر استفاده کنید.';
  }

  @override
  String get connectAgentAddNameReserved => 'نامی بدون «(Omi app)» استفاده کنید.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'قبلاً ایجنتی به نام $name متصل کرده‌اید. به‌جای آن، آن را از فهرست باز کنید.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'کلید کپی شد. آن را فقط در گاوصندوق اسرار ایجنت خودتان بچسبانید و سپس کلیپ‌بورد را پاک کنید.';

  @override
  String get connectAgentCopyKeyQuestion => 'کپی کردن خودِ کلید؟';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'هرکس این کلید را داشته باشد، تا زمانی که آن را لغو نکنید می‌تواند یادداشت‌ها و گفتگوهای Omi شما را بخواند. آن را فقط در گاوصندوق اسرار $name بچسبانید، هرگز در گفتگو نه.';
  }

  @override
  String get connectAgentCopyKey => 'کپی کلید';

  @override
  String get connectAgentKeyWhat => 'کلید';

  @override
  String disconnectAgentQuestion(String name) {
    return 'اتصال $name قطع شود؟';
  }

  @override
  String get connectMuseStepPrompt => 'پرامپت را در Muse بچسبانید';

  @override
  String get connectMuseStepClientId => 'شناسه کلاینت Omi را وارد کنید';

  @override
  String get connectMuseStepApprove => 'لینک را باز کنید و وارد Omi شوید';

  @override
  String get connectMuseCopyClientId => 'کپی شناسه کلاینت';

  @override
  String get connectMuseClientIdWhat => 'شناسه کلاینت';

  @override
  String get homeAgentCardTitle => 'ابزارهای هوش مصنوعی که از قبل استفاده می‌کنید را به Omi وصل کنید';

  @override
  String get onboardingAiToolsTitle => 'از کدام هوش مصنوعی استفاده می‌کنید؟';

  @override
  String get onboardingAiToolsOther => 'سایر';

  @override
  String get moreAgents => 'ایجنت‌های بیشتر';

  @override
  String get moreApps => 'اپلیکیشن‌های بیشتر';

  @override
  String get connectAgentAgents => 'ایجنت‌ها';

  @override
  String get connectAgentWaitingToConnect => 'در انتظار اتصال';

  @override
  String get connectAgentLinkOnce => 'این پیوند فقط یک بار کار می‌کند و پس از ۱ ساعت منقضی می‌شود.';

  @override
  String get connectAgentNewLinkShort => 'پیوند جدید';

  @override
  String get onboardingAiToolsNone => 'از ابزارهای هوش مصنوعی استفاده نمی‌کنم';

  @override
  String get onboardingAiToolsPick => 'یکی را انتخاب کنید تا به Omi وصل شود.';

  @override
  String get deviceLinkNotConnected => 'متصل نیست';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'از $time متصل نیست';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device نزدیک نیست';
  }

  @override
  String get deviceLinkNotNearbyHint => 'آن را نزدیک بیاورید یا بررسی کنید که شارژ شده باشد';

  @override
  String get yourDaysTitle => 'روزهای شما';

  @override
  String get yourDaysPreviousWeek => 'هفته قبل';

  @override
  String get yourDaysNextWeek => 'هفته بعد';

  @override
  String get yourDaysPreviousMonth => 'ماه قبل';

  @override
  String get yourDaysNextMonth => 'ماه بعد';

  @override
  String get yourDaysLoadFailed => 'روزهای شما بارگذاری نشد';

  @override
  String get yourDaysCountsPartial => 'ممکن است برخی گفتگوها در این شمارش‌ها نباشند';

  @override
  String get yourDaysAskAboutWeek => 'پرسش درباره این هفته';

  @override
  String get yourDaysTodaySoFar => 'امروز تا این لحظه';

  @override
  String yourDaysRecapTonight(String time) {
    return 'خلاصه امشب ساعت $time';
  }

  @override
  String get yourDaysNoRecapYet => 'هنوز خلاصه‌ای نیست';

  @override
  String get yourDaysWriteRecap => 'نوشتن خلاصه';

  @override
  String get yourDaysWriting => 'در حال نوشتن…';

  @override
  String get yourDaysNothingRecorded => 'چیزی ضبط نشده';

  @override
  String get yourDaysLight => 'کم';

  @override
  String get yourDaysBusy => 'زیاد';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count روز',
      one: '۱ روز',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'خلاصه‌سازی این روزها';

  @override
  String get yourDaysAsk => 'پرسش درباره آن‌ها';

  @override
  String get yourDaysSeeConversations => 'دیدن گفتگوها';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'روزهای من را خلاصه کن ($range): چه اتفاقی افتاد، چه تصمیم‌هایی گرفتم و چه چیزهایی هنوز باز مانده است.';
  }

  @override
  String get activityLogTitle => 'گزارش فعالیت';

  @override
  String get activityLogChangesTitle => 'تغییراتی که Omi انجام داد';

  @override
  String get activityLogHistoryTitle => 'تاریخچه پردازش';

  @override
  String get activityLogHistoryEmpty => 'چیزی برای نمایش نیست';

  @override
  String get activityLogAllChanges => 'همه تغییرات';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count نفر مرتب شدند',
      one: '۱ نفر مرتب شد',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count یادداشت به‌روزرسانی شد',
      one: '۱ یادداشت به‌روزرسانی شد',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count وظیفه به‌روزرسانی شد',
      one: '۱ وظیفه به‌روزرسانی شد',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count غلط املایی اصلاح شد',
      one: '۱ غلط املایی اصلاح شد',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count گفتگو به‌روزرسانی شد',
      one: '۱ گفتگو به‌روزرسانی شد',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count تغییر اعمال شد',
      one: '۱ تغییر اعمال شد',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'ضبط · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream $count نفر را مرتب کرد',
      one: 'Dream ۱ نفر را مرتب کرد',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream $count تغییر اعمال کرد',
      one: 'Dream ۱ تغییر اعمال کرد',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط فقط روی این گوشی',
      one: '۱ ضبط فقط روی این گوشی',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'ارسال قبل از $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'برای تلاش مجدد ضربه بزنید';

  @override
  String get phoneOnlyRecordingPaused => 'ضبط متوقف شد';

  @override
  String get phoneOnlySheetTitle => 'فقط روی این گوشی';

  @override
  String get phoneOnlySheetBody => 'Omi می‌تواند صدای تا ۶۰ روز پیش را رونویسی کند.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count روز باقی مانده',
      one: '۱ روز باقی مانده',
      zero: 'آخرین روز',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'رونویسی همه';

  @override
  String get phoneOnlyTranscribeBoth => 'رونویسی هر دو';

  @override
  String get phoneOnlyRemindLater => 'یادآوری در ۳ روز دیگر';

  @override
  String get phoneOnlySaveAudio => 'ذخیره صدا';

  @override
  String get phoneOnlySaveAll => 'ذخیره همه';

  @override
  String get phoneOnlySaveFailed => 'خطا در ذخیره صدا.';

  @override
  String get phoneOnlyTooOld => 'برای رونویس بسیار قدیمی است';

  @override
  String get yourDaysAskWeekDraft => 'این هفته را خلاصه کن';

  @override
  String get yourDaysAskDaysDraft => 'این روزها را خلاصه کن';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count مورد دیگر',
      one: '+۱ مورد دیگر',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Omi را به عامل‌های هوش مصنوعی خود وصل کنید';

  @override
  String get onboardingAiToolsMemoryTitle => 'به هوش مصنوعی‌تان حافظه بدهید';

  @override
  String get onboardingAgentExample1 => 'پریا فاکتور هالورسن را تا پنجشنبه می‌خواهد. پیش‌نویسش را آماده کنم؟';

  @override
  String get onboardingAgentExample2 => 'مارکوس تماس دربارهٔ قیمت‌ها را سه‌شنبه ساعت ۱۰ می‌خواهد. دعوت بفرستم؟';

  @override
  String get onboardingAgentExample3 => 'دانا گفت تمدید به رفع مشکل ثبت‌نام بستگی دارد. پیش‌نویس جواب را بنویسم؟';

  @override
  String get onboardingAgentExample4 => 'لنا گفت گردهمایی تیم به اشویل منتقل شد. رزرو هتل را عوض کنم؟';

  @override
  String get onboardingAgentExample5 => 'جون فرم امنیتی را قبل از تماس با اکمی می‌خواهد. شروع کنم؟';

  @override
  String get onboardingAgentExample6 => 'اینس گفت هیئت‌مدیره آمار ریزش مشتری را می‌خواهد، نه درآمد. گزارش را عوض کنم؟';

  @override
  String get onboardingAgentExample7 =>
      'تام جلسهٔ دونفره‌تان را به چهارشنبه انداخت و پیش‌نویس نقشهٔ راه را زودتر می‌خواهد.';

  @override
  String get onboardingAgentExample8 => 'کنجی تا ۱۴ام فقط پنج نفر برای مصاحبه می‌خواهد. فهرست را کوتاه کنم؟';

  @override
  String get onboardingAgentExample9 => 'به بن قول دادید بعد از تماس دربارهٔ قیمت طرح آزمایشی جواب بدهید. بنویسم؟';

  @override
  String get onboardingAgentExample10 => 'تیم رزا برنامهٔ مکتوب مهاجرت را قبل از جلسهٔ بررسی دوشنبه می‌خواهد.';

  @override
  String get onboardingAgentExample11 => 'تولد میا شنبه است و از یک کت آبی حرف زد. پیدایش کنم؟';

  @override
  String get onboardingAgentExample12 => 'مادربزرگ در ژوئن ۹۰ساله می‌شود. یادآوری بگذارم همان هفته به او زنگ بزنید؟';

  @override
  String get onboardingAgentExample13 => 'یونا برای تولدش کیت ربات قرمز می‌خواهد. یکی پیدا کنم؟';

  @override
  String get onboardingAgentExample14 => 'اجرای کیکو پنجشنبه ساعت ۶ است. تماس ساعت ۶ عصر را جابه‌جا کنم؟';

  @override
  String get onboardingAgentExample15 => 'خواهر راوی جمعه می‌آید. برای شام چهار نفر پیشنهاد بدهم؟';

  @override
  String get onboardingAgentExample16 => 'سالگردتان ۱۴ام است و گفتید مارن یک گرامافون می‌خواهد.';

  @override
  String get onboardingAgentExample17 => 'هانا دستور تهیهٔ خمیرمایهٔ طبیعی‌تان را خواست. بفرستم؟';

  @override
  String get onboardingAgentExample18 => 'مادرتان در آوریل ۶۰ساله می‌شود. برنامه‌ریزی سفر کیوتو را شروع کنم؟';

  @override
  String get onboardingAgentExample19 => 'به نور قول عکس‌های عید را دادید. همین حالا برایش بفرستم؟';

  @override
  String get onboardingAgentExample20 => 'پرواز دِو جمعه ساعت ۹:۴۰ می‌رسد. قرار بود دنبالش بروید. به تقویم اضافه کنم؟';

  @override
  String get onboardingAgentExample21 => 'لوله‌کش سه‌شنبه بین ۸ تا ۱۲ می‌آید. آن صبح را در تقویم رزرو کنم؟';

  @override
  String get onboardingAgentExample22 => 'مکانیک گفت ترمزها تا مارس باید عوض شوند، با هزینهٔ ۶۴۰ دلار. یادآوری بگذارم؟';

  @override
  String get onboardingAgentExample23 => 'خانم اوکافور گفت مهلت فرم اردو دوشنبه است. یادآوری بگذارم؟';

  @override
  String get onboardingAgentExample24 => 'صاحبخانه گفت اجاره از ۱ فوریه ۱٬۸۵۰ دلار می‌شود. تاریخ اطلاعیه را بررسی کنم؟';

  @override
  String get onboardingAgentExample25 => 'گفتید تخم‌مرغ و شیر جو دوسر تمام شده. هر دو را به فهرست اضافه کنم؟';

  @override
  String get onboardingAgentExample26 => 'کارمند گفت اعتبار گذرنامه‌تان در ماه مه تمام می‌شود. تمدید را شروع کنم؟';

  @override
  String get onboardingAgentExample27 => 'کلاس پیانو افتاد پنجشنبه‌ها ساعت ۴:۱۵. زمان دنبال مایا رفتن را عوض کنم؟';

  @override
  String get onboardingAgentExample28 => 'دامپزشک گفت موعد واکسن بیسکویت ۳ مارس است. وقت بگیرم؟';

  @override
  String get onboardingAgentExample29 => 'ادارهٔ مجوزها جمعه‌ها ساعت ۴ می‌بندد. پنجشنبه بروید؟';

  @override
  String get onboardingAgentExample30 => 'حسابدارتان رسیدها را تا ۳۱ ژانویه می‌خواهد. یک پوشه بسازم؟';

  @override
  String get onboardingAgentExample31 => 'گفتید می‌خواهید پرتغالی یاد بگیرید. روزی ۱۰ دقیقه وقت بگذارم؟';

  @override
  String get onboardingAgentExample32 => 'گفتید رامن‌فروشی خیابان پنجم بهترینِ شهر است. ذخیره‌اش کردم.';

  @override
  String get onboardingAgentExample33 => 'این هفته سه بار از ماراتن گفتید. برنامهٔ تمرینی آماده کنم؟';

  @override
  String get onboardingAgentExample34 => 'سه نفر همان کتاب دربارهٔ کیوتو را پیشنهاد کردند. به فهرست مطالعه اضافه شد.';

  @override
  String get onboardingAgentExample35 => 'گفتید به پدرتان زنگ می‌زنید. برای یکشنبه ۲۰ دقیقه در تقویم رزرو کنم؟';

  @override
  String get onboardingAgentExample36 => 'ایده‌ای را که در راه خانه گفتید ذخیره کردم: یک کتابخانهٔ کوچک در لابی.';

  @override
  String get onboardingAgentExample37 => 'می‌خواهید پنجشنبه از مایا دربارهٔ شغل بپرسید. چند نکته آماده کنم؟';

  @override
  String get onboardingAgentExample38 => 'خلاصهٔ سخنرانی آماده است: سه نکتهٔ اصلی و پرسش شما. بفرستم؟';

  @override
  String get onboardingAgentExample39 => 'سر شام گفتید سفر لیسبون سال ۲۰۱۹ بود، نه ۲۰۱۸. بررسی کنم؟';

  @override
  String get onboardingAgentExample40 => 'موقع پیاده‌روی به جن قول دادید دستور غذا را بفرستید. الان بفرستم؟';

  @override
  String get onboardingAgentExample41 => 'دخترتان سه بار دربارهٔ ماه پرسید. یک جواب ساده برایش آماده کنم؟';

  @override
  String get onboardingAgentExample42 => 'به پیمانکار گفتید «همان آقایی که ون داشت». شماره‌اش را می‌خواهید؟';

  @override
  String get onboardingAgentExample43 => 'در راهرو گفتید «پنجشنبه دوباره بودجه را بررسی کنیم». در تقویم بگذارم؟';

  @override
  String get onboardingAgentExample44 => 'قرار بود شنبه ۵ کیلومتر بدوید. هنوز سر جایش است؟ ساعت ۶:۳۰ یادآوری کنم؟';

  @override
  String get onboardingAgentExample45 => 'به آنا گفتید سفر برلین لغو شد. رزرو موقت هتل را لغو کنم؟';

  @override
  String get onboardingAgentExample46 => 'گفتید رستوران تایلندی ساعت ۱۰ می‌بندد. الان ۹:۴۰ است. زنگ بزنم؟';

  @override
  String get onboardingAgentExample47 => 'گفتید ریحان دارد پژمرده می‌شود. یادآوری کنم به آن آب بدهید؟';

  @override
  String get homeListeningHintMessage => 'مثل همیشه صحبت کنید. چند دقیقه پس از پایان، خلاصه نمایش داده می‌شود.';

  @override
  String get homeSampleConversationTitle => 'نخستین روز شما با Omi';

  @override
  String get homeSampleConversationLabel => 'نمونه';

  @override
  String get homeSampleConversationSummary =>
      'مطب دندانپزشکی باید وقت جرم‌گیری پنجشنبه شما را جابه‌جا کند. جمعه ساعت ۱۰ را پیشنهاد دادند و اگر تا چهارشنبه تماس بگیرید نگهش می‌دارند.';

  @override
  String get homeSampleConversationTask => 'تا چهارشنبه با مطب دندانپزشکی تماس بگیر و جمعه ساعت ۱۰ را تأیید کن';

  @override
  String get homeSampleConversationLine1 =>
      'سلام، از مطب دندانپزشکی تماس می‌گیریم. باید وقت جرم‌گیری پنجشنبه شما را جابه‌جا کنیم.';

  @override
  String get homeSampleConversationLine2 => 'شاید جمعه بشود. بررسی می‌کنم و دوباره تماس می‌گیرم.';

  @override
  String get homeSampleConversationLine3 => 'حتماً. جمعه ساعت ۱۰ خالی است. تا چهارشنبه تماس بگیرید تا نگهش داریم.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'در حال آماده‌سازی $doneString از $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return '$savedString از $totalString فایل ذخیره شد. $failedString فایل خوانده نشد.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'فضای خالی کافی نیست. ذخیره این صدا حدود $gigabytesString گیگابایت فضای خالی لازم دارد.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط را نمی‌توان با حساب شما مطابقت داد',
      one: '۱ ضبط را نمی‌توان با حساب شما مطابقت داد',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ممکن است از حساب دیگری باشند که در این تلفن استفاده شده است.',
      one: 'ممکن است از حساب دیگری باشد که در این تلفن استفاده شده است.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'دانلود همه';

  @override
  String get captureCheckSttKey => 'بررسی کلید API';

  @override
  String get captureSttAudioRefused => 'بخشی از صدا رونویسی نشد';

  @override
  String get capturePhoneWarm => 'گوشی گرم، توقف موقت';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return '$days روز دیگر رایگان بگیرید. دوره آزمایشی شما اکنون تا $date ادامه دارد.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return '$days روز دیگر رایگان بگیرید';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'انجام شد. دوره آزمایشی رایگان شما اکنون تا $date ادامه دارد.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/ماه برای سال اول';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/ماه برای سال بعد';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'پرداخت سالانه: $amount در $date، سپس سالی $renewal. امروز هیچ مبلغی کسر نمی‌شود.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'طرح شما سالانه می‌شود. پرداخت سالانه: $amount در $date، سپس سالی $renewal. امروز هیچ مبلغی کسر نمی‌شود.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'ماندن با $price/ماه';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'انجام شد. مبلغ $amount در $date از شما کسر می‌شود.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount در $date پرداخت می‌شود';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'یعنی $price/ماه برای یک سال، سپس سالی $renewal. امروز هیچ مبلغی کسر نمی‌شود.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'طرح شما سالانه می‌شود. یعنی $price/ماه برای یک سال، سپس سالی $renewal. امروز هیچ مبلغی کسر نمی‌شود.';
  }

  @override
  String get cancelOfferConfirmKeep => 'حفظ طرح من';

  @override
  String get cancelTrialTitle30 => '۳۰ روز رایگان بگیرید';

  @override
  String get cancelTrialTitle45 => '۱۵ روز دیگر رایگان بگیرید';

  @override
  String get cancelTrialSub30 => 'یک هفته زود می‌گذرد. کل ماه مهمان ما باشید.';

  @override
  String get cancelTrialSub45 => 'هنوز مطمئن نیستید؟ عجله نکنید، مهمان ما باشید.';

  @override
  String get cancelTrialBadge => 'پیشنهاد یک‌باره';

  @override
  String get cancelTrialWas7 => '۷ روز';

  @override
  String get cancelTrialWas30 => '۳۰ روز';

  @override
  String get cancelTrialFree30 => '۳۰ روز\nرایگان';

  @override
  String get cancelTrialFree45 => '۴۵ روز\nرایگان';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => 'امروز \$0';

  @override
  String get cancelTrialTodayBody => 'همه امکانات Pro باز می‌ماند.';

  @override
  String get cancelTrialReminder => 'بدون غافلگیری';

  @override
  String get cancelTrialReminderBody => '۳ روز پیش از پایان به شما یادآوری می‌کنیم.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'رایگان تا $date، سپس $price در سال. پیش از آن هر زمان لغو کنید.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'رایگان تا $date، سپس $price در ماه. پیش از آن هر زمان لغو کنید.';
  }

  @override
  String get cancelTrialAccept30 => 'دریافت ۳۰ روز رایگان';

  @override
  String get cancelTrialAccept45 => 'دریافت ۱۵ روز رایگان دیگر';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'ماه بعد با $price';
  }

  @override
  String get cancelPaidTitleYear => 'نیمی از هزینهٔ سال بعد با ما';

  @override
  String get cancelPaidSubtitle => 'با Omi Pro بمانید و همهٔ امکاناتتان را حفظ کنید.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'یک ماه با $price می‌خواهم';
  }

  @override
  String get cancelPaidAcceptYear => '۶ ماه رایگان می‌خواهم';

  @override
  String get cancelPaidFreeYear => '۶ ماه\nرایگان';

  @override
  String get cancelPaidUnitYear => 'در سال بعدی اشتراکتان';

  @override
  String get cancelPaidUnitMonth => 'برای یک ماه کامل Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'اشتراک شما تا $date اعتبار دارد.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'ماه شما با قیمت $price از $date شروع می‌شود.';
  }

  @override
  String get cancelPaidFact => 'همهٔ امکانات فعال می‌ماند';

  @override
  String get cancelPaidFactBody => 'تمام امکانات Omi Pro را حفظ کنید.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price در $date، سپس ماهی $renewal از $renewalDate. هر زمان بخواهید می‌توانید لغو کنید.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price برای یک سال در $date، سپس سالی $renewal از $renewalDate. هر زمان بخواهید می‌توانید لغو کنید.';
  }

  @override
  String get deviceCalendarTitle => 'تقویم دستگاه';

  @override
  String get deviceCalendarConnectBody => 'تقویم‌های این دستگاه را برای یادداشت‌های جلسات و گفتگو همگام‌سازی کنید.';

  @override
  String get deviceCalendarAccessOff => 'دسترسی به تقویم خاموش است. آن را در تنظیمات روشن کنید.';

  @override
  String get deviceCalendarNoCalendars => 'هیچ تقویمی در این دستگاه وجود ندارد.';

  @override
  String get deviceCalendarOnThisDevice => 'در این دستگاه';

  @override
  String get deviceCalendarSynced => 'تقویم همگام‌سازی شد';

  @override
  String get paywallTrialMonthlyNoTrial => 'بدون دوره آزمایشی رایگان';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price، امروز کسر می‌شود';
  }

  @override
  String get paywallPlanHeadline => 'این چیزی است که با Omi Pro به دست می‌آورید.';

  @override
  String get syncWaitingAutoRetry =>
      'صدای شما روی این گوشی ذخیره شده است. Omi تلاش برای بارگذاری خودکار آن را ادامه می‌دهد.';

  @override
  String get syncBackupChecking =>
      'Omi در حال بررسی این است که آیا سرور تمام صداهای ضبط‌شده به‌صورت زنده را دریافت کرده است.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'این عمل تمام $count فایل صوتی این ضبط را حذف می‌کند.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration روی این تلفن بدون رونویسی تأییدشده';
  }

  @override
  String get syncReviewRecordings => 'بازبینی ضبط‌ها';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'آیا $duration از ضبط‌های این تلفن برای رونویسی به Omi ارسال شود؟ این کار از دقایق ابری استفاده می‌کند.';
  }

  @override
  String get syncSendToCloud => 'ارسال به ابر';

  @override
  String get syncKeepOnPhone => 'نگه‌داشتن روی تلفن';

  @override
  String get syncPhoneReviewFailed =>
      'این ضبط‌ها در حال حاضر برای رونویسی ابری در دسترس نیستند. بعداً دوباره تلاش کنید.';

  @override
  String get checkingRecording => 'در حال بررسی ضبط…';

  @override
  String get noFailedRecordings => 'هیچ ضبط ناموفقی وجود ندارد';

  @override
  String get reprocessShort => 'پردازش مجدد';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count منبع',
      one: '1 منبع',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'پروژه‌ها';

  @override
  String get taskProjectUnknown => 'پروژه در دسترس نیست';

  @override
  String get taskProjectNew => 'پروژه جدید';

  @override
  String get taskProjectRename => 'تغییر نام پروژه';

  @override
  String get taskProjectArchive => 'بایگانی پروژه';

  @override
  String get taskProjectRestore => 'بازیابی پروژه';

  @override
  String get taskProjectAnchor => 'برای شروع این پروژه، یک وظیفه‌ی اختصاص‌نیافته انتخاب کنید.';

  @override
  String get taskProjectName => 'نام پروژه';

  @override
  String get taskProjectMove => 'انتقال به پروژه';

  @override
  String get taskProjectError => 'به‌روزرسانی پروژه ناموفق بود. دوباره تلاش کنید.';

  @override
  String get taskProjectLoadError => 'ناتوان در بارگذاری پروژه‌ها.';

  @override
  String get taskProjectPartial => 'برخی از وظایف منتقل نشدند. بررسی کنید که پروژه و وظایف هدف یکسانی داشته باشند.';

  @override
  String get taskProjectArchived => 'بایگانی‌شده';

  @override
  String get taskProjectMismatch => 'یک پروژه باز با همان هدف انتخاب کنید.';

  @override
  String taskProjectAuto(String name) {
    return 'به $name اضافه شد';
  }

  @override
  String get taskProjectCreateFailed => 'ایجاد پروژه جدید ناموفق بود. ممکن است این وظیفه از قبل پروژه داشته باشد.';

  @override
  String get projectCreateAction => 'ایجاد پروژه';

  @override
  String get projectFirstTask => 'اولین وظیفه';

  @override
  String get projectChooseTask => 'انتخاب یک وظیفه موجود';

  @override
  String get projectNoProjects => 'هنوز پروژه‌ای وجود ندارد';

  @override
  String get projectEmptyHint => 'وظایف مرتبط را در یک پروژه گروه‌بندی کنید تا با هم بمانند.';

  @override
  String get projectAlreadyExists => 'پروژه‌ای با این نام از قبل وجود دارد.';

  @override
  String get projectArchivedHint => 'قبل از افزودن وظیفه، این پروژه را بازیابی کنید.';

  @override
  String get projectSavedTaskRetry => 'وظیفه ذخیره شد. برای تکمیل ایجاد پروژه دوباره تلاش کنید.';

  @override
  String get projectUseTask => 'استفاده از این وظیفه';

  @override
  String get projectChooseTitle => 'انتخاب وظیفه';

  @override
  String get projectCreatedFeedback => 'پروژه ایجاد شد';

  @override
  String get taskProjectPickerTitle => 'پروژه';

  @override
  String get syncDetailsWaitingToUpload => 'در انتظار آپلود';

  @override
  String get syncDetailsOnDeviceOnly => 'فقط روی دستگاه';

  @override
  String get dreamReportExplainer =>
      'Dream حساب شما را در پس‌زمینه مرتب می‌کند. در گفتگوهای شما غلط‌های تایپی و نام‌های اشتباه شنیده‌شده را اصلاح می‌کند، موارد تکراری را ادغام می‌کند و آنچه درباره آن صحبت می‌کنید را به خاطرات و وظایف پیشنهادی تبدیل می‌کند.';

  @override
  String get dreamReportPassExplainer =>
      'هر اجرا یک دور است: یک بررسی از آنچه از دور قبل در حساب شما تغییر کرده است. می‌توانید هر تغییری را که Dream اعمال می‌کند در «تغییرات اخیر» واگرد کنید.';

  @override
  String get googleTasksDueDateOnly =>
      'وظایف شما با حساب Google Tasks شما همگام می‌شوند. Google Tasks تاریخ سررسید را نگه می‌دارد اما ساعت را نه؛ بنابراین یادآورهای خود Omi همچنان در زمانی که تعیین کرده‌اید به شما هشدار می‌دهند.';

  @override
  String get phoneRecordingsPickerTitle => 'ضبط‌های روی دستگاه';

  @override
  String get phoneRecordingsPickerHint =>
      'ضبط‌هایی را انتخاب کنید تا در فضای ابری رونویسی شوند. تا زمانی که تایید نکنید چیزی ارسال نمی‌شود.';

  @override
  String get phoneRecordingsSearch => 'جستجو بر اساس روز یا زمان';

  @override
  String get phoneRecordingFromOmi => 'از Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط انتخاب شد',
      one: '1 ضبط انتخاب شد',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'ارسال $duration به فضای ابری';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ضبط به فضای ابری ارسال شود؟',
      one: '1 ضبط به فضای ابری ارسال شود؟',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'نسخه‌های پشتیبان گفتگوهای ذخیره‌شده';

  @override
  String get storageSavedBackupsSubtitle =>
      'گفتگوهای شما از قبل ذخیره شده‌اند. حذف این نسخه‌های روی گوشی فضا را آزاد می‌کند، اما وقفه‌های کوتاهی که رونویسی روی دستگاه از دست داده بود قابل بازیابی نیستند.';

  @override
  String get storageDeleteBackups => 'حذف نسخه‌های پشتیبان از این گوشی';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'حذف $duration نسخه پشتیبان گفتگو؟';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'گفتگوهای ذخیره‌شده شما باقی می‌مانند. وقفه‌های کوتاهی که رونویسی روی دستگاه از دست داده بود بعداً از این نسخه‌ها قابل بازیابی نیستند. تا زمان حذف آن‌ها، همگام‌سازی متوقف می‌ماند.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'این عمل همچنین $duration نسخه پشتیبان گفتگوهای ذخیره‌شده را حذف می‌کند. وقفه‌های کوتاهی که رونویسی روی دستگاه از دست داده بود بعداً قابل بازیابی نیستند.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'سابقه اتصال در دسترس نیست';

  @override
  String get beeAudioKeyTitle => 'کلید صوتی Bee';

  @override
  String get beeAudioKeyIntro =>
      'میان‌افزار Bee نسخه 0.6.1 و بالاتر صدا را رمزگذاری می‌کند. Omi آن را روی همین گوشی با کلید دستبند شما رمزگشایی می‌کند. دستبندی که از قبل کلید دارد کلید جدید نمی‌پذیرد، پس Omi به همان کلیدی نیاز دارد که دستبند اکنون استفاده می‌کند. آن را با ورود به حساب Bee دریافت کنید، یا اگر دارید جای‌گذاری کنید. کلید فقط یک بار دریافت می‌شود و پس از آن دوباره استفاده می‌شود.';

  @override
  String get beeAudioKeyStoredNone => 'هیچ کلیدی برای این دستبند ذخیره نشده است';

  @override
  String get beeAudioKeyStoredToken => 'ذخیره‌شده: توکن کامل کلید Bee';

  @override
  String get beeAudioKeyStoredBareKey => 'ذخیره‌شده: کلید صوتی 16 بایتی';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'آخرین اتصال: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'دریافت کلید با ورود به Bee';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi همان درخواست‌هایی را می‌فرستد که برنامه Bee می‌فرستد. توکن نشست خود (سرآیند x-bee-token از یک درخواست برنامه Bee) و عبارت بازیابی را جای‌گذاری کنید، یا مقدارهای x-bee-proof و x-bee-secret را از همان درخواست وارد کنید. این‌ها فقط به سرورهای Bee فرستاده می‌شوند و ذخیره نمی‌شوند. فقط کلید دریافت‌شده در فضای ذخیره‌سازی امن این گوشی نگه داشته می‌شود.';

  @override
  String get beeAudioKeyConnectFirst => 'ابتدا دستبند را وصل کنید تا Omi بتواند شناسه دستگاه آن را بخواند.';

  @override
  String get beeAudioKeySessionTokenLabel => 'توکن نشست (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'عبارت بازیابی';

  @override
  String get beeAudioKeyOrProofSecret => 'یا به جای عبارت بازیابی:';

  @override
  String get beeAudioKeyProofLabel => 'اثبات (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'رمز (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'دریافت کلید';

  @override
  String get beeAudioKeyFetching => 'در حال دریافت...';

  @override
  String get beeAudioKeyPasteTitle => 'کلیدی را که از قبل دارید جای‌گذاری کنید';

  @override
  String get beeAudioKeyPasteBody =>
      'کلید صوتی 16 بایتی یا توکن کامل 108 بایتی کلید Bee را به صورت hex یا base64 جای‌گذاری کنید. یک فریم کامل نصب کلید هم قابل قبول است و 18 C0 ابتدای آن به طور خودکار حذف می‌شود.';

  @override
  String get beeAudioKeyPasteLabel => 'کلید یا توکن کلید';

  @override
  String get beeAudioKeyInvalid => 'یک کلید 16 بایتی یا توکن کلید Bee با 108 بایت به صورت hex یا base64 لازم است.';

  @override
  String get beeAudioKeyWrongBracelet => 'این توکن کلید برای دستبند دیگری صادر شده است.';

  @override
  String get beeAudioKeySave => 'ذخیره کلید';

  @override
  String get beeAudioKeyReplace => 'جایگزینی کلید';

  @override
  String get beeAudioKeyCopy => 'کپی کلید';

  @override
  String get beeAudioKeyRemove => 'حذف کلید';

  @override
  String get beeAudioKeyRemoveTitle => 'کلید صوتی Bee حذف شود؟';

  @override
  String get beeAudioKeyRemoveBody =>
      'تا وقتی کلید را دوباره اضافه نکنید، Omi نمی‌تواند صدای این دستبند را رمزگشایی کند. کلید روی دستبند تغییر نمی‌کند. اگر می‌خواهید کلید را نگه دارید، ابتدا آن را کپی کنید.';

  @override
  String get beeAudioKeySaved => 'کلید ذخیره شد. برای استفاده از آن، دستبند را قطع و دوباره وصل کنید.';

  @override
  String get beeAudioKeyCopied => 'کلید کپی شد. آن را در جای خصوصی نگه دارید.';

  @override
  String get beeAudioKeySaveFailed => 'ذخیره کلید ممکن نشد.';

  @override
  String get beeAudioKeyFetchFailed => 'دریافت کلید ممکن نشد. دوباره امتحان کنید.';

  @override
  String get beeFetchSessionRejected => 'Bee توکن نشست را نپذیرفت. یک توکن تازه کپی کنید و دوباره امتحان کنید.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee هیچ کلید بازیابی برای این حساب برنگرداند.';

  @override
  String get beeFetchWrongPassphrase => 'عبارت بازیابی مطابقت نداشت. کلمات را بررسی کنید و دوباره امتحان کنید.';

  @override
  String get beeFetchCredentialsRejected => 'Bee اثبات و رمز را نپذیرفت.';

  @override
  String get beeFetchUnreadableResponse => 'پاسخ Bee شامل توکن کلید برای این دستبند نبود.';

  @override
  String get beeFetchNetwork => 'دسترسی به سرورهای Bee ممکن نشد. اتصال خود را بررسی کنید و دوباره امتحان کنید.';

  @override
  String get beeFetchServerError => 'سرور Bee خطا برگرداند. بعدا دوباره امتحان کنید.';

  @override
  String get beeEncryptionReady => 'صدای رمزگذاری‌شده کار می‌کند.';

  @override
  String get beeEncryptionAwaitingAudio => 'کلید تنظیم شد. در انتظار صدا از دستبند برای تأیید آن.';

  @override
  String get beeEncryptionOpus => 'دستبند صدای Opus می‌فرستد که Omi هنوز آن را از Bee رمزگشایی نمی‌کند.';

  @override
  String get beeEncryptionNoSecureIds => 'دستبند به درخواست شناسه امن پاسخ نداد.';

  @override
  String get beeEncryptionSealedNoKey =>
      'دستبند از قبل کلید دارد. آن را اینجا دریافت یا جای‌گذاری کنید، سپس دوباره وصل شوید.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'دستبند هنوز کلیدی ندارد و به توکن کامل 108 بایتی کلید Bee نیاز دارد. آن را با ورود به Bee دریافت کنید.';

  @override
  String get beeEncryptionInstallNoReply => 'دستبند به نصب کلید پاسخ نداد.';

  @override
  String get beeEncryptionInstallRejected => 'دستبند توکن کلید را رد کرد.';

  @override
  String get beeEncryptionNoSessionNonce => 'دستبند nonce نشست را ارسال نکرد.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'صدا می‌رسد اما رمزگشایی نمی‌شود. احتمالا کلید ذخیره‌شده متعلق به این دستبند نیست.';

  @override
  String get beeEncryptionSetupFailed => 'راه‌اندازی صدای رمزگذاری‌شده ناموفق بود. برای تلاش دوباره، دوباره وصل شوید.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return '$name شما میان‌افزار v$version را اجرا می‌کند که صدا را رمزگذاری می‌کند.\n\nOmi پس از دریافت کلید صوتی دستبند می‌تواند آن را رمزگشایی کند: تنظیمات دستگاه را باز کنید، روی کلید صوتی Bee بزنید، کلید را با ورود به Bee دریافت کنید یا کلیدی را که دارید جای‌گذاری کنید، سپس دوباره وصل شوید.\n\nتا زمانی که کلیدی اضافه نشود، ضبط صدا با این میان‌افزار کار نمی‌کند.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'کلید کپی شود؟';

  @override
  String get beeAudioKeyCopyBody =>
      'هر کسی که این کلید را داشته باشد می‌تواند صدای دستبند شما را رمزگشایی کند و برنامه‌های دیگر می‌توانند کلیپ‌بورد را بخوانند. فوراً آن را در جایی خصوصی جای‌گذاری کنید. Omi کلیپ‌بورد را پس از یک دقیقه پاک می‌کند.';

  @override
  String get restoreNoPlanHint =>
      'هیچ طرح فعالی یافت نشد. آیا خرید شما شامل Pro بود؟ برای دریافت لینک یا کد، ایمیل سفارش خود را بررسی کنید.';

  @override
  String get restoreEnterCode => 'وارد کردن کد';

  @override
  String get shopifyClaimUsed => 'این پیشنهاد قبلاً دریافت شده است.';

  @override
  String get shopifyClaimHasPlan => 'شما قبلاً یک طرح فعال دارید.';

  @override
  String get shopifyClaimRevoked => 'این پیشنهاد دیگر در دسترس نیست.';

  @override
  String get shopifyClaimInvalid => 'این لینک نامعتبر است. برای یافتن لینک اصلی، ایمیل سفارش خود را بررسی کنید.';

  @override
  String get shopifyClaimFailed => 'دریافت Omi Pro انجام نشد. لطفاً دوباره تلاش کنید.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro تا $date فعال است.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Omi Pro شما را پیدا کردیم';

  @override
  String get playRestoreUnavailableTitle => 'بازیابی کامل نشد';

  @override
  String get summaryReadingTranscript => 'درحال خواندن رونویسی…';

  @override
  String get summaryGeneratingTitle => 'درحال تولید عنوان…';

  @override
  String get summarySafeToLeave => 'در پس‌زمینه اجرا می‌شود · می‌توانید با خیال راحت خارج شوید';

  @override
  String get summaryStageTranscriptReady => 'رونویسی آماده است';

  @override
  String get summaryStageTitleAndActionItems => 'عنوان و وظایف';

  @override
  String get freePlanPhoneOnlyDesc =>
      'در طرح رایگان، متن‌نگاری روی گوشی شما انجام می‌شود. برای متن‌نگاری در فضای ابر، ارتقا دهید.';

  @override
  String get cloudHeldAudioBodyFree =>
      'هر بار زدن دکمه، یک ضبط را بدون خلاصه و با مصرف دقیقه‌های این ماه به متن مکالمه تبدیل می‌کند.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'این صدا به گفتگوهای ذخیره‌شده تعلق دارد، بنابراین گوشی شما نمی‌تواند آن را متن‌نگاری کند. برای متن‌نگاری ابری، به Omi Pro ارتقا دهید.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'گوشی شما هنگام شارژ شدن، $freeAmount را رایگان متن‌نگاری می‌کند. $linkedAmount باقی‌مانده به گفتگوهای ذخیره‌شده تعلق دارد و به Omi Pro نیاز دارد.';
  }

  @override
  String get continueOnThisPhone => 'ادامه روی این گوشی';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'متن‌نگاری ابری در $date پایان می‌یابد';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'متن‌نگاری ابری تا $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'با Omi Pro متن‌های مکالمه ابری فوری را داشته باشید. در غیر این صورت Omi به متن‌نگاری رایگان و نامحدود روی خود دستگاه تغییر می‌کند — شبانه و به‌طور خودکار هنگام شارژ شدن گوشی شما، یا هر زمان که بخواهید (باتری مصرف می‌کند).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'این گوشی نمی‌تواند روی خود دستگاه متن‌نگاری کند. برای ادامه متن‌نگاری پس از $date، به Omi Pro ارتقا دهید.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'چرا این گوشی نمی‌تواند متن‌نگاری کند';

  @override
  String get phoneHelpAndroid17Body =>
      'متن‌نگاری آفلاین روی اندروید ۱۷ برای جلوگیری از کرش، به‌طور موقت متوقف شده است. ضبط‌های شما با ایمنی روی گوشی شما می‌مانند — یا برای متن‌نگاری ابری فوری، به Omi Pro ارتقا دهید.';

  @override
  String get phoneHelpProcessorBody =>
      'متن‌نگاری روی خود دستگاه به پردازنده ۶۴ بیتی پشتیبانی‌شدهٔ گوشی نیاز دارد. ضبط‌های شما با ایمنی روی گوشی شما می‌مانند — یا برای متن‌نگاری ابری فوری، به Omi Pro ارتقا دهید.';

  @override
  String get phoneHelpUnavailableBody =>
      'متن‌نگاری روی خود دستگاه هنوز برای این گوشی یا زبان در دسترس نیست. ضبط‌های شما با ایمنی روی گوشی شما می‌مانند — یا برای متن‌نگاری ابری فوری، به Omi Pro ارتقا دهید.';

  @override
  String get phoneHelpLinkedTitle => 'چرا گوشی شما نمی‌تواند این را متن‌نگاری کند';

  @override
  String get phoneHelpLinkedBody =>
      'این صدا گفتار اضافه‌ای برای گفتگوهایی است که از قبل در فضای ابر ذخیره شده‌اند. متن‌نگاری آن روی گوشی شما، گفتگوهای تکراری ایجاد می‌کند. برای ادغام خودکار آن با گفتگوهای ذخیره‌شدهٔ خود، به Omi Pro ارتقا دهید.';

  @override
  String get phoneHelpHowTitle => 'متن‌نگاری روی گوشی چگونه کار می‌کند';

  @override
  String get phoneHelpChargingTitle => 'شبانه و هنگام شارژ، رایگان';

  @override
  String get phoneHelpChargingBody =>
      'Omi ضبط‌های نگه‌داشته‌شده را هنگام اتصال به برق به‌طور خودکار متن‌نگاری می‌کند (برای دانلود مدل گفتار، یک بار به وای‌فای نیاز دارد).';

  @override
  String get phoneHelpOnDemandTitle => 'هر زمان که بخواهید';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'برای پردازش فوری، $button را ضربه بزنید (باتری مصرف می‌کند).';
  }

  @override
  String get phoneHelpProTitle => 'فوری با Omi Pro';

  @override
  String get phoneHelpProBody =>
      'برای متن‌های مکالمه ابری بلادرنگ و برچسب‌های گوینده، بدون انتظار برای شارژر، ارتقا دهید.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name هنوز صدا را راه‌اندازی نکرده است. این پرامپت را کپی کنید و به $name بچسبانید تا بتواند به دکمه آویز شما پاسخ دهد.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'کپی پرامپت راه‌اندازی صدا';

  @override
  String leadAgentSentTo(String name) {
    return 'ارسال‌شده به $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'ارسال‌شده به $name · تحویل شد';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'ارسال‌شده به $name · در صف';
  }

  @override
  String get personaSourcesTitle => 'اجازه می‌دهید پرسونای شما از داده‌های خصوصی استفاده کند؟';

  @override
  String get personaSourcesPublishTitle => 'پرسونای خود را عمومی کنید؟';

  @override
  String personaSourcesPublicBody(String name) {
    return '«$name» عمومی است. هر کسی که با آن گفتگو می‌کند می‌تواند از هر چیزی که استفاده می‌کند بیاموزد.';
  }

  @override
  String get personaSourcesNow => 'در حال حاضر این می‌تواند شامل خاطرات خصوصی و گفتگوهای اخیر شما باشد.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'پس از آنکه «$name» عمومی شود، هر کسی که با آن گفتگو می‌کند می‌تواند از هر چیزی که استفاده می‌کند بیاموزد. انتخاب کنید که چه چیزی باشد.';
  }

  @override
  String get personaSourcesPublicOnly => 'استفاده فقط از داده‌های عمومی';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'فقط خاطراتی که عمومی تنظیم شده‌اند و پست‌های X متصل شما. Omi پرسونای شما و توضیح آن را مطابق با آن بازنویسی می‌کند.';

  @override
  String get personaSourcesAllow => 'اجازه استفاده از داده‌های خصوصی';

  @override
  String get personaSourcesAllowDetail =>
      'همچنین خاطرات خصوصی و گفتگوهای اخیر شما. افراد دیگر ممکن است متوجه محتوای آن‌ها شوند.';

  @override
  String get personaSourcesLater =>
      'تا وقتی انتخاب نکنید چیزی تغییر نمی‌کند. می‌توانید در تنظیمات، زیر داده‌ها و حریم خصوصی، پاسخ دهید یا آن را تغییر دهید.';

  @override
  String get personaSourcesChangeLater => 'می‌توانید بعداً آن را در تنظیمات، زیر داده‌ها و حریم خصوصی تغییر دهید.';

  @override
  String get personaSourcesSavedPublicOnly => 'ذخیره شد. Omi در حال بازنویسی پرسونای شماست.';

  @override
  String get personaSourcesSavedAllowed => 'ذخیره شد. پرسونای شما می‌تواند از داده‌های خصوصی استفاده کند.';

  @override
  String get personaSourcesSetting => 'پرسونای عمومی';

  @override
  String get personaSourcesSettingDetail => 'افراد چه چیزی می‌توانند از پرسونای شما بیاموزند';

  @override
  String get personaSourcesStatePublicOnly => 'فقط از خاطرات عمومی و پست‌های X استفاده می‌کند';

  @override
  String get personaSourcesStateAllowed => 'می‌تواند از خاطرات خصوصی و گفتگوها استفاده کند';

  @override
  String get personaSourcesStateUnanswered => 'هنوز انتخاب نشده است. می‌تواند از گفتگوهای اخیر استفاده کند';

  @override
  String get freshNoOmiGetOne => 'Omi ندارید؟ یکی تهیه کنید';

  @override
  String get freshKickerPrivacy => 'حریم خصوصی';

  @override
  String get freshDataEncrypted => 'رمزگذاری‌شده';

  @override
  String get freshDataEncryptedDetail => 'هنگام انتقال و ذخیره‌سازی';

  @override
  String get freshDataOpenSource => 'متن‌باز';

  @override
  String get freshDataOpenSourceDetail => 'همه می‌توانند ببینند چه کاری انجام می‌دهد';

  @override
  String get freshDataDelete => 'حذف در هر زمان';

  @override
  String get freshDataDeleteDetail => 'هر گفتگو یا همهٔ داده‌هایتان';

  @override
  String get freshKickerImportant => 'مهم';

  @override
  String get freshPermissionsTitle => 'اطلاع‌رسانی‌ها و مکان را روشن کنید';

  @override
  String get freshPermissionsNoteIphone => 'iPhone شما برای هر کدام جداگانه اجازه می‌گیرد.';

  @override
  String get freshPermissionsNotePhone => 'تلفن شما برای هر کدام جداگانه اجازه می‌گیرد.';

  @override
  String get freshSampleNotification => 'گفتگو با Sam: ۳ پیگیری';

  @override
  String get freshSamplePlace => 'قهوه با Sam';

  @override
  String get freshSamplePlaceDetail => 'مرکز شهر · ۱۰:۳۰';

  @override
  String get freshNotificationsOffTitle => 'اطلاع‌رسانی‌ها خاموش است';

  @override
  String get freshNotificationsOffBody => 'وقتی خلاصه‌ها یا وظایف آماده می‌شوند، هشداری دریافت نمی‌کنید.';

  @override
  String get freshLocationOffTitle => 'مکان خاموش است';

  @override
  String get freshLocationOffBody => 'محل انجام گفتگوهایتان نشان داده نمی‌شود.';

  @override
  String get freshTurnOnInSettings => 'روشن کردن در تنظیمات';

  @override
  String get freshContinueWithout => 'در هر صورت ادامه دهید';

  @override
  String get freshMoreLanguages => 'زبان‌های بیشتر';

  @override
  String get freshRedLightReady => 'چراغ قرمز یعنی آمادهٔ اتصال است.';

  @override
  String get freshKickerTour => 'آشنایی';

  @override
  String get freshTourBody => 'یک آشنایی عملی و سریع. حدود ۲ دقیقه.';

  @override
  String get freshKickerAsk => 'پرسش';

  @override
  String get freshAskTitle => 'Omi می‌تواند به سؤالاتتان پاسخ دهد';

  @override
  String get freshOneShortPress => 'یک فشار کوتاه';

  @override
  String get freshAskOutLoud => 'هر سؤالی دارید بلند بپرسید';

  @override
  String get freshPressAgain => 'وقتی تمام شد، دوباره دکمه را فشار دهید';

  @override
  String get freshVoiceOffDetail => 'پاسخ‌ها فقط روی صفحه می‌مانند';

  @override
  String get freshVoiceHeadphonesDetail => 'خصوصی، فقط در گوش شما';

  @override
  String get freshVoiceAlwaysDetail => 'بلندگوی تلفن، وقتی هدفون وصل نیست';

  @override
  String get freshKickerPower => 'روشن و خاموش';

  @override
  String get freshTurnOffTitle => 'Omi خود را خاموش کنید';

  @override
  String get freshTurnOffDetail => 'چراغ خاموش می‌شود و Omi هم خاموش می‌شود';

  @override
  String get freshTurnOnTitle => 'Omi خود را دوباره روشن کنید';

  @override
  String get freshTurnOnPress => 'دکمه را یک بار فشار دهید';

  @override
  String get freshTurnOnDetail => 'Omi می‌لرزد و دوباره ضبط را شروع می‌کند';

  @override
  String get freshLightBlue => 'آبی';

  @override
  String get freshLightRed => 'قرمز';

  @override
  String get freshLightNone => 'بدون چراغ';

  @override
  String get freshLightReady => 'آمادهٔ اتصال';

  @override
  String get freshDoubleTapTitle => 'انتخاب کنید دو ضربه چه کاری انجام دهد';

  @override
  String get freshMuteDetail => 'وقتی حریم خصوصی می‌خواهید، ضبط را متوقف کنید';

  @override
  String get freshEndDetail => 'ذخیرهٔ گفتگو و شروع گفتگوی جدید';

  @override
  String get freshStarDetail => 'علامت‌گذاری به‌عنوان مهم';

  @override
  String get freshAskSummary => 'فشار دهید، صحبت کنید، دوباره فشار دهید';

  @override
  String get freshVoiceAnswers => 'پاسخ‌های صوتی';

  @override
  String get freshHoldButton => 'دکمه را نگه دارید';

  @override
  String get freshReplay => 'هر زمان خواستید، این آشنایی را از تنظیمات دوباره ببینید.';

  @override
  String get freshKickerFirstRecording => 'اولین ضبط';

  @override
  String get freshWorkTitle => 'شغل شما چیست؟';

  @override
  String get freshWorkFounder => 'بنیان‌گذار';

  @override
  String get freshWorkManager => 'مدیر';

  @override
  String get freshWorkEngineer => 'مهندس';

  @override
  String get freshWhyTitle => 'چرا Omi؟';

  @override
  String get freshChooseAny => 'هر چند مورد که می‌خواهید';

  @override
  String get freshWhyMeetings => 'جلسه‌ها';

  @override
  String get freshWhyStudying => 'درس خواندن';

  @override
  String get freshKickerOneQuestion => 'یک سؤال';

  @override
  String get freshKickerAiTools => 'ابزارهای هوش مصنوعی';

  @override
  String get freshAiToolsTitle => 'به هوش مصنوعی‌تان گوش شنوا بدهید';

  @override
  String freshAiToolsConnect(String app) {
    return 'اتصال $app';
  }

  @override
  String get freshKickerAlmostThere => 'تقریباً تمام شد';

  @override
  String get freshUseOnMac => 'استفاده از Omi در Mac';

  @override
  String get freshWhileYouWait => 'تا وقتی منتظرید';

  @override
  String get freshTrialReminder => 'پیش از پایان دورهٔ آزمایشی به شما یادآوری می‌کنیم.';

  @override
  String get doubleTapAskOmi => 'از Omi بپرسید (ضربه تکی غیرفعال)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'خلاصه تغییر کرده است، بنابراین ویرایش شما ذخیره نشد. برای دیدن متن خود روی خلاصه دو بار ضربه بزنید.';

  @override
  String taskAppNotDefault(String appName) {
    return 'انتخاب شما ذخیره شد، اما $appName هنوز کارهای شما را دریافت نمی‌کند.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName پایان به‌روزرسانی را تأیید نکرد. کمی صبر کنید، سپس برای بررسی نسخهٔ آن دوباره امتحان کنید.';
  }

  @override
  String get omiStillPaused => 'Omi هنوز متوقف است';

  @override
  String get phoneCallNumberInvalid => 'این شماره تلفن درست به نظر نمی‌رسد. آن را بررسی کنید یا کد کشور را اضافه کنید.';

  @override
  String get planChangedNowMessage => 'طرح جدید شما اکنون فعال است.';

  @override
  String get planChangedAfterTrialMessage =>
      'دوره آزمایشی رایگان شما ادامه دارد. طرح جدید شما پس از پایان آن شروع می‌شود.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'تغییر زمان‌بندی شد! طرح سالانه شما تا پایان دوره صورت‌حساب شما ادامه دارد و سپس به‌طور خودکار به ماهانه تغییر می‌کند.';

  @override
  String get transcriptLineChanged => 'این خط هنگام ویرایش شما تغییر کرد. برای اصلاح آن، دوباره بازش کنید.';

  @override
  String get aiGenIconFailedSendAgain =>
      'برنامه‌تان آماده است، اما ساخت آیکون آن ناموفق بود. پرامپتتان را دوباره بفرستید تا فقط ساخت آیکون دوباره امتحان شود.';

  @override
  String get summaryTranscriptionFailedTitle => 'رونویسی نشد';

  @override
  String get tasksLoadFailed => 'بارگذاری وظایف شما ناموفق بود.';

  @override
  String get couldNotLoadTask => 'بارگذاری این وظیفه ناموفق بود';

  @override
  String get homeLockedProcess => 'برای پردازش ضربه بزنید';

  @override
  String get processingLimitReached => 'سقف ماهانه پر شده است';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'پردازش $count ضبط؟',
      one: 'پردازش $count ضبط؟',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'حدود $count دقیقه',
      one: 'حدود $count دقیقه',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'حدود $hours ساعت',
      one: 'حدود $hours ساعت',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'در انتظار صدا';

  @override
  String get agentHandoffNotDelivered => 'تحویل داده نشد';

  @override
  String get agentHandoffUnconfirmedTitle => 'تأیید نشده';

  @override
  String agentHandoffUnconfirmed(String name) {
    return 'شاید $name این را قبلاً دریافت کرده باشد. پیش از درخواست دوباره، $name را بررسی کنید.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name به سقف مجاز خود رسیده است';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name متصل نیست';
  }

  @override
  String get agentHandoffDeclined => 'ارسال نشد. Omi خودش نمی‌تواند این کار را انجام دهد.';

  @override
  String get agentHandoffEarlierMessages => 'پیام‌های اخیر گفتگو هم همراه آن ارسال می‌شوند.';

  @override
  String get agentHandoffIncluded => 'در درخواستی بعدی گنجانده شد.';

  @override
  String get agentHandoffAsksOnce => 'دفعهٔ بعد Omi مستقیم ارسال می‌کند، در صورت نیاز همراه با پیام‌های اخیر.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name به‌جای Omi به دکمه آویز شما هم پاسخ می‌دهد. می‌توانید این را در ادغام‌ها تغییر دهید.';
  }

  @override
  String get pendantButtonTitle => 'دکمه آویز';

  @override
  String get pendantButtonOmiDetail => 'به دکمه آویز شما پاسخ می‌دهد';

  @override
  String pendantButtonPressOnce(String name) {
    return 'برای صحبت با $name یک بار فشار دهید';
  }

  @override
  String get pendantButtonNeedsSetup => 'نیاز به راه‌اندازی صدا دارد';

  @override
  String get pendantButtonSendTest => 'ارسال تست';

  @override
  String get pendantButtonTestDelivered => 'تحویل داده شد';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'در $latencyMs میلی‌ثانیه تحویل شد';
  }

  @override
  String get pendantButtonTestNotConfigured => 'صندوق ورودی صدا هنوز پیکربندی نشده است';

  @override
  String get pendantButtonTestNotListening => 'ایجنت در حال حاضر گوش نمی‌دهد';

  @override
  String get pendantButtonTestWakeUnavailable => 'سرویس بیدار کردن در دسترس نیست — دوباره تلاش کنید';

  @override
  String get pendantButtonTestTimeout => 'مهلت انتظار برای Webhook تمام شد';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL رد شد';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook کد $code را برگرداند';
  }

  @override
  String get pendantButtonTestRateLimited => 'تست‌های زیادی ارسال شده است. یک دقیقه صبر کنید و دوباره تلاش کنید.';

  @override
  String get pendantButtonTestFailed => 'ارسال تست انجام نشد. دوباره تلاش کنید.';

  @override
  String get updatePaymentMethod => 'به‌روزرسانی روش پرداخت';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'صدای بدون نسخه پشتیبان تأییدشده ($duration) ممکن است برای همیشه از دست برود.';
  }

  @override
  String get exportIncomplete => 'Omi نتوانست همه داده‌های شما را بگنجاند. هیچ فایلی به اشتراک گذاشته نشد.';

  @override
  String get exportSaveFailed => 'ذخیره خروجی در این دستگاه انجام نشد. فضای موجود را بررسی کنید و دوباره تلاش کنید.';

  @override
  String get syncInvalidFile => 'Omi نتوانست فایلی با این قالب را بارگذاری کند. برای راهنمایی با پشتیبانی تماس بگیرید.';

  @override
  String get transcriptReadUnavailable => 'در حال حاضر نمی‌توانیم این متن مکالمه را بارگذاری کنیم.';

  @override
  String get connectDotStepPaste => 'پیام کپی‌شده را در Dot خود بچسبانید';

  @override
  String get connectDotSetUp => 'راه‌اندازی در Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'آفلاین · $time به‌روزرسانی شد';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'بازخوانی نشد · $time به‌روزرسانی شد';
  }

  @override
  String homeLastUpdated(String time) {
    return 'آخرین به‌روزرسانی: $time';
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
  String get batteryAfterFirstCharge => 'باتری پس از اولین شارژ نمایش داده می‌شود (حدود ۲۰ تا ۳۰ دقیقه)';

  @override
  String get batteryChargingFirstReading => 'درحال شارژ باتری · نمایش تا حدود ۲۰ تا ۳۰ دقیقه دیگر';

  @override
  String get batteryFirstChargeFullLabel => 'شارژ کامل';

  @override
  String get batteryFirstChargeFullValue => 'حدود ۴۵ تا ۶۰ دقیقه';

  @override
  String get batteryFirstChargeReliableLabel => 'نمایش قابل اعتماد';

  @override
  String get batteryFirstChargeReliableValue => 'حدود ۲۰ تا ۳۰ دقیقه روی شارژر';

  @override
  String get batteryFirstChargeSheetBody =>
      'درصد باتری Omi شما پس از اولین شارژ قابل اعتماد می‌شود. تا آن زمان، آن را پنهان می‌کنیم تا عدد نادرستی نبینید.';

  @override
  String get batteryFirstChargeSheetTitle => 'نمایش باتری';

  @override
  String get batteryFirstChargeUnplugTip =>
      'هنگام شارژ، ممکن است نمایش پنهان بماند تا زمانی که Omi را برای لحظه‌ای از شارژر بردارید.';

  @override
  String get pairingEmptyBlue => 'چراغ آبی روشن است؟ اتصال Omi را از گوشی دیگر خود قطع کنید.';

  @override
  String get pairingEmptyRed => 'چراغ قرمز ثابت یا چشمک‌زن است؟ Omi را نزدیک آیفون خود نگه دارید.';

  @override
  String get pairingEmptyWake => 'چراغی روشن نیست؟ یک بار دکمه Omi را فشار دهید. هنوز روشن نشد؟ آن را شارژ کنید.';

  @override
  String get useLocationInChat => 'استفاده از موقعیت مکان در گفتگو';

  @override
  String get useLocationInChatDesc =>
      'موقعیت مکان خود را با گفتگوی Omi و جستجوی وب به اشتراک بگذارید تا پاسخ‌های محلی مانند آب‌وهوا و مکان‌های نزدیک دریافت کنید.';

  @override
  String get pairingTurnBluetoothOn => 'روشن کردن بلوتوث';

  @override
  String get pairingAndroidBluetoothOff => 'بلوتوث خاموش است. برای یافتن Omi خود آن را روشن کنید.';

  @override
  String get pairingBluetoothWaiting => 'Omi به محض آماده شدن بلوتوث جستجو را شروع می‌کند.';

  @override
  String get pairingBluetoothUnavailable => 'تنظیمات بلوتوث گوشی خود را بررسی کنید و دوباره تلاش کنید.';

  @override
  String get pairingNearbyDevices => 'اجازه دستگاه‌های نزدیک';

  @override
  String get pairingNearbyReason => 'Omi برای یافتن و اتصال به دستگاه پوشیدنی شما به این مجوز نیاز دارد.';

  @override
  String get pairingLocationReason => 'این نسخه از اندروید برای یافتن Omi شما به دسترسی به موقعیت مکانی نیاز دارد.';

  @override
  String get pairingNearbySettings => 'در تنظیمات، روی مجوزها ضربه بزنید و دستگاه‌های نزدیک را برای Omi مجاز کنید.';

  @override
  String get pairingLocationSettings =>
      'در تنظیمات، روی مجوزها ضربه بزنید و موقعیت مکانی را برای Omi هنگام استفاده از اپلیکیشن مجاز کنید.';

  @override
  String get pairingBluetoothOffTitle => 'بلوتوث را روشن کنید';

  @override
  String get pairingBluetoothWaitingTitle => 'در انتظار بلوتوث';

  @override
  String get pairingBluetoothUnavailableTitle => 'بلوتوث در دسترس نیست';

  @override
  String get setupGetOmiDevice => 'خرید Omi';

  @override
  String get pairingErrorTryAgain => 'اتصال برقرار نشد. دوباره تلاش کنید.';
}
