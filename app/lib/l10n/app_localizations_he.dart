// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Hebrew (`he`).
class AppLocalizationsHe extends AppLocalizations {
  AppLocalizationsHe([String locale = 'he']) : super(locale);

  @override
  String get chunkTimelineSharing => 'שיתוף דוחות על אמינות ההקלטה';

  @override
  String get chunkTimelineSharingDescription =>
      'שלחו לתמיכה של Omi את זמני ההקלטה, מצב ההעלאה ומצב המכשיר כדי לעזור בבדיקת הקלטות חסרות. הדוחות אינם כוללים שמע או תמלילים.';

  @override
  String get sessionExpiredSignInAgain => 'ההפעלה פגה — יש להתחבר שוב.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'שיחה';

  @override
  String get transcriptTab => 'תמלול';

  @override
  String get actionItemsTab => 'משימות';

  @override
  String get deleteConversationTitle => 'מחיקת שיחה?';

  @override
  String get conversationDeleteCloudWarning =>
      'העותקים בענן יימחקו מהחשבון שלך ומכל המכשירים המסונכרנים. בתום הזמן לביטול הפעולה, המחיקה תהיה סופית.';

  @override
  String get deleteConversationMessage =>
      'גם המשימות, ההקלטות והזיכרונות הקשורים יימחקו. זיכרונות שכתבת או ערכת יישמרו.';

  @override
  String get confirm => 'אישור';

  @override
  String get cancel => 'ביטול';

  @override
  String get ok => 'אוקיי';

  @override
  String get delete => 'מחיקה';

  @override
  String get add => 'הוסף';

  @override
  String get update => 'עדכון';

  @override
  String get save => 'שמור';

  @override
  String get edit => 'עריכה';

  @override
  String get close => 'סגור';

  @override
  String get clear => 'נקה';

  @override
  String get copyTranscript => 'העתק תמלול';

  @override
  String get copySummary => 'העתק סיכום';

  @override
  String get copyConversationId => 'העתק מזהה שיחה';

  @override
  String get conversationIdCopied => 'מזהה השיחה הועתק ללוח';

  @override
  String get testPrompt => 'בדוק הנושא';

  @override
  String get reprocessConversation => 'עבד מחדש שיחה';

  @override
  String get deleteConversation => 'מחק שיחה';

  @override
  String get contentCopied => 'התוכן הועתק ללוח הגזוזים';

  @override
  String get failedToUpdateStarred => 'כשל בעדכון מצב כוכב.';

  @override
  String get conversationUrlNotShared => 'לא ניתן היה לשתף את כתובת ה-URL של השיחה.';

  @override
  String get errorProcessingConversation => 'שגיאה בעיבוד השיחה. אנא נסה שוב מאוחר יותר.';

  @override
  String get noInternetConnection => 'אין חיבור לאינטרנט';

  @override
  String get unableToDeleteConversation => 'לא ניתן למחוק שיחה';

  @override
  String get somethingWentWrong => 'משהו השתבש! אנא נסה שוב מאוחר יותר.';

  @override
  String get copyErrorMessage => 'העתק הודעת שגיאה';

  @override
  String get errorCopied => 'הודעת השגיאה הועתקה ללוח הגזוזים';

  @override
  String get remaining => 'נותר';

  @override
  String get loading => 'טוען…';

  @override
  String get loadingDuration => 'טוען משך זמן…';

  @override
  String secondsCount(int count) {
    return '$count שניות';
  }

  @override
  String get people => 'אנשים';

  @override
  String get addNewPerson => 'הוסף אדם חדש';

  @override
  String get editPerson => 'ערוך אדם';

  @override
  String get createPersonHint => 'צור אדם חדש והדרך את Omi להכיר את קולם!';

  @override
  String get speechProfile => 'פרופיל קולי';

  @override
  String sampleNumber(int number) {
    return 'דוגמה $number';
  }

  @override
  String get settings => 'הגדרות';

  @override
  String get language => 'שפה';

  @override
  String get selectLanguage => 'בחר שפה';

  @override
  String get deleting => 'מוחק…';

  @override
  String get pleaseCompleteAuthentication => 'אנא השלם אימות בדפדפן שלך. לאחר שתסיים, חזור לאפליקציה.';

  @override
  String get failedToStartAuthentication => 'כשל בהתחלת אימות';

  @override
  String get importStarted => 'היבוא החל! תקבל הודעה כאשר הוא יסתיים.';

  @override
  String get failedToStartImport => 'כשל בהתחלת ייבוא. אנא נסה שוב.';

  @override
  String get couldNotAccessFile => 'לא ניתן היה לגשת לקובץ שנבחר';

  @override
  String get askOmi => 'שאל את Omi';

  @override
  String get done => 'בוצע';

  @override
  String get disconnected => 'מנותק';

  @override
  String get searching => 'חיפוש';

  @override
  String get connectDevice => 'התחבר למכשיר';

  @override
  String get monthlyLimitReached => 'הגעת למגבלה החודשית שלך.';

  @override
  String get checkUsage => 'בדוק שימוש';

  @override
  String get syncingRecordings => 'סינכרון הקלטות';

  @override
  String get recordingsToSync => 'הקלטות לסינכרון';

  @override
  String get allCaughtUp => 'הכל עדכני';

  @override
  String get sync => 'סינכרון';

  @override
  String get pendantUpToDate => 'התליון עדכני';

  @override
  String get allRecordingsSynced => 'כל ההקלטות סונכרנו';

  @override
  String get syncingInProgress => 'סינכרון בתהליך';

  @override
  String get readyToSync => 'מוכן לסינכרון';

  @override
  String get tapSyncToStart => 'הקש סינכרון להתחלה';

  @override
  String get pendantStopQuestionTitle => 'למה הפסקת לענוד את התליון?';

  @override
  String get pendantStopReasonUncomfortable => 'לא נוח לענוד';

  @override
  String get pendantStopReasonHabit => 'שכחתי או שמעולם לא התרגלתי';

  @override
  String get pendantStopReasonCharging => 'הטעינה מעצבנת';

  @override
  String get pendantStopReasonValue => 'לא מספיק שימושי';

  @override
  String get pendantStopReasonDevice => 'בעיה במכשיר';

  @override
  String get pendantStopReasonOther => 'אחר';

  @override
  String get pendantStopOptionalNote => 'הוסף הערה (אופציונלי)';

  @override
  String get pendantStopSendNote => 'שלח הערה';

  @override
  String get pendantStopQuestionThanks => 'תודה ששיתפת את המשוב שלך';

  @override
  String get pendantNotConnected => 'התליון לא מחובר. התחבר כדי לסנכרן.';

  @override
  String get everythingSynced => 'הכל כבר סונכרן.';

  @override
  String get recordingsNotSynced => 'יש לך הקלטות שעדיין לא סונכרנו.';

  @override
  String get syncingBackground => 'נמשיך לסנכרן את ההקלטות שלך ברקע.';

  @override
  String get noConversationsYet => 'אין שיחות עדיין';

  @override
  String get noStarredConversations => 'אין שיחות מכוכבות';

  @override
  String get starConversationHint => 'כדי להוסיף כוכב לשיחה, פתח אותה והקש על אייקון הכוכב בכותרת.';

  @override
  String get searchConversations => 'חפש שיחות';

  @override
  String selectedCount(int count) {
    return '$count נבחרו';
  }

  @override
  String get merge => 'מזג';

  @override
  String get mergeConversations => 'מזג שיחות';

  @override
  String mergeConversationsMessage(int count) {
    return 'פעולה זו תשלב $count שיחות לאחת. השיחות המקוריות יימחקו ולא ניתן יהיה לשחזר אותן.';
  }

  @override
  String get mergingInBackground => 'מיזוג ברקע. זה אולי ייקח רגע.';

  @override
  String get failedToStartMerge => 'כשל בהתחלת מיזוג';

  @override
  String get askAnything => 'שאל כל דבר';

  @override
  String get noMessagesYet => 'אין הודעות עדיין!\nלמה לא תתחיל שיחה?';

  @override
  String get deletingMessages => 'מוחק את ההודעות שלך מהזיכרון של Omi…';

  @override
  String get messageCopied => '✨ הודעה הועתקה ללוח הגזוזים';

  @override
  String get cannotReportOwnMessage => 'אתה לא יכול לדווח על ההודעות שלך.';

  @override
  String get reportMessage => 'דווח על הודעה';

  @override
  String get reportMessageConfirm => 'לדווח על ההודעה הזו?';

  @override
  String get messageReported => 'הודעה דווחה בהצלחה.';

  @override
  String get thankYouFeedback => 'תודה על הקבלת הדעות!';

  @override
  String get clearChat => 'נקה צ\'ט';

  @override
  String get clearChatConfirm => 'כל ההודעות בצ\'אט הזה יימחקו. לא ניתן לבטל זאת.';

  @override
  String get maxFilesLimit => 'אתה יכול להעלות רק 4 קבצים בכל פעם';

  @override
  String get chatWithOmi => 'צ\'ט עם Omi';

  @override
  String get apps => 'אפליקציות';

  @override
  String get noAppsFound => 'לא נמצאו אפליקציות';

  @override
  String get tryAdjustingSearch => 'נסה להתאים את החיפוש או את המסננים שלך';

  @override
  String get createYourOwnApp => 'צור את האפליקציה שלך';

  @override
  String get searchApps => 'חפש אפליקציות';

  @override
  String get myApps => 'נוצר על ידי';

  @override
  String get installedApps => 'אפליקציות מותקנות';

  @override
  String get unableToFetchApps => 'לא ניתן להביא אפליקציות :(\n\nבדוק את חיבור האינטרנט שלך ונסה שוב.';

  @override
  String get aboutOmi => 'על Omi';

  @override
  String get privacyPolicy => 'מדיניות הפרטיות';

  @override
  String get visitWebsite => 'בקר בדף הבית';

  @override
  String get helpOrInquiries => 'עזרה או שאלות?';

  @override
  String get joinCommunity => 'הצטרף לקהילה!';

  @override
  String get deleteAccountTitle => 'מחיקת חשבון';

  @override
  String get deleteAccountConfirm => 'האם אתה בטוח שברצונך למחוק את החשבון שלך?';

  @override
  String get cannotBeUndone => 'לא ניתן לבטל זאת.';

  @override
  String get allDataErased => 'הזיכרונות והשיחות שלך יימחקו.';

  @override
  String get appsDisconnected => 'האפליקציות והשילובים שלך ינותקו.';

  @override
  String get exportBeforeDelete =>
      'אתה יכול לייצא את הנתונים שלך לפני מחיקת החשבון, אך לאחר מחיקה, לא ניתן להחזיר אותם.';

  @override
  String get deleteAccountCheckbox =>
      'אני מבין שמחיקת החשבון שלי היא קבע וכל הנתונים, כולל זיכרונות ושיחות, יימחקו ולא יוכלו להיאחזר.';

  @override
  String get areYouSure => 'האם אתה בטוח?';

  @override
  String get deleteAccountFinal =>
      'פעולה זו בלתי הפיכה ותמחק לצמיתות את החשבון שלך ואת כל הנתונים המשויכים. האם אתה בטוח שברצונך להמשיך?';

  @override
  String get deleteNow => 'מחק עכשיו';

  @override
  String get goBack => 'חזור';

  @override
  String get checkBoxToConfirm => 'סמן את התיבה כדי לאשר שאתה מבין שמחיקת החשבון שלך היא קבע ובלתי הפיכה.';

  @override
  String get profile => 'פרופיל';

  @override
  String get name => 'שם';

  @override
  String get email => 'דוא\"ל';

  @override
  String get customVocabulary => 'אוצר מילים מותאם';

  @override
  String get identifyingOthers => 'זיהוי אחרים';

  @override
  String get paymentMethods => 'שיטות תשלום';

  @override
  String get conversationDisplay => 'תצוגת שיחה';

  @override
  String get dataPrivacy => 'פרטיות הנתונים';

  @override
  String get userId => 'מזהה משתמש';

  @override
  String get notSet => 'לא הוגדר';

  @override
  String get userIdCopied => 'מזהה המשתמש הועתק ללוח הגזוזים';

  @override
  String get systemDefault => 'ברירת מחדל של מערכת';

  @override
  String get planAndUsage => 'תוכנית ושימוש';

  @override
  String get offlineSync => 'סינכרון במצב לא מחובר';

  @override
  String get autoSync => 'סנכרון אוטומטי';

  @override
  String get autoSyncDescription => 'סנכרן אוטומטית הקלטות לא מקוונות כשהמכשיר שלך מתחבר';

  @override
  String get omiButtonActions => 'פעולות כפתור Omi';

  @override
  String get deviceSettings => 'הגדרות המכשיר';

  @override
  String get integrations => 'אינטגרציות';

  @override
  String get suggestFeature => 'הצעת תכונה';

  @override
  String get helpCenter => 'מרכז עזרה';

  @override
  String get developerSettings => 'הגדרות מפתח';

  @override
  String get getOmiForMac => 'קבל Omi ל-Mac';

  @override
  String get referralProgram => 'תוכנית הפניה';

  @override
  String get signOut => 'התנתקות';

  @override
  String get appAndDeviceCopied => 'פרטי אפליקציה ומכשיר הועתקו';

  @override
  String get wrapped2025 => 'Wrapped 2025';

  @override
  String get yourPrivacyYourControl => 'הפרטיות שלך, השליטה שלך';

  @override
  String get learnMore => 'למד עוד…';

  @override
  String get dataProtectionLevel => 'רמת הגנה נתונים';

  @override
  String get appAccess => 'גישה אפליקציה';

  @override
  String get appAccessDesc => 'האפליקציות הבאות יכולות לגשת לנתונים שלך. הקש על אפליקציה כדי לנהל את ההרשאות שלה.';

  @override
  String get noAppsExternalAccess => 'אף אפליקציה מותקנת אין גישה חיצונית לנתונים שלך.';

  @override
  String get deviceName => 'שם המכשיר';

  @override
  String get deviceId => 'מזהה המכשיר';

  @override
  String get firmware => 'Firmware';

  @override
  String get sdCardSync => 'סינכרון כרטיס SD';

  @override
  String get hardwareRevision => 'גרסת חומרה';

  @override
  String get modelNumber => 'מספר דגם';

  @override
  String get manufacturer => 'יצרן';

  @override
  String get doubleTap => 'לחץ כפול';

  @override
  String get ledBrightness => 'בהיקות LED';

  @override
  String get micGain => 'הגברת מיקרופון';

  @override
  String get disconnect => 'התנתק';

  @override
  String get forgetDevice => 'שכח מכשיר';

  @override
  String get chargingIssues => 'בעיות טעינה';

  @override
  String get disconnectDevice => 'התנתק מכשיר';

  @override
  String get unpairDevice => 'בטל זיווג מכשיר';

  @override
  String get unpairAndForget => 'בטל זיווג ושכח מכשיר';

  @override
  String get deviceDisconnectedMessage => 'ה-Omi שלך נותק 😔';

  @override
  String get deviceUnpairedMessage =>
      'מכשיר לא זוווג. עבור להגדרות > Bluetooth ושכח את המכשיר כדי להשלים את הביטול זיווג.';

  @override
  String get unpairDialogTitle => 'בטל זיווג מכשיר';

  @override
  String get unpairDialogMessage =>
      'פעולה זו תבטל את זיווג המכשיר כדי שניתן יהיה להתחברות אותו לטלפון אחר. תצטרך לעבור להגדרות > Bluetooth ולשכוח את המכשיר כדי להשלים את התהליך.';

  @override
  String get deviceLastKnownLocation => 'המיקום האחרון הידוע';

  @override
  String get deviceApproximateLocation => 'מיקום אחרון משוער';

  @override
  String deviceLastSeenWhen(String when) {
    return 'נראה לאחרונה $when';
  }

  @override
  String get deviceLastSeenJustNow => 'נראה לאחרונה ממש עכשיו';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'המיקום נשמר $when, לפני ההתנתקות';
  }

  @override
  String get openInMaps => 'פתח במפות';

  @override
  String get deviceSaveLastLocation => 'שמור מיקום אחרון';

  @override
  String get deviceSaveLastLocationDesc => 'אפשר גישה למיקום כדי לראות היכן המכשיר שלך מתנתק בפעם הבאה.';

  @override
  String get deviceNotConnected => 'מכשיר לא מחובר';

  @override
  String get connectDeviceMessage => 'התחבר לעצמך Omi כדי לגשת\nלהגדרות מכשיר וקילוף';

  @override
  String get deviceInfoSection => 'מידע מכשיר';

  @override
  String get customizationSection => 'התאמה אישית';

  @override
  String get hardwareSection => 'חומרה';

  @override
  String get v2Undetected => 'סנכרון לא מקוון אינו זמין';

  @override
  String get v2UndetectedMessage =>
      'סנכרון לא מקוון דורש מכשיר Omi מחובר עם אחסון בכרטיס SD. המכשיר הנוכחי שלך אינו תומך בכך.';

  @override
  String get endConversation => 'סיים שיחה';

  @override
  String get pauseResume => 'השהה/המשך';

  @override
  String get starConversation => 'כוכב שיחה';

  @override
  String get doubleTapAction => 'פעולת לחיצה כפולה';

  @override
  String get endAndProcess => 'סיים ועבד שיחה';

  @override
  String get pauseResumeRecording => 'השהה/המשך הקלטה';

  @override
  String get starOngoing => 'כוכב שיחה מתמשכת';

  @override
  String get off => 'כבוי';

  @override
  String get max => 'מקסימום';

  @override
  String get mute => 'השתק';

  @override
  String get quiet => 'שקט';

  @override
  String get normal => 'רגיל';

  @override
  String get high => 'גבוה';

  @override
  String get micGainDescMuted => 'המיקרופון מושתק';

  @override
  String get micGainDescLow => 'שקט מאוד - לסביבות רועשות';

  @override
  String get micGainDescModerate => 'שקט - לרעש בינוני';

  @override
  String get micGainDescNeutral => 'ניטרלי - הקלטה מאוזנת';

  @override
  String get micGainDescSlightlyBoosted => 'מוגבר מעט - שימוש רגיל';

  @override
  String get micGainDescBoosted => 'מוגבר - לסביבות שקטות';

  @override
  String get micGainDescHigh => 'גבוה - לקולות רחוקים או קשים';

  @override
  String get micGainDescVeryHigh => 'גבוה מאוד - למקורות שקטים מאוד';

  @override
  String get micGainDescMax => 'מקסימום - השתמש בזהירות';

  @override
  String get developerSettingsTitle => 'הגדרות מפתח';

  @override
  String get saving => 'שומר…';

  @override
  String get beta => 'בטא';

  @override
  String get transcription => 'תמלול';

  @override
  String get conversationTimeout => 'תגבול זמן שיחה';

  @override
  String get conversationTimeoutConfig => 'כמה זמן Omi ממתין בשקט לפני שהוא מסיים שיחה';

  @override
  String get importData => 'ייבוא נתונים';

  @override
  String get debugDiagnostics => 'ניפוי באגים ואבחון';

  @override
  String get endpointUrl => 'כתובת URL של נקודה קצה';

  @override
  String get noApiKeys => 'אין מפתחות API עדיין';

  @override
  String get createKeyToStart => 'צור מפתח כדי להתחיל';

  @override
  String get createKey => 'צור מפתח';

  @override
  String get docs => 'תיעוד';

  @override
  String get yourOmiInsights => 'ההשקפות שלך של Omi';

  @override
  String get today => 'היום';

  @override
  String get thisMonth => 'חודש זה';

  @override
  String get thisYear => 'השנה';

  @override
  String get allTime => 'כל הזמן';

  @override
  String get noActivityYet => 'אין פעילות עדיין';

  @override
  String get startConversationToSeeInsights => 'התחל שיחה עם Omi\nכדי לראות את תובנות השימוש שלך כאן.';

  @override
  String get listening => 'הקשבה';

  @override
  String get listeningSubtitle => 'סך הזמן ש-Omi האזין בפעילות.';

  @override
  String get understanding => 'הבנה';

  @override
  String get providing => 'מתן';

  @override
  String get providingSubtitle => 'משימות והערות, נלכדות אוטומטית.';

  @override
  String get remembering => 'זיכור';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'נהל תוכנית';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'התוכנית שלך תבוטל ב-$date.';
  }

  @override
  String get basicPlan => 'תוכנית חינם';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used מתוך $limit דקות בשימוש';
  }

  @override
  String get upgrade => 'שדרוג';

  @override
  String get upgradeToUnlimited => 'שדרג ל-Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'התוכנית שלך כוללת $limit דקות חינם בחודש. שדרג כדי להגיע ללא מגבלה.';
  }

  @override
  String get shareStatsMessage => 'שיתוף הסטטיסטיקה שלי של Omi! (omi.me - העוזר AI שלך שתמיד פועל)';

  @override
  String get sharePeriodToday => 'היום, Omi עשה:';

  @override
  String get sharePeriodMonth => 'חודש זה, Omi עשה:';

  @override
  String get sharePeriodYear => 'השנה, Omi עשה:';

  @override
  String get sharePeriodAllTime => 'עד כה, Omi עשה:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 האזין למשך $minutes דקות';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 הבין $words מילים';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ סיפק $count תובנות';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 זכור $count זיכרונות';
  }

  @override
  String get debugLogs => 'יומני ניפוי באגים';

  @override
  String get debugLogsAutoDelete => 'מוחק באופן אוטומטי לאחר 3 ימים.';

  @override
  String get noLogFilesFound => 'לא נמצאו קבצי יומן.';

  @override
  String get omiDebugLog => 'יומן ניפוי באגים של Omi';

  @override
  String get logShared => 'יומן שותף';

  @override
  String get selectLogFile => 'בחר קובץ יומן';

  @override
  String get shareLogs => 'שתף יומנים';

  @override
  String get debugLogCleared => 'יומן ניפוי באגים נוקה';

  @override
  String get exportStarted => 'ייצוא התחיל. זה אולי ייקח כמה שניות…';

  @override
  String get exportAllData => 'ייצא את כל הנתונים';

  @override
  String get exportDataDesc => 'ייצא שיחות לקובץ JSON';

  @override
  String get exportedConversations => 'שיחות מיוצאות מ-Omi';

  @override
  String get exportShared => 'ייצוא שותף';

  @override
  String get deleteKnowledgeGraphTitle => 'מחיקת גרף ידע?';

  @override
  String get knowledgeGraphDeleted => 'גרף ידע נמחק';

  @override
  String deleteGraphFailed(String error) {
    return 'כשל במחיקת גרף: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'מחק גרף ידע';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'שרת MCP';

  @override
  String get mcpServerDesc => 'חבר עוזרי AI לנתונים שלך';

  @override
  String get serverUrl => 'כתובת URL של שרת';

  @override
  String get urlCopied => 'כתובת URL הועתקה';

  @override
  String get apiKeyAuth => 'אימות מפתח API';

  @override
  String get header => 'כותרת';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'מזהה לקוח';

  @override
  String get clientSecret => 'סוד לקוח';

  @override
  String get useMcpApiKey => 'השתמש במפתח ה-API של MCP שלך';

  @override
  String get webhooks => 'Webhooks';

  @override
  String get conversationEvents => 'אירועי שיחה';

  @override
  String get newConversationCreated => 'שיחה חדשה נוצרה';

  @override
  String get realtimeTranscript => 'תמלול בזמן אמת';

  @override
  String get transcriptReceived => 'תמלול התקבל';

  @override
  String get audioBytes => 'בתים אודיו';

  @override
  String get audioDataReceived => 'נתוני אודיו התקבלו';

  @override
  String get intervalSeconds => 'מרווח (שניות)';

  @override
  String get daySummary => 'סיכום יום';

  @override
  String get summaryGenerated => 'סיכום נוצר';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'העתק קונפיגורציה';

  @override
  String get configCopied => 'קונפיגורציה הועתקה ללוח הגזוזים';

  @override
  String get listeningMins => 'הקשבה (דקות)';

  @override
  String get understandingWords => 'הבנה (מילים)';

  @override
  String get insights => 'תובנות';

  @override
  String get memories => 'זיכרונות';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used מתוך $limit דקה משומשת החודש';
  }

  @override
  String get visibility => 'יכולת הראות';

  @override
  String get visibilitySubtitle => 'שלוט באילו שיחות מופיעות ברשימה שלך';

  @override
  String get showShortConversations => 'הצג שיחות קצרות';

  @override
  String get showShortConversationsDesc => 'הצג שיחות קצרות מהסף';

  @override
  String get showDiscardedConversations => 'הצג שיחות מסוננות';

  @override
  String get showDiscardedConversationsDesc => 'הכללת שיחות מסוננות ושיחות רעש ברקע במסך הבית';

  @override
  String get shortConversationThreshold => 'סף שיחה קצרה';

  @override
  String get shortConversationThresholdSubtitle => 'שיחות קצרות מזה יוסתרו אלא אם יתאפשר למעלה';

  @override
  String get durationThreshold => 'סף משך זמן';

  @override
  String get durationThresholdDesc => 'הסתר שיחות קצרות מזה';

  @override
  String minLabel(int count) {
    return '$count דקה';
  }

  @override
  String get customVocabularyTitle => 'אוצר מילים מותאם';

  @override
  String get addWords => 'הוסף מילים';

  @override
  String get addWordsDesc => 'שמות, מונחים, או מילים נדירות';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'התחבר';

  @override
  String get comingSoon => 'בקרוב';

  @override
  String get integrationsFooter => 'חבר את האפליקציות שלך כדי לצפות בנתונים ובמדדים בצ\'ט.';

  @override
  String get completeAuthInBrowser => 'אנא השלם אימות בדפדפן שלך. לאחר שתסיים, חזור לאפליקציה.';

  @override
  String failedToStartAuth(String appName) {
    return 'כשל בהתחלת אימות $appName';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'התנתק מ-$appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'אפשר לחבר מחדש את $appName בכל עת.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'התנתק מ-$appName';
  }

  @override
  String get failedToDisconnect => 'כשל בהתנתקות';

  @override
  String connectTo(String appName) {
    return 'התחבר ל-$appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'תצטרך להרשות ל-Omi לגשת לנתונים $appName שלך. זה יפתח את הדפדפן שלך לאימות.';
  }

  @override
  String get continueAction => 'המשך';

  @override
  String get languageTitle => 'שפה';

  @override
  String get primaryLanguage => 'שפה ראשונית';

  @override
  String get automaticTranslation => 'תרגום אוטומטי';

  @override
  String get detectLanguages => 'זהה 10+ שפות';

  @override
  String get authorizeSavingRecordings => 'אשר שמירת הקלטות';

  @override
  String get thanksForAuthorizing => 'תודה על הסכמתך!';

  @override
  String get needYourPermission => 'אנחנו צריכים את ההרשאה שלך';

  @override
  String get alreadyGavePermission => 'כבר נתת לנו הרשאה לשמור את ההקלטות שלך. הנה תזכורת למה אנחנו צריכים את זה:';

  @override
  String get wouldLikePermission => 'היינו רוצים את ההרשאה שלך לשמור את הקלטות הקול שלך. הנה למה:';

  @override
  String get improveSpeechProfile => 'שפר את פרופיל הדיבור שלך';

  @override
  String get improveSpeechProfileDesc => 'אנחנו משתמשים בהקלטות כדי להכשיר עוד ולשפר את פרופיל הדיבור האישי שלך.';

  @override
  String get trainFamilyProfiles => 'הדרך פרופילים לחברים ולמשפחה';

  @override
  String get trainFamilyProfilesDesc => 'ההקלטות שלך עוזרות לנו להכיר ולהקים פרופילים לחברים ולמשפחה שלך.';

  @override
  String get enhanceTranscriptAccuracy => 'שפר את דיוק התמלול';

  @override
  String get legalNotice =>
      'הודעה משפטית: חוקיות ההקלטה ואחסון נתוני קול עשויים להשתנות בהתאם למיקום ואופן השימוש בתכונה זו. זו אחריותך לוודא עמידה בחוקים ותקנות מקומיים.';

  @override
  String get alreadyAuthorized => 'כבר מוסמך';

  @override
  String get authorize => 'אשר';

  @override
  String get revokeAuthorization => 'שלול הסכמה';

  @override
  String get authorizationSuccessful => 'הסכמה הצליחה!';

  @override
  String get failedToAuthorize => 'הרשאה נכשלה. בבקשה נסה שנית.';

  @override
  String get authorizationRevoked => 'ההרשאה בוטלה.';

  @override
  String get recordingsDeleted => 'ההקלטות נמחקו.';

  @override
  String get failedToRevoke => 'ביטול ההרשאה נכשל. בבקשה נסה שנית.';

  @override
  String get permissionRevokedTitle => 'הרשאה בוטלה';

  @override
  String get permissionRevokedMessage => 'האם אתה רוצה שנמחוק גם את כל ההקלטות הקיימות שלך?';

  @override
  String get yes => 'כן';

  @override
  String get editName => 'עריכת שם';

  @override
  String get howShouldOmiCallYou => 'איך Omiצריך לקרוא לך?';

  @override
  String get enterYourName => 'הזן את שמך';

  @override
  String get nameCannotBeEmpty => 'השם לא יכול להיות ריק';

  @override
  String get nameUpdatedSuccessfully => 'השם עודכן בהצלחה!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'קריאת היומנים שנבחרו. אירועים חדשים משתמשים ב־$calendar.';
  }

  @override
  String get calendarSettings => 'הגדרות קלנדר';

  @override
  String get calendarProviders => 'ספקי קלנדר';

  @override
  String get macOsCalendar => 'קלנדר macOS';

  @override
  String get connectMacOsCalendar => 'חבר את קלנדר macOS המקומי שלך';

  @override
  String get googleCalendar => 'Google Calendar';

  @override
  String get syncGoogleAccount => 'סנכרן עם חשבון Google שלך';

  @override
  String get showMeetingsMenuBar => 'הצג פגישות קרובות בסרגל התפריטים';

  @override
  String get showMeetingsMenuBarDesc => 'הצג את הפגישה הבאה שלך והזמן עד שהיא תתחיל בסרגל התפריטים של macOS';

  @override
  String get showEventsNoParticipants => 'הצג אירועים ללא משתתפים';

  @override
  String get showEventsNoParticipantsDesc => 'כשמופעל, Coming Up מציג אירועים ללא משתתפים או קישור וידאו.';

  @override
  String get yourMeetings => 'הפגישות שלך';

  @override
  String get refresh => 'רענן';

  @override
  String get noUpcomingMeetings => 'אין פגישות קרובות';

  @override
  String get checkingNextDays => 'בדיקה של 30 הימים הבאים';

  @override
  String get tomorrow => 'מחר';

  @override
  String get googleCalendarComingSoon => 'Google Calendar integration בקרוב!';

  @override
  String connectedAsUser(String userId) {
    return 'מחובר כמשתמש: $userId';
  }

  @override
  String get defaultWorkspace => 'Workspace ברירת המחדל';

  @override
  String get tasksCreatedInWorkspace => 'משימות ייווצרו בworkspace זה';

  @override
  String get defaultProjectOptional => 'פרויקט ברירת המחדל (אופציונלי)';

  @override
  String get leaveUnselectedTasks => 'השאר בלא נבחר ליצירת משימות ללא פרויקט';

  @override
  String get noProjectsInWorkspace => 'לא נמצאו פרויקטים בworkspace זה';

  @override
  String get conversationTimeoutDesc => 'בחר כמה זמן להמתין בשקט לפני סיום אוטומטי של שיחה:';

  @override
  String get timeout2Minutes => '2 דקות';

  @override
  String get timeout2MinutesDesc => 'סיים שיחה לאחר 2 דקות של שקט';

  @override
  String get timeout5Minutes => '5 דקות';

  @override
  String get timeout5MinutesDesc => 'סיים שיחה לאחר 5 דקות של שקט';

  @override
  String get timeout10Minutes => '10 דקות';

  @override
  String get timeout10MinutesDesc => 'סיים שיחה לאחר 10 דקות של שקט';

  @override
  String get timeout30Minutes => '30 דקות';

  @override
  String get timeout30MinutesDesc => 'סיים שיחה לאחר 30 דקות של שקט';

  @override
  String get timeout4Hours => '4 שעות';

  @override
  String get timeout4HoursDesc => 'סיים שיחה לאחר 4 שעות של שקט';

  @override
  String get conversationEndAfterHours => 'שיחות יסתיימו כעת לאחר 4 שעות של שקט';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'שיחות יסתיימו כעת לאחר $minutes דקות של שקט';
  }

  @override
  String get tellUsPrimaryLanguage => 'ספר לנו מהי שפתך העיקרית';

  @override
  String get languageForTranscription => 'Omi משתמש בשפה הזו לתמלולים, לסיכומים ולזיכרונות.';

  @override
  String get singleLanguageModeInfo => 'מצב שפה יחידה מופעל. תרגום מבוטל לדיוק גבוה יותר.';

  @override
  String get searchLanguageHint => 'חפש שפה לפי שם או קוד';

  @override
  String get noLanguagesFound => 'לא נמצאו שפות';

  @override
  String get skip => 'דלג';

  @override
  String languageSetTo(String language) {
    return 'שפה הוגדרה ל-$language';
  }

  @override
  String get failedToSetLanguage => 'הגדרת השפה נכשלה';

  @override
  String appSettings(String appName) {
    return 'הגדרות $appName';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'התנתק מ-$appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'זה יסיר את אימות $appName שלך. תצטרך להתחבר מחדש כדי להשתמש בו שוב.';
  }

  @override
  String connectedToApp(String appName) {
    return 'מחובר ל-$appName';
  }

  @override
  String get account => 'חשבון';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'המשימות שלך יסונכרנו לחשבון $appName שלך';
  }

  @override
  String get defaultSpace => 'Space ברירת מחדל';

  @override
  String get selectSpaceInWorkspace => 'בחר space בworkspace שלך';

  @override
  String get noSpacesInWorkspace => 'לא נמצאו spaces בworkspace זה';

  @override
  String get defaultList => 'רשימה ברירת מחדל';

  @override
  String get tasksAddedToList => 'משימות יוסיפו לרשימה זו';

  @override
  String get noListsInSpace => 'לא נמצאו רשימות בspace זה';

  @override
  String failedToLoadRepos(String error) {
    return 'טעינת מאגרים נכשלה: $error';
  }

  @override
  String get defaultRepoSaved => 'מאגר ברירת המחדל נשמר';

  @override
  String get failedToSaveDefaultRepo => 'שמירת מאגר ברירת המחדל נכשלה';

  @override
  String get defaultRepository => 'מאגר ברירת המחדל';

  @override
  String get selectDefaultRepoDesc =>
      'בחר מאגר ברירת מחדל ליצירת בעיות. אתה עדיין יכול לציין מאגר שונה בעת יצירת בעיות.';

  @override
  String get noReposFound => 'לא נמצאו מאגרים';

  @override
  String get private => 'פרטי';

  @override
  String updatedDate(String date) {
    return 'עודכן $date';
  }

  @override
  String get yesterday => 'אתמול';

  @override
  String daysAgo(int count) {
    return 'לפני $count ימים';
  }

  @override
  String get oneWeekAgo => 'לפני שבוע';

  @override
  String weeksAgo(int count) {
    return 'לפני $count שבועות';
  }

  @override
  String get oneMonthAgo => 'לפני חודש';

  @override
  String monthsAgo(int count) {
    return 'לפני $count חודשים';
  }

  @override
  String get issuesCreatedInRepo => 'בעיות ייווצרו במאגר ברירת המחדל שלך';

  @override
  String get taskIntegrations => 'שילובי משימות';

  @override
  String get configureSettings => 'הגדר הגדרות';

  @override
  String get completeAuthBrowser => 'בבקשה השלם אימות בדפדפן שלך. לאחר סיום, חזור לאפליקציה.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'הפעלת אימות $appName נכשלה';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'התחבר ל-$appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'יהיה עליך להרשות ל-Omi ליצור משימות בחשבון $appName שלך. זה יפתח את הדפדפן שלך לאימות.';
  }

  @override
  String get continueButton => 'המשך';

  @override
  String appIntegration(String appName) {
    return 'שילוב $appName';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName עדיין לא נתמך.';
  }

  @override
  String get gotIt => 'הבנתי';

  @override
  String get tasksExportedOneApp => 'ניתן לייצא משימות ליישום אחד בכל פעם.';

  @override
  String get completeYourUpgrade => 'השלם את שדרוגך';

  @override
  String get importConfiguration => 'ייבא תצורה';

  @override
  String get exportConfiguration => 'ייצא תצורה';

  @override
  String get bringYourOwn => 'הביא שלך';

  @override
  String get payYourSttProvider => 'חינם ב-Omi. אתה משלם ישירות לספק התמלול שלך.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'דרוש Host';

  @override
  String get validPortRequired => 'דרוש Port תקף';

  @override
  String get validWebsocketUrlRequired => 'דרוש WebSocket URL תקף (wss://)';

  @override
  String get apiUrlRequired => 'דרוש API URL';

  @override
  String get apiKeyRequired => 'דרוש API key';

  @override
  String get invalidJsonConfig => 'תצורת JSON לא תקפה';

  @override
  String errorSaving(String error) {
    return 'שגיאה בשמירה: $error';
  }

  @override
  String get configCopiedToClipboard => 'תצורה הועתקה ללוח הרשימות';

  @override
  String get pasteJsonConfig => 'הדבק את תצורת JSON שלך למטה:';

  @override
  String get addApiKeyAfterImport => 'תצטרך להוסיף את API key שלך לאחר ייבוא';

  @override
  String get paste => 'הדבק';

  @override
  String get import => 'ייבא';

  @override
  String get invalidProviderInConfig => 'ספק לא תקף בתצורה';

  @override
  String importedConfig(String providerName) {
    return 'ייבאה תצורת $providerName';
  }

  @override
  String invalidJson(String error) {
    return 'JSON לא תקף: $error';
  }

  @override
  String get provider => 'ספק';

  @override
  String get live => 'Live';

  @override
  String get onDevice => 'על המכשיר';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'הזן את נקודת קצה STT HTTP שלך';

  @override
  String get websocketUrl => 'WebSocket URL';

  @override
  String get enterLiveSttWebsocket => 'הזן את נקודת קצה WebSocket STT live שלך';

  @override
  String get apiKey => 'API key';

  @override
  String get enterApiKey => 'הזן את API key שלך';

  @override
  String get storedLocallyNeverShared => 'מפתח ה-API נשמר בטלפון הזה ונשלח לספק שירותי התמלול שלך.';

  @override
  String get host => 'Host';

  @override
  String get port => 'Port';

  @override
  String get advanced => 'מתקדם';

  @override
  String get configuration => 'תצורה';

  @override
  String get requestConfiguration => 'תצורת בקשה';

  @override
  String get responseSchema => 'סכימת תגובה';

  @override
  String get modified => 'שונה';

  @override
  String get resetRequestConfig => 'אפס תצורת בקשה לברירת המחדל';

  @override
  String get logs => 'יומנים';

  @override
  String get logsCopied => 'יומנים הועתקו';

  @override
  String get noLogsYet => 'אין עדיין יומנים. הקלט משהו כדי לראות בקשות לספק התמלול שלך.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device מקליט בפורמט שהספק הזה לא יכול לקרוא ($reason), לכן תיעשה במקום זאת תמלול של Omi.';
  }

  @override
  String get omiTranscription => 'תמלול Omi';

  @override
  String get instantSpeakerLabels => 'תוויות דובר מיידיות';

  @override
  String get languageTranslation => 'תרגום 100+ שפות';

  @override
  String get autoLanguageDetection => 'זיהוי שפה אוטומטי';

  @override
  String get saveChanges => 'שמור שינויים';

  @override
  String get resetToDefault => 'אפס לברירת המחדל';

  @override
  String get viewTemplate => 'הצג תבנית';

  @override
  String get trySomethingLike => 'נסה משהו כמו…';

  @override
  String get tryIt => 'נסה זאת';

  @override
  String get creatingPlan => 'יצירת תכנית';

  @override
  String get developingLogic => 'פיתוח לוגיקה';

  @override
  String get designingApp => 'עיצוב אפליקציה';

  @override
  String get generatingIconStep => 'יצירת אייקון';

  @override
  String get finalTouches => 'המגעות הסופיות';

  @override
  String get processing => 'מעבד';

  @override
  String get features => 'תכונות';

  @override
  String get creatingYourApp => 'יצירת האפליקציה שלך…';

  @override
  String get generatingIcon => 'יצירת אייקון…';

  @override
  String get whatShouldWeMake => 'מה אנחנו אמורים ליצור?';

  @override
  String get appName => 'שם האפליקציה';

  @override
  String get description => 'תיאור';

  @override
  String get publicLabel => 'ציבורי';

  @override
  String get privateLabel => 'פרטי';

  @override
  String get free => 'חינם';

  @override
  String get perMonth => '/ חודש';

  @override
  String get tailoredConversationSummaries => 'סיכומי שיחה מותאמים';

  @override
  String get customChatbotPersonality => 'אישיות Chatbot מותאמת';

  @override
  String get makePublic => 'הפוך לציבורי';

  @override
  String get anyoneCanDiscover => 'כל אחד יכול לגלות את האפליקציה שלך';

  @override
  String get onlyYouCanUse => 'רק אתה יכול להשתמש באפליקציה זו';

  @override
  String get paidApp => 'אפליקציה בתשלום';

  @override
  String get usersPayToUse => 'משתמשים משלמים כדי להשתמש באפליקציה שלך';

  @override
  String get freeForEveryone => 'חינם לכולם';

  @override
  String get perMonthLabel => '/ חודש';

  @override
  String get creating => 'יוצר…';

  @override
  String get createApp => 'צור אפליקציה';

  @override
  String get searchingForDevices => 'חיפוש מכשירים';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'מכשירים',
      one: 'מכשיר',
    );
    return '$count $_temp0 בקרבתכם';
  }

  @override
  String get pairingSuccessful => 'התחברתם!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'שגיאה בחיבור ל-Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'אל תציג שוב';

  @override
  String get iUnderstand => 'אני מבין';

  @override
  String get enableBluetooth => 'הפעל Bluetooth';

  @override
  String get bluetoothNeeded => 'Omi זקוק ל-Bluetooth כדי להתחבר לציוד הלביש שלך. בבקשה הפעל Bluetooth ונסה שנית.';

  @override
  String get contactSupport => 'יצור קשר עם תמיכה?';

  @override
  String get connectLater => 'התחבר מאוחר יותר';

  @override
  String get grantPermissions => 'הנח הרשאות';

  @override
  String get backgroundActivity => 'פעילות רקע';

  @override
  String get backgroundActivityDesc => 'Omi יכול להמשיך להקליט כשהמסך כבוי או כשמשתמשים באפליקציה אחרת.';

  @override
  String get locationAccess => 'גישה למיקום';

  @override
  String get locationAccessDesc => 'כדי ש-Omi יוכל לציין איפה התקיימו השיחות שלך.';

  @override
  String get notifications => 'הודעות';

  @override
  String get notificationsDesc => 'כדי ש-Omi יוכל לשלוח לך סיכומי שיחות, תזכורות למשימות ותשובות מהאפליקציות שלך.';

  @override
  String get locationServiceDisabled => 'שירות מיקום מושבת';

  @override
  String get locationServiceDisabledDesc => 'שירותי המיקום כבויים במכשיר הזה. יש להפעיל אותם בהגדרות.';

  @override
  String get backgroundLocationDenied => 'גישת מיקום רקע נדחתה';

  @override
  String get backgroundLocationDeniedDesc => 'בבקשה עבור להגדרות המכשיר וגדר הרשאת מיקום ל-\"תמיד אפשר\"';

  @override
  String get lovingOmi => 'אוהב את Omi?';

  @override
  String get maybeLater => 'אולי מאוחר יותר';

  @override
  String get speechProfileIntro => 'Omi צריך ללמוד את המטרות שלך ואת הקול שלך. תוכל לשנות את זה מאוחר יותר.';

  @override
  String get getStarted => 'התחל';

  @override
  String get allDone => 'הכל בסדר!';

  @override
  String get skipThisQuestion => 'דלג על שאלה זו';

  @override
  String get skipForNow => 'דלג לעת עתה';

  @override
  String get connectionError => 'שגיאת חיבור';

  @override
  String get connectionErrorDesc => 'החיבור לשרת נכשל. בבקשה בדוק את חיבור האינטרנט שלך ונסה שנית.';

  @override
  String get invalidRecordingMultipleSpeakers => 'הקלטה לא תקפה בוגדה';

  @override
  String get multipleSpeakersDesc => 'נראה שיש כמה דוברים בהקלטה. בבקשה ודא שאתה במקום שקט וחזור על הניסיון.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'אין מספיק דיבור בוגדה. בבקשה תדבר יותר וחזור על הניסיון.';

  @override
  String get invalidRecordingDesc => 'בבקשה ודא שאתה מדבר לפחות 5 שניות ולא יותר מ-90.';

  @override
  String get areYouThere => 'אתה שם?';

  @override
  String get noSpeechDesc => 'לא יכלנו לזהות דיבור. בבקשה ודא שאתה מדבר לפחות 10 שניות ולא יותר מ-3 דקות.';

  @override
  String get connectionLost => 'חיבור אבד';

  @override
  String get connectionLostDesc => 'החיבור קטע. בבקשה בדוק את חיבור האינטרנט שלך ונסה שנית.';

  @override
  String get tryAgain => 'נסה שנית';

  @override
  String get connectOmiOmiGlass => 'התחבר ל-Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'המשך ללא מכשיר';

  @override
  String get permissionsRequired => 'הרשאות נדרשות';

  @override
  String get permissionsRequiredDesc =>
      'אפליקציה זו זקוקה להרשאות Bluetooth ומיקום כדי לתפקד כראוי. בבקשה הפעל אותן בהגדרות.';

  @override
  String get openSettings => 'פתח הגדרות';

  @override
  String get whatsYourName => 'מה שמך?';

  @override
  String get speakTranscribeSummarize => 'אתם מדברים. Omi רושם הערות.';

  @override
  String get signInWithApple => 'התחבר עם Apple';

  @override
  String get signInWithGoogle => 'התחבר עם Google';

  @override
  String get byContinuingAgree => 'בהמשך, אתה מסכים ל-';

  @override
  String get termsOfUse => 'תנאי השימוש';

  @override
  String get omiYourAiCompanion => 'Omi – בן הלוויה בינה מלאכותית שלך';

  @override
  String get captureEveryMoment => 'Omi מקליט את השיחות שלך וכותב\nעבורך את הסיכום והמשימות.';

  @override
  String get appleWatchSetup => 'הגדרת Apple Watch';

  @override
  String get permissionRequestedExclaim => 'חזרו ל-Apple Watch שלכם';

  @override
  String get microphonePermission => 'תנו ל-Omi לשמוע אתכם';

  @override
  String get permissionGrantedNow => 'פתחו את Omi ב-Apple Watch שלכם, ולאחר מכן הקישו כאן על המשך.';

  @override
  String get needMicrophonePermission =>
      'Omi צריך גישה למיקרופון כדי להקליט שיחות. הקישו על המשך ולאחר מכן בחרו אם לאפשר גישה באייפון שלכם. אם Omi נסגר בשעון שלכם, פתחו אותו שוב.';

  @override
  String get grantPermissionButton => 'המשך';

  @override
  String get needHelp => 'זקוק לעזרה?';

  @override
  String get troubleshootingSteps =>
      'התקינו ופתחו את Omi בשעון שלכם. אפשרו גישה למיקרופון אם אתם רוצים להקליט. אם האפליקציה נסגרת, פתחו אותה שוב. לאחר מכן הקישו על המשך באייפון שלכם.';

  @override
  String get recordingStartedSuccessfully => 'הקלטה התחילה בהצלחה!';

  @override
  String get permissionNotGrantedYet =>
      'Omi עדיין צריך גישה למיקרופון. בדקו את ההגדרות שלכם, ולאחר מכן פתחו שוב את Omi בשעון.';

  @override
  String get errorRequestingPermission => 'לא הצלחנו לבקש גישה למיקרופון. נסו שוב.';

  @override
  String get errorStartingRecording => 'לא הצלחנו לבדוק את החיבור ל-Apple Watch שלכם. נסו שוב.';

  @override
  String get selectPrimaryLanguage => 'בחר את שפתך העיקרית';

  @override
  String get languageBenefits => 'Omi ירשום את מה שתאמרו וייצור סיכומים וזיכרונות בשפה הזו.';

  @override
  String get whatsYourPrimaryLanguage => 'מה שפתך העיקרית?';

  @override
  String get selectYourLanguage => 'בחר את שפתך';

  @override
  String get actionItemsTitle => 'משימות';

  @override
  String get actionItemsDescription => 'טפוק לעריכה • לחיצה ארוכה לבחירה • החלק לפעולות';

  @override
  String get tabToDo => 'עסקים לעשות';

  @override
  String get tabDone => 'בוצע';

  @override
  String get tabOld => 'ישן';

  @override
  String get emptyTodoMessage => '🎉 הכל מעודכן!\nאין משימות ממתינות';

  @override
  String get emptyDoneMessage => 'אין פריטים שהושלמו עדיין';

  @override
  String get emptyOldMessage => '✅ אין משימות ישנות';

  @override
  String get noItems => 'אין פריטים';

  @override
  String get actionItemMarkedIncomplete => 'המשימה סומנה כלא הושלמה';

  @override
  String get actionItemCompleted => 'המשימה הושלמה';

  @override
  String get deleteActionItemTitle => 'מחק משימה';

  @override
  String get deleteActionItemMessage => 'למחוק את המשימה הזו?';

  @override
  String get deleteSelectedItemsTitle => 'מחק פריטים שנבחרו';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'למחוק $count משימות$s שנבחרו?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'המשימה \"$description\" נמחקה';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count משימות$s נמחקו';
  }

  @override
  String get failedToDeleteItem => 'מחיקת המשימה נכשלה';

  @override
  String get failedToDeleteItems => 'מחיקת פריטים נכשלה';

  @override
  String get failedToDeleteSomeItems => 'מחיקת חלק מהפריטים נכשלה';

  @override
  String get welcomeActionItemsTitle => 'מוכן למשימות';

  @override
  String get welcomeActionItemsDescription =>
      'הבינה המלאכותית שלך תחלץ באופן אוטומטי משימות מהשיחות שלך. הן יופיעו כאן כשייווצרו.';

  @override
  String get autoExtractionFeature => 'מחולץ באופן אוטומטי משיחות';

  @override
  String get editSwipeFeature => 'טפוק לעריכה, החלק להשלמה או מחיקה';

  @override
  String itemsSelected(int count) {
    return '$count נבחרים';
  }

  @override
  String get selectAll => 'בחר הכל';

  @override
  String get deleteSelected => 'מחק נבחרים';

  @override
  String get searchMemories => 'חפש זכרונות';

  @override
  String get memoryDeleted => 'זכרון מחוק';

  @override
  String get memoryHistoryPartial => 'חלק מהיסטוריית הזיכרונות אינו זמין. מוצגת ההיסטוריה שהתקבלה עד כה.';

  @override
  String get memoryHistory => 'היסטוריה';

  @override
  String get recordingWithYourPhone => 'מקליט בטלפון שלך';

  @override
  String get wrapUp => 'סכם';

  @override
  String get recordingDiscarded => 'ההקלטה בוטלה';

  @override
  String get undo => 'בטל';

  @override
  String get noMemoriesYet => 'אין זכרונות עדיין';

  @override
  String get noAutoMemories => 'אין זכרונות שחולצו באופן אוטומטי עדיין';

  @override
  String get noManualMemories => 'אין זכרונות ידניים עדיין';

  @override
  String get noMemoriesInCategories => 'אין זכרונות בקטגוריות אלו';

  @override
  String get noMemoriesFound => 'לא נמצאו זכרונות';

  @override
  String get addFirstMemory => 'הוסף את הזכרון הראשון שלך';

  @override
  String get clearMemoryTitle => 'נקה את הזיכרון של Omi';

  @override
  String get clearMemoryMessage => 'כל הזיכרונות שלך יימחקו. לא ניתן לבטל זאת.';

  @override
  String get clearMemoryButton => 'נקה זיכרון';

  @override
  String get memoryClearedSuccess => 'הזיכרון של Omi עליך נוקה';

  @override
  String get noMemoriesToDelete => 'אין זכרונות למחיקה';

  @override
  String get createMemoryTooltip => 'צור זכרון חדש';

  @override
  String get createActionItemTooltip => 'צור משימה חדשה';

  @override
  String get memoryManagement => 'ניהול זכרונות';

  @override
  String get filterMemories => 'סנן זכרונות';

  @override
  String totalMemoriesCount(int count) {
    return 'יש לך $count זכרונות בסך הכל';
  }

  @override
  String get publicMemories => 'זכרונות ציבוריים';

  @override
  String get privateMemories => 'זכרונות פרטיים';

  @override
  String get makeAllPrivate => 'הפוך את כל הזכרונות לפרטיים';

  @override
  String get makeAllPublic => 'הפוך את כל הזכרונות לציבוריים';

  @override
  String get deleteAllMemories => 'מחק את כל הזכרונות';

  @override
  String get allMemoriesPrivateResult => 'כל הזכרונות הם כעת פרטיים';

  @override
  String get allMemoriesPublicResult => 'כל הזכרונות הם כעת ציבוריים';

  @override
  String get newMemory => '✨ זכרון חדש';

  @override
  String get editMemory => '✏️ עריכת זכרון';

  @override
  String get pinAsBaseline => 'הצמדה כבסיס';

  @override
  String get unpinAsBaseline => 'ביטול הצמדה מהבסיס';

  @override
  String get baselineMemory => 'זיכרון בסיס';

  @override
  String get memoryContentHint => 'אני מעדיף פגישות בבוקר.';

  @override
  String get failedToSaveMemory => 'שמירה נכשלה. בבקשה בדוק את החיבור שלך.';

  @override
  String get saveMemory => 'שמור זכרון';

  @override
  String get retry => 'נסה שנית';

  @override
  String get createActionItem => 'צור משימה';

  @override
  String get editActionItem => 'עריכת משימה';

  @override
  String get actionItemDescriptionHint => 'מה צריך להיות בוצע?';

  @override
  String get actionItemDescriptionEmpty => 'תיאור המשימה לא יכול להיות ריק.';

  @override
  String get actionItemUpdated => 'המשימה עודכנה';

  @override
  String get failedToUpdateActionItem => 'עדכון המשימה נכשל';

  @override
  String get actionItemCreated => 'המשימה נוצרה';

  @override
  String get failedToCreateActionItem => 'יצירת המשימה נכשלה';

  @override
  String get dueDate => 'תאריך יעד';

  @override
  String get time => 'זמן';

  @override
  String get addDueDate => 'הוסף תאריך יעד';

  @override
  String get pressDoneToSave => 'הקש בוצע כדי לשמור';

  @override
  String get pressDoneToCreate => 'הקש בוצע כדי ליצור';

  @override
  String get filterAll => 'הכל';

  @override
  String get filterSystem => 'עליך';

  @override
  String get filterInteresting => 'תובנות';

  @override
  String get filterManual => 'ידני';

  @override
  String get completed => 'הושלם';

  @override
  String get markComplete => 'סמן כשלם';

  @override
  String get actionItemDeleted => 'המשימה נמחקה';

  @override
  String get failedToDeleteActionItem => 'מחיקת המשימה נכשלה';

  @override
  String get deleteActionItemConfirmTitle => 'מחק משימה';

  @override
  String get deleteActionItemConfirmMessage => 'למחוק את המשימה הזו?';

  @override
  String get appLanguage => 'שפת אפליקציה';

  @override
  String get appInterfaceSectionTitle => 'ממשק אפליקציה';

  @override
  String get speechTranscriptionSectionTitle => 'דיבור וריבוי מדיה';

  @override
  String get languageSettingsHelperText =>
      'שפת האפליקציה משנה תפריטים וכפתורים. השפה הראשונית משפיעה על אופן התמלול של ההקלטות שלך.';

  @override
  String get translationNotice => 'הודעת תרגום';

  @override
  String get translationNoticeMessage => 'Omi תורגם שיחות לשפתך העיקרית. עדכן זאת בכל עת בהגדרות → פרופילים.';

  @override
  String get pleaseCheckInternetConnection => 'בבקשה בדוק את חיבור האינטרנט שלך ונסה שנית';

  @override
  String get pleaseSelectReason => 'בבקשה בחר סיבה';

  @override
  String get tellUsMoreWhatWentWrong => 'ספר לנו עוד מה השתבש…';

  @override
  String get selectText => 'בחר טקסט';

  @override
  String maximumGoalsAllowed(int count) {
    return 'מקסימום $count יעדים מותרים';
  }

  @override
  String get conversationCannotBeMerged => 'לא ניתן למזג שיחה זו (נעולה או כבר מתמזגת)';

  @override
  String get pleaseEnterFolderName => 'בבקשה הזן שם תיקייה';

  @override
  String get failedToCreateFolder => 'יצירת תיקייה נכשלה';

  @override
  String get failedToUpdateFolder => 'עדכון תיקייה נכשל';

  @override
  String get folderName => 'שם התיקייה';

  @override
  String get descriptionOptional => 'תיאור (אופציונלי)';

  @override
  String get failedToDeleteFolder => 'השמדת התיקייה נכשלה';

  @override
  String get editFolder => 'ערוך תיקייה';

  @override
  String get deleteFolder => 'מחק תיקייה';

  @override
  String get transcriptCopiedToClipboard => 'התמלול הועתק ללוח';

  @override
  String get summaryCopiedToClipboard => 'הסיכום הועתק ללוח';

  @override
  String get conversationUrlCouldNotBeShared => 'לא ניתן היה לשתף את כתובת ה-URL של השיחה.';

  @override
  String get urlCopiedToClipboard => 'כתובת ה-URL הועתקה ללוח';

  @override
  String get exportTranscript => 'ייצא תמלול';

  @override
  String get exportSummary => 'ייצא סיכום';

  @override
  String get exportButton => 'ייצא';

  @override
  String get actionItemsCopiedToClipboard => 'המשימות הועתקו ללוח';

  @override
  String get summarize => 'סכם';

  @override
  String get generateSummary => 'צור סיכום';

  @override
  String get conversationNotFoundOrDeleted => 'השיחה לא נמצאה או נמחקה';

  @override
  String get deleteMemory => 'מחק זיכרון';

  @override
  String get thisActionCannotBeUndone => 'לא ניתן לבטל זאת.';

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
  String get noMemoriesInCategory => 'אין זיכרונות בקטגוריה זו עדיין';

  @override
  String get addYourFirstMemory => 'הוסף את הזיכרון הראשון שלך';

  @override
  String get firmwareDisconnectUsb => 'נתק USB';

  @override
  String get firmwareUsbWarning => 'חיבור USB בזמן עדכונים עשוי להזיק למכשירך.';

  @override
  String get firmwareBatteryRequirement => 'סוללה מעל 30%';

  @override
  String get firmwareEnsureBattery => 'וודא שהמכשיר שלך בעל 30% סוללה.';

  @override
  String get firmwareStableConnection => 'חיבור יציב';

  @override
  String get firmwareConnectWifi => 'התחבר ל-Wi-Fi או סלולר.';

  @override
  String failedToStartUpdate(String error) {
    return 'הפעלת העדכון נכשלה: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'לפני העדכון, וודא:';

  @override
  String get confirmed => 'אושר!';

  @override
  String get release => 'שחרר';

  @override
  String get slideToUpdate => 'גלול כדי לעדכן';

  @override
  String copiedToClipboard(String title) {
    return '$title הועתק ללוח';
  }

  @override
  String get batteryLevel => 'רמת הסוללה';

  @override
  String get charging => 'טוען';

  @override
  String get productUpdate => 'עדכון מוצר';

  @override
  String get offline => 'לא מחובר';

  @override
  String get available => 'זמין';

  @override
  String get unpairDeviceDialogTitle => 'נתק מכשיר';

  @override
  String get unpairDeviceDialogMessage =>
      'זה ינתק את המכשיר כדי שיוכל להתחבר לטלפון אחר. יהיה עליך ללכת להגדרות > Bluetooth ולשכוח את המכשיר כדי להשלים את התהליך.';

  @override
  String get unpair => 'נתק';

  @override
  String get unpairAndForgetDevice => 'נתק ושכח מכשיר';

  @override
  String get unknownDevice => 'לא ידוע';

  @override
  String get unknown => 'לא ידוע';

  @override
  String get productName => 'שם המוצר';

  @override
  String get serialNumber => 'מספר סידורי';

  @override
  String get connected => 'מחובר';

  @override
  String get privacyPolicyTitle => 'מדיניות הפרטיות';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label הועתק';
  }

  @override
  String get noApiKeysYet => 'אין מפתחות API עדיין';

  @override
  String get createKeyToGetStarted => 'צור מפתח כדי להתחיל';

  @override
  String get setWhenConversationsAutoEnd => 'כמה זמן Omi ממתין בשקט לפני שהוא מסיים שיחה';

  @override
  String get importDataFromOtherSources => 'ייבא נתונים ממקורות אחרים';

  @override
  String get debugAndDiagnostics => 'ניפוי באגים ואבחון';

  @override
  String get autoDeletesAfter3Days => 'מוחק אוטומטי לאחר 3 ימים.';

  @override
  String get helpsDiagnoseIssues => 'עוזר לאבחן בעיות';

  @override
  String get exportStartedMessage => 'הייצוא התחיל. זה עשוי לקחת כמה שניות…';

  @override
  String get exportConversationsToJson => 'ייצא שיחות לקובץ JSON';

  @override
  String get knowledgeGraphDeletedSuccess => 'גרף הידע נמחק בהצלחה';

  @override
  String failedToDeleteGraph(String error) {
    return 'מחיקת הגרף נכשלה: $error';
  }

  @override
  String get connectAiAssistantsToData => 'חבר עוזרים AI לנתונים שלך';

  @override
  String get realTimeTranscript => 'תמלול בזמן אמת';

  @override
  String get experimental => 'ניסיוני';

  @override
  String get transcriptionDiagnostics => 'אבחון תמלול';

  @override
  String get detailedDiagnosticMessages => 'הודעות אבחון מפורטות';

  @override
  String get followUpQuestions => 'שאלות המשך';

  @override
  String get suggestQuestionsAfterConversations => 'הצע שאלות לאחר שיחות';

  @override
  String get goalTracker => 'עוקב יעדים';

  @override
  String get trackPersonalGoalsOnHomepage => 'עקוב אחר היעדים האישיים שלך בעמוד הבית';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'תיאור המשימה לא יכול להיות ריק';

  @override
  String get saved => 'נשמר';

  @override
  String get overdue => 'פג תוקף';

  @override
  String get failedToUpdateDueDate => 'עדכון תאריך התאריך נכשל';

  @override
  String get markIncomplete => 'סמן כלא שלם';

  @override
  String get editDueDate => 'ערוך תאריך הקבלה';

  @override
  String get setDueDate => 'הגדר תאריך הקבלה';

  @override
  String get clearDueDate => 'נקה תאריך הקבלה';

  @override
  String get failedToClearDueDate => 'ניקוי תאריך הקבלה נכשל';

  @override
  String get mondayAbbr => 'ב׳';

  @override
  String get tuesdayAbbr => 'ג׳';

  @override
  String get wednesdayAbbr => 'ד׳';

  @override
  String get thursdayAbbr => 'ה׳';

  @override
  String get fridayAbbr => 'ו׳';

  @override
  String get saturdayAbbr => 'ש׳';

  @override
  String get sundayAbbr => 'א׳';

  @override
  String get howDoesItWork => 'איך זה עובד?';

  @override
  String get sdCardSyncDescription => 'סנכרון כרטיס SD יייצא את הזיכרונות שלך מכרטיס ה-SD לאפליקציה';

  @override
  String get checksForAudioFiles => 'בדוק קבצי שמע בכרטיס ה-SD';

  @override
  String get omiSyncsAudioFiles => 'לאחר מכן Omi מסנכרן את קבצי השמע עם השרת';

  @override
  String get serverProcessesAudio => 'השרת עובד על קבצי שמע ויוצר זיכרונות';

  @override
  String get youreAllSet => 'הכל מוכן!';

  @override
  String get startUsingOmi => 'התחל להשתמש ב-Omi';

  @override
  String get back => 'חזור';

  @override
  String get keyboardShortcuts => 'קיצורי מקלדת';

  @override
  String get toggleControlBar => 'הפעל/כבה סרגל בקרה';

  @override
  String get pressKeys => 'לחץ על מקשים…';

  @override
  String get cmdRequired => '⌘ נדרש';

  @override
  String get invalidKey => 'מקש לא חוקי';

  @override
  String get space => 'רווח';

  @override
  String get search => 'חיפוש';

  @override
  String get searchPlaceholder => 'חיפוש';

  @override
  String get untitledConversation => 'שיחה ללא כותרת';

  @override
  String countRemaining(String count) {
    return '$count נותר';
  }

  @override
  String get addGoal => 'הוסף יעד';

  @override
  String get editGoal => 'ערוך יעד';

  @override
  String get icon => 'סמל';

  @override
  String get goalTitle => 'כותרת היעד';

  @override
  String get current => 'נוכחי';

  @override
  String get target => 'מטרה';

  @override
  String get saveGoal => 'שמור';

  @override
  String get goals => 'יעדים';

  @override
  String get tapToAddGoal => 'הקש להוסיף יעד';

  @override
  String welcomeBack(String name) {
    return 'ברוכים הבאים, $name';
  }

  @override
  String get yourConversations => 'השיחות שלך';

  @override
  String get reviewAndManageConversations => 'בדוק וניהול השיחות שנתפסו';

  @override
  String get useMobileAppToCapture => 'השתמש באפליקציה הנייד שלך ללכידת שמע';

  @override
  String get showAll => 'הצג הכל';

  @override
  String get noTasksForToday => 'אין משימות להיום.\nבקש מ-Omi משימות נוספות או צור באופן ידני.';

  @override
  String get dailyScore => 'ניקוד יומי';

  @override
  String get searchResults => 'תוצאות חיפוש';

  @override
  String get actionItems => 'משימות';

  @override
  String get tasksToday => 'היום';

  @override
  String get tasksTomorrow => 'מחר';

  @override
  String get tasksNoDeadline => 'אין תאריך יעד';

  @override
  String get tasksLater => 'מאוחר יותר';

  @override
  String get loadingTasks => 'טוען משימות…';

  @override
  String get tasks => 'משימות';

  @override
  String get swipeTasksToIndent => 'החלק משימות כדי להזחה, גרור בין קטגוריות';

  @override
  String get create => 'צור';

  @override
  String get noTasksYet => 'אין משימות עדיין';

  @override
  String get tasksFromConversationsWillAppear => 'משימות מהשיחות שלך יופיעו כאן.\nלחץ צור כדי להוסיף אחת באופן ידני.';

  @override
  String get monthJan => 'ינו';

  @override
  String get monthFeb => 'פבר';

  @override
  String get monthMar => 'מרץ';

  @override
  String get monthApr => 'אפר';

  @override
  String get monthMay => 'מאי';

  @override
  String get monthJun => 'יוני';

  @override
  String get monthJul => 'יולי';

  @override
  String get monthAug => 'אוג';

  @override
  String get monthSep => 'ספט';

  @override
  String get monthOct => 'אוק';

  @override
  String get monthNov => 'נוב';

  @override
  String get monthDec => 'דצמ';

  @override
  String get timePM => 'אחה״צ';

  @override
  String get timeAM => 'בבוקר';

  @override
  String get actionItemUpdatedSuccessfully => 'המשימה עודכנה בהצלחה';

  @override
  String get actionItemCreatedSuccessfully => 'המשימה נוצרה בהצלחה';

  @override
  String get actionItemDeletedSuccessfully => 'המשימה נמחקה בהצלחה';

  @override
  String get deleteActionItem => 'מחק משימה';

  @override
  String get deleteActionItemConfirmation => 'למחוק את המשימה הזו? לא ניתן לבטל זאת.';

  @override
  String get enterActionItemDescription => 'הזן תיאור משימה';

  @override
  String get markAsCompleted => 'סמן כהושלם';

  @override
  String get setDueDateAndTime => 'הגדר תאריך וזמן הקבלה';

  @override
  String get reloadingApps => 'טוען אפליקציות מחדש…';

  @override
  String get loadingApps => 'טוען אפליקציות…';

  @override
  String get browseInstallCreateApps => 'עיין בו, התקן וצור אפליקציות';

  @override
  String get all => 'הכל';

  @override
  String get open => 'פתח';

  @override
  String get install => 'התקן';

  @override
  String get noAppsAvailable => 'אין אפליקציות זמינות';

  @override
  String get unableToLoadApps => 'לא ניתן לטעון אפליקציות';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'נסה להתאים מחדש את תנאי החיפוש או המסננים';

  @override
  String get checkBackLaterForNewApps => 'בדוק מאוחר יותר לאפליקציות חדשות';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'בדוק את חיבור האינטרנט שלך ונסה שוב';

  @override
  String get createNewApp => 'צור אפליקציה חדשה';

  @override
  String get buildSubmitCustomOmiApp => 'בנה והגש את אפליקציית Omi המותאמת שלך';

  @override
  String get submittingYourApp => 'הגשת האפליקציה שלך…';

  @override
  String get preparingFormForYou => 'הכנת הטופס עבורך…';

  @override
  String get appDetails => 'פרטי אפליקציה';

  @override
  String get paymentDetails => 'פרטי תשלום';

  @override
  String get previewAndScreenshots => 'תצוגה מקדימה וצילומי מסך';

  @override
  String get appCapabilities => 'יכולות אפליקציה';

  @override
  String get aiPrompts => 'הנושאים של AI';

  @override
  String get chatPrompt => 'הנושא של צ\'אט';

  @override
  String get chatPromptPlaceholder => 'אתה אפליקציה נהדרת, העבודה שלך היא להגיב לשאילתות המשתמש ולהרגיש אותם בטוב…';

  @override
  String get conversationPrompt => 'הנושא של שיחה';

  @override
  String get conversationPromptPlaceholder => 'אתה אפליקציה נהדרת, תינתן לך תמלול וסיכום של שיחה…';

  @override
  String get notificationScopes => 'טווחי הודעות';

  @override
  String get appPrivacyAndTerms => 'פרטיות אפליקציה ותנאים';

  @override
  String get makeMyAppPublic => 'הפוך את האפליקציה שלי לציבורית';

  @override
  String get submitAppTermsAgreement => 'בהגשת אפליקציה זו, אני מסכים לתנאי השירות ולמדיניות הפרטיות של Omi AI';

  @override
  String get submitApp => 'הגש אפליקציה';

  @override
  String get needHelpGettingStarted => 'צריך עזרה כדי להתחיל?';

  @override
  String get clickHereForAppBuildingGuides => 'לחץ כאן לקבלת מדריכי בנייה אפליקציה ותיעוד';

  @override
  String get submitAppQuestion => 'להגיש אפליקציה?';

  @override
  String get submitAppPublicDescription =>
      'האפליקציה שלך תבדוק ותהיה ציבורית. אתה יכול להתחיל להשתמש בה מיד, אפילו במהלך הבדיקה!';

  @override
  String get submitAppPrivateDescription =>
      'האפליקציה שלך תבדוק ותהיה זמינה לך באופן פרטי. אתה יכול להתחיל להשתמש בה מיד, אפילו במהלך הבדיקה!';

  @override
  String get startEarning => 'התחל להרוויח! 💰';

  @override
  String get connectStripeOrPayPal => 'חבר את Stripe או PayPal כדי לקבל תשלומים עבור האפליקציה שלך.';

  @override
  String get connectNow => 'התחבר עכשיו';

  @override
  String get installsCount => 'התקנות';

  @override
  String get uninstallApp => 'הסר התקנת אפליקציה';

  @override
  String get subscribe => 'הירשם';

  @override
  String get dataAccessNotice => 'הודעת גישה לנתונים';

  @override
  String get dataAccessWarning =>
      'אפליקציה זו תוכל לגשת לנתונים שלך. Omi AI אינה אחראית לאופן שבו הנתונים שלך משמשים, משתנים או נמחקים על ידי אפליקציה זו';

  @override
  String get installApp => 'התקן אפליקציה';

  @override
  String get betaTesterNotice => 'אתה בדוקה בטא עבור אפליקציה זו. היא עדיין לא ציבורית. היא תהיה ציבורית לאחר אישור.';

  @override
  String get appUnderReviewOwner => 'האפליקציה שלך בבדיקה וגלויה רק לך. היא תהיה ציבורית לאחר אישור.';

  @override
  String get appRejectedNotice => 'האפליקציה שלך נדחתה. אנא עדכן את פרטי האפליקציה והגש מחדש לבדיקה.';

  @override
  String get setupSteps => 'שלבי הגדרה';

  @override
  String get setupInstructions => 'הוראות הגדרה';

  @override
  String get integrationInstructions => 'הוראות שילוב';

  @override
  String get preview => 'תצוגה מקדימה';

  @override
  String get aboutTheApp => 'על האפליקציה';

  @override
  String get chatPersonality => 'אישיות הצ\'אט';

  @override
  String get ratingsAndReviews => 'דירוגים וביקורות';

  @override
  String get noRatings => 'ללא דירוגים';

  @override
  String ratingsCount(String count) {
    return '$count+ דירוגים';
  }

  @override
  String get errorActivatingApp => 'שגיאה בהפעלת האפליקציה';

  @override
  String get integrationSetupRequired => 'אם זו אפליקציית שילוב, ודא שהגדרה הושלמה.';

  @override
  String get installed => 'מותקן';

  @override
  String get appIdLabel => 'מזהה אפליקציה';

  @override
  String get appNameLabel => 'שם אפליקציה';

  @override
  String get appNamePlaceholder => 'אפליקציה נהדרת שלי';

  @override
  String get pleaseEnterAppName => 'אנא הזן שם אפליקציה';

  @override
  String get categoryLabel => 'קטגוריה';

  @override
  String get selectCategory => 'בחר קטגוריה';

  @override
  String get descriptionLabel => 'תיאור';

  @override
  String get appDescriptionPlaceholder =>
      'אפליקציה נהדרת שלי היא אפליקציה מעולה שעושה דברים מדהימים. היא האפליקציה הטובה ביותר!';

  @override
  String get pleaseProvideValidDescription => 'אנא בחר תיאור תקף';

  @override
  String get appPricingLabel => 'תמחור אפליקציה';

  @override
  String get noneSelected => 'לא נבחר';

  @override
  String get appIdCopiedToClipboard => 'מזהה אפליקציה הועתק ללוח';

  @override
  String get appCategoryModalTitle => 'קטגוריית אפליקציה';

  @override
  String get pricingFree => 'חינם';

  @override
  String get pricingPaid => 'בתשלום';

  @override
  String get loadingCapabilities => 'טוען יכולות…';

  @override
  String get filterInstalled => 'מותקן';

  @override
  String get filterMyApps => 'האפליקציות שלי';

  @override
  String get clearSelection => 'נקה בחירה';

  @override
  String get filterCategory => 'קטגוריה';

  @override
  String get rating4PlusStars => '4+ כוכבים';

  @override
  String get rating3PlusStars => '3+ כוכבים';

  @override
  String get rating2PlusStars => '2+ כוכבים';

  @override
  String get rating1PlusStars => '1+ כוכבים';

  @override
  String get filterRating => 'דירוג';

  @override
  String get filterCapabilities => 'יכולות';

  @override
  String get noNotificationScopesAvailable => 'אין טווחי הודעות זמינים';

  @override
  String get popularApps => 'אפליקציות פופולריות';

  @override
  String get pleaseProvidePrompt => 'אנא בחר הנושא';

  @override
  String chatWithAppName(String appName) {
    return 'צ\'אט עם $appName';
  }

  @override
  String get defaultAiAssistant => 'עוזר AI ברירת המחדל';

  @override
  String get readyToChat => '✨ מוכן לצ\'אט!';

  @override
  String get connectionNeeded => '🌐 נדרש חיבור';

  @override
  String get checkInternetConnection => 'אנא בדוק את חיבור האינטרנט שלך';

  @override
  String get wasThisHelpful => 'האם זה היה מועיל?';

  @override
  String get thankYouForFeedback => 'תודה על משוב!';

  @override
  String get maxFilesUploadError => 'אתה יכול להעלות רק 4 קבצים בבת אחת';

  @override
  String get attachedFiles => '📎 קבצים מצורפים';

  @override
  String get takePhoto => 'צלם תמונה';

  @override
  String get captureWithCamera => 'צלם בעזרת מצלמה';

  @override
  String get selectImages => 'בחר תמונות';

  @override
  String get chooseFromGallery => 'בחר מהגלריה';

  @override
  String get selectFile => 'בחר קובץ';

  @override
  String get chooseAnyFileType => 'בחר סוג קובץ כלשהו';

  @override
  String get cannotReportOwnMessages => 'לא יכול להדיח את ההודעות שלך';

  @override
  String get messageReportedSuccessfully => '✅ הודעה דווחה בהצלחה';

  @override
  String get confirmReportMessage => 'לדווח על ההודעה הזו?';

  @override
  String get selectChatAssistant => 'בחר עוזר צ\'אט';

  @override
  String get enableMoreApps => 'הפעל אפליקציות נוספות';

  @override
  String get chatCleared => 'הצ\'אט נקוי';

  @override
  String get clearChatTitle => 'נקה צ\'אט?';

  @override
  String get confirmClearChat => 'לנקות את הצ\'אט הזה? לא ניתן לבטל זאת.';

  @override
  String get copy => 'העתק';

  @override
  String get share => 'שתף';

  @override
  String get report => 'דווח';

  @override
  String get microphonePermissionRequired => 'הרשאת מיקרופון נדרשת לביצוע שיחות';

  @override
  String get microphonePermissionDenied =>
      'הרשאת מיקרופון נדחתה. אנא תן הרשאה בהעדפות המערכת > פרטיות וביטחון > מיקרופון.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'בדיקת הרשאת מיקרופון נכשלה: $error';
  }

  @override
  String get failedToTranscribeAudio => 'תמלול שמע נכשל';

  @override
  String get transcribing => 'מתמללל…';

  @override
  String get discardedConversation => 'שיחה מושלכת';

  @override
  String get at => 'ב-';

  @override
  String get from => 'מ-';

  @override
  String get copied => 'הועתק';

  @override
  String get copyLink => 'העתק קישור';

  @override
  String get hideTranscript => 'הסתר תמלול';

  @override
  String get viewTranscript => 'צפה בתמלול';

  @override
  String get conversationDetails => 'פרטי שיחה';

  @override
  String get transcript => 'תמלול';

  @override
  String segmentsCount(int count) {
    return '$count קטעים';
  }

  @override
  String get noTranscriptAvailable => 'אין תמלול זמין';

  @override
  String get noTranscriptMessage => 'לשיחה זו אין תמלול.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'לא ניתן היה ליצור כתובת URL של שיחה.';

  @override
  String get failedToGenerateConversationLink => 'יצירת קישור שיחה נכשלה';

  @override
  String get failedToGenerateShareLink => 'יצירת קישור שיתוף נכשלה';

  @override
  String get reloadingConversations => 'טוען שיחות מחדש…';

  @override
  String get user => 'משתמש';

  @override
  String get starred => 'מסומן בכוכב';

  @override
  String get date => 'תאריך';

  @override
  String get noResultsFound => 'לא נמצאו תוצאות';

  @override
  String get tryAdjustingSearchTerms => 'נסה להתאים מחדש את תנאי החיפוש';

  @override
  String get starConversationsToFindQuickly => 'סמן שיחות בכוכב כדי למצוא אותן במהירות כאן';

  @override
  String noConversationsOnDate(String date) {
    return 'אין שיחות ב-$date';
  }

  @override
  String get trySelectingDifferentDate => 'נסה לבחור תאריך שונה';

  @override
  String get conversations => 'שיחות';

  @override
  String get chat => 'צ\'אט';

  @override
  String get actions => 'פעולות';

  @override
  String get syncAvailable => 'סנכרון זמין';

  @override
  String get referAFriend => 'הפנה חבר';

  @override
  String get help => 'עזרה';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'שדרג ל-Omi Pro';

  @override
  String get getOmiDevice => 'קנה מכשיר Omi';

  @override
  String get loadingMemories => 'טוען זיכרונות…';

  @override
  String get allMemories => 'כל הזיכרונות';

  @override
  String get aboutYou => 'אודותיך';

  @override
  String get manual => 'ידני';

  @override
  String get loadingYourMemories => 'טוען את הזיכרונות שלך…';

  @override
  String get createYourFirstMemory => 'צור את הזיכרון הראשון שלך כדי להתחיל';

  @override
  String get tryAdjustingFilter => 'נסה להתאים מחדש את החיפוש או המסנן';

  @override
  String get whatWouldYouLikeToRemember => 'מה היית רוצה לזכור?';

  @override
  String get category => 'קטגוריה';

  @override
  String get public => 'ציבורי';

  @override
  String get transcriptEditLimitReached => 'התמלול הזה הגיע למגבלת העריכות. השינוי שלך לא נשמר.';

  @override
  String get failedToSaveCheckConnection => 'השמירה נכשלה. אנא בדוק את החיבור שלך.';

  @override
  String get createMemory => 'צור זיכרון';

  @override
  String get deleteMemoryConfirmation => 'למחוק את הזיכרון הזה? לא ניתן לבטל זאת.';

  @override
  String get makePrivate => 'הפוך לפרטי';

  @override
  String get total => 'סה״כ';

  @override
  String get makeAllMemoriesPrivate => 'הפוך את כל הזיכרונות לפרטיים';

  @override
  String get makeAllMemoriesPublic => 'הפוך את כל הזיכרונות לציבוריים';

  @override
  String get permanentlyRemoveAllMemories => 'הסר באופן קבוע את כל הזיכרונות מ-Omi';

  @override
  String get allMemoriesAreNowPrivate => 'כל הזיכרונות פרטיים כעת';

  @override
  String get allMemoriesAreNowPublic => 'כל הזיכרונות ציבוריים כעת';

  @override
  String get clearOmisMemory => 'נקה את הזיכרון של Omi';

  @override
  String clearMemoryConfirmation(int count) {
    return 'כל הזיכרונות ($count) יימחקו. לא ניתן לבטל זאת.';
  }

  @override
  String get omisMemoryCleared => 'הזיכרון של Omi עליך נוקה';

  @override
  String get welcomeToOmi => 'ברוכים הבאים ל-Omi';

  @override
  String get continueWithApple => 'המשך עם Apple';

  @override
  String get continueWithGoogle => 'המשך עם Google';

  @override
  String get byContinuingYouAgree => 'בהמשך שלך, אתה מסכים ל';

  @override
  String get termsOfService => 'תנאי השירות';

  @override
  String get and => ' ו';

  @override
  String get dataAndPrivacy => 'נתונים וביטחון פרטיות';

  @override
  String get secureAuthViaAppleId => 'אימות מאובטח דרך Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'אימות מאובטח דרך חשבון Google';

  @override
  String get whatWeCollect => 'מה אנחנו אוספים';

  @override
  String get dataCollectionMessage =>
      'בהמשך שלך, השיחות, ההקלטות והמידע האישי שלך יישמרו בצורה מאובטחת בשרתים שלנו כדי לספק תובנות בהנעת AI ולהפוך את כל תכונות האפליקציה לאפשריות.';

  @override
  String get dataProtection => 'הגנת נתונים';

  @override
  String get yourDataIsProtected => 'הנתונים שלך מוגנים וכפופים ל';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'אנא בחר בשפה הראשונה שלך';

  @override
  String get chooseYourLanguage => 'בחר את שפתך';

  @override
  String get searchLanguages => 'חפש שפות';

  @override
  String get selectALanguage => 'בחר שפה';

  @override
  String get tryDifferentSearchTerm => 'נסה מונח חיפוש אחר';

  @override
  String get pleaseEnterYourName => 'אנא הזן את שמך';

  @override
  String get nameMustBeAtLeast2Characters => 'השם חייב להיות לפחות 2 תווים';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'ספר לנו איך היית רוצה להיקרא. זה עוזר להתאים אישית את חוויית Omi שלך.';

  @override
  String charactersCount(int count) {
    return '$count תווים';
  }

  @override
  String get microphoneAccess => 'גישה למיקרופון';

  @override
  String get recordAudioConversations => 'הקלט שיחות אודיו';

  @override
  String get screenRecording => 'הקלטת מסך';

  @override
  String get captureSystemAudioFromMeetings => 'תפוס אודיו מערכת מפגישות';

  @override
  String get screenRecordingDescription => 'Omi זקוקה להרשאת הקלטת מסך כדי לתפוס אודיו מערכת מהפגישות בדפדפן שלך.';

  @override
  String get accessibility => 'נגישות';

  @override
  String get detectBrowserBasedMeetings => 'זהה פגישות מבוססות דפדפן';

  @override
  String get accessibilityDescription =>
      'Omi זקוקה להרשאת נגישות כדי לזהות כאשר אתה משתתף בפגישות Zoom, Meet או Teams בדפדפן שלך.';

  @override
  String get pleaseWait => 'אנא המתן…';

  @override
  String get joinTheCommunity => 'הצטרף לקהילה!';

  @override
  String get loadingProfile => 'טוען פרופיל…';

  @override
  String get profileSettings => 'הגדרות פרופיל';

  @override
  String get noEmailSet => 'לא הוגדר דוא\"ל';

  @override
  String get userIdCopiedToClipboard => 'מזהה משתמש הועתק ללוח העריכה';

  @override
  String get yourInformation => 'המידע שלך';

  @override
  String get setYourName => 'קבע את שמך';

  @override
  String get changeYourName => 'שנה את שמך';

  @override
  String get voiceAndPeople => 'קול ואנשים';

  @override
  String get teachOmiYourVoice => 'לימד את Omi את קולך';

  @override
  String get tellOmiWhoSaidIt => 'ספר ל-Omi מי אמר זאת 🗣️';

  @override
  String get payment => 'תשלום';

  @override
  String get addOrChangeYourPaymentMethod => 'הוסף או שנה את שיטת התשלום שלך';

  @override
  String get preferences => 'העדפות';

  @override
  String get helpImproveOmiBySharing => 'עזור לשפר את Omi בשיתוף נתוני ניתוח מאומתות';

  @override
  String get deleteAccount => 'מחק חשבון';

  @override
  String get deleteYourAccountAndAllData => 'מחק את חשבונך וכל הנתונים שלך';

  @override
  String get clearLogs => 'נקה יומנים';

  @override
  String get debugLogsCleared => 'יומני ניפוי הנתונים נוקו';

  @override
  String get exportConversations => 'ייצא שיחות';

  @override
  String get exportAllConversationsToJson => 'ייצא את כל השיחות שלך לקובץ JSON.';

  @override
  String get conversationsExportStarted => 'ייצוא שיחות החל. זה עשוי לקחת כמה שניות, אנא המתן.';

  @override
  String get mcpDescription =>
      'כדי לחבר את Omi עם יישומים אחרים כדי לקרוא, לחפוש ולנהל את הזיכרונות והשיחות שלך. צור מפתח כדי להתחיל.';

  @override
  String get apiKeys => 'מפתחות API';

  @override
  String errorLabel(String error) {
    return 'שגיאה: $error';
  }

  @override
  String get noApiKeysFound => 'לא נמצאו מפתחות API. צור אחד כדי להתחיל.';

  @override
  String get advancedSettings => 'הגדרות מתקדמות';

  @override
  String get triggersWhenNewConversationCreated => 'מופעל כאשר נוצרת שיחה חדשה.';

  @override
  String get triggersWhenNewTranscriptReceived => 'מופעל כאשר מתקבלת עתודה חדשה.';

  @override
  String get realtimeAudioBytes => 'בתים אודיו בזמן אמת';

  @override
  String get triggersWhenAudioBytesReceived => 'מופעל כאשר מתקבלים בתים אודיו.';

  @override
  String get everyXSeconds => 'כל x שניות';

  @override
  String get triggersWhenDaySummaryGenerated => 'מופעל כאשר מתבצע סיכום יום.';

  @override
  String get tryLatestExperimentalFeatures => 'נסה את התכונות הניסיוניות העדכניות מקבוצת Omi.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'מצב אבחון של שירות תמלול';

  @override
  String get enableDetailedDiagnosticMessages => 'הפעל הודעות אבחון מפורטות משירות התמלול';

  @override
  String get autoCreateAndTagNewSpeakers => 'צור וציין בעלי קול חדשים באופן אוטומטי';

  @override
  String get automaticallyCreateNewPerson => 'צור באופן אוטומטי אדם חדש כאשר שם מזוהה בעתודה.';

  @override
  String get pilotFeatures => 'תכונות חלוציות';

  @override
  String get pilotFeaturesDescription => 'התכונות הללו הן בדיקות וללא התחייבות לתמיכה.';

  @override
  String get suggestFollowUpQuestion => 'הצע שאלת המשך';

  @override
  String get saveSettings => 'שמור הגדרות';

  @override
  String get syncingDeveloperSettings => 'סנכרון הגדרות מפתח…';

  @override
  String get summary => 'סיכום';

  @override
  String get auto => 'אוטומטי';

  @override
  String get noSummaryForApp => 'אין סיכום זמין עבור אפליקציה זו. נסה אפליקציה אחרת לקבלת תוצאות טובות יותר.';

  @override
  String get tryAnotherApp => 'נסה אפליקציה אחרת';

  @override
  String generatedBy(String appName) {
    return 'הנוצר על ידי $appName';
  }

  @override
  String get overview => 'סקירה כללית';

  @override
  String get otherAppResults => 'תוצאות אפליקציות אחרות';

  @override
  String get unknownApp => 'אפליקציה לא ידועה';

  @override
  String get noSummaryAvailable => 'אין סיכום זמין';

  @override
  String get conversationNoSummaryYet => 'לשיחה זו אין סיכום עדיין.';

  @override
  String get chooseSummarizationApp => 'בחר אפליקציית סיכום';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName הוגדרה כאפליקציית סיכום ברירת המחדל';
  }

  @override
  String get letOmiChooseAutomatically => 'תן לOmi לבחור את האפליקציה הטובה ביותר באופן אוטומטי';

  @override
  String get deleteConversationConfirmation => 'למחוק את השיחה הזו? לא ניתן לבטל זאת.';

  @override
  String get conversationDeleted => 'השיחה נמחקה';

  @override
  String get generatingLink => 'הוצר קישור…';

  @override
  String get editConversation => 'ערוך שיחה';

  @override
  String get conversationLinkCopiedToClipboard => 'קישור השיחה הועתק ללוח העריכה';

  @override
  String get conversationTranscriptCopiedToClipboard => 'עתודת השיחה הועתקה ללוח העריכה';

  @override
  String get editConversationDialogTitle => 'ערוך שיחה';

  @override
  String get changeTheConversationTitle => 'שנה את כותרת השיחה';

  @override
  String get conversationTitle => 'כותרת השיחה';

  @override
  String get enterConversationTitle => 'הזן כותרת שיחה…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'כותרת השיחה עודכנה בהצלחה';

  @override
  String get failedToUpdateConversationTitle => 'עדכון כותרת השיחה נכשל';

  @override
  String get errorUpdatingConversationTitle => 'שגיאה בעדכון כותרת השיחה';

  @override
  String get settingUp => 'מתקדם…';

  @override
  String get startYourFirstRecording => 'התחל את ההקלטה הראשונה שלך';

  @override
  String get preparingSystemAudioCapture => 'הכנה ללכידת אודיו מערכת';

  @override
  String get reconnecting => 'חיבור חדש…';

  @override
  String get recordingActive => 'הקלטה פעילה';

  @override
  String get startRecording => 'התחל הקלטה';

  @override
  String resumingInCountdown(String countdown) {
    return 'ממשך ב${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'לחץ על הפעלה כדי להמשיך';

  @override
  String get listeningForAudio => 'מקשיב לאודיו…';

  @override
  String get preparingAudioCapture => 'הכנה ללכידת אודיו';

  @override
  String get clickToBeginRecording => 'לחץ כדי להתחיל הקלטה';

  @override
  String get translated => 'תורגם';

  @override
  String get liveTranscript => 'עתודה חיה';

  @override
  String segmentsSingular(String count) {
    return '$count קטע';
  }

  @override
  String segmentsPlural(String count) {
    return '$count קטעים';
  }

  @override
  String get paused => 'מושהה';

  @override
  String get initializing => 'אתחול…';

  @override
  String get recording => 'הקלטה';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'מיקרופון השתנה. ממשך ב${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'לחץ על הפעלה כדי להמשיך או עצור כדי לסיים';

  @override
  String get settingUpSystemAudioCapture => 'הגדרה של לכידת אודיו מערכת';

  @override
  String get clickToBeginRecordingSystemAudio => 'לחץ כדי להתחיל הקלטת אודיו מערכת';

  @override
  String get you => 'אתה';

  @override
  String speakerWithId(String speakerId) {
    return 'דובר $speakerId';
  }

  @override
  String get translatedByOmi => 'תורגם על ידי Omi';

  @override
  String get backToConversations => 'חזור לשיחות';

  @override
  String get systemAudio => 'מערכת';

  @override
  String get mic => 'מיק';

  @override
  String audioInputSetTo(String deviceName) {
    return 'קלט אודיו מוגדר ל$deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'שגיאה בהחלפת התקן אודיו: $error';
  }

  @override
  String get selectAudioInput => 'בחר קלט אודיו';

  @override
  String get loadingDevices => 'טוען התקנים…';

  @override
  String get settingsHeader => 'הגדרות';

  @override
  String get plansAndBilling => 'תוכניות וחיוב';

  @override
  String get calendarIntegration => 'שילוב יומן';

  @override
  String get dailySummary => 'סיכום יומי';

  @override
  String get developer => 'מפתח';

  @override
  String get about => 'אודות';

  @override
  String get selectTime => 'בחר זמן';

  @override
  String get accountGroup => 'חשבון';

  @override
  String get signOutQuestion => 'להתנתק?';

  @override
  String get signOutConfirmation =>
      'תצטרך להתחבר שוב כדי לראות את השיחות שלך. המכשיר המשויך והעדפות האפליקציה נשארים בטלפון הזה.';

  @override
  String get customVocabularyHeader => 'אוצר מילים מותאם אישית';

  @override
  String get addWordsDescription => 'הוסף מילים שOmi צריכה להכיר בזמן התמלול.';

  @override
  String get enterWordsHint => 'הזן מילים (מופרדות בפסיקים)';

  @override
  String get dailySummaryHeader => 'סיכום יומי';

  @override
  String get dailySummaryTitle => 'סיכום יומי';

  @override
  String get dailySummaryDescription => 'קבל סיכום מותאם אישית של שיחות היום שלך שהועבר כהודעה.';

  @override
  String get deliveryTime => 'זמן הגשה';

  @override
  String get subscription => 'מנוי';

  @override
  String get viewPlansAndUsage => 'צפה בתוכניות ובשימוש';

  @override
  String get viewPlansDescription => 'נהל את המנוי שלך וראה סטטיסטיקות שימוש';

  @override
  String get addOrChangePaymentMethod => 'הוסף או שנה את שיטת התשלום שלך';

  @override
  String get displayOptions => 'אפשרויות תצוגה';

  @override
  String get showMeetingsInMenuBar => 'הצג פגישות בשורת התפריטים';

  @override
  String get displayUpcomingMeetingsDescription => 'הצג פגישות קרובות בשורת התפריטים';

  @override
  String get showEventsWithoutParticipants => 'הצג אירועים ללא משתתפים';

  @override
  String get includePersonalEventsDescription => 'כלול אירועים אישיים ללא משתתפים';

  @override
  String get upcomingMeetings => 'פגישות קרובות';

  @override
  String get checkingNext7Days => 'בדיקה 7 הימים הקרובים';

  @override
  String get shortcuts => 'קיצורים';

  @override
  String get shortcutChangeInstruction => 'לחץ על קיצור כדי לשנות אותו. לחץ Escape כדי לבטל.';

  @override
  String get importDataDescription => 'ייבא נתונים ממקורות אחרים';

  @override
  String get exportConversationsDescription => 'ייצא שיחות ל-JSON';

  @override
  String get exportingConversations => 'ייצוא שיחות…';

  @override
  String get deleteKnowledgeGraphQuestion => 'מחק גרף ידע?';

  @override
  String get connectOmiWithAI => 'חבר את Omi עם עוזרים AI';

  @override
  String get noAPIKeys => 'אין מפתחות API. צור אחד כדי להתחיל.';

  @override
  String get autoCreateWhenDetected => 'צור באופן אוטומטי כאשר שם מזוהה';

  @override
  String get trackPersonalGoals => 'עקוב אחר יעדים אישיים בדף הבית';

  @override
  String get endpointURL => 'כתובת URL של נקודת קצה';

  @override
  String get links => 'קישורים';

  @override
  String get discordMemberCount => '8000+ חברים ב-Discord';

  @override
  String get userInformation => 'מידע משתמש';

  @override
  String get capabilities => 'יכולות';

  @override
  String get previewScreenshots => 'תצוגה מקדימה של צילומי מסך';

  @override
  String get holdOnPreparingForm => 'המתן, אנחנו מכינים את הטופס עבורך';

  @override
  String get bySubmittingYouAgreeToOmi => 'בהגשה, אתה מסכים ל-Omi';

  @override
  String get termsAndPrivacyPolicy => 'תנאים ומדיניות פרטיות';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'עוזר לאבחן בעיות. מחיקה אוטומטית לאחר 3 ימים.';

  @override
  String get manageYourApp => 'נהל את האפליקציה שלך';

  @override
  String get updatingYourApp => 'עדכון האפליקציה שלך';

  @override
  String get fetchingYourAppDetails => 'אחזור פרטי האפליקציה שלך';

  @override
  String get updateAppQuestion => 'עדכן אפליקציה?';

  @override
  String get updateAppConfirmation => 'השינויים יפורסמו לאחר בדיקה של הצוות שלנו.';

  @override
  String get updateApp => 'עדכן אפליקציה';

  @override
  String get createAndSubmitNewApp => 'צור והגש אפליקציה חדשה';

  @override
  String appsCount(String count) {
    return 'אפליקציות ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'אפליקציות פרטיות ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'אפליקציות ציבוריות ($count)';
  }

  @override
  String get no => 'לא';

  @override
  String get subscriptionCancelledSuccessfully => 'המנוי בוטל בהצלחה. הוא יישאר פעיל עד סוף תקופת החיוב הנוכחית.';

  @override
  String get failedToCancelSubscription => 'ביטול המנוי נכשל. אנא נסה שוב.';

  @override
  String get invalidPaymentUrl => 'כתובת URL לתשלום לא חוקית';

  @override
  String get permissionsAndTriggers => 'הרשאות וטריגרים';

  @override
  String get chatFeatures => 'תכונות צ\'אט';

  @override
  String get uninstall => 'הסר התקנה';

  @override
  String get installs => 'התקנות';

  @override
  String get priceLabel => 'מחיר';

  @override
  String get updatedLabel => 'עודכן';

  @override
  String get createdLabel => 'נוצר';

  @override
  String get featuredLabel => 'מובחר';

  @override
  String get cancelSubscriptionQuestion => 'בטל מנוי?';

  @override
  String get cancelSubscriptionConfirmation => 'תהיה לך גישה מתמשכת עד סוף תקופת החיוב הנוכחית.';

  @override
  String get cancelSubscriptionButton => 'בטל מנוי';

  @override
  String get cancelling => 'ביטול…';

  @override
  String get betaTesterMessage => 'אתה בודק בטא עבור אפליקציה זו. היא עדיין לא ציבורית. היא תהיה ציבורית לאחר אישור.';

  @override
  String get appUnderReviewMessage => 'האפליקציה שלך נמצאת בבדיקה וגלויה רק לך. היא תהיה ציבורית לאחר אישור.';

  @override
  String get appRejectedMessage => 'האפליקציה שלך נדחתה. אנא עדכן את פרטי האפליקציה והגש מחדש לבדיקה.';

  @override
  String get invalidIntegrationUrl => 'כתובת URL של שילוב לא חוקית';

  @override
  String get tapToComplete => 'לחץ כדי להשלים';

  @override
  String get invalidSetupInstructionsUrl => 'כתובת URL של הוראות הגדרה לא חוקית';

  @override
  String get pushToTalk => 'דחוף לדבר';

  @override
  String get summaryPrompt => 'בקשת סיכום';

  @override
  String get pleaseSelectARating => 'אנא בחר דירוג';

  @override
  String get reviewAddedSuccessfully => 'סקירה נוספה בהצלחה 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'סקירה עודכנה בהצלחה 🚀';

  @override
  String get failedToSubmitReview => 'הגשת הסקירה נכשלה. אנא נסה שוב.';

  @override
  String get addYourReview => 'הוסף את הסקירה שלך';

  @override
  String get editYourReview => 'ערוך את הסקירה שלך';

  @override
  String get writeAReviewOptional => 'כתוב סקירה (אופציונלי)';

  @override
  String get submitReview => 'הגש סקירה';

  @override
  String get updateReview => 'עדכן סקירה';

  @override
  String get yourReview => 'הסקירה שלך';

  @override
  String get anonymousUser => 'משתמש אנונימי';

  @override
  String get issueActivatingApp => 'היתה בעיה בהפעלת האפליקציה הזו. אנא נסה שוב.';

  @override
  String get dataAccessNoticeDescription =>
      'אפליקציה זו תגיע לגישה לנתונים שלך. Omi AI אינה אחראית לאופן השימוש, השינוי או המחיקה של הנתונים שלך על ידי אפליקציה זו.';

  @override
  String get copyUrl => 'העתק כתובת URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'ב\'';

  @override
  String get weekdayTue => 'ג\'';

  @override
  String get weekdayWed => 'ד\'';

  @override
  String get weekdayThu => 'ה\'';

  @override
  String get weekdayFri => 'ו\'';

  @override
  String get weekdaySat => 'ש\'';

  @override
  String get weekdaySun => 'א\'';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'שילוב $serviceName בקרוב';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'כבר יצא ל$platform';
  }

  @override
  String get anotherPlatform => 'פלטפורמה אחרת';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'אנא האמת עם $serviceName בהגדרות > שילובי משימות';
  }

  @override
  String addingToService(String serviceName) {
    return 'הוספה ל$serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'נוסף ל$serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'הוספה ל$serviceName נכשלה';
  }

  @override
  String get permissionDeniedForAppleReminders => 'הרשאה נדחתה ל-Apple Reminders';

  @override
  String failedToCreateApiKey(String error) {
    return 'יצירת מפתח API של ספק נכשלה: $error';
  }

  @override
  String get createAKey => 'צור מפתח';

  @override
  String get apiKeyRevokedSuccessfully => 'מפתח API בוטל בהצלחה';

  @override
  String failedToRevokeApiKey(String error) {
    return 'ביטול מפתח API נכשל: $error';
  }

  @override
  String get omiApiKeys => 'מפתחות API של Omi';

  @override
  String get apiKeysDescription =>
      'מפתחות API משמשים לאימות כאשר האפליקציה שלך תקשרת עם שרת Omi. הם מאפשרים לאפליקציה שלך ליצור זיכרונות ולגשת לשירותי Omi אחרים בצורה מאובטחת.';

  @override
  String get aboutOmiApiKeys => 'אודות מפתחות API של Omi';

  @override
  String get yourNewKey => 'המפתח החדש שלך:';

  @override
  String get copyToClipboard => 'העתק ללוח העריכה';

  @override
  String get pleaseCopyKeyNow => 'אנא העתק אותו כעת וכתוב אותו למקום בטוח כלשהו.';

  @override
  String get willNotSeeAgain => 'לא תוכל לראות זאת שוב.';

  @override
  String get revokeKey => 'בטל מפתח';

  @override
  String get revokeApiKeyQuestion => 'בטל מפתח API?';

  @override
  String get revokeApiKeyWarning => 'אפליקציות שמשתמשות במפתח הזה יאבדו גישה ל-API. לא ניתן לבטל זאת.';

  @override
  String get revoke => 'בטל';

  @override
  String get whatWouldYouLikeToCreate => 'מה היית רוצה ליצור?';

  @override
  String get createAnApp => 'צור אפליקציה';

  @override
  String get itemApp => 'אפליקציה';

  @override
  String keepItemPublic(String item) {
    return 'שמור $item ציבורית';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'הפוך $item לציבורית?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'הפוך $item לפרטית?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'אם תפוך את ה$item לציבורית, היא יכולה להשתמש בה כל אחד';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'אם תפוך את ה$item לפרטית כעת, היא תפסיק לעבוד עבור כולם ותהיה גלויה רק לך';
  }

  @override
  String get manageApp => 'נהל אפליקציה';

  @override
  String deleteItemTitle(String item) {
    return 'מחק $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'מחק $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return 'מחיקת ה$item אינה ניתנת לביטול.';
  }

  @override
  String get revokeKeyQuestion => 'בטל מפתח?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'כל מה שמשתמש ב-\"$keyName\" יאבד גישה. לא ניתן לבטל זאת.';
  }

  @override
  String get createNewKey => 'צור מפתח חדש';

  @override
  String get keyNameHint => 'למשל, Claude Desktop';

  @override
  String get pleaseEnterAName => 'אנא הזן שם.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'יצירת מפתח נכשלה: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'יצירת מפתח נכשלה. אנא נסה שוב.';

  @override
  String get keyCreated => 'מפתח נוצר';

  @override
  String get keyCreatedMessage => 'המפתח החדש שלך נוצר. אנא העתק אותו כעת. לא תוכל לראות זאת שוב.';

  @override
  String get keyWord => 'מפתח';

  @override
  String get externalAppAccess => 'גישה לאפליקציה חיצונית';

  @override
  String get externalAppAccessDescription =>
      'היישומים המותקנים הבאים כוללים שילובים חיצוניים ויכולים לגשת לנתונים שלך, כגון שיחות וזיכרונות.';

  @override
  String get noExternalAppsHaveAccess => 'לאיזה אפליקציות חיצוניות אין גישה לנתונים שלך.';

  @override
  String get maximumSecurityE2ee => 'אבטחה מקסימלית (E2EE)';

  @override
  String get importantTradeoffs => 'סחר חשוב:';

  @override
  String get e2eeTradeoff1 => '• ייתכן שחלק מהתכונות כמו שילובי אפליקציות חיצוניות יהיו מובטלות.';

  @override
  String get e2eeTradeoff2 => '• אם תאבד את הסיסמה שלך, לא ניתן לשחזר את הנתונים שלך.';

  @override
  String get featureComingSoon => 'התכונה הזו בקרוב!';

  @override
  String get migrationInProgressMessage => 'הגירה מתנהלת. לא תוכל לשנות את רמת ההגנה עד שזה יוסיף.';

  @override
  String get migrationFailed => 'הגירה נכשלה';

  @override
  String migratingFromTo(String source, String target) {
    return 'הגירה מ$source ל$target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total אובייקטים';
  }

  @override
  String get secureEncryption => 'הצפנה מאובטחת';

  @override
  String get endToEndEncryption => 'הצפנה מקצה לקצה';

  @override
  String get dataAlwaysEncrypted => 'ללא קשר לרמה, הנתונים שלך תמיד מוצפנים במנוחה ובתנועה.';

  @override
  String get readOnlyScope => 'קריאה בלבד';

  @override
  String get fullAccessScope => 'גישה מלאה';

  @override
  String get readScope => 'קריאה';

  @override
  String get writeScope => 'כתיבה';

  @override
  String get apiKeyCreated => 'מפתח API נוצר!';

  @override
  String get saveKeyWarning => 'שמור מפתח זה עכשיו! לא תוכל לראות זאת שוב.';

  @override
  String get yourApiKey => 'המפתח API שלך';

  @override
  String get tapToCopy => 'לחץ כדי להעתיק';

  @override
  String get copyKey => 'העתק מפתח';

  @override
  String get createApiKey => 'צור מפתח API';

  @override
  String get accessDataProgrammatically => 'גשת לנתונים שלך בתוכנה';

  @override
  String get keyNameLabel => 'שם מפתח';

  @override
  String get keyNamePlaceholder => 'למשל, שילוב האפליקציה שלי';

  @override
  String get permissionsLabel => 'הרשאות';

  @override
  String get permissionsInfoNote => 'R = קריאה, W = כתיבה. ברירת המחדל היא קריאה בלבד אם לא נבחר דבר.';

  @override
  String get developerApi => 'API מפתח';

  @override
  String get createAKeyToGetStarted => 'צור מפתח כדי להתחיל';

  @override
  String errorWithMessage(String error) {
    return 'שגיאה: $error';
  }

  @override
  String get omiTraining => 'הדרכה של Omi';

  @override
  String get trainingDataProgram => 'תוכנית נתוני הדרכה';

  @override
  String get getOmiUnlimitedFree => 'קבל Omi Pro בחינם על ידי תרומת הנתונים שלך לאימון מודלי AI.';

  @override
  String get trainingDataBullets => '• הנתונים שלך עוזרים לשפר את מודלי ה-AI\n• רק נתונים לא רגישים משותפים';

  @override
  String get learnMoreAtOmiTraining => 'למד עוד בכתובת omi.me/training';

  @override
  String get agreeToContributeData => 'אני מבין ומסכים לתרום את הנתונים שלי לאימון AI';

  @override
  String get submitRequest => 'הגש בקשה';

  @override
  String get thankYouRequestUnderReview => 'תודה! הבקשה שלך נמצאת בבדיקה. אנחנו נודיע לך לאחר אישור.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'התוכנית שלך תישאר פעילה עד $date. לאחר מכן, תאבד גישה לתכונות הבלתי מוגבלות שלך.';
  }

  @override
  String get confirmCancellation => 'אשר ביטול';

  @override
  String get keepMyPlan => 'שמור את התוכנית שלי';

  @override
  String get subscriptionSetToCancel => 'המנוי שלך מוגדר לביטול בסוף התקופה.';

  @override
  String get switchedToOnDevice => 'עבר לתמלול על ההתקן';

  @override
  String get couldNotSwitchToFreePlan => 'לא ניתן לעבור לתוכנית חינם. אנא נסה שוב.';

  @override
  String get couldNotLoadPlans => 'לא ניתן לטעון תוכניות זמינות. אנא נסה שוב.';

  @override
  String get selectedPlanNotAvailable => 'התוכנית שנבחרה אינה זמינה. אנא נסה שוב.';

  @override
  String get upgradeToAnnualPlan => 'שדרוג לתוכנית שנתית';

  @override
  String get importantBillingInfo => 'מידע תשלום חשוב:';

  @override
  String get monthlyPlanContinues => 'תוכניתך החודשית הנוכחית תמשיך עד סוף תקופת החיוב שלך';

  @override
  String get paymentMethodCharged => 'שיטת התשלום הקיימת שלך תחויב באופן אוטומטי כאשר התוכנית החודשית שלך תסתיים';

  @override
  String get annualSubscriptionStarts => 'המנוי השנתי שלך ל-12 חודשים יתחיל באופן אוטומטי לאחר החיוב';

  @override
  String get thirteenMonthsCoverage => 'תקבל 13 חודשים של כיסוי בסך הכל (חודש נוכחי + 12 חודשים שנתיים)';

  @override
  String get confirmUpgrade => 'אשר שדרוג';

  @override
  String get confirmPlanChange => 'אשר שינוי תוכנית';

  @override
  String get confirmAndProceed => 'אשר והמשך';

  @override
  String get upgradeScheduled => 'שדרוג מתוכנן';

  @override
  String get changePlan => 'שנה תוכנית';

  @override
  String get upgradeAlreadyScheduled => 'השדרוג שלך לתוכנית שנתית כבר מתוכנן';

  @override
  String get youAreOnUnlimitedPlan => 'אתה ב-Unlimited Plan.';

  @override
  String planEndedOn(String date) {
    return 'התוכנית שלך הסתיימה ב-$date.\nהירשם מחדש כעת - תחויב מיד לתקופת חיוב חדשה.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'תוכנית $plan שלך מסתיימת ב-$date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'הירשם מחדש כעת כדי לשמור על ההטבות שלך - לא תחויב עד $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'התוכנית שלך מוגדרת להיות מבוטלת ב-$date.\nהירשם מחדש כעת כדי לשמור על ההטבות שלך - לא תחויב עד $date.';
  }

  @override
  String get annualPlanStartsAutomatically => 'התוכנית השנתית שלך תתחיל באופן אוטומטי כאשר התוכנית החודשית שלך תסתיים.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'תוכנית $plan שלך תתחדש ב-$date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'התוכנית שלך מתחדשת ב-$date.';
  }

  @override
  String get unlimitedConversations => 'שיחות בלתי מוגבלות';

  @override
  String get askOmiAnything => 'שאל את Omi כל דבר על חייך';

  @override
  String get unlockOmiInfiniteMemory => 'זיכרונות ללא הגבלה';

  @override
  String get youreOnAnnualPlan => 'אתה ב-Annual Plan';

  @override
  String get alreadyBestValuePlan => 'כבר יש לך את התוכנית בעלת הערך הטוב ביותר. אין צורך בשינויים.';

  @override
  String get unableToLoadPlans => 'לא ניתן לטעון תוכניות';

  @override
  String get checkConnectionTryAgain => 'בדקו את החיבור ונסו שוב.';

  @override
  String get useFreePlan => 'השתמש בתוכנית חינם';

  @override
  String get continueText => 'המשך';

  @override
  String get checkoutExistingSubscription => 'כבר יש לך מנוי. אפשר לנהל את המנוי הקיים במקום להתחיל מנוי חדש.';

  @override
  String get resubscribeFirstToChangePlans => 'הירשמו מחדש קודם כדי לשנות תוכנית.';

  @override
  String get resubscribe => 'הירשם מחדש';

  @override
  String get couldNotOpenPaymentSettings => 'לא ניתן לפתוח הגדרות תשלום. אנא נסה שוב.';

  @override
  String get managePaymentMethod => 'נהל שיטת תשלום';

  @override
  String get cancelSubscription => 'בטל מנוי';

  @override
  String endsOnDate(String date) {
    return 'מסתיים ב-$date';
  }

  @override
  String get active => 'פעיל';

  @override
  String get freePlan => 'תוכנית חינם';

  @override
  String get configure => 'הגדר';

  @override
  String get privacyInformation => 'מידע פרטיות';

  @override
  String get yourPrivacyMattersToUs => 'הפרטיות שלך חשובה לנו';

  @override
  String get whatWeTrack => 'מה אנחנו עוקבים';

  @override
  String get anonymityAndPrivacy => 'אנונימיות ופרטיות';

  @override
  String get optInAndOptOutOptions => 'אפשרויות הצטרפות והסרה';

  @override
  String get ourCommitment => 'ההתחייבות שלנו';

  @override
  String get password => 'סיסמה';

  @override
  String get saveCredentials => 'שמור פרטים';

  @override
  String get clearCredentials => 'נקה פרטים';

  @override
  String summaryGeneratedForDate(String date) {
    return 'סיכום שנוצר עבור $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations => 'נכשל בהפקת סיכום. ודא שיש לך שיחות ליום זה.';

  @override
  String get summaryNotFound => 'סיכום לא נמצא';

  @override
  String get yourDaysJourney => 'המסע של היום שלך';

  @override
  String get highlights => 'הדגשות';

  @override
  String get unresolvedQuestions => 'שאלות שלא נענו';

  @override
  String get decisions => 'החלטות';

  @override
  String get learnings => 'למידות';

  @override
  String get autoDeletesAfterThreeDays => 'מוחק באופן אוטומטי לאחר 3 ימים.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'תרשים הידע נמחק בהצלחה';

  @override
  String get exportStartedMayTakeFewSeconds => 'ייצוא החל. זה עשוי לקחת כמה שניות…';

  @override
  String get configureDailySummaryDigest => 'הגדר את תקציר המשימות היומי שלך';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'גישה ל-$dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'הופעל על ידי $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription ו-is $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Is $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'אין גישת נתונים ספציפית מוגדרת.';

  @override
  String get minutes => 'דקות';

  @override
  String get omiHas => 'ל-Omi יש:';

  @override
  String get premiumMinutesUsed => 'דקות פרימיום שבהן נעשה שימוש.';

  @override
  String get setupOnDevice => 'הגדר במכשיר';

  @override
  String get forUnlimitedFreeTranscription => 'לתמלול חינם בלתי מוגבל.';

  @override
  String premiumMinsLeft(int count) {
    return '$count דקות פרימיום נותרו.';
  }

  @override
  String get alwaysAvailable => 'תמיד זמין.';

  @override
  String get importHistory => 'היסטוריית ייבוא';

  @override
  String get noImportsYet => 'אין ייבואים עדיין';

  @override
  String get selectZipFileToImport => 'בחר את קובץ .zip לייבוא!';

  @override
  String get otherDevicesComingSoon => 'מכשירים אחרים בקרוב';

  @override
  String get deleteAllLimitlessConversations => 'מחק את כל שיחות Limitless?';

  @override
  String get deleteAllLimitlessWarning => 'כל השיחות שיובאו מ-Limitless יימחקו. לא ניתן לבטל זאת.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'מחק $count שיחות Limitless';
  }

  @override
  String get failedToDeleteConversations => 'נכשל במחיקת שיחות';

  @override
  String get deleteImportedData => 'מחק נתונים מיובאים';

  @override
  String get statusPending => 'בתהליך';

  @override
  String get statusProcessing => 'בעיבוד';

  @override
  String get statusCompleted => 'הושלם';

  @override
  String get statusFailed => 'נכשל';

  @override
  String nConversations(int count) {
    return '$count שיחות';
  }

  @override
  String get pleaseEnterName => 'אנא הזן שם';

  @override
  String get nameMustBeBetweenCharacters => 'השם חייב להיות בין 2 ל-40 תווים';

  @override
  String get deleteSampleQuestion => 'מחק דוגמה?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'דגימת הקול של $name תוסר. לא ניתן לבטל זאת.';
  }

  @override
  String get confirmDeletion => 'אשר מחיקה';

  @override
  String deletePersonConfirmation(String name) {
    return 'פעולה זו מסירה את דגימות הקול של $name ואי אפשר לבטל אותה. הדברים שנאמרו בשיחות קודמות יהפכו לדוברים ללא שם.';
  }

  @override
  String get howItWorksTitle => 'איך זה עובד?';

  @override
  String get tapToDelete => 'הקש כדי למחוק';

  @override
  String get newTag => 'חדש';

  @override
  String get needHelpChatWithUs => 'צריך עזרה? שוחח איתנו';

  @override
  String get localStorageEnabled => 'אחסון מקומי מופעל';

  @override
  String get localStorageDisabled => 'אחסון מקומי מבוטל';

  @override
  String failedToUpdateSettings(String error) {
    return 'נכשל בעדכון הגדרות: $error';
  }

  @override
  String get privacyNotice => 'הודעת פרטיות';

  @override
  String get recordingsMayCaptureOthers =>
      'הקלטות עשויות ללכוד קולות של אחרים. ודא שיש לך הסכמה מכל המשתתפים לפני הפעלה.';

  @override
  String get enable => 'הפעל';

  @override
  String get storeAudioOnPhone => 'שמירת שמע בטלפון';

  @override
  String get on => 'פעיל';

  @override
  String get storeAudioDescription =>
      'אפשר להפעיל שיחות אחרונות מיד מהטלפון. Omi שומר את ההקלטות מ-7 הימים האחרונים, עד 2 GB, ותמיד שומר שמע שעדיין לא הועלה. בחרו תמיד כדי לשמור הכול.';

  @override
  String get cloudStorageEnabled => 'אחסון ענן מופעל';

  @override
  String get cloudStorageDisabled => 'אחסון ענן מבוטל';

  @override
  String get enableCloudStorage => 'הפעל אחסון ענן';

  @override
  String get storeAudioOnCloud => 'אחסן אודיו בענן';

  @override
  String get cloudStorageDialogMessage => 'הקלטות ההזמנה שלך תאוחסנה בפרטי אחסון ענן כפי שאתה מדבר.';

  @override
  String get storeAudioCloudDescription => 'מעלה את ההקלטות שלך בזמן שאתה מדבר, כדי שתוכל להשמיע אותן מאוחר יותר.';

  @override
  String get downloadingFirmware => 'הורדת Firmware';

  @override
  String get installingFirmware => 'התקנת Firmware';

  @override
  String get firmwareUpdateWarning => 'אל תסגור את האפליקציה או תכבה את המכשיר. זה עלול לפגוע במכשיר שלך.';

  @override
  String get firmwareUpdated => 'Firmware עודכן';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'אנא הפעל מחדש את $deviceName כדי להשלים את העדכון.';
  }

  @override
  String get yourDeviceIsUpToDate => 'המכשיר שלך עדכני';

  @override
  String get currentVersion => 'גרסה נוכחית';

  @override
  String get latestVersion => 'גרסה חדישה ביותר';

  @override
  String get whatsNew => 'מה חדש';

  @override
  String get installUpdate => 'התקן עדכון';

  @override
  String get updateNow => 'עדכן עכשיו';

  @override
  String get updateGuide => 'מדריך עדכון';

  @override
  String get checkingForUpdates => 'בדוק עדכונים';

  @override
  String get checkingFirmwareVersion => 'בדוק גרסת firmware…';

  @override
  String get firmwareUpdate => 'עדכון Firmware';

  @override
  String get payments => 'תשלומים';

  @override
  String get connectPaymentMethodInfo => 'חבר שיטת תשלום למטה כדי להתחיל לקבל כסף לאפליקציות שלך.';

  @override
  String get selectedPaymentMethod => 'שיטת תשלום שנבחרה';

  @override
  String get availablePaymentMethods => 'שיטות תשלום זמינות';

  @override
  String get activeStatus => 'פעיל';

  @override
  String get connectedStatus => 'מחובר';

  @override
  String get notConnectedStatus => 'לא מחובר';

  @override
  String get setActive => 'הגדר כפעיל';

  @override
  String get getPaidThroughStripe => 'קבל כסף עבור מכירות האפליקציה שלך דרך Stripe';

  @override
  String get monthlyPayouts => 'תשלומים חודשיים';

  @override
  String get monthlyPayoutsDescription => 'קבל תשלומים חודשיים ישירות לחשבון שלך כאשר תגיע ל-\$10 בהכנסות';

  @override
  String get secureAndReliable => 'בטוח ואמין';

  @override
  String get stripeSecureDescription => 'Stripe מבטיח העברות בטוחות וזמניות של הכנסות האפליקציה שלך';

  @override
  String get selectYourCountry => 'בחר את המדינה שלך';

  @override
  String get countrySelectionPermanent => 'בחירת המדינה שלך היא קבועה ולא ניתן לשנות אותה מאוחר יותר.';

  @override
  String get byClickingConnectNow => 'על ידי לחיצה על \"Connect Now\" אתה מסכים ל-';

  @override
  String get stripeConnectedAccountAgreement => 'הסכם Stripe Connected Account';

  @override
  String get errorConnectingToStripe => 'שגיאה בחיבור ל-Stripe! אנא נסה שוב מאוחר יותר.';

  @override
  String get connectingYourStripeAccount => 'חיבור חשבון Stripe שלך';

  @override
  String get stripeOnboardingInstructions =>
      'אנא השלם את תהליך ההתרשמות של Stripe בדפדפן שלך. דף זה יתעדכן באופן אוטומטי לאחר השלמתו.';

  @override
  String get failedTryAgain => 'נכשל? נסה שוב';

  @override
  String get illDoItLater => 'אעשה זאת מאוחר יותר';

  @override
  String get successfullyConnected => 'מחובר בהצלחה!';

  @override
  String get stripeReadyForPayments =>
      'חשבון Stripe שלך מוכן כעת לקבל תשלומים. אתה יכול להתחיל להרוויח מכל מכירות האפליקציה שלך מיד.';

  @override
  String get updateStripeDetails => 'עדכן פרטי Stripe';

  @override
  String get errorUpdatingStripeDetails => 'שגיאה בעדכון פרטי Stripe! אנא נסה שוב מאוחר יותר.';

  @override
  String get updatePayPal => 'עדכן PayPal';

  @override
  String get setUpPayPal => 'הגדר PayPal';

  @override
  String get updatePayPalAccountDetails => 'עדכן את פרטי חשבון PayPal שלך';

  @override
  String get connectPayPalToReceivePayments => 'חבר את חשבון PayPal שלך כדי להתחיל לקבל תשלומים עבור האפליקציות שלך';

  @override
  String get paypalEmail => 'אימייל PayPal';

  @override
  String get paypalMeLink => 'קישור PayPal.me';

  @override
  String get stripeRecommendation => 'אם Stripe זמין במדינתך, אנחנו ממליצים בחום להשתמש בו לתשלומים מהירים וקלים יותר.';

  @override
  String get updatePayPalDetails => 'עדכן פרטי PayPal';

  @override
  String get savePayPalDetails => 'שמור פרטי PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'אנא הזן את אימייל PayPal שלך';

  @override
  String get pleaseEnterPayPalMeLink => 'אנא הזן את קישור PayPal.me שלך';

  @override
  String get doNotIncludeHttpInLink => 'אל תכלול http או https או www בקישור';

  @override
  String get pleaseEnterValidPayPalMeLink => 'אנא הזן קישור PayPal.me תקין';

  @override
  String get pleaseEnterValidEmail => 'אנא הזן כתובת דואר אלקטרוני תקינה';

  @override
  String get syncingYourRecordings => 'סנכרון ההקלטות שלך';

  @override
  String get syncYourRecordings => 'סנכרן את ההקלטות שלך';

  @override
  String get syncNow => 'סנכרן עכשיו';

  @override
  String get error => 'שגיאה';

  @override
  String get speechSamples => 'דגימות דיבור';

  @override
  String additionalSampleIndex(String index) {
    return 'דוגמה נוספת $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'משך: $seconds שניות';
  }

  @override
  String get additionalSpeechSampleRemoved => 'דוגמה דיבור נוספת הוסרה';

  @override
  String get consentDataMessage =>
      'בהמשך, השיחות, ההקלטות והמידע האישי שלך יאוחסנו בצורה מאובטחת בשרתים שלנו. הקלטות האודיו והתמלולים שלך מעובדים על ידי שירותי AI של צד שלישי (כולל Deepgram לתמלול ו-OpenAI לניתוח) כדי לספק לך תובנות מבוססות AI ולאפשר את כל תכונות האפליקציה.';

  @override
  String get tasksEmptyStateMessage => 'התחילו שיחה כדי ליצור משימה.';

  @override
  String get clearChatAction => 'נקה שיחה';

  @override
  String get enableApps => 'הפעל אפליקציות';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'הצג עוד ↓';

  @override
  String get showLess => 'הצג פחות ↑';

  @override
  String get loadingYourRecording => 'טוען את ההקלטה שלך…';

  @override
  String get photoDiscardedMessage => 'התמונה זו הושלכה מכיוון שלא הייתה משמעותית.';

  @override
  String get analyzing => 'בנתוח…';

  @override
  String get searchCountries => 'חפש מדינות';

  @override
  String get checkingAppleWatch => 'בדוק Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'התקן Omi ב-\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'כדי להשתמש ב-Apple Watch שלך עם Omi, תחילה עליך להתקין את אפליקציית Omi בשעון שלך.';

  @override
  String get openOmiOnAppleWatch => 'פתח Omi ב-\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'אפליקציית Omi מותקנת ב-Apple Watch שלך. פתח אותה והקש Start כדי להתחיל.';

  @override
  String get openWatchApp => 'פתח אפליקציית Watch';

  @override
  String get iveInstalledAndOpenedTheApp => 'התקנתי ופתחתי את האפליקציה';

  @override
  String get unableToOpenWatchApp =>
      'פתחו את אפליקציית Watch באייפון שלכם. מצאו את Omi תחת אפליקציות זמינות והקישו על התקנה.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch מחובר בהצלחה!';

  @override
  String get appleWatchNotReachable => 'לא הצלחנו להתחבר ל-Apple Watch שלכם. פתחו את Omi בשעון ונסו שוב.';

  @override
  String errorCheckingConnection(String error) {
    return 'שגיאה בבדיקת החיבור: $error';
  }

  @override
  String get muted => 'מושתק';

  @override
  String get processNow => 'עבד עכשיו';

  @override
  String get finishedConversation => 'סיימת שיחה?';

  @override
  String get stopRecordingConfirmation => 'לעצור את ההקלטה ולסכם את השיחה עכשיו?';

  @override
  String get conversationEndsManually => 'שיחה תסתיים רק ידנית.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'השיחה מסוכמת לאחר $minutes דקה$suffix ללא דיבור.';
  }

  @override
  String get dontAskAgain => 'אל תשאל אותי שוב';

  @override
  String get waitingForTranscriptOrPhotos => 'ממתין לתמלול או תמונות…';

  @override
  String get noSummaryYet => 'אין סיכום עדיין';

  @override
  String hints(String text) {
    return 'רמזים: $text';
  }

  @override
  String get testConversationPrompt => 'בדוק הנושא שיחה';

  @override
  String get prompt => 'הנושא';

  @override
  String get result => 'תוצאה:';

  @override
  String get compareTranscripts => 'השווה תמלולים';

  @override
  String get notHelpful => 'לא עוזר';

  @override
  String get exportTasksWithOneTap => 'ייצא משימות בלחיצה אחת!';

  @override
  String get inProgress => 'בתהליך';

  @override
  String get photos => 'תמונות';

  @override
  String get rawData => 'נתונים גולמיים';

  @override
  String get content => 'תוכן';

  @override
  String get noSummary => 'אין סיכום';

  @override
  String get updateOmiFirmware => 'עדכן firmware של Omi';

  @override
  String get anErrorOccurredTryAgain => 'ארעה שגיאה. אנא נסה שוב.';

  @override
  String get welcomeBackSimple => 'ברוך השוב';

  @override
  String get addVocabularyDescription => 'הוסף מילים שOmi צריך לזהות במהלך תמלול.';

  @override
  String get enterWordsCommaSeparated => 'הזן מילים (מופרדות בפסיקים)';

  @override
  String get whenToReceiveDailySummary => 'מתי לקבל את הסיכום היומי שלך';

  @override
  String get checkingNextSevenDays => 'בדוק את 7 הימים הבאים';

  @override
  String failedToDeleteError(String error) {
    return 'נכשל במחיקה: $error';
  }

  @override
  String get developerApiKeys => 'מפתחות API של מפתח';

  @override
  String get noApiKeysCreateOne => 'אין מפתחות API. צור אחד כדי להתחיל.';

  @override
  String get commandRequired => '⌘ נדרש';

  @override
  String get spaceKey => 'Space';

  @override
  String loadMoreRemaining(String count) {
    return 'טען עוד ($count נותרו)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'משתמש $percentile% עליון';
  }

  @override
  String get wrappedMinutes => 'דקות';

  @override
  String get wrappedConversations => 'שיחות';

  @override
  String get wrappedDaysActive => 'ימים פעילים';

  @override
  String get wrappedYouTalkedAbout => 'דברת על';

  @override
  String get wrappedActionItems => 'משימות';

  @override
  String get wrappedTasksCreated => 'משימות שנוצרו';

  @override
  String get wrappedCompleted => 'הושלם';

  @override
  String wrappedCompletionRate(String rate) {
    return 'שיעור השלמה $rate%';
  }

  @override
  String get wrappedYourTopDays => 'הימים המובילים שלך';

  @override
  String get wrappedBestMoments => 'הרגעים הטובים ביותר';

  @override
  String get wrappedMyBuddies => 'החברים שלי';

  @override
  String get wrappedCouldntStopTalkingAbout => 'לא יכולתי להפסיק לדבר על';

  @override
  String get wrappedShow => 'תוכנית';

  @override
  String get wrappedMovie => 'סרט';

  @override
  String get wrappedBook => 'ספר';

  @override
  String get wrappedCelebrity => 'סלבריטי';

  @override
  String get wrappedFood => 'אוכל';

  @override
  String get wrappedMovieRecs => 'המלצות סרטים לחברים';

  @override
  String get wrappedBiggest => 'הגדול ביותר';

  @override
  String get wrappedStruggle => 'מאבק';

  @override
  String get wrappedButYouPushedThrough => 'אבל דחפת דרך 💪';

  @override
  String get wrappedWin => 'ניצחון';

  @override
  String get wrappedYouDidIt => 'עשיתם זאת! 🎉';

  @override
  String get wrappedTopPhrases => '5 ביטויים עליונים';

  @override
  String get wrappedMins => 'דקות';

  @override
  String get wrappedConvos => 'שיחות';

  @override
  String get wrappedDays => 'ימים';

  @override
  String get wrappedMyBuddiesLabel => 'החברים שלי';

  @override
  String get wrappedObsessionsLabel => 'אובססיות';

  @override
  String get wrappedStruggleLabel => 'מאבק';

  @override
  String get wrappedWinLabel => 'ניצחון';

  @override
  String get wrappedTopPhrasesLabel => '5 ביטויים עליונים';

  @override
  String get wrappedLetsHitRewind => 'בואו נחזור אחורה ל-';

  @override
  String get wrappedGenerateMyWrapped => 'צור את ה-Wrapped שלי';

  @override
  String get wrappedProcessingDefault => 'בעיבוד…';

  @override
  String get wrappedCreatingYourStory => 'יצירת הסיפור שלך\n2025…';

  @override
  String get wrappedSomethingWentWrong => 'משהו\nהלך לא בסדר';

  @override
  String get wrappedAnErrorOccurred => 'ארעה שגיאה';

  @override
  String get wrappedTryAgain => 'נסה שוב';

  @override
  String get wrappedNoDataAvailable => 'אין נתונים זמינים';

  @override
  String get wrappedOmiLifeRecap => 'סיכום החיים של Omi';

  @override
  String get wrappedSwipeUpToBegin => 'החלק למעלה כדי להתחיל';

  @override
  String get wrappedShareText => 'ה-2025 שלי, זכור על ידי Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'נכשל בשיתוף. אנא נסה שוב.';

  @override
  String get wrappedFailedToStartGeneration => 'נכשל בהתחלת דור. אנא נסה שוב.';

  @override
  String get wrappedStarting => 'התחלה…';

  @override
  String get wrappedShare => 'שתף';

  @override
  String get wrappedShareYourWrapped => 'שתף את ה-Wrapped שלך';

  @override
  String get wrappedMy2025 => 'ה-2025 שלי';

  @override
  String get wrappedRememberedByOmi => 'זכור על ידי Omi';

  @override
  String get wrappedMostFunDay => 'הכי כיף';

  @override
  String get wrappedMostProductiveDay => 'הכי פרודוקטיבי';

  @override
  String get wrappedMostIntenseDay => 'הכי עוצמתי';

  @override
  String get wrappedFunniestMoment => 'הצחוק ביותר';

  @override
  String get wrappedMostCringeMoment => 'הכי מביך';

  @override
  String get wrappedMinutesLabel => 'דקות';

  @override
  String get wrappedConversationsLabel => 'שיחות';

  @override
  String get wrappedDaysActiveLabel => 'ימים פעילים';

  @override
  String get wrappedTasksGenerated => 'משימות שנוצרו';

  @override
  String get wrappedTasksCompleted => 'משימות שהשלמת';

  @override
  String get wrappedTopFivePhrases => '5 ביטויים עליונים';

  @override
  String get wrappedAGreatDay => 'יום מדהים';

  @override
  String get wrappedGettingItDone => 'סיום זה';

  @override
  String get wrappedAChallenge => 'אתגר';

  @override
  String get wrappedAHilariousMoment => 'רגע מצחיק';

  @override
  String get wrappedThatAwkwardMoment => 'הרגע המביך הזה';

  @override
  String get wrappedYouHadFunnyMoments => 'היו לך כמה רגעים צחוקים השנה!';

  @override
  String get wrappedWeveAllBeenThere => 'כולנו היינו שם!';

  @override
  String get wrappedFriend => 'חבר';

  @override
  String get wrappedYourBuddy => 'החבר שלך!';

  @override
  String get wrappedNotMentioned => 'לא הוזכר';

  @override
  String get wrappedTheHardPart => 'החלק הקשה';

  @override
  String get wrappedPersonalGrowth => 'גדילה אישית';

  @override
  String get wrappedFunDay => 'כיף';

  @override
  String get wrappedProductiveDay => 'פרודוקטיבי';

  @override
  String get wrappedIntenseDay => 'עוצמתי';

  @override
  String get wrappedFunnyMomentTitle => 'רגע מצחיק';

  @override
  String get wrappedCringeMomentTitle => 'רגע מביך';

  @override
  String get wrappedYouTalkedAboutBadge => 'דברת על';

  @override
  String get wrappedCompletedLabel => 'הושלם';

  @override
  String get wrappedMyBuddiesCard => 'החברים שלי';

  @override
  String get wrappedBuddiesLabel => 'חברים';

  @override
  String get wrappedObsessionsLabelUpper => 'אובססיות';

  @override
  String get wrappedStruggleLabelUpper => 'מאבק';

  @override
  String get wrappedWinLabelUpper => 'ניצחון';

  @override
  String get wrappedTopPhrasesLabelUpper => '5 ביטויים עליונים';

  @override
  String get wrappedYourHeader => 'שלך';

  @override
  String get wrappedTopDaysHeader => 'הימים המובילים';

  @override
  String get wrappedYourTopDaysBadge => 'הימים המובילים שלך';

  @override
  String get wrappedBestHeader => 'הטוב ביותר';

  @override
  String get wrappedMomentsHeader => 'רגעים';

  @override
  String get wrappedBestMomentsBadge => 'הרגעים הטובים ביותר';

  @override
  String get wrappedBiggestHeader => 'הגדול ביותר';

  @override
  String get wrappedStruggleHeader => 'מאבק';

  @override
  String get wrappedWinHeader => 'ניצחון';

  @override
  String get wrappedButYouPushedThroughEmoji => 'אבל דחפת דרך 💪';

  @override
  String get wrappedYouDidItEmoji => 'עשיתם זאת! 🎉';

  @override
  String get wrappedHours => 'שעות';

  @override
  String get wrappedActions => 'פעולות';

  @override
  String get multipleSpeakersDetected => 'זוהו דוברים מרובים';

  @override
  String get multipleSpeakersDescription => 'נראה שיש מדברים מרובים בהקלטה. אנא ודא שאתה במקום שקט ונסה שוב.';

  @override
  String get invalidRecordingDetected => 'זוהתה הקלטה לא חוקית';

  @override
  String get notEnoughSpeechDescription => 'אין מספיק דיבור שזוהה. אנא דבר יותר ונסה שוב.';

  @override
  String get speechDurationDescription => 'אנא וודא שאתה מדבר לפחות 5 שניות ולא יותר מ-90.';

  @override
  String get connectionLostDescription => 'החיבור הופרע. אנא בדוק את חיבור האינטרנט שלך ונסה שוב.';

  @override
  String get howToTakeGoodSample => 'איך לקחת דגימה טובה?';

  @override
  String get goodSampleInstructions =>
      '1. וודא שאתה במקום שקט.\n2. דבר בבירור ובטבעיות.\n3. וודא שהמכשיר שלך נמצא במצבו הטבעי, על הצוואר שלך.\n\nלאחר יצירתה, תוכל תמיד לשפר אותה או לעשות אותה שוב.';

  @override
  String get noDeviceConnectedUseMic => 'אין מכשיר מחובר. יהיה שימוש במיקרופון הטלפון.';

  @override
  String get doItAgain => 'בצע זאת שוב';

  @override
  String get listenToSpeechProfile => 'הקשב לפרופיל הדיבור שלי ➡️';

  @override
  String get recognizingOthers => 'זיהוי אחרים 👀';

  @override
  String get keepGoingGreat => 'המשך, אתה עושה מצוין';

  @override
  String get somethingWentWrongTryAgain => 'משהו השתבש! אנא נסה שוב מאוחר יותר.';

  @override
  String get uploadingVoiceProfile => 'העלאת פרופיל הקול שלך…';

  @override
  String get memorizingYourVoice => 'שינון הקול שלך…';

  @override
  String get personalizingExperience => 'התאמה אישית של החוויה שלך…';

  @override
  String get keepSpeakingUntil100 => 'המשך לדבור עד שתגיע ל-100%.';

  @override
  String get greatJobAlmostThere => 'עבודה נהדרת, כמעט שם';

  @override
  String get soCloseJustLittleMore => 'כל כך קרוב, רק קצת עוד';

  @override
  String get notificationFrequency => 'תדירות הודעות';

  @override
  String get controlNotificationFrequency => 'שלוט בתדירות של הודעות Omi פרואקטיביות שלך.';

  @override
  String get yourScore => 'הניקוד שלך';

  @override
  String get dailyScoreBreakdown => 'פירוט הניקוד היומי';

  @override
  String get todaysScore => 'הניקוד של היום';

  @override
  String get tasksCompleted => 'משימות שהושלמו';

  @override
  String get completionRate => 'שיעור השלמה';

  @override
  String get howItWorks => 'איך זה עובד';

  @override
  String get dailyScoreExplanation =>
      'הניקוד היומי שלך מבוסס על השלמת משימות. השלם את המשימות שלך כדי לשפר את הניקוד שלך!';

  @override
  String get notificationFrequencyDescription => 'שלוט בתדירות של הודעות ותזכורות פרואקטיביות של Omi.';

  @override
  String get sliderOff => 'כבוי';

  @override
  String get sliderMax => 'מקסימום';

  @override
  String summaryGeneratedFor(String date) {
    return 'סיכום שנוצר עבור $date';
  }

  @override
  String get failedToGenerateSummary => 'איתור ישן. ודא שיש לך שיחות לאותו יום.';

  @override
  String get recap => 'סיכום';

  @override
  String deleteQuoted(String name) {
    return 'מחק \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'העבר $count שיחות ל:';
  }

  @override
  String get noFolder => 'ללא תיקייה';

  @override
  String get removeFromAllFolders => 'הסר מכל התיקיות';

  @override
  String get searchAppsPlaceholder => 'חפש 1500+ אפליקציות';

  @override
  String get filters => 'סינונים';

  @override
  String get frequencyOff => 'כבוי';

  @override
  String get frequencyMinimal => 'מינימלי';

  @override
  String get frequencyLow => 'נמוך';

  @override
  String get frequencyBalanced => 'מאוזן';

  @override
  String get frequencyHigh => 'גבוה';

  @override
  String get frequencyMaximum => 'מקסימום';

  @override
  String get frequencyDescOff => 'אין הודעות פרואקטיביות';

  @override
  String get frequencyDescMinimal => 'רק דברים דחופים, בערך 1–3 ביום';

  @override
  String get frequencyDescLow => 'רק דברים חשובים, בערך 3–5 ביום';

  @override
  String get frequencyDescBalanced => 'הצעות מועילות, בערך 5–8 ביום';

  @override
  String get frequencyDescHigh => 'יותר הצעות, בערך 6–9 ביום';

  @override
  String get frequencyDescMaximum => 'כל קשר מועיל, עד 9 ביום';

  @override
  String get clearChatQuestion => 'נקה צ\'אט?';

  @override
  String get syncingMessages => 'סנכרון הודעות עם השרת…';

  @override
  String get chatAppsTitle => 'אפליקציות צ\'אט';

  @override
  String get selectApp => 'בחר אפליקציה';

  @override
  String get noChatAppsEnabled => 'אין אפליקציות צ\'אט מופעלות.\nהקש \"הפעל אפליקציות\" כדי להוסיף חלקן.';

  @override
  String get disable => 'בטל';

  @override
  String get photoLibrary => 'ספריית תמונות';

  @override
  String get chooseFile => 'בחר קובץ';

  @override
  String get connectAiAssistantsToYourData => 'חבר עוזרי AI לנתונים שלך';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'עקוב אחר היעדים האישיים שלך בעמוד הבית';

  @override
  String get deleteRecording => 'מחק הקלטה';

  @override
  String get thisCannotBeUndone => 'לא ניתן לבטל זאת.';

  @override
  String get sdCard => 'כרטיס SD';

  @override
  String get fromSd => 'מ-SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'סנכרון';

  @override
  String get failedStatus => 'נכשל';

  @override
  String etaLabel(String time) {
    return 'ETA: $time';
  }

  @override
  String get phone => 'טלפון';

  @override
  String get cancelSync => 'ביטול סנכרון';

  @override
  String get cancelSyncMessage => 'נתונים שהורדו כבר יישמרו. אתה יכול להמשיך מאוחר יותר.';

  @override
  String get syncCancelled => 'סנכרון בוטל';

  @override
  String get deleteProcessedFiles => 'מחק קבצים שעובדו';

  @override
  String get processedFilesDeleted => 'קבצים שעובדו נמחקו';

  @override
  String get deviceNotResponding => 'המכשיר לא הגיב. אנא נסה שוב.';

  @override
  String get sdCardProcessing => 'עיבוד כרטיס SD';

  @override
  String sdCardProcessingMessage(int count) {
    return 'עיבוד $count הקלטה(ות). קבצים יוסרו מכרטיס SD לאחר מכן.';
  }

  @override
  String get process => 'עיבוד';

  @override
  String get processingFailed => 'עיבוד נכשל';

  @override
  String get downloadingFromSdCard => 'הורדה מכרטיס SD';

  @override
  String conversationsCreated(int count) {
    return '$count שיחות שנוצרו';
  }

  @override
  String get internetRequired => 'נדרש אינטרנט';

  @override
  String get processAudio => 'עיבוד אודיו';

  @override
  String get start => 'התחל';

  @override
  String get noRecordings => 'אין הקלטות';

  @override
  String get audioFromOmiWillAppearHere => 'אודיו מהמכשיר Omi שלך יופיע כאן';

  @override
  String get deleteProcessed => 'מחק שעובד';

  @override
  String get tryDifferentFilter => 'נסה סינון אחר';

  @override
  String get recordings => 'הקלטות';

  @override
  String get enableRemindersAccess => 'אנא הפעל גישה לתזכורות בהגדרות כדי להשתמש בתזכורות Apple';

  @override
  String todayAtTime(String time) {
    return 'היום ב-$time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'אתמול ב-$time';
  }

  @override
  String get lessThanAMinute => 'פחות מדקה';

  @override
  String estimatedMinutes(int count) {
    return '~$count דקה(ות)';
  }

  @override
  String estimatedHours(int count) {
    return '~$count שעה(ות)';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'משוער: $time נותר';
  }

  @override
  String get summarizingConversation => 'סיכום השיחה…\nזה אולי יקח כמה שניות';

  @override
  String get resummarizingConversation => 'סיכום מחדש של השיחה…\nזה אולי יקח כמה שניות';

  @override
  String get nothingInterestingRetry => 'לא נמצא כלום מעניין,\nרוצה לנסות שוב?';

  @override
  String get noSummaryForConversation => 'אין סיכום זמין\nעבור שיחה זו.';

  @override
  String get unknownLocation => 'מיקום לא ידוע';

  @override
  String get couldNotLoadMap => 'לא הצליח לטעון מפה';

  @override
  String get triggerConversationIntegration => 'הפעל שיחה שנוצרה אינטגרציה';

  @override
  String get webhookUrlNotSet => 'כתובת URL של Webhook לא הוגדרה';

  @override
  String get setWebhookUrlInSettings => 'אנא הגדר את כתובת ה-Webhook בהגדרות המפתח כדי להשתמש בתכונה זו.';

  @override
  String get sendWebUrl => 'שלח כתובת אינטרנט';

  @override
  String get sendTranscript => 'שלח תמלול';

  @override
  String get sendSummary => 'שלח סיכום';

  @override
  String get debugModeDetected => 'זוהה מצב ניפוי בעיות';

  @override
  String get performanceReduced => 'ביצועים מופחתים פי 5-10. השתמש במצב Release.';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'סגירה אוטומטית ב-${seconds}s';
  }

  @override
  String get modelRequired => 'דגם נדרש';

  @override
  String get downloadWhisperModel => 'אנא הורד דגם Whisper לפני שמירה.';

  @override
  String get deviceNotCompatible => 'המכשיר לא תואם';

  @override
  String get deviceRequirements => 'המכשיר שלך אינו עומד בדרישות עבור תמלול On-Device.';

  @override
  String get willLikelyCrash => 'הפעלת זה כנראה תגרום לאפליקציה להתרסק או להקפיא.';

  @override
  String get transcriptionSlowerLessAccurate => 'התמלול יהיה הרבה יותר איטי ופחות מדויק.';

  @override
  String get proceedAnyway => 'המשך בכל זאת';

  @override
  String get olderDeviceDetected => 'זוהה מכשיר ישן';

  @override
  String get onDeviceSlower => 'תמלול On-device אולי יהיה איטי יותר במכשיר זה.';

  @override
  String get batteryUsageHigher => 'צריכת הסוללה תהיה גבוהה יותר מתמלול ענן.';

  @override
  String get considerOmiCloud => 'שקול להשתמש ב-Omi Cloud לביצועים טובים יותר.';

  @override
  String get highResourceUsage => 'שימוש משאבים גבוה';

  @override
  String get onDeviceIntensive => 'תמלול On-Device הוא עתיר חישובים.';

  @override
  String get batteryDrainIncrease => 'זליגת הסוללה תגדל משמעותית.';

  @override
  String get deviceMayWarmUp => 'המכשיר אולי יתחמם בשימוש מורחב.';

  @override
  String get speedAccuracyLower => 'המהירות והדיוק אולי יהיו נמוכים יותר מדגמים Cloud.';

  @override
  String get cloudProvider => 'ספק ענן';

  @override
  String get viewUsage => 'הצג שימוש';

  @override
  String get localProcessingInfo => 'אודיו מעובד מקומית. עובד במצב לא מקוון, פרטי יותר, אך משתמש בסוללה יותר.';

  @override
  String get model => 'דגם';

  @override
  String get performanceWarning => 'אזהרת ביצועים';

  @override
  String get largeModelWarning =>
      'דגם זה גדול ועלול להתרסק או לרוץ לאט מאוד במכשירים ניידים.\n\n\"small\" או \"base\" מומלץ.';

  @override
  String get usingNativeIosSpeech => 'שימוש בזיהוי דיבור iOS מקומי';

  @override
  String get noModelDownloadRequired => 'מנוע הדיבור המקומי של המכשיר שלך יהיה בשימוש. הורדת דגם אינה נדרשת.';

  @override
  String get modelReady => 'דגם מוכן';

  @override
  String get redownload => 'הורד מחדש';

  @override
  String get doNotCloseApp => 'אנא אל תסגור את האפליקציה.';

  @override
  String get downloading => 'הורדה…';

  @override
  String get downloadModel => 'הורד דגם';

  @override
  String estimatedSize(String size) {
    return 'גודל משוער: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'מקום זמין: $space';
  }

  @override
  String get notEnoughSpace => 'אזהרה: אין מקום מספיק!';

  @override
  String get download => 'הורד';

  @override
  String downloadError(String error) {
    return 'שגיאת הורדה: $error';
  }

  @override
  String get cancelled => 'בוטל';

  @override
  String get deviceNotCompatibleTitle => 'המכשיר לא תואם';

  @override
  String get deviceNotMeetRequirements => 'המכשיר שלך אינו עומד בדרישות עבור תמלול On-Device.';

  @override
  String get transcriptionSlowerOnDevice => 'תמלול On-device אולי יהיה איטי יותר במכשיר זה.';

  @override
  String get computationallyIntensive => 'תמלול On-Device הוא עתיר חישובים.';

  @override
  String get batteryDrainSignificantly => 'זליגת הסוללה תגדל משמעותית.';

  @override
  String get audioProcessedLocally => 'אודיו מעובד מקומית. עובד במצב לא מקוון, פרטי יותר, אך משתמש בסוללה יותר.';

  @override
  String get languageLabel => 'שפה';

  @override
  String get modelLabel => 'דגם';

  @override
  String get modelTooLargeWarning =>
      'דגם זה גדול ועלול להתרסק או לרוץ לאט מאוד במכשירים ניידים.\n\n\"small\" או \"base\" מומלץ.';

  @override
  String get nativeEngineNoDownload => 'מנוע הדיבור המקומי של המכשיר שלך יהיה בשימוש. הורדת דגם אינה נדרשת.';

  @override
  String modelReadyWithName(String model) {
    return 'דגם מוכן ($model)';
  }

  @override
  String get reDownload => 'הורד מחדש';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'הורדה של $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'הכנת $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'שגיאת הורדה: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'גודל משוער: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'מקום זמין: $space';
  }

  @override
  String get omiTranscriptionOptimized => 'התמלול החי של Omi בנוי לשיחות בזמן אמת ומציין מי אמר מה.';

  @override
  String get reset => 'איפוס';

  @override
  String get useTemplateFrom => 'השתמש בתבנית מ';

  @override
  String get selectProviderTemplate => 'בחר תבנית ספק…';

  @override
  String get quicklyPopulateResponse => 'מלא במהירות בפורמט תגובה של ספק ידוע';

  @override
  String get quicklyPopulateRequest => 'מלא במהירות בפורמט בקשה של ספק ידוע';

  @override
  String get invalidJsonError => 'JSON לא תקף';

  @override
  String downloadModelWithName(String model) {
    return 'הורד דגם ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'דגם: $model';
  }

  @override
  String get device => 'מכשיר';

  @override
  String get chatAssistantsTitle => 'עוזרי צ\'אט';

  @override
  String get permissionReadConversations => 'קרא שיחות';

  @override
  String get permissionReadMemories => 'קרא זיכרונות';

  @override
  String get permissionReadTasks => 'קרא משימות';

  @override
  String get permissionCreateConversations => 'צור שיחות';

  @override
  String get permissionCreateMemories => 'צור זיכרונות';

  @override
  String get permissionTypeAccess => 'גישה';

  @override
  String get permissionTypeCreate => 'צור';

  @override
  String get permissionTypeTrigger => 'הפעל';

  @override
  String get permissionDescReadConversations => 'אפליקציה זו יכולה לגשת לשיחות שלך.';

  @override
  String get permissionDescReadMemories => 'אפליקציה זו יכולה לגשת לזיכרונות שלך.';

  @override
  String get permissionDescReadTasks => 'אפליקציה זו יכולה לגשת למשימות שלך.';

  @override
  String get permissionDescCreateConversations => 'אפליקציה זו יכולה ליצור שיחות חדשות.';

  @override
  String get permissionDescCreateMemories => 'אפליקציה זו יכולה ליצור זיכרונות חדשים.';

  @override
  String get realtimeListening => 'האזנה בזמן אמת';

  @override
  String get setupCompleted => 'הושלם';

  @override
  String get pleaseSelectRating => 'אנא בחר דירוג';

  @override
  String get writeReviewOptional => 'כתוב ביקורת (אופציונלי)';

  @override
  String get setupQuestionsIntro => 'עזור לנו לשפר את Omi על ידי מענה לכמה שאלות. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. מה אתה עושה?';

  @override
  String get setupQuestionUsage => '2. איפה אתה מתכנן להשתמש ב-Omi שלך?';

  @override
  String get setupQuestionAge => '3. מה טווח הגיל שלך?';

  @override
  String get setupAnswerAllQuestions => 'עדיין לא ענית לכל השאלות! 🥺';

  @override
  String get setupSkipHelp => 'דלג, אני לא רוצה לעזור :C';

  @override
  String get professionEntrepreneur => 'יזם';

  @override
  String get professionSoftwareEngineer => 'מהנדס תוכנה';

  @override
  String get professionProductManager => 'מנהל מוצר';

  @override
  String get professionExecutive => 'מנהל';

  @override
  String get professionSales => 'מכירות';

  @override
  String get professionStudent => 'סטודנט';

  @override
  String get usageAtWork => 'בעבודה';

  @override
  String get usageIrlEvents => 'אירועים בחיים האמיתיים';

  @override
  String get usageOnline => 'מקוון';

  @override
  String get usageSocialSettings => 'בהגדרות חברתיות';

  @override
  String get usageEverywhere => 'בכל מקום';

  @override
  String get customBackendUrlTitle => 'כתובת URL של Backend מותאמת אישית';

  @override
  String get backendUrlLabel => 'כתובת URL של Backend';

  @override
  String get saveUrlButton => 'שמור כתובת URL';

  @override
  String get enterBackendUrlError => 'אנא הזן את כתובת ה-Backend';

  @override
  String get urlMustEndWithSlashError => 'כתובת URL חייבת להסתיים ב-\"/\"';

  @override
  String get invalidUrlError => 'אנא הזן כתובת URL חוקית';

  @override
  String get backendUrlSavedSuccess => 'כתובת ה-Backend נשמרה בהצלחה!';

  @override
  String get signInTitle => 'התחברות';

  @override
  String get signInButton => 'התחברות';

  @override
  String get enterEmailError => 'אנא הזן את הדוא\"ל שלך';

  @override
  String get invalidEmailError => 'אנא הזן דוא\"ל חוקי';

  @override
  String get enterPasswordError => 'אנא הזן את הסיסמה שלך';

  @override
  String get passwordMinLengthError => 'הסיסמה חייבת להיות בעלת אורך של לפחות 8 תווים';

  @override
  String get signInSuccess => 'התחברות בהצלחה!';

  @override
  String get alreadyHaveAccountLogin => 'יש לך כבר חשבון? כנס';

  @override
  String get emailLabel => 'דוא\"ל';

  @override
  String get passwordLabel => 'סיסמה';

  @override
  String get createAccountTitle => 'צור חשבון';

  @override
  String get nameLabel => 'שם';

  @override
  String get repeatPasswordLabel => 'חזור על סיסמה';

  @override
  String get signUpButton => 'הירשם';

  @override
  String get enterNameError => 'אנא הזן את שמך';

  @override
  String get passwordsDoNotMatch => 'הסיסמאות אינן תואמות';

  @override
  String get signUpSuccess => 'הרשמה בהצלחה!';

  @override
  String get loadingKnowledgeGraph => 'טעינת גרף ידע…';

  @override
  String get noKnowledgeGraphYet => 'אין גרף ידע עדיין';

  @override
  String get buildingKnowledgeGraphFromMemories => 'בנייה של גרף הידע שלך מזיכרונות…';

  @override
  String get knowledgeGraphWillBuildAutomatically => 'גרף הידע שלך יבנה באופן אוטומטי כשאתה יוצר זיכרונות חדשים.';

  @override
  String get buildGraphButton => 'בנה גרף';

  @override
  String get checkOutMyMemoryGraph => 'בדוק את גרף הזיכרון שלי!';

  @override
  String get getButton => 'קבל';

  @override
  String openingApp(String appName) {
    return 'פתיחה של $appName…';
  }

  @override
  String get writeSomething => 'כתוב משהו';

  @override
  String get submitReply => 'שלח תשובה';

  @override
  String get editYourReply => 'ערוך את התשובה שלך';

  @override
  String get replyToReview => 'השב לביקורת';

  @override
  String get rateAndReviewThisApp => 'דרג וכתוב ביקורת על אפליקציה זו';

  @override
  String get noChangesInReview => 'אין שינויים בביקורת כדי לעדכן.';

  @override
  String get cantRateWithoutInternet => 'לא ניתן לדרג אפליקציה ללא חיבור אינטרנט.';

  @override
  String get appAnalytics => 'ניתוח אפליקציות';

  @override
  String get learnMoreLink => 'למד עוד';

  @override
  String get moneyEarned => 'כסף שהרווחת';

  @override
  String get writeYourReply => 'כתוב את התשובה שלך…';

  @override
  String get replySentSuccessfully => 'התשובה נשלחה בהצלחה';

  @override
  String failedToSendReply(String error) {
    return 'איתור בשליחת התשובה: $error';
  }

  @override
  String get send => 'שלח';

  @override
  String starFilter(int count) {
    return '$count כוכב';
  }

  @override
  String get noReviewsFound => 'לא נמצאו ביקורות';

  @override
  String get editReply => 'ערוך תשובה';

  @override
  String get reply => 'השב';

  @override
  String starFilterLabel(int count) {
    return '$count כוכב';
  }

  @override
  String get sharePublicLink => 'שתף קישור ציבורי';

  @override
  String get connectedKnowledgeData => 'נתוני ידע מחוברים';

  @override
  String get enterName => 'הזן שם';

  @override
  String get goal => 'יעד';

  @override
  String get tapToTrackThisGoal => 'הקש כדי לעקוב אחר יעד זה';

  @override
  String get tapToSetAGoal => 'הקש כדי להגדיר יעד';

  @override
  String get processedConversations => 'שיחות שעובדו';

  @override
  String get updatedConversations => 'שיחות מעודכנות';

  @override
  String get newConversations => 'שיחות חדשות';

  @override
  String get summaryTemplate => 'תבנית סיכום';

  @override
  String get suggestedTemplates => 'תבניות מוצעות';

  @override
  String get otherTemplates => 'תבניות אחרות';

  @override
  String get availableTemplates => 'תבניות זמינות';

  @override
  String get getCreative => 'הפוך ליצירתי';

  @override
  String get defaultLabel => 'ברירת מחדל';

  @override
  String get lastUsedLabel => 'בשימוש לאחרונה';

  @override
  String get setDefaultApp => 'הגדר אפליקציה ברירת מחדל';

  @override
  String setDefaultAppContent(String appName) {
    return 'הגדר את $appName כאפליקציית הסיכום ברירת המחדל שלך?\n\nאפליקציה זו תשמש באופן אוטומטי לכל סיכומי השיחות בעתיד.';
  }

  @override
  String get setDefaultButton => 'הגדר ברירת מחדל';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName הוגדרה כאפליקציית הסיכום ברירת המחדל';
  }

  @override
  String get createCustomTemplate => 'צור תבנית מותאמת אישית';

  @override
  String get allTemplates => 'כל התבניות';

  @override
  String failedToInstallApp(String appName) {
    return 'איתור בהתקנת $appName. אנא נסה שוב.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'שגיאה בהתקנת $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'תגיד דובר $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'קיים כבר אדם בשם זה.';

  @override
  String get selectYouFromList => 'כדי לתג את עצמך, בחר \"אתה\" מהרשימה.';

  @override
  String get enterPersonsName => 'הזן שם של אדם';

  @override
  String get addPerson => 'הוסף אדם';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'תגיד קטעים אחרים מדובר זה ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'תגיד קטעים אחרים';

  @override
  String get managePeople => 'נהל אנשים';

  @override
  String get shareViaSms => 'שתף דרך SMS';

  @override
  String get selectContactsToShareSummary => 'בחר אנשי קשר כדי לשתף את סיכום השיחה שלך';

  @override
  String get searchContactsHint => 'חפש אנשי קשר';

  @override
  String contactsSelectedCount(int count) {
    return '$count נבחרו';
  }

  @override
  String get clearAllSelection => 'נקה הכל';

  @override
  String get selectContactsToShare => 'בחר אנשי קשר לשיתוף';

  @override
  String shareWithContactCount(int count) {
    return 'שתף עם $count איש קשר';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'שתף עם $count אנשי קשר';
  }

  @override
  String get contactsPermissionRequired => 'נדרשת הרשאת אנשי קשר';

  @override
  String get contactsPermissionRequiredForSms => 'הרשאת אנשי קשר נדרשת לשיתוף דרך SMS';

  @override
  String get grantContactsPermissionForSms => 'אנא תן הרשאת אנשי קשר כדי לשתף דרך SMS';

  @override
  String get noContactsWithPhoneNumbers => 'לא נמצאו אנשי קשר עם מספרי טלפון';

  @override
  String get noContactsMatchSearch => 'אין אנשי קשר התואמים לחיפוש שלך';

  @override
  String get failedToLoadContacts => 'איתור בטעינת אנשי קשר';

  @override
  String get failedToPrepareConversationForSharing => 'איתור בהכנת השיחה לשיתוף. אנא נסה שוב.';

  @override
  String get couldNotOpenSmsApp => 'לא הצליח לפתוח את אפליקציית SMS. אנא נסה שוב.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'הנה מה שדיברנו עליו בדיוק: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item הועתק ללוח הגזירה';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'התחברות ל-$deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'התחברות ל-$deviceName';
  }

  @override
  String get recordingDetails => 'פרטי הקלטה';

  @override
  String get storageLocationSdCard => 'כרטיס SD';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'טלפון';

  @override
  String get storageLocationPhoneMemory => 'טלפון (זיכרון)';

  @override
  String storedOnDevice(String deviceName) {
    return 'מאוחסן ב-$deviceName';
  }

  @override
  String get transferring => 'העברה…';

  @override
  String get transferRequired => 'העברה נדרשת';

  @override
  String get downloadingAudioFromSdCard => 'הורדה של אודיו מכרטיס ה-SD של המכשיר שלך';

  @override
  String get transferRequiredDescription =>
      'הקלטה זו מאוחסנת בכרטיס ה-SD של המכשיר שלך. העבר אותה לטלפון כדי להשמיע או לשתף.';

  @override
  String get cancelTransfer => 'ביטול העברה';

  @override
  String get transferToPhone => 'העבר לטלפון';

  @override
  String get privateAndSecureOnDevice => 'נשמר בטלפון הזה';

  @override
  String get recordingInfo => 'מידע הקלטה';

  @override
  String get transferInProgress => 'העברה בעיצומה…';

  @override
  String get shareRecording => 'שתף הקלטה';

  @override
  String get deleteRecordingConfirmation => 'לא ניתן לבטל זאת.';

  @override
  String get recordingIdLabel => 'מזהה הקלטה';

  @override
  String get dateTimeLabel => 'תאריך וזמן';

  @override
  String get durationLabel => 'משך הזמן';

  @override
  String get audioFormatLabel => 'פורמט אודיו';

  @override
  String get storageLocationLabel => 'מיקום אחסון';

  @override
  String get estimatedSizeLabel => 'גודל משוער';

  @override
  String get deviceModelLabel => 'דגם ההתקן';

  @override
  String get deviceIdLabel => 'מזהה התקן';

  @override
  String get statusLabel => 'סטטוס';

  @override
  String get statusProcessed => 'מעובד';

  @override
  String get statusUnprocessed => 'לא מעובד';

  @override
  String get transferCompleteMessage => 'ההעברה הושלמה! אתה יכול כעת להשמיע הקלטה זו.';

  @override
  String transferFailedMessage(String error) {
    return 'העברה נכשלה: $error';
  }

  @override
  String get transferCancelled => 'ביטול העברה';

  @override
  String get bluetoothSyncEnabled => 'סנכרון Bluetooth מופעל';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s דרך BLE';

  @override
  String get bluetoothMethodDescription =>
      'משתמש בחיבור Bluetooth Low Energy סטנדרטי. איטי יותר אך לא משפיע על חיבור ה-WiFi שלך.';

  @override
  String get selected => 'נבחר';

  @override
  String get selectOption => 'בחר';

  @override
  String get lowBatteryAlertTitle => 'התראת סוללה נמוכה';

  @override
  String lowBatteryAlertBody(int level) {
    return 'הסוללה שלך ב-$level%. הגיע הזמן לטעון! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi טעון לגמרי';

  @override
  String get batteryFullyChargedBody => 'מכשיר Omi שלך טעון לגמרי. אפשר לנתק אותו!';

  @override
  String get deviceDisconnectedNotificationTitle => 'התקן Omi שלך התנתק';

  @override
  String get deviceDisconnectedNotificationBody => 'אנא התחבר מחדש כדי להמשיך להשתמש ב-Omi שלך.';

  @override
  String get firmwareUpdateAvailable => 'עדכון קושחה זמין';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'עדכון קושחה חדש ($version) זמין להתקן Omi שלך. האם תרצה לעדכן כעת?';
  }

  @override
  String get later => 'מאוחר יותר';

  @override
  String get appDeletedSuccessfully => 'האפליקציה נמחקה בהצלחה';

  @override
  String get appDeleteFailed => 'כישלון במחיקת האפליקציה. אנא נסה שוב מאוחר יותר.';

  @override
  String get appVisibilityChangedSuccessfully => 'שינוי הנראות של האפליקציה בוצע בהצלחה. זה עלול להימשך כמה דקות.';

  @override
  String get errorActivatingAppIntegration => 'שגיאה בהפעלת האפליקציה. אם זו אפליקציית אינטגרציה, וודא שההגדרה הושלמה.';

  @override
  String get errorUpdatingAppStatus => 'אירעה שגיאה בעדכון סטטוס האפליקציה.';

  @override
  String get calculatingETA => 'חישוב…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'בערך $minutes דקות נותרו';
  }

  @override
  String get aboutAMinuteRemaining => 'בערך דקה אחת נותרה';

  @override
  String get almostDone => 'כמעט סיימנו…';

  @override
  String get omiSays => 'Omi אומר';

  @override
  String get analyzingYourData => 'ניתוח הנתונים שלך…';

  @override
  String migratingToProtection(String level) {
    return 'הגירה להגנת $level…';
  }

  @override
  String get noDataToMigrateFinalizing => 'אין נתונים להגרה. סיום…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'הגרת $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'כל החפצים הוגרו. סיום…';

  @override
  String get migrationErrorOccurred => 'אירעה שגיאה במהלך ההגרה. אנא נסה שוב.';

  @override
  String get migrationComplete => 'ההגרה הושלמה!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'הנתונים שלך מוגנים כעת עם הגדרות $level החדשות.';
  }

  @override
  String get chatsLowercase => 'צ\'אטים';

  @override
  String get dataLowercase => 'נתונים';

  @override
  String get fallNotificationTitle => 'אויך';

  @override
  String get fallNotificationBody => 'האם נפלת?';

  @override
  String get importantConversationTitle => 'שיחה חשובה';

  @override
  String get importantConversationBody => 'זה עתה הייתה לך שיחה חשובה. הקש כדי לשתף את הסיכום עם אחרים.';

  @override
  String get templateName => 'שם תבנית';

  @override
  String get templateNameHint => 'למשל, מחלץ משימות מפגישות';

  @override
  String get nameMustBeAtLeast3Characters => 'השם חייב להיות לפחות 3 תווים';

  @override
  String get conversationPromptHint => 'למשל, חלץ משימות, החלטות שהתקבלו ותובנות עיקריות מהשיחה שסופקה.';

  @override
  String get pleaseEnterAppPrompt => 'אנא הזן הנחיה עבור האפליקציה שלך';

  @override
  String get promptMustBeAtLeast10Characters => 'ההנחיה חייבת להיות לפחות 10 תווים';

  @override
  String get anyoneCanDiscoverTemplate => 'כל אחד יכול לגלות את התבנית שלך';

  @override
  String get onlyYouCanUseTemplate => 'רק אתה יכול להשתמש בתבנית זו';

  @override
  String get generatingDescription => 'ייצור תיאור…';

  @override
  String get creatingAppIcon => 'יצירת סמל אפליקציה…';

  @override
  String get installingApp => 'התקנת אפליקציה…';

  @override
  String get appCreatedAndInstalled => 'אפליקציה נוצרה והותקנה!';

  @override
  String get appCreatedSuccessfully => 'אפליקציה נוצרה בהצלחה!';

  @override
  String get failedToCreateApp => 'כישלון ביצירת אפליקציה. אנא נסה שוב.';

  @override
  String get addAppSelectCoreCapability => 'אנא בחר עוד יכולת ליבה אחת עבור האפליקציה שלך כדי להמשיך';

  @override
  String get addAppSelectPaymentPlan => 'אנא בחר תוכנית תשלום והזן מחיר עבור האפליקציה שלך';

  @override
  String get addAppSelectCapability => 'אנא בחר לפחות יכולת אחת עבור האפליקציה שלך';

  @override
  String get addAppSelectLogo => 'אנא בחר לוגו עבור האפליקציה שלך';

  @override
  String get addAppEnterChatPrompt => 'אנא הזן הנחיית צ\'אט עבור האפליקציה שלך';

  @override
  String get addAppEnterConversationPrompt => 'אנא הזן הנחיית שיחה עבור האפליקציה שלך';

  @override
  String get addAppSelectTriggerEvent => 'אנא בחר אירוע טריגר עבור האפליקציה שלך';

  @override
  String get addAppEnterWebhookUrl => 'אנא הזן כתובת webhook עבור האפליקציה שלך';

  @override
  String get addAppSelectCategory => 'אנא בחר קטגוריה עבור האפליקציה שלך';

  @override
  String get addAppFillRequiredFields => 'אנא מלא את כל השדות הנדרשים כראוי';

  @override
  String get addAppUpdatedSuccess => 'אפליקציה עודכנה בהצלחה 🚀';

  @override
  String get addAppUpdateFailed => 'כישלון בעדכון אפליקציה. אנא נסה שוב מאוחר יותר';

  @override
  String get addAppSubmittedSuccess => 'אפליקציה הוגשה בהצלחה 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'שגיאה בפתיחת בורר קבצים: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'שגיאה בבחירת תמונה: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'הרשאת תמונות נדחתה. אנא אפשר גישה לתמונות כדי לבחור תמונה';

  @override
  String get addAppErrorSelectingImageRetry => 'שגיאה בבחירת תמונה. אנא נסה שוב.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'שגיאה בבחירת תמונה ממוזערת: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'שגיאה בבחירת תמונה ממוזערת. אנא נסה שוב.';

  @override
  String get addAppCapabilityConflictWithPersona => 'לא ניתן לבחור יכולות אחרות עם Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'לא ניתן לבחור Persona עם יכולות אחרות';

  @override
  String get paymentFailedToFetchCountries => 'כישלון בטעינת מדינות נתמכות. אנא נסה שוב מאוחר יותר.';

  @override
  String get paymentFailedToSetDefault => 'כישלון בהגדרת שיטת תשלום ברירת מחדל. אנא נסה שוב מאוחר יותר.';

  @override
  String get paymentFailedToSavePaypal => 'כישלון בשמירת פרטי PayPal. אנא נסה שוב מאוחר יותר.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'פעיל';

  @override
  String get paymentStatusConnected => 'מחובר';

  @override
  String get paymentStatusNotConnected => 'לא מחובר';

  @override
  String get paymentAppCost => 'עלות אפליקציה';

  @override
  String get paymentEnterValidAmount => 'אנא הזן סכום תקף';

  @override
  String get paymentEnterAmountGreaterThanZero => 'אנא הזן סכום גדול מ-0';

  @override
  String get paymentPlan => 'תוכנית תשלום';

  @override
  String get paymentNoneSelected => 'לא נבחרה';

  @override
  String get aiGenPleaseEnterDescription => 'אנא הזן תיאור עבור האפליקציה שלך';

  @override
  String get aiGenCreatingAppIcon => 'יצירת סמל אפליקציה…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'אירעה שגיאה: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'אפליקציה נוצרה בהצלחה!';

  @override
  String get aiGenFailedToCreateApp => 'כישלון בייצירת אפליקציה';

  @override
  String get aiGenErrorWhileCreatingApp => 'אירעה שגיאה בעת יצירת האפליקציה';

  @override
  String get aiGenFailedToGenerateApp => 'כישלון בייצור אפליקציה. אנא נסה שוב.';

  @override
  String get aiGenFailedToRegenerateIcon => 'כישלון בייצור מחדש של סמל';

  @override
  String get aiGenPleaseGenerateAppFirst => 'אנא צור אפליקציה תחילה';

  @override
  String get nextButton => 'הבא';

  @override
  String get connectOmiDevice => 'חבר התקן Omi';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'אתה עובר מתוכנית Unlimited ל-$title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'שדרוג זמין! תוכנית החודשית שלך נמשכת עד סוף תקופת החיוב שלך, ואז עוברת אוטומטית לתשנתי.';

  @override
  String get couldNotSchedulePlanChange => 'לא היתה אפשרות לתזמן שינוי תוכנית. אנא נסה שוב.';

  @override
  String get subscriptionReactivatedDefault => 'המנוי שלך הופעל מחדש! לא חיוב כעת - תחויב בסוף התקופה הנוכחית שלך.';

  @override
  String get subscriptionSuccessfulCharged => 'המנוי הצליח! חויבת עבור תקופת החיוב החדשה.';

  @override
  String get couldNotProcessSubscription => 'לא היתה אפשרות לעבד את המנוי. אנא נסה שוב.';

  @override
  String get couldNotLaunchUpgradePage => 'לא היתה אפשרות להשיק דף שדרוג. אנא נסה שוב.';

  @override
  String get transcriptionJsonPlaceholder => 'הדבק את תצורת ה-JSON שלך כאן…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'שגיאה בפתיחת בורר קבצים: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'שגיאה: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'שיחות מוזגו בהצלחה';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count שיחות מוזגו בהצלחה';
  }

  @override
  String get actionItemReminderTitle => 'תזכורת Omi';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName התנתק';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'אנא התחבר מחדש כדי להמשיך להשתמש ב-$deviceName שלך.';
  }

  @override
  String get onboardingSignIn => 'כניסה';

  @override
  String get onboardingYourName => 'השם שלך';

  @override
  String get onboardingLanguage => 'שפה';

  @override
  String get onboardingPermissions => 'הרשאות';

  @override
  String get onboardingComplete => 'השלם';

  @override
  String get onboardingWelcomeToOmi => 'ברוכים הבאים ל-Omi';

  @override
  String get onboardingTellUsAboutYourself => 'ספר לנו על עצמך';

  @override
  String get onboardingYoureAllSet => 'הכל מוכן';

  @override
  String get searchTranscriptOrSummary => 'חפש תמלול או סיכום';

  @override
  String get appNotAvailable => 'אוops! נראה שהאפליקציה שאתה מחפש אינה זמינה.';

  @override
  String get failedToConnectTodoist => 'כישלון בחיבור לـ Todoist';

  @override
  String get failedToConnectAsana => 'כישלון בחיבור לـ Asana';

  @override
  String get failedToConnectGoogleTasks => 'כישלון בחיבור לـ Google Tasks';

  @override
  String get failedToConnectClickUp => 'כישלון בחיבור לـ ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'כישלון בחיבור לـ $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'התחבר בהצלחה לـ Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'כישלון בחיבור לـ Todoist. אנא נסה שוב.';

  @override
  String get successfullyConnectedAsana => 'התחבר בהצלחה לـ Asana!';

  @override
  String get failedToConnectAsanaRetry => 'כישלון בחיבור לـ Asana. אנא נסה שוב.';

  @override
  String get successfullyConnectedGoogleTasks => 'התחבר בהצלחה לـ Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'כישלון בחיבור לـ Google Tasks. אנא נסה שוב.';

  @override
  String get successfullyConnectedClickUp => 'התחבר בהצלחה לـ ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'כישלון בחיבור לـ ClickUp. אנא נסה שוב.';

  @override
  String get successfullyConnectedNotion => 'התחבר בהצלחה לـ Notion!';

  @override
  String get failedToRefreshNotionStatus => 'כישלון בחידוש סטטוס חיבור Notion.';

  @override
  String get successfullyConnectedGoogle => 'התחבר בהצלחה ל-Google!';

  @override
  String get failedToRefreshGoogleStatus => 'כישלון בחידוש סטטוס חיבור Google.';

  @override
  String get successfullyConnectedWhoop => 'התחבר בהצלחה ל-Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'כישלון בחידוש סטטוס חיבור Whoop.';

  @override
  String get successfullyConnectedGitHub => 'התחבר בהצלחה לـ GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'כישלון בחידוש סטטוס חיבור GitHub.';

  @override
  String get authFailedToSignInWithGoogle => 'כישלון בכניסה עם Google, אנא נסה שוב.';

  @override
  String get authenticationFailed => 'האימות נכשל. אנא נסה שוב.';

  @override
  String get authFailedToSignInWithApple => 'כישלון בכניסה עם Apple, אנא נסה שוב.';

  @override
  String get authAppleSignInFailedUseGoogle => 'ההתחברות עם Apple לא הצליחה. נסו שוב או המשיכו עם Google.';

  @override
  String get authFailedToRetrieveToken => 'כישלון בשליפת אסימון firebase, אנא נסה שוב.';

  @override
  String get authUnexpectedErrorFirebase => 'שגיאה בלתי צפויה בעת הכניסה, שגיאת Firebase, אנא נסה שוב.';

  @override
  String get authUnexpectedError => 'שגיאה בלתי צפויה בעת הכניסה, אנא נסה שוב';

  @override
  String get accountSignInMethods => 'דרכי כניסה';

  @override
  String get accountAddSignInMethod => 'הוספת דרך כניסה';

  @override
  String get accountAddSignInMethodDetails =>
      'אפשר להוסיף דרך כניסה לחשבון Omi הזה. התוכנית, ההקלטות והאינטגרציות יישארו בחשבון הזה.';

  @override
  String get accountSignInConflictTitle => 'דרך הכניסה הזו משויכת לחשבון אחר';

  @override
  String get accountSignInConflictDetails =>
      'החיבור לחשבון הזה נשאר פעיל. כל חשבון Omi שומר על התוכנית, ההקלטות והאינטגרציות שלו.';

  @override
  String get accountSignInMethodAdded => 'דרך הכניסה נוספה';

  @override
  String get authFailedToLinkGoogle => 'כישלון בקישור עם Google, אנא נסה שוב.';

  @override
  String get authFailedToLinkApple => 'כישלון בקישור עם Apple, אנא נסה שוב.';

  @override
  String get onboardingBluetoothRequired => 'הרשאת Bluetooth נדרשת כדי להתחבר להתקן שלך.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs => 'הרשאת Bluetooth נדחתה. אנא הגרם הרשאה בהעדפות מערכת.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'סטטוס הרשאת Bluetooth: $status. אנא בדוק בהעדפות מערכת.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'כישלון בבדיקת הרשאת Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs => 'הרשאת התראות נדחתה. אנא הגרם הרשאה בהעדפות מערכת.';

  @override
  String get onboardingNotificationDeniedNotifications => 'הרשאת התראות נדחתה. אנא הגרם הרשאה בהעדפות מערכת > התראות.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'סטטוס הרשאת התראות: $status. אנא בדוק בהעדפות מערכת.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'כישלון בבדיקת הרשאת התראות: $error';
  }

  @override
  String get onboardingLocationGrantInSettings => 'אנא הגרם הרשאת מיקום בהגדרות > פרטיות וביטחון > שירותי מיקום';

  @override
  String get onboardingMicrophoneRequired => 'הרשאת מיקרופון נדרשת להקלטה.';

  @override
  String get onboardingMicrophoneDenied =>
      'הרשאת מיקרופון נדחתה. אנא הגרם הרשאה בהעדפות מערכת > פרטיות וביטחון > מיקרופון.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'סטטוס הרשאת מיקרופון: $status. אנא בדוק בהעדפות מערכת.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'כישלון בבדיקת הרשאת מיקרופון: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'הרשאת צילום מסך נדרשת להקלטת אודיו מערכת.';

  @override
  String get onboardingScreenCaptureDenied =>
      'הרשאת צילום מסך נדחתה. אנא הגרם הרשאה בהעדפות מערכת > פרטיות וביטחון > צילום מסך.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'סטטוס הרשאת צילום מסך: $status. אנא בדוק בהעדפות מערכת.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'כישלון בבדיקת הרשאת צילום מסך: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'הרשאת נגישות נדרשת לאתר פגישות דפדפן.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'סטטוס הרשאת נגישות: $status. אנא בדוק בהעדפות מערכת.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'כישלון בבדיקת הרשאת נגישות: $error';
  }

  @override
  String get msgCameraNotAvailable => 'צילום מצלמה אינו זמין בפלטפורמה זו';

  @override
  String get msgCameraPermissionDenied => 'הרשאת מצלמה נדחתה. אנא אפשר גישה למצלמה';

  @override
  String msgCameraAccessError(String error) {
    return 'שגיאה בגישה למצלמה: $error';
  }

  @override
  String get msgPhotoError => 'שגיאה בצילום תמונה. אנא נסה שוב.';

  @override
  String get msgMaxImagesLimit => 'אתה יכול לבחור עד 4 תמונות בלבד';

  @override
  String msgFilePickerError(String error) {
    return 'שגיאה בפתיחת בורר קבצים: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'שגיאה בבחירת תמונות: $error';
  }

  @override
  String get msgPhotosPermissionDenied => 'הרשאת תמונות נדחתה. אנא אפשר גישה לתמונות לבחירת תמונות';

  @override
  String get msgSelectImagesGenericError => 'שגיאה בבחירת תמונות. אנא נסה שוב.';

  @override
  String get msgMaxFilesLimit => 'אתה יכול לבחור עד 4 קבצים בלבד';

  @override
  String msgSelectFilesError(String error) {
    return 'שגיאה בבחירת קבצים: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'שגיאה בבחירת קבצים. אנא נסה שוב.';

  @override
  String get msgUploadFileFailed => 'כישלון בהעלאת קובץ, אנא נסה שוב מאוחר יותר';

  @override
  String get msgReadingMemories => 'קריאה של הזיכרונות שלך…';

  @override
  String get msgLearningMemories => 'למידה מהזיכרונות שלך…';

  @override
  String get msgUploadAttachedFileFailed => 'כישלון בהעלאת הקובץ המצורף.';

  @override
  String captureRecordingError(String error) {
    return 'אירעה שגיאה במהלך ההקלטה: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'ההקלטה הופסקה: $reason. אתה אולי צריך להתחבר מחדש לתצוגות חיצוניות או להתחיל להקליט מחדש.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'הרשאת מיקרופון נדרשת';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'הגרם הרשאת מיקרופון בהעדפות מערכת';

  @override
  String get captureScreenRecordingPermissionRequired => 'הרשאת צילום מסך נדרשת';

  @override
  String get captureDisplayDetectionFailed => 'זיהוי תצוגה נכשל. ההקלטה הופסקה.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'כתובת webhook של בתים אודיו לא תקפה';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'כתובת webhook של תמלול בזמן אמת לא תקפה';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'כתובת webhook של שיחה שנוצרה לא תקפה';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'כתובת webhook של סיכום יום לא תקפה';

  @override
  String get devModeSettingsSaved => 'הגדרות שמורות!';

  @override
  String get voiceFailedToTranscribe => 'כישלון בתמלול אודיו';

  @override
  String get pdfTranscriptExport => 'ייצוא תמלול';

  @override
  String get pdfConversationExport => 'ייצוא שיחה';

  @override
  String pdfTitleLabel(String title) {
    return 'כותרת: $title';
  }

  @override
  String get conversationNewIndicator => 'חדש';

  @override
  String conversationPhotosCount(int count) {
    return '$count תמונות';
  }

  @override
  String get mergingStatus => 'מיזוג…';

  @override
  String timeSecsSingular(int count) {
    return '$count שנייה';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count שניות';
  }

  @override
  String timeMinSingular(int count) {
    return '$count דקה';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count דקות';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins דקות $secs שניות';
  }

  @override
  String timeHourSingular(int count) {
    return '$count שעה';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count שעות';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours שעות $mins דקות';
  }

  @override
  String timeDaySingular(int count) {
    return '$count יום';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count ימים';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days ימים $hours שעות';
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
  String get moveToFolder => 'העבר לתיקייה';

  @override
  String get noFoldersAvailable => 'אין תיקיות זמינות';

  @override
  String get newFolder => 'תיקייה חדשה';

  @override
  String get color => 'צבע';

  @override
  String get waitingForDevice => 'מחכה להתקן…';

  @override
  String get saySomething => 'אמור משהו…';

  @override
  String get initialisingSystemAudio => 'אתחול אודיו מערכת';

  @override
  String get stopRecording => 'עצור הקלטה';

  @override
  String get continueRecording => 'המשך הקלטה';

  @override
  String get initialisingRecorder => 'אתחול מקליט';

  @override
  String get pauseRecording => 'השהה הקלטה';

  @override
  String get resumeRecording => 'חזור להקלטה';

  @override
  String get noDailyRecapsYet => 'אין סיכומים יומיים עדיין';

  @override
  String get dailyRecapsDescription => 'הסיכומים היומיים שלך יופיעו כאן לאחר שייווצרו';

  @override
  String largeTimeGapDetected(String gap) {
    return 'נמצא פער זמן גדול ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'נמצאו פערי זמן גדולים ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health אינו זמין בהתקן זה';

  @override
  String get downloadAudio => 'הורד אודיו';

  @override
  String get audioDownloadSuccess => 'אודיו הורד בהצלחה';

  @override
  String get audioDownloadFailed => 'כישלון בהורדת אודיו';

  @override
  String get downloadingAudio => 'הורדת אודיו…';

  @override
  String get shareAudio => 'שתף אודיו';

  @override
  String get preparingAudio => 'הכנת אודיו';

  @override
  String get gettingAudioFiles => 'קבלת קבצי אודיו…';

  @override
  String get downloadingAudioProgress => 'הורדת אודיו';

  @override
  String get processingAudio => 'עיבוד אודיו';

  @override
  String get combiningAudioFiles => 'שילוב קבצי אודיו…';

  @override
  String get audioReady => 'אודיו מוכן';

  @override
  String get openingShareSheet => 'פתיחת גיליון שתיפוי…';

  @override
  String get audioShareFailed => 'שתיפוי נכשל';

  @override
  String get dailyRecaps => 'סיכומים יומיים';

  @override
  String get removeFilter => 'הסר מסנן';

  @override
  String get categoryConversationAnalysis => 'ניתוח שיחות';

  @override
  String get categoryHealth => 'בריאות';

  @override
  String get categoryEducation => 'חינוך';

  @override
  String get categoryCommunication => 'תקשורת';

  @override
  String get categoryEmotionalSupport => 'תמיכה רגשית';

  @override
  String get categoryProductivity => 'פרודוקטיביות';

  @override
  String get categoryEntertainment => 'בידור';

  @override
  String get categoryFinancial => 'פיננסי';

  @override
  String get categoryTravel => 'נסיעות';

  @override
  String get categorySafety => 'בטיחות';

  @override
  String get categoryShopping => 'קניות';

  @override
  String get categorySocial => 'חברתי';

  @override
  String get categoryNews => 'חדשות';

  @override
  String get categoryUtilities => 'כלים שימושיים';

  @override
  String get categoryOther => 'אחר';

  @override
  String get capabilityChat => 'צ\'אט';

  @override
  String get capabilityConversations => 'שיחות';

  @override
  String get capabilityExternalIntegration => 'אינטגרציה חיצונית';

  @override
  String get capabilityNotification => 'התראה';

  @override
  String get triggerAudioBytes => 'בתים אודיו';

  @override
  String get triggerConversationCreation => 'יצירת שיחה';

  @override
  String get triggerTranscriptProcessed => 'תמלול מעובד';

  @override
  String get actionCreateConversations => 'יצור שיחות';

  @override
  String get actionCreateMemories => 'יצור זיכרונות';

  @override
  String get actionReadConversations => 'קרא שיחות';

  @override
  String get actionReadMemories => 'קרא זיכרונות';

  @override
  String get actionReadTasks => 'קרא משימות';

  @override
  String get scopeUserName => 'שם משתמש';

  @override
  String get scopeUserFacts => 'עובדות משתמש';

  @override
  String get scopeUserConversations => 'שיחות משתמש';

  @override
  String get scopeUserChat => 'צ\'אט משתמש';

  @override
  String get capabilitySummary => 'סיכום';

  @override
  String get capabilityFeatured => 'בדוגיות';

  @override
  String get capabilityTasks => 'משימות';

  @override
  String get capabilityIntegrations => 'אינטגרציות';

  @override
  String get categoryProductivityLifestyle => 'פרודוקטיביות ואורח חיים';

  @override
  String get categorySocialEntertainment => 'חברתי ובידור';

  @override
  String get categoryProductivityTools => 'פרודוקטיביות וכלים';

  @override
  String get categoryPersonalWellness => 'אישי וחיים';

  @override
  String get rating => 'דירוג';

  @override
  String get categories => 'קטגוריות';

  @override
  String get sortBy => 'מיין לפי';

  @override
  String get highestRating => 'דירוג הגבוה ביותר';

  @override
  String get lowestRating => 'דירוג הנמוך ביותר';

  @override
  String get resetFilters => 'אפס מסננים';

  @override
  String get applyFilters => 'החל מסננים';

  @override
  String get mostInstalls => 'הכי מותקן';

  @override
  String get couldNotOpenUrl => 'לא היתה אפשרות לפתוח את הקישור. נסה שוב.';

  @override
  String get newTask => 'משימה חדשה';

  @override
  String get viewAll => 'צפה בהכל';

  @override
  String get expand => 'הרחב';

  @override
  String get addTask => 'הוסף משימה';

  @override
  String get addMcpServer => 'הוסף שרת MCP';

  @override
  String get connectExternalAiTools => 'חבר כלים AI חיצוניים';

  @override
  String get mcpServerUrl => 'כתובת URL של שרת MCP';

  @override
  String mcpServerConnected(int count) {
    return '$count כלים התחברו בהצלחה';
  }

  @override
  String get mcpSignInNeeded => 'החיבור הזה דורש התחברות מחדש.';

  @override
  String get mcpConnectionFailed => 'חיבור לשרת MCP נכשל';

  @override
  String get authorizingMcpServer => 'מאשר…';

  @override
  String get whereDidYouHearAboutOmi => 'איך גילית את Omi?';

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
  String get friendWordOfMouth => 'חבר';

  @override
  String get otherSource => 'אחר';

  @override
  String get pleaseSpecify => 'אנא ציין';

  @override
  String get event => 'אירוע';

  @override
  String get coworker => 'עמית';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'חיפוש Google';

  @override
  String get audioPlaybackUnavailable => 'קובץ אודיו אינו זמין להשמעה';

  @override
  String get audioPlaybackFailed => 'לא היתה אפשרות להשמיע אודיו. ייתכן שהקובץ פגום או חסר.';

  @override
  String get connectionGuide => 'מדריך חיבור';

  @override
  String get iveDoneThis => 'עשיתי זאת';

  @override
  String get pairNewDevice => 'חבר התקן חדש';

  @override
  String get dontSeeYourDevice => 'לא רואה את ההתקן שלך?';

  @override
  String get reportAnIssue => 'דווח על בעיה';

  @override
  String get pairingTitleOmi => 'הפעל את Omi';

  @override
  String get pairingDescOmi => 'לחץ על הכפתור עד ש-Omi ירטוט. נורה אדומה פירושה שהמכשיר מופעל ומוכן לצימוד.';

  @override
  String get pairingTitleOmiDevkit => 'הכנס את Omi DevKit למצב זיווג';

  @override
  String get pairingDescOmiDevkit => 'לחץ על הכפתור פעם אחת כדי להפעיל. ה-LED יהבהב בסגול כשהוא במצב זיווג.';

  @override
  String get pairingTitleOmiGlass => 'הפעל את Omi Glass';

  @override
  String get pairingDescOmiGlass => 'הפעל על ידי לחיצה על הכפתור הצדדי לשך 3 שניות.';

  @override
  String get pairingTitlePlaudNote => 'הכנס את Plaud Note למצב זיווג';

  @override
  String get pairingDescPlaudNote => 'לחץ וחזיק את הכפתור הצדדי לשך 2 שניות. ה-LED האדום יהבהב כשהוא מוכן לזיווג.';

  @override
  String get pairingTitleBee => 'הכנס את Bee למצב זיווג';

  @override
  String get pairingDescBee => 'לחץ על הכפתור 5 פעמים ברצף. האור יתחיל להבהב בכחול וירוק.';

  @override
  String get pairingTitleLimitless => 'הכנס את Limitless למצב זיווג';

  @override
  String get pairingDescLimitless =>
      'כאשר אור כלשהו נראה, לחץ פעם אחת ואז לחץ וחזיק עד שההתקן מראה אור ורוד, ואז שחרר.';

  @override
  String get pairingTitleFriendPendant => 'הכנס את Friend Pendant למצב זיווג';

  @override
  String get pairingDescFriendPendant => 'לחץ על הכפתור על התליון כדי להפעיל אותו. הוא יכנס למצב זיווג באופן אוטומטי.';

  @override
  String get pairingTitleFieldy => 'הכנס את Fieldy למצב זיווג';

  @override
  String get pairingDescFieldy => 'לחץ וחזיק על ההתקן עד שהאור מופיע כדי להפעיל אותו.';

  @override
  String get pairingTitleAppleWatch => 'חבר Apple Watch';

  @override
  String get pairingDescAppleWatch => 'התקן ופתח את אפליקציית Omi ב-Apple Watch שלך, לאחר מכן הקש על חיבור באפליקציה.';

  @override
  String get pairingTitleNeoOne => 'הכנס את Neo One למצב זיווג';

  @override
  String get pairingDescNeoOne => 'לחץ וחזיק את כפתור ההפעלה עד שה-LED הבהב. ההתקן יהיה ניתן גילוי.';

  @override
  String get downloadingFromDevice => 'הורד מהתקן';

  @override
  String get reconnectingToInternet => 'התחברות מחדש לאינטרנט…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'מעלה $current מתוך $total';
  }

  @override
  String get processingOnServer => 'מעבד בשרת…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'מעבד… $current/$total קטעים';
  }

  @override
  String get processedStatus => 'מעובד';

  @override
  String get corruptedStatus => 'פגום';

  @override
  String nPending(int count) {
    return '$count בהמתנה';
  }

  @override
  String nProcessed(int count) {
    return '$count מעובד';
  }

  @override
  String get synced => 'סונכרן';

  @override
  String get noPendingRecordings => 'אין הקלטות בהמתנה';

  @override
  String get noProcessedRecordings => 'עדיין אין הקלטות מעובדות';

  @override
  String get pending => 'בהמתנה';

  @override
  String whatsNewInVersion(String version) {
    return 'חדש בגרסה $version';
  }

  @override
  String get addToYourTaskList => 'הוסף לרשימת המשימות שלך?';

  @override
  String get failedToCreateShareLink => 'פעולת יצירת קישור שיתוף נכשלה';

  @override
  String get deleteGoal => 'מחק יעד';

  @override
  String get deviceUpToDate => 'ההתקן שלך עדכני';

  @override
  String get wifiConfiguration => 'תצורת WiFi';

  @override
  String get wifiConfigurationSubtitle => 'הזן את אישורי ה-WiFi שלך כדי לאפשר להתקן להוריד את ה-firmware.';

  @override
  String get networkNameSsid => 'שם רשת (SSID)';

  @override
  String get enterWifiNetworkName => 'הזן שם רשת WiFi';

  @override
  String get enterWifiPassword => 'הזן סיסמת WiFi';

  @override
  String get appIconLabel => 'אייקון אפליקציה';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'זה מה שאני יודע עלייך';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'מפה זו מתעדכנת כש-Omi לומד מהשיחות שלך.';

  @override
  String get apiEnvironment => 'סביבת API';

  @override
  String get production => 'ייצור';

  @override
  String get staging => 'שלב בדיקה';

  @override
  String get switchRequiresRestart => 'שינוי דורש אתחול אפליקציה';

  @override
  String get switchApiConfirmTitle => 'שנה סביבת API';

  @override
  String switchApiConfirmBody(String environment) {
    return 'לעבור ל-$environment? תצטרך לסגור ולפתוח מחדש את האפליקציה כדי שהשינויים יכנסו לתוקף.';
  }

  @override
  String get switchAndRestart => 'שנה';

  @override
  String get stagingDisclaimer =>
      'שלב בדיקה עלול להיות בעל באגים, ביצועים לא עקביים, וניתן שיאבדו נתונים. השתמש רק לבדיקה.';

  @override
  String get apiEnvSavedRestartRequired => 'נשמר. סגור ופתח מחדש את האפליקציה כדי להחיל.';

  @override
  String get shared => 'משותף';

  @override
  String get onlyYouCanSeeConversation => 'רק אתה יכול לראות שיחה זו';

  @override
  String get anyoneWithLinkCanView => 'כל אחד עם הקישור יכול לצפות';

  @override
  String get tasksCleanTodayTitle => 'ניקוי משימות של היום?';

  @override
  String get tasksCleanTodayMessage => 'זה יסיר רק את ההגעות';

  @override
  String get tasksOverdue => '逾期';

  @override
  String get phoneCallsWithOmi => 'שיחות טלפון עם Omi';

  @override
  String get phoneCallsSubtitle => 'השתמש בשיחות עם תמלול בזמן אמת';

  @override
  String get phoneSetupStep1Title => 'אמת את מספר הטלפון שלך';

  @override
  String get phoneSetupStep1Subtitle => 'נתקשר אליך כדי לאשר שזה שלך';

  @override
  String get phoneSetupStep2Title => 'הזן קוד אימות';

  @override
  String get phoneSetupStep2Subtitle => 'קוד קצר שתקליד בשיחה';

  @override
  String get phoneSetupStep3Title => 'התחל להתקשר לאנשי הקשר שלך';

  @override
  String get phoneSetupStep3Subtitle => 'עם תמלול בזמן אמת מובנה';

  @override
  String get phoneGetStarted => 'התחל';

  @override
  String get callRecordingConsentDisclaimer => 'הקלטת שיחה עלולה לדרוש הסכמה בתחום המשפטי שלך';

  @override
  String get enterYourNumber => 'הזן את המספר שלך';

  @override
  String get phoneNumberCallerIdHint => 'לאחר אימות, זה הופך לזהות המתקשר שלך';

  @override
  String get phoneNumberHint => 'מספר טלפון';

  @override
  String get failedToStartVerification => 'אימות התחיל נכשל';

  @override
  String get phoneContinue => 'המשך';

  @override
  String get verifyYourNumber => 'אמת את המספר שלך';

  @override
  String get answerTheCallFrom => 'ענה על השיחה מ-';

  @override
  String get onTheCallEnterThisCode => 'בשיחה, הזן את הקוד הזה';

  @override
  String get followTheVoiceInstructions => 'עקוב אחר הוראות הקול';

  @override
  String get statusCalling => 'קורא…';

  @override
  String get statusCallInProgress => 'שיחה בעיצומה';

  @override
  String get statusVerifiedLabel => 'אומת';

  @override
  String get statusCallMissed => 'שיחה החמיצה';

  @override
  String get statusTimedOut => 'פג תוקף';

  @override
  String get phoneTryAgain => 'נסה שוב';

  @override
  String get phonePageTitle => 'טלפון';

  @override
  String get phoneContactsTab => 'אנשי קשר';

  @override
  String get phoneKeypadTab => 'מקלדת מספרים';

  @override
  String get grantContactsAccess => 'הענק גישה לאנשי הקשר שלך';

  @override
  String get phoneAllow => 'אפשר';

  @override
  String get phoneSearchHint => 'חיפוש';

  @override
  String get phoneNoContactsFound => 'לא נמצאו אנשי קשר';

  @override
  String get phoneEnterNumber => 'הזן מספר';

  @override
  String get failedToStartCall => 'התחלת שיחה נכשלה';

  @override
  String get callStateConnecting => 'התחברות…';

  @override
  String get callStateRinging => 'צלצול…';

  @override
  String get callStateEnded => 'השיחה הסתיימה';

  @override
  String get callStateFailed => 'השיחה נכשלה';

  @override
  String get transcriptPlaceholder => 'תמלול יופיע כאן…';

  @override
  String get phoneUnmute => 'הפעל קול';

  @override
  String get phoneMute => 'השתק קול';

  @override
  String get phoneSpeaker => 'רמקול';

  @override
  String get phoneEndCall => 'סיים';

  @override
  String get phoneCallSettingsTitle => 'הגדרות שיחות טלפון';

  @override
  String get showPhoneCallButtonTitle => 'הצג כפתור שיחת טלפון';

  @override
  String get showPhoneCallButtonDesc => 'הצג כפתור שיחת טלפון במסך הבית';

  @override
  String get yourVerifiedNumbers => 'המספרים המאומתים שלך';

  @override
  String get verifiedNumbersDescription => 'כאשר אתה מתקשר למישהו, הם יראו את המספר הזה בטלפון שלהם';

  @override
  String get noVerifiedNumbers => 'אין מספרים מאומתים';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'מחק $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'תצטרך לאמת שוב כדי לבצע שיחות';

  @override
  String get phoneDeleteButton => 'מחק';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'אומת לפני $minutes דקות';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'אומת לפני $hours שעות';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'אומת לפני $days ימים';
  }

  @override
  String verifiedOnDate(String date) {
    return 'אומת בתאריך $date';
  }

  @override
  String get verifiedFallback => 'אומת';

  @override
  String get callAlreadyInProgress => 'שיחה כבר בעיצומה';

  @override
  String get failedToGetCallToken => 'כישלון בקבלת טוקן שיחה. אמת את מספר הטלפון שלך תחילה.';

  @override
  String get failedToInitializeCallService => 'כישלון בהאתחלת שירות שיחה';

  @override
  String get speakerLabelYou => 'אתה';

  @override
  String get speakerLabelUnknown => 'לא ידוע';

  @override
  String get showDailyScoreOnHomepage => 'הצג ניקוד יומי בעמוד הבית';

  @override
  String get showTasksOnHomepage => 'הצג משימות בעמוד הבית';

  @override
  String get phoneCallsUnlimitedOnly => 'שיחות טלפון דרך Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'בצע שיחות דרך Omi וקבל תמלול בזמן אמת, סיכומים אוטומטיים ועוד. זמין אך ורק למנויי תוכנית Unlimited.';

  @override
  String get phoneCallsUpsellFeature1 => 'תמלול בזמן אמת של כל שיחה';

  @override
  String get phoneCallsUpsellFeature2 => 'סיכומי שיחות ומשימות אוטומטיים';

  @override
  String get phoneCallsUpsellFeature3 => 'מקבלים רואים את המספר האמיתי שלך, לא אחד אקראי';

  @override
  String get phoneCallsUpgradeButton => 'שדרג ל-Unlimited';

  @override
  String get phoneCallsMaybeLater => 'אולי מאוחר יותר';

  @override
  String get deleteSynced => 'מחק מסונכרן';

  @override
  String get deletePending => 'מחק בהמתנה';

  @override
  String get deleteAll => 'מחק הכל';

  @override
  String nFiles(int count) {
    return '$count הקלטות';
  }

  @override
  String get manageStorage => 'נהל אחסון';

  @override
  String get phoneKeypad => 'מקלדת מספרים';

  @override
  String get phoneHideKeypad => 'הסתר מקלדת מספרים';

  @override
  String get fairUsePolicy => 'שימוש הוגן';

  @override
  String get fairUseLoadError => 'לא היתה אפשרות לטעון את מצב השימוש ההוגן. אנא נסה שוב.';

  @override
  String get fairUseStatusNormal => 'השימוש שלך בטווח עד הגבול הרגיל.';

  @override
  String get fairUseStageNormal => 'רגיל';

  @override
  String get fairUseStageWarning => 'אזהרה';

  @override
  String get fairUseStageThrottle => 'מעוכב';

  @override
  String get fairUseStageRestrict => 'מוגבל';

  @override
  String get fairUseSpeechUsage => 'שימוש בדיבור';

  @override
  String get fairUseToday => 'היום';

  @override
  String get fairUse3Day => '3 ימים מתגלגל';

  @override
  String get fairUseWeekly => 'שבוע מתגלגל';

  @override
  String get fairUseAboutTitle => 'אודות שימוש הוגן';

  @override
  String get fairUseAboutBody =>
      'Omi נבנה לשיחות אישיות, פגישות ואינטראקציות חיות. השימוש נמדד לפי זמן הדיבור, לא לפי זמן החיבור. אם השימוש שלך גבוה בהרבה משימוש אישי רגיל, תקבל קודם אזהרה. שימוש כבד ומתמשך עלול להאט או להגביל את התמלול.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef הועתק';
  }

  @override
  String get fairUseDailyTranscription => 'תמלול יומי';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '${used}m / ${limit}m';
  }

  @override
  String get fairUseBudgetExhausted => 'הגבול היומי של התמלול הושג';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'מתאפס $time';
  }

  @override
  String get transcriptionPaused => 'הקלטה, התחברות מחדש';

  @override
  String get transcriptionPausedReconnecting => 'עדיין מקליט — התחברות מחדש לתמלול…';

  @override
  String fairUseBannerStatus(String status) {
    return 'שימוש הוגן: $status';
  }

  @override
  String get improveConnectionTitle => 'שפר חיבור';

  @override
  String get improveConnectionContent =>
      'שיפרנו את אופן החיבור של Omi להתקן שלך. כדי להפעיל זאת, אנא עבור לעמוד פרטי ההתקן, הקש על \"ניתוק התקן\", ואז חבר את ההתקן שלך שוב.';

  @override
  String get improveConnectionAction => 'הבנתי';

  @override
  String clockSkewWarning(int minutes) {
    return 'שעון ההתקן שלך מופקע ב-~$minutes דקות. בדוק את הגדרות התאריך והשעה שלך.';
  }

  @override
  String get omisStorage => 'אחסון של Omi';

  @override
  String get phoneStorage => 'אחסון טלפון';

  @override
  String get cloudStorage => 'אחסון ענן';

  @override
  String get howSyncingWorks => 'איך הסנכרון עובד';

  @override
  String get noSyncedRecordings => 'עדיין אין הקלטות מסונכרנות';

  @override
  String get recordingsSyncAutomatically => 'הקלטות מסתנכרנות באופן אוטומטי — לא נדרשת פעולה.';

  @override
  String get filesDownloadedUploadedNextTime => 'קבצים שכבר הורדו יועלו בפעם הבאה.';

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
  String get tapToView => 'הקש כדי להציג';

  @override
  String get syncFailed => 'הסנכרון נכשל';

  @override
  String get keepSyncing => 'המשך סנכרון';

  @override
  String get cancelSyncQuestion => 'בטל סנכרון?';

  @override
  String get phoneStorageDesc =>
      'כאשר Omi מתחבר מחדש, הקלטות מועברות באופן אוטומטי לטלפון שלך כאזור החזקה זמני לפני העלאה.';

  @override
  String get cloudStorageDesc => 'לאחר העלאה, ההקלטות שלך מעובדות ותמלולות. שיחות יהיו זמינות תוך דקה.';

  @override
  String get tipKeepPhoneNearby => 'שמור את הטלפון שלך בקרבת מקום לסנכרון מהיר יותר';

  @override
  String get tipStableInternet => 'אינטרנט יציב מאיץ העלאות לענן';

  @override
  String get tipAutoSync => 'הקלטות מסתנכרנות באופן אוטומטי';

  @override
  String get storageSection => 'אחסון';

  @override
  String get permissions => 'הרשאות';

  @override
  String get permissionEnabled => 'מופעל';

  @override
  String get permissionEnable => 'הפעל';

  @override
  String get permissionsPageDescription =>
      'Omi משתמש בהרשאות אלה כדי להתחבר למכשיר שלך, להקליט שמע, להמשיך לפעול ברקע, לשלוח תזכורות ולרשום איפה התקיימו השיחות.';

  @override
  String get permissionsRequiredDescription => 'Omi זקוק לכמה הרשאות כדי לפעול כראוי. אנא הענק אותן כדי להמשיך.';

  @override
  String get permissionsSetupTitle => 'קבל את החוויה הטובה ביותר';

  @override
  String get permissionsChangeAnytime => 'אתה יכול לשנות את אלה בכל עת בהגדרות > הרשאות';

  @override
  String get location => 'מיקום';

  @override
  String get microphone => 'מיקרופון';

  @override
  String get whyAreYouCanceling => 'למה אתה מבטל?';

  @override
  String get cancelReasonSubtitle => 'אתה יכול להגיד לנו למה אתה עוזב?';

  @override
  String get cancelReasonTooExpensive => 'יקר מדי';

  @override
  String get cancelReasonNotUsing => 'לא משתמש בו מספיק';

  @override
  String get cancelReasonMissingFeatures => 'תכונות חסרות';

  @override
  String get cancelReasonAudioQuality => 'איכות אודיו/תמלול';

  @override
  String get cancelReasonBatteryDrain => 'חששות מדריקת סוללה';

  @override
  String get cancelReasonFoundAlternative => 'מצא חלופה';

  @override
  String get cancelReasonOther => 'אחר';

  @override
  String get tellUsMore => 'ספר לנו עוד (אופציונלי)';

  @override
  String get cancelReasonDetailHint => 'אנחנו מעריכים כל משוב…';

  @override
  String get justAMoment => 'רגע בלבד';

  @override
  String get cancelConsequencesSubtitle => 'אנחנו ממליצים בחום לחקור את האפשרויות האחרות שלך במקום לבטל.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'התוכנית שלך תישאר פעילה עד $date. אחרי זה, תועבר לגרסה חינם עם תכונות מוגבלות.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'תקופת הניסיון החינמית שלך נמשכת עד $date. עד אז לא תשלם כלום.';
  }

  @override
  String get keepMyTrial => 'השאר את הניסיון';

  @override
  String get ifYouCancel => 'אם אתה מבטל:';

  @override
  String get cancelConsequenceNoAccess => 'תמלול בענן מוגבל לשעות החודשיות של התוכנית החינמית.';

  @override
  String get cancelConsequenceBattery => 'אחרי שעות הענן החינמיות, אפשר לתמלל בטלפון נתמך.';

  @override
  String get cancelConsequenceSpeakers => 'לא ניתן לזהות אנשים אחרים לפי הקול.';

  @override
  String get confirmAndCancel => 'אשר וביטול';

  @override
  String get cancelConsequencePhoneCalls => 'אין תמלול שיחות טלפון בזמן אמת';

  @override
  String get feedbackTitleTooExpensive => 'איזה מחיר יעבוד לך?';

  @override
  String get feedbackTitleMissingFeatures => 'איזה תכונות אתה משיג?';

  @override
  String get feedbackTitleAudioQuality => 'אילו בעיות היו לך?';

  @override
  String get feedbackTitleBatteryDrain => 'ספר לנו על בעיות הסוללה';

  @override
  String get feedbackTitleFoundAlternative => 'למה אתה עובר?';

  @override
  String get feedbackTitleNotUsing => 'מה יגרום לך להשתמש ב-Omi יותר?';

  @override
  String get feedbackSubtitleTooExpensive => 'המשוב שלך עוזר לנו למצוא את האיזון הנכון.';

  @override
  String get feedbackSubtitleMissingFeatures => 'אנחנו תמיד בונים — זה עוזר לנו לעדכן עדיפויות.';

  @override
  String get feedbackSubtitleAudioQuality => 'היינו רוצים להבין מה השתבש.';

  @override
  String get feedbackSubtitleBatteryDrain => 'זה עוזר לצוות החומרה שלנו להשתפר.';

  @override
  String get feedbackSubtitleFoundAlternative => 'היינו רוצים ללמוד מה תפסת את עיניך.';

  @override
  String get feedbackSubtitleNotUsing => 'אנחנו רוצים להפוך את Omi לשימושי יותר עבורך.';

  @override
  String get deviceDiagnostics => 'אבחון התקן';

  @override
  String get signalStrength => 'עוצמת אות';

  @override
  String get connectionUptime => 'זמן עבודה';

  @override
  String get reconnections => 'התחברויות מחדש';

  @override
  String get disconnectHistory => 'היסטוריית ניתוקים';

  @override
  String get noDisconnectsRecorded => 'אין ניתוקים רשומים';

  @override
  String get diagnostics => 'אבחון';

  @override
  String get waitingForData => 'בהמתנה לנתונים…';

  @override
  String get liveRssiOverTime => 'RSSI חי על פני זמן';

  @override
  String get noRssiDataYet => 'אין נתוני RSSI עדיין';

  @override
  String get collectingData => 'אוסף נתונים…';

  @override
  String get cleanDisconnect => 'ניתוק נקי';

  @override
  String get connectionTimeout => 'פג זמן ההחיבור';

  @override
  String get remoteDeviceTerminated => 'ההתקן המרוחק הופסק';

  @override
  String get pairedToAnotherPhone => 'מזוונו לטלפון אחר';

  @override
  String get linkKeyMismatch => 'חוסר התאמה במפתח קישור';

  @override
  String get connectionFailed => 'חיבור נכשל';

  @override
  String get appClosed => 'אפליקציה סגורה';

  @override
  String get manualDisconnect => 'ניתוק ידני';

  @override
  String lastNEvents(int count) {
    return '$count אירועים אחרונים';
  }

  @override
  String get signal => 'אות';

  @override
  String get battery => 'סוללה';

  @override
  String get excellent => 'מעולה';

  @override
  String get good => 'טוב';

  @override
  String get fair => 'סביר';

  @override
  String get weak => 'חלש';

  @override
  String gattError(String code) {
    return 'שגיאת GATT ($code)';
  }

  @override
  String get batteryHistory => 'סוללה';

  @override
  String get noBatteryDataYet => 'אין עדיין נתוני סוללה';

  @override
  String get day => 'יום';

  @override
  String get week => 'שבוע';

  @override
  String get rollbackToStableFirmware => 'חזור ל-Firmware יציב';

  @override
  String get rollbackConfirmTitle => 'חזור ל-Firmware?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'זה יחליף את ה-firmware הנוכחי שלך בגרסה היציבה העדכנית ($version). ההתקן שלך יתחיל מחדש לאחר העדכון.';
  }

  @override
  String get stableFirmware => 'Firmware יציב';

  @override
  String get fetchingStableFirmware => 'מביא את ה-firmware היציב העדכני ביותר…';

  @override
  String get noStableFirmwareFound => 'לא הצלחנו למצוא גרסת firmware יציבה להתקן שלך.';

  @override
  String get installStableFirmware => 'התקן Firmware יציב';

  @override
  String get alreadyOnStableFirmware => 'אתה כבר בגרסה היציבה העדכנית.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration אודיו נשמר מקומית';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'מעלה $duration של אודיו לתמלול…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'מנסה להעלות שוב… $duration של אודיו נשמרו בטלפון שלך';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'ההעלאה נכשלה — $duration של אודיו נשמרו בטלפון שלך. יש להקיש כדי לנסות שוב.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'ההעלאה נכשלה — $duration של אודיו נשמרו בטלפון שלך.';
  }

  @override
  String get listeningTranscriptWillAppear => 'מאזין… התמלול יופיע כאן.';

  @override
  String get recordingOfflineTranscriptWillCatchUp => 'מקליט במצב לא מקוון — התמלול יושלם כשתחזור לרשת.';

  @override
  String get transcriptionUnavailableRecordingSaved => 'התמלול אינו זמין — ההקלטה ממשיכה והאודיו שלך נשמר.';

  @override
  String get captureNoAudioFromPendant => 'אין שמע מהתליון';

  @override
  String get capturing => 'מתבצעת הקלטה';

  @override
  String get capturingPhotos => 'מצלם תמונות';

  @override
  String get willSyncAutomatically => 'יסתנכרן באופן אוטומטי';

  @override
  String get enableLocationTitle => 'הפעל מיקום';

  @override
  String get enableLocationDescription => 'הרשאת מיקום נדרשת כדי למצוא התקני Bluetooth בקרבת מקום.';

  @override
  String get voiceRecordingFound => 'הקלטה נמצאה';

  @override
  String get transcriptionConnecting => 'חיבור תמלול…';

  @override
  String get transcriptionReconnecting => 'התחברות מחדש לתמלול…';

  @override
  String get transcriptionUnavailable => 'תמלול לא זמין';

  @override
  String get audioOutput => 'פלט אודיו';

  @override
  String get firmwareWarningTitle => 'חשוב: קראו לפני העדכון';

  @override
  String get firmwareFormatWarning =>
      'קושחה זו תפרמט את כרטיס ה-SD. אנא ודאו שכל הנתונים הלא מקוונים מסונכרנים לפני השדרוג.\n\nאם אתם רואים אור אדום מהבהב לאחר התקנת גרסה זו, אל תדאגו. פשוט חברו את המכשיר לאפליקציה והוא אמור להפוך לכחול. האור האדום אומר שהשעון של המכשיר עדיין לא סונכרן.';

  @override
  String get continueAnyway => 'המשך';

  @override
  String get tasksClearCompleted => 'נקה גמורים';

  @override
  String get tasksSelectAll => 'בחר הכל';

  @override
  String tasksDeleteSelected(int count) {
    return 'מחק $count משימה(ות)';
  }

  @override
  String get tasksMarkComplete => 'סומן כהושלם';

  @override
  String get appleHealthManageNote =>
      'Omi ניגש ל-Apple Health דרך מסגרת העבודה HealthKit של Apple. ניתן לבטל את הגישה בכל עת בהגדרות iOS.';

  @override
  String get appleHealthConnectCta => 'התחבר ל-Apple Health';

  @override
  String get appleHealthDisconnectCta => 'נתק את Apple Health';

  @override
  String get appleHealthConnectedBadge => 'מחובר';

  @override
  String get appleHealthFeatureChatTitle => 'צ\'אט על הבריאות שלך';

  @override
  String get appleHealthFeatureChatDesc => 'שאל את Omi על הצעדים, השינה, הדופק והאימונים שלך.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'גישת קריאה בלבד';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi לעולם לא כותב ל-Apple Health ולא משנה את הנתונים שלך.';

  @override
  String get appleHealthFeatureSecureTitle => 'סנכרון מאובטח';

  @override
  String get appleHealthFeatureSecureDesc => 'נתוני Apple Health שלך מסונכרנים באופן פרטי לחשבון Omi.';

  @override
  String get appleHealthDeniedTitle => 'הגישה ל-Apple Health נדחתה';

  @override
  String get appleHealthDeniedBody =>
      'ל-Omi אין הרשאה לקרוא את נתוני Apple Health שלך. הפעל אותה בהגדרות iOS ← פרטיות ואבטחה ← Health ← Omi.';

  @override
  String get deleteFlowReasonTitle => 'למה אתה עוזב?';

  @override
  String get deleteFlowReasonSubtitle => 'המשוב שלך עוזר לנו לשפר את Omi עבור כולם.';

  @override
  String get deleteReasonPrivacy => 'חששות פרטיות';

  @override
  String get deleteReasonNotUsing => 'לא משתמש בו מספיק';

  @override
  String get deleteReasonMissingFeatures => 'חסרות תכונות שאני צריך';

  @override
  String get deleteReasonTechnicalIssues => 'יותר מדי בעיות טכניות';

  @override
  String get deleteReasonFoundAlternative => 'משתמש במשהו אחר';

  @override
  String get deleteReasonTakingBreak => 'סתם לוקח הפסקה';

  @override
  String get deleteReasonOther => 'אחר';

  @override
  String get deletePauseInsteadTitle => 'להשהות את Omi במקום למחוק?';

  @override
  String get deletePauseInsteadSubtitle => 'הפסיקו את ההקלטה ושמרו הכול. אפשר לחזור בכל עת.';

  @override
  String get deletePauseRecordingLine => 'ההקלטה תיפסק. בזמן היעדרכם לא יוקלט דבר חדש.';

  @override
  String get deletePauseKeepLine => 'הזיכרונות, השיחות והאפליקציות שלכם יישארו בדיוק כפי שהם.';

  @override
  String get deletePauseReturnLine => 'תישארו מחוברים. תוכלו לחדש את ההקלטה בכל עת. המינוי שלכם ימשיך ללא שינוי.';

  @override
  String get pauseOmiButton => 'השהיית Omi';

  @override
  String get continueDeletingButton => 'המשך המחיקה';

  @override
  String get deleteFlowFeedbackTitle => 'ספר לנו עוד';

  @override
  String get deleteFlowFeedbackSubtitle => 'מה היה גורם ל-Omi לעבוד עבורך?';

  @override
  String get deleteFlowFeedbackHint => 'אופציונלי — המחשבות שלך עוזרות לנו לבנות מוצר טוב יותר.';

  @override
  String get deleteFlowConfirmTitle => 'למחוק את החשבון שלך?';

  @override
  String get deleteFlowConfirmSubtitle => 'לא ניתן לבטל פעולה זו, גם לא על ידי התמיכה.';

  @override
  String get deleteConsequenceSubscription => 'כל מנוי פעיל יבוטל.';

  @override
  String get deleteConsequenceNoRecovery => 'לא ניתן לשחזר את החשבון שלך — אפילו לא על ידי התמיכה.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הקלטות עדיין בעיבוד. מחיקה עכשיו תגרום לאובדן שלהן.',
      one: 'יש לכם הקלטה אחת שעדיין בעיבוד. מחיקה עכשיו תגרום לאובדנה.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'התחברו שוב בתוך $days ימים כדי לשחזר את החשבון.',
      one: 'התחברו שוב בתוך יום אחד כדי לשחזר את החשבון.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'הקלד DELETE לאישור';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'מחק חשבון לצמיתות';

  @override
  String get keepMyAccount => 'שמור על החשבון שלי';

  @override
  String get deleteAccountFailed => 'לא ניתן היה למחוק את החשבון שלך. נסה שוב.';

  @override
  String get planUpdate => 'עדכון תוכנית';

  @override
  String get upgradeYourPlan => 'שדרג את התוכנית שלך';

  @override
  String get youAreOnAPaidPlan => 'אתה על תוכנית בתשלום.';

  @override
  String get chatTitle => 'צ׳אט';

  @override
  String get chatMessages => 'הודעות';

  @override
  String get unlimitedChatThisMonth => 'הודעות צ׳אט ללא הגבלה החודש';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used מתוך $limit תקציב מחשוב נוצל';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used מתוך $limit הודעות נוצלו החודש';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit נוצל';
  }

  @override
  String get chatLimitReachedUpgrade => 'הגעת למגבלת הצ׳אט. שדרג לעוד הודעות.';

  @override
  String get chatLimitReachedTitle => 'הגעת למגבלת הצ׳אט';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'השתמשת ב-$used מתוך $limitDisplay בתוכנית $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'מתאפס בעוד $count ימים';
  }

  @override
  String resetsInHours(int count) {
    return 'מתאפס בעוד $count שעות';
  }

  @override
  String get resetsSoon => 'מתאפס בקרוב';

  @override
  String get upgradePlan => 'שדרג תוכנית';

  @override
  String get billingMonthly => 'חודשי';

  @override
  String get billingYearly => 'שנתי';

  @override
  String savePercent(int percent) {
    return 'חסוך ~$percent%';
  }

  @override
  String get popular => 'פופולרי';

  @override
  String get currentPlan => 'נוכחי';

  @override
  String neoSubtitle(int count) {
    return '$count שאלות בחודש';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count שאלות בחודש';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'צ\'אט: $used / $limit נוצל החודש';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'צ\'אט: $used נוצל החודש';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'צ\'אט: $used / $limit הודעות החודש';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'צ\'אט: $used הודעות החודש';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply => 'הגעת למגבלה החודשית שלך. שדרג כדי להמשיך לשוחח עם Omi ללא הגבלות.';

  @override
  String get voiceResponseAudio => 'קרא את תגובת Omi בקול';

  @override
  String get voiceResponseMode => 'תגובה קולית';

  @override
  String get voiceResponseModeTitle => 'מתי לקרוא תשובות';

  @override
  String get voiceResponseOff => 'כבוי';

  @override
  String get voiceResponseHeadphonesOnly => 'אוזניות בלבד';

  @override
  String get voiceResponseAlways => 'תמיד';

  @override
  String get agreeAndContinue => 'אני מסכים והמשך';

  @override
  String get startVoiceRecording => 'התחל הקלטה קולית';

  @override
  String get startCallRecording => 'התחל הקלטת שיחה';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'מצב קולי';

  @override
  String get quickActionAskOmi => 'שאל את Omi כל דבר';

  @override
  String get record => 'הקלט';

  @override
  String get stop => 'עצור';

  @override
  String get recordWithPhoneMic => 'הקלט עם מיקרופון הטלפון';

  @override
  String get recordWithPhoneMicSubtitle => 'הקלטה ותמלול עם המיקרופון של הטלפון הזה';

  @override
  String get phoneCall => 'שיחת טלפון';

  @override
  String get phoneCallSubtitle => 'הקלט שיחה עם תמלול חי';

  @override
  String get searchActionItems => 'חפש משימות';

  @override
  String get selectActionItems => 'בחירה מרובה';

  @override
  String chooseExportDestination(int count) {
    return 'ייצוא $count פריט(ים) אל…';
  }

  @override
  String get bulkExportInProgress => 'מייצא…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'יוצאו $count אל $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'יוצאו $success מתוך $total אל $platform';
  }

  @override
  String get showCompletedTasks => 'הצג הושלמו';

  @override
  String get hideCompletedTasks => 'הסתר הושלמו';

  @override
  String get selectAllTasksMenu => 'בחר הכל';

  @override
  String get connectTaskAppToExport => 'חבר אפליקציית משימות בהגדרות כדי לייצא';

  @override
  String get connectAction => 'חיבור';

  @override
  String get deselectAllTasksMenu => 'בטל בחירת הכל';

  @override
  String get bulkExportAlreadyExported => 'כל המשימות שנבחרו כבר יוצאו';

  @override
  String get bulkDeleteFailed => 'לא ניתן למחוק את המשימות. אנא נסה שוב.';

  @override
  String get deleteRecap => 'מחק סיכום';

  @override
  String get deleteRecapConfirmTitle => 'למחוק את הסיכום הזה?';

  @override
  String get deleteRecapConfirmBody => 'הסיכום הזה יוסר לצמיתות. השיחות המקוריות מאותו יום לא יושפעו.';

  @override
  String get deleteRecapAction => 'מחק';

  @override
  String get recapDeletedSnackbar => 'הסיכום נמחק';

  @override
  String get recapDeleteFailed => 'לא ניתן היה למחוק את הסיכום. נסה שוב מאוחר יותר.';

  @override
  String get syncStatusBackedUp => 'גובה';

  @override
  String get syncStatusBackingUp => 'מסנכרן…';

  @override
  String get syncStatusWaiting => 'ממתין לסנכרון';

  @override
  String get syncStatusAutoUploadOff => 'ההעלאה האוטומטית כבויה';

  @override
  String get autoUploadOffCustomStt =>
      'ההעלאה האוטומטית כבויה כי אתה משתמש בספק תמלול משלך. ״סינכרון״ שולח את ההקלטות האלה אל Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'ההעלאה האוטומטית כבויה כי ״סנכרון אוטומטי״ כבוי. ״סינכרון״ שולח את ההקלטות האלה אל Omi.';

  @override
  String get syncStatusRetrying => 'העיבוד נכשל — מנסה שוב';

  @override
  String get syncStatusFailed => 'ההעלאה נכשלה';

  @override
  String get syncStatusFileUnavailable => 'הקובץ אינו זמין';

  @override
  String get noRecordingsYet => 'אין הקלטות עדיין';

  @override
  String get syncInProgress => 'מתבצע סנכרון';

  @override
  String get syncStatusUploaded => 'הועלה · בעיבוד ב-Omi';

  @override
  String get deleteWhileProcessingTitle => 'עדיין בעיבוד';

  @override
  String get deleteWhileProcessingMessage =>
      'ההקלטה הזו כבר הועלתה ו-Omi מעבד אותה. מחיקה כאן מסירה את העותק שבטלפון. אם העיבוד ייכשל, Omi לא יוכל לנסות שוב מהטלפון הזה.';

  @override
  String get syncCardAllBackedUp => 'כל ההקלטות סונכרנו';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הקלטות מוכנות לסנכרון',
      many: '$count הקלטות מוכנות לסנכרון',
      two: '2 הקלטות מוכנות לסנכרון',
      one: 'הקלטה אחת מוכנה לסנכרון',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'בעיבוד ב-Omi…';

  @override
  String get syncCardWaitingInternet => 'ממתין לאינטרנט';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הקלטות דורשות תשומת לב',
      many: '$count הקלטות דורשות תשומת לב',
      two: '2 הקלטות דורשות תשומת לב',
      one: 'הקלטה אחת דורשת תשומת לב',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'ההקלטות מועברות מהמכשיר שלך לטלפון הזה ונשמרות מקומית, ולאחר מכן מועלות לשרת של Omi, שם הן מתומללות והופכות לשיחות.';

  @override
  String get syncStepUpload => 'סנכרון';

  @override
  String get syncStepUploadDesc => 'ההקלטה שלך נשלחת לשרת של Omi';

  @override
  String get syncStepProcess => 'תמלול';

  @override
  String get syncStepProcessDesc => 'Omi הופך את האודיו לשיחה';

  @override
  String get syncStepBackedUp => 'השיחה מוכנה';

  @override
  String get syncStepBackedUpDesc => 'תמצא אותה תחת שיחות';

  @override
  String get syncFailureFootnote => 'אם העיבוד נכשל, ההקלטה תנוסה שוב באופן אוטומטי בסנכרון הבא.';

  @override
  String get syncStatusConversationCreated => 'השיחה נוצרה';

  @override
  String get syncCardUploadingTitle => 'מעלה ל-Omi';

  @override
  String get syncCardDownloadingTitle => 'מוריד מהמכשיר שלך';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'במכשיר שלך';

  @override
  String get syncStatusDownloadingFromDevice => 'מוריד מהמכשיר שלך';

  @override
  String get noSyncedRecordingsYet => 'אין עדיין הקלטות מסונכרנות';

  @override
  String get morePaymentMethodsComingSoon => 'אמצעי תשלום נוספים בקרוב';

  @override
  String get syncProcessingBackgroundHint => 'התהליך נמשך ברקע — אפשר לצאת מהמסך הזה.';

  @override
  String get syncCardRateLimited => 'הגעת למגבלת השימוש ההוגן — הסנכרון יתחדש באופן אוטומטי';

  @override
  String get syncCardThrottlePaused => 'הסנכרון הושהה לזמן קצר — הוא יתחדש אוטומטית';

  @override
  String get syncCardBackendBusy => 'ההעלאות מושהות כרגע';

  @override
  String get syncCardPausedOnPhone => 'האודיו שלך שמור בטלפון הזה.';

  @override
  String get unableToDetermineFirmwareVersion => 'לא ניתן לקבוע את גרסת הקושחה הנוכחית';

  @override
  String get applyCodeToCurrentPlan => 'החל על התוכנית הנוכחית';

  @override
  String get monthlyProCodeOnly => 'הקוד הזה מיועד למנוי החודשי של Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'הקוד הוחל על התוכנית הנוכחית שלך.',
        'refused': 'לא ניתן להחיל קוד זה. בדוק את הקוד ואת התוכנית הנדרשת.',
        'conflict': 'הקוד כבר נוצל או שכבר יש הנחה בתוכנית שלך.',
        'rateLimited': 'יותר מדי ניסיונות. המתן ונסה שוב מאוחר יותר.',
        'other': 'לא ניתן היה להחיל את הקוד. נסה שוב.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'קוד קידום';

  @override
  String get enterPromoCode => 'הזינו קוד קידום';

  @override
  String get invalidPromotionCode => 'קוד קידום לא תקין.';

  @override
  String get backgroundModeTitle => 'מצב רקע';

  @override
  String get backgroundModeDescription => 'השאירו את ה-Omi מקליט גם כשהאפליקציה סגורה לחלוטין.';

  @override
  String get backgroundModeUnavailable =>
      'מצב רקע אינו זמין כי לא מחובר מכשיר תואם. חבר מכשיר Omi, OpenGlass או Friend Pendant כדי להשתמש בתכונה הזו.';

  @override
  String get regenerateRecap => 'צור סיכום מחדש';

  @override
  String get recapRegeneratedSnackbar => 'הסיכום נוצר מחדש';

  @override
  String get recapRegenerateFailed => 'לא ניתן ליצור מחדש את הסיכום. נסה שוב מאוחר יותר.';

  @override
  String get recapRegenerateCooldown => 'אנא המתן מספר שניות לפני יצירה מחודשת.';

  @override
  String get recapRegenerateNoConversations => 'אין שיחות לסיכום עבור היום הזה.';

  @override
  String get syncCustomSttWarningTitle => 'הסנכרון משתמש בתמלול של Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'אתה משתמש בספק תמלול משלך. סנכרון ההקלטות האלה יתמלל אותן בשרתי Omi והן ייכללו במגבלת התמלול של התוכנית שלך.';

  @override
  String get transcribeLaterTitle => 'תמלול מאוחר יותר';

  @override
  String get transcribeLaterDescription => 'הקליטו עכשיו ותמללו מתי שתרצו. עד אז האודיו נשאר בטלפון שלכם.';

  @override
  String get transcribeLaterNote =>
      'פועל עם מיקרופון הטלפון ועם מכשירי Omi ו-Limitless. האודיו נשאר בטלפון שלך עד שתבחר להעלות אותו.';

  @override
  String get transcribeLaterStorageFull =>
      'האחסון בטלפון שלך כמעט מלא, ולכן ההקלטה הושהתה. פנה מקום או העלה את ההקלטות, וההקלטה תתחדש אוטומטית.';

  @override
  String get recordingMode => 'מצב הקלטה';

  @override
  String get captureModeLater => 'מאוחר יותר';

  @override
  String get captureModeLiveDescription => 'תמלול בזמן אמת תוך כדי דיבור.';

  @override
  String get captureModeLaterDescription => 'שמרו את האודיו עכשיו ותמללו מתי שתרצו.';

  @override
  String get unmute => 'בטל השתקה';

  @override
  String get newRecording => 'הקלטה חדשה';

  @override
  String get transcribeLaterPaused => 'מושהה — האודיו אינו מוקלט';

  @override
  String get memoryThisDevice => 'המכשיר הזה';

  @override
  String get memoryThisIphone => 'ה-iPhone הזה';

  @override
  String get memoryThisPhone => 'הטלפון הזה';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'איך להשתמש ב-Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'שאלו את Omi שאלה';

  @override
  String get deviceOnboardingAskQuestionSubtitle => 'לחצו על הכפתור פעם אחת, אמרו את השאלה, ואז לחצו שוב כשתסיימו';

  @override
  String get deviceOnboardingProcessingQuestion => 'חושב…';

  @override
  String get deviceOnboardingListening => 'מאזין…';

  @override
  String get deviceOnboardingTurnOffTitle => 'כיבוי';

  @override
  String get deviceOnboardingTurnOnTitle => 'הפעלה';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'החזיקו את הכפתור למשך 3 שניות';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'לחצו על הכפתור כדי להפעיל אותו מחדש';

  @override
  String get deviceOnboardingHoldButtonHint => 'החזיקו את הכפתור בחוזקה עד שהנורית תכבה';

  @override
  String get deviceOnboardingStatusConnected => 'מחובר';

  @override
  String get deviceOnboardingStatusConnectedDone => 'מחובר!';

  @override
  String get deviceOnboardingStatusDisconnected => 'מנותק';

  @override
  String get deviceOnboardingStatusTurningOff => 'מכבה…';

  @override
  String get deviceRecordingAfterSetup => 'בסיום ההגדרה, לחצו פעמיים על כפתור Omi כדי להתחיל להקליט.';

  @override
  String get deviceRecordingAutomatic => 'תמיד פעיל';

  @override
  String get deviceRecordingAutomaticHint => 'Omi מקליט אוטומטית.';

  @override
  String get deviceRecordingChoiceFailed => 'לא הצלחנו לאשר אם Omi מקליט. בדקו את החיבור ונסו שוב.';

  @override
  String get deviceRecordingChoiceTitle => 'מתי Omi יקליט?';

  @override
  String get deviceRecordingOnDemand => 'לפי הצורך';

  @override
  String get deviceRecordingOnDemandHint =>
      'כשהטלפון מחובר, לחצו פעמיים על הכפתור של Omi כדי להתחיל או להשהות את ההקלטה.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'התאמת הקשה כפולה';

  @override
  String get deviceOnboardingEndConversation => 'סיום שיחה';

  @override
  String get deviceOnboardingEndConversationDesc => 'שומר את השיחה הזו ומתחיל שיחה חדשה';

  @override
  String get deviceOnboardingMuteUnmute => 'השתקה / ביטול השתקה';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'הפעלה או כיבוי של המיקרופון';

  @override
  String get deviceOnboardingStarConversation => 'סימון שיחה פעילה בכוכב';

  @override
  String get deviceOnboardingStarConversationDesc => 'סימון השיחה כחשובה';

  @override
  String get deviceOnboardingSingleTapHint => 'זו הייתה הקשה אחת — נסו להקיש פעמיים במהירות!';

  @override
  String get deviceOnboardingTryDoubleTap => 'נסו עכשיו! הקישו פעמיים על ה-Omi שלכם';

  @override
  String get deviceOnboardingContinue => 'המשך';

  @override
  String get deviceOnboardingFinish => 'סיום';

  @override
  String get deviceOnboardingIntroTitle => 'הכירו את ה-Omi שלכם';

  @override
  String get deviceOnboardingIntroSubtitle => 'סיור מעשי קצר.';

  @override
  String get deviceOnboardingIntroDuration => 'כ-2 דקות';

  @override
  String quoteJumpToTime(String duration) {
    return 'מעבר אל $duration';
  }

  @override
  String get quoteShowSources => 'הצגת מקורות';

  @override
  String get jumpToLatestMessage => 'קפוץ להודעה האחרונה';

  @override
  String get latest => 'האחרון';

  @override
  String get flashFirmware => 'צריבת קושחה';

  @override
  String get pendantRecordingTitle => 'מקליט על התליון';

  @override
  String get pendantRecordingNote => 'התליון שלך מקליט באופן עצמאי. ההקלטות מסתנכרנות לטלפון שלך כשהאפליקציה פתוחה.';

  @override
  String get pendantSyncingRecordings => 'מסנכרן הקלטות מהתליון שלך…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes דקות מאוחסנות';
  }

  @override
  String get pendantStorageAlmostFull => 'אחסון התליון כמעט מלא — השאר את האפליקציה פתוחה כדי לסנכרן.';

  @override
  String get connectRayBanMeta => 'חבר את Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'השתמש במשקפי Ray-Ban Meta שלך כמכשיר הלכידה של Omi עבור שיחות והקשר חזותי. Omi יפתח את אפליקציית Meta AI כדי לקשר את המשקפיים שלך.';

  @override
  String get raybanMetaOpenMetaAI => 'התחבר דרך Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'סיים את ההתחברות באפליקציית Meta AI, ואז חזור לכאן.';

  @override
  String get raybanMetaCheckAgain => 'בדוק שוב';

  @override
  String get raybanMetaAllowCamera => 'אפשר מצלמה במשקפיים';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi משתמש במצלמת המשקפיים שלך כדי להוסיף תמונות לשיחות שלך. אפשר לדלג על כך ולהשתמש בשמע בלבד.';

  @override
  String get raybanMetaSkipForNow => 'דלג לעת עתה';

  @override
  String get raybanMetaAudioOnlyTitle => 'מצב שמע בלבד של Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'גרסה זו של Omi יכולה להשתמש במיקרופון המשקפיים שלך באמצעות Bluetooth. לכידת תמונות דורשת את גרסת המפתחים של Meta עבור Omi.';

  @override
  String get raybanMetaMusicPauseNote => 'המוזיקה בטלפון שלך מושהית בזמן השימוש במיקרופון המשקפיים.';

  @override
  String get raybanMetaContinue => 'המשך';

  @override
  String get raybanMetaCapturePhoto => 'צלם תמונה';

  @override
  String get raybanMetaPhotoRequested => 'התמונה התבקשה — היא תופיע בשיחה שלך.';

  @override
  String get raybanMetaMicrophoneReady => 'המיקרופון מוכן';

  @override
  String get raybanMetaImageCaptureReady => 'לכידת תמונה מוכנה';

  @override
  String get raybanMetaImageCaptureUnavailable => 'לא זמין במצב שמע בלבד';

  @override
  String get raybanMetaCamera => 'מצלמה';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'שגיאה בהתחברות ל-Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'אחסון המכשיר';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% מלא';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used מתוך $total בשימוש';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free פנוי';
  }

  @override
  String get deviceStorageNearlyFull => 'המכשיר כמעט מלא — סנכרן כדי לפנות מקום.';

  @override
  String get phoneMicOfflineFallbackMessage => 'אין חיבור — מקליטים מקומית. התמלול יתבצע כשתחזור לרשת.';

  @override
  String get dataEncryptedBanner =>
      'הנתונים שלך מאובטחים כברירת מחדל בהצפנה חזקה, ואתה שולט באופן שבו הם נשמרים ומשמשים.';

  @override
  String get sttModelAccuracy => 'דיוק';

  @override
  String get whisperModelSizeBase => 'בסיסי';

  @override
  String get cloudTranscription => 'תמלול בענן';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'מחיקת מודל';

  @override
  String get deleteOnDeviceModelConfirm => 'למחוק את המודל הזה?';

  @override
  String get onDeviceModelDownloaded => 'הורד';

  @override
  String get sttModelFaster => 'מהיר יותר';

  @override
  String get sttFilterAuto => 'אוטומטי';

  @override
  String get sttModelHigher => 'גבוה יותר';

  @override
  String get whisperModelSizeLarge => 'גדול';

  @override
  String get sttModelLower => 'נמוך יותר';

  @override
  String get whisperModelSizeMedium => 'בינוני';

  @override
  String get onDeviceModelDeleted => 'המודל נמחק';

  @override
  String get onDeviceModelDownloadFailed => 'הורדת המודל נכשלה';

  @override
  String get onDeviceModelDownloadFailedDesc => 'הורדת מודל Whisper נכשלה. נסה שנית.';

  @override
  String get onDeviceModelDownloadSuccess => 'המודל הורד';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'מודל Whisper הורד בהצלחה';

  @override
  String get onDeviceModelSize => 'גודל המודל';

  @override
  String get sttNone => 'ללא';

  @override
  String get onDeviceTranscription => 'תמלול על המכשיר';

  @override
  String get onDeviceTranscriptionDesc => 'התמלול מעובד מקומית על המכשיר שלך';

  @override
  String get sttModelSlower => 'איטי יותר';

  @override
  String get whisperModelSizeSmall => 'קטן';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'ספק המרת דיבור לטקסט';

  @override
  String get speechToTextProviderDesc => 'בחר את השירות שישמש לתמלול';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'מהירות';

  @override
  String get whisperModelSizeTiny => 'זעיר';

  @override
  String get transcriptionLanguage => 'שפת התמלול';

  @override
  String get transcriptionLanguageDesc => 'בחר את השפה לתמלול הדיבור';

  @override
  String get whisperModel => 'מודל Whisper';

  @override
  String get whisperModelDesc => 'בחר את המודל לתמלול על המכשיר';

  @override
  String get downgradeToFreemiumTitle => 'לשנמך לתוכנית החינם?';

  @override
  String get downgradeLimitationsHeading => 'אלה המגבלות שתיתקל בהן:';

  @override
  String get downgradeLimitBattery => 'צריכת סוללה גבוהה פי 7';

  @override
  String get downgradeLimitQuality => 'איכות תמלול נמוכה ב-30%';

  @override
  String get downgradeLimitDelay => 'עיכוב של 5-7 שניות';

  @override
  String get downgradeLimitSpeakers => 'לא ניתן לזהות דוברים';

  @override
  String get downgradeAnyway => 'שנמך בכל זאת';

  @override
  String get googleCalendarNotConnected => 'Google Calendar אינו מחובר';

  @override
  String get googleCalendarConnectPrompt => 'חבר את Google Calendar כדי לקשר שיחות לאירועי יומן.';

  @override
  String linkedToEvent(String title) {
    return 'מקושר ל\"$title\"';
  }

  @override
  String get failedToLinkCalendarEvent => 'קישור אירוע היומן נכשל';

  @override
  String get thanksForYourFeedback => 'תודה על המשוב שלך!';

  @override
  String get copyMessage => 'העתקת הודעה';

  @override
  String get searchSettings => 'חיפוש בהגדרות';

  @override
  String get errorLoadingAudio => 'שגיאה בטעינת האודיו';

  @override
  String get rayBanMetaMicPickerTitle => 'בחירת המיקרופון של Ray-Ban Meta';

  @override
  String get rayBanMetaMicPickerDescription =>
      'בחרו את מיקרופון ה-Bluetooth של המשקפיים. המוזיקה מושהית בזמן ש-Omi משתמש בו.';

  @override
  String get rayBanMetaMicPickerEmpty => 'לא נמצאו מיקרופוני Bluetooth. חברו את המשקפיים בהגדרות ה-iPhone ונסו שוב.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'לא ניתן היה לטעון את מיקרופוני ה-Bluetooth. ודאו ש-Bluetooth מופעל ונסו שוב.';

  @override
  String get rayBanMetaMicPickerConnectError => 'לא ניתן היה להתחבר למיקרופון הזה. ודאו שהוא מחובר בהגדרות ה-iPhone.';

  @override
  String get syncStatusTooOld => 'ישן מדי לסנכרון — Omi לא יכול לקבל אותו';

  @override
  String get planSheetChooseYourPlan => 'בחרו את התוכנית שמתאימה לכם.';

  @override
  String get availableOnMacMobileWeb => 'זמין ב-Mac, בנייד ובאינטרנט';

  @override
  String get popularBadge => 'פופולרי';

  @override
  String get worksOnDesktop => 'עובד במחשב';

  @override
  String get noDesktopAccess => 'לא עובד במחשב';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months חודשים / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count חודשים חינם',
      one: 'חודש אחד חינם',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro => 'Omi בחינם, אבל לגרסה החינמית יש מגבלות שמשפיעות על החוויה שלכם:';

  @override
  String get downgradeLimitDelayNotRealTime => 'עיכוב של 5-7 שניות (לא בזמן אמת)';

  @override
  String get downgradeToFreemiumAction => 'מעבר לגרסה החינמית';

  @override
  String get getFreeUnlimitedAccess => 'קבלו את Omi Pro בחינם';

  @override
  String get shareDataForTraining => 'שיתוף נתונים לאימון';

  @override
  String get yourRequestUnderReview => 'הבקשה שלכם בבדיקה';

  @override
  String get accountCutoverUpdateRequiredTitle => 'נדרש עדכון';

  @override
  String get accountCutoverUpdateRequiredMessage => 'התקינו את אפליקציית Omi העדכנית כדי להמשיך לאחר העברת החשבון.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'העברה בתהליך';

  @override
  String get accountCutoverMigrationInProgressMessage => 'החשבון שלכם בהעברה. תכונות המוצר מושהות עד לסיום ההעברה.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'החשבון שלכם בתחזוקה לאחר ביטול העברה. ייתכן שנתונים חדשים יותר נותרו מבודדים.';

  @override
  String get accountCutoverOpenStore => 'פתחו חנות';

  @override
  String chatScopeAbout(String title) {
    return 'אודות: $title';
  }

  @override
  String get askAboutThisConversation => 'שאל על זה';

  @override
  String get sendRawAudioToOmi => 'שליחת שמע גולמי ל-Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'כיבוי האפשרות מפסיק את שליחת עותק השמע בזמן אמת לצד התמלול מהספק שלך. שאלות קוליות ותכונות אחרות עדיין יכולות לשלוח שמע אל Omi.';

  @override
  String get findDevice => 'איתור';

  @override
  String get diagnosticsShareFailed => 'לא ניתן היה לשתף את האבחון. נסה שוב.';

  @override
  String get appDisabledTitle => 'האפליקציה הזו מושבתת ולא ניתן להתקין אותה.';

  @override
  String get appDisabledWebhookFailures => 'נקודת הקצה שלה נכשלה 72 שעות ברציפות, ולכן המשלוחים הופסקו.';

  @override
  String get appDisabledGeneric => 'היא הושבתה על ידי Omi.';

  @override
  String get appDisabledOwnerHint => 'תקן קודם את נקודת הקצה — הפעלה מחדש בודקת שוב כל כתובת URL מוגדרת.';

  @override
  String get appReEnable => 'הפעל מחדש';

  @override
  String get appReEnableFailedTitle => 'ההפעלה מחדש נכשלה';

  @override
  String get appReEnableFailedBody => 'לא ניתן היה להפעיל מחדש את האפליקציה הזו. נסה שוב.';

  @override
  String appDisabledOn(String date) {
    return 'הושבתה בתאריך $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'השגיאה האחרונה: $error';
  }

  @override
  String get prerecordedTranscript => 'הוקלט מראש';

  @override
  String get pendantRecordingSyncBlocked =>
      'ה-Pendant עדיין מקליט, ולכן לא ניתן להעביר את השמע השמור בו. לחצו על כפתור ה-Pendant כדי לעצור את ההקלטה, ואז סנכרנו שוב.';

  @override
  String get pendantFullSyncBlocked =>
      'האחסון של ה-Pendant מלא והוא עדיין במצב הקלטה, ולכן לא ניתן להעביר את השמע השמור. לחצו על כפתור ה-Pendant כדי לעצור את ההקלטה, ולאחר מכן סנכרנו שוב.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'פרופיל הקול של $name';
  }

  @override
  String get play => 'ניגון';

  @override
  String get redo => 'הקלטה מחדש';

  @override
  String get answerWithYourVoice => 'השיבו בקולכם:';

  @override
  String get speechProfileTopicLocation => 'איפה אתם גרים?';

  @override
  String get speechProfileTopicWork => 'במה אתם עובדים?';

  @override
  String get speechProfileTopicGoal => 'מה המטרה שלכם לטווח הארוך?';

  @override
  String get transcriptionNoAudio => 'התמליל אינו מקבל שמע';

  @override
  String get tapPlusToStartRecording => 'הקישו על כפתור ההקלטה כדי להתחיל להקליט';

  @override
  String get chatBlockTask => 'משימה';

  @override
  String get chatBlockGoal => 'יעד';

  @override
  String get chatBlockConversation => 'שיחה';

  @override
  String get chatBlockMemory => 'זיכרון';

  @override
  String get chatBlockPerson => 'אדם';

  @override
  String get chatBlockUndone => 'בוטל';

  @override
  String get chatBlockUndoFailed => 'לא ניתן היה לבטל את השינוי';

  @override
  String get chatBlockQuestion => 'שאלה';

  @override
  String get chatBlockOpenInGoals => 'פתיחה ביעדים';

  @override
  String get chatBlockOpenConversation => 'פתיחת השיחה';

  @override
  String get chatBlockOpenInMemories => 'פתיחה בזיכרונות';

  @override
  String get chatBlockUnavailable => 'אינו זמין עוד';

  @override
  String get chatBlockRecommendedNextSteps => 'השלבים הבאים המומלצים';

  @override
  String get couldNotLoadMemories => 'לא ניתן לטעון את הזיכרונות';

  @override
  String get couldNotLoadKnowledgeGraph => 'לא ניתן לטעון את גרף הידע';

  @override
  String get speechToTextUnavailableDesc =>
      'המרת דיבור לטקסט אינה זמינה כרגע. בדקו את החיבור לאינטרנט ואת הגדרות זיהוי הדיבור במכשיר, ואז נסו שוב.';

  @override
  String get speechProfileEnrollmentPrompt => 'כדי ש-Omi יידע איזה קול הוא שלך — יש לדבר על כל נושא במשך כ-5 שניות.';

  @override
  String get home => 'בית';

  @override
  String get failedToUpdateBaselineStatus => 'לא ניתן לעדכן את הזיכרון הזה. נסה שוב.';

  @override
  String get unstarConversation => 'הסרת כוכב מהשיחה';

  @override
  String get moreOptions => 'אפשרויות נוספות';

  @override
  String get filterByDate => 'סינון לפי תאריך';

  @override
  String get memoryGraph => 'גרף זיכרונות';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'הקול מוכן לזיהוי',
        'saved_sample_awaiting_embedding': 'הדגימה נשמרה; עדיין נדרש עיבוד קול',
        'not_learned': 'הקול לא נלמד',
        'other': 'מצב הקול אינו ידוע',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'תייג גם דיבור מאוחר יותר של הדובר הזה';

  @override
  String get updateSummaryWithNewNames => 'עדכן את הסיכום עם השמות החדשים';

  @override
  String get syncStatusUnsupportedAudio => 'לא ניתן לקרוא את האודיו — אי אפשר לסנכרן';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'מה אפשר לעשות בשבילי?',
        'goal': 'עזור לי להגדיר מטרה',
        'activity': 'סכם את הפעילות האחרונה שלי',
        'improve': 'איך אוכל להשתפר?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'בשבוע הבא';

  @override
  String get clearSearch => 'ניקוי החיפוש';

  @override
  String get filterBySpeaker => 'סינון לפי דובר';

  @override
  String get notNow => 'לא עכשיו';

  @override
  String get discard => 'מחיקה';

  @override
  String get keepEditing => 'המשך עריכה';

  @override
  String get discardChangesTitle => 'לבטל את השינויים?';

  @override
  String get discardChangesMessage => 'השינויים שלא נשמרו יאבדו.';

  @override
  String get pause => 'השהיה';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'למחוק $count שיחות?',
      one: 'למחוק שיחה אחת?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'גם המשימות, ההקלטות והזיכרונות הקשורים יימחקו. זיכרונות שכתבת או ערכת יישמרו.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count שיחות נמחקו',
      one: 'שיחה אחת נמחקה',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count שיחות הועברו',
      one: 'שיחה אחת הועברה',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'לא ניתן היה להעביר את השיחות';

  @override
  String discardedConversationTitle(String duration) {
    return 'נמחקה מהרשימה · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'שיחות שתקליטו יופיעו כאן. הקישו על כפתור ההקלטה במסך הבית כדי להקליט את הראשונה.';

  @override
  String get conversationMap => 'מפת שיחות';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count שיחות',
      one: 'שיחה אחת',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count משימות',
      one: 'משימה אחת',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => '10 שניות אחורה';

  @override
  String get skipForward10Seconds => '10 שניות קדימה';

  @override
  String get failedToShareRecap => 'לא ניתן היה לשתף את הסיכום';

  @override
  String get captureOfflineBuffering => 'לא מקוון, שומר בזיכרון זמני';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'לא מקוון, שומר בזיכרון זמני · $minutes דק׳';
  }

  @override
  String get memoryDetailsTitle => 'זיכרון';

  @override
  String get editMemoryTitle => 'עריכת זיכרון';

  @override
  String get newMemoryTitle => 'זיכרון חדש';

  @override
  String get memoryReadOnlyHint => 'הזיכרון הזה נשמר כהיסטוריה ואי אפשר לערוך אותו.';

  @override
  String get openConversation => 'פתיחת השיחה';

  @override
  String get memoryGraphTitle => 'גרף זיכרונות';

  @override
  String get memoryReviewTitle => 'דברים שלמדתי היום';

  @override
  String get memoryReviewRight => 'נכון';

  @override
  String get memoryReviewWrong => 'שגוי';

  @override
  String get memoryReviewFix => 'תיקון';

  @override
  String get memoryReviewConfirmed => 'מאושר.';

  @override
  String get memoryReviewDropped => 'הוסר מהזיכרונות שלך.';

  @override
  String get memoryReviewUpdated => 'עודכן.';

  @override
  String get memoryReviewSaveFailed => 'השמירה נכשלה, נסו שוב';

  @override
  String get indentTask => 'הזחה פנימה';

  @override
  String get outdentTask => 'הזחה החוצה';

  @override
  String get goalDeleted => 'היעד נמחק';

  @override
  String get sharedTasksAcceptFailed => 'לא ניתן לקבל את המשימות האלה. ייתכן שכבר קיבלת את השיתוף הזה.';

  @override
  String get pausePlayback => 'השהיה';

  @override
  String get deleteSample => 'מחיקת הדגימה';

  @override
  String get deletePersonTitle => 'למחוק את האדם?';

  @override
  String get deletePersonLabel => 'מחיקת האדם';

  @override
  String get noPeopleYet => 'עדיין אין אנשים';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'למחוק $count משימות?',
      one: 'למחוק משימה אחת?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count משימות',
      one: 'משימה אחת',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'יש לך $count משימות שלא הושלמו',
      one: 'יש לך משימה אחת שלא הושלמה',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count משימות נוספו לרשימה שלך',
      one: 'משימה אחת נוספה לרשימה שלך',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'הוספת $count משימות',
      one: 'הוספת משימה אחת',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count משימות',
      one: 'משימה אחת',
    );
    return '$name שיתף/ה $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'יוצא אל $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'תאריך יעד: $date';
  }

  @override
  String get linkEvent => 'קישור אירוע';

  @override
  String get noCalendarEventsNearby => 'לא נמצאו אירועי יומן בסביבות השעה הזו.';

  @override
  String get suggestedEvent => 'מוצע';

  @override
  String get openInGoogleCalendar => 'פתיחה ביומן Google';

  @override
  String get shareWithAttendees => 'שיתוף עם המשתתפים';

  @override
  String get unlinkCalendarEvent => 'ביטול קישור לאירוע היומן';

  @override
  String meetingNotesSubject(String title) {
    return 'הערות: $title';
  }

  @override
  String get previousResult => 'התוצאה הקודמת';

  @override
  String get nextResult => 'התוצאה הבאה';

  @override
  String get playFromHere => 'הפעלה מכאן';

  @override
  String get shareConversationQuestion => 'לשתף את השיחה?';

  @override
  String get conversationTasksEmptyMessage => 'המשימות מהשיחה הזו יופיעו כאן.';

  @override
  String get noPendingTasks => 'אין משימות ממתינות';

  @override
  String nCompleted(int count) {
    return '$count הושלמו';
  }

  @override
  String get identifySpeaker => 'זיהוי דובר';

  @override
  String get couldNotLoadCheckout => 'לא ניתן היה לטעון את דף התשלום. בדקו את החיבור ונסו שוב.';

  @override
  String get phoneFreeCallLimitReached => 'הגעת למגבלת השיחות החינמיות החודשית. היא תתאפס בחודש הבא.';

  @override
  String get couldNotLoadImportHistory => 'לא ניתן לטעון את היסטוריית הייבוא';

  @override
  String get phoneCallButton => 'התקשר';

  @override
  String get searchContacts => 'חיפוש אנשי קשר';

  @override
  String get phoneContactsAccessTitle => 'אפשר גישה לאנשי קשר';

  @override
  String get phoneSelectCountryTitle => 'בחירת מדינה';

  @override
  String get phoneNoVerifiedNumbersTitle => 'אין מספרים מאומתים';

  @override
  String get phoneNoVerifiedNumbersMessage => 'אמת את המספר שלך כדי להתקשר דרך Omi.';

  @override
  String get phoneDeleteNumberFailed => 'לא ניתן למחוק את המספר';

  @override
  String get forgetDeviceConfirmTitle => 'לשכוח את המכשיר?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi יפסיק להתחבר למכשיר הזה.';

  @override
  String get deviceForgottenMessage => 'המכשיר נשכח';

  @override
  String get unpairDeviceConfirmTitle => 'לבטל את צימוד המכשיר?';

  @override
  String get rollBack => 'שחזור לגרסה קודמת';

  @override
  String dataRateKbps(String rate) {
    return '$rate קילוביט/ש׳';
  }

  @override
  String get diagnosticsExportTitle => 'אבחון התקן Omi';

  @override
  String get diagnosticsFailBadge => 'נכשל';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'חובר מחדש תוך $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}d';
  }

  @override
  String durationAgo(String duration) {
    return 'לפני $duration';
  }

  @override
  String get sttLanguageFollowsPrimary => 'עוקב אחר השפה הראשית שלך';

  @override
  String get creatorPayouts => 'תשלומים ליוצרים';

  @override
  String get sttLanguageOverride => 'עקיפה';

  @override
  String get sttUsePrimaryLanguage => 'שימוש בשפה הראשית';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'ספק זה אינו תומך ב-$language, ולכן משתמש ב-$fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'זיכרון RAM שזוהה: $ram GB. מינימום מומלץ: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'דגם שזוהה: $model (ישן מ-iPhone XS). הזיהוי במכשיר עשוי להיות איטי יותר.';
  }

  @override
  String get copyLogs => 'העתקת יומנים';

  @override
  String get openProviderDocs => 'פתיחת התיעוד';

  @override
  String get getApiKey => 'קבלת מפתח API';

  @override
  String get showApiKey => 'הצגת מפתח API';

  @override
  String get hideApiKey => 'הסתרת מפתח API';

  @override
  String removeVocabularyWord(String word) {
    return 'הסרת $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count מילים',
      one: 'מילה אחת',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'נותרו $remaining מתוך $limit שיחות חינם החודש';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'נותרו $remaining מתוך $limit שיחות חינם החודש · עד $minutes דקות כל אחת';
  }

  @override
  String get appCreators => 'יוצרי אפליקציות';

  @override
  String get homeScreen => 'מסך הבית';

  @override
  String get phoneCalls => 'שיחות טלפון';

  @override
  String get vadGate => 'שער VAD';

  @override
  String get vadGateDescription => 'מדלג על שמע שקט לפני התמלול כדי להפחית עלויות.';

  @override
  String get flashCustomFirmware => 'צריבת קושחה מותאמת';

  @override
  String get flashCustomFirmwareDescription => 'צריבת גרסאות קושחה מותאמות';

  @override
  String get selectFirmwareZip => 'בחר קובץ ZIP של קושחה';

  @override
  String get customFirmwareWarning =>
      'צריבת קושחה מותאמת עלולה להשבית את המכשיר. ודא שזו גרסת קושחה תקינה של Omi ואל תנתק במהלך העדכון.';

  @override
  String get firmwareFlashed => 'הקושחה נצרבה';

  @override
  String get deviceWillRestart => 'המכשיר יופעל מחדש.';

  @override
  String get exportFailedTryAgain => 'הייצוא נכשל. נסה שוב.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'מכשיר: $deviceName';
  }

  @override
  String get keepSubscription => 'השארת המינוי';

  @override
  String get couldNotLoadPage => 'לא ניתן לטעון את הדף. בדקו את החיבור ונסו שוב.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'שלב $current מתוך $total';
  }

  @override
  String get sharedTasksLinkExpired => 'המשימות המשותפות האלה לא נמצאו או שתוקף הקישור פג.';

  @override
  String get sharedTasksUnknownSender => 'מישהו';

  @override
  String get allow => 'אפשר';

  @override
  String get permissionAllowed => 'מאושר';

  @override
  String get permissionBlockedHint => 'כבוי בהגדרות. יש לאפשר זאת שם כדי להשתמש בזה.';

  @override
  String get useDifferentAccount => 'שימוש בחשבון אחר';

  @override
  String onboardingStepOf(int current, int total) {
    return 'שלב $current מתוך $total';
  }

  @override
  String get onboardingCompleteMessage => 'השאר את Omi פועל כמה ימים. השיחות, הזיכרונות והמשימות שלך יתחילו להתמלא.';

  @override
  String get cantFindDeviceHint => 'לא מוצאים את המכשיר? ודאו שהוא דלוק וקרוב לטלפון, ואז חפשו שוב.';

  @override
  String get scanAgain => 'חיפוש מחדש';

  @override
  String get howToPair => 'איך לבצע צימוד';

  @override
  String get contactSupportAction => 'פנייה לתמיכה';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName לא מחובר. לחצו על הכפתור שלו כדי להעיר אותו ונסו שוב.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'סוללה $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'עדכון קושחת OmiGlass';

  @override
  String get deviceConnecting => 'מתחבר…';

  @override
  String get recordOptionsTip => 'טיפ: הקישו על החץ בכפתור ההקלטה כדי להקליט שיחת טלפון.';

  @override
  String get firmwareUpdateFailedTitle => 'העדכון נכשל';

  @override
  String get firmwareUpdateFailedMessage =>
      'העדכון לא הסתיים. המכשיר עדיין עם הקושחה הנוכחית ובטוח לשימוש. השאירו אותו טעון וקרוב לטלפון ונסו שוב.';

  @override
  String get firmwareDownloadFailedMessage =>
      'לא ניתן היה להוריד את העדכון והמכשיר לא השתנה. בדקו את החיבור לאינטרנט ונסו שוב.';

  @override
  String get firmwareBatteryUnavailable => 'רמת הסוללה עדיין אינה זמינה. יש להמתין רגע ולהתחבר מחדש אם המצב נמשך.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'הסוללה על $level%. יש לטעון את המכשיר ל-30% לפחות לפני העדכון.';
  }

  @override
  String get startUpdate => 'התחלת העדכון';

  @override
  String get otaNotSupported => 'לא ניתן לעדכן את הקושחה הזו דרך Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'לא ניתן להתחבר אל $deviceName. השאירו אותו דלוק וקרוב ונסו שוב.';
  }

  @override
  String get otaUpdateUnavailable => 'העדכון הזה לא זמין כרגע. נסו שוב מאוחר יותר.';

  @override
  String get otaStarting => 'מתחיל בעדכון…';

  @override
  String get otaStartFailed => 'לא ניתן להתחיל את העדכון. בדקו את שם רשת ה-Wi-Fi והסיסמה ונסו שוב.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName מופעל מחדש עם הקושחה החדשה.';
  }

  @override
  String get otaUpdateCancelled => 'העדכון בוטל';

  @override
  String get cancelUpdate => 'ביטול העדכון';

  @override
  String get otaKeepNearby => 'במהלך העדכון השאירו את המכשיר דלוק וקרוב, ואל תסגרו את האפליקציה.';

  @override
  String get otaWifiConnecting => 'מתחבר ל-Wi-Fi…';

  @override
  String get otaWifiConnected => 'מחובר ל-Wi-Fi';

  @override
  String get otaWifiFailed => 'לא ניתן להצטרף ל-Wi-Fi. בדקו את שם הרשת והסיסמה.';

  @override
  String get otaDownloadFailed => 'הורדת הקושחה נכשלה. בדקו את חיבור ה-Wi-Fi ונסו שוב.';

  @override
  String get otaInstallFailed => 'ההתקנה נכשלה. המכשיר עדיין עם הקושחה הנוכחית.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName עודכן ויופעל מחדש מעצמו.';
  }

  @override
  String get showPassword => 'הצגת הסיסמה';

  @override
  String get hidePassword => 'הסתרת הסיסמה';

  @override
  String get appNotFoundOrRemoved => 'האפליקציה הזו כבר לא זמינה';

  @override
  String get startupFailedTitle => 'לא ניתן היה להפעיל את Omi';

  @override
  String get startupFailedMessage => 'משהו השתבש בזמן הפעלת Omi. בדוק את החיבור שלך ונסה שוב.';

  @override
  String get startupFailedConfigMessage =>
      'לגרסת ה-Omi הזו יש בעיית תצורה. זו לא בעיה במכשיר שלך. פנה לתמיכה וצרף את הפרטים שלמטה.';

  @override
  String get discardRecordingTitle => 'לבטל את ההקלטה?';

  @override
  String get discardRecordingMessage => 'דגימת הקול שלך עדיין לא נשמרה. אם תצא עכשיו, היא תימחק.';

  @override
  String get keepRecording => 'המשך הקלטה';

  @override
  String get view => 'הצג';

  @override
  String appDataAccessTitle(String appName) {
    return 'לאפשר גישה ל-$appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName יקבל את השיחות, הזיכרונות וההקלטות שלך בשרת של המפתח שלו. Omi אינה אחראית לאופן השימוש בנתונים האלה שם.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName הושבתה';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count דירוגים',
      one: 'דירוג אחד',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'צילום מסך $index מתוך $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'צ\'אט עם $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'הגדרות $appName';
  }

  @override
  String get appOptions => 'אפשרויות האפליקציה';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'הגישה תישאר עד סוף תקופת החיוב הנוכחית.';

  @override
  String get chatSendMessage => 'שליחת הודעה';

  @override
  String get chatAddAttachment => 'הוספת קובץ מצורף';

  @override
  String get removeAttachment => 'הסרת הקובץ המצורף';

  @override
  String get chatRemoveSelectedText => 'הסרת הטקסט המצוטט';

  @override
  String get chatOfflineHint => 'אין חיבור. התחבר מחדש כדי לשלוח הודעות.';

  @override
  String get chatReplyFailed => 'Omi לא הצליחה להשיב. בדוק את החיבור ונסה שוב.';

  @override
  String disableAppNamed(String appName) {
    return 'השבתת $appName';
  }

  @override
  String get whatWentWrong => 'מה השתבש?';

  @override
  String get selectAReason => 'בחר סיבה';

  @override
  String get submit => 'שליחה';

  @override
  String get feedbackReasonTooVerbose => 'ארוך מדי';

  @override
  String get feedbackReasonIncorrect => 'שגוי או מומצא';

  @override
  String get feedbackReasonNotHelpful => 'לא מועיל או לא רלוונטי';

  @override
  String get feedbackReasonIgnoredInstructions => 'לא עקב אחר ההוראות';

  @override
  String get additionalFeedbackOptional => 'משוב נוסף (אופציונלי)';

  @override
  String get helpful => 'מועיל';

  @override
  String daySummaryForDate(String date) {
    return 'סיכום יום · $date';
  }

  @override
  String get chatStarterYesterday => 'מה עשיתי אתמול?';

  @override
  String get chatStarterDoDifferently => 'מה אני יכול לעשות אחרת היום?';

  @override
  String get chatStarterTeachMe => 'תוכל ללמד אותי משהו חדש?';

  @override
  String get thinking => 'חושב';

  @override
  String get couldNotLoadWhatsNew => 'לא ניתן לטעון את החידושים';

  @override
  String get githubRepositoryUrl => 'כתובת מאגר GitHub';

  @override
  String get githubRepositoryUrlHint => 'קישור למאגר קוד המקור של האפליקציה';

  @override
  String get triggerEvents => 'אירועי הפעלה';

  @override
  String get noAppsInCategoryYet => 'אין עדיין אפליקציות בקטגוריה הזו';

  @override
  String get scopes => 'הרשאות';

  @override
  String get aiAppGeneratorBannerTitle => 'בנו אפליקציה עם AI בהקשה אחת';

  @override
  String get refreshManifest => 'רענון המניפסט';

  @override
  String versionLabel(String version) {
    return 'גרסה $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ משתמשים';
  }

  @override
  String get discovery => 'תגלית';

  @override
  String get chatBlockShowMore => 'הצג עוד';

  @override
  String get chatBlockShowLess => 'הצג פחות';

  @override
  String get triggerEvent => 'אירוע מפעיל';

  @override
  String get webhookUrl => 'כתובת ה-Webhook';

  @override
  String get appHomeUrl => 'כתובת דף הבית של האפליקציה';

  @override
  String get authUrl => 'כתובת האימות';

  @override
  String get setupCompletedUrl => 'כתובת השלמת ההגדרה';

  @override
  String get chatToolsManifestUrl => 'כתובת מניפסט כלי הצ׳אט';

  @override
  String get invalidWebhookUrlError => 'יש להזין כתובת Webhook תקינה';

  @override
  String get githubRepositoryUrlRequired => 'נדרשת כתובת מאגר GitHub';

  @override
  String get removeScreenshot => 'הסרת צילום המסך';

  @override
  String get addScreenshot => 'הוספת צילום מסך';

  @override
  String get aiGenRegenerateIcon => 'יצירת הסמל מחדש';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count אפליקציות',
      one: 'אפליקציה אחת',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'צור תיאור';

  @override
  String get selectImageFileTitle => 'בחר קובץ תמונה';

  @override
  String get selectThumbnailImageTitle => 'בחר תמונה ממוזערת';

  @override
  String get appIdNotFoundError => 'מזהה האפליקציה לא נמצא';

  @override
  String get manifestRefreshedSuccess => 'המניפסט רוענן בהצלחה';

  @override
  String get manifestRefreshFailed => 'רענון המניפסט נכשל';

  @override
  String get captureRecordingsSheetTitle => 'הקלטות של השיחה הזו';

  @override
  String get captureRecordingSeparate => 'הפרד…';

  @override
  String get captureRecordingSeparateTitle => 'להפריד את ההקלטה הזו?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording יוצג כשיחה נפרדת ולא יקובץ שוב עם האירוע הזה.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'הפרד';

  @override
  String get captureRecordingSeparateFailed => 'ההפרדה נכשלה. נסה שוב.';

  @override
  String get captureRecordingOpenFailed => 'לא ניתן לפתוח את ההקלטה הזו.';

  @override
  String get captureRecordingViewing => 'אתה צופה בהקלטה הזו';

  @override
  String captureRecordedBy(String devices) {
    return 'הוקלט על ידי $devices';
  }

  @override
  String get captureSourceDesktop => 'מחשב';

  @override
  String get renameConversation => 'שנה שם';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הקלטות',
      one: 'הקלטה אחת',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'תליון';

  @override
  String get conversationDeveloperTools => 'כלי מפתחים בשיחות';

  @override
  String get conversationDeveloperToolsDescription => 'הצגת „העתקת מזהה שיחה“ ו„בדיקת הנחיה“ בתפריט השיחה';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count נוספים',
      many: '$count נוספים',
      few: '$count נוספים',
      one: '1 נוסף',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'הקלטה ותמלול';

  @override
  String get notificationsAndDisplay => 'התראות ותצוגה';

  @override
  String get helpAndAbout => 'עזרה ואודות';

  @override
  String get speakerTagPromptTitle => 'עזרו ל-Omi לזהות קולות';

  @override
  String get speakerTagPromptIsThisYou => 'זה היה הקול שלך?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'זה $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'מי זה?';

  @override
  String get speakerTagPromptThatsMe => 'זה אני';

  @override
  String get speakerTagPromptNotMe => 'לא אני';

  @override
  String get speakerTagPromptSomeoneNew => 'מישהו חדש';

  @override
  String get speakerTagPromptDontKnow => 'מישהו שאני לא מכיר';

  @override
  String get speakerTagPromptNotSure => 'לא בטוח';

  @override
  String get speakerTagPromptPlayClip => 'הפעלת הקטע';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'לזכור את הקולות של אנשים שתתנו להם שם';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi שומר דגימת קול קצרה כדי לזהות אותם בפעם הבאה. אפשר לשנות זאת בכל עת בהגדרות.';

  @override
  String get speakerTagPromptThanks => 'תודה! Omi ישתפר בזיהוי קולות.';

  @override
  String get speakerTagPromptNameHint => 'השם שלו/שלה';

  @override
  String get speakerTagPromptClipUnavailable => 'לא ניתן להפעיל את הקטע';

  @override
  String get speakerTagPromptAnswerFailed => 'לא ניתן לשמור. נסו שוב.';

  @override
  String get voiceSettingsAskToTag => 'בקשו ממני לתייג קולות';

  @override
  String get voiceSettingsAskToTagSubtitle => 'מדי פעם Omi ישאל מי דיבר בשיחות האחרונות שלכם';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'כשאתם נותנים שם למישהו, Omi שומר דגימת קול קצרה כדי לזהות אותו בפעם הבאה';

  @override
  String get leaveBlank => 'השאר ריק';

  @override
  String get mcpOAuthSetup =>
      'ב-claude.ai הוסף מחבר מותאם אישית והדבק את כתובת השרת. אם Claude מבקש Client ID מתקדם של OAuth, השתמש בערך שלמטה והשאיר את הסוד ריק — לעולם אל תשתמש במפתח ה-API של MCP שלך כסוד OAuth.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'הוסף ל-~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'ב-Claude Desktop → Settings → Connectors הוסף מחבר מותאם אישית והדבק את כתובת השרת. אם Claude מבקש Client ID מתקדם של OAuth, השתמש בערך שלמטה והשאיר את הסוד ריק — לעולם אל תשתמש במפתח ה-API של MCP שלך כסוד OAuth.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'התמלילים אינם זמינים, ההקלטה ממשיכה במכשיר ותעובד מאוחר יותר';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'תמלילים ממתינים $pending/$total';
  }

  @override
  String get captureSourceCall => 'שיחה';

  @override
  String get captureSourcePhoneMic => 'מיקרופון הטלפון';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'המשך';

  @override
  String get finish => 'סיום';

  @override
  String get pendantPausedResumesWhenYouFinish => 'התליון מושהה · ימשיך כשתסיימו';

  @override
  String get pendantIsListeningTitle => 'התליון שלכם מאזין';

  @override
  String get oneSourceAtATime => 'Omi מקליט ממקור אחד בכל פעם.';

  @override
  String get recordWithPhoneInstead => 'הקלטה בטלפון במקום';

  @override
  String get pendantPausesUntilYouFinish => 'התליון מושהה עד שתסיימו';

  @override
  String get pendantPausesDuringCall => 'התליון מושהה במהלך השיחה';

  @override
  String get keepUsingPendant => 'המשך עם התליון';

  @override
  String get recordWith => 'הקלטה באמצעות';

  @override
  String get moreWaysToRecord => 'דרכים נוספות להקליט';

  @override
  String get openCall => 'פתיחת השיחה';

  @override
  String get captureRecoveryBannerTitle => 'Omi לא שולח שמע';

  @override
  String get phoneRecordingBlockedByPendantBatch => 'עצרו את Transcribe Later בקולייה לפני ההקלטה בטלפון.';

  @override
  String get captureNotTranscribing => 'אין תמלול';

  @override
  String get captureAudioSavedTranscribesLater => 'השמע נשמר, יתומלל מאוחר יותר';

  @override
  String get captureBannerTryReconnect => 'נסה להתחבר מחדש';

  @override
  String get captureBannerRetrySync => 'נסה שוב לסנכרן';

  @override
  String get captureWedgeBleExplanation =>
      'חיבור ה-Bluetooth ל-Omi שלך נקטע, לכן השמע לא מגיע לאפליקציה. Omi ממשיך להקליט במכשיר ויסתנכרן ברגע שהחיבור יחזור. ניסיון חוזר מחבר מחדש את הקישור; אם זה ממשיך להיכשל, בדוק את המכשיר בהגדרות > מכשיר.';

  @override
  String get captureConnecting => 'מתחבר…';

  @override
  String get captureNoAudioDetail => 'התליון מחובר, אבל שמע לא מגיע לטלפון שלך';

  @override
  String get captureIngressNeedsReconnect => 'האודיו לא מגיע לאפליקציה — חבר מחדש את ה-Omi';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'האפליקציה כבר לא מצליחה לקבל אודיו ממכשיר ה-Omi ולא הצליחה לשחזר את החיבור אוטומטית. נתק וחבר מחדש את המכשיר — מהגדרות המכשיר או על ידי כיבוי והדלקה. אודיו שנשמר במכשיר יסונכרן מאוחר יותר.';

  @override
  String get captureStillRecording => 'עדיין מקליט';

  @override
  String get captureMicInUseElsewhere => 'המיקרופון בשימוש של אפליקציה אחרת';

  @override
  String get captureMicInterruptedDetail =>
      'שיחה או אפליקציה אחרת תפסו את המיקרופון, ולכן Omi לא שומע כרגע. Omi ימשיך מעצמו כשהמיקרופון יתפנה. כל מה שהוקלט עד עכשיו שמור.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'אין גישה לשירות המרת הדיבור לטקסט המותאם שלך. Omi שומר את השמע בטלפון הזה וישלח אותו כשהשירות יחזור. שום דבר לא הולך לאיבוד.';

  @override
  String get captureStarting => 'מתחיל…';

  @override
  String get capturePhoneStorageFull => 'אחסון הטלפון מלא';

  @override
  String get captureStorageAlmostFull => 'האחסון כמעט מלא';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name ואחרים';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'האזינו לתשובות של Omi';

  @override
  String get deviceOnboardingVoiceReplySample => 'הבנתי. הפגישה הבאה שלך מתחילה בעוד עשרים דקות.';

  @override
  String get deviceOnboardingAllSetTitle => 'הכול מוכן';

  @override
  String get deviceOnboardingAllSetSubtitle => 'יש להקיש על שורה כדי לבדוק או לשנות אותה.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'כאשר אתה שואל באמצעות הכפתור, Omi יכול לקרוא את התשובה שלו בקול רם.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'שמע את תשובתך האחרונה';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'מנגן את התשובה האחרונה שלך...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'דרך $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'דרך הרמקול של הטלפון';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'דרך פלט האודיו הנוכחי';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'התשובות נשארות על המסך. שום דבר לא נאמר.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'פרטי. מדבר רק דרך AirPods, Bluetooth או אוזניות קוויות.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription => 'משתמש ברמקול הטלפון כאשר אין אוזניות מחוברות.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi ישתוק. התשובות עדיין מופיעות באפליקציה.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device מחובר. Omi ידבר כאן.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected => 'לא מחוברות אוזניות. Omi נשאר שקט עד שתחבר כמה.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'מנגן דרך $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'מתנגן בקול רם דרך רמקול הטלפון.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'אתה יכול לשנות זאת בכל עת בטלפון $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'הפעל מחדש את הסיור הזה בכל עת ב-$settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'אוזניות';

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
  String get usageMinutes => 'דקות';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'משימות';

  @override
  String get usageMonth => 'חודש זה';

  @override
  String get usageYear => 'השנה';

  @override
  String get usageAll => 'כל הזמן';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'מראה';

  @override
  String get appearanceSystem => 'מערכת';

  @override
  String get appearanceLight => 'בהיר';

  @override
  String get appearanceDark => 'כהה';

  @override
  String get chatDiscardRecording => 'מחיקה';

  @override
  String get voiceQuestionNoSpeech => 'לא הבנתי — נסה שוב';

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
  String get searchPeople => 'חיפוש אנשים';

  @override
  String addQueryAsNewPerson(String query) {
    return 'הוספת \"$query\" כאדם חדש';
  }

  @override
  String showAllPeople(int count) {
    return 'הצג את כל האנשים ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'היי $name, שאל כל דבר';
  }

  @override
  String get activity => 'פעילות';

  @override
  String get places => 'מקומות';

  @override
  String get recaps => 'סיכומים';

  @override
  String get recent => 'אחרונים';

  @override
  String get searchPartialFailure => 'לא ניתן היה לטעון חלק מהתוצאות';

  @override
  String get peopleSearchPlaceholder => 'חיפוש אנשים';

  @override
  String get peopleNotHeardYet => 'עוד לא נשמע';

  @override
  String get peopleRecent => 'אחרונים';

  @override
  String get deletePeopleMessage =>
      'פעולה זו מסירה את דגימות הקול שלהם ואי אפשר לבטל אותה. הדברים שאמרו בשיחות קודמות יהפכו לדוברים ללא שם.';

  @override
  String get personTalkTime => 'זמן דיבור';

  @override
  String get personLastHeard => 'נשמע לאחרונה';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'למחוק אנשים: $count?',
      one: 'למחוק אדם אחד?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'חסר קול';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count אנשים',
      one: 'אדם אחד',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'אין אנשים תואמים';

  @override
  String get deselectAll => 'בטל בחירת הכל';

  @override
  String get voiceRecognitionSettings => 'זיהוי קול';

  @override
  String get greetingMorning => 'בוקר טוב';

  @override
  String get greetingAfternoon => 'צהריים טובים';

  @override
  String get greetingEvening => 'ערב טוב';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'מה תרצה לדעת?';

  @override
  String get askSuggestDecide => 'מה החלטתי היום?';

  @override
  String get askSuggestOwe => 'מה אני עדיין חייב לאנשים?';

  @override
  String get askSuggestNotice => 'מה Omi שם לב?';

  @override
  String get pastChats => 'צ\'אטים קודמים';

  @override
  String get newChat => 'צ\'אט חדש';

  @override
  String get startFresh => 'להתחיל מחדש';

  @override
  String get noPastChats => 'הצ\'אטים שלכם עם Omi יופיעו כאן.';

  @override
  String get deleteChatQuestion => 'למחוק את הצ\'אט הזה?';

  @override
  String get deleteChatMessage => 'הוא ייעלם מהצ\'אטים הקודמים לתמיד.';

  @override
  String get deleteChat => 'מחיקת הצ\'אט';

  @override
  String get appsAskWith => 'לשאול את Omi עם';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count שיחות היום.',
      one: 'שיחה אחת היום.',
      zero: 'אין שיחות היום.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'מה היה על המסך';

  @override
  String get meetingScreenshotFallbackCaption => 'צילום מסך מהפגישה הזו';

  @override
  String get deleteMeetingScreenshotTitle => 'למחוק את צילום המסך?';

  @override
  String get deleteMeetingScreenshotMessage => 'צילום המסך יוסר מהסיכום של הפגישה הזו. לא ניתן לבטל פעולה זו.';

  @override
  String get conversationSummaryFailed => 'יצירת הסיכום נכשלה';

  @override
  String get reconnectionsRecent => 'חיבורים מחדש (7 הימים האחרונים)';

  @override
  String get failedConnections => 'חיבורים שנכשלו';

  @override
  String get failedConnectionsRecent => 'חיבורים שנכשלו (7 הימים האחרונים)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count מאז ההתאמה';
  }

  @override
  String get peopleFilterLowConfidence => 'ביטחון נמוך';

  @override
  String get peopleFilterPinned => 'מוצמדים';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count מוצמדים',
      one: '1 מוצמד',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'מאושר';

  @override
  String get confidenceLikely => 'סביר';

  @override
  String get confidenceUnverified => 'לא מאומת';

  @override
  String confidenceMeterLabel(String level) {
    return 'רמת ביטחון: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'תייגת $count פעמים',
      one: 'תייגת פעם אחת',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'נבחר ב-$count הצעות',
      one: 'נבחר בהצעה אחת',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'אישרת $count תיוגים אוטומטיים',
      one: 'אישרת תיוג אוטומטי אחד',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'תויג אוטומטית, עדיין לא אושר';

  @override
  String get confidenceReasonNeverConfirmed => 'מעולם לא אושר';

  @override
  String get confidenceReasonCorrected => 'תיקנת את ההתאמה שלו';

  @override
  String get confidenceReasonVoiceReady => 'הקול נשמר';

  @override
  String get confidenceReasonNeedsVoice => 'עדיין אין דגימת קול';

  @override
  String get confidenceReasonNotHeard => 'עוד לא נשמע';

  @override
  String get confidenceSheetTitle => 'רמת ביטחון';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi מזהה את הקול של $name, ואישרת אותו.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi בדרך כלל מזהה את הקול של $name, אבל אישרת אותו רק כמה פעמים.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'עדיין לא תייגת או אישרת את $name, לכן Omi לא בטוח שהוא מכיר את הקול שלו.';
  }

  @override
  String get confidenceEvidenceHeader => 'ראיות';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'תויג על ידך ב-$count שיחות',
      one: 'תויג על ידך בשיחה אחת',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'כן ב-$count הצעות',
      one: 'כן בהצעה אחת',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'נבחר ב-$count הצעות',
      one: 'נבחר בהצעה אחת',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'אישרת $count תיוגים אוטומטיים',
      one: 'אישרת תיוג אוטומטי אחד',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'שינית $count תיוגים אוטומטיים למישהו אחר',
      one: 'שינית תיוג אוטומטי אחד למישהו אחר',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count תיוגים אוטומטיים עדיין לא אושרו',
      one: 'תיוג אוטומטי אחד עדיין לא אושר',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'דגימת קול מוכנה';

  @override
  String get evidenceNoVoice => 'עדיין אין דגימת קול';

  @override
  String get evidenceNotHeard => 'עוד לא נשמע בשיחה';

  @override
  String get evidenceNothing => 'עדיין לא תייגת ולא אישרת את האדם הזה';

  @override
  String get effectCountsALot => 'עוזר מאוד';

  @override
  String get effectCounts => 'עוזר';

  @override
  String get effectCountsALittle => 'עוזר מעט';

  @override
  String get effectBarelyCounts => 'כמעט לא עוזר';

  @override
  String get effectCountsAgainst => 'מזיק';

  @override
  String get effectNeeded => 'נדרש כדי להיות מאושר';

  @override
  String get confidenceToReachConfirmed => 'כדי להגיע למאושר';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi צריך גם דגימת קול של $name. תייג אותו כשהאפשרות \"זכירת קולות\" פעילה.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name: מאושר. אין צורך לעשות שום דבר נוסף.';
  }

  @override
  String get confidenceFootnote =>
      'התיוגים והאישורים שלך הם החשובים ביותר. תיוגים אוטומטיים לא נחשבים הרבה עד שתאשר אותם.';

  @override
  String get personWhyConfidence => 'למה?';

  @override
  String pinPersonTitle(String name) {
    return 'הצמדת $name';
  }

  @override
  String get pinAction => 'הצמד';

  @override
  String get unpinAction => 'בטל הצמדה';

  @override
  String personPinnedToast(String name) {
    return 'הוצמד: $name';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'הצמדה הוסרה: $name';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'למה $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'למחוק את $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name מוצמד. דגימות הקול שלו יימחקו, Omi יפסיק לזהות אותו, ובתמלולים קודמים הוא יופיע כדובר ללא שם. אי אפשר לבטל פעולה זו.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'מחק את $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count אנשים ש-Omi לא בטוח לגביהם',
      one: 'אדם אחד ש-Omi לא בטוח לגביו',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'ברובם שמות ששמעו לא נכון. עבור עליהם ומחק את אלה שאינם אמיתיים.';

  @override
  String get reviewAction => 'סקירה';

  @override
  String get cleanUpTitle => 'ניקוי';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi לא בטוח לגבי $count האנשים האלה. רובם שמות ששמעו לא נכון בתמלולים. בטל את הסימון של מי שאתה רוצה לשמור.',
      one: 'Omi לא בטוח לגבי האדם הזה. בטל את הסימון כדי לשמור אותו.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'אנשים מוצמדים לעולם לא נכללים בניקוי.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'מחק $count אנשים',
      one: 'מחק אדם אחד',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count אנשים נמחקו',
      one: 'אדם אחד נמחק',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'אין מה לנקות';

  @override
  String get cleanUpNothingMessage => 'כרגע Omi בטוח לגבי כולם.';

  @override
  String get selectAllSkipsPinned => '\"בחר הכול\" מדלג על אנשים מוצמדים. מחק אותם אחד־אחד מהדף שלהם.';

  @override
  String get pinnedNotSelectable => 'מוצמד, לא ניתן לבחירה';

  @override
  String get ignoredVoicesTitle => 'קולות שהתעלמו מהם';

  @override
  String get ignoredVoicesSubtitle => 'טלוויזיה, פודקאסטים וקולות אחרים שסימנת \"לא אדם\"';

  @override
  String get ignoredVoicesEmpty => 'אין קולות שהתעלמו מהם';

  @override
  String get restoreAction => 'שחזור';

  @override
  String get voiceRestoredToast => 'ייתכן ש-Omi ישאל שוב על הקול הזה';

  @override
  String get speakerTagPromptSomeoneElse => 'מישהו אחר…';

  @override
  String get speakerTagPromptNotAPerson => 'לא אדם';

  @override
  String get speakerTagPromptNotSureAction => 'לא בטוח';

  @override
  String get speakerTagPromptThatsMeAction => 'זה אני';

  @override
  String get speakerTagPromptClosestVoices => 'הקולות הקרובים ביותר';

  @override
  String get speakerTagPromptRecentPeople => 'אנשים שדיברת איתם לאחרונה';

  @override
  String get voiceMatchClose => 'התאמה קרובה';

  @override
  String get voiceMatchPossible => 'התאמה אפשרית';

  @override
  String get voiceMatchWeak => 'התאמה חלשה';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'התאמת קול: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'התשובה שלך עוזרת ל-Omi לזהות את הקול הזה בפעם הבאה.';

  @override
  String get speakerTagPromptHintOwner => 'התשובה שלך מתייגת רק את הקטע שהושמע.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'נשמר בשם $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'נשמר כקול שלך';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi לא ישאל שוב על הקול הזה';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'תויג כ-$name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'תויג כקול שלך';

  @override
  String get speakerTagPromptNotAPersonToast => 'סומן כ\"לא אדם\"';

  @override
  String get speakerTagPromptRejectedToast => 'התיוג הוסר';

  @override
  String get whoIsItTitle => 'מי זה?';

  @override
  String get newPersonEllipsis => 'אדם חדש…';

  @override
  String addNamedPersonAction(String name) {
    return 'הוסף “$name”';
  }

  @override
  String get everyoneHeader => 'כולם';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'חל על כל השורות של דובר זה';

  @override
  String get collapseAction => 'כווץ';

  @override
  String get speakerTagPromptNotMeAction => 'לא אני';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'תייגו אותם בעוד $count שיחות.',
      one: 'תייגו אותם בעוד שיחה 1.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'הפעילו את Omi בקיצורי דרך ← Siri. אמרו “$askPhrase” או “$questionPhrase” ואז שאלו את השאלה.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' ואפשר גם לומר “$searchPhrase for what I did today”.';
  }

  @override
  String get updateOmi => 'עדכון Omi';

  @override
  String updateVersionReady(String version) {
    return 'גרסה $version מוכנה';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version מוכן';
  }

  @override
  String get updateAvailableTitle => 'יש עדכון זמין';

  @override
  String get updateAvailableMessage => 'גרסה חדשה של Omi מוכנה, עם תיקונים ושיפורים.';

  @override
  String get updateRequiredTitle => 'נדרש עדכון';

  @override
  String get updateRequiredMessage => 'הגרסה הזו של Omi כבר לא נתמכת. יש לעדכן כדי להמשיך להקליט ולסנכרן.';

  @override
  String get exportingAllData => 'מייצא את הנתונים שלך… השאירו את Omi פתוח; חשבונות גדולים עשויים לקחת מספר דקות.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count דוברים',
      one: 'דובר אחד',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'הסרה אוטומטית של עותקים מסונכרנים';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'עותקים מסונכרנים נמחקים לאחר $days ימים';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'מוחק עותקים מקומיים $days ימים לאחר הסנכרון. עותקי הענן נשמרים.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'סומנו $count שורות',
      one: 'סומנה שורה אחת',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'הקול נלמד',
        'pending': 'לומד את הקול…',
        'disabled': 'שמירת קול כבויה',
        'other': 'הקול עדיין לא נלמד',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi יזהה את $name בפעם הבאה.',
        'pending': 'זה לוקח כמה שניות.',
        'disabled': 'הפעילו שמירת קולות בהגדרות כדי ש-Omi יוכל לזהות את $name.',
        'other': 'Omi צריך עוד דיבור ברור של $name וימשיך לנסות.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'נמצא ב-$count שיחות קודמות',
      one: 'נמצא בשיחה קודמת אחת',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'סביר',
        'soundsLike': 'נשמע כמו $name',
        'notPerson': 'לא $name',
        'alsoTitle': 'האם זה גם $name?',
        'alsoBody': 'Omi מצא את אותו קול בשיחות קודמות.',
        'confirmed': 'אישרת את התווית הזו',
        'other': 'סקירה',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration מהקול הזה';
  }

  @override
  String get findDeviceNoneTitle => 'לא הצלחנו למצוא את ה-Omi שלכם';

  @override
  String get findDeviceNoneMessage => 'הפעילו אותו והחזיקו אותו ליד הטלפון.';

  @override
  String get startupFailedDetails => 'פרטים';

  @override
  String get couldNotLoadApiKeys => 'לא ניתן לטעון את מפתחות ה-API.';

  @override
  String get speakerTagPromptNoAction => 'לא…';

  @override
  String get diagnosticsRightNow => 'כרגע';

  @override
  String get diagnosticsLast7Days => '7 הימים האחרונים';

  @override
  String get diagnosticsConnectedFor => 'מחובר במשך';

  @override
  String get diagnosticsVerdictReconnects => 'מתחבר מחדש מעצמו';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'ניתוקים קצרים, חוזר תוך כ־$duration בכל פעם';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'אין ניתוקים השבוע';

  @override
  String get diagnosticsVerdictTrouble => 'יש בעיה בהתחברות';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'חיבורים שנכשלו ב־24 השעות האחרונות: $count';
  }

  @override
  String get diagnosticsDrops => 'ניתוקים';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'בערך $count בשעה';
  }

  @override
  String get diagnosticsLongestGap => 'הפער הארוך ביותר';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'מאז ההתאמה: $drops חיבורים מחדש, $failed חיבורים שנכשלו.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return '$duration אחרונות';
  }

  @override
  String get chatReplyOffline => 'לא ניתן להתחבר. בדוק את החיבור שלך ונסה שוב.';

  @override
  String get chatReplyServerError => 'משהו השתבש אצלנו. נסה שוב.';

  @override
  String get chatReplyTimeout => 'התשובה ארכה יותר מדי זמן. נסה שוב.';

  @override
  String get chatReplyNotSignedIn => 'לא התחברת. התחבר ונסה שוב.';

  @override
  String get chatAppsLoadFailed => 'לא ניתן לטעון את אפליקציות הצ\'אט. נסה שוב.';

  @override
  String get assistantVoiceSettingsTitle => 'קול';

  @override
  String get assistantVoice => 'קול העוזר';

  @override
  String get voiceSharedAcrossDevices => 'בחירת הקול שלך משותפת בין הנייד לשולחן העבודה.';

  @override
  String get readChatRepliesAloud => 'קריאת תשובות צ\'אט בקול';

  @override
  String get readChatRepliesAloudDescription => 'מדבר רק כאשר \"תגובה קולית\" מאפשרת זאת.';

  @override
  String get voicePreviewSample => 'היי, אני Omi. זה הקול שלי.';

  @override
  String get peopleStatsIncomplete => 'הספירות עשויות להיות חלקיות.';

  @override
  String get previousDay => 'היום הקודם';

  @override
  String get nextDay => 'היום הבא';

  @override
  String noTasksOnDate(Object date) {
    return 'אין משימות ב$date';
  }

  @override
  String get reprocessingConversationProgress => 'מעבד מחדש את השיחה…';

  @override
  String get conversationReprocessed => 'השיחה עודכנה';

  @override
  String get loadingTranscript => 'טוען תמליל…';

  @override
  String get transcriptLoadFailed => 'לא ניתן לטעון את התמליל.';

  @override
  String get processingConversationProgress => 'מעבד את השיחה…';

  @override
  String get conversationProcessingFailedMessage => 'לא ניתן היה לעבד את השיחה הזו.';

  @override
  String get waitForReprocessing => 'המתן לסיום העיבוד מחדש.';

  @override
  String get unnamedSpeakerLabel => 'דובר';

  @override
  String get unresolvedSpeakersNotice => 'תוויות הדוברים עשויות לא להתאים בין ההקלטות בשיחה הזו.';

  @override
  String get unresolvedSpeakersTitle => 'על תוויות הדוברים';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi לא הצליח להבדיל בין הקולות האחרים בין ההקלטות. הקשו על תווית דובר כדי לתת שם למי שמדבר.';

  @override
  String get nameSpeakerTitle => 'תן שם לדובר';

  @override
  String get playbackPreparingAudio => 'מכין אודיו…';

  @override
  String get playbackBackToCurrent => 'חזרה לנוכחי';

  @override
  String get playbackAudioUnavailable => 'האודיו לא זמין';

  @override
  String get playbackAudioLoadFailed => 'לא ניתן לטעון את האודיו';

  @override
  String get playbackAudioNetworkFailed => 'בדקו את החיבור';

  @override
  String get dismiss => 'סגירה';

  @override
  String get showOnLockScreen => 'הצגה במסך הנעילה';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'החשבון הזה נמחק כעת. היכנסו עם חשבון אחר, או המתינו כמה דקות ונסו שוב.';

  @override
  String get onboardingSetupTitle => 'מגדירים את ה-Omi שלך';

  @override
  String get onboardingSetupSubtitle => 'תנו ל-Omi רגע להתאים את עצמו אליכם';

  @override
  String get onboardingSetupStepWorkspace => 'מכינים את סביבת העבודה שלך';

  @override
  String get onboardingSetupStepLanguage => 'מכוונים את התמלול לשפה שלך';

  @override
  String get onboardingSetupStepMemory => 'מגדירים את הזיכרון שלך';

  @override
  String get onboardingSetupStepDevices => 'מחברים את המכשירים שלך';

  @override
  String get onboardingSetupStepPersonalize => 'מתאימים אישית את החוויה שלך';

  @override
  String get onboardingRatingPromptTitle => 'נהנים מ-Omi?';

  @override
  String get onboardingRatingPromptYes => 'כן';

  @override
  String get onboardingRatingPromptNo => 'לא';

  @override
  String get partialRecording => 'הקלטה חלקית';

  @override
  String get importTranscriptFiles => 'קובצי תמלול';

  @override
  String get importTranscriptFilesDescription => 'בחר תמלולים בפורמט SRT, VTT או TXT, או קובץ ZIP שמכיל אותם';

  @override
  String get importTooManyAttempts => 'יותר מדי ייבואים כרגע. נסו שוב מאוחר יותר.';

  @override
  String get importFileTooLarge => 'הקובץ גדול מדי לייבוא.';

  @override
  String get importUnsupportedFileType => 'לא ניתן לייבא סוג קובץ זה.';

  @override
  String get reviewTitle => 'סקירה';

  @override
  String get reviewEntryTitle => 'שאלות בשבילך';

  @override
  String reviewRemaining(int count) {
    return 'נשארו $count';
  }

  @override
  String get reviewQuestionSpeaker => 'מי אמר את זה?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'אותו אדם כמו “$name”?';
  }

  @override
  String get reviewSpellingContext => 'הקשר השיחה';

  @override
  String get reviewQuestionSpelling => 'איך זה נכתב?';

  @override
  String get reviewPlayClip => 'הפעל קטע';

  @override
  String get reviewStopClip => 'עצור קטע';

  @override
  String get reviewOpenDetailsHint => 'פותח פרטים';

  @override
  String get reviewAnswerMe => 'אני';

  @override
  String get reviewAnswerOther => 'אחר';

  @override
  String get reviewAddTask => 'הוסף משימה';

  @override
  String get reviewAnswerFailed => 'לא ניתן היה לשמור את התשובה. נסה שוב.';

  @override
  String reviewAnswersConversations(int count) {
    return 'התשובה הזו מסמנת $count שיחות';
  }

  @override
  String get reviewUnknownSpeaker => 'דובר לא מזוהה';

  @override
  String get reviewNewPersonName => 'השם שלו';

  @override
  String get reviewSomeoneElse => 'מישהו אחר…';

  @override
  String get reviewConfirm => 'אשר';

  @override
  String reviewConfirmPerson(String name) {
    return 'אשר את $name';
  }

  @override
  String get reviewNotSure => 'לא בטוח';

  @override
  String get reviewOpenConversation => 'שיחה';

  @override
  String get reviewTaskField => 'משימה';

  @override
  String get reviewDue => 'תאריך יעד';

  @override
  String get reviewNoDate => 'ללא';

  @override
  String get reviewProject => 'פרויקט';

  @override
  String get reviewReasonAlreadyDone => 'כבר בוצע';

  @override
  String get reviewReasonNotMine => 'לא שלי';

  @override
  String get reviewReasonNotUseful => 'לא שימושי';

  @override
  String get reviewYesMerge => 'כן, מזג';

  @override
  String reviewConversationCount(int count) {
    return 'שיחות: $count';
  }

  @override
  String get reviewSpellingCustom => 'הקלד';

  @override
  String get reviewLoadFailed => 'לא ניתן היה לטעון את השאלות שלך.';

  @override
  String get reviewCaughtUpTitle => 'אין מה לענות';

  @override
  String get reviewCaughtUpBody => 'Omi ישאל כאן רק כשהוא צריך אותך.';

  @override
  String get reviewRecentChanges => 'שינויים אחרונים';

  @override
  String get reviewChangeAfter => 'אחרי';

  @override
  String get reviewChangeBefore => 'לפני';

  @override
  String get reviewChangeRemoved => 'הוסר מהרשימה הפעילה';

  @override
  String get reviewChangesIntro => 'מה ש-Omi שינה בעצמו ב-30 הימים האחרונים. בטל כל דבר שנראה שגוי.';

  @override
  String get reviewChangeUndone => 'בוטל. Omi לא יחזור על זה בעצמו.';

  @override
  String get reviewChangeFailed => 'לא ניתן היה לעדכן שינוי זה. נסה שוב.';

  @override
  String get reviewChangesLoadFailed => 'לא ניתן היה לטעון את השינויים האחרונים.';

  @override
  String get reviewNoChangesTitle => 'עדיין אין שינויים';

  @override
  String get reviewNoChangesBody => 'כש-Omi מסדר את ההערות שלך, השינויים יופיעו כאן.';

  @override
  String get reviewChangesSectionTerms => 'שמות ומונחים';

  @override
  String get reviewChangesSectionTitles => 'כותרות וסיכומים';

  @override
  String get reviewChangesSectionOther => 'שינויים אחרים';

  @override
  String get reviewChangeUndoAll => 'בטל הכול';

  @override
  String get reviewChangeViewConversation => 'הצג שיחה';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'לא ניתן לבטל $failed מתוך $total. נסו שוב.';
  }

  @override
  String get reviewShowMore => 'הצג עוד';

  @override
  String get entityKeptCurrent => 'מעודכן על ידי Omi';

  @override
  String get entityNotRight => 'לא נכון?';

  @override
  String get entityCorrectionTitle => 'מה לא נכון?';

  @override
  String get entityCorrectionHint => 'ספר ל-Omi מה לתקן';

  @override
  String get entityCorrectionSaved => 'תודה. Omi יתקן את זה.';

  @override
  String get entityCorrectionFailed => 'לא ניתן היה לשלוח את התיקון. נסה שוב.';

  @override
  String get entityLoadFailed => 'לא ניתן היה לטעון את הדף הזה.';

  @override
  String get entityProject => 'פרויקט';

  @override
  String get entityProjects => 'פרויקטים';

  @override
  String get entityDecisions => 'החלטות';

  @override
  String get entityOpenTasks => 'משימות פתוחות';

  @override
  String get entityOpenThreads => 'נושאים פתוחים';

  @override
  String entityWaitingOn(String name) {
    return 'ממתין ל-$name';
  }

  @override
  String entityDue(String date) {
    return 'יעד: $date';
  }

  @override
  String get entityWhatOmiKnows => 'מה ש-Omi יודע';

  @override
  String get entityRecentConversations => 'שיחות אחרונות';

  @override
  String get tasksNoProject => 'ללא פרויקט';

  @override
  String get tasksGroupByProject => 'קבץ לפי פרויקט';

  @override
  String get tasksGroupByDate => 'קבץ לפי תאריך';

  @override
  String get dreamReportTitle => 'דוח Dream';

  @override
  String get dreamReportLiveBanner => 'Dream מחיל את השינויים האלה בעצמו. אפשר לבטל כל אחד מהם בשינויים אחרונים.';

  @override
  String get dreamReportRunNow => 'הפעל עכשיו';

  @override
  String get dreamReportRunLimit => 'לא נותרו הרצות ידניות להיום';

  @override
  String get dreamReportRunInProgress => 'הרצה כבר מתבצעת. נסה שוב בעוד דקה.';

  @override
  String get dreamReportRunFailed => 'לא ניתן להפעיל את Dream. נסה שוב.';

  @override
  String get dreamReportIdle => 'עדיין אין משהו חדש לבדוק.';

  @override
  String get dreamReportLoadFailed => 'לא ניתן לטעון את דוח Dream.';

  @override
  String get dreamReportEmptyTitle => 'עדיין אין הרצות';

  @override
  String get dreamReportEmptyBody =>
      'Dream מבצע מעבר ברקע ברגע שמצטברת פעילות חדשה, או בכל פעם שמקישים על \"הפעל עכשיו\".';

  @override
  String get dreamReportScheduled => 'מתוזמן';

  @override
  String get dreamReportManual => 'ידני';

  @override
  String dreamReportFailed(String error) {
    return 'נכשל ($error)';
  }

  @override
  String get dreamReportTimedOut => 'נעצר בגבול הזמן';

  @override
  String get dreamReportNothingFound => 'אין מה לתקן';

  @override
  String get dreamReportWouldFix => 'היה מתקן';

  @override
  String get dreamReportFixed => 'תוקן';

  @override
  String get dreamReportWouldAsk => 'היה שואל אותך';

  @override
  String get dreamReportWouldSuggestTasks => 'היה מציע משימות';

  @override
  String get dreamReportLearnedWords => 'מילים שנלמדו';

  @override
  String get dreamReportDeletedItem => 'פריט שנמחק';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'נותרו $count הרצות ידניות להיום',
      one: 'נותרה הרצה ידנית אחת להיום',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes תיקונים',
      one: 'תיקון אחד',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks הצעות',
      one: 'הצעה אחת',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'התשובה נשמרה עבור קטע זה.';

  @override
  String get pinPersonDescription => 'אנשים מוצמדים נשארים בראש רשימת האנשים שלך ואינם מוסרים על ידי ניקוי.';

  @override
  String get chatAppsProblemFailed => 'משהו השתבש. נסו שוב.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app מחובר';
  }

  @override
  String get chatAppsRefreshFailed => 'לא ניתן לרענן. מוצג המידע האחרון שנשמר.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'לקריאה בלבד. השיבו ל-Omi ב-$app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'תודה. WhatsApp יופיע כאן כשיהיה מוכן.';

  @override
  String get chatAppsUseTelegramForNow => 'השתמש ב-Telegram בינתיים';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'לא ניתן לפתוח את $app. ודאו שהיא מותקנת ונסו שוב.';
  }

  @override
  String get chatAppsTryPromise => 'מה הבטחתי לסם אתמול?';

  @override
  String get chatAppsDoesSave => 'שומר זכרונות ומנהל את המשימות שלכם';

  @override
  String get chatAppsOnTheList => 'ברשימה';

  @override
  String get chatAppsNoChatsTitle => 'עדיין אין צ\'אטים';

  @override
  String chatAppsInChannel(String app) {
    return 'ב-$app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi יפתח את Telegram עם קישור פרטי שמיועד רק לכם.';

  @override
  String get chatAppsOpenMessages => 'פתח את הודעות';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'לנתק את $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle => 'בריאות, כסף וכל דבר שסימנתם כפרטי נשארים מחוץ לאפליקציות הצ\'אט.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'שלחו ל-Omi הודעה אחת מהמספר שבו אתם רוצים להשתמש. הקוד שבה מקשר את המספר לחשבון שלכם.';

  @override
  String get chatAppsWhatsAppMessage => 'אנחנו עובדים על הבאת Omi ל-WhatsApp. הוא יופיע כאן כשיהיה מוכן.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'צ\'אטים שלכם עם Omi ב-$app מופיעים כאן.';
  }

  @override
  String get chatAppsViewChats => 'הצג צ\'אטים';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi יפסיק לענות ב-$app וימחק את היסטוריית הצ\'אט ששמר עבורה. הודעות שכבר נמצאות ב-$app יישארו שם.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'הצ\'אטים האלה הם לקריאה בלבד כאן. השיבו ב-$app.';
  }

  @override
  String get chatAppsAddToContacts => 'הוסף את Omi לאנשי קשר';

  @override
  String get chatAppsProPerkContext => 'Omi זוכר הקשר בכל אפליקציה';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram ו-iMessage עובדים כבר היום, עם אותם זכרונות ומשימות.';

  @override
  String get chatAppsComingLater => 'יגיע בהמשך';

  @override
  String get chatAppsProblemRateLimited => 'יותר מדי ניסיונות. המתינו דקה ונסו שוב.';

  @override
  String get chatAppsMessage => 'הודעה';

  @override
  String chatAppsOpenApp(String app) {
    return 'פתח את $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'הגדרה בשתי הקשות';

  @override
  String get chatAppsLoadFailedTitle => 'לא ניתן לטעון את אפליקציות הצ\'אט';

  @override
  String get chatAppsInsights => 'תובנות מ-Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'כבוי: תראו אותם רק ב-$app.';
  }

  @override
  String get chatAppsProPerkText => 'שלחו הודעות ל-Omi מ-Telegram ומ-iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'שלחו הודעה קולית ו-Omi יענה עליה.';

  @override
  String get chatAppsPartOfPro => 'אפליקציות צ\'אט הן חלק מ-Omi Pro';

  @override
  String get chatAppsMessagesApp => 'הודעות';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram במכשיר אחר?';

  @override
  String get chatAppsHeroMessage =>
      'שאלו על היום שלכם, שמרו זכרונות ונהלו משימות מ-Telegram או מ-iMessage. הצ\'אטים שלכם נשארים באפליקציה שבה אתם משתמשים, ו-Omi זוכר על מה דיברתם בכל מקום.';

  @override
  String get chatAppsTryRemind => 'תזכיר לי להתקשר לאמא ביום ראשון';

  @override
  String get chatAppsChannelsTitle => 'אפליקציות צ\'אט';

  @override
  String get chatAppsDoesAnswer => 'עונה על שאלות לגבי השיחות והזכרונות שלכם';

  @override
  String chatAppsChannelChats(String app) {
    return 'צ\'אטים ב-$app';
  }

  @override
  String get chatAppsIncludedWithPro => 'כלול ב-OMI PRO';

  @override
  String get chatAppsLink => 'קישור';

  @override
  String get chatAppsNeverMessagesOthers => 'אף פעם לא שולח הודעות לאנשים אחרים בשמכם';

  @override
  String get chatAppsNotConnectedTitle => 'לא מחובר';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'הצ\'אטים שלכם עם Omi נשמרים גם ב-Telegram. Omi עונה רק לכם, אף פעם לא לאנשים אחרים, ואפשר לנתק בכל זמן.';

  @override
  String get chatAppsProblemOffline => 'אתם במצב לא מקוון. בדקו את החיבור ונסו שוב.';

  @override
  String get chatAppsIMessageSubtitle => 'שלחו הודעה ל-Omi ממספר הטלפון שלכם';

  @override
  String get chatAppsPrivateMemories => 'שמור זכרונות פרטיים באפליקציה';

  @override
  String get chatAppsConnectTelegramTitle => 'חיבור Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'אפשרו ל-Omi לשלוח לכם כאן סיכום או תובנה.';

  @override
  String get chatAppsTelegramWaiting => 'ממתין שתקישו על התחל ב-Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'דברו עם Omi מהאפליקציות שאתם משתמשים בהן כל יום.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'מחובר בתור $handle';
  }

  @override
  String get chatAppsProPerkSave => 'שמרו זכרונות ונהלו משימות ישירות מהצ\'אט';

  @override
  String get chatAppsConnectIMessageTitle => 'שלחו הודעה ל-Omi כדי להתחבר';

  @override
  String get chatAppsWaitingMessage => 'שלחו את ההודעה באפליקציית הודעות. המסך הזה יתעדכן ברגע ש-Omi יקבל אותה.';

  @override
  String get chatAppsShowInApp => 'הצג את הצ\'אטים האלה באפליקציית Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'קבלו קוד חדש ושלחו אותו מהודעות.';

  @override
  String get chatAppsNoMessages => 'אין הודעות';

  @override
  String get chatAppsHeroTitle => 'שוחחו עם Omi איפה שאתם כבר משוחחים';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage ועוד';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'הקוד יפוג בעוד $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'אפליקציית הצ\'אט הזו נותקה.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi עונה רק לכם. הוא אף פעם לא כותב ראשון.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'ניתוק מוחק את ההיסטוריה ש-Omi שומר עבור $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'שלחו הודעה ל-Omi ב-$app בכל זמן.';
  }

  @override
  String get chatAppsTryAsking => 'נסו לשאול';

  @override
  String get chatAppsTelegramStepReturn => 'חזרו לכאן. נאשר שהכול עבד.';

  @override
  String get chatAppsDoesFiles => 'שולח ומקבל קבצים, תמונות והודעות קוליות';

  @override
  String get chatAppsTryWeek => 'סכם את השבוע שלי בשלוש שורות';

  @override
  String chatAppsChannelFooter(String app) {
    return 'הצ\'אטים שלכם ב-$app נשארים ב-$app. Omi עדיין יודע על מה דיברתם באפליקציה ובאפליקציות הצ\'אט האחרות שלכם.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp בדרך';

  @override
  String get chatAppsCodeExpiredTitle => 'פג תוקף הקוד';

  @override
  String get chatAppsProblemUnavailable => 'אפליקציות צ\'אט עדיין לא זמינות בחשבון שלכם.';

  @override
  String get chatAppsWhatOmiDoes => 'מה Omi עושה באפליקציות צ\'אט';

  @override
  String get chatAppsVoiceNotes => 'הודעות קוליות';

  @override
  String get chatAppsNotAvailableYet => 'עדיין לא זמין';

  @override
  String get chatAppsOpenMessagesAgain => 'פתח שוב את הודעות';

  @override
  String chatAppsConnectedOn(String date) {
    return 'מחובר מאז $date';
  }

  @override
  String get chatAppsWaitingTitle => 'ממתין להודעה שלכם';

  @override
  String get chatAppsEntryTitle => 'צ\'אט עם Omi';

  @override
  String get chatAppsTelegramStepOpen => 'הקישו למטה על פתח את Telegram';

  @override
  String get chatAppsShowInAppOn => 'פועל: הם יופיעו באפליקציית Omi כצ\'אטים לקריאה בלבד.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'נתק את $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'הקישו על התחל בצ\'אט שלכם עם Omi';

  @override
  String get chatAppsLocked => 'דורש Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'היי Omi, קוד קישור $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'צ\'אט ב-$app';
  }

  @override
  String get chatAppsContactsApp => 'אנשי קשר';

  @override
  String get chatAppsCodeNote => 'הקוד תקף לשימוש חד-פעמי ופג תוקף בעוד 10 דקות.';

  @override
  String get chatAppsMoreComing => 'עוד אפליקציות בדרך.';

  @override
  String get chatAppsInTheMeantime => 'בינתיים';

  @override
  String get chatAppsGetNewCode => 'קבל קוד חדש';

  @override
  String get chatAppsNotifyMe => 'עדכנו אותי';

  @override
  String get chatAppsPrefilled => 'מולא מראש';

  @override
  String chatAppsTextThisTo(String address) {
    return 'לא נפתח? שלחו את זה אל $address';
  }

  @override
  String get chatAppsLinkExpired => 'הקישור פג תוקף. הקישו על פתח את Telegram כדי לקבל קישור חדש.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'אל: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'לסמן את “$task” כבוצעה?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'להסיר את המשימה “$task”?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'האם “$name” הוא אותו אדם כמו “$other”?';
  }

  @override
  String get reviewProposalMergeMemories => 'למזג שני זיכרונות כפולים?';

  @override
  String get reviewProposalMemory => 'לעדכן את הזיכרון הזה?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'לעדכן את הסיכום של “$name”?';
  }

  @override
  String get reviewProposalGeneric => 'להחיל את התיקון המוצע הזה?';

  @override
  String get reviewProposalApply => 'החל';

  @override
  String get reviewProposalSuggested => 'מוצע';

  @override
  String get reviewQuestionOutOfDate => 'השאלה הזו כבר לא עדכנית, ולכן דבר לא השתנה.';

  @override
  String get reviewProposalConflict => 'זה השתנה מאז ש־Dream הציע אותו, ולכן שום דבר לא הוחל.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count פריטים',
      one: 'פריט אחד',
      zero: 'אין פריטים',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'מומלץ';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'הצג את כל התוכניות';

  @override
  String get paywallComparePlans => 'הצגת תוכניות';

  @override
  String get paywallYourPlan => 'התוכנית שלך';

  @override
  String get paywallNotNow => 'לא עכשיו';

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
  String get firstCaptureOmi => 'יש לי Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'חבר את Omi שלך';

  @override
  String get firstCaptureConnectDescription => 'חבר את Omi כדי לתעד שיחות ללא ידיים, כל היום.';

  @override
  String get firstCaptureConnect => 'חבר את Omi שלי';

  @override
  String get firstCaptureNoDevice => 'אין לי Omi עדיין';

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
      'ודאו שה-Omi שלכם טעון ושהנורית שלו אדומה. החזיקו אותו ליד הטלפון שלכם ונסו שוב.';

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
  String get paywallOutlineHeadline => 'אל תפספסו אף מילה יותר.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/שנה',
        'other': '/חודש',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/שנה',
        'other': '/חודש',
      },
    );
    return '$days ימים בחינם, לאחר מכן $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'הקליטו את שיחות הטלפון שלכם עם Omi';

  @override
  String get paywallTrialHeadline => 'כך עובד הניסיון החינמי שלך.';

  @override
  String get paywallTrialSlideSummariesTitle => 'סיכומים ללא הגבלה, תמיד פתוחים ב-Pro';

  @override
  String get paywallTrialSlideSummariesBody => 'כל שיחה הופכת לסיכום ברור עם צעדים הבאים, כך ששום דבר לא יתפספס.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'תמלול מהשורה הראשונה';

  @override
  String get paywallTrialChipDetails => 'קולט יותר פרטים';

  @override
  String get paywallTrialChipSpeakers => 'מבדיל בין דוברים';

  @override
  String get paywallTrialChipNoise => 'עובד בחדרים רועשים';

  @override
  String get paywallTrialChipAccents => 'מטפל במבטאים';

  @override
  String get paywallTrialChipJargon => 'מכיר את הז\'רגון והשמות שלך';

  @override
  String get paywallTrialSlideSpeakersTitle => 'שמות דוברים, מזוהים אוטומטית';

  @override
  String get paywallTrialSlideAskTitle => '1,000 שאלות בחודש, על כל השיחות';

  @override
  String get paywallTrialBubbleFollowUp => 'נסח אימייל מעקב מהפגישה הזו.';

  @override
  String get paywallTrialBubbleConflicts => 'יש סתירות למה שג\'ון אמר ביום שלישי?';

  @override
  String get paywallTrialBubbleBlockers => 'מצא כל דבר שיכול להאט אותנו.';

  @override
  String get paywallTrialSlideAppsTitle => 'עובד עם האפליקציות המועדפות עליך';

  @override
  String get paywallTrialTodayTitle => 'היום';

  @override
  String get paywallTrialTodayBody => 'הכל ב-Pro פתוח.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days ימים חינם';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days ימים של Omi Pro, עלינו.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'בעוד $days ימים';
  }

  @override
  String get paywallTrialEndsBody => 'הניסיון מסתיים. תחויב אלא אם תבטל.';

  @override
  String get paywallTrialFeatureModels => 'מודלי ה-AI העדכניים ביותר';

  @override
  String get paywallTrialProofLabel => 'מה אנשים אומרים';

  @override
  String get paywallTrialFeatureAsk => '1,000 שאלות ל-Omi בחודש';

  @override
  String get paywallTrialBilledMonthly => 'חיוב חודשי';

  @override
  String get paywallTrialBilledYearly => 'חיוב שנתי';

  @override
  String paywallTrialCta(String price) {
    return 'התחל ב-$price';
  }

  @override
  String get paywallTrialCodeHint => 'יש לך קוד Omi Pro? הזן אותו במסך הבא.';

  @override
  String get paywallTrialCancelNote => 'בטל בכל עת. ללא עמלות, ללא קנסות.';

  @override
  String get paywallMonthlyFallbackTitle => 'עוד לא מוכנים לשנה שלמה?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'אפשר להתחיל במנוי חודשי. אותם $days ימים בחינם, ואז $price לחודש. ביטול בכל עת.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'לנסות חודשי בחינם';

  @override
  String paywallTrialStarted(int days) {
    return 'התחילה תקופת הניסיון החינמית שלך בת $days ימים של Omi Pro.';
  }

  @override
  String get paywallCancelAnytime => 'ניתן לבטל בכל עת.';

  @override
  String get connectAnAgent => 'חיבור סוכן';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'מסנכרן $amount של אודיו';
  }

  @override
  String get syncCardSyncingTitle => 'מסנכרן את ההקלטות שלך';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'מוריד מה-Omi שלך · $done מתוך $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'מעלה · $done מתוך $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount מוכנים לסנכרון';
  }

  @override
  String get syncDetailsTitle => 'פרטי הסנכרון';

  @override
  String get syncDetailsRightNow => 'כרגע';

  @override
  String get syncDetailsYourOmi => 'ה-Omi שלך';

  @override
  String get syncDetailsTransferSpeed => 'מהירות העברה';

  @override
  String get syncDetailsWaitingOnOmi => 'ממתין ל-Omi שלך';

  @override
  String get syncDetailsWaitingOnPhone => 'ממתין בטלפון זה';

  @override
  String get syncDetailsTranscribing => 'מתמלל';

  @override
  String get syncDetailsAudioFiles => 'קובצי אודיו';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'קבצים שהועלו וממתינים לתוצאות';

  @override
  String get syncDetailsCopy => 'העתקת פרטים לתמיכה';

  @override
  String get chatAppsChannelPlanRequired => 'זמין ב-Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app מלא כרגע';
  }

  @override
  String get chatAppsJoinWaitlist => 'הצטרפות לרשימת ההמתנה';

  @override
  String get chatAppsOnWaitlist => 'את/ה ברשימת ההמתנה';

  @override
  String get chatAppsWaitlistJoined => 'את/ה ברשימת ההמתנה. נעדכן כשיתפנה מקום.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'הכול מוכן, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'ארוחת צהריים עם סם, שעוברת ללישבון ביוני. אתה רוצה לשלוח את המצגת לצוות עד יום שישי ולקנות חלב בדרך הביתה.';

  @override
  String get onboardingActDemoTask1 => 'לשלוח את המצגת לצוות עד שישי';

  @override
  String get onboardingActDemoTask2 => 'לקנות חלב בדרך הביתה';

  @override
  String get onboardingActDemoTitle => 'צהריים עם סאם';

  @override
  String get onboardingActDictateBody => 'תגידו את זה בדרך שלכם. Omi ידאג לשאר.';

  @override
  String get onboardingActDictateBodyOmi => 'פשוט דבר. ה-Omi שלך מקשיב.';

  @override
  String get onboardingActDictateExample =>
      'הרגע אכלתי צהריים עם סאם, היא עוברת לליסבון ביוני! תזכיר לי לשלוח את המצגת לצוות עד שישי, ולקנות חלב בדרך הביתה.';

  @override
  String get onboardingActDictateHint => 'הקישו על ה-V כשתסיימו';

  @override
  String get onboardingActDictateTitle => 'ספרו ל-Omi על היום שלכם';

  @override
  String get onboardingActIntro => 'בואו ננסה את Omi.';

  @override
  String get onboardingActJustNow => 'עכשיו';

  @override
  String get onboardingActMicAllow => 'אפשר מיקרופון';

  @override
  String get onboardingActMicBody => 'כדי ש-Omi ישמע אתכם כשאתם מדברים אליו.';

  @override
  String get onboardingActMicFallbackBody => 'ה-Omi עדיין לא שולח שמע. בינתיים השתמש בטלפון.';

  @override
  String get onboardingActMicTitle => 'Omi צריך את המיקרופון';

  @override
  String get onboardingActNoAudioOmi => 'לא שומעים את ה-Omi. ודא שהוא דולק וקרוב.';

  @override
  String get onboardingActNoAudioPhone => 'עדיין לא שומעים אותך. נסה לדבר קצת יותר חזק.';

  @override
  String get onboardingActNotesLabel => 'היום שלך, בתמצית';

  @override
  String get onboardingActPhoneMic => 'מיקרופון הטלפון';

  @override
  String get onboardingActRateTitle => 'נהנים מ-Omi עד עכשיו?';

  @override
  String get onboardingActRemembers => 'Omi זוכר, כדי שאתם לא תצטרכו';

  @override
  String get onboardingActSavedToTasks => 'נשמר במשימות שלך';

  @override
  String get onboardingActTasksLabel => 'Omi תפס את המשימות שלך';

  @override
  String get onboardingActWriting => 'מסכם…';

  @override
  String get onboardingActYourWords => 'זה מה שאמרת';

  @override
  String get onboardingConnectOmi => 'חיבור Omi';

  @override
  String get onboardingConnectTapToConnect => 'הקש על ה-Omi שלך כדי להתחבר.';

  @override
  String get waitingRoomTitle => 'כדי להתחיל צריך Omi';

  @override
  String get waitingRoomBody => 'זה תליון קטן שעונדים. הוא הופך את השיחות שלכם לסיכומים ולמשימות.';

  @override
  String get waitingRoomOrderedTitle => 'ה-Omi שלכם בדרך';

  @override
  String get waitingRoomOrderedBody => 'כשהוא יגיע, חזרו לכאן וחברו אותו. זה לוקח בערך דקה.';

  @override
  String get waitingRoomArrived => 'ה-Omi שלי הגיע';

  @override
  String get waitingRoomStepOrdered => 'הוזמן';

  @override
  String get waitingRoomTrackOrder => 'מעקב אחר ההזמנה';

  @override
  String get waitingRoomTrackOrderDetail => 'התחברו עם האימייל שבו הזמנתם';

  @override
  String get onboardingNoOmiYet => 'עדיין אין לכם Omi?';

  @override
  String get onboardingOmiNotOrdered => 'עוד לא הזמנתי';

  @override
  String get onboardingOmiOrdered => 'הזמנתי';

  @override
  String get onboardingPermissionTapToFix => 'הקישו לתיקון';

  @override
  String get onTheWayTitle => 'בדרך';

  @override
  String get onTheWayAlmostReady => 'כמעט מוכן';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הקלטות',
      one: 'הקלטה אחת',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'אין פעילות עדיין';

  @override
  String get activityNewSemantics => 'פעילות, פריטים חדשים';

  @override
  String get activityLoadFailed => 'לא ניתן היה לטעון את כל הפעילות שלך';

  @override
  String get activityNewItem => 'חדש';

  @override
  String get activityNeedsAttention => 'דורש תשומת לב';

  @override
  String get activityRetryAll => 'נסה הכול שוב';

  @override
  String get activityAttentionStorageUnknownTitle => 'לא ניתן לבדוק את האחסון';

  @override
  String get activityAttentionStorageSubtitle => 'ההקלטות מושהות';

  @override
  String get activityAttentionUploadStalledTitle => 'ההעלאה נתקעה';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הקלטות ממתינות',
      one: 'הקלטה אחת ממתינה',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'יצירת הערות מחדש';

  @override
  String get attentionSummaryFailed => 'לא ניתן היה לסכם את השיחה הזו';

  @override
  String get activityAttentionSemantics => 'פעילות, דורש תשומת לב';

  @override
  String connectAgentLastUsed(String time) {
    return 'שימוש אחרון: $time';
  }

  @override
  String get connectAgentDevelopers => 'מפתחות MCP ו-API למפתחים';

  @override
  String get connectAgentLoadFailed => 'לא ניתן לטעון את החיבורים שלך.';

  @override
  String get connectAgentActionFailed => 'משהו השתבש. נסו שוב.';

  @override
  String get connectChatGptTitle => 'חיבור ChatGPT';

  @override
  String get connectChatGptStepApprove => 'הקישו על \"התחבר\" ואז התחברו ל-Omi';

  @override
  String get connectChatGptStepSend => 'שלחו את ההודעה שכתבנו עבורכם';

  @override
  String get openChatGpt => 'פתיחת ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'מחובר בטלפון ובמחשב';

  @override
  String get tryAskingChatGpt => 'נסו לשאול את ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'הקישו על אחת כדי לפתוח את ChatGPT כשהיא כבר כתובה.';

  @override
  String get chatGptExampleMeetings => 'על מה הסכמתי בפגישות של אתמול?';

  @override
  String get chatGptExampleTasks => 'הפוך את המשימות הפתוחות שלי ב-Omi לתוכנית לשבוע הזה.';

  @override
  String get chatGptExampleGoals => 'מה Omi יודע על המטרות שלי?';

  @override
  String get disconnectChatGpt => 'ניתוק ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'לנתק את ChatGPT?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT לא יוכל עוד לקרוא את הזיכרונות, השיחות או המשימות שלכם ב-Omi.';

  @override
  String connectAgentNamed(String name) {
    return 'חיבור $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'המפתח „$name” נוצר';
  }

  @override
  String get connectAgentPrepareFailed => 'לא ניתן ליצור את המפתח. בדקו את החיבור ונסו שוב.';

  @override
  String get copyPrompt => 'העתקת ההנחיה';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'לבטל את המפתח של $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name יאבד מיד את הגישה לזיכרון שלכם ב-Omi.';
  }

  @override
  String get reconnect => 'התחבר מחדש';

  @override
  String get chatGptNeedsReconnect => 'נדרשת גישה נוספת. התחבר מחדש כדי לתקן.';

  @override
  String get summaryNotSummarizedYet => 'עדיין לא סוכם';

  @override
  String get summaryEmptyStateBody => 'Omi יכול להפוך את השיחה הזו לסקירה כללית, נקודות עיקריות ומשימות.';

  @override
  String get summaryWithOmi => 'סיכום עם Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'סיכום עם $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'שימוש בתבנית אחרת';

  @override
  String get summaryFromTheTranscript => 'מתוך התמלול';

  @override
  String get summaryReadFullTranscript => 'קריאת התמלול המלא';

  @override
  String get summarySheetTitle => 'סיכום עם';

  @override
  String get summaryOmiTemplateSubtitle => 'סקירה כללית, נקודות עיקריות ומשימות';

  @override
  String get summaryYourTemplates => 'התבניות שלך';

  @override
  String get summarySuggestedTemplates => 'מוצעות לשיחה הזו';

  @override
  String get summaryBrowseTemplates => 'עיון בתבניות';

  @override
  String get summaryCreateYourOwn => 'יצירת תבנית משלך';

  @override
  String get summaryUseForNewConversations => 'הגדר כברירת המחדל שלי';

  @override
  String get summaryTemplatesLoadFailed => 'לא ניתן היה לטעון את התבניות שלך. Omi עדיין עובד.';

  @override
  String get summaryNoTemplatesYet => 'עדיין לא הוספת תבניות. אפשר לעיין בכמה או ליצור תבנית משלך.';

  @override
  String summarySummarizingWith(String name) {
    return 'מסכם עם $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name לא הצליח לסיים';
  }

  @override
  String get summaryTemplateFailedBody => 'התבנית לא החזירה סיכום לשיחה הזו.';

  @override
  String get summaryWithOmiInstead => 'סיכום עם Omi במקום';

  @override
  String get summaryBusyTitle => 'העיבוד עדיין מתבצע';

  @override
  String get summaryBusyBody => 'Omi כבר עובד על השיחה הזו. הסיכום יופיע כאן כשהוא יסתיים.';

  @override
  String get summaryTranscriptionPendingTitle => 'עדיין לא תומלל';

  @override
  String get summaryTranscriptionPendingBody => 'הסיכום יופיע כשהתמלול יהיה מוכן.';

  @override
  String get summaryCheckAgain => 'בדיקה חוזרת';

  @override
  String get summaryLimitTitle => 'הגעת למגבלת הסיכומים';

  @override
  String get summaryLimitBody => 'יצרת מחדש כמה סיכומים בשעה האחרונה. אפשר לנסות שוב מאוחר יותר.';

  @override
  String get summaryFailedTitle => 'לא ניתן היה לסכם';

  @override
  String get summaryProviderQuota => 'יש להוסיף יתרה לחשבון אצל ספק ה-AI או לבדוק את המכסה.';

  @override
  String get summaryProviderRateLimit => 'ספק ה-AI מגביל את קצב הבקשות. כדאי לנסות שוב מאוחר יותר.';

  @override
  String get summaryProviderInvalidKey => 'יש לעדכן את מפתח ה-API של ספק ה-AI בהגדרות.';

  @override
  String get summaryFailedBody => 'משהו השתבש בעת סיכום השיחה הזו.';

  @override
  String get noContentToDisplay => 'אין תוכן להצגה';

  @override
  String get processingTakingLonger => 'עדיין בעבודה — זה לוקח יותר זמן מהרגיל.';

  @override
  String get onDeviceAtCapTitle => 'הגעת למכסה של החודש';

  @override
  String get onDeviceAtCapBody => 'Omi עדיין מקליט. בחר איך לתמלל את שאר החודש.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'השימוש שלך מתאפס ב-$date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'תמלול בטלפון הזה';

  @override
  String get onDeviceIncluded => 'כלול';

  @override
  String get onDeviceOptionChargingBody => 'פועל בזמן שהטלפון נטען.';

  @override
  String get onDeviceUpgradeBody => 'שדרגו ל-Omi Pro להפרדה בין דוברים ולדיוק גבוה יותר';

  @override
  String get onDeviceAtCapFooter => 'שום דבר לא הולך לאיבוד בכל מקרה. אפשר לשנות זאת בהגדרות › תמלול.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'שלב $step מתוך $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi מוריד מודל דיבור פעם אחת. אחר כך ההקלטות שלך הופכות לטקסט ממש כאן, בלי להיכלל בשימוש שלך.';

  @override
  String get onDeviceSpeechModel => 'מודל דיבור';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'מוריד ב-Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'מוריד · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'נותרו כ-$time';
  }

  @override
  String get onDeviceWaitingForWifi => 'ממתין ל-Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'ההורדה לא הושלמה';

  @override
  String get onDeviceModelNotDownloaded => 'לא הורד';

  @override
  String onDeviceModelInstalled(String size) {
    return 'מותקן · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'עדיין לא זמין בטלפון הזה';

  @override
  String get onDeviceSetupKeepRecording => 'אפשר להמשיך להקליט בזמן ההורדה. שום דבר לא מחכה לזה.';

  @override
  String get onDeviceSetupAudioStays => 'האודיו נשאר בטלפון שלך עד שהוא מתומלל.';

  @override
  String get onDeviceWifiOnly => 'הורדה ב-Wi-Fi בלבד';

  @override
  String get onDeviceDownloadModel => 'הורדת מודל הדיבור';

  @override
  String get onDeviceScheduleTitle => 'מתי לתמלל';

  @override
  String get onDeviceScheduleHeadline => 'מתי Omi צריך לתמלל?';

  @override
  String get onDeviceScheduleBody => 'אפשר לשנות את זה בכל עת.';

  @override
  String get onDeviceScheduleCharging => 'בזמן טעינה';

  @override
  String get onDeviceScheduleChargingBody => 'התמלולים מופיעים אחרי שמחברים לטעינה, בדרך כלל במהלך הלילה.';

  @override
  String get onDeviceBatteryAlmostNone => 'סוללה: כמעט כלום';

  @override
  String get onDeviceScheduleHours => 'כל כמה שעות';

  @override
  String get onDeviceScheduleHoursBody =>
      'משלים את הפער בפרצים קצרים על סוללה, כך שהתמלולים כמעט אף פעם לא מפגרים ביותר מכמה שעות.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'סוללה: כ-$percent% ביום';
  }

  @override
  String get onDeviceScheduleLive => 'תוך כדי דיבור';

  @override
  String get onDeviceScheduleLiveBody => 'מתמלל באופן קבוע כל עוד Omi פתוח.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'סוללה: כ-$percent% לשעת שיחה';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration של הקלטות ממתינות לתמלול';
  }

  @override
  String get onDeviceQueueChargingBody => 'הן יהיו מוכנות אחרי שתחבר את הטלפון לטעינה. ההקלטה ממשיכה כרגיל.';

  @override
  String get onDeviceQueueHoursBody => 'Omi משלים את הפער כל כמה שעות. ההקלטה ממשיכה כרגיל.';

  @override
  String get onDeviceQueueLowBatteryBody => 'ממתין למטען כי הסוללה חלשה. ההקלטה ממשיכה כרגיל.';

  @override
  String get onDeviceTranscribeNow => 'תמלול עכשיו';

  @override
  String get onDeviceUsesBattery => 'צורך סוללה';

  @override
  String get onDeviceTranscribing => 'מתמלל…';

  @override
  String get onDeviceWaitingForCharger => 'ממתין למטען';

  @override
  String get onDeviceWaitingToTranscribe => 'ממתין לתמלול';

  @override
  String get onDeviceWaitingForSetup => 'נשמר, ממתין להגדרה';

  @override
  String get onDeviceTranscribedOnIphone => 'תומלל ב-iPhone הזה';

  @override
  String get onDeviceTranscribedOnPhone => 'תומלל בטלפון הזה';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'תומלל וסוכם ב-iPhone הזה';

  @override
  String get onDeviceSummarizedByCloud => 'סוכם על ידי Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'למה זה נעשה בטלפון שלך';

  @override
  String get onDeviceWhyLiveHoursUsed => 'הגעת למכסה של החודש, ולכן Omi תמלל את זה בטלפון שלך.';

  @override
  String get onDeviceWhySavingLiveHours => 'בחרת לתמלל בטלפון הזה כדי לחסוך שימוש.';

  @override
  String get onDeviceWhySummaryOnPhone => 'גם הסיכום נכתב ב-iPhone הזה.';

  @override
  String get onDeviceWhyNoSummary => 'אין סיכום כי הסיכומים לתמלולים שנוצרו במכשיר מושבתים.';

  @override
  String get onDeviceWhyCloudTitle => 'למה Omi Cloud כתב את הסיכום הזה';

  @override
  String get onDeviceWhyCloudIphone =>
      'ה-iPhone הזה לא יכול לסכם בעצמו (נדרש iPhone 15 Pro ואילך). התמלול נעשה בטלפון שלך, ורק הטקסט שלו נשלח ל-Omi לסיכום. זה לא נכלל בשימוש שלך.';

  @override
  String get onDeviceWhyCloudPhone =>
      'הטלפון הזה לא יכול לסכם בעצמו. התמלול נעשה בטלפון שלך, ורק הטקסט שלו נשלח ל-Omi לסיכום. זה לא נכלל בשימוש שלך.';

  @override
  String get onDeviceRedoWithCloud => 'ביצוע מחדש עם Omi Cloud';

  @override
  String get onDeviceRedoHint => 'שדרגו ל-Omi Pro להפרדה בין דוברים ולדיוק גבוה יותר';

  @override
  String get onDeviceKeepEverything => 'דילוג על סיכומים לתמלולים שנוצרו במכשיר';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'לתמלולים שנוצרו במכשיר לא נוצר סיכום אוטומטי. Omi עדיין עשויה לקבל שמע מתמלול בזמן אמת ומסנכרון בענן, וטקסט בזמן צ׳אט, בעת עריכה או לאחר כיבוי ההגדרה.';

  @override
  String get onDeviceAfterLiveHours => 'כשמגיעים למכסה';

  @override
  String get onDeviceWhen => 'מתי';

  @override
  String get onDeviceSummaries => 'סיכומים';

  @override
  String get onDeviceSummariesOnIphone => 'ב-iPhone הזה';

  @override
  String get onDeviceSummariesCloud => 'על ידי Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'תמיד לתמלל בטלפון הזה';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'חוסך את השימוש. בלי תוויות דוברים.';

  @override
  String get onDeviceOnThisPhone => 'בטלפון הזה';

  @override
  String get onDeviceAudioWaiting => 'אודיו שממתין בטלפון';

  @override
  String get onDeviceRemoveModel => 'הסרת מודל הדיבור';

  @override
  String get onDeviceRemoveModelTitle => 'להסיר את מודל הדיבור?';

  @override
  String get onDeviceRemoveModelMessage => 'ההקלטות ימתינו בטלפון הזה עד שתורידו אותו שוב או עד שהשימוש יתאפס.';

  @override
  String get onDeviceRemove => 'הסרה';

  @override
  String get onDeviceFinishSetupTitle => 'סיים את ההגדרה כדי לראות את התמלולים';

  @override
  String get onDeviceFinishSetupBody =>
      'הגעת למכסה של החודש. Omi עדיין מקליט ושומר שמע בטלפון שלך. הורידו את מודל הדיבור והוא ישלים את הפער.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'הורדה של $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'הטלפון הזה עדיין לא יכול להריץ את מודל הדיבור. השמע נשאר שמור עד שהשימוש יתאפס או שתשדרגו.';

  @override
  String get onDeviceEntrySubtitle => 'כשמגיעים למכסה, תמלל בטלפון הזה';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% בשימוש · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% בשימוש · נותרו כ-$hours שעות הקלטה · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'קבלו עוד שימוש';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'מכין את הדיבור · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'הקלטה, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · ממתין לתמלול';
  }

  @override
  String get heldAudioLiveTitle => 'התמלול בענן מושהה';

  @override
  String get heldAudioLiveBody => 'הגעת למכסה של החודש. Omi ממשיך להקליט.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes דק הוקלטו מאז המכסה';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration בהמתנה';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration של הקלטות ממתינות לתמלול';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ועוד $count',
      one: 'ועוד 1',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'מתמללים את ההקלטות הממתינות שלך';

  @override
  String get processingPaused => 'העיבוד הושהה. הגעת למגבלה של החודש.';

  @override
  String get processingStored => 'ההקלטות שלך נשמרות למועד מאוחר יותר.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% מהזמן של החודש הזה.';
  }

  @override
  String get processingNewestFirst => 'נעבד תחילה את ההקלטות החדשות ביותר עד לגבול המכסה הזמינה. השאר יישארו בהמתנה.';

  @override
  String get processingProgress => 'ההקלטות הממתינות שלך בעיבוד…';

  @override
  String get waitingForTranscriptionAllowance => 'בהמתנה למכסת תמלול זמינה';

  @override
  String get processingDeferred => 'ממתין לעיבוד';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count שיחות בהמתנה',
      one: 'שיחה אחת בהמתנה',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'נשמרו $saved מתוך $total של אודיו';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi ממשיך להקליט';

  @override
  String get episodeNow => 'עכשיו';

  @override
  String episodeLiveFor(String duration) {
    return 'בשידור חי · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count רגעים',
      one: 'רגע אחד',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'רגעים';

  @override
  String get episodeFollowUps => 'המשך טיפול';

  @override
  String get episodeOpenTranscript => 'פתח תמליל';

  @override
  String get episodeSoFar => 'עד כה';

  @override
  String get episodeUpdatedJustNow => 'עודכן עכשיו · הערות מלאות בסיום';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'עודכן לפני $minutes דק׳ · הערות מלאות בסיום';
  }

  @override
  String get episodeNotesUnavailable => 'ההערות בזמן אמת אינן מתעדכנות. בינתיים אפשר לצפות בתמלול.';

  @override
  String episodeCaptureFor(String duration) {
    return 'הקלטה · $duration';
  }

  @override
  String get episodePrevious => 'הפרק הקודם';

  @override
  String captureChunksPending(int pending) {
    return 'מקטעים ממתינים: $pending';
  }

  @override
  String get episodeNotesSoon => 'ההערות יופיעו אחרי הדקות הראשונות של השיחה.';

  @override
  String get episodeWrapUpNow => 'סכם עכשיו';

  @override
  String get episodeWrapsUpHint => 'Omi יסכם את זה כשתעבור הלאה';

  @override
  String episodeTaskCaptured(String text) {
    return 'משימה זוהתה: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'תזכורת זוהתה: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'המשימה נשמרה: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'מוסיף $duration מה-Omi שלך';
  }

  @override
  String get episodeListeningNow => 'מאזין עכשיו';

  @override
  String get deviceHeardToday => 'נשמע היום';

  @override
  String get deviceToSync => 'לסנכרון';

  @override
  String get deviceRightNow => 'כרגע';

  @override
  String deviceLiveEpisode(String duration) {
    return 'פרק חי · $duration';
  }

  @override
  String get deviceCatchingUp => 'משלים פערים';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done מתוך $total דק׳';
  }

  @override
  String get deviceControls => 'פקדים';

  @override
  String homeBackgroundLine(String items) {
    return 'גם: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'לחץ על הכפתור ב‑Omi';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'לחיצה קצרה אחת. ואז שאל מה שתרצה.';

  @override
  String get deviceOnboardingAskNowTitle => 'שאל את השאלה שלך';

  @override
  String get deviceOnboardingAskNowSubtitle => 'אמור זאת בקול. Omi מקשיב.';

  @override
  String get deviceOnboardingPressAgainHint => 'סיימת? לחץ שוב על הכפתור כדי לשלוח.';

  @override
  String trialUpsellTitle(int days) {
    return 'נסו את Omi Pro בחינם ל‑$days ימים';
  }

  @override
  String get trialUpsellCardNote => 'כדי להתחיל, הוסיפו כרטיס. היום לא תשלמו כלום.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'אחרי $days ימים התוכנית בתשלום מתחילה במחיר שלמטה, אלא אם תבטלו לפני כן. ביטול דרך הגדרות, ואז תוכנית ושימוש.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'קבל ניסיון של $days ימים';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'התחל ניסיון חינם של $days ימים';
  }

  @override
  String get pairingPowerOnTitle => 'הדליקו את ה-Omi';

  @override
  String get pairingPowerOnSubtitle => 'לחץ פעם אחת על הכפתור והשאר אותו קרוב לטלפון.';

  @override
  String get walkthroughBackgroundRecordingNote => 'זהו. Omi ימשיך להקליט את השיחות שלך ברקע.';

  @override
  String get noThanks => 'לא, תודה';

  @override
  String get recapInTheBackground => 'ברקע';

  @override
  String retentionOfferAccept(int percent) {
    return 'הישארו עם $percent% הנחה';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'הישארו ושלמו $price לחודש ב-$months החודשים הבאים.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'בוצע. $percent% הנחה ב-$months החודשים הבאים.';
  }

  @override
  String get othersSpeakerLabel => 'אחרים';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'בוצע';

  @override
  String get openLoopAnswerRemind => 'הזכר לי מאוחר יותר';

  @override
  String get openLoopAnswerDrop => 'ותר על זה';

  @override
  String get syncRejectionInvalidDate => 'תאריך הקלטה לא תקין';

  @override
  String get syncDeleteKeptUploading => 'חלקים מסוימים עדיין בהעלאה ונשמרו';

  @override
  String get syncRejectionServer => 'נדחה על ידי השרת';

  @override
  String get syncRejectionTooLarge => 'גדול מדי';

  @override
  String get syncCardUploadsPaused => 'ההעלאות הושהו לרגע. הן יימשכו אוטומטית.';

  @override
  String episodeContinues(Object title) {
    return 'ממשיך את “$title”';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· מ-$time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'הפתקים מתחילים כשמגיע התמליל הסופי.';

  @override
  String livePreviewBehind(Object duration) {
    return 'התמליל הסופי בפיגור של כ-$duration';
  }

  @override
  String get livePreviewCatchingUp => 'התמליל הסופי מתעדכן';

  @override
  String get livePreviewNoEngineBody => 'המילים שלך מופיעות כאן דקה או שתיים אחרי שאמרת אותן.';

  @override
  String get livePreviewOnPhoneDivider => 'ממש עכשיו, בטלפון הזה';

  @override
  String get livePreviewTurnOnLiveText => 'הפעל טקסט חי';

  @override
  String get onTheWayUploadsByItself => 'מעלה לבד. השיחות מושלמות בהדרגה כשההקלטות מגיעות.';

  @override
  String get onTheWayUploadsWhenOnline => 'מעלה לבד ברגע שתחזור החיבור. השיחות מושלמות בהדרגה כשההקלטות מגיעות.';

  @override
  String get onTheWayDayUploading => 'מועלה';

  @override
  String get onTheWayDayNext => 'הבא בתור';

  @override
  String get onTheWayDayQueued => 'בתור';

  @override
  String get onTheWayNoDate => 'ללא תאריך';

  @override
  String get onTheWayFootnote => 'הקלטות שנכשלות ממשיכות לנסות שוב ברקע. כל מה שלא ניתן לתמלול מדווח לנו אוטומטית.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הקלטות עדיין לא הועלו. מחיקה עכשיו תגרום לאובדן שלהן — השאירו את האפליקציה פתוחה עד לסיום ההעלאה.',
      one: 'הקלטה אחת עדיין לא הועלתה. מחיקה עכשיו תגרום לאובדנה — השאירו את האפליקציה פתוחה עד לסיום ההעלאה.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'בדקו מה יקרה לנתונים שלכם לפני שתעזבו.';

  @override
  String get deletePauseConfirmation => 'Omi מושהה. תוכלו לחדש את ההקלטה בכל עת.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הקלטות עדיין בעיבוד. הן נשמרות בחשבונך למשך ',
      one: 'הקלטה אחת עדיין בעיבוד. היא נשמרת בחשבונך למשך ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days ימים.',
      one: 'יום אחד.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'הזיכרונות והשיחות שלכם יימחקו לאחר $days ימים.',
      one: 'הזיכרונות והשיחות שלכם יימחקו לאחר יום אחד.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'החיבור לאפליקציות ולאינטגרציות שלכם ינותק מיד.';

  @override
  String get deleteSubscriptionImmediately => 'המינוי שלכם יבוטל מיד.';

  @override
  String get deleteRestoreTitle => 'החשבון שלכם ממתין למחיקה';

  @override
  String get deleteRestoreSubtitle => 'שיניתם את דעתכם? שחזרו את החשבון לפני שיימחק.';

  @override
  String get deleteRestoreKeepData => 'שחזרו את הזיכרונות והשיחות שלכם.';

  @override
  String get deleteRestoreBillingNotice =>
      'המינוי שלכם יישאר מבוטל. לאחר השחזור, חברו מחדש את האפליקציות והאינטגרציות.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'נותרו לך $days ימים לשחזר את החשבון שלך.',
      one: 'נותר לך יום אחד לשחזר את החשבון שלך.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'שחזור החשבון שלי';

  @override
  String get deleteFinishButton => 'סיום המחיקה';

  @override
  String get deleteFinishNowButton => 'מחקו את החשבון שלי עכשיו';

  @override
  String get deleteFinishNowWarning => 'פעולה זו תסיים את תקופת השחזור. החשבון שלכם וההקלטות שבו יימחקו לצמיתות.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'נותר לך פחות מיום לשחזר את החשבון שלך.';

  @override
  String get deleteFinishNowTitle => 'למחוק את החשבון שלך?';

  @override
  String get syncHealthAlerts => 'התראות תקינות סנכרון';

  @override
  String get syncHealthAlertsDescription => 'התראה אם Omi לא סנכרן הקלטות במשך יותר מיממה';

  @override
  String get syncStallAlertTitle => 'Omi לא מסתנכרן';

  @override
  String syncStallAlertBody(int hours) {
    return 'לא סונכרנו הקלטות מה-Omi שלך במשך יותר מ-$hours שעות. פתח את Omi כדי לבדוק את חיבור המכשיר.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi לא מסתנכרן';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'לא סונכרנו הקלטות במשך יותר מ-$hours שעות';
  }

  @override
  String get yearlySwitchTitle => 'מעבר לתשלום שנתי';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'חסכו $amount בשנה';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'חסכו $amount בשנה עם תשלום שנתי';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'שנתי: $monthly לחודש בשנה הראשונה';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'חיוב שנתי: $price לשנה הראשונה, ואז $yearly לשנה';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'אותה תוכנית, תשלום פעם בשנה';

  @override
  String get yearlySwitchPlanLabel => 'תוכנית';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price לשנה';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'שנה ראשונה';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly לחודש, $price בשנה';
  }

  @override
  String get yearlySwitchDueToday => 'לתשלום היום';

  @override
  String get yearlySwitchRenews => 'מתחדש';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date ב-$price';
  }

  @override
  String get yearlySwitchCreditNote => 'כולל זיכוי על יתרת החודש.';

  @override
  String get yearlySwitchDeclined => 'התשלום נדחה. נשארת בתשלום חודשי.';

  @override
  String get yearlySwitchFailed => 'המעבר נכשל. נשארת בתשלום חודשי.';

  @override
  String get yearlySwitchPreviewFailed => 'לא ניתן היה לטעון את המחיר.';

  @override
  String get yearlySwitchUnavailable => 'תשלום שנתי אינו זמין כרגע לתוכנית שלך.';

  @override
  String get yearlySwitchDoneTitle => 'עברת לתשלום שנתי';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'חויבו היום $amount. מתחדש ב-$date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'שלחו את ההודעה באפליקציית $app. המסך הזה יתעדכן ברגע ש-Omi יקבל אותה.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'קבלו קוד חדש ושלחו אותו מ$app.';
  }

  @override
  String get episodeWritingNotes => 'כותבים הערות…';

  @override
  String get homeStepTranscribing => 'מתמללים…';

  @override
  String get episodeWritingNotesDetail => 'קודם מסיימים את התמלול. אפשר לעזוב את הדף.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'מכסה עד $time · הערות מלאות בסיום';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'תומלל עד $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration נשמרו';
  }

  @override
  String get liveAudioSavedDetail => 'הדוברים והתמליל הסופי יופיעו כאן במהלך ההעלאה.';

  @override
  String get searchNoiseFilter => 'קטעים קצרים';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count שיחות',
      one: 'שיחה אחת',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count מקומות',
      one: 'מקום אחד',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'הצג את כל $count';
  }

  @override
  String get reviewChangeSeeEvidence => 'הצג ראיות';

  @override
  String get reviewChangeViewTask => 'הצג משימה';

  @override
  String get dreamReportShadowBanner =>
      'מצב תצוגה מקדימה: Dream מראה מה היה משנה, אבל שום דבר בחשבון שלך לא משתנה בינתיים.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'נקראו $records פריטים · $tokens אסימונים';
  }

  @override
  String get dreamReportFeedback => 'דווח לצוות Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count מתוך $limit הרצות היום';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count שינויים ממתינים',
      one: 'שינוי אחד ממתין',
      zero: 'אין שינויים ממתינים',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count שינויים ישנים יותר דולגו',
      one: 'שינוי ישן אחד דולג',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count דוחות נעצרו מטעמי פרטיות',
      one: 'דוח אחד נעצר מטעמי פרטיות',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → טלפון';

  @override
  String get syncStepLabelUpload => 'העלאה';

  @override
  String get syncStepLabelTranscribe => 'תמלול';

  @override
  String get syncDetailsForSupport => 'לתמיכה';

  @override
  String get episodeOnDeviceNotesFootnote => 'נערכות בטלפון שלך בזמן שאתה מדבר. הפתקים המלאים מגיעים עם התמליל הסופי.';

  @override
  String get episodeOnThisPhone => 'בטלפון הזה';

  @override
  String get livePreviewNoEngineTitle => 'מקליט בבטחה';

  @override
  String get onTheWayDetailsForSupport => 'פרטים לתמיכה';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count קטעים קצרים הוסתרו',
      one: 'קטע קצר 1 הוסתר',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'הצג';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'הסתר $count קטעים קצרים',
      one: 'הסתר קטע קצר 1',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'החל על כל ההקלטה';

  @override
  String get speakerSelectionChanged => 'הדובר השתנה. יש לבחור שוב את השורות.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'ההקלטה גדולה מדי. בחרו פחות שורות בשיחה אחת.',
        'partial': 'חלק מהשורות נשמרו. בחרו את הנותרות ונסו שוב.',
        'other': 'חלק מהשורות נשמרו. בחרו את הנותרות ונסו שוב.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'שונו שמות של $count שורות בשיחות הזמינות בלבד.',
      one: 'שונו שמות של 1 שורות בשיחות הזמינות בלבד.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'שורות נוספות של הקול הזה (כיסוי ההקלטה לא אושר)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'מסיימים…';

  @override
  String get buildAndShareApp => 'בנה ושתף אפליקציה מותאמת אישית';

  @override
  String get membersAndCounting => '8000+ חברים וסופר.';

  @override
  String get privacyIntro =>
      'ב-Omi, אנחנו מתחייבים להגן על הפרטיות שלך. דף זה מאפשר לך לשלוט בכיצד הנתונים שלך מאוחסנים ומשומשים.';

  @override
  String get dataProtectionDesc =>
      'הנתונים שלך מאובטחים כברירת מחדל בהצפנה חזקה. בדוק את ההגדרות שלך ואפשרויות הפרטיות העתידיות להלן.';

  @override
  String get transcriptionConfig => 'קבע ספק STT';

  @override
  String get importDataConfig => 'ייבא נתונים ממקורות אחרים';

  @override
  String get understandingSubtitle => 'מילים שהובנו מהשיחות שלך.';

  @override
  String get rememberingSubtitle => 'עובדות ופרטים שנזכרו עבורך.';

  @override
  String get debugLogsDesc => 'עוזר לאבחן בעיות';

  @override
  String get deleteKnowledgeGraphMessage =>
      'פעולה זו תמחק את כל נתוני גרף הידע הנגזרים (צמתים וחיבורים). הזיכרונות המקוריים שלך יישארו בטוחים. הגרף יוחדש לאורך זמן או בעת הבקשה הבאה.';

  @override
  String get deleteKnowledgeGraphDesc => 'נקה את כל הצמתים וההתחברויות';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'כשהמודל שלנו משתפר, אנחנו יכולים לספק תוצאות תמלול טובות יותר לההקלטות שלך.';

  @override
  String get bestInClassTranscription => 'תמלול מהטובים ביותר ללא הגדרה';

  @override
  String get optimizedForConversation => 'מותאם לשיחה';

  @override
  String get highAccuracy => 'דיוק גבוה';

  @override
  String get privacyFirst => 'פרטיות קודם כל';

  @override
  String get keepGoing => 'המשך, אתה עושה טוב מאוד';

  @override
  String get personalGrowthJourney => 'מסע הצמיחה האישי שלך עם בינה מלאכותית שמקשיבה לכל מילה שלך.';

  @override
  String get memoryAllowUse => 'אפשר שימוש';

  @override
  String get memoryDontUse => 'אל תשתמש';

  @override
  String get alwaysInContext => 'תמיד בהקשר';

  @override
  String get firmwareBatteryAbove15 => 'סוללה מעל 15%';

  @override
  String get configureSttProvider => 'הגדר ספק STT';

  @override
  String get clearAllNodesAndConnections => 'נקה את כל הצמתים והחיבורים';

  @override
  String get welcomeToOmiDescription => 'ברוכים הבאים ל-Omi! עוזר ה-AI שלך מוכן לסייע לך בשיחות, משימות ועוד.';

  @override
  String get conversationsProcessedAutomatically => 'שיחות מעובדות באופן אוטומטי';

  @override
  String get getInsightsInstantly => 'קבל תובנות וסיכומים באופן מיידי';

  @override
  String get dailyScoreDescription => 'ניקוד שיעזור לך\nלהתמקד בביצוע.';

  @override
  String get startConversation => 'התחל שיחה והנח הקסם יתחיל';

  @override
  String get wearableAiCompanion => 'בן לוויה AI ללבישה';

  @override
  String get organizeAndControlMemories => 'ארגן ושלוט בזיכרונות';

  @override
  String get setAllMemoriesToPrivate => 'הגדר את כל הזיכרונות לגלויות פרטיות';

  @override
  String get setAllMemoriesToPublic => 'הגדר את כל הזיכרונות לגלויות ציבוריות';

  @override
  String get selectPreferredLanguageForBestExperience => 'בחר את השפה המועדפת עליך לחוויית Omi הטובה ביותר';

  @override
  String get enableFeaturesForBestExperience => 'הפעל תכונות לחוויית Omi הטובה ביותר בהתקנה שלך.';

  @override
  String get deliveryTimeDescription => 'כמתי תקבל את הסיכום היומי שלך';

  @override
  String get configureSTTProvider => 'הגדר ספק STT';

  @override
  String get setConversationEndDescription => 'הגדר מתי שיחות מסתיימות באופן אוטומטי';

  @override
  String get clearNodesDescription => 'נקה את כל הצמתים וההתחברויות';

  @override
  String get deleteKnowledgeGraphWarning =>
      'זה ימחק את כל נתוני גרף הידע שהוכלו. הזיכרונות המקוריים שלך נשמרים בבטחון.';

  @override
  String get createAndShareYourApp => 'צור ושתף את האפליקציה שלך';

  @override
  String get e2eeDescription =>
      'הצפנה מקצה לקצה היא התקן הזהב לפרטיות. כאשר זה מופעל, הנתונים שלך מוצפנים בהתקן שלך לפני שהם נשלחים לשרתים שלנו. זה אומר שאף אחד, אפילו Omi, לא יכול לגשת לתוכן שלך.';

  @override
  String get secureEncryptionDescription =>
      'הנתונים שלך מוצפנים עם מפתח ייחודי לך בשרתים שלנו, מתוחזקים על Google Cloud. זה אומר שהתוכן הגולמי שלך לא נגיש לאף אחד, כולל צוות Omi או Google, ישירות מ-DB.';

  @override
  String get e2eeCardDescription => 'הפעל לאבטחה מקסימלית שבה רק אתה יכול לגשת לנתונים שלך. לחץ כדי ללמוד עוד.';

  @override
  String get yourOmiUnleashed => 'ה-Omi שלך, משוחרר. עברו ללימיטציה עבור אפשרויות אינסופיות.';

  @override
  String get privacyIntroText =>
      'ב-Omi, אנחנו לוקחים את הפרטיות שלך ברצינות רבה. אנחנו רוצים להיות שקופים לגבי הנתונים שאנחנו אוספים וכיצד אנחנו משתמשים בהם כדי לשפר את המוצר שלך. הנה מה שאתה צריך לדעת:';

  @override
  String get commitmentText =>
      'אנחנו מחויבים להשתמש בנתונים שאנחנו אוספים רק כדי לעשות את Omi למוצר טוב יותר בשבילך. הפרטיות והאמון שלך הם חיוניים לנו.';

  @override
  String get thankYouText =>
      'תודה על היותך משתמש מוערך של Omi. אם יש לך שאלות או חששות, אתה מוזמן לפנות אלינו ל-team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'זה יימחק את כל נתוני תרשים הידע הנגזרות (צמתים וחיבורים). הזכרונות המקוריים שלך יישארו בטוחים. התרשים יבנה מחדש לאורך זמן או בבקשה הבאה.';

  @override
  String get howPeopleWorks =>
      'ברגע שנוצרת אדם, אתה יכול ללכת לתמלול שיחה, ולהקצות להם את הקטעים המתאימים שלהם, בדרך זו Omi יוכל גם לזהות את הדיבור שלהם!';

  @override
  String get buildAndShareYourCustomApp => 'בנה ושתף את האפליקציה המותאמת שלך';

  @override
  String get onboardingChooseYourPreference => 'בחר את ההעדפה שלך';

  @override
  String get onboardingGrantRequiredAccess => 'הגרם גישה נדרשת';

  @override
  String get apiEnvironmentDescription => 'בחר איזו backend להתחבר אליה';

  @override
  String get phoneCallsUpsellFeature4 => 'השיחות שלך נשמרות פרטיות ובטוחות';

  @override
  String get omisStorageDesc =>
      'כאשר ה-Omi שלך לא מחובר לטלפון, הוא מאחסן אודיו מקומית בזיכרון המובנה שלו. אתה לעולם לא מאבד הקלטה.';

  @override
  String get permissionsSetupDescription => 'הפעל כמה הרשאות כדי ש-Omi יוכל לעשות הקסם שלו.';

  @override
  String get architectSubtitle => 'AI למשתמשים מתקדמים — אלפי שיחות + אוטומציה חכמה';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current מתוך $total';
  }

  @override
  String get newestFirst => 'החדשות ביותר תחילה';

  @override
  String get backgroundModeNote => 'כרגע עובד רק עם מכשירי Omi ומשתפר באופן מתמיד.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'לא הוקלט ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'בדיקה מהירה של קולות מהיומיים האחרונים';

  @override
  String transcriptionsPendingCount(int count) {
    return 'תמלילים ממתינים $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi לא שולח שמע — הקישו כדי להתחבר מחדש';

  @override
  String get capturePendantDisconnectedDetail =>
      'התליון איבד את החיבור לטלפון הזה. Omi יתחבר מחדש מעצמו כשהתליון דלוק וקרוב. כל מה שהוקלט עד עכשיו שמור.';

  @override
  String get capturePendantDisconnectedShort => 'Omi יתחבר מחדש מעצמו';

  @override
  String pinPersonSubtitle(String name) {
    return 'השאר את $name בראש הרשימה וצפה לו בשיחות שלך';
  }

  @override
  String get pinPersonHonestLine => 'Omi שואל לפני התאמת קולות דומים.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return '\"כן\" מעלה את רמת הביטחון ב-$name.';
  }

  @override
  String get localCopiesSection => 'עותקים מקומיים';

  @override
  String get forYou => 'בשבילך';

  @override
  String get stopThese => 'הפסקת אלה';

  @override
  String get addToTasks => 'הוספה למשימות';

  @override
  String get showInTranscript => 'הצגה בתמלול';

  @override
  String tentativeTaskDueDate(String date) {
    return 'מועד יעד משוער $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'מועד יעד זמני $date';
  }

  @override
  String get openTask => 'פתיחת משימה';

  @override
  String get completeTask => 'השלמת משימה';

  @override
  String get reopenTask => 'פתיחה מחדש של משימה';

  @override
  String get addingToTasks => 'מוסיף למשימות';

  @override
  String get taskAddedToTasks => 'המשימה נוצרה';

  @override
  String get completedStatus => 'הושלם';

  @override
  String get notCompletedStatus => 'בהמתנה';

  @override
  String get referralAffiliate => 'תוכנית שותפים';

  @override
  String get referralCampaignTerms =>
      'חברים מקבלים 10% הנחה על מכשירי Omi. הרכישות של 2 החברים השונים הראשונים פותחות 2 חודשי Pro, והרכישות של 3 החברים השונים הבאים עוד 3. עד 5 חברים ו-5 חודשים בסך הכול.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months חודשי Pro · $count/$target רכישות';
  }

  @override
  String get referralClaim => 'קבלת פרס';

  @override
  String referralClaimed(int months) {
    return 'התקבלו $months חודשי Pro';
  }

  @override
  String get referralRewardPending => 'הפרס נשמר עד לסיום המנוי בתשלום.';

  @override
  String get referralCampaignTitle => 'המליצו על Omi. קבלו Pro בחינם.';

  @override
  String get referralCampaignSubtitle => '10% הנחה על Omi בשבילם. עד 5 חודשי Pro בשבילך.';

  @override
  String get referralShareInvite => 'שיתוף הזמנה';

  @override
  String get referralYourRewards => 'התגמולים שלך';

  @override
  String get referralRewardFirstTitle => 'חודשיים של Pro';

  @override
  String get referralRewardFirstDetail => 'כש-2 חברים קונים Omi';

  @override
  String get referralRewardSecondTitle => 'עוד 3 חודשים';

  @override
  String get referralRewardSecondDetail => 'כשעוד 3 חברים קונים';

  @override
  String get referralClaimShort => 'קבלה';

  @override
  String get paymentDeclinedTitle => 'הכרטיס שלך נדחה';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'עדכנו את הכרטיס או קבלו שוב את $plan ב-$price לחודש';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'התשלום השנתי שלך בסך $yearly לא עבר. ב-$date או לאחר מכן נעביר אותך לתוכנית החודשית במחיר $monthly לחודש. עדכן את הכרטיס כדי להישאר בתוכנית השנתית, או בטל ב-$settings.';
  }

  @override
  String get monthlyMoveTitle => 'עברת לתוכנית החודשית';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'ב-$date חויבו $price והתוכנית מתחדשת מדי חודש. אפשר לבטל ב-$settings. לקבלת החזר, כתוב אל $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'התוכנית שלך ב-Omi לא התחילה. עדכן את הכרטיס כדי להפעיל אותה.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'עדכנו את הכרטיס כדי להמשיך ליהנות מ־$plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'עדכנו את הכרטיס כדי לקבל שוב את $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'כולל משימות מקושרות';

  @override
  String get hasTasksFilter => 'עם משימות';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'העדכון לא הותקן. התליון שלך ממשיך לעבוד עם הקושחה הנוכחית ($version). במקום לנסות שוב את העדכון, פנה לתמיכה.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'מעבר לתשלום חודשי';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price לחודש';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'מחליף את החיוב השנתי שלא שולם בסך $yearly. מתחדש מדי חודש. אפשר לבטל בכל עת.';
  }

  @override
  String get monthlySwitchDeclined => 'התשלום נדחה. התוכנית שלך לא השתנתה.';

  @override
  String get monthlySwitchUnavailable => 'המעבר אינו זמין כרגע. עדכנו את הכרטיס במקום.';

  @override
  String get monthlySwitchDoneTitle => 'עברת לתשלום חודשי';

  @override
  String monthlySwitchDoneBody(String price) {
    return '$price שולמו היום. מתחדש מדי חודש.';
  }

  @override
  String get processingDeleteScopeChanged => 'רשימת העיבוד השתנתה. יש לבדוק את הרשימה ולנסות שוב.';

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
      other: '$limitString דקות חינם',
      one: 'דקת חינם $limitString',
    );
    return 'נוצלו $usedString מתוך $_temp0';
  }

  @override
  String freeMinutesResets(String date) {
    return 'מתאפס ב-$date';
  }

  @override
  String get freeCapBody => 'התמלול החינמי שלך בענן הושהה.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'תמלול בענן ללא הגבלה';

  @override
  String get freeCapProAccuracy => 'הדיוק הטוב ביותר';

  @override
  String get freeCapProWaiting => 'מתמלל את ההקלטות הממתינות שלך';

  @override
  String get planChoiceRowTitle => 'בחרו איך להמשיך בתמלול';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro או בטלפון הזה';

  @override
  String get freeCapPhoneSubtitle => 'חינם. נשאר פעיל עד שתחזרו.';

  @override
  String get transcribingOnThisPhone => 'מתמלל בטלפון הזה';

  @override
  String get getPro => 'קבלו Pro';

  @override
  String get unlock => 'ביטול נעילה';

  @override
  String get transcribeWith => 'תמלול באמצעות';

  @override
  String get omiCloud => 'הענן של Omi';

  @override
  String get thisPhone => 'הטלפון הזה';

  @override
  String get onDeviceReady => 'מוכן';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'נותרו $left מתוך $limit דק׳ · מתאפס ב-$date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes דקות ענן זמינות';
  }

  @override
  String get switchBack => 'חזרה';

  @override
  String get setUpThisPhone => 'הגדרת הטלפון הזה';

  @override
  String get speechRecognition => 'זיהוי דיבור';

  @override
  String get audioStaysOnPhone => 'השמע נשאר בטלפון שלך';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'הורדה של $size MB';
  }

  @override
  String get downloadNow => 'הורדה עכשיו';

  @override
  String get onWifiLater => 'מאוחר יותר ב-Wi-Fi';

  @override
  String get conversationWritingSummary => 'כותבים את הסיכום שלך…';

  @override
  String get onTheWayServerWork => 'עבודה שדווחה מהשרת';

  @override
  String get finishNothingToProcess => 'עדיין אין מה לעבד.';

  @override
  String get finishStillProcessing => 'עדיין בעיבוד. זה יופיע במסך הבית.';

  @override
  String get finishBackToHome => 'חזרה למסך הבית';

  @override
  String get conversationSummaryWhenItEnds => 'סיכום כשהשיחה הזו תסתיים';

  @override
  String get deviceUploadsWaitingOnServer => 'העלאות שממתינות בשרת';

  @override
  String get syncSectionUploaded => 'הועלו';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'האודיו שלך נשמר בבטחה במכשיר או בטלפון שלך';

  @override
  String conversationSummaryThrough(String time) {
    return 'סיכום עד $time';
  }

  @override
  String get conversationRecentTranscript => 'תמלול אחרון';

  @override
  String get finishAlreadySaved => 'כבר נשמר. השיחה נמצאת במסך הבית.';

  @override
  String get finishAudioNotReceived => 'האודיו עדיין בדרך.';

  @override
  String get finishFailedOffline => 'הפעולה לא עברה. האודיו שלך בטוח.';

  @override
  String get finishFailed => 'הפעולה לא עברה. האודיו שלך בטוח.';

  @override
  String get micBlockedCannotRecord => 'יש לאפשר למיקרופון להקליט.';

  @override
  String get couldNotStartRecording => 'לא הצלחנו להתחיל את ההקלטה.';

  @override
  String get restorePurchasesFailed => 'לא הצלחנו לבדוק את המסלול שלך.';

  @override
  String get firmwareCheckFailed => 'לא הצלחנו לבדוק עדכונים.';

  @override
  String get conversationStillPublic => 'השיחה עדיין משותפת בקישור.';

  @override
  String get goalSaveFailed => 'לא הצלחנו לשמור את היעד שלך.';

  @override
  String get goalDeleteFailed => 'לא הצלחנו למחוק. היעד הוחזר.';

  @override
  String get goalsLoadFailed => 'לא הצלחנו לטעון את היעדים שלך.';

  @override
  String get missingTargetEndedRecording => 'ההקלטה הזו הסתיימה.';

  @override
  String get missingTargetMemory => 'הזיכרון הזה לא נמצא.';

  @override
  String get missingTargetTask => 'המשימה הזו לא נמצאה.';

  @override
  String get missingTargetConversation => 'לא הצלחנו לפתוח את השיחה הזו.';

  @override
  String get couldNotRefreshConversations => 'לא הצלחנו לרענן.';

  @override
  String get connectDeviceForOfflineSync => 'יש לחבר את ה-Omi כדי לסנכרן.';

  @override
  String get useDifferentAccountMessage => 'תיצא מהחשבון, והגדרות ה-Omi בטלפון הזה יאופסו.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'המשקפיים לא נמצאו. האם הן דלוקות?';

  @override
  String get couldNotMoveTask => 'לא הצלחנו להעביר את המשימה.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'נמחקו. $count משימות נעולות נשמרו.',
      one: 'נמחקו. משימה נעולה אחת נשמרה.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'לא הצלחנו לשמור את השינוי.';

  @override
  String get couldNotLoadNotificationSettings => 'לא הצלחנו לטעון את ההגדרות שלך.';

  @override
  String get waitForOmiToFinish => 'המתן עד ש-Omi יסיים.';

  @override
  String get voiceNoteTooShort => 'קצר מדי. החזק כדי להקליט.';

  @override
  String get submitAppMissingFields => 'הוסף שם, תיאור, תמונה, קטגוריה ויכולת כדי לשלוח.';

  @override
  String get appSetupNotFinished => 'ההגדרה עדיין לא הושלמה.';

  @override
  String get finishNothingKeptTitle => 'אין מה לשמור';

  @override
  String get submitAppFinishDetails => 'השלם את פרטי היכולת והתמחור למעלה כדי לשלוח.';

  @override
  String get finishNothingNew => 'עדיין אין משהו חדש.';

  @override
  String get takingLongerThanUsual => 'לוקח יותר זמן מהרגיל. השיחה תופיע במסך הבית.';

  @override
  String get couldNotCheckOnIt => 'לא הצלחנו לבדוק. נסה שוב.';

  @override
  String get upgradeToOpenThisOne => 'שדרג כדי לפתוח את השיחה הזו.';

  @override
  String get missingTargetConversationGone => 'השיחה נמחקה.';

  @override
  String get cantConnectRightNow => 'לא ניתן להתחבר כרגע.';

  @override
  String get loadOlderFailed => 'לא הצלחנו לטעון פריטים ישנים יותר. הקש לניסיון חוזר.';

  @override
  String listeningWithDuration(String duration) {
    return 'מקשיב · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'המתן עד שההקלטה תסתיים כדי לשנות.';

  @override
  String get finishedSummaryReady => 'הסיכום מוכן';

  @override
  String get writingSummaryStatus => 'כותב סיכום…';

  @override
  String get stillWorkingOnIt => 'עדיין עובדים על זה.';

  @override
  String get deviceReadyToUse => 'מוכן לשימוש';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'הקושחה של המכשיר שלך ישנה מדי לעדכון הזה. יש לפנות לתמיכה לקבלת עזרה בעדכון המכשיר.';

  @override
  String get firmwareUpdateAppRequired =>
      'עדכון הקושחה הזה דורש גרסה חדשה יותר של אפליקציית Omi. יש לעדכן את האפליקציה מחנות האפליקציות שלך, ואז לבדוק שוב.';

  @override
  String get quietPayerTitle => 'אין הקלטות כבר 5 ימים';

  @override
  String get quietPayerMessage => 'בדקו את ה-Omi שלכם.';

  @override
  String get quietPayerCheck => 'בדיקה';

  @override
  String get playManageSubscription => 'ניהול המינוי';

  @override
  String get playBilledByGoogle => 'החיוב דרך Google Play';

  @override
  String get playPurchasePending => 'התשלום ממתין. Omi Pro יתחיל ברגע ש-Google Play יאשר אותו.';

  @override
  String get playRestoreOtherSignIn =>
      'מינוי Omi Pro שלך משויך לחשבון אחר. יש להיכנס לחשבון ששימש לרכישה או לפנות לתמיכה.';

  @override
  String get playRestoreUnavailable => 'לא ניתן לאמת את הרכישה. יש לנסות שוב או לפנות לתמיכה.';

  @override
  String get playRestoreSwitch => 'החלפת חשבון';

  @override
  String get playRestoreSupport => 'פנייה לתמיכה';

  @override
  String get playPurchaseOtherAccount => 'הרכישה הזו ב-Google Play שייכת לחשבון Omi אחר.';

  @override
  String get playPurchaseNotConfirmed => 'עדיין לא הצלחנו לאשר את הרכישה. ננסה שוב אוטומטית.';

  @override
  String get playRenewalTerms => 'מתחדש אוטומטית במחיר המוצג עד שתבטלו. ניתן לנהל או לבטל בכל עת ב-Google Play.';

  @override
  String get playPaidAppUnavailable => 'לא זמין ב-Android';

  @override
  String get pageNotAvailableInApp => 'הדף הזה לא זמין באפליקציה.';

  @override
  String get shopOrderPlacedCheckEmail => 'ההזמנה בוצעה. האישור נשלח לאימייל שלך.';

  @override
  String get prepaidCodeOnlyEntry => 'מימוש קוד ששולם מראש';

  @override
  String get prepaidCodeOnlyDiscountError => 'אפשר לממש כאן רק קודים ששולמו במלואם מראש.';

  @override
  String get prepaidCodeEntry => 'יש לך קוד?';

  @override
  String get prepaidCodeTitle => 'מימוש קוד';

  @override
  String get prepaidCodeFieldHint => 'הזינו את הקוד שלכם';

  @override
  String get prepaidCodeRedeem => 'מימוש';

  @override
  String get prepaidCodeRedeemed => 'הקוד מומש';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'הקוד הזה אינו תקף. בדקו אותו ונסו שוב.',
        'used': 'הקוד הזה כבר נוצל.',
        'expired': 'תוקף הקוד הזה פג.',
        'hasPlan': 'כבר יש לכם תוכנית. הקוד שלכם לא נוצל. ממשו אותו כשהתוכנית שלכם תסתיים.',
        'notPrepaid': 'לא ניתן לממש את הקוד הזה כאן. השתמשו בו כשתבחרו תוכנית.',
        'notEligible': 'לא ניתן להשתמש בקוד הזה בחשבון הזה.',
        'rateLimited': 'יותר מדי ניסיונות. נסו שוב מאוחר יותר.',
        'other': 'משהו השתבש. נסו שוב.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'החיוב מתבצע דרך omi.me. אפשר לבטל כאן בכל עת.';

  @override
  String get playStripeBilledOnWebShort => 'החיוב מתבצע דרך omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'התוכנית $plan שלך מושהית.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'המכשיר שלך כבר נמצא בגרסת הקושחה החדשה ביותר הנתמכת עבורו';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'סנכרן תחילה את ההקלטות שלך';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'חלק מההקלטות עדיין נמצאות במכשיר שלך. תן להן להשלים את הסינכרון לטלפון, ואז התחל את העדכון.';

  @override
  String get deleteFromServerTitle => 'למחוק מכל מקום?';

  @override
  String get deleteFromServerMessage =>
      'ההקלטה הזו הועלתה אך עדיין לא תומללה. מחיקתה מוחקת לצמיתות גם את העותק בשרתים של Omi, כך שלעולם לא תתומלל. לא ניתן לבטל פעולה זו.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'כבר תומללה. מחקו את השיחה שלה כדי להסיר אותה.';

  @override
  String get deletedRecordingWillBeProcessed => 'עיבוד ההקלטה יימשך. אפשר למחוק את השיחה כשתופיע.';

  @override
  String get deleteRecordingKeepsConversation => 'המחיקה כאן מסירה את העותק מהטלפון. שיחות מהקלטות שכבר תומללו נשארות.';

  @override
  String get batteryRestartToRefresh => 'הפעל מחדש את Omi כדי לרענן';

  @override
  String get transcriptHoldLineHint => 'לחצו לחיצה ארוכה על שורה כדי לתת שם למי שמדבר.';

  @override
  String get experimentalDesign => 'עיצוב ניסיוני';

  @override
  String get experimentalDesignDescription => 'נסו את העיצוב החדש לפני שהוא משוחרר.';

  @override
  String get endConversationShort => 'סיום';

  @override
  String get storageUploadedTitle => 'כבר הועלה';

  @override
  String get storageUploadedSubtitle => 'מתומלל. הסרת העותק בטלפון לא גורמת לאובדן.';

  @override
  String get storageFreeUpSpace => 'שחרור מקום';

  @override
  String get storageNotUploadedTitle => 'טרם הועלה';

  @override
  String get storageNotUploadedWarning => 'מחיקה תגרום לאיבוד האודיו הזה לצמיתות.';

  @override
  String get storageDeleteEverything => 'מחיקת הכול';

  @override
  String storageFreeUpTitle(String duration) {
    return 'שחרור $duration?';
  }

  @override
  String get storageFreeUpMessage => 'מסיר את העותק בטלפון של אודיו שכבר מתומלל. השיחות שלך נשמרות.';

  @override
  String get storageDeletePendingMessage => 'האודיו הזה לא הועלה, ולכן לא ניתן לשחזר אותו. הסנכרון מושהה בזמן המחיקה.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'מחיקת כל $duration של אודיו?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'כולל $duration שלא הועלה ולא ניתן לשחזר. הסנכרון מושהה בזמן המחיקה.';
  }

  @override
  String get storageDeleteAllUploadedMessage => 'מסיר את כל ההקלטות השמורות בטלפון הזה. השיחות שלך נשמרות.';

  @override
  String get storageClearStopping => 'עוצר סנכרון…';

  @override
  String storageClearDeleting(String progress) {
    return 'מוחק… $progress';
  }

  @override
  String get storageClearVerifying => 'בודק מה נשאר…';

  @override
  String storageClearDone(String duration) {
    return 'נמחקו $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'נמחקו $deleted. לא ניתן היה למחוק $remaining.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration עדיין נמצא ב-Omi שלך. חבר אותו ונסה שוב.';
  }

  @override
  String get storageClearFailed => 'המחיקה נכשלה. נסה שוב.';

  @override
  String get syncDetailsBeingChecked => 'עותקי גיבוי של שיחות שנשמרו';

  @override
  String get consentPromisesTitle => 'השיחות שלכם נשארות שלכם';

  @override
  String get consentPromiseEncrypted => 'המידע מוצפן בזמן העברה ובזמן אחסון.';

  @override
  String get consentPromiseOpenSource => 'Omi הוא בקוד פתוח, כך שכל אחד יכול לבדוק מה הוא עושה.';

  @override
  String get consentPromiseDeleteAnytime => 'אפשר למחוק כל שיחה או את כל הנתונים שלכם בכל עת.';

  @override
  String get consentPromiseNoTraining => 'שותפי הבינה המלאכותית שלנו לא מאמנים את המודלים שלהם על השיחות שלכם.';

  @override
  String get permissionPrimingBlocked => 'האפשרות הזו כבויה בהגדרות. כדי להשתמש בה, הפעילו אותה שם.';

  @override
  String get permissionPrimingNotificationsTitle => 'קבלו את העדכונים שלכם מיד כשהם מוכנים';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi שולח סיכומי שיחות, תזכורות למשימות ותשובות מהאפליקציות שלכם. אפשר לשנות זאת בכל עת בהגדרות.';

  @override
  String get permissionPrimingNotificationsCta => 'אישור התראות';

  @override
  String get permissionPrimingNotificationsSample => 'השיחה שלכם עם Sam: 3 פעולות המשך לשליחה';

  @override
  String get permissionPrimingLocationTitle => 'זכרו איפה הדברים קרו';

  @override
  String get permissionPrimingLocationBody =>
      'Omi משתמש במיקום שלך כדי לציין היכן התקיימו שיחות ולתת תשובות מקומיות בצ\'אט (כמו מזג אוויר ומקומות בסביבה) באמצעות AI וחיפוש באינטרנט. אפשר לשנות זאת בכל עת בהגדרות.';

  @override
  String get permissionPrimingLocationCta => 'אישור גישה למיקום';

  @override
  String get permissionPrimingLocationSample => 'קפה עם Sam · מרכז העיר';

  @override
  String get permissionPrimingBackgroundTitle => 'השאירו את Omi פעיל ברקע';

  @override
  String get pairingHavingTrouble => 'נתקלתם בבעיה?';

  @override
  String get pairingHoldCloseTitle => 'החזיקו את Omi קרוב לטלפון';

  @override
  String get pairingLookingForOmi => 'מחפש את Omi שלכם…';

  @override
  String get pairingConnecting => 'מתחבר…';

  @override
  String get pairingConnected => 'מחובר';

  @override
  String get pairingClosedCheckLight => 'אין אור? לחצו פעם אחת על הכפתור כדי להדליק אותו.';

  @override
  String get pairingClosedCheckCharge => 'עדיין אין אור? טענו אותו לכמה דקות.';

  @override
  String get pairingClosedCheckNear => 'החזיקו את המכשיר ליד הטלפון ונסו שוב.';

  @override
  String get pairingPickerClosed => 'לא נבחר מכשיר.';

  @override
  String get pairingReadyTitle => 'ה-Omi שלכם מוכן';

  @override
  String get firstMemoryListeningDevice => 'מקשיב דרך Omi';

  @override
  String get firstMemoryListeningPhone => 'מקשיב דרך הטלפון';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi זקוק למיקרופון כדי לשמוע אתכם.';

  @override
  String get firstMemoryAllowMicrophone => 'אישור גישה למיקרופון';

  @override
  String get firstMemoryCouldNotStart => 'Omi לא הצליח להתחיל להקשיב. אפשר לדלג על כך כרגע.';

  @override
  String get firstMemoryFreeTalkTitle => 'ספרו ל-Omi על השבוע שלכם';

  @override
  String get firstMemoryFreeTalkDevice => 'פשוט דברו. Omi כבר מקשיב, בלי צורך ללחוץ על כפתורים.';

  @override
  String get firstMemoryFreeTalkPhone => 'פשוט דברו. כרגע Omi מקשיב דרך הטלפון.';

  @override
  String get firstMemoryFreeTalkHints => 'לדוגמה: על מה אתם עובדים, מה אתם אוהבים לעשות או את מי תפגשו השבוע.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'המילים שלכם יופיעו כאן בזמן שתדברו.';

  @override
  String get pairingAddDevice => 'הוספת מכשיר';

  @override
  String get pairingAddDeviceHint => 'הפעילו את המכשיר והחזיקו אותו קרוב לטלפון, ואז הקישו על הוספת מכשיר.';

  @override
  String get pairingLookingForDevice => 'מחפש את המכשיר…';

  @override
  String get pairingConnectFailed => 'החיבור נכשל. בדוק שהנורה אדומה ושהמכשיר ליד הטלפון שלך, או בחר מכשיר אחר.';

  @override
  String get pairingPickerUnavailable => 'לא הצלחנו להתחיל בחיבור. נסו שוב בעוד רגע.';

  @override
  String get pairingSetupFailed => 'ההגדרה לא הושלמה. השאירו את המכשיר קרוב לטלפון ונסו שוב.';

  @override
  String get deviceOnboardingSkipStep => 'דילוג על השלב';

  @override
  String get voiceProfileNotesOnTheWay => 'ההערות שלכם בדרך למסך הבית';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi מקליט שיחה כרגע. פתחו אותה בראש מסך הבית והקישו על ״סיים שיחה״, ואז חזרו ללמד את Omi את הקול שלכם.';

  @override
  String playbackSkipBack(String seconds) {
    return '$seconds שניות אחורה';
  }

  @override
  String playbackSkipForward(String seconds) {
    return '$seconds שניות קדימה';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'זמן דיבור $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'הפעלת הקטע ב־$time';
  }

  @override
  String get speakerClipStop => 'עצירת הקטע';

  @override
  String playbackSpeedChange(String speed) {
    return 'שינוי המהירות ל־$speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'מה-Omi שלכם';

  @override
  String get deviceNotUploading => 'לא מועלה';

  @override
  String get deviceSafeOnPhone => 'בטוח בטלפון הזה';

  @override
  String deviceUploadingQueue(String duration) {
    return '$duration בהעלאה';
  }

  @override
  String get onTheWayMovingFromOmi => 'מעביר את השמע מה-Omi שלכם לטלפון הזה. השיחות מתמלאות כשהשמע מגיע.';

  @override
  String get uploadsNotGoingThrough => 'ההעלאות לא מצליחות';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הקלטות בטוחות בטלפון הזה. Omi ממשיך לנסות אוטומטית.',
      one: 'הקלטה אחת בטוחה בטלפון הזה. Omi ממשיך לנסות אוטומטית.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'לא ניתן להעלות';

  @override
  String get localAudioKeepRecent => '7 הימים האחרונים';

  @override
  String get localAudioKeepAlways => 'תמיד';

  @override
  String get localAudioKeepRecentSubtitle => 'שיחות אחרונות מופעלות מיד. עד 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'כל ההקלטות נשארות בטלפון הזה.';

  @override
  String get syncCardNoNewRecordings => 'אין הקלטות חדשות לסנכרון';

  @override
  String get deviceAlsoCatchingUp => 'מועבר מה-Omi שלכם';

  @override
  String localAudioKeepDays(int days) {
    return '$days ימים';
  }

  @override
  String get localAudioKeepUntilDeleted => 'עד שתמחקו אותו';

  @override
  String get localAudioKeepCurrentSubtitle => 'זו ההגדרה הנוכחית שלכם. בחרו אפשרות למטה כדי לשנות אותה.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'לשמור רק את 7 הימים האחרונים?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'שמע שגילו יותר מ-7 ימים יוסר מהטלפון הזה. השיחות שלכם יישארו, וגם כל שמע ש-Omi שומר בענן יישאר שם.';

  @override
  String get localAudioKeepRecentConfirmAction => 'הסרת שמע ישן';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הקלטות ממתינות',
      one: 'הקלטה אחת ממתינה',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'נשמרה בבטחה · בטל נעילה כדי לקרוא';

  @override
  String get homeLockedSubtitleNoPlans => 'שמורות בבטחה · העיבוד הושהה';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הערות ישנות',
      one: 'הערה ישנה אחת',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'לפני יותר מ-30 יום · לא נמחק';

  @override
  String get olderNotesTitle => 'ישנות מ-30 יום';

  @override
  String get olderNotesPlan => 'התוכנית החינמית מציגה הערות מ-30 הימים האחרונים. Pro מציג שוב את הישנות יותר.';

  @override
  String get freeHistoryNoticeTitle => 'להערות ישנות יותר יידרש Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'החל מ-$date, התוכנית החינמית מציגה הערות מ-$days הימים האחרונים. הערות ישנות יותר מוסתרות, לא נמחקות. Pro מציג שוב את כולן. אפשר לייצא הכול בכל עת בהגדרות, תחת $page.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'שום דבר לא נמחק. אפשר לייצא הכול בהגדרות, תחת $page.';
  }

  @override
  String get homeTakingLonger => 'לוקח יותר זמן מהרגיל';

  @override
  String get homeFinishingOpensWhenReady => 'תיפתח ברגע שתהיה מוכנה';

  @override
  String get activityOnThisPhone => 'בטלפון הזה';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'לא הצלחנו לזהות באיזה חשבון נוצרו $count הקלטות בטלפון הזה. הן נשארות בטלפון.',
      many: 'לא הצלחנו לזהות באיזה חשבון נוצרו $count הקלטות בטלפון הזה. הן נשארות בטלפון.',
      few: 'לא הצלחנו לזהות באיזה חשבון נוצרו $count הקלטות בטלפון הזה. הן נשארות בטלפון.',
      one: 'לא הצלחנו לזהות באיזה חשבון נוצרה הקלטה אחת ($count) בטלפון הזה. היא נשארת בטלפון.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הקלטות, נשמרות בטלפון הזה בלבד',
      one: 'הקלטה אחת, נשמרת בטלפון הזה בלבד',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'תמלל הכל';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'לא ניתן היה לסיים את “$title”';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'לא ניתן היה לסיים שיחה';

  @override
  String get homeRecordingCouldNotSend => 'לא ניתן היה לשלוח הקלטה';

  @override
  String get cancelCheckMyOmi => 'בדיקת ה-Omi שלי';

  @override
  String get firstMemoryKeepTalking => 'המשיכו לדבר…';

  @override
  String get firstMemoryGotYourVoice => 'הקול שלך נקלט';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/חודש';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'חיסכון של $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'נשמר. שיחה חדשה התחילה.';

  @override
  String get deviceOnboardingDoubleTapMute => 'השתקה / ביטול השתקה';

  @override
  String get pairingWakeStepPress => 'לחץ על הכפתור עד ש-Omi ירטוט.';

  @override
  String get pairingWakeStepLight =>
      'חפש נורה אדומה, קבועה או מהבהבת. אדום פירושו שהמכשיר מופעל ומוכן לצימוד. הנורה כבר אדומה? אפשר להמשיך.';

  @override
  String get pairingWakeStepClose => 'החזק אותו ליד הטלפון שלך ואז הקש על המשך.';

  @override
  String get pairingChooseDifferentDevice => 'בחירת מכשיר אחר';

  @override
  String get pairingStillConnecting => 'החיבור עדיין מתבצע… בדוק שהנורה אדומה ושהמכשיר ממש ליד הטלפון שלך.';

  @override
  String get pairingSwitchingDevice => 'מסיים את החיבור הזה…';

  @override
  String get pairingHelpTitle => 'עזרה בצימוד';

  @override
  String get pairingHelpLightTitle => 'מה משמעות הנורה';

  @override
  String get pairingHelpLightRed => 'אדום: מופעל ומוכן לצימוד';

  @override
  String get pairingHelpLightBlinking => 'אדום מהבהב: מופעל וממתין שהטלפון שלך יכוון את השעון שלו';

  @override
  String get pairingHelpLightBlue => 'כחול: מחובר לטלפון שלך';

  @override
  String get pairingHelpLightOff => 'אין אור: המכשיר כבוי או שהסוללה התרוקנה. טען אותו במשך כמה דקות.';

  @override
  String get pairingHelpPowerTitle => 'הפעלה וכיבוי';

  @override
  String get pairingHelpTurnOn => 'הפעלה: לחץ על הכפתור עד ש-Omi ירטוט.';

  @override
  String get pairingHelpTurnOff => 'כיבוי: לחץ לחיצה ממושכת על הכפתור במשך 3 שניות.';

  @override
  String get pairingHelpWaitAfterOff => 'כיבית אותו עכשיו? המתן כמה שניות לפני שתפעיל אותו שוב.';

  @override
  String get pairingHelpStillTitle => 'עדיין לא מתחבר?';

  @override
  String get pairingHelpKeepClose => 'החזק את Omi ממש ליד הטלפון שלך, כשה-Bluetooth מופעל.';

  @override
  String get pairingHelpRestart => 'כבה את Omi והפעל אותו שוב, ואז נסה שוב.';

  @override
  String get pairingHelpOtherDevices => 'משתמש במכשיר אחר? הצג את כל המכשירים הנתמכים';

  @override
  String get connectClaudeTitle => 'חיבור ל-Claude';

  @override
  String get connectClaudeStepCopy => 'אנחנו מעתיקים את קישור השרת של Omi';

  @override
  String get connectClaudeStepAdd => 'הדבק אותו במחבר מותאם אישית';

  @override
  String get connectClaudeStepApprove => 'יש ללחוץ על „הוספה“, ואז על „חיבור“, ולהיכנס ל-Omi';

  @override
  String get connectClaudeStepRoutine => 'תנו לו את השם Omi והדביקו את מה שהעתקנו';

  @override
  String get connectClaudeStepApi => 'הקישו על API ואז על „יצירה“';

  @override
  String get connectClaudeStepToken => 'העתיקו את האסימון, חזרו והדביקו אותו';

  @override
  String get connectClaudePasteEmpty => 'אין מה להדביק. העתיקו קודם ב-Claude.';

  @override
  String get connectClaudeTokenMissing => 'זה לא האסימון. העתיקו אותו ב-Claude והדביקו אותו כאן.';

  @override
  String get connectClaudeRejected => 'Claude לא קיבל את האסימון הזה. צרו חדש ב-Claude והדביקו אותו.';

  @override
  String get connectClaudeStepLink => 'הקישו על „סיום“, העתיקו את קישור ה-API, חזרו והדביקו אותו';

  @override
  String get connectClaudeLinkMissing => 'זה לא קישור ה-API. העתיקו אותו ב-Claude והדביקו אותו כאן.';

  @override
  String get connectClaudeOpen => 'העתקת הקישור ופתיחת Claude';

  @override
  String get disconnectClaude => 'ניתוק Claude';

  @override
  String get disconnectClaudeQuestion => 'לנתק את Claude?';

  @override
  String get disconnectClaudeMessage => 'Claude לא יוכל יותר לקרוא את הזיכרונות, השיחות או המשימות שלך ב-Omi.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'אם Claude מבקש מזהה לקוח OAuth, מזינים $clientId ומשאירים את סוד הלקוח ריק.';
  }

  @override
  String get connectAiPromptGearHint => 'אפשר לחבר את ChatGPT, את Claude או את הסוכנים שלך בכל עת דרך ההגדרות.';

  @override
  String get recapNotifyTitle => 'הסיכום היומי שלך מוכן';

  @override
  String get recapNotifyBody =>
      'Omi מסכם את היום שלך: הרגעים הבולטים, ההחלטות והמשימות. הפעל התראות כדי לקבל כל סיכום ברגע שהוא מוכן.';

  @override
  String get recapNotifyAllow => 'הפעלת התראות';

  @override
  String get livePreviewLiveTextReason => 'ראה את המילים שלך מופיעות תוך כדי דיבור.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'אם תתחילו היום, החיוב הראשון בסביבות $date';
  }

  @override
  String get storageDeleteFromPhone => 'מחק מהטלפון הזה';

  @override
  String get storageDeleteFromOmi => 'מחק מה-Omi שלך';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'למחוק $duration מהטלפון הזה?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'למחוק $duration מה-Omi שלך?';
  }

  @override
  String get pairingYourDevices => 'המכשירים שלך';

  @override
  String get pairingYourDevicesHint => 'יש להקיש על המכשיר שברצונך לחבר.';

  @override
  String get pairingDeviceNearby => 'בקרבת מקום';

  @override
  String get pairingDeviceNotNearby => 'לא בקרבת מקום';

  @override
  String get pairingDeviceChecking => 'מתבצעת בדיקה…';

  @override
  String get pairingDeviceCurrent => 'המכשיר הנוכחי';

  @override
  String get pairingDeviceCouldNotConnect => 'לא ניתן להתחבר';

  @override
  String get pairingDeviceOptions => 'אפשרויות המכשיר';

  @override
  String get pairingRemoveDevice => 'הסרה מ-Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'לא ניתן להסיר את המכשיר. אפשר לנסות שוב או להסיר אותו דרך הגדרות > Omi > אביזרים.';

  @override
  String get pairingPairNewDevice => 'צימוד מכשיר חדש';

  @override
  String get pairingNewDeviceHint =>
      'כבר חיברתם אותו בעבר? בחרו אותו למעלה. למכשיר חדש, הדליקו אותו והחזיקו אותו ליד הטלפון שלכם.';

  @override
  String get voiceSetupTitle => 'למדו את Omi לזהות קולות';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total הושלמו';
  }

  @override
  String get voiceSetupReadyTitle => 'זיהוי קולות מופעל';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'קולות ש-Omi מזהה: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'הקול שלך';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi מזהה את הקול שלך';

  @override
  String get voiceSetupOwnVoiceTodo => 'כדי ש-Omi לא יבלבל בינך לבין מישהו אחר';

  @override
  String get voiceSetupCloudAudio => 'אודיו בענן';

  @override
  String get voiceSetupCloudAudioDone => 'ההקלטות נשמרות כדי ש-Omi יוכל ללמוד מהן';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi לומד כל קול מההקלטות השמורות';

  @override
  String get voiceSetupRemember => 'לזכור את הקולות שאתם נותנים להם שם';

  @override
  String get voiceSetupRememberDone => 'Omi שומר דגימת קול קצרה של כל אדם שאתם נותנים לו שם';

  @override
  String get voiceSetupRememberTodo => 'Omi שומר דגימה קצרה כשאתם נותנים למישהו שם';

  @override
  String get voiceSetupTurnOn => 'הפעלה';

  @override
  String get voiceSetupTeach => 'ללמד את Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'הפעילו את האפשרות כדי ש-Omi יזהה את $name בפעם הבאה.';
  }

  @override
  String get voiceBlockerCloudTitle => 'האודיו בענן כבוי';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi לומד קולות מהקלטות שמורות. הפעילו אודיו בענן כדי ש-Omi יזהה את $name.';
  }

  @override
  String get voiceNotSaved => 'הקול לא נשמר';

  @override
  String get personVoiceSection => 'קול';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi מזהה את הקול של $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi לומד עכשיו את הקול של $name…';
  }

  @override
  String get personVoiceNoSample => 'עדיין אין דגימת קול';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'תנו שם ל-$name בשיחה ו-Omi ישמור דגימת קול קצרה.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'עוד כ-$seconds s של דיבור ברור מ-$name יספיקו.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi צריך גם דגימת קול של $name. השלימו קודם את הגדרת הקול במסך אנשים.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi צריך גם דגימת קול של $name. תייגו אותו בשיחה.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'לא ניתן למחוק את כולם: $deleted/$total נמחקו. נסו שוב עבור השאר.';
  }

  @override
  String get voiceProfileEndToTeach => 'Omi מקליט שיחה כרגע. סיימו אותה ו-Omi ישמור אותה כרגיל, ואז יקשיב לקול שלכם.';

  @override
  String get voiceProfileEndAndTeach => 'סיום השיחה ולימוד';

  @override
  String get voiceProfileOmiPaused => 'ה-Omi שלך מושהה. המשך בהקלטה כדי ללמד את Omi את קולך.';

  @override
  String get voiceProfileCouldNotResume => 'לא ניתן להמשיך בהקלטה. נסו שוב.';

  @override
  String get voiceProfileCouldNotEnd => 'לא ניתן לסיים את השיחה. נסו שוב.';

  @override
  String get voiceSetupReadyEmpty => 'ציינו שם של אדם בשיחה, ו-Omi ילמד לזהות את הקול';

  @override
  String get storageOnThisPhone => 'בטלפון הזה';

  @override
  String get storageOnYourOmi => 'ב-Omi שלך';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'בטלפון הזה $phone · ב-Omi שלך $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'מחיקת $duration של אודיו?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration בטלפון שלך';
  }

  @override
  String get phoneKeptAudioSubtitle => 'Omi שמר את זה בטלפון שלך. הטלפון שלך מתמלל אותו בחינם בזמן שהוא נטען.';

  @override
  String get phoneKeptAudioTranscribing => 'מתמלל בטלפון הזה…';

  @override
  String get phoneKeptAudioSettingUp => 'מכין תמלול בטלפון';

  @override
  String get phoneKeptAudioWaitingForWifi => 'התחבר ל-Wi-Fi כדי להגדיר תמלול בטלפון';

  @override
  String get phoneKeptAudioUnsupported => 'הטלפון הזה לא יכול לתמלל במכשיר. שדרג ל-Omi Pro לתמלול בענן.';

  @override
  String get processOnPhoneNow => 'תמלול בטלפון הזה';

  @override
  String get useThisMonthsMinutes => 'השתמש בדקות של החודש';

  @override
  String get phoneKeptUploadStarted => 'מעלה באמצעות דקות החודש';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration בהמתנה';
  }

  @override
  String get heldAudioWaitingTitle => 'בהמתנה לעיבוד';

  @override
  String get heldAudioWaitingStatus => 'בהמתנה לעיבוד';

  @override
  String get heldAudioKeptNotice => 'ההקלטה נשמרת בטלפון שלך. השרתים שלנו שומרים אותה 60 ימים.';

  @override
  String get heldAudioUpgradeToProcess => 'שדרג לעיבוד מיידי';

  @override
  String get cloudHeldAudioBody => 'עיבוד עכשיו מנצל את דקות החודש, מההקלטות החדשות ביותר.';

  @override
  String get cloudHeldAudioProcessing => 'העיבוד מתבצע';

  @override
  String heldProcessStarted(String duration) {
    return 'מעבד $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'מעבד $processed. לא ניתן לכלול $left בדקות החודש.';
  }

  @override
  String get heldProcessNoMinutes => 'לא נותרו דקות לחודש הזה';

  @override
  String get heldProcessNothingWaiting => 'אין דבר שממתין לעיבוד';

  @override
  String get onDeviceChargingOnly => 'להוריד רק בזמן טעינה';

  @override
  String get onDeviceModelChoice => 'מודל';

  @override
  String get onDeviceModelChoiceBody => 'כל מודל תומך בשפות שונות. רק המודל שבשימוש יורד למכשיר.';

  @override
  String get onDeviceModelAuto => 'אוטומטי';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'אוטומטי ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'בחירת המודל נעשית לפי שפת התמלול שלך. המודל שלך הוא $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 שפות אירופיות, בהן אנגלית, ספרדית, צרפתית, גרמנית, איטלקית, פורטוגזית, פולנית, הולנדית, רוסית ואוקראינית.';

  @override
  String get onDeviceModelSenseVoiceBody => 'סינית, קנטונזית, יפנית, קוריאנית ואנגלית.';

  @override
  String get onDeviceModelWhisperSmallBody => 'כמעט 100 שפות. כדאי להשתמש בו אם המודלים האחרים לא תומכים בשפה שלך.';

  @override
  String get onDeviceModelWhisperBaseBody => 'כמעט 100 שפות. קטן ומהיר יותר, אך פחות מדויק.';

  @override
  String get onDeviceModelLowMemory =>
      'במכשיר הזה יש פחות מ־6 GB זיכרון, לכן הוא משתמש ב־Whisper base במקום במודלים הגדולים יותר.';

  @override
  String get onDeviceModelSwitchTitle => 'להחליף מודל דיבור?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'המודל הנוכחי יימחק מהמכשיר הזה, ו־$model ($size) יורד למכשיר.';
  }

  @override
  String get onDeviceModelSwitch => 'החלפה';

  @override
  String get firmwareBatteryNeedsCharger => 'כדי לעדכן, מקם את Omi על המטען שלו. ייתכן שקריאת הסוללה אינה עדכנית.';

  @override
  String get pairingDeviceStillConnecting => 'עדיין מתחבר · השאר אותו ליד הטלפון שלך';

  @override
  String get pairingDeviceTapToRetry => 'הקש כדי לנסות שוב';

  @override
  String get pairingStopConnecting => 'עצור חיבור';

  @override
  String pairingNotNearbyCount(int count) {
    return 'לא בסביבה ($count)';
  }

  @override
  String get recapRecordedTitle => 'הוקלט';

  @override
  String get recapRecordedExplainer => 'דיבור שהוקלט בשיחות של הסיכום הזה.';

  @override
  String get recapScreenTimeTitle => 'זמן מסך';

  @override
  String get recapScreenTimeExplainer => 'מ-Omi ל-Mac. הפסקות של יותר מ-5 דקות לא נספרות.';

  @override
  String get recapNoMemories => 'אין זיכרונות חדשים בסיכום הזה.';

  @override
  String get recapNoTasks => 'אין משימות חדשות בסיכום הזה.';

  @override
  String get newOwnerOfferTitle => 'רגע לפני שהולכים';

  @override
  String get newOwnerOfferSubtitle => 'קבלו את השנה הראשונה של Omi Pro במחיר חד־פעמי לבעלים חדשים.';

  @override
  String get newOwnerOfferPeriod => 'לשנה הראשונה';

  @override
  String newOwnerOfferThen(String regular) {
    return 'לאחר מכן $regular/שנה. ניתן לבטל בכל עת.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'המבצע מסתיים ב־$date';
  }

  @override
  String get newOwnerOfferCta => 'למימוש המבצע';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'היום יחויבו $price. המינוי מתחדש ב־$regular/שנה, אלא אם תבטלו דרך הגדרות, ואז תוכנית ושימוש.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'השנה הראשונה של Pro ב־$price עד $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'יום אחרון למחיר לבעלים חדשים';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'המחיר $price לשנה הראשונה של Pro בתוקף עד $date';
  }

  @override
  String get connectAgentAdd => 'הוספת סוכן';

  @override
  String get connectAgentAddTitle => 'הוספת סוכן';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, העוזר שלי…';

  @override
  String get connectAgentAddNameEmpty => 'יש להזין שם לסוכן.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'יש להשתמש ב-$max תווים לכל היותר.';
  }

  @override
  String get connectAgentAddNameReserved => 'יש להשתמש בשם ללא “(Omi app)”.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'כבר חיברת סוכן בשם $name. פתח אותו מהרשימה במקום זאת.';
  }

  @override
  String get connectAgentKeyCopiedNote => 'המפתח הועתק. הדבק אותו רק בכספת הסודות של הסוכן שלך, ולאחר מכן נקה את הלוח.';

  @override
  String get connectAgentCopyKeyQuestion => 'להעתיק את המפתח עצמו?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'כל מי שיש בידיו את המפתח הזה יכול לקרוא את הזיכרונות והשיחות שלך ב-Omi עד שתשלול אותו. הדבק אותו רק בכספת הסודות של $name, לעולם לא בצ\'אט.';
  }

  @override
  String get connectAgentCopyKey => 'העתק מפתח';

  @override
  String get connectAgentKeyWhat => 'מפתח';

  @override
  String disconnectAgentQuestion(String name) {
    return 'לנתק את $name?';
  }

  @override
  String get connectMuseStepPrompt => 'הדבק את הפרומפט ב-Muse';

  @override
  String get connectMuseStepClientId => 'הזן את מזהה הלקוח של Omi';

  @override
  String get connectMuseStepApprove => 'פתח את הקישור והתחבר ל-Omi';

  @override
  String get connectMuseCopyClientId => 'העתק מזהה לקוח';

  @override
  String get connectMuseClientIdWhat => 'מזהה לקוח';

  @override
  String get homeAgentCardTitle => 'חבר ל-Omi את כלי ה-AI שאתה כבר משתמש בהם';

  @override
  String get onboardingAiToolsTitle => 'באיזה AI אתה משתמש?';

  @override
  String get onboardingAiToolsOther => 'אחר';

  @override
  String get moreAgents => 'סוכנים נוספים';

  @override
  String get moreApps => 'אפליקציות נוספות';

  @override
  String get connectAgentAgents => 'סוכנים';

  @override
  String get connectAgentWaitingToConnect => 'ממתין לחיבור';

  @override
  String get connectAgentLinkOnce => 'הקישור עובד פעם אחת ותוקפו פג בעוד שעה.';

  @override
  String get connectAgentNewLinkShort => 'קישור חדש';

  @override
  String get onboardingAiToolsNone => 'אני לא משתמש בכלי AI';

  @override
  String get onboardingAiToolsPick => 'בחר אחד כדי לחבר אותו ל-Omi.';

  @override
  String get deviceLinkNotConnected => 'לא מחובר';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'לא מחובר מאז $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device לא נמצא בקרבת מקום';
  }

  @override
  String get deviceLinkNotNearbyHint => 'קרב אותו או בדוק שהוא טעון';

  @override
  String get yourDaysTitle => 'הימים שלך';

  @override
  String get yourDaysPreviousWeek => 'השבוע הקודם';

  @override
  String get yourDaysNextWeek => 'השבוע הבא';

  @override
  String get yourDaysPreviousMonth => 'החודש הקודם';

  @override
  String get yourDaysNextMonth => 'החודש הבא';

  @override
  String get yourDaysLoadFailed => 'לא ניתן היה לטעון את הימים שלך';

  @override
  String get yourDaysCountsPartial => 'ייתכן ששיחות מסוימות חסרות בספירות האלה';

  @override
  String get yourDaysAskAboutWeek => 'שאל על השבוע הזה';

  @override
  String get yourDaysTodaySoFar => 'היום עד כה';

  @override
  String yourDaysRecapTonight(String time) {
    return 'סיכום הערב בשעה $time';
  }

  @override
  String get yourDaysNoRecapYet => 'עדיין אין סיכום';

  @override
  String get yourDaysWriteRecap => 'כתוב סיכום';

  @override
  String get yourDaysWriting => 'כותב…';

  @override
  String get yourDaysNothingRecorded => 'לא הוקלט דבר';

  @override
  String get yourDaysLight => 'מעט';

  @override
  String get yourDaysBusy => 'הרבה';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ימים',
      one: 'יום אחד',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'סכם את הימים האלה';

  @override
  String get yourDaysAsk => 'שאל עליהם';

  @override
  String get yourDaysSeeConversations => 'הצג שיחות';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'סכם את הימים שלי ($range): מה קרה, מה החלטתי ומה עדיין נשאר פתוח.';
  }

  @override
  String get activityLogTitle => 'יומן פעילות';

  @override
  String get activityLogChangesTitle => 'השינויים שביצע Omi';

  @override
  String get activityLogHistoryTitle => 'היסטוריית עיבוד';

  @override
  String get activityLogHistoryEmpty => 'אין מה להציג';

  @override
  String get activityLogAllChanges => 'כל השינויים';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'סידר $count אנשים',
      one: 'סידר אדם אחד',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'עדכן $count זיכרונות',
      one: 'עדכן זיכרון אחד',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'עדכן $count משימות',
      one: 'עדכן משימה אחת',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'תיקן $count איותים',
      one: 'תיקן איות אחד',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'עדכן $count שיחות',
      one: 'עדכן שיחה אחת',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ביצע $count שינויים',
      one: 'ביצע שינוי אחד',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'הקלטה · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream סידר $count אנשים',
      one: 'Dream סידר אדם אחד',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream ביצע $count שינויים',
      one: 'Dream ביצע שינוי אחד',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count הקלטות בלבד בטלפון הזה',
      one: 'הקלטה אחת בלבד בטלפון הזה',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'יש לשלוח לפני $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'הקש כדי לנסות שוב';

  @override
  String get phoneOnlyRecordingPaused => 'ההקלטה מושהית';

  @override
  String get phoneOnlySheetTitle => 'רק בטלפון הזה';

  @override
  String get phoneOnlySheetBody => 'Omi יכול לתמלל אודיו בן 60 יום לכל היותר.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'נותרו $count ימים',
      one: 'נותר יום אחד',
      zero: 'היום האחרון',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'תמלל הכול';

  @override
  String get phoneOnlyTranscribeBoth => 'תמלל את שתיהן';

  @override
  String get phoneOnlyRemindLater => 'הזכר לי בעוד 3 ימים';

  @override
  String get phoneOnlySaveAudio => 'שמור אודיו';

  @override
  String get phoneOnlySaveAll => 'שמור הכל';

  @override
  String get phoneOnlySaveFailed => 'שמירת האודיו נכשלה.';

  @override
  String get phoneOnlyTooOld => 'ישן מדי לתמלול';

  @override
  String get yourDaysAskWeekDraft => 'סכם את השבוע הזה';

  @override
  String get yourDaysAskDaysDraft => 'סכם את הימים האלה';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+עוד $count',
      one: '+עוד 1',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'חיבור Omi לסוכני ה-AI שלך';

  @override
  String get onboardingAiToolsMemoryTitle => 'תן ל-AI שלך זיכרון';

  @override
  String get onboardingAgentExample1 => 'פריה ביקשה את החשבונית של הלוורסן עד יום חמישי. להכין טיוטה?';

  @override
  String get onboardingAgentExample2 => 'מרקוס רוצה שיחה על המחיר ביום שלישי ב-10:00. לשלוח הזמנה?';

  @override
  String get onboardingAgentExample3 => 'דנה אמרה שהחידוש תלוי בתיקון תהליך ההצטרפות. להכין טיוטת תשובה?';

  @override
  String get onboardingAgentExample4 => 'לנה אמרה שהמפגש של הצוות עבר לאשוויל. לשנות את ההזמנה במלון?';

  @override
  String get onboardingAgentExample5 => 'ג׳ון צריך את שאלון האבטחה לפני השיחה עם אקמי. להתחיל למלא?';

  @override
  String get onboardingAgentExample6 => 'אינס אמרה שהדירקטוריון רוצה נתוני נטישה, לא הכנסות. לעדכן את הדוח?';

  @override
  String get onboardingAgentExample7 => 'טום העביר את הפגישה האישית שלכם לרביעי וביקש טיוטת מפת דרכים לפני כן.';

  @override
  String get onboardingAgentExample8 => 'קנג׳י רוצה לצמצם את רשימת המרואיינים לחמישה עד ה-14 בחודש. לסנן?';

  @override
  String get onboardingAgentExample9 => 'הבטחת לבן תשובה על מחיר הפיילוט אחרי השיחה. להכין טיוטה?';

  @override
  String get onboardingAgentExample10 => 'הצוות של רוזה צריך את תוכנית המעבר בכתב לפני הסקירה ביום שני.';

  @override
  String get onboardingAgentExample11 => 'יום ההולדת של מיה בשבת והיא הזכירה ז׳קט כחול. לחפש אותו?';

  @override
  String get onboardingAgentExample12 => 'סבתא חוגגת 90 ביוני. להזכיר לך להתקשר אליה באותו שבוע?';

  @override
  String get onboardingAgentExample13 => 'ג׳ונה רוצה ערכה להרכבת רובוט אדום ליום ההולדת. לחפש אחת?';

  @override
  String get onboardingAgentExample14 => 'ההופעה של קייקו בחמישי ב-18:00. להזיז את השיחה שלך באותה שעה?';

  @override
  String get onboardingAgentExample15 => 'אחותו של ראווי מגיעה בשישי. להציע רעיונות לארוחת ערב לארבעה?';

  @override
  String get onboardingAgentExample16 => 'יום השנה שלכם ב-14 בחודש. אמרת שמארן רוצה פטיפון.';

  @override
  String get onboardingAgentExample17 => 'האנה ביקשה את המתכון שלך להכנת מחמצת. לשלוח לה?';

  @override
  String get onboardingAgentExample18 => 'אמא שלך חוגגת 60 באפריל. להתחיל לתכנן טיול לקיוטו?';

  @override
  String get onboardingAgentExample19 => 'הבטחת לנור את התמונות מהעיד. לשלוח אותן עכשיו?';

  @override
  String get onboardingAgentExample20 => 'דב נוחת בשישי ב-9:40 והבטחת לאסוף אותו. להוסיף ליומן?';

  @override
  String get onboardingAgentExample21 => 'האינסטלטור מגיע בשלישי בין 8:00 ל-12:00. לשריין את הבוקר ביומן?';

  @override
  String get onboardingAgentExample22 => 'המוסכניק אמר שצריך לטפל בבלמים עד מרץ, בעלות של 640 דולר. להגדיר תזכורת?';

  @override
  String get onboardingAgentExample23 => 'גברת אוקאפור אמרה שצריך להגיש את טופס הטיול עד יום שני. להזכיר לך?';

  @override
  String get onboardingAgentExample24 => 'בעל הדירה אמר ששכר הדירה יעלה ל-1,850 דולר ב-1 בפברואר. לבדוק מתי הודיע?';

  @override
  String get onboardingAgentExample25 => 'אמרת שנגמרו הביצים וחלב שיבולת השועל. להוסיף את שניהם לרשימה?';

  @override
  String get onboardingAgentExample26 => 'הפקיד אמר שתוקף הדרכון שלך פג במאי. להתחיל בחידוש?';

  @override
  String get onboardingAgentExample27 => 'שיעור הפסנתר עובר לימי חמישי ב-16:15. לעדכן את שעות האיסוף של מאיה?';

  @override
  String get onboardingAgentExample28 => 'הווטרינר אמר שביסקוויט צריך חיסון ב-3 במרץ. לקבוע תור?';

  @override
  String get onboardingAgentExample29 => 'משרד ההיתרים נסגר בימי שישי ב-16:00. ללכת ביום חמישי?';

  @override
  String get onboardingAgentExample30 => 'רואה החשבון שלך ביקש קבלות עד 31 בינואר. לפתוח תיקייה?';

  @override
  String get onboardingAgentExample31 => 'אמרת שבא לך ללמוד פורטוגזית. לשריין 10 דקות ביום?';

  @override
  String get onboardingAgentExample32 => 'אמרת שהראמן בשדרה החמישית הכי טוב בעיר. שמרתי את המקום.';

  @override
  String get onboardingAgentExample33 => 'הזכרת את המרתון שלוש פעמים השבוע. להכין תוכנית אימונים?';

  @override
  String get onboardingAgentExample34 => 'שלושה אנשים המליצו על אותו ספר על קיוטו. הוא ברשימת הקריאה שלך.';

  @override
  String get onboardingAgentExample35 => 'אמרת שתתקשר לאבא שלך בחזרה. לשריין 20 דקות לשיחה ביום ראשון?';

  @override
  String get onboardingAgentExample36 => 'שמרתי את הרעיון מהדרך הביתה: ספרייה קטנה בלובי.';

  @override
  String get onboardingAgentExample37 => 'רצית לשאול את מאיה על המשרה בחמישי. להכין נקודות לשיחה?';

  @override
  String get onboardingAgentExample38 => 'סיכום ההרצאה כולל שלושה רעיונות עיקריים ואת השאלה שלך. לשלוח?';

  @override
  String get onboardingAgentExample39 => 'בארוחת הערב אמרת שליסבון הייתה ב-2019, לא ב-2018. לבדוק?';

  @override
  String get onboardingAgentExample40 => 'בהליכה הבטחת לג׳ן לשלוח לה את המתכון. לשלוח עכשיו?';

  @override
  String get onboardingAgentExample41 => 'הבת שלך שאלה שלוש פעמים על הירח. להכין תשובה שמתאימה לילדים?';

  @override
  String get onboardingAgentExample42 => 'קראת לקבלן ״הבחור עם הוואן״. להציג את המספר שלו?';

  @override
  String get onboardingAgentExample43 => 'במסדרון אמרת ״נחזור לדבר על התקציב בחמישי״. להוסיף ליומן?';

  @override
  String get onboardingAgentExample44 => 'אמרת שתרוץ 5 ק״מ בשבת. עדיין בתכנון? להזכיר ב-6:30?';

  @override
  String get onboardingAgentExample45 => 'אמרת לאנה שהנסיעה לברלין בוטלה. לבטל את השמירה הזמנית של החדר?';

  @override
  String get onboardingAgentExample46 => 'אמרת שהתאילנדית נסגרת ב-22:00. עכשיו 21:40. להתקשר אליהם?';

  @override
  String get onboardingAgentExample47 => 'אמרת שהבזיליקום נובל. להזכיר לך להשקות?';

  @override
  String get homeListeningHintMessage => 'דברו כרגיל. סיכום יופיע כמה דקות אחרי שתסיימו.';

  @override
  String get homeSampleConversationTitle => 'היום הראשון שלך עם Omi';

  @override
  String get homeSampleConversationLabel => 'דוגמה';

  @override
  String get homeSampleConversationSummary =>
      'מרפאת השיניים צריכה להזיז את הניקוי שלך מיום חמישי. הציעו יום שישי ב-10 וישמרו אותו אם תחזור אליהם עד יום רביעי.';

  @override
  String get homeSampleConversationTask => 'להתקשר למרפאת השיניים עד יום רביעי ולאשר את שישי ב-10';

  @override
  String get homeSampleConversationLine1 => 'שלום, מדברים ממרפאת השיניים. אנחנו צריכים להזיז את הניקוי שלך ביום חמישי.';

  @override
  String get homeSampleConversationLine2 => 'שישי יכול להתאים. אבדוק ואחזור אליכם.';

  @override
  String get homeSampleConversationLine3 => 'בסדר. שישי ב-10 פנוי. תתקשר עד יום רביעי ונשמור אותו.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'מכין $doneString מתוך $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'נשמרו $savedString מתוך $totalString קבצים. לא ניתן היה לקרוא $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'אין מספיק מקום פנוי. שמירת השמע הזה דורשת כ-$gigabytesString GB פנויים.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'לא ניתן לשייך $count הקלטות לחשבון שלך',
      one: 'לא ניתן לשייך הקלטה אחת לחשבון שלך',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ייתכן שהן שייכות לחשבון אחר שהיה בשימוש בטלפון הזה.',
      one: 'ייתכן שהיא שייכת לחשבון אחר שהיה בשימוש בטלפון הזה.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'הורד הכול';

  @override
  String get captureCheckSttKey => 'בדוק מפתח API';

  @override
  String get captureSttAudioRefused => 'חלק מהאודיו לא מתומלל';

  @override
  String get capturePhoneWarm => 'הטלפון חם, מושהה';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'קבל עוד $days ימים בחינם. תקופת הניסיון שלך נמשכת עכשיו עד $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'קבל עוד $days ימים בחינם';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'בוצע. תקופת הניסיון החינמית שלך נמשכת עכשיו עד $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/חודש בשנה הראשונה';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/חודש בשנה הבאה';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'חיוב שנתי: $amount ב-$date, ואז $renewal לשנה. היום לא תחויב בכלום.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'התוכנית שלך עוברת לחיוב שנתי. חיוב שנתי: $amount ב-$date, ואז $renewal לשנה. היום לא תחויב בכלום.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'הישאר ב-$price/חודש';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'בוצע. תחויב ב-$amount ב-$date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount יחויבו ב-$date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'כלומר $price/חודש למשך שנה, ואז $renewal לשנה. היום לא תחויב בכלום.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'התוכנית שלך עוברת לחיוב שנתי. כלומר $price/חודש למשך שנה, ואז $renewal לשנה. היום לא תחויב בכלום.';
  }

  @override
  String get cancelOfferConfirmKeep => 'השארת התוכנית שלי';

  @override
  String get cancelTrialTitle30 => 'קבלו 30 ימים בחינם';

  @override
  String get cancelTrialTitle45 => 'קבלו עוד 15 ימים בחינם';

  @override
  String get cancelTrialSub30 => 'שבוע עובר מהר. כל החודש עלינו.';

  @override
  String get cancelTrialSub45 => 'עוד לא בטוחים? קחו את הזמן, זה עלינו.';

  @override
  String get cancelTrialBadge => 'הצעה חד-פעמית';

  @override
  String get cancelTrialWas7 => '7 ימים';

  @override
  String get cancelTrialWas30 => '30 ימים';

  @override
  String get cancelTrialFree30 => '30 ימים\nבחינם';

  @override
  String get cancelTrialFree45 => '45 ימים\nבחינם';

  @override
  String get cancelTrialUnit => 'של Omi Pro';

  @override
  String get cancelTrialToday => '\$0 היום';

  @override
  String get cancelTrialTodayBody => 'כל מה שב-Pro נשאר פתוח.';

  @override
  String get cancelTrialReminder => 'בלי הפתעות';

  @override
  String get cancelTrialReminderBody => 'נזכיר לכם 3 ימים לפני הסיום.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'חינם עד $date, ואז $price לשנה. אפשר לבטל בכל עת לפני כן.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'חינם עד $date, ואז $price לחודש. אפשר לבטל בכל עת לפני כן.';
  }

  @override
  String get cancelTrialAccept30 => 'קבלת 30 ימים בחינם';

  @override
  String get cancelTrialAccept45 => 'קבלת 15 ימים נוספים בחינם';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'החודש הבא שלך ב־$price';
  }

  @override
  String get cancelPaidTitleYear => 'חצי מהשנה הבאה עלינו';

  @override
  String get cancelPaidSubtitle => 'אפשר להמשיך עם Omi Pro ולשמור על כל ההטבות שלך.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'לקבל חודש ב־$price';
  }

  @override
  String get cancelPaidAcceptYear => 'לקבל 6 חודשים בחינם';

  @override
  String get cancelPaidFreeYear => '6 חודשים\nבחינם';

  @override
  String get cancelPaidUnitYear => 'בשנת המינוי הבאה שלך';

  @override
  String get cancelPaidUnitMonth => 'לחודש שלם של Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'המינוי שלך בתוקף עד $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'החודש שלך במחיר $price מתחיל ב־$date.';
  }

  @override
  String get cancelPaidFact => 'כל התכונות נשארות זמינות';

  @override
  String get cancelPaidFactBody => 'כל היתרונות של Omi Pro נשארים אצלך.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price ב־$date, ואחר כך $renewal לחודש החל מ־$renewalDate. אפשר לבטל בכל עת.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price לשנה ב־$date, ואחר כך $renewal לשנה החל מ־$renewalDate. אפשר לבטל בכל עת.';
  }

  @override
  String get deviceCalendarTitle => 'יומן המכשיר';

  @override
  String get deviceCalendarConnectBody => 'סנכרון יומנים מהמכשיר הזה עבור סיכומי פגישות וצ\'אט.';

  @override
  String get deviceCalendarAccessOff => 'הגישה ליומן כבויה. הפעל אותה בהגדרות.';

  @override
  String get deviceCalendarNoCalendars => 'אין יומנים במכשיר הזה.';

  @override
  String get deviceCalendarOnThisDevice => 'במכשיר הזה';

  @override
  String get deviceCalendarSynced => 'היומן סונכרן';

  @override
  String get paywallTrialMonthlyNoTrial => 'ללא תקופת ניסיון חינם';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, החיוב היום';
  }

  @override
  String get paywallPlanHeadline => 'זה מה שמקבלים עם Omi Pro.';

  @override
  String get syncWaitingAutoRetry => 'האודיו שלך נשמר בטלפון הזה. Omi ימשיך לנסות להעלות אותו באופן אוטומטי.';

  @override
  String get syncBackupChecking => 'Omi בודק אם השרת קיבל את כל האודיו שהוקלט בשידור חי.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'פעולה זו תמחק את כל $count קובצי האודיו בהקלטה הזו.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration בטלפון הזה ללא תמלול מאושר';
  }

  @override
  String get syncReviewRecordings => 'סקירת הקלטות';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'לשלוח $duration של הקלטות מהטלפון הזה אל Omi לתמלול? פעולה זו תצרוך דקות ענן.';
  }

  @override
  String get syncSendToCloud => 'שלח לענן';

  @override
  String get syncKeepOnPhone => 'השאר בטלפון';

  @override
  String get syncPhoneReviewFailed => 'ההקלטות האלה אינן זמינות כרגע לתמלול בענן. אנא נסה שוב מאוחר יותר.';

  @override
  String get checkingRecording => 'מתבצעת בדיקת הקלטה…';

  @override
  String get noFailedRecordings => 'אין הקלטות שנכשלו';

  @override
  String get reprocessShort => 'עבד מחדש';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count מקורות',
      one: 'מקור אחד',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'פרויקטים';

  @override
  String get taskProjectUnknown => 'הפרויקט לא זמין';

  @override
  String get taskProjectNew => 'פרויקט חדש';

  @override
  String get taskProjectRename => 'שינוי שם פרויקט';

  @override
  String get taskProjectArchive => 'ארכוב פרויקט';

  @override
  String get taskProjectRestore => 'שחזור פרויקט';

  @override
  String get taskProjectAnchor => 'בחר משימה שלא הוקצתה כדי להתחיל את הפרויקט הזה.';

  @override
  String get taskProjectName => 'שם הפרויקט';

  @override
  String get taskProjectMove => 'העברה לפרויקט';

  @override
  String get taskProjectError => 'לא ניתן היה לעדכן את הפרויקט. נסה שוב.';

  @override
  String get taskProjectLoadError => 'לא ניתן היה לטעון את הפרויקטים.';

  @override
  String get taskProjectPartial => 'לא ניתן היה להעביר חלק מהמשימות. ודא שלפרויקט ולמשימות יש את אותה מטרה.';

  @override
  String get taskProjectArchived => 'הועבר לארכיון';

  @override
  String get taskProjectMismatch => 'בחר פרויקט פתוח עם אותה מטרה.';

  @override
  String taskProjectAuto(String name) {
    return 'נוסף ל-$name';
  }

  @override
  String get taskProjectCreateFailed => 'לא ניתן היה ליצור פרויקט חדש. ייתכן שלמשימה הזו כבר יש פרויקט.';

  @override
  String get projectCreateAction => 'יצירת פרויקט';

  @override
  String get projectFirstTask => 'משימה ראשונה';

  @override
  String get projectChooseTask => 'בחר משימה קיימת';

  @override
  String get projectNoProjects => 'עדיין אין פרויקטים';

  @override
  String get projectEmptyHint => 'קבץ משימות קשורות בפרויקט כדי לשמור אותן יחד.';

  @override
  String get projectAlreadyExists => 'פרויקט בשם הזה כבר קיים.';

  @override
  String get projectArchivedHint => 'שחזר את הפרויקט הזה לפני הוספת משימות.';

  @override
  String get projectSavedTaskRetry => 'המשימה נשמרה. נסה שוב כדי לסיים את יצירת הפרויקט.';

  @override
  String get projectUseTask => 'השתמש במשימה הזו';

  @override
  String get projectChooseTitle => 'בחירת משימה';

  @override
  String get projectCreatedFeedback => 'הפרויקט נוצר';

  @override
  String get taskProjectPickerTitle => 'פרויקט';

  @override
  String get syncDetailsWaitingToUpload => 'ממתין להעלאה';

  @override
  String get syncDetailsOnDeviceOnly => 'במכשיר בלבד';

  @override
  String get dreamReportExplainer =>
      'Dream מסדר את החשבון שלך ברקע. הוא מתקן שגיאות הקלדה ושמות שנשמעו בטעות בשיחות שלך, ממזג כפילויות והופך את נושאי השיחות שלך לזיכרונות ולמשימות מוצעות.';

  @override
  String get dreamReportPassExplainer =>
      'כל ריצה היא מעבר אחד: בדיקה אחת של מה שהשתנה בחשבון שלך מאז הקודם. אפשר לבטל כל שינוי ש-Dream מבצע ב\"שינויים אחרונים\".';

  @override
  String get googleTasksDueDateOnly =>
      'המשימות שלך מסתנכרנות לחשבון Google Tasks שלך. Google Tasks שומר את תאריך היעד אך לא את השעה, ולכן התזכורות של Omi עצמו עדיין מתריעות לך בשעה שהגדרת.';

  @override
  String get phoneRecordingsPickerTitle => 'הקלטות במכשיר';

  @override
  String get phoneRecordingsPickerHint => 'בחר את ההקלטות לתמלול בענן. לא יישלח דבר עד שתאשר.';

  @override
  String get phoneRecordingsSearch => 'חיפוש לפי יום או שעה';

  @override
  String get phoneRecordingFromOmi => 'מ-Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'נבחרו $count הקלטות',
      one: 'נבחרה הקלטה אחת',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'שליחת $duration לענן';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'לשלוח $count הקלטות לענן?',
      one: 'לשלוח הקלטה אחת לענן?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'גיבויים של שיחות שנשמרו';

  @override
  String get storageSavedBackupsSubtitle =>
      'השיחות שלך כבר נשמרו. מחיקת העותקים האלה מהטלפון תפנה מקום, אבל רווחים קצרים שתמלול המכשיר פספס לא ניתנים לשחזור.';

  @override
  String get storageDeleteBackups => 'מחיקת הגיבויים מהטלפון הזה';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'למחוק גיבויי שיחות באורך $duration?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'השיחות שנשמרו נשארות. רווחים קצרים שתמלול המכשיר פספס לא ניתנים לשחזור מהעותקים האלה לאחר מכן. הסנכרון מושהה בזמן המחיקה.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'פעולה זו מוחקת גם גיבויי שיחות שנשמרו באורך $duration. רווחים קצרים שתמלול המכשיר פספס לא ניתנים לשחזור לאחר מכן.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'היסטוריית חיבורים אינה זמינה';

  @override
  String get beeAudioKeyTitle => 'מפתח שמע של Bee';

  @override
  String get beeAudioKeyIntro =>
      'קושחת Bee בגרסה 0.6.1 ואילך מצפינה את השמע. Omi מפענחת אותו בטלפון הזה בעזרת המפתח של הצמיד שלך. צמיד שכבר יש לו מפתח לא יקבל מפתח חדש, ולכן Omi צריכה את המפתח שהוא כבר משתמש בו. אפשר לאחזר אותו עם פרטי ההתחברות ל-Bee, או להדביק אותו אם הוא כבר אצלך. צריך לאחזר מפתח רק פעם אחת, ואחר כך נעשה בו שימוש חוזר.';

  @override
  String get beeAudioKeyStoredNone => 'לא שמור מפתח לצמיד הזה';

  @override
  String get beeAudioKeyStoredToken => 'שמור: אסימון מפתח Bee מלא';

  @override
  String get beeAudioKeyStoredBareKey => 'שמור: מפתח שמע של 16 בתים';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'חיבור אחרון: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'אחזור המפתח עם ההתחברות ל-Bee';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi שולחת את אותן בקשות שאפליקציית Bee שולחת. הדביקו את אסימון ההפעלה (הכותרת x-bee-token מבקשה של אפליקציית Bee) ואת משפט השחזור, או את הערכים x-bee-proof ו-x-bee-secret מאותה בקשה. הם נשלחים רק לשרתים של Bee ואינם נשמרים. נשמר רק המפתח שאוחזר, באחסון המאובטח של הטלפון הזה.';

  @override
  String get beeAudioKeyConnectFirst => 'קודם יש לחבר את הצמיד כדי ש-Omi תוכל לקרוא את מזהה המכשיר שלו.';

  @override
  String get beeAudioKeySessionTokenLabel => 'אסימון הפעלה (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'משפט שחזור';

  @override
  String get beeAudioKeyOrProofSecret => 'או, במקום משפט השחזור:';

  @override
  String get beeAudioKeyProofLabel => 'הוכחה (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'סוד (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'אחזור מפתח';

  @override
  String get beeAudioKeyFetching => 'מאחזר...';

  @override
  String get beeAudioKeyPasteTitle => 'הדבקת מפתח שכבר יש לך';

  @override
  String get beeAudioKeyPasteBody =>
      'הדביקו את מפתח השמע של 16 בתים או את אסימון מפתח Bee המלא של 108 בתים, כ-hex או base64. אפשר גם להדביק מסגרת התקנת מפתח שלמה, וה-18 C0 שבתחילתה יוסר אוטומטית.';

  @override
  String get beeAudioKeyPasteLabel => 'מפתח או אסימון מפתח';

  @override
  String get beeAudioKeyInvalid => 'נדרש מפתח של 16 בתים או אסימון מפתח Bee של 108 בתים, כ-hex או base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'אסימון המפתח הזה הונפק לצמיד אחר.';

  @override
  String get beeAudioKeySave => 'שמירת המפתח';

  @override
  String get beeAudioKeyReplace => 'החלפת המפתח';

  @override
  String get beeAudioKeyCopy => 'העתקת המפתח';

  @override
  String get beeAudioKeyRemove => 'הסרת המפתח';

  @override
  String get beeAudioKeyRemoveTitle => 'להסיר את מפתח השמע של Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi לא תוכל לפענח שמע מהצמיד הזה עד שהמפתח יתווסף שוב. המפתח שבצמיד לא משתנה. כדי לשמור את המפתח, יש להעתיק אותו קודם.';

  @override
  String get beeAudioKeySaved => 'המפתח נשמר. כדי להשתמש בו, יש לנתק את הצמיד ולחבר אותו מחדש.';

  @override
  String get beeAudioKeyCopied => 'המפתח הועתק. כדאי לשמור אותו במקום פרטי.';

  @override
  String get beeAudioKeySaveFailed => 'לא ניתן היה לשמור את המפתח.';

  @override
  String get beeAudioKeyFetchFailed => 'לא ניתן היה לאחזר את המפתח. נסו שוב.';

  @override
  String get beeFetchSessionRejected => 'Bee לא קיבלה את אסימון ההפעלה. העתיקו אסימון חדש ונסו שוב.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee לא החזירה מפתח שחזור לחשבון הזה.';

  @override
  String get beeFetchWrongPassphrase => 'משפט השחזור לא תואם. בדקו את המילים ונסו שוב.';

  @override
  String get beeFetchCredentialsRejected => 'Bee לא קיבלה את ההוכחה והסוד.';

  @override
  String get beeFetchUnreadableResponse => 'התשובה של Bee לא כללה אסימון מפתח לצמיד הזה.';

  @override
  String get beeFetchNetwork => 'לא ניתן היה להתחבר לשרתים של Bee. בדקו את החיבור ונסו שוב.';

  @override
  String get beeFetchServerError => 'השרת של Bee החזיר שגיאה. נסו שוב מאוחר יותר.';

  @override
  String get beeEncryptionReady => 'שמע מוצפן פועל.';

  @override
  String get beeEncryptionAwaitingAudio => 'המפתח הוגדר. ממתין לשמע מהצמיד כדי לאשר אותו.';

  @override
  String get beeEncryptionOpus => 'הצמיד שולח שמע בפורמט Opus, ש-Omi עדיין לא מפענחת מ-Bee.';

  @override
  String get beeEncryptionNoSecureIds => 'הצמיד לא הגיב לבקשת המזהה המאובטח.';

  @override
  String get beeEncryptionSealedNoKey => 'לצמיד כבר יש מפתח. אחזרו או הדביקו אותו כאן, ואז התחברו מחדש.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'לצמיד עדיין אין מפתח, והוא צריך את אסימון מפתח Bee המלא של 108 בתים. אחזרו אותו עם ההתחברות ל-Bee.';

  @override
  String get beeEncryptionInstallNoReply => 'הצמיד לא הגיב להתקנת המפתח.';

  @override
  String get beeEncryptionInstallRejected => 'הצמיד דחה את אסימון המפתח.';

  @override
  String get beeEncryptionNoSessionNonce => 'הצמיד לא שלח nonce של הפעלה.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt => 'השמע מגיע אבל לא מפוענח. כנראה שהמפתח השמור אינו של הצמיד הזה.';

  @override
  String get beeEncryptionSetupFailed => 'הגדרת השמע המוצפן נכשלה. התחברו מחדש כדי לנסות שוב.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'ה-$name שלך פועל עם קושחה v$version, שמצפינה את השמע.\n\nOmi יכולה לפענח אותו אחרי שיהיה לה מפתח השמע של הצמיד: פתחו את הגדרות המכשיר, הקישו על מפתח שמע של Bee, אחזרו את המפתח עם ההתחברות ל-Bee או הדביקו מפתח שכבר יש לכם, ואז התחברו מחדש.\n\nעד שיתווסף מפתח, הקלטת שמע לא תעבוד עם הקושחה הזו.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'להעתיק את המפתח?';

  @override
  String get beeAudioKeyCopyBody =>
      'כל מי שיש לו את המפתח הזה יכול לפענח את השמע מהצמיד שלך, ואפליקציות אחרות יכולות לקרוא את הלוח. כדאי להדביק אותו מיד במקום פרטי. Omi מנקה את הלוח אחרי דקה אחת.';

  @override
  String get restoreNoPlanHint =>
      'לא נמצאה תוכנית פעילה. האם הרכישה שלך כללה את Pro? בדוק אם יש קישור או קוד במייל ההזמנה שלך.';

  @override
  String get restoreEnterCode => 'הזן קוד';

  @override
  String get shopifyClaimUsed => 'ההצעה הזו כבר מומשה.';

  @override
  String get shopifyClaimHasPlan => 'כבר יש לך תוכנית פעילה.';

  @override
  String get shopifyClaimRevoked => 'ההצעה הזו אינה זמינה עוד.';

  @override
  String get shopifyClaimInvalid => 'הקישור הזה לא תקין. בדוק את הקישור המקורי במייל ההזמנה שלך.';

  @override
  String get shopifyClaimFailed => 'לא הצלחנו לממש את Omi Pro. אנא נסה שוב.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro פעיל עד $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'מצאנו את ה־Omi Pro שלך';

  @override
  String get playRestoreUnavailableTitle => 'השחזור לא הושלם';

  @override
  String get summaryReadingTranscript => 'קורא את התמלול…';

  @override
  String get summaryGeneratingTitle => 'יוצר כותרת…';

  @override
  String get summarySafeToLeave => 'פועל ברקע · אפשר לצאת בבטחה';

  @override
  String get summaryStageTranscriptReady => 'התמלול מוכן';

  @override
  String get summaryStageTitleAndActionItems => 'כותרת ומשימות';

  @override
  String get freePlanPhoneOnlyDesc => 'התוכנית החינמית שלך מתמללת בטלפון שלך. שדרג לתמלול בענן.';

  @override
  String get cloudHeldAudioBodyFree => 'כל לחיצה הופכת הקלטה אחת לתמלול, ללא סיכום, תוך שימוש בדקות החודש.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'האודיו הזה שייך לשיחות שנשמרו, ולכן הטלפון שלך לא יכול לתמלל אותו. שדרג ל-Omi Pro לתמלול בענן.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'הטלפון שלך מתמלל את $freeAmount בחינם בזמן שהוא נטען. ה-$linkedAmount הנוסף שייך לשיחות שנשמרו ודורש Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'המשך בטלפון הזה';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'תמלול בענן מסתיים בתאריך $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'תמלול בענן עד $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'שמור על תמלולי ענן מיידיים עם Omi Pro. אחרת Omi עובר לתמלול חינמי ובלתי מוגבל במכשיר — באופן אוטומטי בלילה בזמן שהטלפון נטען, או לפי דרישה בכל עת (צורך סוללה).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'הטלפון הזה לא יכול לתמלל במכשיר. שדרג ל-Omi Pro כדי להמשיך לתמלל אחרי $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'מדוע הטלפון הזה לא יכול לתמלל';

  @override
  String get phoneHelpAndroid17Body =>
      'תמלול אופליין מושהה זמנית ב-Android 17 כדי למנוע קריסות. ההקלטות שלך נשמרות בבטחה בטלפון שלך — או שדרג ל-Omi Pro לתמלול ענן מיידי.';

  @override
  String get phoneHelpProcessorBody =>
      'תמלול במכשיר דורש מעבד טלפון נתמך בן 64 סיביות. ההקלטות שלך נשמרות בבטחה בטלפון שלך — או שדרג ל-Omi Pro לתמלול ענן מיידי.';

  @override
  String get phoneHelpUnavailableBody =>
      'תמלול במכשיר עדיין לא זמין לטלפון או לשפה הזו. ההקלטות שלך נשמרות בבטחה בטלפון שלך — או שדרג ל-Omi Pro לתמלול ענן מיידי.';

  @override
  String get phoneHelpLinkedTitle => 'מדוע הטלפון שלך לא יכול לתמלל את זה';

  @override
  String get phoneHelpLinkedBody =>
      'האודיו הזה הוא דיבור נוסף לשיחות שכבר נשמרו בענן. תמלול שלו בטלפון שלך ייצור שיחות כפולות. שדרג ל-Omi Pro כדי למזג אותו אוטומטית לשיחות השמורות שלך.';

  @override
  String get phoneHelpHowTitle => 'כיצד פועל תמלול בטלפון';

  @override
  String get phoneHelpChargingTitle => 'בחינם בלילה בזמן טעינה';

  @override
  String get phoneHelpChargingBody =>
      'Omi מתמלל הקלטות שנשמרו באופן אוטומטי בזמן שהטלפון מחובר לחשמל (נדרשת רשת Wi-Fi פעם אחת להורדת מודל הדיבור).';

  @override
  String get phoneHelpOnDemandTitle => 'לפי דרישה, בכל עת';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'הקש על $button לעיבוד מיידי (צורך סוללה).';
  }

  @override
  String get phoneHelpProTitle => 'מיידי עם Omi Pro';

  @override
  String get phoneHelpProBody => 'שדרג לקבלת תמלולי ענן בזמן אמת ותוויות דובר, בלי לחכות למטען.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name עדיין לא הגדיר קול. העתק את הפרומפט הזה והדבק אותו אל $name כדי שיוכל לענות לכפתור בתליון שלך.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'העתק פרומפט הגדרת קול';

  @override
  String leadAgentSentTo(String name) {
    return 'נשלח אל $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'נשלח אל $name · נמסר';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'נשלח אל $name · בתור';
  }

  @override
  String get personaSourcesTitle => 'לאפשר לפרסונה שלך להשתמש בנתונים פרטיים?';

  @override
  String get personaSourcesPublishTitle => 'להפוך את הפרסונה שלך לציבורית?';

  @override
  String personaSourcesPublicBody(String name) {
    return '“$name” ציבורית. אנשים שמשוחחים איתה יכולים ללמוד מכל דבר שבו היא משתמשת.';
  }

  @override
  String get personaSourcesNow => 'כרגע זה יכול לכלול את הזיכרונות הפרטיים והשיחות האחרונות שלך.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'ברגע ש“$name” תהפוך לציבורית, אנשים שמשוחחים איתה יוכלו ללמוד מכל דבר שבו היא משתמשת. בחר מה זה יהיה.';
  }

  @override
  String get personaSourcesPublicOnly => 'שימוש בנתונים ציבוריים בלבד';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'רק זיכרונות שהוגדרו כציבוריים והפוסטים המחוברים שלך ב-X. Omi כותב מחדש את הפרסונה שלך ואת התיאור שלה כך שיתאימו.';

  @override
  String get personaSourcesAllow => 'לאפשר נתונים פרטיים';

  @override
  String get personaSourcesAllowDetail =>
      'גם את הזיכרונות הפרטיים והשיחות האחרונות שלך. אנשים אחרים עשויים לגלות מה יש בהם.';

  @override
  String get personaSourcesLater => 'שום דבר לא משתנה עד שתבחר. אפשר לענות או לשנות זאת בהגדרות, תחת נתונים ופרטיות.';

  @override
  String get personaSourcesChangeLater => 'אפשר לשנות זאת מאוחר יותר בהגדרות, תחת נתונים ופרטיות.';

  @override
  String get personaSourcesSavedPublicOnly => 'נשמר. Omi כותב מחדש את הפרסונה שלך.';

  @override
  String get personaSourcesSavedAllowed => 'נשמר. הפרסונה שלך יכולה להשתמש בנתונים פרטיים.';

  @override
  String get personaSourcesSetting => 'פרסונה ציבורית';

  @override
  String get personaSourcesSettingDetail => 'מה אנשים יכולים ללמוד מהפרסונה שלך';

  @override
  String get personaSourcesStatePublicOnly => 'משתמשת רק בזיכרונות ציבוריים ופוסטים ב-X';

  @override
  String get personaSourcesStateAllowed => 'יכולה להשתמש בזיכרונות פרטיים ובשיחות';

  @override
  String get personaSourcesStateUnanswered => 'טרם נבחר. יכולה להשתמש בשיחות אחרונות';

  @override
  String get freshNoOmiGetOne => 'אין לכם Omi? השיגו אחד';

  @override
  String get freshKickerPrivacy => 'פרטיות';

  @override
  String get freshDataEncrypted => 'מוצפן';

  @override
  String get freshDataEncryptedDetail => 'בזמן העברה ובזמן אחסון';

  @override
  String get freshDataOpenSource => 'קוד פתוח';

  @override
  String get freshDataOpenSourceDetail => 'כל אחד יכול לבדוק מה הוא עושה';

  @override
  String get freshDataDelete => 'מחיקה בכל עת';

  @override
  String get freshDataDeleteDetail => 'כל שיחה, או את כל הנתונים שלכם';

  @override
  String get freshKickerImportant => 'חשוב';

  @override
  String get freshPermissionsTitle => 'הפעילו התראות ומיקום';

  @override
  String get freshPermissionsNoteIphone => 'ה-iPhone שלכם יבקש אישור לכל אחד מהם.';

  @override
  String get freshPermissionsNotePhone => 'הטלפון שלכם יבקש אישור לכל אחד מהם.';

  @override
  String get freshSampleNotification => 'שיחה עם Sam: 3 פעולות המשך';

  @override
  String get freshSamplePlace => 'קפה עם Sam';

  @override
  String get freshSamplePlaceDetail => 'מרכז העיר · 10:30';

  @override
  String get freshNotificationsOffTitle => 'ההתראות כבויות';

  @override
  String get freshNotificationsOffBody => 'לא תקבלו התראות כשסיכומים או משימות מוכנים.';

  @override
  String get freshLocationOffTitle => 'המיקום כבוי';

  @override
  String get freshLocationOffBody => 'לא יוצג היכן התקיימו השיחות שלכם.';

  @override
  String get freshTurnOnInSettings => 'הפעלה בהגדרות';

  @override
  String get freshContinueWithout => 'להמשיך בכל זאת';

  @override
  String get freshMoreLanguages => 'שפות נוספות';

  @override
  String get freshRedLightReady => 'נורית אדומה פירושה שהוא מוכן לחיבור.';

  @override
  String get freshKickerTour => 'סיור';

  @override
  String get freshTourBody => 'היכרות מעשית קצרה. בערך 2 דקות.';

  @override
  String get freshKickerAsk => 'שאלה';

  @override
  String get freshAskTitle => 'Omi יכול לענות על השאלות שלכם';

  @override
  String get freshOneShortPress => 'לחיצה קצרה אחת';

  @override
  String get freshAskOutLoud => 'שאלו כל דבר בקול';

  @override
  String get freshPressAgain => 'לחצו שוב על הכפתור כשתסיימו';

  @override
  String get freshVoiceOffDetail => 'התשובות נשארות על המסך';

  @override
  String get freshVoiceHeadphonesDetail => 'פרטי, רק באוזניים שלכם';

  @override
  String get freshVoiceAlwaysDetail => 'רמקול הטלפון כשאין אוזניות';

  @override
  String get freshKickerPower => 'הפעלה וכיבוי';

  @override
  String get freshTurnOffTitle => 'כבו את ה-Omi';

  @override
  String get freshTurnOffDetail => 'הנורית נכבית ו-Omi נכבה';

  @override
  String get freshTurnOnTitle => 'הדליקו שוב את ה-Omi';

  @override
  String get freshTurnOnPress => 'לחצו על הכפתור פעם אחת';

  @override
  String get freshTurnOnDetail => 'Omi רוטט ומתחיל להקליט שוב';

  @override
  String get freshLightBlue => 'כחול';

  @override
  String get freshLightRed => 'אדום';

  @override
  String get freshLightNone => 'ללא אור';

  @override
  String get freshLightReady => 'מוכן לחיבור';

  @override
  String get freshDoubleTapTitle => 'בחרו מה תעשה הקשה כפולה';

  @override
  String get freshMuteDetail => 'השהו את ההקלטה כשאתם רוצים פרטיות';

  @override
  String get freshEndDetail => 'שמירת השיחה והתחלת שיחה חדשה';

  @override
  String get freshStarDetail => 'סימון השיחה כחשובה';

  @override
  String get freshAskSummary => 'לחצו, דברו, לחצו שוב';

  @override
  String get freshVoiceAnswers => 'תשובות קוליות';

  @override
  String get freshHoldButton => 'החזיקו את הכפתור';

  @override
  String get freshReplay => 'אפשר לחזור על הסיור בכל עת בהגדרות.';

  @override
  String get freshKickerFirstRecording => 'הקלטה ראשונה';

  @override
  String get freshWorkTitle => 'במה אתם עובדים?';

  @override
  String get freshWorkFounder => 'יזמות';

  @override
  String get freshWorkManager => 'ניהול';

  @override
  String get freshWorkEngineer => 'הנדסה';

  @override
  String get freshWhyTitle => 'למה Omi?';

  @override
  String get freshChooseAny => 'אפשר לבחור כמה';

  @override
  String get freshWhyMeetings => 'פגישות';

  @override
  String get freshWhyStudying => 'לימודים';

  @override
  String get freshKickerOneQuestion => 'שאלה אחת';

  @override
  String get freshKickerAiTools => 'כלי AI';

  @override
  String get freshAiToolsTitle => 'תנו ל-AI שלכם אוזניים';

  @override
  String freshAiToolsConnect(String app) {
    return 'חיבור $app';
  }

  @override
  String get freshKickerAlmostThere => 'כמעט סיימנו';

  @override
  String get freshUseOnMac => 'שימוש ב-Omi ב-Mac';

  @override
  String get freshWhileYouWait => 'בזמן ההמתנה';

  @override
  String get freshTrialReminder => 'נזכיר לך לפני שתקופת הניסיון תסתיים.';

  @override
  String get doubleTapAskOmi => 'שאל את Omi (הקשה בודדת כבויה)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'הסיכום השתנה, ולכן העריכה שלך לא נשמרה. יש להקיש פעמיים על הסיכום כדי לראות את הטקסט שלך.';

  @override
  String taskAppNotDefault(String appName) {
    return 'הבחירה שלך נשמרה, אבל $appName עדיין לא מקבל את המשימות שלך.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return 'לא התקבל אישור מ-$deviceName שהעדכון הסתיים. המתינו רגע ונסו שוב כדי לבדוק את הגרסה.';
  }

  @override
  String get omiStillPaused => 'Omi עדיין מושהה';

  @override
  String get phoneCallNumberInvalid => 'מספר הטלפון הזה לא נראה תקין. בדוק אותו, או הוסף את קוד המדינה.';

  @override
  String get planChangedNowMessage => 'המסלול החדש שלך פעיל כעת.';

  @override
  String get planChangedAfterTrialMessage => 'הניסיון החינמי שלך נמשך. המסלול החדש שלך יתחיל כשהוא יסתיים.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'השינוי תוזמן! המסלול השנתי שלך ימשיך עד סוף תקופת החיוב שלך ואז יעבור אוטומטית למסלול החודשי.';

  @override
  String get transcriptLineChanged => 'השורה הזו השתנתה בזמן שערכת אותה. פתח אותה שוב כדי לתקן אותה.';

  @override
  String get aiGenIconFailedSendAgain =>
      'האפליקציה שלך מוכנה, אבל יצירת האייקון נכשלה. שלח את הפרומפט שלך שוב כדי לנסות ליצור מחדש רק את האייקון.';

  @override
  String get summaryTranscriptionFailedTitle => 'לא ניתן לתמלל';

  @override
  String get tasksLoadFailed => 'טעינת המשימות שלך נכשלה.';

  @override
  String get couldNotLoadTask => 'לא ניתן לטעון את המשימה הזו';

  @override
  String get homeLockedProcess => 'הקש לעיבוד';

  @override
  String get processingLimitReached => 'הגעת למגבלה החודשית';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'לעבד $count הקלטות?',
      one: 'לעבד $count הקלטה?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'בערך $count דקות',
      one: 'בערך $count דקה',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'בערך $hours שעות',
      one: 'בערך $hours שעה',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'ממתין לצליל';

  @override
  String get agentHandoffNotDelivered => 'לא נמסר';

  @override
  String get agentHandoffUnconfirmedTitle => 'לא אושר';

  @override
  String agentHandoffUnconfirmed(String name) {
    return 'ייתכן שהבקשה כבר הגיעה ל-$name. כדאי לבדוק ב-$name לפני שמבקשים שוב.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name הגיע למגבלה';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name לא מחובר';
  }

  @override
  String get agentHandoffDeclined => 'לא נשלח. Omi לא יכול לעשות את זה בעצמו.';

  @override
  String get agentHandoffEarlierMessages => 'גם הודעות אחרונות מהצ\'אט יישלחו.';

  @override
  String get agentHandoffIncluded => 'נכלל בבקשה מאוחרת יותר.';

  @override
  String get agentHandoffAsksOnce => 'בפעם הבאה Omi ישלח מיד, עם הודעות אחרונות אם צריך.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name יענה גם לכפתור בתליון שלך במקום Omi. אפשר לשנות את זה באינטגרציות.';
  }

  @override
  String get pendantButtonTitle => 'כפתור התליון';

  @override
  String get pendantButtonOmiDetail => 'עונה לכפתור בתליון שלך';

  @override
  String pendantButtonPressOnce(String name) {
    return 'לחיצה אחת כדי לדבר עם $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'נדרשת הגדרת קול';

  @override
  String get pendantButtonSendTest => 'שלח בדיקה';

  @override
  String get pendantButtonTestDelivered => 'נמסר';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'נמסר תוך $latencyMs מילישניות';
  }

  @override
  String get pendantButtonTestNotConfigured => 'תיבת הקול טרם הוגדרה';

  @override
  String get pendantButtonTestNotListening => 'הסוכן לא מקשיב כרגע';

  @override
  String get pendantButtonTestWakeUnavailable => 'שירות ההפעלה לא זמין — נסה שוב';

  @override
  String get pendantButtonTestTimeout => 'פג הזמן שהוקצב להמתנה ל־Webhook';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL נדחתה';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook החזיר $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'יותר מדי בדיקות. המתן דקה ונסה שוב.';

  @override
  String get pendantButtonTestFailed => 'לא ניתן היה לשלוח את הבדיקה. נסה שוב.';

  @override
  String get updatePaymentMethod => 'עדכון שיטת תשלום';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'אודיו ללא גיבוי מאושר ($duration) עלול ללכת לאיבוד לצמיתות.';
  }

  @override
  String get exportIncomplete => 'Omi לא הצליח לכלול את כל הנתונים שלך. לא שותף אף קובץ.';

  @override
  String get exportSaveFailed => 'לא ניתן היה לשמור את הייצוא במכשיר הזה. בדוק את שטח האחסון הפנוי ונסה שוב.';

  @override
  String get syncInvalidFile => 'Omi לא הצליח להעלות קובץ בפורמט הזה. פנה לתמיכה לקבלת עזרה.';

  @override
  String get transcriptReadUnavailable => 'אנחנו לא מצליחים לטעון את התמלול הזה כרגע.';

  @override
  String get connectDotStepPaste => 'הדבק את ההודעה שהועתקה ב-Dot שלך';

  @override
  String get connectDotSetUp => 'הגדר ב-Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'לא מקוון · עודכן $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'לא ניתן לרענן · עודכן $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'עודכן לאחרונה $time';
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
  String get batteryAfterFirstCharge => 'הסוללה מוצגת לאחר הטעינה הראשונה (כ־20–30 דקות)';

  @override
  String get batteryChargingFirstReading => 'סוללה בטעינה · קריאה בעוד כ־20–30 דקות';

  @override
  String get batteryFirstChargeFullLabel => 'טעינה מלאה';

  @override
  String get batteryFirstChargeFullValue => 'כ־45–60 דקות';

  @override
  String get batteryFirstChargeReliableLabel => 'קריאה אמינה';

  @override
  String get batteryFirstChargeReliableValue => 'כ־20–30 דקות על המטען';

  @override
  String get batteryFirstChargeSheetBody =>
      'אחוז הסוללה של ה־Omi שלך הופך אמין לאחר הטעינה הראשונה. עד אז נסתיר אותו כדי שלא תראה מספר לא מדויק.';

  @override
  String get batteryFirstChargeSheetTitle => 'קריאת סוללה';

  @override
  String get batteryFirstChargeUnplugTip => 'בזמן טעינה, ייתכן שהקריאה תישאר מוסתרת עד שתוציא לרגע את ה־Omi מהמטען.';

  @override
  String get pairingEmptyBlue => 'אור כחול? נתק את Omi מהטלפון השני שלך.';

  @override
  String get pairingEmptyRed => 'אור אדום קבוע או מהבהב? החזק את Omi קרוב לאייפון שלך.';

  @override
  String get pairingEmptyWake => 'אין אור? לחץ פעם אחת על הכפתור של Omi. עדיין כבוי? טען אותו.';

  @override
  String get useLocationInChat => 'שימוש במיקום בצ\'אט';

  @override
  String get useLocationInChatDesc =>
      'שתף את המיקום שלך עם הצ\'אט של Omi ועם חיפוש באינטרנט כדי לקבל תשובות מקומיות כמו מזג אוויר ומקומות בסביבה.';

  @override
  String get pairingTurnBluetoothOn => 'הפעלת Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'ה-Bluetooth כבוי. הפעל אותו כדי למצוא את ה-Omi שלך.';

  @override
  String get pairingBluetoothWaiting => 'ברגע שה-Bluetooth יהיה מוכן, Omi יתחיל לחפש.';

  @override
  String get pairingBluetoothUnavailable => 'בדוק את הגדרות ה-Bluetooth בטלפון שלך ונסה שוב.';

  @override
  String get pairingNearbyDevices => 'אפשר מכשירים בקרבת מקום';

  @override
  String get pairingNearbyReason => 'Omi זקוק להרשאה הזו כדי למצוא את המכשיר הלביש שלך ולהתחבר אליו.';

  @override
  String get pairingLocationReason => 'הגרסה הזו של Android דורשת גישה למיקום כדי למצוא את ה-Omi שלך.';

  @override
  String get pairingNearbySettings => 'בהגדרות, הקש על הרשאות ואפשר מכשירים בקרבת מקום עבור Omi.';

  @override
  String get pairingLocationSettings => 'בהגדרות, הקש על הרשאות ואפשר גישה למיקום עבור Omi בזמן השימוש באפליקציה.';

  @override
  String get pairingBluetoothOffTitle => 'הפעלת ה-Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'ממתין ל-Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'ה-Bluetooth אינו זמין';

  @override
  String get setupGetOmiDevice => 'רכשו Omi';

  @override
  String get pairingErrorTryAgain => 'לא הצלחנו להתחבר. בואו ננסה שוב.';
}
