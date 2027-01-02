// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Bengali Bangla (`bn`).
class AppLocalizationsBn extends AppLocalizations {
  AppLocalizationsBn([String locale = 'bn']) : super(locale);

  @override
  String get chunkTimelineSharing => 'রেকর্ডিংয়ের নির্ভরযোগ্যতার রিপোর্ট শেয়ার করুন';

  @override
  String get chunkTimelineSharingDescription =>
      'হারিয়ে যাওয়া রেকর্ডিংয়ের কারণ খুঁজতে Omi সাপোর্টে রেকর্ডিংয়ের সময়, আপলোডের অবস্থা ও ডিভাইসের অবস্থা পাঠান। রিপোর্টে অডিও বা প্রতিলিপি থাকে না।';

  @override
  String get sessionExpiredSignInAgain => 'সেশনের মেয়াদ শেষ হয়েছে — আবার সাইন ইন করুন।';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'কথোপকথন';

  @override
  String get transcriptTab => 'প্রতিলিপি';

  @override
  String get actionItemsTab => 'কাজ';

  @override
  String get deleteConversationTitle => 'কথোপকথন মুছে ফেলুন?';

  @override
  String get conversationDeleteCloudWarning =>
      'আপনার অ্যাকাউন্ট ও সিঙ্ক করা সব ডিভাইস থেকে ক্লাউড কপি মুছে যাবে। পূর্বাবস্থায় ফেরার সময় শেষ হলে আর ফিরিয়ে আনা যাবে না।';

  @override
  String get deleteConversationMessage =>
      'সংশ্লিষ্ট কাজ, অডিও ও স্মৃতিগুলোও মুছে যাবে। আপনি যেসব স্মৃতি লিখেছেন বা সম্পাদনা করেছেন, সেগুলো থাকবে।';

  @override
  String get confirm => 'নিশ্চিত করুন';

  @override
  String get cancel => 'বাতিল';

  @override
  String get ok => 'ঠিক আছে';

  @override
  String get delete => 'মুছুন';

  @override
  String get add => 'যোগ করুন';

  @override
  String get update => 'আপডেট করুন';

  @override
  String get save => 'সংরক্ষণ করুন';

  @override
  String get edit => 'সম্পাদনা করুন';

  @override
  String get close => 'বন্ধ করুন';

  @override
  String get clear => 'সাফ করুন';

  @override
  String get copyTranscript => 'প্রতিলিপি কপি করুন';

  @override
  String get copySummary => 'সারসংক্ষেপ কপি করুন';

  @override
  String get copyConversationId => 'কথোপকথন আইডি কপি করুন';

  @override
  String get conversationIdCopied => 'কথোপকথন আইডি ক্লিপবোর্ডে কপি হয়েছে';

  @override
  String get testPrompt => 'পরীক্ষা প্রম্পট';

  @override
  String get reprocessConversation => 'কথোপকথন পুনরায় প্রক্রিয়া করুন';

  @override
  String get deleteConversation => 'কথোপকথন মুছুন';

  @override
  String get contentCopied => 'বিষয়বস্তু ক্লিপবোর্ডে কপি হয়েছে';

  @override
  String get failedToUpdateStarred => 'তারকা চিহ্ন অবস্থা আপডেট করতে ব্যর্থ হয়েছে।';

  @override
  String get conversationUrlNotShared => 'কথোপকথন URL শেয়ার করা যায়নি।';

  @override
  String get errorProcessingConversation => 'কথোপকথন প্রক্রিয়া করার সময় ত্রুটি। অনুগ্রহ করে পরে আবার চেষ্টা করুন।';

  @override
  String get noInternetConnection => 'ইন্টারনেট সংযোগ নেই';

  @override
  String get unableToDeleteConversation => 'কথোপকথন মুছতে অক্ষম';

  @override
  String get somethingWentWrong => 'কিছু ভুল হয়েছে! অনুগ্রহ করে পরে আবার চেষ্টা করুন।';

  @override
  String get copyErrorMessage => 'ত্রুটি বার্তা কপি করুন';

  @override
  String get errorCopied => 'ত্রুটি বার্তা ক্লিপবোর্ডে কপি হয়েছে';

  @override
  String get remaining => 'অবশিষ্ট';

  @override
  String get loading => 'লোড হচ্ছে…';

  @override
  String get loadingDuration => 'সময়কাল লোড হচ্ছে…';

  @override
  String secondsCount(int count) {
    return '$count সেকেন্ড';
  }

  @override
  String get people => 'মানুষ';

  @override
  String get addNewPerson => 'নতুন ব্যক্তি যোগ করুন';

  @override
  String get editPerson => 'ব্যক্তি সম্পাদনা করুন';

  @override
  String get createPersonHint => 'একজন নতুন ব্যক্তি তৈরি করুন এবং Omi কে তাদের কণ্ঠস্বর চিনতে প্রশিক্ষণ দিন!';

  @override
  String get speechProfile => 'ভয়েস প্রোফাইল';

  @override
  String sampleNumber(int number) {
    return 'নমুনা $number';
  }

  @override
  String get settings => 'সেটিংস';

  @override
  String get language => 'ভাষা';

  @override
  String get selectLanguage => 'ভাষা নির্বাচন করুন';

  @override
  String get deleting => 'মুছছে…';

  @override
  String get pleaseCompleteAuthentication => 'আপনার ব্রাউজারে প্রমাণীকরণ সম্পূর্ণ করুন। সম্পন্ন হলে, অ্যাপে ফিরে আসুন।';

  @override
  String get failedToStartAuthentication => 'প্রমাণীকরণ শুরু করতে ব্যর্থ';

  @override
  String get importStarted => 'আমদানি শুরু হয়েছে! এটি সম্পূর্ণ হলে আপনাকে সূচিত করা হবে।';

  @override
  String get failedToStartImport => 'আমদানি শুরু করতে ব্যর্থ। অনুগ্রহ করে আবার চেষ্টা করুন।';

  @override
  String get couldNotAccessFile => 'নির্বাচিত ফাইলটি অ্যাক্সেস করা যায়নি';

  @override
  String get askOmi => 'Omi কে জিজ্ঞাসা করুন';

  @override
  String get done => 'সম্পন্ন';

  @override
  String get disconnected => 'সংযোগ বিচ্ছিন্ন';

  @override
  String get searching => 'অনুসন্ধান করছে';

  @override
  String get connectDevice => 'ডিভাইস সংযুক্ত করুন';

  @override
  String get monthlyLimitReached => 'আপনি আপনার মাসিক সীমায় পৌঁছেছেন।';

  @override
  String get checkUsage => 'ব্যবহার পরীক্ষা করুন';

  @override
  String get syncingRecordings => 'রেকর্ডিং সিঙ্ক করছে';

  @override
  String get recordingsToSync => 'সিঙ্ক করার জন্য রেকর্ডিং';

  @override
  String get allCaughtUp => 'সবকিছু ধরা পড়েছে';

  @override
  String get sync => 'সিঙ্ক করুন';

  @override
  String get pendantUpToDate => 'পেন্ডেন্ট আপডেট-এ-ডেট';

  @override
  String get allRecordingsSynced => 'সমস্ত রেকর্ডিং সিঙ্ক হয়েছে';

  @override
  String get syncingInProgress => 'সিঙ্ক করা চলছে';

  @override
  String get readyToSync => 'সিঙ্ক করার জন্য প্রস্তুত';

  @override
  String get tapSyncToStart => 'শুরু করতে সিঙ্ক ট্যাপ করুন';

  @override
  String get pendantStopQuestionTitle => 'আপনি কেন পেন্ডেন্ট পরা বন্ধ করেছেন?';

  @override
  String get pendantStopReasonUncomfortable => 'পরতে অস্বস্তিকর';

  @override
  String get pendantStopReasonHabit => 'ভুলে যাই বা কখনও অভ্যাস হয়নি';

  @override
  String get pendantStopReasonCharging => 'চার্জ করা ঝামেলার';

  @override
  String get pendantStopReasonValue => 'যথেষ্ট দরকারি নয়';

  @override
  String get pendantStopReasonDevice => 'ডিভাইসের সমস্যা';

  @override
  String get pendantStopReasonOther => 'অন্য';

  @override
  String get pendantStopOptionalNote => 'একটি নোট যোগ করুন (ঐচ্ছিক)';

  @override
  String get pendantStopSendNote => 'নোট পাঠান';

  @override
  String get pendantStopQuestionThanks => 'আপনার প্রতিক্রিয়া শেয়ার করার জন্য ধন্যবাদ';

  @override
  String get pendantNotConnected => 'পেন্ডেন্ট সংযুক্ত নয়। সিঙ্ক করতে সংযুক্ত করুন।';

  @override
  String get everythingSynced => 'সবকিছু ইতিমধ্যে সিঙ্ক হয়েছে।';

  @override
  String get recordingsNotSynced => 'আপনার এমন রেকর্ডিং রয়েছে যা এখনও সিঙ্ক হয়নি।';

  @override
  String get syncingBackground => 'আমরা আপনার রেকর্ডিং পটভূমিতে সিঙ্ক করতে থাকব।';

  @override
  String get noConversationsYet => 'এখনো কোনো কথোপকথন নেই';

  @override
  String get noStarredConversations => 'কোনো তারকা চিহ্নিত কথোপকথন নেই';

  @override
  String get starConversationHint => 'একটি কথোপকথনকে তারকা চিহ্নিত করতে, এটি খুলুন এবং হেডারে তারকা আইকনে ট্যাপ করুন।';

  @override
  String get searchConversations => 'কথোপকথন খুঁজুন';

  @override
  String selectedCount(int count) {
    return '$count নির্বাচিত';
  }

  @override
  String get merge => 'মার্জ করুন';

  @override
  String get mergeConversations => 'কথোপকথন মার্জ করুন';

  @override
  String mergeConversationsMessage(int count) {
    return 'এটি $count টি কথোপকথনকে একটিতে একত্রিত করবে। মূল কথোপকথনগুলি মুছে ফেলা হবে এবং পুনরুদ্ধার করা যাবে না।';
  }

  @override
  String get mergingInBackground => 'পটভূমিতে মার্জ করছে। এটি একটি মুহূর্ত সময় নিতে পারে।';

  @override
  String get failedToStartMerge => 'মার্জ শুরু করতে ব্যর্থ';

  @override
  String get askAnything => 'যেকোনো কিছু জিজ্ঞাসা করুন';

  @override
  String get noMessagesYet => 'এখনো কোনো বার্তা নেই!\nকেন আপনি একটি কথোপকথন শুরু করবেন না?';

  @override
  String get deletingMessages => 'Omi এর স্মৃতি থেকে আপনার বার্তা মুছছে…';

  @override
  String get messageCopied => '✨ বার্তা ক্লিপবোর্ডে কপি হয়েছে';

  @override
  String get cannotReportOwnMessage => 'আপনি আপনার নিজের বার্তা রিপোর্ট করতে পারবেন না।';

  @override
  String get reportMessage => 'বার্তা রিপোর্ট করুন';

  @override
  String get reportMessageConfirm => 'এই বার্তাটি রিপোর্ট করবেন?';

  @override
  String get messageReported => 'বার্তা সফলভাবে রিপোর্ট করা হয়েছে।';

  @override
  String get thankYouFeedback => 'আপনার প্রতিক্রিয়ার জন্য ধন্যবাদ!';

  @override
  String get clearChat => 'চ্যাট সাফ করুন';

  @override
  String get clearChatConfirm => 'এই চ্যাটের সব বার্তা মুছে যাবে। এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';

  @override
  String get maxFilesLimit => 'আপনি একবারে শুধুমাত্র 4 টি ফাইল আপলোড করতে পারেন';

  @override
  String get chatWithOmi => 'Omi এর সাথে চ্যাট করুন';

  @override
  String get apps => 'অ্যাপস';

  @override
  String get noAppsFound => 'কোনো অ্যাপ পাওয়া যায়নি';

  @override
  String get tryAdjustingSearch => 'আপনার অনুসন্ধান বা ফিল্টার সামঞ্জস্য করার চেষ্টা করুন';

  @override
  String get createYourOwnApp => 'আপনার নিজের অ্যাপ তৈরি করুন';

  @override
  String get searchApps => 'অ্যাপস খুঁজুন';

  @override
  String get myApps => 'আমার তৈরি';

  @override
  String get installedApps => 'ইনস্টল করা অ্যাপস';

  @override
  String get unableToFetchApps =>
      'অ্যাপস পেতে অক্ষম :(\n\nঅনুগ্রহ করে আপনার ইন্টারনেট সংযোগ পরীক্ষা করুন এবং আবার চেষ্টা করুন।';

  @override
  String get aboutOmi => 'Omi সম্পর্কে';

  @override
  String get privacyPolicy => 'গোপনীয়তা নীতি';

  @override
  String get visitWebsite => 'ওয়েবসাইট পরিদর্শন করুন';

  @override
  String get helpOrInquiries => 'সাহায্য বা জিজ্ঞাসা?';

  @override
  String get joinCommunity => 'সম্প্রদায়ে যোগ দিন!';

  @override
  String get deleteAccountTitle => 'অ্যাকাউন্ট মুছুন';

  @override
  String get deleteAccountConfirm => 'আপনি কি নিশ্চিত যে আপনি আপনার অ্যাকাউন্ট মুছতে চান?';

  @override
  String get cannotBeUndone => 'এটি আনডু করা যাবে না।';

  @override
  String get allDataErased => 'আপনার স্মৃতি এবং কথোপকথন মুছে ফেলা হবে।';

  @override
  String get appsDisconnected => 'আপনার অ্যাপ এবং ইন্টিগ্রেশন সংযোগ বিচ্ছিন্ন হবে।';

  @override
  String get exportBeforeDelete =>
      'আপনি আপনার অ্যাকাউন্ট মুছে ফেলার আগে আপনার ডেটা এক্সপোর্ট করতে পারেন, কিন্তু একবার মুছে গেলে, এটি পুনরুদ্ধার করা যাবে না।';

  @override
  String get deleteAccountCheckbox =>
      'আমি বুঝি যে আমার অ্যাকাউন্ট মুছে ফেলা স্থায়ী এবং সমস্ত ডেটা, স্মৃতি এবং কথোপকথন সহ হারিয়ে যাবে এবং পুনরুদ্ধার করা যাবে না।';

  @override
  String get areYouSure => 'আপনি নিশ্চিত?';

  @override
  String get deleteAccountFinal =>
      'এই পদক্ষেপটি অপ্রতিবর্তনীয় এবং আপনার অ্যাকাউন্ট এবং সমস্ত সম্পর্কিত ডেটা স্থায়ীভাবে মুছে ফেলবে। আপনি কি এগিয়ে যেতে চান?';

  @override
  String get deleteNow => 'এখনই মুছুন';

  @override
  String get goBack => 'ফিরে যান';

  @override
  String get checkBoxToConfirm =>
      'নিশ্চিত করতে বক্স চেক করুন যে আপনি বুঝেন যে আপনার অ্যাকাউন্ট মুছে ফেলা স্থায়ী এবং অপ্রতিবর্তনীয়।';

  @override
  String get profile => 'প্রোফাইল';

  @override
  String get name => 'নাম';

  @override
  String get email => 'ইমেইল';

  @override
  String get customVocabulary => 'কাস্টম শব্দাবলী';

  @override
  String get identifyingOthers => 'অন্যদের সনাক্ত করা';

  @override
  String get paymentMethods => 'পেমেন্ট পদ্ধতি';

  @override
  String get conversationDisplay => 'কথোপকথন প্রদর্শন';

  @override
  String get dataPrivacy => 'ডেটা গোপনীয়তা';

  @override
  String get userId => 'ব্যবহারকারী ID';

  @override
  String get notSet => 'সেট নয়';

  @override
  String get userIdCopied => 'ব্যবহারকারী ID ক্লিপবোর্ডে কপি হয়েছে';

  @override
  String get systemDefault => 'সিস্টেম ডিফল্ট';

  @override
  String get planAndUsage => 'পরিকল্পনা এবং ব্যবহার';

  @override
  String get offlineSync => 'অফলাইন সিঙ্ক';

  @override
  String get autoSync => 'স্বয়ংক্রিয় সিঙ্ক';

  @override
  String get autoSyncDescription => 'আপনার ডিভাইস সংযুক্ত হলে অফলাইন রেকর্ডিংগুলি স্বয়ংক্রিয়ভাবে সিঙ্ক করুন';

  @override
  String get omiButtonActions => 'Omi বোতাম অ্যাকশন';

  @override
  String get deviceSettings => 'ডিভাইস সেটিংস';

  @override
  String get integrations => 'ইন্টিগ্রেশনগুলি';

  @override
  String get suggestFeature => 'একটি ফিচার প্রস্তাব করুন';

  @override
  String get helpCenter => 'সহায়তা কেন্দ্র';

  @override
  String get developerSettings => 'ডেভেলপার সেটিংস';

  @override
  String get getOmiForMac => 'Mac এর জন্য Omi পান';

  @override
  String get referralProgram => 'রেফারেল প্রোগ্রাম';

  @override
  String get signOut => 'সাইন আউট করুন';

  @override
  String get appAndDeviceCopied => 'অ্যাপ এবং ডিভাইসের বিবরণ কপি হয়েছে';

  @override
  String get wrapped2025 => 'র্যাপড 2025';

  @override
  String get yourPrivacyYourControl => 'আপনার গোপনীয়তা, আপনার নিয়ন্ত্রণ';

  @override
  String get learnMore => 'আরও শিখুন…';

  @override
  String get dataProtectionLevel => 'ডেটা সুরক্ষা স্তর';

  @override
  String get appAccess => 'অ্যাপ অ্যাক্সেস';

  @override
  String get appAccessDesc =>
      'নিম্নলিখিত অ্যাপগুলি আপনার ডেটা অ্যাক্সেস করতে পারে। একটি অ্যাপের অনুমতি পরিচালনা করতে এটিতে ট্যাপ করুন।';

  @override
  String get noAppsExternalAccess => 'কোনো ইনস্টল করা অ্যাপের আপনার ডেটায় বাহ্যিক অ্যাক্সেস নেই।';

  @override
  String get deviceName => 'ডিভাইসের নাম';

  @override
  String get deviceId => 'ডিভাইস ID';

  @override
  String get firmware => 'ফার্মওয়্যার';

  @override
  String get sdCardSync => 'SD কার্ড সিঙ্ক';

  @override
  String get hardwareRevision => 'হার্ডওয়্যার সংশোধন';

  @override
  String get modelNumber => 'মডেল নম্বর';

  @override
  String get manufacturer => 'নির্মাতা';

  @override
  String get doubleTap => 'দ্বিগুণ ট্যাপ';

  @override
  String get ledBrightness => 'LED উজ্জ্বলতা';

  @override
  String get micGain => 'মাইক গেইন';

  @override
  String get disconnect => 'সংযোগ বিচ্ছিন্ন করুন';

  @override
  String get forgetDevice => 'ডিভাইস ভুলে যান';

  @override
  String get chargingIssues => 'চার্জিং সমস্যা';

  @override
  String get disconnectDevice => 'ডিভাইস সংযোগ বিচ্ছিন্ন করুন';

  @override
  String get unpairDevice => 'ডিভাইস আনপেয়ার করুন';

  @override
  String get unpairAndForget => 'ডিভাইস আনপেয়ার এবং ভুলে যান';

  @override
  String get deviceDisconnectedMessage => 'আপনার Omi সংযোগ বিচ্ছিন্ন হয়েছে 😔';

  @override
  String get deviceUnpairedMessage =>
      'ডিভাইস আনপেয়ার করা হয়েছে। আনপেয়ারিং সম্পূর্ণ করতে সেটিংস > ব্লুটুথ যান এবং ডিভাইসটি ভুলে যান।';

  @override
  String get unpairDialogTitle => 'ডিভাইস আনপেয়ার করুন';

  @override
  String get unpairDialogMessage =>
      'এটি ডিভাইসটি আনপেয়ার করবে যাতে এটি অন্য ফোনের সাথে সংযুক্ত হতে পারে। আপনাকে সেটিংস > ব্লুটুথ যেতে হবে এবং প্রক্রিয়াটি সম্পূর্ণ করতে ডিভাইসটি ভুলে যেতে হবে।';

  @override
  String get deviceLastKnownLocation => 'সর্বশেষ পরিচিত অবস্থান';

  @override
  String get deviceApproximateLocation => 'আনুমানিক সর্বশেষ অবস্থান';

  @override
  String deviceLastSeenWhen(String when) {
    return 'সর্বশেষ দেখা গেছে $when';
  }

  @override
  String get deviceLastSeenJustNow => 'সর্বশেষ দেখা গেছে এইমাত্র';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'অবস্থান সংরক্ষণ করা হয়েছে $when, সংযোগ বিচ্ছিন্ন হওয়ার আগে';
  }

  @override
  String get openInMaps => 'মানচিত্রে খুলুন';

  @override
  String get deviceSaveLastLocation => 'শেষ অবস্থান সংরক্ষণ করুন';

  @override
  String get deviceSaveLastLocationDesc =>
      'পরের বার আপনার ডিভাইসের সংযোগ কোথায় বিচ্ছিন্ন হয় তা দেখতে অবস্থানের অ্যাক্সেস অনুমতি দিন।';

  @override
  String get deviceNotConnected => 'ডিভাইস সংযুক্ত নয়';

  @override
  String get connectDeviceMessage => 'ডিভাইস সেটিংস এবং কাস্টমাইজেশন অ্যাক্সেস করতে আপনার Omi ডিভাইস সংযুক্ত করুন';

  @override
  String get deviceInfoSection => 'ডিভাইস তথ্য';

  @override
  String get customizationSection => 'কাস্টমাইজেশন';

  @override
  String get hardwareSection => 'হার্ডওয়্যার';

  @override
  String get v2Undetected => 'অফলাইন সিঙ্ক উপলব্ধ নয়';

  @override
  String get v2UndetectedMessage =>
      'অফলাইন সিঙ্কের জন্য SD কার্ড স্টোরেজ সহ একটি সংযুক্ত Omi ডিভাইস প্রয়োজন। আপনার বর্তমান ডিভাইসটি এটি সমর্থন করে না।';

  @override
  String get endConversation => 'কথোপকথন শেষ করুন';

  @override
  String get pauseResume => 'বিরাম/পুনরায় শুরু করুন';

  @override
  String get starConversation => 'কথোপকথনকে তারকা চিহ্নিত করুন';

  @override
  String get doubleTapAction => 'দ্বিগুণ ট্যাপ ক্রিয়া';

  @override
  String get endAndProcess => 'কথোপকথন শেষ এবং প্রক্রিয়া করুন';

  @override
  String get pauseResumeRecording => 'রেকর্ডিং বিরাম/পুনরায় শুরু করুন';

  @override
  String get starOngoing => 'চলমান কথোপকথনকে তারকা চিহ্নিত করুন';

  @override
  String get off => 'বন্ধ';

  @override
  String get max => 'সর্বোচ্চ';

  @override
  String get mute => 'নিঃশব্দ করুন';

  @override
  String get quiet => 'শান্ত';

  @override
  String get normal => 'সাধারণ';

  @override
  String get high => 'উচ্চ';

  @override
  String get micGainDescMuted => 'মাইক্রোফোন নিঃশব্দ করা হয়েছে';

  @override
  String get micGainDescLow => 'খুব শান্ত - জোরালো পরিবেশের জন্য';

  @override
  String get micGainDescModerate => 'শান্ত - মধ্যম শব্দের জন্য';

  @override
  String get micGainDescNeutral => 'নিরপেক্ষ - সুষম রেকর্ডিং';

  @override
  String get micGainDescSlightlyBoosted => 'সামান্য বৃদ্ধি - সাধারণ ব্যবহার';

  @override
  String get micGainDescBoosted => 'বৃদ্ধি - শান্ত পরিবেশের জন্য';

  @override
  String get micGainDescHigh => 'উচ্চ - দূরবর্তী বা নরম কণ্ঠের জন্য';

  @override
  String get micGainDescVeryHigh => 'খুব উচ্চ - খুব শান্ত উৎসের জন্য';

  @override
  String get micGainDescMax => 'সর্বোচ্চ - সতর্কতার সাথে ব্যবহার করুন';

  @override
  String get developerSettingsTitle => 'ডেভেলপার সেটিংস';

  @override
  String get saving => 'সংরক্ষণ করছে…';

  @override
  String get beta => 'বিটা';

  @override
  String get transcription => 'ট্রান্সক্রিপশন';

  @override
  String get conversationTimeout => 'কথোপকথন টাইমআউট';

  @override
  String get conversationTimeoutConfig => 'কথোপকথন শেষ করার আগে Omi কতক্ষণ নীরবতার অপেক্ষা করে';

  @override
  String get importData => 'ডেটা আমদানি করুন';

  @override
  String get debugDiagnostics => 'ডিবাগ এবং ডায়াগনস্টিক্স';

  @override
  String get endpointUrl => 'এন্ডপয়েন্ট URL';

  @override
  String get noApiKeys => 'এখনো কোনো API কী নেই';

  @override
  String get createKeyToStart => 'শুরু করতে একটি কী তৈরি করুন';

  @override
  String get createKey => 'কী তৈরি করুন';

  @override
  String get docs => 'ডকুমেন্টেশন';

  @override
  String get yourOmiInsights => 'আপনার Omi অন্তর্দৃষ্টি';

  @override
  String get today => 'আজ';

  @override
  String get thisMonth => 'এই মাস';

  @override
  String get thisYear => 'এই বছর';

  @override
  String get allTime => 'সর্বকাল';

  @override
  String get noActivityYet => 'এখনো কোনো কার্যকলাপ নেই';

  @override
  String get startConversationToSeeInsights =>
      'এখানে আপনার ব্যবহার অন্তর্দৃষ্টি দেখতে Omi এর সাথে একটি কথোপকথন শুরু করুন।';

  @override
  String get listening => 'শোনা';

  @override
  String get listeningSubtitle => 'মোট সময় Omi সক্রিয়ভাবে শুনেছে।';

  @override
  String get understanding => 'বোঝা';

  @override
  String get providing => 'প্রদান করা';

  @override
  String get providingSubtitle => 'কাজ এবং নোট, স্বয়ংক্রিয়ভাবে ক্যাপচার করা।';

  @override
  String get remembering => 'স্মরণ করা';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'প্ল্যান পরিচালনা করুন';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'আপনার প্ল্যান $date এ বাতিল হবে।';
  }

  @override
  String get basicPlan => 'বিনামূল্যে পরিকল্পনা';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$limit মিনিটের মধ্যে $used ব্যবহৃত হয়েছে';
  }

  @override
  String get upgrade => 'আপগ্রেড করুন';

  @override
  String get upgradeToUnlimited => 'Omi Pro-তে আপগ্রেড করুন';

  @override
  String basicPlanDesc(int limit) {
    return 'আপনার পরিকল্পনায় মাসিক $limit বিনামূল্যে মিনিট রয়েছে। আনলিমিটেডে যেতে আপগ্রেড করুন।';
  }

  @override
  String get shareStatsMessage => 'আমার Omi পরিসংখ্যান শেয়ার করছি! (omi.me - আপনার সর্বদা-চালু AI সহায়ক)';

  @override
  String get sharePeriodToday => 'আজ, Omi এর ছিল:';

  @override
  String get sharePeriodMonth => 'এই মাস, Omi এর ছিল:';

  @override
  String get sharePeriodYear => 'এই বছর, Omi এর ছিল:';

  @override
  String get sharePeriodAllTime => 'এখন পর্যন্ত, Omi এর ছিল:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 $minutes মিনিট শুনেছে';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 $words শব্দ বুঝেছে';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ $count অন্তর্দৃষ্টি প্রদান করেছে';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 $count স্মৃতি মনে রেখেছে';
  }

  @override
  String get debugLogs => 'ডিবাগ লগ';

  @override
  String get debugLogsAutoDelete => '3 দিনের পরে স্বয়ংক্রিয়ভাবে মুছে যায়।';

  @override
  String get noLogFilesFound => 'কোনো লগ ফাইল পাওয়া যায়নি।';

  @override
  String get omiDebugLog => 'Omi ডিবাগ লগ';

  @override
  String get logShared => 'লগ শেয়ার করা হয়েছে';

  @override
  String get selectLogFile => 'লগ ফাইল নির্বাচন করুন';

  @override
  String get shareLogs => 'লগ শেয়ার করুন';

  @override
  String get debugLogCleared => 'ডিবাগ লগ সাফ করা হয়েছে';

  @override
  String get exportStarted => 'এক্সপোর্ট শুরু হয়েছে। এটি কয়েক সেকেন্ড সময় নিতে পারে…';

  @override
  String get exportAllData => 'সমস্ত ডেটা এক্সপোর্ট করুন';

  @override
  String get exportDataDesc => 'কথোপকথন একটি JSON ফাইলে এক্সপোর্ট করুন';

  @override
  String get exportedConversations => 'Omi এর কাছ থেকে রপ্তানি করা কথোপকথন';

  @override
  String get exportShared => 'এক্সপোর্ট শেয়ার করা হয়েছে';

  @override
  String get deleteKnowledgeGraphTitle => 'জ্ঞান গ্রাফ মুছুন?';

  @override
  String get knowledgeGraphDeleted => 'জ্ঞান গ্রাফ মুছে ফেলা হয়েছে';

  @override
  String deleteGraphFailed(String error) {
    return 'গ্রাফ মুছতে ব্যর্থ: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'জ্ঞান গ্রাফ মুছুন';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP সার্ভার';

  @override
  String get mcpServerDesc => 'AI সহায়কদের আপনার ডেটায় সংযুক্ত করুন';

  @override
  String get serverUrl => 'সার্ভার URL';

  @override
  String get urlCopied => 'URL কপি হয়েছে';

  @override
  String get apiKeyAuth => 'API কী প্রমাণীকরণ';

  @override
  String get header => 'হেডার';

  @override
  String get authorizationBearer => 'অনুমোদন: বহন <কী>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'ক্লায়েন্ট ID';

  @override
  String get clientSecret => 'ক্লায়েন্ট গোপনীয়তা';

  @override
  String get useMcpApiKey => 'আপনার MCP API কী ব্যবহার করুন';

  @override
  String get webhooks => 'ওয়েবহুক';

  @override
  String get conversationEvents => 'কথোপকথন ইভেন্ট';

  @override
  String get newConversationCreated => 'নতুন কথোপকথন তৈরি হয়েছে';

  @override
  String get realtimeTranscript => 'রিয়েল-টাইম ট্রান্সক্রিপ্ট';

  @override
  String get transcriptReceived => 'ট্রান্সক্রিপ্ট প্রাপ্ত';

  @override
  String get audioBytes => 'অডিও বাইট';

  @override
  String get audioDataReceived => 'অডিও ডেটা প্রাপ্ত';

  @override
  String get intervalSeconds => 'বিরতি (সেকেন্ড)';

  @override
  String get daySummary => 'দিনের সারসংক্ষেপ';

  @override
  String get summaryGenerated => 'সারসংক্ষেপ তৈরি হয়েছে';

  @override
  String get claudeDesktop => 'Claude ডেস্কটপ';

  @override
  String get copyConfig => 'কনফিগ কপি করুন';

  @override
  String get configCopied => 'কনফিগ ক্লিপবোর্ডে কপি হয়েছে';

  @override
  String get listeningMins => 'শোনা (মিনিট)';

  @override
  String get understandingWords => 'বোঝা (শব্দ)';

  @override
  String get insights => 'অন্তর্দৃষ্টি';

  @override
  String get memories => 'স্মৃতি';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return 'এই মাসে $limit মিনিটের মধ্যে $used ব্যবহৃত হয়েছে';
  }

  @override
  String get visibility => 'দৃশ্যমানতা';

  @override
  String get visibilitySubtitle => 'নিয়ন্ত্রণ করুন কোন কথোপকথনগুলি আপনার তালিকায় উপস্থিত হয়';

  @override
  String get showShortConversations => 'সংক্ষিপ্ত কথোপকথন দেখান';

  @override
  String get showShortConversationsDesc => 'থ্রেশহোল্ডের চেয়ে সংক্ষিপ্ত কথোপকথন প্রদর্শন করুন';

  @override
  String get showDiscardedConversations => 'ফিল্টার করা কথোপকথন দেখান';

  @override
  String get showDiscardedConversationsDesc => 'হোমে ফিল্টার করা এবং পটভূমির শব্দের কথোপকথন অন্তর্ভুক্ত করুন';

  @override
  String get shortConversationThreshold => 'সংক্ষিপ্ত কথোপকথন থ্রেশহোল্ড';

  @override
  String get shortConversationThresholdSubtitle => 'এর চেয়ে সংক্ষিপ্ত কথোপকথন উপরে সক্ষম না করলে লুকানো হবে';

  @override
  String get durationThreshold => 'সময়কাল থ্রেশহোল্ড';

  @override
  String get durationThresholdDesc => 'এর চেয়ে সংক্ষিপ্ত কথোপকথন লুকান';

  @override
  String minLabel(int count) {
    return '$count মিনিট';
  }

  @override
  String get customVocabularyTitle => 'কাস্টম শব্দাবলী';

  @override
  String get addWords => 'শব্দ যোগ করুন';

  @override
  String get addWordsDesc => 'নাম, শর্তাবলী বা অস্বাভাবিক শব্দ';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'সংযুক্ত করুন';

  @override
  String get comingSoon => 'শীঘ্রই আসছে';

  @override
  String get integrationsFooter => 'আপনার অ্যাপ সংযুক্ত করুন চ্যাটে ডেটা এবং মেট্রিক্স দেখতে।';

  @override
  String get completeAuthInBrowser =>
      'অনুগ্রহ করে আপনার ব্রাউজারে প্রমাণীকরণ সম্পূর্ণ করুন। সম্পন্ন হলে, অ্যাপে ফিরে আসুন।';

  @override
  String failedToStartAuth(String appName) {
    return '$appName প্রমাণীকরণ শুরু করতে ব্যর্থ';
  }

  @override
  String disconnectAppTitle(String appName) {
    return '$appName সংযোগ বিচ্ছিন্ন করুন?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'আপনি যেকোনো সময় $appName আবার সংযুক্ত করতে পারবেন।';
  }

  @override
  String disconnectedFrom(String appName) {
    return '$appName থেকে সংযোগ বিচ্ছিন্ন';
  }

  @override
  String get failedToDisconnect => 'সংযোগ বিচ্ছিন্ন করতে ব্যর্থ';

  @override
  String connectTo(String appName) {
    return '$appName এ সংযুক্ত করুন';
  }

  @override
  String authAccessMessage(String appName) {
    return 'আপনার $appName ডেটা অ্যাক্সেস করার জন্য Omi কে অনুমোদন করতে হবে। এটি প্রমাণীকরণের জন্য আপনার ব্রাউজার খুলবে।';
  }

  @override
  String get continueAction => 'চালিয়ে যান';

  @override
  String get languageTitle => 'ভাষা';

  @override
  String get primaryLanguage => 'প্রাথমিক ভাষা';

  @override
  String get automaticTranslation => 'স্বয়ংক্রিয় অনুবাদ';

  @override
  String get detectLanguages => '10+ ভাষা সনাক্ত করুন';

  @override
  String get authorizeSavingRecordings => 'রেকর্ডিং সংরক্ষণ অনুমোদন করুন';

  @override
  String get thanksForAuthorizing => 'অনুমোদনের জন্য ধন্যবাদ!';

  @override
  String get needYourPermission => 'আমাদের আপনার অনুমতি প্রয়োজন';

  @override
  String get alreadyGavePermission =>
      'আপনি ইতিমধ্যে আমাদের আপনার রেকর্ডিং সংরক্ষণ করার অনুমতি দিয়েছেন। এখানে আমাদের এটি প্রয়োজনের একটি অনুস্মারক রয়েছে:';

  @override
  String get wouldLikePermission => 'আমরা আপনার কণ্ঠস্বর রেকর্ডিং সংরক্ষণ করার অনুমতি চাই। এখানে কেন রয়েছে:';

  @override
  String get improveSpeechProfile => 'আপনার কণ্ঠ প্রোফাইল উন্নত করুন';

  @override
  String get improveSpeechProfileDesc =>
      'আমরা রেকর্ডিং ব্যবহার করে আপনার ব্যক্তিগত কণ্ঠ প্রোফাইলকে আরও প্রশিক্ষণ এবং উন্নত করি।';

  @override
  String get trainFamilyProfiles => 'বন্ধু এবং পরিবারের জন্য প্রোফাইল প্রশিক্ষণ করুন';

  @override
  String get trainFamilyProfilesDesc =>
      'আপনার রেকর্ডিং আমাদের আপনার বন্ধু এবং পরিবারকে চিনতে এবং প্রোফাইল তৈরি করতে সাহায্য করে।';

  @override
  String get enhanceTranscriptAccuracy => 'ট্রান্সক্রিপ্ট নির্ভুলতা উন্নত করুন';

  @override
  String get legalNotice =>
      'আইনি নোটিশ: ভয়েস ডেটা রেকর্ড এবং সংরক্ষণের আইনি বৈধতা আপনার অবস্থান এবং আপনি এই বৈশিষ্ট্যটি কীভাবে ব্যবহার করেন তার উপর নির্ভর করে পরিবর্তিত হতে পারে। স্থানীয় আইন এবং প্রবিধান মেনে চলা নিশ্চিত করা আপনার দায়িত্ব।';

  @override
  String get alreadyAuthorized => 'ইতিমধ্যে অনুমোদিত';

  @override
  String get authorize => 'অনুমোদন করুন';

  @override
  String get revokeAuthorization => 'অনুমোদন প্রত্যাহার করুন';

  @override
  String get authorizationSuccessful => 'অনুমোদন সফল!';

  @override
  String get failedToAuthorize => 'অনুমোদন করতে ব্যর্থ। আবার চেষ্টা করুন।';

  @override
  String get authorizationRevoked => 'অনুমোদন প্রত্যাহার করা হয়েছে।';

  @override
  String get recordingsDeleted => 'রেকর্ডিংগুলি মুছে ফেলা হয়েছে।';

  @override
  String get failedToRevoke => 'অনুমোদন প্রত্যাহার করতে ব্যর্থ। আবার চেষ্টা করুন।';

  @override
  String get permissionRevokedTitle => 'অনুমতি প্রত্যাহার করা হয়েছে';

  @override
  String get permissionRevokedMessage => 'আপনি কি আপনার বিদ্যমান সমস্ত রেকর্ডিংও সরাতে চান?';

  @override
  String get yes => 'হ্যাঁ';

  @override
  String get editName => 'নাম সম্পাদনা করুন';

  @override
  String get howShouldOmiCallYou => 'Omi আপনাকে কী নাম দিয়ে ডাকবে?';

  @override
  String get enterYourName => 'আপনার নাম লিখুন';

  @override
  String get nameCannotBeEmpty => 'নাম খালি থাকতে পারে না';

  @override
  String get nameUpdatedSuccessfully => 'নাম সফলভাবে আপডেট করা হয়েছে!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'নির্বাচিত ক্যালেন্ডার পড়ুন। নতুন ইভেন্টে $calendar ব্যবহার হবে।';
  }

  @override
  String get calendarSettings => 'ক্যালেন্ডার সেটিংস';

  @override
  String get calendarProviders => 'ক্যালেন্ডার প্রদানকারীরা';

  @override
  String get macOsCalendar => 'macOS ক্যালেন্ডার';

  @override
  String get connectMacOsCalendar => 'আপনার স্থানীয় macOS ক্যালেন্ডার সংযুক্ত করুন';

  @override
  String get googleCalendar => 'Google ক্যালেন্ডার';

  @override
  String get syncGoogleAccount => 'আপনার Google অ্যাকাউন্টের সাথে সিঙ্ক করুন';

  @override
  String get showMeetingsMenuBar => 'মেনু বারে আসন্ন মিটিংগুলি দেখান';

  @override
  String get showMeetingsMenuBarDesc => 'macOS মেনু বারে আপনার পরবর্তী মিটিং এবং সময় পর্যন্ত প্রদর্শন করুন';

  @override
  String get showEventsNoParticipants => 'অংশগ্রহণকারী ছাড়াই ইভেন্টগুলি দেখান';

  @override
  String get showEventsNoParticipantsDesc => 'সক্ষম হলে, আসন্ন অংশগ্রহণকারী বা ভিডিও লিংক ছাড়াই ইভেন্টগুলি দেখায়।';

  @override
  String get yourMeetings => 'আপনার মিটিংগুলি';

  @override
  String get refresh => 'রিফ্রেশ করুন';

  @override
  String get noUpcomingMeetings => 'আসন্ন কোনো মিটিং নেই';

  @override
  String get checkingNextDays => 'পরবর্তী 30 দিন পরীক্ষা করছেন';

  @override
  String get tomorrow => 'আগামীকাল';

  @override
  String get googleCalendarComingSoon => 'Google ক্যালেন্ডার ইন্টিগ্রেশন শীঘ্রই আসছে!';

  @override
  String connectedAsUser(String userId) {
    return 'ব্যবহারকারী হিসাবে সংযুক্ত: $userId';
  }

  @override
  String get defaultWorkspace => 'ডিফল্ট কর্মক্ষেত্র';

  @override
  String get tasksCreatedInWorkspace => 'এই কর্মক্ষেত্রে কাজগুলি তৈরি করা হবে';

  @override
  String get defaultProjectOptional => 'ডিফল্ট প্রকল্প (ঐচ্ছিক)';

  @override
  String get leaveUnselectedTasks => 'প্রকল্প ছাড়াই কাজগুলি তৈরি করতে নির্বাচিত রেখে যান';

  @override
  String get noProjectsInWorkspace => 'এই কর্মক্ষেত্রে কোনো প্রকল্প পাওয়া যায়নি';

  @override
  String get conversationTimeoutDesc =>
      'অটোম্যাটিকভাবে একটি কথোপকথন শেষ করার আগে নীরবতায় কতক্ষণ অপেক্ষা করবেন তা চয়ন করুন:';

  @override
  String get timeout2Minutes => '2 মিনিট';

  @override
  String get timeout2MinutesDesc => '2 মিনিট নীরবতার পরে কথোপকথন শেষ করুন';

  @override
  String get timeout5Minutes => '5 মিনিট';

  @override
  String get timeout5MinutesDesc => '5 মিনিট নীরবতার পরে কথোপকথন শেষ করুন';

  @override
  String get timeout10Minutes => '10 মিনিট';

  @override
  String get timeout10MinutesDesc => '10 মিনিট নীরবতার পরে কথোপকথন শেষ করুন';

  @override
  String get timeout30Minutes => '30 মিনিট';

  @override
  String get timeout30MinutesDesc => '30 মিনিট নীরবতার পরে কথোপকথন শেষ করুন';

  @override
  String get timeout4Hours => '4 ঘন্টা';

  @override
  String get timeout4HoursDesc => '4 ঘন্টা নীরবতার পরে কথোপকথন শেষ করুন';

  @override
  String get conversationEndAfterHours => 'কথোপকথনগুলি এখন 4 ঘন্টা নীরবতার পরে শেষ হবে';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'কথোপকথনগুলি এখন $minutes মিনিটের নীরবতার পরে শেষ হবে';
  }

  @override
  String get tellUsPrimaryLanguage => 'আমাদের বলুন আপনার প্রাথমিক ভাষা';

  @override
  String get languageForTranscription => 'Omi এই ভাষা ট্রান্সক্রিপশন, সারাংশ ও স্মৃতির জন্য ব্যবহার করে।';

  @override
  String get singleLanguageModeInfo => 'একক ভাষা মোড সক্ষম। উচ্চতর নির্ভুলতার জন্য অনুবাদ অক্ষম করা হয়েছে।';

  @override
  String get searchLanguageHint => 'নাম বা কোডের মাধ্যমে ভাষা অনুসন্ধান করুন';

  @override
  String get noLanguagesFound => 'কোনো ভাষা পাওয়া যায়নি';

  @override
  String get skip => 'এড়িয়ে যান';

  @override
  String languageSetTo(String language) {
    return '$language তে ভাষা সেট করা হয়েছে';
  }

  @override
  String get failedToSetLanguage => 'ভাষা সেট করতে ব্যর্থ';

  @override
  String appSettings(String appName) {
    return '$appName সেটিংস';
  }

  @override
  String disconnectFromApp(String appName) {
    return '$appName থেকে সংযোগ বিচ্ছিন্ন করবেন?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'এটি আপনার $appName প্রমাণীকরণ সরিয়ে দেবে। আবার ব্যবহার করতে আপনাকে পুনরায় সংযুক্ত করতে হবে।';
  }

  @override
  String connectedToApp(String appName) {
    return '$appName এর সাথে সংযুক্ত';
  }

  @override
  String get account => 'অ্যাকাউন্ট';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'আপনার কাজগুলি আপনার $appName অ্যাকাউন্টে সিঙ্ক করা হবে';
  }

  @override
  String get defaultSpace => 'ডিফল্ট স্পেস';

  @override
  String get selectSpaceInWorkspace => 'আপনার কর্মক্ষেত্রে একটি স্পেস নির্বাচন করুন';

  @override
  String get noSpacesInWorkspace => 'এই কর্মক্ষেত্রে কোনো স্পেস পাওয়া যায়নি';

  @override
  String get defaultList => 'ডিফল্ট তালিকা';

  @override
  String get tasksAddedToList => 'কাজগুলি এই তালিকায় যোগ করা হবে';

  @override
  String get noListsInSpace => 'এই স্পেসে কোনো তালিকা পাওয়া যায়নি';

  @override
  String failedToLoadRepos(String error) {
    return 'রিপোজিটরি লোড করতে ব্যর্থ: $error';
  }

  @override
  String get defaultRepoSaved => 'ডিফল্ট রিপোজিটরি সংরক্ষিত হয়েছে';

  @override
  String get failedToSaveDefaultRepo => 'ডিফল্ট রিপোজিটরি সংরক্ষণ করতে ব্যর্থ';

  @override
  String get defaultRepository => 'ডিফল্ট রিপোজিটরি';

  @override
  String get selectDefaultRepoDesc =>
      'সমস্যা তৈরির জন্য একটি ডিফল্ট রিপোজিটরি নির্বাচন করুন। আপনি এখনও সমস্যা তৈরি করার সময় একটি ভিন্ন রিপোজিটরি নির্দিষ্ট করতে পারেন।';

  @override
  String get noReposFound => 'কোনো রিপোজিটরি পাওয়া যায়নি';

  @override
  String get private => 'ব্যক্তিগত';

  @override
  String updatedDate(String date) {
    return '$date আপডেট করা হয়েছে';
  }

  @override
  String get yesterday => 'গতকাল';

  @override
  String daysAgo(int count) {
    return '$count দিন আগে';
  }

  @override
  String get oneWeekAgo => '1 সপ্তাহ আগে';

  @override
  String weeksAgo(int count) {
    return '$count সপ্তাহ আগে';
  }

  @override
  String get oneMonthAgo => '1 মাস আগে';

  @override
  String monthsAgo(int count) {
    return '$count মাস আগে';
  }

  @override
  String get issuesCreatedInRepo => 'সমস্যাগুলি আপনার ডিফল্ট রিপোজিটরিতে তৈরি করা হবে';

  @override
  String get taskIntegrations => 'কাজ ইন্টিগ্রেশন';

  @override
  String get configureSettings => 'সেটিংস কনফিগার করুন';

  @override
  String get completeAuthBrowser => 'আপনার ব্রাউজারে প্রমাণীকরণ সম্পন্ন করুন। একবার সম্পন্ন হলে অ্যাপে ফিরে আসুন।';

  @override
  String failedToStartAppAuth(String appName) {
    return '$appName প্রমাণীকরণ শুরু করতে ব্যর্থ';
  }

  @override
  String connectToAppTitle(String appName) {
    return '$appName এর সাথে সংযোগ করুন';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'আপনার $appName অ্যাকাউন্টে কাজ তৈরি করতে Omi অনুমোদন করতে হবে। এটি প্রমাণীকরণের জন্য আপনার ব্রাউজার খুলবে।';
  }

  @override
  String get continueButton => 'চালিয়ে যান';

  @override
  String appIntegration(String appName) {
    return '$appName ইন্টিগ্রেশন';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName এখনো সমর্থিত নয়।';
  }

  @override
  String get gotIt => 'বুঝলাম';

  @override
  String get tasksExportedOneApp => 'কাজগুলি একবারে একটি অ্যাপে রপ্তানি করা যেতে পারে।';

  @override
  String get completeYourUpgrade => 'আপগ্রেড সম্পন্ন করুন';

  @override
  String get importConfiguration => 'কনফিগারেশন আমদানি করুন';

  @override
  String get exportConfiguration => 'কনফিগারেশন রপ্তানি করুন';

  @override
  String get bringYourOwn => 'নিজের নিয়ে আসুন';

  @override
  String get payYourSttProvider => 'Omi-তে বিনামূল্যে। আপনি সরাসরি আপনার ট্রান্সক্রিপশন প্রদানকারীকে অর্থ দেন।';

  @override
  String get omiUnlimited => 'Omi আনলিমিটেড';

  @override
  String get hostRequired => 'হোস্ট প্রয়োজন';

  @override
  String get validPortRequired => 'বৈধ পোর্ট প্রয়োজন';

  @override
  String get validWebsocketUrlRequired => 'বৈধ WebSocket URL প্রয়োজন (wss://)';

  @override
  String get apiUrlRequired => 'API URL প্রয়োজন';

  @override
  String get apiKeyRequired => 'API চাবি প্রয়োজন';

  @override
  String get invalidJsonConfig => 'অবৈধ JSON কনফিগারেশন';

  @override
  String errorSaving(String error) {
    return 'সংরক্ষণে ত্রুটি: $error';
  }

  @override
  String get configCopiedToClipboard => 'কনফিগ ক্লিপবোর্ডে অনুলিপি করা হয়েছে';

  @override
  String get pasteJsonConfig => 'নীচে আপনার JSON কনফিগারেশন পেস্ট করুন:';

  @override
  String get addApiKeyAfterImport => 'আমদানির পরে আপনাকে নিজের API চাবি যোগ করতে হবে';

  @override
  String get paste => 'পেস্ট করুন';

  @override
  String get import => 'আমদানি করুন';

  @override
  String get invalidProviderInConfig => 'কনফিগারেশনে অবৈধ প্রদানকারী';

  @override
  String importedConfig(String providerName) {
    return 'আমদানি করা $providerName কনফিগারেশন';
  }

  @override
  String invalidJson(String error) {
    return 'অবৈধ JSON: $error';
  }

  @override
  String get provider => 'প্রদানকারী';

  @override
  String get live => 'সরাসরি';

  @override
  String get onDevice => 'ডিভাইসে';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'আপনার STT HTTP এন্ডপয়েন্ট লিখুন';

  @override
  String get websocketUrl => 'WebSocket URL';

  @override
  String get enterLiveSttWebsocket => 'আপনার সরাসরি STT WebSocket এন্ডপয়েন্ট লিখুন';

  @override
  String get apiKey => 'API চাবি';

  @override
  String get enterApiKey => 'আপনার API চাবি লিখুন';

  @override
  String get storedLocallyNeverShared =>
      'API কী এই ফোনে সংরক্ষিত থাকে এবং আপনার প্রতিলিপি পরিষেবা প্রদানকারীর কাছে পাঠানো হয়।';

  @override
  String get host => 'হোস্ট';

  @override
  String get port => 'পোর্ট';

  @override
  String get advanced => 'উন্নত';

  @override
  String get configuration => 'কনফিগারেশন';

  @override
  String get requestConfiguration => 'কনফিগারেশন অনুরোধ করুন';

  @override
  String get responseSchema => 'প্রতিক্রিয়া স্কিমা';

  @override
  String get modified => 'সংশোধিত';

  @override
  String get resetRequestConfig => 'অনুরোধ কনফিগ ডিফল্টে রিসেট করুন';

  @override
  String get logs => 'লগ';

  @override
  String get logsCopied => 'লগ অনুলিপি করা হয়েছে';

  @override
  String get noLogsYet => 'এখনো কোনো লগ নেই। আপনার ট্রান্সক্রিপশন প্রদানকারীর কাছে অনুরোধ দেখতে কিছু রেকর্ড করুন।';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device এমন একটি ফরম্যাটে রেকর্ড করে যা এই প্রদানকারী পড়তে পারে না ($reason), তাই পরিবর্তে Omi-এর ট্রান্সক্রিপশন ব্যবহার করা হবে।';
  }

  @override
  String get omiTranscription => 'Omi ট্রান্সক্রিপশন';

  @override
  String get instantSpeakerLabels => 'তাত্ক্ষণিক স্পিকার লেবেল';

  @override
  String get languageTranslation => '100+ ভাষা অনুবাদ';

  @override
  String get autoLanguageDetection => 'স্বয়ংক্রিয় ভাষা সনাক্তকরণ';

  @override
  String get saveChanges => 'পরিবর্তনগুলি সংরক্ষণ করুন';

  @override
  String get resetToDefault => 'ডিফল্টে রিসেট করুন';

  @override
  String get viewTemplate => 'টেমপ্লেট দেখুন';

  @override
  String get trySomethingLike => 'এরকম কিছু চেষ্টা করুন…';

  @override
  String get tryIt => 'চেষ্টা করুন';

  @override
  String get creatingPlan => 'পরিকল্পনা তৈরি করছেন';

  @override
  String get developingLogic => 'লজিক্স বিকাশ করছেন';

  @override
  String get designingApp => 'অ্যাপ ডিজাইন করছেন';

  @override
  String get generatingIconStep => 'আইকন তৈরি করছেন';

  @override
  String get finalTouches => 'চূড়ান্ত স্পর্শ';

  @override
  String get processing => 'প্রক্রিয়াধীন';

  @override
  String get features => 'বৈশিষ্ট্য';

  @override
  String get creatingYourApp => 'আপনার অ্যাপ তৈরি করছেন…';

  @override
  String get generatingIcon => 'আইকন তৈরি করছেন…';

  @override
  String get whatShouldWeMake => 'আমরা কী তৈরি করব?';

  @override
  String get appName => 'অ্যাপের নাম';

  @override
  String get description => 'বর্ণনা';

  @override
  String get publicLabel => 'সার্বজনীন';

  @override
  String get privateLabel => 'ব্যক্তিগত';

  @override
  String get free => 'বিনামূল্যে';

  @override
  String get perMonth => '/ মাস';

  @override
  String get tailoredConversationSummaries => 'কাস্টমাইজড কথোপকথন সারসংক্ষেপ';

  @override
  String get customChatbotPersonality => 'কাস্টম চ্যাটবট ব্যক্তিত্ব';

  @override
  String get makePublic => 'সার্বজনীন করুন';

  @override
  String get anyoneCanDiscover => 'যে কেউ আপনার অ্যাপ আবিষ্কার করতে পারে';

  @override
  String get onlyYouCanUse => 'শুধুমাত্র আপনি এই অ্যাপ ব্যবহার করতে পারেন';

  @override
  String get paidApp => 'অর্থপ্রাপ্ত অ্যাপ';

  @override
  String get usersPayToUse => 'ব্যবহারকারীরা আপনার অ্যাপ ব্যবহার করতে অর্থ প্রদান করে';

  @override
  String get freeForEveryone => 'সবার জন্য বিনামূল্যে';

  @override
  String get perMonthLabel => '/ মাস';

  @override
  String get creating => 'তৈরি করছেন…';

  @override
  String get createApp => 'অ্যাপ তৈরি করুন';

  @override
  String get searchingForDevices => 'ডিভাইসগুলি অনুসন্ধান করছেন';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ডিভাইস',
      one: 'ডিভাইস',
    );
    return '$count $_temp0 কাছাকাছি';
  }

  @override
  String get pairingSuccessful => 'আপনি সংযুক্ত হয়েছেন!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Apple Watch এ সংযোগ করতে ত্রুটি: $error';
  }

  @override
  String get dontShowAgain => 'আর দেখাবেন না';

  @override
  String get iUnderstand => 'আমি বুঝি';

  @override
  String get enableBluetooth => 'Bluetooth সক্ষম করুন';

  @override
  String get bluetoothNeeded =>
      'আপনার পরিধানযোগ্যের সাথে সংযোগ করতে Omi এর Bluetooth দরকার। Bluetooth সক্ষম করুন এবং আবার চেষ্টা করুন।';

  @override
  String get contactSupport => 'সাপোর্টের সাথে যোগাযোগ করবেন?';

  @override
  String get connectLater => 'পরে সংযোগ করুন';

  @override
  String get grantPermissions => 'অনুমতি প্রদান করুন';

  @override
  String get backgroundActivity => 'পটভূমিতে কার্যকলাপ';

  @override
  String get backgroundActivityDesc =>
      'আপনার স্ক্রিন বন্ধ থাকলে বা আপনি অন্য অ্যাপ ব্যবহার করলে Omi রেকর্ডিং চালিয়ে যেতে পারে।';

  @override
  String get locationAccess => 'অবস্থান অ্যাক্সেস';

  @override
  String get locationAccessDesc => 'যাতে Omi আপনার কথোপকথন কোথায় হয়েছে তা লিখে রাখতে পারে।';

  @override
  String get notifications => 'বিজ্ঞপ্তি';

  @override
  String get notificationsDesc =>
      'যাতে Omi আপনাকে কথোপকথনের সারাংশ, টাস্ক রিমাইন্ডার এবং আপনার অ্যাপ থেকে উত্তর পাঠাতে পারে।';

  @override
  String get locationServiceDisabled => 'অবস্থান সেবা অক্ষম করা হয়েছে';

  @override
  String get locationServiceDisabledDesc => 'এই ডিভাইসে লোকেশন সার্ভিস বন্ধ। সেটিংসে চালু করুন।';

  @override
  String get backgroundLocationDenied => 'পটভূমি অবস্থান অ্যাক্সেস অনুমোদিত নয়';

  @override
  String get backgroundLocationDeniedDesc => 'ডিভাইস সেটিংসে যান এবং অবস্থান অনুমতি \"সর্বদা অনুমোদন করুন\" এ সেট করুন';

  @override
  String get lovingOmi => 'Omi ভালোবাসছেন?';

  @override
  String get maybeLater => 'হয়তো পরে';

  @override
  String get speechProfileIntro => 'Omi কে আপনার লক্ষ্য এবং আপনার কণ্ঠস্বর শিখতে হবে। আপনি পরে এটি সংশোধন করতে পারবেন।';

  @override
  String get getStarted => 'শুরু করুন';

  @override
  String get allDone => 'সবকিছু সম্পন্ন!';

  @override
  String get skipThisQuestion => 'এই প্রশ্নটি এড়িয়ে যান';

  @override
  String get skipForNow => 'এখনের জন্য এড়িয়ে যান';

  @override
  String get connectionError => 'সংযোগ ত্রুটি';

  @override
  String get connectionErrorDesc =>
      'সার্ভারের সাথে সংযোগ করতে ব্যর্থ। আপনার ইন্টারনেট সংযোগ পরীক্ষা করুন এবং আবার চেষ্টা করুন।';

  @override
  String get invalidRecordingMultipleSpeakers => 'অবৈধ রেকর্ডিং সনাক্ত করা হয়েছে';

  @override
  String get multipleSpeakersDesc =>
      'এটি দেখে মনে হচ্ছে রেকর্ডিংয়ে একাধিক স্পিকার রয়েছে। নিশ্চিত করুন যে আপনি একটি শান্ত স্থানে আছেন এবং আবার চেষ্টা করুন।';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'যথেষ্ট কথা সনাক্ত করা হয়নি। আরও কথা বলুন এবং আবার চেষ্টা করুন।';

  @override
  String get invalidRecordingDesc => 'নিশ্চিত করুন যে আপনি কমপক্ষে 5 সেকেন্ড এবং 90 এর চেয়ে বেশি নয় কথা বলেছেন।';

  @override
  String get areYouThere => 'আপনি কি সেখানে আছেন?';

  @override
  String get noSpeechDesc => 'আমরা কোনো কথা সনাক্ত করতে পারিনি। কমপক্ষে 10 সেকেন্ড এবং 3 মিনিটের বেশি নয় কথা বলুন।';

  @override
  String get connectionLost => 'সংযোগ হারিয়ে গেছে';

  @override
  String get connectionLostDesc => 'সংযোগ বাধাগ্রস্ত হয়েছে। আপনার ইন্টারনেট সংযোগ পরীক্ষা করুন এবং আবার চেষ্টা করুন।';

  @override
  String get tryAgain => 'আবার চেষ্টা করুন';

  @override
  String get connectOmiOmiGlass => 'Omi / OmiGlass সংযোগ করুন';

  @override
  String get continueWithoutDevice => 'ডিভাইস ছাড়াই চালিয়ে যান';

  @override
  String get permissionsRequired => 'অনুমতি প্রয়োজন';

  @override
  String get permissionsRequiredDesc =>
      'এই অ্যাপটি সঠিকভাবে কাজ করার জন্য Bluetooth এবং অবস্থান অনুমতি প্রয়োজন। সেটিংসে সক্ষম করুন।';

  @override
  String get openSettings => 'সেটিংস খুলুন';

  @override
  String get whatsYourName => 'আপনার নাম কি?';

  @override
  String get speakTranscribeSummarize => 'আপনি কথা বলুন। Omi নোট নেবে।';

  @override
  String get signInWithApple => 'Apple দিয়ে সাইন ইন করুন';

  @override
  String get signInWithGoogle => 'Google দিয়ে সাইন ইন করুন';

  @override
  String get byContinuingAgree => 'চালিয়ে যাওয়ার মাধ্যমে আপনি সম্মত হচ্ছেন ';

  @override
  String get termsOfUse => 'ব্যবহারের শর্তাবলী';

  @override
  String get omiYourAiCompanion => 'Omi - আপনার AI সহযোগী';

  @override
  String get captureEveryMoment => 'Omi আপনার কথোপকথন রেকর্ড করে\nআপনার জন্য সারাংশ ও করণীয় তালিকা লিখে দেয়।';

  @override
  String get appleWatchSetup => 'Apple Watch সেটআপ';

  @override
  String get permissionRequestedExclaim => 'আপনার Apple Watch-এ ফিরে যান';

  @override
  String get microphonePermission => 'Omi-কে আপনাকে শুনতে দিন';

  @override
  String get permissionGrantedNow => 'আপনার Apple Watch-এ Omi খুলুন, তারপর এখানে “চালিয়ে যান” ট্যাপ করুন।';

  @override
  String get needMicrophonePermission =>
      'কথোপকথন রেকর্ড করার জন্য Omi-র মাইক্রোফোন অ্যাক্সেস প্রয়োজন। “চালিয়ে যান” ট্যাপ করুন, তারপর আপনার iPhone-এ অ্যাক্সেসের অনুমতি দেবেন কি না বেছে নিন। Omi আপনার ঘড়িতে বন্ধ হয়ে গেলে সেটি আবার খুলুন।';

  @override
  String get grantPermissionButton => 'চালিয়ে যান';

  @override
  String get needHelp => 'সাহায্যের প্রয়োজন?';

  @override
  String get troubleshootingSteps =>
      'আপনার ঘড়িতে Omi ইনস্টল করে খুলুন। রেকর্ড করতে চাইলে মাইক্রোফোন অ্যাক্সেসের অনুমতি দিন। অ্যাপ বন্ধ হয়ে গেলে সেটি আবার খুলুন। তারপর আপনার iPhone-এ “চালিয়ে যান” ট্যাপ করুন।';

  @override
  String get recordingStartedSuccessfully => 'রেকর্ডিং সফলভাবে শুরু হয়েছে!';

  @override
  String get permissionNotGrantedYet =>
      'Omi-র এখনও মাইক্রোফোন অ্যাক্সেস প্রয়োজন। আপনার সেটিংস দেখে ঘড়িতে Omi আবার খুলুন।';

  @override
  String get errorRequestingPermission => 'মাইক্রোফোন অ্যাক্সেস চাওয়া যায়নি। আবার চেষ্টা করুন।';

  @override
  String get errorStartingRecording => 'আপনার Apple Watch-এর সংযোগ পরীক্ষা করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get selectPrimaryLanguage => 'আপনার প্রাথমিক ভাষা নির্বাচন করুন';

  @override
  String get languageBenefits => 'Omi আপনি যা বলেন তা লিখে রাখবে এবং এই ভাষায় সারাংশ ও স্মৃতি তৈরি করবে।';

  @override
  String get whatsYourPrimaryLanguage => 'আপনার প্রাথমিক ভাষা কি?';

  @override
  String get selectYourLanguage => 'আপনার ভাষা নির্বাচন করুন';

  @override
  String get actionItemsTitle => 'কাজ';

  @override
  String get actionItemsDescription =>
      'সম্পাদন করতে ট্যাপ করুন • নির্বাচন করতে দীর্ঘ চাপুন • অ্যাকশনের জন্য স্যোয়াইপ করুন';

  @override
  String get tabToDo => 'করার কাজ';

  @override
  String get tabDone => 'সম্পন্ন';

  @override
  String get tabOld => 'পুরানো';

  @override
  String get emptyTodoMessage => '🎉 সব শেষ!\nকোনো অপেক্ষমাণ কাজ নেই';

  @override
  String get emptyDoneMessage => 'এখনও কোনো সম্পন্ন আইটেম নেই';

  @override
  String get emptyOldMessage => '✅ পুরানো কাজ নেই';

  @override
  String get noItems => 'কোনো আইটেম নেই';

  @override
  String get actionItemMarkedIncomplete => 'কাজ অসম্পূর্ণ হিসাবে চিহ্নিত করা হয়েছে';

  @override
  String get actionItemCompleted => 'কাজ সম্পন্ন হয়েছে';

  @override
  String get deleteActionItemTitle => 'কাজ মুছুন';

  @override
  String get deleteActionItemMessage => 'এই কাজটি মুছবেন?';

  @override
  String get deleteSelectedItemsTitle => 'নির্বাচিত আইটেম মুছুন';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return '$countটি নির্বাচিত কাজ$s মুছবেন?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'কাজ \"$description\" মুছে ফেলা হয়েছে';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$countটি কাজ$s মুছে ফেলা হয়েছে';
  }

  @override
  String get failedToDeleteItem => 'কাজ মুছতে ব্যর্থ';

  @override
  String get failedToDeleteItems => 'আইটেম মুছতে ব্যর্থ';

  @override
  String get failedToDeleteSomeItems => 'কিছু আইটেম মুছতে ব্যর্থ';

  @override
  String get welcomeActionItemsTitle => 'কাজের জন্য প্রস্তুত';

  @override
  String get welcomeActionItemsDescription =>
      'আপনার AI স্বয়ংক্রিয়ভাবে আপনার কথোপকথন থেকে কাজ বের করবে। সেগুলি তৈরি হলে এখানে প্রদর্শিত হবে।';

  @override
  String get autoExtractionFeature => 'কথোপকথন থেকে স্বয়ংক্রিয়ভাবে বের করা';

  @override
  String get editSwipeFeature => 'সম্পাদন করতে ট্যাপ করুন, সম্পূর্ণ বা মুছতে স্যোয়াইপ করুন';

  @override
  String itemsSelected(int count) {
    return '$count নির্বাচিত';
  }

  @override
  String get selectAll => 'সব নির্বাচন করুন';

  @override
  String get deleteSelected => 'নির্বাচিত মুছুন';

  @override
  String get searchMemories => 'স্মৃতি অনুসন্ধান করুন';

  @override
  String get memoryDeleted => 'স্মৃতি মুছে ফেলা হয়েছে।';

  @override
  String get memoryHistoryPartial =>
      'স্মৃতির ইতিহাসের কিছু অংশ পাওয়া যাচ্ছে না। এখন পর্যন্ত পাওয়া ইতিহাস দেখানো হচ্ছে।';

  @override
  String get memoryHistory => 'ইতিহাস';

  @override
  String get recordingWithYourPhone => 'আপনার ফোনে রেকর্ড হচ্ছে';

  @override
  String get wrapUp => 'শেষ করুন';

  @override
  String get recordingDiscarded => 'রেকর্ডিং বাতিল হয়েছে';

  @override
  String get undo => 'পূর্বাবস্থা';

  @override
  String get noMemoriesYet => 'এখনও কোনো স্মৃতি নেই';

  @override
  String get noAutoMemories => 'এখনও কোনো স্বয়ংক্রিয়ভাবে বের করা স্মৃতি নেই';

  @override
  String get noManualMemories => 'এখনও কোনো ম্যানুয়াল স্মৃতি নেই';

  @override
  String get noMemoriesInCategories => 'এই বিভাগে কোনো স্মৃতি নেই';

  @override
  String get noMemoriesFound => 'কোনো স্মৃতি পাওয়া যায়নি';

  @override
  String get addFirstMemory => 'আপনার প্রথম স্মৃতি যোগ করুন';

  @override
  String get clearMemoryTitle => 'Omi এর স্মৃতি পরিষ্কার করুন';

  @override
  String get clearMemoryMessage => 'আপনার সব স্মৃতি মুছে যাবে। এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';

  @override
  String get clearMemoryButton => 'স্মৃতি পরিষ্কার করুন';

  @override
  String get memoryClearedSuccess => 'Omi এর আপনার সম্পর্কে স্মৃতি পরিষ্কার করা হয়েছে';

  @override
  String get noMemoriesToDelete => 'মুছতে কোনো স্মৃতি নেই';

  @override
  String get createMemoryTooltip => 'নতুন স্মৃতি তৈরি করুন';

  @override
  String get createActionItemTooltip => 'নতুন কাজ তৈরি করুন';

  @override
  String get memoryManagement => 'স্মৃতি ব্যবস্থাপনা';

  @override
  String get filterMemories => 'স্মৃতি ফিল্টার করুন';

  @override
  String totalMemoriesCount(int count) {
    return 'আপনার $count মোট স্মৃতি আছে';
  }

  @override
  String get publicMemories => 'সার্বজনীন স্মৃতি';

  @override
  String get privateMemories => 'ব্যক্তিগত স্মৃতি';

  @override
  String get makeAllPrivate => 'সব স্মৃতি ব্যক্তিগত করুন';

  @override
  String get makeAllPublic => 'সব স্মৃতি সার্বজনীন করুন';

  @override
  String get deleteAllMemories => 'সব স্মৃতি মুছুন';

  @override
  String get allMemoriesPrivateResult => 'সব স্মৃতি এখন ব্যক্তিগত';

  @override
  String get allMemoriesPublicResult => 'সব স্মৃতি এখন সার্বজনীন';

  @override
  String get newMemory => '✨ নতুন স্মৃতি';

  @override
  String get editMemory => '✏️ স্মৃতি সম্পাদনা করুন';

  @override
  String get pinAsBaseline => 'বেসলাইন হিসেবে পিন করুন';

  @override
  String get unpinAsBaseline => 'বেসলাইন থেকে আনপিন করুন';

  @override
  String get baselineMemory => 'বেসলাইন মেমরি';

  @override
  String get memoryContentHint => 'আমি সকালে মিটিং করতে পছন্দ করি।';

  @override
  String get failedToSaveMemory => 'সংরক্ষণ করতে ব্যর্থ। আপনার সংযোগ পরীক্ষা করুন।';

  @override
  String get saveMemory => 'স্মৃতি সংরক্ষণ করুন';

  @override
  String get retry => 'আবার চেষ্টা করুন';

  @override
  String get createActionItem => 'কাজ তৈরি করুন';

  @override
  String get editActionItem => 'কাজ সম্পাদনা করুন';

  @override
  String get actionItemDescriptionHint => 'কি করতে হবে?';

  @override
  String get actionItemDescriptionEmpty => 'কাজের বর্ণনা খালি হতে পারে না।';

  @override
  String get actionItemUpdated => 'কাজ আপডেট করা হয়েছে';

  @override
  String get failedToUpdateActionItem => 'কাজ আপডেট করতে ব্যর্থ';

  @override
  String get actionItemCreated => 'কাজ তৈরি করা হয়েছে';

  @override
  String get failedToCreateActionItem => 'কাজ তৈরি করতে ব্যর্থ';

  @override
  String get dueDate => 'নির্ধারিত তারিখ';

  @override
  String get time => 'সময়';

  @override
  String get addDueDate => 'নির্ধারিত তারিখ যোগ করুন';

  @override
  String get pressDoneToSave => 'সংরক্ষণ করতে সম্পন্ন চাপুন';

  @override
  String get pressDoneToCreate => 'তৈরি করতে সম্পন্ন চাপুন';

  @override
  String get filterAll => 'সব';

  @override
  String get filterSystem => 'আপনার সম্পর্কে';

  @override
  String get filterInteresting => 'অন্তর্দৃষ্টি';

  @override
  String get filterManual => 'ম্যানুয়াল';

  @override
  String get completed => 'সম্পন্ন';

  @override
  String get markComplete => 'সম্পন্ন হিসাবে চিহ্নিত করুন';

  @override
  String get actionItemDeleted => 'কাজ মুছে ফেলা হয়েছে';

  @override
  String get failedToDeleteActionItem => 'কাজ মুছতে ব্যর্থ';

  @override
  String get deleteActionItemConfirmTitle => 'কাজ মুছুন';

  @override
  String get deleteActionItemConfirmMessage => 'এই কাজটি মুছবেন?';

  @override
  String get appLanguage => 'অ্যাপ ভাষা';

  @override
  String get appInterfaceSectionTitle => 'অ্যাপ ইন্টারফেস';

  @override
  String get speechTranscriptionSectionTitle => 'কথা এবং ট্রান্সক্রিপশন';

  @override
  String get languageSettingsHelperText =>
      'অ্যাপ ভাষা মেনু এবং বোতামগুলি পরিবর্তন করে। প্রাথমিক ভাষা আপনার রেকর্ডিংগুলি কীভাবে ট্রান্সক্রাইব করা হয় তা প্রভাবিত করে।';

  @override
  String get translationNotice => 'অনুবাদ বিজ্ঞপ্তি';

  @override
  String get translationNoticeMessage =>
      'Omi কথোপকথনগুলি আপনার প্রাথমিক ভাষায় অনুবাদ করে। সেটিংস → প্রোফাইলে যেকোনো সময় আপডেট করুন।';

  @override
  String get pleaseCheckInternetConnection => 'আপনার ইন্টারনেট সংযোগ পরীক্ষা করুন এবং আবার চেষ্টা করুন';

  @override
  String get pleaseSelectReason => 'একটি কারণ নির্বাচন করুন';

  @override
  String get tellUsMoreWhatWentWrong => 'কি ভুল হয়েছে তা সম্পর্কে আরও বলুন…';

  @override
  String get selectText => 'পাঠ্য নির্বাচন করুন';

  @override
  String maximumGoalsAllowed(int count) {
    return 'সর্বাধিক $count লক্ষ্য অনুমোদিত';
  }

  @override
  String get conversationCannotBeMerged => 'এই কথোপকথনটি একত্রিত করা যায় না (লক করা বা ইতিমধ্যে একত্রিত করছে)';

  @override
  String get pleaseEnterFolderName => 'একটি ফোল্ডার নাম লিখুন';

  @override
  String get failedToCreateFolder => 'ফোল্ডার তৈরি করতে ব্যর্থ';

  @override
  String get failedToUpdateFolder => 'ফোল্ডার আপডেট করতে ব্যর্থ';

  @override
  String get folderName => 'ফোল্ডার নাম';

  @override
  String get descriptionOptional => 'বর্ণনা (ঐচ্ছিক)';

  @override
  String get failedToDeleteFolder => 'ফোল্ডার মুছতে ব্যর্থ হয়েছে';

  @override
  String get editFolder => 'ফোল্ডার সম্পাদনা করুন';

  @override
  String get deleteFolder => 'ফোল্ডার মুছুন';

  @override
  String get transcriptCopiedToClipboard => 'ট্রান্সক্রিপ্ট ক্লিপবোর্ডে অনুলিপি করা হয়েছে';

  @override
  String get summaryCopiedToClipboard => 'সারাংশ ক্লিপবোর্ডে অনুলিপি করা হয়েছে';

  @override
  String get conversationUrlCouldNotBeShared => 'কথোপকথনের URL শেয়ার করা যায়নি।';

  @override
  String get urlCopiedToClipboard => 'URL ক্লিপবোর্ডে অনুলিপি করা হয়েছে';

  @override
  String get exportTranscript => 'ট্রান্সক্রিপ্ট রপ্তানি করুন';

  @override
  String get exportSummary => 'সারাংশ রপ্তানি করুন';

  @override
  String get exportButton => 'রপ্তানি করুন';

  @override
  String get actionItemsCopiedToClipboard => 'কাজগুলি ক্লিপবোর্ডে অনুলিপি করা হয়েছে';

  @override
  String get summarize => 'সংক্ষিপ্ত করুন';

  @override
  String get generateSummary => 'সারাংশ তৈরি করুন';

  @override
  String get conversationNotFoundOrDeleted => 'কথোপকথন পাওয়া যায়নি বা মুছে ফেলা হয়েছে';

  @override
  String get deleteMemory => 'স্মৃতি মুছুন';

  @override
  String get thisActionCannotBeUndone => 'এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';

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
  String get noMemoriesInCategory => 'এই বিভাগে এখনো কোনো স্মৃতি নেই';

  @override
  String get addYourFirstMemory => 'আপনার প্রথম স্মৃতি যোগ করুন';

  @override
  String get firmwareDisconnectUsb => 'USB বিচ্ছিন্ন করুন';

  @override
  String get firmwareUsbWarning => 'আপডেট সময় USB সংযোগ আপনার ডিভাইস ক্ষতিগ্রস্ত করতে পারে।';

  @override
  String get firmwareBatteryRequirement => 'ব্যাটারি ৩০% এর উপরে';

  @override
  String get firmwareEnsureBattery => 'আপনার ডিভাইসে ৩০% ব্যাটারি নিশ্চিত করুন।';

  @override
  String get firmwareStableConnection => 'স্থিতিশীল সংযোগ';

  @override
  String get firmwareConnectWifi => 'Wi-Fi বা সেলুলার এ সংযুক্ত করুন।';

  @override
  String failedToStartUpdate(String error) {
    return 'আপডেট শুরু করতে ব্যর্থ হয়েছে: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'আপডেটের আগে নিশ্চিত করুন:';

  @override
  String get confirmed => 'নিশ্চিত করা হয়েছে!';

  @override
  String get release => 'প্রকাশনী';

  @override
  String get slideToUpdate => 'আপডেট করতে স্লাইড করুন';

  @override
  String copiedToClipboard(String title) {
    return '$title ক্লিপবোর্ডে অনুলিপি করা হয়েছে';
  }

  @override
  String get batteryLevel => 'ব্যাটারি স্তর';

  @override
  String get charging => 'চার্জ হচ্ছে';

  @override
  String get productUpdate => 'পণ্য আপডেট';

  @override
  String get offline => 'অফলাইন';

  @override
  String get available => 'উপলব্ধ';

  @override
  String get unpairDeviceDialogTitle => 'ডিভাইস আনপেয়ার করুন';

  @override
  String get unpairDeviceDialogMessage =>
      'এটি ডিভাইসটিকে আনপেয়ার করবে যাতে এটি অন্য ফোনের সাথে সংযুক্ত হতে পারে। প্রক্রিয়াটি সম্পূর্ণ করতে আপনাকে সেটিংস > ব্লুটুথ এ যেতে হবে এবং ডিভাইসটি ভুলে যেতে হবে।';

  @override
  String get unpair => 'আনপেয়ার করুন';

  @override
  String get unpairAndForgetDevice => 'ডিভাইস আনপেয়ার এবং ভুলে যান';

  @override
  String get unknownDevice => 'অজানা';

  @override
  String get unknown => 'অজানা';

  @override
  String get productName => 'পণ্যের নাম';

  @override
  String get serialNumber => 'সিরিয়াল নম্বর';

  @override
  String get connected => 'সংযুক্ত';

  @override
  String get privacyPolicyTitle => 'গোপনীয়তা নীতি';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label অনুলিপি করা হয়েছে';
  }

  @override
  String get noApiKeysYet => 'এখনো কোনো API চাবি নেই';

  @override
  String get createKeyToGetStarted => 'শুরু করতে একটি চাবি তৈরি করুন';

  @override
  String get setWhenConversationsAutoEnd => 'কথোপকথন শেষ করার আগে Omi কতক্ষণ নীরবতার অপেক্ষা করে';

  @override
  String get importDataFromOtherSources => 'অন্যান্য উৎস থেকে ডেটা আমদানি করুন';

  @override
  String get debugAndDiagnostics => 'ডিবাগ এবং ডায়াগনস্টিক্স';

  @override
  String get autoDeletesAfter3Days => '৩ দিন পর স্বয়ংক্রিয়ভাবে মুছে যায়।';

  @override
  String get helpsDiagnoseIssues => 'সমস্যা নির্ণয়ে সাহায্য করে';

  @override
  String get exportStartedMessage => 'রপ্তানি শুরু হয়েছে। এটি কয়েক সেকেন্ড সময় নিতে পারে…';

  @override
  String get exportConversationsToJson => 'কথোপকথন JSON ফাইলে রপ্তানি করুন';

  @override
  String get knowledgeGraphDeletedSuccess => 'জ্ঞান গ্রাফ সফলভাবে মুছে ফেলা হয়েছে';

  @override
  String failedToDeleteGraph(String error) {
    return 'গ্রাফ মুছতে ব্যর্থ হয়েছে: $error';
  }

  @override
  String get connectAiAssistantsToData => 'AI সহায়কদের আপনার ডেটার সাথে সংযুক্ত করুন';

  @override
  String get realTimeTranscript => 'রিয়েল-টাইম ট্রান্সক্রিপ্ট';

  @override
  String get experimental => 'পরীক্ষামূলক';

  @override
  String get transcriptionDiagnostics => 'ট্রান্সক্রিপশন ডায়াগনস্টিক্স';

  @override
  String get detailedDiagnosticMessages => 'বিস্তারিত ডায়াগনস্টিক বার্তা';

  @override
  String get followUpQuestions => 'অনুসরণকারী প্রশ্ন';

  @override
  String get suggestQuestionsAfterConversations => 'কথোপকথনের পরে প্রশ্নের পরামর্শ দিন';

  @override
  String get goalTracker => 'লক্ষ্য ট্র্যাকার';

  @override
  String get trackPersonalGoalsOnHomepage => 'হোমপেজে ব্যক্তিগত লক্ষ্য ট্র্যাক করুন';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'কাজের বর্ণনা খালি হতে পারে না';

  @override
  String get saved => 'সংরক্ষিত';

  @override
  String get overdue => 'বকেয়া';

  @override
  String get failedToUpdateDueDate => 'ডু ডেট আপডেট করতে ব্যর্থ হয়েছে';

  @override
  String get markIncomplete => 'অসম্পূর্ণ হিসাবে চিহ্নিত করুন';

  @override
  String get editDueDate => 'ডু ডেট সম্পাদনা করুন';

  @override
  String get setDueDate => 'ডু ডেট নির্ধারণ করুন';

  @override
  String get clearDueDate => 'ডু ডেট সাফ করুন';

  @override
  String get failedToClearDueDate => 'ডু ডেট সাফ করতে ব্যর্থ হয়েছে';

  @override
  String get mondayAbbr => 'সোম';

  @override
  String get tuesdayAbbr => 'মঙ্গল';

  @override
  String get wednesdayAbbr => 'বুধ';

  @override
  String get thursdayAbbr => 'বৃহ';

  @override
  String get fridayAbbr => 'শুক্র';

  @override
  String get saturdayAbbr => 'শনি';

  @override
  String get sundayAbbr => 'রবি';

  @override
  String get howDoesItWork => 'এটি কীভাবে কাজ করে?';

  @override
  String get sdCardSyncDescription => 'SD কার্ড সিঙ্ক আপনার স্মৃতি SD কার্ড থেকে অ্যাপে আমদানি করবে';

  @override
  String get checksForAudioFiles => 'SD কার্ডে অডিও ফাইল পরীক্ষা করে';

  @override
  String get omiSyncsAudioFiles => 'Omi তারপর অডিও ফাইল সার্ভারের সাথে সিঙ্ক করে';

  @override
  String get serverProcessesAudio => 'সার্ভার অডিও ফাইল প্রক্রিয়া করে এবং স্মৃতি তৈরি করে';

  @override
  String get youreAllSet => 'আপনি সব প্রস্তুত!';

  @override
  String get startUsingOmi => 'Omi ব্যবহার শুরু করুন';

  @override
  String get back => 'পিছনে';

  @override
  String get keyboardShortcuts => 'কীবোর্ড শর্টকাট';

  @override
  String get toggleControlBar => 'নিয়ন্ত্রণ বার টগল করুন';

  @override
  String get pressKeys => 'কী চাপুন…';

  @override
  String get cmdRequired => '⌘ প্রয়োজন';

  @override
  String get invalidKey => 'অবৈধ কী';

  @override
  String get space => 'স্পেস';

  @override
  String get search => 'অনুসন্ধান';

  @override
  String get searchPlaceholder => 'অনুসন্ধান';

  @override
  String get untitledConversation => 'শিরোনামহীন কথোপকথন';

  @override
  String countRemaining(String count) {
    return '$count অবশিষ্ট';
  }

  @override
  String get addGoal => 'লক্ষ্য যোগ করুন';

  @override
  String get editGoal => 'লক্ষ্য সম্পাদনা করুন';

  @override
  String get icon => 'আইকন';

  @override
  String get goalTitle => 'লক্ষ্যের শিরোনাম';

  @override
  String get current => 'বর্তমান';

  @override
  String get target => 'লক্ষ্য';

  @override
  String get saveGoal => 'সংরক্ষণ করুন';

  @override
  String get goals => 'লক্ষ্য';

  @override
  String get tapToAddGoal => 'লক্ষ্য যোগ করতে ট্যাপ করুন';

  @override
  String welcomeBack(String name) {
    return '$name, আপনাকে স্বাগতম';
  }

  @override
  String get yourConversations => 'আপনার কথোপকথন';

  @override
  String get reviewAndManageConversations => 'আপনার ক্যাপচার করা কথোপকথন পর্যালোচনা এবং পরিচালনা করুন';

  @override
  String get useMobileAppToCapture => 'অডিও ক্যাপচার করতে আপনার মোবাইল অ্যাপ ব্যবহার করুন';

  @override
  String get showAll => 'সব দেখান';

  @override
  String get noTasksForToday => 'আজ কোনো কাজ নেই।\nOmi-কে আরও কাজের জন্য জিজ্ঞাসা করুন বা ম্যানুয়ালি তৈরি করুন।';

  @override
  String get dailyScore => 'দৈনিক স্কোর';

  @override
  String get searchResults => 'অনুসন্ধান ফলাফল';

  @override
  String get actionItems => 'কাজ';

  @override
  String get tasksToday => 'আজ';

  @override
  String get tasksTomorrow => 'আগামীকাল';

  @override
  String get tasksNoDeadline => 'কোনো সময়সীমা নেই';

  @override
  String get tasksLater => 'পরে';

  @override
  String get loadingTasks => 'কাজ লোড হচ্ছে…';

  @override
  String get tasks => 'কাজ';

  @override
  String get swipeTasksToIndent => 'কাজ ইন্ডেন্ট করতে সোয়াইপ করুন, বিভাগের মধ্যে টেনে আনুন';

  @override
  String get create => 'তৈরি করুন';

  @override
  String get noTasksYet => 'এখনো কোনো কাজ নেই';

  @override
  String get tasksFromConversationsWillAppear =>
      'আপনার কথোপকথন থেকে কাজ এখানে প্রদর্শিত হবে।\nএক্স ক্লিক করুন ম্যানুয়ালি একটি যোগ করতে।';

  @override
  String get monthJan => 'জানু';

  @override
  String get monthFeb => 'ফেব';

  @override
  String get monthMar => 'মার্চ';

  @override
  String get monthApr => 'এপ্রি';

  @override
  String get monthMay => 'মে';

  @override
  String get monthJun => 'জুন';

  @override
  String get monthJul => 'জুলা';

  @override
  String get monthAug => 'আগ';

  @override
  String get monthSep => 'সেপ্ট';

  @override
  String get monthOct => 'অক্টো';

  @override
  String get monthNov => 'নভে';

  @override
  String get monthDec => 'ডিসে';

  @override
  String get timePM => 'অপরাহ্ন';

  @override
  String get timeAM => 'পূর্বাহ্ন';

  @override
  String get actionItemUpdatedSuccessfully => 'কাজ সফলভাবে আপডেট করা হয়েছে';

  @override
  String get actionItemCreatedSuccessfully => 'কাজ সফলভাবে তৈরি করা হয়েছে';

  @override
  String get actionItemDeletedSuccessfully => 'কাজ সফলভাবে মুছে ফেলা হয়েছে';

  @override
  String get deleteActionItem => 'কাজ মুছুন';

  @override
  String get deleteActionItemConfirmation => 'এই কাজটি মুছবেন? এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';

  @override
  String get enterActionItemDescription => 'কাজের বর্ণনা লিখুন';

  @override
  String get markAsCompleted => 'সম্পূর্ণ হিসাবে চিহ্নিত করুন';

  @override
  String get setDueDateAndTime => 'ডু ডেট এবং সময় নির্ধারণ করুন';

  @override
  String get reloadingApps => 'অ্যাপ্লিকেশন পুনরায় লোড হচ্ছে…';

  @override
  String get loadingApps => 'অ্যাপ্লিকেশন লোড হচ্ছে…';

  @override
  String get browseInstallCreateApps => 'অ্যাপ ব্রাউজ করুন, ইনস্টল করুন এবং তৈরি করুন';

  @override
  String get all => 'সব';

  @override
  String get open => 'খুলুন';

  @override
  String get install => 'ইনস্টল করুন';

  @override
  String get noAppsAvailable => 'কোনো অ্যাপ উপলব্ধ নেই';

  @override
  String get unableToLoadApps => 'অ্যাপ লোড করতে অক্ষম';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'আপনার অনুসন্ধান শর্ত বা ফিল্টার সামঞ্জস্য করার চেষ্টা করুন';

  @override
  String get checkBackLaterForNewApps => 'নতুন অ্যাপের জন্য পরে ফিরে দেখুন';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'আপনার ইন্টারনেট সংযোগ পরীক্ষা করুন এবং আবার চেষ্টা করুন';

  @override
  String get createNewApp => 'নতুন অ্যাপ তৈরি করুন';

  @override
  String get buildSubmitCustomOmiApp => 'কাস্টম Omi অ্যাপ তৈরি এবং জমা দিন';

  @override
  String get submittingYourApp => 'আপনার অ্যাপ জমা দিচ্ছেন…';

  @override
  String get preparingFormForYou => 'আপনার জন্য ফর্ম প্রস্তুত করছেন…';

  @override
  String get appDetails => 'অ্যাপ বিবরণ';

  @override
  String get paymentDetails => 'পেমেন্ট বিবরণ';

  @override
  String get previewAndScreenshots => 'প্রিভিউ এবং স্ক্রিনশট';

  @override
  String get appCapabilities => 'অ্যাপ ক্ষমতা';

  @override
  String get aiPrompts => 'AI প্রম্পট';

  @override
  String get chatPrompt => 'চ্যাট প্রম্পট';

  @override
  String get chatPromptPlaceholder =>
      'আপনি একটি দুর্দান্ত অ্যাপ, আপনার কাজ ব্যবহারকারীর প্রশ্নের উত্তর দেওয়া এবং তাদের ভালো অনুভব করান…';

  @override
  String get conversationPrompt => 'কথোপকথন প্রম্পট';

  @override
  String get conversationPromptPlaceholder =>
      'আপনি একটি দুর্দান্ত অ্যাপ, আপনাকে একটি কথোপকথনের ট্রান্সক্রিপ্ট এবং সারাংশ দেওয়া হবে…';

  @override
  String get notificationScopes => 'বিজ্ঞপ্তি স্কোপ';

  @override
  String get appPrivacyAndTerms => 'অ্যাপ গোপনীয়তা এবং শর্তাবলী';

  @override
  String get makeMyAppPublic => 'আমার অ্যাপ জনসাধারণের জন্য উপলব্ধ করুন';

  @override
  String get submitAppTermsAgreement => 'এই অ্যাপ জমা দিয়ে, আমি Omi AI পরিষেবার শর্তাবলী এবং গোপনীয়তা নীতিতে সম্মত';

  @override
  String get submitApp => 'অ্যাপ জমা দিন';

  @override
  String get needHelpGettingStarted => 'শুরু করতে সাহায্য দরকার?';

  @override
  String get clickHereForAppBuildingGuides => 'অ্যাপ তৈরির নির্দেশিকা এবং ডকুমেন্টেশনের জন্য এখানে ক্লিক করুন';

  @override
  String get submitAppQuestion => 'অ্যাপ জমা দিতে?';

  @override
  String get submitAppPublicDescription =>
      'আপনার অ্যাপ পর্যালোচনা করা হবে এবং জনসাধারণ উপলব্ধ করা হবে। পর্যালোচনার সময়ও আপনি এটি অবিলম্বে ব্যবহার শুরু করতে পারেন!';

  @override
  String get submitAppPrivateDescription =>
      'আপনার অ্যাপ পর্যালোচনা করা হবে এবং আপনার কাছে ব্যক্তিগতভাবে উপলব্ধ করা হবে। পর্যালোচনার সময়ও আপনি এটি অবিলম্বে ব্যবহার শুরু করতে পারেন!';

  @override
  String get startEarning => 'উপার্জন শুরু করুন! 💰';

  @override
  String get connectStripeOrPayPal => 'আপনার অ্যাপের জন্য পেমেন্ট পেতে Stripe বা PayPal সংযুক্ত করুন।';

  @override
  String get connectNow => 'এখনই সংযুক্ত করুন';

  @override
  String get installsCount => 'ইনস্টল';

  @override
  String get uninstallApp => 'অ্যাপ আনইনস্টল করুন';

  @override
  String get subscribe => 'সাবস্ক্রাইব করুন';

  @override
  String get dataAccessNotice => 'ডেটা অ্যাক্সেস বিজ্ঞপ্তি';

  @override
  String get dataAccessWarning =>
      'এই অ্যাপ আপনার ডেটা অ্যাক্সেস করবে। Omi AI এই অ্যাপের দ্বারা আপনার ডেটা কীভাবে ব্যবহার, পরিবর্তন বা মুছে ফেলা হয় তার জন্য দায়বদ্ধ নয়';

  @override
  String get installApp => 'অ্যাপ ইনস্টল করুন';

  @override
  String get betaTesterNotice => 'আপনি এই অ্যাপের বিটা পরীক্ষক। এটি এখনো জনসাধারণ নয়। এটি অনুমোদিত হলে জনসাধারণ হবে।';

  @override
  String get appUnderReviewOwner =>
      'আপনার অ্যাপ পর্যালোচনা অধীনে এবং শুধুমাত্র আপনার কাছে দৃশ্যমান। এটি অনুমোদিত হলে জনসাধারণ হবে।';

  @override
  String get appRejectedNotice =>
      'আপনার অ্যাপ প্রত্যাখ্যান করা হয়েছে। দয়া করে অ্যাপ বিবরণ আপডেট করুন এবং পুনর্মূল্যায়নের জন্য পুনরায় জমা দিন।';

  @override
  String get setupSteps => 'সেটআপ ধাপ';

  @override
  String get setupInstructions => 'সেটআপ নির্দেশ';

  @override
  String get integrationInstructions => 'একীকরণ নির্দেশ';

  @override
  String get preview => 'প্রিভিউ';

  @override
  String get aboutTheApp => 'অ্যাপ সম্পর্কে';

  @override
  String get chatPersonality => 'চ্যাট ব্যক্তিত্ব';

  @override
  String get ratingsAndReviews => 'রেটিং এবং পর্যালোচনা';

  @override
  String get noRatings => 'কোনো রেটিং নেই';

  @override
  String ratingsCount(String count) {
    return '$count+ রেটিং';
  }

  @override
  String get errorActivatingApp => 'অ্যাপ সক্রিয় করতে ত্রুটি';

  @override
  String get integrationSetupRequired => 'যদি এটি একটি একীকরণ অ্যাপ হয়, তবে নিশ্চিত করুন সেটআপ সম্পূর্ণ হয়েছে।';

  @override
  String get installed => 'ইনস্টল করা হয়েছে';

  @override
  String get appIdLabel => 'অ্যাপ আইডি';

  @override
  String get appNameLabel => 'অ্যাপের নাম';

  @override
  String get appNamePlaceholder => 'আমার দুর্দান্ত অ্যাপ';

  @override
  String get pleaseEnterAppName => 'দয়া করে অ্যাপের নাম লিখুন';

  @override
  String get categoryLabel => 'বিভাগ';

  @override
  String get selectCategory => 'বিভাগ নির্বাচন করুন';

  @override
  String get descriptionLabel => 'বর্ণনা';

  @override
  String get appDescriptionPlaceholder =>
      'আমার দুর্দান্ত অ্যাপ একটি দুর্দান্ত অ্যাপ যা অসাধারণ কাজ করে। এটি সর্বোত্তম অ্যাপ!';

  @override
  String get pleaseProvideValidDescription => 'দয়া করে একটি বৈধ বর্ণনা প্রদান করুন';

  @override
  String get appPricingLabel => 'অ্যাপ মূল্য';

  @override
  String get noneSelected => 'কোনো নির্বাচিত নেই';

  @override
  String get appIdCopiedToClipboard => 'অ্যাপ আইডি ক্লিপবোর্ডে অনুলিপি করা হয়েছে';

  @override
  String get appCategoryModalTitle => 'অ্যাপ বিভাগ';

  @override
  String get pricingFree => 'বিনামূল্যে';

  @override
  String get pricingPaid => 'প্রদত্ত';

  @override
  String get loadingCapabilities => 'ক্ষমতা লোড হচ্ছে…';

  @override
  String get filterInstalled => 'ইনস্টল করা হয়েছে';

  @override
  String get filterMyApps => 'আমার অ্যাপ';

  @override
  String get clearSelection => 'নির্বাচন সাফ করুন';

  @override
  String get filterCategory => 'বিভাগ';

  @override
  String get rating4PlusStars => '৪+ তারকা';

  @override
  String get rating3PlusStars => '৩+ তারকা';

  @override
  String get rating2PlusStars => '২+ তারকা';

  @override
  String get rating1PlusStars => '১+ তারকা';

  @override
  String get filterRating => 'রেটিং';

  @override
  String get filterCapabilities => 'ক্ষমতা';

  @override
  String get noNotificationScopesAvailable => 'কোনো বিজ্ঞপ্তি স্কোপ উপলব্ধ নেই';

  @override
  String get popularApps => 'জনপ্রিয় অ্যাপ';

  @override
  String get pleaseProvidePrompt => 'দয়া করে একটি প্রম্পট প্রদান করুন';

  @override
  String chatWithAppName(String appName) {
    return '$appName এর সাথে চ্যাট করুন';
  }

  @override
  String get defaultAiAssistant => 'ডিফল্ট AI সহায়ক';

  @override
  String get readyToChat => '✨ চ্যাট করতে প্রস্তুত!';

  @override
  String get connectionNeeded => '🌐 সংযোগ প্রয়োজন';

  @override
  String get checkInternetConnection => 'আপনার ইন্টারনেট সংযোগ পরীক্ষা করুন';

  @override
  String get wasThisHelpful => 'এটি কি সাহায্যকর ছিল?';

  @override
  String get thankYouForFeedback => 'আপনার প্রতিক্রিয়ার জন্য ধন্যবাদ!';

  @override
  String get maxFilesUploadError => 'আপনি একবারে শুধুমাত্র ৪টি ফাইল আপলোড করতে পারেন';

  @override
  String get attachedFiles => '📎 সংযুক্ত ফাইল';

  @override
  String get takePhoto => 'ছবি তুলুন';

  @override
  String get captureWithCamera => 'ক্যামেরায় ক্যাপচার করুন';

  @override
  String get selectImages => 'ছবি নির্বাচন করুন';

  @override
  String get chooseFromGallery => 'গ্যালারি থেকে চয়ন করুন';

  @override
  String get selectFile => 'একটি ফাইল নির্বাচন করুন';

  @override
  String get chooseAnyFileType => 'যেকোনো ফাইল টাইপ চয়ন করুন';

  @override
  String get cannotReportOwnMessages => 'আপনি নিজের বার্তা রিপোর্ট করতে পারবেন না';

  @override
  String get messageReportedSuccessfully => '✅ বার্তা সফলভাবে রিপোর্ট করা হয়েছে';

  @override
  String get confirmReportMessage => 'এই বার্তাটি রিপোর্ট করবেন?';

  @override
  String get selectChatAssistant => 'চ্যাট সহায়ক নির্বাচন করুন';

  @override
  String get enableMoreApps => 'আরও অ্যাপ সক্ষম করুন';

  @override
  String get chatCleared => 'চ্যাট সাফ করা হয়েছে';

  @override
  String get clearChatTitle => 'চ্যাট সাফ করুন?';

  @override
  String get confirmClearChat => 'এই চ্যাট মুছে ফেলবেন? এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';

  @override
  String get copy => 'অনুলিপি করুন';

  @override
  String get share => 'শেয়ার করুন';

  @override
  String get report => 'রিপোর্ট করুন';

  @override
  String get microphonePermissionRequired => 'কল করার জন্য মাইক্রোফোন অনুমতি প্রয়োজন';

  @override
  String get microphonePermissionDenied =>
      'মাইক্রোফোন অনুমতি অস্বীকার করা হয়েছে। সিস্টেম পছন্দ > গোপনীয়তা এবং নিরাপত্তা > মাইক্রোফোন এ অনুমতি দিন।';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'মাইক্রোফোন অনুমতি পরীক্ষা করতে ব্যর্থ হয়েছে: $error';
  }

  @override
  String get failedToTranscribeAudio => 'অডিও ট্রান্সক্রাইব করতে ব্যর্থ হয়েছে';

  @override
  String get transcribing => 'ট্রান্সক্রাইব করছেন…';

  @override
  String get discardedConversation => 'বাতিল করা কথোপকথন';

  @override
  String get at => 'এ';

  @override
  String get from => 'থেকে';

  @override
  String get copied => 'অনুলিপি করা হয়েছে';

  @override
  String get copyLink => 'লিঙ্ক অনুলিপি করুন';

  @override
  String get hideTranscript => 'ট্রান্সক্রিপ্ট লুকান';

  @override
  String get viewTranscript => 'ট্রান্সক্রিপ্ট দেখুন';

  @override
  String get conversationDetails => 'কথোপকথন বিবরণ';

  @override
  String get transcript => 'ট্রান্সক্রিপ্ট';

  @override
  String segmentsCount(int count) {
    return '$count সেগমেন্ট';
  }

  @override
  String get noTranscriptAvailable => 'কোনো ট্রান্সক্রিপ্ট উপলব্ধ নেই';

  @override
  String get noTranscriptMessage => 'এই কথোপকথনে কোনো ট্রান্সক্রিপ্ট নেই।';

  @override
  String get conversationUrlCouldNotBeGenerated => 'কথোপকথন URL তৈরি করা যায়নি।';

  @override
  String get failedToGenerateConversationLink => 'কথোপকথন লিঙ্ক তৈরি করতে ব্যর্থ হয়েছে';

  @override
  String get failedToGenerateShareLink => 'শেয়ার লিঙ্ক তৈরি করতে ব্যর্থ হয়েছে';

  @override
  String get reloadingConversations => 'কথোপকথন পুনরায় লোড হচ্ছে…';

  @override
  String get user => 'ব্যবহারকারী';

  @override
  String get starred => 'অনুপ্রাণিত';

  @override
  String get date => 'তারিখ';

  @override
  String get noResultsFound => 'কোনো ফলাফল পাওয়া যায়নি';

  @override
  String get tryAdjustingSearchTerms => 'আপনার অনুসন্ধান শর্ত সামঞ্জস্য করার চেষ্টা করুন';

  @override
  String get starConversationsToFindQuickly => 'দ্রুত খুঁজে পেতে কথোপকথনে তারকা লাগান';

  @override
  String noConversationsOnDate(String date) {
    return '$date এ কোনো কথোপকথন নেই';
  }

  @override
  String get trySelectingDifferentDate => 'অন্য তারিখ নির্বাচনের চেষ্টা করুন';

  @override
  String get conversations => 'কথোপকথন';

  @override
  String get chat => 'চ্যাট';

  @override
  String get actions => 'পদক্ষেপ';

  @override
  String get syncAvailable => 'সিঙ্ক উপলব্ধ';

  @override
  String get referAFriend => 'একটি বন্ধুকে রেফার করুন';

  @override
  String get help => 'সাহায্য';

  @override
  String get pro => 'প্রো';

  @override
  String get upgradeToPro => 'Omi Pro-তে আপগ্রেড করুন';

  @override
  String get getOmiDevice => 'Omi ডিভাইস পান';

  @override
  String get loadingMemories => 'স্মৃতি লোড হচ্ছে…';

  @override
  String get allMemories => 'সব স্মৃতি';

  @override
  String get aboutYou => 'আপনার সম্পর্কে';

  @override
  String get manual => 'ম্যানুয়াল';

  @override
  String get loadingYourMemories => 'আপনার স্মৃতি লোড হচ্ছে…';

  @override
  String get createYourFirstMemory => 'শুরু করতে আপনার প্রথম স্মৃতি তৈরি করুন';

  @override
  String get tryAdjustingFilter => 'আপনার অনুসন্ধান বা ফিল্টার সামঞ্জস্য করার চেষ্টা করুন';

  @override
  String get whatWouldYouLikeToRemember => 'আপনি কী মনে রাখতে চান?';

  @override
  String get category => 'বিভাগ';

  @override
  String get public => 'জনসাধারণ';

  @override
  String get transcriptEditLimitReached =>
      'এই ট্রান্সক্রিপ্টের সম্পাদনার সীমা পূর্ণ হয়েছে। আপনার পরিবর্তন সংরক্ষণ করা হয়নি।';

  @override
  String get failedToSaveCheckConnection => 'সংরক্ষণ করতে ব্যর্থ। আপনার সংযোগ পরীক্ষা করুন।';

  @override
  String get createMemory => 'স্মৃতি তৈরি করুন';

  @override
  String get deleteMemoryConfirmation => 'এই স্মৃতিটি মুছবেন? এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';

  @override
  String get makePrivate => 'ব্যক্তিগত করুন';

  @override
  String get total => 'মোট';

  @override
  String get makeAllMemoriesPrivate => 'সব স্মৃতি ব্যক্তিগত করুন';

  @override
  String get makeAllMemoriesPublic => 'সব স্মৃতি জনসাধারণ করুন';

  @override
  String get permanentlyRemoveAllMemories => 'Omi থেকে সব স্মৃতি স্থায়ীভাবে সরান';

  @override
  String get allMemoriesAreNowPrivate => 'সব স্মৃতি এখন ব্যক্তিগত';

  @override
  String get allMemoriesAreNowPublic => 'সব স্মৃতি এখন জনসাধারণ';

  @override
  String get clearOmisMemory => 'Omi এর স্মৃতি সাফ করুন';

  @override
  String clearMemoryConfirmation(int count) {
    return 'সব $countটি স্মৃতি মুছে যাবে। এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';
  }

  @override
  String get omisMemoryCleared => 'আপনার সম্পর্কে Omi এর স্মৃতি সাফ করা হয়েছে';

  @override
  String get welcomeToOmi => 'Omi এ স্বাগতম';

  @override
  String get continueWithApple => 'Apple দিয়ে চালিয়ে যান';

  @override
  String get continueWithGoogle => 'Google দিয়ে চালিয়ে যান';

  @override
  String get byContinuingYouAgree => 'চালিয়ে গিয়ে আপনি আমাদের ';

  @override
  String get termsOfService => 'সেবার শর্তাবলী';

  @override
  String get and => ' এবং ';

  @override
  String get dataAndPrivacy => 'ডেটা ও গোপনীয়তা';

  @override
  String get secureAuthViaAppleId => 'Apple ID এর মাধ্যমে নিরাপদ প্রমাণীকরণ';

  @override
  String get secureAuthViaGoogleAccount => 'Google অ্যাকাউন্ট এর মাধ্যমে নিরাপদ প্রমাণীকরণ';

  @override
  String get whatWeCollect => 'আমরা কী সংগ্রহ করি';

  @override
  String get dataCollectionMessage =>
      'চালিয়ে গিয়ে, আপনার কথোপকথন, রেকর্ডিং এবং ব্যক্তিগত তথ্য আমাদের সার্ভারে নিরাপদে সংরক্ষণ করা হবে যাতে AI-চালিত অন্তর্দৃষ্টি প্রদান করা যায় এবং সমস্ত অ্যাপ বৈশিষ্ট্য সক্ষম করা যায়।';

  @override
  String get dataProtection => 'ডেটা সুরক্ষা';

  @override
  String get yourDataIsProtected => 'আপনার ডেটা আমাদের ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'অনুগ্রহ করে আপনার প্রাথমিক ভাষা নির্বাচন করুন';

  @override
  String get chooseYourLanguage => 'আপনার ভাষা বেছে নিন';

  @override
  String get searchLanguages => 'ভাষা অনুসন্ধান করুন';

  @override
  String get selectALanguage => 'একটি ভাষা নির্বাচন করুন';

  @override
  String get tryDifferentSearchTerm => 'অন্য একটি অনুসন্ধান শব্দ চেষ্টা করুন';

  @override
  String get pleaseEnterYourName => 'অনুগ্রহ করে আপনার নাম প্রবেশ করুন';

  @override
  String get nameMustBeAtLeast2Characters => 'নাম কমপক্ষে ২ অক্ষরের হতে হবে';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'আমাদের বলুন আপনি কীভাবে সম্বোধিত হতে চান। এটি আপনার Omi অভিজ্ঞতা ব্যক্তিগতকৃত করতে সাহায্য করে।';

  @override
  String charactersCount(int count) {
    return '$count অক্ষর';
  }

  @override
  String get microphoneAccess => 'মাইক্রোফোন অ্যাক্সেস';

  @override
  String get recordAudioConversations => 'অডিও কথোপকথন রেকর্ড করুন';

  @override
  String get screenRecording => 'স্ক্রিন রেকর্ডিং';

  @override
  String get captureSystemAudioFromMeetings => 'মিটিং থেকে সিস্টেম অডিও ক্যাপচার করুন';

  @override
  String get screenRecordingDescription =>
      'Omi আপনার ব্রাউজার-ভিত্তিক মিটিং থেকে সিস্টেম অডিও ক্যাপচার করতে স্ক্রিন রেকর্ডিং অনুমতির প্রয়োজন।';

  @override
  String get accessibility => 'অ্যাক্সেসযোগ্যতা';

  @override
  String get detectBrowserBasedMeetings => 'ব্রাউজার-ভিত্তিক মিটিং সনাক্ত করুন';

  @override
  String get accessibilityDescription =>
      'Omi আপনার ব্রাউজারে Zoom, Meet বা Teams মিটিং যোগদানের সময় সনাক্ত করতে অ্যাক্সেসযোগ্যতা অনুমতির প্রয়োজন।';

  @override
  String get pleaseWait => 'অনুগ্রহ করে অপেক্ষা করুন…';

  @override
  String get joinTheCommunity => 'সম্প্রদায়ে যোগ দিন!';

  @override
  String get loadingProfile => 'প্রোফাইল লোড করা হচ্ছে…';

  @override
  String get profileSettings => 'প্রোফাইল সেটিংস';

  @override
  String get noEmailSet => 'কোনো ইমেল সেট করা হয়নি';

  @override
  String get userIdCopiedToClipboard => 'ব্যবহারকারী ID ক্লিপবোর্ডে কপি করা হয়েছে';

  @override
  String get yourInformation => 'আপনার তথ্য';

  @override
  String get setYourName => 'আপনার নাম সেট করুন';

  @override
  String get changeYourName => 'আপনার নাম পরিবর্তন করুন';

  @override
  String get voiceAndPeople => 'ভয়েস ও মানুষ';

  @override
  String get teachOmiYourVoice => 'Omi কে আপনার কণ্ঠস্বর শেখান';

  @override
  String get tellOmiWhoSaidIt => 'Omi কে বলুন এটি কে বলেছে 🗣️';

  @override
  String get payment => 'পেমেন্ট';

  @override
  String get addOrChangeYourPaymentMethod => 'আপনার পেমেন্ট পদ্ধতি যোগ বা পরিবর্তন করুন';

  @override
  String get preferences => 'পছন্দসমূহ';

  @override
  String get helpImproveOmiBySharing => 'বেনামে বিশ্লেষণ ডেটা শেয়ার করে Omi উন্নত করতে সহায়তা করুন';

  @override
  String get deleteAccount => 'অ্যাকাউন্ট মুছুন';

  @override
  String get deleteYourAccountAndAllData => 'আপনার অ্যাকাউন্ট এবং সমস্ত ডেটা মুছুন';

  @override
  String get clearLogs => 'লগ সাফ করুন';

  @override
  String get debugLogsCleared => 'ডিবাগ লগ সাফ করা হয়েছে';

  @override
  String get exportConversations => 'কথোপকথন রপ্তানি করুন';

  @override
  String get exportAllConversationsToJson => 'আপনার সমস্ত কথোপকথন একটি JSON ফাইলে রপ্তানি করুন।';

  @override
  String get conversationsExportStarted =>
      'কথোপকথন রপ্তানি শুরু হয়েছে। এটি কয়েক সেকেন্ড সময় নিতে পারে, অনুগ্রহ করে অপেক্ষা করুন।';

  @override
  String get mcpDescription =>
      'Omi কে অন্যান্য অ্যাপ্লিকেশনের সাথে সংযুক্ত করতে আপনার স্মৃতি এবং কথোপকথন পড়তে, অনুসন্ধান করতে এবং পরিচালনা করতে। শুরু করতে একটি কী তৈরি করুন।';

  @override
  String get apiKeys => 'API চাবি';

  @override
  String errorLabel(String error) {
    return 'ত্রুটি: $error';
  }

  @override
  String get noApiKeysFound => 'কোনো API চাবি পাওয়া যায়নি। শুরু করতে একটি তৈরি করুন।';

  @override
  String get advancedSettings => 'উন্নত সেটিংস';

  @override
  String get triggersWhenNewConversationCreated => 'যখন একটি নতুন কথোপকথন তৈরি হয় তখন ট্রিগার হয়।';

  @override
  String get triggersWhenNewTranscriptReceived => 'যখন একটি নতুন ট্রান্সক্রিপ্ট গ্রহণ করা হয় তখন ট্রিগার হয়।';

  @override
  String get realtimeAudioBytes => 'রিয়েল-টাইম অডিও বাইট';

  @override
  String get triggersWhenAudioBytesReceived => 'যখন অডিও বাইট গ্রহণ করা হয় তখন ট্রিগার হয়।';

  @override
  String get everyXSeconds => 'প্রতি x সেকেন্ডে';

  @override
  String get triggersWhenDaySummaryGenerated => 'যখন দিনের সারসংক্ষেপ তৈরি হয় তখন ট্রিগার হয়।';

  @override
  String get tryLatestExperimentalFeatures => 'Omi দল থেকে সর্বশেষ পরীক্ষামূলক বৈশিষ্ট্য চেষ্টা করুন।';

  @override
  String get transcriptionServiceDiagnosticStatus => 'ট্রান্সক্রিপশন সেবা নির্ণয়বহুল অবস্থা';

  @override
  String get enableDetailedDiagnosticMessages => 'ট্রান্সক্রিপশন সেবা থেকে বিস্তারিত নির্ণয়বহুল বার্তা সক্ষম করুন';

  @override
  String get autoCreateAndTagNewSpeakers => 'নতুন স্পিকার স্বয়ংক্রিয়ভাবে তৈরি এবং ট্যাগ করুন';

  @override
  String get automaticallyCreateNewPerson =>
      'ট্রান্সক্রিপ্টে একটি নাম সনাক্ত হলে স্বয়ংক্রিয়ভাবে একটি নতুন ব্যক্তি তৈরি করুন।';

  @override
  String get pilotFeatures => 'পাইলট বৈশিষ্ট্য';

  @override
  String get pilotFeaturesDescription => 'এই বৈশিষ্ট্যগুলি পরীক্ষা এবং কোনো সহায়তার গ্যারান্টি নেই।';

  @override
  String get suggestFollowUpQuestion => 'অনুসরণকারী প্রশ্নের পরামর্শ দিন';

  @override
  String get saveSettings => 'সেটিংস সংরক্ষণ করুন';

  @override
  String get syncingDeveloperSettings => 'ডেভেলপার সেটিংস সিঙ্ক করা হচ্ছে…';

  @override
  String get summary => 'সারসংক্ষেপ';

  @override
  String get auto => 'স্বয়ংক্রিয়';

  @override
  String get noSummaryForApp => 'এই অ্যাপের জন্য কোনো সারসংক্ষেপ উপলব্ধ নেই। ভাল ফলাফলের জন্য অন্য অ্যাপ চেষ্টা করুন।';

  @override
  String get tryAnotherApp => 'অন্য অ্যাপ চেষ্টা করুন';

  @override
  String generatedBy(String appName) {
    return '$appName দ্বারা তৈরি';
  }

  @override
  String get overview => 'সারমর্ম';

  @override
  String get otherAppResults => 'অন্যান্য অ্যাপ ফলাফল';

  @override
  String get unknownApp => 'অজ্ঞাত অ্যাপ';

  @override
  String get noSummaryAvailable => 'কোনো সারসংক্ষেপ উপলব্ধ নেই';

  @override
  String get conversationNoSummaryYet => 'এই কথোপকথনের এখনও কোনো সারসংক্ষেপ নেই।';

  @override
  String get chooseSummarizationApp => 'সারসংক্ষেপ অ্যাপ চয়ন করুন';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName ডিফল্ট সারসংক্ষেপ অ্যাপ হিসাবে সেট করা হয়েছে';
  }

  @override
  String get letOmiChooseAutomatically => 'Omi কে স্বয়ংক্রিয়ভাবে সেরা অ্যাপ বেছে নিতে দিন';

  @override
  String get deleteConversationConfirmation => 'এই কথোপকথনটি মুছবেন? এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';

  @override
  String get conversationDeleted => 'কথোপকথন মুছে ফেলা হয়েছে';

  @override
  String get generatingLink => 'লিঙ্ক তৈরি করা হচ্ছে…';

  @override
  String get editConversation => 'কথোপকথন সম্পাদনা করুন';

  @override
  String get conversationLinkCopiedToClipboard => 'কথোপকথন লিঙ্ক ক্লিপবোর্ডে কপি করা হয়েছে';

  @override
  String get conversationTranscriptCopiedToClipboard => 'কথোপকথন ট্রান্সক্রিপ্ট ক্লিপবোর্ডে কপি করা হয়েছে';

  @override
  String get editConversationDialogTitle => 'কথোপকথন সম্পাদনা করুন';

  @override
  String get changeTheConversationTitle => 'কথোপকথনের শিরোনাম পরিবর্তন করুন';

  @override
  String get conversationTitle => 'কথোপকথনের শিরোনাম';

  @override
  String get enterConversationTitle => 'কথোপকথনের শিরোনাম লিখুন…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'কথোপকথনের শিরোনাম সফলভাবে আপডেট করা হয়েছে';

  @override
  String get failedToUpdateConversationTitle => 'কথোপকথনের শিরোনাম আপডেট করতে ব্যর্থ';

  @override
  String get errorUpdatingConversationTitle => 'কথোপকথনের শিরোনাম আপডেট করতে ত্রুটি';

  @override
  String get settingUp => 'সেটআপ করা হচ্ছে…';

  @override
  String get startYourFirstRecording => 'আপনার প্রথম রেকর্ডিং শুরু করুন';

  @override
  String get preparingSystemAudioCapture => 'সিস্টেম অডিও ক্যাপচার প্রস্তুত করা হচ্ছে';

  @override
  String get reconnecting => 'পুনরায় সংযোগ করা হচ্ছে…';

  @override
  String get recordingActive => 'রেকর্ডিং সক্রিয়';

  @override
  String get startRecording => 'রেকর্ডিং শুরু করুন';

  @override
  String resumingInCountdown(String countdown) {
    return '${countdown}s এ চালু হবে…';
  }

  @override
  String get tapPlayToResume => 'চালু করতে প্লে ট্যাপ করুন';

  @override
  String get listeningForAudio => 'অডিওর জন্য শোনা হচ্ছে…';

  @override
  String get preparingAudioCapture => 'অডিও ক্যাপচার প্রস্তুত করা হচ্ছে';

  @override
  String get clickToBeginRecording => 'রেকর্ডিং শুরু করতে ক্লিক করুন';

  @override
  String get translated => 'অনুবাদিত';

  @override
  String get liveTranscript => 'লাইভ ট্রান্সক্রিপ্ট';

  @override
  String segmentsSingular(String count) {
    return '$count সেগমেন্ট';
  }

  @override
  String segmentsPlural(String count) {
    return '$count সেগমেন্ট';
  }

  @override
  String get paused => 'বিরাম';

  @override
  String get initializing => 'শুরু করা হচ্ছে…';

  @override
  String get recording => 'রেকর্ডিং';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'মাইক্রোফোন পরিবর্তিত হয়েছে। ${countdown}s এ চালু হবে';
  }

  @override
  String get clickPlayToResumeOrStop => 'চালু করতে বা বন্ধ করতে প্লে ক্লিক করুন';

  @override
  String get settingUpSystemAudioCapture => 'সিস্টেম অডিও ক্যাপচার সেটআপ করা হচ্ছে';

  @override
  String get clickToBeginRecordingSystemAudio => 'সিস্টেম অডিও রেকর্ডিং শুরু করতে ক্লিক করুন';

  @override
  String get you => 'আপনি';

  @override
  String speakerWithId(String speakerId) {
    return 'স্পিকার $speakerId';
  }

  @override
  String get translatedByOmi => 'Omi দ্বারা অনুবাদিত';

  @override
  String get backToConversations => 'কথোপকথনে ফিরুন';

  @override
  String get systemAudio => 'সিস্টেম';

  @override
  String get mic => 'মাইক';

  @override
  String audioInputSetTo(String deviceName) {
    return 'অডিও ইনপুট $deviceName এ সেট করা হয়েছে';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'অডিও ডিভাইস স্যুইচ করতে ত্রুটি: $error';
  }

  @override
  String get selectAudioInput => 'অডিও ইনপুট নির্বাচন করুন';

  @override
  String get loadingDevices => 'ডিভাইস লোড করা হচ্ছে…';

  @override
  String get settingsHeader => 'সেটিংস';

  @override
  String get plansAndBilling => 'পরিকল্পনা ও বিলিং';

  @override
  String get calendarIntegration => 'ক্যালেন্ডার ইন্টিগ্রেশন';

  @override
  String get dailySummary => 'দৈনিক সারসংক্ষেপ';

  @override
  String get developer => 'ডেভেলপার';

  @override
  String get about => 'সম্পর্কে';

  @override
  String get selectTime => 'সময় নির্বাচন করুন';

  @override
  String get accountGroup => 'অ্যাকাউন্ট';

  @override
  String get signOutQuestion => 'সাইন আউট করবেন?';

  @override
  String get signOutConfirmation =>
      'কথোপকথন দেখতে আবার সাইন ইন করতে হবে। আপনার পেয়ার করা ডিভাইস ও অ্যাপের পছন্দসমূহ এই ফোনে থেকে যাবে।';

  @override
  String get customVocabularyHeader => 'কাস্টম শব্দভান্ডার';

  @override
  String get addWordsDescription => 'এমন শব্দ যোগ করুন যা Omi ট্রান্সক্রিপশনের সময় স্বীকৃতি দেওয়া উচিত।';

  @override
  String get enterWordsHint => 'শব্দ লিখুন (কমা দ্বারা পৃথক)';

  @override
  String get dailySummaryHeader => 'দৈনিক সারসংক্ষেপ';

  @override
  String get dailySummaryTitle => 'দৈনিক সারসংক্ষেপ';

  @override
  String get dailySummaryDescription => 'আপনার দিনের কথোপকথনের একটি ব্যক্তিগতকৃত সারসংক্ষেপ বিজ্ঞপ্তি হিসাবে পান।';

  @override
  String get deliveryTime => 'ডেলিভারি সময়';

  @override
  String get subscription => 'সাবস্ক্রিপশন';

  @override
  String get viewPlansAndUsage => 'পরিকল্পনা এবং ব্যবহার দেখুন';

  @override
  String get viewPlansDescription => 'আপনার সাবস্ক্রিপশন পরিচালনা করুন এবং ব্যবহার পরিসংখ্যান দেখুন';

  @override
  String get addOrChangePaymentMethod => 'আপনার পেমেন্ট পদ্ধতি যোগ বা পরিবর্তন করুন';

  @override
  String get displayOptions => 'প্রদর্শনী অপশন';

  @override
  String get showMeetingsInMenuBar => 'মেনু বারে মিটিং দেখান';

  @override
  String get displayUpcomingMeetingsDescription => 'মেনু বারে আসন্ন মিটিং প্রদর্শন করুন';

  @override
  String get showEventsWithoutParticipants => 'অংশগ্রহণকারী ছাড়া ইভেন্ট দেখান';

  @override
  String get includePersonalEventsDescription => 'কোনো উপস্থিতি ছাড়াই ব্যক্তিগত ইভেন্ট অন্তর্ভুক্ত করুন';

  @override
  String get upcomingMeetings => 'আসন্ন মিটিং';

  @override
  String get checkingNext7Days => 'পরবর্তী ৭ দিন পরীক্ষা করা হচ্ছে';

  @override
  String get shortcuts => 'শর্টকাট';

  @override
  String get shortcutChangeInstruction => 'এটি পরিবর্তন করতে একটি শর্টকাট ক্লিক করুন। বাতিল করতে Escape চাপুন।';

  @override
  String get importDataDescription => 'অন্যান্য উত্স থেকে ডেটা আমদানি করুন';

  @override
  String get exportConversationsDescription => 'কথোপকথন JSON-এ রপ্তানি করুন';

  @override
  String get exportingConversations => 'কথোপকথন রপ্তানি করা হচ্ছে…';

  @override
  String get deleteKnowledgeGraphQuestion => 'জ্ঞান গ্রাফ মুছবেন?';

  @override
  String get connectOmiWithAI => 'Omi কে AI সহায়কদের সাথে সংযুক্ত করুন';

  @override
  String get noAPIKeys => 'কোনো API চাবি নেই। শুরু করতে একটি তৈরি করুন।';

  @override
  String get autoCreateWhenDetected => 'নাম সনাক্ত হলে স্বয়ংক্রিয় তৈরি করুন';

  @override
  String get trackPersonalGoals => 'হোমপেজে ব্যক্তিগত লক্ষ্য ট্র্যাক করুন';

  @override
  String get endpointURL => 'এন্ডপয়েন্ট URL';

  @override
  String get links => 'লিঙ্ক';

  @override
  String get discordMemberCount => 'Discord-এ ৮০০০+ সদস্য';

  @override
  String get userInformation => 'ব্যবহারকারী তথ্য';

  @override
  String get capabilities => 'ক্ষমতা';

  @override
  String get previewScreenshots => 'স্ক্রিনশট প্রিভিউ করুন';

  @override
  String get holdOnPreparingForm => 'অপেক্ষা করুন, আমরা আপনার জন্য ফর্ম প্রস্তুত করছি';

  @override
  String get bySubmittingYouAgreeToOmi => 'জমা দিয়ে আপনি Omi ';

  @override
  String get termsAndPrivacyPolicy => 'শর্তাবলী ও গোপনীয়তা নীতিতে সম্মত হন';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'সমস্যা নির্ণয়ে সহায়তা করে। ৩ দিন পরে স্বয়ংক্রিয়ভাবে মুছে যায়।';

  @override
  String get manageYourApp => 'আপনার অ্যাপ পরিচালনা করুন';

  @override
  String get updatingYourApp => 'আপনার অ্যাপ আপডেট করা হচ্ছে';

  @override
  String get fetchingYourAppDetails => 'আপনার অ্যাপের বিবরণ আনছি';

  @override
  String get updateAppQuestion => 'অ্যাপ আপডেট করবেন?';

  @override
  String get updateAppConfirmation => 'আমাদের দল পর্যালোচনা করার পরে পরিবর্তনগুলি প্রকাশিত হবে।';

  @override
  String get updateApp => 'অ্যাপ আপডেট করুন';

  @override
  String get createAndSubmitNewApp => 'একটি নতুন অ্যাপ তৈরি এবং জমা দিন';

  @override
  String appsCount(String count) {
    return 'অ্যাপ ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'ব্যক্তিগত অ্যাপ ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'সর্বজনীন অ্যাপ ($count)';
  }

  @override
  String get no => 'না';

  @override
  String get subscriptionCancelledSuccessfully =>
      'সাবস্ক্রিপশন সফলভাবে বাতিল করা হয়েছে। এটি বর্তমান বিলিং সময়ের শেষ পর্যন্ত সক্রিয় থাকবে।';

  @override
  String get failedToCancelSubscription => 'সাবস্ক্রিপশন বাতিল করতে ব্যর্থ। অনুগ্রহ করে আবার চেষ্টা করুন।';

  @override
  String get invalidPaymentUrl => 'অকার্যকর পেমেন্ট URL';

  @override
  String get permissionsAndTriggers => 'অনুমতি ও ট্রিগার';

  @override
  String get chatFeatures => 'চ্যাট বৈশিষ্ট্য';

  @override
  String get uninstall => 'আনইনস্টল করুন';

  @override
  String get installs => 'ইনস্টল';

  @override
  String get priceLabel => 'মূল্য';

  @override
  String get updatedLabel => 'আপডেট করা হয়েছে';

  @override
  String get createdLabel => 'তৈরি করা হয়েছে';

  @override
  String get featuredLabel => 'বৈশিষ্ট্যযুক্ত';

  @override
  String get cancelSubscriptionQuestion => 'সাবস্ক্রিপশন বাতিল করবেন?';

  @override
  String get cancelSubscriptionConfirmation => 'আপনি আপনার বর্তমান বিলিং সময়ের শেষ পর্যন্ত অ্যাক্সেস চালিয়ে যাবেন।';

  @override
  String get cancelSubscriptionButton => 'সাবস্ক্রিপশন বাতিল করুন';

  @override
  String get cancelling => 'বাতিল করা হচ্ছে…';

  @override
  String get betaTesterMessage =>
      'আপনি এই অ্যাপের একজন বিটা পরীক্ষক। এটি এখনও জনসাধারণের জন্য নেই। অনুমোদিত হলে এটি জনসাধারণের জন্য থাকবে।';

  @override
  String get appUnderReviewMessage =>
      'আপনার অ্যাপ পর্যালোচনার অধীন এবং শুধুমাত্র আপনার কাছে দৃশ্যমান। অনুমোদিত হলে এটি জনসাধারণের জন্য থাকবে।';

  @override
  String get appRejectedMessage =>
      'আপনার অ্যাপ প্রত্যাখ্যান করা হয়েছে। অনুগ্রহ করে অ্যাপের বিবরণ আপডেট করুন এবং পর্যালোচনার জন্য পুনরায় জমা দিন।';

  @override
  String get invalidIntegrationUrl => 'অকার্যকর ইন্টিগ্রেশন URL';

  @override
  String get tapToComplete => 'সম্পূর্ণ করতে ট্যাপ করুন';

  @override
  String get invalidSetupInstructionsUrl => 'অকার্যকর সেটআপ নির্দেশাবলী URL';

  @override
  String get pushToTalk => 'কথা বলতে চাপুন';

  @override
  String get summaryPrompt => 'সারসংক্ষেপ প্রম্পট';

  @override
  String get pleaseSelectARating => 'অনুগ্রহ করে একটি রেটিং নির্বাচন করুন';

  @override
  String get reviewAddedSuccessfully => 'পর্যালোচনা সফলভাবে যোগ করা হয়েছে 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'পর্যালোচনা সফলভাবে আপডেট করা হয়েছে 🚀';

  @override
  String get failedToSubmitReview => 'পর্যালোচনা জমা দিতে ব্যর্থ। অনুগ্রহ করে আবার চেষ্টা করুন।';

  @override
  String get addYourReview => 'আপনার পর্যালোচনা যোগ করুন';

  @override
  String get editYourReview => 'আপনার পর্যালোচনা সম্পাদনা করুন';

  @override
  String get writeAReviewOptional => 'একটি পর্যালোচনা লিখুন (ঐচ্ছিক)';

  @override
  String get submitReview => 'পর্যালোচনা জমা দিন';

  @override
  String get updateReview => 'পর্যালোচনা আপডেট করুন';

  @override
  String get yourReview => 'আপনার পর্যালোচনা';

  @override
  String get anonymousUser => 'বেনামে ব্যবহারকারী';

  @override
  String get issueActivatingApp => 'এই অ্যাপ সক্রিয় করতে একটি সমস্যা হয়েছিল। অনুগ্রহ করে আবার চেষ্টা করুন।';

  @override
  String get dataAccessNoticeDescription =>
      'এই অ্যাপ আপনার ডেটা অ্যাক্সেস করবে। Omi AI এই অ্যাপটি আপনার ডেটা কীভাবে ব্যবহার, সংশোধন বা মুছে ফেলে তার জন্য দায়বদ্ধ নয়';

  @override
  String get copyUrl => 'URL কপি করুন';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'সোম';

  @override
  String get weekdayTue => 'মঙ্গল';

  @override
  String get weekdayWed => 'বুধ';

  @override
  String get weekdayThu => 'বৃহস্পতি';

  @override
  String get weekdayFri => 'শুক্র';

  @override
  String get weekdaySat => 'শনি';

  @override
  String get weekdaySun => 'রবি';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return '$serviceName ইন্টিগ্রেশন শীঘ্রই আসছে';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'ইতিমধ্যে $platform এ রপ্তানি করা হয়েছে';
  }

  @override
  String get anotherPlatform => 'অন্য প্ল্যাটফর্ম';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'অনুগ্রহ করে সেটিংস > কাজ ইন্টিগ্রেশনে $serviceName দিয়ে প্রমাণীকরণ করুন';
  }

  @override
  String addingToService(String serviceName) {
    return '$serviceName এ যোগ করা হচ্ছে…';
  }

  @override
  String addedToService(String serviceName) {
    return '$serviceName এ যোগ করা হয়েছে';
  }

  @override
  String failedToAddToService(String serviceName) {
    return '$serviceName এ যোগ করতে ব্যর্থ';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Apple Reminders এর জন্য অনুমতি অস্বীকার করা হয়েছে';

  @override
  String failedToCreateApiKey(String error) {
    return 'প্রদানকারী API চাবি তৈরি করতে ব্যর্থ: $error';
  }

  @override
  String get createAKey => 'একটি চাবি তৈরি করুন';

  @override
  String get apiKeyRevokedSuccessfully => 'API চাবি সফলভাবে প্রত্যাহার করা হয়েছে';

  @override
  String failedToRevokeApiKey(String error) {
    return 'API চাবি প্রত্যাহার করতে ব্যর্থ: $error';
  }

  @override
  String get omiApiKeys => 'Omi API চাবি';

  @override
  String get apiKeysDescription =>
      'API চাবি ব্যবহার করা হয় যখন আপনার অ্যাপ Omi সার্ভারের সাথে যোগাযোগ করে প্রমাণীকরণের জন্য। তারা আপনার অ্যাপ্লিকেশনকে স্মৃতি তৈরি করতে এবং অন্যান্য Omi সেবা নিরাপদে অ্যাক্সেস করতে দেয়।';

  @override
  String get aboutOmiApiKeys => 'Omi API চাবি সম্পর্কে';

  @override
  String get yourNewKey => 'আপনার নতুন চাবি:';

  @override
  String get copyToClipboard => 'ক্লিপবোর্ডে কপি করুন';

  @override
  String get pleaseCopyKeyNow => 'অনুগ্রহ করে এখন এটি কপি করুন এবং নিরাপদ জায়গায় লিখে রাখুন। ';

  @override
  String get willNotSeeAgain => 'আপনি এটি আর দেখতে পাবেন না।';

  @override
  String get revokeKey => 'চাবি প্রত্যাহার করুন';

  @override
  String get revokeApiKeyQuestion => 'API চাবি প্রত্যাহার করবেন?';

  @override
  String get revokeApiKeyWarning =>
      'এই কী ব্যবহারকারী অ্যাপগুলি API-এর অ্যাক্সেস হারাবে। এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';

  @override
  String get revoke => 'প্রত্যাহার করুন';

  @override
  String get whatWouldYouLikeToCreate => 'আপনি কী তৈরি করতে চান?';

  @override
  String get createAnApp => 'একটি অ্যাপ তৈরি করুন';

  @override
  String get itemApp => 'অ্যাপ';

  @override
  String keepItemPublic(String item) {
    return '$item সর্বজনীন রাখুন';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return '$item সর্বজনীন করবেন?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return '$item ব্যক্তিগত করবেন?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'যদি আপনি $item সর্বজনীন করেন তবে এটি সবাই ব্যবহার করতে পারবে';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'যদি আপনি এখন $item ব্যক্তিগত করেন তবে এটি সবার জন্য কাজ করা বন্ধ করবে এবং শুধুমাত্র আপনার কাছে দৃশ্যমান হবে';
  }

  @override
  String get manageApp => 'অ্যাপ পরিচালনা করুন';

  @override
  String deleteItemTitle(String item) {
    return '$item মুছুন';
  }

  @override
  String deleteItemQuestion(String item) {
    return '$item মুছবেন?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return 'এই $item মুছে ফেলা পূর্বাবস্থায় ফেরানো যাবে না।';
  }

  @override
  String get revokeKeyQuestion => 'চাবি প্রত্যাহার করবেন?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return '\"$keyName\" ব্যবহারকারী সবকিছু অ্যাক্সেস হারাবে। এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';
  }

  @override
  String get createNewKey => 'নতুন চাবি তৈরি করুন';

  @override
  String get keyNameHint => 'যেমন, Claude Desktop';

  @override
  String get pleaseEnterAName => 'অনুগ্রহ করে একটি নাম লিখুন।';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'চাবি তৈরি করতে ব্যর্থ: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'চাবি তৈরি করতে ব্যর্থ। অনুগ্রহ করে আবার চেষ্টা করুন।';

  @override
  String get keyCreated => 'চাবি তৈরি হয়েছে';

  @override
  String get keyCreatedMessage =>
      'আপনার নতুন চাবি তৈরি করা হয়েছে। অনুগ্রহ করে এখন এটি কপি করুন। আপনি এটি আর দেখতে পাবেন না।';

  @override
  String get keyWord => 'চাবি';

  @override
  String get externalAppAccess => 'বাহ্যিক অ্যাপ অ্যাক্সেস';

  @override
  String get externalAppAccessDescription =>
      'নিম্নলিখিত ইনস্টল করা অ্যাপগুলির বাহ্যিক ইন্টিগ্রেশন রয়েছে এবং আপনার কথোপকথন এবং স্মৃতি সহ আপনার ডেটা অ্যাক্সেস করতে পারে।';

  @override
  String get noExternalAppsHaveAccess => 'কোনো বাহ্যিক অ্যাপের আপনার ডেটায় অ্যাক্সেস নেই।';

  @override
  String get maximumSecurityE2ee => 'সর্বোচ্চ নিরাপত্তা (E2EE)';

  @override
  String get importantTradeoffs => 'গুরুত্বপূর্ণ পারস্পরিক সম্পর্ক:';

  @override
  String get e2eeTradeoff1 => '• বাহ্যিক অ্যাপ ইন্টিগ্রেশনের মতো কিছু বৈশিষ্ট্য অক্ষম করা যেতে পারে।';

  @override
  String get e2eeTradeoff2 => '• যদি আপনি আপনার পাসওয়ার্ড হারান তবে আপনার ডেটা পুনরুদ্ধার করা যায় না।';

  @override
  String get featureComingSoon => 'এই বৈশিষ্ট্য শীঘ্রই আসছে!';

  @override
  String get migrationInProgressMessage =>
      'স্থানান্তর চলছে। এটি সম্পূর্ণ না হওয়া পর্যন্ত আপনি সুরক্ষা স্তর পরিবর্তন করতে পারবেন না।';

  @override
  String get migrationFailed => 'স্থানান্তর ব্যর্থ';

  @override
  String migratingFromTo(String source, String target) {
    return '$source থেকে $target এ স্থানান্তর করা হচ্ছে';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total অবজেক্ট';
  }

  @override
  String get secureEncryption => 'নিরাপদ এনক্রিপশন';

  @override
  String get endToEndEncryption => 'এন্ড-টু-এন্ড এনক্রিপশন';

  @override
  String get dataAlwaysEncrypted => 'স্তর নির্বিশেষে, আপনার ডেটা সর্বদা বিশ্রামে এবং রূপান্তরে এনক্রিপ্ট করা হয়।';

  @override
  String get readOnlyScope => 'শুধু পড়ুন';

  @override
  String get fullAccessScope => 'সম্পূর্ণ অ্যাক্সেস';

  @override
  String get readScope => 'পড়ুন';

  @override
  String get writeScope => 'লিখুন';

  @override
  String get apiKeyCreated => 'API চাবি তৈরি হয়েছে!';

  @override
  String get saveKeyWarning => 'এখনই এই চাবি সংরক্ষণ করুন! আপনি এটি আর দেখতে পাবেন না।';

  @override
  String get yourApiKey => 'আপনার API চাবি';

  @override
  String get tapToCopy => 'কপি করতে ট্যাপ করুন';

  @override
  String get copyKey => 'চাবি কপি করুন';

  @override
  String get createApiKey => 'API চাবি তৈরি করুন';

  @override
  String get accessDataProgrammatically => 'আপনার ডেটা প্রোগ্রামেটিকভাবে অ্যাক্সেস করুন';

  @override
  String get keyNameLabel => 'চাবির নাম';

  @override
  String get keyNamePlaceholder => 'যেমন, My App Integration';

  @override
  String get permissionsLabel => 'অনুমতি';

  @override
  String get permissionsInfoNote => 'R = পড়ুন, W = লিখুন। কিছু নির্বাচিত না হলে ডিফল্ট শুধু পড়ার।';

  @override
  String get developerApi => 'ডেভেলপার API';

  @override
  String get createAKeyToGetStarted => 'শুরু করতে একটি চাবি তৈরি করুন';

  @override
  String errorWithMessage(String error) {
    return 'ত্রুটি: $error';
  }

  @override
  String get omiTraining => 'Omi প্রশিক্ষণ';

  @override
  String get trainingDataProgram => 'প্রশিক্ষণ ডেটা প্রোগ্রাম';

  @override
  String get getOmiUnlimitedFree => 'AI মডেল প্রশিক্ষণের জন্য আপনার ডেটা অবদান রেখে বিনামূল্যে Omi Pro পান।';

  @override
  String get trainingDataBullets =>
      '• আপনার ডেটা AI মডেল উন্নত করতে সাহায্য করে\n• শুধু অসংবেদনশীল ডেটা শেয়ার করা হয়';

  @override
  String get learnMoreAtOmiTraining => 'omi.me/training এ আরও জানুন';

  @override
  String get agreeToContributeData => 'আমি বুঝি এবং AI প্রশিক্ষণের জন্য আমার ডেটা অবদান রাখতে সম্মত';

  @override
  String get submitRequest => 'অনুরোধ জমা দিন';

  @override
  String get thankYouRequestUnderReview =>
      'ধন্যবাদ! আপনার অনুরোধ পর্যালোচনার অধীন। অনুমোদিত হলে আমরা আপনাকে সূচিত করব।';

  @override
  String planRemainsActiveUntil(String date) {
    return 'আপনার পরিকল্পনা $date পর্যন্ত সক্রিয় থাকবে। তারপর আপনি আপনার সীমাহীন বৈশিষ্ট্যের অ্যাক্সেস হারাবেন।';
  }

  @override
  String get confirmCancellation => 'বাতিলকরণ নিশ্চিত করুন';

  @override
  String get keepMyPlan => 'আমার পরিকল্পনা রাখুন';

  @override
  String get subscriptionSetToCancel => 'আপনার সাবস্ক্রিপশন সময়ের শেষে বাতিল হওয়ার জন্য সেট করা হয়েছে।';

  @override
  String get switchedToOnDevice => 'অন-ডিভাইস ট্রান্সক্রিপশনে স্যুইচ করা হয়েছে';

  @override
  String get couldNotSwitchToFreePlan => 'বিনামূল্যে পরিকল্পনায় স্যুইচ করা যায়নি। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get couldNotLoadPlans => 'উপলব্ধ পরিকল্পনা লোড করা যায়নি। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get selectedPlanNotAvailable => 'নির্বাচিত পরিকল্পনা উপলব্ধ নয়। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get upgradeToAnnualPlan => 'বার্ষিক পরিকল্পনায় আপগ্রেড করুন';

  @override
  String get importantBillingInfo => 'গুরুত্বপূর্ণ বিলিং তথ্য:';

  @override
  String get monthlyPlanContinues => 'আপনার বর্তমান মাসিক পরিকল্পনা আপনার বিলিং সময়কালের শেষ পর্যন্ত চলতে থাকবে';

  @override
  String get paymentMethodCharged =>
      'আপনার বিদ্যমান পেমেন্ট পদ্ধতি আপনার মাসিক পরিকল্পনা শেষ হলে স্বয়ংক্রিয়ভাবে চার্জ করা হবে';

  @override
  String get annualSubscriptionStarts => 'চার্জের পরে আপনার ১২-মাসের বার্ষিক সাবস্ক্রিপশন স্বয়ংক্রিয়ভাবে শুরু হবে';

  @override
  String get thirteenMonthsCoverage => 'আপনি মোট ১৩ মাসের কভারেজ পাবেন (বর্তমান মাস + ১২ মাসের বার্ষিক)';

  @override
  String get confirmUpgrade => 'আপগ্রেড নিশ্চিত করুন';

  @override
  String get confirmPlanChange => 'পরিকল্পনা পরিবর্তন নিশ্চিত করুন';

  @override
  String get confirmAndProceed => 'নিশ্চিত করুন ও এগিয়ে যান';

  @override
  String get upgradeScheduled => 'আপগ্রেড নির্ধারিত';

  @override
  String get changePlan => 'পরিকল্পনা পরিবর্তন করুন';

  @override
  String get upgradeAlreadyScheduled => 'আপনার বার্ষিক পরিকল্পনায় আপগ্রেড ইতিমধ্যে নির্ধারিত হয়েছে';

  @override
  String get youAreOnUnlimitedPlan => 'আপনি আনলিমিটেড পরিকল্পনায় আছেন।';

  @override
  String planEndedOn(String date) {
    return 'আপনার পরিকল্পনা $date তে শেষ হয়েছে।\nএখনই পুনরায় সাবস্ক্রাইব করুন - একটি নতুন বিলিং সময়কালের জন্য অবিলম্বে চার্জ করা হবে।';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'আপনার $plan প্ল্যান $date এ শেষ হবে।';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'আপনার সুবিধা রাখতে এখনই পুনরায় সাবস্ক্রাইব করুন - $date পর্যন্ত কোনও চার্জ নেই।';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'আপনার পরিকল্পনা $date তে বাতিল হওয়ার জন্য নির্ধারিত হয়েছে।\nআপনার সুবিধা রাখতে এখনই পুনরায় সাবস্ক্রাইব করুন - $date পর্যন্ত কোনও চার্জ নেই।';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'আপনার মাসিক পরিকল্পনা শেষ হলে আপনার বার্ষিক পরিকল্পনা স্বয়ংক্রিয়ভাবে শুরু হবে।';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'আপনার $plan প্ল্যান $date এ নবায়ন হবে।';
  }

  @override
  String planRenewsOn(String date) {
    return 'আপনার পরিকল্পনা $date তে পুনর্নবীকরণ হয়।';
  }

  @override
  String get unlimitedConversations => 'অসীম কথোপকথন';

  @override
  String get askOmiAnything => 'আপনার জীবন সম্পর্কে Omi কে যেকোনো কিছু জিজ্ঞাসা করুন';

  @override
  String get unlockOmiInfiniteMemory => 'সীমাহীন স্মৃতি';

  @override
  String get youreOnAnnualPlan => 'আপনি বার্ষিক পরিকল্পনায় আছেন';

  @override
  String get alreadyBestValuePlan => 'আপনার ইতিমধ্যে সেরা মূল্য পরিকল্পনা রয়েছে। কোনো পরিবর্তন প্রয়োজন নেই।';

  @override
  String get unableToLoadPlans => 'প্ল্যান লোড করা যায়নি';

  @override
  String get checkConnectionTryAgain => 'আপনার সংযোগ পরীক্ষা করে আবার চেষ্টা করুন।';

  @override
  String get useFreePlan => 'বিনামূল্যে পরিকল্পনা ব্যবহার করুন';

  @override
  String get continueText => 'চালিয়ে যান';

  @override
  String get checkoutExistingSubscription =>
      'আপনার ইতিমধ্যেই একটি সাবস্ক্রিপশন আছে। নতুনটি শুরু না করে বর্তমান সাবস্ক্রিপশন পরিচালনা করুন।';

  @override
  String get resubscribeFirstToChangePlans => 'প্ল্যান বদলাতে আগে পুনরায় সাবস্ক্রাইব করুন।';

  @override
  String get resubscribe => 'পুনরায় সাবস্ক্রাইব করুন';

  @override
  String get couldNotOpenPaymentSettings => 'পেমেন্ট সেটিংস খুলতে পারা যায়নি। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get managePaymentMethod => 'পেমেন্ট পদ্ধতি পরিচালনা করুন';

  @override
  String get cancelSubscription => 'সাবস্ক্রিপশন বাতিল করুন';

  @override
  String endsOnDate(String date) {
    return '$date তে শেষ হয়';
  }

  @override
  String get active => 'সক্রিয়';

  @override
  String get freePlan => 'বিনামূল্যে পরিকল্পনা';

  @override
  String get configure => 'কনফিগার করুন';

  @override
  String get privacyInformation => 'গোপনীয়তা তথ্য';

  @override
  String get yourPrivacyMattersToUs => 'আপনার গোপনীয়তা আমাদের কাছে গুরুত্বপূর্ণ';

  @override
  String get whatWeTrack => 'আমরা কী ট্র্যাক করি';

  @override
  String get anonymityAndPrivacy => 'গোপনীয়তা এবং অ্যানোনিমিটি';

  @override
  String get optInAndOptOutOptions => 'অপ্ট-ইন এবং অপ্ট-আউট বিকল্প';

  @override
  String get ourCommitment => 'আমাদের প্রতিশ্রুতি';

  @override
  String get password => 'পাসওয়ার্ড';

  @override
  String get saveCredentials => 'শংসাপত্র সংরক্ষণ করুন';

  @override
  String get clearCredentials => 'শংসাপত্র সাফ করুন';

  @override
  String summaryGeneratedForDate(String date) {
    return '$date এর জন্য সারাংশ তৈরি হয়েছে';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'সারাংশ তৈরি করতে ব্যর্থ। নিশ্চিত করুন যে সেই দিনের জন্য আপনার কথোপকথন আছে।';

  @override
  String get summaryNotFound => 'সারাংশ পাওয়া যায়নি';

  @override
  String get yourDaysJourney => 'আপনার দিনের যাত্রা';

  @override
  String get highlights => 'হাইলাইটস';

  @override
  String get unresolvedQuestions => 'অমীমাংসিত প্রশ্ন';

  @override
  String get decisions => 'সিদ্ধান্ত';

  @override
  String get learnings => 'শিক্ষা';

  @override
  String get autoDeletesAfterThreeDays => '৩ দিনের পরে স্বয়ংক্রিয়ভাবে মুছে ফেলা হয়।';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'জ্ঞান গ্রাফ সফলভাবে মুছে ফেলা হয়েছে';

  @override
  String get exportStartedMayTakeFewSeconds => 'রপ্তানি শুরু হয়েছে। এটি কয়েক সেকেন্ড সময় নিতে পারে…';

  @override
  String get configureDailySummaryDigest => 'আপনার দৈনিক কাজের ডাইজেস্ট কনফিগার করুন';

  @override
  String accessesDataTypes(String dataTypes) {
    return '$dataTypes অ্যাক্সেস করে';
  }

  @override
  String triggeredByType(String triggerType) {
    return '$triggerType দ্বারা ট্রিগার';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription এবং $triggerDescription দ্বারা ট্রিগার।';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return '$triggerDescription দ্বারা ট্রিগার।';
  }

  @override
  String get noSpecificDataAccessConfigured => 'কোনো নির্দিষ্ট ডেটা অ্যাক্সেস কনফিগার করা হয়নি।';

  @override
  String get minutes => 'মিনিট';

  @override
  String get omiHas => 'Omi আছে:';

  @override
  String get premiumMinutesUsed => 'প্রিমিয়াম মিনিট ব্যবহার করা হয়েছে।';

  @override
  String get setupOnDevice => 'ডিভাইসে সেটআপ করুন';

  @override
  String get forUnlimitedFreeTranscription => 'আনলিমিটেড বিনামূল্যে ট্রান্সক্রিপশনের জন্য।';

  @override
  String premiumMinsLeft(int count) {
    return '$count প্রিমিয়াম মিনিট বাকি।';
  }

  @override
  String get alwaysAvailable => 'সর্বদা উপলব্ধ।';

  @override
  String get importHistory => 'আমদানি ইতিহাস';

  @override
  String get noImportsYet => 'এখনও কোনো আমদানি নেই';

  @override
  String get selectZipFileToImport => '.zip ফাইল আমদানি করতে নির্বাচন করুন!';

  @override
  String get otherDevicesComingSoon => 'অন্যান্য ডিভাইস শীঘ্রই আসছে';

  @override
  String get deleteAllLimitlessConversations => 'সমস্ত Limitless কথোপকথন মুছুন?';

  @override
  String get deleteAllLimitlessWarning =>
      'Limitless থেকে আমদানি করা সব কথোপকথন মুছে যাবে। এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';

  @override
  String deletedLimitlessConversations(int count) {
    return '$count Limitless কথোপকথন মুছে ফেলা হয়েছে';
  }

  @override
  String get failedToDeleteConversations => 'কথোপকথন মুছতে ব্যর্থ';

  @override
  String get deleteImportedData => 'আমদানি করা ডেটা মুছুন';

  @override
  String get statusPending => 'অপেক্ষমাণ';

  @override
  String get statusProcessing => 'প্রক্রিয়াজনীকরণ';

  @override
  String get statusCompleted => 'সম্পন্ন';

  @override
  String get statusFailed => 'ব্যর্থ';

  @override
  String nConversations(int count) {
    return '$count কথোপকথন';
  }

  @override
  String get pleaseEnterName => 'দয়া করে একটি নাম প্রবেশ করুন';

  @override
  String get nameMustBeBetweenCharacters => 'নাম ২ থেকে ৪০ অক্ষরের মধ্যে হতে হবে';

  @override
  String get deleteSampleQuestion => 'নমুনা মুছুন?';

  @override
  String deleteSampleConfirmation(String name) {
    return '$name-এর ভয়েস স্যাম্পল সরানো হবে। এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';
  }

  @override
  String get confirmDeletion => 'মুছা নিশ্চিত করুন';

  @override
  String deletePersonConfirmation(String name) {
    return 'এটি $name-এর ভয়েস স্যাম্পল সরিয়ে দেবে এবং পূর্বাবস্থায় ফেরানো যাবে না। আগের কথোপকথনে তাদের বক্তব্য নামহীন বক্তা হিসেবে থাকবে।';
  }

  @override
  String get howItWorksTitle => 'এটি কীভাবে কাজ করে?';

  @override
  String get tapToDelete => 'মুছতে ট্যাপ করুন';

  @override
  String get newTag => 'নতুন';

  @override
  String get needHelpChatWithUs => 'সাহায্যের প্রয়োজন? আমাদের সাথে চ্যাট করুন';

  @override
  String get localStorageEnabled => 'স্থানীয় স্টোরেজ সক্ষম';

  @override
  String get localStorageDisabled => 'স্থানীয় স্টোরেজ নিষ্ক্রিয়';

  @override
  String failedToUpdateSettings(String error) {
    return 'সেটিংস আপডেট করতে ব্যর্থ: $error';
  }

  @override
  String get privacyNotice => 'গোপনীয়তা নোটিশ';

  @override
  String get recordingsMayCaptureOthers =>
      'রেকর্ডিংগুলি অন্যদের কণ্ঠস্বর ক্যাপচার করতে পারে। সক্ষম করার আগে সমস্ত অংশগ্রহণকারীদের কাছ থেকে সম্মতি নিশ্চিত করুন।';

  @override
  String get enable => 'সক্ষম করুন';

  @override
  String get storeAudioOnPhone => 'ফোনে অডিও রাখুন';

  @override
  String get on => 'চালু';

  @override
  String get storeAudioDescription =>
      'সাম্প্রতিক কথোপকথন ফোন থেকে সঙ্গে সঙ্গে চালানো যায়। Omi গত ৭ দিন পর্যন্ত, সর্বোচ্চ ২ জিবি, রাখে এবং আপলোড না হওয়া অডিও সবসময় সংরক্ষণ করে। সবকিছু রাখতে সবসময় বেছে নিন।';

  @override
  String get cloudStorageEnabled => 'ক্লাউড স্টোরেজ সক্ষম';

  @override
  String get cloudStorageDisabled => 'ক্লাউড স্টোরেজ নিষ্ক্রিয়';

  @override
  String get enableCloudStorage => 'ক্লাউড স্টোরেজ সক্ষম করুন';

  @override
  String get storeAudioOnCloud => 'ক্লাউডে অডিও সংরক্ষণ করুন';

  @override
  String get cloudStorageDialogMessage =>
      'আপনার রিয়েল-টাইম রেকর্ডিংগুলি আপনি কথা বলার সাথে সাথে ব্যক্তিগত ক্লাউড স্টোরেজে সংরক্ষিত হবে।';

  @override
  String get storeAudioCloudDescription =>
      'আপনি কথা বলার সময় আপনার রেকর্ডিং আপলোড করে, যাতে পরে সেগুলো আবার চালাতে পারেন।';

  @override
  String get downloadingFirmware => 'ফার্মওয়্যার ডাউনলোড করা হচ্ছে';

  @override
  String get installingFirmware => 'ফার্মওয়্যার ইনস্টল করা হচ্ছে';

  @override
  String get firmwareUpdateWarning =>
      'অ্যাপ বন্ধ করবেন না বা ডিভাইস বন্ধ করবেন না। এটি আপনার ডিভাইস ক্ষতিগ্রস্ত করতে পারে।';

  @override
  String get firmwareUpdated => 'ফার্মওয়্যার আপডেট হয়েছে';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'আপডেটটি সম্পন্ন করতে দয়া করে আপনার $deviceName পুনরায় চালু করুন।';
  }

  @override
  String get yourDeviceIsUpToDate => 'আপনার ডিভাইস আপ-টু-ডেট';

  @override
  String get currentVersion => 'বর্তমান সংস্করণ';

  @override
  String get latestVersion => 'সর্বশেষ সংস্করণ';

  @override
  String get whatsNew => 'নতুন কী';

  @override
  String get installUpdate => 'আপডেট ইনস্টল করুন';

  @override
  String get updateNow => 'এখনই আপডেট করুন';

  @override
  String get updateGuide => 'আপডেট গাইড';

  @override
  String get checkingForUpdates => 'আপডেটগুলি পরীক্ষা করা হচ্ছে';

  @override
  String get checkingFirmwareVersion => 'ফার্মওয়্যার সংস্করণ পরীক্ষা করা হচ্ছে…';

  @override
  String get firmwareUpdate => 'ফার্মওয়্যার আপডেট';

  @override
  String get payments => 'পেমেন্ট';

  @override
  String get connectPaymentMethodInfo =>
      'আপনার অ্যাপের জন্য অর্থ প্রাপ্ত করা শুরু করতে নীচে একটি পেমেন্ট পদ্ধতি সংযোগ করুন।';

  @override
  String get selectedPaymentMethod => 'নির্বাচিত পেমেন্ট পদ্ধতি';

  @override
  String get availablePaymentMethods => 'উপলব্ধ পেমেন্ট পদ্ধতি';

  @override
  String get activeStatus => 'সক্রিয়';

  @override
  String get connectedStatus => 'সংযুক্ত';

  @override
  String get notConnectedStatus => 'সংযুক্ত নয়';

  @override
  String get setActive => 'সক্রিয় সেট করুন';

  @override
  String get getPaidThroughStripe => 'Stripe এর মাধ্যমে আপনার অ্যাপ বিক্রয়ের জন্য অর্থ পান';

  @override
  String get monthlyPayouts => 'মাসিক পেআউট';

  @override
  String get monthlyPayoutsDescription =>
      'যখন আপনি \$১০ এর উপার্জনে পৌঁছাবেন তখন আপনার অ্যাকাউন্টে সরাসরি মাসিক পেমেন্ট পান';

  @override
  String get secureAndReliable => 'নিরাপদ এবং নির্ভরযোগ্য';

  @override
  String get stripeSecureDescription => 'Stripe আপনার অ্যাপ রাজস্বের নিরাপদ এবং সময়মত স্থানান্তর নিশ্চিত করে';

  @override
  String get selectYourCountry => 'আপনার দেশ নির্বাচন করুন';

  @override
  String get countrySelectionPermanent => 'আপনার দেশ নির্বাচন স্থায়ী এবং পরে পরিবর্তন করা যায় না।';

  @override
  String get byClickingConnectNow => '\"এখনই সংযোগ করুন\" ক্লিক করে আপনি সম্মত হন';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe সংযুক্ত অ্যাকাউন্ট চুক্তি';

  @override
  String get errorConnectingToStripe => 'Stripe এ সংযোগ করতে ত্রুটি! দয়া করে পরে আবার চেষ্টা করুন।';

  @override
  String get connectingYourStripeAccount => 'আপনার Stripe অ্যাকাউন্ট সংযোগ করা হচ্ছে';

  @override
  String get stripeOnboardingInstructions =>
      'দয়া করে আপনার ব্রাউজারে Stripe অনবোর্ডিং প্রক্রিয়া সম্পন্ন করুন। এই পৃষ্ঠাটি সম্পন্ন হলে স্বয়ংক্রিয়ভাবে আপডেট হবে।';

  @override
  String get failedTryAgain => 'ব্যর্থ? আবার চেষ্টা করুন';

  @override
  String get illDoItLater => 'আমি এটি পরে করব';

  @override
  String get successfullyConnected => 'সফলভাবে সংযুক্ত!';

  @override
  String get stripeReadyForPayments =>
      'আপনার Stripe অ্যাকাউন্ট এখন পেমেন্ট পেতে প্রস্তুত। আপনি আপনার অ্যাপ বিক্রয় থেকে অবিলম্বে উপার্জন শুরু করতে পারেন।';

  @override
  String get updateStripeDetails => 'Stripe বিবরণ আপডেট করুন';

  @override
  String get errorUpdatingStripeDetails => 'Stripe বিবরণ আপডেট করতে ত্রুটি! দয়া করে পরে আবার চেষ্টা করুন।';

  @override
  String get updatePayPal => 'PayPal আপডেট করুন';

  @override
  String get setUpPayPal => 'PayPal সেটআপ করুন';

  @override
  String get updatePayPalAccountDetails => 'আপনার PayPal অ্যাকাউন্ট বিবরণ আপডেট করুন';

  @override
  String get connectPayPalToReceivePayments => 'আপনার অ্যাপের জন্য পেমেন্ট পেতে আপনার PayPal অ্যাকাউন্ট সংযোগ করুন';

  @override
  String get paypalEmail => 'PayPal ইমেইল';

  @override
  String get paypalMeLink => 'PayPal.me লিঙ্ক';

  @override
  String get stripeRecommendation =>
      'যদি আপনার দেশে Stripe উপলব্ধ থাকে তবে আমরা দ্রুত এবং সহজ পেআউটের জন্য এটি ব্যবহার করার জন্য দৃঢ়ভাবে সুপারিশ করি।';

  @override
  String get updatePayPalDetails => 'PayPal বিবরণ আপডেট করুন';

  @override
  String get savePayPalDetails => 'PayPal বিবরণ সংরক্ষণ করুন';

  @override
  String get pleaseEnterPayPalEmail => 'দয়া করে আপনার PayPal ইমেইল প্রবেশ করুন';

  @override
  String get pleaseEnterPayPalMeLink => 'দয়া করে আপনার PayPal.me লিঙ্ক প্রবেশ করুন';

  @override
  String get doNotIncludeHttpInLink => 'লিঙ্কে http বা https বা www অন্তর্ভুক্ত করবেন না';

  @override
  String get pleaseEnterValidPayPalMeLink => 'দয়া করে একটি বৈধ PayPal.me লিঙ্ক প্রবেশ করুন';

  @override
  String get pleaseEnterValidEmail => 'দয়া করে একটি বৈধ ইমেইল ঠিকানা প্রবেশ করুন';

  @override
  String get syncingYourRecordings => 'আপনার রেকর্ডিংগুলি সিঙ্ক করা হচ্ছে';

  @override
  String get syncYourRecordings => 'আপনার রেকর্ডিংগুলি সিঙ্ক করুন';

  @override
  String get syncNow => 'এখনই সিঙ্ক করুন';

  @override
  String get error => 'ত্রুটি';

  @override
  String get speechSamples => 'বক্তৃতা নমুনা';

  @override
  String additionalSampleIndex(String index) {
    return 'অতিরিক্ত নমুনা $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'সময়কাল: $seconds সেকেন্ড';
  }

  @override
  String get additionalSpeechSampleRemoved => 'অতিরিক্ত বক্তৃতা নমুনা সরানো হয়েছে';

  @override
  String get consentDataMessage =>
      'চালিয়ে যাওয়ার মাধ্যমে, আপনার কথোপকথন, রেকর্ডিং এবং ব্যক্তিগত তথ্য আমাদের সার্ভারে নিরাপদে সংরক্ষণ করা হবে। আপনার অডিও রেকর্ডিং এবং ট্রান্সক্রিপ্ট তৃতীয় পক্ষের AI পরিষেবা দ্বারা প্রক্রিয়া করা হয় (ট্রান্সক্রিপশনের জন্য Deepgram এবং বিশ্লেষণের জন্য OpenAI সহ) যাতে আপনাকে AI-চালিত অন্তর্দৃষ্টি প্রদান করা যায় এবং সমস্ত অ্যাপ বৈশিষ্ট্য সক্ষম করা যায়।';

  @override
  String get tasksEmptyStateMessage => 'একটি কাজ তৈরি করতে কথোপকথন শুরু করুন।';

  @override
  String get clearChatAction => 'চ্যাট সাফ করুন';

  @override
  String get enableApps => 'অ্যাপ্লিকেশন সক্ষম করুন';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'আরও দেখান ↓';

  @override
  String get showLess => 'কম দেখান ↑';

  @override
  String get loadingYourRecording => 'আপনার রেকর্ডিং লোড করা হচ্ছে…';

  @override
  String get photoDiscardedMessage => 'এই ছবিটি বাতিল করা হয়েছিল কারণ এটি উল্লেখযোগ্য ছিল না।';

  @override
  String get analyzing => 'বিশ্লেষণ করা হচ্ছে…';

  @override
  String get searchCountries => 'দেশগুলি অনুসন্ধান করুন';

  @override
  String get checkingAppleWatch => 'Apple Watch পরীক্ষা করা হচ্ছে…';

  @override
  String get installOmiOnAppleWatch => 'আপনার Apple Watch এ Omi ইনস্টল করুন';

  @override
  String get installOmiOnAppleWatchDescription =>
      'আপনার Apple Watch এর সাথে Omi ব্যবহার করতে, আপনাকে প্রথমে আপনার ঘড়িতে Omi অ্যাপ্লিকেশন ইনস্টল করতে হবে।';

  @override
  String get openOmiOnAppleWatch => 'আপনার Apple Watch এ Omi খুলুন';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Omi অ্যাপ্লিকেশন আপনার Apple Watch এ ইনস্টল করা হয়েছে। এটি খুলুন এবং শুরু করতে শুরু ট্যাপ করুন।';

  @override
  String get openWatchApp => 'Watch অ্যাপ খুলুন';

  @override
  String get iveInstalledAndOpenedTheApp => 'আমি অ্যাপ্লিকেশন ইনস্টল এবং খুলেছি';

  @override
  String get unableToOpenWatchApp =>
      'আপনার iPhone-এ Watch অ্যাপ খুলুন। উপলব্ধ অ্যাপগুলির নিচে Omi খুঁজে “ইনস্টল” ট্যাপ করুন।';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch সফলভাবে সংযুক্ত!';

  @override
  String get appleWatchNotReachable => 'আপনার Apple Watch-এর সঙ্গে সংযোগ করা যায়নি। ঘড়িতে Omi খুলে আবার চেষ্টা করুন।';

  @override
  String errorCheckingConnection(String error) {
    return 'সংযোগ পরীক্ষা করতে ত্রুটি: $error';
  }

  @override
  String get muted => 'নিঃশব্দ';

  @override
  String get processNow => 'এখনই প্রক্রিয়া করুন';

  @override
  String get finishedConversation => 'কথোপকথন শেষ?';

  @override
  String get stopRecordingConfirmation => 'এখনই রেকর্ডিং বন্ধ করে কথোপকথনের সারাংশ তৈরি করবেন?';

  @override
  String get conversationEndsManually => 'কথোপকথন শুধুমাত্র ম্যানুয়ালি শেষ হবে।';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'কথোপকথন $minutes মিনিট$suffix নির্বাক পরে সংক্ষিপ্ত হয়।';
  }

  @override
  String get dontAskAgain => 'আমাকে আবার জিজ্ঞাসা করবেন না';

  @override
  String get waitingForTranscriptOrPhotos => 'ট্রান্সক্রিপ্ট বা ছবির জন্য অপেক্ষা করা হচ্ছে…';

  @override
  String get noSummaryYet => 'এখনও কোনো সারাংশ নেই';

  @override
  String hints(String text) {
    return 'ইঙ্গিত: $text';
  }

  @override
  String get testConversationPrompt => 'একটি কথোপকথন প্রম্পট পরীক্ষা করুন';

  @override
  String get prompt => 'প্রম্পট';

  @override
  String get result => 'ফলাফল:';

  @override
  String get compareTranscripts => 'ট্রান্সক্রিপ্টগুলি তুলনা করুন';

  @override
  String get notHelpful => 'সহায়ক নয়';

  @override
  String get exportTasksWithOneTap => 'এক ট্যাপে কাজগুলি রপ্তানি করুন!';

  @override
  String get inProgress => 'চলছে';

  @override
  String get photos => 'ছবি';

  @override
  String get rawData => 'কাঁচা ডেটা';

  @override
  String get content => 'বিষয়বস্তু';

  @override
  String get noSummary => 'কোনো সারাংশ নেই';

  @override
  String get updateOmiFirmware => 'Omi ফার্মওয়্যার আপডেট করুন';

  @override
  String get anErrorOccurredTryAgain => 'একটি ত্রুটি ঘটেছে। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get welcomeBackSimple => 'স্বাগতম ফিরে আসুন';

  @override
  String get addVocabularyDescription => 'এমন শব্দ যোগ করুন যা Omi ট্রান্সক্রিপশনের সময় স্বীকৃতি দেওয়া উচিত।';

  @override
  String get enterWordsCommaSeparated => 'শব্দ প্রবেশ করুন (কমা দ্বারা বিভক্ত)';

  @override
  String get whenToReceiveDailySummary => 'আপনার দৈনিক সারাংশ কখন পেতে হবে';

  @override
  String get checkingNextSevenDays => 'পরবর্তী ৭ দিন পরীক্ষা করা হচ্ছে';

  @override
  String failedToDeleteError(String error) {
    return 'মুছতে ব্যর্থ: $error';
  }

  @override
  String get developerApiKeys => 'ডেভেলপার API কী';

  @override
  String get noApiKeysCreateOne => 'কোনো API কী নেই। শুরু করতে একটি তৈরি করুন।';

  @override
  String get commandRequired => '⌘ প্রয়োজন';

  @override
  String get spaceKey => 'স্পেস';

  @override
  String loadMoreRemaining(String count) {
    return 'আরও লোড করুন ($count বাকি)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'শীর্ষ $percentile% ব্যবহারকারী';
  }

  @override
  String get wrappedMinutes => 'মিনিট';

  @override
  String get wrappedConversations => 'কথোপকথন';

  @override
  String get wrappedDaysActive => 'দিন সক্রিয়';

  @override
  String get wrappedYouTalkedAbout => 'আপনি কথা বলেছেন সম্পর্কে';

  @override
  String get wrappedActionItems => 'কাজ';

  @override
  String get wrappedTasksCreated => 'কাজ তৈরি';

  @override
  String get wrappedCompleted => 'সম্পন্ন';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% সমাপ্তির হার';
  }

  @override
  String get wrappedYourTopDays => 'আপনার শীর্ষ দিন';

  @override
  String get wrappedBestMoments => 'সেরা মুহূর্ত';

  @override
  String get wrappedMyBuddies => 'আমার বন্ধুরা';

  @override
  String get wrappedCouldntStopTalkingAbout => 'কথা বলা বন্ধ করতে পারেনি';

  @override
  String get wrappedShow => 'শো';

  @override
  String get wrappedMovie => 'চলচ্চিত্র';

  @override
  String get wrappedBook => 'বই';

  @override
  String get wrappedCelebrity => 'সেলিব্রিটি';

  @override
  String get wrappedFood => 'খাদ্য';

  @override
  String get wrappedMovieRecs => 'বন্ধুদের জন্য চলচ্চিত্র সুপারিশ';

  @override
  String get wrappedBiggest => 'সবচেয়ে বড়';

  @override
  String get wrappedStruggle => 'সংগ্রাম';

  @override
  String get wrappedButYouPushedThrough => 'কিন্তু আপনি এটির মধ্য দিয়ে চলেছেন 💪';

  @override
  String get wrappedWin => 'জয়';

  @override
  String get wrappedYouDidIt => 'আপনি এটি করেছেন! 🎉';

  @override
  String get wrappedTopPhrases => 'শীর্ষ ৫ বাক্য';

  @override
  String get wrappedMins => 'মিনিট';

  @override
  String get wrappedConvos => 'কথোপকথন';

  @override
  String get wrappedDays => 'দিন';

  @override
  String get wrappedMyBuddiesLabel => 'আমার বন্ধুরা';

  @override
  String get wrappedObsessionsLabel => 'আবেগ';

  @override
  String get wrappedStruggleLabel => 'সংগ্রাম';

  @override
  String get wrappedWinLabel => 'জয়';

  @override
  String get wrappedTopPhrasesLabel => 'শীর্ষ বাক্য';

  @override
  String get wrappedLetsHitRewind => 'আপনার পিছিয়ে চলুন';

  @override
  String get wrappedGenerateMyWrapped => 'আমার Wrapped তৈরি করুন';

  @override
  String get wrappedProcessingDefault => 'প্রক্রিয়াজনীকরণ…';

  @override
  String get wrappedCreatingYourStory => 'আপনার তৈরি করা হচ্ছে\n২০২৫ গল্প…';

  @override
  String get wrappedSomethingWentWrong => 'কিছু\nগলত হয়েছে';

  @override
  String get wrappedAnErrorOccurred => 'একটি ত্রুটি ঘটেছে';

  @override
  String get wrappedTryAgain => 'আবার চেষ্টা করুন';

  @override
  String get wrappedNoDataAvailable => 'কোনো ডেটা উপলব্ধ নেই';

  @override
  String get wrappedOmiLifeRecap => 'Omi জীবন পুনর্বিবৃতি';

  @override
  String get wrappedSwipeUpToBegin => 'শুরু করতে উপরে স্বাইপ করুন';

  @override
  String get wrappedShareText => 'আমার ২০২৫, Omi দ্বারা মনে রাখা ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'শেয়ার করতে ব্যর্থ। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get wrappedFailedToStartGeneration => 'প্রজন্ম শুরু করতে ব্যর্থ। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get wrappedStarting => 'শুরু করা হচ্ছে…';

  @override
  String get wrappedShare => 'শেয়ার করুন';

  @override
  String get wrappedShareYourWrapped => 'আপনার Wrapped শেয়ার করুন';

  @override
  String get wrappedMy2025 => 'আমার ২০২৫';

  @override
  String get wrappedRememberedByOmi => 'Omi দ্বারা মনে রাখা';

  @override
  String get wrappedMostFunDay => 'সবচেয়ে মজা';

  @override
  String get wrappedMostProductiveDay => 'সবচেয়ে উৎপাদনশীল';

  @override
  String get wrappedMostIntenseDay => 'সবচেয়ে তীব্র';

  @override
  String get wrappedFunniestMoment => 'সবচেয়ে মজার';

  @override
  String get wrappedMostCringeMoment => 'সবচেয়ে বিশ্রী';

  @override
  String get wrappedMinutesLabel => 'মিনিট';

  @override
  String get wrappedConversationsLabel => 'কথোপকথন';

  @override
  String get wrappedDaysActiveLabel => 'দিন সক্রিয়';

  @override
  String get wrappedTasksGenerated => 'কাজ তৈরি';

  @override
  String get wrappedTasksCompleted => 'কাজ সম্পন্ন';

  @override
  String get wrappedTopFivePhrases => 'শীর্ষ ৫ বাক্য';

  @override
  String get wrappedAGreatDay => 'একটি দুর্দান্ত দিন';

  @override
  String get wrappedGettingItDone => 'এটি করছি';

  @override
  String get wrappedAChallenge => 'একটি চ্যালেঞ্জ';

  @override
  String get wrappedAHilariousMoment => 'একটি হাস্যরস মুহূর্ত';

  @override
  String get wrappedThatAwkwardMoment => 'সেই বিশ্রী মুহূর্ত';

  @override
  String get wrappedYouHadFunnyMoments => 'আপনার এই বছর কিছু মজার মুহূর্ত ছিল!';

  @override
  String get wrappedWeveAllBeenThere => 'আমরা সবাই সেখানে ছিলাম!';

  @override
  String get wrappedFriend => 'বন্ধু';

  @override
  String get wrappedYourBuddy => 'আপনার বন্ধু!';

  @override
  String get wrappedNotMentioned => 'উল্লেখ করা হয়নি';

  @override
  String get wrappedTheHardPart => 'কঠিন অংশ';

  @override
  String get wrappedPersonalGrowth => 'ব্যক্তিগত বৃদ্ধি';

  @override
  String get wrappedFunDay => 'মজা';

  @override
  String get wrappedProductiveDay => 'উৎপাদনশীল';

  @override
  String get wrappedIntenseDay => 'তীব্র';

  @override
  String get wrappedFunnyMomentTitle => 'মজার মুহূর্ত';

  @override
  String get wrappedCringeMomentTitle => 'বিশ্রী মুহূর্ত';

  @override
  String get wrappedYouTalkedAboutBadge => 'আপনি কথা বলেছেন সম্পর্কে';

  @override
  String get wrappedCompletedLabel => 'সম্পন্ন';

  @override
  String get wrappedMyBuddiesCard => 'আমার বন্ধুরা';

  @override
  String get wrappedBuddiesLabel => 'বন্ধুরা';

  @override
  String get wrappedObsessionsLabelUpper => 'আবেগ';

  @override
  String get wrappedStruggleLabelUpper => 'সংগ্রাম';

  @override
  String get wrappedWinLabelUpper => 'জয়';

  @override
  String get wrappedTopPhrasesLabelUpper => 'শীর্ষ বাক্য';

  @override
  String get wrappedYourHeader => 'আপনার';

  @override
  String get wrappedTopDaysHeader => 'শীর্ষ দিন';

  @override
  String get wrappedYourTopDaysBadge => 'আপনার শীর্ষ দিন';

  @override
  String get wrappedBestHeader => 'সেরা';

  @override
  String get wrappedMomentsHeader => 'মুহূর্ত';

  @override
  String get wrappedBestMomentsBadge => 'সেরা মুহূর্ত';

  @override
  String get wrappedBiggestHeader => 'সবচেয়ে বড়';

  @override
  String get wrappedStruggleHeader => 'সংগ্রাম';

  @override
  String get wrappedWinHeader => 'জয়';

  @override
  String get wrappedButYouPushedThroughEmoji => 'কিন্তু আপনি এটির মধ্য দিয়ে চলেছেন 💪';

  @override
  String get wrappedYouDidItEmoji => 'আপনি এটি করেছেন! 🎉';

  @override
  String get wrappedHours => 'ঘন্টা';

  @override
  String get wrappedActions => 'পদক্ষেপ';

  @override
  String get multipleSpeakersDetected => 'একাধিক স্পিকার সনাক্ত করা হয়েছে';

  @override
  String get multipleSpeakersDescription =>
      'মনে হয় রেকর্ডিংয়ে একাধিক স্পিকার রয়েছে। দয়া করে নিশ্চিত করুন যে আপনি একটি শান্ত জায়গায় আছেন এবং আবার চেষ্টা করুন।';

  @override
  String get invalidRecordingDetected => 'অবৈধ রেকর্ডিং সনাক্ত করা হয়েছে';

  @override
  String get notEnoughSpeechDescription =>
      'পর্যাপ্ত বক্তৃতা সনাক্ত করা হয়নি। দয়া করে আরও কথা বলুন এবং আবার চেষ্টা করুন।';

  @override
  String get speechDurationDescription => 'নিশ্চিত করুন যে আপনি অন্তত ৫ সেকেন্ড এবং ৯০ সেকেন্ডের বেশি কথা বলছেন না।';

  @override
  String get connectionLostDescription =>
      'সংযোগ বাধাগ্রস্ত হয়েছে। আপনার ইন্টারনেট সংযোগ পরীক্ষা করুন এবং আবার চেষ্টা করুন।';

  @override
  String get howToTakeGoodSample => 'একটি ভাল স্যাম্পল কীভাবে নিতে হয়?';

  @override
  String get goodSampleInstructions =>
      '১. নিশ্চিত করুন যে আপনি একটি শান্ত জায়গায় আছেন।\n২. স্পষ্টভাবে এবং স্বাভাবিকভাবে কথা বলুন।\n३. আপনার ডিভাইস আপনার গলায় প্রাকৃতিক অবস্থানে আছে তা নিশ্চিত করুন।\n\nএটি তৈরি করার পর, আপনি যেকোনো সময় এটি উন্নত করতে বা আবার করতে পারেন।';

  @override
  String get noDeviceConnectedUseMic => 'কোন ডিভাইস সংযুক্ত নেই। ফোন মাইক্রোফোন ব্যবহার করা হবে।';

  @override
  String get doItAgain => 'আবার করুন';

  @override
  String get listenToSpeechProfile => 'আমার স্পিচ প্রোফাইল শুনুন ➡️';

  @override
  String get recognizingOthers => 'অন্যদের চিনছি 👀';

  @override
  String get keepGoingGreat => 'চলতে থাকুন, আপনি দুর্দান্ত করছেন';

  @override
  String get somethingWentWrongTryAgain => 'কিছু ভুল হয়েছে! পরে আবার চেষ্টা করুন।';

  @override
  String get uploadingVoiceProfile => 'আপনার ভয়েস প্রোফাইল আপলোড করা হচ্ছে….';

  @override
  String get memorizingYourVoice => 'আপনার কণ্ঠস্বর মনে রাখা হচ্ছে…';

  @override
  String get personalizingExperience => 'আপনার অভিজ্ঞতা ব্যক্তিগতকৃত করা হচ্ছে…';

  @override
  String get keepSpeakingUntil100 => '১০০% পর্যন্ত কথা বলতে থাকুন।';

  @override
  String get greatJobAlmostThere => 'দুর্দান্ত কাজ, আপনি প্রায় সেখানে পৌঁছেছেন';

  @override
  String get soCloseJustLittleMore => 'এত কাছাকাছি, একটু আরও';

  @override
  String get notificationFrequency => 'বিজ্ঞপ্তি ফ্রিকোয়েন্সি';

  @override
  String get controlNotificationFrequency => 'Omi কতবার সক্রিয় বিজ্ঞপ্তি পাঠায় তা নিয়ন্ত্রণ করুন।';

  @override
  String get yourScore => 'আপনার স্কোর';

  @override
  String get dailyScoreBreakdown => 'দৈনিক স্কোর বিভাজন';

  @override
  String get todaysScore => 'আজকের স্কোর';

  @override
  String get tasksCompleted => 'সম্পন্ন কাজ';

  @override
  String get completionRate => 'সম্পূর্ণতার হার';

  @override
  String get howItWorks => 'এটি কীভাবে কাজ করে';

  @override
  String get dailyScoreExplanation =>
      'আপনার দৈনিক স্কোর কাজ সম্পূর্ণতার উপর ভিত্তি করে। আপনার স্কোর উন্নত করতে আপনার কাজগুলি সম্পূর্ণ করুন!';

  @override
  String get notificationFrequencyDescription => 'Omi কতবার সক্রিয় বিজ্ঞপ্তি এবং অনুস্মারক পাঠায় তা নিয়ন্ত্রণ করুন।';

  @override
  String get sliderOff => 'বন্ধ';

  @override
  String get sliderMax => 'সর্বোচ্চ';

  @override
  String summaryGeneratedFor(String date) {
    return '$date এর জন্য সারসংক্ষেপ তৈরি করা হয়েছে';
  }

  @override
  String get failedToGenerateSummary => 'সারসংক্ষেপ তৈরি করতে ব্যর্থ। সেই দিনের জন্য কথোপকথন আছে কিনা তা নিশ্চিত করুন।';

  @override
  String get recap => 'পুনরালোচনা';

  @override
  String deleteQuoted(String name) {
    return '\"$name\" মুছুন';
  }

  @override
  String moveConversationsTo(int count) {
    return '$count কথোপকথন এতে নিয়ে যান:';
  }

  @override
  String get noFolder => 'কোন ফোল্ডার নেই';

  @override
  String get removeFromAllFolders => 'সমস্ত ফোল্ডার থেকে সরান';

  @override
  String get searchAppsPlaceholder => '১৫০০+ অ্যাপ খুঁজুন';

  @override
  String get filters => 'ফিল্টার';

  @override
  String get frequencyOff => 'বন্ধ';

  @override
  String get frequencyMinimal => 'ন্যূনতম';

  @override
  String get frequencyLow => 'কম';

  @override
  String get frequencyBalanced => 'ভারসাম্যপূর্ণ';

  @override
  String get frequencyHigh => 'উচ্চ';

  @override
  String get frequencyMaximum => 'সর্বোচ্চ';

  @override
  String get frequencyDescOff => 'কোন সক্রিয় বিজ্ঞপ্তি নেই';

  @override
  String get frequencyDescMinimal => 'শুধু জরুরি বিষয়, দিনে প্রায় 1–3টি';

  @override
  String get frequencyDescLow => 'শুধু গুরুত্বপূর্ণ বিষয়, দিনে প্রায় 3–5টি';

  @override
  String get frequencyDescBalanced => 'দরকারি পরামর্শ, দিনে প্রায় 5–8টি';

  @override
  String get frequencyDescHigh => 'আরও পরামর্শ, দিনে প্রায় 6–9টি';

  @override
  String get frequencyDescMaximum => 'প্রতিটি দরকারি সংযোগ, দিনে সর্বোচ্চ 9টি';

  @override
  String get clearChatQuestion => 'চ্যাট সাফ করুন?';

  @override
  String get syncingMessages => 'সার্ভারের সাথে বার্তা সিঙ্ক করা হচ্ছে…';

  @override
  String get chatAppsTitle => 'চ্যাট অ্যাপ';

  @override
  String get selectApp => 'অ্যাপ নির্বাচন করুন';

  @override
  String get noChatAppsEnabled => 'কোন চ্যাট অ্যাপ সক্ষম নেই।\n\"অ্যাপ সক্ষম করুন\" ট্যাপ করুন কিছু যোগ করতে।';

  @override
  String get disable => 'অক্ষম করুন';

  @override
  String get photoLibrary => 'ফটো লাইব্রেরি';

  @override
  String get chooseFile => 'ফাইল নির্বাচন করুন';

  @override
  String get connectAiAssistantsToYourData => 'AI সহায়কদের আপনার ডেটার সাথে সংযুক্ত করুন';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'হোমপেজে আপনার ব্যক্তিগত লক্ষ্য ট্র্যাক করুন';

  @override
  String get deleteRecording => 'রেকর্ডিং মুছুন';

  @override
  String get thisCannotBeUndone => 'এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';

  @override
  String get sdCard => 'SD কার্ড';

  @override
  String get fromSd => 'SD থেকে';

  @override
  String get limitless => 'সীমাহীন';

  @override
  String get syncingStatus => 'সিঙ্ক করা হচ্ছে';

  @override
  String get failedStatus => 'ব্যর্থ';

  @override
  String etaLabel(String time) {
    return 'ETA: $time';
  }

  @override
  String get phone => 'ফোন';

  @override
  String get cancelSync => 'সিঙ্ক বাতিল করুন';

  @override
  String get cancelSyncMessage => 'ইতিমধ্যে ডাউনলোড করা ডেটা সংরক্ষণ করা হবে। আপনি পরে পুনরায় শুরু করতে পারেন।';

  @override
  String get syncCancelled => 'সিঙ্ক বাতিল করা হয়েছে';

  @override
  String get deleteProcessedFiles => 'প্রক্রিয়াজাত ফাইল মুছুন';

  @override
  String get processedFilesDeleted => 'প্রক্রিয়াজাত ফাইল মুছে দেওয়া হয়েছে';

  @override
  String get deviceNotResponding => 'ডিভাইস সাড়া দেয় না। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get sdCardProcessing => 'SD কার্ড প্রক্রিয়াকরণ';

  @override
  String sdCardProcessingMessage(int count) {
    return '$count রেকর্ডিং প্রক্রিয়া করা হচ্ছে। ফাইলগুলি তারপর SD কার্ড থেকে সরানো হবে।';
  }

  @override
  String get process => 'প্রক্রিয়া';

  @override
  String get processingFailed => 'প্রক্রিয়াকরণ ব্যর্থ';

  @override
  String get downloadingFromSdCard => 'SD কার্ড থেকে ডাউনলোড করা হচ্ছে';

  @override
  String conversationsCreated(int count) {
    return '$count কথোপকথন তৈরি করা হয়েছে';
  }

  @override
  String get internetRequired => 'ইন্টারনেট প্রয়োজন';

  @override
  String get processAudio => 'অডিও প্রক্রিয়া করুন';

  @override
  String get start => 'শুরু করুন';

  @override
  String get noRecordings => 'কোন রেকর্ডিং নেই';

  @override
  String get audioFromOmiWillAppearHere => 'আপনার Omi ডিভাইসের অডিও এখানে প্রদর্শিত হবে';

  @override
  String get deleteProcessed => 'প্রক্রিয়াজাত মুছুন';

  @override
  String get tryDifferentFilter => 'একটি ভিন্ন ফিল্টার চেষ্টা করুন';

  @override
  String get recordings => 'রেকর্ডিং';

  @override
  String get enableRemindersAccess => 'Apple Reminders ব্যবহার করতে সেটিংসে Reminders অ্যাক্সেস সক্ষম করুন';

  @override
  String todayAtTime(String time) {
    return 'আজ $time-এ';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'গতকাল $time-এ';
  }

  @override
  String get lessThanAMinute => 'এক মিনিটের কম';

  @override
  String estimatedMinutes(int count) {
    return '~$count মিনিট';
  }

  @override
  String estimatedHours(int count) {
    return '~$count ঘন্টা';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'অনুমানিত: $time অবশিষ্ট';
  }

  @override
  String get summarizingConversation => 'কথোপকথন সংক্ষেপ করা হচ্ছে…\nএটি কয়েক সেকেন্ড সময় নিতে পারে';

  @override
  String get resummarizingConversation => 'কথোপকথন পুনরায় সংক্ষেপ করা হচ্ছে…\nএটি কয়েক সেকেন্ড সময় নিতে পারে';

  @override
  String get nothingInterestingRetry => 'কিছুই আকর্ষণীয় পাওয়া যায়নি,\nআবার চেষ্টা করতে চান?';

  @override
  String get noSummaryForConversation => 'এই কথোপকথনের জন্য\nকোন সারসংক্ষেপ উপলব্ধ নেই।';

  @override
  String get unknownLocation => 'অজানা অবস্থান';

  @override
  String get couldNotLoadMap => 'মানচিত্র লোড করা যায় না';

  @override
  String get triggerConversationIntegration => 'ট্রিগার কথোপকথন তৈরি ইন্টিগ্রেশন';

  @override
  String get webhookUrlNotSet => 'Webhook URL সেট করা হয়নি';

  @override
  String get setWebhookUrlInSettings => 'এই বৈশিষ্ট্য ব্যবহার করতে ডেভেলপার সেটিংসে Webhook URL সেট করুন।';

  @override
  String get sendWebUrl => 'ওয়েব ইউআরএল পাঠান';

  @override
  String get sendTranscript => 'ট্রান্সক্রিপ্ট পাঠান';

  @override
  String get sendSummary => 'সারসংক্ষেপ পাঠান';

  @override
  String get debugModeDetected => 'ডিবাগ মোড সনাক্ত করা হয়েছে';

  @override
  String get performanceReduced => 'কর্মক্ষমতা ৫-১০ গুণ হ্রাস। রিলিজ মোড ব্যবহার করুন।';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'স্বয়ংক্রিয় বন্ধ $secondsসে-তে';
  }

  @override
  String get modelRequired => 'মডেল প্রয়োজন';

  @override
  String get downloadWhisperModel => 'সংরক্ষণ করার আগে একটি Whisper মডেল ডাউনলোড করুন।';

  @override
  String get deviceNotCompatible => 'ডিভাইস সামঞ্জস্যপূর্ণ নয়';

  @override
  String get deviceRequirements => 'আপনার ডিভাইস অন-ডিভাইস ট্রান্সক্রিপশনের জন্য প্রয়োজনীয়তা পূরণ করে না।';

  @override
  String get willLikelyCrash => 'এটি সক্ষম করলে অ্যাপটি সম্ভবত ক্র্যাশ হবে বা ফ্রিজ করবে।';

  @override
  String get transcriptionSlowerLessAccurate => 'ট্রান্সক্রিপশন উল্লেখযোগ্যভাবে ধীর এবং কম নির্ভুল হবে।';

  @override
  String get proceedAnyway => 'তবুও এগিয়ে যান';

  @override
  String get olderDeviceDetected => 'পুরানো ডিভাইস সনাক্ত করা হয়েছে';

  @override
  String get onDeviceSlower => 'এই ডিভাইসে অন-ডিভাইস ট্রান্সক্রিপশন ধীর হতে পারে।';

  @override
  String get batteryUsageHigher => 'ব্যাটারি ব্যবহার ক্লাউড ট্রান্সক্রিপশনের চেয়ে বেশি হবে।';

  @override
  String get considerOmiCloud => 'ভাল কর্মক্ষমতার জন্য Omi ক্লাউড ব্যবহার বিবেচনা করুন।';

  @override
  String get highResourceUsage => 'উচ্চ সম্পদ ব্যবহার';

  @override
  String get onDeviceIntensive => 'অন-ডিভাইস ট্রান্সক্রিপশন গণনা করার জন্য তীব্র।';

  @override
  String get batteryDrainIncrease => 'ব্যাটারি ড্রেইন উল্লেখযোগ্যভাবে বৃদ্ধি পাবে।';

  @override
  String get deviceMayWarmUp => 'বর্ধিত ব্যবহারের সময় ডিভাইস উষ্ণ হতে পারে।';

  @override
  String get speedAccuracyLower => 'গতি এবং নির্ভুলতা ক্লাউড মডেলের চেয়ে কম হতে পারে।';

  @override
  String get cloudProvider => 'ক্লাউড প্রদানকারী';

  @override
  String get viewUsage => 'ব্যবহার দেখুন';

  @override
  String get localProcessingInfo =>
      'অডিও স্থানীয়ভাবে প্রক্রিয়া করা হয়। অফলাইনে কাজ করে, আরও ব্যক্তিগত, কিন্তু আরও ব্যাটারি ব্যবহার করে।';

  @override
  String get model => 'মডেল';

  @override
  String get performanceWarning => 'কর্মক্ষমতা সতর্কতা';

  @override
  String get largeModelWarning =>
      'এই মডেল বড় এবং মোবাইল ডিভাইসে অ্যাপটি ক্র্যাশ করতে বা খুবই ধীরে চলতে পারে।\n\n\"ছোট\" বা \"বেস\" সুপারিশ করা হয়।';

  @override
  String get usingNativeIosSpeech => 'নেটিভ iOS স্পিচ রিকগনিশন ব্যবহার করা হচ্ছে';

  @override
  String get noModelDownloadRequired =>
      'আপনার ডিভাইসের নেটিভ স্পিচ ইঞ্জিন ব্যবহার করা হবে। কোন মডেল ডাউনলোড প্রয়োজন নেই।';

  @override
  String get modelReady => 'মডেল প্রস্তুত';

  @override
  String get redownload => 'পুনরায় ডাউনলোড করুন';

  @override
  String get doNotCloseApp => 'দয়া করে অ্যাপ বন্ধ করবেন না।';

  @override
  String get downloading => 'ডাউনলোড করা হচ্ছে…';

  @override
  String get downloadModel => 'মডেল ডাউনলোড করুন';

  @override
  String estimatedSize(String size) {
    return 'অনুমানিত আকার: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'উপলব্ধ স্থান: $space';
  }

  @override
  String get notEnoughSpace => 'সতর্কতা: যথেষ্ট স্থান নেই!';

  @override
  String get download => 'ডাউনলোড';

  @override
  String downloadError(String error) {
    return 'ডাউনলোড ত্রুটি: $error';
  }

  @override
  String get cancelled => 'বাতিল করা হয়েছে';

  @override
  String get deviceNotCompatibleTitle => 'ডিভাইস সামঞ্জস্যপূর্ণ নয়';

  @override
  String get deviceNotMeetRequirements => 'আপনার ডিভাইস অন-ডিভাইস ট্রান্সক্রিপশনের জন্য প্রয়োজনীয়তা পূরণ করে না।';

  @override
  String get transcriptionSlowerOnDevice => 'এই ডিভাইসে অন-ডিভাইস ট্রান্সক্রিপশন ধীর হতে পারে।';

  @override
  String get computationallyIntensive => 'অন-ডিভাইস ট্রান্সক্রিপশন গণনা করার জন্য তীব্র।';

  @override
  String get batteryDrainSignificantly => 'ব্যাটারি ড্রেইন উল্লেখযোগ্যভাবে বৃদ্ধি পাবে।';

  @override
  String get audioProcessedLocally =>
      'অডিও স্থানীয়ভাবে প্রক্রিয়া করা হয়। অফলাইনে কাজ করে, আরও ব্যক্তিগত, কিন্তু আরও ব্যাটারি ব্যবহার করে।';

  @override
  String get languageLabel => 'ভাষা';

  @override
  String get modelLabel => 'মডেল';

  @override
  String get modelTooLargeWarning =>
      'এই মডেল বড় এবং মোবাইল ডিভাইসে অ্যাপটি ক্র্যাশ করতে বা খুবই ধীরে চলতে পারে।\n\n\"ছোট\" বা \"বেস\" সুপারিশ করা হয়।';

  @override
  String get nativeEngineNoDownload =>
      'আপনার ডিভাইসের নেটিভ স্পিচ ইঞ্জিন ব্যবহার করা হবে। কোন মডেল ডাউনলোড প্রয়োজন নেই।';

  @override
  String modelReadyWithName(String model) {
    return 'মডেল প্রস্তুত ($model)';
  }

  @override
  String get reDownload => 'পুনরায় ডাউনলোড করুন';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return '$model ডাউনলোড করা হচ্ছে: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return '$model প্রস্তুত করা হচ্ছে…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'ডাউনলোড ত্রুটি: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'অনুমানিত আকার: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'উপলব্ধ স্থান: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Omi-এর লাইভ ট্রান্সক্রিপশন রিয়েল-টাইম কথোপকথনের জন্য তৈরি এবং কে কী বলেছে তা চিহ্নিত করে।';

  @override
  String get reset => 'রিসেট';

  @override
  String get useTemplateFrom => 'এ থেকে টেমপ্লেট ব্যবহার করুন';

  @override
  String get selectProviderTemplate => 'একটি প্রদানকারী টেমপ্লেট নির্বাচন করুন…';

  @override
  String get quicklyPopulateResponse => 'পরিচিত প্রদানকারীর প্রতিক্রিয়া ফরম্যাটের সাথে দ্রুত পূরণ করুন';

  @override
  String get quicklyPopulateRequest => 'পরিচিত প্রদানকারীর অনুরোধ ফরম্যাটের সাথে দ্রুত পূরণ করুন';

  @override
  String get invalidJsonError => 'অবৈধ JSON';

  @override
  String downloadModelWithName(String model) {
    return 'মডেল ডাউনলোড করুন ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'মডেল: $model';
  }

  @override
  String get device => 'ডিভাইস';

  @override
  String get chatAssistantsTitle => 'চ্যাট সহায়ক';

  @override
  String get permissionReadConversations => 'কথোপকথন পড়ুন';

  @override
  String get permissionReadMemories => 'স্মৃতি পড়ুন';

  @override
  String get permissionReadTasks => 'কাজ পড়ুন';

  @override
  String get permissionCreateConversations => 'কথোপকথন তৈরি করুন';

  @override
  String get permissionCreateMemories => 'স্মৃতি তৈরি করুন';

  @override
  String get permissionTypeAccess => 'অ্যাক্সেস';

  @override
  String get permissionTypeCreate => 'তৈরি';

  @override
  String get permissionTypeTrigger => 'ট্রিগার';

  @override
  String get permissionDescReadConversations => 'এই অ্যাপ আপনার কথোপকথন অ্যাক্সেস করতে পারে।';

  @override
  String get permissionDescReadMemories => 'এই অ্যাপ আপনার স্মৃতি অ্যাক্সেস করতে পারে।';

  @override
  String get permissionDescReadTasks => 'এই অ্যাপ আপনার কাজ অ্যাক্সেস করতে পারে।';

  @override
  String get permissionDescCreateConversations => 'এই অ্যাপ নতুন কথোপকথন তৈরি করতে পারে।';

  @override
  String get permissionDescCreateMemories => 'এই অ্যাপ নতুন স্মৃতি তৈরি করতে পারে।';

  @override
  String get realtimeListening => 'রিয়েল-টাইম শোনা';

  @override
  String get setupCompleted => 'সম্পন্ন';

  @override
  String get pleaseSelectRating => 'একটি রেটিং নির্বাচন করুন';

  @override
  String get writeReviewOptional => 'একটি পর্যালোচনা লিখুন (ঐচ্ছিক)';

  @override
  String get setupQuestionsIntro => 'কয়েকটি প্রশ্নের উত্তর দিয়ে Omi উন্নত করতে সাহায্য করুন। 🫶 💜';

  @override
  String get setupQuestionProfession => '१. আপনি কী করেন?';

  @override
  String get setupQuestionUsage => '२. আপনি আপনার Omi কোথায় ব্যবহার করার পরিকল্পনা করছেন?';

  @override
  String get setupQuestionAge => '३. আপনার বয়স পরিসীমা কী?';

  @override
  String get setupAnswerAllQuestions => 'আপনি এখনো সব প্রশ্নের উত্তর দেননি! 🥺';

  @override
  String get setupSkipHelp => 'এড়িয়ে যান, আমি সাহায্য করতে চাই না :C';

  @override
  String get professionEntrepreneur => 'উদ্যোক্তা';

  @override
  String get professionSoftwareEngineer => 'সফটওয়্যার ইঞ্জিনিয়ার';

  @override
  String get professionProductManager => 'পণ্য ম্যানেজার';

  @override
  String get professionExecutive => 'নির্বাহী';

  @override
  String get professionSales => 'বিক্রয়';

  @override
  String get professionStudent => 'শিক্ষার্থী';

  @override
  String get usageAtWork => 'কাজে';

  @override
  String get usageIrlEvents => 'আইআরএল ইভেন্ট';

  @override
  String get usageOnline => 'অনলাইনে';

  @override
  String get usageSocialSettings => 'সামাজিক পরিবেশে';

  @override
  String get usageEverywhere => 'সর্বত্র';

  @override
  String get customBackendUrlTitle => 'কাস্টম ব্যাকএন্ড URL';

  @override
  String get backendUrlLabel => 'ব্যাকএন্ড URL';

  @override
  String get saveUrlButton => 'URL সংরক্ষণ করুন';

  @override
  String get enterBackendUrlError => 'দয়া করে ব্যাকএন্ড URL প্রবেশ করুন';

  @override
  String get urlMustEndWithSlashError => 'URL \"/\" দিয়ে শেষ হতে হবে';

  @override
  String get invalidUrlError => 'দয়া করে একটি বৈধ URL প্রবেশ করুন';

  @override
  String get backendUrlSavedSuccess => 'ব্যাকএন্ড URL সফলভাবে সংরক্ষিত!';

  @override
  String get signInTitle => 'সাইন ইন করুন';

  @override
  String get signInButton => 'সাইন ইন করুন';

  @override
  String get enterEmailError => 'দয়া করে আপনার ইমেল প্রবেশ করুন';

  @override
  String get invalidEmailError => 'দয়া করে একটি বৈধ ইমেল প্রবেশ করুন';

  @override
  String get enterPasswordError => 'দয়া করে আপনার পাসওয়ার্ড প্রবেশ করুন';

  @override
  String get passwordMinLengthError => 'পাসওয়ার্ড কমপক্ষে ৮ অক্ষর লম্বা হতে হবে';

  @override
  String get signInSuccess => 'সাইন ইন সফল!';

  @override
  String get alreadyHaveAccountLogin => 'ইতিমধ্যে একটি অ্যাকাউন্ট আছে? লগ ইন করুন';

  @override
  String get emailLabel => 'ইমেল';

  @override
  String get passwordLabel => 'পাসওয়ার্ড';

  @override
  String get createAccountTitle => 'অ্যাকাউন্ট তৈরি করুন';

  @override
  String get nameLabel => 'নাম';

  @override
  String get repeatPasswordLabel => 'পাসওয়ার্ড পুনরাবৃত্তি করুন';

  @override
  String get signUpButton => 'সাইন আপ করুন';

  @override
  String get enterNameError => 'দয়া করে আপনার নাম প্রবেশ করুন';

  @override
  String get passwordsDoNotMatch => 'পাসওয়ার্ড মিলে না';

  @override
  String get signUpSuccess => 'সাইন আপ সফল!';

  @override
  String get loadingKnowledgeGraph => 'জ্ঞান গ্রাফ লোড করা হচ্ছে…';

  @override
  String get noKnowledgeGraphYet => 'এখনো কোন জ্ঞান গ্রাফ নেই';

  @override
  String get buildingKnowledgeGraphFromMemories => 'স্মৃতি থেকে আপনার জ্ঞান গ্রাফ তৈরি করা হচ্ছে…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'আপনার জ্ঞান গ্রাফ স্বয়ংক্রিয়ভাবে তৈরি হবে যখন আপনি নতুন স্মৃতি তৈরি করবেন।';

  @override
  String get buildGraphButton => 'গ্রাফ তৈরি করুন';

  @override
  String get checkOutMyMemoryGraph => 'আমার স্মৃতি গ্রাফ দেখুন!';

  @override
  String get getButton => 'পান';

  @override
  String openingApp(String appName) {
    return '$appName খোলা হচ্ছে…';
  }

  @override
  String get writeSomething => 'কিছু লিখুন';

  @override
  String get submitReply => 'উত্তর জমা দিন';

  @override
  String get editYourReply => 'আপনার উত্তর সম্পাদনা করুন';

  @override
  String get replyToReview => 'পর্যালোচনার উত্তর দিন';

  @override
  String get rateAndReviewThisApp => 'এই অ্যাপ রেট এবং পর্যালোচনা করুন';

  @override
  String get noChangesInReview => 'পর্যালোচনায় কোন পরিবর্তন নেই আপডেট করার জন্য।';

  @override
  String get cantRateWithoutInternet => 'ইন্টারনেট সংযোগ ছাড়া অ্যাপ রেট করা যায় না।';

  @override
  String get appAnalytics => 'অ্যাপ বিশ্লেষণ';

  @override
  String get learnMoreLink => 'আরও জানুন';

  @override
  String get moneyEarned => 'অর্থ অর্জিত';

  @override
  String get writeYourReply => 'আপনার উত্তর লিখুন…';

  @override
  String get replySentSuccessfully => 'উত্তর সফলভাবে পাঠানো হয়েছে';

  @override
  String failedToSendReply(String error) {
    return 'উত্তর পাঠাতে ব্যর্থ: $error';
  }

  @override
  String get send => 'পাঠান';

  @override
  String starFilter(int count) {
    return '$count তারকা';
  }

  @override
  String get noReviewsFound => 'কোন পর্যালোচনা পাওয়া যায়নি';

  @override
  String get editReply => 'উত্তর সম্পাদনা করুন';

  @override
  String get reply => 'উত্তর';

  @override
  String starFilterLabel(int count) {
    return '$count তারকা';
  }

  @override
  String get sharePublicLink => 'জনসাধারণ লিংক শেয়ার করুন';

  @override
  String get connectedKnowledgeData => 'সংযুক্ত জ্ঞান ডেটা';

  @override
  String get enterName => 'নাম প্রবেশ করুন';

  @override
  String get goal => 'লক্ষ্য';

  @override
  String get tapToTrackThisGoal => 'এই লক্ষ্য ট্র্যাক করতে ট্যাপ করুন';

  @override
  String get tapToSetAGoal => 'একটি লক্ষ্য সেট করতে ট্যাপ করুন';

  @override
  String get processedConversations => 'প্রক্রিয়াজাত কথোপকথন';

  @override
  String get updatedConversations => 'আপডেট করা কথোপকথন';

  @override
  String get newConversations => 'নতুন কথোপকথন';

  @override
  String get summaryTemplate => 'সারসংক্ষেপ টেমপ্লেট';

  @override
  String get suggestedTemplates => 'প্রস্তাবিত টেমপ্লেট';

  @override
  String get otherTemplates => 'অন্যান্য টেমপ্লেট';

  @override
  String get availableTemplates => 'উপলব্ধ টেমপ্লেট';

  @override
  String get getCreative => 'সৃজনশীল হন';

  @override
  String get defaultLabel => 'ডিফল্ট';

  @override
  String get lastUsedLabel => 'সর্বশেষ ব্যবহৃত';

  @override
  String get setDefaultApp => 'ডিফল্ট অ্যাপ সেট করুন';

  @override
  String setDefaultAppContent(String appName) {
    return '$appName কে আপনার ডিফল্ট সারসংক্ষেপ অ্যাপ হিসাবে সেট করুন?\n\nএই অ্যাপ সমস্ত ভবিষ্যত কথোপকথন সারসংক্ষেপের জন্য স্বয়ংক্রিয়ভাবে ব্যবহার করা হবে।';
  }

  @override
  String get setDefaultButton => 'ডিফল্ট সেট করুন';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName ডিফল্ট সারসংক্ষেপ অ্যাপ হিসাবে সেট করা হয়েছে';
  }

  @override
  String get createCustomTemplate => 'কাস্টম টেমপ্লেট তৈরি করুন';

  @override
  String get allTemplates => 'সমস্ত টেমপ্লেট';

  @override
  String failedToInstallApp(String appName) {
    return '$appName ইনস্টল করতে ব্যর্থ। দয়া করে আবার চেষ্টা করুন।';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return '$appName ইনস্টল করতে ত্রুটি: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'স্পিকার $speakerId ট্যাগ করুন';
  }

  @override
  String get personNameAlreadyExists => 'এই নামের একজন ব্যক্তি ইতিমধ্যে বিদ্যমান।';

  @override
  String get selectYouFromList => 'নিজেকে ট্যাগ করতে, দয়া করে তালিকা থেকে \"আপনি\" নির্বাচন করুন।';

  @override
  String get enterPersonsName => 'ব্যক্তির নাম প্রবেশ করুন';

  @override
  String get addPerson => 'ব্যক্তি যোগ করুন';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'এই স্পিকারের অন্যান্য অংশ ট্যাগ করুন ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'অন্যান্য অংশ ট্যাগ করুন';

  @override
  String get managePeople => 'মানুষ পরিচালনা করুন';

  @override
  String get shareViaSms => 'SMS এর মাধ্যমে শেয়ার করুন';

  @override
  String get selectContactsToShareSummary => 'আপনার কথোপকথন সারসংক্ষেপ শেয়ার করতে যোগাযোগ নির্বাচন করুন';

  @override
  String get searchContactsHint => 'যোগাযোগ খুঁজুন';

  @override
  String contactsSelectedCount(int count) {
    return '$count নির্বাচিত';
  }

  @override
  String get clearAllSelection => 'সব সাফ করুন';

  @override
  String get selectContactsToShare => 'শেয়ার করতে যোগাযোগ নির্বাচন করুন';

  @override
  String shareWithContactCount(int count) {
    return '$count যোগাযোগের সাথে শেয়ার করুন';
  }

  @override
  String shareWithContactsCount(int count) {
    return '$count যোগাযোগের সাথে শেয়ার করুন';
  }

  @override
  String get contactsPermissionRequired => 'যোগাযোগ অনুমতি প্রয়োজন';

  @override
  String get contactsPermissionRequiredForSms => 'SMS এর মাধ্যমে শেয়ার করার জন্য যোগাযোগ অনুমতি প্রয়োজন';

  @override
  String get grantContactsPermissionForSms => 'SMS এর মাধ্যমে শেয়ার করার জন্য দয়া করে যোগাযোগ অনুমতি দিন';

  @override
  String get noContactsWithPhoneNumbers => 'ফোন নম্বর সহ কোন যোগাযোগ পাওয়া যায়নি';

  @override
  String get noContactsMatchSearch => 'আপনার অনুসন্ধানের সাথে কোন যোগাযোগ মেলে না';

  @override
  String get failedToLoadContacts => 'যোগাযোগ লোড করতে ব্যর্থ';

  @override
  String get failedToPrepareConversationForSharing =>
      'শেয়ারিংয়ের জন্য কথোপকথন প্রস্তুত করতে ব্যর্থ। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get couldNotOpenSmsApp => 'SMS অ্যাপ খুলতে পারেনি। দয়া করে আবার চেষ্টা করুন।';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'এখানে আমরা যা আলোচনা করেছি তা: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item ক্লিপবোর্ডে কপি করা হয়েছে';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return '$deviceName এর সাথে সংযুক্ত হচ্ছে';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return '$deviceName এর সাথে সংযুক্ত করুন';
  }

  @override
  String get recordingDetails => 'রেকর্ডিং বিস্তারিত';

  @override
  String get storageLocationSdCard => 'SD কার্ড';

  @override
  String get storageLocationLimitlessPendant => 'সীমাহীন পেন্ডেন্ট';

  @override
  String get storageLocationPhone => 'ফোন';

  @override
  String get storageLocationPhoneMemory => 'ফোন (মেমরি)';

  @override
  String storedOnDevice(String deviceName) {
    return '$deviceName এ সংরক্ষিত';
  }

  @override
  String get transferring => 'স্থানান্তর করা হচ্ছে…';

  @override
  String get transferRequired => 'স্থানান্তর প্রয়োজন';

  @override
  String get downloadingAudioFromSdCard => 'আপনার ডিভাইসের SD কার্ড থেকে অডিও ডাউনলোড করা হচ্ছে';

  @override
  String get transferRequiredDescription =>
      'এই রেকর্ডিং আপনার ডিভাইসের SD কার্ডে সংরক্ষিত। এটি প্লে বা শেয়ার করতে আপনার ফোনে স্থানান্তর করুন।';

  @override
  String get cancelTransfer => 'স্থানান্তর বাতিল করুন';

  @override
  String get transferToPhone => 'ফোনে স্থানান্তর করুন';

  @override
  String get privateAndSecureOnDevice => 'এই ফোনে সংরক্ষিত';

  @override
  String get recordingInfo => 'রেকর্ডিং তথ্য';

  @override
  String get transferInProgress => 'ট্রান্সফার চলছে…';

  @override
  String get shareRecording => 'রেকর্ডিং শেয়ার করুন';

  @override
  String get deleteRecordingConfirmation => 'এটি পূর্বাবস্থায় ফিরিয়ে আনা যায় না।';

  @override
  String get recordingIdLabel => 'রেকর্ডিং আইডি';

  @override
  String get dateTimeLabel => 'তারিখ ও সময়';

  @override
  String get durationLabel => 'দৈর্ঘ্য';

  @override
  String get audioFormatLabel => 'অডিও ফর্ম্যাট';

  @override
  String get storageLocationLabel => 'সংরক্ষণ স্থান';

  @override
  String get estimatedSizeLabel => 'আনুমানিক আকার';

  @override
  String get deviceModelLabel => 'ডিভাইসের মডেল';

  @override
  String get deviceIdLabel => 'ডিভাইস আইডি';

  @override
  String get statusLabel => 'অবস্থা';

  @override
  String get statusProcessed => 'প্রক্রিয়াকৃত';

  @override
  String get statusUnprocessed => 'প্রক্রিয়াকরণ না করা';

  @override
  String get transferCompleteMessage => 'ট্রান্সফার সম্পূর্ণ! এখন আপনি এই রেকর্ডিং চালাতে পারেন।';

  @override
  String transferFailedMessage(String error) {
    return 'ট্রান্সফার ব্যর্থ: $error';
  }

  @override
  String get transferCancelled => 'ট্রান্সফার বাতিল করা হয়েছে';

  @override
  String get bluetoothSyncEnabled => 'ব্লুটুথ সিঙ্ক সক্ষম';

  @override
  String get bluetooth => 'ব্লুটুথ';

  @override
  String get bleSpeed => 'BLE এর মাধ্যমে ~৩০ কেবি/সেক';

  @override
  String get bluetoothMethodDescription =>
      'আদর্শ ব্লুটুথ লো এনার্জি সংযোগ ব্যবহার করে। ধীর কিন্তু আপনার WiFi সংযোগকে প্রভাবিত করে না।';

  @override
  String get selected => 'নির্বাচিত';

  @override
  String get selectOption => 'নির্বাচন করুন';

  @override
  String get lowBatteryAlertTitle => 'কম ব্যাটারির সতর্কতা';

  @override
  String lowBatteryAlertBody(int level) {
    return 'আপনার ব্যাটারি $level% এ আছে। চার্জ করার সময় এসেছে! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi সম্পূর্ণ চার্জ হয়েছে';

  @override
  String get batteryFullyChargedBody => 'আপনার Omi ডিভাইস সম্পূর্ণ চার্জ হয়েছে। আনপ্লাগ করতে পারেন!';

  @override
  String get deviceDisconnectedNotificationTitle => 'আপনার Omi ডিভাইস সংযোগ বিচ্ছিন্ন হয়েছে';

  @override
  String get deviceDisconnectedNotificationBody => 'আপনার Omi ব্যবহার চালিয়ে যেতে পুনরায় সংযুক্ত করুন।';

  @override
  String get firmwareUpdateAvailable => 'ফার্মওয়্যার আপডেট উপলব্ধ';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'আপনার Omi ডিভাইসের জন্য একটি নতুন ফার্মওয়্যার আপডেট ($version) উপলব্ধ। এখনই আপডেট করতে চান?';
  }

  @override
  String get later => 'পরে';

  @override
  String get appDeletedSuccessfully => 'অ্যাপ সফলভাবে মুছে ফেলা হয়েছে';

  @override
  String get appDeleteFailed => 'অ্যাপ মুছতে ব্যর্থ। দয়া করে পরে আবার চেষ্টা করুন।';

  @override
  String get appVisibilityChangedSuccessfully =>
      'অ্যাপের দৃশ্যমানতা সফলভাবে পরিবর্তিত হয়েছে। এটি প্রতিফলিত হতে কয়েক মিনিট সময় লাগতে পারে।';

  @override
  String get errorActivatingAppIntegration =>
      'অ্যাপ সক্রিয়করণে ত্রুটি। যদি এটি একটি সংহতকরণ অ্যাপ হয় তবে সেটআপ সম্পূর্ণ হয়েছে তা নিশ্চিত করুন।';

  @override
  String get errorUpdatingAppStatus => 'অ্যাপের অবস্থা আপডেট করার সময় একটি ত্রুটি ঘটেছে।';

  @override
  String get calculatingETA => 'গণনা করছি…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'প্রায় $minutes মিনিট বাকি';
  }

  @override
  String get aboutAMinuteRemaining => 'প্রায় একটি মিনিট বাকি';

  @override
  String get almostDone => 'প্রায় সম্পন্ন…';

  @override
  String get omiSays => 'Omi বলে';

  @override
  String get analyzingYourData => 'আপনার ডেটা বিশ্লেষণ করছি…';

  @override
  String migratingToProtection(String level) {
    return '$level সুরক্ষায় স্থানান্তরিত হচ্ছে…';
  }

  @override
  String get noDataToMigrateFinalizing => 'কোনো ডেটা স্থানান্তরিত হবে না। চূড়ান্ত করছি…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return '$itemType স্থানান্তরিত হচ্ছে… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'সমস্ত অবজেক্ট স্থানান্তরিত হয়েছে। চূড়ান্ত করছি…';

  @override
  String get migrationErrorOccurred => 'স্থানান্তরের সময় একটি ত্রুটি ঘটেছে। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get migrationComplete => 'স্থানান্তর সম্পূর্ণ!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'আপনার ডেটা এখন নতুন $level সেটিংস দিয়ে সুরক্ষিত।';
  }

  @override
  String get chatsLowercase => 'চ্যাট';

  @override
  String get dataLowercase => 'ডেটা';

  @override
  String get fallNotificationTitle => 'আউচ';

  @override
  String get fallNotificationBody => 'আপনি পড়ে গেছেন?';

  @override
  String get importantConversationTitle => 'গুরুত্বপূর্ণ কথোপকথন';

  @override
  String get importantConversationBody =>
      'আপনি এইমাত্র একটি গুরুত্বপূর্ণ কথোপকথন করেছেন। সারসংক্ষেপ অন্যদের সাথে শেয়ার করতে ট্যাপ করুন।';

  @override
  String get templateName => 'টেমপ্লেটের নাম';

  @override
  String get templateNameHint => 'যেমন, মিটিং কাজ এক্সট্রাক্টর';

  @override
  String get nameMustBeAtLeast3Characters => 'নাম কমপক্ষে ৩টি অক্ষর হতে হবে';

  @override
  String get conversationPromptHint => 'যেমন, প্রদত্ত কথোপকথন থেকে কাজ, নেওয়া সিদ্ধান্ত এবং মূল বিষয়গুলি বের করুন।';

  @override
  String get pleaseEnterAppPrompt => 'অনুগ্রহ করে আপনার অ্যাপের জন্য একটি প্রম্পট লিখুন';

  @override
  String get promptMustBeAtLeast10Characters => 'প্রম্পট কমপক্ষে ১০টি অক্ষর হতে হবে';

  @override
  String get anyoneCanDiscoverTemplate => 'যে কেউ আপনার টেমপ্লেট আবিষ্কার করতে পারে';

  @override
  String get onlyYouCanUseTemplate => 'শুধুমাত্র আপনি এই টেমপ্লেট ব্যবহার করতে পারেন';

  @override
  String get generatingDescription => 'বর্ণনা তৈরি করছি…';

  @override
  String get creatingAppIcon => 'অ্যাপ আইকন তৈরি করছি…';

  @override
  String get installingApp => 'অ্যাপ ইনস্টল করছি…';

  @override
  String get appCreatedAndInstalled => 'অ্যাপ তৈরি এবং ইনস্টল করা হয়েছে!';

  @override
  String get appCreatedSuccessfully => 'অ্যাপ সফলভাবে তৈরি হয়েছে!';

  @override
  String get failedToCreateApp => 'অ্যাপ তৈরি করতে ব্যর্থ। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get addAppSelectCoreCapability => 'এগিয়ে যেতে আপনার অ্যাপের জন্য আরও একটি মূল ক্ষমতা নির্বাচন করুন';

  @override
  String get addAppSelectPaymentPlan => 'আপনার অ্যাপের জন্য একটি পেমেন্ট পরিকল্পনা নির্বাচন করুন এবং একটি মূল্য লিখুন';

  @override
  String get addAppSelectCapability => 'আপনার অ্যাপের জন্য কমপক্ষে একটি ক্ষমতা নির্বাচন করুন';

  @override
  String get addAppSelectLogo => 'আপনার অ্যাপের জন্য একটি লোগো নির্বাচন করুন';

  @override
  String get addAppEnterChatPrompt => 'আপনার অ্যাপের জন্য একটি চ্যাট প্রম্পট লিখুন';

  @override
  String get addAppEnterConversationPrompt => 'আপনার অ্যাপের জন্য একটি কথোপকথন প্রম্পট লিখুন';

  @override
  String get addAppSelectTriggerEvent => 'আপনার অ্যাপের জন্য একটি ট্রিগার ইভেন্ট নির্বাচন করুন';

  @override
  String get addAppEnterWebhookUrl => 'আপনার অ্যাপের জন্য একটি ওয়েবহুক URL লিখুন';

  @override
  String get addAppSelectCategory => 'আপনার অ্যাপের জন্য একটি বিভাগ নির্বাচন করুন';

  @override
  String get addAppFillRequiredFields => 'সমস্ত প্রয়োজনীয় ক্ষেত্র সঠিকভাবে পূরণ করুন';

  @override
  String get addAppUpdatedSuccess => 'অ্যাপ সফলভাবে আপডেট হয়েছে 🚀';

  @override
  String get addAppUpdateFailed => 'অ্যাপ আপডেট করতে ব্যর্থ। দয়া করে পরে আবার চেষ্টা করুন';

  @override
  String get addAppSubmittedSuccess => 'অ্যাপ সফলভাবে জমা দেওয়া হয়েছে 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'ফাইল পিকার খোলার ত্রুটি: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'ছবি নির্বাচনের ত্রুটি: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'ফটো অনুমতি প্রত্যাখ্যাত। একটি ছবি নির্বাচন করতে ফটোগুলিতে অ্যাক্সেস দিন';

  @override
  String get addAppErrorSelectingImageRetry => 'ছবি নির্বাচনে ত্রুটি। দয়া করে আবার চেষ্টা করুন।';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'থাম্বনেইল নির্বাচনের ত্রুটি: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'থাম্বনেইল নির্বাচনে ত্রুটি। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get addAppCapabilityConflictWithPersona => 'পার্সোনা এর সাথে অন্যান্য ক্ষমতা নির্বাচন করা যায় না';

  @override
  String get addAppPersonaConflictWithCapabilities => 'অন্যান্য ক্ষমতার সাথে পার্সোনা নির্বাচন করা যায় না';

  @override
  String get paymentFailedToFetchCountries => 'সমর্থিত দেশ নিয়ে আসতে ব্যর্থ। দয়া করে পরে আবার চেষ্টা করুন।';

  @override
  String get paymentFailedToSetDefault => 'ডিফল্ট পেমেন্ট পদ্ধতি সেট করতে ব্যর্থ। দয়া করে পরে আবার চেষ্টা করুন।';

  @override
  String get paymentFailedToSavePaypal => 'PayPal বিবরণ সংরক্ষণ করতে ব্যর্থ। দয়া করে পরে আবার চেষ্টা করুন।';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'সক্রিয়';

  @override
  String get paymentStatusConnected => 'সংযুক্ত';

  @override
  String get paymentStatusNotConnected => 'সংযুক্ত নয়';

  @override
  String get paymentAppCost => 'অ্যাপের খরচ';

  @override
  String get paymentEnterValidAmount => 'একটি বৈধ পরিমাণ লিখুন';

  @override
  String get paymentEnterAmountGreaterThanZero => '০ এর চেয়ে বেশি একটি পরিমাণ লিখুন';

  @override
  String get paymentPlan => 'পেমেন্ট পরিকল্পনা';

  @override
  String get paymentNoneSelected => 'কোনো নির্বাচিত নয়';

  @override
  String get aiGenPleaseEnterDescription => 'আপনার অ্যাপের জন্য একটি বর্ণনা লিখুন';

  @override
  String get aiGenCreatingAppIcon => 'অ্যাপ আইকন তৈরি করছি…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'একটি ত্রুটি ঘটেছে: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'অ্যাপ সফলভাবে তৈরি হয়েছে!';

  @override
  String get aiGenFailedToCreateApp => 'অ্যাপ তৈরি করতে ব্যর্থ';

  @override
  String get aiGenErrorWhileCreatingApp => 'অ্যাপ তৈরির সময় একটি ত্রুটি ঘটেছে';

  @override
  String get aiGenFailedToGenerateApp => 'অ্যাপ তৈরি করতে ব্যর্থ। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get aiGenFailedToRegenerateIcon => 'আইকন পুনরায় তৈরি করতে ব্যর্থ';

  @override
  String get aiGenPleaseGenerateAppFirst => 'প্রথমে একটি অ্যাপ তৈরি করুন';

  @override
  String get nextButton => 'পরবর্তী';

  @override
  String get connectOmiDevice => 'Omi ডিভাইস সংযুক্ত করুন';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'আপনি আপনার আনলিমিটেড পরিকল্পনা $title এ স্যুইচ করছেন।';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'আপগ্রেড নির্ধারিত হয়েছে! আপনার মাসিক পরিকল্পনা আপনার বিলিং সময়কালের শেষ পর্যন্ত চলতে থাকে, তারপর স্বয়ংক্রিয়ভাবে বার্ষিকতে স্যুইচ হয়।';

  @override
  String get couldNotSchedulePlanChange => 'পরিকল্পনা পরিবর্তন নির্ধারণ করা যায়নি। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get subscriptionReactivatedDefault =>
      'আপনার সাবস্ক্রিপশন পুনরায় সক্রিয় করা হয়েছে! এখন কোনো চার্জ নেই - আপনার বর্তমান সময়কালের শেষে বিলিং করা হবে।';

  @override
  String get subscriptionSuccessfulCharged => 'সাবস্ক্রিপশন সফল! নতুন বিলিং সময়কালের জন্য আপনাকে চার্জ করা হয়েছে।';

  @override
  String get couldNotProcessSubscription => 'সাবস্ক্রিপশন প্রক্রিয়াজাত করা যায়নি। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get couldNotLaunchUpgradePage => 'আপগ্রেড পৃষ্ঠা চালু করা যায়নি। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get transcriptionJsonPlaceholder => 'আপনার JSON কনফিগারেশন এখানে পেস্ট করুন…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'ফাইল পিকার খোলার ত্রুটি: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'ত্রুটি: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'কথোপকথন সফলভাবে একীভূত হয়েছে';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count টি কথোপকথন সফলভাবে একীভূত হয়েছে';
  }

  @override
  String get actionItemReminderTitle => 'Omi রিমাইন্ডার';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName সংযোগ বিচ্ছিন্ন';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'আপনার $deviceName ব্যবহার চালিয়ে যেতে পুনরায় সংযুক্ত করুন।';
  }

  @override
  String get onboardingSignIn => 'সাইন ইন করুন';

  @override
  String get onboardingYourName => 'আপনার নাম';

  @override
  String get onboardingLanguage => 'ভাষা';

  @override
  String get onboardingPermissions => 'অনুমতি';

  @override
  String get onboardingComplete => 'সম্পূর্ণ';

  @override
  String get onboardingWelcomeToOmi => 'Omi তে স্বাগতম';

  @override
  String get onboardingTellUsAboutYourself => 'আমাদের আপনার সম্পর্কে বলুন';

  @override
  String get onboardingYoureAllSet => 'আপনি সব প্রস্তুত';

  @override
  String get searchTranscriptOrSummary => 'প্রতিলেখ বা সারসংক্ষেপ অনুসন্ধান করুন';

  @override
  String get appNotAvailable => 'আপস! আপনি যে অ্যাপটি খুঁজছেন তা উপলব্ধ নয় বলে মনে হচ্ছে।';

  @override
  String get failedToConnectTodoist => 'Todoist এ সংযোগ করতে ব্যর্থ';

  @override
  String get failedToConnectAsana => 'Asana তে সংযোগ করতে ব্যর্থ';

  @override
  String get failedToConnectGoogleTasks => 'Google Tasks এ সংযোগ করতে ব্যর্থ';

  @override
  String get failedToConnectClickUp => 'ClickUp এ সংযোগ করতে ব্যর্থ';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return '$serviceName এ সংযোগ করতে ব্যর্থ: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Todoist এ সফলভাবে সংযুক্ত!';

  @override
  String get failedToConnectTodoistRetry => 'Todoist এ সংযোগ করতে ব্যর্থ। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get successfullyConnectedAsana => 'Asana তে সফলভাবে সংযুক্ত!';

  @override
  String get failedToConnectAsanaRetry => 'Asana তে সংযোগ করতে ব্যর্থ। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get successfullyConnectedGoogleTasks => 'Google Tasks এ সফলভাবে সংযুক্ত!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Google Tasks এ সংযোগ করতে ব্যর্থ। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get successfullyConnectedClickUp => 'ClickUp এ সফলভাবে সংযুক্ত!';

  @override
  String get failedToConnectClickUpRetry => 'ClickUp এ সংযোগ করতে ব্যর্থ। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get successfullyConnectedNotion => 'Notion এ সফলভাবে সংযুক্ত!';

  @override
  String get failedToRefreshNotionStatus => 'Notion সংযোগ অবস্থা রিফ্রেশ করতে ব্যর্থ।';

  @override
  String get successfullyConnectedGoogle => 'Google এ সফলভাবে সংযুক্ত!';

  @override
  String get failedToRefreshGoogleStatus => 'Google সংযোগ অবস্থা রিফ্রেশ করতে ব্যর্থ।';

  @override
  String get successfullyConnectedWhoop => 'Whoop এ সফলভাবে সংযুক্ত!';

  @override
  String get failedToRefreshWhoopStatus => 'Whoop সংযোগ অবস্থা রিফ্রেশ করতে ব্যর্থ।';

  @override
  String get successfullyConnectedGitHub => 'GitHub এ সফলভাবে সংযুক্ত!';

  @override
  String get failedToRefreshGitHubStatus => 'GitHub সংযোগ অবস্থা রিফ্রেশ করতে ব্যর্থ।';

  @override
  String get authFailedToSignInWithGoogle => 'Google দিয়ে সাইন ইন করতে ব্যর্থ, দয়া করে আবার চেষ্টা করুন।';

  @override
  String get authenticationFailed => 'প্রমাণীকরণ ব্যর্থ। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get authFailedToSignInWithApple => 'Apple দিয়ে সাইন ইন করতে ব্যর্থ, দয়া করে আবার চেষ্টা করুন।';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Apple দিয়ে সাইন ইন হয়নি। আবার চেষ্টা করুন অথবা Google দিয়ে চালিয়ে যান।';

  @override
  String get authFailedToRetrieveToken => 'Firebase টোকেন পুনরুদ্ধার করতে ব্যর্থ, দয়া করে আবার চেষ্টা করুন।';

  @override
  String get authUnexpectedErrorFirebase =>
      'সাইন ইন করতে অপ্রত্যাশিত ত্রুটি, Firebase ত্রুটি, দয়া করে আবার চেষ্টা করুন।';

  @override
  String get authUnexpectedError => 'সাইন ইন করতে অপ্রত্যাশিত ত্রুটি, দয়া করে আবার চেষ্টা করুন';

  @override
  String get accountSignInMethods => 'সাইন-ইন পদ্ধতি';

  @override
  String get accountAddSignInMethod => 'সাইন-ইন পদ্ধতি যোগ করুন';

  @override
  String get accountAddSignInMethodDetails =>
      'এই Omi অ্যাকাউন্টে সাইন ইন করার একটি পদ্ধতি যোগ করুন। আপনার প্ল্যান, রেকর্ডিং এবং ইন্টিগ্রেশন এই অ্যাকাউন্টেই থাকবে।';

  @override
  String get accountSignInConflictTitle => 'এই সাইন-ইন পদ্ধতিটি অন্য একটি অ্যাকাউন্টের সঙ্গে যুক্ত';

  @override
  String get accountSignInConflictDetails =>
      'আপনি এখনও এই অ্যাকাউন্টে সাইন ইন আছেন। প্রতিটি Omi অ্যাকাউন্টের প্ল্যান, রেকর্ডিং ও ইন্টিগ্রেশন সেই অ্যাকাউন্টেই থাকে।';

  @override
  String get accountSignInMethodAdded => 'সাইন-ইন পদ্ধতি যোগ করা হয়েছে';

  @override
  String get authFailedToLinkGoogle => 'Google এর সাথে লিঙ্ক করতে ব্যর্থ, দয়া করে আবার চেষ্টা করুন।';

  @override
  String get authFailedToLinkApple => 'Apple এর সাথে লিঙ্ক করতে ব্যর্থ, দয়া করে আবার চেষ্টা করুন।';

  @override
  String get onboardingBluetoothRequired => 'আপনার ডিভাইসের সাথে সংযোগ করতে ব্লুটুথ অনুমতি প্রয়োজন।';

  @override
  String get onboardingBluetoothDeniedSystemPrefs => 'ব্লুটুথ অনুমতি প্রত্যাখ্যাত। সিস্টেম পছন্দগুলিতে অনুমতি দিন।';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'ব্লুটুথ অনুমতি স্থিতি: $status। সিস্টেম পছন্দগুলি পরীক্ষা করুন।';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'ব্লুটুথ অনুমতি পরীক্ষা করতে ব্যর্থ: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'বিজ্ঞপ্তি অনুমতি প্রত্যাখ্যাত। সিস্টেম পছন্দগুলিতে অনুমতি দিন।';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'বিজ্ঞপ্তি অনুমতি প্রত্যাখ্যাত। সিস্টেম পছন্দগুলি > বিজ্ঞপ্তিতে অনুমতি দিন।';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'বিজ্ঞপ্তি অনুমতি স্থিতি: $status। সিস্টেম পছন্দগুলি পরীক্ষা করুন।';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'বিজ্ঞপ্তি অনুমতি পরীক্ষা করতে ব্যর্থ: $error';
  }

  @override
  String get onboardingLocationGrantInSettings => 'সেটিংস > গোপনীয়তা ও নিরাপত্তা > অবস্থান সেবায় অবস্থান অনুমতি দিন';

  @override
  String get onboardingMicrophoneRequired => 'রেকর্ডিংয়ের জন্য মাইক্রোফোন অনুমতি প্রয়োজন।';

  @override
  String get onboardingMicrophoneDenied =>
      'মাইক্রোফোন অনুমতি প্রত্যাখ্যাত। সিস্টেম পছন্দগুলি > গোপনীয়তা ও নিরাপত্তা > মাইক্রোফোনে অনুমতি দিন।';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'মাইক্রোফোন অনুমতি স্থিতি: $status। সিস্টেম পছন্দগুলি পরীক্ষা করুন।';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'মাইক্রোফোন অনুমতি পরীক্ষা করতে ব্যর্থ: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'সিস্টেম অডিও রেকর্ডিংয়ের জন্য স্ক্রীন ক্যাপচার অনুমতি প্রয়োজন।';

  @override
  String get onboardingScreenCaptureDenied =>
      'স্ক্রীন ক্যাপচার অনুমতি প্রত্যাখ্যাত। সিস্টেম পছন্দগুলি > গোপনীয়তা ও নিরাপত্তা > স্ক্রীন রেকর্ডিংয়ে অনুমতি দিন।';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'স্ক্রীন ক্যাপচার অনুমতি স্থিতি: $status। সিস্টেম পছন্দগুলি পরীক্ষা করুন।';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'স্ক্রীন ক্যাপচার অনুমতি পরীক্ষা করতে ব্যর্থ: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'ব্রাউজার মিটিং সনাক্ত করার জন্য অ্যাক্সেসযোগ্যতা অনুমতি প্রয়োজন।';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'অ্যাক্সেসযোগ্যতা অনুমতি স্থিতি: $status। সিস্টেম পছন্দগুলি পরীক্ষা করুন।';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'অ্যাক্সেসযোগ্যতা অনুমতি পরীক্ষা করতে ব্যর্থ: $error';
  }

  @override
  String get msgCameraNotAvailable => 'ক্যামেরা ক্যাপচার এই প্ল্যাটফর্মে উপলব্ধ নয়';

  @override
  String get msgCameraPermissionDenied => 'ক্যামেরা অনুমতি প্রত্যাখ্যাত। ক্যামেরায় অ্যাক্সেস দিন';

  @override
  String msgCameraAccessError(String error) {
    return 'ক্যামেরা অ্যাক্সেস করতে ত্রুটি: $error';
  }

  @override
  String get msgPhotoError => 'ছবি তুলতে ত্রুটি। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get msgMaxImagesLimit => 'আপনি শুধুমাত্র ৪টি পর্যন্ত ছবি নির্বাচন করতে পারেন';

  @override
  String msgFilePickerError(String error) {
    return 'ফাইল পিকার খোলার ত্রুটি: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'ছবি নির্বাচনের ত্রুটি: $error';
  }

  @override
  String get msgPhotosPermissionDenied => 'ফটো অনুমতি প্রত্যাখ্যাত। ছবি নির্বাচন করতে ফটোগুলিতে অ্যাক্সেস দিন';

  @override
  String get msgSelectImagesGenericError => 'ছবি নির্বাচনে ত্রুটি। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get msgMaxFilesLimit => 'আপনি শুধুমাত্র ৪টি পর্যন্ত ফাইল নির্বাচন করতে পারেন';

  @override
  String msgSelectFilesError(String error) {
    return 'ফাইল নির্বাচনের ত্রুটি: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'ফাইল নির্বাচনে ত্রুটি। দয়া করে আবার চেষ্টা করুন।';

  @override
  String get msgUploadFileFailed => 'ফাইল আপলোড করতে ব্যর্থ, দয়া করে পরে আবার চেষ্টা করুন';

  @override
  String get msgReadingMemories => 'আপনার স্মৃতি পড়ছি…';

  @override
  String get msgLearningMemories => 'আপনার স্মৃতি থেকে শিখছি…';

  @override
  String get msgUploadAttachedFileFailed => 'সংযুক্ত ফাইল আপলোড করতে ব্যর্থ।';

  @override
  String captureRecordingError(String error) {
    return 'রেকর্ডিংয়ের সময় একটি ত্রুটি ঘটেছে: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'রেকর্ডিং বন্ধ হয়েছে: $reason। আপনাকে বাহ্যিক ডিসপ্লে পুনরায় সংযুক্ত করতে বা রেকর্ডিং পুনরায় শুরু করতে হতে পারে।';
  }

  @override
  String get captureMicrophonePermissionRequired => 'মাইক্রোফোন অনুমতি প্রয়োজন';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'সিস্টেম পছন্দগুলিতে মাইক্রোফোন অনুমতি দিন';

  @override
  String get captureScreenRecordingPermissionRequired => 'স্ক্রীন রেকর্ডিং অনুমতি প্রয়োজন';

  @override
  String get captureDisplayDetectionFailed => 'ডিসপ্লে সনাক্তকরণ ব্যর্থ। রেকর্ডিং বন্ধ হয়েছে।';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'অবৈধ অডিও বাইটস ওয়েবহুক URL';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'অবৈধ রিয়েল-টাইম প্রতিলেখ ওয়েবহুক URL';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'অবৈধ কথোপকথন তৈরি ওয়েবহুক URL';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'অবৈধ দিন সারসংক্ষেপ ওয়েবহুক URL';

  @override
  String get devModeSettingsSaved => 'সেটিংস সংরক্ষণ করা হয়েছে!';

  @override
  String get voiceFailedToTranscribe => 'Failed to transcribe audio';

  @override
  String get pdfTranscriptExport => 'প্রতিলেখ রপ্তানি';

  @override
  String get pdfConversationExport => 'কথোপকথন রপ্তানি';

  @override
  String pdfTitleLabel(String title) {
    return 'শিরোনাম: $title';
  }

  @override
  String get conversationNewIndicator => 'নতুন';

  @override
  String conversationPhotosCount(int count) {
    return '$count ফটো';
  }

  @override
  String get mergingStatus => 'একীভূত হচ্ছে…';

  @override
  String timeSecsSingular(int count) {
    return '$count সেক';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count সেক';
  }

  @override
  String timeMinSingular(int count) {
    return '$count মিনিট';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count মিনিট';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins মিনিট $secs সেক';
  }

  @override
  String timeHourSingular(int count) {
    return '$count ঘন্টা';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count ঘন্টা';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours ঘন্টা $mins মিনিট';
  }

  @override
  String timeDaySingular(int count) {
    return '$count দিন';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count দিন';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days দিন $hours ঘন্টা';
  }

  @override
  String timeCompactSecs(int count) {
    return '$countসেক';
  }

  @override
  String timeCompactMins(int count) {
    return '$countমি';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '$minsমি $secsসেক';
  }

  @override
  String timeCompactHours(int count) {
    return '$countঘ';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '$hoursঘ $minsমি';
  }

  @override
  String get moveToFolder => 'ফোল্ডারে সরান';

  @override
  String get noFoldersAvailable => 'কোনো ফোল্ডার উপলব্ধ নয়';

  @override
  String get newFolder => 'নতুন ফোল্ডার';

  @override
  String get color => 'রঙ';

  @override
  String get waitingForDevice => 'ডিভাইসের জন্য অপেক্ষা করছি…';

  @override
  String get saySomething => 'কিছু বলুন…';

  @override
  String get initialisingSystemAudio => 'সিস্টেম অডিও শুরু করছি';

  @override
  String get stopRecording => 'রেকর্ডিং বন্ধ করুন';

  @override
  String get continueRecording => 'রেকর্ডিং চালিয়ে যান';

  @override
  String get initialisingRecorder => 'রেকর্ডার শুরু করছি';

  @override
  String get pauseRecording => 'রেকর্ডিং পজ করুন';

  @override
  String get resumeRecording => 'রেকর্ডিং চালু করুন';

  @override
  String get noDailyRecapsYet => 'এখনো কোনো দৈনিক সংক্ষেপ নেই';

  @override
  String get dailyRecapsDescription => 'আপনার দৈনিক সংক্ষেপ এখানে উপস্থিত হবে একবার তৈরি হয়ে গেলে';

  @override
  String largeTimeGapDetected(String gap) {
    return 'বড় সময়ের ব্যবধান সনাক্ত হয়েছে ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'বড় সময়ের ব্যবধান সনাক্ত হয়েছে ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'এই ডিভাইসে Apple Health উপলব্ধ নয়';

  @override
  String get downloadAudio => 'অডিও ডাউনলোড করুন';

  @override
  String get audioDownloadSuccess => 'অডিও সফলভাবে ডাউনলোড করা হয়েছে';

  @override
  String get audioDownloadFailed => 'অডিও ডাউনলোড করতে ব্যর্থ';

  @override
  String get downloadingAudio => 'অডিও ডাউনলোড করছি…';

  @override
  String get shareAudio => 'অডিও শেয়ার করুন';

  @override
  String get preparingAudio => 'অডিও প্রস্তুত করছি';

  @override
  String get gettingAudioFiles => 'অডিও ফাইলগুলি পাচ্ছি…';

  @override
  String get downloadingAudioProgress => 'অডিও ডাউনলোড করছি';

  @override
  String get processingAudio => 'অডিও প্রক্রিয়া করছি';

  @override
  String get combiningAudioFiles => 'অডিও ফাইলগুলি একত্রিত করছি…';

  @override
  String get audioReady => 'অডিও প্রস্তুত';

  @override
  String get openingShareSheet => 'শেয়ার শীট খুলছি…';

  @override
  String get audioShareFailed => 'শেয়ার ব্যর্থ';

  @override
  String get dailyRecaps => 'দৈনিক সংক্ষেপ';

  @override
  String get removeFilter => 'ফিল্টার সরান';

  @override
  String get categoryConversationAnalysis => 'কথোপকথন বিশ্লেষণ';

  @override
  String get categoryHealth => 'স্বাস্থ্য';

  @override
  String get categoryEducation => 'শিক্ষা';

  @override
  String get categoryCommunication => 'যোগাযোগ';

  @override
  String get categoryEmotionalSupport => 'আবেগপূর্ণ সহায়তা';

  @override
  String get categoryProductivity => 'উৎপাদনশীলতা';

  @override
  String get categoryEntertainment => 'বিনোদন';

  @override
  String get categoryFinancial => 'আর্থিক';

  @override
  String get categoryTravel => 'ভ্রমণ';

  @override
  String get categorySafety => 'নিরাপত্তা';

  @override
  String get categoryShopping => 'কেনাকাটা';

  @override
  String get categorySocial => 'সামাজিক';

  @override
  String get categoryNews => 'খবর';

  @override
  String get categoryUtilities => 'ইউটিলিটিজ';

  @override
  String get categoryOther => 'অন্যান্য';

  @override
  String get capabilityChat => 'চ্যাট';

  @override
  String get capabilityConversations => 'কথোপকথন';

  @override
  String get capabilityExternalIntegration => 'বাহ্যিক সংহতকরণ';

  @override
  String get capabilityNotification => 'বিজ্ঞপ্তি';

  @override
  String get triggerAudioBytes => 'অডিও বাইটস';

  @override
  String get triggerConversationCreation => 'কথোপকথন সৃষ্টি';

  @override
  String get triggerTranscriptProcessed => 'প্রতিলেখ প্রক্রিয়াকৃত';

  @override
  String get actionCreateConversations => 'কথোপকথন তৈরি করুন';

  @override
  String get actionCreateMemories => 'স্মৃতি তৈরি করুন';

  @override
  String get actionReadConversations => 'কথোপকথন পড়ুন';

  @override
  String get actionReadMemories => 'স্মৃতি পড়ুন';

  @override
  String get actionReadTasks => 'কাজ পড়ুন';

  @override
  String get scopeUserName => 'ব্যবহারকারীর নাম';

  @override
  String get scopeUserFacts => 'ব্যবহারকারীর তথ্য';

  @override
  String get scopeUserConversations => 'ব্যবহারকারীর কথোপকথন';

  @override
  String get scopeUserChat => 'ব্যবহারকারীর চ্যাট';

  @override
  String get capabilitySummary => 'সারসংক্ষেপ';

  @override
  String get capabilityFeatured => 'বৈশিষ্ট্যপূর্ণ';

  @override
  String get capabilityTasks => 'কাজ';

  @override
  String get capabilityIntegrations => 'সংহতকরণ';

  @override
  String get categoryProductivityLifestyle => 'উৎপাদনশীলতা ও জীবনযাত্রা';

  @override
  String get categorySocialEntertainment => 'সামাজিক ও বিনোদন';

  @override
  String get categoryProductivityTools => 'উৎপাদনশীলতা ও সরঞ্জাম';

  @override
  String get categoryPersonalWellness => 'ব্যক্তিগত ও জীবনধারা';

  @override
  String get rating => 'রেটিং';

  @override
  String get categories => 'বিভাগ';

  @override
  String get sortBy => 'সাজান';

  @override
  String get highestRating => 'সর্বোচ্চ রেটিং';

  @override
  String get lowestRating => 'সর্বনিম্ন রেটিং';

  @override
  String get resetFilters => 'ফিল্টার রিসেট করুন';

  @override
  String get applyFilters => 'ফিল্টার প্রয়োগ করুন';

  @override
  String get mostInstalls => 'সবচেয়ে বেশি ইনস্টল';

  @override
  String get couldNotOpenUrl => 'URL খুলতে পারা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get newTask => 'নতুন কাজ';

  @override
  String get viewAll => 'সব দেখুন';

  @override
  String get expand => 'প্রসারিত করুন';

  @override
  String get addTask => 'কাজ যোগ করুন';

  @override
  String get addMcpServer => 'MCP সার্ভার যোগ করুন';

  @override
  String get connectExternalAiTools => 'বাহ্যিক AI টুল সংযুক্ত করুন';

  @override
  String get mcpServerUrl => 'MCP সার্ভার URL';

  @override
  String mcpServerConnected(int count) {
    return '$count টুল সফলভাবে সংযুক্ত হয়েছে';
  }

  @override
  String get mcpSignInNeeded => 'এই সংযোগের জন্য নতুন করে সাইন ইন করতে হবে।';

  @override
  String get mcpConnectionFailed => 'MCP সার্ভারে সংযোগ ব্যর্থ হয়েছে';

  @override
  String get authorizingMcpServer => 'অনুমোদন করা হচ্ছে…';

  @override
  String get whereDidYouHearAboutOmi => 'আপনি আমাদের সম্পর্কে কীভাবে জানলেন?';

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
  String get friendWordOfMouth => 'বন্ধু';

  @override
  String get otherSource => 'অন্যান্য';

  @override
  String get pleaseSpecify => 'অনুগ্রহ করে উল্লেখ করুন';

  @override
  String get event => 'ইভেন্ট';

  @override
  String get coworker => 'সহকর্মী';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google সার্চ';

  @override
  String get audioPlaybackUnavailable => 'অডিও ফাইল প্লেব্যাকের জন্য উপলব্ধ নয়';

  @override
  String get audioPlaybackFailed => 'অডিও চালাতে পারা যায়নি। ফাইলটি ক্ষতিগ্রস্ত বা অনুপলব্ধ হতে পারে।';

  @override
  String get connectionGuide => 'সংযোগ গাইড';

  @override
  String get iveDoneThis => 'আমি এটি করেছি';

  @override
  String get pairNewDevice => 'নতুন ডিভাইস পেয়ার করুন';

  @override
  String get dontSeeYourDevice => 'আপনার ডিভাইস দেখছেন না?';

  @override
  String get reportAnIssue => 'সমস্যার রিপোর্ট করুন';

  @override
  String get pairingTitleOmi => 'Omi চালু করুন';

  @override
  String get pairingDescOmi =>
      'Omi ভাইব্রেট করা পর্যন্ত বোতামটি চাপুন। লাল আলো মানে এটি চালু এবং পেয়ার করার জন্য প্রস্তুত।';

  @override
  String get pairingTitleOmiDevkit => 'Omi DevKit পেয়ারিং মোডে রাখুন';

  @override
  String get pairingDescOmiDevkit => 'চালু করতে বোতাম একবার চাপুন। পেয়ারিং মোডে LED বেগুনি রঙে ঝলমলে করবে।';

  @override
  String get pairingTitleOmiGlass => 'Omi Glass চালু করুন';

  @override
  String get pairingDescOmiGlass => 'পাশের বোতাম 3 সেকেন্ডের জন্য চাপ দিয়ে চালু করুন।';

  @override
  String get pairingTitlePlaudNote => 'Plaud Note পেয়ারিং মোডে রাখুন';

  @override
  String get pairingDescPlaudNote =>
      'পাশের বোতাম 2 সেকেন্ডের জন্য চাপ দিয়ে ধরুন। লাল LED পেয়ার করার জন্য প্রস্তুত হলে ঝলমলে করবে।';

  @override
  String get pairingTitleBee => 'Bee পেয়ারিং মোডে রাখুন';

  @override
  String get pairingDescBee => 'বোতাম 5 বার ক্রমাগত চাপুন। আলো নীল এবং সবুজ রঙে ঝলমলে শুরু করবে।';

  @override
  String get pairingTitleLimitless => 'Limitless পেয়ারিং মোডে রাখুন';

  @override
  String get pairingDescLimitless =>
      'যখন কোনো আলো দৃশ্যমান হয়, একবার চাপুন এবং তারপর ধরে রাখুন যতক্ষণ না ডিভাইসটি গোলাপি আলো দেখায়, তারপর ছেড়ে দিন।';

  @override
  String get pairingTitleFriendPendant => 'Friend Pendant পেয়ারিং মোডে রাখুন';

  @override
  String get pairingDescFriendPendant =>
      'পেন্ডান্টে বোতাম চাপুন এটি চালু করতে। এটি স্বয়ংক্রিয়ভাবে পেয়ারিং মোডে প্রবেश করবে।';

  @override
  String get pairingTitleFieldy => 'Fieldy পেয়ারিং মোডে রাখুন';

  @override
  String get pairingDescFieldy => 'চালু করতে ডিভাইসটি চাপ দিয়ে ধরুন যতক্ষণ না আলো প্রদর্শিত হয়।';

  @override
  String get pairingTitleAppleWatch => 'Apple Watch সংযুক্ত করুন';

  @override
  String get pairingDescAppleWatch =>
      'আপনার Apple Watch-এ Omi অ্যাপ ইনস্টল এবং খুলুন, তারপর অ্যাপে সংযুক্ত ট্যাপ করুন।';

  @override
  String get pairingTitleNeoOne => 'Neo One পেয়ারিং মোডে রাখুন';

  @override
  String get pairingDescNeoOne => 'পাওয়ার বোতাম চাপ দিয়ে ধরুন যতক্ষণ না LED ঝলমলে করে। ডিভাইসটি আবিষ্কারযোগ্য হবে।';

  @override
  String get downloadingFromDevice => 'ডিভাইস থেকে ডাউনলোড করা হচ্ছে';

  @override
  String get reconnectingToInternet => 'ইন্টারনেটে পুনরায় সংযোগ করা হচ্ছে…';

  @override
  String uploadingToCloud(int current, int total) {
    return '$total এর $current আপলোড করা হচ্ছে';
  }

  @override
  String get processingOnServer => 'সার্ভারে প্রক্রিয়াজাত করা হচ্ছে…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'প্রক্রিয়াজাত করা হচ্ছে… $current/$total সেগমেন্ট';
  }

  @override
  String get processedStatus => 'প্রক্রিয়াজাত';

  @override
  String get corruptedStatus => 'ক্ষতিগ্রস্ত';

  @override
  String nPending(int count) {
    return '$count মুলতুবি';
  }

  @override
  String nProcessed(int count) {
    return '$count প্রক্রিয়াজাত';
  }

  @override
  String get synced => 'সিঙ্ক করা হয়েছে';

  @override
  String get noPendingRecordings => 'কোনো মুলতুবি রেকর্ডিং নেই';

  @override
  String get noProcessedRecordings => 'এখনো কোনো প্রক্রিয়াজাত রেকর্ডিং নেই';

  @override
  String get pending => 'মুলতুবি';

  @override
  String whatsNewInVersion(String version) {
    return '$version-তে নতুন কী আছে';
  }

  @override
  String get addToYourTaskList => 'আপনার কাজের তালিকায় যোগ করবেন?';

  @override
  String get failedToCreateShareLink => 'শেয়ার লিঙ্ক তৈরি করতে ব্যর্থ';

  @override
  String get deleteGoal => 'লক্ষ্য মুছুন';

  @override
  String get deviceUpToDate => 'আপনার ডিভাইস আপডেট আছে';

  @override
  String get wifiConfiguration => 'WiFi কনফিগারেশন';

  @override
  String get wifiConfigurationSubtitle => 'ফার্মওয়্যার ডাউনলোড করার জন্য আপনার WiFi শংসাপত্র প্রবেশ করুন।';

  @override
  String get networkNameSsid => 'নেটওয়ার্ক নাম (SSID)';

  @override
  String get enterWifiNetworkName => 'WiFi নেটওয়ার্ক নাম প্রবেশ করুন';

  @override
  String get enterWifiPassword => 'WiFi পাসওয়ার্ড প্রবেশ করুন';

  @override
  String get appIconLabel => 'অ্যাপ আইকন';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'এটি আমি আপনার সম্পর্কে জানি';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'এই ম্যাপটি আপডেট হয় যখন Omi আপনার কথোপকথন থেকে শিখে।';

  @override
  String get apiEnvironment => 'API পরিবেশ';

  @override
  String get production => 'উৎপাদন';

  @override
  String get staging => 'স্টেজিং';

  @override
  String get switchRequiresRestart => 'স্যুইচ করার জন্য অ্যাপ পুনরায় চালু করা প্রয়োজন';

  @override
  String get switchApiConfirmTitle => 'API পরিবেশ স্যুইচ করুন';

  @override
  String switchApiConfirmBody(String environment) {
    return '$environment-এ স্যুইচ করবেন? পরিবর্তনগুলি প্রয়োগ করতে অ্যাপটি বন্ধ এবং পুনরায় খুলতে হবে।';
  }

  @override
  String get switchAndRestart => 'স্যুইচ করুন';

  @override
  String get stagingDisclaimer =>
      'স্টেজিং বাগযুক্ত হতে পারে, অসঙ্গত কর্মক্ষমতা থাকতে পারে, এবং ডেটা হারিয়ে যেতে পারে। শুধুমাত্র পরীক্ষার জন্য ব্যবহার করুন।';

  @override
  String get apiEnvSavedRestartRequired => 'সংরক্ষিত। প্রয়োগ করতে অ্যাপটি বন্ধ এবং পুনরায় খুলুন।';

  @override
  String get shared => 'শেয়ার করা';

  @override
  String get onlyYouCanSeeConversation => 'শুধুমাত্র আপনি এই কথোপকথন দেখতে পারেন';

  @override
  String get anyoneWithLinkCanView => 'লিঙ্ক যার কাছে আছে তারা দেখতে পারেন';

  @override
  String get tasksCleanTodayTitle => 'আজকের কাজগুলি পরিষ্কার করবেন?';

  @override
  String get tasksCleanTodayMessage => 'এটি শুধুমাত্র সময়সীমা অপসারণ করবে';

  @override
  String get tasksOverdue => 'অতিরিক্ত সময়';

  @override
  String get phoneCallsWithOmi => 'Omi দিয়ে ফোন কল';

  @override
  String get phoneCallsSubtitle => 'রিয়েল-টাইম ট্রান্সক্রিপশন সহ কল করুন';

  @override
  String get phoneSetupStep1Title => 'আপনার ফোন নম্বর যাচাই করুন';

  @override
  String get phoneSetupStep1Subtitle => 'আমরা এটি আপনার সংখ্যা নিশ্চিত করতে কল করব';

  @override
  String get phoneSetupStep2Title => 'একটি যাচাইকরণ কোড প্রবেশ করুন';

  @override
  String get phoneSetupStep2Subtitle => 'একটি সংক্ষিপ্ত কোড যা আপনি কলে টাইপ করবেন';

  @override
  String get phoneSetupStep3Title => 'আপনার যোগাযোগ কল শুরু করুন';

  @override
  String get phoneSetupStep3Subtitle => 'নির্মিত লাইভ ট্রান্সক্রিপশন সহ';

  @override
  String get phoneGetStarted => 'শুরু করুন';

  @override
  String get callRecordingConsentDisclaimer => 'কল রেকর্ডিং আপনার এখতিয়ারে সম্মতির প্রয়োজন হতে পারে';

  @override
  String get enterYourNumber => 'আপনার নম্বর প্রবেশ করুন';

  @override
  String get phoneNumberCallerIdHint => 'যাচাই করা হলে, এটি আপনার কলার আইডি হয়ে যায়';

  @override
  String get phoneNumberHint => 'ফোন নম্বর';

  @override
  String get failedToStartVerification => 'যাচাইকরণ শুরু করতে ব্যর্থ';

  @override
  String get phoneContinue => 'অব্যাহত রাখুন';

  @override
  String get verifyYourNumber => 'আপনার নম্বর যাচাই করুন';

  @override
  String get answerTheCallFrom => 'এর থেকে কলের উত্তর দিন';

  @override
  String get onTheCallEnterThisCode => 'কলে, এই কোড প্রবেশ করুন';

  @override
  String get followTheVoiceInstructions => 'ভয়েস নির্দেশাবলী অনুসরণ করুন';

  @override
  String get statusCalling => 'কল করা হচ্ছে…';

  @override
  String get statusCallInProgress => 'চলমান কল';

  @override
  String get statusVerifiedLabel => 'যাচাইকৃত';

  @override
  String get statusCallMissed => 'কল মিস হয়েছে';

  @override
  String get statusTimedOut => 'সময় শেষ';

  @override
  String get phoneTryAgain => 'আবার চেষ্টা করুন';

  @override
  String get phonePageTitle => 'ফোন';

  @override
  String get phoneContactsTab => 'যোগাযোগ';

  @override
  String get phoneKeypadTab => 'কীপ্যাড';

  @override
  String get grantContactsAccess => 'আপনার যোগাযোগে অ্যাক্সেস প্রদান করুন';

  @override
  String get phoneAllow => 'অনুমতি দিন';

  @override
  String get phoneSearchHint => 'অনুসন্ধান';

  @override
  String get phoneNoContactsFound => 'কোনো যোগাযোগ পাওয়া যায়নি';

  @override
  String get phoneEnterNumber => 'নম্বর প্রবেশ করুন';

  @override
  String get failedToStartCall => 'কল শুরু করতে ব্যর্থ';

  @override
  String get callStateConnecting => 'সংযুক্ত করা হচ্ছে…';

  @override
  String get callStateRinging => 'বাজছে…';

  @override
  String get callStateEnded => 'কল শেষ';

  @override
  String get callStateFailed => 'কল ব্যর্থ';

  @override
  String get transcriptPlaceholder => 'ট্রান্সক্রিপ্ট এখানে প্রদর্শিত হবে…';

  @override
  String get phoneUnmute => 'আনমিউট করুন';

  @override
  String get phoneMute => 'মিউট করুন';

  @override
  String get phoneSpeaker => 'স্পিকার';

  @override
  String get phoneEndCall => 'শেষ করুন';

  @override
  String get phoneCallSettingsTitle => 'ফোন কল সেটিংস';

  @override
  String get showPhoneCallButtonTitle => 'ফোন কল বাটন দেখান';

  @override
  String get showPhoneCallButtonDesc => 'হোম স্ক্রিনে ফোন কল বাটন প্রদর্শন করুন';

  @override
  String get yourVerifiedNumbers => 'আপনার যাচাইকৃত নম্বর';

  @override
  String get verifiedNumbersDescription => 'যখন আপনি কাউকে কল করেন, তারা তাদের ফোনে এই নম্বর দেখবেন';

  @override
  String get noVerifiedNumbers => 'কোনো যাচাইকৃত নম্বর নেই';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return '$phoneNumber মুছবেন?';
  }

  @override
  String get deletePhoneNumberWarning => 'কল করার জন্য আবার যাচাই করা লাগবে';

  @override
  String get phoneDeleteButton => 'মুছুন';

  @override
  String verifiedMinutesAgo(int minutes) {
    return '$minutesমিনিট আগে যাচাইকৃত';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return '$hoursঘন্টা আগে যাচাইকৃত';
  }

  @override
  String verifiedDaysAgo(int days) {
    return '$daysদিন আগে যাচাইকৃত';
  }

  @override
  String verifiedOnDate(String date) {
    return '$date এ যাচাইকৃত';
  }

  @override
  String get verifiedFallback => 'যাচাইকৃত';

  @override
  String get callAlreadyInProgress => 'একটি কল ইতিমধ্যে চলছে';

  @override
  String get failedToGetCallToken => 'কল টোকেন পেতে ব্যর্থ। প্রথমে আপনার ফোন নম্বর যাচাই করুন।';

  @override
  String get failedToInitializeCallService => 'কল সেবা শুরু করতে ব্যর্থ';

  @override
  String get speakerLabelYou => 'আপনি';

  @override
  String get speakerLabelUnknown => 'অজানা';

  @override
  String get showDailyScoreOnHomepage => 'হোমপেজে দৈনিক স্কোর দেখান';

  @override
  String get showTasksOnHomepage => 'হোমপেজে কাজ দেখান';

  @override
  String get phoneCallsUnlimitedOnly => 'Omi এর মাধ্যমে ফোন কল';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Omi এর মাধ্যমে কল করুন এবং রিয়েল-টাইম ট্রান্সক্রিপশন, স্বয়ংক্রিয় সারাংশ এবং আরও অনেক কিছু পান। এক্সক্লুসিভভাবে Unlimited প্ল্যান সাবস্ক্রাইবারদের জন্য উপলব্ধ।';

  @override
  String get phoneCallsUpsellFeature1 => 'প্রতিটি কলের রিয়েল-টাইম ট্রান্সক্রিপশন';

  @override
  String get phoneCallsUpsellFeature2 => 'স্বয়ংক্রিয় কল সারাংশ এবং কাজ';

  @override
  String get phoneCallsUpsellFeature3 => 'প্রাপকরা আপনার বাস্তব নম্বর দেখেন, একটি র্যান্ডম নয়';

  @override
  String get phoneCallsUpgradeButton => 'Unlimited এ আপগ্রেড করুন';

  @override
  String get phoneCallsMaybeLater => 'পরে হবে';

  @override
  String get deleteSynced => 'সিঙ্ক করা মুছুন';

  @override
  String get deletePending => 'মুলতুবি মুছুন';

  @override
  String get deleteAll => 'সব মুছুন';

  @override
  String nFiles(int count) {
    return '$count রেকর্ডিং';
  }

  @override
  String get manageStorage => 'স্টোরেজ পরিচালনা করুন';

  @override
  String get phoneKeypad => 'কীপ্যাড';

  @override
  String get phoneHideKeypad => 'কীপ্যাড লুকান';

  @override
  String get fairUsePolicy => 'ন্যায্য ব্যবহার';

  @override
  String get fairUseLoadError => 'ন্যায্য ব্যবহারের স্থিতি লোড করতে পারা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get fairUseStatusNormal => 'আপনার ব্যবহার সাধারণ সীমার মধ্যে রয়েছে।';

  @override
  String get fairUseStageNormal => 'সাধারণ';

  @override
  String get fairUseStageWarning => 'সতর্কতা';

  @override
  String get fairUseStageThrottle => 'সীমাবদ্ধ';

  @override
  String get fairUseStageRestrict => 'প্রতিবন্ধী';

  @override
  String get fairUseSpeechUsage => 'বক্তৃতা ব্যবহার';

  @override
  String get fairUseToday => 'আজ';

  @override
  String get fairUse3Day => '3-দিনের রোলিং';

  @override
  String get fairUseWeekly => 'সাপ্তাহিক রোলিং';

  @override
  String get fairUseAboutTitle => 'ন্যায্য ব্যবহার সম্পর্কে';

  @override
  String get fairUseAboutBody =>
      'Omi ব্যক্তিগত কথোপকথন, মিটিং ও লাইভ ইন্টারঅ্যাকশনের জন্য তৈরি। ব্যবহার মাপা হয় কথা বলায় কাটানো সময় দিয়ে, সংযুক্ত থাকার সময় দিয়ে নয়। আপনার ব্যবহার স্বাভাবিক ব্যক্তিগত ব্যবহারের তুলনায় অনেক বেশি হলে, আপনাকে আগে সতর্কবার্তা দেওয়া হবে। টানা অতিরিক্ত ব্যবহারে ট্রান্সক্রিপশন ধীর হতে পারে বা সীমিত হতে পারে।';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef অনুলিপি করা';
  }

  @override
  String get fairUseDailyTranscription => 'দৈনিক ট্রান্সক্রিপশন';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '$usedমিনিট / $limitমিনিট';
  }

  @override
  String get fairUseBudgetExhausted => 'দৈনিক ট্রান্সক্রিপশন সীমা পৌঁছেছে';

  @override
  String fairUseBudgetResetsAt(String time) {
    return '$time এ রিসেট হয়';
  }

  @override
  String get transcriptionPaused => 'রেকর্ডিং, পুনরায় সংযোগ করা হচ্ছে';

  @override
  String get transcriptionPausedReconnecting => 'এখনও রেকর্ডিং করছে — ট্রান্সক্রিপশনে পুনরায় সংযোগ করা হচ্ছে…';

  @override
  String fairUseBannerStatus(String status) {
    return 'ন্যায্য ব্যবহার: $status';
  }

  @override
  String get improveConnectionTitle => 'সংযোগ উন্নত করুন';

  @override
  String get improveConnectionContent =>
      'আমরা উন্নত করেছি কীভাবে Omi আপনার ডিভাইসে সংযুক্ত থাকে। এটি সক্রিয় করতে, ডিভাইস তথ্য পৃষ্ঠায় যান, \"ডিভাইস সংযোগ বিচ্ছিন্ন করুন\" ট্যাপ করুন, তারপর আপনার ডিভাইস পুনরায় পেয়ার করুন।';

  @override
  String get improveConnectionAction => 'বুঝেছি';

  @override
  String clockSkewWarning(int minutes) {
    return 'আপনার ডিভাইস ঘড়ি ~$minutes মিনিট বন্ধ আছে। আপনার তারিখ এবং সময় সেটিংস চেক করুন।';
  }

  @override
  String get omisStorage => 'Omi এর স্টোরেজ';

  @override
  String get phoneStorage => 'ফোন স্টোরেজ';

  @override
  String get cloudStorage => 'ক্লাউড স্টোরেজ';

  @override
  String get howSyncingWorks => 'সিঙ্ক কীভাবে কাজ করে';

  @override
  String get noSyncedRecordings => 'এখনো কোনো সিঙ্ক করা রেকর্ডিং নেই';

  @override
  String get recordingsSyncAutomatically => 'রেকর্ডিংগুলি স্বয়ংক্রিয়ভাবে সিঙ্ক হয় — কোনো পদক্ষেপের প্রয়োজন নেই।';

  @override
  String get filesDownloadedUploadedNextTime => 'ইতিমধ্যে ডাউনলোড করা ফাইলগুলি পরবর্তীবার আপলোড করা হবে।';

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
  String get tapToView => 'দেখতে ট্যাপ করুন';

  @override
  String get syncFailed => 'সিঙ্ক ব্যর্থ';

  @override
  String get keepSyncing => 'সিঙ্ক করা চালিয়ে যান';

  @override
  String get cancelSyncQuestion => 'সিঙ্ক বাতিল করবেন?';

  @override
  String get phoneStorageDesc =>
      'যখন Omi পুনরায় সংযুক্ত হয়, রেকর্ডিংগুলি স্বয়ংক্রিয়ভাবে আপনার ফোনে স্থানান্তরিত হয় আপলোড করার আগে অস্থায়ী ধারণ এলাকা হিসাবে।';

  @override
  String get cloudStorageDesc =>
      'একবার আপলোড করা হয়, আপনার রেকর্ডিংগুলি প্রক্রিয়াজাত এবং ট্রান্সক্রাইব করা হয়। কথোপকথনগুলি এক মিনিটের মধ্যে উপলব্ধ থাকবে।';

  @override
  String get tipKeepPhoneNearby => 'দ্রুত সিঙ্কিংয়ের জন্য আপনার ফোন কাছাকাছি রাখুন';

  @override
  String get tipStableInternet => 'স্থিতিশীল ইন্টারনেট ক্লাউড আপলোড গতি বাড়ায়';

  @override
  String get tipAutoSync => 'রেকর্ডিংগুলি স্বয়ংক্রিয়ভাবে সিঙ্ক হয়';

  @override
  String get storageSection => 'স্টোরেজ';

  @override
  String get permissions => 'অনুমতি';

  @override
  String get permissionEnabled => 'সক্ষম';

  @override
  String get permissionEnable => 'সক্ষম করুন';

  @override
  String get permissionsPageDescription =>
      'Omi এগুলো ব্যবহার করে আপনার ডিভাইসের সাথে সংযুক্ত হতে, অডিও রেকর্ড করতে, ব্যাকগ্রাউন্ডে কাজ চালিয়ে যেতে, অনুস্মারক পাঠাতে এবং কথোপকথন কোথায় হয়েছে তা লিখে রাখতে।';

  @override
  String get permissionsRequiredDescription =>
      'Omi সঠিকভাবে কাজ করার জন্য কয়েকটি অনুমতি প্রয়োজন। অব্যাহত রাখতে অনুগ্রহ করে তাদের প্রদান করুন।';

  @override
  String get permissionsSetupTitle => 'সেরা অভিজ্ঞতা পান';

  @override
  String get permissionsChangeAnytime => 'আপনি যেকোনো সময় এই সেটিংস > অনুমতিতে পরিবর্তন করতে পারেন';

  @override
  String get location => 'অবস্থান';

  @override
  String get microphone => 'মাইক্রোফোন';

  @override
  String get whyAreYouCanceling => 'আপনি কেন বাতিল করছেন?';

  @override
  String get cancelReasonSubtitle => 'আপনি কেন যাচ্ছেন তা বলতে পারেন?';

  @override
  String get cancelReasonTooExpensive => 'খুব ব্যয়বহুল';

  @override
  String get cancelReasonNotUsing => 'এটি যথেষ্ট ব্যবহার করছে না';

  @override
  String get cancelReasonMissingFeatures => 'বৈশিষ্ট্য নিখোঁজ';

  @override
  String get cancelReasonAudioQuality => 'অডিও/ট্রান্সক্রিপশন গুণমান';

  @override
  String get cancelReasonBatteryDrain => 'ব্যাটারি নিকাশী সম্পর্কে উদ্বিগ্ন';

  @override
  String get cancelReasonFoundAlternative => 'একটি বিকল্প খুঁজে পেয়েছি';

  @override
  String get cancelReasonOther => 'অন্যান্য';

  @override
  String get tellUsMore => 'আরও বলুন (ঐচ্ছিক)';

  @override
  String get cancelReasonDetailHint => 'আমরা যেকোনো প্রতিক্রিয়া প্রশংসা করি…';

  @override
  String get justAMoment => 'শুধু একটি মুহূর্ত, অনুগ্রহ করে';

  @override
  String get cancelConsequencesSubtitle =>
      'আমরা অত্যন্ত সুপারিশ করি বাতিল করার পরিবর্তে আপনার অন্যান্য বিকল্প অন্বেষণ করুন।';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'আপনার পরিকল্পনা $date পর্যন্ত সক্রিয় থাকবে। তার পরে, আপনি সীমিত বৈশিষ্ট্য সহ বিনামূল্যে সংস্করণে সরিয়ে দেওয়া হবেন।';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'আপনার বিনামূল্যের ট্রায়াল $date পর্যন্ত চলবে। তার আগে আপনাকে কিছুই দিতে হবে না।';
  }

  @override
  String get keepMyTrial => 'ট্রায়াল রাখুন';

  @override
  String get ifYouCancel => 'যদি আপনি বাতিল করেন:';

  @override
  String get cancelConsequenceNoAccess => 'ক্লাউড ট্রান্সক্রিপশন ফ্রি প্ল্যানের মাসিক ঘণ্টার মধ্যে সীমিত।';

  @override
  String get cancelConsequenceBattery => 'ফ্রি ক্লাউড ঘণ্টা শেষ হলে আপনি সমর্থিত ফোনে ট্রান্সক্রাইব করতে পারবেন।';

  @override
  String get cancelConsequenceSpeakers => 'অন্যদের কণ্ঠস্বর দিয়ে চিনতে পারে না।';

  @override
  String get confirmAndCancel => 'নিশ্চিত করুন এবং বাতিল করুন';

  @override
  String get cancelConsequencePhoneCalls => 'কোনো রিয়েল-টাইম ফোন কল ট্রান্সক্রিপশন নেই';

  @override
  String get feedbackTitleTooExpensive => 'আপনার জন্য কী মূল্য কাজ করবে?';

  @override
  String get feedbackTitleMissingFeatures => 'আপনি কী বৈশিষ্ট্য মিস করছেন?';

  @override
  String get feedbackTitleAudioQuality => 'আপনি কী সমস্যার সম্মুখীন হয়েছেন?';

  @override
  String get feedbackTitleBatteryDrain => 'ব্যাটারি সমস্যা সম্পর্কে বলুন';

  @override
  String get feedbackTitleFoundAlternative => 'আপনি কী তে স্যুইচ করছেন?';

  @override
  String get feedbackTitleNotUsing => 'আপনি Omi আরও কী ব্যবহার করবেন?';

  @override
  String get feedbackSubtitleTooExpensive => 'আপনার প্রতিক্রিয়া আমাদের সঠিক ভারসাম্য খুঁজে পেতে সাহায্য করে।';

  @override
  String get feedbackSubtitleMissingFeatures => 'আমরা সর্বদা নির্মাণ করছি — এটি আমাদের অগ্রাধিকার দিতে সাহায্য করে।';

  @override
  String get feedbackSubtitleAudioQuality => 'আমরা বুঝতে চাই কী ভুল হয়েছিল।';

  @override
  String get feedbackSubtitleBatteryDrain => 'এটি আমাদের হার্ডওয়্যার টিমকে উন্নতি করতে সাহায্য করে।';

  @override
  String get feedbackSubtitleFoundAlternative => 'আমরা শিখতে চাই কী আপনার চোখ ধরেছে।';

  @override
  String get feedbackSubtitleNotUsing => 'আমরা Omi আপনার জন্য আরও দরকারী করতে চাই।';

  @override
  String get deviceDiagnostics => 'ডিভাইস ডায়াগনস্টিক্স';

  @override
  String get signalStrength => 'সংকেত শক্তি';

  @override
  String get connectionUptime => 'আপটাইম';

  @override
  String get reconnections => 'পুনরায় সংযোগ';

  @override
  String get disconnectHistory => 'সংযোগ বিচ্ছিন্ন ইতিহাস';

  @override
  String get noDisconnectsRecorded => 'কোনো সংযোগ বিচ্ছিন্ন রেকর্ড করা হয়নি';

  @override
  String get diagnostics => 'ডায়াগনস্টিক্স';

  @override
  String get waitingForData => 'ডেটার জন্য অপেক্ষা করা হচ্ছে…';

  @override
  String get liveRssiOverTime => 'সময়ের উপর লাইভ RSSI';

  @override
  String get noRssiDataYet => 'এখনো কোনো RSSI ডেটা নেই';

  @override
  String get collectingData => 'ডেটা সংগ্রহ করা হচ্ছে…';

  @override
  String get cleanDisconnect => 'পরিষ্কার সংযোগ বিচ্ছিন্ন';

  @override
  String get connectionTimeout => 'সংযোগ সময় শেষ';

  @override
  String get remoteDeviceTerminated => 'দূরবর্তী ডিভাইস সমাপ্ত';

  @override
  String get pairedToAnotherPhone => 'অন্য ফোনে পেয়ার করা হয়েছে';

  @override
  String get linkKeyMismatch => 'লিঙ্ক কী অসামঞ্জস্য';

  @override
  String get connectionFailed => 'সংযোগ ব্যর্থ';

  @override
  String get appClosed => 'অ্যাপ বন্ধ';

  @override
  String get manualDisconnect => 'ম্যানুয়াল সংযোগ বিচ্ছিন্ন';

  @override
  String lastNEvents(int count) {
    return 'শেষ $count ইভেন্ট';
  }

  @override
  String get signal => 'সংকেত';

  @override
  String get battery => 'ব্যাটারি';

  @override
  String get excellent => 'চমৎকার';

  @override
  String get good => 'ভালো';

  @override
  String get fair => 'ন্যায্য';

  @override
  String get weak => 'দুর্বল';

  @override
  String gattError(String code) {
    return 'GATT ত্রুটি ($code)';
  }

  @override
  String get batteryHistory => 'ব্যাটারি';

  @override
  String get noBatteryDataYet => 'এখনও কোনো ব্যাটারি ডেটা নেই';

  @override
  String get day => 'দিন';

  @override
  String get week => 'সপ্তাহ';

  @override
  String get rollbackToStableFirmware => 'স্থিতিশীল ফার্মওয়্যারে রোলব্যাক করুন';

  @override
  String get rollbackConfirmTitle => 'ফার্মওয়্যার রোলব্যাক করবেন?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'এটি আপনার বর্তমান ফার্মওয়্যার সর্বশেষ স্থিতিশীল সংস্করণ ($version) দিয়ে প্রতিস্থাপন করবে। আপডেটের পরে আপনার ডিভাইস পুনরায় চালু হবে।';
  }

  @override
  String get stableFirmware => 'স্থিতিশীল ফার্মওয়্যার';

  @override
  String get fetchingStableFirmware => 'সর্বশেষ স্থিতিশীল ফার্মওয়্যার আনছি…';

  @override
  String get noStableFirmwareFound => 'আপনার ডিভাইসের জন্য একটি স্থিতিশীল ফার্মওয়্যার সংস্করণ খুঁজে পেতে পারা যায়নি।';

  @override
  String get installStableFirmware => 'স্থিতিশীল ফার্মওয়্যার ইনস্টল করুন';

  @override
  String get alreadyOnStableFirmware => 'আপনি ইতিমধ্যে সর্বশেষ স্থিতিশীল সংস্করণে রয়েছেন।';

  @override
  String audioSavedLocally(String duration) {
    return '$duration অডিও স্থানীয়ভাবে সংরক্ষিত';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'ট্রান্সক্রিপশনের জন্য $duration অডিও আপলোড হচ্ছে…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'আবার আপলোডের চেষ্টা চলছে… $duration অডিও আপনার ফোনে রাখা আছে';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'আপলোড ব্যর্থ হয়েছে — $duration অডিও আপনার ফোনে রাখা আছে। আবার চেষ্টা করতে ট্যাপ করুন।';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'আপলোড ব্যর্থ হয়েছে — $duration অডিও আপনার ফোনে রাখা আছে।';
  }

  @override
  String get listeningTranscriptWillAppear => 'শুনছি… এখানে একটি ট্রান্সক্রিপ্ট দেখা যাবে।';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'অফলাইনে রেকর্ড হচ্ছে — আপনি আবার অনলাইনে এলে ট্রান্সক্রিপ্ট আপডেট হবে।';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'ট্রান্সক্রিপশন উপলব্ধ নেই — রেকর্ডিং চলছে এবং আপনার অডিও সংরক্ষিত হচ্ছে।';

  @override
  String get captureNoAudioFromPendant => 'পেনড্যান্ট থেকে কোনো অডিও নেই';

  @override
  String get capturing => 'ক্যাপচার হচ্ছে';

  @override
  String get capturingPhotos => 'ছবি ক্যাপচার হচ্ছে';

  @override
  String get willSyncAutomatically => 'স্বয়ংক্রিয়ভাবে সিঙ্ক হবে';

  @override
  String get enableLocationTitle => 'অবস্থান সক্ষম করুন';

  @override
  String get enableLocationDescription => 'নিকটবর্তী Bluetooth ডিভাইস খুঁজতে অবস্থান অনুমতি প্রয়োজন।';

  @override
  String get voiceRecordingFound => 'রেকর্ডিং পাওয়া গেছে';

  @override
  String get transcriptionConnecting => 'ট্রান্সক্রিপশন সংযুক্ত করা হচ্ছে…';

  @override
  String get transcriptionReconnecting => 'ট্রান্সক্রিপশন পুনরায় সংযোগ করা হচ্ছে…';

  @override
  String get transcriptionUnavailable => 'ট্রান্সক্রিপশন অনুপলব্ধ';

  @override
  String get audioOutput => 'অডিও আউটপুট';

  @override
  String get firmwareWarningTitle => 'গুরুত্বপূর্ণ: আপডেটের আগে পড়ুন';

  @override
  String get firmwareFormatWarning =>
      'এই ফার্মওয়্যার SD কার্ড ফরম্যাট করবে। আপগ্রেড করার আগে দয়া করে নিশ্চিত করুন যে সমস্ত অফলাইন ডেটা সিঙ্ক হয়েছে।\n\nএই সংস্করণ ইনস্টল করার পর যদি লাল আলো জ্বলতে দেখেন, চিন্তা করবেন না। শুধু ডিভাইসটি অ্যাপের সাথে সংযুক্ত করুন এবং এটি নীল হয়ে যাওয়া উচিত। লাল আলো মানে ডিভাইসের ঘড়ি এখনও সিঙ্ক হয়নি।';

  @override
  String get continueAnyway => 'চালিয়ে যান';

  @override
  String get tasksClearCompleted => 'সম্পন্নগুলো মুছুন';

  @override
  String get tasksSelectAll => 'সব নির্বাচন করুন';

  @override
  String tasksDeleteSelected(int count) {
    return '$countটি কাজ মুছুন';
  }

  @override
  String get tasksMarkComplete => 'সম্পন্ন হিসেবে চিহ্নিত';

  @override
  String get appleHealthManageNote =>
      'Omi অ্যাপলের HealthKit ফ্রেমওয়ার্কের মাধ্যমে Apple Health-এ অ্যাক্সেস করে। আপনি যেকোনো সময় iOS সেটিংস থেকে অ্যাক্সেস প্রত্যাহার করতে পারেন।';

  @override
  String get appleHealthConnectCta => 'Apple Health-এ সংযুক্ত করুন';

  @override
  String get appleHealthDisconnectCta => 'Apple Health সংযোগ বিচ্ছিন্ন করুন';

  @override
  String get appleHealthConnectedBadge => 'সংযুক্ত';

  @override
  String get appleHealthFeatureChatTitle => 'আপনার স্বাস্থ্য নিয়ে চ্যাট করুন';

  @override
  String get appleHealthFeatureChatDesc => 'Omi-কে আপনার পদক্ষেপ, ঘুম, হৃদস্পন্দন ও ব্যায়াম সম্পর্কে জিজ্ঞাসা করুন।';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'শুধুমাত্র পড়ার অ্যাক্সেস';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi কখনই Apple Health-এ লেখে না বা আপনার ডেটা পরিবর্তন করে না।';

  @override
  String get appleHealthFeatureSecureTitle => 'সুরক্ষিত সিঙ্ক';

  @override
  String get appleHealthFeatureSecureDesc => 'আপনার Apple Health ডেটা ব্যক্তিগতভাবে আপনার Omi অ্যাকাউন্টে সিঙ্ক হয়।';

  @override
  String get appleHealthDeniedTitle => 'Apple Health অ্যাক্সেস অস্বীকৃত';

  @override
  String get appleHealthDeniedBody =>
      'Omi-র আপনার Apple Health ডেটা পড়ার অনুমতি নেই। iOS সেটিংস → Privacy & Security → Health → Omi-তে এটি সক্ষম করুন।';

  @override
  String get deleteFlowReasonTitle => 'আপনি কেন চলে যাচ্ছেন?';

  @override
  String get deleteFlowReasonSubtitle => 'আপনার মতামত আমাদের সবার জন্য Omi-কে উন্নত করতে সাহায্য করে।';

  @override
  String get deleteReasonPrivacy => 'গোপনীয়তা সংক্রান্ত উদ্বেগ';

  @override
  String get deleteReasonNotUsing => 'যথেষ্ট ব্যবহার করছি না';

  @override
  String get deleteReasonMissingFeatures => 'আমার প্রয়োজনীয় ফিচার নেই';

  @override
  String get deleteReasonTechnicalIssues => 'অনেক প্রযুক্তিগত সমস্যা';

  @override
  String get deleteReasonFoundAlternative => 'অন্য কিছু ব্যবহার করছি';

  @override
  String get deleteReasonTakingBreak => 'শুধু একটু বিরতি নিচ্ছি';

  @override
  String get deleteReasonOther => 'অন্যান্য';

  @override
  String get deletePauseInsteadTitle => 'এর বদলে Omi পজ করবেন?';

  @override
  String get deletePauseInsteadSubtitle => 'রেকর্ডিং বন্ধ করুন, সবকিছু রেখে দিন। যেকোনো সময় ফিরে আসুন।';

  @override
  String get deletePauseRecordingLine => 'রেকর্ডিং বন্ধ হবে। আপনি দূরে থাকলে নতুন কিছু রেকর্ড হবে না।';

  @override
  String get deletePauseKeepLine => 'আপনার স্মৃতি, কথোপকথন এবং অ্যাপগুলো ঠিক যেমন আছে তেমনই থাকবে।';

  @override
  String get deletePauseReturnLine =>
      'আপনি সাইন ইন অবস্থায় থাকবেন। যেকোনো সময় রেকর্ডিং আবার শুরু করতে পারবেন। আপনার সাবস্ক্রিপশন অপরিবর্তিতভাবে চলবে।';

  @override
  String get pauseOmiButton => 'Omi পজ করুন';

  @override
  String get continueDeletingButton => 'মুছে ফেলা চালিয়ে যান';

  @override
  String get deleteFlowFeedbackTitle => 'আরও বলুন';

  @override
  String get deleteFlowFeedbackSubtitle => 'কী হলে Omi আপনার জন্য কাজ করত?';

  @override
  String get deleteFlowFeedbackHint => 'ঐচ্ছিক — আপনার চিন্তা আমাদের আরও ভাল পণ্য তৈরি করতে সাহায্য করে।';

  @override
  String get deleteFlowConfirmTitle => 'আপনার অ্যাকাউন্ট মুছবেন?';

  @override
  String get deleteFlowConfirmSubtitle => 'এটি পূর্বাবস্থায় ফেরানো যাবে না, সাপোর্টও পারবে না।';

  @override
  String get deleteConsequenceSubscription => 'যেকোনো সক্রিয় সাবস্ক্রিপশন বাতিল হবে।';

  @override
  String get deleteConsequenceNoRecovery => 'আপনার অ্যাকাউন্ট পুনরুদ্ধার করা যাবে না — সাপোর্টও পারবে না।';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং এখনও প্রক্রিয়াকরণ হচ্ছে। এখন মুছে ফেললে সেগুলো হারিয়ে যাবে।',
      one: '১টি রেকর্ডিং এখনও প্রক্রিয়াকরণ হচ্ছে। এখন মুছে ফেললে এটি হারিয়ে যাবে।',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'আপনার অ্যাকাউন্ট পুনরুদ্ধার করতে $days দিনের মধ্যে আবার সাইন ইন করুন।',
      one: 'আপনার অ্যাকাউন্ট পুনরুদ্ধার করতে ১ দিনের মধ্যে আবার সাইন ইন করুন।',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'নিশ্চিত করতে DELETE টাইপ করুন';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'অ্যাকাউন্ট স্থায়ীভাবে মুছুন';

  @override
  String get keepMyAccount => 'আমার অ্যাকাউন্ট রাখুন';

  @override
  String get deleteAccountFailed => 'আপনার অ্যাকাউন্ট মুছে ফেলা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get planUpdate => 'প্ল্যান আপডেট';

  @override
  String get upgradeYourPlan => 'আপনার প্ল্যান আপগ্রেড করুন';

  @override
  String get youAreOnAPaidPlan => 'আপনি একটি পেইড প্ল্যানে আছেন।';

  @override
  String get chatTitle => 'চ্যাট';

  @override
  String get chatMessages => 'বার্তা';

  @override
  String get unlimitedChatThisMonth => 'এই মাসে সীমাহীন চ্যাট বার্তা';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used / $limit কম্পিউট বাজেট ব্যবহৃত';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return 'এই মাসে $used / $limit বার্তা ব্যবহৃত';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit ব্যবহৃত';
  }

  @override
  String get chatLimitReachedUpgrade => 'চ্যাট সীমা পৌঁছেছে। আরও বার্তার জন্য আপগ্রেড করুন।';

  @override
  String get chatLimitReachedTitle => 'চ্যাট সীমা পৌঁছেছে';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return '$plan প্ল্যানে আপনি $limitDisplay এর মধ্যে $used ব্যবহার করেছেন।';
  }

  @override
  String resetsInDays(int count) {
    return '$count দিনে রিসেট হবে';
  }

  @override
  String resetsInHours(int count) {
    return '$count ঘণ্টায় রিসেট হবে';
  }

  @override
  String get resetsSoon => 'শীঘ্রই রিসেট হবে';

  @override
  String get upgradePlan => 'প্ল্যান আপগ্রেড করুন';

  @override
  String get billingMonthly => 'মাসিক';

  @override
  String get billingYearly => 'বার্ষিক';

  @override
  String savePercent(int percent) {
    return '~$percent% সাশ্রয়';
  }

  @override
  String get popular => 'জনপ্রিয়';

  @override
  String get currentPlan => 'বর্তমান';

  @override
  String neoSubtitle(int count) {
    return 'মাসে $countটি প্রশ্ন';
  }

  @override
  String operatorSubtitle(int count) {
    return 'মাসে $countটি প্রশ্ন';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'চ্যাট: $used / $limit এই মাসে ব্যবহৃত';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'চ্যাট: $used এই মাসে ব্যবহৃত';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'চ্যাট: $used / $limit বার্তা এই মাসে';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'চ্যাট: $used বার্তা এই মাসে';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'আপনি আপনার মাসিক সীমায় পৌঁছেছেন। বিনা সীমাবদ্ধতায় Omi-এর সাথে চ্যাট চালিয়ে যেতে আপগ্রেড করুন।';

  @override
  String get voiceResponseAudio => 'Omi-র উত্তর জোরে পড়ুন';

  @override
  String get voiceResponseMode => 'ভয়েস প্রতিক্রিয়া';

  @override
  String get voiceResponseModeTitle => 'কখন উত্তর বলা হবে';

  @override
  String get voiceResponseOff => 'বন্ধ';

  @override
  String get voiceResponseHeadphonesOnly => 'শুধু হেডফোন';

  @override
  String get voiceResponseAlways => 'সর্বদা';

  @override
  String get agreeAndContinue => 'সম্মত হই এবং চালিয়ে যান';

  @override
  String get startVoiceRecording => 'ভয়েস রেকর্ডিং শুরু করুন';

  @override
  String get startCallRecording => 'কল রেকর্ডিং শুরু করুন';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'ভয়েস মোড';

  @override
  String get quickActionAskOmi => 'Omi কে যেকোনো কিছু জিজ্ঞেস করুন';

  @override
  String get record => 'রেকর্ড';

  @override
  String get stop => 'থামান';

  @override
  String get recordWithPhoneMic => 'ফোনের মাইক্রোফোন দিয়ে রেকর্ড করুন';

  @override
  String get recordWithPhoneMicSubtitle => 'এই ফোনের মাইক্রোফোন দিয়ে রেকর্ড ও ট্রান্সক্রাইব করুন';

  @override
  String get phoneCall => 'ফোন কল';

  @override
  String get phoneCallSubtitle => 'লাইভ ট্রান্সক্রিপশন সহ কল রেকর্ড করুন';

  @override
  String get searchActionItems => 'কাজ অনুসন্ধান করুন';

  @override
  String get selectActionItems => 'একাধিক নির্বাচন';

  @override
  String chooseExportDestination(int count) {
    return '$countটি আইটেম রপ্তানি করুন…';
  }

  @override
  String get bulkExportInProgress => 'রপ্তানি হচ্ছে…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return '$countটি $platform-এ রপ্তানি হয়েছে';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return '$total-এর মধ্যে $successটি $platform-এ রপ্তানি হয়েছে';
  }

  @override
  String get showCompletedTasks => 'সম্পন্ন দেখান';

  @override
  String get hideCompletedTasks => 'সম্পন্ন লুকান';

  @override
  String get selectAllTasksMenu => 'সমস্ত নির্বাচন';

  @override
  String get connectTaskAppToExport => 'রপ্তানি করতে সেটিংসে একটি টাস্ক অ্যাপ সংযুক্ত করুন';

  @override
  String get connectAction => 'সংযুক্ত করুন';

  @override
  String get deselectAllTasksMenu => 'সমস্ত নির্বাচন বাতিল';

  @override
  String get bulkExportAlreadyExported => 'নির্বাচিত সব কাজ ইতিমধ্যেই রপ্তানি করা হয়েছে';

  @override
  String get bulkDeleteFailed => 'কাজগুলো মুছে ফেলা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get deleteRecap => 'রিক্যাপ মুছুন';

  @override
  String get deleteRecapConfirmTitle => 'এই রিক্যাপ মুছবেন?';

  @override
  String get deleteRecapConfirmBody => 'এই রিক্যাপটি স্থায়ীভাবে সরানো হবে। সেদিনের মূল কথোপকথন প্রভাবিত হবে না।';

  @override
  String get deleteRecapAction => 'মুছুন';

  @override
  String get recapDeletedSnackbar => 'রিক্যাপ মুছে ফেলা হয়েছে';

  @override
  String get recapDeleteFailed => 'রিক্যাপ মুছে ফেলা যায়নি। পরে আবার চেষ্টা করুন।';

  @override
  String get syncStatusBackedUp => 'ব্যাকআপ হয়েছে';

  @override
  String get syncStatusBackingUp => 'সিঙ্ক করা হচ্ছে…';

  @override
  String get syncStatusWaiting => 'সিঙ্কের অপেক্ষায়';

  @override
  String get syncStatusAutoUploadOff => 'স্বয়ংক্রিয় আপলোড বন্ধ';

  @override
  String get autoUploadOffCustomStt =>
      'আপনি নিজের ট্রান্সক্রিপশন প্রদানকারী ব্যবহার করেন বলে স্বয়ংক্রিয় আপলোড বন্ধ আছে। “সিঙ্ক করুন” এই রেকর্ডিংগুলি Omi-তে পাঠায়।';

  @override
  String get autoUploadOffAutoSync =>
      '“স্বয়ংক্রিয় সিঙ্ক” বন্ধ থাকায় স্বয়ংক্রিয় আপলোড বন্ধ আছে। “সিঙ্ক করুন” এই রেকর্ডিংগুলি Omi-তে পাঠায়।';

  @override
  String get syncStatusRetrying => 'প্রক্রিয়া করা যায়নি — আবার চেষ্টা চলছে';

  @override
  String get syncStatusFailed => 'আপলোড ব্যর্থ হয়েছে';

  @override
  String get syncStatusFileUnavailable => 'ফাইল অনুপলব্ধ';

  @override
  String get noRecordingsYet => 'এখনও কোনো রেকর্ডিং নেই';

  @override
  String get syncInProgress => 'সিঙ্ক চলছে';

  @override
  String get syncStatusUploaded => 'আপলোড হয়েছে · Omi-তে প্রক্রিয়াধীন';

  @override
  String get deleteWhileProcessingTitle => 'এখনও প্রক্রিয়াধীন';

  @override
  String get deleteWhileProcessingMessage =>
      'এই রেকর্ডিংটি ইতিমধ্যে আপলোড হয়েছে এবং Omi এটি প্রক্রিয়া করছে। এখানে মুছলে ফোনের কপিটি মুছে যাবে। প্রক্রিয়াকরণ ব্যর্থ হলে Omi এই ফোন থেকে আবার চেষ্টা করতে পারবে না।';

  @override
  String get syncCardAllBackedUp => 'সব রেকর্ডিং সিঙ্ক হয়েছে';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং সিঙ্কের জন্য প্রস্তুত',
      one: '1টি রেকর্ডিং সিঙ্কের জন্য প্রস্তুত',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Omi-তে প্রক্রিয়াজাত হচ্ছে…';

  @override
  String get syncCardWaitingInternet => 'ইন্টারনেটের জন্য অপেক্ষা';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিংয়ের প্রতি মনোযোগ প্রয়োজন',
      one: '১টি রেকর্ডিংয়ের প্রতি মনোযোগ প্রয়োজন',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'রেকর্ডিংগুলো আপনার ডিভাইস থেকে এই ফোনে স্থানান্তরিত হয় এবং স্থানীয়ভাবে সংরক্ষিত হয়, এরপর Omi এর সার্ভারে আপলোড করা হয় যেখানে সেগুলো প্রতিলিপি করা হয় এবং কথোপকথনে পরিণত হয়।';

  @override
  String get syncStepUpload => 'সিঙ্ক';

  @override
  String get syncStepUploadDesc => 'আপনার রেকর্ডিং Omi-এর সার্ভারে পাঠানো হয়';

  @override
  String get syncStepProcess => 'ট্রান্সক্রিপশন';

  @override
  String get syncStepProcessDesc => 'Omi অডিওকে কথোপকথনে রূপ দেয়';

  @override
  String get syncStepBackedUp => 'কথোপকথন প্রস্তুত';

  @override
  String get syncStepBackedUpDesc => 'কথোপকথন-এ খুঁজে পাবেন';

  @override
  String get syncFailureFootnote =>
      'প্রক্রিয়াজাতকরণ ব্যর্থ হলে, পরবর্তী সিঙ্কে রেকর্ডিংটি স্বয়ংক্রিয়ভাবে পুনরায় চেষ্টা করা হয়।';

  @override
  String get syncStatusConversationCreated => 'কথোপকথন তৈরি হয়েছে';

  @override
  String get syncCardUploadingTitle => 'Omi-তে আপলোড হচ্ছে';

  @override
  String get syncCardDownloadingTitle => 'আপনার ডিভাইস থেকে ডাউনলোড হচ্ছে';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'আপনার ডিভাইসে';

  @override
  String get syncStatusDownloadingFromDevice => 'আপনার ডিভাইস থেকে ডাউনলোড হচ্ছে';

  @override
  String get noSyncedRecordingsYet => 'এখনও কোনো সিঙ্ক করা রেকর্ডিং নেই';

  @override
  String get morePaymentMethodsComingSoon => 'শীঘ্রই আরও পেমেন্ট পদ্ধতি আসছে';

  @override
  String get syncProcessingBackgroundHint => 'এটি ব্যাকগ্রাউন্ডে চলতে থাকে — আপনি এই স্ক্রিন থেকে চলে যেতে পারেন।';

  @override
  String get syncCardRateLimited => 'ন্যায্য ব্যবহারের সীমা পৌঁছেছে — সিঙ্ক স্বয়ংক্রিয়ভাবে আবার শুরু হবে';

  @override
  String get syncCardThrottlePaused => 'সিঙ্ক সাময়িকভাবে থামানো হয়েছে — এটি স্বয়ংক্রিয়ভাবে আবার শুরু হবে';

  @override
  String get syncCardBackendBusy => 'আপলোড আপাতত থামানো হয়েছে';

  @override
  String get syncCardPausedOnPhone => 'আপনার অডিও এই ফোনে সংরক্ষিত আছে।';

  @override
  String get unableToDetermineFirmwareVersion => 'বর্তমান ফার্মওয়্যার সংস্করণ নির্ধারণ করা যায়নি';

  @override
  String get applyCodeToCurrentPlan => 'বর্তমান প্ল্যানে প্রয়োগ করুন';

  @override
  String get monthlyProCodeOnly => 'এই কোডটি Omi Pro-এর মাসিক প্ল্যানের জন্য।';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'আপনার বর্তমান প্ল্যানে কোড প্রয়োগ হয়েছে।',
        'refused': 'এই কোড প্রয়োগ করা যাচ্ছে না। কোড এবং প্রয়োজনীয় প্ল্যান যাচাই করুন।',
        'conflict': 'কোড ইতিমধ্যে ব্যবহৃত বা আপনার প্ল্যানে ইতিমধ্যে ছাড় আছে।',
        'rateLimited': 'অনেকবার চেষ্টা হয়েছে। অপেক্ষা করে পরে চেষ্টা করুন।',
        'other': 'কোড প্রয়োগ করা যায়নি। আবার চেষ্টা করুন।',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'প্রোমো কোড';

  @override
  String get enterPromoCode => 'প্রোমো কোড লিখুন';

  @override
  String get invalidPromotionCode => 'অবৈধ প্রোমো কোড।';

  @override
  String get backgroundModeTitle => 'ব্যাকগ্রাউন্ড মোড';

  @override
  String get backgroundModeDescription => 'অ্যাপ সম্পূর্ণ বন্ধ থাকলেও আপনার Omi রেকর্ডিং চালু রাখুন।';

  @override
  String get backgroundModeUnavailable =>
      'কোনো সামঞ্জস্যপূর্ণ ডিভাইস সংযুক্ত না থাকায় ব্যাকগ্রাউন্ড মোড উপলভ্য নয়। এই ফিচারটি ব্যবহার করতে একটি Omi, OpenGlass বা Friend Pendant ডিভাইস সংযুক্ত করুন।';

  @override
  String get regenerateRecap => 'রিক্যাপ পুনরায় তৈরি করুন';

  @override
  String get recapRegeneratedSnackbar => 'রিক্যাপ পুনরায় তৈরি হয়েছে';

  @override
  String get recapRegenerateFailed => 'রিক্যাপ পুনরায় তৈরি করা যায়নি। পরে আবার চেষ্টা করুন।';

  @override
  String get recapRegenerateCooldown => 'পুনরায় তৈরি করার আগে কয়েক সেকেন্ড অপেক্ষা করুন।';

  @override
  String get recapRegenerateNoConversations => 'এই দিনের জন্য সংক্ষেপ করার কোনো কথোপকথন নেই।';

  @override
  String get syncCustomSttWarningTitle => 'সিঙ্ক Omi-এর ট্রান্সক্রিপশন ব্যবহার করে';

  @override
  String get syncCustomSttWarningMessage =>
      'আপনি নিজের ট্রান্সক্রিপশন প্রদানকারী ব্যবহার করেন। এই রেকর্ডিংগুলি সিঙ্ক করলে সেগুলি Omi-এর সার্ভারে ট্রান্সক্রাইব হবে এবং আপনার প্ল্যানের ট্রান্সক্রিপশন সীমার মধ্যে গণনা হবে।';

  @override
  String get transcribeLaterTitle => 'পরে ট্রান্সক্রাইব করুন';

  @override
  String get transcribeLaterDescription => 'এখন রেকর্ড করুন, যখন চান ট্রান্সক্রাইব করুন। ততক্ষণ অডিও আপনার ফোনে থাকে।';

  @override
  String get transcribeLaterNote =>
      'ফোনের মাইক্রোফোন, Omi এবং Limitless ডিভাইসের সঙ্গে কাজ করে। আপনি আপলোড করার সিদ্ধান্ত না নেওয়া পর্যন্ত অডিও আপনার ফোনেই থাকে।';

  @override
  String get transcribeLaterStorageFull =>
      'আপনার ফোনে জায়গা কম থাকায় রেকর্ডিং সাময়িকভাবে বন্ধ রাখা হয়েছে। কিছু জায়গা খালি করুন অথবা আপনার রেকর্ডিংগুলো আপলোড করুন, তাহলে এটি আপনাআপনি আবার শুরু হবে।';

  @override
  String get recordingMode => 'রেকর্ডিং মোড';

  @override
  String get captureModeLater => 'পরে';

  @override
  String get captureModeLiveDescription => 'আপনি কথা বলার সাথে সাথে রিয়েল-টাইমে ট্রান্সক্রাইব করুন।';

  @override
  String get captureModeLaterDescription => 'এখন অডিও সংরক্ষণ করুন এবং যখন খুশি ট্রান্সক্রাইব করুন।';

  @override
  String get unmute => 'আনমিউট করুন';

  @override
  String get newRecording => 'নতুন রেকর্ডিং';

  @override
  String get transcribeLaterPaused => 'বিরতি দেওয়া হয়েছে — অডিও রেকর্ড করা হচ্ছে না';

  @override
  String get memoryThisDevice => 'এই ডিভাইস';

  @override
  String get memoryThisIphone => 'এই iPhone';

  @override
  String get memoryThisPhone => 'এই ফোন';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Omi কীভাবে ব্যবহার করবেন';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Omi-কে একটি প্রশ্ন করুন';

  @override
  String get deviceOnboardingAskQuestionSubtitle => 'একবার বোতাম চাপুন, আপনার প্রশ্ন বলুন, তারপর শেষ হলে আবার চাপুন';

  @override
  String get deviceOnboardingProcessingQuestion => 'ভাবছে…';

  @override
  String get deviceOnboardingListening => 'শুনছি…';

  @override
  String get deviceOnboardingTurnOffTitle => 'বন্ধ করুন';

  @override
  String get deviceOnboardingTurnOnTitle => 'চালু করুন';

  @override
  String get deviceOnboardingTurnOffSubtitle => '৩ সেকেন্ড বোতামটি চেপে ধরে রাখুন';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'আবার চালু করতে বোতামটি চাপুন';

  @override
  String get deviceOnboardingHoldButtonHint => 'আলো নিভে না যাওয়া পর্যন্ত বোতামটি শক্ত করে চেপে ধরে রাখুন';

  @override
  String get deviceOnboardingStatusConnected => 'সংযুক্ত';

  @override
  String get deviceOnboardingStatusConnectedDone => 'সংযুক্ত হয়েছে!';

  @override
  String get deviceOnboardingStatusDisconnected => 'সংযোগ বিচ্ছিন্ন';

  @override
  String get deviceOnboardingStatusTurningOff => 'বন্ধ করা হচ্ছে…';

  @override
  String get deviceRecordingAfterSetup => 'সেটআপ শেষে রেকর্ডিং শুরু করতে Omi বোতাম দুবার চাপুন।';

  @override
  String get deviceRecordingAutomatic => 'সব সময়';

  @override
  String get deviceRecordingAutomaticHint => 'Omi স্বয়ংক্রিয়ভাবে রেকর্ড করে।';

  @override
  String get deviceRecordingChoiceFailed =>
      'Omi রেকর্ড করছে কিনা তা নিশ্চিত হওয়া যায়নি। আপনার সংযোগ পরীক্ষা করে আবার চেষ্টা করুন।';

  @override
  String get deviceRecordingChoiceTitle => 'Omi কখন রেকর্ড করবে?';

  @override
  String get deviceRecordingOnDemand => 'প্রয়োজনমতো';

  @override
  String get deviceRecordingOnDemandHint =>
      'ফোন সংযুক্ত থাকলে রেকর্ডিং শুরু করতে বা বিরতি দিতে Omi-এর বোতাম দুবার চাপুন।';

  @override
  String get deviceOnboardingDoubleTapTitle => 'ডাবল ট্যাপ কাস্টমাইজ করুন';

  @override
  String get deviceOnboardingEndConversation => 'কথোপকথন শেষ করুন';

  @override
  String get deviceOnboardingEndConversationDesc => 'এই কথোপকথন সংরক্ষণ করে নতুনটি শুরু করে';

  @override
  String get deviceOnboardingMuteUnmute => 'মিউট / আনমিউট';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'মাইক্রোফোন চালু বা বন্ধ করুন';

  @override
  String get deviceOnboardingStarConversation => 'চলমান কথোপকথন স্টার করুন';

  @override
  String get deviceOnboardingStarConversationDesc => 'কথোপকথনটি গুরুত্বপূর্ণ হিসেবে চিহ্নিত করুন';

  @override
  String get deviceOnboardingSingleTapHint => 'এটি একবার ট্যাপ ছিল — দ্রুত দুবার ট্যাপ করে দেখুন!';

  @override
  String get deviceOnboardingTryDoubleTap => 'এখনই করে দেখুন! আপনার Omi-তে ডাবল ট্যাপ করুন';

  @override
  String get deviceOnboardingContinue => 'চালিয়ে যান';

  @override
  String get deviceOnboardingFinish => 'সম্পন্ন করুন';

  @override
  String get deviceOnboardingIntroTitle => 'আপনার Omi-কে জানুন';

  @override
  String get deviceOnboardingIntroSubtitle => 'একটি সংক্ষিপ্ত হাতে-কলমে পরিচিতি।';

  @override
  String get deviceOnboardingIntroDuration => 'প্রায় ২ মিনিট';

  @override
  String quoteJumpToTime(String duration) {
    return '$duration-এ যান';
  }

  @override
  String get quoteShowSources => 'উৎস দেখান';

  @override
  String get jumpToLatestMessage => 'সর্বশেষ বার্তায় যান';

  @override
  String get latest => 'সর্বশেষ';

  @override
  String get flashFirmware => 'ফার্মওয়্যার ফ্ল্যাশ করুন';

  @override
  String get pendantRecordingTitle => 'পেনড্যান্টে রেকর্ডিং চলছে';

  @override
  String get pendantRecordingNote =>
      'আপনার পেনড্যান্ট নিজে থেকেই রেকর্ড করছে। অ্যাপ খোলা থাকাকালীন রেকর্ডিং আপনার ফোনে সিঙ্ক হয়।';

  @override
  String get pendantSyncingRecordings => 'আপনার পেনড্যান্ট থেকে রেকর্ডিং সিঙ্ক হচ্ছে…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes মিনিট সংরক্ষিত';
  }

  @override
  String get pendantStorageAlmostFull => 'পেনড্যান্টের স্টোরেজ প্রায় পূর্ণ — সিঙ্ক করতে অ্যাপটি খোলা রাখুন।';

  @override
  String get connectRayBanMeta => 'Ray-Ban Meta সংযুক্ত করুন';

  @override
  String get raybanMetaSetupDescription =>
      'কথোপকথন এবং ভিজ্যুয়াল প্রসঙ্গের জন্য আপনার Ray-Ban Meta চশমা Omi ক্যাপচার ডিভাইস হিসেবে ব্যবহার করুন। Omi আপনার চশমা লিঙ্ক করতে Meta AI অ্যাপ খুলবে।';

  @override
  String get raybanMetaOpenMetaAI => 'Meta AI-এর মাধ্যমে সংযুক্ত করুন';

  @override
  String get raybanMetaWaitingForMetaAI => 'Meta AI অ্যাপে সংযোগ সম্পূর্ণ করুন, তারপর এখানে ফিরে আসুন।';

  @override
  String get raybanMetaCheckAgain => 'আবার পরীক্ষা করুন';

  @override
  String get raybanMetaAllowCamera => 'চশমায় ক্যামেরা অনুমতি দিন';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi আপনার কথোপকথনে ছবি যোগ করতে আপনার চশমার ক্যামেরা ব্যবহার করে। আপনি এটি এড়িয়ে গিয়ে শুধুমাত্র অডিও ব্যবহার করতে পারেন।';

  @override
  String get raybanMetaSkipForNow => 'আপাতত এড়িয়ে যান';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta শুধুমাত্র অডিও মোড';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Omi-এর এই সংস্করণটি Bluetooth-এর মাধ্যমে আপনার চশমার মাইক্রোফোন ব্যবহার করতে পারে। ছবি ক্যাপচারের জন্য Omi-এর Meta ডেভেলপার বিল্ড প্রয়োজন।';

  @override
  String get raybanMetaMusicPauseNote => 'চশমার মাইক্রোফোন ব্যবহারের সময় আপনার ফোনের সঙ্গীত থেমে যায়।';

  @override
  String get raybanMetaContinue => 'চালিয়ে যান';

  @override
  String get raybanMetaCapturePhoto => 'ছবি তুলুন';

  @override
  String get raybanMetaPhotoRequested => 'ছবির অনুরোধ করা হয়েছে — এটি আপনার কথোপকথনে প্রদর্শিত হবে।';

  @override
  String get raybanMetaMicrophoneReady => 'মাইক্রোফোন প্রস্তুত';

  @override
  String get raybanMetaImageCaptureReady => 'ছবি ক্যাপচার প্রস্তুত';

  @override
  String get raybanMetaImageCaptureUnavailable => 'শুধুমাত্র অডিও মোডে অনুপলব্ধ';

  @override
  String get raybanMetaCamera => 'ক্যামেরা';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Ray-Ban Meta-তে সংযোগ করতে ত্রুটি: $error';
  }

  @override
  String get deviceStorageTitle => 'ডিভাইস স্টোরেজ';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% পূর্ণ';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$total-এর মধ্যে $used ব্যবহৃত';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free খালি';
  }

  @override
  String get deviceStorageNearlyFull => 'ডিভাইস প্রায় পূর্ণ — জায়গা খালি করতে সিঙ্ক করুন।';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'সংযোগ নেই — স্থানীয়ভাবে রেকর্ড করা হচ্ছে। আপনি আবার অনলাইনে এলে এটি ট্রান্সক্রাইব করা হবে।';

  @override
  String get dataEncryptedBanner =>
      'আপনার ডেটা ডিফল্টরূপে শক্তিশালী এনক্রিপশন দিয়ে সুরক্ষিত, এবং এটি কীভাবে সংরক্ষণ ও ব্যবহার করা হয় তা আপনি নিয়ন্ত্রণ করেন।';

  @override
  String get sttModelAccuracy => 'নির্ভুলতা';

  @override
  String get whisperModelSizeBase => 'বেস';

  @override
  String get cloudTranscription => 'ক্লাউড ট্রান্সক্রিপশন';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'মডেল মুছুন';

  @override
  String get deleteOnDeviceModelConfirm => 'এই মডেলটি মুছবেন?';

  @override
  String get onDeviceModelDownloaded => 'ডাউনলোড হয়েছে';

  @override
  String get sttModelFaster => 'দ্রুততর';

  @override
  String get sttFilterAuto => 'স্বয়ংক্রিয়';

  @override
  String get sttModelHigher => 'বেশি';

  @override
  String get whisperModelSizeLarge => 'বড়';

  @override
  String get sttModelLower => 'কম';

  @override
  String get whisperModelSizeMedium => 'মাঝারি';

  @override
  String get onDeviceModelDeleted => 'মডেল মুছে ফেলা হয়েছে';

  @override
  String get onDeviceModelDownloadFailed => 'মডেল ডাউনলোড ব্যর্থ হয়েছে';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Whisper মডেল ডাউনলোড করা যায়নি। অনুগ্রহ করে আবার চেষ্টা করুন।';

  @override
  String get onDeviceModelDownloadSuccess => 'মডেল ডাউনলোড হয়েছে';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Whisper মডেল সফলভাবে ডাউনলোড হয়েছে';

  @override
  String get onDeviceModelSize => 'মডেলের আকার';

  @override
  String get sttNone => 'কোনোটি নয়';

  @override
  String get onDeviceTranscription => 'ডিভাইসে ট্রান্সক্রিপশন';

  @override
  String get onDeviceTranscriptionDesc => 'ট্রান্সক্রিপশন আপনার ডিভাইসেই স্থানীয়ভাবে প্রক্রিয়া করা হয়';

  @override
  String get sttModelSlower => 'ধীরতর';

  @override
  String get whisperModelSizeSmall => 'ছোট';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'স্পিচ-টু-টেক্সট প্রদানকারী';

  @override
  String get speechToTextProviderDesc => 'ট্রান্সক্রিপশনের জন্য ব্যবহৃত পরিষেবা বেছে নিন';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'গতি';

  @override
  String get whisperModelSizeTiny => 'অতি ছোট';

  @override
  String get transcriptionLanguage => 'ট্রান্সক্রিপশনের ভাষা';

  @override
  String get transcriptionLanguageDesc => 'কথা ট্রান্সক্রিপশনের জন্য ভাষা বেছে নিন';

  @override
  String get whisperModel => 'Whisper মডেল';

  @override
  String get whisperModelDesc => 'ডিভাইসে ট্রান্সক্রিপশনের জন্য মডেল বেছে নিন';

  @override
  String get downgradeToFreemiumTitle => 'বিনামূল্যের প্ল্যানে ডাউনগ্রেড করবেন?';

  @override
  String get downgradeLimitationsHeading => 'আপনি এই সীমাবদ্ধতাগুলির সম্মুখীন হবেন:';

  @override
  String get downgradeLimitBattery => '৭ গুণ বেশি ব্যাটারি খরচ';

  @override
  String get downgradeLimitQuality => '৩০% কম ট্রান্সক্রিপশন মান';

  @override
  String get downgradeLimitDelay => '৫-৭ সেকেন্ড বিলম্ব';

  @override
  String get downgradeLimitSpeakers => 'বক্তা শনাক্ত করা যাবে না';

  @override
  String get downgradeAnyway => 'তবুও ডাউনগ্রেড করুন';

  @override
  String get googleCalendarNotConnected => 'Google ক্যালেন্ডার সংযুক্ত নয়';

  @override
  String get googleCalendarConnectPrompt =>
      'কথোপকথনকে ক্যালেন্ডার ইভেন্টের সাথে লিঙ্ক করতে আপনার Google ক্যালেন্ডার সংযুক্ত করুন।';

  @override
  String linkedToEvent(String title) {
    return '“$title”-এর সাথে লিঙ্ক করা হয়েছে';
  }

  @override
  String get failedToLinkCalendarEvent => 'ক্যালেন্ডার ইভেন্ট লিঙ্ক করা যায়নি';

  @override
  String get thanksForYourFeedback => 'আপনার মতামতের জন্য ধন্যবাদ!';

  @override
  String get copyMessage => 'বার্তা অনুলিপি করুন';

  @override
  String get searchSettings => 'সেটিংস অনুসন্ধান করুন';

  @override
  String get errorLoadingAudio => 'অডিও লোড করতে সমস্যা হয়েছে';

  @override
  String get rayBanMetaMicPickerTitle => 'আপনার Ray-Ban Meta মাইক্রোফোন বেছে নিন';

  @override
  String get rayBanMetaMicPickerDescription =>
      'আপনার চশমার Bluetooth মাইক্রোফোন নির্বাচন করুন। Omi এটি ব্যবহার করার সময় গান থেমে থাকবে।';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'কোনো Bluetooth মাইক্রোফোন পাওয়া যায়নি। iPhone সেটিংসে আপনার চশমা সংযুক্ত করে আবার চেষ্টা করুন।';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth মাইক্রোফোন লোড করা যায়নি। Bluetooth চালু আছে কিনা দেখে আবার চেষ্টা করুন।';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'ওই মাইক্রোফোনে সংযোগ করা যায়নি। iPhone সেটিংসে এটি সংযুক্ত আছে কিনা নিশ্চিত করুন।';

  @override
  String get syncStatusTooOld => 'সিঙ্ক করার জন্য খুব পুরনো — Omi এটি গ্রহণ করতে পারে না';

  @override
  String get planSheetChooseYourPlan => 'আপনার জন্য উপযুক্ত প্ল্যানটি বেছে নিন।';

  @override
  String get availableOnMacMobileWeb => 'Mac, মোবাইল এবং ওয়েবে উপলব্ধ';

  @override
  String get popularBadge => 'জনপ্রিয়';

  @override
  String get worksOnDesktop => 'ডেস্কটপে কাজ করে';

  @override
  String get noDesktopAccess => 'ডেস্কটপে কাজ করে না';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months মাস / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count মাস ফ্রি',
      one: '১ মাস ফ্রি',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro => 'Omi ফ্রি, তবে ফ্রি সংস্করণে কিছু সীমাবদ্ধতা আছে যা আপনার অভিজ্ঞতাকে প্রভাবিত করে:';

  @override
  String get downgradeLimitDelayNotRealTime => '৫-৭ সেকেন্ড বিলম্ব (রিয়েল-টাইম নয়)';

  @override
  String get downgradeToFreemiumAction => 'ফ্রি সংস্করণে নেমে যান';

  @override
  String get getFreeUnlimitedAccess => 'বিনামূল্যে Omi Pro পান';

  @override
  String get shareDataForTraining => 'প্রশিক্ষণের জন্য ডেটা শেয়ার করুন';

  @override
  String get yourRequestUnderReview => 'আপনার অনুরোধ পর্যালোচনাধীন';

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
    return '$title সম্পর্কে';
  }

  @override
  String get askAboutThisConversation => 'এটি সম্পর্কে জিজ্ঞাসা করুন';

  @override
  String get sendRawAudioToOmi => 'Omi-তে কাঁচা অডিও পাঠান';

  @override
  String get sendRawAudioToOmiDescription =>
      'এটি বন্ধ করলে আপনার পরিষেবা প্রদানকারীর প্রতিলিপির সঙ্গে সরাসরি অডিওর কপি পাঠানো বন্ধ হবে। ভয়েসে করা প্রশ্ন ও অন্যান্য ফিচার তখনও Omi-তে অডিও পাঠাতে পারে।';

  @override
  String get findDevice => 'খুঁজুন';

  @override
  String get diagnosticsShareFailed => 'ডায়াগনস্টিকস শেয়ার করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get appDisabledTitle => 'এই অ্যাপটি নিষ্ক্রিয় এবং ইনস্টল করা যাবে না।';

  @override
  String get appDisabledWebhookFailures => 'এর এন্ডপয়েন্ট টানা ৭২ ঘণ্টা ব্যর্থ হয়েছে, তাই ডেলিভারি বন্ধ করা হয়েছে।';

  @override
  String get appDisabledGeneric => 'এটি Omi নিষ্ক্রিয় করেছে।';

  @override
  String get appDisabledOwnerHint =>
      'প্রথমে এন্ডপয়েন্ট ঠিক করুন — পুনরায় সক্রিয় করলে কনফিগার করা প্রতিটি URL আবার যাচাই করা হয়।';

  @override
  String get appReEnable => 'পুনরায় সক্রিয় করুন';

  @override
  String get appReEnableFailedTitle => 'পুনরায় সক্রিয় করা যায়নি';

  @override
  String get appReEnableFailedBody => 'এই অ্যাপটি পুনরায় সক্রিয় করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String appDisabledOn(String date) {
    return '$date তারিখে নিষ্ক্রিয় করা হয়েছে।';
  }

  @override
  String appDisabledLastError(String error) {
    return 'শেষ ত্রুটি: $error';
  }

  @override
  String get prerecordedTranscript => 'প্রি-রেকর্ডেড';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant এখনও রেকর্ড করছে, তাই এর সংরক্ষিত অডিও স্থানান্তর করা যাচ্ছে না। রেকর্ডিং বন্ধ করতে Pendant-এর বোতাম টিপুন, তারপর আবার সিঙ্ক করুন।';

  @override
  String get pendantFullSyncBlocked =>
      'Pendant-এর স্টোরেজ পূর্ণ এবং এটি এখনও রেকর্ডিং মোডে আছে, তাই সংরক্ষিত অডিও স্থানান্তর করা যাচ্ছে না। রেকর্ডিং বন্ধ করতে Pendant-এর বোতাম টিপুন, তারপর আবার সিঙ্ক করুন।';

  @override
  String speechProfileOwnerTitle(String name) {
    return '$name-এর ভয়েস প্রোফাইল';
  }

  @override
  String get play => 'চালান';

  @override
  String get redo => 'আবার রেকর্ড করুন';

  @override
  String get answerWithYourVoice => 'মুখে উত্তর দিন:';

  @override
  String get speechProfileTopicLocation => 'আপনি কোথায় থাকেন?';

  @override
  String get speechProfileTopicWork => 'আপনি কী কাজ করেন?';

  @override
  String get speechProfileTopicGoal => 'আপনার দীর্ঘমেয়াদি লক্ষ্য কী?';

  @override
  String get transcriptionNoAudio => 'ট্রান্সক্রিপশন অডিও গ্রহণ করছে না';

  @override
  String get tapPlusToStartRecording => 'রেকর্ডিং শুরু করতে রেকর্ড বোতাম চাপুন';

  @override
  String get chatBlockTask => 'কাজ';

  @override
  String get chatBlockGoal => 'লক্ষ্য';

  @override
  String get chatBlockConversation => 'কথোপকথন';

  @override
  String get chatBlockMemory => 'স্মৃতি';

  @override
  String get chatBlockPerson => 'ব্যক্তি';

  @override
  String get chatBlockUndone => 'পূর্বাবস্থায় ফেরানো হয়েছে';

  @override
  String get chatBlockUndoFailed => 'এই পরিবর্তনটি পূর্বাবস্থায় ফেরানো যায়নি';

  @override
  String get chatBlockQuestion => 'প্রশ্ন';

  @override
  String get chatBlockOpenInGoals => 'লক্ষ্যে খুলুন';

  @override
  String get chatBlockOpenConversation => 'কথোপকথন খুলুন';

  @override
  String get chatBlockOpenInMemories => 'স্মৃতিতে খুলুন';

  @override
  String get chatBlockUnavailable => 'আর উপলব্ধ নেই';

  @override
  String get chatBlockRecommendedNextSteps => 'প্রস্তাবিত পরবর্তী পদক্ষেপ';

  @override
  String get couldNotLoadMemories => 'স্মৃতি লোড করা যায়নি';

  @override
  String get couldNotLoadKnowledgeGraph => 'নলেজ গ্রাফ লোড করা যায়নি';

  @override
  String get speechToTextUnavailableDesc =>
      'এই মুহূর্তে কথাকে লেখায় রূপান্তর করা যাচ্ছে না। আপনার ইন্টারনেট সংযোগ এবং ডিভাইসের কথোপকথন শনাক্তকরণের সেটিংস পরীক্ষা করে আবার চেষ্টা করুন।';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Omi যেন আপনার কণ্ঠ চিনতে পারে — যেকোনো বিষয়ে প্রায় ৫ সেকেন্ড কথা বলুন।';

  @override
  String get home => 'হোম';

  @override
  String get failedToUpdateBaselineStatus => 'এই স্মৃতি আপডেট করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get unstarConversation => 'কথোপকথন আনস্টার করুন';

  @override
  String get moreOptions => 'আরও বিকল্প';

  @override
  String get filterByDate => 'তারিখ অনুসারে ফিল্টার করুন';

  @override
  String get memoryGraph => 'স্মৃতির গ্রাফ';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'কণ্ঠ শনাক্তকরণের জন্য প্রস্তুত',
        'saved_sample_awaiting_embedding': 'নমুনা সংরক্ষিত, কণ্ঠ প্রক্রিয়াকরণের অপেক্ষায়',
        'not_learned': 'কণ্ঠ শেখা হয়নি',
        'other': 'কণ্ঠের অবস্থা অজানা',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'এই বক্তার পরবর্তী কথাও ট্যাগ করুন';

  @override
  String get updateSummaryWithNewNames => 'নতুন নাম দিয়ে সারাংশ আপডেট করুন';

  @override
  String get syncStatusUnsupportedAudio => 'অডিও পড়া যায়নি — সিঙ্ক করা সম্ভব নয়';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'তুমি আমার জন্য কী করতে পারো?',
        'goal': 'আমাকে একটি লক্ষ্য নির্ধারণে সাহায্য করো',
        'activity': 'আমার সাম্প্রতিক কাজের সারসংক্ষেপ দাও',
        'improve': 'আমি কীভাবে উন্নতি করতে পারি?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'পরের সপ্তাহে';

  @override
  String get clearSearch => 'অনুসন্ধান মুছুন';

  @override
  String get filterBySpeaker => 'বক্তা অনুযায়ী ফিল্টার করুন';

  @override
  String get notNow => 'এখন নয়';

  @override
  String get discard => 'বাতিল করুন';

  @override
  String get keepEditing => 'সম্পাদনা চালিয়ে যান';

  @override
  String get discardChangesTitle => 'পরিবর্তনগুলি বাতিল করবেন?';

  @override
  String get discardChangesMessage => 'আপনার অসংরক্ষিত পরিবর্তনগুলি হারিয়ে যাবে।';

  @override
  String get pause => 'বিরতি';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কথোপকথন মুছবেন?',
      one: '১টি কথোপকথন মুছবেন?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'সংশ্লিষ্ট কাজ, অডিও ও স্মৃতিগুলোও মুছে যাবে। আপনি যেসব স্মৃতি লিখেছেন বা সম্পাদনা করেছেন, সেগুলো থাকবে।';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কথোপকথন মুছে ফেলা হয়েছে',
      one: '১টি কথোপকথন মুছে ফেলা হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কথোপকথন সরানো হয়েছে',
      one: '১টি কথোপকথন সরানো হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'কথোপকথনগুলো সরানো যায়নি';

  @override
  String discardedConversationTitle(String duration) {
    return 'বাতিল · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'আপনার রেকর্ড করা কথোপকথন এখানে দেখা যাবে। প্রথমটি রেকর্ড করতে হোমে রেকর্ড বোতাম চাপুন।';

  @override
  String get conversationMap => 'কথোপকথনের মানচিত্র';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কথোপকথন',
      one: '১টি কথোপকথন',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কাজ',
      one: '১টি কাজ',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => '১০ সেকেন্ড পিছনে';

  @override
  String get skipForward10Seconds => '১০ সেকেন্ড সামনে';

  @override
  String get failedToShareRecap => 'সারসংক্ষেপ শেয়ার করা যায়নি';

  @override
  String get captureOfflineBuffering => 'অফলাইন, বাফার হচ্ছে';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'অফলাইন, বাফার হচ্ছে · $minutes মিনিট';
  }

  @override
  String get memoryDetailsTitle => 'স্মৃতি';

  @override
  String get editMemoryTitle => 'স্মৃতি সম্পাদনা';

  @override
  String get newMemoryTitle => 'নতুন স্মৃতি';

  @override
  String get memoryReadOnlyHint => 'এই স্মৃতিটি ইতিহাস হিসেবে রাখা হয়েছে এবং সম্পাদনা করা যাবে না।';

  @override
  String get openConversation => 'কথোপকথন খুলুন';

  @override
  String get memoryGraphTitle => 'স্মৃতি গ্রাফ';

  @override
  String get memoryReviewTitle => 'আজ যা শিখেছি';

  @override
  String get memoryReviewRight => 'ঠিক';

  @override
  String get memoryReviewWrong => 'ভুল';

  @override
  String get memoryReviewFix => 'ঠিক করুন';

  @override
  String get memoryReviewConfirmed => 'নিশ্চিত করা হয়েছে।';

  @override
  String get memoryReviewDropped => 'আপনার স্মৃতি থেকে সরানো হয়েছে।';

  @override
  String get memoryReviewUpdated => 'হালনাগাদ হয়েছে।';

  @override
  String get memoryReviewSaveFailed => 'সংরক্ষণ করা যায়নি, আবার চেষ্টা করুন';

  @override
  String get indentTask => 'ইন্ডেন্ট করুন';

  @override
  String get outdentTask => 'আউটডেন্ট করুন';

  @override
  String get goalDeleted => 'লক্ষ্য মুছে ফেলা হয়েছে';

  @override
  String get sharedTasksAcceptFailed => 'এই কাজগুলি গ্রহণ করা যায়নি। আপনি হয়তো আগেই এই শেয়ার গ্রহণ করেছেন।';

  @override
  String get pausePlayback => 'বিরতি';

  @override
  String get deleteSample => 'নমুনা মুছুন';

  @override
  String get deletePersonTitle => 'ব্যক্তিকে মুছবেন?';

  @override
  String get deletePersonLabel => 'ব্যক্তিকে মুছুন';

  @override
  String get noPeopleYet => 'এখনও কোনো ব্যক্তি নেই';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কাজ মুছবেন?',
      one: '১টি কাজ মুছবেন?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কাজ',
      one: '১টি কাজ',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'আপনার $countটি অসমাপ্ত কাজ আছে',
      one: 'আপনার ১টি অসমাপ্ত কাজ আছে',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'আপনার তালিকায় $countটি কাজ যোগ হয়েছে',
      one: 'আপনার তালিকায় ১টি কাজ যোগ হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কাজ যোগ করুন',
      one: '১টি কাজ যোগ করুন',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কাজ শেয়ার করেছেন',
      one: '১টি কাজ শেয়ার করেছেন',
    );
    return '$name $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return '$platform-এ রপ্তানি করা হয়েছে';
  }

  @override
  String taskDueDate(String date) {
    return 'নির্ধারিত তারিখ $date';
  }

  @override
  String get linkEvent => 'ইভেন্ট লিঙ্ক করুন';

  @override
  String get noCalendarEventsNearby => 'এই সময়ের আশেপাশে কোনো ক্যালেন্ডার ইভেন্ট পাওয়া যায়নি।';

  @override
  String get suggestedEvent => 'প্রস্তাবিত';

  @override
  String get openInGoogleCalendar => 'Google Calendar-এ খুলুন';

  @override
  String get shareWithAttendees => 'অংশগ্রহণকারীদের সাথে শেয়ার করুন';

  @override
  String get unlinkCalendarEvent => 'ক্যালেন্ডার ইভেন্ট আনলিঙ্ক করুন';

  @override
  String meetingNotesSubject(String title) {
    return 'নোট: $title';
  }

  @override
  String get previousResult => 'আগের ফলাফল';

  @override
  String get nextResult => 'পরের ফলাফল';

  @override
  String get playFromHere => 'এখান থেকে চালান';

  @override
  String get shareConversationQuestion => 'কথোপকথন শেয়ার করবেন?';

  @override
  String get conversationTasksEmptyMessage => 'এই কথোপকথনের কাজগুলি এখানে দেখা যাবে।';

  @override
  String get noPendingTasks => 'কোনো বাকি কাজ নেই';

  @override
  String nCompleted(int count) {
    return '$countটি সম্পন্ন';
  }

  @override
  String get identifySpeaker => 'বক্তা শনাক্ত করুন';

  @override
  String get couldNotLoadCheckout => 'চেকআউট পৃষ্ঠা লোড করা যায়নি। আপনার সংযোগ পরীক্ষা করে আবার চেষ্টা করুন।';

  @override
  String get phoneFreeCallLimitReached => 'মাসিক বিনামূল্যের কলের সীমা পূর্ণ হয়েছে। এটি পরের মাসে রিসেট হবে।';

  @override
  String get couldNotLoadImportHistory => 'ইমপোর্টের ইতিহাস লোড করা যায়নি';

  @override
  String get phoneCallButton => 'কল করুন';

  @override
  String get searchContacts => 'পরিচিতি খুঁজুন';

  @override
  String get phoneContactsAccessTitle => 'পরিচিতিতে অ্যাক্সেস দিন';

  @override
  String get phoneSelectCountryTitle => 'দেশ নির্বাচন করুন';

  @override
  String get phoneNoVerifiedNumbersTitle => 'কোনো যাচাইকৃত নম্বর নেই';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Omi-এর মাধ্যমে কল করতে আপনার নম্বর যাচাই করুন।';

  @override
  String get phoneDeleteNumberFailed => 'এই নম্বরটি মুছে ফেলা যায়নি';

  @override
  String get forgetDeviceConfirmTitle => 'ডিভাইস ভুলে যাবেন?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi এই ডিভাইসের সাথে আর সংযোগ করবে না।';

  @override
  String get deviceForgottenMessage => 'ডিভাইস ভুলে যাওয়া হয়েছে';

  @override
  String get unpairDeviceConfirmTitle => 'ডিভাইস আনপেয়ার করবেন?';

  @override
  String get rollBack => 'রোল ব্যাক';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Omi ডিভাইস ডায়াগনস্টিক্স';

  @override
  String get diagnosticsFailBadge => 'ব্যর্থ';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return '$duration-এ পুনরায় সংযুক্ত';
  }

  @override
  String timeCompactDays(int count) {
    return '$countদি';
  }

  @override
  String durationAgo(String duration) {
    return '$duration আগে';
  }

  @override
  String get sttLanguageFollowsPrimary => 'আপনার প্রাথমিক ভাষা অনুসরণ করে';

  @override
  String get creatorPayouts => 'নির্মাতা পেআউট';

  @override
  String get sttLanguageOverride => 'ওভাররাইড';

  @override
  String get sttUsePrimaryLanguage => 'প্রাথমিক ভাষা ব্যবহার করুন';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'এই প্রদানকারী $language সমর্থন করে না, তাই $fallback ব্যবহার করে।';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'শনাক্ত RAM: $ram GB। প্রস্তাবিত সর্বনিম্ন: 4 GB।';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'শনাক্ত মডেল: $model (iPhone XS-এর চেয়ে পুরনো)। ডিভাইসে শনাক্তকরণ ধীর হতে পারে।';
  }

  @override
  String get copyLogs => 'লগ কপি করুন';

  @override
  String get openProviderDocs => 'ডকুমেন্টেশন খুলুন';

  @override
  String get getApiKey => 'API কী নিন';

  @override
  String get showApiKey => 'API কী দেখান';

  @override
  String get hideApiKey => 'API কী লুকান';

  @override
  String removeVocabularyWord(String word) {
    return '$word সরান';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি শব্দ',
      one: '1টি শব্দ',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'এই মাসে $remainingটি বিনামূল্যের কল বাকি ($limitটির মধ্যে)';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'এই মাসে $remainingটি বিনামূল্যের কল বাকি ($limitটির মধ্যে) · প্রতিটি সর্বোচ্চ $minutes মিনিট';
  }

  @override
  String get appCreators => 'অ্যাপ নির্মাতা';

  @override
  String get homeScreen => 'হোম স্ক্রিন';

  @override
  String get phoneCalls => 'ফোন কল';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'খরচ কমাতে ট্রান্সক্রিপশনের আগে নীরব অডিও বাদ দেয়।';

  @override
  String get flashCustomFirmware => 'কাস্টম ফার্মওয়্যার ফ্ল্যাশ করুন';

  @override
  String get flashCustomFirmwareDescription => 'কাস্টম ফার্মওয়্যার বিল্ড ফ্ল্যাশ করুন';

  @override
  String get selectFirmwareZip => 'ফার্মওয়্যার ZIP ফাইল বেছে নিন';

  @override
  String get customFirmwareWarning =>
      'কাস্টম ফার্মওয়্যার আপনার ডিভাইস অচল করে দিতে পারে। নিশ্চিত করুন এটি একটি বৈধ Omi ফার্মওয়্যার বিল্ড, এবং আপডেটের সময় সংযোগ বিচ্ছিন্ন করবেন না।';

  @override
  String get firmwareFlashed => 'ফার্মওয়্যার ফ্ল্যাশ হয়েছে';

  @override
  String get deviceWillRestart => 'আপনার ডিভাইস রিস্টার্ট হবে।';

  @override
  String get exportFailedTryAgain => 'এক্সপোর্ট ব্যর্থ হয়েছে। আবার চেষ্টা করুন।';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'ডিভাইস: $deviceName';
  }

  @override
  String get keepSubscription => 'সাবস্ক্রিপশন রাখুন';

  @override
  String get couldNotLoadPage => 'এই পৃষ্ঠাটি লোড করা যায়নি। আপনার সংযোগ পরীক্ষা করে আবার চেষ্টা করুন।';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'ধাপ $current/$total';
  }

  @override
  String get sharedTasksLinkExpired => 'এই শেয়ার করা কাজগুলো পাওয়া যায়নি বা লিঙ্কের মেয়াদ শেষ হয়েছে।';

  @override
  String get sharedTasksUnknownSender => 'কেউ একজন';

  @override
  String get allow => 'অনুমতি দিন';

  @override
  String get permissionAllowed => 'অনুমোদিত';

  @override
  String get permissionBlockedHint => 'সেটিংসে বন্ধ আছে। এটি ব্যবহার করতে সেখানে অনুমতি দিন।';

  @override
  String get useDifferentAccount => 'অন্য অ্যাকাউন্ট ব্যবহার করুন';

  @override
  String onboardingStepOf(int current, int total) {
    return 'ধাপ $current / $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Omi-কে কয়েক দিন চালু রাখুন। আপনার কথোপকথন, স্মৃতি এবং করণীয় ধীরে ধীরে পূর্ণ হতে শুরু করবে।';

  @override
  String get cantFindDeviceHint =>
      'আপনার ডিভাইস খুঁজে পাচ্ছেন না? এটি চালু আছে এবং ফোনের কাছে আছে কিনা দেখুন, তারপর আবার স্ক্যান করুন।';

  @override
  String get scanAgain => 'আবার স্ক্যান করুন';

  @override
  String get howToPair => 'কীভাবে পেয়ার করবেন';

  @override
  String get contactSupportAction => 'সাপোর্টে যোগাযোগ করুন';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName অফলাইন। জাগাতে এর বোতাম চাপুন, তারপর আবার চেষ্টা করুন।';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'ব্যাটারি $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'OmiGlass ফার্মওয়্যার আপডেট করুন';

  @override
  String get deviceConnecting => 'সংযোগ হচ্ছে…';

  @override
  String get recordOptionsTip => 'টিপ: ফোন কল রেকর্ড করতে রেকর্ড বোতামের তীর চিহ্নে চাপুন।';

  @override
  String get firmwareUpdateFailedTitle => 'আপডেট ব্যর্থ হয়েছে';

  @override
  String get firmwareUpdateFailedMessage =>
      'আপডেট শেষ হয়নি। আপনার ডিভাইস এখনও বর্তমান ফার্মওয়্যারে আছে এবং ব্যবহার নিরাপদ। চার্জ দিয়ে ফোনের কাছে রাখুন, তারপর আবার চেষ্টা করুন।';

  @override
  String get firmwareDownloadFailedMessage =>
      'আপডেট ডাউনলোড করা যায়নি, আপনার ডিভাইসে কোনো পরিবর্তন হয়নি। ইন্টারনেট সংযোগ দেখে আবার চেষ্টা করুন।';

  @override
  String get firmwareBatteryUnavailable =>
      'ব্যাটারির চার্জের মাত্রা এখনও পাওয়া যাচ্ছে না। একটু অপেক্ষা করুন, আর একই অবস্থা থাকলে আবার সংযোগ করুন।';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'ব্যাটারি $level%। আপডেটের আগে ডিভাইসটি অন্তত 30% চার্জ করুন।';
  }

  @override
  String get startUpdate => 'আপডেট শুরু করুন';

  @override
  String get otaNotSupported => 'এই ফার্মওয়্যার Wi-Fi-এর মাধ্যমে আপডেট করা যায় না।';

  @override
  String otaConnectFailed(String deviceName) {
    return '$deviceName-এর সাথে সংযোগ করা যায়নি। এটি চালু ও কাছে রাখুন, তারপর আবার চেষ্টা করুন।';
  }

  @override
  String get otaUpdateUnavailable => 'এই আপডেট এখন পাওয়া যাচ্ছে না। পরে আবার চেষ্টা করুন।';

  @override
  String get otaStarting => 'আপডেট শুরু হচ্ছে…';

  @override
  String get otaStartFailed => 'আপডেট শুরু করা যায়নি। Wi-Fi-এর নাম ও পাসওয়ার্ড দেখে আবার চেষ্টা করুন।';

  @override
  String otaRebooting(String deviceName) {
    return 'নতুন ফার্মওয়্যার নিয়ে $deviceName রিস্টার্ট হচ্ছে।';
  }

  @override
  String get otaUpdateCancelled => 'আপডেট বাতিল হয়েছে';

  @override
  String get cancelUpdate => 'আপডেট বাতিল করুন';

  @override
  String get otaKeepNearby => 'আপডেটের সময় ডিভাইসটি চালু ও কাছে রাখুন এবং অ্যাপ বন্ধ করবেন না।';

  @override
  String get otaWifiConnecting => 'Wi-Fi-তে সংযোগ হচ্ছে…';

  @override
  String get otaWifiConnected => 'Wi-Fi-তে সংযুক্ত';

  @override
  String get otaWifiFailed => 'Wi-Fi-তে যোগ দেওয়া যায়নি। নেটওয়ার্কের নাম ও পাসওয়ার্ড দেখুন।';

  @override
  String get otaDownloadFailed => 'ফার্মওয়্যার ডাউনলোড ব্যর্থ হয়েছে। Wi-Fi সংযোগ দেখে আবার চেষ্টা করুন।';

  @override
  String get otaInstallFailed => 'ইনস্টল ব্যর্থ হয়েছে। আপনার ডিভাইস এখনও বর্তমান ফার্মওয়্যারে আছে।';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName আপডেট হয়েছে এবং নিজে থেকেই রিস্টার্ট হবে।';
  }

  @override
  String get showPassword => 'পাসওয়ার্ড দেখান';

  @override
  String get hidePassword => 'পাসওয়ার্ড লুকান';

  @override
  String get appNotFoundOrRemoved => 'এই অ্যাপটি আর উপলব্ধ নেই';

  @override
  String get startupFailedTitle => 'Omi চালু হতে পারেনি';

  @override
  String get startupFailedMessage =>
      'Omi চালু হওয়ার সময় কিছু ভুল হয়েছে। আপনার সংযোগ পরীক্ষা করুন, তারপর আবার চেষ্টা করুন।';

  @override
  String get startupFailedConfigMessage =>
      'Omi-এর এই বিল্ডে একটি কনফিগারেশন সমস্যা রয়েছে। এটি আপনার ডিভাইসের সমস্যা নয়। সাপোর্টে যোগাযোগ করুন এবং নিচের বিবরণ অন্তর্ভুক্ত করুন।';

  @override
  String get discardRecordingTitle => 'রেকর্ডিং বাতিল করবেন?';

  @override
  String get discardRecordingMessage => 'আপনার ভয়েস স্যাম্পল এখনও সেভ হয়নি। এখন চলে গেলে এটি বাতিল হয়ে যাবে।';

  @override
  String get keepRecording => 'রেকর্ডিং চালিয়ে যান';

  @override
  String get view => 'দেখুন';

  @override
  String appDataAccessTitle(String appName) {
    return '$appName-কে অ্যাক্সেস দেবেন?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName আপনার কথোপকথন, স্মৃতি ও রেকর্ডিং এর ডেভেলপারের সার্ভারে পাবে। সেখানে এই ডেটা কীভাবে ব্যবহৃত হয় তার জন্য Omi দায়ী নয়।';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName নিষ্ক্রিয় করা হয়েছে';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেটিং',
      one: '১টি রেটিং',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'স্ক্রিনশট $index/$total';
  }

  @override
  String chatWithApp(String appName) {
    return '$appName-এর সাথে চ্যাট';
  }

  @override
  String appSettingsLabel(String appName) {
    return '$appName সেটিংস';
  }

  @override
  String get appOptions => 'অ্যাপ বিকল্প';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'বর্তমান বিলিং সময়কালের শেষ পর্যন্ত আপনার অ্যাক্সেস থাকবে।';

  @override
  String get chatSendMessage => 'বার্তা পাঠান';

  @override
  String get chatAddAttachment => 'সংযুক্তি যোগ করুন';

  @override
  String get removeAttachment => 'সংযুক্তি সরান';

  @override
  String get chatRemoveSelectedText => 'উদ্ধৃত লেখা সরান';

  @override
  String get chatOfflineHint => 'আপনি অফলাইন। বার্তা পাঠাতে আবার সংযোগ করুন।';

  @override
  String get chatReplyFailed => 'Omi উত্তর দিতে পারেনি। সংযোগ পরীক্ষা করে আবার চেষ্টা করুন।';

  @override
  String disableAppNamed(String appName) {
    return '$appName নিষ্ক্রিয় করুন';
  }

  @override
  String get whatWentWrong => 'কী ভুল হয়েছে?';

  @override
  String get selectAReason => 'একটি কারণ বেছে নিন';

  @override
  String get submit => 'জমা দিন';

  @override
  String get feedbackReasonTooVerbose => 'অতিরিক্ত দীর্ঘ';

  @override
  String get feedbackReasonIncorrect => 'ভুল বা বানানো';

  @override
  String get feedbackReasonNotHelpful => 'অসহায়ক বা অপ্রাসঙ্গিক';

  @override
  String get feedbackReasonIgnoredInstructions => 'নির্দেশনা মানেনি';

  @override
  String get additionalFeedbackOptional => 'অতিরিক্ত মতামত (ঐচ্ছিক)';

  @override
  String get helpful => 'সহায়ক';

  @override
  String daySummaryForDate(String date) {
    return 'দিনের সারাংশ · $date';
  }

  @override
  String get chatStarterYesterday => 'আমি গতকাল কী করেছিলাম?';

  @override
  String get chatStarterDoDifferently => 'আজ আমি কী ভিন্নভাবে করতে পারি?';

  @override
  String get chatStarterTeachMe => 'আমাকে নতুন কিছু শেখাতে পারবে?';

  @override
  String get thinking => 'ভাবছে';

  @override
  String get couldNotLoadWhatsNew => 'নতুন কী আছে তা লোড করা যায়নি';

  @override
  String get githubRepositoryUrl => 'GitHub রিপোজিটরি URL';

  @override
  String get githubRepositoryUrlHint => 'আপনার অ্যাপের সোর্স কোড রিপোজিটরির লিংক';

  @override
  String get triggerEvents => 'ট্রিগার ইভেন্ট';

  @override
  String get noAppsInCategoryYet => 'এই বিভাগে এখনও কোনো অ্যাপ নেই';

  @override
  String get scopes => 'স্কোপ';

  @override
  String get aiAppGeneratorBannerTitle => 'এক ট্যাপে AI দিয়ে অ্যাপ তৈরি করুন';

  @override
  String get refreshManifest => 'ম্যানিফেস্ট রিফ্রেশ করুন';

  @override
  String versionLabel(String version) {
    return 'সংস্করণ $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ ব্যবহারকারী';
  }

  @override
  String get discovery => 'আবিষ্কার';

  @override
  String get chatBlockShowMore => 'আরও দেখুন';

  @override
  String get chatBlockShowLess => 'কম দেখুন';

  @override
  String get triggerEvent => 'ট্রিগার ইভেন্ট';

  @override
  String get webhookUrl => 'ওয়েবহুক URL';

  @override
  String get appHomeUrl => 'অ্যাপ হোম URL';

  @override
  String get authUrl => 'অথেনটিকেশন URL';

  @override
  String get setupCompletedUrl => 'সেটআপ সম্পূর্ণ URL';

  @override
  String get chatToolsManifestUrl => 'চ্যাট টুলস ম্যানিফেস্ট URL';

  @override
  String get invalidWebhookUrlError => 'অনুগ্রহ করে একটি বৈধ ওয়েবহুক URL লিখুন';

  @override
  String get githubRepositoryUrlRequired => 'GitHub রিপোজিটরি URL আবশ্যক';

  @override
  String get removeScreenshot => 'স্ক্রিনশট সরান';

  @override
  String get addScreenshot => 'স্ক্রিনশট যোগ করুন';

  @override
  String get aiGenRegenerateIcon => 'আইকন আবার তৈরি করুন';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি অ্যাপ',
      one: '1টি অ্যাপ',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'বর্ণনা তৈরি করুন';

  @override
  String get selectImageFileTitle => 'একটি ছবি ফাইল নির্বাচন করুন';

  @override
  String get selectThumbnailImageTitle => 'একটি থাম্বনেইল ছবি নির্বাচন করুন';

  @override
  String get appIdNotFoundError => 'অ্যাপ আইডি পাওয়া যায়নি';

  @override
  String get manifestRefreshedSuccess => 'ম্যানিফেস্ট সফলভাবে রিফ্রেশ হয়েছে';

  @override
  String get manifestRefreshFailed => 'ম্যানিফেস্ট রিফ্রেশ করতে ব্যর্থ';

  @override
  String get captureRecordingsSheetTitle => 'এই কথোপকথনের রেকর্ডিং';

  @override
  String get captureRecordingSeparate => 'আলাদা করুন…';

  @override
  String get captureRecordingSeparateTitle => 'এই রেকর্ডিং আলাদা করবেন?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording একটি আলাদা কথোপকথন হিসেবে দেখাবে এবং আর এই ইভেন্টের সাথে একত্র হবে না।';
  }

  @override
  String get captureRecordingSeparateConfirm => 'আলাদা করুন';

  @override
  String get captureRecordingSeparateFailed => 'আলাদা করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get captureRecordingOpenFailed => 'এই রেকর্ডিংটি খোলা যায়নি।';

  @override
  String get captureRecordingViewing => 'আপনি এই রেকর্ডিংটি দেখছেন';

  @override
  String captureRecordedBy(String devices) {
    return '$devices দ্বারা রেকর্ড করা';
  }

  @override
  String get captureSourceDesktop => 'ডেস্কটপ';

  @override
  String get renameConversation => 'নাম পরিবর্তন';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং',
      one: '1টি রেকর্ডিং',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'পেন্ডেন্ট';

  @override
  String get conversationDeveloperTools => 'কথোপকথনে ডেভেলপার টুল';

  @override
  String get conversationDeveloperToolsDescription => 'কথোপকথনের মেনুতে কথোপকথন আইডি কপি ও প্রম্পট পরীক্ষা দেখান';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'আরও $count জন',
      many: 'আরও $count জন',
      few: 'আরও $count জন',
      one: 'আরও ১ জন',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'রেকর্ডিং ও ট্রান্সক্রিপশন';

  @override
  String get notificationsAndDisplay => 'বিজ্ঞপ্তি ও প্রদর্শন';

  @override
  String get helpAndAbout => 'সাহায্য ও সম্পর্কে';

  @override
  String get speakerTagPromptTitle => 'Omi-কে কণ্ঠস্বর চিনতে সাহায্য করুন';

  @override
  String get speakerTagPromptIsThisYou => 'এটা কি আপনি ছিলেন?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'এটা কি $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'এটা কে?';

  @override
  String get speakerTagPromptThatsMe => 'এটা আমি';

  @override
  String get speakerTagPromptNotMe => 'আমি নই';

  @override
  String get speakerTagPromptSomeoneNew => 'নতুন কেউ';

  @override
  String get speakerTagPromptDontKnow => 'অপরিচিত কেউ';

  @override
  String get speakerTagPromptNotSure => 'নিশ্চিত নই';

  @override
  String get speakerTagPromptPlayClip => 'ক্লিপ চালান';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'যাদের নাম দেন তাদের কণ্ঠস্বর মনে রাখুন';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'পরের বার চিনতে Omi একটি ছোট কণ্ঠস্বরের নমুনা রাখে। আপনি সেটিংসে যেকোনো সময় এটি পরিবর্তন করতে পারেন।';

  @override
  String get speakerTagPromptThanks => 'ধন্যবাদ! Omi কণ্ঠস্বর চিনতে আরও ভালো হবে।';

  @override
  String get speakerTagPromptNameHint => 'তাদের নাম';

  @override
  String get speakerTagPromptClipUnavailable => 'এই ক্লিপটি চালানো যায়নি';

  @override
  String get speakerTagPromptAnswerFailed => 'এটি সংরক্ষণ করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get voiceSettingsAskToTag => 'আমাকে কণ্ঠস্বর চিহ্নিত করতে বলুন';

  @override
  String get voiceSettingsAskToTagSubtitle => 'মাঝে মাঝে Omi জিজ্ঞাসা করবে আপনার সাম্প্রতিক কথোপকথনে কে কথা বলছিল';

  @override
  String get voiceSettingsSaveOthersSubtitle => 'আপনি কারও নাম দিলে, পরের বার চিনতে Omi একটি ছোট কণ্ঠস্বরের নমুনা রাখে';

  @override
  String get leaveBlank => 'খালি রাখুন';

  @override
  String get mcpOAuthSetup =>
      'claude.ai-এ একটি কাস্টম কানেক্টর যোগ করুন এবং সার্ভার URL পেস্ট করুন। Claude যদি অ্যাডভান্সড OAuth Client ID চায়, নিচের মানটি ব্যবহার করুন এবং সিক্রেট খালি রাখুন — OAuth সিক্রেট হিসেবে আপনার MCP API কী কখনোই ব্যবহার করবেন না।';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => '~/.claude.json এ যোগ করুন';

  @override
  String get claudeDesktopConnectorSetup =>
      'Claude Desktop → Settings → Connectors-এ একটি কাস্টম কানেক্টর যোগ করুন এবং সার্ভার URL পেস্ট করুন। Claude যদি অ্যাডভান্সড OAuth Client ID চায়, নিচের মানটি ব্যবহার করুন এবং সিক্রেট খালি রাখুন — OAuth সিক্রেট হিসেবে আপনার MCP API কী কখনোই ব্যবহার করবেন না।';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'ট্রান্সক্রিপশন অনুপলব্ধ, ডিভাইসে রেকর্ডিং চলছে এবং পরে প্রসেস করা হবে';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'অপেক্ষমাণ ট্রান্সক্রিপশন $pending/$total';
  }

  @override
  String get captureSourceCall => 'কল';

  @override
  String get captureSourcePhoneMic => 'ফোনের মাইক';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'আবার শুরু করুন';

  @override
  String get finish => 'শেষ করুন';

  @override
  String get pendantPausedResumesWhenYouFinish => 'পেন্ডেন্ট বিরতিতে · আপনি শেষ করলে আবার চালু হবে';

  @override
  String get pendantIsListeningTitle => 'আপনার পেন্ডেন্ট শুনছে';

  @override
  String get oneSourceAtATime => 'Omi একবারে একটি উৎস থেকেই রেকর্ড করে।';

  @override
  String get recordWithPhoneInstead => 'বরং ফোন দিয়ে রেকর্ড করুন';

  @override
  String get pendantPausesUntilYouFinish => 'আপনি শেষ না করা পর্যন্ত পেন্ডেন্ট বিরতিতে থাকবে';

  @override
  String get pendantPausesDuringCall => 'কলের সময় পেন্ডেন্ট বিরতিতে থাকবে';

  @override
  String get keepUsingPendant => 'পেন্ডেন্ট ব্যবহার চালিয়ে যান';

  @override
  String get recordWith => 'রেকর্ডের মাধ্যম';

  @override
  String get moreWaysToRecord => 'রেকর্ড করার আরও উপায়';

  @override
  String get openCall => 'কল খুলুন';

  @override
  String get captureRecoveryBannerTitle => 'Omi অডিও পাঠাচ্ছে না';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'ফোনে রেকর্ড করার আগে আপনার পেন্ড্যান্টে Transcribe Later বন্ধ করুন।';

  @override
  String get captureNotTranscribing => 'ট্রান্সক্রিপশন হচ্ছে না';

  @override
  String get captureAudioSavedTranscribesLater => 'অডিও সংরক্ষিত, পরে ট্রান্সক্রাইব হবে';

  @override
  String get captureBannerTryReconnect => 'আবার সংযোগের চেষ্টা করুন';

  @override
  String get captureBannerRetrySync => 'সিঙ্ক আবার চেষ্টা করুন';

  @override
  String get captureWedgeBleExplanation =>
      'আপনার Omi-এর সঙ্গে Bluetooth সংযোগ বিচ্ছিন্ন হয়ে গেছে, তাই অডিও অ্যাপে পৌঁছাচ্ছে না। Omi ডিভাইসে রেকর্ড করা চালিয়ে যাচ্ছে এবং সংযোগ ফিরলে সিঙ্ক হবে। আবার চেষ্টা করলে সংযোগ পুনরায় স্থাপিত হয়; বারবার ব্যর্থ হলে সেটিংস > ডিভাইস থেকে আপনার ডিভাইস পরীক্ষা করুন।';

  @override
  String get captureConnecting => 'সংযোগ করা হচ্ছে…';

  @override
  String get captureNoAudioDetail => 'পেনড্যান্ট সংযুক্ত আছে, কিন্তু কোনো অডিও আপনার ফোনে পৌঁছাচ্ছে না';

  @override
  String get captureIngressNeedsReconnect => 'অডিও অ্যাপে পৌঁছাচ্ছে না — Omi পুনরায় সংযুক্ত করুন';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'অ্যাপটি আর Omi ডিভাইস থেকে অডিও আনতে পারছে না এবং স্বয়ংক্রিয়ভাবে সংযোগ পুনরুদ্ধার করতে পারেনি। ডিভাইসটি বিচ্ছিন্ন করে আবার সংযুক্ত করুন — ডিভাইস সেটিংস থেকে, অথবা বন্ধ করে চালু করে। ডিভাইসে সংরক্ষিত অডিও পরে সিঙ্ক হবে।';

  @override
  String get captureStillRecording => 'এখনও রেকর্ড হচ্ছে';

  @override
  String get captureMicInUseElsewhere => 'মাইক অন্য অ্যাপ ব্যবহার করছে';

  @override
  String get captureMicInterruptedDetail =>
      'একটি কল বা অন্য অ্যাপ মাইক্রোফোন নিয়েছে, তাই Omi এখন শুনতে পাচ্ছে না। মাইক্রোফোন খালি হলে Omi নিজে থেকেই আবার শুরু করবে। এর আগে যা রেকর্ড হয়েছে তা নিরাপদ।';

  @override
  String get captureCustomSttUnreachableDetail =>
      'আপনার কাস্টম স্পিচ-টু-টেক্সট পরিষেবায় পৌঁছানো যাচ্ছে না। Omi অডিও এই ফোনে রাখছে এবং পরিষেবা ফিরে এলে পাঠাবে। কিছুই হারাবে না।';

  @override
  String get captureStarting => 'শুরু হচ্ছে…';

  @override
  String get capturePhoneStorageFull => 'ফোনের স্টোরেজ পূর্ণ';

  @override
  String get captureStorageAlmostFull => 'স্টোরেজ প্রায় পূর্ণ';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name ও অন্যরা';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Omi-এর উত্তর শুনুন';

  @override
  String get deviceOnboardingVoiceReplySample => 'হয়ে গেছে। আপনার পরবর্তী মিটিং বিশ মিনিট পরে শুরু হবে।';

  @override
  String get deviceOnboardingAllSetTitle => 'সব প্রস্তুত';

  @override
  String get deviceOnboardingAllSetSubtitle => 'পর্যালোচনা বা পরিবর্তন করতে একটি সারিতে ট্যাপ করুন।';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'আপনি বোতাম দিয়ে জিজ্ঞাসা করলে, Omi উচ্চস্বরে এর উত্তর পড়তে পারে।';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'আপনার শেষ উত্তর শুনুন';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'আপনার শেষ উত্তর বাজানো হচ্ছে...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return '$device এর মাধ্যমে';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'ফোন স্পিকারের মাধ্যমে';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'বর্তমান অডিও আউটপুট মাধ্যমে';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'উত্তরগুলি পর্দায় থাকে। কোনো কথা বলা হয় না।';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'ব্যক্তিগত। শুধুমাত্র AirPods, Bluetooth বা তারযুক্ত হেডফোনের মাধ্যমে কথা বলে।';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription => 'কোনো হেডফোন সংযুক্ত না থাকলে ফোনের স্পিকার ব্যবহার করে।';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi নীরব থাকবে। উত্তর এখনও অ্যাপে প্রদর্শিত হবে।';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device সংযুক্ত। Omi এখানে কথা বলবে।';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'কোনো হেডফোন সংযুক্ত নেই৷ আপনি কিছু সংযোগ না করা পর্যন্ত Omi নীরব থাকে।';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return '$device এর মাধ্যমে বাজায়।';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'ফোন স্পিকারের মাধ্যমে জোরে বাজে।';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'আপনি $settings › $voiceResponse এ যেকোনো সময় এটি পরিবর্তন করতে পারেন';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return '$settings › $deviceSettings › $deviceTutorial এ যেকোনও সময় এই সফরটি পুনরায় চালান';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'হেডফোন';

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
  String get usageMinutes => 'মিনিট';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'কাজ';

  @override
  String get usageMonth => 'এই মাস';

  @override
  String get usageYear => 'এই বছর';

  @override
  String get usageAll => 'সর্বকাল';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'চেহারা';

  @override
  String get appearanceSystem => 'সিস্টেম';

  @override
  String get appearanceLight => 'হালকা';

  @override
  String get appearanceDark => 'গাঢ়';

  @override
  String get chatDiscardRecording => 'বাতিল করুন';

  @override
  String get voiceQuestionNoSpeech => 'শুনতে পাইনি — আবার চেষ্টা করুন';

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
  String get searchPeople => 'মানুষ খুঁজুন';

  @override
  String addQueryAsNewPerson(String query) {
    return '\"$query\"-কে নতুন ব্যক্তি হিসেবে যোগ করুন';
  }

  @override
  String showAllPeople(int count) {
    return 'সমস্ত ($count) জনকে দেখান';
  }

  @override
  String chatGreeting(String name) {
    return 'হাই $name, যা খুশি জিজ্ঞেস করুন';
  }

  @override
  String get activity => 'কার্যকলাপ';

  @override
  String get places => 'স্থান';

  @override
  String get recaps => 'সারাংশ';

  @override
  String get recent => 'সাম্প্রতিক';

  @override
  String get searchPartialFailure => 'কিছু ফলাফল লোড করা যায়নি';

  @override
  String get peopleSearchPlaceholder => 'মানুষ খুঁজুন';

  @override
  String get peopleNotHeardYet => 'এখনও শোনা হয়নি';

  @override
  String get peopleRecent => 'সাম্প্রতিক';

  @override
  String get deletePeopleMessage =>
      'এটি তাদের ভয়েস স্যাম্পল সরিয়ে দেবে এবং পূর্বাবস্থায় ফেরানো যাবে না। আগের কথোপকথনে তাদের বক্তব্য নামহীন বক্তা হিসেবে থাকবে।';

  @override
  String get personTalkTime => 'কথা বলার সময়';

  @override
  String get personLastHeard => 'সর্বশেষ শোনা';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count জনকে মুছবেন?',
      one: '1 জনকে মুছবেন?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'ভয়েস প্রয়োজন';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count জন',
      one: '১ জন',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'মিলে যাওয়া কেউ নেই';

  @override
  String get deselectAll => 'সব বাদ দিন';

  @override
  String get voiceRecognitionSettings => 'ভয়েস শনাক্তকরণ';

  @override
  String get greetingMorning => 'সুপ্রভাত';

  @override
  String get greetingAfternoon => 'শুভ অপরাহ্ন';

  @override
  String get greetingEvening => 'শুভ সন্ধ্যা';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'আপনি কী জানতে চান?';

  @override
  String get askSuggestDecide => 'আজ আমি কী সিদ্ধান্ত নিলাম?';

  @override
  String get askSuggestOwe => 'লোকদের কাছে আমার এখনও কী বাকি?';

  @override
  String get askSuggestNotice => 'Omi কী লক্ষ্য করল?';

  @override
  String get pastChats => 'আগের চ্যাট';

  @override
  String get newChat => 'নতুন চ্যাট';

  @override
  String get startFresh => 'নতুন করে শুরু করুন';

  @override
  String get noPastChats => 'Omi-এর সঙ্গে আপনার চ্যাট এখানে দেখাবে।';

  @override
  String get deleteChatQuestion => 'এই চ্যাটটি মুছবেন?';

  @override
  String get deleteChatMessage => 'এটি আগের চ্যাট থেকে চিরতরে মুছে যাবে।';

  @override
  String get deleteChat => 'চ্যাট মুছুন';

  @override
  String get appsAskWith => 'যার সঙ্গে Omi-কে জিজ্ঞাসা করবেন';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'আজ $countটি কথোপকথন।',
      one: 'আজ ১টি কথোপকথন।',
      zero: 'আজ কোনো কথোপকথন নেই।',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'স্ক্রিনে যা ছিল';

  @override
  String get meetingScreenshotFallbackCaption => 'এই মিটিংয়ের স্ক্রিনশট';

  @override
  String get deleteMeetingScreenshotTitle => 'স্ক্রিনশট মুছবেন?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'এটি এই মিটিংয়ের নোট থেকে স্ক্রিনশটটি সরিয়ে দেবে। এটি পূর্বাবস্থায় ফেরানো যাবে না।';

  @override
  String get conversationSummaryFailed => 'সারাংশ তৈরি করা যায়নি';

  @override
  String get reconnectionsRecent => 'পুনরায় সংযোগ (শেষ ৭ দিন)';

  @override
  String get failedConnections => 'ব্যর্থ সংযোগ';

  @override
  String get failedConnectionsRecent => 'ব্যর্থ সংযোগ (শেষ ৭ দিন)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return 'জোড়া হওয়ার পর থেকে $count';
  }

  @override
  String get peopleFilterLowConfidence => 'কম নিশ্চিত';

  @override
  String get peopleFilterPinned => 'পিন করা';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি পিন করা',
      one: '1টি পিন করা',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'নিশ্চিত';

  @override
  String get confidenceLikely => 'সম্ভাব্য';

  @override
  String get confidenceUnverified => 'যাচাই হয়নি';

  @override
  String confidenceMeterLabel(String level) {
    return 'নিশ্চয়তা: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'আপনি $count বার নাম দিয়েছেন',
      one: 'আপনি একবার নাম দিয়েছেন',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি পরামর্শে বেছে নেওয়া হয়েছে',
      one: '1টি পরামর্শে বেছে নেওয়া হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'আপনি $countটি স্বয়ংক্রিয় লেবেল নিশ্চিত করেছেন',
      one: 'আপনি 1টি স্বয়ংক্রিয় লেবেল নিশ্চিত করেছেন',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'স্বয়ংক্রিয়ভাবে লেবেল করা, এখনো নিশ্চিত করা হয়নি';

  @override
  String get confidenceReasonNeverConfirmed => 'কখনো নিশ্চিত করা হয়নি';

  @override
  String get confidenceReasonCorrected => 'আপনি এর মিল ঠিক করেছেন';

  @override
  String get confidenceReasonVoiceReady => 'ভয়েস সংরক্ষিত';

  @override
  String get confidenceReasonNeedsVoice => 'এখনো ভয়েসের নমুনা নেই';

  @override
  String get confidenceReasonNotHeard => 'এখনো শোনা যায়নি';

  @override
  String get confidenceSheetTitle => 'নিশ্চয়তা';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi $name-এর কণ্ঠ চেনে, এবং আপনি তা নিশ্চিত করেছেন।';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi সাধারণত $name-এর কণ্ঠ চেনে, কিন্তু আপনি মাত্র কয়েকবার নিশ্চিত করেছেন।';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'আপনি এখনো $name-কে লেবেল বা নিশ্চিত করেননি, তাই Omi নিশ্চিত নয় যে সে তাদের ভয়েস চেনে।';
  }

  @override
  String get confidenceEvidenceHeader => 'প্রমাণ';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'আপনি $countটি কথোপকথনে নাম দিয়েছেন',
      one: 'আপনি 1টি কথোপকথনে নাম দিয়েছেন',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি পরামর্শে “হ্যাঁ”',
      one: '1টি পরামর্শে “হ্যাঁ”',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি পরামর্শে বেছে নেওয়া হয়েছে',
      one: '1টি পরামর্শে বেছে নেওয়া হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'আপনি $countটি স্বয়ংক্রিয় লেবেল নিশ্চিত করেছেন',
      one: 'আপনি 1টি স্বয়ংক্রিয় লেবেল নিশ্চিত করেছেন',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'আপনি $countটি স্বয়ংক্রিয় লেবেল অন্য কারও জন্য বদলেছেন',
      one: 'আপনি 1টি স্বয়ংক্রিয় লেবেল অন্য কারও জন্য বদলেছেন',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি স্বয়ংক্রিয় লেবেল এখনো নিশ্চিত হয়নি',
      one: '1টি স্বয়ংক্রিয় লেবেল এখনো নিশ্চিত হয়নি',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'ভয়েস স্যাম্পল প্রস্তুত';

  @override
  String get evidenceNoVoice => 'এখনো ভয়েস স্যাম্পল নেই';

  @override
  String get evidenceNotHeard => 'এখনো কোনো কথোপকথনে শোনা যায়নি';

  @override
  String get evidenceNothing => 'আপনি এখনো নাম দেননি বা নিশ্চিত করেননি';

  @override
  String get effectCountsALot => 'অনেক সাহায্য করে';

  @override
  String get effectCounts => 'সাহায্য করে';

  @override
  String get effectCountsALittle => 'একটু সাহায্য করে';

  @override
  String get effectBarelyCounts => 'প্রায় সাহায্য করে না';

  @override
  String get effectCountsAgainst => 'ক্ষতি করে';

  @override
  String get effectNeeded => '“নিশ্চিত” হতে দরকার';

  @override
  String get confidenceToReachConfirmed => '“নিশ্চিত” হতে করণীয়';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi-র $name-এর একটি ভয়েস স্যাম্পলও দরকার। “ভয়েস মনে রাখুন” চালু রেখে নাম দিন।';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name নিশ্চিত। আপনার আর কিছু করার নেই।';
  }

  @override
  String get confidenceFootnote =>
      'আপনার দেওয়া লেবেল ও নিশ্চিতকরণই সবচেয়ে বেশি গুরুত্ব পায়। স্বয়ংক্রিয় লেবেল আপনি নিশ্চিত না করা পর্যন্ত প্রায় গুরুত্ব পায় না।';

  @override
  String get personWhyConfidence => 'কেন?';

  @override
  String pinPersonTitle(String name) {
    return '$name-কে পিন করুন';
  }

  @override
  String get pinAction => 'পিন করুন';

  @override
  String get unpinAction => 'আনপিন করুন';

  @override
  String personPinnedToast(String name) {
    return '$name পিন করা হয়েছে';
  }

  @override
  String personUnpinnedToast(String name) {
    return '$name আনপিন করা হয়েছে';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'কেন $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return '$name-কে মুছবেন?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name পিন করা আছে। তার ভয়েস স্যাম্পল মুছে যাবে, Omi তাকে আর চিনবে না, এবং আগের ট্রান্সক্রিপ্টে তিনি নামহীন বক্তা হিসেবে দেখাবেন। এটি ফেরানো যাবে না।';
  }

  @override
  String deleteNamedPerson(String name) {
    return '$name-কে মুছুন';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count জন, যাদের সম্পর্কে Omi নিশ্চিত নয়',
      one: '1 জন, যার সম্পর্কে Omi নিশ্চিত নয়',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'বেশিরভাগই ভুল শোনা নাম। দেখে নিন এবং যেগুলো আসল নয় সেগুলো সরিয়ে দিন।';

  @override
  String get reviewAction => 'দেখুন';

  @override
  String get cleanUpTitle => 'পরিষ্কার করুন';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi এই $count জন সম্পর্কে নিশ্চিত নয়। বেশিরভাগই ট্রান্সক্রিপ্টে ভুল শোনা নাম। যাদের রাখতে চান তাদের টিক তুলে দিন।',
      one: 'Omi এই ব্যক্তির সম্পর্কে নিশ্চিত নয়। রাখতে চাইলে টিক তুলে দিন।',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'পিন করা মানুষ কখনো পরিষ্কারের আওতায় পড়ে না।';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count জনকে মুছুন',
      one: '1 জনকে মুছুন',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count জনকে মুছে ফেলা হয়েছে',
      one: '1 জনকে মুছে ফেলা হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'পরিষ্কার করার কিছু নেই';

  @override
  String get cleanUpNothingMessage => 'এখন Omi কারও সম্পর্কে অনিশ্চিত নয়।';

  @override
  String get selectAllSkipsPinned => '“সব নির্বাচন” পিন করা মানুষদের বাদ দেয়। তাদের পাতা থেকে একে একে মুছুন।';

  @override
  String get pinnedNotSelectable => 'পিন করা, বেছে নেওয়া যাবে না';

  @override
  String get ignoredVoicesTitle => 'উপেক্ষিত ভয়েস';

  @override
  String get ignoredVoicesSubtitle => 'টিভি, পডকাস্ট ও অন্য যেসব ভয়েসকে আপনি “ব্যক্তি নয়” চিহ্নিত করেছেন';

  @override
  String get ignoredVoicesEmpty => 'কোনো উপেক্ষিত ভয়েস নেই';

  @override
  String get restoreAction => 'ফিরিয়ে আনুন';

  @override
  String get voiceRestoredToast => 'Omi এই ভয়েস নিয়ে আবার জিজ্ঞেস করতে পারে';

  @override
  String get speakerTagPromptSomeoneElse => 'অন্য কেউ…';

  @override
  String get speakerTagPromptNotAPerson => 'ব্যক্তি নয়';

  @override
  String get speakerTagPromptNotSureAction => 'নিশ্চিত নই';

  @override
  String get speakerTagPromptThatsMeAction => 'এটা আমি';

  @override
  String get speakerTagPromptClosestVoices => 'সবচেয়ে কাছের ভয়েস';

  @override
  String get speakerTagPromptRecentPeople => 'সম্প্রতি যাদের সঙ্গে কথা বলেছেন';

  @override
  String get voiceMatchClose => 'কাছাকাছি মিল';

  @override
  String get voiceMatchPossible => 'সম্ভাব্য মিল';

  @override
  String get voiceMatchWeak => 'দুর্বল মিল';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'ভয়েস মিল: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'আপনার উত্তর পরের বার Omi-কে এই ভয়েস চিনতে সাহায্য করে।';

  @override
  String get speakerTagPromptHintOwner => 'আপনার উত্তর শুধু শোনা অংশটিকে চিহ্নিত করে।';

  @override
  String speakerTagPromptSavedAs(String name) {
    return '$name হিসেবে সংরক্ষিত';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'আপনি হিসেবে সংরক্ষিত';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi এই ভয়েস নিয়ে আর জিজ্ঞেস করবে না';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return '$name হিসেবে চিহ্নিত';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'আপনি হিসেবে চিহ্নিত';

  @override
  String get speakerTagPromptNotAPersonToast => 'ব্যক্তি নয় হিসেবে চিহ্নিত';

  @override
  String get speakerTagPromptRejectedToast => 'লেবেল সরানো হয়েছে';

  @override
  String get whoIsItTitle => 'এটা কে?';

  @override
  String get newPersonEllipsis => 'নতুন ব্যক্তি…';

  @override
  String addNamedPersonAction(String name) {
    return '“$name” যোগ করুন';
  }

  @override
  String get everyoneHeader => 'সবাই';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'এই বক্তার প্রতিটি লাইনে প্রযোজ্য';

  @override
  String get collapseAction => 'গুটিয়ে নিন';

  @override
  String get speakerTagPromptNotMeAction => 'আমি নই';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'আরও $countটি কথোপকথনে তাদের লেবেল করুন।',
      one: 'আরও 1টি কথোপকথনে তাদের লেবেল করুন।',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'শর্টকাট → Siri-তে Omi চালু করুন। “$askPhrase” বা “$questionPhrase” বলুন, তারপর আপনার প্রশ্ন করুন।';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' আপনি “$searchPhrase for what I did today”-ও বলতে পারেন।';
  }

  @override
  String get updateOmi => 'Omi আপডেট করুন';

  @override
  String updateVersionReady(String version) {
    return 'ভার্সন $version প্রস্তুত';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version প্রস্তুত';
  }

  @override
  String get updateAvailableTitle => 'আপডেট উপলব্ধ';

  @override
  String get updateAvailableMessage => 'Omi-এর নতুন সংস্করণ প্রস্তুত, সংশোধন ও উন্নতিসহ।';

  @override
  String get updateRequiredTitle => 'আপডেট প্রয়োজন';

  @override
  String get updateRequiredMessage => 'Omi-এর এই সংস্করণ আর সমর্থিত নয়। রেকর্ডিং ও সিঙ্ক চালিয়ে যেতে আপডেট করুন।';

  @override
  String get exportingAllData =>
      'আপনার ডেটা রপ্তানি করা হচ্ছে… Omi খোলা রাখুন; বড় অ্যাকাউন্টের ক্ষেত্রে কয়েক মিনিট লাগতে পারে।';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count জন বক্তা',
      one: '১ জন বক্তা',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'সিঙ্ক করা কপি স্বয়ংক্রিয়ভাবে সরান';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return '$days দিন পরে সিঙ্ক করা কপি মুছে যায়';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'সিঙ্কের $days দিন পরে লোকাল কপি মুছে যায়। ক্লাউড কপি রাখা হয়।';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি লাইন লেবেল করা হয়েছে',
      one: '1টি লাইন লেবেল করা হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'ভয়েস শেখা হয়েছে',
        'pending': 'ভয়েস শেখা হচ্ছে…',
        'disabled': 'ভয়েস সংরক্ষণ বন্ধ আছে',
        'other': 'ভয়েস এখনও শেখা হয়নি',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi পরের বার $name-কে চিনতে পারবে।',
        'pending': 'এতে কয়েক সেকেন্ড লাগবে।',
        'disabled': 'Omi যাতে $name-কে চিনতে পারে, সেজন্য সেটিংসে ভয়েস সংরক্ষণ চালু করুন।',
        'other': 'Omi-র $name-এর আরও স্পষ্ট কথা দরকার এবং সে চেষ্টা চালিয়ে যাবে।',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'আগের $countটি কথোপকথনে পাওয়া গেছে',
      one: 'আগের 1টি কথোপকথনে পাওয়া গেছে',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'সম্ভাব্য',
        'soundsLike': '$name-এর মতো শোনাচ্ছে',
        'notPerson': '$name নয়',
        'alsoTitle': 'এটিও কি $name?',
        'alsoBody': 'Omi আগের কথোপকথনগুলোতে একই ভয়েস খুঁজে পেয়েছে।',
        'confirmed': 'আপনি এই লেবেল নিশ্চিত করেছেন',
        'other': 'পর্যালোচনা',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return 'এই ভয়েসের $duration';
  }

  @override
  String get findDeviceNoneTitle => 'আমরা আপনার Omi খুঁজে পাইনি';

  @override
  String get findDeviceNoneMessage => 'এটি চালু করুন এবং আপনার ফোনের কাছে ধরে রাখুন।';

  @override
  String get startupFailedDetails => 'বিস্তারিত';

  @override
  String get couldNotLoadApiKeys => 'API কী লোড করা যায়নি।';

  @override
  String get speakerTagPromptNoAction => 'না…';

  @override
  String get diagnosticsRightNow => 'এখন';

  @override
  String get diagnosticsLast7Days => 'শেষ ৭ দিন';

  @override
  String get diagnosticsConnectedFor => 'সংযুক্ত সময়';

  @override
  String get diagnosticsVerdictReconnects => 'নিজে থেকেই আবার সংযুক্ত হয়';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'স্বল্প বিচ্ছিন্নতা, প্রতিবার প্রায় $duration-এ ফিরে আসে';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'এই সপ্তাহে কোনো বিচ্ছিন্নতা নেই';

  @override
  String get diagnosticsVerdictTrouble => 'সংযোগে সমস্যা হচ্ছে';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'গত ২৪ ঘণ্টায় ব্যর্থ সংযোগ: $count';
  }

  @override
  String get diagnosticsDrops => 'বিচ্ছিন্নতা';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'ঘণ্টায় প্রায় $count';
  }

  @override
  String get diagnosticsLongestGap => 'দীর্ঘতম বিরতি';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'পেয়ার করার পর থেকে: $drops বার পুনঃসংযোগ, $failed বার সংযোগ ব্যর্থ।';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'শেষ $duration';
  }

  @override
  String get chatReplyOffline => 'সংযোগ করা যাচ্ছে না। আপনার সংযোগ পরীক্ষা করে আবার চেষ্টা করুন।';

  @override
  String get chatReplyServerError => 'আমাদের দিক থেকে কিছু ভুল হয়েছে। আবার চেষ্টা করুন।';

  @override
  String get chatReplyTimeout => 'উত্তরটি আসতে বেশি সময় নিয়েছে। আবার চেষ্টা করুন।';

  @override
  String get chatReplyNotSignedIn => 'আপনি সাইন ইন করেননি। সাইন ইন করে আবার চেষ্টা করুন।';

  @override
  String get chatAppsLoadFailed => 'চ্যাট অ্যাপ লোড করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get assistantVoiceSettingsTitle => 'ভয়েস';

  @override
  String get assistantVoice => 'অ্যাসিস্ট্যান্টের ভয়েস';

  @override
  String get voiceSharedAcrossDevices => 'আপনার নির্বাচিত ভয়েস মোবাইল ও ডেস্কটপে শেয়ার করা হয়।';

  @override
  String get readChatRepliesAloud => 'চ্যাটের উত্তরগুলো জোরে পড়ুন';

  @override
  String get readChatRepliesAloudDescription => 'শুধুমাত্র \"ভয়েস রেসপন্স\" অনুমতি দিলেই কথা বলে।';

  @override
  String get voicePreviewSample => 'হাই, আমি Omi। এটাই আমার ভয়েস।';

  @override
  String get peopleStatsIncomplete => 'সংখ্যাগুলো অসম্পূর্ণ হতে পারে।';

  @override
  String get previousDay => 'আগের দিন';

  @override
  String get nextDay => 'পরের দিন';

  @override
  String noTasksOnDate(Object date) {
    return '$date-এ কোনো কাজ নেই';
  }

  @override
  String get reprocessingConversationProgress => 'কথোপকথন আবার প্রক্রিয়া করা হচ্ছে…';

  @override
  String get conversationReprocessed => 'কথোপকথন আপডেট হয়েছে';

  @override
  String get loadingTranscript => 'ট্রান্সক্রিপ্ট লোড হচ্ছে…';

  @override
  String get transcriptLoadFailed => 'ট্রান্সক্রিপ্ট লোড করা যায়নি।';

  @override
  String get processingConversationProgress => 'কথোপকথন প্রক্রিয়া করা হচ্ছে…';

  @override
  String get conversationProcessingFailedMessage => 'এই কথোপকথনটি প্রক্রিয়া করা যায়নি।';

  @override
  String get waitForReprocessing => 'পুনরায় প্রক্রিয়াকরণ শেষ হওয়া পর্যন্ত অপেক্ষা করুন।';

  @override
  String get unnamedSpeakerLabel => 'স্পিকার';

  @override
  String get unresolvedSpeakersNotice => 'এই কথোপকথনের রেকর্ডিংগুলি জুড়ে স্পিকারের লেবেল মিলে নাও যেতে পারে।';

  @override
  String get unresolvedSpeakersTitle => 'স্পিকার লেবেল সম্পর্কে';

  @override
  String get unresolvedSpeakersMessage =>
      'রেকর্ডিং জুড়ে Omi অন্য কণ্ঠস্বরগুলো আলাদা করতে পারেনি। কে কথা বলছে তা নাম দিতে স্পিকার লেবেলে ট্যাপ করুন।';

  @override
  String get nameSpeakerTitle => 'স্পিকারের নাম দিন';

  @override
  String get playbackPreparingAudio => 'অডিও প্রস্তুত হচ্ছে…';

  @override
  String get playbackBackToCurrent => 'বর্তমানে ফিরে যান';

  @override
  String get playbackAudioUnavailable => 'অডিও উপলব্ধ নয়';

  @override
  String get playbackAudioLoadFailed => 'অডিও লোড করা যায়নি';

  @override
  String get playbackAudioNetworkFailed => 'সংযোগ পরীক্ষা করুন';

  @override
  String get dismiss => 'সরিয়ে দিন';

  @override
  String get showOnLockScreen => 'লক স্ক্রিনে দেখান';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'এই অ্যাকাউন্টটি মুছে ফেলা হচ্ছে। অন্য অ্যাকাউন্ট দিয়ে সাইন ইন করুন, অথবা কয়েক মিনিট অপেক্ষা করে আবার চেষ্টা করুন।';

  @override
  String get onboardingSetupTitle => 'আপনার Omi সেট আপ করা হচ্ছে';

  @override
  String get onboardingSetupSubtitle => 'Omi-কে একটু সময় দিন, আপনার জন্য সাজিয়ে নিচ্ছে';

  @override
  String get onboardingSetupStepWorkspace => 'আপনার ওয়ার্কস্পেস প্রস্তুত করা হচ্ছে';

  @override
  String get onboardingSetupStepLanguage => 'আপনার ভাষার জন্য ট্রান্সক্রিপশন টিউন করা হচ্ছে';

  @override
  String get onboardingSetupStepMemory => 'আপনার মেমরি সেট আপ করা হচ্ছে';

  @override
  String get onboardingSetupStepDevices => 'আপনার ডিভাইস সংযুক্ত করা হচ্ছে';

  @override
  String get onboardingSetupStepPersonalize => 'আপনার অভিজ্ঞতা ব্যক্তিগতকরণ করা হচ্ছে';

  @override
  String get onboardingRatingPromptTitle => 'আপনি কি Omi উপভোগ করছেন?';

  @override
  String get onboardingRatingPromptYes => 'হ্যাঁ';

  @override
  String get onboardingRatingPromptNo => 'না';

  @override
  String get partialRecording => 'আংশিক রেকর্ডিং';

  @override
  String get importTranscriptFiles => 'ট্রান্সক্রিপ্ট ফাইল';

  @override
  String get importTranscriptFilesDescription => 'SRT, VTT বা TXT ট্রান্সক্রিপ্ট, বা সেগুলোর একটি ZIP নির্বাচন করুন';

  @override
  String get importTooManyAttempts => 'এই মুহূর্তে অনেক বেশি আমদানি চলছে। পরে আবার চেষ্টা করুন।';

  @override
  String get importFileTooLarge => 'এই ফাইলটি আমদানি করার জন্য অনেক বড়।';

  @override
  String get importUnsupportedFileType => 'এই ধরনের ফাইল আমদানি করা যায় না।';

  @override
  String get reviewTitle => 'পর্যালোচনা';

  @override
  String get reviewEntryTitle => 'আপনার জন্য প্রশ্ন';

  @override
  String reviewRemaining(int count) {
    return 'আর $countটি বাকি';
  }

  @override
  String get reviewQuestionSpeaker => 'এটি কে বলেছেন?';

  @override
  String reviewQuestionSamePerson(String name) {
    return '“$name”-এর মতো একই ব্যক্তি?';
  }

  @override
  String get reviewSpellingContext => 'কথোপকথনের প্রসঙ্গ';

  @override
  String get reviewQuestionSpelling => 'এটি কীভাবে লেখা হয়?';

  @override
  String get reviewPlayClip => 'ক্লিপ চালান';

  @override
  String get reviewStopClip => 'ক্লিপ থামান';

  @override
  String get reviewOpenDetailsHint => 'বিস্তারিত খোলে';

  @override
  String get reviewAnswerMe => 'আমি';

  @override
  String get reviewAnswerOther => 'অন্য';

  @override
  String get reviewAddTask => 'টাস্ক যোগ করুন';

  @override
  String get reviewAnswerFailed => 'আপনার উত্তর সংরক্ষণ করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String reviewAnswersConversations(int count) {
    return 'এই উত্তর $countটি কথোপকথনে লেবেল দেয়';
  }

  @override
  String get reviewUnknownSpeaker => 'অজানা বক্তা';

  @override
  String get reviewNewPersonName => 'তাঁর নাম';

  @override
  String get reviewSomeoneElse => 'অন্য কেউ…';

  @override
  String get reviewConfirm => 'নিশ্চিত করুন';

  @override
  String reviewConfirmPerson(String name) {
    return '$name-কে নিশ্চিত করুন';
  }

  @override
  String get reviewNotSure => 'নিশ্চিত নই';

  @override
  String get reviewOpenConversation => 'কথোপকথন';

  @override
  String get reviewTaskField => 'টাস্ক';

  @override
  String get reviewDue => 'শেষ তারিখ';

  @override
  String get reviewNoDate => 'নেই';

  @override
  String get reviewProject => 'প্রজেক্ট';

  @override
  String get reviewReasonAlreadyDone => 'আগেই হয়ে গেছে';

  @override
  String get reviewReasonNotMine => 'আমার নয়';

  @override
  String get reviewReasonNotUseful => 'কাজের নয়';

  @override
  String get reviewYesMerge => 'হ্যাঁ, মার্জ করুন';

  @override
  String reviewConversationCount(int count) {
    return 'কথোপকথন: $count';
  }

  @override
  String get reviewSpellingCustom => 'লিখুন';

  @override
  String get reviewLoadFailed => 'আপনার প্রশ্নগুলো লোড করা যায়নি।';

  @override
  String get reviewCaughtUpTitle => 'উত্তর দেওয়ার কিছু নেই';

  @override
  String get reviewCaughtUpBody => 'Omi শুধু তখনই এখানে প্রশ্ন করবে যখন আপনাকে প্রয়োজন।';

  @override
  String get reviewRecentChanges => 'সাম্প্রতিক পরিবর্তন';

  @override
  String get reviewChangeAfter => 'পরে';

  @override
  String get reviewChangeBefore => 'আগে';

  @override
  String get reviewChangeRemoved => 'সক্রিয় তালিকা থেকে সরানো হয়েছে';

  @override
  String get reviewChangesIntro => 'গত ৩০ দিনে Omi নিজে কী বদলেছে। ভুল মনে হলে পূর্বাবস্থায় ফেরান।';

  @override
  String get reviewChangeUndone => 'পূর্বাবস্থায় ফেরানো হয়েছে। Omi এটি নিজে আর করবে না।';

  @override
  String get reviewChangeFailed => 'এই পরিবর্তনটি আপডেট করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get reviewChangesLoadFailed => 'সাম্প্রতিক পরিবর্তন লোড করা যায়নি।';

  @override
  String get reviewNoChangesTitle => 'এখনও কোনো পরিবর্তন নেই';

  @override
  String get reviewNoChangesBody => 'Omi আপনার নোট গুছিয়ে দিলে পরিবর্তনগুলো এখানে দেখা যাবে।';

  @override
  String get reviewChangesSectionTerms => 'নাম ও শব্দ';

  @override
  String get reviewChangesSectionTitles => 'শিরোনাম ও সারাংশ';

  @override
  String get reviewChangesSectionOther => 'অন্যান্য পরিবর্তন';

  @override
  String get reviewChangeUndoAll => 'সব পূর্বাবস্থায় ফেরান';

  @override
  String get reviewChangeViewConversation => 'কথোপকথন দেখুন';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'ফেরানো যায়নি: $failed/$total। আবার চেষ্টা করুন।';
  }

  @override
  String get reviewShowMore => 'আরও দেখুন';

  @override
  String get entityKeptCurrent => 'Omi হালনাগাদ রাখে';

  @override
  String get entityNotRight => 'ঠিক নয়?';

  @override
  String get entityCorrectionTitle => 'কী ঠিক নয়?';

  @override
  String get entityCorrectionHint => 'Omi-কে বলুন কী ঠিক করতে হবে';

  @override
  String get entityCorrectionSaved => 'ধন্যবাদ। Omi এটি ঠিক করবে।';

  @override
  String get entityCorrectionFailed => 'আপনার সংশোধন পাঠানো যায়নি। আবার চেষ্টা করুন।';

  @override
  String get entityLoadFailed => 'এই পেজ লোড করা যায়নি।';

  @override
  String get entityProject => 'প্রজেক্ট';

  @override
  String get entityProjects => 'প্রজেক্টসমূহ';

  @override
  String get entityDecisions => 'সিদ্ধান্ত';

  @override
  String get entityOpenTasks => 'খোলা টাস্ক';

  @override
  String get entityOpenThreads => 'খোলা আলোচনা';

  @override
  String entityWaitingOn(String name) {
    return '$name-এর জন্য অপেক্ষা';
  }

  @override
  String entityDue(String date) {
    return 'শেষ তারিখ $date';
  }

  @override
  String get entityWhatOmiKnows => 'Omi যা জানে';

  @override
  String get entityRecentConversations => 'সাম্প্রতিক কথোপকথন';

  @override
  String get tasksNoProject => 'কোনো প্রজেক্ট নেই';

  @override
  String get tasksGroupByProject => 'প্রজেক্ট অনুযায়ী গ্রুপ';

  @override
  String get tasksGroupByDate => 'তারিখ অনুযায়ী গ্রুপ';

  @override
  String get dreamReportTitle => 'Dream রিপোর্ট';

  @override
  String get dreamReportLiveBanner =>
      'Dream নিজেই এই পরিবর্তনগুলো প্রয়োগ করে। সাম্প্রতিক পরিবর্তন থেকে যেকোনোটি পূর্বাবস্থায় ফেরান।';

  @override
  String get dreamReportRunNow => 'এখনই চালান';

  @override
  String get dreamReportRunLimit => 'আজ আর কোনো ম্যানুয়াল রান বাকি নেই';

  @override
  String get dreamReportRunInProgress => 'একটি পাস ইতিমধ্যে চলছে। এক মিনিট পরে আবার চেষ্টা করুন।';

  @override
  String get dreamReportRunFailed => 'Dream চালানো যায়নি। আবার চেষ্টা করুন।';

  @override
  String get dreamReportIdle => 'দেখার মতো নতুন কিছু এখনও নেই।';

  @override
  String get dreamReportLoadFailed => 'Dream রিপোর্ট লোড করা যায়নি।';

  @override
  String get dreamReportEmptyTitle => 'এখনও কোনো পাস নেই';

  @override
  String get dreamReportEmptyBody =>
      'নতুন কার্যকলাপ জমা হলে বা যখনই আপনি ‘এখনই চালান’ ট্যাপ করেন, Dream ব্যাকগ্রাউন্ডে একটি পাস চালায়।';

  @override
  String get dreamReportScheduled => 'নির্ধারিত';

  @override
  String get dreamReportManual => 'ম্যানুয়াল';

  @override
  String dreamReportFailed(String error) {
    return 'ব্যর্থ ($error)';
  }

  @override
  String get dreamReportTimedOut => 'সময়সীমায় থেমে গেছে';

  @override
  String get dreamReportNothingFound => 'ঠিক করার মতো কিছু নেই';

  @override
  String get dreamReportWouldFix => 'ঠিক করত';

  @override
  String get dreamReportFixed => 'ঠিক করা হয়েছে';

  @override
  String get dreamReportWouldAsk => 'আপনাকে জিজ্ঞাসা করত';

  @override
  String get dreamReportWouldSuggestTasks => 'কাজের পরামর্শ দিত';

  @override
  String get dreamReportLearnedWords => 'শেখা শব্দ';

  @override
  String get dreamReportDeletedItem => 'মুছে ফেলা আইটেম';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'আজ আর $countটি ম্যানুয়াল রান বাকি',
      one: 'আজ আর ১টি ম্যানুয়াল রান বাকি',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixesটি সংশোধন',
      one: '১টি সংশোধন',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asksটি পরামর্শ',
      one: '১টি পরামর্শ',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'এই অংশের জন্য উত্তর সংরক্ষিত হয়েছে।';

  @override
  String get pinPersonDescription =>
      'পিন করা মানুষজন আপনার মানুষ তালিকার শীর্ষে থাকে এবং পরিষ্কার করুন দিয়ে সরানো হয় না।';

  @override
  String get chatAppsProblemFailed => 'কিছু ভুল হয়েছে। আবার চেষ্টা করুন।';

  @override
  String chatAppsIsConnected(String app) {
    return '$app সংযুক্ত হয়েছে';
  }

  @override
  String get chatAppsRefreshFailed => 'রিফ্রেশ করা যায়নি। সর্বশেষ যা দেখেছিলাম তা দেখানো হচ্ছে।';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'শুধু-পড়ার। $app-এ Omi-কে উত্তর দিন।';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'ধন্যবাদ। প্রস্তুত হলে WhatsApp এখানে দেখা যাবে।';

  @override
  String get chatAppsUseTelegramForNow => 'আপাতত Telegram ব্যবহার করুন';

  @override
  String chatAppsCouldNotOpen(String app) {
    return '$app খোলা যায়নি। অ্যাপটি ইনস্টল করা আছে কিনা দেখে আবার চেষ্টা করুন।';
  }

  @override
  String get chatAppsTryPromise => 'গতকাল স্যামকে আমি কী প্রতিশ্রুতি দিয়েছিলাম?';

  @override
  String get chatAppsDoesSave => 'স্মৃতি সংরক্ষণ করে এবং আপনার কাজ পরিচালনা করে';

  @override
  String get chatAppsOnTheList => 'তালিকায় আছেন';

  @override
  String get chatAppsNoChatsTitle => 'এখনো কোনো চ্যাট নেই';

  @override
  String chatAppsInChannel(String app) {
    return '$app-এ';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi শুধু আপনার জন্য একটি ব্যক্তিগত লিংক দিয়ে Telegram খুলবে।';

  @override
  String get chatAppsOpenMessages => 'মেসেজ খুলুন';

  @override
  String chatAppsDisconnectTitle(String app) {
    return '$app সংযোগ বিচ্ছিন্ন করবেন?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'স্বাস্থ্য, টাকাপয়সা এবং আপনি যা ব্যক্তিগত চিহ্নিত করেছেন, তা চ্যাট অ্যাপের বাইরে থাকে।';

  @override
  String get chatAppsConnectIMessageMessage =>
      'আপনি যে নম্বর ব্যবহার করতে চান সেখান থেকে Omi-কে একটি মেসেজ পাঠান। এর কোডটি ওই নম্বরকে আপনার অ্যাকাউন্টের সাথে যুক্ত করে।';

  @override
  String get chatAppsWhatsAppMessage => 'আমরা Omi-কে WhatsApp-এ আনার কাজ করছি। প্রস্তুত হলে এখানে দেখা যাবে।';

  @override
  String chatAppsNoChatsMessage(String app) {
    return '$app-এ Omi-র সাথে আপনার চ্যাটগুলো এখানে দেখা যাবে।';
  }

  @override
  String get chatAppsViewChats => 'চ্যাট দেখুন';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi $app-এ উত্তর দেওয়া বন্ধ করবে এবং এর জন্য রাখা চ্যাট ইতিহাস মুছে ফেলবে। $app-এ থাকা মেসেজগুলো সেখানেই থাকবে।';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'এখানে এই চ্যাটগুলো শুধু-পড়ার। $app-এ উত্তর দিন।';
  }

  @override
  String get chatAppsAddToContacts => 'Omi-কে কন্ট্যাক্টসে যোগ করুন';

  @override
  String get chatAppsProPerkContext => 'Omi প্রতিটি অ্যাপ জুড়ে প্রসঙ্গ মনে রাখে';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram ও iMessage আজই কাজ করে, একই স্মৃতি ও কাজ নিয়ে।';

  @override
  String get chatAppsComingLater => 'পরে আসছে';

  @override
  String get chatAppsProblemRateLimited => 'অনেকবার চেষ্টা হয়েছে। এক মিনিট অপেক্ষা করে আবার চেষ্টা করুন।';

  @override
  String get chatAppsMessage => 'মেসেজ';

  @override
  String chatAppsOpenApp(String app) {
    return '$app খুলুন';
  }

  @override
  String get chatAppsTelegramSubtitle => 'দুই ট্যাপে সেট আপ করুন';

  @override
  String get chatAppsLoadFailedTitle => 'চ্যাট অ্যাপ লোড করা যায়নি';

  @override
  String get chatAppsInsights => 'Omi-র ইনসাইট';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'বন্ধ: আপনি এগুলো শুধু $app-এ দেখবেন।';
  }

  @override
  String get chatAppsProPerkText => 'Telegram ও iMessage থেকে Omi-কে টেক্সট করুন';

  @override
  String get chatAppsVoiceNotesSubtitle => 'একটি ভয়েস নোট পাঠান, Omi তার উত্তর দেবে।';

  @override
  String get chatAppsPartOfPro => 'চ্যাট অ্যাপ Omi Pro-র অংশ';

  @override
  String get chatAppsMessagesApp => 'মেসেজ';

  @override
  String get chatAppsTelegramOtherDevice => 'অন্য ডিভাইসে Telegram?';

  @override
  String get chatAppsHeroMessage =>
      'Telegram বা iMessage থেকে আপনার দিন সম্পর্কে জিজ্ঞাসা করুন, স্মৃতি সংরক্ষণ করুন এবং কাজ পরিচালনা করুন। আপনার চ্যাট আপনার ব্যবহৃত অ্যাপেই থাকে, আর Omi সব জায়গায় মনে রাখে আপনারা কী নিয়ে কথা বলেছেন।';

  @override
  String get chatAppsTryRemind => 'রবিবার মাকে ফোন করার কথা মনে করিয়ে দাও';

  @override
  String get chatAppsChannelsTitle => 'চ্যাট অ্যাপ';

  @override
  String get chatAppsDoesAnswer => 'আপনার কথোপকথন ও স্মৃতি নিয়ে প্রশ্নের উত্তর দেয়';

  @override
  String chatAppsChannelChats(String app) {
    return '$app চ্যাট';
  }

  @override
  String get chatAppsIncludedWithPro => 'OMI PRO-তে অন্তর্ভুক্ত';

  @override
  String get chatAppsLink => 'লিংক';

  @override
  String get chatAppsNeverMessagesOthers => 'আপনার হয়ে কখনো অন্য কাউকে মেসেজ করে না';

  @override
  String get chatAppsNotConnectedTitle => 'সংযুক্ত নয়';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Omi-র সাথে আপনার চ্যাট Telegram-ও সংরক্ষণ করে। Omi শুধু আপনাকেই উত্তর দেয়, অন্য কাউকে নয়, এবং আপনি যেকোনো সময় সংযোগ বিচ্ছিন্ন করতে পারেন।';

  @override
  String get chatAppsProblemOffline => 'আপনি অফলাইনে আছেন। সংযোগ পরীক্ষা করে আবার চেষ্টা করুন।';

  @override
  String get chatAppsIMessageSubtitle => 'আপনার ফোন নম্বর থেকে Omi-কে টেক্সট করুন';

  @override
  String get chatAppsPrivateMemories => 'ব্যক্তিগত স্মৃতি অ্যাপেই রাখুন';

  @override
  String get chatAppsConnectTelegramTitle => 'Telegram সংযুক্ত করুন';

  @override
  String get chatAppsInsightsSubtitle => 'Omi-কে এখানে আপনাকে রিক্যাপ বা ইনসাইট পাঠাতে দিন।';

  @override
  String get chatAppsTelegramWaiting => 'Telegram-এ Start ট্যাপ করার জন্য অপেক্ষা করা হচ্ছে…';

  @override
  String get chatAppsEntrySubtitle => 'প্রতিদিন যেসব অ্যাপ ব্যবহার করেন, সেখান থেকেই Omi-র সাথে কথা বলুন।';

  @override
  String chatAppsConnectedAs(String handle) {
    return '$handle হিসেবে সংযুক্ত';
  }

  @override
  String get chatAppsProPerkSave => 'চ্যাট থেকেই স্মৃতি সংরক্ষণ করুন ও কাজ পরিচালনা করুন';

  @override
  String get chatAppsConnectIMessageTitle => 'সংযোগ করতে Omi-কে টেক্সট করুন';

  @override
  String get chatAppsWaitingMessage => 'মেসেজ অ্যাপে মেসেজটি পাঠান। Omi পাওয়ামাত্র এই স্ক্রিন আপডেট হবে।';

  @override
  String get chatAppsShowInApp => 'এই চ্যাটগুলো Omi অ্যাপে দেখান';

  @override
  String get chatAppsCodeExpiredMessage => 'নতুন কোড নিন এবং মেসেজ অ্যাপ থেকে পাঠান।';

  @override
  String get chatAppsNoMessages => 'কোনো মেসেজ নেই';

  @override
  String get chatAppsHeroTitle => 'যেখানে চ্যাট করেন, সেখানেই Omi-র সাথে চ্যাট করুন';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage এবং আরও';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'কোডের মেয়াদ শেষ হবে $time পর';
  }

  @override
  String get chatAppsNotConnectedMessage => 'এই চ্যাট অ্যাপের সংযোগ বিচ্ছিন্ন করা হয়েছে।';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi শুধু আপনাকেই উত্তর দেয়। সে কখনো আগে টেক্সট করে না।';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'সংযোগ বিচ্ছিন্ন করলে $app-এর জন্য Omi যে ইতিহাস রাখে তা মুছে যায়।';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'যেকোনো সময় $app-এ Omi-কে মেসেজ করুন।';
  }

  @override
  String get chatAppsTryAsking => 'জিজ্ঞাসা করে দেখুন';

  @override
  String get chatAppsTelegramStepReturn => 'এখানে ফিরে আসুন। কাজ হয়েছে কিনা আমরা নিশ্চিত করব।';

  @override
  String get chatAppsDoesFiles => 'ফাইল, ছবি ও ভয়েস নোট পাঠায় এবং গ্রহণ করে';

  @override
  String get chatAppsTryWeek => 'আমার সপ্তাহটা তিন লাইনে সংক্ষেপ করো';

  @override
  String chatAppsChannelFooter(String app) {
    return 'আপনার $app চ্যাট $app-এই থাকে। অ্যাপে এবং আপনার অন্য চ্যাট অ্যাপে আপনারা কী নিয়ে কথা বলেছেন, Omi তা এখনও জানে।';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp আসছে';

  @override
  String get chatAppsCodeExpiredTitle => 'এই কোডের মেয়াদ শেষ';

  @override
  String get chatAppsProblemUnavailable => 'আপনার অ্যাকাউন্টের জন্য চ্যাট অ্যাপ এখনো উপলব্ধ নয়।';

  @override
  String get chatAppsWhatOmiDoes => 'চ্যাট অ্যাপে Omi কী করে';

  @override
  String get chatAppsVoiceNotes => 'ভয়েস নোট';

  @override
  String get chatAppsNotAvailableYet => 'এখনো উপলব্ধ নয়';

  @override
  String get chatAppsOpenMessagesAgain => 'আবার মেসেজ খুলুন';

  @override
  String chatAppsConnectedOn(String date) {
    return 'সংযুক্ত হয়েছে $date';
  }

  @override
  String get chatAppsWaitingTitle => 'আপনার টেক্সটের অপেক্ষায়';

  @override
  String get chatAppsEntryTitle => 'Omi-র সাথে চ্যাট করুন';

  @override
  String get chatAppsTelegramStepOpen => 'নিচে Open Telegram-এ ট্যাপ করুন';

  @override
  String get chatAppsShowInAppOn => 'চালু: এগুলো Omi অ্যাপে শুধু-পড়ার চ্যাট হিসেবে দেখা যাবে।';

  @override
  String chatAppsDisconnectChannel(String app) {
    return '$app সংযোগ বিচ্ছিন্ন করুন';
  }

  @override
  String get chatAppsTelegramStepStart => 'Omi-র সাথে আপনার চ্যাটে Start-এ ট্যাপ করুন';

  @override
  String get chatAppsLocked => 'Omi Pro প্রয়োজন';

  @override
  String chatAppsIMessageBody(String code) {
    return 'হাই Omi, লিংক কোড $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return '$app-এ চ্যাট';
  }

  @override
  String get chatAppsContactsApp => 'কন্ট্যাক্টস';

  @override
  String get chatAppsCodeNote => 'কোডটি একবারই কাজ করে এবং ১০ মিনিটে মেয়াদ শেষ হয়।';

  @override
  String get chatAppsMoreComing => 'আরও অ্যাপ আসছে।';

  @override
  String get chatAppsInTheMeantime => 'ততক্ষণ';

  @override
  String get chatAppsGetNewCode => 'নতুন কোড নিন';

  @override
  String get chatAppsNotifyMe => 'জানান';

  @override
  String get chatAppsPrefilled => 'আগে থেকে পূরণ করা';

  @override
  String chatAppsTextThisTo(String address) {
    return 'খোলেনি? এটি $address নম্বরে টেক্সট করুন';
  }

  @override
  String get chatAppsLinkExpired => 'লিংকটির মেয়াদ শেষ। নতুন লিংকের জন্য Open Telegram-এ ট্যাপ করুন।';

  @override
  String chatAppsIMessageTo(String address) {
    return 'প্রাপক: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return '“$task” সম্পন্ন হিসেবে চিহ্নিত করবেন?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return '“$task” কাজটি সরিয়ে দেবেন?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return '“$name” আর “$other” কি একই ব্যক্তি?';
  }

  @override
  String get reviewProposalMergeMemories => 'দুটি সদৃশ স্মৃতি একত্র করবেন?';

  @override
  String get reviewProposalMemory => 'এই স্মৃতিটি আপডেট করবেন?';

  @override
  String reviewProposalEntitySummary(String name) {
    return '“$name”-এর সারাংশ আপডেট করবেন?';
  }

  @override
  String get reviewProposalGeneric => 'এই প্রস্তাবিত সংশোধনটি প্রয়োগ করবেন?';

  @override
  String get reviewProposalApply => 'প্রয়োগ করুন';

  @override
  String get reviewProposalSuggested => 'প্রস্তাবিত';

  @override
  String get reviewQuestionOutOfDate => 'এই প্রশ্নটি পুরোনো হয়ে গেছে, তাই কিছুই পরিবর্তন হয়নি।';

  @override
  String get reviewProposalConflict => 'Dream প্রস্তাব দেওয়ার পর এটি বদলে গেছে, তাই কিছুই প্রয়োগ করা হয়নি।';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি আইটেম',
      one: '১টি আইটেম',
      zero: 'কোনো আইটেম নেই',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'সুপারিশকৃত';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'সব প্ল্যান দেখুন';

  @override
  String get paywallComparePlans => 'প্ল্যান দেখুন';

  @override
  String get paywallYourPlan => 'আপনার প্ল্যান';

  @override
  String get paywallNotNow => 'এখন নয়';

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
  String get firstCaptureOmi => 'আমার কাছে Omi আছে';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'আপনার Omi কানেক্ট করুন';

  @override
  String get firstCaptureConnectDescription =>
      'আপনার Omi পেয়ার করুন এবং এটি সারাদিন আপনার কথোপকথন হ্যান্ডস-ফ্রি ক্যাপচার করবে।';

  @override
  String get firstCaptureConnect => 'আমার Omi কানেক্ট করুন';

  @override
  String get firstCaptureNoDevice => 'আমার কাছে এখনও Omi নেই';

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
      'দেখুন আপনার Omi চার্জ করা আছে এবং এর লাইট লাল কিনা। এটি আপনার ফোনের কাছে ধরে আবার চেষ্টা করুন।';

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
  String get paywallOutlineHeadline => 'আর কখনো একটি শব্দও মিস করবেন না।';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/বছর',
        'other': '/মাস',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/বছর',
        'other': '/মাস',
      },
    );
    return '$days দিন বিনামূল্যে, তারপর $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Omi দিয়ে আপনার ফোন কল রেকর্ড করুন';

  @override
  String get paywallTrialHeadline => 'আপনার বিনামূল্যে ট্রায়াল যেভাবে কাজ করে।';

  @override
  String get paywallTrialSlideSummariesTitle => 'সীমাহীন সারাংশ, Pro-তে সবসময় খোলা';

  @override
  String get paywallTrialSlideSummariesBody =>
      'প্রতিটি কথোপকথন পরবর্তী পদক্ষেপ সহ একটি পরিচ্ছন্ন সারাংশে পরিণত হয়, যাতে কিছুই বাদ না পড়ে।';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'সেরা মানের ট্রান্সক্রিপশন';

  @override
  String get paywallTrialChipDetails => 'আরও বিস্তারিত তথ্য ধরে';

  @override
  String get paywallTrialChipSpeakers => 'বক্তাদের আলাদা করে চিনতে পারে';

  @override
  String get paywallTrialChipNoise => 'গোলমালপূর্ণ ঘরেও কাজ করে';

  @override
  String get paywallTrialChipAccents => 'বিভিন্ন উচ্চারণ বুঝতে পারে';

  @override
  String get paywallTrialChipJargon => 'আপনার পরিভাষা এবং নাম জানে';

  @override
  String get paywallTrialSlideSpeakersTitle => 'বক্তাদের নাম, স্বয়ংক্রিয়ভাবে শনাক্তকৃত';

  @override
  String get paywallTrialSlideAskTitle => 'মাসে 1,000 প্রশ্ন, প্রতিটি কথোপকথনে';

  @override
  String get paywallTrialBubbleFollowUp => 'এই মিটিং থেকে একটি ফলো-আপ ইমেল তৈরি করুন।';

  @override
  String get paywallTrialBubbleConflicts => 'মঙ্গলবার জন যা বলেছিল তার সাথে কোনো বিরোধ আছে কি?';

  @override
  String get paywallTrialBubbleBlockers => 'আমাদের গতি কমাতে পারে এমন কিছু খুঁজুন।';

  @override
  String get paywallTrialSlideAppsTitle => 'আপনার পছন্দের অ্যাপগুলির সাথে কাজ করে';

  @override
  String get paywallTrialTodayTitle => 'আজ';

  @override
  String get paywallTrialTodayBody => 'Pro-এর সবকিছু আনলক করা আছে।';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days দিন বিনামূল্যে';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days দিনের Omi Pro, আমাদের পক্ষ থেকে।';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return '$days দিনের মধ্যে';
  }

  @override
  String get paywallTrialEndsBody => 'ট্রায়াল শেষ হবে। বাতিল না করলে আপনার থেকে চার্জ নেওয়া হবে।';

  @override
  String get paywallTrialFeatureModels => 'সর্বশেষ এআই মডেল';

  @override
  String get paywallTrialProofLabel => 'লোকে কী বলছে';

  @override
  String get paywallTrialFeatureAsk => 'মাসে Omi-কে 1,000 প্রশ্ন';

  @override
  String get paywallTrialBilledMonthly => 'মাসিক বিল করা হয়';

  @override
  String get paywallTrialBilledYearly => 'বার্ষিক বিল করা হয়';

  @override
  String paywallTrialCta(String price) {
    return '$price দিয়ে শুরু করুন';
  }

  @override
  String get paywallTrialCodeHint => 'Omi Pro কোড আছে? পরের স্ক্রিনে সেটি দিন।';

  @override
  String get paywallTrialCancelNote => 'যেকোনো সময় বাতিল করুন। কোনো ফি নেই, কোনো জরিমানা নেই।';

  @override
  String get paywallMonthlyFallbackTitle => 'এক বছরের জন্য এখনও প্রস্তুত নন?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'এর বদলে মাসিক দিয়ে শুরু করুন। একই $days দিন বিনামূল্যে, তারপর মাসে $price। যেকোনো সময় বাতিল করুন।';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'মাসিক বিনামূল্যে চেষ্টা করুন';

  @override
  String paywallTrialStarted(int days) {
    return 'আপনার Omi Pro-এর $days-দিনের ফ্রি ট্রায়াল শুরু হয়েছে।';
  }

  @override
  String get paywallCancelAnytime => 'যেকোনো সময় বাতিল করুন।';

  @override
  String get connectAnAgent => 'একটি এজেন্ট সংযুক্ত করুন';

  @override
  String syncCardSyncingAmount(String amount) {
    return '$amount অডিও সিঙ্ক হচ্ছে';
  }

  @override
  String get syncCardSyncingTitle => 'আপনার রেকর্ডিং সিঙ্ক হচ্ছে';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Omi থেকে ডাউনলোড · $done / $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'আপলোড · $done / $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount সিঙ্কের জন্য প্রস্তুত';
  }

  @override
  String get syncDetailsTitle => 'সিঙ্কের বিবরণ';

  @override
  String get syncDetailsRightNow => 'এই মুহূর্তে';

  @override
  String get syncDetailsYourOmi => 'আপনার Omi';

  @override
  String get syncDetailsTransferSpeed => 'ট্রান্সফার গতি';

  @override
  String get syncDetailsWaitingOnOmi => 'Omi-তে অপেক্ষমাণ';

  @override
  String get syncDetailsWaitingOnPhone => 'এই ফোনে অপেক্ষমাণ';

  @override
  String get syncDetailsTranscribing => 'লেখায় রূপান্তর করা হচ্ছে';

  @override
  String get syncDetailsAudioFiles => 'অডিও ফাইল';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'ফলাফলের অপেক্ষায় থাকা আপলোড করা ফাইল';

  @override
  String get syncDetailsCopy => 'সাপোর্টের জন্য বিবরণ কপি করুন';

  @override
  String get chatAppsChannelPlanRequired => 'Omi Pro-এ উপলব্ধ';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app পূর্ণ হয়ে গেছে';
  }

  @override
  String get chatAppsJoinWaitlist => 'অপেক্ষা তালিকায় যোগ দিন';

  @override
  String get chatAppsOnWaitlist => 'আপনি অপেক্ষা তালিকায় আছেন';

  @override
  String get chatAppsWaitlistJoined => 'আপনি অপেক্ষা তালিকায় আছেন। জায়গা খালি হলে আমরা জানাব।';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'সব তৈরি, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'স্যামের সঙ্গে দুপুরের খাবার, যিনি জুনে লিসবনে চলে যাচ্ছেন। শুক্রবারের মধ্যে টিমকে ডেক পাঠাতে আর বাড়ি ফেরার পথে দুধ কিনতে হবে।';

  @override
  String get onboardingActDemoTask1 => 'শুক্রবারের মধ্যে টিমকে ডেক পাঠানো';

  @override
  String get onboardingActDemoTask2 => 'ফেরার পথে দুধ কেনা';

  @override
  String get onboardingActDemoTitle => 'স্যামের সাথে লাঞ্চ';

  @override
  String get onboardingActDictateBody => 'নিজের মতো করে বলুন। বাকিটা Omi সামলাবে।';

  @override
  String get onboardingActDictateBodyOmi => 'শুধু কথা বলুন। আপনার Omi শুনছে।';

  @override
  String get onboardingActDictateExample =>
      'এইমাত্র স্যামের সাথে লাঞ্চ করলাম, ও জুনে লিসবনে চলে যাচ্ছে! মনে করিয়ে দিও শুক্রবারের মধ্যে টিমকে ডেকটা পাঠাতে, আর ফেরার পথে দুধ কিনতে।';

  @override
  String get onboardingActDictateHint => 'শেষ হলে টিক চিহ্নে ট্যাপ করুন';

  @override
  String get onboardingActDictateTitle => 'Omi-কে আপনার দিনের কথা বলুন';

  @override
  String get onboardingActIntro => 'চলুন Omi চেষ্টা করি।';

  @override
  String get onboardingActJustNow => 'এইমাত্র';

  @override
  String get onboardingActMicAllow => 'মাইক্রোফোন অনুমতি দিন';

  @override
  String get onboardingActMicBody => 'যাতে আপনি কথা বললে Omi শুনতে পায়।';

  @override
  String get onboardingActMicFallbackBody => 'Omi এখনও অডিও পাঠাচ্ছে না। আপাতত আপনার ফোন ব্যবহার করুন।';

  @override
  String get onboardingActMicTitle => 'Omi-এর আপনার মাইক্রোফোন দরকার';

  @override
  String get onboardingActNoAudioOmi => 'Omi শোনা যাচ্ছে না। এটি চালু আছে ও কাছে আছে কিনা দেখুন।';

  @override
  String get onboardingActNoAudioPhone => 'এখনও আপনাকে শোনা যাচ্ছে না। একটু জোরে বলে দেখুন।';

  @override
  String get onboardingActNotesLabel => 'আপনার দিন, সংক্ষেপে';

  @override
  String get onboardingActPhoneMic => 'ফোনের মাইক্রোফোন';

  @override
  String get onboardingActRateTitle => 'এখন পর্যন্ত Omi কেমন লাগছে?';

  @override
  String get onboardingActRemembers => 'Omi মনে রাখে, যাতে আপনাকে রাখতে না হয়';

  @override
  String get onboardingActSavedToTasks => 'আপনার কাজের তালিকায় সংরক্ষিত';

  @override
  String get onboardingActTasksLabel => 'Omi আপনার কাজগুলো ধরে ফেলেছে';

  @override
  String get onboardingActWriting => 'সারাংশ তৈরি হচ্ছে…';

  @override
  String get onboardingActYourWords => 'আপনি যা বললেন';

  @override
  String get onboardingConnectOmi => 'Omi সংযুক্ত করুন';

  @override
  String get onboardingConnectTapToConnect => 'সংযোগ করতে আপনার Omi-তে ট্যাপ করুন।';

  @override
  String get waitingRoomTitle => 'শুরু করতে আপনার একটি Omi লাগবে';

  @override
  String get waitingRoomBody => 'এটি একটি ছোট পেন্ডেন্ট যা আপনি পরেন। এটি আপনার কথোপকথনকে সারসংক্ষেপ ও কাজে পরিণত করে।';

  @override
  String get waitingRoomOrderedTitle => 'আপনার Omi আসছে';

  @override
  String get waitingRoomOrderedBody => 'এটি পৌঁছালে এখানে ফিরে এসে কানেক্ট করুন। প্রায় এক মিনিট লাগে।';

  @override
  String get waitingRoomArrived => 'আমার Omi পৌঁছে গেছে';

  @override
  String get waitingRoomStepOrdered => 'অর্ডার করা হয়েছে';

  @override
  String get waitingRoomTrackOrder => 'অর্ডার ট্র্যাক করুন';

  @override
  String get waitingRoomTrackOrderDetail => 'যে ইমেল দিয়ে অর্ডার করেছেন তা দিয়ে সাইন ইন করুন';

  @override
  String get onboardingNoOmiYet => 'এখনও Omi নেই?';

  @override
  String get onboardingOmiNotOrdered => 'এখনও অর্ডার করিনি';

  @override
  String get onboardingOmiOrdered => 'আমি অর্ডার করেছি';

  @override
  String get onboardingPermissionTapToFix => 'ঠিক করতে ট্যাপ করুন';

  @override
  String get onTheWayTitle => 'আসছে';

  @override
  String get onTheWayAlmostReady => 'প্রায় প্রস্তুত';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং',
      one: '১টি রেকর্ডিং',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'এখনও কোনো কার্যকলাপ নেই';

  @override
  String get activityNewSemantics => 'কার্যকলাপ, নতুন আইটেম';

  @override
  String get activityLoadFailed => 'আপনার সব কার্যকলাপ লোড করা যায়নি';

  @override
  String get activityNewItem => 'নতুন';

  @override
  String get activityNeedsAttention => 'মনোযোগ প্রয়োজন';

  @override
  String get activityRetryAll => 'সবগুলো আবার চেষ্টা করুন';

  @override
  String get activityAttentionStorageUnknownTitle => 'স্টোরেজ যাচাই করা যাচ্ছে না';

  @override
  String get activityAttentionStorageSubtitle => 'রেকর্ডিং বিরত';

  @override
  String get activityAttentionUploadStalledTitle => 'আপলোড থেমে আছে';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং অপেক্ষায়',
      one: '1টি রেকর্ডিং অপেক্ষায়',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'নোট আবার তৈরি করুন';

  @override
  String get attentionSummaryFailed => 'এই কথোপকথনের সারাংশ তৈরি করা যায়নি';

  @override
  String get activityAttentionSemantics => 'অ্যাক্টিভিটি, মনোযোগ দরকার';

  @override
  String connectAgentLastUsed(String time) {
    return 'শেষ ব্যবহার $time';
  }

  @override
  String get connectAgentDevelopers => 'ডেভেলপারদের জন্য MCP ও API চাবি';

  @override
  String get connectAgentLoadFailed => 'আপনার সংযোগগুলি লোড করা যায়নি।';

  @override
  String get connectAgentActionFailed => 'কিছু একটা ভুল হয়েছে। আবার চেষ্টা করুন।';

  @override
  String get connectChatGptTitle => 'ChatGPT সংযুক্ত করুন';

  @override
  String get connectChatGptStepApprove => '\"সংযুক্ত করুন\" বোতামে ট্যাপ করুন, তারপর Omi-তে সাইন ইন করুন';

  @override
  String get connectChatGptStepSend => 'আপনার জন্য আমরা যে বার্তাটি লিখেছি সেটি পাঠান';

  @override
  String get openChatGpt => 'ChatGPT খুলুন';

  @override
  String get chatGptConnectedEverywhere => 'ফোন ও কম্পিউটারে সংযুক্ত';

  @override
  String get tryAskingChatGpt => 'ChatGPT-কে জিজ্ঞাসা করে দেখুন';

  @override
  String get tryAskingChatGptFooter => 'যেকোনো একটিতে ট্যাপ করুন, সেটি লেখা অবস্থায় ChatGPT খুলবে।';

  @override
  String get chatGptExampleMeetings => 'গতকালের মিটিংগুলোতে আমি কী কী বিষয়ে রাজি হয়েছিলাম?';

  @override
  String get chatGptExampleTasks => 'আমার খোলা Omi কাজগুলোকে এই সপ্তাহের একটি পরিকল্পনায় পরিণত করো।';

  @override
  String get chatGptExampleGoals => 'আমার লক্ষ্য সম্পর্কে Omi কী জানে?';

  @override
  String get disconnectChatGpt => 'ChatGPT সংযোগ বিচ্ছিন্ন করুন';

  @override
  String get disconnectChatGptQuestion => 'ChatGPT সংযোগ বিচ্ছিন্ন করবেন?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT আর আপনার Omi স্মৃতি, কথোপকথন বা কাজ পড়তে পারবে না।';

  @override
  String connectAgentNamed(String name) {
    return '$name সংযুক্ত করুন';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'চাবি “$name” তৈরি হয়েছে';
  }

  @override
  String get connectAgentPrepareFailed => 'চাবি তৈরি করা যায়নি। আপনার সংযোগ পরীক্ষা করে আবার চেষ্টা করুন।';

  @override
  String get copyPrompt => 'প্রম্পট কপি করুন';

  @override
  String revokeAgentKeyQuestion(String name) {
    return '$name-এর চাবি প্রত্যাহার করবেন?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name সঙ্গে সঙ্গে আপনার Omi স্মৃতিতে অ্যাক্সেস হারাবে।';
  }

  @override
  String get reconnect => 'আবার সংযুক্ত করুন';

  @override
  String get chatGptNeedsReconnect => 'আরও অ্যাক্সেস প্রয়োজন। ঠিক করতে আবার সংযুক্ত করুন।';

  @override
  String get summaryNotSummarizedYet => 'এখনও সারসংক্ষেপ করা হয়নি';

  @override
  String get summaryEmptyStateBody => 'Omi এই কথোপকথনটিকে একটি ওভারভিউ, মূল বিষয় এবং করণীয় কাজে রূপান্তর করতে পারে।';

  @override
  String get summaryWithOmi => 'Omi দিয়ে সারসংক্ষেপ করুন';

  @override
  String summaryWithTemplate(String name) {
    return '$name দিয়ে সারসংক্ষেপ করুন';
  }

  @override
  String get summaryUseDifferentTemplate => 'অন্য টেমপ্লেট ব্যবহার করুন';

  @override
  String get summaryFromTheTranscript => 'ট্রান্সক্রিপ্ট থেকে';

  @override
  String get summaryReadFullTranscript => 'সম্পূর্ণ ট্রান্সক্রিপ্ট পড়ুন';

  @override
  String get summarySheetTitle => 'সারসংক্ষেপ করুন যা দিয়ে';

  @override
  String get summaryOmiTemplateSubtitle => 'ওভারভিউ, মূল বিষয় এবং করণীয় কাজ';

  @override
  String get summaryYourTemplates => 'আপনার টেমপ্লেট';

  @override
  String get summarySuggestedTemplates => 'এই কথোপকথনের জন্য প্রস্তাবিত';

  @override
  String get summaryBrowseTemplates => 'টেমপ্লেট ব্রাউজ করুন';

  @override
  String get summaryCreateYourOwn => 'নিজের তৈরি করুন';

  @override
  String get summaryUseForNewConversations => 'এটিকে আমার ডিফল্ট করুন';

  @override
  String get summaryTemplatesLoadFailed => 'আপনার টেমপ্লেট লোড করা যায়নি। Omi এখনও কাজ করছে।';

  @override
  String get summaryNoTemplatesYet => 'আপনি এখনও কোনো টেমপ্লেট যোগ করেননি। কয়েকটি ব্রাউজ করুন বা নিজের তৈরি করুন।';

  @override
  String summarySummarizingWith(String name) {
    return '$name দিয়ে সারসংক্ষেপ করা হচ্ছে…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name শেষ করতে পারেনি';
  }

  @override
  String get summaryTemplateFailedBody => 'টেমপ্লেটটি এই কথোপকথনের জন্য কোনো সারসংক্ষেপ দেয়নি।';

  @override
  String get summaryWithOmiInstead => 'বরং Omi দিয়ে সারসংক্ষেপ করুন';

  @override
  String get summaryBusyTitle => 'এখনও প্রক্রিয়া চলছে';

  @override
  String get summaryBusyBody => 'Omi ইতিমধ্যে এই কথোপকথনে কাজ করছে। শেষ হলে সারসংক্ষেপ এখানে দেখা যাবে।';

  @override
  String get summaryTranscriptionPendingTitle => 'এখনও ট্রান্সক্রাইব হয়নি';

  @override
  String get summaryTranscriptionPendingBody => 'ট্রান্সক্রিপ্ট তৈরি হলে সারসংক্ষেপ দেখা যাবে।';

  @override
  String get summaryCheckAgain => 'আবার দেখুন';

  @override
  String get summaryLimitTitle => 'সারসংক্ষেপের সীমা পূর্ণ হয়েছে';

  @override
  String get summaryLimitBody => 'আপনি গত এক ঘণ্টায় একাধিক সারসংক্ষেপ পুনরায় তৈরি করেছেন। পরে আবার চেষ্টা করুন।';

  @override
  String get summaryFailedTitle => 'সারসংক্ষেপ করা যায়নি';

  @override
  String get summaryProviderQuota => 'আপনার এআই প্রদানকারীর অ্যাকাউন্টে ব্যালান্স যোগ করুন বা কোটা দেখুন।';

  @override
  String get summaryProviderRateLimit => 'আপনার এআই প্রদানকারী অনুরোধের হার সীমিত করছে। পরে আবার চেষ্টা করুন।';

  @override
  String get summaryProviderInvalidKey => 'সেটিংসে আপনার এআই প্রদানকারীর API কী আপডেট করুন।';

  @override
  String get summaryFailedBody => 'এই কথোপকথনের সারসংক্ষেপ করার সময় কিছু ভুল হয়েছে।';

  @override
  String get noContentToDisplay => 'প্রদর্শন করার জন্য কোনো বিষয়বস্তু নেই';

  @override
  String get processingTakingLonger => 'এখনও কাজ চলছে — এটি স্বাভাবিকের চেয়ে বেশি সময় নিচ্ছে।';

  @override
  String get onDeviceAtCapTitle => 'আপনি এই মাসের সীমায় পৌঁছেছেন';

  @override
  String get onDeviceAtCapBody => 'Omi এখনও রেকর্ড করছে। মাসের বাকি অংশ কীভাবে ট্রান্সক্রাইব হবে তা বেছে নিন।';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'আপনার ব্যবহার $date-এ রিসেট হবে।';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'এই ফোনেই ট্রান্সক্রাইব করুন';

  @override
  String get onDeviceIncluded => 'অন্তর্ভুক্ত';

  @override
  String get onDeviceOptionChargingBody => 'ফোন চার্জ হওয়ার সময় চলে।';

  @override
  String get onDeviceUpgradeBody => 'বক্তা পৃথকীকরণ ও আরও নির্ভুলতার জন্য Omi Pro-তে আপগ্রেড করুন';

  @override
  String get onDeviceAtCapFooter =>
      'যেটাই বাছুন, কিছুই হারাবে না। আপনি এটি সেটিংস › ট্রান্সক্রিপশন থেকে পরিবর্তন করতে পারবেন।';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'ধাপ $step/$total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi একবার স্পিচ মডেল ডাউনলোড করে। তারপর আপনার রেকর্ডিং এখানেই টেক্সটে রূপান্তরিত হয়, ব্যবহারের মধ্যে গণনা না হয়ে।';

  @override
  String get onDeviceSpeechModel => 'স্পিচ মডেল';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Wi-Fi-তে ডাউনলোড হচ্ছে · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'ডাউনলোড হচ্ছে · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'প্রায় $time বাকি';
  }

  @override
  String get onDeviceWaitingForWifi => 'Wi-Fi-এর অপেক্ষায়';

  @override
  String get onDeviceDownloadFailed => 'ডাউনলোড শেষ হয়নি';

  @override
  String get onDeviceModelNotDownloaded => 'ডাউনলোড করা হয়নি';

  @override
  String onDeviceModelInstalled(String size) {
    return 'ইনস্টল করা · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'এই ফোনে এখনও উপলব্ধ নয়';

  @override
  String get onDeviceSetupKeepRecording => 'ডাউনলোডের সময়ও রেকর্ডিং চালিয়ে যান। কিছুই এর জন্য অপেক্ষা করে না।';

  @override
  String get onDeviceSetupAudioStays => 'ট্রান্সক্রাইব না হওয়া পর্যন্ত অডিও আপনার ফোনেই থাকে।';

  @override
  String get onDeviceWifiOnly => 'শুধু Wi-Fi-তে ডাউনলোড করুন';

  @override
  String get onDeviceDownloadModel => 'স্পিচ মডেল ডাউনলোড করুন';

  @override
  String get onDeviceScheduleTitle => 'কখন ট্রান্সক্রাইব হবে';

  @override
  String get onDeviceScheduleHeadline => 'Omi কখন ট্রান্সক্রাইব করবে?';

  @override
  String get onDeviceScheduleBody => 'আপনি যেকোনো সময় এটি বদলাতে পারেন।';

  @override
  String get onDeviceScheduleCharging => 'চার্জ হওয়ার সময়';

  @override
  String get onDeviceScheduleChargingBody => 'চার্জে লাগানোর পর ট্রান্সক্রিপ্ট দেখা যায়, সাধারণত রাতের মধ্যে।';

  @override
  String get onDeviceBatteryAlmostNone => 'ব্যাটারি: প্রায় কিছুই না';

  @override
  String get onDeviceScheduleHours => 'কয়েক ঘণ্টা পরপর';

  @override
  String get onDeviceScheduleHoursBody =>
      'ব্যাটারিতে ছোট ছোট ধাপে কাজ এগিয়ে নেয়, তাই ট্রান্সক্রিপ্ট কদাচিৎ কয়েক ঘণ্টার বেশি পিছিয়ে থাকে।';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'ব্যাটারি: দিনে প্রায় $percent%';
  }

  @override
  String get onDeviceScheduleLive => 'কথা বলার সময়';

  @override
  String get onDeviceScheduleLiveBody => 'Omi খোলা থাকলে নিয়মিত প্রতিলিপি তৈরি করে।';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'ব্যাটারি: প্রতি ঘণ্টা কথোপকথনে প্রায় $percent%';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration ট্রান্সক্রিপশনের অপেক্ষায়';
  }

  @override
  String get onDeviceQueueChargingBody => 'ফোন চার্জে লাগালেই এগুলো তৈরি হয়ে যাবে। রেকর্ডিং স্বাভাবিকভাবে চলছে।';

  @override
  String get onDeviceQueueHoursBody => 'Omi কয়েক ঘণ্টা পরপর কাজ এগিয়ে নেয়। রেকর্ডিং স্বাভাবিকভাবে চলছে।';

  @override
  String get onDeviceQueueLowBatteryBody => 'ব্যাটারি কম থাকায় চার্জারের অপেক্ষায় আছে। রেকর্ডিং স্বাভাবিকভাবে চলছে।';

  @override
  String get onDeviceTranscribeNow => 'এখনই ট্রান্সক্রাইব করুন';

  @override
  String get onDeviceUsesBattery => 'ব্যাটারি খরচ হয়';

  @override
  String get onDeviceTranscribing => 'ট্রান্সক্রাইব হচ্ছে…';

  @override
  String get onDeviceWaitingForCharger => 'চার্জারের অপেক্ষায়';

  @override
  String get onDeviceWaitingToTranscribe => 'ট্রান্সক্রিপশনের অপেক্ষায়';

  @override
  String get onDeviceWaitingForSetup => 'সংরক্ষিত, সেটআপের অপেক্ষায়';

  @override
  String get onDeviceTranscribedOnIphone => 'এই iPhone-এ ট্রান্সক্রাইব করা';

  @override
  String get onDeviceTranscribedOnPhone => 'এই ফোনে ট্রান্সক্রাইব করা';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'এই iPhone-এ ট্রান্সক্রাইব ও সারসংক্ষেপ করা';

  @override
  String get onDeviceSummarizedByCloud => 'Omi Cloud-এর সারসংক্ষেপ';

  @override
  String get onDeviceWhyPhoneTitle => 'কেন এটি আপনার ফোনে করা হয়েছে';

  @override
  String get onDeviceWhyLiveHoursUsed => 'আপনি এই মাসের সীমায় পৌঁছেছেন, তাই Omi এটি আপনার ফোনে ট্রান্সক্রাইব করেছে।';

  @override
  String get onDeviceWhySavingLiveHours => 'ব্যবহার বাঁচাতে আপনি এই ফোনে ট্রান্সক্রাইব করতে বেছে নিয়েছেন।';

  @override
  String get onDeviceWhySummaryOnPhone => 'সারসংক্ষেপও এই iPhone-এ লেখা হয়েছে।';

  @override
  String get onDeviceWhyNoSummary => 'ডিভাইসে তৈরি প্রতিলিপির জন্য সারসংক্ষেপ বন্ধ আছে, তাই কোনো সারসংক্ষেপ নেই।';

  @override
  String get onDeviceWhyCloudTitle => 'কেন Omi Cloud এই সারসংক্ষেপ লিখেছে';

  @override
  String get onDeviceWhyCloudIphone =>
      'এই iPhone নিজে সারসংক্ষেপ করতে পারে না (এর জন্য iPhone 15 Pro বা নতুন মডেল দরকার)। ট্রান্সক্রিপ্টটি আপনার ফোনে তৈরি হয়েছে, এবং সারসংক্ষেপের জন্য শুধু এর টেক্সট Omi-তে পাঠানো হয়েছে। এটি আপনার ব্যবহারের মধ্যে গণনা হয় না।';

  @override
  String get onDeviceWhyCloudPhone =>
      'এই ফোন নিজে সারসংক্ষেপ করতে পারে না। ট্রান্সক্রিপ্টটি আপনার ফোনে তৈরি হয়েছে, এবং সারসংক্ষেপের জন্য শুধু এর টেক্সট Omi-তে পাঠানো হয়েছে। এটি আপনার ব্যবহারের মধ্যে গণনা হয় না।';

  @override
  String get onDeviceRedoWithCloud => 'Omi Cloud দিয়ে আবার করুন';

  @override
  String get onDeviceRedoHint => 'বক্তা পৃথকীকরণ ও আরও নির্ভুলতার জন্য Omi Pro-তে আপগ্রেড করুন';

  @override
  String get onDeviceKeepEverything => 'ডিভাইসে তৈরি প্রতিলিপির সারসংক্ষেপ বাদ দিন';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'ডিভাইসে তৈরি প্রতিলিপির সারসংক্ষেপ স্বয়ংক্রিয়ভাবে তৈরি হয় না। সরাসরি প্রতিলিপি তৈরি ও ক্লাউড সিঙ্কের সময় Omi এখনও অডিও পেতে পারে। চ্যাট বা সম্পাদনার সময় কিংবা এই সেটিং বন্ধ করার পরও Omi লেখা পেতে পারে।';

  @override
  String get onDeviceAfterLiveHours => 'যখন আপনি আপনার সীমায় পৌঁছান';

  @override
  String get onDeviceWhen => 'কখন';

  @override
  String get onDeviceSummaries => 'সারসংক্ষেপ';

  @override
  String get onDeviceSummariesOnIphone => 'এই iPhone-এ';

  @override
  String get onDeviceSummariesCloud => 'Omi Cloud দিয়ে';

  @override
  String get onDeviceSaveLiveHours => 'সবসময় এই ফোনে ট্রান্সক্রাইব করুন';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'আপনার ব্যবহার বাঁচায়। বক্তার নাম নেই।';

  @override
  String get onDeviceOnThisPhone => 'এই ফোনে';

  @override
  String get onDeviceAudioWaiting => 'ফোনে অপেক্ষমাণ অডিও';

  @override
  String get onDeviceRemoveModel => 'স্পিচ মডেল সরান';

  @override
  String get onDeviceRemoveModelTitle => 'স্পিচ মডেল সরাবেন?';

  @override
  String get onDeviceRemoveModelMessage =>
      'আপনি আবার ডাউনলোড না করা পর্যন্ত বা ব্যবহার রিসেট না হওয়া পর্যন্ত রেকর্ডিং এই ফোনে অপেক্ষা করবে।';

  @override
  String get onDeviceRemove => 'সরান';

  @override
  String get onDeviceFinishSetupTitle => 'ট্রান্সক্রিপ্ট দেখতে সেটআপ শেষ করুন';

  @override
  String get onDeviceFinishSetupBody =>
      'আপনি এই মাসের সীমায় পৌঁছেছেন। Omi এখনও আপনার ফোনে অডিও রেকর্ড ও সেভ করছে। স্পিচ মডেল ডাউনলোড করুন, সেটি পিছিয়ে পড়া কাজ শেষ করবে।';

  @override
  String onDeviceDownloadSize(String size) {
    return '$size ডাউনলোড';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'এই ফোন এখনও স্পিচ মডেল চালাতে পারে না। ব্যবহার রিসেট বা আপগ্রেড না হওয়া পর্যন্ত অডিও সেভ থাকবে।';

  @override
  String get onDeviceEntrySubtitle => 'সীমায় পৌঁছালে এই ফোনে ট্রান্সক্রাইব করুন';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% ব্যবহৃত · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% ব্যবহৃত · প্রায় $hours ঘণ্টা রেকর্ডিং বাকি · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'আরও ব্যবহার নিন';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'কথা বলার প্রস্তুতি · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'রেকর্ডিং, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · লেখার অপেক্ষায়';
  }

  @override
  String get heldAudioLiveTitle => 'ক্লাউড ট্রান্সক্রিপশন থামানো হয়েছে';

  @override
  String get heldAudioLiveBody => 'আপনি এই মাসের সীমায় পৌঁছেছেন। Omi রেকর্ড করা চালিয়ে যাচ্ছে।';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return 'সীমার পর $minutes মিনিট রেকর্ড হয়েছে';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration অপেক্ষমাণ';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration ট্রান্সক্রিপশনের অপেক্ষায়';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'এবং আরও $countটি',
      one: 'এবং আরও 1টি',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'আপনার অপেক্ষমাণ রেকর্ডিংগুলো প্রতিলিপি করা হচ্ছে';

  @override
  String get processingPaused => 'প্রক্রিয়াকরণ থামানো হয়েছে। আপনি এই মাসের সীমায় পৌঁছেছেন।';

  @override
  String get processingStored => 'আপনার রেকর্ডিংগুলি পরের জন্য সেভ করে রাখা হয়েছে।';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, এই মাসের সময়ের $percent%।';
  }

  @override
  String get processingNewestFirst =>
      'আমরা উপলব্ধ সীমার মধ্যে নতুন রেকর্ডিংগুলো আগে প্রক্রিয়া করব। বাকিগুলো অপেক্ষায় থাকবে।';

  @override
  String get processingProgress => 'আপনার অপেক্ষমাণ রেকর্ডিং প্রক্রিয়া করা হচ্ছে…';

  @override
  String get waitingForTranscriptionAllowance => 'প্রতিলিপি তৈরির বরাদ্দের অপেক্ষায়';

  @override
  String get processingDeferred => 'প্রক্রিয়াকরণের অপেক্ষায়';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কথোপকথন অপেক্ষমাণ',
      one: '১টি কথোপকথন অপেক্ষমাণ',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return '$saved অডিও সংরক্ষিত, মোট $total';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi-তে এখনও রেকর্ড হচ্ছে';

  @override
  String get episodeNow => 'এখন';

  @override
  String episodeLiveFor(String duration) {
    return 'লাইভ · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি মুহূর্ত',
      one: '১টি মুহূর্ত',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'মুহূর্তগুলো';

  @override
  String get episodeFollowUps => 'পরবর্তী পদক্ষেপ';

  @override
  String get episodeOpenTranscript => 'ট্রান্সক্রিপ্ট খুলুন';

  @override
  String get episodeSoFar => 'এখন পর্যন্ত';

  @override
  String get episodeUpdatedJustNow => 'এইমাত্র আপডেট হয়েছে · শেষে পূর্ণ নোট';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return '$minutes মিনিট আগে আপডেট · শেষে পূর্ণ নোট';
  }

  @override
  String get episodeNotesUnavailable => 'চলমান নোট আপডেট হচ্ছে না। আপাতত প্রতিলিপি দেখুন।';

  @override
  String episodeCaptureFor(String duration) {
    return 'রেকর্ড হচ্ছে · $duration';
  }

  @override
  String get episodePrevious => 'আগের পর্ব';

  @override
  String captureChunksPending(int pending) {
    return 'অপেক্ষমাণ খণ্ড: $pending';
  }

  @override
  String get episodeNotesSoon => 'কথার প্রথম কয়েক মিনিট পরে নোট দেখা যাবে।';

  @override
  String get episodeWrapUpNow => 'এখনই শেষ করুন';

  @override
  String get episodeWrapsUpHint => 'আপনি অন্য কিছুতে গেলে Omi এটি শেষ করবে';

  @override
  String episodeTaskCaptured(String text) {
    return 'কাজ ধরা হয়েছে: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'রিমাইন্ডার ধরা হয়েছে: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'কাজ সংরক্ষিত: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'আপনার Omi থেকে $duration যোগ হচ্ছে';
  }

  @override
  String get episodeListeningNow => 'এখন শুনছে';

  @override
  String get deviceHeardToday => 'আজ শোনা';

  @override
  String get deviceToSync => 'সিঙ্ক বাকি';

  @override
  String get deviceRightNow => 'এই মুহূর্তে';

  @override
  String deviceLiveEpisode(String duration) {
    return 'লাইভ পর্ব · $duration';
  }

  @override
  String get deviceCatchingUp => 'বাকি অংশ আনা হচ্ছে';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done/$total মিনিট';
  }

  @override
  String get deviceControls => 'নিয়ন্ত্রণ';

  @override
  String homeBackgroundLine(String items) {
    return 'এছাড়াও: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'আপনার Omi-র বোতাম টিপুন';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'একবার ছোট করে টিপুন। তারপর যা খুশি জিজ্ঞেস করুন।';

  @override
  String get deviceOnboardingAskNowTitle => 'আপনার প্রশ্ন করুন';

  @override
  String get deviceOnboardingAskNowSubtitle => 'জোরে বলুন। Omi শুনছে।';

  @override
  String get deviceOnboardingPressAgainHint => 'শেষ? পাঠাতে আবার বোতাম টিপুন।';

  @override
  String trialUpsellTitle(int days) {
    return '$days দিন বিনামূল্যে Omi Pro ব্যবহার করে দেখুন';
  }

  @override
  String get trialUpsellCardNote => 'শুরু করতে একটি কার্ড যোগ করুন। আজ আপনাকে কিছুই দিতে হবে না।';

  @override
  String trialUpsellRenewalTerms(int days) {
    return '$days দিন পরে নিচের দামে আপনার পেইড প্ল্যান শুরু হবে, যদি না আগে বাতিল করেন। সেটিংস > পরিকল্পনা এবং ব্যবহার থেকে বাতিল করুন।';
  }

  @override
  String trialUpsellClaim(int days) {
    return '$days দিনের ট্রায়াল নিন';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'আপনার $days দিনের ফ্রি ট্রায়াল শুরু করুন';
  }

  @override
  String get pairingPowerOnTitle => 'আপনার Omi চালু করুন';

  @override
  String get pairingPowerOnSubtitle => 'একবার বোতাম টিপুন এবং ফোনের কাছে রাখুন।';

  @override
  String get walkthroughBackgroundRecordingNote => 'এটুকুই। Omi ব্যাকগ্রাউন্ডে আপনার কথোপকথন রেকর্ড করতে থাকবে।';

  @override
  String get noThanks => 'না, ধন্যবাদ';

  @override
  String get recapInTheBackground => 'পটভূমিতে';

  @override
  String retentionOfferAccept(int percent) {
    return '$percent% ছাড়ে থাকুন';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'থাকুন এবং মাসে $price দিন, পরের $months মাস।';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'হয়ে গেছে। $percent% ছাড়, পরের $months মাস।';
  }

  @override
  String get othersSpeakerLabel => 'অন্যরা';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'সম্পন্ন';

  @override
  String get openLoopAnswerRemind => 'পরে মনে করিয়ে দিন';

  @override
  String get openLoopAnswerDrop => 'বাদ দিন';

  @override
  String get syncRejectionInvalidDate => 'অবৈধ রেকর্ডিং তারিখ';

  @override
  String get syncDeleteKeptUploading => 'কিছু অংশ এখনও আপলোড হচ্ছে এবং রাখা হয়েছে';

  @override
  String get syncRejectionServer => 'সার্ভার প্রত্যাখ্যান করেছে';

  @override
  String get syncRejectionTooLarge => 'খুব বড়';

  @override
  String get syncCardUploadsPaused => 'আপলোড কিছুক্ষণের জন্য বিরত। স্বয়ংক্রিয়ভাবে আবার শুরু হবে।';

  @override
  String episodeContinues(Object title) {
    return '“$title” চলছে';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· $time থেকে';
  }

  @override
  String get episodeNotesStartWithTranscript => 'চূড়ান্ত ট্রান্সক্রিপ্ট এলে নোট শুরু হবে।';

  @override
  String livePreviewBehind(Object duration) {
    return 'চূড়ান্ত ট্রান্সক্রিপ্ট প্রায় $duration পিছিয়ে';
  }

  @override
  String get livePreviewCatchingUp => 'চূড়ান্ত ট্রান্সক্রিপ্ট ধরার চেষ্টা করছে';

  @override
  String get livePreviewNoEngineBody => 'বলার এক-দুই মিনিট পরে আপনার কথাগুলো এখানে দেখা যাবে।';

  @override
  String get livePreviewOnPhoneDivider => 'এইমাত্র, এই ফোনে';

  @override
  String get livePreviewTurnOnLiveText => 'লাইভ টেক্সট চালু করুন';

  @override
  String get onTheWayUploadsByItself => 'নিজে থেকেই আপলোড হয়। পৌঁছানোমাত্র কথোপকথন যুক্ত হয়ে যায়।';

  @override
  String get onTheWayUploadsWhenOnline =>
      'আপনি আবার অনলাইনে এলে নিজে থেকেই আপলোড হয়। পৌঁছানোমাত্র কথোপকথন যুক্ত হয়ে যায়।';

  @override
  String get onTheWayDayUploading => 'আপলোড হচ্ছে';

  @override
  String get onTheWayDayNext => 'পরবর্তী';

  @override
  String get onTheWayDayQueued => 'সারিতে আছে';

  @override
  String get onTheWayNoDate => 'তারিখ নেই';

  @override
  String get onTheWayFootnote =>
      'ব্যর্থ হওয়া রেকর্ডিং পটভূমিতে আবার চেষ্টা করতে থাকে। আমরা যা ট্রান্সক্রাইব করতে পারি না, তা স্বয়ংক্রিয়ভাবে আমাদের কাছে জানানো হয়।';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$countটি রেকর্ডিং এখনও আপলোড হয়নি। এখন মুছে ফেললে সেগুলো হারিয়ে যাবে — আপলোড শেষ করতে অ্যাপটি খোলা রাখুন।',
      one: '১টি রেকর্ডিং এখনও আপলোড হয়নি। এখন মুছে ফেললে এটি হারিয়ে যাবে — আপলোড শেষ করতে অ্যাপটি খোলা রাখুন।',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'চলে যাওয়ার আগে আপনার ডেটার কী হবে তা দেখে নিন।';

  @override
  String get deletePauseConfirmation => 'Omi পজ করা হয়েছে। যেকোনো সময় রেকর্ডিং আবার শুরু করতে পারবেন।';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং এখনও প্রক্রিয়াধীন। এগুলো আপনার অ্যাকাউন্টে আরও ',
      one: '১টি রেকর্ডিং এখনও প্রক্রিয়াধীন। এটি আপনার অ্যাকাউন্টে আরও ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days দিন রাখা হবে।',
      one: '১ দিন রাখা হবে।',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'আপনার স্মৃতি ও কথোপকথন $days দিন পর মুছে ফেলা হবে।',
      one: 'আপনার স্মৃতি ও কথোপকথন ১ দিন পর মুছে ফেলা হবে।',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'আপনার অ্যাপ ও ইন্টিগ্রেশনগুলো সঙ্গে সঙ্গে সংযোগ বিচ্ছিন্ন হবে।';

  @override
  String get deleteSubscriptionImmediately => 'আপনার সাবস্ক্রিপশন সঙ্গে সঙ্গে বাতিল হবে।';

  @override
  String get deleteRestoreTitle => 'আপনার অ্যাকাউন্ট মুছে ফেলার অপেক্ষায় আছে';

  @override
  String get deleteRestoreSubtitle => 'মত বদলেছেন? মুছে ফেলার আগে আপনার অ্যাকাউন্ট পুনরুদ্ধার করুন।';

  @override
  String get deleteRestoreKeepData => 'আপনার স্মৃতি ও কথোপকথন পুনরুদ্ধার করুন।';

  @override
  String get deleteRestoreBillingNotice =>
      'আপনার সাবস্ক্রিপশন বাতিলই থাকবে। পুনরুদ্ধারের পর অ্যাপ ও ইন্টিগ্রেশনগুলো আবার সংযুক্ত করুন।';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'আপনার অ্যাকাউন্ট পুনরুদ্ধার করার জন্য $days দিন বাকি আছে।',
      one: 'আপনার অ্যাকাউন্ট পুনরুদ্ধার করার জন্য ১ দিন বাকি আছে।',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'আমার অ্যাকাউন্ট পুনরুদ্ধার করুন';

  @override
  String get deleteFinishButton => 'মুছে ফেলা সম্পূর্ণ করুন';

  @override
  String get deleteFinishNowButton => 'এখনই আমার অ্যাকাউন্ট মুছে ফেলুন';

  @override
  String get deleteFinishNowWarning =>
      'এতে পুনরুদ্ধারের সময়সীমা শেষ হবে। আপনার অ্যাকাউন্ট ও এর রেকর্ডিং স্থায়ীভাবে মুছে ফেলা হবে।';

  @override
  String get deleteRestoreLessThanDayRemaining => 'আপনার অ্যাকাউন্ট পুনরুদ্ধার করার জন্য এক দিনেরও কম সময় বাকি আছে।';

  @override
  String get deleteFinishNowTitle => 'আপনার অ্যাকাউন্ট মুছবেন?';

  @override
  String get syncHealthAlerts => 'সিঙ্ক স্বাস্থ্য সতর্কতা';

  @override
  String get syncHealthAlertsDescription => 'Omi এক দিনের বেশি রেকর্ডিং সিঙ্ক না করলে সতর্কতা দিন';

  @override
  String get syncStallAlertTitle => 'Omi সিঙ্ক হচ্ছে না';

  @override
  String syncStallAlertBody(int hours) {
    return '$hours ঘণ্টার বেশি Omi থেকে কোনো রেকর্ডিং সিঙ্ক হয়নি। আপনার ডিভাইস সংযোগ পরীক্ষা করতে Omi খুলুন।';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi সিঙ্ক হচ্ছে না';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return '$hours ঘণ্টার বেশি কোনো রেকর্ডিং সিঙ্ক হয়নি';
  }

  @override
  String get yearlySwitchTitle => 'বার্ষিকে যান';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'বছরে $amount সাশ্রয় করুন';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'বার্ষিক পেমেন্টে বছরে $amount সাশ্রয় করুন';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'বার্ষিক: প্রথম বছর মাসে $monthly';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'বছরে একবার বিল: প্রথম বছর $price, তারপর বছরে $yearly';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'একই প্ল্যান, বছরে একবার বিল';

  @override
  String get yearlySwitchPlanLabel => 'প্ল্যান';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, বছরে $price';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'প্রথম বছর';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return 'মাসে $monthly, বছরে $price';
  }

  @override
  String get yearlySwitchDueToday => 'আজ দেয়';

  @override
  String get yearlySwitchRenews => 'নবায়ন';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date, $price';
  }

  @override
  String get yearlySwitchCreditNote => 'এই মাসের বাকি সময়ের ক্রেডিট অন্তর্ভুক্ত।';

  @override
  String get yearlySwitchDeclined => 'পেমেন্ট প্রত্যাখ্যাত হয়েছে। আপনি এখনও মাসিক প্ল্যানে আছেন।';

  @override
  String get yearlySwitchFailed => 'পরিবর্তন করা যায়নি। আপনি এখনও মাসিক প্ল্যানে আছেন।';

  @override
  String get yearlySwitchPreviewFailed => 'আপনার মূল্য লোড করা যায়নি।';

  @override
  String get yearlySwitchUnavailable => 'এই মুহূর্তে আপনার প্ল্যানের জন্য বার্ষিক বিলিং উপলব্ধ নয়।';

  @override
  String get yearlySwitchDoneTitle => 'আপনি এখন বার্ষিক প্ল্যানে';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'আজ $amount চার্জ করা হয়েছে। নবায়ন $date।';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return '$app অ্যাপে মেসেজটি পাঠান। Omi পাওয়ামাত্র এই স্ক্রিন আপডেট হবে।';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'নতুন কোড নিন এবং $app অ্যাপ থেকে পাঠান।';
  }

  @override
  String get episodeWritingNotes => 'নোট লেখা হচ্ছে…';

  @override
  String get homeStepTranscribing => 'ট্রান্সক্রাইব করা হচ্ছে…';

  @override
  String get episodeWritingNotesDetail => 'আগে ট্রান্সক্রিপ্ট শেষ করা হচ্ছে। আপনি এই পেজ ছেড়ে যেতে পারেন।';

  @override
  String episodeCoversUpTo(Object time) {
    return '$time পর্যন্ত · শেষ হলে সম্পূর্ণ নোট';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return '$time পর্যন্ত ট্রান্সক্রাইব হয়েছে';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration সংরক্ষিত';
  }

  @override
  String get liveAudioSavedDetail => 'আপলোড হওয়ার সাথে সাথে বক্তা ও চূড়ান্ত ট্রান্সক্রিপ্ট এখানে আসবে।';

  @override
  String get searchNoiseFilter => 'ছোট ক্লিপ';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কথোপকথন',
      one: '১টি কথোপকথন',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি জায়গা',
      one: '১টি জায়গা',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'সব $countটি দেখুন';
  }

  @override
  String get reviewChangeSeeEvidence => 'প্রমাণ দেখুন';

  @override
  String get reviewChangeViewTask => 'কাজ দেখুন';

  @override
  String get dreamReportShadowBanner =>
      'প্রিভিউ মোড: Dream কী পরিবর্তন করত তা দেখায়, কিন্তু আপনার অ্যাকাউন্টে এখনও কিছুই বদলায় না।';

  @override
  String dreamReportStats(int records, int tokens) {
    return '$recordsটি আইটেম পড়া হয়েছে · $tokensটি টোকেন';
  }

  @override
  String get dreamReportFeedback => 'Omi টিমকে জানানো হয়েছে';

  @override
  String dreamReportPasses(int count, int limit) {
    return 'আজ $count/$limitটি পাস';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি পরিবর্তন অপেক্ষায়',
      one: '১টি পরিবর্তন অপেক্ষায়',
      zero: 'কোনো পরিবর্তন অপেক্ষায় নেই',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি পুরোনো পরিবর্তন বাদ দেওয়া হয়েছে',
      one: '১টি পুরোনো পরিবর্তন বাদ দেওয়া হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'গোপনীয়তার জন্য $countটি রিপোর্ট আটকে রাখা হয়েছে',
      one: 'গোপনীয়তার জন্য ১টি রিপোর্ট আটকে রাখা হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → ফোন';

  @override
  String get syncStepLabelUpload => 'আপলোড';

  @override
  String get syncStepLabelTranscribe => 'ট্রান্সক্রাইব';

  @override
  String get syncDetailsForSupport => 'সাপোর্টের জন্য';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'আপনি বলার সময় এগুলো আপনার ফোনেই তৈরি হয়। সম্পূর্ণ নোটগুলো চূড়ান্ত ট্রান্সক্রিপ্টের সাথে আসবে।';

  @override
  String get episodeOnThisPhone => 'এই ফোনে';

  @override
  String get livePreviewNoEngineTitle => 'নিরাপদে রেকর্ড হচ্ছে';

  @override
  String get onTheWayDetailsForSupport => 'সাপোর্টের জন্য বিস্তারিত';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি ছোট ক্লিপ লুকানো হয়েছে',
      one: '1টি ছোট ক্লিপ লুকানো হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'দেখান';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি ছোট ক্লিপ লুকান',
      one: '1টি ছোট ক্লিপ লুকান',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'পুরো রেকর্ডিংয়ে প্রয়োগ করুন';

  @override
  String get speakerSelectionChanged => 'বক্তা বদলে গেছে। লাইনগুলো আবার বেছে নিন।';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'রেকর্ডিং খুব বড়। একটি কথোপকথনে কম লাইন বেছে নিন।',
        'partial': 'কিছু লাইন সংরক্ষিত হয়েছে। বাকি লাইন বেছে নিয়ে আবার চেষ্টা করুন।',
        'other': 'কিছু লাইন সংরক্ষিত হয়েছে। বাকি লাইন বেছে নিয়ে আবার চেষ্টা করুন।',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'শুধু উপলব্ধ কথোপকথনে $count লাইনের নাম বদলানো হয়েছে।',
      one: 'শুধু উপলব্ধ কথোপকথনে 1 লাইনের নাম বদলানো হয়েছে।',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'এই কণ্ঠের অন্য লাইন (রেকর্ডিংয়ের পরিধি নিশ্চিত নয়)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'শেষ করা হচ্ছে…';

  @override
  String get buildAndShareApp => 'আপনার কাস্টম অ্যাপ তৈরি এবং শেয়ার করুন';

  @override
  String get membersAndCounting => '8000+ সদস্য এবং বৃদ্ধি পাচ্ছে।';

  @override
  String get privacyIntro =>
      'Omi তে, আমরা আপনার গোপনীয়তা রক্ষা করতে প্রতিশ্রুতিবদ্ধ। এই পৃষ্ঠাটি আপনাকে আপনার ডেটা কীভাবে সংরক্ষণ এবং ব্যবহার করা হয় তা নিয়ন্ত্রণ করতে দেয়।';

  @override
  String get dataProtectionDesc =>
      'আপনার ডেটা শক্তিশালী এনক্রিপশন দ্বারা ডিফল্টরূপে সুরক্ষিত। নীচে আপনার সেটিংস এবং ভবিষ্যত গোপনীয়তা বিকল্পগুলি পর্যালোচনা করুন।';

  @override
  String get transcriptionConfig => 'STT প্রদানকারী কনফিগার করুন';

  @override
  String get importDataConfig => 'অন্যান্য উৎস থেকে ডেটা আমদানি করুন';

  @override
  String get understandingSubtitle => 'আপনার কথোপকথন থেকে বোঝা শব্দ।';

  @override
  String get rememberingSubtitle => 'আপনার জন্য মনে রাখা তথ্য এবং বিবরণ।';

  @override
  String get debugLogsDesc => 'সমস্যা নির্ণয়ে সহায়তা করে';

  @override
  String get deleteKnowledgeGraphMessage =>
      'এটি সমস্ত উদ্ভূত জ্ঞান গ্রাফ ডেটা (নোড এবং সংযোগ) মুছে ফেলবে। আপনার মূল স্মৃতি নিরাপদ থাকবে। গ্রাফটি সময়ের সাথে বা পরবর্তী অনুরোধে পুনর্নির্মাণ করা হবে।';

  @override
  String get deleteKnowledgeGraphDesc => 'সমস্ত নোড এবং সংযোগ সাফ করুন';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'আমাদের মডেল উন্নত হওয়ায়, আমরা আপনার রেকর্ডিংয়ের জন্য আরও ভাল ট্রান্সক্রিপশন ফলাফল প্রদান করতে পারি।';

  @override
  String get bestInClassTranscription => 'শূন্য সেটআপ সহ সেরা শ্রেণীর ট্রান্সক্রিপশন';

  @override
  String get optimizedForConversation => 'কথোপকথনের জন্য অপ্টিমাইজ করা';

  @override
  String get highAccuracy => 'উচ্চ নির্ভুলতা';

  @override
  String get privacyFirst => 'গোপনীয়তা প্রথম';

  @override
  String get keepGoing => 'চলতে থাকুন, আপনি দুর্দান্ত করছেন';

  @override
  String get personalGrowthJourney => 'AI এর সাথে আপনার ব্যক্তিগত বৃদ্ধির যাত্রা যা আপনার প্রতিটি শব্দ শোনে।';

  @override
  String get memoryAllowUse => 'ব্যবহারের অনুমতি দিন';

  @override
  String get memoryDontUse => 'ব্যবহার করবেন না';

  @override
  String get alwaysInContext => 'সর্বদা প্রসঙ্গে';

  @override
  String get firmwareBatteryAbove15 => 'ব্যাটারি ১৫% এর উপরে';

  @override
  String get configureSttProvider => 'STT প্রদানকারী কনফিগার করুন';

  @override
  String get clearAllNodesAndConnections => 'সমস্ত নোড এবং সংযোগ পরিষ্কার করুন';

  @override
  String get welcomeToOmiDescription =>
      'Omi তে স্বাগতম! আপনার AI সহায়ক কথোপকথন, কাজ এবং আরও অনেক কিছুতে আপনাকে সাহায্য করতে প্রস্তুত।';

  @override
  String get conversationsProcessedAutomatically => 'কথোপকথন স্বয়ংক্রিয়ভাবে প্রক্রিয়া করা হয়';

  @override
  String get getInsightsInstantly => 'তাৎক্ষণিকভাবে অন্তর্দৃষ্টি এবং সারাংশ পান';

  @override
  String get dailyScoreDescription => 'একটি স্কোর যা আপনাকে আরও ভাল\nকার্যকর করতে সাহায্য করে।';

  @override
  String get startConversation => 'একটি কথোপকথন শুরু করুন এবং জাদু শুরু করুন';

  @override
  String get wearableAiCompanion => 'পরিধানযোগ্য AI সঙ্গী';

  @override
  String get organizeAndControlMemories => 'আপনার স্মৃতি সংগঠিত এবং নিয়ন্ত্রণ করুন';

  @override
  String get setAllMemoriesToPrivate => 'সব স্মৃতি ব্যক্তিগত দৃশ্যমানতায় সেট করুন';

  @override
  String get setAllMemoriesToPublic => 'সব স্মৃতি জনসাধারণ দৃশ্যমানতায় সেট করুন';

  @override
  String get selectPreferredLanguageForBestExperience => 'সেরা Omi অভিজ্ঞতার জন্য আপনার পছন্দের ভাষা নির্বাচন করুন';

  @override
  String get enableFeaturesForBestExperience => 'আপনার ডিভাইসে সেরা Omi অভিজ্ঞতার জন্য বৈশিষ্ট্য সক্ষম করুন।';

  @override
  String get deliveryTimeDescription => 'আপনার দৈনিক সারসংক্ষেপ কখন পাবেন';

  @override
  String get configureSTTProvider => 'STT প্রদানকারী কনফিগার করুন';

  @override
  String get setConversationEndDescription => 'কথোপকথন কখন স্বয়ংক্রিয়ভাবে শেষ হবে তা সেট করুন';

  @override
  String get clearNodesDescription => 'সমস্ত নোড এবং সংযোগ সাফ করুন';

  @override
  String get deleteKnowledgeGraphWarning =>
      'এটি সমস্ত উদ্ভূত জ্ঞান গ্রাফ ডেটা মুছে ফেলবে। আপনার মূল স্মৃতি নিরাপদ থাকে।';

  @override
  String get createAndShareYourApp => 'আপনার অ্যাপ তৈরি এবং শেয়ার করুন';

  @override
  String get e2eeDescription =>
      'এন্ড-টু-এন্ড এনক্রিপশন গোপনীয়তার স্বর্ণ মান। সক্ষম হলে, আপনার ডেটা আপনার ডিভাইসে এনক্রিপ্ট করা হয় তারপর আমাদের সার্ভারে পাঠানো হয়। এর মানে কেউ, এমনকি Omi ও, আপনার বিষয়বস্তু অ্যাক্সেস করতে পারে না।';

  @override
  String get secureEncryptionDescription =>
      'আপনার ডেটা Google Cloud-এ হোস্ট করা আমাদের সার্ভারে আপনার জন্য অনন্য একটি চাবি দিয়ে এনক্রিপ্ট করা হয়। এর মানে আপনার কাঁচা বিষয়বস্তু কেউ নয়, এমনকি Omi কর্মীরা বা Google, ডাটাবেস থেকে সরাসরি অ্যাক্সেস করতে পারে না।';

  @override
  String get e2eeCardDescription =>
      'সর্বোচ্চ নিরাপত্তার জন্য সক্ষম করুন যেখানে শুধুমাত্র আপনি আপনার ডেটা অ্যাক্সেস করতে পারেন। আরও জানতে ট্যাপ করুন।';

  @override
  String get yourOmiUnleashed => 'আপনার Omi, সীমাহীন। আনলিমিটেডের জন্য যান অসীম সম্ভাবনার জন্য।';

  @override
  String get privacyIntroText =>
      'Omi-তে, আমরা আপনার গোপনীয়তাকে অত্যন্ত গুরুত্ব সহকারে নিই। আমরা আমরা যে ডেটা সংগ্রহ করি এবং কীভাবে এটি ব্যবহার করি সে সম্পর্কে স্বচ্ছ হতে চাই আপনার পণ্য উন্নত করতে। এখানে আপনার যা জানা দরকার:';

  @override
  String get commitmentText =>
      'আমরা আমরা যে ডেটা সংগ্রহ করি তা শুধুমাত্র Omi কে আপনার জন্য একটি ভাল পণ্য করতে ব্যবহার করতে প্রতিশ্রুতিবদ্ধ। আপনার গোপনীয়তা এবং বিশ্বাস আমাদের কাছে সর্বোচ্চ।';

  @override
  String get thankYouText =>
      'Omi এর একজন মূল্যবান ব্যবহারকারী হওয়ার জন্য ধন্যবাদ। যদি আপনার কোনো প্রশ্ন বা উদ্বেগ থাকে তবে আমাদের সাথে যোগাযোগ করুন team@basedhardware.com।';

  @override
  String get knowledgeGraphDeleteDescription =>
      'এটি সমস্ত উদ্ভূত জ্ঞান গ্রাফ ডেটা (নোড এবং সংযোগ) মুছে ফেলবে। আপনার মূল স্মৃতি নিরাপদ থাকবে। গ্রাফ সময়ের সাথে বা পরবর্তী অনুরোধে পুনর্নির্মাণ করা হবে।';

  @override
  String get howPeopleWorks =>
      'একবার একজন ব্যক্তি তৈরি হলে, আপনি একটি কথোপকথন ট্রান্সক্রিপ্টে যেতে পারেন এবং তাদের সংশ্লিষ্ট সেগমেন্ট বরাদ্দ করতে পারেন, এইভাবে Omi তাদের বক্তৃতাও চিনতে সক্ষম হবে!';

  @override
  String get buildAndShareYourCustomApp => 'আপনার কাস্টম অ্যাপ তৈরি এবং শেয়ার করুন';

  @override
  String get onboardingChooseYourPreference => 'আপনার পছন্দ নির্বাচন করুন';

  @override
  String get onboardingGrantRequiredAccess => 'প্রয়োজনীয় অ্যাক্সেস দিন';

  @override
  String get apiEnvironmentDescription => 'কোন ব্যাকএন্ডে সংযোগ করতে হবে তা নির্বাচন করুন';

  @override
  String get phoneCallsUpsellFeature4 => 'আপনার কল ব্যক্তিগত এবং সুরক্ষিত থাকে';

  @override
  String get omisStorageDesc =>
      'যখন আপনার Omi আপনার ফোনে সংযুক্ত নয়, এটি তার নির্মিত মেমরিতে অডিও স্থানীয়ভাবে সংরক্ষণ করে। আপনি কখনও একটি রেকর্ডিং হারাবেন না।';

  @override
  String get permissionsSetupDescription => 'Omi এর জাদু কাজ করার জন্য কয়েকটি অনুমতি সক্ষম করুন।';

  @override
  String get architectSubtitle => 'পাওয়ার-ইউজার AI — হাজার হাজার চ্যাট + এজেন্টিক অটোমেশন';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$total-এর মধ্যে $current';
  }

  @override
  String get newestFirst => 'নতুনগুলি আগে';

  @override
  String get backgroundModeNote => 'আপাতত শুধু Omi ডিভাইসের সাথে কাজ করে এবং ক্রমাগত উন্নত করা হচ্ছে।';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'রেকর্ড করা হয়নি ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'গত দুই দিনের কণ্ঠস্বরের একটি দ্রুত যাচাই';

  @override
  String transcriptionsPendingCount(int count) {
    return 'অপেক্ষমাণ ট্রান্সক্রিপশন $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi অডিও পাঠাচ্ছে না — আবার সংযোগ করতে ট্যাপ করুন';

  @override
  String get capturePendantDisconnectedDetail =>
      'আপনার পেনড্যান্ট এই ফোনের সাথে সংযোগ হারিয়েছে। পেনড্যান্ট চালু ও কাছে থাকলে Omi নিজে থেকেই আবার সংযোগ করবে। এর আগে যা রেকর্ড হয়েছে তা নিরাপদ।';

  @override
  String get capturePendantDisconnectedShort => 'Omi নিজে থেকেই আবার সংযোগ করবে';

  @override
  String pinPersonSubtitle(String name) {
    return '$name-কে রাখুন এবং আপনার কথোপকথনে তাকে আশা করুন';
  }

  @override
  String get pinPersonHonestLine => 'কাছাকাছি কণ্ঠস্বর মেলানোর আগে Omi আপনাকে জিজ্ঞাসা করে।';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return '“হ্যাঁ” বললে $name-এর নিশ্চয়তা বাড়ে।';
  }

  @override
  String get localCopiesSection => 'লোকাল কপি';

  @override
  String get forYou => 'আপনার জন্য';

  @override
  String get stopThese => 'এগুলো বন্ধ করুন';

  @override
  String get addToTasks => 'টাস্কে যোগ করুন';

  @override
  String get showInTranscript => 'ট্রান্সক্রিপ্টে দেখান';

  @override
  String tentativeTaskDueDate(String date) {
    return 'সম্ভাব্য সময়সীমা $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'সম্ভাব্য সময়সীমা $date';
  }

  @override
  String get openTask => 'টাস্ক খুলুন';

  @override
  String get completeTask => 'টাস্ক সম্পূর্ণ করুন';

  @override
  String get reopenTask => 'টাস্ক আবার খুলুন';

  @override
  String get addingToTasks => 'টাস্কে যোগ হচ্ছে';

  @override
  String get taskAddedToTasks => 'কাজ তৈরি করা হয়েছে';

  @override
  String get completedStatus => 'সম্পন্ন';

  @override
  String get notCompletedStatus => 'মুলতুবি';

  @override
  String get referralAffiliate => 'অ্যাফিলিয়েট প্রোগ্রাম';

  @override
  String get referralCampaignTerms =>
      'বন্ধুরা Omi ডিভাইসে 10% ছাড় পান। প্রথম 2 জন আলাদা বন্ধুর কেনাকাটায় 2 মাস Pro, পরের 3 জন আলাদা বন্ধুর কেনাকাটায় আরও 3 মাস। সর্বোচ্চ 5 বন্ধু ও মোট 5 মাস।';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months মাস Pro · $count/$target কেনাকাটা';
  }

  @override
  String get referralClaim => 'পুরস্কার নিন';

  @override
  String referralClaimed(int months) {
    return '$months মাস Pro নেওয়া হয়েছে';
  }

  @override
  String get referralRewardPending => 'পেইড সাবস্ক্রিপশন শেষ হওয়া পর্যন্ত পুরস্কার সংরক্ষিত থাকবে।';

  @override
  String get referralCampaignTitle => 'Omi সুপারিশ করুন। বিনামূল্যে Pro পান।';

  @override
  String get referralCampaignSubtitle => 'তাদের জন্য Omi-তে 10% ছাড়। আপনার জন্য 5 মাস পর্যন্ত Pro।';

  @override
  String get referralShareInvite => 'আমন্ত্রণ শেয়ার করুন';

  @override
  String get referralYourRewards => 'আপনার পুরস্কার';

  @override
  String get referralRewardFirstTitle => '2 মাসের Pro';

  @override
  String get referralRewardFirstDetail => 'যখন 2 জন বন্ধু Omi কিনবে';

  @override
  String get referralRewardSecondTitle => 'আরও 3 মাস';

  @override
  String get referralRewardSecondDetail => 'যখন আরও 3 জন বন্ধু কিনবে';

  @override
  String get referralClaimShort => 'নিন';

  @override
  String get paymentDeclinedTitle => 'আপনার কার্ড প্রত্যাখ্যাত হয়েছে';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'কার্ডটি আপডেট করুন, অথবা $plan আবার পান মাসে $price-এ';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'আপনার $yearly-এর বার্ষিক পেমেন্ট সম্পন্ন হয়নি। $date তারিখে বা তার পরে আমরা আপনাকে মাসে $monthly মূল্যের মাসিক প্ল্যানে সরিয়ে দেব। বার্ষিক প্ল্যানে থাকতে আপনার কার্ড আপডেট করুন, অথবা $settings থেকে বাতিল করুন।';
  }

  @override
  String get monthlyMoveTitle => 'আপনি এখন মাসিক প্ল্যানে আছেন';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date তারিখে $price চার্জ করা হয়েছে এবং এটি প্রতি মাসে নবায়ন হবে। $settings থেকে বাতিল করুন। রিফান্ডের জন্য লিখুন: $email।';
  }

  @override
  String get trialChargeDeclinedMessage => 'আপনার Omi প্ল্যান শুরু হয়নি। চালু করতে আপনার কার্ড আপডেট করুন।';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return '$plan চালু রাখতে কার্ডটি আপডেট করুন';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'আবার $plan পেতে কার্ডটি আপডেট করুন';
  }

  @override
  String get hasLinkedTasksLabel => 'সংযুক্ত কাজ আছে';

  @override
  String get hasTasksFilter => 'কাজ আছে';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'আপডেটটি ইনস্টল হয়নি। আপনার পেনড্যান্ট বর্তমান ফার্মওয়্যারে ($version) কাজ করছে। আপডেট আবার চেষ্টা না করে সাপোর্টের সাথে যোগাযোগ করুন।';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'মাসিকে যান';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, মাসে $price';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return '$yearly-এর অপরিশোধিত বার্ষিক চার্জের বদলে। প্রতি মাসে নবায়ন হয়। যেকোনো সময় বাতিল করুন।';
  }

  @override
  String get monthlySwitchDeclined => 'পেমেন্ট প্রত্যাখ্যাত হয়েছে। আপনার প্ল্যান বদলায়নি।';

  @override
  String get monthlySwitchUnavailable => 'এই মুহূর্তে পরিবর্তন করা যাচ্ছে না। এর বদলে কার্ডটি আপডেট করুন।';

  @override
  String get monthlySwitchDoneTitle => 'আপনি এখন মাসিক প্ল্যানে';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'আজ $price পরিশোধ হয়েছে। প্রতি মাসে নবায়ন হয়।';
  }

  @override
  String get processingDeleteScopeChanged => 'প্রক্রিয়াধীন তালিকা বদলেছে। তালিকাটি দেখে আবার চেষ্টা করুন।';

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
      other: '$limitString ফ্রি মিনিট',
      one: '$limitString ফ্রি মিনিট',
    );
    return '$usedString/$_temp0 ব্যবহৃত';
  }

  @override
  String freeMinutesResets(String date) {
    return '$date রিসেট হবে';
  }

  @override
  String get freeCapBody => 'আপনার বিনামূল্যের ক্লাউড ট্রান্সক্রিপশন সাময়িকভাবে বন্ধ আছে।';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'সীমাহীন ক্লাউড ট্রান্সক্রিপশন';

  @override
  String get freeCapProAccuracy => 'সেরা নির্ভুলতা';

  @override
  String get freeCapProWaiting => 'আপনার অপেক্ষমাণ রেকর্ডিং ট্রান্সক্রাইব করে';

  @override
  String get planChoiceRowTitle => 'কীভাবে ট্রান্সক্রিপশন চালিয়ে যাবেন বেছে নিন';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro বা এই ফোনে';

  @override
  String get freeCapPhoneSubtitle => 'বিনামূল্যে। ফিরে না যাওয়া পর্যন্ত চালু থাকবে।';

  @override
  String get transcribingOnThisPhone => 'এই ফোনে ট্রান্সক্রাইব হচ্ছে';

  @override
  String get getPro => 'Pro নিন';

  @override
  String get unlock => 'আনলক';

  @override
  String get transcribeWith => 'যেটি দিয়ে ট্রান্সক্রাইব হবে';

  @override
  String get omiCloud => 'Omi ক্লাউড';

  @override
  String get thisPhone => 'এই ফোন';

  @override
  String get onDeviceReady => 'প্রস্তুত';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return '$left/$limit মিনিট বাকি · $date রিসেট হবে';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes ক্লাউড মিনিট উপলব্ধ';
  }

  @override
  String get switchBack => 'ফিরে যান';

  @override
  String get setUpThisPhone => 'এই ফোন সেট আপ করুন';

  @override
  String get speechRecognition => 'স্পিচ রিকগনিশন';

  @override
  String get audioStaysOnPhone => 'অডিও আপনার ফোনেই থাকে';

  @override
  String onDeviceModelDownloadSize(int size) {
    return '$size MB ডাউনলোড';
  }

  @override
  String get downloadNow => 'এখনই ডাউনলোড করুন';

  @override
  String get onWifiLater => 'পরে Wi-Fi-তে';

  @override
  String get conversationWritingSummary => 'আপনার সারাংশ লেখা হচ্ছে…';

  @override
  String get onTheWayServerWork => 'সার্ভারের জানানো কাজ';

  @override
  String get finishNothingToProcess => 'এখনও প্রক্রিয়া করার কিছু নেই।';

  @override
  String get finishStillProcessing => 'এখনও প্রক্রিয়া চলছে। এটি হোমে দেখা যাবে।';

  @override
  String get finishBackToHome => 'হোমে ফিরে যান';

  @override
  String get conversationSummaryWhenItEnds => 'এই কথোপকথন শেষ হলে সারাংশ';

  @override
  String get deviceUploadsWaitingOnServer => 'সার্ভারে অপেক্ষায় থাকা আপলোড';

  @override
  String get syncSectionUploaded => 'আপলোড হয়েছে';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'আপনার অডিও আপনার ডিভাইস বা ফোনে নিরাপদ আছে';

  @override
  String conversationSummaryThrough(String time) {
    return '$time পর্যন্ত সারসংক্ষেপ';
  }

  @override
  String get conversationRecentTranscript => 'সাম্প্রতিক প্রতিলিপি';

  @override
  String get finishAlreadySaved => 'ইতিমধ্যে সংরক্ষিত হয়েছে। এটি হোমে আছে।';

  @override
  String get finishAudioNotReceived => 'অডিও এখনও পথে আছে।';

  @override
  String get finishFailedOffline => 'সফল হয়নি। আপনার অডিও নিরাপদ।';

  @override
  String get finishFailed => 'সফল হয়নি। আপনার অডিও নিরাপদ।';

  @override
  String get micBlockedCannotRecord => 'রেকর্ড করতে মাইক্রোফোনের অনুমতি দিন।';

  @override
  String get couldNotStartRecording => 'রেকর্ডিং শুরু করা যায়নি।';

  @override
  String get restorePurchasesFailed => 'আপনার প্ল্যান যাচাই করা যায়নি।';

  @override
  String get firmwareCheckFailed => 'আপডেট চেক করা যায়নি।';

  @override
  String get conversationStillPublic => 'এটি এখনও লিঙ্কের মাধ্যমে শেয়ার করা আছে।';

  @override
  String get goalSaveFailed => 'আপনার লক্ষ্য সংরক্ষণ করা যায়নি।';

  @override
  String get goalDeleteFailed => 'মুছে ফেলা যায়নি। লক্ষ্যটি ফিরিয়ে আনা হয়েছে।';

  @override
  String get goalsLoadFailed => 'আপনার লক্ষ্যগুলি লোড করা যায়নি।';

  @override
  String get missingTargetEndedRecording => 'এই রেকর্ডিংটি শেষ হয়ে গেছে।';

  @override
  String get missingTargetMemory => 'এই স্মৃতিটি আর নেই।';

  @override
  String get missingTargetTask => 'এই কাজটি আর নেই।';

  @override
  String get missingTargetConversation => 'এই কথোপকথনটি খোলা যায়নি।';

  @override
  String get couldNotRefreshConversations => 'রিফ্রেশ করা যায়নি।';

  @override
  String get connectDeviceForOfflineSync => 'সিঙ্ক করতে আপনার Omi সংযোগ করুন।';

  @override
  String get useDifferentAccountMessage => 'আপনি সাইন আউট হয়ে যাবেন এবং এই ফোনের Omi সেটিংস রিসেট হয়ে যাবে।';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'চশমা খুঁজে পাওয়া যায়নি। চালু আছে কি?';

  @override
  String get couldNotMoveTask => 'কাজটি সরানো যায়নি।';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'মুছে ফেলা হয়েছে। $countটি লক করা কাজ রাখা হয়েছে।',
      one: 'মুছে ফেলা হয়েছে। 1টি লক করা কাজ রাখা হয়েছে।',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'এই পরিবর্তনটি সংরক্ষণ করা যায়নি।';

  @override
  String get couldNotLoadNotificationSettings => 'আপনার সেটিংস লোড করা যায়নি।';

  @override
  String get waitForOmiToFinish => 'Omi-এর কাজ শেষ হওয়া পর্যন্ত অপেক্ষা করুন।';

  @override
  String get voiceNoteTooShort => 'খুবই ছোট। রেকর্ড করতে চেপে ধরুন।';

  @override
  String get submitAppMissingFields => 'জমা দিতে নাম, বিবরণ, ছবি, ক্যাটাগরি এবং সক্ষমতা যোগ করুন।';

  @override
  String get appSetupNotFinished => 'সেটআপ এখনও সম্পূর্ণ হয়নি।';

  @override
  String get finishNothingKeptTitle => 'রাখার মতো কিছু নেই';

  @override
  String get submitAppFinishDetails => 'জমা দিতে উপরে সক্ষমতা এবং মূল্যের বিবরণ সম্পূর্ণ করুন।';

  @override
  String get finishNothingNew => 'এখনও নতুন কিছু নেই।';

  @override
  String get takingLongerThanUsual => 'সাধারণের চেয়ে বেশি সময় লাগছে। এটি শীঘ্রই হোমে আসবে।';

  @override
  String get couldNotCheckOnIt => 'এটি যাচাই করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get upgradeToOpenThisOne => 'এটি খুলতে আপগ্রেড করুন।';

  @override
  String get missingTargetConversationGone => 'এই কথোপকথনটি মুছে ফেলা হয়েছে।';

  @override
  String get cantConnectRightNow => 'এখন সংযোগ করা যাচ্ছে না।';

  @override
  String get loadOlderFailed => 'পুরোনোগুলি লোড করা যায়নি। আবার চেষ্টা করতে ট্যাপ করুন।';

  @override
  String listeningWithDuration(String duration) {
    return 'শুনছি · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'পরিবর্তন করতে এটি শেষ হওয়া পর্যন্ত অপেক্ষা করুন।';

  @override
  String get finishedSummaryReady => 'সারসংক্ষেপ প্রস্তুত';

  @override
  String get writingSummaryStatus => 'সারসংক্ষেপ লেখা হচ্ছে…';

  @override
  String get stillWorkingOnIt => 'এখনও কাজ চলছে।';

  @override
  String get deviceReadyToUse => 'ব্যবহারের জন্য প্রস্তুত';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'এই আপডেটের জন্য আপনার ডিভাইসের ফার্মওয়্যার অনেক পুরোনো। ডিভাইস আপডেট করতে সাহায্যের জন্য সহায়তা দলের সঙ্গে যোগাযোগ করুন।';

  @override
  String get firmwareUpdateAppRequired =>
      'এই ফার্মওয়্যার আপডেটের জন্য Omi অ্যাপের আরও নতুন সংস্করণ প্রয়োজন। আপনার অ্যাপ স্টোর থেকে অ্যাপটি আপডেট করুন, তারপর আবার পরীক্ষা করুন।';

  @override
  String get quietPayerTitle => '৫ দিন ধরে কোনো রেকর্ডিং নেই';

  @override
  String get quietPayerMessage => 'আপনার Omi দেখে নিন।';

  @override
  String get quietPayerCheck => 'দেখুন';

  @override
  String get playManageSubscription => 'সাবস্ক্রিপশন পরিচালনা';

  @override
  String get playBilledByGoogle => 'Google Play-এর মাধ্যমে বিল করা হয়';

  @override
  String get playPurchasePending => 'আপনার পেমেন্ট অপেক্ষমাণ। Google Play নিশ্চিত করলেই Omi Pro শুরু হবে।';

  @override
  String get playRestoreOtherSignIn =>
      'আপনার Omi Pro অন্য অ্যাকাউন্টে আছে। যে অ্যাকাউন্ট দিয়ে কিনেছিলেন তা দিয়ে সাইন ইন করুন বা সহায়তা নিন।';

  @override
  String get playRestoreUnavailable => 'কেনাকাটা যাচাই করা যায়নি। আবার চেষ্টা করুন বা সহায়তা নিন।';

  @override
  String get playRestoreSwitch => 'অ্যাকাউন্ট বদলান';

  @override
  String get playRestoreSupport => 'সাপোর্টে যোগাযোগ করুন';

  @override
  String get playPurchaseOtherAccount => 'এই Google Play কেনাকাটা অন্য একটি Omi অ্যাকাউন্টের।';

  @override
  String get playPurchaseNotConfirmed => 'কেনাকাটা এখনও নিশ্চিত করা যায়নি। আমরা নিজে থেকে আবার চেষ্টা করব।';

  @override
  String get playRenewalTerms =>
      'বাতিল না করা পর্যন্ত দেখানো দামে স্বয়ংক্রিয়ভাবে নবায়ন হয়। যেকোনো সময় Google Play-এ পরিচালনা বা বাতিল করুন।';

  @override
  String get playPaidAppUnavailable => 'Android-এ উপলভ্য নয়';

  @override
  String get pageNotAvailableInApp => 'এই পৃষ্ঠাটি অ্যাপে উপলব্ধ নয়।';

  @override
  String get shopOrderPlacedCheckEmail => 'অর্ডার দেওয়া হয়েছে। নিশ্চিতকরণের জন্য আপনার ইমেল দেখুন।';

  @override
  String get prepaidCodeOnlyEntry => 'প্রিপেইড কোড ব্যবহার করুন';

  @override
  String get prepaidCodeOnlyDiscountError => 'এখানে শুধু সম্পূর্ণ অগ্রিম পরিশোধিত কোড ব্যবহার করা যায়।';

  @override
  String get prepaidCodeEntry => 'কোড আছে?';

  @override
  String get prepaidCodeTitle => 'কোড রিডিম করুন';

  @override
  String get prepaidCodeFieldHint => 'আপনার কোড লিখুন';

  @override
  String get prepaidCodeRedeem => 'রিডিম';

  @override
  String get prepaidCodeRedeemed => 'কোড রিডিম হয়েছে';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'এই কোডটি বৈধ নয়। যাচাই করে আবার চেষ্টা করুন।',
        'used': 'এই কোডটি আগেই ব্যবহার করা হয়েছে।',
        'expired': 'এই কোডের মেয়াদ শেষ হয়ে গেছে।',
        'hasPlan': 'আপনার ইতিমধ্যে একটি প্ল্যান আছে। আপনার কোড ব্যবহার করা হয়নি। প্ল্যান শেষ হলে এটি রিডিম করুন।',
        'notPrepaid': 'এই কোডটি এখানে রিডিম করা যাবে না। প্ল্যান বেছে নেওয়ার সময় এটি ব্যবহার করুন।',
        'notEligible': 'এই কোডটি এই অ্যাকাউন্টে ব্যবহার করা যাবে না।',
        'rateLimited': 'অনেকবার চেষ্টা করা হয়েছে। পরে আবার চেষ্টা করুন।',
        'other': 'কিছু ভুল হয়েছে। আবার চেষ্টা করুন।',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'omi.me-এর মাধ্যমে বিল করা হয়। যেকোনো সময় এখান থেকে বাতিল করুন।';

  @override
  String get playStripeBilledOnWebShort => 'omi.me-এর মাধ্যমে বিল করা হয়।';

  @override
  String playStripePlanPaused(String plan) {
    return 'আপনার $plan প্ল্যান বিরতিতে আছে।';
  }

  @override
  String get firmwareNewestSupportedForDevice =>
      'আপনার ডিভাইস ইতিমধ্যেই ফার্মওয়্যারের সর্বশেষ সমর্থিত সংস্করণে রয়েছে';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'প্রথমে আপনার রেকর্ডিং সিঙ্ক করুন';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'কিছু রেকর্ডিং এখনও আপনার ডিভাইসে রয়েছে। সেগুলিকে আপনার ফোনে সিঙ্ক শেষ হতে দিন, তারপর আপডেট শুরু করুন।';

  @override
  String get deleteFromServerTitle => 'সব জায়গা থেকে মুছবেন?';

  @override
  String get deleteFromServerMessage =>
      'এই রেকর্ডিংটি আপলোড হয়েছে কিন্তু এখনও ট্রান্সক্রাইব হয়নি। এটি মুছলে Omi-র সার্ভারের কপিটিও স্থায়ীভাবে মুছে যাবে, তাই এটি আর কখনও ট্রান্সক্রাইব হবে না। এটি পূর্বাবস্থায় ফেরানো যাবে না।';

  @override
  String get deletedRecordingAlreadyTranscribed => 'ইতিমধ্যে ট্রান্সক্রাইব হয়েছে। সরাতে এর কথোপকথনটি মুছুন।';

  @override
  String get deletedRecordingWillBeProcessed =>
      'এই রেকর্ডিং প্রক্রিয়াকরণ চলবে। কথোপকথনটি দেখা গেলে আপনি সেটি মুছে ফেলতে পারবেন।';

  @override
  String get deleteRecordingKeepsConversation =>
      'এখানে মুছলে ফোনের কপি সরবে। ইতিমধ্যে প্রতিলিখিত রেকর্ডিংয়ের কথোপকথন থেকে যাবে।';

  @override
  String get batteryRestartToRefresh => 'রিফ্রেশ করতে Omi পুনরায় চালু করুন';

  @override
  String get transcriptHoldLineHint => 'কে কথা বলছেন তার নাম দিতে যেকোনো লাইনে চেপে ধরে রাখুন।';

  @override
  String get experimentalDesign => 'পরীক্ষামূলক ডিজাইন';

  @override
  String get experimentalDesignDescription => 'প্রকাশের আগেই নতুন ডিজাইন ব্যবহার করে দেখুন।';

  @override
  String get endConversationShort => 'শেষ';

  @override
  String get storageUploadedTitle => 'ইতিমধ্যে আপলোড হয়েছে';

  @override
  String get storageUploadedSubtitle => 'প্রতিলিপি তৈরি হয়েছে। ফোনের কপি মুছে ফেললে কিছুই হারাবেন না।';

  @override
  String get storageFreeUpSpace => 'জায়গা খালি করুন';

  @override
  String get storageNotUploadedTitle => 'এখনও আপলোড হয়নি';

  @override
  String get storageNotUploadedWarning => 'মুছে ফেললে এই অডিও চিরতরে হারিয়ে যাবে।';

  @override
  String get storageDeleteEverything => 'সব মুছে ফেলুন';

  @override
  String storageFreeUpTitle(String duration) {
    return '$duration জায়গা খালি করবেন?';
  }

  @override
  String get storageFreeUpMessage =>
      'ইতিমধ্যে প্রতিলিপি হওয়া অডিওর এই ফোনের কপি মুছে ফেলা হবে। আপনার কথোপকথনগুলো থেকে যাবে।';

  @override
  String get storageDeletePendingMessage =>
      'এই অডিও এখনও আপলোড হয়নি, তাই এটি পুনরুদ্ধার করা যাবে না। মোছার সময় সিঙ্ক থেমে যাবে।';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'মোট $duration অডিও মুছে ফেলুন?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'এর মধ্যে $duration আছে যা এখনও আপলোড হয়নি এবং পুনরুদ্ধার করা যাবে না। মোছার সময় সিঙ্ক থেমে যাবে।';
  }

  @override
  String get storageDeleteAllUploadedMessage => 'এই ফোনে রাখা সব রেকর্ডিং মুছে ফেলা হবে। আপনার কথোপকথনগুলো থেকে যাবে।';

  @override
  String get storageClearStopping => 'সিঙ্ক বন্ধ করা হচ্ছে…';

  @override
  String storageClearDeleting(String progress) {
    return 'মুছে ফেলা হচ্ছে… $progress';
  }

  @override
  String get storageClearVerifying => 'কী বাকি আছে তা পরীক্ষা করা হচ্ছে…';

  @override
  String storageClearDone(String duration) {
    return '$duration মুছে ফেলা হয়েছে';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return '$deleted মুছে ফেলা হয়েছে। $remaining মোছা যায়নি।';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration এখনও আপনার Omi-তে আছে। সংযোগ করে আবার চেষ্টা করুন।';
  }

  @override
  String get storageClearFailed => 'মোছা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get syncDetailsBeingChecked => 'সংরক্ষিত কথোপকথনের ব্যাকআপ কপি';

  @override
  String get consentPromisesTitle => 'আপনার কথোপকথন আপনারই থাকবে';

  @override
  String get consentPromiseEncrypted => 'পাঠানোর সময় ও সংরক্ষণের সময় এনক্রিপ্ট করা থাকে।';

  @override
  String get consentPromiseOpenSource => 'Omi ওপেন সোর্স, তাই যে কেউ দেখতে পারেন এটি কী করে।';

  @override
  String get consentPromiseDeleteAnytime => 'যেকোনো সময় যেকোনো কথোপকথন বা আপনার সব ডেটা মুছে ফেলুন।';

  @override
  String get consentPromiseNoTraining => 'আমাদের এআই অংশীদারেরা আপনার কথোপকথন দিয়ে তাদের মডেল প্রশিক্ষণ দেয় না।';

  @override
  String get permissionPrimingBlocked => 'সেটিংসে এটি বন্ধ আছে। ব্যবহার করতে সেখানে চালু করুন।';

  @override
  String get permissionPrimingNotificationsTitle => 'ফলো-আপ তৈরি হলেই পেয়ে যান';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi কথোপকথনের সারাংশ, কাজের রিমাইন্ডার এবং আপনার অ্যাপগুলোর উত্তর পাঠায়। সেটিংসে যেকোনো সময় এটি বদলাতে পারেন।';

  @override
  String get permissionPrimingNotificationsCta => 'নোটিফিকেশনের অনুমতি দিন';

  @override
  String get permissionPrimingNotificationsSample => 'Sam-এর সঙ্গে আপনার চ্যাট: পাঠানোর জন্য ৩টি ফলো-আপ';

  @override
  String get permissionPrimingLocationTitle => 'কোথায় কী ঘটেছে মনে রাখুন';

  @override
  String get permissionPrimingLocationBody =>
      'Omi আপনার অবস্থান ব্যবহার করে কথোপকথন কোথায় হয়েছিল তা নোট করতে এবং এআই ও ওয়েব সার্চ ব্যবহার করে চ্যাটে স্থানীয় উত্তর দিতে (যেমন আবহাওয়া এবং কাছাকাছি জায়গা)। আপনি সেটিংস থেকে যেকোনো সময় এটি পরিবর্তন করতে পারেন।';

  @override
  String get permissionPrimingLocationCta => 'লোকেশনের অনুমতি দিন';

  @override
  String get permissionPrimingLocationSample => 'Sam-এর সঙ্গে কফি · শহরের কেন্দ্র';

  @override
  String get permissionPrimingBackgroundTitle => 'ব্যাকগ্রাউন্ডে Omi চালু রাখুন';

  @override
  String get pairingHavingTrouble => 'সমস্যা হচ্ছে?';

  @override
  String get pairingHoldCloseTitle => 'Omi ফোনের কাছে রাখুন';

  @override
  String get pairingLookingForOmi => 'Omi খোঁজা হচ্ছে…';

  @override
  String get pairingConnecting => 'সংযোগ করা হচ্ছে…';

  @override
  String get pairingConnected => 'সংযুক্ত';

  @override
  String get pairingClosedCheckLight => 'কোনো আলো নেই? চালু করতে বোতামটি একবার চাপুন।';

  @override
  String get pairingClosedCheckCharge => 'এখনও আলো নেই? কয়েক মিনিট চার্জ করুন।';

  @override
  String get pairingClosedCheckNear => 'ডিভাইসটি আপনার ফোনের পাশে রেখে আবার চেষ্টা করুন।';

  @override
  String get pairingPickerClosed => 'কোনো ডিভাইস নির্বাচন করা হয়নি।';

  @override
  String get pairingReadyTitle => 'আপনার Omi প্রস্তুত';

  @override
  String get firstMemoryListeningDevice => 'আপনার Omi দিয়ে শুনছে';

  @override
  String get firstMemoryListeningPhone => 'আপনার ফোন দিয়ে শুনছে';

  @override
  String get firstMemoryMicrophoneNeeded => 'আপনার কথা শুনতে Omi-এর মাইক্রোফোন দরকার।';

  @override
  String get firstMemoryAllowMicrophone => 'মাইক্রোফোনের অনুমতি দিন';

  @override
  String get firstMemoryCouldNotStart => 'Omi শোনা শুরু করতে পারেনি। আপাতত এটি এড়িয়ে যেতে পারেন।';

  @override
  String get firstMemoryFreeTalkTitle => 'Omi-কে আপনার সপ্তাহের কথা বলুন';

  @override
  String get firstMemoryFreeTalkDevice => 'শুধু কথা বলুন। আপনার Omi ইতিমধ্যে শুনছে, কোনো বোতাম লাগবে না।';

  @override
  String get firstMemoryFreeTalkPhone => 'শুধু কথা বলুন। আপাতত Omi আপনার ফোন দিয়ে শুনছে।';

  @override
  String get firstMemoryFreeTalkHints =>
      'যেমন: আপনি কী নিয়ে কাজ করছেন, অবসরে কী করতে ভালোবাসেন, বা এই সপ্তাহে কার সঙ্গে দেখা করবেন।';

  @override
  String get firstMemoryTranscriptPlaceholder => 'আপনি কথা বললে আপনার কথাগুলো এখানে দেখা যাবে।';

  @override
  String get pairingAddDevice => 'ডিভাইস যোগ করুন';

  @override
  String get pairingAddDeviceHint => 'ডিভাইসটি চালু করে ফোনের কাছে রাখুন, তারপর ডিভাইস যোগ করুন-এ ট্যাপ করুন।';

  @override
  String get pairingLookingForDevice => 'আপনার ডিভাইস খোঁজা হচ্ছে…';

  @override
  String get pairingConnectFailed =>
      'সংযোগ করা যায়নি। দেখুন আলোটি লাল কি না এবং এটি আপনার ফোনের পাশে আছে কি না, অথবা অন্য ডিভাইস বেছে নিন।';

  @override
  String get pairingPickerUnavailable => 'সংযোগ শুরু করা যায়নি। কিছুক্ষণ পর আবার চেষ্টা করুন।';

  @override
  String get pairingSetupFailed => 'সেটআপ সম্পূর্ণ হয়নি। ডিভাইসটি ফোনের কাছে রেখে আবার চেষ্টা করুন।';

  @override
  String get deviceOnboardingSkipStep => 'এই ধাপটি এড়িয়ে যান';

  @override
  String get voiceProfileNotesOnTheWay => 'আপনার নোট হোমে যাচ্ছে';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi এখন একটি কথোপকথন রেকর্ড করছে। হোম-এর একেবারে উপরে সেটি খুলুন এবং “কথোপকথন শেষ করুন” ট্যাপ করুন, তারপর Omi-কে আপনার কণ্ঠ শেখাতে ফিরে আসুন।';

  @override
  String playbackSkipBack(String seconds) {
    return '$seconds সেকেন্ড পিছনে';
  }

  @override
  String playbackSkipForward(String seconds) {
    return '$seconds সেকেন্ড সামনে';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'কথা বলার সময় $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return '$time থেকে ক্লিপ চালান';
  }

  @override
  String get speakerClipStop => 'ক্লিপ থামান';

  @override
  String playbackSpeedChange(String speed) {
    return 'গতি পরিবর্তন করে $speed করুন';
  }

  @override
  String get deviceCatchUpFromOmi => 'আপনার Omi থেকে';

  @override
  String get deviceNotUploading => 'আপলোড হচ্ছে না';

  @override
  String get deviceSafeOnPhone => 'এই ফোনে নিরাপদে আছে';

  @override
  String deviceUploadingQueue(String duration) {
    return '$duration আপলোড হচ্ছে';
  }

  @override
  String get onTheWayMovingFromOmi => 'আপনার Omi থেকে এই ফোনে অডিও সরানো হচ্ছে। আসার সঙ্গে সঙ্গে কথোপকথন দেখা যাবে।';

  @override
  String get uploadsNotGoingThrough => 'আপলোড হচ্ছে না';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং এই ফোনে নিরাপদে আছে। Omi নিজে থেকেই চেষ্টা চালিয়ে যাচ্ছে।',
      one: '1টি রেকর্ডিং এই ফোনে নিরাপদে আছে। Omi নিজে থেকেই চেষ্টা চালিয়ে যাচ্ছে।',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'আপলোড করা যায়নি';

  @override
  String get localAudioKeepRecent => 'গত ৭ দিন';

  @override
  String get localAudioKeepAlways => 'সবসময়';

  @override
  String get localAudioKeepRecentSubtitle => 'সাম্প্রতিক কথোপকথন সঙ্গে সঙ্গে চালানো যায়। সর্বোচ্চ ২ জিবি।';

  @override
  String get localAudioKeepAlwaysSubtitle => 'প্রতিটি রেকর্ডিং এই ফোনে থাকে।';

  @override
  String get syncCardNoNewRecordings => 'সিঙ্ক করার মতো নতুন রেকর্ডিং নেই';

  @override
  String get deviceAlsoCatchingUp => 'আপনার Omi থেকেও আসছে';

  @override
  String localAudioKeepDays(int days) {
    return '$days দিন';
  }

  @override
  String get localAudioKeepUntilDeleted => 'আপনি মুছে না ফেলা পর্যন্ত';

  @override
  String get localAudioKeepCurrentSubtitle => 'আপনার বর্তমান সেটিং। বদলাতে নিচের একটি বেছে নিন।';

  @override
  String get localAudioKeepRecentConfirmTitle => 'শুধু গত ৭ দিন রাখবেন?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      '৭ দিনের চেয়ে পুরোনো অডিও এই ফোন থেকে সরানো হবে। আপনার কথোপকথন থাকবে, আর Omi ক্লাউডে রাখা অডিওও থাকবে।';

  @override
  String get localAudioKeepRecentConfirmAction => 'পুরোনো অডিও সরান';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং অপেক্ষমাণ',
      one: '1টি রেকর্ডিং অপেক্ষমাণ',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'নিরাপদে সংরক্ষিত · পড়তে আনলক করুন';

  @override
  String get homeLockedSubtitleNoPlans => 'নিরাপদে রাখা আছে · প্রক্রিয়াকরণ স্থগিত';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি পুরোনো নোট',
      one: '১টি পুরোনো নোট',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => '৩০ দিনের বেশি পুরোনো · মুছে ফেলা হয়নি';

  @override
  String get olderNotesTitle => '৩০ দিনের বেশি পুরোনো';

  @override
  String get olderNotesPlan => 'ফ্রি প্ল্যানে শেষ ৩০ দিনের নোট দেখা যায়। Pro পুরোনোগুলো আবার দেখায়।';

  @override
  String get freeHistoryNoticeTitle => 'পুরোনো নোটের জন্য Pro লাগবে';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return '$date থেকে ফ্রি প্ল্যানে শেষ $days দিনের নোট দেখা যাবে। পুরোনো নোট লুকানো থাকে, মুছে ফেলা হয় না। Pro সেগুলো সব আবার দেখায়। আপনি যেকোনো সময় সেটিংসে $page থেকে সবকিছু এক্সপোর্ট করতে পারেন।';
  }

  @override
  String olderNotesSafe(String page) {
    return 'কিছুই মুছে ফেলা হয়নি। আপনি সেটিংসে $page থেকে সবকিছু এক্সপোর্ট করতে পারেন।';
  }

  @override
  String get homeTakingLonger => 'সাধারণের চেয়ে বেশি সময় নিচ্ছে';

  @override
  String get homeFinishingOpensWhenReady => 'প্রস্তুত হওয়ামাত্রই খুলে যাবে';

  @override
  String get activityOnThisPhone => 'এই ফোনে';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'এই ফোনের $countটি রেকর্ডিং কোন অ্যাকাউন্ট থেকে করা হয়েছে তা বোঝা যায়নি। এগুলো এই ফোনেই থাকবে।',
      many: 'এই ফোনের $countটি রেকর্ডিং কোন অ্যাকাউন্ট থেকে করা হয়েছে তা বোঝা যায়নি। এগুলো এই ফোনেই থাকবে।',
      few: 'এই ফোনের $countটি রেকর্ডিং কোন অ্যাকাউন্ট থেকে করা হয়েছে তা বোঝা যায়নি। এগুলো এই ফোনেই থাকবে।',
      one: 'এই ফোনের $countটি রেকর্ডিং কোন অ্যাকাউন্ট থেকে করা হয়েছে তা বোঝা যায়নি। এটি এই ফোনেই থাকবে।',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count টি রেকর্ডিং, শুধুমাত্র এই ফোনে সংরক্ষিত',
      one: '1 টি রেকর্ডিং, শুধুমাত্র এই ফোনে সংরক্ষিত',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'সব ট্রান্সক্রাইব করুন';

  @override
  String homeRowCouldNotFinish(String title) {
    return '“$title” শেষ করা যায়নি';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'একটি কথোপকথন শেষ করা যায়নি';

  @override
  String get homeRecordingCouldNotSend => 'একটি রেকর্ডিং পাঠানো যায়নি';

  @override
  String get cancelCheckMyOmi => 'আমার Omi দেখুন';

  @override
  String get firstMemoryKeepTalking => 'কথা বলতে থাকুন…';

  @override
  String get firstMemoryGotYourVoice => 'আপনার কণ্ঠ চিনে নিয়েছি';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/মাস';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return '$percent% সাশ্রয় করুন';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'সংরক্ষিত। নতুন কথোপকথন শুরু।';

  @override
  String get deviceOnboardingDoubleTapMute => 'মিউট / আনমিউট';

  @override
  String get pairingWakeStepPress => 'Omi ভাইব্রেট করা পর্যন্ত বোতামটি চাপুন।';

  @override
  String get pairingWakeStepLight =>
      'লাল আলো দেখুন—স্থির বা ঝিকিমিকি হতে পারে। লাল আলো মানে এটি চালু এবং পেয়ার করার জন্য প্রস্তুত। আলো কি ইতিমধ্যেই লাল? তাহলে প্রস্তুত।';

  @override
  String get pairingWakeStepClose => 'এটিকে আপনার ফোনের পাশে রাখুন, তারপর চালিয়ে যান-এ ট্যাপ করুন।';

  @override
  String get pairingChooseDifferentDevice => 'অন্য ডিভাইস বেছে নিন';

  @override
  String get pairingStillConnecting =>
      'এখনও সংযোগ হচ্ছে… দেখুন আলোটি লাল কি না এবং এটি আপনার ফোনের একেবারে পাশে আছে কি না।';

  @override
  String get pairingSwitchingDevice => 'এই সংযোগ বন্ধ করা হচ্ছে…';

  @override
  String get pairingHelpTitle => 'পেয়ারিং সহায়তা';

  @override
  String get pairingHelpLightTitle => 'আলোর অর্থ';

  @override
  String get pairingHelpLightRed => 'লাল: চালু এবং পেয়ার করার জন্য প্রস্তুত';

  @override
  String get pairingHelpLightBlinking => 'ঝিকিমিকি লাল: চালু আছে এবং ফোনে ঘড়ি সেট করার অপেক্ষায়';

  @override
  String get pairingHelpLightBlue => 'নীল: আপনার ফোনের সঙ্গে সংযুক্ত';

  @override
  String get pairingHelpLightOff => 'কোনো আলো নেই: বন্ধ আছে বা ব্যাটারি শেষ। কয়েক মিনিট চার্জ দিন।';

  @override
  String get pairingHelpPowerTitle => 'চালু ও বন্ধ করা';

  @override
  String get pairingHelpTurnOn => 'চালু করতে: Omi ভাইব্রেট করা পর্যন্ত বোতামটি চাপুন।';

  @override
  String get pairingHelpTurnOff => 'বন্ধ করতে: বোতামটি ৩ সেকেন্ড ধরে রাখুন।';

  @override
  String get pairingHelpWaitAfterOff => 'এইমাত্র বন্ধ করেছেন? আবার চালু করার আগে কয়েক সেকেন্ড অপেক্ষা করুন।';

  @override
  String get pairingHelpStillTitle => 'এখনও সংযোগ হচ্ছে না?';

  @override
  String get pairingHelpKeepClose => 'Omi-কে আপনার ফোনের একেবারে পাশে রাখুন এবং Bluetooth চালু রাখুন।';

  @override
  String get pairingHelpRestart => 'Omi বন্ধ করে আবার চালু করুন, তারপর আবার চেষ্টা করুন।';

  @override
  String get pairingHelpOtherDevices => 'অন্য ডিভাইস ব্যবহার করছেন? সমর্থিত সব ডিভাইস দেখুন';

  @override
  String get connectClaudeTitle => 'Claude সংযোগ করুন';

  @override
  String get connectClaudeStepCopy => 'আমরা Omi-এর সার্ভার লিংক কপি করি';

  @override
  String get connectClaudeStepAdd => 'কাস্টম কানেক্টরে লিংকটি পেস্ট করুন';

  @override
  String get connectClaudeStepApprove => 'Add, তারপর Connect-এ ট্যাপ করুন এবং Omi-তে সাইন ইন করুন';

  @override
  String get connectClaudeStepRoutine => 'নাম দিন Omi এবং আমরা যা কপি করেছি তা পেস্ট করুন';

  @override
  String get connectClaudeStepApi => 'API, তারপর Create-এ ট্যাপ করুন';

  @override
  String get connectClaudeStepToken => 'টোকেনটি কপি করুন, ফিরে এসে পেস্ট করুন';

  @override
  String get connectClaudePasteEmpty => 'পেস্ট করার মতো কিছু নেই। আগে Claude-এ কপি করুন।';

  @override
  String get connectClaudeTokenMissing => 'এটি টোকেন নয়। Claude-এ কপি করে এখানে পেস্ট করুন।';

  @override
  String get connectClaudeRejected => 'Claude এই টোকেনটি গ্রহণ করেনি। Claude-এ নতুন একটি তৈরি করে পেস্ট করুন।';

  @override
  String get connectClaudeStepLink => 'Done-এ ট্যাপ করুন, API লিঙ্কটি কপি করুন, ফিরে এসে পেস্ট করুন';

  @override
  String get connectClaudeLinkMissing => 'এটি API লিঙ্ক নয়। Claude-এ কপি করে এখানে পেস্ট করুন।';

  @override
  String get connectClaudeOpen => 'লিংক কপি করে Claude খুলুন';

  @override
  String get disconnectClaude => 'Claude সংযোগ বিচ্ছিন্ন করুন';

  @override
  String get disconnectClaudeQuestion => 'Claude-এর সংযোগ বিচ্ছিন্ন করবেন?';

  @override
  String get disconnectClaudeMessage => 'Claude আর আপনার Omi স্মৃতি, কথোপকথন বা কাজ পড়তে পারবে না।';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Claude OAuth Client ID চাইলে $clientId লিখুন এবং client secret ফাঁকা রাখুন।';
  }

  @override
  String get connectAiPromptGearHint => 'যেকোনো সময় সেটিংস থেকে ChatGPT, Claude বা আপনার এজেন্টদের সংযোগ করুন।';

  @override
  String get recapNotifyTitle => 'আপনার দৈনিক সারাংশ তৈরি';

  @override
  String get recapNotifyBody =>
      'Omi আপনার দিনের সারাংশ দেয়: গুরুত্বপূর্ণ মুহূর্ত, সিদ্ধান্ত ও কাজ। প্রতিটি সারাংশ তৈরি হলেই পেতে বিজ্ঞপ্তি চালু করুন।';

  @override
  String get recapNotifyAllow => 'বিজ্ঞপ্তি চালু করুন';

  @override
  String get livePreviewLiveTextReason => 'কথা বলার সময় আপনার শব্দগুলো দেখা দিতে দেখুন।';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'আজ শুরু করলে, প্রথম চার্জ আনুমানিক $date';
  }

  @override
  String get storageDeleteFromPhone => 'এই ফোন থেকে মুছুন';

  @override
  String get storageDeleteFromOmi => 'আপনার Omi থেকে মুছুন';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'এই ফোন থেকে $duration মুছে ফেলুন?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'আপনার Omi থেকে $duration মুছে ফেলুন?';
  }

  @override
  String get pairingYourDevices => 'আপনার ডিভাইসগুলো';

  @override
  String get pairingYourDevicesHint => 'যে ডিভাইসটি সংযুক্ত করতে চান, সেটিতে ট্যাপ করুন।';

  @override
  String get pairingDeviceNearby => 'কাছাকাছি';

  @override
  String get pairingDeviceNotNearby => 'কাছাকাছি নেই';

  @override
  String get pairingDeviceChecking => 'যাচাই করা হচ্ছে…';

  @override
  String get pairingDeviceCurrent => 'বর্তমান ডিভাইস';

  @override
  String get pairingDeviceCouldNotConnect => 'সংযোগ করা যায়নি';

  @override
  String get pairingDeviceOptions => 'ডিভাইসের বিকল্পসমূহ';

  @override
  String get pairingRemoveDevice => 'Omi থেকে সরান';

  @override
  String get pairingRemoveDeviceFailed =>
      'এই ডিভাইসটি সরানো যায়নি। আবার চেষ্টা করুন, অথবা সেটিংস > Omi > অ্যাক্সেসরিজ থেকে সরান।';

  @override
  String get pairingPairNewDevice => 'নতুন ডিভাইস পেয়ার করুন';

  @override
  String get pairingNewDeviceHint =>
      'আগে সংযোগ করেছেন? উপরে থেকে এটি নির্বাচন করুন। নতুন ডিভাইস হলে এটি চালু করে আপনার ফোনের কাছে ধরে রাখুন।';

  @override
  String get voiceSetupTitle => 'কণ্ঠস্বর চিনতে Omi-কে শেখান';

  @override
  String voiceSetupProgress(int done, int total) {
    return 'সম্পন্ন: $done/$total';
  }

  @override
  String get voiceSetupReadyTitle => 'কণ্ঠস্বর শনাক্তকরণ চালু আছে';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Omi যে কণ্ঠগুলো চিনতে পারে: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'আপনার কণ্ঠস্বর';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi আপনার কণ্ঠস্বর চেনে';

  @override
  String get voiceSetupOwnVoiceTodo => 'যাতে Omi আপনাকে অন্য কারও সঙ্গে গুলিয়ে না ফেলে';

  @override
  String get voiceSetupCloudAudio => 'ক্লাউড অডিও';

  @override
  String get voiceSetupCloudAudioDone => 'রেকর্ডিং সংরক্ষিত হয়, তাই Omi সেগুলো থেকে শিখতে পারে';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi সংরক্ষিত রেকর্ডিং থেকে প্রতিটি কণ্ঠস্বর শেখে';

  @override
  String get voiceSetupRemember => 'যাদের নাম বলবেন, তাদের কণ্ঠস্বর মনে রাখুন';

  @override
  String get voiceSetupRememberDone => 'আপনি যাদের নাম বলেন, Omi তাদের প্রত্যেকের কণ্ঠস্বরের একটি ছোট নমুনা রাখে';

  @override
  String get voiceSetupRememberTodo => 'আপনি কারও নাম বললে Omi তার কণ্ঠস্বরের একটি ছোট নমুনা রাখে';

  @override
  String get voiceSetupTurnOn => 'চালু করুন';

  @override
  String get voiceSetupTeach => 'Omi-কে শেখান';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'এটি চালু করুন, তাহলে পরের বার Omi $name-কে চিনতে পারবে।';
  }

  @override
  String get voiceBlockerCloudTitle => 'ক্লাউড অডিও বন্ধ আছে';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi সংরক্ষিত রেকর্ডিং থেকে কণ্ঠস্বর শেখে। $name-কে চিনতে ক্লাউড অডিও চালু করুন।';
  }

  @override
  String get voiceNotSaved => 'কণ্ঠস্বর সংরক্ষিত হয়নি';

  @override
  String get personVoiceSection => 'কণ্ঠস্বর';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi $name-এর কণ্ঠস্বর চিনতে পারে';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi $name-এর কণ্ঠস্বর শিখছে…';
  }

  @override
  String get personVoiceNoSample => 'এখনও কোনো কণ্ঠস্বরের নমুনা নেই';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'কথোপকথনে $name-কে চিহ্নিত করুন, Omi তার কণ্ঠস্বরের একটি ছোট নমুনা রেখে দেবে।';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'আরও প্রায় $seconds s $name-এর স্পষ্ট কথা হলেই হবে।';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi-এর $name-এর কণ্ঠস্বরের একটি নমুনাও দরকার। আগে মানুষ-এ কণ্ঠস্বর সেটআপ সম্পন্ন করুন।';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi-এর $name-এর কণ্ঠস্বরের একটি নমুনাও দরকার। কথোপকথনে তাকে চিহ্নিত করুন।';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'সবাইকে মুছতে পারেনি: মুছে ফেলা হয়েছে $deleted/$total। বাকিদের জন্য আবার চেষ্টা করুন।';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi এখন একটি কথোপকথন রেকর্ড করছে। এটি শেষ করুন; Omi যথারীতি সেটি সংরক্ষণ করবে, তারপর আপনার কণ্ঠস্বর শুনবে।';

  @override
  String get voiceProfileEndAndTeach => 'কথোপকথন শেষ করে শেখান';

  @override
  String get voiceProfileOmiPaused => 'আপনার Omi বিরতিতে আছে। Omi-কে আপনার কণ্ঠস্বর শেখাতে রেকর্ডিং চালু করুন।';

  @override
  String get voiceProfileCouldNotResume => 'রেকর্ডিং আবার শুরু করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get voiceProfileCouldNotEnd => 'কথোপকথন শেষ করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get voiceSetupReadyEmpty => 'কথোপকথনে কারও নাম বলুন, Omi কণ্ঠ চিনে নেবে';

  @override
  String get storageOnThisPhone => 'এই ফোনে';

  @override
  String get storageOnYourOmi => 'আপনার Omi-তে';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'এই ফোনে $phone · আপনার Omi-তে $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return '$duration অডিও মুছে ফেলুন?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return 'আপনার ফোনে $duration';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi এটি আপনার ফোনে রেখেছে। চার্জ হওয়ার সময় আপনার ফোন বিনামূল্যে এর প্রতিলিপি তৈরি করে।';

  @override
  String get phoneKeptAudioTranscribing => 'এই ফোনে ট্রান্সক্রাইব হচ্ছে…';

  @override
  String get phoneKeptAudioSettingUp => 'ফোনে ট্রান্সক্রিপশন প্রস্তুত করা হচ্ছে';

  @override
  String get phoneKeptAudioWaitingForWifi => 'ফোনে ট্রান্সক্রিপশন সেট আপ করতে Wi-Fi-তে সংযোগ করুন';

  @override
  String get phoneKeptAudioUnsupported =>
      'এই ফোন ডিভাইসে প্রতিলিপি তৈরি করতে পারে না। ক্লাউড প্রতিলিপির জন্য Omi Pro-এ আপগ্রেড করুন।';

  @override
  String get processOnPhoneNow => 'এই ফোনে প্রতিলিপি তৈরি করুন';

  @override
  String get useThisMonthsMinutes => 'এই মাসের মিনিট ব্যবহার করুন';

  @override
  String get phoneKeptUploadStarted => 'এই মাসের মিনিট ব্যবহার করে আপলোড হচ্ছে';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration অপেক্ষায়';
  }

  @override
  String get heldAudioWaitingTitle => 'প্রসেস হওয়ার অপেক্ষায়';

  @override
  String get heldAudioWaitingStatus => 'প্রসেস হওয়ার অপেক্ষায়';

  @override
  String get heldAudioKeptNotice => 'আপনার ফোনে সংরক্ষিত। আমাদের সার্ভার এটিকে ৬০ দিন রাখে।';

  @override
  String get heldAudioUpgradeToProcess => 'এখনই প্রসেস করতে আপগ্রেড করুন';

  @override
  String get cloudHeldAudioBody => 'এখন প্রসেস করলে এই মাসের মিনিট খরচ হবে, সবচেয়ে নতুন রেকর্ডিং আগে।';

  @override
  String get cloudHeldAudioProcessing => 'প্রসেস হচ্ছে';

  @override
  String heldProcessStarted(String duration) {
    return '$duration প্রসেস হচ্ছে';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return '$processed প্রসেস হচ্ছে। এই মাসের মিনিটে $left করা যাবে না।';
  }

  @override
  String get heldProcessNoMinutes => 'এই মাসে আর কোনো মিনিট বাকি নেই';

  @override
  String get heldProcessNothingWaiting => 'প্রসেস করার জন্য কিছু অপেক্ষায় নেই';

  @override
  String get onDeviceChargingOnly => 'শুধু চার্জ দেওয়ার সময় ডাউনলোড করুন';

  @override
  String get onDeviceModelChoice => 'মডেল';

  @override
  String get onDeviceModelChoiceBody =>
      'প্রতিটি মডেল ভিন্ন ভিন্ন ভাষা সমর্থন করে। আপনি যে মডেলটি ব্যবহার করেন, শুধু সেটিই ডাউনলোড করা হবে।';

  @override
  String get onDeviceModelAuto => 'স্বয়ংক্রিয়';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'স্বয়ংক্রিয় ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'আপনার ট্রান্সক্রিপশনের ভাষার জন্য মডেলটি বেছে নেয়। আপনার ক্ষেত্রে $model ব্যবহৃত হয়।';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '২৫টি ইউরোপীয় ভাষা, যার মধ্যে ইংরেজি, স্প্যানিশ, ফরাসি, জার্মান, ইতালীয়, পর্তুগিজ, পোলিশ, ডাচ, রুশ ও ইউক্রেনীয় রয়েছে।';

  @override
  String get onDeviceModelSenseVoiceBody => 'চীনা, ক্যান্টনিজ, জাপানি, কোরিয়ান ও ইংরেজি।';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'প্রায় ১০০টি ভাষা। অন্য মডেলগুলো আপনার ভাষা সমর্থন না করলে এটি ব্যবহার করুন।';

  @override
  String get onDeviceModelWhisperBaseBody => 'প্রায় ১০০টি ভাষা। আকারে ছোট ও দ্রুত, তবে কম নির্ভুল।';

  @override
  String get onDeviceModelLowMemory =>
      'এই ফোনে ৬ GB-এর কম মেমরি আছে, তাই বড় মডেলগুলোর বদলে Whisper base ব্যবহার করা হয়।';

  @override
  String get onDeviceModelSwitchTitle => 'কথা শনাক্তকরণের মডেল বদলাবেন?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'বর্তমান মডেলটি এই ফোন থেকে মুছে যাবে এবং $model ($size) ডাউনলোড হবে।';
  }

  @override
  String get onDeviceModelSwitch => 'বদলান';

  @override
  String get firmwareBatteryNeedsCharger => 'আপডেট করার জন্য Omi-কে চার্জারে রাখুন। ব্যাটারির রিডিং পুরোনো হতে পারে।';

  @override
  String get pairingDeviceStillConnecting => 'সংযোগ এখনও চলছে · এটি ফোনের পাশে রাখুন';

  @override
  String get pairingDeviceTapToRetry => 'আবার চেষ্টা করতে ট্যাপ করুন';

  @override
  String get pairingStopConnecting => 'সংযোগ বন্ধ করুন';

  @override
  String pairingNotNearbyCount(int count) {
    return 'কাছাকাছি নেই ($count)';
  }

  @override
  String get recapRecordedTitle => 'রেকর্ডিং';

  @override
  String get recapRecordedExplainer => 'এই রিক্যাপের কথোপকথনগুলিতে রেকর্ড করা কথা।';

  @override
  String get recapScreenTimeTitle => 'স্ক্রিন টাইম';

  @override
  String get recapScreenTimeExplainer => 'Mac-এর জন্য Omi থেকে। 5 মিনিটের বেশি বিরতি গণনা করা হয় না।';

  @override
  String get recapNoMemories => 'এই রিক্যাপে কোনো নতুন স্মৃতি নেই।';

  @override
  String get recapNoTasks => 'এই রিক্যাপে কোনো নতুন কাজ নেই।';

  @override
  String get newOwnerOfferTitle => 'যাওয়ার আগে';

  @override
  String get newOwnerOfferSubtitle => 'নতুন মালিকদের জন্য এককালীন দামে Omi Pro-র প্রথম বছর নিন।';

  @override
  String get newOwnerOfferPeriod => 'প্রথম বছরের জন্য';

  @override
  String newOwnerOfferThen(String regular) {
    return 'তারপর $regular/বছর। যেকোনো সময় বাতিল করুন।';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'অফার শেষ হবে $date';
  }

  @override
  String get newOwnerOfferCta => 'অফারটি নিন';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'আজ $price চার্জ করা হবে। সেটিংস > পরিকল্পনা এবং ব্যবহার থেকে বাতিল না করলে $regular/বছর দামে নবায়ন হবে।';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Pro-র প্রথম বছর $price-এ, $date পর্যন্ত';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'নতুন মালিকের দামের শেষ দিন';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return '$price-এ Pro-র প্রথম বছরের অফার শেষ হবে $date';
  }

  @override
  String get connectAgentAdd => 'একটি এজেন্ট যোগ করুন';

  @override
  String get connectAgentAddTitle => 'একটি এজেন্ট যোগ করুন';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, আমার সহকারী…';

  @override
  String get connectAgentAddNameEmpty => 'এজেন্টের জন্য একটি নাম লিখুন।';

  @override
  String connectAgentAddNameTooLong(int max) {
    return '$max অক্ষর বা তার কম ব্যবহার করুন।';
  }

  @override
  String get connectAgentAddNameReserved => '“(Omi app)” ছাড়া অন্য নাম ব্যবহার করুন।';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'আপনি ইতিমধ্যে $name নামের একটি এজেন্ট সংযোগ করেছেন। পরিবর্তে তালিকা থেকে সেটি খুলুন।';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'কী কপি হয়েছে। শুধু আপনার এজেন্টের সিক্রেট ভল্টে পেস্ট করুন, তারপর ক্লিপবোর্ড পরিষ্কার করুন।';

  @override
  String get connectAgentCopyKeyQuestion => 'সরাসরি কী কপি করবেন?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'এই কী যার হাতে থাকবে, সে আপনি এটি বাতিল না করা পর্যন্ত আপনার Omi স্মৃতি ও কথোপকথন পড়তে পারবে। শুধু $name-এর সিক্রেট ভল্টে পেস্ট করুন, কখনোই চ্যাটে নয়।';
  }

  @override
  String get connectAgentCopyKey => 'কী কপি করুন';

  @override
  String get connectAgentKeyWhat => 'কী';

  @override
  String disconnectAgentQuestion(String name) {
    return '$name বিচ্ছিন্ন করবেন?';
  }

  @override
  String get connectMuseStepPrompt => 'প্রম্পটটি Muse-এ পেস্ট করুন';

  @override
  String get connectMuseStepClientId => 'Omi-এর ক্লায়েন্ট আইডি লিখুন';

  @override
  String get connectMuseStepApprove => 'লিঙ্কটি খুলুন এবং Omi-তে সাইন ইন করুন';

  @override
  String get connectMuseCopyClientId => 'ক্লায়েন্ট আইডি কপি করুন';

  @override
  String get connectMuseClientIdWhat => 'ক্লায়েন্ট আইডি';

  @override
  String get homeAgentCardTitle => 'যে AI টুলগুলো আপনি ইতিমধ্যে ব্যবহার করছেন সেগুলো Omi-এর সাথে সংযোগ করুন';

  @override
  String get onboardingAiToolsTitle => 'আপনি কোন AI ব্যবহার করেন?';

  @override
  String get onboardingAiToolsOther => 'অন্যান্য';

  @override
  String get moreAgents => 'আরও এজেন্ট';

  @override
  String get moreApps => 'আরও অ্যাপ';

  @override
  String get connectAgentAgents => 'এজেন্টসমূহ';

  @override
  String get connectAgentWaitingToConnect => 'সংযোগের অপেক্ষায়';

  @override
  String get connectAgentLinkOnce => 'লিংকটি একবার কাজ করে এবং ১ ঘণ্টা পর মেয়াদ শেষ হয়।';

  @override
  String get connectAgentNewLinkShort => 'নতুন লিংক';

  @override
  String get onboardingAiToolsNone => 'আমি কোনো AI টুল ব্যবহার করি না';

  @override
  String get onboardingAiToolsPick => 'Omi-এর সাথে সংযোগ করতে একটি বেছে নিন।';

  @override
  String get deviceLinkNotConnected => 'সংযুক্ত নয়';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return '$time থেকে সংযুক্ত নয়';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device কাছাকাছি নেই';
  }

  @override
  String get deviceLinkNotNearbyHint => 'এটি কাছে আনুন অথবা চার্জ আছে কিনা পরীক্ষা করুন';

  @override
  String get yourDaysTitle => 'আপনার দিনগুলি';

  @override
  String get yourDaysPreviousWeek => 'পূর্ববর্তী সপ্তাহ';

  @override
  String get yourDaysNextWeek => 'পরবর্তী সপ্তাহ';

  @override
  String get yourDaysPreviousMonth => 'পূর্ববর্তী মাস';

  @override
  String get yourDaysNextMonth => 'পরবর্তী মাস';

  @override
  String get yourDaysLoadFailed => 'আপনার দিনগুলি লোড করা যায়নি';

  @override
  String get yourDaysCountsPartial => 'এই গণনাগুলিতে কিছু কথোপকথন অনুপস্থিত থাকতে পারে';

  @override
  String get yourDaysAskAboutWeek => 'এই সপ্তাহ সম্পর্কে জিজ্ঞাসা করুন';

  @override
  String get yourDaysTodaySoFar => 'আজ এ পর্যন্ত';

  @override
  String yourDaysRecapTonight(String time) {
    return 'রিক্যাপ আজ রাত $time';
  }

  @override
  String get yourDaysNoRecapYet => 'এখনও রিক্যাপ নেই';

  @override
  String get yourDaysWriteRecap => 'রিক্যাপ লিখুন';

  @override
  String get yourDaysWriting => 'লেখা হচ্ছে…';

  @override
  String get yourDaysNothingRecorded => 'কিছু রেকর্ড করা হয়নি';

  @override
  String get yourDaysLight => 'কম';

  @override
  String get yourDaysBusy => 'বেশি';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count দিন',
      one: '১ দিন',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'এই দিনগুলির সারসংক্ষেপ করুন';

  @override
  String get yourDaysAsk => 'সেগুলি সম্পর্কে জিজ্ঞাসা করুন';

  @override
  String get yourDaysSeeConversations => 'কথোপকথন দেখুন';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'আমার দিনগুলি ($range) সারসংক্ষেপ করো: কী ঘটেছিল, কী সিদ্ধান্ত নিয়েছি, এবং কী এখনও বাকি আছে।';
  }

  @override
  String get activityLogTitle => 'কার্যকলাপ লগ';

  @override
  String get activityLogChangesTitle => 'Omi-র করা পরিবর্তন';

  @override
  String get activityLogHistoryTitle => 'প্রক্রিয়াকরণের ইতিহাস';

  @override
  String get activityLogHistoryEmpty => 'দেখানোর কিছু নেই';

  @override
  String get activityLogAllChanges => 'সব পরিবর্তন';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count জন মানুষ গোছানো হয়েছে',
      one: '১ জন মানুষ গোছানো হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি স্মৃতি আপডেট করা হয়েছে',
      one: '১টি স্মৃতি আপডেট করা হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কাজ আপডেট করা হয়েছে',
      one: '১টি কাজ আপডেট করা হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি বানান সংশোধন করা হয়েছে',
      one: '১টি বানান সংশোধন করা হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি কথোপকথন আপডেট করা হয়েছে',
      one: '১টি কথোপকথন আপডেট করা হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি পরিবর্তন করা হয়েছে',
      one: '১টি পরিবর্তন করা হয়েছে',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'রেকর্ডিং · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream $count জনকে গুছিয়েছে',
      one: 'Dream ১ জনকে গুছিয়েছে',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream $countটি পরিবর্তন করেছে',
      one: 'Dream ১টি পরিবর্তন করেছে',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং শুধু এই ফোনে',
      one: '১টি রেকর্ডিং শুধু এই ফোনে',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return '$date-এর আগে পাঠান';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'আবার চেষ্টা করতে ট্যাপ করুন';

  @override
  String get phoneOnlyRecordingPaused => 'রেকর্ডিং বিরত করা হয়েছে';

  @override
  String get phoneOnlySheetTitle => 'শুধু এই ফোনে';

  @override
  String get phoneOnlySheetBody => 'Omi 60 দিন পর্যন্ত পুরোনো অডিও ট্রান্সক্রাইব করতে পারে।';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count দিন বাকি',
      one: '১ দিন বাকি',
      zero: 'শেষ দিন',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'সব ট্রান্সক্রাইব করুন';

  @override
  String get phoneOnlyTranscribeBoth => 'দুটোই ট্রান্সক্রাইব করুন';

  @override
  String get phoneOnlyRemindLater => '৩ দিন পরে মনে করিয়ে দিন';

  @override
  String get phoneOnlySaveAudio => 'অডিও সংরক্ষণ করুন';

  @override
  String get phoneOnlySaveAll => 'সব সংরক্ষণ করুন';

  @override
  String get phoneOnlySaveFailed => 'অডিও সংরক্ষণ করতে ব্যর্থ।';

  @override
  String get phoneOnlyTooOld => 'ট্রান্সক্রাইব করার জন্য খুব পুরনো';

  @override
  String get yourDaysAskWeekDraft => 'এই সপ্তাহের সারসংক্ষেপ করুন';

  @override
  String get yourDaysAskDaysDraft => 'এই দিনগুলির সারসংক্ষেপ করুন';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+আরও $countটি',
      one: '+আরও ১টি',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'আপনার AI এজেন্টগুলোর সঙ্গে Omi যুক্ত করুন';

  @override
  String get onboardingAiToolsMemoryTitle => 'আপনার এআইকে স্মৃতি দিন';

  @override
  String get onboardingAgentExample1 => 'প্রিয়া বৃহস্পতিবারের মধ্যে হালভারসেনের বিল চেয়েছেন। খসড়া বানাব?';

  @override
  String get onboardingAgentExample2 => 'মার্কাস মঙ্গলবার ১০টায় দাম নিয়ে কথা বলতে চান। আমন্ত্রণ পাঠাব?';

  @override
  String get onboardingAgentExample3 => 'ডানা বললেন, শুরুর ধাপ ঠিক হলেই নবায়ন হবে। উত্তরের খসড়া বানাব?';

  @override
  String get onboardingAgentExample4 => 'লেনা বললেন, দলের আয়োজন অ্যাশভিলে সরেছে। হোটেল বুকিং বদলাব?';

  @override
  String get onboardingAgentExample5 => 'অ্যাকমির কলের আগে জুনের নিরাপত্তা প্রশ্নপত্র চাই। পূরণ শুরু করব?';

  @override
  String get onboardingAgentExample6 => 'ইনেস বললেন, বোর্ড আয় নয়, কত গ্রাহক চলে গেছেন তা জানতে চায়। হিসাবটা বদলাব?';

  @override
  String get onboardingAgentExample7 => 'টম আপনাদের দুজনের মিটিং বুধবারে সরিয়ে আগেই রোডম্যাপের খসড়া চেয়েছেন।';

  @override
  String get onboardingAgentExample8 => 'কেনজি ১৪ তারিখের মধ্যে সাক্ষাৎকারের জন্য পাঁচজন চান। তালিকা ছোট করব?';

  @override
  String get onboardingAgentExample9 => 'কলের পর পাইলটের দাম নিয়ে বেনকে উত্তর দেবেন বলেছিলেন। খসড়া বানাব?';

  @override
  String get onboardingAgentExample10 => 'সোমবারের পর্যালোচনার আগে রোজার দলের লিখিত মাইগ্রেশন পরিকল্পনা চাই।';

  @override
  String get onboardingAgentExample11 => 'শনিবার মিয়ার জন্মদিন। ও নীল জ্যাকেটের কথা বলেছিল। খুঁজে দেখব?';

  @override
  String get onboardingAgentExample12 => 'দাদির ৯০ হবে জুনে। ওই সপ্তাহে তাঁকে ফোন করার কথা মনে করিয়ে দেব?';

  @override
  String get onboardingAgentExample13 => 'জোনাহ জন্মদিনে লাল রোবট বানানোর কিট চায়। খুঁজে দেখব?';

  @override
  String get onboardingAgentExample14 => 'বৃহস্পতিবার সন্ধ্যা ৬টায় কেইকোর পরিবেশনা। আপনার কলটা সরাব?';

  @override
  String get onboardingAgentExample15 => 'রবির বোন শুক্রবার আসছেন। চারজনের রাতের খাবারের আইডিয়া দেব?';

  @override
  String get onboardingAgentExample16 => 'আপনাদের বার্ষিকী ১৪ তারিখে। বলেছিলেন, মারেন একটা রেকর্ড প্লেয়ার চান।';

  @override
  String get onboardingAgentExample17 => 'হানা আপনার সাওয়ারডো স্টার্টারের রেসিপি চেয়েছেন। পাঠাব?';

  @override
  String get onboardingAgentExample18 => 'এপ্রিলে আপনার মায়ের ৬০ হবে। কিয়োটো ভ্রমণের পরিকল্পনা শুরু করব?';

  @override
  String get onboardingAgentExample19 => 'নূরকে ঈদের ছবি দেবেন বলেছিলেন। এখনই পাঠাব?';

  @override
  String get onboardingAgentExample20 => 'দেব শুক্রবার ৯:৪০-এ নামবে। ওকে আনতে যাবেন বলেছিলেন। ক্যালেন্ডারে রাখব?';

  @override
  String get onboardingAgentExample21 => 'মঙ্গলবার সকাল ৮টা থেকে ১২টার মধ্যে মিস্ত্রি আসবেন। সময়টা ফাঁকা রাখব?';

  @override
  String get onboardingAgentExample22 => 'মেকানিক বললেন, মার্চের মধ্যে ব্রেক সারাতে হবে, খরচ \$৬৪০। মনে করিয়ে দেব?';

  @override
  String get onboardingAgentExample23 => 'মিস ওকাফর বললেন, স্কুলের ভ্রমণের ফর্ম সোমবারের মধ্যে দিতে হবে। মনে করাব?';

  @override
  String get onboardingAgentExample24 => 'বাড়িওয়ালা বললেন, ১ ফেব্রুয়ারি থেকে ভাড়া \$১,৮৫০। নোটিশের তারিখ দেখব?';

  @override
  String get onboardingAgentExample25 => 'বলেছিলেন, ডিম আর ওটের দুধ ফুরিয়েছে। দুটোই তালিকায় যোগ করব?';

  @override
  String get onboardingAgentExample26 => 'কর্মী বললেন, মে মাসে আপনার পাসপোর্টের মেয়াদ শেষ। নবায়ন শুরু করব?';

  @override
  String get onboardingAgentExample27 => 'পিয়ানো ক্লাস এখন বৃহস্পতিবার ৪:১৫-এ। মায়াকে আনার সময় বদলাব?';

  @override
  String get onboardingAgentExample28 => 'পশুচিকিৎসক বললেন, বিস্কিটের টিকা ৩ মার্চ। সময় ঠিক করব?';

  @override
  String get onboardingAgentExample29 => 'শুক্রবার অনুমতির অফিস ৪টায় বন্ধ হয়। বৃহস্পতিবার যাবেন?';

  @override
  String get onboardingAgentExample30 => 'হিসাবরক্ষক ৩১ জানুয়ারির মধ্যে রসিদ চেয়েছেন। ফোল্ডার বানাব?';

  @override
  String get onboardingAgentExample31 => 'পর্তুগিজ শিখতে চেয়েছিলেন। রোজ ১০ মিনিট রাখব?';

  @override
  String get onboardingAgentExample32 => 'বলেছিলেন, ৫ম অ্যাভিনিউর রামেন শহরের সেরা। জায়গাটা সেভ করেছি।';

  @override
  String get onboardingAgentExample33 => 'এই সপ্তাহে তিনবার ম্যারাথনের কথা বলেছেন। অনুশীলনের পরিকল্পনা করব?';

  @override
  String get onboardingAgentExample34 => 'তিনজনই কিয়োটো নিয়ে একই বই বলেছেন। পড়ার তালিকায় যোগ করেছি।';

  @override
  String get onboardingAgentExample35 => 'বাবাকে আবার ফোন করবেন বলেছিলেন। রবিবার ২০ মিনিট রাখব?';

  @override
  String get onboardingAgentExample36 => 'ফেরার পথে বলা আইডিয়াটা সেভ করেছি: লবিতে ছোট একটা লাইব্রেরি।';

  @override
  String get onboardingAgentExample37 => 'বৃহস্পতিবার মায়াকে চাকরির কথা জিজ্ঞেস করবেন। প্রস্তুতির নোট বানাব?';

  @override
  String get onboardingAgentExample38 => 'লেকচারের সারাংশে তিনটি মূল কথা আর আপনার প্রশ্ন আছে। দেখাব?';

  @override
  String get onboardingAgentExample39 => 'খাওয়ার সময় বলেছিলেন, লিসবন ভ্রমণ ২০১৮-তে নয়, ২০১৯-এ। যাচাই করব?';

  @override
  String get onboardingAgentExample40 => 'হাঁটার সময় জেনকে রেসিপি পাঠাবেন বলেছিলেন। এখনই পাঠাব?';

  @override
  String get onboardingAgentExample41 => 'আপনার মেয়ে চাঁদ নিয়ে তিনবার জানতে চেয়েছে। ওর জন্য সহজ উত্তর বানাব?';

  @override
  String get onboardingAgentExample42 => 'ঠিকাদারকে “ভ্যানওয়ালা লোকটা” বলেছিলেন। তাঁর নম্বর দেব?';

  @override
  String get onboardingAgentExample43 => 'করিডরে বলেছিলেন, “বৃহস্পতিবার বাজেটটা আবার দেখি।” ক্যালেন্ডারে রাখব?';

  @override
  String get onboardingAgentExample44 => 'শনিবার ৫ কিমি দৌড়াবেন বলেছিলেন। এখনও যাবেন? ৬:৩০-এ মনে করিয়ে দেব?';

  @override
  String get onboardingAgentExample45 => 'আনাকে বলেছিলেন, বার্লিন যাওয়া হচ্ছে না। হোটেলের অস্থায়ী বুকিং ছেড়ে দেব?';

  @override
  String get onboardingAgentExample46 => 'বলেছিলেন, থাই রেস্তোরাঁ ১০টায় বন্ধ হয়। এখন ৯:৪০। আগেই ফোন করব?';

  @override
  String get onboardingAgentExample47 => 'বলেছিলেন, বেসিল গাছটা নেতিয়ে পড়ছে। পানি দেওয়ার কথা মনে করিয়ে দেব?';

  @override
  String get homeListeningHintMessage => 'স্বাভাবিকভাবে কথা বলুন। আপনি শেষ করার কয়েক মিনিট পরে একটি সারাংশ দেখা যাবে।';

  @override
  String get homeSampleConversationTitle => 'Omi-এর সঙ্গে আপনার প্রথম দিন';

  @override
  String get homeSampleConversationLabel => 'নমুনা';

  @override
  String get homeSampleConversationSummary =>
      'ডেন্টাল অফিসকে আপনার বৃহস্পতিবারের দাঁত পরিষ্কারের সময় বদলাতে হবে। তারা শুক্রবার ১০টার সময় দিয়েছে, বুধবারের মধ্যে ফোন করলে সেটা রেখে দেবে।';

  @override
  String get homeSampleConversationTask => 'শুক্রবার ১০টা নিশ্চিত করতে বুধবারের মধ্যে ডেন্টাল অফিসে ফোন করুন';

  @override
  String get homeSampleConversationLine1 =>
      'হ্যালো, ডেন্টাল অফিস থেকে বলছি। আপনার বৃহস্পতিবারের দাঁত পরিষ্কারের সময় বদলাতে হবে।';

  @override
  String get homeSampleConversationLine2 => 'শুক্রবার হতে পারে। আমি দেখে আপনাকে ফোন করছি।';

  @override
  String get homeSampleConversationLine3 => 'ঠিক আছে। শুক্রবার ১০টা খালি আছে। বুধবারের মধ্যে ফোন করলে আমরা রেখে দেব।';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'প্রস্তুত হচ্ছে $doneString/$totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'সংরক্ষিত: $savedString/$totalStringটি ফাইল। পড়া যায়নি: $failedStringটি।';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'যথেষ্ট খালি জায়গা নেই। এই অডিও সংরক্ষণ করতে প্রায় $gigabytesString GB খালি জায়গা লাগবে।';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং আপনার অ্যাকাউন্টের সঙ্গে মেলানো যাচ্ছে না',
      one: '1টি রেকর্ডিং আপনার অ্যাকাউন্টের সঙ্গে মেলানো যাচ্ছে না',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'এগুলো এই ফোনে ব্যবহৃত অন্য কোনো অ্যাকাউন্টের হতে পারে।',
      one: 'এটি এই ফোনে ব্যবহৃত অন্য কোনো অ্যাকাউন্টের হতে পারে।',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'সব ডাউনলোড করুন';

  @override
  String get captureCheckSttKey => 'API কী পরীক্ষা করুন';

  @override
  String get captureSttAudioRefused => 'কিছু অডিও প্রতিলিপি হয়নি';

  @override
  String get capturePhoneWarm => 'ফোন গরম, বিরতি';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'আরও $days দিন বিনামূল্যে নিন। আপনার ট্রায়াল এখন $date পর্যন্ত চলবে।';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'আরও $days দিন বিনামূল্যে নিন';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'হয়ে গেছে। আপনার বিনামূল্যের ট্রায়াল এখন $date পর্যন্ত চলবে।';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return 'প্রথম বছরে $price/মাস';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return 'পরের বছরে $price/মাস';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'বছরে একবার বিল: $amount ($date তারিখে), তারপর বছরে $renewal। আজ কোনো টাকা কাটা হবে না।';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'আপনার প্ল্যান বার্ষিকে বদলে যাবে। বছরে একবার বিল: $amount ($date তারিখে), তারপর বছরে $renewal। আজ কোনো টাকা কাটা হবে না।';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return '$price/মাসে থাকুন';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'হয়ে গেছে। $amount কাটা হবে $date তারিখে।';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount বিল হবে $date তারিখে';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'অর্থাৎ বছরজুড়ে $price/মাস, তারপর বছরে $renewal। আজ কোনো টাকা কাটা হবে না।';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'আপনার প্ল্যান বার্ষিকে বদলে যাবে। অর্থাৎ বছরজুড়ে $price/মাস, তারপর বছরে $renewal। আজ কোনো টাকা কাটা হবে না।';
  }

  @override
  String get cancelOfferConfirmKeep => 'আমার প্ল্যান রাখুন';

  @override
  String get cancelTrialTitle30 => '৩০ দিন নিন, বিনামূল্যে';

  @override
  String get cancelTrialTitle45 => 'আরও ১৫ দিন নিন, বিনামূল্যে';

  @override
  String get cancelTrialSub30 => 'এক সপ্তাহ দ্রুত কেটে যায়। পুরো মাসটা আমাদের পক্ষ থেকে।';

  @override
  String get cancelTrialSub45 => 'এখনও নিশ্চিত নন? সময় নিন, এটা আমাদের পক্ষ থেকে।';

  @override
  String get cancelTrialBadge => 'একবারের অফার';

  @override
  String get cancelTrialWas7 => '৭ দিন';

  @override
  String get cancelTrialWas30 => '৩০ দিন';

  @override
  String get cancelTrialFree30 => '৩০ দিন\nবিনামূল্যে';

  @override
  String get cancelTrialFree45 => '৪৫ দিন\nবিনামূল্যে';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => 'আজ \$0';

  @override
  String get cancelTrialTodayBody => 'Pro-এর সবকিছু চালু থাকবে।';

  @override
  String get cancelTrialReminder => 'কোনো চমক নেই';

  @override
  String get cancelTrialReminderBody => 'শেষ হওয়ার ৩ দিন আগে আমরা মনে করিয়ে দেব।';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return '$date পর্যন্ত বিনামূল্যে, তারপর বছরে $price। তার আগে যেকোনো সময় বাতিল করুন।';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return '$date পর্যন্ত বিনামূল্যে, তারপর মাসে $price। তার আগে যেকোনো সময় বাতিল করুন।';
  }

  @override
  String get cancelTrialAccept30 => '৩০ দিন বিনামূল্যে নিন';

  @override
  String get cancelTrialAccept45 => 'আরও ১৫ দিন বিনামূল্যে নিন';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'পরের মাস মাত্র $price-এ';
  }

  @override
  String get cancelPaidTitleYear => 'পরের বছরের অর্ধেক খরচ আমাদের';

  @override
  String get cancelPaidSubtitle => 'Omi Pro-এর সঙ্গে থাকুন আর সব সুবিধা আগের মতোই পান।';

  @override
  String cancelPaidAcceptMonth(String price) {
    return '$price-এ এক মাস নিন';
  }

  @override
  String get cancelPaidAcceptYear => '৬ মাস বিনামূল্যে নিন';

  @override
  String get cancelPaidFreeYear => '৬ মাস\nবিনামূল্যে';

  @override
  String get cancelPaidUnitYear => 'পরের বছরের সাবস্ক্রিপশনে';

  @override
  String get cancelPaidUnitMonth => 'পুরো এক মাস Omi Pro ব্যবহারের জন্য';

  @override
  String cancelPaidTodayYear(String date) {
    return '$date পর্যন্ত আপনার সাবস্ক্রিপশন চালু থাকবে।';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return '$price-এর মাসটি শুরু হবে $date থেকে।';
  }

  @override
  String get cancelPaidFact => 'সব সুবিধাই চালু থাকবে';

  @override
  String get cancelPaidFactBody => 'Omi Pro-এর সব সুবিধা রাখুন।';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price কাটা হবে $date তারিখে, এরপর মাসে $renewal করে $renewalDate থেকে। যেকোনো সময় বাতিল করতে পারবেন।';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return 'এক বছরের জন্য $price কাটা হবে $date তারিখে, এরপর বছরে $renewal করে $renewalDate থেকে। যেকোনো সময় বাতিল করতে পারবেন।';
  }

  @override
  String get deviceCalendarTitle => 'ডিভাইস ক্যালেন্ডার';

  @override
  String get deviceCalendarConnectBody => 'মিটিং নোট এবং চ্যাটের জন্য এই ডিভাইস থেকে ক্যালেন্ডার সিঙ্ক করুন।';

  @override
  String get deviceCalendarAccessOff => 'ক্যালেন্ডার অ্যাক্সেস বন্ধ আছে। সেটিংসে এটি চালু করুন।';

  @override
  String get deviceCalendarNoCalendars => 'এই ডিভাইসে কোনো ক্যালেন্ডার নেই।';

  @override
  String get deviceCalendarOnThisDevice => 'এই ডিভাইসে';

  @override
  String get deviceCalendarSynced => 'ক্যালেন্ডার সিঙ্ক হয়েছে';

  @override
  String get paywallTrialMonthlyNoTrial => 'কোনো ফ্রি ট্রায়াল নেই';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, আজই চার্জ হবে';
  }

  @override
  String get paywallPlanHeadline => 'Omi Pro-তে আপনি যা পাবেন।';

  @override
  String get syncWaitingAutoRetry =>
      'আপনার অডিও এই ফোনে সংরক্ষিত আছে। Omi এটি স্বয়ংক্রিয়ভাবে আপলোড করার চেষ্টা চালিয়ে যাবে।';

  @override
  String get syncBackupChecking => 'Omi যাচাই করছে সার্ভার লাইভে রেকর্ড করা সমস্ত অডিও পেয়েছে কিনা।';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'এটি এই রেকর্ডিংয়ের মোট $countটি অডিও ফাইল মুছে ফেলবে।';
  }

  @override
  String syncPhonePending(String duration) {
    return 'এই ফোনে নিশ্চিতকৃত ট্রান্সক্রিপশন ছাড়া $duration';
  }

  @override
  String get syncReviewRecordings => 'রেকর্ডিং পর্যালোচনা করুন';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'এই ফোন থেকে $duration রেকর্ডিং ট্রান্সক্রিপশনের জন্য Omi-তে পাঠাবেন? এতে ক্লাউড মিনিট ব্যবহৃত হবে।';
  }

  @override
  String get syncSendToCloud => 'ক্লাউডে পাঠান';

  @override
  String get syncKeepOnPhone => 'ফোনে রাখুন';

  @override
  String get syncPhoneReviewFailed =>
      'এই রেকর্ডিংগুলি এখন ক্লাউড ট্রান্সক্রিপশনের জন্য উপলব্ধ নয়। অনুগ্রহ করে পরে আবার চেষ্টা করুন।';

  @override
  String get checkingRecording => 'রেকর্ডিং যাচাই করা হচ্ছে…';

  @override
  String get noFailedRecordings => 'কোনো ব্যর্থ রেকর্ডিং নেই';

  @override
  String get reprocessShort => 'পুনরায় প্রক্রিয়া করুন';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি উৎস',
      one: '1টি উৎস',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'প্রজেক্ট';

  @override
  String get taskProjectUnknown => 'প্রজেক্ট অনুপলব্ধ';

  @override
  String get taskProjectNew => 'নতুন প্রজেক্ট';

  @override
  String get taskProjectRename => 'প্রজেক্টের নাম পরিবর্তন করুন';

  @override
  String get taskProjectArchive => 'প্রজেক্ট আর্কাইভ করুন';

  @override
  String get taskProjectRestore => 'প্রজেক্ট পুনরুদ্ধার করুন';

  @override
  String get taskProjectAnchor => 'এই প্রজেক্ট শুরু করতে অ্যাসাইন করা হয়নি এমন একটি কাজ বেছে নিন।';

  @override
  String get taskProjectName => 'প্রজেক্টের নাম';

  @override
  String get taskProjectMove => 'প্রজেক্টে সরান';

  @override
  String get taskProjectError => 'প্রজেক্ট আপডেট করা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get taskProjectLoadError => 'প্রজেক্টগুলি লোড করা যায়নি।';

  @override
  String get taskProjectPartial => 'কিছু কাজ সরানো যায়নি। প্রজেক্ট এবং কাজগুলির লক্ষ্য একই কিনা দেখে নিন।';

  @override
  String get taskProjectArchived => 'আর্কাইভ করা হয়েছে';

  @override
  String get taskProjectMismatch => 'একই লক্ষ্যের একটি খোলা প্রজেক্ট বেছে নিন।';

  @override
  String taskProjectAuto(String name) {
    return '$name-এ যোগ করা হয়েছে';
  }

  @override
  String get taskProjectCreateFailed => 'নতুন প্রজেক্ট তৈরি করা যায়নি। এই কাজের ইতিমধ্যে একটি প্রজেক্ট থাকতে পারে।';

  @override
  String get projectCreateAction => 'প্রজেক্ট তৈরি করুন';

  @override
  String get projectFirstTask => 'প্রথম কাজ';

  @override
  String get projectChooseTask => 'বিদ্যমান কাজ বেছে নিন';

  @override
  String get projectNoProjects => 'এখনও কোনো প্রজেক্ট নেই';

  @override
  String get projectEmptyHint => 'সম্পর্কিত কাজগুলো একটি প্রজেক্টে গোষ্ঠীভুক্ত করুন যাতে সেগুলো একসাথে থাকে।';

  @override
  String get projectAlreadyExists => 'এই নামে একটি প্রজেক্ট ইতিমধ্যে রয়েছে।';

  @override
  String get projectArchivedHint => 'কাজ যোগ করার আগে এই প্রজেক্টটি পুনরুদ্ধার করুন।';

  @override
  String get projectSavedTaskRetry => 'কাজ সংরক্ষিত হয়েছে। প্রজেক্ট তৈরি শেষ করতে আবার চেষ্টা করুন।';

  @override
  String get projectUseTask => 'এই কাজটি ব্যবহার করুন';

  @override
  String get projectChooseTitle => 'একটি কাজ বেছে নিন';

  @override
  String get projectCreatedFeedback => 'প্রজেক্ট তৈরি হয়েছে';

  @override
  String get taskProjectPickerTitle => 'প্রজেক্ট';

  @override
  String get syncDetailsWaitingToUpload => 'আপলোডের অপেক্ষায়';

  @override
  String get syncDetailsOnDeviceOnly => 'শুধু ডিভাইসে';

  @override
  String get dreamReportExplainer =>
      'Dream আপনার অ্যাকাউন্ট ব্যাকগ্রাউন্ডে গুছিয়ে রাখে। এটি আপনার কথোপকথনের ভুল বানান ও ভুল শোনা নাম ঠিক করে, ডুপ্লিকেটগুলি একত্রিত করে এবং আপনি যা নিয়ে কথা বলেন তা স্মৃতি ও প্রস্তাবিত কাজে রূপান্তরিত করে।';

  @override
  String get dreamReportPassExplainer =>
      'প্রতিটি রান হলো একটি পাস: গত পাসের পর থেকে আপনার অ্যাকাউন্টে কী পরিবর্তন হয়েছে তার একটি পরীক্ষা। Dream-এর করা যেকোনো পরিবর্তন আপনি ‘সাম্প্রতিক পরিবর্তন’-এ পূর্বাবস্থায় ফিরিয়ে আনতে পারেন।';

  @override
  String get googleTasksDueDateOnly =>
      'আপনার কাজগুলি আপনার Google Tasks অ্যাকাউন্টে সিঙ্ক হয়। Google Tasks শুধু শেষ তারিখ রাখে, সময় রাখে না, তাই Omi-র নিজস্ব রিমাইন্ডার আপনার সেট করা সময়েই আপনাকে মনে করিয়ে দেবে।';

  @override
  String get phoneRecordingsPickerTitle => 'ডিভাইসে থাকা রেকর্ডিং';

  @override
  String get phoneRecordingsPickerHint =>
      'ক্লাউডে ট্রান্সক্রাইব করার জন্য রেকর্ডিং বেছে নিন। আপনি নিশ্চিত না করা পর্যন্ত কিছুই পাঠানো হবে না।';

  @override
  String get phoneRecordingsSearch => 'দিন বা সময় দিয়ে খুঁজুন';

  @override
  String get phoneRecordingFromOmi => 'Omi থেকে';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং নির্বাচিত',
      one: '১টি রেকর্ডিং নির্বাচিত',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'ক্লাউডে $duration পাঠান';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং ক্লাউডে পাঠাবেন?',
      one: '১টি রেকর্ডিং ক্লাউডে পাঠাবেন?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'সংরক্ষিত কথোপকথনের ব্যাকআপ';

  @override
  String get storageSavedBackupsSubtitle =>
      'আপনার কথোপকথনগুলো ইতিমধ্যেই সংরক্ষিত আছে। এই ফোন কপিগুলো মুছে ফেললে স্টোরেজ খালি হবে, কিন্তু ডিভাইসে ট্রান্সক্রিপশন যেসব ছোট বিরতি মিস করেছে সেগুলো আর উদ্ধার করা যাবে না।';

  @override
  String get storageDeleteBackups => 'এই ফোন থেকে ব্যাকআপ মুছুন';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return '$duration সময়ের কথোপকথন ব্যাকআপ মুছে ফেলুন?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'আপনার সংরক্ষিত কথোপকথনগুলো থেকে যাবে। এই কপিগুলো মুছে ফেলার পর ডিভাইসে ট্রান্সক্রিপশন যেসব ছোট বিরতি মিস করেছে সেগুলো আর উদ্ধার করা যাবে না। মুছে ফেলার সময় সিঙ্কিং সাময়িকভাবে থেমে যায়।';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'এছাড়াও $duration সময়ের সংরক্ষিত কথোপকথন ব্যাকআপ মুছে ফেলা হবে। ডিভাইসে ট্রান্সক্রিপশন যেসব ছোট বিরতি মিস করেছে সেগুলো পরে আর উদ্ধার করা যাবে না।';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'সংযোগের ইতিহাস উপলব্ধ নয়';

  @override
  String get beeAudioKeyTitle => 'Bee অডিও কী';

  @override
  String get beeAudioKeyIntro =>
      'Bee ফার্মওয়্যার 0.6.1 ও পরবর্তী সংস্করণ অডিও এনক্রিপ্ট করে। Omi আপনার ব্রেসলেটের কী দিয়ে এই ফোনেই তা ডিক্রিপ্ট করে। যে ব্রেসলেটে আগে থেকেই একটি কী আছে সেটি নতুন কী গ্রহণ করে না, তাই Omi-এর সেই কী দরকার যা ব্রেসলেটটি ইতিমধ্যে ব্যবহার করছে। আপনার Bee লগইন দিয়ে এটি আনুন, অথবা আপনার কাছে থাকলে পেস্ট করুন। কী শুধু একবার আনতে হয়, এরপর সেটি আবার ব্যবহার করা হয়।';

  @override
  String get beeAudioKeyStoredNone => 'এই ব্রেসলেটের জন্য কোনো কী সংরক্ষিত নেই';

  @override
  String get beeAudioKeyStoredToken => 'সংরক্ষিত: সম্পূর্ণ Bee কী টোকেন';

  @override
  String get beeAudioKeyStoredBareKey => 'সংরক্ষিত: 16-বাইটের অডিও কী';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'শেষ সংযোগ: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'আপনার Bee লগইন দিয়ে কী আনুন';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi ঠিক সেই অনুরোধগুলোই পাঠায় যা Bee অ্যাপ পাঠায়। আপনার সেশন টোকেন (Bee অ্যাপের কোনো অনুরোধের x-bee-token হেডার) এবং রিকভারি পাসফ্রেজ পেস্ট করুন, অথবা একই অনুরোধের x-bee-proof ও x-bee-secret মানগুলো দিন। এগুলো শুধু Bee-এর সার্ভারে যায় এবং সংরক্ষিত হয় না। শুধু আনা কী-টি এই ফোনের সুরক্ষিত স্টোরেজে রাখা হয়।';

  @override
  String get beeAudioKeyConnectFirst => 'প্রথমে ব্রেসলেটটি সংযুক্ত করুন যাতে Omi এর ডিভাইস আইডি পড়তে পারে।';

  @override
  String get beeAudioKeySessionTokenLabel => 'সেশন টোকেন (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'রিকভারি পাসফ্রেজ';

  @override
  String get beeAudioKeyOrProofSecret => 'অথবা পাসফ্রেজের বদলে:';

  @override
  String get beeAudioKeyProofLabel => 'প্রুফ (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'সিক্রেট (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'কী আনুন';

  @override
  String get beeAudioKeyFetching => 'আনা হচ্ছে...';

  @override
  String get beeAudioKeyPasteTitle => 'আপনার কাছে থাকা কী পেস্ট করুন';

  @override
  String get beeAudioKeyPasteBody =>
      '16-বাইটের অডিও কী বা সম্পূর্ণ 108-বাইটের Bee কী টোকেন hex বা base64 আকারে পেস্ট করুন। পুরো কী ইনস্টল ফ্রেমও চলবে, শুরুর 18 C0 আপনার জন্য সরিয়ে দেওয়া হবে।';

  @override
  String get beeAudioKeyPasteLabel => 'কী বা কী টোকেন';

  @override
  String get beeAudioKeyInvalid => 'hex বা base64 আকারে একটি 16-বাইটের কী বা একটি 108-বাইটের Bee কী টোকেন দরকার।';

  @override
  String get beeAudioKeyWrongBracelet => 'এই কী টোকেনটি অন্য একটি ব্রেসলেটের জন্য ইস্যু করা হয়েছে।';

  @override
  String get beeAudioKeySave => 'কী সংরক্ষণ করুন';

  @override
  String get beeAudioKeyReplace => 'কী প্রতিস্থাপন করুন';

  @override
  String get beeAudioKeyCopy => 'কী কপি করুন';

  @override
  String get beeAudioKeyRemove => 'কী সরান';

  @override
  String get beeAudioKeyRemoveTitle => 'Bee অডিও কী সরাবেন?';

  @override
  String get beeAudioKeyRemoveBody =>
      'আপনি আবার কী যোগ না করা পর্যন্ত Omi এই ব্রেসলেটের অডিও ডিক্রিপ্ট করতে পারবে না। ব্রেসলেটে থাকা কী বদলায় না। কী রেখে দিতে চাইলে আগে সেটি কপি করুন।';

  @override
  String get beeAudioKeySaved => 'কী সংরক্ষিত হয়েছে। এটি ব্যবহার করতে ব্রেসলেটটি বিচ্ছিন্ন করে আবার সংযুক্ত করুন।';

  @override
  String get beeAudioKeyCopied => 'কী কপি হয়েছে। এটি কোনো ব্যক্তিগত জায়গায় রাখুন।';

  @override
  String get beeAudioKeySaveFailed => 'কী সংরক্ষণ করা যায়নি।';

  @override
  String get beeAudioKeyFetchFailed => 'কী আনা যায়নি। আবার চেষ্টা করুন।';

  @override
  String get beeFetchSessionRejected => 'Bee সেশন টোকেন গ্রহণ করেনি। একটি নতুন টোকেন কপি করে আবার চেষ্টা করুন।';

  @override
  String get beeFetchRecoveryNotFound => 'Bee এই অ্যাকাউন্টের জন্য কোনো রিকভারি কী ফেরত দেয়নি।';

  @override
  String get beeFetchWrongPassphrase => 'রিকভারি পাসফ্রেজ মেলেনি। শব্দগুলো দেখে আবার চেষ্টা করুন।';

  @override
  String get beeFetchCredentialsRejected => 'Bee প্রুফ ও সিক্রেট গ্রহণ করেনি।';

  @override
  String get beeFetchUnreadableResponse => 'Bee-এর উত্তরে এই ব্রেসলেটের কোনো কী টোকেন ছিল না।';

  @override
  String get beeFetchNetwork => 'Bee-এর সার্ভারে পৌঁছানো যায়নি। আপনার সংযোগ দেখে আবার চেষ্টা করুন।';

  @override
  String get beeFetchServerError => 'Bee-এর সার্ভার একটি ত্রুটি দেখিয়েছে। পরে আবার চেষ্টা করুন।';

  @override
  String get beeEncryptionReady => 'এনক্রিপ্ট করা অডিও কাজ করছে।';

  @override
  String get beeEncryptionAwaitingAudio => 'কী সেট করা হয়েছে। নিশ্চিত করতে ব্রেসলেট থেকে অডিওর অপেক্ষা চলছে।';

  @override
  String get beeEncryptionOpus => 'ব্রেসলেটটি Opus অডিও পাঠায়, যা Omi এখনও Bee থেকে ডিকোড করে না।';

  @override
  String get beeEncryptionNoSecureIds => 'ব্রেসলেটটি সুরক্ষিত আইডি অনুরোধের উত্তর দেয়নি।';

  @override
  String get beeEncryptionSealedNoKey =>
      'ব্রেসলেটে আগে থেকেই একটি কী আছে। এখানে সেটি আনুন বা পেস্ট করুন, তারপর আবার সংযোগ করুন।';

  @override
  String get beeEncryptionNeedsFullToken =>
      'ব্রেসলেটে এখনও কোনো কী নেই এবং এর সম্পূর্ণ 108-বাইটের Bee কী টোকেন দরকার। আপনার Bee লগইন দিয়ে এটি আনুন।';

  @override
  String get beeEncryptionInstallNoReply => 'কী ইনস্টলের সময় ব্রেসলেটটি উত্তর দেয়নি।';

  @override
  String get beeEncryptionInstallRejected => 'ব্রেসলেটটি কী টোকেন প্রত্যাখ্যান করেছে।';

  @override
  String get beeEncryptionNoSessionNonce => 'ব্রেসলেটটি কোনো সেশন nonce পাঠায়নি।';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'অডিও আসছে কিন্তু ডিক্রিপ্ট হচ্ছে না। সংরক্ষিত কী-টি সম্ভবত এই ব্রেসলেটের নয়।';

  @override
  String get beeEncryptionSetupFailed => 'এনক্রিপ্ট করা অডিও সেটআপ ব্যর্থ হয়েছে। আবার চেষ্টা করতে পুনরায় সংযোগ করুন।';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'আপনার $name ফার্মওয়্যার v$version চালাচ্ছে, যা অডিও এনক্রিপ্ট করে।\n\nব্রেসলেটের অডিও কী পেলে Omi এটি ডিকোড করতে পারে: ডিভাইস সেটিংস খুলুন, Bee অডিও কী-তে ট্যাপ করুন, আপনার Bee লগইন দিয়ে কী আনুন বা আপনার কাছে থাকা কী পেস্ট করুন, তারপর আবার সংযোগ করুন।\n\nকী যোগ না করা পর্যন্ত এই ফার্মওয়্যারে অডিও রেকর্ডিং কাজ করবে না।';
  }

  @override
  String get beeAudioKeyCopyTitle => 'কী কপি করবেন?';

  @override
  String get beeAudioKeyCopyBody =>
      'এই কী যার কাছে থাকবে, সে-ই আপনার ব্রেসলেটের অডিও ডিক্রিপ্ট করতে পারবে, আর অন্য অ্যাপ ক্লিপবোর্ড পড়তে পারে। এখনই এটি কোনো ব্যক্তিগত জায়গায় পেস্ট করুন। Omi ১ মিনিট পরে ক্লিপবোর্ড মুছে দেয়।';

  @override
  String get restoreNoPlanHint =>
      'কোনো সক্রিয় প্ল্যান পাওয়া যায়নি। আপনার ক্রয়ে কি Pro অন্তর্ভুক্ত ছিল? লিংক বা কোডের জন্য আপনার অর্ডার ইমেল দেখুন।';

  @override
  String get restoreEnterCode => 'কোড লিখুন';

  @override
  String get shopifyClaimUsed => 'এই অফারটি ইতিমধ্যে ব্যবহার করা হয়েছে।';

  @override
  String get shopifyClaimHasPlan => 'আপনার ইতিমধ্যে একটি সক্রিয় প্ল্যান আছে।';

  @override
  String get shopifyClaimRevoked => 'এই অফারটি আর উপলব্ধ নেই।';

  @override
  String get shopifyClaimInvalid => 'এই লিংকটি অবৈধ। মূল লিংকের জন্য আপনার অর্ডার ইমেল দেখুন।';

  @override
  String get shopifyClaimFailed => 'Omi Pro সক্রিয় করা যায়নি। অনুগ্রহ করে আবার চেষ্টা করুন।';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro $date পর্যন্ত সক্রিয়।';
  }

  @override
  String get playRestoreOtherSignInTitle => 'আমরা আপনার Omi Pro খুঁজে পেয়েছি';

  @override
  String get playRestoreUnavailableTitle => 'পুনরুদ্ধার সম্পূর্ণ হয়নি';

  @override
  String get summaryReadingTranscript => 'প্রতিলিপি পড়া হচ্ছে…';

  @override
  String get summaryGeneratingTitle => 'শিরোনাম তৈরি হচ্ছে…';

  @override
  String get summarySafeToLeave => 'পটভূমিতে চলছে · নিরাপদে চলে যেতে পারেন';

  @override
  String get summaryStageTranscriptReady => 'প্রতিলিপি প্রস্তুত';

  @override
  String get summaryStageTitleAndActionItems => 'শিরোনাম ও করণীয় কাজ';

  @override
  String get freePlanPhoneOnlyDesc =>
      'আপনার ফ্রি প্ল্যান আপনার ফোনে প্রতিলিপি তৈরি করে। ক্লাউডে প্রতিলিপির জন্য আপগ্রেড করুন।';

  @override
  String get cloudHeldAudioBodyFree =>
      'প্রতিটি চাপ এই মাসের মিনিট ব্যবহার করে একটি রেকর্ডিংকে প্রতিলিপিতে রূপান্তর করে, কোনো সারসংক্ষেপ ছাড়াই।';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'এই অডিও সংরক্ষিত কথোপকথনের অন্তর্গত, তাই আপনার ফোন এর প্রতিলিপি তৈরি করতে পারে না। ক্লাউড প্রতিলিপির জন্য Omi Pro-এ আপগ্রেড করুন।';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'চার্জ হওয়ার সময় আপনার ফোন $freeAmount বিনামূল্যে প্রতিলিপি তৈরি করে। বাকি $linkedAmount সংরক্ষিত কথোপকথনের অন্তর্গত এবং Omi Pro প্রয়োজন।';
  }

  @override
  String get continueOnThisPhone => 'এই ফোনে চালিয়ে যান';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'ক্লাউড প্রতিলিপি শেষ হচ্ছে $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return '$date পর্যন্ত ক্লাউড প্রতিলিপি';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Omi Pro দিয়ে তাৎক্ষণিক ক্লাউড প্রতিলিপি রাখুন। অন্যথায় Omi ডিভাইসে সীমাহীন বিনামূল্যের প্রতিলিপিতে চলে যাবে—রাতে আপনার ফোন চার্জ হওয়ার সময় স্বয়ংক্রিয়ভাবে, অথবা যেকোনো সময় চাহিদামতো (ব্যাটারি ব্যবহার করে)।';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'এই ফোন ডিভাইসে প্রতিলিপি তৈরি করতে পারে না। $date এর পরেও প্রতিলিপি চালিয়ে যেতে Omi Pro-এ আপগ্রেড করুন।';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'এই ফোন কেন প্রতিলিপি তৈরি করতে পারে না';

  @override
  String get phoneHelpAndroid17Body =>
      'ক্র্যাশ প্রতিরোধের জন্য অফলাইন প্রতিলিপি Android 17 এ সাময়িকভাবে বন্ধ আছে। আপনার রেকর্ডিংগুলি নিরাপদে আপনার ফোনে থাকে—অথবা তাৎক্ষণিক ক্লাউড প্রতিলিপির জন্য Omi Pro-এ আপগ্রেড করুন।';

  @override
  String get phoneHelpProcessorBody =>
      'ডিভাইসে প্রতিলিপির জন্য সমর্থিত 64-বিট ফোন প্রসেসর প্রয়োজন। আপনার রেকর্ডিংগুলি নিরাপদে আপনার ফোনে থাকে—অথবা তাৎক্ষণিক ক্লাউড প্রতিলিপির জন্য Omi Pro-এ আপগ্রেড করুন।';

  @override
  String get phoneHelpUnavailableBody =>
      'এই ফোন বা ভাষার জন্য ডিভাইসে প্রতিলিপি এখনও উপলব্ধ নয়। আপনার রেকর্ডিংগুলি নিরাপদে আপনার ফোনে থাকে—অথবা তাৎক্ষণিক ক্লাউড প্রতিলিপির জন্য Omi Pro-এ আপগ্রেড করুন।';

  @override
  String get phoneHelpLinkedTitle => 'আপনার ফোন কেন এটির প্রতিলিপি তৈরি করতে পারে না';

  @override
  String get phoneHelpLinkedBody =>
      'এই অডিওটি ক্লাউডে ইতিমধ্যে সংরক্ষিত কথোপকথনের অতিরিক্ত কথা। আপনার ফোনে এটির প্রতিলিপি তৈরি করলে ডুপ্লিকেট কথোপকথন তৈরি হবে। সংরক্ষিত কথোপকথনের সাথে স্বয়ংক্রিয়ভাবে একীভূত করতে Omi Pro-এ আপগ্রেড করুন।';

  @override
  String get phoneHelpHowTitle => 'ফোনে প্রতিলিপি কীভাবে কাজ করে';

  @override
  String get phoneHelpChargingTitle => 'চার্জ হওয়ার সময় রাতে বিনামূল্যে';

  @override
  String get phoneHelpChargingBody =>
      'চার্জে লাগানো অবস্থায় Omi সংরক্ষিত রেকর্ডিংগুলির প্রতিলিপি স্বয়ংক্রিয়ভাবে তৈরি করে (স্পিচ মডেল ডাউনলোড করতে একবার Wi-Fi প্রয়োজন)।';

  @override
  String get phoneHelpOnDemandTitle => 'যেকোনো সময় চাহিদামতো';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'তাৎক্ষণিক প্রক্রিয়াকরণের জন্য $button ট্যাপ করুন (ব্যাটারি ব্যবহার করে)।';
  }

  @override
  String get phoneHelpProTitle => 'Omi Pro দিয়ে তাৎক্ষণিক';

  @override
  String get phoneHelpProBody =>
      'চার্জারের জন্য অপেক্ষা ছাড়াই রিয়েল-টাইম ক্লাউড প্রতিলিপি এবং স্পিকার লেবেল পেতে আপগ্রেড করুন।';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name এখনও ভয়েস সেট আপ করেনি। এই প্রম্পটটি কপি করে $name-কে পাঠান, যাতে এটি আপনার পেন্ড্যান্ট বোতামের উত্তর দিতে পারে।';
  }

  @override
  String get leadAgentCopySetupPrompt => 'ভয়েস সেটআপ প্রম্পট কপি করুন';

  @override
  String leadAgentSentTo(String name) {
    return '$name-কে পাঠানো হয়েছে';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return '$name-কে পাঠানো হয়েছে · ডেলিভার হয়েছে';
  }

  @override
  String leadAgentSentQueued(String name) {
    return '$name-কে পাঠানো হয়েছে · সারিবদ্ধ';
  }

  @override
  String get personaSourcesTitle => 'আপনার পারসোনা কি প্রাইভেট ডেটা ব্যবহার করতে পারবে?';

  @override
  String get personaSourcesPublishTitle => 'পারসোনাকে পাবলিক করবেন?';

  @override
  String personaSourcesPublicBody(String name) {
    return '“$name” পাবলিক। এর সাথে চ্যাট করা মানুষ এটি যা কিছু ব্যবহার করে, তা থেকে শিখতে পারে।';
  }

  @override
  String get personaSourcesNow => 'এই মুহূর্তে এর মধ্যে আপনার প্রাইভেট স্মৃতি এবং সাম্প্রতিক কথোপকথন থাকতে পারে।';

  @override
  String personaSourcesPublishBody(String name) {
    return '“$name” পাবলিক হওয়ার পর, এর সাথে চ্যাট করা মানুষ এটি যা কিছু ব্যবহার করে, তা থেকে শিখতে পারবে। সেটি কী হবে তা বেছে নিন।';
  }

  @override
  String get personaSourcesPublicOnly => 'শুধু পাবলিক ডেটা ব্যবহার করুন';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'শুধু পাবলিক হিসেবে সেট করা স্মৃতি এবং আপনার সংযুক্ত X পোস্ট। সেটির সাথে মিল রাখতে Omi আপনার পারসোনা ও তার বিবরণ নতুন করে লেখে।';

  @override
  String get personaSourcesAllow => 'প্রাইভেট ডেটার অনুমতি দিন';

  @override
  String get personaSourcesAllowDetail =>
      'এছাড়াও আপনার প্রাইভেট স্মৃতি এবং সাম্প্রতিক কথোপকথন। অন্য মানুষ তাতে কী আছে জানতে পারে।';

  @override
  String get personaSourcesLater =>
      'আপনি বেছে নেওয়ার আগে কিছুই বদলাবে না। সেটিংসে, ডেটা ও গোপনীয়তার অধীনে আপনি এর উত্তর দিতে বা এটি বদলাতে পারবেন।';

  @override
  String get personaSourcesChangeLater => 'আপনি এটি পরে সেটিংসে, ডেটা ও গোপনীয়তার অধীনে বদলাতে পারবেন।';

  @override
  String get personaSourcesSavedPublicOnly => 'সংরক্ষিত। Omi আপনার পারসোনা নতুন করে লিখছে।';

  @override
  String get personaSourcesSavedAllowed => 'সংরক্ষিত। আপনার পারসোনা প্রাইভেট ডেটা ব্যবহার করতে পারবে।';

  @override
  String get personaSourcesSetting => 'পাবলিক পারসোনা';

  @override
  String get personaSourcesSettingDetail => 'মানুষ আপনার পারসোনা থেকে কী শিখতে পারে';

  @override
  String get personaSourcesStatePublicOnly => 'শুধু পাবলিক স্মৃতি এবং X পোস্ট ব্যবহার করে';

  @override
  String get personaSourcesStateAllowed => 'প্রাইভেট স্মৃতি এবং কথোপকথন ব্যবহার করতে পারে';

  @override
  String get personaSourcesStateUnanswered => 'এখনও বেছে নেওয়া হয়নি। সাম্প্রতিক কথোপকথন ব্যবহার করতে পারে';

  @override
  String get freshNoOmiGetOne => 'Omi নেই? একটি নিন';

  @override
  String get freshKickerPrivacy => 'গোপনীয়তা';

  @override
  String get freshDataEncrypted => 'এনক্রিপ্টেড';

  @override
  String get freshDataEncryptedDetail => 'পাঠানো ও সংরক্ষণের সময়';

  @override
  String get freshDataOpenSource => 'ওপেন সোর্স';

  @override
  String get freshDataOpenSourceDetail => 'এটি কী করে, যে কেউ যাচাই করতে পারেন';

  @override
  String get freshDataDelete => 'যেকোনো সময় মুছুন';

  @override
  String get freshDataDeleteDetail => 'যেকোনো কথোপকথন, বা আপনার সব ডেটা';

  @override
  String get freshKickerImportant => 'গুরুত্বপূর্ণ';

  @override
  String get freshPermissionsTitle => 'বিজ্ঞপ্তি ও অবস্থান চালু করুন';

  @override
  String get freshPermissionsNoteIphone => 'আপনার iPhone প্রতিটির জন্য অনুমতি চাইবে।';

  @override
  String get freshPermissionsNotePhone => 'আপনার ফোন প্রতিটির জন্য অনুমতি চাইবে।';

  @override
  String get freshSampleNotification => 'Sam-এর সঙ্গে কথা: ৩টি ফলো-আপ';

  @override
  String get freshSamplePlace => 'Sam-এর সঙ্গে কফি';

  @override
  String get freshSamplePlaceDetail => 'শহরের কেন্দ্র · সকাল ১০:৩০';

  @override
  String get freshNotificationsOffTitle => 'বিজ্ঞপ্তি বন্ধ আছে';

  @override
  String get freshNotificationsOffBody => 'সারাংশ বা কাজ প্রস্তুত হলে আপনি বিজ্ঞপ্তি পাবেন না।';

  @override
  String get freshLocationOffTitle => 'অবস্থান বন্ধ আছে';

  @override
  String get freshLocationOffBody => 'কথোপকথন কোথায় হয়েছিল, তা দেখা যাবে না।';

  @override
  String get freshTurnOnInSettings => 'সেটিংসে চালু করুন';

  @override
  String get freshContinueWithout => 'তবুও চালিয়ে যান';

  @override
  String get freshMoreLanguages => 'আরও ভাষা';

  @override
  String get freshRedLightReady => 'লাল আলো মানে এটি সংযোগের জন্য প্রস্তুত।';

  @override
  String get freshKickerTour => 'পরিচিতি';

  @override
  String get freshTourBody => 'হাতে-কলমে ছোট্ট পরিচিতি। প্রায় ২ মিনিট।';

  @override
  String get freshKickerAsk => 'জিজ্ঞাসা করুন';

  @override
  String get freshAskTitle => 'Omi আপনার প্রশ্নের উত্তর দিতে পারে';

  @override
  String get freshOneShortPress => 'একবার অল্প চাপ';

  @override
  String get freshAskOutLoud => 'মুখে বলে যেকোনো প্রশ্ন করুন';

  @override
  String get freshPressAgain => 'শেষ হলে আবার বোতামটি চাপুন';

  @override
  String get freshVoiceOffDetail => 'উত্তর শুধু স্ক্রিনে থাকে';

  @override
  String get freshVoiceHeadphonesDetail => 'ব্যক্তিগত, শুধু আপনার কানে';

  @override
  String get freshVoiceAlwaysDetail => 'হেডফোন না থাকলে ফোনের স্পিকারে';

  @override
  String get freshKickerPower => 'চালু ও বন্ধ';

  @override
  String get freshTurnOffTitle => 'আপনার Omi বন্ধ করুন';

  @override
  String get freshTurnOffDetail => 'আলো নিভে যায় এবং Omi বন্ধ হয়ে যায়';

  @override
  String get freshTurnOnTitle => 'আপনার Omi আবার চালু করুন';

  @override
  String get freshTurnOnPress => 'বোতামটি একবার চাপুন';

  @override
  String get freshTurnOnDetail => 'Omi ভাইব্রেট করে আবার রেকর্ডিং শুরু করে';

  @override
  String get freshLightBlue => 'নীল';

  @override
  String get freshLightRed => 'লাল';

  @override
  String get freshLightNone => 'আলো নেই';

  @override
  String get freshLightReady => 'সংযোগের জন্য প্রস্তুত';

  @override
  String get freshDoubleTapTitle => 'ডাবল ট্যাপে কী হবে তা বেছে নিন';

  @override
  String get freshMuteDetail => 'গোপনীয়তা চাইলে রেকর্ডিং থামিয়ে রাখুন';

  @override
  String get freshEndDetail => 'এটি সেভ করে নতুন একটি শুরু করুন';

  @override
  String get freshStarDetail => 'গুরুত্বপূর্ণ হিসেবে চিহ্নিত করুন';

  @override
  String get freshAskSummary => 'চাপুন, বলুন, আবার চাপুন';

  @override
  String get freshVoiceAnswers => 'কণ্ঠে উত্তর';

  @override
  String get freshHoldButton => 'বোতামটি চেপে ধরে রাখুন';

  @override
  String get freshReplay => 'যেকোনো সময় সেটিংস থেকে এই পরিচিতি আবার দেখুন।';

  @override
  String get freshKickerFirstRecording => 'প্রথম রেকর্ডিং';

  @override
  String get freshWorkTitle => 'আপনি কী কাজ করেন?';

  @override
  String get freshWorkFounder => 'প্রতিষ্ঠাতা';

  @override
  String get freshWorkManager => 'ম্যানেজার';

  @override
  String get freshWorkEngineer => 'ইঞ্জিনিয়ার';

  @override
  String get freshWhyTitle => 'Omi কেন?';

  @override
  String get freshChooseAny => 'একাধিক বেছে নিতে পারেন';

  @override
  String get freshWhyMeetings => 'মিটিং';

  @override
  String get freshWhyStudying => 'পড়াশোনা';

  @override
  String get freshKickerOneQuestion => 'একটি প্রশ্ন';

  @override
  String get freshKickerAiTools => 'AI টুল';

  @override
  String get freshAiToolsTitle => 'আপনার AI-কে শোনার ক্ষমতা দিন';

  @override
  String freshAiToolsConnect(String app) {
    return '$app সংযুক্ত করুন';
  }

  @override
  String get freshKickerAlmostThere => 'প্রায় শেষ';

  @override
  String get freshUseOnMac => 'আপনার Mac-এ Omi ব্যবহার করুন';

  @override
  String get freshWhileYouWait => 'অপেক্ষার ফাঁকে';

  @override
  String get freshTrialReminder => 'আপনার ট্রায়াল শেষ হওয়ার আগে আমরা আপনাকে মনে করিয়ে দেব।';

  @override
  String get doubleTapAskOmi => 'Omi-কে জিজ্ঞাসা করুন (একক ট্যাপ বন্ধ)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'সারসংক্ষেপটি বদলে গেছে, তাই আপনার সম্পাদনা সংরক্ষণ হয়নি। আপনার লেখা দেখতে সারসংক্ষেপে দুবার ট্যাপ করুন।';

  @override
  String taskAppNotDefault(String appName) {
    return 'আপনার পছন্দ সংরক্ষিত হয়েছে, কিন্তু $appName এখনও আপনার কাজগুলো পাচ্ছে না।';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName আপডেট শেষ হওয়ার কথা নিশ্চিত করেনি। একটু অপেক্ষা করুন, তারপর সংস্করণ যাচাই করতে আবার চেষ্টা করুন।';
  }

  @override
  String get omiStillPaused => 'Omi এখনও বিরতিতে আছে';

  @override
  String get phoneCallNumberInvalid => 'এই ফোন নম্বরটি সঠিক মনে হচ্ছে না। এটি দেখে নিন, বা দেশের কোড যোগ করুন।';

  @override
  String get planChangedNowMessage => 'আপনার নতুন প্ল্যান এখন সক্রিয়।';

  @override
  String get planChangedAfterTrialMessage =>
      'আপনার ফ্রি ট্রায়াল চলতে থাকবে। ট্রায়াল শেষ হলে আপনার নতুন প্ল্যান শুরু হবে।';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'পরিবর্তনের সময় নির্ধারিত! আপনার বার্ষিক প্ল্যান আপনার বিলিং পিরিয়ড শেষ হওয়া পর্যন্ত চলবে, তারপর স্বয়ংক্রিয়ভাবে মাসিকে বদলে যাবে।';

  @override
  String get transcriptLineChanged => 'আপনি সম্পাদনা করার সময় এই লাইনটি বদলে গেছে। সংশোধন করতে এটি আবার খুলুন।';

  @override
  String get aiGenIconFailedSendAgain =>
      'আপনার অ্যাপ প্রস্তুত, তবে এর আইকন তৈরি হয়নি। শুধু আইকনটি আবার চেষ্টা করতে আপনার প্রম্পট আবার পাঠান।';

  @override
  String get summaryTranscriptionFailedTitle => 'ট্রান্সক্রাইব করা যায়নি';

  @override
  String get tasksLoadFailed => 'আপনার কাজগুলি লোড করা যায়নি।';

  @override
  String get couldNotLoadTask => 'এই কাজটি লোড করা যায়নি';

  @override
  String get homeLockedProcess => 'প্রক্রিয়া করতে ট্যাপ করুন';

  @override
  String get processingLimitReached => 'মাসিক সীমা পূর্ণ হয়েছে';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countটি রেকর্ডিং প্রক্রিয়া করবেন?',
      one: '$countটি রেকর্ডিং প্রক্রিয়া করবেন?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'প্রায় $count মিনিট',
      one: 'প্রায় $count মিনিট',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'প্রায় $hours ঘণ্টা',
      one: 'প্রায় $hours ঘণ্টা',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'শব্দের জন্য অপেক্ষা';

  @override
  String get agentHandoffNotDelivered => 'পৌঁছায়নি';

  @override
  String get agentHandoffUnconfirmedTitle => 'নিশ্চিত নয়';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name হয়তো এটি আগেই পেয়ে গেছে। আবার বলার আগে $name দেখে নিন।';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name তার সীমায় পৌঁছেছে';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name সংযুক্ত নেই';
  }

  @override
  String get agentHandoffDeclined => 'পাঠানো হয়নি। Omi নিজে এটি করতে পারে না।';

  @override
  String get agentHandoffEarlierMessages => 'সাম্প্রতিক চ্যাট বার্তাগুলোও সঙ্গে যাবে।';

  @override
  String get agentHandoffIncluded => 'পরের একটি অনুরোধে অন্তর্ভুক্ত করা হয়েছে।';

  @override
  String get agentHandoffAsksOnce => 'পরের বার Omi সরাসরি পাঠাবে, প্রয়োজনে সাম্প্রতিক বার্তাসহ।';

  @override
  String agentHandoffTakesButton(String name) {
    return 'Omi-এর বদলে $name আপনার পেন্ড্যান্ট বোতামেরও উত্তর দেবে। আপনি এটি ইন্টিগ্রেশনগুলি থেকে বদলাতে পারবেন।';
  }

  @override
  String get pendantButtonTitle => 'পেন্ড্যান্ট বোতাম';

  @override
  String get pendantButtonOmiDetail => 'আপনার পেন্ড্যান্ট বোতামের উত্তর দেয়';

  @override
  String pendantButtonPressOnce(String name) {
    return '$name-এর সঙ্গে কথা বলতে একবার চাপুন';
  }

  @override
  String get pendantButtonNeedsSetup => 'ভয়েস সেটআপ প্রয়োজন';

  @override
  String get pendantButtonSendTest => 'টেস্ট পাঠান';

  @override
  String get pendantButtonTestDelivered => 'পৌঁছে দেওয়া হয়েছে';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return '$latencyMs ms-এ পৌঁছে দেওয়া হয়েছে';
  }

  @override
  String get pendantButtonTestNotConfigured => 'ভয়েস ইনবক্স এখনও কনফিগার করা হয়নি';

  @override
  String get pendantButtonTestNotListening => 'এজেন্ট এখন শুনছে না';

  @override
  String get pendantButtonTestWakeUnavailable => 'জাগিয়ে তোলার পরিষেবা উপলব্ধ নয় — আবার চেষ্টা করুন';

  @override
  String get pendantButtonTestTimeout => 'Webhook-এর জন্য অপেক্ষার সময় শেষ';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL প্রত্যাখ্যাত হয়েছে';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook $code কোড ফেরত দিয়েছে';
  }

  @override
  String get pendantButtonTestRateLimited => 'অনেক বেশি টেস্ট। এক মিনিট অপেক্ষা করে আবার চেষ্টা করুন।';

  @override
  String get pendantButtonTestFailed => 'টেস্ট পাঠানো যায়নি। আবার চেষ্টা করুন।';

  @override
  String get updatePaymentMethod => 'পেমেন্ট পদ্ধতি আপডেট করুন';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'নিশ্চিত করা ব্যাকআপ ছাড়া অডিও ($duration) চিরতরে হারিয়ে যেতে পারে।';
  }

  @override
  String get exportIncomplete => 'Omi আপনার সব ডেটা অন্তর্ভুক্ত করতে পারেনি। কোনো ফাইল শেয়ার করা হয়নি।';

  @override
  String get exportSaveFailed =>
      'এই ডিভাইসে এক্সপোর্ট সংরক্ষণ করা যায়নি। উপলব্ধ স্টোরেজ পরীক্ষা করুন এবং আবার চেষ্টা করুন।';

  @override
  String get syncInvalidFile => 'Omi এই ফরম্যাটের ফাইল আপলোড করতে পারেনি। সাহায্যের জন্য সাপোর্টের সাথে যোগাযোগ করুন।';

  @override
  String get transcriptReadUnavailable => 'আমরা এখন এই প্রতিলিপি লোড করতে পারছি না।';

  @override
  String get connectDotStepPaste => 'কপি করা বার্তাটি আপনার Dot-এ পেস্ট করুন।';

  @override
  String get connectDotSetUp => 'Dot-এ সেটআপ করুন';

  @override
  String homeOfflineUpdated(String time) {
    return 'অফলাইন · $time আপডেট করা হয়েছে';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'রিফ্রেশ করা যায়নি · $time আপডেট করা হয়েছে';
  }

  @override
  String homeLastUpdated(String time) {
    return 'সর্বশেষ আপডেট $time';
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
  String get batteryAfterFirstCharge => 'প্রথম চার্জের পর ব্যাটারি দেখা যাবে (~২০–৩০ মিনিট)';

  @override
  String get batteryChargingFirstReading => 'ব্যাটারি চার্জ হচ্ছে · রিডিং আসবে ~২০–৩০ মিনিটে';

  @override
  String get batteryFirstChargeFullLabel => 'সম্পূর্ণ চার্জ';

  @override
  String get batteryFirstChargeFullValue => 'প্রায় ৪৫–৬০ মিনিট';

  @override
  String get batteryFirstChargeReliableLabel => 'নির্ভরযোগ্য রিডিং';

  @override
  String get batteryFirstChargeReliableValue => 'চার্জারে প্রায় ২০–৩০ মিনিট';

  @override
  String get batteryFirstChargeSheetBody =>
      'প্রথম চার্জের পরে Omi এর ব্যাটারির শতাংশ নির্ভরযোগ্য হয়ে ওঠে। তার আগে আমরা এটি লুকিয়ে রাখি, যাতে আপনি ভুল সংখ্যা না দেখেন।';

  @override
  String get batteryFirstChargeSheetTitle => 'ব্যাটারি রিডিং';

  @override
  String get batteryFirstChargeUnplugTip =>
      'চার্জের সময় রিডিং লুকানো থাকতে পারে, যতক্ষণ না আপনি চার্জার থেকে Omi সাময়িকভাবে নামিয়ে নেন।';

  @override
  String get pairingEmptyBlue => 'নীল আলো? Omi কে আপনার অন্য ফোন থেকে সংযোগ বিচ্ছিন্ন করুন।';

  @override
  String get pairingEmptyRed => 'স্থির বা মিটমিট করা লাল আলো? Omi কে আপনার iPhone এর কাছে ধরে রাখুন।';

  @override
  String get pairingEmptyWake => 'কোনো আলো নেই? Omi এর বোতাম একবার চাপুন। এখনও বন্ধ? এটি চার্জ করুন।';

  @override
  String get useLocationInChat => 'চ্যাটে অবস্থান ব্যবহার করুন';

  @override
  String get useLocationInChatDesc =>
      'আবহাওয়া এবং কাছাকাছি জায়গার মতো স্থানীয় উত্তরের জন্য Omi চ্যাট ও ওয়েব সার্চের সাথে আপনার অবস্থান শেয়ার করুন।';

  @override
  String get pairingTurnBluetoothOn => 'ব্লুটুথ চালু করুন';

  @override
  String get pairingAndroidBluetoothOff => 'ব্লুটুথ বন্ধ আছে। আপনার Omi খুঁজে পেতে এটি চালু করুন।';

  @override
  String get pairingBluetoothWaiting => 'ব্লুটুথ প্রস্তুত হওয়ামাত্রই Omi খুঁজতে শুরু করবে।';

  @override
  String get pairingBluetoothUnavailable => 'আপনার ফোনের ব্লুটুথ সেটিংস পরীক্ষা করুন এবং আবার চেষ্টা করুন।';

  @override
  String get pairingNearbyDevices => 'নিকটবর্তী ডিভাইসের অনুমতি দিন';

  @override
  String get pairingNearbyReason =>
      'আপনার ওয়্যারেবল ডিভাইস খুঁজে পেতে এবং তার সাথে সংযোগ করতে Omi-র এই অনুমতির প্রয়োজন।';

  @override
  String get pairingLocationReason => 'আপনার Omi খুঁজে পেতে Android-এর এই সংস্করণের লোকেশন অ্যাক্সেস প্রয়োজন।';

  @override
  String get pairingNearbySettings => 'সেটিংসে অনুমতিগুলিতে ট্যাপ করুন এবং Omi-র জন্য নিকটবর্তী ডিভাইসের অনুমতি দিন।';

  @override
  String get pairingLocationSettings =>
      'সেটিংসে অনুমতিগুলিতে ট্যাপ করুন এবং অ্যাপ ব্যবহারের সময় Omi-র জন্য লোকেশনের অনুমতি দিন।';

  @override
  String get pairingBluetoothOffTitle => 'ব্লুটুথ চালু করুন';

  @override
  String get pairingBluetoothWaitingTitle => 'ব্লুটুথের জন্য অপেক্ষা';

  @override
  String get pairingBluetoothUnavailableTitle => 'ব্লুটুথ উপলব্ধ নয়';

  @override
  String get setupGetOmiDevice => 'Omi কিনুন';

  @override
  String get pairingErrorTryAgain => 'সংযোগ করা যায়নি। চলুন আবার চেষ্টা করি।';
}
