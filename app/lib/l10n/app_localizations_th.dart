// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Thai (`th`).
class AppLocalizationsTh extends AppLocalizations {
  AppLocalizationsTh([String locale = 'th']) : super(locale);

  @override
  String get chunkTimelineSharing => 'แชร์รายงานความน่าเชื่อถือของการบันทึก';

  @override
  String get chunkTimelineSharingDescription =>
      'ส่งเวลาบันทึก สถานะการอัปโหลด และสถานะอุปกรณ์ให้ฝ่ายสนับสนุน Omi เพื่อช่วยตรวจสอบรายการบันทึกที่หายไป รายงานไม่มีเสียงหรือข้อความถอดเสียง';

  @override
  String get sessionExpiredSignInAgain => 'เซสชันหมดอายุ — ลงชื่อเข้าใช้อีกครั้ง';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'บทสนทนา';

  @override
  String get transcriptTab => 'บันทึกเสียง';

  @override
  String get actionItemsTab => 'งาน';

  @override
  String get deleteConversationTitle => 'ลบบทสนทนา?';

  @override
  String get conversationDeleteCloudWarning =>
      'สำเนาบนคลาวด์จะถูกลบออกจากบัญชีและอุปกรณ์ทุกเครื่องที่ซิงค์ไว้ เมื่อหมดเวลาเลิกทำแล้วจะเป็นการลบถาวร';

  @override
  String get deleteConversationMessage =>
      'งาน เสียง และความทรงจำที่เกี่ยวข้องจะถูกลบด้วย ความทรงจำที่คุณเขียนหรือแก้ไขจะยังอยู่';

  @override
  String get confirm => 'ยืนยัน';

  @override
  String get cancel => 'ยกเลิก';

  @override
  String get ok => 'ตกลง';

  @override
  String get delete => 'ลบ';

  @override
  String get add => 'เพิ่ม';

  @override
  String get update => 'อัปเดต';

  @override
  String get save => 'บันทึก';

  @override
  String get edit => 'แก้ไข';

  @override
  String get close => 'ปิด';

  @override
  String get clear => 'ล้าง';

  @override
  String get copyTranscript => 'คัดลอกบทถอดความ';

  @override
  String get copySummary => 'คัดลอกสรุป';

  @override
  String get copyConversationId => 'คัดลอก ID การสนทนา';

  @override
  String get conversationIdCopied => 'คัดลอก ID การสนทนาไปยังคลิปบอร์ดแล้ว';

  @override
  String get testPrompt => 'ทดสอบคำสั่ง';

  @override
  String get reprocessConversation => 'ประมวลผลบทสนทนาใหม่';

  @override
  String get deleteConversation => 'ลบการสนทนา';

  @override
  String get contentCopied => 'คัดลอกเนื้อหาไปยังคลิปบอร์ดแล้ว';

  @override
  String get failedToUpdateStarred => 'ไม่สามารถอัปเดตสถานะการติดดาวได้';

  @override
  String get conversationUrlNotShared => 'ไม่สามารถแชร์ URL บทสนทนาได้';

  @override
  String get errorProcessingConversation => 'เกิดข้อผิดพลาดขณะประมวลผลบทสนทนา กรุณาลองใหม่ภายหลัง';

  @override
  String get noInternetConnection => 'ไม่มีการเชื่อมต่ออินเทอร์เน็ต';

  @override
  String get unableToDeleteConversation => 'ไม่สามารถลบบทสนทนาได้';

  @override
  String get somethingWentWrong => 'เกิดข้อผิดพลาดบางอย่าง! กรุณาลองใหม่ภายหลัง';

  @override
  String get copyErrorMessage => 'คัดลอกข้อความแสดงข้อผิดพลาด';

  @override
  String get errorCopied => 'คัดลอกข้อความแสดงข้อผิดพลาดไปยังคลิปบอร์ดแล้ว';

  @override
  String get remaining => 'เหลืออยู่';

  @override
  String get loading => 'กำลังโหลด…';

  @override
  String get loadingDuration => 'กำลังโหลดระยะเวลา…';

  @override
  String secondsCount(int count) {
    return '$count วินาที';
  }

  @override
  String get people => 'บุคคล';

  @override
  String get addNewPerson => 'เพิ่มบุคคลใหม่';

  @override
  String get editPerson => 'แก้ไขบุคคล';

  @override
  String get createPersonHint => 'สร้างบุคคลใหม่และฝึก Omi ให้รู้จักเสียงพูดของพวกเขาด้วย!';

  @override
  String get speechProfile => 'โปรไฟล์เสียง';

  @override
  String sampleNumber(int number) {
    return 'ตัวอย่างที่ $number';
  }

  @override
  String get settings => 'การตั้งค่า';

  @override
  String get language => 'ภาษา';

  @override
  String get selectLanguage => 'เลือกภาษา';

  @override
  String get deleting => 'กำลังลบ…';

  @override
  String get pleaseCompleteAuthentication => 'กรุณายืนยันตัวตนในเบราว์เซอร์ของคุณ เมื่อเสร็จแล้วกลับมาที่แอป';

  @override
  String get failedToStartAuthentication => 'ไม่สามารถเริ่มการยืนยันตัวตนได้';

  @override
  String get importStarted => 'เริ่มการนำเข้าแล้ว! คุณจะได้รับการแจ้งเตือนเมื่อเสร็จสิ้น';

  @override
  String get failedToStartImport => 'ไม่สามารถเริ่มการนำเข้าได้ กรุณาลองใหม่อีกครั้ง';

  @override
  String get couldNotAccessFile => 'ไม่สามารถเข้าถึงไฟล์ที่เลือกได้';

  @override
  String get askOmi => 'ถาม Omi';

  @override
  String get done => 'เสร็จสิ้น';

  @override
  String get disconnected => 'ตัดการเชื่อมต่อ';

  @override
  String get searching => 'กำลังค้นหา';

  @override
  String get connectDevice => 'เชื่อมต่ออุปกรณ์';

  @override
  String get monthlyLimitReached => 'คุณถึงขีดจำกัดรายเดือนแล้ว';

  @override
  String get checkUsage => 'ตรวจสอบการใช้งาน';

  @override
  String get syncingRecordings => 'กำลังซิงค์การบันทึก';

  @override
  String get recordingsToSync => 'การบันทึกที่ต้องซิงค์';

  @override
  String get allCaughtUp => 'ทำทุกอย่างเรียบร้อยแล้ว';

  @override
  String get sync => 'ซิงค์';

  @override
  String get pendantUpToDate => 'จี้อัปเดตแล้ว';

  @override
  String get allRecordingsSynced => 'ซิงค์การบันทึกทั้งหมดแล้ว';

  @override
  String get syncingInProgress => 'กำลังดำเนินการซิงค์';

  @override
  String get readyToSync => 'พร้อมซิงค์';

  @override
  String get tapSyncToStart => 'แตะซิงค์เพื่อเริ่มต้น';

  @override
  String get pendantStopQuestionTitle => 'ทำไมคุณจึงเลิกสวมจี้?';

  @override
  String get pendantStopReasonUncomfortable => 'ใส่แล้วไม่สบายตัว';

  @override
  String get pendantStopReasonHabit => 'ลืมใส่ หรือไม่เคยชินกับการใส่';

  @override
  String get pendantStopReasonCharging => 'การชาร์จยุ่งยาก';

  @override
  String get pendantStopReasonValue => 'ไม่ค่อยมีประโยชน์';

  @override
  String get pendantStopReasonDevice => 'ปัญหาด้านอุปกรณ์';

  @override
  String get pendantStopReasonOther => 'อื่น ๆ';

  @override
  String get pendantStopOptionalNote => 'เพิ่มบันทึก (ไม่บังคับ)';

  @override
  String get pendantStopSendNote => 'ส่งบันทึก';

  @override
  String get pendantStopQuestionThanks => 'ขอบคุณที่แบ่งปันคำติชม';

  @override
  String get pendantNotConnected => 'ไม่ได้เชื่อมต่อจี้ เชื่อมต่อเพื่อซิงค์';

  @override
  String get everythingSynced => 'ซิงค์ทุกอย่างเรียบร้อยแล้ว';

  @override
  String get recordingsNotSynced => 'คุณมีการบันทึกที่ยังไม่ได้ซิงค์';

  @override
  String get syncingBackground => 'เราจะซิงค์การบันทึกของคุณต่อในเบื้องหลัง';

  @override
  String get noConversationsYet => 'ยังไม่มีการสนทนา';

  @override
  String get noStarredConversations => 'ไม่มีการสนทนาที่ติดดาว';

  @override
  String get starConversationHint => 'หากต้องการติดดาวบทสนทนา ให้เปิดและแตะไอคอนดาวในส่วนหัว';

  @override
  String get searchConversations => 'ค้นหาการสนทนา';

  @override
  String selectedCount(int count) {
    return 'เลือก $count รายการ';
  }

  @override
  String get merge => 'รวม';

  @override
  String get mergeConversations => 'รวมบทสนทนา';

  @override
  String mergeConversationsMessage(int count) {
    return 'นี่จะรวม $count บทสนทนาเป็นหนึ่งเดียว บทสนทนาต้นฉบับจะถูกลบและไม่สามารถกู้คืนได้';
  }

  @override
  String get mergingInBackground => 'กำลังรวมในเบื้องหลัง อาจใช้เวลาสักครู่';

  @override
  String get failedToStartMerge => 'ไม่สามารถเริ่มการรวมได้';

  @override
  String get askAnything => 'ถามอะไรก็ได้';

  @override
  String get noMessagesYet => 'ยังไม่มีข้อความ!\nลองเริ่มบทสนทนาสิ';

  @override
  String get deletingMessages => 'กำลังลบข้อความของคุณจากหน่วยความจำของ Omi…';

  @override
  String get messageCopied => '✨ คัดลอกข้อความไปยังคลิปบอร์ดแล้ว';

  @override
  String get cannotReportOwnMessage => 'คุณไม่สามารถรายงานข้อความของตัวเองได้';

  @override
  String get reportMessage => 'รายงานข้อความ';

  @override
  String get reportMessageConfirm => 'รายงานข้อความนี้ไหม?';

  @override
  String get messageReported => 'รายงานข้อความสำเร็จแล้ว';

  @override
  String get thankYouFeedback => 'ขอบคุณสำหรับคำติชมของคุณ!';

  @override
  String get clearChat => 'ล้างแชท';

  @override
  String get clearChatConfirm => 'ข้อความทั้งหมดในแชทนี้จะถูกลบ การดำเนินการนี้ไม่สามารถยกเลิกได้';

  @override
  String get maxFilesLimit => 'คุณสามารถอัปโหลดได้เพียง 4 ไฟล์ในคราวเดียว';

  @override
  String get chatWithOmi => 'แชทกับ Omi';

  @override
  String get apps => 'แอป';

  @override
  String get noAppsFound => 'ไม่พบแอป';

  @override
  String get tryAdjustingSearch => 'ลองปรับการค้นหาหรือตัวกรองของคุณ';

  @override
  String get createYourOwnApp => 'สร้างแอปของคุณเอง';

  @override
  String get searchApps => 'ค้นหาแอป';

  @override
  String get myApps => 'สร้างโดยฉัน';

  @override
  String get installedApps => 'แอปที่ติดตั้งแล้ว';

  @override
  String get unableToFetchApps =>
      'ไม่สามารถดึงข้อมูลแอปได้ :(\n\nกรุณาตรวจสอบการเชื่อมต่ออินเทอร์เน็ตของคุณและลองใหม่อีกครั้ง';

  @override
  String get aboutOmi => 'เกี่ยวกับ Omi';

  @override
  String get privacyPolicy => 'นโยบายความเป็นส่วนตัว';

  @override
  String get visitWebsite => 'เยี่ยมชมเว็บไซต์';

  @override
  String get helpOrInquiries => 'ช่วยเหลือหรือสอบถาม?';

  @override
  String get joinCommunity => 'เข้าร่วมชุมชน!';

  @override
  String get deleteAccountTitle => 'ลบบัญชี';

  @override
  String get deleteAccountConfirm => 'คุณแน่ใจหรือไม่ว่าต้องการลบบัญชีของคุณ?';

  @override
  String get cannotBeUndone => 'การกระทำนี้ไม่สามารถยกเลิกได้';

  @override
  String get allDataErased => 'ความทรงจำและบทสนทนาของคุณจะถูกลบ';

  @override
  String get appsDisconnected => 'แอปและการผสานรวมของคุณจะถูกยกเลิกการเชื่อมต่อ';

  @override
  String get exportBeforeDelete => 'คุณสามารถส่งออกข้อมูลของคุณก่อนลบบัญชี แต่เมื่อลบแล้วจะไม่สามารถกู้คืนได้';

  @override
  String get deleteAccountCheckbox =>
      'ฉันเข้าใจว่าการลบบัญชีของฉันเป็นการถาวรและข้อมูลทั้งหมด รวมถึงความทรงจำและบทสนทนา จะสูญหายและไม่สามารถกู้คืนได้';

  @override
  String get areYouSure => 'คุณแน่ใจหรือไม่?';

  @override
  String get deleteAccountFinal =>
      'การดำเนินการนี้ไม่สามารถย้อนกลับได้และจะลบบัญชีของคุณและข้อมูลที่เกี่ยวข้องทั้งหมดอย่างถาวร คุณแน่ใจหรือไม่ว่าต้องการดำเนินการต่อ?';

  @override
  String get deleteNow => 'ลบเลย';

  @override
  String get goBack => 'กลับ';

  @override
  String get checkBoxToConfirm =>
      'กาเครื่องหมายในช่องเพื่อยืนยันว่าคุณเข้าใจว่าการลบบัญชีของคุณเป็นการถาวรและไม่สามารถย้อนกลับได้';

  @override
  String get profile => 'โปรไฟล์';

  @override
  String get name => 'ชื่อ';

  @override
  String get email => 'อีเมล';

  @override
  String get customVocabulary => 'คำศัพท์ที่กำหนดเอง';

  @override
  String get identifyingOthers => 'การระบุบุคคลอื่น';

  @override
  String get paymentMethods => 'วิธีการชำระเงิน';

  @override
  String get conversationDisplay => 'การแสดงการสนทนา';

  @override
  String get dataPrivacy => 'ความเป็นส่วนตัวของข้อมูล';

  @override
  String get userId => 'ID ผู้ใช้';

  @override
  String get notSet => 'ไม่ได้ตั้งค่า';

  @override
  String get userIdCopied => 'คัดลอกรหัสผู้ใช้ไปยังคลิปบอร์ดแล้ว';

  @override
  String get systemDefault => 'ค่าเริ่มต้นของระบบ';

  @override
  String get planAndUsage => 'แผนและการใช้งาน';

  @override
  String get offlineSync => 'ซิงค์ออฟไลน์';

  @override
  String get autoSync => 'ซิงค์อัตโนมัติ';

  @override
  String get autoSyncDescription => 'ซิงค์การบันทึกแบบออฟไลน์โดยอัตโนมัติเมื่ออุปกรณ์ของคุณเชื่อมต่อ';

  @override
  String get omiButtonActions => 'การทำงานของปุ่ม Omi';

  @override
  String get deviceSettings => 'การตั้งค่าอุปกรณ์';

  @override
  String get integrations => 'การเชื่อมต่อ';

  @override
  String get suggestFeature => 'เสนอฟีเจอร์';

  @override
  String get helpCenter => 'ศูนย์ช่วยเหลือ';

  @override
  String get developerSettings => 'การตั้งค่านักพัฒนา';

  @override
  String get getOmiForMac => 'ดาวน์โหลด Omi สำหรับ Mac';

  @override
  String get referralProgram => 'โปรแกรมแนะนำเพื่อน';

  @override
  String get signOut => 'ออกจากระบบ';

  @override
  String get appAndDeviceCopied => 'คัดลอกรายละเอียดแอปและอุปกรณ์แล้ว';

  @override
  String get wrapped2025 => 'สรุปปี 2025';

  @override
  String get yourPrivacyYourControl => 'ความเป็นส่วนตัวของคุณ อยู่ในการควบคุมของคุณ';

  @override
  String get learnMore => 'เรียนรู้เพิ่มเติม…';

  @override
  String get dataProtectionLevel => 'ระดับการปกป้องข้อมูล';

  @override
  String get appAccess => 'การเข้าถึงแอป';

  @override
  String get appAccessDesc => 'แอปต่อไปนี้สามารถเข้าถึงข้อมูลของคุณได้ แตะที่แอปเพื่อจัดการสิทธิ์';

  @override
  String get noAppsExternalAccess => 'ไม่มีแอปที่ติดตั้งซึ่งมีการเข้าถึงข้อมูลของคุณจากภายนอก';

  @override
  String get deviceName => 'ชื่ออุปกรณ์';

  @override
  String get deviceId => 'ID อุปกรณ์';

  @override
  String get firmware => 'เฟิร์มแวร์';

  @override
  String get sdCardSync => 'ซิงค์การ์ด SD';

  @override
  String get hardwareRevision => 'เวอร์ชันฮาร์ดแวร์';

  @override
  String get modelNumber => 'หมายเลขรุ่น';

  @override
  String get manufacturer => 'ผู้ผลิต';

  @override
  String get doubleTap => 'แตะสองครั้ง';

  @override
  String get ledBrightness => 'ความสว่าง LED';

  @override
  String get micGain => 'ระดับไมโครโฟน';

  @override
  String get disconnect => 'ตัดการเชื่อมต่อ';

  @override
  String get forgetDevice => 'ลืมอุปกรณ์';

  @override
  String get chargingIssues => 'ปัญหาการชาร์จ';

  @override
  String get disconnectDevice => 'ตัดการเชื่อมต่ออุปกรณ์';

  @override
  String get unpairDevice => 'ยกเลิกการจับคู่อุปกรณ์';

  @override
  String get unpairAndForget => 'ยกเลิกการจับคู่และลืมอุปกรณ์';

  @override
  String get deviceDisconnectedMessage => 'Omi ของคุณถูกตัดการเชื่อมต่อแล้ว 😔';

  @override
  String get deviceUnpairedMessage =>
      'ยกเลิกการจับคู่อุปกรณ์แล้ว ไปที่การตั้งค่า > Bluetooth และลืมอุปกรณ์เพื่อทำการยกเลิกการจับคู่ให้เสร็จสมบูรณ์';

  @override
  String get unpairDialogTitle => 'ยกเลิกการจับคู่อุปกรณ์';

  @override
  String get unpairDialogMessage =>
      'นี่จะยกเลิกการจับคู่อุปกรณ์เพื่อให้สามารถเชื่อมต่อกับโทรศัพท์เครื่องอื่นได้ คุณจะต้องไปที่การตั้งค่า > Bluetooth และลืมอุปกรณ์เพื่อทำกระบวนการให้เสร็จสมบูรณ์';

  @override
  String get deviceLastKnownLocation => 'ตำแหน่งล่าสุดที่ทราบ';

  @override
  String get deviceApproximateLocation => 'ตำแหน่งล่าสุดโดยประมาณ';

  @override
  String deviceLastSeenWhen(String when) {
    return 'เห็นล่าสุด $when';
  }

  @override
  String get deviceLastSeenJustNow => 'เห็นล่าสุดเมื่อสักครู่';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'บันทึกตำแหน่งไว้เมื่อ $when ก่อนที่อุปกรณ์จะตัดการเชื่อมต่อ';
  }

  @override
  String get openInMaps => 'เปิดในแผนที่';

  @override
  String get deviceSaveLastLocation => 'บันทึกตำแหน่งล่าสุด';

  @override
  String get deviceSaveLastLocationDesc =>
      'อนุญาตให้เข้าถึงตำแหน่งเพื่อดูว่าครั้งหน้าอุปกรณ์ของคุณจะตัดการเชื่อมต่อที่ใด';

  @override
  String get deviceNotConnected => 'ไม่ได้เชื่อมต่ออุปกรณ์';

  @override
  String get connectDeviceMessage => 'เชื่อมต่ออุปกรณ์ Omi ของคุณเพื่อเข้าถึง\nการตั้งค่าและการปรับแต่งอุปกรณ์';

  @override
  String get deviceInfoSection => 'ข้อมูลอุปกรณ์';

  @override
  String get customizationSection => 'การปรับแต่ง';

  @override
  String get hardwareSection => 'ฮาร์ดแวร์';

  @override
  String get v2Undetected => 'การซิงค์แบบออฟไลน์ไม่พร้อมใช้งาน';

  @override
  String get v2UndetectedMessage =>
      'การซิงค์แบบออฟไลน์ต้องใช้อุปกรณ์ Omi ที่เชื่อมต่อและมีพื้นที่จัดเก็บข้อมูลการ์ด SD อุปกรณ์ปัจจุบันของคุณไม่รองรับฟีเจอร์นี้';

  @override
  String get endConversation => 'จบบทสนทนา';

  @override
  String get pauseResume => 'หยุดชั่วคราว/ดำเนินการต่อ';

  @override
  String get starConversation => 'ติดดาวบทสนทนา';

  @override
  String get doubleTapAction => 'การดำเนินการแตะสองครั้ง';

  @override
  String get endAndProcess => 'จบและประมวลผลบทสนทนา';

  @override
  String get pauseResumeRecording => 'หยุดชั่วคราว/ดำเนินการบันทึกต่อ';

  @override
  String get starOngoing => 'ติดดาวบทสนทนาที่กำลังดำเนินการ';

  @override
  String get off => 'ปิด';

  @override
  String get max => 'สูงสุด';

  @override
  String get mute => 'ปิดเสียง';

  @override
  String get quiet => 'เงียบ';

  @override
  String get normal => 'ปกติ';

  @override
  String get high => 'สูง';

  @override
  String get micGainDescMuted => 'ไมโครโฟนถูกปิดเสียง';

  @override
  String get micGainDescLow => 'เงียบมาก - สำหรับสภาพแวดล้อมที่เสียงดัง';

  @override
  String get micGainDescModerate => 'เงียบ - สำหรับเสียงรบกวนปานกลาง';

  @override
  String get micGainDescNeutral => 'กลางๆ - การบันทึกที่สมดุล';

  @override
  String get micGainDescSlightlyBoosted => 'เพิ่มขึ้นเล็กน้อย - การใช้งานปกติ';

  @override
  String get micGainDescBoosted => 'เพิ่มขึ้น - สำหรับสภาพแวดล้อมที่เงียบ';

  @override
  String get micGainDescHigh => 'สูง - สำหรับเสียงที่ไกลหรือเบา';

  @override
  String get micGainDescVeryHigh => 'สูงมาก - สำหรับแหล่งเสียงที่เงียบมาก';

  @override
  String get micGainDescMax => 'สูงสุด - ใช้ด้วยความระมัดระวัง';

  @override
  String get developerSettingsTitle => 'การตั้งค่านักพัฒนา';

  @override
  String get saving => 'กำลังบันทึก…';

  @override
  String get beta => 'เบต้า';

  @override
  String get transcription => 'การถอดเสียง';

  @override
  String get conversationTimeout => 'หมดเวลาบทสนทนา';

  @override
  String get conversationTimeoutConfig => 'Omi จะรอในความเงียบนานเท่าใดก่อนจบการสนทนา';

  @override
  String get importData => 'นำเข้าข้อมูล';

  @override
  String get debugDiagnostics => 'การแก้ไขจุดบกพร่องและการวินิจฉัย';

  @override
  String get endpointUrl => 'URL ปลายทาง';

  @override
  String get noApiKeys => 'ยังไม่มีคีย์ API';

  @override
  String get createKeyToStart => 'สร้างคีย์เพื่อเริ่มต้น';

  @override
  String get createKey => 'สร้างคีย์';

  @override
  String get docs => 'เอกสาร';

  @override
  String get yourOmiInsights => 'ข้อมูลเชิงลึก Omi ของคุณ';

  @override
  String get today => 'วันนี้';

  @override
  String get thisMonth => 'เดือนนี้';

  @override
  String get thisYear => 'ปีนี้';

  @override
  String get allTime => 'ตลอดเวลา';

  @override
  String get noActivityYet => 'ยังไม่มีกิจกรรม';

  @override
  String get startConversationToSeeInsights => 'เริ่มบทสนทนากับ Omi\nเพื่อดูข้อมูลเชิงลึกการใช้งานของคุณที่นี่';

  @override
  String get listening => 'การฟัง';

  @override
  String get listeningSubtitle => 'เวลารวมที่ Omi ฟังอย่างกระตือรือร้น';

  @override
  String get understanding => 'การเข้าใจ';

  @override
  String get providing => 'การให้บริการ';

  @override
  String get providingSubtitle => 'งานและบันทึก จับได้โดยอัตโนมัติ';

  @override
  String get remembering => 'การจดจำ';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'จัดการแผน';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'แผนของคุณจะยกเลิกในวันที่ $date';
  }

  @override
  String get basicPlan => 'แผนฟรี';

  @override
  String usageLimitMessage(String used, int limit) {
    return 'ใช้ไป $used จาก $limit นาที';
  }

  @override
  String get upgrade => 'อัปเกรด';

  @override
  String get upgradeToUnlimited => 'อัปเกรดเป็น Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'แผนของคุณรวม $limit นาทีฟรีต่อเดือน อัปเกรดเพื่อใช้งานแบบไม่จำกัด';
  }

  @override
  String get shareStatsMessage => 'แชร์สถิติ Omi ของฉัน! (omi.me - ผู้ช่วย AI ที่เปิดอยู่ตลอดเวลา)';

  @override
  String get sharePeriodToday => 'วันนี้ Omi ได้:';

  @override
  String get sharePeriodMonth => 'เดือนนี้ Omi ได้:';

  @override
  String get sharePeriodYear => 'ปีนี้ Omi ได้:';

  @override
  String get sharePeriodAllTime => 'จนถึงตอนนี้ Omi ได้:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 ฟังเป็นเวลา $minutes นาที';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 เข้าใจ $words คำ';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ ให้ข้อมูลเชิงลึก $count รายการ';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 จำความทรงจำ $count รายการ';
  }

  @override
  String get debugLogs => 'บันทึกการแก้ไขข้อบกพร่อง';

  @override
  String get debugLogsAutoDelete => 'ลบอัตโนมัติหลังจาก 3 วัน';

  @override
  String get noLogFilesFound => 'ไม่พบไฟล์บันทึก';

  @override
  String get omiDebugLog => 'บันทึกการแก้ไขจุดบกพร่อง Omi';

  @override
  String get logShared => 'แชร์บันทึกแล้ว';

  @override
  String get selectLogFile => 'เลือกไฟล์บันทึก';

  @override
  String get shareLogs => 'แชร์บันทึก';

  @override
  String get debugLogCleared => 'ล้างบันทึกการแก้ไขจุดบกพร่องแล้ว';

  @override
  String get exportStarted => 'เริ่มการส่งออกแล้ว อาจใช้เวลาสักครู่…';

  @override
  String get exportAllData => 'ส่งออกข้อมูลทั้งหมด';

  @override
  String get exportDataDesc => 'ส่งออกบทสนทนาเป็นไฟล์ JSON';

  @override
  String get exportedConversations => 'บทสนทนาที่ส่งออกจาก Omi';

  @override
  String get exportShared => 'แชร์การส่งออกแล้ว';

  @override
  String get deleteKnowledgeGraphTitle => 'ลบกราฟความรู้?';

  @override
  String get knowledgeGraphDeleted => 'ลบกราฟความรู้แล้ว';

  @override
  String deleteGraphFailed(String error) {
    return 'ไม่สามารถลบกราฟ: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'ลบกราฟความรู้';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'เซิร์ฟเวอร์ MCP';

  @override
  String get mcpServerDesc => 'เชื่อมต่อผู้ช่วย AI กับข้อมูลของคุณ';

  @override
  String get serverUrl => 'URL เซิร์ฟเวอร์';

  @override
  String get urlCopied => 'คัดลอก URL แล้ว';

  @override
  String get apiKeyAuth => 'การยืนยันตัวตนด้วยคีย์ API';

  @override
  String get header => 'ส่วนหัว';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'Client ID';

  @override
  String get clientSecret => 'Client Secret';

  @override
  String get useMcpApiKey => 'ใช้คีย์ API MCP ของคุณ';

  @override
  String get webhooks => 'เว็บฮุก';

  @override
  String get conversationEvents => 'เหตุการณ์การสนทนา';

  @override
  String get newConversationCreated => 'สร้างบทสนทนาใหม่แล้ว';

  @override
  String get realtimeTranscript => 'ถอดความแบบเรียลไทม์';

  @override
  String get transcriptReceived => 'ได้รับบันทึกเสียงแล้ว';

  @override
  String get audioBytes => 'ไบต์เสียง';

  @override
  String get audioDataReceived => 'ได้รับข้อมูลเสียงแล้ว';

  @override
  String get intervalSeconds => 'ช่วงเวลา (วินาที)';

  @override
  String get daySummary => 'สรุปรายวัน';

  @override
  String get summaryGenerated => 'สร้างสรุปแล้ว';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'คัดลอกการกำหนดค่า';

  @override
  String get configCopied => 'คัดลอกการกำหนดค่าไปยังคลิปบอร์ดแล้ว';

  @override
  String get listeningMins => 'การฟัง (นาที)';

  @override
  String get understandingWords => 'การเข้าใจ (คำ)';

  @override
  String get insights => 'ข้อมูลเชิงลึก';

  @override
  String get memories => 'ความทรงจำ';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return 'ใช้ไป $used จาก $limit นาทีในเดือนนี้';
  }

  @override
  String get visibility => 'การมองเห็น';

  @override
  String get visibilitySubtitle => 'ควบคุมว่าบทสนทนาใดจะปรากฏในรายการของคุณ';

  @override
  String get showShortConversations => 'แสดงบทสนทนาสั้น';

  @override
  String get showShortConversationsDesc => 'แสดงบทสนทนาที่สั้นกว่าเกณฑ์';

  @override
  String get showDiscardedConversations => 'แสดงบทสนทนาที่กรองแล้ว';

  @override
  String get showDiscardedConversationsDesc =>
      'รวมบทสนทนาที่กรองแล้วและบทสนทนาที่มีเสียงรบกวนจากเบื้องหลังไว้ในหน้าหลัก';

  @override
  String get shortConversationThreshold => 'เกณฑ์บทสนทนาสั้น';

  @override
  String get shortConversationThresholdSubtitle => 'บทสนทนาที่สั้นกว่านี้จะถูกซ่อนเว้นแต่จะเปิดใช้งานด้านบน';

  @override
  String get durationThreshold => 'เกณฑ์ระยะเวลา';

  @override
  String get durationThresholdDesc => 'ซ่อนบทสนทนาที่สั้นกว่านี้';

  @override
  String minLabel(int count) {
    return '$count นาที';
  }

  @override
  String get customVocabularyTitle => 'คำศัพท์ที่กำหนดเอง';

  @override
  String get addWords => 'เพิ่มคำ';

  @override
  String get addWordsDesc => 'ชื่อ คำศัพท์ หรือคำที่ไม่ธรรมดา';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'เชื่อมต่อ';

  @override
  String get comingSoon => 'เร็วๆ นี้';

  @override
  String get integrationsFooter => 'เชื่อมต่อแอปของคุณเพื่อดูข้อมูลและตัวชี้วัดในแชท';

  @override
  String get completeAuthInBrowser => 'กรุณายืนยันตัวตนในเบราว์เซอร์ของคุณ เมื่อเสร็จแล้วกลับมาที่แอป';

  @override
  String failedToStartAuth(String appName) {
    return 'ไม่สามารถเริ่มการยืนยันตัวตน $appName ได้';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'ตัดการเชื่อมต่อ $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'คุณเชื่อมต่อ $appName ใหม่ได้ทุกเมื่อ';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'ตัดการเชื่อมต่อจาก $appName แล้ว';
  }

  @override
  String get failedToDisconnect => 'ตัดการเชื่อมต่อไม่สำเร็จ';

  @override
  String connectTo(String appName) {
    return 'เชื่อมต่อกับ $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'คุณต้องอนุญาตให้ Omi เข้าถึงข้อมูล $appName ของคุณ ระบบจะเปิดเบราว์เซอร์เพื่อยืนยันตัวตน';
  }

  @override
  String get continueAction => 'ดำเนินการต่อ';

  @override
  String get languageTitle => 'ภาษา';

  @override
  String get primaryLanguage => 'ภาษาหลัก';

  @override
  String get automaticTranslation => 'แปลภาษาอัตโนมัติ';

  @override
  String get detectLanguages => 'ตรวจจับมากกว่า 10 ภาษา';

  @override
  String get authorizeSavingRecordings => 'อนุญาตให้บันทึกการอัด';

  @override
  String get thanksForAuthorizing => 'ขอบคุณสำหรับการอนุญาต!';

  @override
  String get needYourPermission => 'เราต้องการความยินยอมจากคุณ';

  @override
  String get alreadyGavePermission => 'คุณได้อนุญาตให้เราบันทึกการอัดของคุณแล้ว นี่คือเหตุผลที่เราต้องการ:';

  @override
  String get wouldLikePermission => 'เราต้องการความยินยอมในการบันทึกเสียงของคุณ นี่คือเหตุผล:';

  @override
  String get improveSpeechProfile => 'ปรับปรุงโปรไฟล์เสียงของคุณ';

  @override
  String get improveSpeechProfileDesc => 'เราใช้การบันทึกเพื่อฝึกและปรับปรุงโปรไฟล์เสียงส่วนบุคคลของคุณ';

  @override
  String get trainFamilyProfiles => 'ฝึกโปรไฟล์สำหรับเพื่อนและครอบครัว';

  @override
  String get trainFamilyProfilesDesc => 'การบันทึกของคุณช่วยให้เราจดจำและสร้างโปรไฟล์สำหรับเพื่อนและครอบครัวของคุณ';

  @override
  String get enhanceTranscriptAccuracy => 'เพิ่มความแม่นยำของการถอดเสียง';

  @override
  String get legalNotice =>
      'ประกาศทางกฎหมาย: ความถูกต้องตามกฎหมายในการบันทึกและจัดเก็บข้อมูลเสียงอาจแตกต่างกันไปตามสถานที่และวิธีที่คุณใช้ฟีเจอร์นี้ เป็นความรับผิดชอบของคุณที่จะต้องปฏิบัติตามกฎหมายและข้อบังคับในพื้นที่';

  @override
  String get alreadyAuthorized => 'อนุญาตแล้ว';

  @override
  String get authorize => 'อนุญาต';

  @override
  String get revokeAuthorization => 'เพิกถอนการอนุญาต';

  @override
  String get authorizationSuccessful => 'อนุญาตสำเร็จ!';

  @override
  String get failedToAuthorize => 'อนุญาตไม่สำเร็จ กรุณาลองอีกครั้ง';

  @override
  String get authorizationRevoked => 'เพิกถอนการอนุญาตแล้ว';

  @override
  String get recordingsDeleted => 'ลบการบันทึกแล้ว';

  @override
  String get failedToRevoke => 'เพิกถอนการอนุญาตไม่สำเร็จ กรุณาลองอีกครั้ง';

  @override
  String get permissionRevokedTitle => 'เพิกถอนการอนุญาต';

  @override
  String get permissionRevokedMessage => 'คุณต้องการให้เราลบการบันทึกที่มีอยู่ทั้งหมดของคุณด้วยหรือไม่?';

  @override
  String get yes => 'ใช่';

  @override
  String get editName => 'แก้ไขชื่อ';

  @override
  String get howShouldOmiCallYou => 'Omi ควรเรียกคุณว่าอะไร?';

  @override
  String get enterYourName => 'ใส่ชื่อของคุณ';

  @override
  String get nameCannotBeEmpty => 'ชื่อต้องไม่ว่างเปล่า';

  @override
  String get nameUpdatedSuccessfully => 'อัปเดตชื่อสำเร็จ!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'อ่านปฏิทินที่เลือก กิจกรรมใหม่จะใช้ $calendar';
  }

  @override
  String get calendarSettings => 'การตั้งค่าปฏิทิน';

  @override
  String get calendarProviders => 'ผู้ให้บริการปฏิทิน';

  @override
  String get macOsCalendar => 'ปฏิทิน macOS';

  @override
  String get connectMacOsCalendar => 'เชื่อมต่อปฏิทิน macOS ในเครื่องของคุณ';

  @override
  String get googleCalendar => 'ปฏิทิน Google';

  @override
  String get syncGoogleAccount => 'ซิงค์กับบัญชี Google ของคุณ';

  @override
  String get showMeetingsMenuBar => 'แสดงการประชุมที่กำลังจะมาถึงในแถบเมนู';

  @override
  String get showMeetingsMenuBarDesc => 'แสดงการประชุมถัดไปและเวลาที่เหลือก่อนเริ่มในแถบเมนู macOS';

  @override
  String get showEventsNoParticipants => 'แสดงกิจกรรมที่ไม่มีผู้เข้าร่วม';

  @override
  String get showEventsNoParticipantsDesc =>
      'เมื่อเปิดใช้งาน Coming Up จะแสดงกิจกรรมที่ไม่มีผู้เข้าร่วมหรือลิงก์วิดีโอ';

  @override
  String get yourMeetings => 'การประชุมของคุณ';

  @override
  String get refresh => 'รีเฟรช';

  @override
  String get noUpcomingMeetings => 'ไม่มีการประชุมที่กำลังจะมาถึง';

  @override
  String get checkingNextDays => 'ตรวจสอบ 30 วันถัดไป';

  @override
  String get tomorrow => 'พรุ่งนี้';

  @override
  String get googleCalendarComingSoon => 'การผสานรวมปฏิทิน Google เร็วๆ นี้!';

  @override
  String connectedAsUser(String userId) {
    return 'เชื่อมต่อในชื่อผู้ใช้: $userId';
  }

  @override
  String get defaultWorkspace => 'พื้นที่ทำงานเริ่มต้น';

  @override
  String get tasksCreatedInWorkspace => 'งานจะถูกสร้างในพื้นที่ทำงานนี้';

  @override
  String get defaultProjectOptional => 'โปรเจกต์เริ่มต้น (ไม่บังคับ)';

  @override
  String get leaveUnselectedTasks => 'เว้นว่างไว้เพื่อสร้างงานโดยไม่มีโปรเจกต์';

  @override
  String get noProjectsInWorkspace => 'ไม่พบโปรเจกต์ในพื้นที่ทำงานนี้';

  @override
  String get conversationTimeoutDesc => 'เลือกระยะเวลาที่จะรอในความเงียบก่อนสิ้นสุดบทสนทนาอัตโนมัติ:';

  @override
  String get timeout2Minutes => '2 นาที';

  @override
  String get timeout2MinutesDesc => 'สิ้นสุดบทสนทนาหลังจากเงียบ 2 นาที';

  @override
  String get timeout5Minutes => '5 นาที';

  @override
  String get timeout5MinutesDesc => 'สิ้นสุดบทสนทนาหลังจากเงียบ 5 นาที';

  @override
  String get timeout10Minutes => '10 นาที';

  @override
  String get timeout10MinutesDesc => 'สิ้นสุดบทสนทนาหลังจากเงียบ 10 นาที';

  @override
  String get timeout30Minutes => '30 นาที';

  @override
  String get timeout30MinutesDesc => 'สิ้นสุดบทสนทนาหลังจากเงียบ 30 นาที';

  @override
  String get timeout4Hours => '4 ชั่วโมง';

  @override
  String get timeout4HoursDesc => 'สิ้นสุดบทสนทนาหลังจากเงียบ 4 ชั่วโมง';

  @override
  String get conversationEndAfterHours => 'บทสนทนาจะสิ้นสุดหลังจากเงียบ 4 ชั่วโมง';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'บทสนทนาจะสิ้นสุดหลังจากเงียบ $minutes นาที';
  }

  @override
  String get tellUsPrimaryLanguage => 'บอกเราถึงภาษาหลักของคุณ';

  @override
  String get languageForTranscription => 'Omi ใช้ภาษานี้สำหรับการถอดเสียง สรุป และความทรงจำ';

  @override
  String get singleLanguageModeInfo => 'โหมดภาษาเดียวถูกเปิดใช้งาน การแปลภาษาถูกปิดเพื่อความแม่นยำที่สูงขึ้น';

  @override
  String get searchLanguageHint => 'ค้นหาภาษาตามชื่อหรือรหัส';

  @override
  String get noLanguagesFound => 'ไม่พบภาษา';

  @override
  String get skip => 'ข้าม';

  @override
  String languageSetTo(String language) {
    return 'ตั้งค่าภาษาเป็น $language';
  }

  @override
  String get failedToSetLanguage => 'ตั้งค่าภาษาไม่สำเร็จ';

  @override
  String appSettings(String appName) {
    return 'การตั้งค่า $appName';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'ตัดการเชื่อมต่อจาก $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'การดำเนินการนี้จะลบการยืนยันตัวตน $appName ของคุณ คุณจะต้องเชื่อมต่อใหม่เพื่อใช้งานอีกครั้ง';
  }

  @override
  String connectedToApp(String appName) {
    return 'เชื่อมต่อกับ $appName แล้ว';
  }

  @override
  String get account => 'บัญชี';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'งานของคุณจะถูกซิงค์ไปยังบัญชี $appName ของคุณ';
  }

  @override
  String get defaultSpace => 'พื้นที่เริ่มต้น';

  @override
  String get selectSpaceInWorkspace => 'เลือกพื้นที่ในพื้นที่ทำงานของคุณ';

  @override
  String get noSpacesInWorkspace => 'ไม่พบพื้นที่ในพื้นที่ทำงานนี้';

  @override
  String get defaultList => 'รายการเริ่มต้น';

  @override
  String get tasksAddedToList => 'งานจะถูกเพิ่มลงในรายการนี้';

  @override
  String get noListsInSpace => 'ไม่พบรายการในพื้นที่นี้';

  @override
  String failedToLoadRepos(String error) {
    return 'โหลดที่เก็บไม่สำเร็จ: $error';
  }

  @override
  String get defaultRepoSaved => 'บันทึกที่เก็บเริ่มต้นแล้ว';

  @override
  String get failedToSaveDefaultRepo => 'บันทึกที่เก็บเริ่มต้นไม่สำเร็จ';

  @override
  String get defaultRepository => 'ที่เก็บเริ่มต้น';

  @override
  String get selectDefaultRepoDesc =>
      'เลือกที่เก็บเริ่มต้นสำหรับสร้าง issue คุณยังสามารถระบุที่เก็บอื่นได้เมื่อสร้าง issue';

  @override
  String get noReposFound => 'ไม่พบที่เก็บ';

  @override
  String get private => 'ส่วนตัว';

  @override
  String updatedDate(String date) {
    return 'อัปเดต $date';
  }

  @override
  String get yesterday => 'เมื่อวาน';

  @override
  String daysAgo(int count) {
    return '$count วันที่แล้ว';
  }

  @override
  String get oneWeekAgo => '1 สัปดาห์ที่แล้ว';

  @override
  String weeksAgo(int count) {
    return '$count สัปดาห์ที่แล้ว';
  }

  @override
  String get oneMonthAgo => '1 เดือนที่แล้ว';

  @override
  String monthsAgo(int count) {
    return '$count เดือนที่แล้ว';
  }

  @override
  String get issuesCreatedInRepo => 'Issue จะถูกสร้างในที่เก็บเริ่มต้นของคุณ';

  @override
  String get taskIntegrations => 'การผสานรวมงาน';

  @override
  String get configureSettings => 'กำหนดการตั้งค่า';

  @override
  String get completeAuthBrowser => 'กรุณายืนยันตัวตนในเบราว์เซอร์ของคุณ เมื่อเสร็จแล้วกลับมาที่แอป';

  @override
  String failedToStartAppAuth(String appName) {
    return 'เริ่มการยืนยันตัวตน $appName ไม่สำเร็จ';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'เชื่อมต่อกับ $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'คุณต้องอนุญาตให้ Omi สร้างงานในบัญชี $appName ของคุณ ระบบจะเปิดเบราว์เซอร์เพื่อยืนยันตัวตน';
  }

  @override
  String get continueButton => 'ดำเนินการต่อ';

  @override
  String appIntegration(String appName) {
    return 'การผสานรวม $appName';
  }

  @override
  String integrationComingSoon(String appName) {
    return 'ยังไม่รองรับ $appName';
  }

  @override
  String get gotIt => 'เข้าใจแล้ว';

  @override
  String get tasksExportedOneApp => 'สามารถส่งออกงานไปยังแอปหนึ่งแอปในแต่ละครั้ง';

  @override
  String get completeYourUpgrade => 'ดำเนินการอัปเกรดของคุณให้เสร็จสมบูรณ์';

  @override
  String get importConfiguration => 'นำเข้าการกำหนดค่า';

  @override
  String get exportConfiguration => 'ส่งออกการกำหนดค่า';

  @override
  String get bringYourOwn => 'นำของคุณเองมาใช้';

  @override
  String get payYourSttProvider => 'ฟรีใน Omi คุณจ่ายให้ผู้ให้บริการถอดเสียงโดยตรง';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'ต้องระบุ Host';

  @override
  String get validPortRequired => 'ต้องระบุพอร์ตที่ถูกต้อง';

  @override
  String get validWebsocketUrlRequired => 'ต้องระบุ URL WebSocket ที่ถูกต้อง (wss://)';

  @override
  String get apiUrlRequired => 'ต้องระบุ API URL';

  @override
  String get apiKeyRequired => 'ต้องระบุ API key';

  @override
  String get invalidJsonConfig => 'การกำหนดค่า JSON ไม่ถูกต้อง';

  @override
  String errorSaving(String error) {
    return 'ข้อผิดพลาดในการบันทึก: $error';
  }

  @override
  String get configCopiedToClipboard => 'คัดลอกการกำหนดค่าไปยังคลิปบอร์ดแล้ว';

  @override
  String get pasteJsonConfig => 'วางการกำหนดค่า JSON ของคุณด้านล่าง:';

  @override
  String get addApiKeyAfterImport => 'คุณจะต้องเพิ่ม API key ของคุณเองหลังจากนำเข้า';

  @override
  String get paste => 'วาง';

  @override
  String get import => 'นำเข้า';

  @override
  String get invalidProviderInConfig => 'ผู้ให้บริการในการกำหนดค่าไม่ถูกต้อง';

  @override
  String importedConfig(String providerName) {
    return 'นำเข้าการกำหนดค่า $providerName แล้ว';
  }

  @override
  String invalidJson(String error) {
    return 'JSON ไม่ถูกต้อง: $error';
  }

  @override
  String get provider => 'ผู้ให้บริการ';

  @override
  String get live => 'สด';

  @override
  String get onDevice => 'บนอุปกรณ์';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'ใส่ endpoint HTTP ของ STT ของคุณ';

  @override
  String get websocketUrl => 'URL WebSocket';

  @override
  String get enterLiveSttWebsocket => 'ใส่ endpoint WebSocket ของ STT แบบสดของคุณ';

  @override
  String get apiKey => 'คีย์ API';

  @override
  String get enterApiKey => 'ใส่ API key ของคุณ';

  @override
  String get storedLocallyNeverShared =>
      'คีย์ API จะจัดเก็บไว้ในโทรศัพท์เครื่องนี้และส่งไปยังผู้ให้บริการถอดเสียงของคุณ';

  @override
  String get host => 'Host';

  @override
  String get port => 'พอร์ต';

  @override
  String get advanced => 'ขั้นสูง';

  @override
  String get configuration => 'การกำหนดค่า';

  @override
  String get requestConfiguration => 'การกำหนดค่าคำขอ';

  @override
  String get responseSchema => 'โครงสร้างการตอบกลับ';

  @override
  String get modified => 'แก้ไขแล้ว';

  @override
  String get resetRequestConfig => 'รีเซ็ตการกำหนดค่าคำขอเป็นค่าเริ่มต้น';

  @override
  String get logs => 'บันทึก';

  @override
  String get logsCopied => 'คัดลอกบันทึกแล้ว';

  @override
  String get noLogsYet => 'ยังไม่มีบันทึก บันทึกอะไรสักอย่างเพื่อดูคำขอที่ส่งไปยังผู้ให้บริการถอดเสียงของคุณ';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device บันทึกเป็นรูปแบบที่ผู้ให้บริการนี้อ่านไม่ได้ ($reason) ดังนั้นจะใช้การถอดเสียงของ Omi แทน';
  }

  @override
  String get omiTranscription => 'การถอดเสียง Omi';

  @override
  String get instantSpeakerLabels => 'ติดป้ายผู้พูดทันที';

  @override
  String get languageTranslation => 'แปลมากกว่า 100 ภาษา';

  @override
  String get autoLanguageDetection => 'ตรวจจับภาษาอัตโนมัติ';

  @override
  String get saveChanges => 'บันทึกการเปลี่ยนแปลง';

  @override
  String get resetToDefault => 'รีเซ็ตเป็นค่าเริ่มต้น';

  @override
  String get viewTemplate => 'ดูเทมเพลต';

  @override
  String get trySomethingLike => 'ลองอะไรแบบนี้…';

  @override
  String get tryIt => 'ลองดู';

  @override
  String get creatingPlan => 'กำลังสร้างแผน';

  @override
  String get developingLogic => 'กำลังพัฒนาตรรกะ';

  @override
  String get designingApp => 'กำลังออกแบบแอป';

  @override
  String get generatingIconStep => 'กำลังสร้างไอคอน';

  @override
  String get finalTouches => 'ตกแต่งขั้นสุดท้าย';

  @override
  String get processing => 'กำลังประมวลผล';

  @override
  String get features => 'ฟีเจอร์';

  @override
  String get creatingYourApp => 'กำลังสร้างแอปของคุณ…';

  @override
  String get generatingIcon => 'กำลังสร้างไอคอน…';

  @override
  String get whatShouldWeMake => 'เราควรสร้างอะไร?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'คำอธิบาย';

  @override
  String get publicLabel => 'สาธารณะ';

  @override
  String get privateLabel => 'ส่วนตัว';

  @override
  String get free => 'ฟรี';

  @override
  String get perMonth => '/ เดือน';

  @override
  String get tailoredConversationSummaries => 'สรุปบทสนทนาที่ปรับแต่งได้';

  @override
  String get customChatbotPersonality => 'บุคลิกแชทบอทที่กำหนดเอง';

  @override
  String get makePublic => 'เปลี่ยนเป็นสาธารณะ';

  @override
  String get anyoneCanDiscover => 'ทุกคนสามารถค้นพบแอปของคุณได้';

  @override
  String get onlyYouCanUse => 'เฉพาะคุณเท่านั้นที่สามารถใช้แอปนี้ได้';

  @override
  String get paidApp => 'แอปแบบชำระเงิน';

  @override
  String get usersPayToUse => 'ผู้ใช้จ่ายเงินเพื่อใช้แอปของคุณ';

  @override
  String get freeForEveryone => 'ฟรีสำหรับทุกคน';

  @override
  String get perMonthLabel => '/ เดือน';

  @override
  String get creating => 'กำลังสร้าง…';

  @override
  String get createApp => 'สร้างแอป';

  @override
  String get searchingForDevices => 'กำลังค้นหาอุปกรณ์';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'อุปกรณ์',
      one: 'อุปกรณ์',
    );
    return 'พบ $count $_temp0 ใกล้ๆ นี้';
  }

  @override
  String get pairingSuccessful => 'เชื่อมต่อสำเร็จแล้ว!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'เชื่อมต่อกับ Apple Watch ไม่สำเร็จ: $error';
  }

  @override
  String get dontShowAgain => 'ไม่ต้องแสดงอีก';

  @override
  String get iUnderstand => 'เข้าใจแล้ว';

  @override
  String get enableBluetooth => 'เปิดใช้งาน Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi ต้องการ Bluetooth เพื่อเชื่อมต่อกับอุปกรณ์สวมใส่ของคุณ กรุณาเปิดใช้งาน Bluetooth แล้วลองอีกครั้ง';

  @override
  String get contactSupport => 'ติดต่อฝ่ายสนับสนุน?';

  @override
  String get connectLater => 'เชื่อมต่อภายหลัง';

  @override
  String get grantPermissions => 'ให้สิทธิ์';

  @override
  String get backgroundActivity => 'กิจกรรมพื้นหลัง';

  @override
  String get backgroundActivityDesc => 'Omi สามารถบันทึกต่อเนื่องได้แม้หน้าจอปิดอยู่หรือคุณใช้แอปอื่นอยู่';

  @override
  String get locationAccess => 'การเข้าถึงตำแหน่ง';

  @override
  String get locationAccessDesc => 'เพื่อให้ Omi บันทึกได้ว่าบทสนทนาของคุณเกิดขึ้นที่ไหน';

  @override
  String get notifications => 'การแจ้งเตือน';

  @override
  String get notificationsDesc => 'เพื่อให้ Omi ส่งสรุปบทสนทนา การเตือนงาน และคำตอบจากแอปของคุณได้';

  @override
  String get locationServiceDisabled => 'บริการตำแหน่งถูกปิด';

  @override
  String get locationServiceDisabledDesc => 'บริการหาตำแหน่งปิดอยู่ในอุปกรณ์นี้ เปิดได้ในการตั้งค่า';

  @override
  String get backgroundLocationDenied => 'การเข้าถึงตำแหน่งพื้นหลังถูกปฏิเสธ';

  @override
  String get backgroundLocationDeniedDesc => 'กรุณาไปที่การตั้งค่าอุปกรณ์และตั้งค่าสิทธิ์ตำแหน่งเป็น \"อนุญาตเสมอ\"';

  @override
  String get lovingOmi => 'ชอบ Omi ไหม?';

  @override
  String get maybeLater => 'ไว้ทีหลัง';

  @override
  String get speechProfileIntro => 'Omi จำเป็นต้องเรียนรู้เป้าหมายและเสียงของคุณ คุณจะสามารถแก้ไขได้ในภายหลัง';

  @override
  String get getStarted => 'เริ่มต้น';

  @override
  String get allDone => 'เสร็จแล้ว!';

  @override
  String get skipThisQuestion => 'ข้ามคำถามนี้';

  @override
  String get skipForNow => 'ข้ามไปก่อน';

  @override
  String get connectionError => 'ข้อผิดพลาดในการเชื่อมต่อ';

  @override
  String get connectionErrorDesc =>
      'เชื่อมต่อกับเซิร์ฟเวอร์ไม่สำเร็จ กรุณาตรวจสอบการเชื่อมต่ออินเทอร์เน็ตของคุณและลองอีกครั้ง';

  @override
  String get invalidRecordingMultipleSpeakers => 'ตรวจพบการบันทึกที่ไม่ถูกต้อง';

  @override
  String get multipleSpeakersDesc =>
      'ดูเหมือนว่ามีผู้พูดหลายคนในการบันทึก กรุณาตรวจสอบให้แน่ใจว่าคุณอยู่ในสถานที่เงียบและลองอีกครั้ง';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'ตรวจพบคำพูดไม่เพียงพอ กรุณาพูดมากขึ้นและลองอีกครั้ง';

  @override
  String get invalidRecordingDesc => 'กรุณาตรวจสอบให้แน่ใจว่าคุณพูดอย่างน้อย 5 วินาทีและไม่เกิน 90 วินาที';

  @override
  String get areYouThere => 'คุณยังอยู่ไหม?';

  @override
  String get noSpeechDesc => 'เราตรวจไม่พบคำพูดใดๆ กรุณาตรวจสอบให้แน่ใจว่าคุณพูดอย่างน้อย 10 วินาทีและไม่เกิน 3 นาที';

  @override
  String get connectionLost => 'การเชื่อมต่อขาดหาย';

  @override
  String get connectionLostDesc => 'การเชื่อมต่อถูกขัดจังหวะ กรุณาตรวจสอบการเชื่อมต่ออินเทอร์เน็ตของคุณและลองอีกครั้ง';

  @override
  String get tryAgain => 'ลองอีกครั้ง';

  @override
  String get connectOmiOmiGlass => 'เชื่อมต่อ Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'ดำเนินการต่อโดยไม่มีอุปกรณ์';

  @override
  String get permissionsRequired => 'ต้องการสิทธิ์';

  @override
  String get permissionsRequiredDesc =>
      'แอปนี้ต้องการสิทธิ์ Bluetooth และตำแหน่งเพื่อทำงานอย่างถูกต้อง กรุณาเปิดใช้งานในการตั้งค่า';

  @override
  String get openSettings => 'เปิดการตั้งค่า';

  @override
  String get whatsYourName => 'คุณชื่ออะไร?';

  @override
  String get speakTranscribeSummarize => 'คุณพูด Omi จดบันทึกให้';

  @override
  String get signInWithApple => 'ลงชื่อเข้าใช้ด้วย Apple';

  @override
  String get signInWithGoogle => 'ลงชื่อเข้าใช้ด้วย Google';

  @override
  String get byContinuingAgree => 'การดำเนินการต่อแสดงว่าคุณยอมรับ ';

  @override
  String get termsOfUse => 'เงื่อนไขการใช้งาน';

  @override
  String get omiYourAiCompanion => 'Omi – เพื่อนคู่ใจ AI ของคุณ';

  @override
  String get captureEveryMoment => 'Omi บันทึกการสนทนาของคุณและ\nเขียนสรุปและสิ่งที่ต้องทำให้คุณ';

  @override
  String get appleWatchSetup => 'ตั้งค่า Apple Watch';

  @override
  String get permissionRequestedExclaim => 'กลับไปที่ Apple Watch ของคุณ';

  @override
  String get microphonePermission => 'ให้ Omi ได้ยินคุณ';

  @override
  String get permissionGrantedNow => 'เปิด Omi บน Apple Watch ของคุณ แล้วแตะดำเนินการต่อที่นี่';

  @override
  String get needMicrophonePermission =>
      'Omi ต้องการสิทธิ์เข้าถึงไมโครโฟนเพื่อบันทึกบทสนทนา แตะดำเนินการต่อ แล้วเลือกว่าจะอนุญาตการเข้าถึงบน iPhone ของคุณหรือไม่ หาก Omi ปิดลงบนนาฬิกาของคุณ ให้เปิดใหม่อีกครั้ง';

  @override
  String get grantPermissionButton => 'ดำเนินการต่อ';

  @override
  String get needHelp => 'ต้องการความช่วยเหลือ?';

  @override
  String get troubleshootingSteps =>
      'ติดตั้งและเปิด Omi บนนาฬิกาของคุณ อนุญาตสิทธิ์เข้าถึงไมโครโฟนหากต้องการบันทึกเสียง หากแอปปิดลง ให้เปิดใหม่ จากนั้นแตะดำเนินการต่อบน iPhone ของคุณ';

  @override
  String get recordingStartedSuccessfully => 'เริ่มบันทึกสำเร็จ!';

  @override
  String get permissionNotGrantedYet =>
      'Omi ยังต้องการสิทธิ์เข้าถึงไมโครโฟน ตรวจสอบการตั้งค่าของคุณ แล้วเปิด Omi บนนาฬิกาใหม่อีกครั้ง';

  @override
  String get errorRequestingPermission => 'ขอสิทธิ์เข้าถึงไมโครโฟนไม่สำเร็จ กรุณาลองใหม่';

  @override
  String get errorStartingRecording => 'ตรวจสอบการเชื่อมต่อ Apple Watch ไม่สำเร็จ กรุณาลองใหม่';

  @override
  String get selectPrimaryLanguage => 'เลือกภาษาหลักของคุณ';

  @override
  String get languageBenefits => 'Omi จะจดสิ่งที่คุณพูด และสร้างสรุปและความทรงจำเป็นภาษานี้';

  @override
  String get whatsYourPrimaryLanguage => 'ภาษาหลักของคุณคืออะไร?';

  @override
  String get selectYourLanguage => 'เลือกภาษาของคุณ';

  @override
  String get actionItemsTitle => 'งาน';

  @override
  String get actionItemsDescription => 'แตะเพื่อแก้ไข • กดค้างเพื่อเลือก • ปัดเพื่อดำเนินการ';

  @override
  String get tabToDo => 'ต้องทำ';

  @override
  String get tabDone => 'เสร็จแล้ว';

  @override
  String get tabOld => 'เก่า';

  @override
  String get emptyTodoMessage => '🎉 ทำทุกอย่างเสร็จแล้ว!\nไม่มีงานที่รอดำเนินการ';

  @override
  String get emptyDoneMessage => 'ยังไม่มีรายการที่เสร็จสมบูรณ์';

  @override
  String get emptyOldMessage => '✅ ไม่มีงานเก่า';

  @override
  String get noItems => 'ไม่มีรายการ';

  @override
  String get actionItemMarkedIncomplete => 'ทำเครื่องหมายงานเป็นยังไม่เสร็จสมบูรณ์';

  @override
  String get actionItemCompleted => 'ทำงานเสร็จแล้ว';

  @override
  String get deleteActionItemTitle => 'ลบงาน';

  @override
  String get deleteActionItemMessage => 'ลบงานนี้ไหม?';

  @override
  String get deleteSelectedItemsTitle => 'ลบรายการที่เลือก';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'ลบงานที่เลือก $count รายการ$s ไหม?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'ลบงาน \"$description\" แล้ว';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return 'ลบงาน $count รายการ$sแล้ว';
  }

  @override
  String get failedToDeleteItem => 'ลบงานไม่สำเร็จ';

  @override
  String get failedToDeleteItems => 'ลบรายการไม่สำเร็จ';

  @override
  String get failedToDeleteSomeItems => 'ลบบางรายการไม่สำเร็จ';

  @override
  String get welcomeActionItemsTitle => 'พร้อมสำหรับงาน';

  @override
  String get welcomeActionItemsDescription => 'AI ของคุณจะดึงงานจากบทสนทนาโดยอัตโนมัติ รายการจะปรากฏที่นี่เมื่อสร้าง';

  @override
  String get autoExtractionFeature => 'ดึงจากบทสนทนาอัตโนมัติ';

  @override
  String get editSwipeFeature => 'แตะเพื่อแก้ไข ปัดเพื่อทำให้เสร็จหรือลบ';

  @override
  String itemsSelected(int count) {
    return 'เลือกแล้ว $count รายการ';
  }

  @override
  String get selectAll => 'เลือกทั้งหมด';

  @override
  String get deleteSelected => 'ลบที่เลือก';

  @override
  String get searchMemories => 'ค้นหาความทรงจำ';

  @override
  String get memoryDeleted => 'ลบความทรงจำแล้ว';

  @override
  String get memoryHistoryPartial => 'ประวัติความทรงจำบางส่วนไม่พร้อมใช้งาน กำลังแสดงประวัติที่ได้รับจนถึงตอนนี้';

  @override
  String get memoryHistory => 'ประวัติ';

  @override
  String get recordingWithYourPhone => 'กำลังบันทึกด้วยโทรศัพท์ของคุณ';

  @override
  String get wrapUp => 'สรุป';

  @override
  String get recordingDiscarded => 'ทิ้งการบันทึกแล้ว';

  @override
  String get undo => 'เลิกทำ';

  @override
  String get noMemoriesYet => 'ยังไม่มีความทรงจำ';

  @override
  String get noAutoMemories => 'ยังไม่มีความทรงจำที่ดึงอัตโนมัติ';

  @override
  String get noManualMemories => 'ยังไม่มีความทรงจำที่สร้างด้วยตนเอง';

  @override
  String get noMemoriesInCategories => 'ไม่มีความทรงจำในหมวดหมู่เหล่านี้';

  @override
  String get noMemoriesFound => 'ไม่พบความทรงจำ';

  @override
  String get addFirstMemory => 'เพิ่มความทรงจำแรกของคุณ';

  @override
  String get clearMemoryTitle => 'ล้างความทรงจำของ Omi';

  @override
  String get clearMemoryMessage => 'ความทรงจำทั้งหมดของคุณจะถูกลบ การดำเนินการนี้ไม่สามารถยกเลิกได้';

  @override
  String get clearMemoryButton => 'ล้างความทรงจำ';

  @override
  String get memoryClearedSuccess => 'ล้างความทรงจำของ Omi เกี่ยวกับคุณแล้ว';

  @override
  String get noMemoriesToDelete => 'ไม่มีความทรงจำที่จะลบ';

  @override
  String get createMemoryTooltip => 'สร้างความทรงจำใหม่';

  @override
  String get createActionItemTooltip => 'สร้างงานใหม่';

  @override
  String get memoryManagement => 'การจัดการความทรงจำ';

  @override
  String get filterMemories => 'กรองความทรงจำ';

  @override
  String totalMemoriesCount(int count) {
    return 'คุณมีความทรงจำทั้งหมด $count รายการ';
  }

  @override
  String get publicMemories => 'ความทรงจำสาธารณะ';

  @override
  String get privateMemories => 'ความทรงจำส่วนตัว';

  @override
  String get makeAllPrivate => 'ทำให้ความทรงจำทั้งหมดเป็นส่วนตัว';

  @override
  String get makeAllPublic => 'ทำให้ความทรงจำทั้งหมดเป็นสาธารณะ';

  @override
  String get deleteAllMemories => 'ลบความทรงจำทั้งหมด';

  @override
  String get allMemoriesPrivateResult => 'ความทรงจำทั้งหมดเป็นส่วนตัวแล้ว';

  @override
  String get allMemoriesPublicResult => 'ความทรงจำทั้งหมดเป็นสาธารณะแล้ว';

  @override
  String get newMemory => '✨ ความทรงจำใหม่';

  @override
  String get editMemory => '✏️ แก้ไขความทรงจำ';

  @override
  String get pinAsBaseline => 'ปักหมุดเป็นค่าพื้นฐาน';

  @override
  String get unpinAsBaseline => 'เลิกปักหมุดจากค่าพื้นฐาน';

  @override
  String get baselineMemory => 'หน่วยความจำพื้นฐาน';

  @override
  String get memoryContentHint => 'ฉันชอบประชุมช่วงเช้า';

  @override
  String get failedToSaveMemory => 'บันทึกไม่สำเร็จ กรุณาตรวจสอบการเชื่อมต่อของคุณ';

  @override
  String get saveMemory => 'บันทึกความทรงจำ';

  @override
  String get retry => 'ลองอีกครั้ง';

  @override
  String get createActionItem => 'สร้างงาน';

  @override
  String get editActionItem => 'แก้ไขงาน';

  @override
  String get actionItemDescriptionHint => 'ต้องทำอะไร?';

  @override
  String get actionItemDescriptionEmpty => 'คำอธิบายงานต้องไม่ว่างเปล่า';

  @override
  String get actionItemUpdated => 'อัปเดตงานแล้ว';

  @override
  String get failedToUpdateActionItem => 'อัปเดตงานล้มเหลว';

  @override
  String get actionItemCreated => 'สร้างงานแล้ว';

  @override
  String get failedToCreateActionItem => 'สร้างงานล้มเหลว';

  @override
  String get dueDate => 'วันครบกำหนด';

  @override
  String get time => 'เวลา';

  @override
  String get addDueDate => 'เพิ่มวันครบกำหนด';

  @override
  String get pressDoneToSave => 'กดเสร็จสิ้นเพื่อบันทึก';

  @override
  String get pressDoneToCreate => 'กดเสร็จสิ้นเพื่อสร้าง';

  @override
  String get filterAll => 'ทั้งหมด';

  @override
  String get filterSystem => 'เกี่ยวกับคุณ';

  @override
  String get filterInteresting => 'ข้อมูลเชิงลึก';

  @override
  String get filterManual => 'ด้วยตนเอง';

  @override
  String get completed => 'เสร็จสิ้น';

  @override
  String get markComplete => 'ทำเครื่องหมายว่าเสร็จสมบูรณ์';

  @override
  String get actionItemDeleted => 'ลบงานแล้ว';

  @override
  String get failedToDeleteActionItem => 'ลบงานล้มเหลว';

  @override
  String get deleteActionItemConfirmTitle => 'ลบงาน';

  @override
  String get deleteActionItemConfirmMessage => 'ลบงานนี้ไหม?';

  @override
  String get appLanguage => 'ภาษาแอป';

  @override
  String get appInterfaceSectionTitle => 'อินเทอร์เฟซแอป';

  @override
  String get speechTranscriptionSectionTitle => 'คำพูดและการถอดเสียง';

  @override
  String get languageSettingsHelperText => 'ภาษาแอปเปลี่ยนเมนูและปุ่ม ภาษาหลักส่งผลต่อวิธีถอดเสียงการบันทึกของคุณ';

  @override
  String get translationNotice => 'ประกาศการแปล';

  @override
  String get translationNoticeMessage => 'Omi แปลการสนทนาเป็นภาษาหลักของคุณ อัปเดตได้ทุกเมื่อในการตั้งค่า → โปรไฟล์';

  @override
  String get pleaseCheckInternetConnection => 'โปรดตรวจสอบการเชื่อมต่ออินเทอร์เน็ตของคุณแล้วลองอีกครั้ง';

  @override
  String get pleaseSelectReason => 'โปรดเลือกเหตุผล';

  @override
  String get tellUsMoreWhatWentWrong => 'บอกเราเพิ่มเติมเกี่ยวกับสิ่งที่ผิดพลาด…';

  @override
  String get selectText => 'เลือกข้อความ';

  @override
  String maximumGoalsAllowed(int count) {
    return 'อนุญาตสูงสุด $count เป้าหมาย';
  }

  @override
  String get conversationCannotBeMerged => 'ไม่สามารถรวมการสนทนานี้ได้ (ถูกล็อกหรือกำลังรวมอยู่)';

  @override
  String get pleaseEnterFolderName => 'โปรดป้อนชื่อโฟลเดอร์';

  @override
  String get failedToCreateFolder => 'สร้างโฟลเดอร์ไม่สำเร็จ';

  @override
  String get failedToUpdateFolder => 'อัปเดตโฟลเดอร์ไม่สำเร็จ';

  @override
  String get folderName => 'ชื่อโฟลเดอร์';

  @override
  String get descriptionOptional => 'คำอธิบาย (ไม่จำเป็น)';

  @override
  String get failedToDeleteFolder => 'ลบโฟลเดอร์ไม่สำเร็จ';

  @override
  String get editFolder => 'แก้ไขโฟลเดอร์';

  @override
  String get deleteFolder => 'ลบโฟลเดอร์';

  @override
  String get transcriptCopiedToClipboard => 'คัดลอกบันทึกการสนทนาไปยังคลิปบอร์ดแล้ว';

  @override
  String get summaryCopiedToClipboard => 'คัดลอกสรุปไปยังคลิปบอร์ดแล้ว';

  @override
  String get conversationUrlCouldNotBeShared => 'ไม่สามารถแชร์ URL การสนทนาได้';

  @override
  String get urlCopiedToClipboard => 'คัดลอก URL ไปยังคลิปบอร์ดแล้ว';

  @override
  String get exportTranscript => 'ส่งออกบันทึกการสนทนา';

  @override
  String get exportSummary => 'ส่งออกสรุป';

  @override
  String get exportButton => 'ส่งออก';

  @override
  String get actionItemsCopiedToClipboard => 'คัดลอกงานไปยังคลิปบอร์ดแล้ว';

  @override
  String get summarize => 'สรุป';

  @override
  String get generateSummary => 'สร้างสรุป';

  @override
  String get conversationNotFoundOrDeleted => 'ไม่พบการสนทนาหรือถูกลบแล้ว';

  @override
  String get deleteMemory => 'ลบความทรงจำ';

  @override
  String get thisActionCannotBeUndone => 'การดำเนินการนี้ไม่สามารถยกเลิกได้';

  @override
  String memoriesCount(int count) {
    return '$count ความทรงจำ';
  }

  @override
  String get noMemoriesInCategory => 'ยังไม่มีความทรงจำในหมวดหมู่นี้';

  @override
  String get addYourFirstMemory => 'เพิ่มความทรงจำแรกของคุณ';

  @override
  String get firmwareDisconnectUsb => 'ถอด USB';

  @override
  String get firmwareUsbWarning => 'การเชื่อมต่อ USB ระหว่างการอัปเดตอาจทำให้อุปกรณ์ของคุณเสียหาย';

  @override
  String get firmwareBatteryRequirement => 'แบตเตอรี่เหนือ 30%';

  @override
  String get firmwareEnsureBattery => 'ตรวจสอบให้แน่ใจว่าอุปกรณ์ของคุณมีแบตเตอรี่ 30%';

  @override
  String get firmwareStableConnection => 'การเชื่อมต่อที่เสถียร';

  @override
  String get firmwareConnectWifi => 'เชื่อมต่อกับ WiFi หรือเครือข่ายมือถือ';

  @override
  String failedToStartUpdate(String error) {
    return 'ไม่สามารถเริ่มการอัปเดต: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'ก่อนอัปเดต ตรวจสอบให้แน่ใจว่า:';

  @override
  String get confirmed => 'ยืนยันแล้ว!';

  @override
  String get release => 'ปล่อย';

  @override
  String get slideToUpdate => 'เลื่อนเพื่ออัปเดต';

  @override
  String copiedToClipboard(String title) {
    return 'คัดลอก $title ไปยังคลิปบอร์ดแล้ว';
  }

  @override
  String get batteryLevel => 'ระดับแบตเตอรี่';

  @override
  String get charging => 'กำลังชาร์จ';

  @override
  String get productUpdate => 'การอัปเดตผลิตภัณฑ์';

  @override
  String get offline => 'ออฟไลน์';

  @override
  String get available => 'พร้อมใช้งาน';

  @override
  String get unpairDeviceDialogTitle => 'ยกเลิกการจับคู่อุปกรณ์';

  @override
  String get unpairDeviceDialogMessage =>
      'การดำเนินการนี้จะยกเลิกการจับคู่อุปกรณ์เพื่อให้สามารถเชื่อมต่อกับโทรศัพท์เครื่องอื่นได้ คุณจะต้องไปที่การตั้งค่า > Bluetooth และลืมอุปกรณ์เพื่อทำกระบวนการให้เสร็จสมบูรณ์';

  @override
  String get unpair => 'ยกเลิกการจับคู่';

  @override
  String get unpairAndForgetDevice => 'ยกเลิกการจับคู่และลืมอุปกรณ์';

  @override
  String get unknownDevice => 'ไม่ทราบ';

  @override
  String get unknown => 'ไม่ทราบ';

  @override
  String get productName => 'ชื่อผลิตภัณฑ์';

  @override
  String get serialNumber => 'หมายเลขซีเรียล';

  @override
  String get connected => 'เชื่อมต่อแล้ว';

  @override
  String get privacyPolicyTitle => 'นโยบายความเป็นส่วนตัว';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return 'คัดลอก $label แล้ว';
  }

  @override
  String get noApiKeysYet => 'ยังไม่มีคีย์ API สร้างคีย์เพื่อเชื่อมต่อกับแอปของคุณ';

  @override
  String get createKeyToGetStarted => 'สร้างคีย์เพื่อเริ่มต้น';

  @override
  String get setWhenConversationsAutoEnd => 'Omi จะรอในความเงียบนานเท่าใดก่อนจบการสนทนา';

  @override
  String get importDataFromOtherSources => 'นำเข้าข้อมูลจากแหล่งอื่น';

  @override
  String get debugAndDiagnostics => 'การดีบักและการวินิจฉัย';

  @override
  String get autoDeletesAfter3Days => 'ลบอัตโนมัติหลังจาก 3 วัน';

  @override
  String get helpsDiagnoseIssues => 'ช่วยวินิจฉัยปัญหา';

  @override
  String get exportStartedMessage => 'เริ่มส่งออกแล้ว อาจใช้เวลาสักครู่…';

  @override
  String get exportConversationsToJson => 'ส่งออกการสนทนาเป็นไฟล์ JSON';

  @override
  String get knowledgeGraphDeletedSuccess => 'ลบกราฟความรู้สำเร็จแล้ว';

  @override
  String failedToDeleteGraph(String error) {
    return 'ไม่สามารถลบกราฟได้: $error';
  }

  @override
  String get connectAiAssistantsToData => 'เชื่อมต่อผู้ช่วย AI กับข้อมูลของคุณ';

  @override
  String get realTimeTranscript => 'การถอดความเรียลไทม์';

  @override
  String get experimental => 'ทดลอง';

  @override
  String get transcriptionDiagnostics => 'การวินิจฉัยการถอดความ';

  @override
  String get detailedDiagnosticMessages => 'ข้อความวินิจฉัยโดยละเอียด';

  @override
  String get followUpQuestions => 'คำถามติดตาม';

  @override
  String get suggestQuestionsAfterConversations => 'แนะนำคำถามหลังจากการสนทนา';

  @override
  String get goalTracker => 'ตัวติดตามเป้าหมาย';

  @override
  String get trackPersonalGoalsOnHomepage => 'ติดตามเป้าหมายส่วนตัวบนหน้าแรก';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'คำอธิบายงานต้องไม่ว่างเปล่า';

  @override
  String get saved => 'บันทึกแล้ว';

  @override
  String get overdue => 'เกินกำหนด';

  @override
  String get failedToUpdateDueDate => 'การอัปเดตวันครบกำหนดล้มเหลว';

  @override
  String get markIncomplete => 'ทำเครื่องหมายว่ายังไม่เสร็จ';

  @override
  String get editDueDate => 'แก้ไขวันครบกำหนด';

  @override
  String get setDueDate => 'ตั้งวันครบกำหนด';

  @override
  String get clearDueDate => 'ลบวันครบกำหนด';

  @override
  String get failedToClearDueDate => 'การลบวันครบกำหนดล้มเหลว';

  @override
  String get mondayAbbr => 'จ';

  @override
  String get tuesdayAbbr => 'อ';

  @override
  String get wednesdayAbbr => 'พ';

  @override
  String get thursdayAbbr => 'พฤ';

  @override
  String get fridayAbbr => 'ศ';

  @override
  String get saturdayAbbr => 'ส';

  @override
  String get sundayAbbr => 'อา';

  @override
  String get howDoesItWork => 'มันทำงานอย่างไร?';

  @override
  String get sdCardSyncDescription => 'การซิงค์การ์ด SD จะนำเข้าความทรงจำของคุณจากการ์ด SD ไปยังแอป';

  @override
  String get checksForAudioFiles => 'ตรวจสอบไฟล์เสียงบนการ์ด SD';

  @override
  String get omiSyncsAudioFiles => 'Omi จากนั้นจะซิงค์ไฟล์เสียงกับเซิร์ฟเวอร์';

  @override
  String get serverProcessesAudio => 'เซิร์ฟเวอร์ประมวลผลไฟล์เสียงและสร้างความทรงจำ';

  @override
  String get youreAllSet => 'คุณพร้อมแล้ว!';

  @override
  String get startUsingOmi => 'เริ่มใช้ Omi';

  @override
  String get back => 'กลับ';

  @override
  String get keyboardShortcuts => 'แป้นพิมพ์ลัด';

  @override
  String get toggleControlBar => 'สลับแถบควบคุม';

  @override
  String get pressKeys => 'กดปุ่ม…';

  @override
  String get cmdRequired => '⌘ จำเป็น';

  @override
  String get invalidKey => 'ปุ่มไม่ถูกต้อง';

  @override
  String get space => 'ช่องว่าง';

  @override
  String get search => 'ค้นหา';

  @override
  String get searchPlaceholder => 'ค้นหา';

  @override
  String get untitledConversation => 'การสนทนาที่ไม่มีชื่อ';

  @override
  String countRemaining(String count) {
    return '$count เหลือ';
  }

  @override
  String get addGoal => 'เพิ่มเป้าหมาย';

  @override
  String get editGoal => 'แก้ไขเป้าหมาย';

  @override
  String get icon => 'ไอคอน';

  @override
  String get goalTitle => 'ชื่อเป้าหมาย';

  @override
  String get current => 'ปัจจุบัน';

  @override
  String get target => 'เป้าหมาย';

  @override
  String get saveGoal => 'บันทึก';

  @override
  String get goals => 'เป้าหมาย';

  @override
  String get tapToAddGoal => 'แตะเพื่อเพิ่มเป้าหมาย';

  @override
  String welcomeBack(String name) {
    return 'ยินดีต้อนรับกลับมา $name';
  }

  @override
  String get yourConversations => 'การสนทนาของคุณ';

  @override
  String get reviewAndManageConversations => 'ตรวจสอบและจัดการการสนทนาที่บันทึกไว้';

  @override
  String get useMobileAppToCapture => 'ใช้แอปมือถือของคุณในการบันทึกเสียง';

  @override
  String get showAll => 'แสดงทั้งหมด →';

  @override
  String get noTasksForToday => 'ไม่มีงานสำหรับวันนี้\nถาม Omi เพื่อรับงานเพิ่มเติมหรือสร้างด้วยตนเอง';

  @override
  String get dailyScore => 'คะแนนประจำวัน';

  @override
  String get searchResults => 'ผลการค้นหา';

  @override
  String get actionItems => 'งาน';

  @override
  String get tasksToday => 'วันนี้';

  @override
  String get tasksTomorrow => 'พรุ่งนี้';

  @override
  String get tasksNoDeadline => 'ไม่มีกำหนดเวลา';

  @override
  String get tasksLater => 'ภายหลัง';

  @override
  String get loadingTasks => 'กำลังโหลดงาน…';

  @override
  String get tasks => 'งาน';

  @override
  String get swipeTasksToIndent => 'ปัดงานเพื่อเยื้อง ลากระหว่างหมวดหมู่';

  @override
  String get create => 'สร้าง';

  @override
  String get noTasksYet => 'ยังไม่มีงาน';

  @override
  String get tasksFromConversationsWillAppear => 'งานจากการสนทนาของคุณจะปรากฏที่นี่\nคลิกสร้างเพื่อเพิ่มด้วยตนเอง';

  @override
  String get monthJan => 'ม.ค.';

  @override
  String get monthFeb => 'ก.พ.';

  @override
  String get monthMar => 'มี.ค.';

  @override
  String get monthApr => 'เม.ย.';

  @override
  String get monthMay => 'พ.ค.';

  @override
  String get monthJun => 'มิ.ย.';

  @override
  String get monthJul => 'ก.ค.';

  @override
  String get monthAug => 'ส.ค.';

  @override
  String get monthSep => 'ก.ย.';

  @override
  String get monthOct => 'ต.ค.';

  @override
  String get monthNov => 'พ.ย.';

  @override
  String get monthDec => 'ธ.ค.';

  @override
  String get timePM => 'PM';

  @override
  String get timeAM => 'AM';

  @override
  String get actionItemUpdatedSuccessfully => 'อัปเดตงานสำเร็จ';

  @override
  String get actionItemCreatedSuccessfully => 'สร้างงานสำเร็จ';

  @override
  String get actionItemDeletedSuccessfully => 'ลบงานสำเร็จ';

  @override
  String get deleteActionItem => 'ลบงาน';

  @override
  String get deleteActionItemConfirmation => 'ลบงานนี้ไหม? การดำเนินการนี้ไม่สามารถยกเลิกได้';

  @override
  String get enterActionItemDescription => 'ป้อนคำอธิบายงาน';

  @override
  String get markAsCompleted => 'ทำเครื่องหมายว่าเสร็จสิ้น';

  @override
  String get setDueDateAndTime => 'ตั้งวันและเวลาครบกำหนด';

  @override
  String get reloadingApps => 'กำลังโหลดแอปใหม่…';

  @override
  String get loadingApps => 'กำลังโหลดแอป…';

  @override
  String get browseInstallCreateApps => 'เรียกดู ติดตั้ง และสร้างแอป';

  @override
  String get all => 'ทั้งหมด';

  @override
  String get open => 'เปิด';

  @override
  String get install => 'ติดตั้ง';

  @override
  String get noAppsAvailable => 'ไม่มีแอปที่ใช้งานได้';

  @override
  String get unableToLoadApps => 'ไม่สามารถโหลดแอปได้';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'ลองปรับคำค้นหาหรือตัวกรองของคุณ';

  @override
  String get checkBackLaterForNewApps => 'กลับมาตรวจสอบแอปใหม่ในภายหลัง';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'โปรดตรวจสอบการเชื่อมต่ออินเทอร์เน็ตของคุณแล้วลองอีกครั้ง';

  @override
  String get createNewApp => 'สร้างแอปใหม่';

  @override
  String get buildSubmitCustomOmiApp => 'สร้างและส่งแอป Omi แบบกำหนดเองของคุณ';

  @override
  String get submittingYourApp => 'กำลังส่งแอปของคุณ…';

  @override
  String get preparingFormForYou => 'กำลังเตรียมแบบฟอร์มสำหรับคุณ…';

  @override
  String get appDetails => 'รายละเอียดแอป';

  @override
  String get paymentDetails => 'รายละเอียดการชำระเงิน';

  @override
  String get previewAndScreenshots => 'ตัวอย่างและภาพหน้าจอ';

  @override
  String get appCapabilities => 'ความสามารถของแอป';

  @override
  String get aiPrompts => 'พร้อมท์ AI';

  @override
  String get chatPrompt => 'พร้อมท์แชท';

  @override
  String get chatPromptPlaceholder => 'คุณเป็นแอปที่ยอดเยี่ยม งานของคุณคือตอบคำถามของผู้ใช้และทำให้พวกเขารู้สึกดี…';

  @override
  String get conversationPrompt => 'คำสั่งการสนทนา';

  @override
  String get conversationPromptPlaceholder => 'คุณเป็นแอปที่ยอดเยี่ยม คุณจะได้รับบทสนทนาและสรุปการสนทนา…';

  @override
  String get notificationScopes => 'ขอบเขตการแจ้งเตือน';

  @override
  String get appPrivacyAndTerms => 'ความเป็นส่วนตัวและข้อกำหนดของแอป';

  @override
  String get makeMyAppPublic => 'ทำให้แอปของฉันเป็นสาธารณะ';

  @override
  String get submitAppTermsAgreement => 'การส่งแอปนี้ ฉันยอมรับข้อกำหนดการให้บริการและนโยบายความเป็นส่วนตัวของ Omi AI';

  @override
  String get submitApp => 'ส่งแอป';

  @override
  String get needHelpGettingStarted => 'ต้องการความช่วยเหลือในการเริ่มต้นหรือไม่?';

  @override
  String get clickHereForAppBuildingGuides => 'คลิกที่นี่เพื่อดูคู่มือการสร้างแอปและเอกสาร';

  @override
  String get submitAppQuestion => 'ส่งแอปหรือไม่?';

  @override
  String get submitAppPublicDescription =>
      'แอปของคุณจะได้รับการตรวจสอบและเผยแพร่สู่สาธารณะ คุณสามารถเริ่มใช้งานได้ทันที แม้ในระหว่างการตรวจสอบ!';

  @override
  String get submitAppPrivateDescription =>
      'แอปของคุณจะได้รับการตรวจสอบและเปิดให้คุณใช้งานแบบส่วนตัว คุณสามารถเริ่มใช้งานได้ทันที แม้ในระหว่างการตรวจสอบ!';

  @override
  String get startEarning => 'เริ่มหารายได้! 💰';

  @override
  String get connectStripeOrPayPal => 'เชื่อมต่อ Stripe หรือ PayPal เพื่อรับการชำระเงินสำหรับแอปของคุณ';

  @override
  String get connectNow => 'เชื่อมต่อตอนนี้';

  @override
  String get installsCount => 'การติดตั้ง';

  @override
  String get uninstallApp => 'ถอนการติดตั้งแอป';

  @override
  String get subscribe => 'สมัครสมาชิก';

  @override
  String get dataAccessNotice => 'ประกาศการเข้าถึงข้อมูล';

  @override
  String get dataAccessWarning =>
      'แอปนี้จะเข้าถึงข้อมูลของคุณ Omi AI ไม่รับผิดชอบต่อวิธีการใช้ แก้ไข หรือลบข้อมูลของคุณโดยแอปนี้';

  @override
  String get installApp => 'ติดตั้งแอป';

  @override
  String get betaTesterNotice =>
      'คุณเป็นผู้ทดสอบเบต้าสำหรับแอปนี้ ยังไม่เปิดเผยต่อสาธารณะ จะเปิดเผยต่อสาธารณะเมื่อได้รับการอนุมัติ';

  @override
  String get appUnderReviewOwner =>
      'แอปของคุณกำลังอยู่ในระหว่างการตรวจสอบและมองเห็นได้เฉพาะคุณเท่านั้น จะเปิดเผยต่อสาธารณะเมื่อได้รับการอนุมัติ';

  @override
  String get appRejectedNotice => 'แอปของคุณถูกปฏิเสธ โปรดอัปเดตรายละเอียดแอปและส่งอีกครั้งเพื่อตรวจสอบ';

  @override
  String get setupSteps => 'ขั้นตอนการตั้งค่า';

  @override
  String get setupInstructions => 'คำแนะนำการตั้งค่า';

  @override
  String get integrationInstructions => 'คำแนะนำการผสานรวม';

  @override
  String get preview => 'ดูตัวอย่าง';

  @override
  String get aboutTheApp => 'เกี่ยวกับแอป';

  @override
  String get chatPersonality => 'บุคลิกแชท';

  @override
  String get ratingsAndReviews => 'คะแนนและรีวิว';

  @override
  String get noRatings => 'ไม่มีคะแนน';

  @override
  String ratingsCount(String count) {
    return '$count+ คะแนน';
  }

  @override
  String get errorActivatingApp => 'ข้อผิดพลาดในการเปิดใช้งานแอป';

  @override
  String get integrationSetupRequired => 'หากนี่เป็นแอปการผสานรวม ตรวจสอบให้แน่ใจว่าการตั้งค่าเสร็จสมบูรณ์';

  @override
  String get installed => 'ติดตั้งแล้ว';

  @override
  String get appIdLabel => 'ID แอป';

  @override
  String get appNameLabel => 'ชื่อแอป';

  @override
  String get appNamePlaceholder => 'แอปที่ยอดเยี่ยมของฉัน';

  @override
  String get pleaseEnterAppName => 'กรุณาป้อนชื่อแอป';

  @override
  String get categoryLabel => 'หมวดหมู่';

  @override
  String get selectCategory => 'เลือกหมวดหมู่';

  @override
  String get descriptionLabel => 'คำอธิบาย';

  @override
  String get appDescriptionPlaceholder =>
      'แอปที่ยอดเยี่ยมของฉันเป็นแอปที่ยอดเยี่ยมที่ทำสิ่งที่น่าทึ่ง มันเป็นแอปที่ดีที่สุด!';

  @override
  String get pleaseProvideValidDescription => 'กรุณาให้คำอธิบายที่ถูกต้อง';

  @override
  String get appPricingLabel => 'การกำหนดราคาแอป';

  @override
  String get noneSelected => 'ไม่ได้เลือก';

  @override
  String get appIdCopiedToClipboard => 'คัดลอก ID แอปไปยังคลิปบอร์ดแล้ว';

  @override
  String get appCategoryModalTitle => 'หมวดหมู่แอป';

  @override
  String get pricingFree => 'ฟรี';

  @override
  String get pricingPaid => 'เสียค่าใช้จ่าย';

  @override
  String get loadingCapabilities => 'กำลังโหลดความสามารถ…';

  @override
  String get filterInstalled => 'ติดตั้งแล้ว';

  @override
  String get filterMyApps => 'แอปของฉัน';

  @override
  String get clearSelection => 'ล้างการเลือก';

  @override
  String get filterCategory => 'หมวดหมู่';

  @override
  String get rating4PlusStars => '4+ ดาว';

  @override
  String get rating3PlusStars => '3+ ดาว';

  @override
  String get rating2PlusStars => '2+ ดาว';

  @override
  String get rating1PlusStars => '1+ ดาว';

  @override
  String get filterRating => 'คะแนน';

  @override
  String get filterCapabilities => 'ความสามารถ';

  @override
  String get noNotificationScopesAvailable => 'ไม่มีขอบเขตการแจ้งเตือนที่พร้อมใช้งาน';

  @override
  String get popularApps => 'แอปยอดนิยม';

  @override
  String get pleaseProvidePrompt => 'กรุณาระบุพรอมต์';

  @override
  String chatWithAppName(String appName) {
    return 'แชทกับ $appName';
  }

  @override
  String get defaultAiAssistant => 'ผู้ช่วย AI เริ่มต้น';

  @override
  String get readyToChat => '✨ พร้อมแชท!';

  @override
  String get connectionNeeded => '🌐 ต้องการการเชื่อมต่อ';

  @override
  String get checkInternetConnection => 'โปรดตรวจสอบการเชื่อมต่ออินเทอร์เน็ตของคุณ';

  @override
  String get wasThisHelpful => 'มีประโยชน์หรือไม่?';

  @override
  String get thankYouForFeedback => 'ขอบคุณสำหรับคำติชมของคุณ!';

  @override
  String get maxFilesUploadError => 'คุณสามารถอัปโหลดได้เพียง 4 ไฟล์ต่อครั้ง';

  @override
  String get attachedFiles => '📎 ไฟล์ที่แนบมา';

  @override
  String get takePhoto => 'ถ่ายรูป';

  @override
  String get captureWithCamera => 'จับภาพด้วยกล้อง';

  @override
  String get selectImages => 'เลือกรูปภาพ';

  @override
  String get chooseFromGallery => 'เลือกจากแกลเลอรี';

  @override
  String get selectFile => 'เลือกไฟล์';

  @override
  String get chooseAnyFileType => 'เลือกประเภทไฟล์ใดก็ได้';

  @override
  String get cannotReportOwnMessages => 'คุณไม่สามารถรายงานข้อความของคุณเองได้';

  @override
  String get messageReportedSuccessfully => '✅ รายงานข้อความสำเร็จ';

  @override
  String get confirmReportMessage => 'รายงานข้อความนี้ไหม?';

  @override
  String get selectChatAssistant => 'เลือกผู้ช่วยแชท';

  @override
  String get enableMoreApps => 'เปิดใช้งานแอปเพิ่มเติม';

  @override
  String get chatCleared => 'ล้างแชทแล้ว';

  @override
  String get clearChatTitle => 'ล้างแชท?';

  @override
  String get confirmClearChat => 'ล้างแชทนี้ไหม? การดำเนินการนี้ไม่สามารถยกเลิกได้';

  @override
  String get copy => 'คัดลอก';

  @override
  String get share => 'แชร์';

  @override
  String get report => 'รายงาน';

  @override
  String get microphonePermissionRequired => 'ต้องการสิทธิ์การใช้ไมโครโฟนสำหรับการบันทึกเสียง';

  @override
  String get microphonePermissionDenied =>
      'สิทธิ์การใช้ไมโครโฟนถูกปฏิเสธ กรุณาอนุญาตสิทธิ์ใน การตั้งค่าระบบ > ความเป็นส่วนตัวและความปลอดภัย > ไมโครโฟน';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'ตรวจสอบสิทธิ์การใช้ไมโครโฟนไม่สำเร็จ: $error';
  }

  @override
  String get failedToTranscribeAudio => 'แปลงเสียงเป็นข้อความไม่สำเร็จ';

  @override
  String get transcribing => 'กำลังแปลง…';

  @override
  String get discardedConversation => 'การสนทนาที่ถูกยกเลิก';

  @override
  String get at => 'เวลา';

  @override
  String get from => 'จาก';

  @override
  String get copied => 'คัดลอกแล้ว';

  @override
  String get copyLink => 'คัดลอกลิงก์';

  @override
  String get hideTranscript => 'ซ่อนบันทึกคำพูด';

  @override
  String get viewTranscript => 'ดูบันทึกคำพูด';

  @override
  String get conversationDetails => 'รายละเอียดการสนทนา';

  @override
  String get transcript => 'บันทึกคำพูด';

  @override
  String segmentsCount(int count) {
    return '$count ส่วน';
  }

  @override
  String get noTranscriptAvailable => 'ไม่มีบันทึกคำพูด';

  @override
  String get noTranscriptMessage => 'การสนทนานี้ไม่มีบันทึกคำพูด';

  @override
  String get conversationUrlCouldNotBeGenerated => 'ไม่สามารถสร้าง URL การสนทนาได้';

  @override
  String get failedToGenerateConversationLink => 'การสร้างลิงก์การสนทนาล้มเหลว';

  @override
  String get failedToGenerateShareLink => 'การสร้างลิงก์แชร์ล้มเหลว';

  @override
  String get reloadingConversations => 'กำลังโหลดการสนทนาใหม่…';

  @override
  String get user => 'ผู้ใช้';

  @override
  String get starred => 'ติดดาว';

  @override
  String get date => 'วันที่';

  @override
  String get noResultsFound => 'ไม่พบผลลัพธ์';

  @override
  String get tryAdjustingSearchTerms => 'ลองปรับคำค้นหาของคุณ';

  @override
  String get starConversationsToFindQuickly => 'ติดดาวการสนทนาเพื่อค้นหาได้อย่างรวดเร็วที่นี่';

  @override
  String noConversationsOnDate(String date) {
    return 'ไม่มีการสนทนาในวันที่ $date';
  }

  @override
  String get trySelectingDifferentDate => 'ลองเลือกวันที่อื่น';

  @override
  String get conversations => 'การสนทนา';

  @override
  String get chat => 'แชท';

  @override
  String get actions => 'การดำเนินการ';

  @override
  String get syncAvailable => 'มีการซิงค์';

  @override
  String get referAFriend => 'แนะนำเพื่อน';

  @override
  String get help => 'ความช่วยเหลือ';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'อัปเกรดเป็น Omi Pro';

  @override
  String get getOmiDevice => 'รับอุปกรณ์ Omi';

  @override
  String get loadingMemories => 'กำลังโหลดความทรงจำ…';

  @override
  String get allMemories => 'ความทรงจำทั้งหมด';

  @override
  String get aboutYou => 'เกี่ยวกับคุณ';

  @override
  String get manual => 'ด้วยตนเอง';

  @override
  String get loadingYourMemories => 'กำลังโหลดความทรงจำของคุณ…';

  @override
  String get createYourFirstMemory => 'สร้างความทรงจำแรกของคุณเพื่อเริ่มต้น';

  @override
  String get tryAdjustingFilter => 'ลองปรับการค้นหาหรือตัวกรอง';

  @override
  String get whatWouldYouLikeToRemember => 'คุณต้องการจดจำอะไร?';

  @override
  String get category => 'หมวดหมู่';

  @override
  String get public => 'สาธารณะ';

  @override
  String get transcriptEditLimitReached =>
      'บันทึกคำพูดนี้ถึงขีดจำกัดการแก้ไขแล้ว การเปลี่ยนแปลงของคุณไม่ได้รับการบันทึก';

  @override
  String get failedToSaveCheckConnection => 'บันทึกไม่สำเร็จ กรุณาตรวจสอบการเชื่อมต่อของคุณ';

  @override
  String get createMemory => 'สร้างความทรงจำ';

  @override
  String get deleteMemoryConfirmation => 'ลบความทรงจำนี้ไหม? การดำเนินการนี้ไม่สามารถยกเลิกได้';

  @override
  String get makePrivate => 'เปลี่ยนเป็นส่วนตัว';

  @override
  String get total => 'ทั้งหมด';

  @override
  String get makeAllMemoriesPrivate => 'ทำให้ความทรงจำทั้งหมดเป็นส่วนตัว';

  @override
  String get makeAllMemoriesPublic => 'ทำให้ความทรงจำทั้งหมดเป็นสาธารณะ';

  @override
  String get permanentlyRemoveAllMemories => 'ลบความทรงจำทั้งหมดจาก Omi อย่างถาวร';

  @override
  String get allMemoriesAreNowPrivate => 'ความทรงจำทั้งหมดเป็นส่วนตัวแล้ว';

  @override
  String get allMemoriesAreNowPublic => 'ความทรงจำทั้งหมดเป็นสาธารณะแล้ว';

  @override
  String get clearOmisMemory => 'ล้างความทรงจำของ Omi';

  @override
  String clearMemoryConfirmation(int count) {
    return 'ความทรงจำทั้งหมด $count รายการจะถูกลบ การดำเนินการนี้ไม่สามารถยกเลิกได้';
  }

  @override
  String get omisMemoryCleared => 'ความทรงจำของ Omi เกี่ยวกับคุณถูกล้างแล้ว';

  @override
  String get welcomeToOmi => 'ยินดีต้อนรับสู่ Omi';

  @override
  String get continueWithApple => 'ดำเนินการต่อด้วย Apple';

  @override
  String get continueWithGoogle => 'ดำเนินการต่อด้วย Google';

  @override
  String get byContinuingYouAgree => 'การดำเนินการต่อหมายความว่าคุณยอมรับ';

  @override
  String get termsOfService => 'ข้อกำหนดการใช้บริการ';

  @override
  String get and => 'และ';

  @override
  String get dataAndPrivacy => 'ข้อมูลและความเป็นส่วนตัว';

  @override
  String get secureAuthViaAppleId => 'การยืนยันตัวตนที่ปลอดภัยผ่าน Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'การยืนยันตัวตนที่ปลอดภัยผ่านบัญชี Google';

  @override
  String get whatWeCollect => 'สิ่งที่เราเก็บรวบรวม';

  @override
  String get dataCollectionMessage =>
      'การดำเนินการต่อจะทำให้การสนทนา การบันทึก และข้อมูลส่วนบุคคลของคุณถูกเก็บไว้อย่างปลอดภัยบนเซิร์ฟเวอร์ของเราเพื่อมอบข้อมูลเชิงลึกที่ขับเคลื่อนด้วย AI และเปิดใช้งานคุณสมบัติทั้งหมดของแอป';

  @override
  String get dataProtection => 'การป้องกันข้อมูล';

  @override
  String get yourDataIsProtected => 'ข้อมูลของคุณได้รับการปกป้องและควบคุมโดย';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'กรุณาเลือกภาษาหลักของคุณ';

  @override
  String get chooseYourLanguage => 'เลือกภาษาของคุณ';

  @override
  String get searchLanguages => 'ค้นหาภาษา';

  @override
  String get selectALanguage => 'เลือกภาษา';

  @override
  String get tryDifferentSearchTerm => 'ลองใช้คำค้นหาอื่น';

  @override
  String get pleaseEnterYourName => 'กรุณาใส่ชื่อของคุณ';

  @override
  String get nameMustBeAtLeast2Characters => 'ชื่อต้องมีอย่างน้อย 2 ตัวอักษร';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'บอกเราว่าคุณต้องการให้เรียกคุณอย่างไร นี่จะช่วยปรับแต่งประสบการณ์ Omi ของคุณ';

  @override
  String charactersCount(int count) {
    return '$count ตัวอักษร';
  }

  @override
  String get microphoneAccess => 'การเข้าถึงไมโครโฟน';

  @override
  String get recordAudioConversations => 'บันทึกการสนทนาเสียง';

  @override
  String get screenRecording => 'การบันทึกหน้าจอ';

  @override
  String get captureSystemAudioFromMeetings => 'จับภาพเสียงระบบจากการประชุม';

  @override
  String get screenRecordingDescription =>
      'Omi ต้องการสิทธิ์ในการบันทึกหน้าจอเพื่อจับภาพเสียงระบบจากการประชุมที่ใช้เบราว์เซอร์ของคุณ';

  @override
  String get accessibility => 'การเข้าถึง';

  @override
  String get detectBrowserBasedMeetings => 'ตรวจจับการประชุมที่ใช้เบราว์เซอร์';

  @override
  String get accessibilityDescription =>
      'Omi ต้องการสิทธิ์การเข้าถึงเพื่อตรวจจับเมื่อคุณเข้าร่วมการประชุม Zoom, Meet หรือ Teams ในเบราว์เซอร์ของคุณ';

  @override
  String get pleaseWait => 'กรุณารอสักครู่…';

  @override
  String get joinTheCommunity => 'เข้าร่วมชุมชน!';

  @override
  String get loadingProfile => 'กำลังโหลดโปรไฟล์…';

  @override
  String get profileSettings => 'การตั้งค่าโปรไฟล์';

  @override
  String get noEmailSet => 'ไม่ได้ตั้งค่าอีเมล';

  @override
  String get userIdCopiedToClipboard => 'คัดลอก ID ผู้ใช้แล้ว';

  @override
  String get yourInformation => 'ข้อมูลของคุณ';

  @override
  String get setYourName => 'ตั้งชื่อของคุณ';

  @override
  String get changeYourName => 'เปลี่ยนชื่อของคุณ';

  @override
  String get voiceAndPeople => 'เสียงและบุคคล';

  @override
  String get teachOmiYourVoice => 'สอน Omi เสียงของคุณ';

  @override
  String get tellOmiWhoSaidIt => 'บอก Omi ว่าใครพูด 🗣️';

  @override
  String get payment => 'การชำระเงิน';

  @override
  String get addOrChangeYourPaymentMethod => 'เพิ่มหรือเปลี่ยนวิธีการชำระเงิน';

  @override
  String get preferences => 'การตั้งค่า';

  @override
  String get helpImproveOmiBySharing => 'ช่วยปรับปรุง Omi โดยการแชร์ข้อมูลการวิเคราะห์แบบไม่ระบุตัวตน';

  @override
  String get deleteAccount => 'ลบบัญชี';

  @override
  String get deleteYourAccountAndAllData => 'ลบบัญชีและข้อมูลทั้งหมดของคุณ';

  @override
  String get clearLogs => 'ล้างบันทึก';

  @override
  String get debugLogsCleared => 'ล้างบันทึกการดีบักแล้ว';

  @override
  String get exportConversations => 'ส่งออกการสนทนา';

  @override
  String get exportAllConversationsToJson => 'ส่งออกการสนทนาทั้งหมดของคุณไปยังไฟล์ JSON';

  @override
  String get conversationsExportStarted => 'เริ่มการส่งออกการสนทนาแล้ว อาจใช้เวลาสักครู่ โปรดรอสักครู่';

  @override
  String get mcpDescription =>
      'เพื่อเชื่อมต่อ Omi กับแอปพลิเคชันอื่น ๆ เพื่ออ่าน ค้นหา และจัดการความทรงจำและการสนทนาของคุณ สร้างคีย์เพื่อเริ่มต้น';

  @override
  String get apiKeys => 'คีย์ API';

  @override
  String errorLabel(String error) {
    return 'ข้อผิดพลาด: $error';
  }

  @override
  String get noApiKeysFound => 'ไม่พบคีย์ API สร้างหนึ่งรายการเพื่อเริ่มต้น';

  @override
  String get advancedSettings => 'การตั้งค่าขั้นสูง';

  @override
  String get triggersWhenNewConversationCreated => 'ทริกเกอร์เมื่อสร้างการสนทนาใหม่';

  @override
  String get triggersWhenNewTranscriptReceived => 'ทริกเกอร์เมื่อได้รับการถอดความใหม่';

  @override
  String get realtimeAudioBytes => 'ไบต์เสียงแบบเรียลไทม์';

  @override
  String get triggersWhenAudioBytesReceived => 'ทริกเกอร์เมื่อได้รับไบต์เสียง';

  @override
  String get everyXSeconds => 'ทุก x วินาที';

  @override
  String get triggersWhenDaySummaryGenerated => 'ทริกเกอร์เมื่อสร้างสรุปรายวัน';

  @override
  String get tryLatestExperimentalFeatures => 'ลองใช้คุณสมบัติทดลองล่าสุดจากทีม Omi';

  @override
  String get transcriptionServiceDiagnosticStatus => 'สถานะการวินิจฉัยบริการถอดความ';

  @override
  String get enableDetailedDiagnosticMessages => 'เปิดใช้งานข้อความวินิจฉัยโดยละเอียดจากบริการถอดความ';

  @override
  String get autoCreateAndTagNewSpeakers => 'สร้างและติดแท็กผู้พูดใหม่โดยอัตโนมัติ';

  @override
  String get automaticallyCreateNewPerson => 'สร้างบุคคลใหม่โดยอัตโนมัติเมื่อตรวจพบชื่อในการถอดความ';

  @override
  String get pilotFeatures => 'คุณสมบัตินำร่อง';

  @override
  String get pilotFeaturesDescription => 'คุณสมบัติเหล่านี้เป็นการทดสอบและไม่รับประกันการสนับสนุน';

  @override
  String get suggestFollowUpQuestion => 'แนะนำคำถามติดตาม';

  @override
  String get saveSettings => 'บันทึกการตั้งค่า';

  @override
  String get syncingDeveloperSettings => 'กำลังซิงค์การตั้งค่านักพัฒนา…';

  @override
  String get summary => 'สรุป';

  @override
  String get auto => 'อัตโนมัติ';

  @override
  String get noSummaryForApp => 'ไม่มีสรุปสำหรับแอปนี้ ลองแอปอื่นเพื่อผลลัพธ์ที่ดีกว่า';

  @override
  String get tryAnotherApp => 'ลองแอปอื่น';

  @override
  String generatedBy(String appName) {
    return 'สร้างโดย $appName';
  }

  @override
  String get overview => 'ภาพรวม';

  @override
  String get otherAppResults => 'ผลลัพธ์จากแอปอื่น';

  @override
  String get unknownApp => 'แอปที่ไม่รู้จัก';

  @override
  String get noSummaryAvailable => 'ไม่มีสรุปที่พร้อมใช้งาน';

  @override
  String get conversationNoSummaryYet => 'การสนทนานี้ยังไม่มีสรุป';

  @override
  String get chooseSummarizationApp => 'เลือกแอปสรุป';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return 'ตั้ง $appName เป็นแอปสรุปเริ่มต้น';
  }

  @override
  String get letOmiChooseAutomatically => 'ให้ Omi เลือกแอปที่ดีที่สุดโดยอัตโนมัติ';

  @override
  String get deleteConversationConfirmation => 'ลบบทสนทนานี้ไหม? การดำเนินการนี้ไม่สามารถยกเลิกได้';

  @override
  String get conversationDeleted => 'ลบการสนทนาแล้ว';

  @override
  String get generatingLink => 'กำลังสร้างลิงก์…';

  @override
  String get editConversation => 'แก้ไขการสนทนา';

  @override
  String get conversationLinkCopiedToClipboard => 'คัดลอกลิงก์การสนทนาไปยังคลิปบอร์ดแล้ว';

  @override
  String get conversationTranscriptCopiedToClipboard => 'คัดลอกบันทึกการสนทนาไปยังคลิปบอร์ดแล้ว';

  @override
  String get editConversationDialogTitle => 'แก้ไขการสนทนา';

  @override
  String get changeTheConversationTitle => 'เปลี่ยนชื่อการสนทนา';

  @override
  String get conversationTitle => 'ชื่อการสนทนา';

  @override
  String get enterConversationTitle => 'ป้อนชื่อการสนทนา…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'อัปเดตชื่อการสนทนาเรียบร้อยแล้ว';

  @override
  String get failedToUpdateConversationTitle => 'การอัปเดตชื่อการสนทนาล้มเหลว';

  @override
  String get errorUpdatingConversationTitle => 'เกิดข้อผิดพลาดในการอัปเดตชื่อการสนทนา';

  @override
  String get settingUp => 'กำลังตั้งค่า…';

  @override
  String get startYourFirstRecording => 'เริ่มการบันทึกครั้งแรกของคุณ';

  @override
  String get preparingSystemAudioCapture => 'กำลังเตรียมการจับภาพเสียงของระบบ';

  @override
  String get reconnecting => 'กำลังเชื่อมต่อใหม่…';

  @override
  String get recordingActive => 'การบันทึกทำงานอยู่';

  @override
  String get startRecording => 'เริ่มการบันทึก';

  @override
  String resumingInCountdown(String countdown) {
    return 'จะดำเนินการต่อใน $countdown วินาที…';
  }

  @override
  String get tapPlayToResume => 'แตะเล่นเพื่อดำเนินการต่อ';

  @override
  String get listeningForAudio => 'กำลังฟังเสียง…';

  @override
  String get preparingAudioCapture => 'กำลังเตรียมการจับภาพเสียง';

  @override
  String get clickToBeginRecording => 'คลิกเพื่อเริ่มการบันทึก';

  @override
  String get translated => 'แปลแล้ว';

  @override
  String get liveTranscript => 'การถอดความสด';

  @override
  String segmentsSingular(String count) {
    return '$count ส่วน';
  }

  @override
  String segmentsPlural(String count) {
    return '$count ส่วน';
  }

  @override
  String get paused => 'หยุดชั่วคราว';

  @override
  String get initializing => 'กำลังเริ่มต้น…';

  @override
  String get recording => 'กำลังบันทึก';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'เปลี่ยนไมโครโฟนแล้ว จะดำเนินการต่อใน $countdown วินาที';
  }

  @override
  String get clickPlayToResumeOrStop => 'คลิกเล่นเพื่อดำเนินการต่อหรือหยุดเพื่อเสร็จสิ้น';

  @override
  String get settingUpSystemAudioCapture => 'กำลังตั้งค่าการจับภาพเสียงของระบบ';

  @override
  String get clickToBeginRecordingSystemAudio => 'คลิกเพื่อเริ่มการบันทึกเสียงของระบบ';

  @override
  String get you => 'คุณ';

  @override
  String speakerWithId(String speakerId) {
    return 'ผู้พูด $speakerId';
  }

  @override
  String get translatedByOmi => 'แปลโดย Omi';

  @override
  String get backToConversations => 'กลับไปที่การสนทนา';

  @override
  String get systemAudio => 'ระบบ';

  @override
  String get mic => 'ไมโครโฟน';

  @override
  String audioInputSetTo(String deviceName) {
    return 'ตั้งค่าอินพุตเสียงเป็น $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'เกิดข้อผิดพลาดในการสลับอุปกรณ์เสียง: $error';
  }

  @override
  String get selectAudioInput => 'เลือกอินพุตเสียง';

  @override
  String get loadingDevices => 'กำลังโหลดอุปกรณ์…';

  @override
  String get settingsHeader => 'การตั้งค่า';

  @override
  String get plansAndBilling => 'แผนและการเรียกเก็บเงิน';

  @override
  String get calendarIntegration => 'การรวมปฏิทิน';

  @override
  String get dailySummary => 'สรุปรายวัน';

  @override
  String get developer => 'นักพัฒนา';

  @override
  String get about => 'เกี่ยวกับ';

  @override
  String get selectTime => 'เลือกเวลา';

  @override
  String get accountGroup => 'บัญชี';

  @override
  String get signOutQuestion => 'ออกจากระบบ?';

  @override
  String get signOutConfirmation =>
      'คุณต้องลงชื่อเข้าใช้อีกครั้งเพื่อดูบทสนทนา อุปกรณ์ที่จับคู่และการตั้งค่าแอปจะยังอยู่ในโทรศัพท์เครื่องนี้';

  @override
  String get customVocabularyHeader => 'คำศัพท์ที่กำหนดเอง';

  @override
  String get addWordsDescription => 'เพิ่มคำที่ Omi ควรจดจำระหว่างการถอดเสียง';

  @override
  String get enterWordsHint => 'ป้อนคำ (คั่นด้วยเครื่องหมายจุลภาค)';

  @override
  String get dailySummaryHeader => 'สรุปรายวัน';

  @override
  String get dailySummaryTitle => 'สรุปรายวัน';

  @override
  String get dailySummaryDescription => 'รับสรุปการสนทนาประจำวันแบบเฉพาะบุคคลในรูปแบบการแจ้งเตือน';

  @override
  String get deliveryTime => 'เวลาส่ง';

  @override
  String get subscription => 'การสมัครสมาชิก';

  @override
  String get viewPlansAndUsage => 'ดูแผนและการใช้งาน';

  @override
  String get viewPlansDescription => 'จัดการการสมัครสมาชิกและดูสถิติการใช้งาน';

  @override
  String get addOrChangePaymentMethod => 'เพิ่มหรือเปลี่ยนวิธีการชำระเงิน';

  @override
  String get displayOptions => 'ตัวเลือกการแสดงผล';

  @override
  String get showMeetingsInMenuBar => 'แสดงการประชุมในแถบเมนู';

  @override
  String get displayUpcomingMeetingsDescription => 'แสดงการประชุมที่กำลังจะมาถึงในแถบเมนู';

  @override
  String get showEventsWithoutParticipants => 'แสดงกิจกรรมที่ไม่มีผู้เข้าร่วม';

  @override
  String get includePersonalEventsDescription => 'รวมกิจกรรมส่วนตัวที่ไม่มีผู้เข้าร่วม';

  @override
  String get upcomingMeetings => 'การประชุมที่กำลังจะมาถึง';

  @override
  String get checkingNext7Days => 'กำลังตรวจสอบ 7 วันถัดไป';

  @override
  String get shortcuts => 'ทางลัด';

  @override
  String get shortcutChangeInstruction => 'คลิกที่ทางลัดเพื่อเปลี่ยน กด Escape เพื่อยกเลิก';

  @override
  String get importDataDescription => 'นำเข้าข้อมูลจากแหล่งอื่น';

  @override
  String get exportConversationsDescription => 'ส่งออกการสนทนาเป็น JSON';

  @override
  String get exportingConversations => 'กำลังส่งออกการสนทนา…';

  @override
  String get deleteKnowledgeGraphQuestion => 'ลบกราฟความรู้หรือไม่';

  @override
  String get connectOmiWithAI => 'เชื่อมต่อ Omi กับผู้ช่วย AI';

  @override
  String get noAPIKeys => 'ไม่มีคีย์ API สร้างหนึ่งรายการเพื่อเริ่มต้น';

  @override
  String get autoCreateWhenDetected => 'สร้างอัตโนมัติเมื่อตรวจพบชื่อ';

  @override
  String get trackPersonalGoals => 'ติดตามเป้าหมายส่วนตัวบนหน้าแรก';

  @override
  String get endpointURL => 'URL ปลายทาง';

  @override
  String get links => 'ลิงก์';

  @override
  String get discordMemberCount => 'สมาชิกกว่า 8000 คนใน Discord';

  @override
  String get userInformation => 'ข้อมูลผู้ใช้';

  @override
  String get capabilities => 'ความสามารถ';

  @override
  String get previewScreenshots => 'ตัวอย่างภาพหน้าจอ';

  @override
  String get holdOnPreparingForm => 'รอสักครู่ เรากำลังเตรียมแบบฟอร์มให้คุณ';

  @override
  String get bySubmittingYouAgreeToOmi => 'การส่งหมายถึงคุณยอมรับ ';

  @override
  String get termsAndPrivacyPolicy => 'ข้อกำหนดและนโยบายความเป็นส่วนตัว';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'ช่วยในการวินิจฉัยปัญหา ลบอัตโนมัติหลังจาก 3 วัน';

  @override
  String get manageYourApp => 'จัดการแอปของคุณ';

  @override
  String get updatingYourApp => 'กำลังอัปเดตแอปของคุณ';

  @override
  String get fetchingYourAppDetails => 'กำลังดึงข้อมูลแอปของคุณ';

  @override
  String get updateAppQuestion => 'อัปเดตแอป?';

  @override
  String get updateAppConfirmation => 'การเปลี่ยนแปลงจะมีผลหลังจากทีมของเราตรวจสอบ';

  @override
  String get updateApp => 'อัปเดตแอป';

  @override
  String get createAndSubmitNewApp => 'สร้างและส่งแอปใหม่';

  @override
  String appsCount(String count) {
    return 'แอป ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'แอปส่วนตัว ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'แอปสาธารณะ ($count)';
  }

  @override
  String get no => 'ไม่';

  @override
  String get subscriptionCancelledSuccessfully =>
      'ยกเลิกการสมัครสมาชิกสำเร็จ จะยังคงใช้งานได้จนถึงสิ้นสุดรอบบิลปัจจุบัน';

  @override
  String get failedToCancelSubscription => 'ไม่สามารถยกเลิกการสมัครสมาชิกได้ กรุณาลองอีกครั้ง';

  @override
  String get invalidPaymentUrl => 'URL การชำระเงินไม่ถูกต้อง';

  @override
  String get permissionsAndTriggers => 'สิทธิ์และทริกเกอร์';

  @override
  String get chatFeatures => 'คุณสมบัติแชท';

  @override
  String get uninstall => 'ถอนการติดตั้ง';

  @override
  String get installs => 'การติดตั้ง';

  @override
  String get priceLabel => 'ราคา';

  @override
  String get updatedLabel => 'อัปเดตเมื่อ';

  @override
  String get createdLabel => 'สร้างเมื่อ';

  @override
  String get featuredLabel => 'แนะนำ';

  @override
  String get cancelSubscriptionQuestion => 'ยกเลิกการสมัครสมาชิก?';

  @override
  String get cancelSubscriptionConfirmation => 'คุณจะยังคงเข้าถึงได้จนถึงสิ้นสุดรอบบิลปัจจุบัน';

  @override
  String get cancelSubscriptionButton => 'ยกเลิกการสมัครสมาชิก';

  @override
  String get cancelling => 'กำลังยกเลิก…';

  @override
  String get betaTesterMessage =>
      'คุณเป็นผู้ทดสอบเบต้าของแอปนี้ ยังไม่เปิดให้สาธารณะ จะเปิดให้สาธารณะเมื่อได้รับการอนุมัติ';

  @override
  String get appUnderReviewMessage =>
      'แอปของคุณกำลังอยู่ระหว่างการตรวจสอบและมองเห็นได้เฉพาะคุณ จะเปิดให้สาธารณะเมื่อได้รับการอนุมัติ';

  @override
  String get appRejectedMessage => 'แอปของคุณถูกปฏิเสธ กรุณาอัปเดตรายละเอียดและส่งใหม่เพื่อตรวจสอบ';

  @override
  String get invalidIntegrationUrl => 'URL การผสานรวมไม่ถูกต้อง';

  @override
  String get tapToComplete => 'แตะเพื่อเสร็จสิ้น';

  @override
  String get invalidSetupInstructionsUrl => 'URL คำแนะนำการตั้งค่าไม่ถูกต้อง';

  @override
  String get pushToTalk => 'กดเพื่อพูด';

  @override
  String get summaryPrompt => 'พรอมต์สรุป';

  @override
  String get pleaseSelectARating => 'กรุณาเลือกคะแนน';

  @override
  String get reviewAddedSuccessfully => 'เพิ่มรีวิวสำเร็จ 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'อัปเดตรีวิวสำเร็จ 🚀';

  @override
  String get failedToSubmitReview => 'ส่งรีวิวไม่สำเร็จ กรุณาลองใหม่';

  @override
  String get addYourReview => 'เพิ่มรีวิวของคุณ';

  @override
  String get editYourReview => 'แก้ไขรีวิวของคุณ';

  @override
  String get writeAReviewOptional => 'เขียนรีวิว (ไม่บังคับ)';

  @override
  String get submitReview => 'ส่งรีวิว';

  @override
  String get updateReview => 'อัปเดตรีวิว';

  @override
  String get yourReview => 'รีวิวของคุณ';

  @override
  String get anonymousUser => 'ผู้ใช้นิรนาม';

  @override
  String get issueActivatingApp => 'เกิดปัญหาในการเปิดใช้งานแอปนี้ กรุณาลองอีกครั้ง';

  @override
  String get dataAccessNoticeDescription =>
      'แอปนี้จะเข้าถึงข้อมูลของคุณ Omi AI ไม่รับผิดชอบต่อวิธีการใช้ แก้ไข หรือลบข้อมูลของคุณโดยแอปนี้';

  @override
  String get copyUrl => 'คัดลอก URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'จ.';

  @override
  String get weekdayTue => 'อ.';

  @override
  String get weekdayWed => 'พ.';

  @override
  String get weekdayThu => 'พฤ.';

  @override
  String get weekdayFri => 'ศ.';

  @override
  String get weekdaySat => 'ส.';

  @override
  String get weekdaySun => 'อา.';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'การเชื่อมต่อ $serviceName เร็วๆ นี้';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'ส่งออกไปยัง $platform แล้ว';
  }

  @override
  String get anotherPlatform => 'แพลตฟอร์มอื่น';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'กรุณาเข้าสู่ระบบ $serviceName ในการตั้งค่า > การเชื่อมต่องาน';
  }

  @override
  String addingToService(String serviceName) {
    return 'กำลังเพิ่มไปยัง $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'เพิ่มไปยัง $serviceName แล้ว';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'ไม่สามารถเพิ่มไปยัง $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'ถูกปฏิเสธสิทธิ์สำหรับ Apple Reminders';

  @override
  String failedToCreateApiKey(String error) {
    return 'ไม่สามารถสร้างคีย์ API ของผู้ให้บริการ: $error';
  }

  @override
  String get createAKey => 'สร้างคีย์';

  @override
  String get apiKeyRevokedSuccessfully => 'เพิกถอนคีย์ API สำเร็จ';

  @override
  String failedToRevokeApiKey(String error) {
    return 'ไม่สามารถเพิกถอนคีย์ API: $error';
  }

  @override
  String get omiApiKeys => 'คีย์ API ของ Omi';

  @override
  String get apiKeysDescription =>
      'คีย์ API ใช้สำหรับการยืนยันตัวตนเมื่อแอปของคุณสื่อสารกับเซิร์ฟเวอร์ Omi ช่วยให้แอปพลิเคชันของคุณสร้างความทรงจำและเข้าถึงบริการ Omi อื่นๆ ได้อย่างปลอดภัย';

  @override
  String get aboutOmiApiKeys => 'เกี่ยวกับคีย์ API ของ Omi';

  @override
  String get yourNewKey => 'คีย์ใหม่ของคุณ:';

  @override
  String get copyToClipboard => 'คัดลอกไปยังคลิปบอร์ด';

  @override
  String get pleaseCopyKeyNow => 'กรุณาคัดลอกตอนนี้และจดไว้ในที่ปลอดภัย ';

  @override
  String get willNotSeeAgain => 'คุณจะไม่สามารถดูได้อีก';

  @override
  String get revokeKey => 'เพิกถอนคีย์';

  @override
  String get revokeApiKeyQuestion => 'เพิกถอนคีย์ API?';

  @override
  String get revokeApiKeyWarning => 'แอปที่ใช้คีย์นี้จะเข้าถึง API ไม่ได้อีก การดำเนินการนี้ไม่สามารถยกเลิกได้';

  @override
  String get revoke => 'เพิกถอน';

  @override
  String get whatWouldYouLikeToCreate => 'คุณต้องการสร้างอะไร?';

  @override
  String get createAnApp => 'สร้างแอป';

  @override
  String get itemApp => 'แอป';

  @override
  String keepItemPublic(String item) {
    return 'เก็บ$itemเป็นสาธารณะ';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'ทำให้$itemเป็นสาธารณะ?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'ทำให้$itemเป็นส่วนตัว?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'หากคุณทำให้$itemเป็นสาธารณะ ทุกคนสามารถใช้งานได้';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'หากคุณทำให้$itemเป็นส่วนตัวตอนนี้ มันจะหยุดทำงานสำหรับทุกคนและจะมองเห็นได้เฉพาะคุณเท่านั้น';
  }

  @override
  String get manageApp => 'จัดการแอป';

  @override
  String deleteItemTitle(String item) {
    return 'ลบ$item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'ลบ$item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return 'การลบ$itemนี้ย้อนกลับไม่ได้';
  }

  @override
  String get revokeKeyQuestion => 'เพิกถอนคีย์?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'ทุกอย่างที่ใช้ \"$keyName\" จะเข้าถึงไม่ได้อีก การดำเนินการนี้ไม่สามารถยกเลิกได้';
  }

  @override
  String get createNewKey => 'สร้างคีย์ใหม่';

  @override
  String get keyNameHint => 'เช่น Claude Desktop';

  @override
  String get pleaseEnterAName => 'กรุณากรอกชื่อ';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'ไม่สามารถสร้างคีย์: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'ไม่สามารถสร้างคีย์ได้ กรุณาลองใหม่อีกครั้ง';

  @override
  String get keyCreated => 'สร้างคีย์แล้ว';

  @override
  String get keyCreatedMessage => 'คีย์ใหม่ของคุณถูกสร้างแล้ว กรุณาคัดลอกตอนนี้ คุณจะไม่สามารถดูได้อีก';

  @override
  String get keyWord => 'คีย์';

  @override
  String get externalAppAccess => 'การเข้าถึงแอปภายนอก';

  @override
  String get externalAppAccessDescription =>
      'แอปที่ติดตั้งต่อไปนี้มีการเชื่อมต่อภายนอกและสามารถเข้าถึงข้อมูลของคุณ เช่น การสนทนาและความทรงจำ';

  @override
  String get noExternalAppsHaveAccess => 'ไม่มีแอปภายนอกที่สามารถเข้าถึงข้อมูลของคุณ';

  @override
  String get maximumSecurityE2ee => 'ความปลอดภัยสูงสุด (E2EE)';

  @override
  String get importantTradeoffs => 'ข้อควรพิจารณาที่สำคัญ:';

  @override
  String get e2eeTradeoff1 => '• คุณสมบัติบางอย่าง เช่น การเชื่อมต่อแอปภายนอก อาจถูกปิดใช้งาน';

  @override
  String get e2eeTradeoff2 => '• หากคุณทำรหัสผ่านหาย ข้อมูลของคุณจะไม่สามารถกู้คืนได้';

  @override
  String get featureComingSoon => 'คุณสมบัตินี้จะมาเร็วๆ นี้!';

  @override
  String get migrationInProgressMessage =>
      'การย้ายข้อมูลกำลังดำเนินการ คุณไม่สามารถเปลี่ยนระดับการป้องกันจนกว่าจะเสร็จสิ้น';

  @override
  String get migrationFailed => 'การย้ายข้อมูลล้มเหลว';

  @override
  String migratingFromTo(String source, String target) {
    return 'กำลังย้ายจาก $source ไปยัง $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total รายการ';
  }

  @override
  String get secureEncryption => 'การเข้ารหัสที่ปลอดภัย';

  @override
  String get endToEndEncryption => 'การเข้ารหัสแบบ end-to-end';

  @override
  String get dataAlwaysEncrypted => 'ไม่ว่าระดับใด ข้อมูลของคุณจะถูกเข้ารหัสเสมอทั้งขณะพักและขณะส่ง';

  @override
  String get readOnlyScope => 'อ่านอย่างเดียว';

  @override
  String get fullAccessScope => 'เข้าถึงเต็มที่';

  @override
  String get readScope => 'อ่าน';

  @override
  String get writeScope => 'เขียน';

  @override
  String get apiKeyCreated => 'สร้างคีย์ API แล้ว!';

  @override
  String get saveKeyWarning => 'บันทึกคีย์นี้ตอนนี้! คุณจะไม่สามารถดูได้อีก';

  @override
  String get yourApiKey => 'คีย์ API ของคุณ';

  @override
  String get tapToCopy => 'แตะเพื่อคัดลอก';

  @override
  String get copyKey => 'คัดลอกคีย์';

  @override
  String get createApiKey => 'สร้างคีย์ API';

  @override
  String get accessDataProgrammatically => 'เข้าถึงข้อมูลของคุณแบบโปรแกรม';

  @override
  String get keyNameLabel => 'ชื่อคีย์';

  @override
  String get keyNamePlaceholder => 'เช่น การเชื่อมต่อแอปของฉัน';

  @override
  String get permissionsLabel => 'สิทธิ์';

  @override
  String get permissionsInfoNote => 'R = อ่าน, W = เขียน ค่าเริ่มต้นเป็นอ่านอย่างเดียวถ้าไม่ได้เลือกอะไร';

  @override
  String get developerApi => 'API นักพัฒนา';

  @override
  String get createAKeyToGetStarted => 'สร้างคีย์เพื่อเริ่มต้น';

  @override
  String errorWithMessage(String error) {
    return 'ข้อผิดพลาด: $error';
  }

  @override
  String get omiTraining => 'การฝึกอบรม Omi';

  @override
  String get trainingDataProgram => 'โปรแกรมข้อมูลการฝึก';

  @override
  String get getOmiUnlimitedFree => 'รับ Omi Pro ฟรีโดยการมีส่วนร่วมข้อมูลของคุณเพื่อฝึกโมเดล AI';

  @override
  String get trainingDataBullets => '• ข้อมูลของคุณช่วยปรับปรุงโมเดล AI\n• แชร์เฉพาะข้อมูลที่ไม่ละเอียดอ่อน';

  @override
  String get learnMoreAtOmiTraining => 'เรียนรู้เพิ่มเติมที่ omi.me/training';

  @override
  String get agreeToContributeData => 'ฉันเข้าใจและยินยอมที่จะมีส่วนร่วมข้อมูลของฉันสำหรับการฝึก AI';

  @override
  String get submitRequest => 'ส่งคำขอ';

  @override
  String get thankYouRequestUnderReview =>
      'ขอบคุณ! คำขอของคุณอยู่ระหว่างการตรวจสอบ เราจะแจ้งให้คุณทราบเมื่อได้รับการอนุมัติ';

  @override
  String planRemainsActiveUntil(String date) {
    return 'แพ็คเกจของคุณจะยังคงใช้งานได้จนถึง $date หลังจากนั้น คุณจะสูญเสียการเข้าถึงฟีเจอร์ไม่จำกัด';
  }

  @override
  String get confirmCancellation => 'ยืนยันการยกเลิก';

  @override
  String get keepMyPlan => 'เก็บแพ็คเกจของฉัน';

  @override
  String get subscriptionSetToCancel => 'การสมัครของคุณถูกตั้งค่าให้ยกเลิกเมื่อสิ้นสุดรอบ';

  @override
  String get switchedToOnDevice => 'เปลี่ยนเป็นการถอดความบนอุปกรณ์';

  @override
  String get couldNotSwitchToFreePlan => 'ไม่สามารถเปลี่ยนเป็นแพ็คเกจฟรีได้ กรุณาลองอีกครั้ง';

  @override
  String get couldNotLoadPlans => 'ไม่สามารถโหลดแพ็คเกจที่มีได้ กรุณาลองอีกครั้ง';

  @override
  String get selectedPlanNotAvailable => 'แพ็คเกจที่เลือกไม่พร้อมใช้งาน กรุณาลองอีกครั้ง';

  @override
  String get upgradeToAnnualPlan => 'อัปเกรดเป็นแพ็คเกจรายปี';

  @override
  String get importantBillingInfo => 'ข้อมูลการเรียกเก็บเงินที่สำคัญ:';

  @override
  String get monthlyPlanContinues => 'แพ็คเกจรายเดือนปัจจุบันของคุณจะดำเนินต่อไปจนถึงสิ้นสุดรอบการเรียกเก็บเงิน';

  @override
  String get paymentMethodCharged =>
      'วิธีการชำระเงินที่มีอยู่ของคุณจะถูกเรียกเก็บโดยอัตโนมัติเมื่อแพ็คเกจรายเดือนของคุณสิ้นสุด';

  @override
  String get annualSubscriptionStarts => 'การสมัครรายปี 12 เดือนของคุณจะเริ่มโดยอัตโนมัติหลังจากการเรียกเก็บเงิน';

  @override
  String get thirteenMonthsCoverage => 'คุณจะได้รับความคุ้มครองรวม 13 เดือน (เดือนปัจจุบัน + 12 เดือนรายปี)';

  @override
  String get confirmUpgrade => 'ยืนยันการอัปเกรด';

  @override
  String get confirmPlanChange => 'ยืนยันการเปลี่ยนแพ็คเกจ';

  @override
  String get confirmAndProceed => 'ยืนยันและดำเนินการต่อ';

  @override
  String get upgradeScheduled => 'กำหนดการอัปเกรด';

  @override
  String get changePlan => 'เปลี่ยนแพ็คเกจ';

  @override
  String get upgradeAlreadyScheduled => 'การอัปเกรดของคุณไปยังแพ็คเกจรายปีถูกกำหนดไว้แล้ว';

  @override
  String get youAreOnUnlimitedPlan => 'คุณอยู่ในแพ็คเกจ Unlimited';

  @override
  String planEndedOn(String date) {
    return 'แพ็คเกจของคุณสิ้นสุดเมื่อ $date\nสมัครใหม่ตอนนี้ - คุณจะถูกเรียกเก็บเงินทันทีสำหรับรอบการเรียกเก็บเงินใหม่';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'แผน $plan ของคุณสิ้นสุดวันที่ $date';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'สมัครใหม่ตอนนี้เพื่อรักษาสิทธิประโยชน์ - ไม่มีค่าใช้จ่ายจนถึง $date';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'แพ็คเกจของคุณถูกตั้งค่าให้ยกเลิกในวันที่ $date\nสมัครใหม่ตอนนี้เพื่อรักษาสิทธิประโยชน์ - ไม่มีค่าใช้จ่ายจนถึง $date';
  }

  @override
  String get annualPlanStartsAutomatically => 'แพ็คเกจรายปีของคุณจะเริ่มโดยอัตโนมัติเมื่อแพ็คเกจรายเดือนของคุณสิ้นสุด';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'แผน $plan ของคุณจะต่ออายุวันที่ $date';
  }

  @override
  String planRenewsOn(String date) {
    return 'แพ็คเกจของคุณต่ออายุในวันที่ $date';
  }

  @override
  String get unlimitedConversations => 'บทสนทนาไม่จำกัด';

  @override
  String get askOmiAnything => 'ถาม Omi อะไรก็ได้เกี่ยวกับชีวิตของคุณ';

  @override
  String get unlockOmiInfiniteMemory => 'ความทรงจำไม่จำกัด';

  @override
  String get youreOnAnnualPlan => 'คุณอยู่ในแพ็คเกจรายปี';

  @override
  String get alreadyBestValuePlan => 'คุณมีแพ็คเกจที่คุ้มค่าที่สุดแล้ว ไม่จำเป็นต้องเปลี่ยนแปลง';

  @override
  String get unableToLoadPlans => 'ไม่สามารถโหลดแผนได้';

  @override
  String get checkConnectionTryAgain => 'ตรวจสอบการเชื่อมต่อแล้วลองอีกครั้ง';

  @override
  String get useFreePlan => 'ใช้แพ็คเกจฟรี';

  @override
  String get continueText => 'ดำเนินการต่อ';

  @override
  String get checkoutExistingSubscription =>
      'คุณมีการสมัครสมาชิกอยู่แล้ว โปรดจัดการการสมัครสมาชิกปัจจุบันแทนการเริ่มใหม่';

  @override
  String get resubscribeFirstToChangePlans => 'สมัครใหม่ก่อนเพื่อเปลี่ยนแผน';

  @override
  String get resubscribe => 'สมัครใหม่';

  @override
  String get couldNotOpenPaymentSettings => 'ไม่สามารถเปิดการตั้งค่าการชำระเงินได้ กรุณาลองอีกครั้ง';

  @override
  String get managePaymentMethod => 'จัดการวิธีการชำระเงิน';

  @override
  String get cancelSubscription => 'ยกเลิกการสมัครสมาชิก';

  @override
  String endsOnDate(String date) {
    return 'สิ้นสุดวันที่ $date';
  }

  @override
  String get active => 'ใช้งานอยู่';

  @override
  String get freePlan => 'แพ็คเกจฟรี';

  @override
  String get configure => 'กำหนดค่า';

  @override
  String get privacyInformation => 'ข้อมูลความเป็นส่วนตัว';

  @override
  String get yourPrivacyMattersToUs => 'ความเป็นส่วนตัวของคุณสำคัญสำหรับเรา';

  @override
  String get whatWeTrack => 'สิ่งที่เราติดตาม';

  @override
  String get anonymityAndPrivacy => 'การไม่เปิดเผยตัวตนและความเป็นส่วนตัว';

  @override
  String get optInAndOptOutOptions => 'ตัวเลือกการเข้าร่วมและไม่เข้าร่วม';

  @override
  String get ourCommitment => 'คำมั่นสัญญาของเรา';

  @override
  String get password => 'รหัสผ่าน';

  @override
  String get saveCredentials => 'บันทึกข้อมูลรับรอง';

  @override
  String get clearCredentials => 'ล้างข้อมูลรับรอง';

  @override
  String summaryGeneratedForDate(String date) {
    return 'สร้างสรุปสำหรับ $date แล้ว';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'ไม่สามารถสร้างสรุปได้ ตรวจสอบให้แน่ใจว่าคุณมีการสนทนาสำหรับวันนั้น';

  @override
  String get summaryNotFound => 'ไม่พบสรุป';

  @override
  String get yourDaysJourney => 'การเดินทางของวันนี้';

  @override
  String get highlights => 'ไฮไลท์';

  @override
  String get unresolvedQuestions => 'คำถามที่ยังไม่ได้แก้ไข';

  @override
  String get decisions => 'การตัดสินใจ';

  @override
  String get learnings => 'สิ่งที่เรียนรู้';

  @override
  String get autoDeletesAfterThreeDays => 'ลบอัตโนมัติหลัง 3 วัน';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'ลบกราฟความรู้สำเร็จ';

  @override
  String get exportStartedMayTakeFewSeconds => 'เริ่มส่งออกแล้ว อาจใช้เวลาสักครู่…';

  @override
  String get configureDailySummaryDigest => 'กำหนดค่าสรุปงานประจำวันของคุณ';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'เข้าถึง $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'ทริกเกอร์โดย $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription และ $triggerDescription';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return '$triggerDescription';
  }

  @override
  String get noSpecificDataAccessConfigured => 'ไม่มีการกำหนดค่าการเข้าถึงข้อมูลเฉพาะ';

  @override
  String get minutes => 'นาที';

  @override
  String get omiHas => 'Omi มี:';

  @override
  String get premiumMinutesUsed => 'ใช้นาทีพรีเมียมแล้ว';

  @override
  String get setupOnDevice => 'ตั้งค่าบนอุปกรณ์';

  @override
  String get forUnlimitedFreeTranscription => 'สำหรับการถอดความฟรีไม่จำกัด';

  @override
  String premiumMinsLeft(int count) {
    return 'เหลือ $count นาทีพรีเมียม';
  }

  @override
  String get alwaysAvailable => 'พร้อมใช้งานเสมอ';

  @override
  String get importHistory => 'ประวัติการนำเข้า';

  @override
  String get noImportsYet => 'ยังไม่มีการนำเข้า';

  @override
  String get selectZipFileToImport => 'เลือกไฟล์ .zip เพื่อนำเข้า!';

  @override
  String get otherDevicesComingSoon => 'อุปกรณ์อื่นๆ เร็วๆ นี้';

  @override
  String get deleteAllLimitlessConversations => 'ลบการสนทนา Limitless ทั้งหมด?';

  @override
  String get deleteAllLimitlessWarning =>
      'บทสนทนาทั้งหมดที่นำเข้าจาก Limitless จะถูกลบ การดำเนินการนี้ไม่สามารถยกเลิกได้';

  @override
  String deletedLimitlessConversations(int count) {
    return 'ลบการสนทนา Limitless $count รายการแล้ว';
  }

  @override
  String get failedToDeleteConversations => 'ไม่สามารถลบการสนทนาได้';

  @override
  String get deleteImportedData => 'ลบข้อมูลที่นำเข้า';

  @override
  String get statusPending => 'รอดำเนินการ';

  @override
  String get statusProcessing => 'กำลังประมวลผล';

  @override
  String get statusCompleted => 'เสร็จสิ้น';

  @override
  String get statusFailed => 'ล้มเหลว';

  @override
  String nConversations(int count) {
    return '$count การสนทนา';
  }

  @override
  String get pleaseEnterName => 'กรุณากรอกชื่อ';

  @override
  String get nameMustBeBetweenCharacters => 'ชื่อต้องมีความยาว 2-40 ตัวอักษร';

  @override
  String get deleteSampleQuestion => 'ลบตัวอย่าง?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'ตัวอย่างเสียงของ $name จะถูกลบ การดำเนินการนี้ไม่สามารถยกเลิกได้';
  }

  @override
  String get confirmDeletion => 'ยืนยันการลบ';

  @override
  String deletePersonConfirmation(String name) {
    return 'การดำเนินการนี้จะลบตัวอย่างเสียงของ $name และย้อนกลับไม่ได้ คำพูดในบทสนทนาที่ผ่านมาจะกลายเป็นผู้พูดที่ไม่มีชื่อ';
  }

  @override
  String get howItWorksTitle => 'มันทำงานอย่างไร?';

  @override
  String get tapToDelete => 'แตะเพื่อลบ';

  @override
  String get newTag => 'ใหม่';

  @override
  String get needHelpChatWithUs => 'ต้องการความช่วยเหลือ? แชทกับเรา';

  @override
  String get localStorageEnabled => 'เปิดใช้งานที่เก็บข้อมูลในเครื่องแล้ว';

  @override
  String get localStorageDisabled => 'ปิดใช้งานที่เก็บข้อมูลในเครื่องแล้ว';

  @override
  String failedToUpdateSettings(String error) {
    return 'ไม่สามารถอัปเดตการตั้งค่า: $error';
  }

  @override
  String get privacyNotice => 'ประกาศความเป็นส่วนตัว';

  @override
  String get recordingsMayCaptureOthers =>
      'การบันทึกอาจบันทึกเสียงของผู้อื่น ตรวจสอบให้แน่ใจว่าคุณได้รับความยินยอมจากผู้เข้าร่วมทุกคนก่อนเปิดใช้งาน';

  @override
  String get enable => 'เปิดใช้งาน';

  @override
  String get storeAudioOnPhone => 'เก็บเสียงไว้ในโทรศัพท์';

  @override
  String get on => 'เปิด';

  @override
  String get storeAudioDescription =>
      'เล่นบทสนทนาล่าสุดจากโทรศัพท์ได้ทันที Omi เก็บเสียงย้อนหลัง 7 วันได้สูงสุด 2 GB และเก็บเสียงที่ยังอัปโหลดไม่เสร็จไว้เสมอ เลือก “ตลอดไป” เพื่อเก็บทุกอย่าง';

  @override
  String get cloudStorageEnabled => 'เปิดใช้งานที่เก็บข้อมูลบนคลาวด์แล้ว';

  @override
  String get cloudStorageDisabled => 'ปิดใช้งานที่เก็บข้อมูลบนคลาวด์แล้ว';

  @override
  String get enableCloudStorage => 'เปิดใช้งานที่เก็บข้อมูลบนคลาวด์';

  @override
  String get storeAudioOnCloud => 'จัดเก็บเสียงบนคลาวด์';

  @override
  String get cloudStorageDialogMessage =>
      'การบันทึกแบบเรียลไทม์ของคุณจะถูกเก็บไว้ในที่เก็บข้อมูลคลาวด์ส่วนตัวขณะที่คุณพูด';

  @override
  String get storeAudioCloudDescription => 'อัปโหลดการบันทึกของคุณขณะที่คุณพูด เพื่อให้เล่นย้อนกลับได้ภายหลัง';

  @override
  String get downloadingFirmware => 'กำลังดาวน์โหลดเฟิร์มแวร์';

  @override
  String get installingFirmware => 'กำลังติดตั้งเฟิร์มแวร์';

  @override
  String get firmwareUpdateWarning => 'อย่าปิดแอปหรือปิดอุปกรณ์ อาจทำให้อุปกรณ์เสียหายได้';

  @override
  String get firmwareUpdated => 'อัปเดตเฟิร์มแวร์แล้ว';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'กรุณารีสตาร์ท $deviceName ของคุณเพื่อให้การอัปเดตเสร็จสมบูรณ์';
  }

  @override
  String get yourDeviceIsUpToDate => 'อุปกรณ์ของคุณเป็นเวอร์ชันล่าสุดแล้ว';

  @override
  String get currentVersion => 'เวอร์ชันปัจจุบัน';

  @override
  String get latestVersion => 'เวอร์ชันล่าสุด';

  @override
  String get whatsNew => 'มีอะไรใหม่';

  @override
  String get installUpdate => 'ติดตั้งการอัปเดต';

  @override
  String get updateNow => 'อัปเดตตอนนี้';

  @override
  String get updateGuide => 'คู่มือการอัปเดต';

  @override
  String get checkingForUpdates => 'กำลังตรวจสอบการอัปเดต';

  @override
  String get checkingFirmwareVersion => 'กำลังตรวจสอบเวอร์ชันเฟิร์มแวร์…';

  @override
  String get firmwareUpdate => 'อัปเดตเฟิร์มแวร์';

  @override
  String get payments => 'การชำระเงิน';

  @override
  String get connectPaymentMethodInfo => 'เชื่อมต่อวิธีการชำระเงินด้านล่างเพื่อเริ่มรับการจ่ายเงินสำหรับแอปของคุณ';

  @override
  String get selectedPaymentMethod => 'วิธีการชำระเงินที่เลือก';

  @override
  String get availablePaymentMethods => 'วิธีการชำระเงินที่มี';

  @override
  String get activeStatus => 'ใช้งานอยู่';

  @override
  String get connectedStatus => 'เชื่อมต่อแล้ว';

  @override
  String get notConnectedStatus => 'ไม่ได้เชื่อมต่อ';

  @override
  String get setActive => 'ตั้งเป็นใช้งาน';

  @override
  String get getPaidThroughStripe => 'รับเงินจากการขายแอปของคุณผ่าน Stripe';

  @override
  String get monthlyPayouts => 'การจ่ายเงินรายเดือน';

  @override
  String get monthlyPayoutsDescription => 'รับเงินรายเดือนโดยตรงเข้าบัญชีของคุณเมื่อรายได้ถึง \$10';

  @override
  String get secureAndReliable => 'ปลอดภัยและเชื่อถือได้';

  @override
  String get stripeSecureDescription => 'Stripe รับประกันการโอนรายได้จากแอปของคุณอย่างปลอดภัยและตรงเวลา';

  @override
  String get selectYourCountry => 'เลือกประเทศของคุณ';

  @override
  String get countrySelectionPermanent => 'การเลือกประเทศของคุณเป็นการถาวรและไม่สามารถเปลี่ยนแปลงได้ในภายหลัง';

  @override
  String get byClickingConnectNow => 'การคลิก \"เชื่อมต่อตอนนี้\" หมายความว่าคุณยอมรับ';

  @override
  String get stripeConnectedAccountAgreement => 'ข้อตกลงบัญชี Stripe Connected';

  @override
  String get errorConnectingToStripe => 'เกิดข้อผิดพลาดในการเชื่อมต่อกับ Stripe! กรุณาลองใหม่ภายหลัง';

  @override
  String get connectingYourStripeAccount => 'กำลังเชื่อมต่อบัญชี Stripe ของคุณ';

  @override
  String get stripeOnboardingInstructions =>
      'กรุณาดำเนินการลงทะเบียน Stripe ให้เสร็จสิ้นในเบราว์เซอร์ของคุณ หน้านี้จะอัปเดตโดยอัตโนมัติเมื่อเสร็จสิ้น';

  @override
  String get failedTryAgain => 'ล้มเหลว? ลองอีกครั้ง';

  @override
  String get illDoItLater => 'ฉันจะทำทีหลัง';

  @override
  String get successfullyConnected => 'เชื่อมต่อสำเร็จ!';

  @override
  String get stripeReadyForPayments =>
      'บัญชี Stripe ของคุณพร้อมรับการชำระเงินแล้ว คุณสามารถเริ่มสร้างรายได้จากการขายแอปได้ทันที';

  @override
  String get updateStripeDetails => 'อัปเดตรายละเอียด Stripe';

  @override
  String get errorUpdatingStripeDetails => 'เกิดข้อผิดพลาดในการอัปเดตรายละเอียด Stripe! กรุณาลองใหม่ภายหลัง';

  @override
  String get updatePayPal => 'อัปเดต PayPal';

  @override
  String get setUpPayPal => 'ตั้งค่า PayPal';

  @override
  String get updatePayPalAccountDetails => 'อัปเดตรายละเอียดบัญชี PayPal ของคุณ';

  @override
  String get connectPayPalToReceivePayments => 'เชื่อมต่อบัญชี PayPal ของคุณเพื่อเริ่มรับการชำระเงินสำหรับแอปของคุณ';

  @override
  String get paypalEmail => 'อีเมล PayPal';

  @override
  String get paypalMeLink => 'ลิงก์ PayPal.me';

  @override
  String get stripeRecommendation =>
      'หาก Stripe พร้อมใช้งานในประเทศของคุณ เราขอแนะนำอย่างยิ่งให้ใช้เพื่อการจ่ายเงินที่รวดเร็วและง่ายขึ้น';

  @override
  String get updatePayPalDetails => 'อัปเดตรายละเอียด PayPal';

  @override
  String get savePayPalDetails => 'บันทึกรายละเอียด PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'กรุณาใส่อีเมล PayPal ของคุณ';

  @override
  String get pleaseEnterPayPalMeLink => 'กรุณาใส่ลิงก์ PayPal.me ของคุณ';

  @override
  String get doNotIncludeHttpInLink => 'อย่าใส่ http หรือ https หรือ www ในลิงก์';

  @override
  String get pleaseEnterValidPayPalMeLink => 'กรุณาใส่ลิงก์ PayPal.me ที่ถูกต้อง';

  @override
  String get pleaseEnterValidEmail => 'กรุณากรอกที่อยู่อีเมลที่ถูกต้อง';

  @override
  String get syncingYourRecordings => 'กำลังซิงค์การบันทึกของคุณ';

  @override
  String get syncYourRecordings => 'ซิงค์การบันทึกของคุณ';

  @override
  String get syncNow => 'ซิงค์เดี๋ยวนี้';

  @override
  String get error => 'ข้อผิดพลาด';

  @override
  String get speechSamples => 'ตัวอย่างเสียง';

  @override
  String additionalSampleIndex(String index) {
    return 'ตัวอย่างเพิ่มเติม $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'ระยะเวลา: $seconds วินาที';
  }

  @override
  String get additionalSpeechSampleRemoved => 'ลบตัวอย่างเสียงเพิ่มเติมแล้ว';

  @override
  String get consentDataMessage =>
      'เมื่อดำเนินการต่อ การสนทนา การบันทึก และข้อมูลส่วนบุคคลของคุณจะถูกจัดเก็บอย่างปลอดภัยบนเซิร์ฟเวอร์ของเรา การบันทึกเสียงและการถอดความของคุณจะถูกประมวลผลโดยบริการ AI ของบุคคลที่สาม (รวมถึง Deepgram สำหรับการถอดความ และ OpenAI สำหรับการวิเคราะห์) เพื่อมอบข้อมูลเชิงลึกที่ขับเคลื่อนด้วย AI และเปิดใช้งานคุณสมบัติทั้งหมดของแอป';

  @override
  String get tasksEmptyStateMessage => 'เริ่มการสนทนาเพื่อสร้างงาน';

  @override
  String get clearChatAction => 'ล้างแชท';

  @override
  String get enableApps => 'เปิดใช้งานแอป';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'แสดงเพิ่มเติม ↓';

  @override
  String get showLess => 'แสดงน้อยลง ↑';

  @override
  String get loadingYourRecording => 'กำลังโหลดการบันทึกของคุณ…';

  @override
  String get photoDiscardedMessage => 'ภาพนี้ถูกละทิ้งเนื่องจากไม่สำคัญ';

  @override
  String get analyzing => 'กำลังวิเคราะห์…';

  @override
  String get searchCountries => 'ค้นหาประเทศ...';

  @override
  String get checkingAppleWatch => 'กำลังตรวจสอบ Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'ติดตั้ง Omi บน\nApple Watch ของคุณ';

  @override
  String get installOmiOnAppleWatchDescription =>
      'หากต้องการใช้ Apple Watch กับ Omi คุณต้องติดตั้งแอป Omi บนนาฬิกาก่อน';

  @override
  String get openOmiOnAppleWatch => 'เปิด Omi บน\nApple Watch ของคุณ';

  @override
  String get openOmiOnAppleWatchDescription => 'แอป Omi ติดตั้งบน Apple Watch ของคุณแล้ว เปิดแอปแล้วแตะเริ่มต้น';

  @override
  String get openWatchApp => 'เปิดแอป Watch';

  @override
  String get iveInstalledAndOpenedTheApp => 'ฉันได้ติดตั้งและเปิดแอปแล้ว';

  @override
  String get unableToOpenWatchApp => 'เปิดแอป Watch บน iPhone ของคุณ ค้นหา Omi ในหมวดแอปที่พร้อมใช้ แล้วแตะติดตั้ง';

  @override
  String get appleWatchConnectedSuccessfully => 'เชื่อมต่อ Apple Watch สำเร็จ!';

  @override
  String get appleWatchNotReachable => 'เชื่อมต่อกับ Apple Watch ของคุณไม่สำเร็จ เปิด Omi บนนาฬิกาแล้วลองใหม่';

  @override
  String errorCheckingConnection(String error) {
    return 'เกิดข้อผิดพลาดในการตรวจสอบการเชื่อมต่อ: $error';
  }

  @override
  String get muted => 'ปิดเสียง';

  @override
  String get processNow => 'ประมวลผลเดี๋ยวนี้';

  @override
  String get finishedConversation => 'จบการสนทนา?';

  @override
  String get stopRecordingConfirmation => 'หยุดบันทึกและสรุปบทสนทนาตอนนี้ไหม?';

  @override
  String get conversationEndsManually => 'การสนทนาจะจบลงด้วยตนเองเท่านั้น';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'การสนทนาจะถูกสรุปหลังจาก $minutes นาที$suffix ที่ไม่มีเสียงพูด';
  }

  @override
  String get dontAskAgain => 'ไม่ต้องถามอีก';

  @override
  String get waitingForTranscriptOrPhotos => 'กำลังรอการถอดเสียงหรือรูปภาพ…';

  @override
  String get noSummaryYet => 'ยังไม่มีสรุป';

  @override
  String hints(String text) {
    return 'คำแนะนำ: $text';
  }

  @override
  String get testConversationPrompt => 'ทดสอบพรอมต์การสนทนา';

  @override
  String get prompt => 'พรอมต์';

  @override
  String get result => 'ผลลัพธ์:';

  @override
  String get compareTranscripts => 'เปรียบเทียบการถอดเสียง';

  @override
  String get notHelpful => 'ไม่เป็นประโยชน์';

  @override
  String get exportTasksWithOneTap => 'ส่งออกงานด้วยการแตะครั้งเดียว!';

  @override
  String get inProgress => 'กำลังดำเนินการ';

  @override
  String get photos => 'รูปภาพ';

  @override
  String get rawData => 'ข้อมูลดิบ';

  @override
  String get content => 'เนื้อหา';

  @override
  String get noSummary => 'ไม่มีสรุป';

  @override
  String get updateOmiFirmware => 'อัปเดตเฟิร์มแวร์ Omi';

  @override
  String get anErrorOccurredTryAgain => 'เกิดข้อผิดพลาด กรุณาลองอีกครั้ง';

  @override
  String get welcomeBackSimple => 'ยินดีต้อนรับกลับ';

  @override
  String get addVocabularyDescription => 'เพิ่มคำที่ Omi ควรจดจำระหว่างการถอดเสียง';

  @override
  String get enterWordsCommaSeparated => 'ป้อนคำ (คั่นด้วยเครื่องหมายจุลภาค)';

  @override
  String get whenToReceiveDailySummary => 'เมื่อใดที่จะรับสรุปประจำวัน';

  @override
  String get checkingNextSevenDays => 'ตรวจสอบ 7 วันข้างหน้า';

  @override
  String failedToDeleteError(String error) {
    return 'ลบไม่สำเร็จ: $error';
  }

  @override
  String get developerApiKeys => 'คีย์ API นักพัฒนา';

  @override
  String get noApiKeysCreateOne => 'ไม่มีคีย์ API สร้างหนึ่งเพื่อเริ่มต้น';

  @override
  String get commandRequired => 'ต้องใช้ ⌘';

  @override
  String get spaceKey => 'Space';

  @override
  String loadMoreRemaining(String count) {
    return 'โหลดเพิ่มเติม (เหลือ $count)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'ผู้ใช้ระดับ $percentile% แรก';
  }

  @override
  String get wrappedMinutes => 'นาที';

  @override
  String get wrappedConversations => 'บทสนทนา';

  @override
  String get wrappedDaysActive => 'วันที่ใช้งาน';

  @override
  String get wrappedYouTalkedAbout => 'คุณพูดถึง';

  @override
  String get wrappedActionItems => 'งาน';

  @override
  String get wrappedTasksCreated => 'งานที่สร้าง';

  @override
  String get wrappedCompleted => 'เสร็จสิ้น';

  @override
  String wrappedCompletionRate(String rate) {
    return 'อัตราความสำเร็จ $rate%';
  }

  @override
  String get wrappedYourTopDays => 'วันที่ดีที่สุดของคุณ';

  @override
  String get wrappedBestMoments => 'ช่วงเวลาที่ดีที่สุด';

  @override
  String get wrappedMyBuddies => 'เพื่อนของฉัน';

  @override
  String get wrappedCouldntStopTalkingAbout => 'หยุดพูดถึงไม่ได้';

  @override
  String get wrappedShow => 'รายการ';

  @override
  String get wrappedMovie => 'ภาพยนตร์';

  @override
  String get wrappedBook => 'หนังสือ';

  @override
  String get wrappedCelebrity => 'คนดัง';

  @override
  String get wrappedFood => 'อาหาร';

  @override
  String get wrappedMovieRecs => 'แนะนำหนังให้เพื่อน';

  @override
  String get wrappedBiggest => 'ใหญ่ที่สุด';

  @override
  String get wrappedStruggle => 'ความท้าทาย';

  @override
  String get wrappedButYouPushedThrough => 'แต่คุณผ่านมาได้ 💪';

  @override
  String get wrappedWin => 'ชัยชนะ';

  @override
  String get wrappedYouDidIt => 'คุณทำได้! 🎉';

  @override
  String get wrappedTopPhrases => '5 วลียอดนิยม';

  @override
  String get wrappedMins => 'นาที';

  @override
  String get wrappedConvos => 'บทสนทนา';

  @override
  String get wrappedDays => 'วัน';

  @override
  String get wrappedMyBuddiesLabel => 'เพื่อนของฉัน';

  @override
  String get wrappedObsessionsLabel => 'สิ่งที่หมกมุ่น';

  @override
  String get wrappedStruggleLabel => 'ความท้าทาย';

  @override
  String get wrappedWinLabel => 'ชัยชนะ';

  @override
  String get wrappedTopPhrasesLabel => 'วลียอดนิยม';

  @override
  String get wrappedLetsHitRewind => 'มาย้อนกลับไปดู';

  @override
  String get wrappedGenerateMyWrapped => 'สร้าง Wrapped ของฉัน';

  @override
  String get wrappedProcessingDefault => 'กำลังประมวลผล…';

  @override
  String get wrappedCreatingYourStory => 'กำลังสร้าง\nเรื่องราวปี 2025 ของคุณ…';

  @override
  String get wrappedSomethingWentWrong => 'เกิดข้อผิดพลาด\nบางอย่าง';

  @override
  String get wrappedAnErrorOccurred => 'เกิดข้อผิดพลาด';

  @override
  String get wrappedTryAgain => 'ลองอีกครั้ง';

  @override
  String get wrappedNoDataAvailable => 'ไม่มีข้อมูล';

  @override
  String get wrappedOmiLifeRecap => 'สรุปชีวิต Omi';

  @override
  String get wrappedSwipeUpToBegin => 'ปัดขึ้นเพื่อเริ่ม';

  @override
  String get wrappedShareText => 'ปี 2025 ของฉัน จดจำโดย Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'แชร์ไม่สำเร็จ กรุณาลองอีกครั้ง';

  @override
  String get wrappedFailedToStartGeneration => 'เริ่มสร้างไม่สำเร็จ กรุณาลองอีกครั้ง';

  @override
  String get wrappedStarting => 'กำลังเริ่ม…';

  @override
  String get wrappedShare => 'แชร์';

  @override
  String get wrappedShareYourWrapped => 'แชร์ Wrapped ของคุณ';

  @override
  String get wrappedMy2025 => 'ปี 2025 ของฉัน';

  @override
  String get wrappedRememberedByOmi => 'จดจำโดย Omi';

  @override
  String get wrappedMostFunDay => 'สนุกที่สุด';

  @override
  String get wrappedMostProductiveDay => 'มีประสิทธิภาพที่สุด';

  @override
  String get wrappedMostIntenseDay => 'เข้มข้นที่สุด';

  @override
  String get wrappedFunniestMoment => 'ตลกที่สุด';

  @override
  String get wrappedMostCringeMoment => 'น่าอายที่สุด';

  @override
  String get wrappedMinutesLabel => 'นาที';

  @override
  String get wrappedConversationsLabel => 'บทสนทนา';

  @override
  String get wrappedDaysActiveLabel => 'วันที่ใช้งาน';

  @override
  String get wrappedTasksGenerated => 'งานที่สร้าง';

  @override
  String get wrappedTasksCompleted => 'งานที่เสร็จ';

  @override
  String get wrappedTopFivePhrases => '5 วลียอดนิยม';

  @override
  String get wrappedAGreatDay => 'วันที่ยอดเยี่ยม';

  @override
  String get wrappedGettingItDone => 'ทำให้สำเร็จ';

  @override
  String get wrappedAChallenge => 'ความท้าทาย';

  @override
  String get wrappedAHilariousMoment => 'ช่วงเวลาตลก';

  @override
  String get wrappedThatAwkwardMoment => 'ช่วงเวลาน่าอาย';

  @override
  String get wrappedYouHadFunnyMoments => 'คุณมีช่วงเวลาตลกปีนี้!';

  @override
  String get wrappedWeveAllBeenThere => 'เราทุกคนเคยผ่านมา!';

  @override
  String get wrappedFriend => 'เพื่อน';

  @override
  String get wrappedYourBuddy => 'เพื่อนของคุณ!';

  @override
  String get wrappedNotMentioned => 'ไม่ได้กล่าวถึง';

  @override
  String get wrappedTheHardPart => 'ส่วนที่ยาก';

  @override
  String get wrappedPersonalGrowth => 'การเติบโตส่วนบุคคล';

  @override
  String get wrappedFunDay => 'สนุก';

  @override
  String get wrappedProductiveDay => 'มีประสิทธิภาพ';

  @override
  String get wrappedIntenseDay => 'เข้มข้น';

  @override
  String get wrappedFunnyMomentTitle => 'ช่วงเวลาตลก';

  @override
  String get wrappedCringeMomentTitle => 'ช่วงเวลาน่าอาย';

  @override
  String get wrappedYouTalkedAboutBadge => 'คุณพูดถึง';

  @override
  String get wrappedCompletedLabel => 'เสร็จสิ้น';

  @override
  String get wrappedMyBuddiesCard => 'เพื่อนของฉัน';

  @override
  String get wrappedBuddiesLabel => 'เพื่อน';

  @override
  String get wrappedObsessionsLabelUpper => 'ความหลงใหล';

  @override
  String get wrappedStruggleLabelUpper => 'ความท้าทาย';

  @override
  String get wrappedWinLabelUpper => 'ชัยชนะ';

  @override
  String get wrappedTopPhrasesLabelUpper => 'วลียอดนิยม';

  @override
  String get wrappedYourHeader => 'วันที่ดีที่สุด';

  @override
  String get wrappedTopDaysHeader => 'ของคุณ';

  @override
  String get wrappedYourTopDaysBadge => 'วันที่ดีที่สุดของคุณ';

  @override
  String get wrappedBestHeader => 'ดีที่สุด';

  @override
  String get wrappedMomentsHeader => 'ช่วงเวลา';

  @override
  String get wrappedBestMomentsBadge => 'ช่วงเวลาดีที่สุด';

  @override
  String get wrappedBiggestHeader => 'ใหญ่ที่สุด';

  @override
  String get wrappedStruggleHeader => 'ความท้าทาย';

  @override
  String get wrappedWinHeader => 'ชัยชนะ';

  @override
  String get wrappedButYouPushedThroughEmoji => 'แต่คุณผ่านมาได้ 💪';

  @override
  String get wrappedYouDidItEmoji => 'คุณทำได้! 🎉';

  @override
  String get wrappedHours => 'ชั่วโมง';

  @override
  String get wrappedActions => 'การกระทำ';

  @override
  String get multipleSpeakersDetected => 'ตรวจพบผู้พูดหลายคน';

  @override
  String get multipleSpeakersDescription =>
      'ดูเหมือนว่าจะมีผู้พูดหลายคนในการบันทึก กรุณาตรวจสอบว่าคุณอยู่ในที่เงียบและลองอีกครั้ง';

  @override
  String get invalidRecordingDetected => 'ตรวจพบการบันทึกที่ไม่ถูกต้อง';

  @override
  String get notEnoughSpeechDescription => 'ตรวจไม่พบคำพูดเพียงพอ กรุณาพูดมากขึ้นและลองอีกครั้ง';

  @override
  String get speechDurationDescription => 'กรุณาตรวจสอบว่าคุณพูดอย่างน้อย 5 วินาทีและไม่เกิน 90 วินาที';

  @override
  String get connectionLostDescription =>
      'การเชื่อมต่อถูกขัดจังหวะ กรุณาตรวจสอบการเชื่อมต่ออินเทอร์เน็ตของคุณและลองอีกครั้ง';

  @override
  String get howToTakeGoodSample => 'วิธีการทำตัวอย่างที่ดี?';

  @override
  String get goodSampleInstructions =>
      '1. ตรวจสอบว่าคุณอยู่ในที่เงียบ\n2. พูดชัดเจนและเป็นธรรมชาติ\n3. ตรวจสอบว่าอุปกรณ์ของคุณอยู่ในตำแหน่งธรรมชาติบนคอของคุณ\n\nเมื่อสร้างแล้ว คุณสามารถปรับปรุงหรือทำใหม่ได้เสมอ';

  @override
  String get noDeviceConnectedUseMic => 'ไม่มีอุปกรณ์ที่เชื่อมต่อ จะใช้ไมโครโฟนของโทรศัพท์';

  @override
  String get doItAgain => 'ทำอีกครั้ง';

  @override
  String get listenToSpeechProfile => 'ฟังโปรไฟล์เสียงของฉัน ➡️';

  @override
  String get recognizingOthers => 'การจดจำผู้อื่น 👀';

  @override
  String get keepGoingGreat => 'ทำต่อไป คุณทำได้ดีมาก';

  @override
  String get somethingWentWrongTryAgain => 'เกิดข้อผิดพลาด! กรุณาลองใหม่อีกครั้งในภายหลัง';

  @override
  String get uploadingVoiceProfile => 'กำลังอัปโหลดโปรไฟล์เสียงของคุณ….';

  @override
  String get memorizingYourVoice => 'กำลังจดจำเสียงของคุณ…';

  @override
  String get personalizingExperience => 'กำลังปรับแต่งประสบการณ์ของคุณ…';

  @override
  String get keepSpeakingUntil100 => 'พูดต่อไปจนกว่าจะถึง 100%';

  @override
  String get greatJobAlmostThere => 'ทำได้ดีมาก ใกล้เสร็จแล้ว';

  @override
  String get soCloseJustLittleMore => 'ใกล้มากแล้ว อีกนิดเดียว';

  @override
  String get notificationFrequency => 'ความถี่การแจ้งเตือน';

  @override
  String get controlNotificationFrequency => 'ควบคุมความถี่ที่ Omi ส่งการแจ้งเตือนเชิงรุกให้คุณ';

  @override
  String get yourScore => 'คะแนนของคุณ';

  @override
  String get dailyScoreBreakdown => 'รายละเอียดคะแนนประจำวัน';

  @override
  String get todaysScore => 'คะแนนวันนี้';

  @override
  String get tasksCompleted => 'งานที่เสร็จแล้ว';

  @override
  String get completionRate => 'อัตราความสำเร็จ';

  @override
  String get howItWorks => 'วิธีการทำงาน';

  @override
  String get dailyScoreExplanation => 'คะแนนประจำวันของคุณขึ้นอยู่กับการทำงานเสร็จ ทำงานให้เสร็จเพื่อเพิ่มคะแนน!';

  @override
  String get notificationFrequencyDescription => 'ควบคุมความถี่ที่ Omi ส่งการแจ้งเตือนเชิงรุกและการเตือนความจำให้คุณ';

  @override
  String get sliderOff => 'ปิด';

  @override
  String get sliderMax => 'สูงสุด';

  @override
  String summaryGeneratedFor(String date) {
    return 'สร้างสรุปสำหรับ $date';
  }

  @override
  String get failedToGenerateSummary => 'ไม่สามารถสร้างสรุปได้ ตรวจสอบให้แน่ใจว่าคุณมีการสนทนาในวันนั้น';

  @override
  String get recap => 'สรุป';

  @override
  String deleteQuoted(String name) {
    return 'ลบ \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'ย้าย $count การสนทนาไปที่:';
  }

  @override
  String get noFolder => 'ไม่มีโฟลเดอร์';

  @override
  String get removeFromAllFolders => 'ลบออกจากทุกโฟลเดอร์';

  @override
  String get searchAppsPlaceholder => 'ค้นหาใน 1500+ แอป';

  @override
  String get filters => 'ตัวกรอง';

  @override
  String get frequencyOff => 'ปิด';

  @override
  String get frequencyMinimal => 'น้อยที่สุด';

  @override
  String get frequencyLow => 'ต่ำ';

  @override
  String get frequencyBalanced => 'สมดุล';

  @override
  String get frequencyHigh => 'สูง';

  @override
  String get frequencyMaximum => 'สูงสุด';

  @override
  String get frequencyDescOff => 'ไม่มีการแจ้งเตือนเชิงรุก';

  @override
  String get frequencyDescMinimal => 'เฉพาะเรื่องเร่งด่วน ประมาณ 1–3 รายการต่อวัน';

  @override
  String get frequencyDescLow => 'เฉพาะเรื่องสำคัญ ประมาณ 3–5 รายการต่อวัน';

  @override
  String get frequencyDescBalanced => 'คำแนะนำที่มีประโยชน์ ประมาณ 5–8 รายการต่อวัน';

  @override
  String get frequencyDescHigh => 'คำแนะนำเพิ่มเติม ประมาณ 6–9 รายการต่อวัน';

  @override
  String get frequencyDescMaximum => 'ทุกการเชื่อมโยงที่มีประโยชน์ สูงสุด 9 รายการต่อวัน';

  @override
  String get clearChatQuestion => 'ล้างแชท?';

  @override
  String get syncingMessages => 'กำลังซิงค์ข้อความกับเซิร์ฟเวอร์…';

  @override
  String get chatAppsTitle => 'แอปแชท';

  @override
  String get selectApp => 'เลือกแอป';

  @override
  String get noChatAppsEnabled => 'ไม่มีแอปแชทที่เปิดใช้งาน\nแตะ \"เปิดใช้งานแอป\" เพื่อเพิ่ม';

  @override
  String get disable => 'ปิดใช้งาน';

  @override
  String get photoLibrary => 'คลังภาพ';

  @override
  String get chooseFile => 'เลือกไฟล์';

  @override
  String get connectAiAssistantsToYourData => 'เชื่อมต่อผู้ช่วย AI กับข้อมูลของคุณ';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'ติดตามเป้าหมายส่วนตัวของคุณบนหน้าหลัก';

  @override
  String get deleteRecording => 'ลบการบันทึก';

  @override
  String get thisCannotBeUndone => 'การดำเนินการนี้ไม่สามารถยกเลิกได้';

  @override
  String get sdCard => 'SD Card';

  @override
  String get fromSd => 'จาก SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'กำลังซิงค์';

  @override
  String get failedStatus => 'ล้มเหลว';

  @override
  String etaLabel(String time) {
    return 'ETA: $time';
  }

  @override
  String get phone => 'โทรศัพท์';

  @override
  String get cancelSync => 'ยกเลิกการซิงค์';

  @override
  String get cancelSyncMessage => 'ข้อมูลที่ดาวน์โหลดแล้วจะถูกบันทึกไว้ คุณสามารถดำเนินการต่อได้ภายหลัง';

  @override
  String get syncCancelled => 'ยกเลิกการซิงค์แล้ว';

  @override
  String get deleteProcessedFiles => 'ลบไฟล์ที่ประมวลผลแล้ว';

  @override
  String get processedFilesDeleted => 'ลบไฟล์ที่ประมวลผลแล้ว';

  @override
  String get deviceNotResponding => 'อุปกรณ์ไม่ตอบสนอง กรุณาลองอีกครั้ง';

  @override
  String get sdCardProcessing => 'กำลังประมวลผล SD Card';

  @override
  String sdCardProcessingMessage(int count) {
    return 'กำลังประมวลผล $count การบันทึก ไฟล์จะถูกลบออกจาก SD card หลังจากนั้น';
  }

  @override
  String get process => 'ประมวลผล';

  @override
  String get processingFailed => 'การประมวลผลล้มเหลว';

  @override
  String get downloadingFromSdCard => 'กำลังดาวน์โหลดจาก SD Card';

  @override
  String conversationsCreated(int count) {
    return 'สร้าง $count บทสนทนาแล้ว';
  }

  @override
  String get internetRequired => 'ต้องมีอินเทอร์เน็ต';

  @override
  String get processAudio => 'ประมวลผลเสียง';

  @override
  String get start => 'เริ่ม';

  @override
  String get noRecordings => 'ไม่มีการบันทึก';

  @override
  String get audioFromOmiWillAppearHere => 'เสียงจากอุปกรณ์ Omi ของคุณจะปรากฏที่นี่';

  @override
  String get deleteProcessed => 'ลบที่ประมวลผลแล้ว';

  @override
  String get tryDifferentFilter => 'ลองใช้ตัวกรองอื่น';

  @override
  String get recordings => 'การบันทึก';

  @override
  String get enableRemindersAccess => 'กรุณาเปิดใช้งานการเข้าถึงการเตือนในการตั้งค่าเพื่อใช้การเตือนของ Apple';

  @override
  String todayAtTime(String time) {
    return 'วันนี้ เวลา $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'เมื่อวาน เวลา $time';
  }

  @override
  String get lessThanAMinute => 'น้อยกว่าหนึ่งนาที';

  @override
  String estimatedMinutes(int count) {
    return '~$count นาที';
  }

  @override
  String estimatedHours(int count) {
    return '~$count ชั่วโมง';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'โดยประมาณ: เหลือ $time';
  }

  @override
  String get summarizingConversation => 'กำลังสรุปการสนทนา…\nอาจใช้เวลาสักครู่';

  @override
  String get resummarizingConversation => 'กำลังสรุปการสนทนาใหม่…\nอาจใช้เวลาสักครู่';

  @override
  String get nothingInterestingRetry => 'ไม่พบสิ่งที่น่าสนใจ\nต้องการลองอีกครั้งไหม?';

  @override
  String get noSummaryForConversation => 'ไม่มีสรุป\nสำหรับการสนทนานี้';

  @override
  String get unknownLocation => 'ตำแหน่งที่ไม่รู้จัก';

  @override
  String get couldNotLoadMap => 'ไม่สามารถโหลดแผนที่ได้';

  @override
  String get triggerConversationIntegration => 'เรียกใช้การผสานการสร้างการสนทนา';

  @override
  String get webhookUrlNotSet => 'ยังไม่ได้ตั้งค่า Webhook URL';

  @override
  String get setWebhookUrlInSettings => 'กรุณาตั้งค่า webhook URL ในการตั้งค่านักพัฒนาเพื่อใช้ฟีเจอร์นี้';

  @override
  String get sendWebUrl => 'ส่ง URL เว็บ';

  @override
  String get sendTranscript => 'ส่งบทถอดความ';

  @override
  String get sendSummary => 'ส่งสรุป';

  @override
  String get debugModeDetected => 'ตรวจพบโหมดดีบัก';

  @override
  String get performanceReduced => 'ประสิทธิภาพอาจลดลง';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'ปิดอัตโนมัติใน $seconds วินาที';
  }

  @override
  String get modelRequired => 'ต้องการโมเดล';

  @override
  String get downloadWhisperModel => 'ดาวน์โหลดโมเดล whisper เพื่อใช้การถอดความบนอุปกรณ์';

  @override
  String get deviceNotCompatible => 'อุปกรณ์ของคุณไม่รองรับการถอดความบนอุปกรณ์';

  @override
  String get deviceRequirements => 'อุปกรณ์ของคุณไม่ตรงตามข้อกำหนดสำหรับการถอดเสียงบนอุปกรณ์';

  @override
  String get willLikelyCrash => 'การเปิดใช้งานนี้อาจทำให้แอปหยุดทำงานหรือค้าง';

  @override
  String get transcriptionSlowerLessAccurate => 'การถอดความจะช้าลงอย่างมากและแม่นยำน้อยลง';

  @override
  String get proceedAnyway => 'ดำเนินการต่อ';

  @override
  String get olderDeviceDetected => 'ตรวจพบอุปกรณ์รุ่นเก่า';

  @override
  String get onDeviceSlower => 'การถอดเสียงบนอุปกรณ์อาจช้ากว่าบนอุปกรณ์นี้';

  @override
  String get batteryUsageHigher => 'การใช้แบตเตอรี่จะสูงกว่าการถอดความบนคลาวด์';

  @override
  String get considerOmiCloud => 'พิจารณาใช้ Omi Cloud เพื่อประสิทธิภาพที่ดีขึ้น';

  @override
  String get highResourceUsage => 'การใช้ทรัพยากรสูง';

  @override
  String get onDeviceIntensive => 'การถอดเสียงบนอุปกรณ์ต้องใช้การประมวลผลสูง';

  @override
  String get batteryDrainIncrease => 'การใช้แบตเตอรี่จะเพิ่มขึ้นอย่างมาก';

  @override
  String get deviceMayWarmUp => 'อุปกรณ์อาจร้อนขึ้นระหว่างการใช้งานเป็นเวลานาน';

  @override
  String get speedAccuracyLower => 'ความเร็วและความแม่นยำอาจต่ำกว่าโมเดลคลาวด์';

  @override
  String get cloudProvider => 'ผู้ให้บริการคลาวด์';

  @override
  String get viewUsage => 'ดูการใช้งาน';

  @override
  String get localProcessingInfo =>
      'เสียงถูกประมวลผลในเครื่อง ใช้งานออฟไลน์ได้ เป็นส่วนตัวมากขึ้น แต่ใช้แบตเตอรี่มากขึ้น';

  @override
  String get model => 'โมเดล';

  @override
  String get performanceWarning => 'คำเตือนเกี่ยวกับประสิทธิภาพ';

  @override
  String get largeModelWarning =>
      'โมเดลนี้มีขนาดใหญ่และอาจทำให้แอปขัดข้องหรือทำงานช้ามากบนอุปกรณ์มือถือ\n\nแนะนำให้ใช้ \"small\" หรือ \"base\"';

  @override
  String get usingNativeIosSpeech => 'ใช้การรู้จำเสียง iOS แบบเนทีฟ';

  @override
  String get noModelDownloadRequired => 'จะใช้เอนจินเสียงดั้งเดิมของอุปกรณ์ ไม่ต้องดาวน์โหลดโมเดล';

  @override
  String get modelReady => 'โมเดลพร้อมใช้งาน';

  @override
  String get redownload => 'ดาวน์โหลดอีกครั้ง';

  @override
  String get doNotCloseApp => 'กรุณาอย่าปิดแอป';

  @override
  String get downloading => 'กำลังดาวน์โหลด…';

  @override
  String get downloadModel => 'ดาวน์โหลดโมเดล';

  @override
  String estimatedSize(String size) {
    return 'ขนาดโดยประมาณ: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'พื้นที่ว่าง: $space';
  }

  @override
  String get notEnoughSpace => 'คำเตือน: พื้นที่ไม่เพียงพอ!';

  @override
  String get download => 'ดาวน์โหลด';

  @override
  String downloadError(String error) {
    return 'ข้อผิดพลาดในการดาวน์โหลด: $error';
  }

  @override
  String get cancelled => 'ยกเลิกแล้ว';

  @override
  String get deviceNotCompatibleTitle => 'อุปกรณ์ไม่รองรับ';

  @override
  String get deviceNotMeetRequirements => 'อุปกรณ์ของคุณไม่ตรงตามข้อกำหนดสำหรับการถอดความบนอุปกรณ์';

  @override
  String get transcriptionSlowerOnDevice => 'การถอดความบนอุปกรณ์อาจช้ากว่าบนอุปกรณ์นี้';

  @override
  String get computationallyIntensive => 'การถอดความบนอุปกรณ์ต้องการการประมวลผลสูง';

  @override
  String get batteryDrainSignificantly => 'การใช้แบตเตอรี่จะเพิ่มขึ้นอย่างมาก';

  @override
  String get audioProcessedLocally =>
      'เสียงถูกประมวลผลในเครื่อง ใช้งานแบบออฟไลน์ได้ มีความเป็นส่วนตัวมากขึ้น แต่ใช้แบตเตอรี่มากขึ้น';

  @override
  String get languageLabel => 'ภาษา';

  @override
  String get modelLabel => 'โมเดล';

  @override
  String get modelTooLargeWarning =>
      'โมเดลนี้มีขนาดใหญ่และอาจทำให้แอปหยุดทำงานหรือทำงานช้ามากบนอุปกรณ์มือถือ\n\nแนะนำให้ใช้ small หรือ base';

  @override
  String get nativeEngineNoDownload => 'จะใช้เอนจินเสียงแบบเนทีฟของอุปกรณ์ ไม่ต้องดาวน์โหลดโมเดล';

  @override
  String modelReadyWithName(String model) {
    return 'โมเดลพร้อม ($model)';
  }

  @override
  String get reDownload => 'ดาวน์โหลดอีกครั้ง';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'กำลังดาวน์โหลด $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'กำลังเตรียม $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'ข้อผิดพลาดในการดาวน์โหลด: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'ขนาดโดยประมาณ: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'พื้นที่ว่าง: $space';
  }

  @override
  String get omiTranscriptionOptimized => 'การถอดเสียงสดของ Omi สร้างมาสำหรับบทสนทนาแบบเรียลไทม์ และระบุว่าใครพูดอะไร';

  @override
  String get reset => 'รีเซ็ต';

  @override
  String get useTemplateFrom => 'ใช้เทมเพลตจาก';

  @override
  String get selectProviderTemplate => 'เลือกเทมเพลตผู้ให้บริการ…';

  @override
  String get quicklyPopulateResponse => 'เติมอย่างรวดเร็วด้วยรูปแบบการตอบกลับของผู้ให้บริการที่รู้จัก';

  @override
  String get quicklyPopulateRequest => 'เติมอย่างรวดเร็วด้วยรูปแบบคำขอของผู้ให้บริการที่รู้จัก';

  @override
  String get invalidJsonError => 'JSON ไม่ถูกต้อง';

  @override
  String downloadModelWithName(String model) {
    return 'ดาวน์โหลดโมเดล ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'โมเดล: $model';
  }

  @override
  String get device => 'อุปกรณ์';

  @override
  String get chatAssistantsTitle => 'ผู้ช่วยแชท';

  @override
  String get permissionReadConversations => 'อ่านการสนทนา';

  @override
  String get permissionReadMemories => 'อ่านความทรงจำ';

  @override
  String get permissionReadTasks => 'อ่านงาน';

  @override
  String get permissionCreateConversations => 'สร้างการสนทนา';

  @override
  String get permissionCreateMemories => 'สร้างความทรงจำ';

  @override
  String get permissionTypeAccess => 'การเข้าถึง';

  @override
  String get permissionTypeCreate => 'สร้าง';

  @override
  String get permissionTypeTrigger => 'ทริกเกอร์';

  @override
  String get permissionDescReadConversations => 'แอปนี้สามารถเข้าถึงการสนทนาของคุณได้';

  @override
  String get permissionDescReadMemories => 'แอปนี้สามารถเข้าถึงความทรงจำของคุณได้';

  @override
  String get permissionDescReadTasks => 'แอปนี้สามารถเข้าถึงงานของคุณได้';

  @override
  String get permissionDescCreateConversations => 'แอปนี้สามารถสร้างการสนทนาใหม่ได้';

  @override
  String get permissionDescCreateMemories => 'แอปนี้สามารถสร้างความทรงจำใหม่ได้';

  @override
  String get realtimeListening => 'การฟังแบบเรียลไทม์';

  @override
  String get setupCompleted => 'เสร็จสิ้น';

  @override
  String get pleaseSelectRating => 'กรุณาเลือกคะแนน';

  @override
  String get writeReviewOptional => 'เขียนรีวิว (ไม่บังคับ)';

  @override
  String get setupQuestionsIntro => 'ตอบคำถามสักสองสามข้อเพื่อปรับแต่งประสบการณ์ของคุณ';

  @override
  String get setupQuestionProfession => '1. คุณทำอาชีพอะไร?';

  @override
  String get setupQuestionUsage => '2. คุณวางแผนจะใช้ Omi ที่ไหน?';

  @override
  String get setupQuestionAge => '3. ช่วงอายุของคุณคือเท่าไหร่?';

  @override
  String get setupAnswerAllQuestions => 'คุณยังไม่ได้ตอบคำถามทั้งหมด! 🥺';

  @override
  String get setupSkipHelp => 'ข้าม ฉันไม่อยากช่วย :C';

  @override
  String get professionEntrepreneur => 'ผู้ประกอบการ';

  @override
  String get professionSoftwareEngineer => 'วิศวกรซอฟต์แวร์';

  @override
  String get professionProductManager => 'ผู้จัดการผลิตภัณฑ์';

  @override
  String get professionExecutive => 'ผู้บริหาร';

  @override
  String get professionSales => 'ฝ่ายขาย';

  @override
  String get professionStudent => 'นักศึกษา';

  @override
  String get usageAtWork => 'ที่ทำงาน';

  @override
  String get usageIrlEvents => 'งานอีเวนต์';

  @override
  String get usageOnline => 'ออนไลน์';

  @override
  String get usageSocialSettings => 'ในสถานการณ์สังคม';

  @override
  String get usageEverywhere => 'ทุกที่';

  @override
  String get customBackendUrlTitle => 'URL เซิร์ฟเวอร์ที่กำหนดเอง';

  @override
  String get backendUrlLabel => 'URL เซิร์ฟเวอร์';

  @override
  String get saveUrlButton => 'บันทึก URL';

  @override
  String get enterBackendUrlError => 'กรุณาป้อน URL เซิร์ฟเวอร์';

  @override
  String get urlMustEndWithSlashError => 'URL ต้องลงท้ายด้วย \"/\"';

  @override
  String get invalidUrlError => 'กรุณาป้อน URL ที่ถูกต้อง';

  @override
  String get backendUrlSavedSuccess => 'บันทึก URL เซิร์ฟเวอร์แล้ว!';

  @override
  String get signInTitle => 'เข้าสู่ระบบ';

  @override
  String get signInButton => 'เข้าสู่ระบบ';

  @override
  String get enterEmailError => 'กรุณากรอกอีเมลของคุณ';

  @override
  String get invalidEmailError => 'กรุณากรอกอีเมลที่ถูกต้อง';

  @override
  String get enterPasswordError => 'กรุณากรอกรหัสผ่านของคุณ';

  @override
  String get passwordMinLengthError => 'รหัสผ่านต้องมีอย่างน้อย 8 ตัวอักษร';

  @override
  String get signInSuccess => 'เข้าสู่ระบบสำเร็จ!';

  @override
  String get alreadyHaveAccountLogin => 'มีบัญชีอยู่แล้ว? เข้าสู่ระบบ';

  @override
  String get emailLabel => 'อีเมล';

  @override
  String get passwordLabel => 'รหัสผ่าน';

  @override
  String get createAccountTitle => 'สร้างบัญชี';

  @override
  String get nameLabel => 'ชื่อ';

  @override
  String get repeatPasswordLabel => 'ยืนยันรหัสผ่าน';

  @override
  String get signUpButton => 'สมัครสมาชิก';

  @override
  String get enterNameError => 'กรุณากรอกชื่อของคุณ';

  @override
  String get passwordsDoNotMatch => 'รหัสผ่านไม่ตรงกัน';

  @override
  String get signUpSuccess => 'สมัครสมาชิกสำเร็จ!';

  @override
  String get loadingKnowledgeGraph => 'กำลังโหลดกราฟความรู้…';

  @override
  String get noKnowledgeGraphYet => 'ยังไม่มีกราฟความรู้';

  @override
  String get buildingKnowledgeGraphFromMemories => 'กำลังสร้างกราฟความรู้จากความทรงจำ…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'กราฟความรู้ของคุณจะถูกสร้างโดยอัตโนมัติเมื่อคุณสร้างความทรงจำใหม่';

  @override
  String get buildGraphButton => 'สร้างกราฟ';

  @override
  String get checkOutMyMemoryGraph => 'ดูกราฟความจำของฉัน!';

  @override
  String get getButton => 'รับ';

  @override
  String openingApp(String appName) {
    return 'กำลังเปิด $appName…';
  }

  @override
  String get writeSomething => 'เขียนบางอย่าง';

  @override
  String get submitReply => 'ส่งคำตอบ';

  @override
  String get editYourReply => 'แก้ไขคำตอบ';

  @override
  String get replyToReview => 'ตอบกลับรีวิว';

  @override
  String get rateAndReviewThisApp => 'ให้คะแนนและรีวิวแอปนี้';

  @override
  String get noChangesInReview => 'ไม่มีการเปลี่ยนแปลงในรีวิวที่จะอัปเดต';

  @override
  String get cantRateWithoutInternet => 'ไม่สามารถให้คะแนนแอปได้โดยไม่มีการเชื่อมต่ออินเทอร์เน็ต';

  @override
  String get appAnalytics => 'การวิเคราะห์แอป';

  @override
  String get learnMoreLink => 'เรียนรู้เพิ่มเติม';

  @override
  String get moneyEarned => 'เงินที่ได้รับ';

  @override
  String get writeYourReply => 'เขียนการตอบกลับของคุณ…';

  @override
  String get replySentSuccessfully => 'ส่งการตอบกลับสำเร็จ';

  @override
  String failedToSendReply(String error) {
    return 'ไม่สามารถส่งการตอบกลับ: $error';
  }

  @override
  String get send => 'ส่ง';

  @override
  String starFilter(int count) {
    return '$count ดาว';
  }

  @override
  String get noReviewsFound => 'ไม่พบรีวิว';

  @override
  String get editReply => 'แก้ไขการตอบกลับ';

  @override
  String get reply => 'ตอบกลับ';

  @override
  String starFilterLabel(int count) {
    return '$count ดาว';
  }

  @override
  String get sharePublicLink => 'แชร์ลิงก์สาธารณะ';

  @override
  String get connectedKnowledgeData => 'ข้อมูลความรู้ที่เชื่อมต่อแล้ว';

  @override
  String get enterName => 'ป้อนชื่อ';

  @override
  String get goal => 'เป้าหมาย';

  @override
  String get tapToTrackThisGoal => 'แตะเพื่อติดตามเป้าหมายนี้';

  @override
  String get tapToSetAGoal => 'แตะเพื่อตั้งเป้าหมาย';

  @override
  String get processedConversations => 'การสนทนาที่ประมวลผลแล้ว';

  @override
  String get updatedConversations => 'การสนทนาที่อัปเดต';

  @override
  String get newConversations => 'การสนทนาใหม่';

  @override
  String get summaryTemplate => 'เทมเพลตสรุป';

  @override
  String get suggestedTemplates => 'เทมเพลตที่แนะนำ';

  @override
  String get otherTemplates => 'เทมเพลตอื่นๆ';

  @override
  String get availableTemplates => 'เทมเพลตที่มีอยู่';

  @override
  String get getCreative => 'สร้างสรรค์';

  @override
  String get defaultLabel => 'ค่าเริ่มต้น';

  @override
  String get lastUsedLabel => 'ใช้ล่าสุด';

  @override
  String get setDefaultApp => 'ตั้งแอปเริ่มต้น';

  @override
  String setDefaultAppContent(String appName) {
    return 'ตั้ง $appName เป็นแอปสรุปเริ่มต้นของคุณ?\n\nแอปนี้จะถูกใช้โดยอัตโนมัติสำหรับการสรุปการสนทนาทั้งหมดในอนาคต';
  }

  @override
  String get setDefaultButton => 'ตั้งค่าเริ่มต้น';

  @override
  String setAsDefaultSuccess(String appName) {
    return 'ตั้ง $appName เป็นแอปสรุปเริ่มต้นแล้ว';
  }

  @override
  String get createCustomTemplate => 'สร้างเทมเพลตที่กำหนดเอง';

  @override
  String get allTemplates => 'เทมเพลตทั้งหมด';

  @override
  String failedToInstallApp(String appName) {
    return 'ติดตั้ง $appName ไม่สำเร็จ กรุณาลองอีกครั้ง';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'เกิดข้อผิดพลาดในการติดตั้ง $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'แท็กผู้พูด $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'มีบุคคลที่ใช้ชื่อนี้อยู่แล้ว';

  @override
  String get selectYouFromList => 'หากต้องการแท็กตัวคุณเอง กรุณาเลือก \"คุณ\" จากรายการ';

  @override
  String get enterPersonsName => 'ป้อนชื่อบุคคล';

  @override
  String get addPerson => 'เพิ่มบุคคล';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'แท็กส่วนอื่นจากผู้พูดนี้ ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'แท็กส่วนอื่น';

  @override
  String get managePeople => 'จัดการบุคคล';

  @override
  String get shareViaSms => 'แชร์ผ่าน SMS';

  @override
  String get selectContactsToShareSummary => 'เลือกผู้ติดต่อเพื่อแชร์สรุปการสนทนาของคุณ';

  @override
  String get searchContactsHint => 'ค้นหาผู้ติดต่อ';

  @override
  String contactsSelectedCount(int count) {
    return 'เลือก $count รายการ';
  }

  @override
  String get clearAllSelection => 'ล้างทั้งหมด';

  @override
  String get selectContactsToShare => 'เลือกผู้ติดต่อที่จะแชร์';

  @override
  String shareWithContactCount(int count) {
    return 'แชร์กับ $count ผู้ติดต่อ';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'แชร์กับ $count ผู้ติดต่อ';
  }

  @override
  String get contactsPermissionRequired => 'ต้องการสิทธิ์เข้าถึงรายชื่อ';

  @override
  String get contactsPermissionRequiredForSms => 'ต้องการสิทธิ์เข้าถึงรายชื่อเพื่อแชร์ผ่าน SMS';

  @override
  String get grantContactsPermissionForSms => 'โปรดให้สิทธิ์เข้าถึงรายชื่อเพื่อแชร์ผ่าน SMS';

  @override
  String get noContactsWithPhoneNumbers => 'ไม่พบผู้ติดต่อที่มีหมายเลขโทรศัพท์';

  @override
  String get noContactsMatchSearch => 'ไม่มีผู้ติดต่อที่ตรงกับการค้นหาของคุณ';

  @override
  String get failedToLoadContacts => 'ไม่สามารถโหลดรายชื่อได้';

  @override
  String get failedToPrepareConversationForSharing => 'ไม่สามารถเตรียมการสนทนาสำหรับการแชร์ได้ โปรดลองอีกครั้ง';

  @override
  String get couldNotOpenSmsApp => 'ไม่สามารถเปิดแอป SMS ได้ โปรดลองอีกครั้ง';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'นี่คือสิ่งที่เราเพิ่งพูดคุยกัน: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return 'คัดลอก $item ไปยังคลิปบอร์ดแล้ว';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'กำลังเชื่อมต่อกับ $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'เชื่อมต่อกับ $deviceName';
  }

  @override
  String get recordingDetails => 'รายละเอียดการบันทึก';

  @override
  String get storageLocationSdCard => 'การ์ด SD';

  @override
  String get storageLocationLimitlessPendant => 'จี้ Limitless';

  @override
  String get storageLocationPhone => 'โทรศัพท์';

  @override
  String get storageLocationPhoneMemory => 'โทรศัพท์ (หน่วยความจำ)';

  @override
  String storedOnDevice(String deviceName) {
    return 'จัดเก็บบน $deviceName';
  }

  @override
  String get transferring => 'กำลังถ่ายโอน…';

  @override
  String get transferRequired => 'ต้องถ่ายโอน';

  @override
  String get downloadingAudioFromSdCard => 'กำลังดาวน์โหลดเสียงจาก SD card ของอุปกรณ์';

  @override
  String get transferRequiredDescription =>
      'การบันทึกนี้จัดเก็บบน SD card ของอุปกรณ์ ถ่ายโอนไปยังโทรศัพท์เพื่อเล่นหรือแชร์';

  @override
  String get cancelTransfer => 'ยกเลิกการถ่ายโอน';

  @override
  String get transferToPhone => 'ถ่ายโอนไปยังโทรศัพท์';

  @override
  String get privateAndSecureOnDevice => 'บันทึกไว้ในโทรศัพท์เครื่องนี้';

  @override
  String get recordingInfo => 'ข้อมูลการบันทึก';

  @override
  String get transferInProgress => 'กำลังถ่ายโอน…';

  @override
  String get shareRecording => 'แชร์การบันทึก';

  @override
  String get deleteRecordingConfirmation => 'การดำเนินการนี้ไม่สามารถยกเลิกได้';

  @override
  String get recordingIdLabel => 'รหัสการบันทึก';

  @override
  String get dateTimeLabel => 'วันที่และเวลา';

  @override
  String get durationLabel => 'ระยะเวลา';

  @override
  String get audioFormatLabel => 'รูปแบบเสียง';

  @override
  String get storageLocationLabel => 'ตำแหน่งจัดเก็บ';

  @override
  String get estimatedSizeLabel => 'ขนาดโดยประมาณ';

  @override
  String get deviceModelLabel => 'รุ่นอุปกรณ์';

  @override
  String get deviceIdLabel => 'รหัสอุปกรณ์';

  @override
  String get statusLabel => 'สถานะ';

  @override
  String get statusProcessed => 'ประมวลผลแล้ว';

  @override
  String get statusUnprocessed => 'ยังไม่ประมวลผล';

  @override
  String get transferCompleteMessage => 'การถ่ายโอนเสร็จสมบูรณ์! คุณสามารถเล่นการบันทึกนี้ได้แล้ว';

  @override
  String transferFailedMessage(String error) {
    return 'การถ่ายโอนล้มเหลว: $error';
  }

  @override
  String get transferCancelled => 'ยกเลิกการถ่ายโอนแล้ว';

  @override
  String get bluetoothSyncEnabled => 'เปิดใช้งานการซิงค์บลูทูธแล้ว';

  @override
  String get bluetooth => 'บลูทูธ';

  @override
  String get bleSpeed => '~30 KB/s ผ่าน BLE';

  @override
  String get bluetoothMethodDescription =>
      'ใช้การเชื่อมต่อ Bluetooth Low Energy มาตรฐาน ช้ากว่าแต่ไม่ส่งผลต่อการเชื่อมต่อ WiFi';

  @override
  String get selected => 'เลือกแล้ว';

  @override
  String get selectOption => 'เลือก';

  @override
  String get lowBatteryAlertTitle => 'การแจ้งเตือนแบตเตอรี่ต่ำ';

  @override
  String lowBatteryAlertBody(int level) {
    return 'แบตเตอรี่ของคุณอยู่ที่ $level% ถึงเวลาชาร์จแล้ว! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi ชาร์จเต็มแล้ว';

  @override
  String get batteryFullyChargedBody => 'อุปกรณ์ Omi ของคุณชาร์จเต็มแล้ว รู้สึกอิสระที่จะถอดปลั๊กได้!';

  @override
  String get deviceDisconnectedNotificationTitle => 'อุปกรณ์ Omi ของคุณถูกตัดการเชื่อมต่อ';

  @override
  String get deviceDisconnectedNotificationBody => 'กรุณาเชื่อมต่อใหม่เพื่อใช้งาน Omi ต่อไป';

  @override
  String get firmwareUpdateAvailable => 'มีการอัปเดตเฟิร์มแวร์';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'มีการอัปเดตเฟิร์มแวร์ใหม่ ($version) สำหรับอุปกรณ์ Omi ของคุณ คุณต้องการอัปเดตตอนนี้หรือไม่?';
  }

  @override
  String get later => 'ภายหลัง';

  @override
  String get appDeletedSuccessfully => 'ลบแอปสำเร็จแล้ว';

  @override
  String get appDeleteFailed => 'ไม่สามารถลบแอปได้ กรุณาลองใหม่ภายหลัง';

  @override
  String get appVisibilityChangedSuccessfully => 'เปลี่ยนการมองเห็นแอปสำเร็จแล้ว อาจใช้เวลาสักครู่ในการอัปเดต';

  @override
  String get errorActivatingAppIntegration =>
      'เกิดข้อผิดพลาดในการเปิดใช้งานแอป หากเป็นแอปการรวม โปรดตรวจสอบว่าการตั้งค่าเสร็จสมบูรณ์แล้ว';

  @override
  String get errorUpdatingAppStatus => 'เกิดข้อผิดพลาดขณะอัปเดตสถานะแอป';

  @override
  String get calculatingETA => 'กำลังคำนวณ…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'เหลืออีกประมาณ $minutes นาที';
  }

  @override
  String get aboutAMinuteRemaining => 'เหลืออีกประมาณหนึ่งนาที';

  @override
  String get almostDone => 'เกือบเสร็จแล้ว…';

  @override
  String get omiSays => 'Omi พูดว่า';

  @override
  String get analyzingYourData => 'กำลังวิเคราะห์ข้อมูลของคุณ…';

  @override
  String migratingToProtection(String level) {
    return 'กำลังย้ายไปยังการป้องกัน $level…';
  }

  @override
  String get noDataToMigrateFinalizing => 'ไม่มีข้อมูลที่จะย้าย กำลังสรุป…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'กำลังย้าย $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'ย้ายออบเจ็กต์ทั้งหมดแล้ว กำลังสรุป…';

  @override
  String get migrationErrorOccurred => 'เกิดข้อผิดพลาดระหว่างการย้าย กรุณาลองอีกครั้ง';

  @override
  String get migrationComplete => 'การย้ายเสร็จสมบูรณ์!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'ข้อมูลของคุณได้รับการปกป้องด้วยการตั้งค่า $level ใหม่แล้ว';
  }

  @override
  String get chatsLowercase => 'แชท';

  @override
  String get dataLowercase => 'ข้อมูล';

  @override
  String get fallNotificationTitle => 'โอ๊ะ';

  @override
  String get fallNotificationBody => 'คุณหกล้มหรือเปล่า?';

  @override
  String get importantConversationTitle => 'การสนทนาสำคัญ';

  @override
  String get importantConversationBody => 'คุณเพิ่งมีการสนทนาสำคัญ แตะเพื่อแชร์สรุปกับผู้อื่น';

  @override
  String get templateName => 'ชื่อเทมเพลต';

  @override
  String get templateNameHint => 'เช่น ตัวดึงงานจากการประชุม';

  @override
  String get nameMustBeAtLeast3Characters => 'ชื่อต้องมีอย่างน้อย 3 ตัวอักษร';

  @override
  String get conversationPromptHint => 'เช่น ดึงงาน การตัดสินใจ และประเด็นสำคัญจากการสนทนาที่ให้มา';

  @override
  String get pleaseEnterAppPrompt => 'กรุณากรอกพรอมต์สำหรับแอปของคุณ';

  @override
  String get promptMustBeAtLeast10Characters => 'พรอมต์ต้องมีอย่างน้อย 10 ตัวอักษร';

  @override
  String get anyoneCanDiscoverTemplate => 'ใครก็สามารถค้นพบเทมเพลตของคุณได้';

  @override
  String get onlyYouCanUseTemplate => 'เฉพาะคุณเท่านั้นที่สามารถใช้เทมเพลตนี้ได้';

  @override
  String get generatingDescription => 'กำลังสร้างคำอธิบาย…';

  @override
  String get creatingAppIcon => 'กำลังสร้างไอคอนแอป…';

  @override
  String get installingApp => 'กำลังติดตั้งแอป…';

  @override
  String get appCreatedAndInstalled => 'สร้างและติดตั้งแอปแล้ว!';

  @override
  String get appCreatedSuccessfully => 'สร้างแอปสำเร็จ!';

  @override
  String get failedToCreateApp => 'ไม่สามารถสร้างแอปได้ กรุณาลองอีกครั้ง';

  @override
  String get addAppSelectCoreCapability => 'โปรดเลือกความสามารถหลักอีกหนึ่งอย่างสำหรับแอปของคุณ';

  @override
  String get addAppSelectPaymentPlan => 'โปรดเลือกแผนการชำระเงินและใส่ราคาสำหรับแอปของคุณ';

  @override
  String get addAppSelectCapability => 'โปรดเลือกความสามารถอย่างน้อยหนึ่งอย่างสำหรับแอปของคุณ';

  @override
  String get addAppSelectLogo => 'โปรดเลือกโลโก้สำหรับแอปของคุณ';

  @override
  String get addAppEnterChatPrompt => 'โปรดใส่ข้อความแชทสำหรับแอปของคุณ';

  @override
  String get addAppEnterConversationPrompt => 'โปรดใส่ข้อความสนทนาสำหรับแอปของคุณ';

  @override
  String get addAppSelectTriggerEvent => 'โปรดเลือกเหตุการณ์ทริกเกอร์สำหรับแอปของคุณ';

  @override
  String get addAppEnterWebhookUrl => 'โปรดใส่ URL webhook สำหรับแอปของคุณ';

  @override
  String get addAppSelectCategory => 'โปรดเลือกหมวดหมู่สำหรับแอปของคุณ';

  @override
  String get addAppFillRequiredFields => 'โปรดกรอกข้อมูลที่จำเป็นทั้งหมดให้ถูกต้อง';

  @override
  String get addAppUpdatedSuccess => 'อัปเดตแอปสำเร็จ 🚀';

  @override
  String get addAppUpdateFailed => 'อัปเดตล้มเหลว โปรดลองอีกครั้งภายหลัง';

  @override
  String get addAppSubmittedSuccess => 'ส่งแอปสำเร็จ 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'เกิดข้อผิดพลาดในการเปิดตัวเลือกไฟล์: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'เกิดข้อผิดพลาดในการเลือกรูปภาพ: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'การอนุญาตเข้าถึงรูปภาพถูกปฏิเสธ โปรดอนุญาตการเข้าถึงรูปภาพ';

  @override
  String get addAppErrorSelectingImageRetry => 'เกิดข้อผิดพลาดในการเลือกรูปภาพ โปรดลองอีกครั้ง';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'เกิดข้อผิดพลาดในการเลือกรูปขนาดย่อ: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'เกิดข้อผิดพลาดในการเลือกรูปขนาดย่อ โปรดลองอีกครั้ง';

  @override
  String get addAppCapabilityConflictWithPersona => 'ไม่สามารถเลือกความสามารถอื่นพร้อมกับ Persona ได้';

  @override
  String get addAppPersonaConflictWithCapabilities => 'ไม่สามารถเลือก Persona พร้อมกับความสามารถอื่นได้';

  @override
  String get paymentFailedToFetchCountries => 'ไม่สามารถดึงรายชื่อประเทศที่รองรับได้ โปรดลองอีกครั้งภายหลัง';

  @override
  String get paymentFailedToSetDefault => 'ไม่สามารถตั้งค่าวิธีการชำระเงินเริ่มต้นได้ โปรดลองอีกครั้งภายหลัง';

  @override
  String get paymentFailedToSavePaypal => 'ไม่สามารถบันทึกข้อมูล PayPal ได้ โปรดลองอีกครั้งภายหลัง';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'ใช้งานอยู่';

  @override
  String get paymentStatusConnected => 'เชื่อมต่อแล้ว';

  @override
  String get paymentStatusNotConnected => 'ไม่ได้เชื่อมต่อ';

  @override
  String get paymentAppCost => 'ค่าใช้จ่ายแอป';

  @override
  String get paymentEnterValidAmount => 'โปรดใส่จำนวนเงินที่ถูกต้อง';

  @override
  String get paymentEnterAmountGreaterThanZero => 'โปรดใส่จำนวนเงินมากกว่า 0';

  @override
  String get paymentPlan => 'แผนการชำระเงิน';

  @override
  String get paymentNoneSelected => 'ไม่ได้เลือก';

  @override
  String get aiGenPleaseEnterDescription => 'กรุณาใส่คำอธิบายสำหรับแอปของคุณ';

  @override
  String get aiGenCreatingAppIcon => 'กำลังสร้างไอคอนแอป…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'เกิดข้อผิดพลาด: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'สร้างแอปสำเร็จแล้ว!';

  @override
  String get aiGenFailedToCreateApp => 'ไม่สามารถสร้างแอปได้';

  @override
  String get aiGenErrorWhileCreatingApp => 'เกิดข้อผิดพลาดขณะสร้างแอป';

  @override
  String get aiGenFailedToGenerateApp => 'ไม่สามารถสร้างแอปได้ กรุณาลองอีกครั้ง';

  @override
  String get aiGenFailedToRegenerateIcon => 'ไม่สามารถสร้างไอคอนใหม่ได้';

  @override
  String get aiGenPleaseGenerateAppFirst => 'กรุณาสร้างแอปก่อน';

  @override
  String get nextButton => 'ถัดไป';

  @override
  String get connectOmiDevice => 'เชื่อมต่ออุปกรณ์ Omi';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'คุณกำลังเปลี่ยนแผน Unlimited เป็น $title';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'กำหนดการอัปเกรดแล้ว! แผนรายเดือนของคุณจะดำเนินต่อไปจนกว่าจะสิ้นสุดรอบการเรียกเก็บเงิน จากนั้นจะเปลี่ยนเป็นรายปีโดยอัตโนมัติ';

  @override
  String get couldNotSchedulePlanChange => 'ไม่สามารถกำหนดการเปลี่ยนแผนได้ กรุณาลองอีกครั้ง';

  @override
  String get subscriptionReactivatedDefault =>
      'เปิดใช้งานการสมัครสมาชิกของคุณอีกครั้งแล้ว! ไม่มีค่าใช้จ่ายตอนนี้ - คุณจะถูกเรียกเก็บเงินเมื่อสิ้นสุดรอบปัจจุบัน';

  @override
  String get subscriptionSuccessfulCharged => 'สมัครสมาชิกสำเร็จ! คุณถูกเรียกเก็บเงินสำหรับรอบการเรียกเก็บเงินใหม่แล้ว';

  @override
  String get couldNotProcessSubscription => 'ไม่สามารถประมวลผลการสมัครสมาชิกได้ กรุณาลองอีกครั้ง';

  @override
  String get couldNotLaunchUpgradePage => 'ไม่สามารถเปิดหน้าอัปเกรดได้ กรุณาลองอีกครั้ง';

  @override
  String get transcriptionJsonPlaceholder => 'วางการตั้งค่า JSON ของคุณที่นี่…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'เกิดข้อผิดพลาดในการเปิดตัวเลือกไฟล์: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'ข้อผิดพลาด: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'รวมการสนทนาสำเร็จแล้ว';

  @override
  String mergeConversationsSuccessBody(int count) {
    return 'รวม $count การสนทนาสำเร็จแล้ว';
  }

  @override
  String get actionItemReminderTitle => 'การแจ้งเตือน Omi';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName ตัดการเชื่อมต่อ';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'กรุณาเชื่อมต่อใหม่เพื่อใช้งาน $deviceName ของคุณต่อไป';
  }

  @override
  String get onboardingSignIn => 'ลงชื่อเข้าใช้';

  @override
  String get onboardingYourName => 'ชื่อของคุณ';

  @override
  String get onboardingLanguage => 'ภาษา';

  @override
  String get onboardingPermissions => 'สิทธิ์การเข้าถึง';

  @override
  String get onboardingComplete => 'เสร็จสิ้น';

  @override
  String get onboardingWelcomeToOmi => 'ยินดีต้อนรับสู่ Omi';

  @override
  String get onboardingTellUsAboutYourself => 'เล่าเกี่ยวกับตัวคุณให้เราฟัง';

  @override
  String get onboardingYoureAllSet => 'คุณพร้อมแล้ว';

  @override
  String get searchTranscriptOrSummary => 'ค้นหาในข้อความถอดเสียงหรือสรุป';

  @override
  String get appNotAvailable => 'อุ๊ปส์! ดูเหมือนว่าแอปที่คุณกำลังมองหาไม่พร้อมใช้งาน';

  @override
  String get failedToConnectTodoist => 'ไม่สามารถเชื่อมต่อกับ Todoist ได้';

  @override
  String get failedToConnectAsana => 'ไม่สามารถเชื่อมต่อกับ Asana ได้';

  @override
  String get failedToConnectGoogleTasks => 'ไม่สามารถเชื่อมต่อกับ Google Tasks ได้';

  @override
  String get failedToConnectClickUp => 'ไม่สามารถเชื่อมต่อกับ ClickUp ได้';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'ไม่สามารถเชื่อมต่อกับ $serviceName ได้: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'เชื่อมต่อกับ Todoist สำเร็จ!';

  @override
  String get failedToConnectTodoistRetry => 'ไม่สามารถเชื่อมต่อกับ Todoist ได้ กรุณาลองอีกครั้ง';

  @override
  String get successfullyConnectedAsana => 'เชื่อมต่อกับ Asana สำเร็จ!';

  @override
  String get failedToConnectAsanaRetry => 'ไม่สามารถเชื่อมต่อกับ Asana ได้ กรุณาลองอีกครั้ง';

  @override
  String get successfullyConnectedGoogleTasks => 'เชื่อมต่อกับ Google Tasks สำเร็จ!';

  @override
  String get failedToConnectGoogleTasksRetry => 'ไม่สามารถเชื่อมต่อกับ Google Tasks ได้ กรุณาลองอีกครั้ง';

  @override
  String get successfullyConnectedClickUp => 'เชื่อมต่อกับ ClickUp สำเร็จ!';

  @override
  String get failedToConnectClickUpRetry => 'ไม่สามารถเชื่อมต่อกับ ClickUp ได้ กรุณาลองอีกครั้ง';

  @override
  String get successfullyConnectedNotion => 'เชื่อมต่อกับ Notion สำเร็จ!';

  @override
  String get failedToRefreshNotionStatus => 'ไม่สามารถรีเฟรชสถานะการเชื่อมต่อ Notion ได้';

  @override
  String get successfullyConnectedGoogle => 'เชื่อมต่อกับ Google สำเร็จ!';

  @override
  String get failedToRefreshGoogleStatus => 'ไม่สามารถรีเฟรชสถานะการเชื่อมต่อ Google ได้';

  @override
  String get successfullyConnectedWhoop => 'เชื่อมต่อกับ Whoop สำเร็จ!';

  @override
  String get failedToRefreshWhoopStatus => 'ไม่สามารถรีเฟรชสถานะการเชื่อมต่อ Whoop ได้';

  @override
  String get successfullyConnectedGitHub => 'เชื่อมต่อกับ GitHub สำเร็จ!';

  @override
  String get failedToRefreshGitHubStatus => 'ไม่สามารถรีเฟรชสถานะการเชื่อมต่อ GitHub ได้';

  @override
  String get authFailedToSignInWithGoogle => 'ไม่สามารถเข้าสู่ระบบด้วย Google ได้ กรุณาลองอีกครั้ง';

  @override
  String get authenticationFailed => 'การยืนยันตัวตนล้มเหลว กรุณาลองอีกครั้ง';

  @override
  String get authFailedToSignInWithApple => 'ไม่สามารถเข้าสู่ระบบด้วย Apple ได้ กรุณาลองอีกครั้ง';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'ลงชื่อเข้าใช้ด้วย Apple ไม่สำเร็จ ลองอีกครั้งหรือดำเนินการต่อด้วย Google';

  @override
  String get authFailedToRetrieveToken => 'ไม่สามารถดึงโทเคน Firebase ได้ กรุณาลองอีกครั้ง';

  @override
  String get authUnexpectedErrorFirebase =>
      'เกิดข้อผิดพลาดที่ไม่คาดคิดขณะเข้าสู่ระบบ ข้อผิดพลาด Firebase กรุณาลองอีกครั้ง';

  @override
  String get authUnexpectedError => 'เกิดข้อผิดพลาดที่ไม่คาดคิดขณะเข้าสู่ระบบ กรุณาลองอีกครั้ง';

  @override
  String get accountSignInMethods => 'วิธีลงชื่อเข้าใช้';

  @override
  String get accountAddSignInMethod => 'เพิ่มวิธีลงชื่อเข้าใช้';

  @override
  String get accountAddSignInMethodDetails =>
      'เพิ่มวิธีลงชื่อเข้าใช้บัญชี Omi นี้ แพ็กเกจ รายการบันทึก และการเชื่อมต่อของคุณจะยังอยู่ในบัญชีนี้';

  @override
  String get accountSignInConflictTitle => 'วิธีลงชื่อเข้าใช้นี้เป็นของบัญชีอื่น';

  @override
  String get accountSignInConflictDetails =>
      'คุณยังลงชื่อเข้าใช้บัญชีนี้อยู่ บัญชี Omi แต่ละบัญชีมีแพ็กเกจ รายการบันทึก และการเชื่อมต่อของตัวเอง';

  @override
  String get accountSignInMethodAdded => 'เพิ่มวิธีลงชื่อเข้าใช้แล้ว';

  @override
  String get authFailedToLinkGoogle => 'ไม่สามารถเชื่อมต่อกับ Google ได้ กรุณาลองอีกครั้ง';

  @override
  String get authFailedToLinkApple => 'ไม่สามารถเชื่อมต่อกับ Apple ได้ กรุณาลองอีกครั้ง';

  @override
  String get onboardingBluetoothRequired => 'ต้องมีสิทธิ์ Bluetooth เพื่อเชื่อมต่อกับอุปกรณ์ของคุณ';

  @override
  String get onboardingBluetoothDeniedSystemPrefs => 'สิทธิ์ Bluetooth ถูกปฏิเสธ กรุณาให้สิทธิ์ในการตั้งค่าระบบ';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'สถานะสิทธิ์ Bluetooth: $status กรุณาตรวจสอบการตั้งค่าระบบ';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'ไม่สามารถตรวจสอบสิทธิ์ Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs => 'สิทธิ์การแจ้งเตือนถูกปฏิเสธ กรุณาให้สิทธิ์ในการตั้งค่าระบบ';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'สิทธิ์การแจ้งเตือนถูกปฏิเสธ กรุณาให้สิทธิ์ในการตั้งค่าระบบ > การแจ้งเตือน';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'สถานะสิทธิ์การแจ้งเตือน: $status กรุณาตรวจสอบการตั้งค่าระบบ';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'ไม่สามารถตรวจสอบสิทธิ์การแจ้งเตือน: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'กรุณาให้สิทธิ์ตำแหน่งที่ตั้งในการตั้งค่า > ความเป็นส่วนตัวและความปลอดภัย > บริการตำแหน่งที่ตั้ง';

  @override
  String get onboardingMicrophoneRequired => 'ต้องมีสิทธิ์ไมโครโฟนสำหรับการบันทึก';

  @override
  String get onboardingMicrophoneDenied =>
      'สิทธิ์ไมโครโฟนถูกปฏิเสธ กรุณาให้สิทธิ์ในการตั้งค่าระบบ > ความเป็นส่วนตัวและความปลอดภัย > ไมโครโฟน';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'สถานะสิทธิ์ไมโครโฟน: $status กรุณาตรวจสอบการตั้งค่าระบบ';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'ไม่สามารถตรวจสอบสิทธิ์ไมโครโฟน: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'ต้องมีสิทธิ์จับภาพหน้าจอสำหรับการบันทึกเสียงระบบ';

  @override
  String get onboardingScreenCaptureDenied =>
      'สิทธิ์จับภาพหน้าจอถูกปฏิเสธ กรุณาให้สิทธิ์ในการตั้งค่าระบบ > ความเป็นส่วนตัวและความปลอดภัย > การบันทึกหน้าจอ';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'สถานะสิทธิ์จับภาพหน้าจอ: $status กรุณาตรวจสอบการตั้งค่าระบบ';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'ไม่สามารถตรวจสอบสิทธิ์จับภาพหน้าจอ: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'ต้องมีสิทธิ์การเข้าถึงสำหรับการตรวจจับการประชุมในเบราว์เซอร์';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'สถานะสิทธิ์การเข้าถึง: $status กรุณาตรวจสอบการตั้งค่าระบบ';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'ไม่สามารถตรวจสอบสิทธิ์การเข้าถึง: $error';
  }

  @override
  String get msgCameraNotAvailable => 'การถ่ายภาพจากกล้องไม่สามารถใช้งานได้บนแพลตฟอร์มนี้';

  @override
  String get msgCameraPermissionDenied => 'การอนุญาตกล้องถูกปฏิเสธ กรุณาอนุญาตการเข้าถึงกล้อง';

  @override
  String msgCameraAccessError(String error) {
    return 'เกิดข้อผิดพลาดในการเข้าถึงกล้อง: $error';
  }

  @override
  String get msgPhotoError => 'เกิดข้อผิดพลาดในการถ่ายรูป กรุณาลองอีกครั้ง';

  @override
  String get msgMaxImagesLimit => 'คุณสามารถเลือกได้สูงสุด 4 รูปภาพ';

  @override
  String msgFilePickerError(String error) {
    return 'เกิดข้อผิดพลาดในการเปิดตัวเลือกไฟล์: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'เกิดข้อผิดพลาดในการเลือกรูปภาพ: $error';
  }

  @override
  String get msgPhotosPermissionDenied => 'การอนุญาตรูปภาพถูกปฏิเสธ กรุณาอนุญาตการเข้าถึงรูปภาพเพื่อเลือกภาพ';

  @override
  String get msgSelectImagesGenericError => 'เกิดข้อผิดพลาดในการเลือกรูปภาพ กรุณาลองอีกครั้ง';

  @override
  String get msgMaxFilesLimit => 'คุณสามารถเลือกได้สูงสุด 4 ไฟล์';

  @override
  String msgSelectFilesError(String error) {
    return 'เกิดข้อผิดพลาดในการเลือกไฟล์: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'เกิดข้อผิดพลาดในการเลือกไฟล์ กรุณาลองอีกครั้ง';

  @override
  String get msgUploadFileFailed => 'อัปโหลดไฟล์ล้มเหลว กรุณาลองอีกครั้งในภายหลัง';

  @override
  String get msgReadingMemories => 'กำลังอ่านความทรงจำของคุณ…';

  @override
  String get msgLearningMemories => 'กำลังเรียนรู้จากความทรงจำของคุณ…';

  @override
  String get msgUploadAttachedFileFailed => 'อัปโหลดไฟล์แนบล้มเหลว';

  @override
  String captureRecordingError(String error) {
    return 'เกิดข้อผิดพลาดขณะบันทึก: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'การบันทึกหยุดลง: $reason คุณอาจต้องเชื่อมต่อจอภาพภายนอกอีกครั้งหรือเริ่มการบันทึกใหม่';
  }

  @override
  String get captureMicrophonePermissionRequired => 'ต้องได้รับอนุญาตใช้ไมโครโฟน';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'ให้สิทธิ์ไมโครโฟนในการตั้งค่าระบบ';

  @override
  String get captureScreenRecordingPermissionRequired => 'ต้องได้รับอนุญาตบันทึกหน้าจอ';

  @override
  String get captureDisplayDetectionFailed => 'การตรวจจับจอภาพล้มเหลว การบันทึกหยุดลง';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'URL เว็บฮุคไบต์เสียงไม่ถูกต้อง';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'URL เว็บฮุคการถอดเสียงแบบเรียลไทม์ไม่ถูกต้อง';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'URL เว็บฮุคการสร้างการสนทนาไม่ถูกต้อง';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'URL เว็บฮุคสรุปรายวันไม่ถูกต้อง';

  @override
  String get devModeSettingsSaved => 'บันทึกการตั้งค่าแล้ว!';

  @override
  String get voiceFailedToTranscribe => 'ไม่สามารถถอดเสียงได้';

  @override
  String get pdfTranscriptExport => 'ส่งออกบทถอดเสียง';

  @override
  String get pdfConversationExport => 'ส่งออกการสนทนา';

  @override
  String pdfTitleLabel(String title) {
    return 'ชื่อเรื่อง: $title';
  }

  @override
  String get conversationNewIndicator => 'ใหม่';

  @override
  String conversationPhotosCount(int count) {
    return '$count รูปภาพ';
  }

  @override
  String get mergingStatus => 'กำลังรวม…';

  @override
  String timeSecsSingular(int count) {
    return '$count วินาที';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count วินาที';
  }

  @override
  String timeMinSingular(int count) {
    return '$count นาที';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count นาที';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins นาที $secs วินาที';
  }

  @override
  String timeHourSingular(int count) {
    return '$count ชั่วโมง';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count ชั่วโมง';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours ชั่วโมง $mins นาที';
  }

  @override
  String timeDaySingular(int count) {
    return '$count วัน';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count วัน';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days วัน $hours ชั่วโมง';
  }

  @override
  String timeCompactSecs(int count) {
    return '$countวิ';
  }

  @override
  String timeCompactMins(int count) {
    return '$countน';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '$minsน $secsวิ';
  }

  @override
  String timeCompactHours(int count) {
    return '$countชม';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '$hoursชม $minsน';
  }

  @override
  String get moveToFolder => 'ย้ายไปยังโฟลเดอร์';

  @override
  String get noFoldersAvailable => 'ไม่มีโฟลเดอร์ที่พร้อมใช้งาน';

  @override
  String get newFolder => 'โฟลเดอร์ใหม่';

  @override
  String get color => 'สี';

  @override
  String get waitingForDevice => 'กำลังรออุปกรณ์…';

  @override
  String get saySomething => 'พูดอะไรสักอย่าง…';

  @override
  String get initialisingSystemAudio => 'กำลังเริ่มต้นเสียงระบบ';

  @override
  String get stopRecording => 'หยุดบันทึก';

  @override
  String get continueRecording => 'บันทึกต่อ';

  @override
  String get initialisingRecorder => 'กำลังเริ่มต้นเครื่องบันทึก';

  @override
  String get pauseRecording => 'หยุดชั่วคราว';

  @override
  String get resumeRecording => 'บันทึกต่อ';

  @override
  String get noDailyRecapsYet => 'ยังไม่มีสรุปรายวัน';

  @override
  String get dailyRecapsDescription => 'สรุปรายวันของคุณจะปรากฏที่นี่เมื่อสร้างเสร็จ';

  @override
  String largeTimeGapDetected(String gap) {
    return 'ตรวจพบช่วงเวลาห่างมาก ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'ตรวจพบช่วงเวลาห่างมากหลายช่วง ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health ไม่พร้อมใช้งานบนอุปกรณ์นี้';

  @override
  String get downloadAudio => 'ดาวน์โหลดเสียง';

  @override
  String get audioDownloadSuccess => 'ดาวน์โหลดเสียงสำเร็จ';

  @override
  String get audioDownloadFailed => 'ดาวน์โหลดเสียงล้มเหลว';

  @override
  String get downloadingAudio => 'กำลังดาวน์โหลดเสียง…';

  @override
  String get shareAudio => 'แชร์เสียง';

  @override
  String get preparingAudio => 'กำลังเตรียมเสียง';

  @override
  String get gettingAudioFiles => 'กำลังรับไฟล์เสียง…';

  @override
  String get downloadingAudioProgress => 'กำลังดาวน์โหลดเสียง';

  @override
  String get processingAudio => 'กำลังประมวลผลเสียง';

  @override
  String get combiningAudioFiles => 'กำลังรวมไฟล์เสียง…';

  @override
  String get audioReady => 'เสียงพร้อมแล้ว';

  @override
  String get openingShareSheet => 'กำลังเปิดแผ่นแชร์…';

  @override
  String get audioShareFailed => 'แชร์ล้มเหลว';

  @override
  String get dailyRecaps => 'สรุปรายวัน';

  @override
  String get removeFilter => 'ลบตัวกรอง';

  @override
  String get categoryConversationAnalysis => 'การวิเคราะห์การสนทนา';

  @override
  String get categoryHealth => 'สุขภาพ';

  @override
  String get categoryEducation => 'การศึกษา';

  @override
  String get categoryCommunication => 'การสื่อสาร';

  @override
  String get categoryEmotionalSupport => 'การสนับสนุนทางอารมณ์';

  @override
  String get categoryProductivity => 'ประสิทธิภาพ';

  @override
  String get categoryEntertainment => 'ความบันเทิง';

  @override
  String get categoryFinancial => 'การเงิน';

  @override
  String get categoryTravel => 'การเดินทาง';

  @override
  String get categorySafety => 'ความปลอดภัย';

  @override
  String get categoryShopping => 'ช้อปปิ้ง';

  @override
  String get categorySocial => 'สังคม';

  @override
  String get categoryNews => 'ข่าว';

  @override
  String get categoryUtilities => 'เครื่องมือ';

  @override
  String get categoryOther => 'อื่นๆ';

  @override
  String get capabilityChat => 'แชท';

  @override
  String get capabilityConversations => 'การสนทนา';

  @override
  String get capabilityExternalIntegration => 'การเชื่อมต่อภายนอก';

  @override
  String get capabilityNotification => 'การแจ้งเตือน';

  @override
  String get triggerAudioBytes => 'ไบต์เสียง';

  @override
  String get triggerConversationCreation => 'การสร้างการสนทนา';

  @override
  String get triggerTranscriptProcessed => 'ถอดเสียงเสร็จสิ้น';

  @override
  String get actionCreateConversations => 'สร้างการสนทนา';

  @override
  String get actionCreateMemories => 'สร้างความทรงจำ';

  @override
  String get actionReadConversations => 'อ่านการสนทนา';

  @override
  String get actionReadMemories => 'อ่านความทรงจำ';

  @override
  String get actionReadTasks => 'อ่านงาน';

  @override
  String get scopeUserName => 'ชื่อผู้ใช้';

  @override
  String get scopeUserFacts => 'ข้อมูลผู้ใช้';

  @override
  String get scopeUserConversations => 'การสนทนาของผู้ใช้';

  @override
  String get scopeUserChat => 'แชทของผู้ใช้';

  @override
  String get capabilitySummary => 'สรุป';

  @override
  String get capabilityFeatured => 'แนะนำ';

  @override
  String get capabilityTasks => 'งาน';

  @override
  String get capabilityIntegrations => 'การเชื่อมต่อ';

  @override
  String get categoryProductivityLifestyle => 'ประสิทธิภาพและไลฟ์สไตล์';

  @override
  String get categorySocialEntertainment => 'สังคมและความบันเทิง';

  @override
  String get categoryProductivityTools => 'เครื่องมือเพิ่มประสิทธิภาพ';

  @override
  String get categoryPersonalWellness => 'สุขภาพส่วนบุคคล';

  @override
  String get rating => 'คะแนน';

  @override
  String get categories => 'หมวดหมู่';

  @override
  String get sortBy => 'เรียงตาม';

  @override
  String get highestRating => 'คะแนนสูงสุด';

  @override
  String get lowestRating => 'คะแนนต่ำสุด';

  @override
  String get resetFilters => 'รีเซ็ตตัวกรอง';

  @override
  String get applyFilters => 'ใช้ตัวกรอง';

  @override
  String get mostInstalls => 'ติดตั้งมากที่สุด';

  @override
  String get couldNotOpenUrl => 'ไม่สามารถเปิด URL ได้ กรุณาลองอีกครั้ง';

  @override
  String get newTask => 'งานใหม่';

  @override
  String get viewAll => 'ดูทั้งหมด';

  @override
  String get expand => 'ขยาย';

  @override
  String get addTask => 'เพิ่มงาน';

  @override
  String get addMcpServer => 'เพิ่มเซิร์ฟเวอร์ MCP';

  @override
  String get connectExternalAiTools => 'เชื่อมต่อเครื่องมือ AI ภายนอก';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return 'เชื่อมต่อ $count เครื่องมือสำเร็จ';
  }

  @override
  String get mcpSignInNeeded => 'การเชื่อมต่อนี้ต้องลงชื่อเข้าใช้ใหม่';

  @override
  String get mcpConnectionFailed => 'ไม่สามารถเชื่อมต่อเซิร์ฟเวอร์ MCP ได้';

  @override
  String get authorizingMcpServer => 'กำลังอนุญาต…';

  @override
  String get whereDidYouHearAboutOmi => 'คุณพบเราได้อย่างไร?';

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
  String get friendWordOfMouth => 'เพื่อน';

  @override
  String get otherSource => 'อื่นๆ';

  @override
  String get pleaseSpecify => 'กรุณาระบุ';

  @override
  String get event => 'กิจกรรม';

  @override
  String get coworker => 'เพื่อนร่วมงาน';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'ไฟล์เสียงไม่พร้อมสำหรับการเล่น';

  @override
  String get audioPlaybackFailed => 'ไม่สามารถเล่นเสียงได้ ไฟล์อาจเสียหายหรือหายไป';

  @override
  String get connectionGuide => 'คู่มือการเชื่อมต่อ';

  @override
  String get iveDoneThis => 'ฉันทำแล้ว';

  @override
  String get pairNewDevice => 'จับคู่อุปกรณ์ใหม่';

  @override
  String get dontSeeYourDevice => 'ไม่เห็นอุปกรณ์ของคุณ?';

  @override
  String get reportAnIssue => 'รายงานปัญหา';

  @override
  String get pairingTitleOmi => 'เปิด Omi';

  @override
  String get pairingDescOmi => 'กดปุ่มค้างไว้จน Omi สั่น ไฟสีแดงหมายถึงเปิดอยู่และพร้อมจับคู่';

  @override
  String get pairingTitleOmiDevkit => 'ตั้งค่า Omi DevKit ในโหมดจับคู่';

  @override
  String get pairingDescOmiDevkit => 'กดปุ่มหนึ่งครั้งเพื่อเปิด ไฟ LED จะกะพริบสีม่วงเมื่ออยู่ในโหมดจับคู่';

  @override
  String get pairingTitleOmiGlass => 'เปิด Omi Glass';

  @override
  String get pairingDescOmiGlass => 'กดปุ่มด้านข้างค้างไว้ 3 วินาทีเพื่อเปิดเครื่อง';

  @override
  String get pairingTitlePlaudNote => 'ตั้งค่า Plaud Note ในโหมดจับคู่';

  @override
  String get pairingDescPlaudNote => 'กดปุ่มด้านข้างค้างไว้ 2 วินาที ไฟ LED สีแดงจะกะพริบเมื่อพร้อมจับคู่';

  @override
  String get pairingTitleBee => 'ตั้งค่า Bee ในโหมดจับคู่';

  @override
  String get pairingDescBee => 'กดปุ่ม 5 ครั้งติดต่อกัน ไฟจะเริ่มกะพริบเป็นสีน้ำเงินและเขียว';

  @override
  String get pairingTitleLimitless => 'ตั้งค่า Limitless ในโหมดจับคู่';

  @override
  String get pairingDescLimitless => 'เมื่อมีไฟสว่าง กดหนึ่งครั้งแล้วกดค้างจนกว่าอุปกรณ์จะแสดงไฟสีชมพู จากนั้นปล่อย';

  @override
  String get pairingTitleFriendPendant => 'ตั้งค่า Friend Pendant ในโหมดจับคู่';

  @override
  String get pairingDescFriendPendant => 'กดปุ่มบนจี้เพื่อเปิด อุปกรณ์จะเข้าสู่โหมดจับคู่โดยอัตโนมัติ';

  @override
  String get pairingTitleFieldy => 'ตั้งค่า Fieldy ในโหมดจับคู่';

  @override
  String get pairingDescFieldy => 'กดค้างที่อุปกรณ์จนกว่าไฟจะปรากฏเพื่อเปิดเครื่อง';

  @override
  String get pairingTitleAppleWatch => 'เชื่อมต่อ Apple Watch';

  @override
  String get pairingDescAppleWatch => 'ติดตั้งและเปิดแอป Omi บน Apple Watch ของคุณ จากนั้นแตะเชื่อมต่อในแอป';

  @override
  String get pairingTitleNeoOne => 'ตั้งค่า Neo One ในโหมดจับคู่';

  @override
  String get pairingDescNeoOne => 'กดปุ่มเปิด/ปิดค้างจนกว่า LED จะกะพริบ อุปกรณ์จะสามารถค้นหาได้';

  @override
  String get downloadingFromDevice => 'กำลังดาวน์โหลดจากอุปกรณ์';

  @override
  String get reconnectingToInternet => 'กำลังเชื่อมต่ออินเทอร์เน็ตอีกครั้ง…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'กำลังอัปโหลด $current จาก $total';
  }

  @override
  String get processingOnServer => 'กำลังประมวลผลบนเซิร์ฟเวอร์…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'กำลังประมวลผล… $current/$total เซ็กเมนต์';
  }

  @override
  String get processedStatus => 'ประมวลผลแล้ว';

  @override
  String get corruptedStatus => 'เสียหาย';

  @override
  String nPending(int count) {
    return '$count รอดำเนินการ';
  }

  @override
  String nProcessed(int count) {
    return '$count ประมวลผลแล้ว';
  }

  @override
  String get synced => 'ซิงค์แล้ว';

  @override
  String get noPendingRecordings => 'ไม่มีการบันทึกที่รอดำเนินการ';

  @override
  String get noProcessedRecordings => 'ยังไม่มีการบันทึกที่ประมวลผลแล้ว';

  @override
  String get pending => 'รอดำเนินการ';

  @override
  String whatsNewInVersion(String version) {
    return 'มีอะไรใหม่ใน $version';
  }

  @override
  String get addToYourTaskList => 'เพิ่มในรายการงานของคุณ?';

  @override
  String get failedToCreateShareLink => 'ไม่สามารถสร้างลิงก์แชร์ได้';

  @override
  String get deleteGoal => 'ลบเป้าหมาย';

  @override
  String get deviceUpToDate => 'อุปกรณ์ของคุณเป็นเวอร์ชันล่าสุดแล้ว';

  @override
  String get wifiConfiguration => 'การตั้งค่า WiFi';

  @override
  String get wifiConfigurationSubtitle => 'ป้อนข้อมูล WiFi เพื่อให้อุปกรณ์ดาวน์โหลดเฟิร์มแวร์ได้';

  @override
  String get networkNameSsid => 'ชื่อเครือข่าย (SSID)';

  @override
  String get enterWifiNetworkName => 'ป้อนชื่อเครือข่าย WiFi';

  @override
  String get enterWifiPassword => 'ป้อนรหัสผ่าน WiFi';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'นี่คือสิ่งที่ฉันรู้เกี่ยวกับคุณ';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'แผนที่นี้จะอัปเดตเมื่อ Omi เรียนรู้จากการสนทนาของคุณ';

  @override
  String get apiEnvironment => 'สภาพแวดล้อม API';

  @override
  String get production => 'โปรดักชัน';

  @override
  String get staging => 'สเตจจิ้ง';

  @override
  String get switchRequiresRestart => 'การสลับต้องรีสตาร์ทแอป';

  @override
  String get switchApiConfirmTitle => 'สลับสภาพแวดล้อม API';

  @override
  String switchApiConfirmBody(String environment) {
    return 'สลับไปที่ $environment? คุณจะต้องปิดและเปิดแอปใหม่เพื่อให้การเปลี่ยนแปลงมีผล';
  }

  @override
  String get switchAndRestart => 'สลับ';

  @override
  String get stagingDisclaimer =>
      'สภาพแวดล้อมทดสอบอาจไม่เสถียร มีประสิทธิภาพไม่สม่ำเสมอ และข้อมูลอาจสูญหาย สำหรับการทดสอบเท่านั้น';

  @override
  String get apiEnvSavedRestartRequired => 'บันทึกแล้ว ปิดและเปิดแอปใหม่เพื่อใช้งานการเปลี่ยนแปลง';

  @override
  String get shared => 'แชร์แล้ว';

  @override
  String get onlyYouCanSeeConversation => 'เฉพาะคุณเท่านั้นที่สามารถดูการสนทนานี้ได้';

  @override
  String get anyoneWithLinkCanView => 'ใครก็ตามที่มีลิงก์สามารถดูได้';

  @override
  String get tasksCleanTodayTitle => 'ล้างงานของวันนี้ไหม?';

  @override
  String get tasksCleanTodayMessage => 'การดำเนินการนี้จะลบเฉพาะกำหนดส่ง';

  @override
  String get tasksOverdue => 'เกินกำหนด';

  @override
  String get phoneCallsWithOmi => 'โทรกับ Omi';

  @override
  String get phoneCallsSubtitle => 'โทรพร้อมถอดความแบบเรียลไทม์';

  @override
  String get phoneSetupStep1Title => 'ยืนยันหมายเลขโทรศัพท์ของคุณ';

  @override
  String get phoneSetupStep1Subtitle => 'เราจะโทรหาคุณเพื่อยืนยัน';

  @override
  String get phoneSetupStep2Title => 'ป้อนรหัสยืนยัน';

  @override
  String get phoneSetupStep2Subtitle => 'รหัสสั้นที่คุณจะพิมพ์ขณะโทร';

  @override
  String get phoneSetupStep3Title => 'เริ่มโทรหารายชื่อของคุณ';

  @override
  String get phoneSetupStep3Subtitle => 'พร้อมการถอดความสดในตัว';

  @override
  String get phoneGetStarted => 'เริ่มต้น';

  @override
  String get callRecordingConsentDisclaimer => 'การบันทึกสายอาจต้องได้รับความยินยอมในเขตอำนาจศาลของคุณ';

  @override
  String get enterYourNumber => 'ป้อนหมายเลขของคุณ';

  @override
  String get phoneNumberCallerIdHint => 'หลังยืนยัน หมายเลขนี้จะเป็น ID ผู้โทรของคุณ';

  @override
  String get phoneNumberHint => 'หมายเลขโทรศัพท์';

  @override
  String get failedToStartVerification => 'ไม่สามารถเริ่มการยืนยัน';

  @override
  String get phoneContinue => 'ดำเนินการต่อ';

  @override
  String get verifyYourNumber => 'ยืนยันหมายเลขของคุณ';

  @override
  String get answerTheCallFrom => 'รับสายจาก';

  @override
  String get onTheCallEnterThisCode => 'ขณะโทร ป้อนรหัสนี้';

  @override
  String get followTheVoiceInstructions => 'ทำตามคำแนะนำเสียง';

  @override
  String get statusCalling => 'กำลังโทร…';

  @override
  String get statusCallInProgress => 'สายกำลังดำเนินอยู่';

  @override
  String get statusVerifiedLabel => 'ยืนยันแล้ว';

  @override
  String get statusCallMissed => 'สายที่ไม่ได้รับ';

  @override
  String get statusTimedOut => 'หมดเวลา';

  @override
  String get phoneTryAgain => 'ลองอีกครั้ง';

  @override
  String get phonePageTitle => 'โทรศัพท์';

  @override
  String get phoneContactsTab => 'รายชื่อ';

  @override
  String get phoneKeypadTab => 'แป้นกด';

  @override
  String get grantContactsAccess => 'ให้สิทธิ์เข้าถึงรายชื่อ';

  @override
  String get phoneAllow => 'อนุญาต';

  @override
  String get phoneSearchHint => 'ค้นหา';

  @override
  String get phoneNoContactsFound => 'ไม่พบรายชื่อ';

  @override
  String get phoneEnterNumber => 'ป้อนหมายเลข';

  @override
  String get failedToStartCall => 'ไม่สามารถเริ่มสาย';

  @override
  String get callStateConnecting => 'กำลังเชื่อมต่อ…';

  @override
  String get callStateRinging => 'กำลังดัง…';

  @override
  String get callStateEnded => 'สายสิ้นสุด';

  @override
  String get callStateFailed => 'สายล้มเหลว';

  @override
  String get transcriptPlaceholder => 'การถอดความจะปรากฏที่นี่…';

  @override
  String get phoneUnmute => 'เปิดเสียง';

  @override
  String get phoneMute => 'ปิดเสียง';

  @override
  String get phoneSpeaker => 'ลำโพง';

  @override
  String get phoneEndCall => 'วางสาย';

  @override
  String get phoneCallSettingsTitle => 'ตั้งค่าการโทร';

  @override
  String get showPhoneCallButtonTitle => 'แสดงปุ่มโทรศัพท์';

  @override
  String get showPhoneCallButtonDesc => 'แสดงปุ่มโทรศัพท์บนหน้าจอหลัก';

  @override
  String get yourVerifiedNumbers => 'หมายเลขที่ยืนยันแล้วของคุณ';

  @override
  String get verifiedNumbersDescription => 'เมื่อคุณโทรหาใครสักคน พวกเขาจะเห็นหมายเลขนี้';

  @override
  String get noVerifiedNumbers => 'ไม่มีหมายเลขที่ยืนยันแล้ว';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'ลบ $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'คุณต้องยืนยันใหม่เพื่อโทรออก';

  @override
  String get phoneDeleteButton => 'ลบ';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'ยืนยัน $minutesนาทีที่แล้ว';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'ยืนยัน $hoursชม.ที่แล้ว';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'ยืนยัน $daysวันที่แล้ว';
  }

  @override
  String verifiedOnDate(String date) {
    return 'ยืนยันเมื่อ $date';
  }

  @override
  String get verifiedFallback => 'ยืนยันแล้ว';

  @override
  String get callAlreadyInProgress => 'มีสายโทรศัพท์อยู่แล้ว';

  @override
  String get failedToGetCallToken => 'ไม่สามารถรับโทเค็น กรุณายืนยันหมายเลขก่อน';

  @override
  String get failedToInitializeCallService => 'ไม่สามารถเริ่มบริการโทรศัพท์';

  @override
  String get speakerLabelYou => 'คุณ';

  @override
  String get speakerLabelUnknown => 'ไม่ทราบ';

  @override
  String get showDailyScoreOnHomepage => 'แสดงคะแนนประจำวันบนหน้าหลัก';

  @override
  String get showTasksOnHomepage => 'แสดงงานบนหน้าหลัก';

  @override
  String get phoneCallsUnlimitedOnly => 'โทรศัพท์ผ่าน Omi';

  @override
  String get phoneCallsUpsellSubtitle => 'โทรผ่าน Omi และรับการถอดเสียงแบบเรียลไทม์ สรุปอัตโนมัติ และอื่นๆ';

  @override
  String get phoneCallsUpsellFeature1 => 'ถอดเสียงแบบเรียลไทม์ทุกสาย';

  @override
  String get phoneCallsUpsellFeature2 => 'สรุปสายอัตโนมัติและงาน';

  @override
  String get phoneCallsUpsellFeature3 => 'ผู้รับเห็นหมายเลขจริงของคุณ ไม่ใช่หมายเลขสุ่ม';

  @override
  String get phoneCallsUpgradeButton => 'อัปเกรดเป็น Unlimited';

  @override
  String get phoneCallsMaybeLater => 'ไว้ทีหลัง';

  @override
  String get deleteSynced => 'ลบที่ซิงค์แล้ว';

  @override
  String get deletePending => 'ลบที่รอดำเนินการ';

  @override
  String get deleteAll => 'ลบทั้งหมด';

  @override
  String nFiles(int count) {
    return '$count การบันทึก';
  }

  @override
  String get manageStorage => 'จัดการพื้นที่จัดเก็บ';

  @override
  String get phoneKeypad => 'แป้นกด';

  @override
  String get phoneHideKeypad => 'ซ่อนแป้นกด';

  @override
  String get fairUsePolicy => 'การใช้งานอย่างเป็นธรรม';

  @override
  String get fairUseLoadError => 'ไม่สามารถโหลดสถานะการใช้งานอย่างเป็นธรรมได้ กรุณาลองอีกครั้ง';

  @override
  String get fairUseStatusNormal => 'การใช้งานของคุณอยู่ในขีดจำกัดปกติ';

  @override
  String get fairUseStageNormal => 'ปกติ';

  @override
  String get fairUseStageWarning => 'คำเตือน';

  @override
  String get fairUseStageThrottle => 'ถูกจำกัด';

  @override
  String get fairUseStageRestrict => 'ถูกระงับ';

  @override
  String get fairUseSpeechUsage => 'การใช้งานเสียงพูด';

  @override
  String get fairUseToday => 'วันนี้';

  @override
  String get fairUse3Day => '3 วันต่อเนื่อง';

  @override
  String get fairUseWeekly => 'รายสัปดาห์ต่อเนื่อง';

  @override
  String get fairUseAboutTitle => 'เกี่ยวกับการใช้งานอย่างเป็นธรรม';

  @override
  String get fairUseAboutBody =>
      'Omi ออกแบบมาสำหรับการสนทนาส่วนตัว การประชุม และการโต้ตอบสด การใช้งานวัดจากเวลาที่พูด ไม่ใช่เวลาที่เชื่อมต่อ หากการใช้งานของคุณสูงกว่าการใช้งานส่วนตัวปกติมาก คุณจะได้รับคำเตือนก่อน การใช้งานหนักต่อเนื่องอาจทำให้การถอดเสียงช้าลงหรือถูกจำกัด';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return 'คัดลอก $caseRef แล้ว';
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
  String get transcriptionPaused => 'กำลังบันทึก, กำลังเชื่อมต่อใหม่';

  @override
  String get transcriptionPausedReconnecting => 'ยังคงบันทึกอยู่ — กำลังเชื่อมต่อกับการถอดเสียงใหม่…';

  @override
  String fairUseBannerStatus(String status) {
    return 'การใช้งานอย่างเป็นธรรม: $status';
  }

  @override
  String get improveConnectionTitle => 'ปรับปรุงการเชื่อมต่อ';

  @override
  String get improveConnectionContent =>
      'เราได้ปรับปรุงวิธีที่ Omi เชื่อมต่อกับอุปกรณ์ของคุณ เพื่อเปิดใช้งาน ให้ไปที่หน้าข้อมูลอุปกรณ์ แตะ \"ยกเลิกการเชื่อมต่ออุปกรณ์\" แล้วจับคู่อุปกรณ์อีกครั้ง';

  @override
  String get improveConnectionAction => 'เข้าใจแล้ว';

  @override
  String clockSkewWarning(int minutes) {
    return 'นาฬิกาอุปกรณ์ของคุณคลาดเคลื่อน ~$minutes นาที ตรวจสอบการตั้งค่าวันที่และเวลา';
  }

  @override
  String get omisStorage => 'พื้นที่จัดเก็บของ Omi';

  @override
  String get phoneStorage => 'พื้นที่จัดเก็บโทรศัพท์';

  @override
  String get cloudStorage => 'พื้นที่จัดเก็บคลาวด์';

  @override
  String get howSyncingWorks => 'การซิงค์ทำงานอย่างไร';

  @override
  String get noSyncedRecordings => 'ยังไม่มีการบันทึกที่ซิงค์แล้ว';

  @override
  String get recordingsSyncAutomatically => 'การบันทึกจะซิงค์โดยอัตโนมัติ — ไม่ต้องดำเนินการใดๆ';

  @override
  String get filesDownloadedUploadedNextTime => 'ไฟล์ที่ดาวน์โหลดแล้วจะถูกอัปโหลดในครั้งถัดไป';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'สร้าง $count บทสนทนา',
      one: 'สร้าง 1 บทสนทนา',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'แตะเพื่อดู';

  @override
  String get syncFailed => 'การซิงค์ล้มเหลว';

  @override
  String get keepSyncing => 'ซิงค์ต่อ';

  @override
  String get cancelSyncQuestion => 'ยกเลิกการซิงค์?';

  @override
  String get phoneStorageDesc => 'เมื่อ Omi เชื่อมต่ออีกครั้ง การบันทึกจะถูกโอนไปยังโทรศัพท์โดยอัตโนมัติก่อนอัปโหลด';

  @override
  String get cloudStorageDesc =>
      'เมื่ออัปโหลดแล้ว การบันทึกของคุณจะถูกประมวลผลและถอดเสียง บทสนทนาจะพร้อมใช้งานภายในหนึ่งนาที';

  @override
  String get tipKeepPhoneNearby => 'ให้โทรศัพท์อยู่ใกล้เพื่อการซิงค์ที่เร็วขึ้น';

  @override
  String get tipStableInternet => 'อินเทอร์เน็ตที่เสถียรช่วยให้อัปโหลดคลาวด์เร็วขึ้น';

  @override
  String get tipAutoSync => 'การบันทึกจะซิงค์โดยอัตโนมัติ';

  @override
  String get storageSection => 'พื้นที่จัดเก็บ';

  @override
  String get permissions => 'สิทธิ์';

  @override
  String get permissionEnabled => 'เปิดใช้งานแล้ว';

  @override
  String get permissionEnable => 'เปิดใช้งาน';

  @override
  String get permissionsPageDescription =>
      'Omi ใช้สิทธิ์เหล่านี้เพื่อเชื่อมต่อกับอุปกรณ์ของคุณ บันทึกเสียง ทำงานต่อในเบื้องหลัง ส่งการแจ้งเตือน และบันทึกว่าการสนทนาเกิดขึ้นที่ใด';

  @override
  String get permissionsRequiredDescription =>
      'Omi ต้องการสิทธิ์บางอย่างเพื่อทำงานได้อย่างถูกต้อง กรุณาอนุญาตเพื่อดำเนินการต่อ';

  @override
  String get permissionsSetupTitle => 'รับประสบการณ์ที่ดีที่สุด';

  @override
  String get permissionsChangeAnytime => 'คุณสามารถเปลี่ยนได้ทุกเมื่อในการตั้งค่า > สิทธิ์';

  @override
  String get location => 'ตำแหน่ง';

  @override
  String get microphone => 'ไมโครโฟน';

  @override
  String get whyAreYouCanceling => 'ทำไมคุณถึงยกเลิก?';

  @override
  String get cancelReasonSubtitle => 'คุณบอกเราได้ไหมว่าทำไมถึงจากไป?';

  @override
  String get cancelReasonTooExpensive => 'แพงเกินไป';

  @override
  String get cancelReasonNotUsing => 'ไม่ได้ใช้มากพอ';

  @override
  String get cancelReasonMissingFeatures => 'ขาดฟีเจอร์';

  @override
  String get cancelReasonAudioQuality => 'คุณภาพเสียง/การถอดเสียง';

  @override
  String get cancelReasonBatteryDrain => 'ความกังวลเรื่องแบตเตอรี่หมด';

  @override
  String get cancelReasonFoundAlternative => 'พบทางเลือกอื่น';

  @override
  String get cancelReasonOther => 'อื่นๆ';

  @override
  String get tellUsMore => 'บอกเราเพิ่มเติม (ไม่บังคับ)';

  @override
  String get cancelReasonDetailHint => 'เราขอบคุณทุกความคิดเห็น…';

  @override
  String get justAMoment => 'สักครู่';

  @override
  String get cancelConsequencesSubtitle => 'เราแนะนำอย่างยิ่งให้สำรวจตัวเลือกอื่นแทนการยกเลิก';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'แผนของคุณจะยังคงใช้งานได้จนถึง $date หลังจากนั้นคุณจะถูกย้ายไปเวอร์ชันฟรีที่มีฟีเจอร์จำกัด';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'ช่วงทดลองใช้ฟรีของคุณมีถึง $date คุณไม่ต้องจ่ายอะไรก่อนวันนั้น';
  }

  @override
  String get keepMyTrial => 'เก็บช่วงทดลองไว้';

  @override
  String get ifYouCancel => 'หากคุณยกเลิก:';

  @override
  String get cancelConsequenceNoAccess => 'การถอดเสียงบนคลาวด์จำกัดตามชั่วโมงรายเดือนของแพ็กเกจฟรี';

  @override
  String get cancelConsequenceBattery => 'หลังใช้ชั่วโมงคลาวด์ฟรีหมด คุณสามารถถอดเสียงบนโทรศัพท์ที่รองรับได้';

  @override
  String get cancelConsequenceSpeakers => 'ไม่สามารถจดจำคนอื่นจากเสียงได้';

  @override
  String get confirmAndCancel => 'ยืนยันและยกเลิก';

  @override
  String get cancelConsequencePhoneCalls => 'ไม่มีการถอดเสียงโทรศัพท์แบบเรียลไทม์';

  @override
  String get feedbackTitleTooExpensive => 'ราคาเท่าไหร่จึงจะเหมาะกับคุณ?';

  @override
  String get feedbackTitleMissingFeatures => 'คุณขาดฟีเจอร์อะไร?';

  @override
  String get feedbackTitleAudioQuality => 'คุณพบปัญหาอะไรบ้าง?';

  @override
  String get feedbackTitleBatteryDrain => 'บอกเราเกี่ยวกับปัญหาแบตเตอรี่';

  @override
  String get feedbackTitleFoundAlternative => 'คุณเปลี่ยนไปใช้อะไร?';

  @override
  String get feedbackTitleNotUsing => 'อะไรจะทำให้คุณใช้ Omi มากขึ้น?';

  @override
  String get feedbackSubtitleTooExpensive => 'ความคิดเห็นของคุณช่วยเราหาจุดสมดุลที่เหมาะสม';

  @override
  String get feedbackSubtitleMissingFeatures => 'เราสร้างอยู่เสมอ — สิ่งนี้ช่วยจัดลำดับความสำคัญ';

  @override
  String get feedbackSubtitleAudioQuality => 'เราอยากเข้าใจว่าอะไรผิดพลาด';

  @override
  String get feedbackSubtitleBatteryDrain => 'สิ่งนี้ช่วยทีมฮาร์ดแวร์ปรับปรุง';

  @override
  String get feedbackSubtitleFoundAlternative => 'เราอยากรู้ว่าอะไรดึงดูดคุณ';

  @override
  String get feedbackSubtitleNotUsing => 'เราต้องการทำให้ Omi มีประโยชน์มากขึ้นสำหรับคุณ';

  @override
  String get deviceDiagnostics => 'การวินิจฉัยอุปกรณ์';

  @override
  String get signalStrength => 'ความแรงสัญญาณ';

  @override
  String get connectionUptime => 'เวลาทำงาน';

  @override
  String get reconnections => 'การเชื่อมต่อใหม่';

  @override
  String get disconnectHistory => 'ประวัติการตัดการเชื่อมต่อ';

  @override
  String get noDisconnectsRecorded => 'ไม่มีการตัดการเชื่อมต่อที่บันทึกไว้';

  @override
  String get diagnostics => 'การวินิจฉัย';

  @override
  String get waitingForData => 'กำลังรอข้อมูล…';

  @override
  String get liveRssiOverTime => 'RSSI แบบเรียลไทม์ตามเวลา';

  @override
  String get noRssiDataYet => 'ยังไม่มีข้อมูล RSSI';

  @override
  String get collectingData => 'กำลังรวบรวมข้อมูล…';

  @override
  String get cleanDisconnect => 'ตัดการเชื่อมต่อปกติ';

  @override
  String get connectionTimeout => 'หมดเวลาการเชื่อมต่อ';

  @override
  String get remoteDeviceTerminated => 'อุปกรณ์ระยะไกลยุติการเชื่อมต่อ';

  @override
  String get pairedToAnotherPhone => 'จับคู่กับโทรศัพท์เครื่องอื่น';

  @override
  String get linkKeyMismatch => 'คีย์เชื่อมต่อไม่ตรงกัน';

  @override
  String get connectionFailed => 'การเชื่อมต่อล้มเหลว';

  @override
  String get appClosed => 'ปิดแอป';

  @override
  String get manualDisconnect => 'ตัดการเชื่อมต่อด้วยตนเอง';

  @override
  String lastNEvents(int count) {
    return '$count เหตุการณ์ล่าสุด';
  }

  @override
  String get signal => 'สัญญาณ';

  @override
  String get battery => 'แบตเตอรี่';

  @override
  String get excellent => 'ยอดเยี่ยม';

  @override
  String get good => 'ดี';

  @override
  String get fair => 'พอใช้';

  @override
  String get weak => 'อ่อน';

  @override
  String gattError(String code) {
    return 'ข้อผิดพลาด GATT ($code)';
  }

  @override
  String get batteryHistory => 'แบตเตอรี่';

  @override
  String get noBatteryDataYet => 'ยังไม่มีข้อมูลแบตเตอรี่';

  @override
  String get day => 'วัน';

  @override
  String get week => 'สัปดาห์';

  @override
  String get rollbackToStableFirmware => 'ย้อนกลับเป็นเฟิร์มแวร์เสถียร';

  @override
  String get rollbackConfirmTitle => 'ย้อนกลับเฟิร์มแวร์?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'การดำเนินการนี้จะแทนที่เฟิร์มแวร์ปัจจุบันด้วยเวอร์ชันเสถียรล่าสุด ($version) อุปกรณ์ของคุณจะรีสตาร์ทหลังจากอัปเดต';
  }

  @override
  String get stableFirmware => 'เฟิร์มแวร์เสถียร';

  @override
  String get fetchingStableFirmware => 'กำลังดึงเฟิร์มแวร์เสถียรล่าสุด…';

  @override
  String get noStableFirmwareFound => 'ไม่พบเวอร์ชันเฟิร์มแวร์เสถียรสำหรับอุปกรณ์ของคุณ';

  @override
  String get installStableFirmware => 'ติดตั้งเฟิร์มแวร์เสถียร';

  @override
  String get alreadyOnStableFirmware => 'คุณใช้เวอร์ชันเสถียรล่าสุดอยู่แล้ว';

  @override
  String audioSavedLocally(String duration) {
    return 'บันทึกเสียง $duration ไว้ในเครื่อง';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'กำลังอัปโหลดเสียง $duration เพื่อถอดเสียง…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'กำลังลองอัปโหลดอีกครั้ง… เก็บเสียง $duration ไว้ในโทรศัพท์ของคุณแล้ว';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'อัปโหลดไม่สำเร็จ — เก็บเสียง $duration ไว้ในโทรศัพท์ของคุณแล้วแตะเพื่อลองอีกครั้ง';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'อัปโหลดไม่สำเร็จ — เก็บเสียง $duration ไว้ในโทรศัพท์ของคุณแล้ว';
  }

  @override
  String get listeningTranscriptWillAppear => 'กำลังฟัง… ข้อความถอดเสียงจะแสดงที่นี่';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'กำลังบันทึกแบบออฟไลน์ — ข้อความถอดเสียงจะตามมาเมื่อคุณกลับมาออนไลน์';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'ไม่สามารถถอดเสียงได้ — การบันทึกยังดำเนินต่อไปและเสียงของคุณถูกบันทึกไว้';

  @override
  String get captureNoAudioFromPendant => 'ไม่มีเสียงจากจี้';

  @override
  String get capturing => 'กำลังบันทึก';

  @override
  String get capturingPhotos => 'กำลังถ่ายภาพ';

  @override
  String get willSyncAutomatically => 'จะซิงค์โดยอัตโนมัติ';

  @override
  String get enableLocationTitle => 'เปิดใช้งานตำแหน่ง';

  @override
  String get enableLocationDescription => 'จำเป็นต้องได้รับอนุญาตตำแหน่งเพื่อค้นหาอุปกรณ์ Bluetooth ที่อยู่ใกล้เคียง';

  @override
  String get voiceRecordingFound => 'พบการบันทึก';

  @override
  String get transcriptionConnecting => 'กำลังเชื่อมต่อการถอดเสียง…';

  @override
  String get transcriptionReconnecting => 'กำลังเชื่อมต่อการถอดเสียงใหม่…';

  @override
  String get transcriptionUnavailable => 'การถอดเสียงไม่พร้อมใช้งาน';

  @override
  String get audioOutput => 'เอาต์พุตเสียง';

  @override
  String get firmwareWarningTitle => 'สำคัญ: อ่านก่อนอัปเดต';

  @override
  String get firmwareFormatWarning =>
      'เฟิร์มแวร์นี้จะฟอร์แมตการ์ด SD กรุณาตรวจสอบให้แน่ใจว่าข้อมูลออฟไลน์ทั้งหมดได้รับการซิงค์ก่อนอัปเกรด\n\nหากคุณเห็นไฟสีแดงกะพริบหลังจากติดตั้งเวอร์ชันนี้ อย่ากังวล เพียงเชื่อมต่ออุปกรณ์กับแอปและไฟควรเปลี่ยนเป็นสีน้ำเงิน ไฟสีแดงหมายความว่านาฬิกาของอุปกรณ์ยังไม่ได้ซิงค์';

  @override
  String get continueAnyway => 'ดำเนินการต่อ';

  @override
  String get tasksClearCompleted => 'ล้างรายการที่เสร็จแล้ว';

  @override
  String get tasksSelectAll => 'เลือกทั้งหมด';

  @override
  String tasksDeleteSelected(int count) {
    return 'ลบ $count งาน';
  }

  @override
  String get tasksMarkComplete => 'ทำเครื่องหมายว่าเสร็จสิ้น';

  @override
  String get appleHealthManageNote =>
      'Omi เข้าถึง Apple Health ผ่านเฟรมเวิร์ก HealthKit ของ Apple คุณสามารถเพิกถอนการเข้าถึงได้ทุกเมื่อในการตั้งค่า iOS';

  @override
  String get appleHealthConnectCta => 'เชื่อมต่อ Apple Health';

  @override
  String get appleHealthDisconnectCta => 'ยกเลิกการเชื่อมต่อ Apple Health';

  @override
  String get appleHealthConnectedBadge => 'เชื่อมต่อแล้ว';

  @override
  String get appleHealthFeatureChatTitle => 'สนทนาเกี่ยวกับสุขภาพของคุณ';

  @override
  String get appleHealthFeatureChatDesc => 'ถาม Omi เกี่ยวกับก้าว การนอน อัตราการเต้นของหัวใจ และการออกกำลังกายของคุณ';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'สิทธิ์เข้าถึงแบบอ่านอย่างเดียว';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi ไม่เคยเขียนไปยัง Apple Health หรือแก้ไขข้อมูลของคุณ';

  @override
  String get appleHealthFeatureSecureTitle => 'ซิงค์อย่างปลอดภัย';

  @override
  String get appleHealthFeatureSecureDesc => 'ข้อมูล Apple Health ของคุณซิงค์อย่างเป็นส่วนตัวกับบัญชี Omi';

  @override
  String get appleHealthDeniedTitle => 'การเข้าถึง Apple Health ถูกปฏิเสธ';

  @override
  String get appleHealthDeniedBody =>
      'Omi ไม่มีสิทธิ์อ่านข้อมูล Apple Health ของคุณ เปิดใช้งานในการตั้งค่า iOS → ความเป็นส่วนตัวและความปลอดภัย → Health → Omi';

  @override
  String get deleteFlowReasonTitle => 'ทำไมคุณถึงจะไป?';

  @override
  String get deleteFlowReasonSubtitle => 'ความคิดเห็นของคุณช่วยให้เราปรับปรุง Omi ให้ดีขึ้นสำหรับทุกคน';

  @override
  String get deleteReasonPrivacy => 'ความกังวลด้านความเป็นส่วนตัว';

  @override
  String get deleteReasonNotUsing => 'ใช้งานไม่มากพอ';

  @override
  String get deleteReasonMissingFeatures => 'ขาดฟีเจอร์ที่ต้องการ';

  @override
  String get deleteReasonTechnicalIssues => 'มีปัญหาทางเทคนิคมากเกินไป';

  @override
  String get deleteReasonFoundAlternative => 'กำลังใช้สิ่งอื่น';

  @override
  String get deleteReasonTakingBreak => 'แค่หยุดพักสักครู่';

  @override
  String get deleteReasonOther => 'อื่นๆ';

  @override
  String get deletePauseInsteadTitle => 'พัก Omi แทนไหม?';

  @override
  String get deletePauseInsteadSubtitle => 'หยุดบันทึกและเก็บทุกอย่างไว้ กลับมาเมื่อไรก็ได้';

  @override
  String get deletePauseRecordingLine => 'การบันทึกจะหยุดลง ระหว่างที่คุณไม่อยู่จะไม่มีการบันทึกข้อมูลใหม่';

  @override
  String get deletePauseKeepLine => 'ความทรงจำ บทสนทนา และแอปของคุณจะคงเดิมทุกประการ';

  @override
  String get deletePauseReturnLine =>
      'คุณยังคงลงชื่อเข้าใช้ไว้ กลับมาบันทึกต่อเมื่อไรก็ได้ การสมัครสมาชิกจะไม่เปลี่ยนแปลง';

  @override
  String get pauseOmiButton => 'พัก Omi';

  @override
  String get continueDeletingButton => 'ลบต่อไป';

  @override
  String get deleteFlowFeedbackTitle => 'บอกเราเพิ่มเติม';

  @override
  String get deleteFlowFeedbackSubtitle => 'อะไรจะทำให้ Omi ใช้งานได้ดีสำหรับคุณ?';

  @override
  String get deleteFlowFeedbackHint => 'ไม่บังคับ — ความคิดของคุณช่วยให้เราสร้างผลิตภัณฑ์ที่ดีขึ้น';

  @override
  String get deleteFlowConfirmTitle => 'ลบบัญชีของคุณใช่ไหม';

  @override
  String get deleteFlowConfirmSubtitle => 'การดำเนินการนี้ย้อนกลับไม่ได้ แม้แต่ฝ่ายสนับสนุนก็ทำไม่ได้';

  @override
  String get deleteConsequenceSubscription => 'การสมัครสมาชิกที่ใช้งานอยู่จะถูกยกเลิก';

  @override
  String get deleteConsequenceNoRecovery => 'บัญชีของคุณไม่สามารถกู้คืนได้ — แม้แต่ทีมสนับสนุนก็ไม่สามารถทำได้';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'มี $count รายการบันทึกที่ยังประมวลผลอยู่ หากลบตอนนี้ รายการเหล่านี้จะหายไป',
      one: 'มี 1 รายการบันทึกที่ยังประมวลผลอยู่ หากลบตอนนี้ รายการนี้จะหายไป',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'ลงชื่อเข้าใช้อีกครั้งภายใน $days วันเพื่อกู้คืนบัญชี',
      one: 'ลงชื่อเข้าใช้อีกครั้งภายใน 1 วันเพื่อกู้คืนบัญชี',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'พิมพ์ DELETE เพื่อยืนยัน';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'ลบบัญชีถาวร';

  @override
  String get keepMyAccount => 'เก็บบัญชีของฉันไว้';

  @override
  String get deleteAccountFailed => 'ไม่สามารถลบบัญชีของคุณได้ โปรดลองอีกครั้ง';

  @override
  String get planUpdate => 'อัปเดตแผน';

  @override
  String get upgradeYourPlan => 'อัปเกรดแผนของคุณ';

  @override
  String get youAreOnAPaidPlan => 'คุณอยู่ในแผนชำระเงิน';

  @override
  String get chatTitle => 'แชท';

  @override
  String get chatMessages => 'ข้อความ';

  @override
  String get unlimitedChatThisMonth => 'ข้อความแชทไม่จำกัดเดือนนี้';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used จาก $limit งบคำนวณที่ใช้ไป';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used จาก $limit ข้อความที่ใช้ไปเดือนนี้';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit ใช้ไป';
  }

  @override
  String get chatLimitReachedUpgrade => 'ถึงขีดจำกัดแชทแล้ว อัปเกรดเพื่อเพิ่มข้อความ';

  @override
  String get chatLimitReachedTitle => 'ถึงขีดจำกัดแชทแล้ว';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'คุณใช้ไป $used จาก $limitDisplay ในแผน $plan';
  }

  @override
  String resetsInDays(int count) {
    return 'รีเซ็ตใน $count วัน';
  }

  @override
  String resetsInHours(int count) {
    return 'รีเซ็ตใน $count ชั่วโมง';
  }

  @override
  String get resetsSoon => 'จะรีเซ็ตเร็วๆ นี้';

  @override
  String get upgradePlan => 'อัปเกรดแผน';

  @override
  String get billingMonthly => 'รายเดือน';

  @override
  String get billingYearly => 'รายปี';

  @override
  String savePercent(int percent) {
    return 'ประหยัด ~$percent%';
  }

  @override
  String get popular => 'ยอดนิยม';

  @override
  String get currentPlan => 'ปัจจุบัน';

  @override
  String neoSubtitle(int count) {
    return '$count คำถามต่อเดือน';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count คำถามต่อเดือน';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'แชท: $used / $limit ที่ใช้ในเดือนนี้';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'แชท: $used ที่ใช้ในเดือนนี้';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'แชท: $used / $limit ข้อความในเดือนนี้';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'แชท: $used ข้อความในเดือนนี้';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply => 'คุณถึงขีดจำกัดรายเดือนแล้ว อัปเกรดเพื่อแชทกับ Omi ต่อโดยไม่มีข้อจำกัด';

  @override
  String get voiceResponseAudio => 'อ่านคำตอบของ Omi ออกเสียง';

  @override
  String get voiceResponseMode => 'ตอบกลับด้วยเสียง';

  @override
  String get voiceResponseModeTitle => 'เมื่อใดจึงจะอ่านคำตอบ';

  @override
  String get voiceResponseOff => 'ปิด';

  @override
  String get voiceResponseHeadphonesOnly => 'หูฟังเท่านั้น';

  @override
  String get voiceResponseAlways => 'เสมอ';

  @override
  String get agreeAndContinue => 'ยอมรับและดำเนินการต่อ';

  @override
  String get startVoiceRecording => 'เริ่มบันทึกเสียง';

  @override
  String get startCallRecording => 'เริ่มบันทึกการโทร';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'โหมดเสียง';

  @override
  String get quickActionAskOmi => 'ถาม Omi สิ่งใดก็ได้';

  @override
  String get record => 'บันทึก';

  @override
  String get stop => 'หยุด';

  @override
  String get recordWithPhoneMic => 'บันทึกด้วยไมค์โทรศัพท์';

  @override
  String get recordWithPhoneMicSubtitle => 'บันทึกและถอดเสียงด้วยไมโครโฟนของโทรศัพท์เครื่องนี้';

  @override
  String get phoneCall => 'การโทรศัพท์';

  @override
  String get phoneCallSubtitle => 'บันทึกการโทรพร้อมถอดเสียงสด';

  @override
  String get searchActionItems => 'ค้นหางาน';

  @override
  String get selectActionItems => 'เลือกหลายรายการ';

  @override
  String chooseExportDestination(int count) {
    return 'ส่งออก $count รายการไปยัง…';
  }

  @override
  String get bulkExportInProgress => 'กำลังส่งออก…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'ส่งออกแล้ว $count ไปยัง $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'ส่งออกแล้ว $success จาก $total ไปยัง $platform';
  }

  @override
  String get showCompletedTasks => 'แสดงที่เสร็จแล้ว';

  @override
  String get hideCompletedTasks => 'ซ่อนที่เสร็จแล้ว';

  @override
  String get selectAllTasksMenu => 'เลือกทั้งหมด';

  @override
  String get connectTaskAppToExport => 'เชื่อมต่อแอปงานในการตั้งค่าเพื่อส่งออก';

  @override
  String get connectAction => 'เชื่อมต่อ';

  @override
  String get deselectAllTasksMenu => 'ยกเลิกเลือกทั้งหมด';

  @override
  String get bulkExportAlreadyExported => 'งานที่เลือกทั้งหมดถูกส่งออกแล้ว';

  @override
  String get bulkDeleteFailed => 'ลบงานไม่สำเร็จ โปรดลองอีกครั้ง';

  @override
  String get deleteRecap => 'ลบสรุป';

  @override
  String get deleteRecapConfirmTitle => 'ลบสรุปนี้หรือไม่?';

  @override
  String get deleteRecapConfirmBody => 'สรุปนี้จะถูกลบอย่างถาวร บทสนทนาต้นฉบับของวันนั้นจะไม่ได้รับผลกระทบ';

  @override
  String get deleteRecapAction => 'ลบ';

  @override
  String get recapDeletedSnackbar => 'ลบสรุปแล้ว';

  @override
  String get recapDeleteFailed => 'ไม่สามารถลบสรุปได้ ลองใหม่อีกครั้งภายหลัง';

  @override
  String get syncStatusBackedUp => 'สำรองข้อมูลแล้ว';

  @override
  String get syncStatusBackingUp => 'กำลังซิงค์…';

  @override
  String get syncStatusWaiting => 'รอการซิงค์';

  @override
  String get syncStatusAutoUploadOff => 'การอัปโหลดอัตโนมัติปิดอยู่';

  @override
  String get autoUploadOffCustomStt =>
      'การอัปโหลดอัตโนมัติปิดอยู่เพราะคุณใช้ผู้ให้บริการถอดเสียงของคุณเอง “ซิงค์” จะส่งการบันทึกเหล่านี้ไปยัง Omi';

  @override
  String get autoUploadOffAutoSync =>
      'การอัปโหลดอัตโนมัติปิดอยู่เพราะ “ซิงค์อัตโนมัติ” ปิดอยู่ “ซิงค์” จะส่งการบันทึกเหล่านี้ไปยัง Omi';

  @override
  String get syncStatusRetrying => 'ประมวลผลไม่สำเร็จ — กำลังลองใหม่';

  @override
  String get syncStatusFailed => 'อัปโหลดไม่สำเร็จ';

  @override
  String get syncStatusFileUnavailable => 'ไม่พบไฟล์';

  @override
  String get noRecordingsYet => 'ยังไม่มีการบันทึก';

  @override
  String get syncInProgress => 'กำลังซิงค์';

  @override
  String get syncStatusUploaded => 'อัปโหลดแล้ว · กำลังประมวลผลบน Omi';

  @override
  String get deleteWhileProcessingTitle => 'ยังประมวลผลอยู่';

  @override
  String get deleteWhileProcessingMessage =>
      'การบันทึกนี้อัปโหลดแล้วและ Omi กำลังประมวลผลอยู่ การลบที่นี่จะลบสำเนาบนโทรศัพท์ หากการประมวลผลล้มเหลว Omi จะลองใหม่จากโทรศัพท์เครื่องนี้ไม่ได้';

  @override
  String get syncCardAllBackedUp => 'ซิงค์การบันทึกทั้งหมดแล้ว';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'การบันทึก $count รายการพร้อมซิงค์',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'กำลังประมวลผลบน Omi…';

  @override
  String get syncCardWaitingInternet => 'รออินเทอร์เน็ต';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'การบันทึก $count รายการต้องการความสนใจ',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'การบันทึกจะถูกถ่ายโอนจากอุปกรณ์ของคุณมายังโทรศัพท์เครื่องนี้และจัดเก็บไว้ในเครื่อง จากนั้นอัปโหลดไปยังเซิร์ฟเวอร์ของ Omi ซึ่งจะถอดความและแปลงเป็นบทสนทนา';

  @override
  String get syncStepUpload => 'ซิงค์';

  @override
  String get syncStepUploadDesc => 'การบันทึกของคุณถูกส่งไปยังเซิร์ฟเวอร์ของ Omi';

  @override
  String get syncStepProcess => 'ถอดเสียง';

  @override
  String get syncStepProcessDesc => 'Omi เปลี่ยนเสียงให้เป็นบทสนทนา';

  @override
  String get syncStepBackedUp => 'บทสนทนาพร้อมแล้ว';

  @override
  String get syncStepBackedUpDesc => 'ค้นหาได้ที่ การสนทนา';

  @override
  String get syncFailureFootnote => 'หากการประมวลผลล้มเหลว ระบบจะลองอีกครั้งโดยอัตโนมัติในการซิงค์ครั้งถัดไป';

  @override
  String get syncStatusConversationCreated => 'สร้างบทสนทนาแล้ว';

  @override
  String get syncCardUploadingTitle => 'กำลังอัปโหลดไปยัง Omi';

  @override
  String get syncCardDownloadingTitle => 'กำลังดาวน์โหลดจากอุปกรณ์ของคุณ';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'อยู่บนอุปกรณ์ของคุณ';

  @override
  String get syncStatusDownloadingFromDevice => 'กำลังดาวน์โหลดจากอุปกรณ์ของคุณ';

  @override
  String get noSyncedRecordingsYet => 'ยังไม่มีการบันทึกที่ซิงค์แล้ว';

  @override
  String get morePaymentMethodsComingSoon => 'วิธีการชำระเงินอื่นๆ เร็วๆ นี้';

  @override
  String get syncProcessingBackgroundHint => 'การทำงานนี้ดำเนินต่อในเบื้องหลัง — คุณออกจากหน้าจอนี้ได้.';

  @override
  String get syncCardRateLimited => 'ถึงขีดจำกัดการใช้งานที่เป็นธรรมแล้ว — การซิงค์จะดำเนินต่อโดยอัตโนมัติ';

  @override
  String get syncCardThrottlePaused => 'หยุดการซิงค์ชั่วครู่ — จะดำเนินการต่อโดยอัตโนมัติ';

  @override
  String get syncCardBackendBusy => 'การอัปโหลดหยุดชั่วคราว';

  @override
  String get syncCardPausedOnPhone => 'เสียงของคุณเก็บไว้ในโทรศัพท์เครื่องนี้แล้ว';

  @override
  String get unableToDetermineFirmwareVersion => 'ไม่สามารถระบุเวอร์ชันเฟิร์มแวร์ปัจจุบันได้';

  @override
  String get applyCodeToCurrentPlan => 'ใช้กับแผนปัจจุบัน';

  @override
  String get monthlyProCodeOnly => 'รหัสนี้ใช้สำหรับแพ็กเกจ Omi Pro รายเดือน';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'ใช้รหัสกับแผนปัจจุบันของคุณแล้ว',
        'refused': 'ไม่สามารถใช้รหัสนี้ได้ ตรวจสอบรหัสและแผนที่กำหนด',
        'conflict': 'ใช้รหัสนี้แล้ว หรือแผนของคุณมีส่วนลดอยู่แล้ว',
        'rateLimited': 'พยายามมากเกินไป โปรดรอแล้วลองใหม่ภายหลัง',
        'other': 'ไม่สามารถใช้รหัสได้ โปรดลองอีกครั้ง',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'รหัสโปรโมชัน';

  @override
  String get enterPromoCode => 'กรอกรหัสโปรโมชัน';

  @override
  String get invalidPromotionCode => 'รหัสโปรโมชันไม่ถูกต้อง';

  @override
  String get backgroundModeTitle => 'โหมดเบื้องหลัง';

  @override
  String get backgroundModeDescription => 'ให้ Omi ของคุณบันทึกต่อไปแม้ปิดแอปไปทั้งหมดแล้ว';

  @override
  String get backgroundModeUnavailable =>
      'โหมดพื้นหลังไม่พร้อมใช้งานเนื่องจากไม่มีอุปกรณ์ที่รองรับเชื่อมต่ออยู่ เชื่อมต่ออุปกรณ์ Omi, OpenGlass หรือ Friend Pendant เพื่อใช้ฟีเจอร์นี้';

  @override
  String get regenerateRecap => 'สร้างสรุปใหม่';

  @override
  String get recapRegeneratedSnackbar => 'สร้างสรุปใหม่แล้ว';

  @override
  String get recapRegenerateFailed => 'ไม่สามารถสร้างสรุปใหม่ได้ ลองอีกครั้งในภายหลัง';

  @override
  String get recapRegenerateCooldown => 'โปรดรอสักครู่ก่อนสร้างใหม่อีกครั้ง';

  @override
  String get recapRegenerateNoConversations => 'ไม่มีการสนทนาที่จะสรุปสำหรับวันนี้';

  @override
  String get syncCustomSttWarningTitle => 'การซิงค์ใช้การถอดเสียงของ Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'คุณใช้ผู้ให้บริการถอดเสียงของคุณเอง การซิงค์การบันทึกเหล่านี้จะถอดเสียงบนเซิร์ฟเวอร์ของ Omi และจะนับรวมในขีดจำกัดการถอดเสียงของแพ็กเกจของคุณ';

  @override
  String get transcribeLaterTitle => 'ถอดเสียงภายหลัง';

  @override
  String get transcribeLaterDescription =>
      'บันทึกตอนนี้ แล้วถอดเสียงเมื่อคุณต้องการ ระหว่างนั้นเสียงจะอยู่ในโทรศัพท์ของคุณ';

  @override
  String get transcribeLaterNote =>
      'รองรับไมโครโฟนของโทรศัพท์ รวมถึงอุปกรณ์ Omi และ Limitless เสียงจะอยู่ในเครื่องของคุณจนกว่าคุณจะเลือกอัปโหลด';

  @override
  String get transcribeLaterStorageFull =>
      'พื้นที่จัดเก็บในเครื่องของคุณเหลือน้อย จึงหยุดการบันทึกชั่วคราว กรุณาเพิ่มพื้นที่ว่างหรืออัปโหลดไฟล์บันทึกของคุณ แล้วการบันทึกจะดำเนินต่อโดยอัตโนมัติ';

  @override
  String get recordingMode => 'โหมดการบันทึก';

  @override
  String get captureModeLater => 'ภายหลัง';

  @override
  String get captureModeLiveDescription => 'ถอดเสียงแบบเรียลไทม์ขณะที่คุณพูด';

  @override
  String get captureModeLaterDescription => 'บันทึกเสียงตอนนี้แล้วถอดเสียงเมื่อใดก็ได้ที่ต้องการ';

  @override
  String get unmute => 'เปิดเสียง';

  @override
  String get newRecording => 'การบันทึกใหม่';

  @override
  String get transcribeLaterPaused => 'หยุดชั่วคราว — ไม่ได้กำลังบันทึกเสียง';

  @override
  String get memoryThisDevice => 'อุปกรณ์นี้';

  @override
  String get memoryThisIphone => 'iPhone เครื่องนี้';

  @override
  String get memoryThisPhone => 'โทรศัพท์เครื่องนี้';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'วิธีใช้ Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'ถามคำถามกับ Omi';

  @override
  String get deviceOnboardingAskQuestionSubtitle => 'กดปุ่มหนึ่งครั้ง พูดคำถามของคุณ แล้วกดอีกครั้งเมื่อพูดเสร็จ';

  @override
  String get deviceOnboardingProcessingQuestion => 'กำลังคิด…';

  @override
  String get deviceOnboardingListening => 'กำลังฟัง…';

  @override
  String get deviceOnboardingTurnOffTitle => 'ปิดเครื่อง';

  @override
  String get deviceOnboardingTurnOnTitle => 'เปิดเครื่อง';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'กดปุ่มค้างไว้ 3 วินาที';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'กดปุ่มเพื่อเปิดเครื่องอีกครั้ง';

  @override
  String get deviceOnboardingHoldButtonHint => 'กดปุ่มค้างไว้ให้แน่นจนไฟดับ';

  @override
  String get deviceOnboardingStatusConnected => 'เชื่อมต่อแล้ว';

  @override
  String get deviceOnboardingStatusConnectedDone => 'เชื่อมต่อแล้ว!';

  @override
  String get deviceOnboardingStatusDisconnected => 'ตัดการเชื่อมต่อแล้ว';

  @override
  String get deviceOnboardingStatusTurningOff => 'กำลังปิดเครื่อง…';

  @override
  String get deviceRecordingAfterSetup => 'หลังตั้งค่าเสร็จ กดปุ่ม Omi สองครั้งเพื่อเริ่มบันทึก';

  @override
  String get deviceRecordingAutomatic => 'เปิดตลอดเวลา';

  @override
  String get deviceRecordingAutomaticHint => 'Omi บันทึกเสียงอัตโนมัติ';

  @override
  String get deviceRecordingChoiceFailed => 'ยืนยันไม่ได้ว่า Omi กำลังบันทึกอยู่หรือไม่ ตรวจสอบการเชื่อมต่อแล้วลองใหม่';

  @override
  String get deviceRecordingChoiceTitle => 'ให้ Omi บันทึกเสียงเมื่อใด';

  @override
  String get deviceRecordingOnDemand => 'เมื่อต้องการ';

  @override
  String get deviceRecordingOnDemandHint =>
      'เมื่อเชื่อมต่อกับโทรศัพท์แล้ว กดปุ่ม Omi สองครั้งเพื่อเริ่มหรือหยุดบันทึกเสียงชั่วคราว';

  @override
  String get deviceOnboardingDoubleTapTitle => 'ตั้งค่าการแตะสองครั้ง';

  @override
  String get deviceOnboardingEndConversation => 'จบบทสนทนา';

  @override
  String get deviceOnboardingEndConversationDesc => 'บันทึกบทสนทนานี้และเริ่มบทสนทนาใหม่';

  @override
  String get deviceOnboardingMuteUnmute => 'ปิดเสียง / เปิดเสียง';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'เปิดหรือปิดไมโครโฟน';

  @override
  String get deviceOnboardingStarConversation => 'ติดดาวบทสนทนาที่กำลังดำเนินอยู่';

  @override
  String get deviceOnboardingStarConversationDesc => 'ทำเครื่องหมายบทสนทนาว่าสำคัญ';

  @override
  String get deviceOnboardingSingleTapHint => 'นั่นคือการแตะครั้งเดียว — ลองแตะสองครั้งเร็วๆ ดูสิ!';

  @override
  String get deviceOnboardingTryDoubleTap => 'ลองเลย! แตะ Omi ของคุณสองครั้ง';

  @override
  String get deviceOnboardingContinue => 'ดำเนินการต่อ';

  @override
  String get deviceOnboardingFinish => 'เสร็จสิ้น';

  @override
  String get deviceOnboardingIntroTitle => 'ทำความรู้จักกับ Omi ของคุณ';

  @override
  String get deviceOnboardingIntroSubtitle => 'ทัวร์แนะนำการใช้งานแบบสั้นๆ';

  @override
  String get deviceOnboardingIntroDuration => 'ประมาณ 2 นาที';

  @override
  String quoteJumpToTime(String duration) {
    return 'ข้ามไปที่ $duration';
  }

  @override
  String get quoteShowSources => 'แสดงแหล่งที่มา';

  @override
  String get jumpToLatestMessage => 'ไปยังข้อความล่าสุด';

  @override
  String get latest => 'ล่าสุด';

  @override
  String get flashFirmware => 'แฟลชเฟิร์มแวร์';

  @override
  String get pendantRecordingTitle => 'กำลังบันทึกบนจี้';

  @override
  String get pendantRecordingNote =>
      'จี้ของคุณกำลังบันทึกด้วยตัวเอง การบันทึกจะซิงค์ไปยังโทรศัพท์ของคุณขณะที่เปิดแอปอยู่';

  @override
  String get pendantSyncingRecordings => 'กำลังซิงค์การบันทึกจากจี้ของคุณ…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes นาทีที่จัดเก็บไว้';
  }

  @override
  String get pendantStorageAlmostFull => 'พื้นที่จัดเก็บของจี้ใกล้เต็มแล้ว — เปิดแอปค้างไว้เพื่อซิงค์';

  @override
  String get connectRayBanMeta => 'เชื่อมต่อ Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'ใช้แว่นตา Ray-Ban Meta ของคุณเป็นอุปกรณ์บันทึกของ Omi สำหรับการสนทนาและบริบทเชิงภาพ Omi จะเปิดแอป Meta AI เพื่อเชื่อมโยงแว่นตาของคุณ';

  @override
  String get raybanMetaOpenMetaAI => 'เชื่อมต่อผ่าน Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'เชื่อมต่อให้เสร็จในแอป Meta AI แล้วกลับมาที่นี่';

  @override
  String get raybanMetaCheckAgain => 'ตรวจสอบอีกครั้ง';

  @override
  String get raybanMetaAllowCamera => 'อนุญาตกล้องบนแว่นตา';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi ใช้กล้องของแว่นตาเพื่อเพิ่มรูปภาพลงในการสนทนาของคุณ คุณสามารถข้ามขั้นตอนนี้และใช้เฉพาะเสียงได้';

  @override
  String get raybanMetaSkipForNow => 'ข้ามไปก่อน';

  @override
  String get raybanMetaAudioOnlyTitle => 'โหมดเสียงอย่างเดียวของ Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Omi เวอร์ชันนี้สามารถใช้ไมโครโฟนของแว่นตาผ่าน Bluetooth ได้ การถ่ายภาพต้องใช้ Omi เวอร์ชันนักพัฒนาของ Meta';

  @override
  String get raybanMetaMusicPauseNote => 'เพลงบนโทรศัพท์ของคุณจะหยุดชั่วคราวขณะที่กำลังใช้ไมโครโฟนของแว่นตา';

  @override
  String get raybanMetaContinue => 'ดำเนินการต่อ';

  @override
  String get raybanMetaCapturePhoto => 'ถ่ายรูป';

  @override
  String get raybanMetaPhotoRequested => 'ขอถ่ายรูปแล้ว — รูปจะปรากฏในการสนทนาของคุณ';

  @override
  String get raybanMetaMicrophoneReady => 'ไมโครโฟนพร้อมแล้ว';

  @override
  String get raybanMetaImageCaptureReady => 'การถ่ายภาพพร้อมแล้ว';

  @override
  String get raybanMetaImageCaptureUnavailable => 'ไม่พร้อมใช้งานในโหมดเสียงอย่างเดียว';

  @override
  String get raybanMetaCamera => 'กล้อง';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'เกิดข้อผิดพลาดในการเชื่อมต่อกับ Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'ที่จัดเก็บของอุปกรณ์';

  @override
  String deviceStoragePercentFull(int percent) {
    return 'เต็ม $percent%';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return 'ใช้ไป $used จาก $total';
  }

  @override
  String deviceStorageFree(String free) {
    return 'ว่าง $free';
  }

  @override
  String get deviceStorageNearlyFull => 'อุปกรณ์เกือบเต็มแล้ว — ซิงค์เพื่อเพิ่มพื้นที่ว่าง';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'ไม่มีการเชื่อมต่อ — กำลังบันทึกในเครื่อง จะถอดเสียงเมื่อคุณกลับมาออนไลน์';

  @override
  String get dataEncryptedBanner =>
      'ข้อมูลของคุณได้รับการปกป้องด้วยการเข้ารหัสที่แข็งแกร่งตามค่าเริ่มต้น และคุณเป็นผู้ควบคุมว่าจะจัดเก็บและใช้งานอย่างไร';

  @override
  String get sttModelAccuracy => 'ความแม่นยำ';

  @override
  String get whisperModelSizeBase => 'พื้นฐาน';

  @override
  String get cloudTranscription => 'การถอดความบนคลาวด์';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'ลบโมเดล';

  @override
  String get deleteOnDeviceModelConfirm => 'ลบโมเดลนี้ไหม?';

  @override
  String get onDeviceModelDownloaded => 'ดาวน์โหลดแล้ว';

  @override
  String get sttModelFaster => 'เร็วกว่า';

  @override
  String get sttFilterAuto => 'อัตโนมัติ';

  @override
  String get sttModelHigher => 'สูงกว่า';

  @override
  String get whisperModelSizeLarge => 'ใหญ่';

  @override
  String get sttModelLower => 'ต่ำกว่า';

  @override
  String get whisperModelSizeMedium => 'กลาง';

  @override
  String get onDeviceModelDeleted => 'ลบโมเดลแล้ว';

  @override
  String get onDeviceModelDownloadFailed => 'ดาวน์โหลดโมเดลไม่สำเร็จ';

  @override
  String get onDeviceModelDownloadFailedDesc => 'ดาวน์โหลดโมเดล Whisper ไม่สำเร็จ กรุณาลองอีกครั้ง';

  @override
  String get onDeviceModelDownloadSuccess => 'ดาวน์โหลดโมเดลแล้ว';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'ดาวน์โหลดโมเดล Whisper สำเร็จแล้ว';

  @override
  String get onDeviceModelSize => 'ขนาดโมเดล';

  @override
  String get sttNone => 'ไม่มี';

  @override
  String get onDeviceTranscription => 'การถอดความบนอุปกรณ์';

  @override
  String get onDeviceTranscriptionDesc => 'การถอดความประมวลผลในเครื่องบนอุปกรณ์ของคุณ';

  @override
  String get sttModelSlower => 'ช้ากว่า';

  @override
  String get whisperModelSizeSmall => 'เล็ก';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'ผู้ให้บริการแปลงเสียงเป็นข้อความ';

  @override
  String get speechToTextProviderDesc => 'เลือกบริการที่ใช้สำหรับการถอดความ';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'ความเร็ว';

  @override
  String get whisperModelSizeTiny => 'เล็กมาก';

  @override
  String get transcriptionLanguage => 'ภาษาการถอดความ';

  @override
  String get transcriptionLanguageDesc => 'เลือกภาษาสำหรับการถอดความเสียงพูด';

  @override
  String get whisperModel => 'โมเดล Whisper';

  @override
  String get whisperModelDesc => 'เลือกโมเดลสำหรับการถอดความบนอุปกรณ์';

  @override
  String get downgradeToFreemiumTitle => 'ดาวน์เกรดเป็นแพ็คเกจฟรีหรือไม่?';

  @override
  String get downgradeLimitationsHeading => 'คุณจะพบข้อจำกัดเหล่านี้:';

  @override
  String get downgradeLimitBattery => 'ใช้แบตเตอรี่มากขึ้น 7 เท่า';

  @override
  String get downgradeLimitQuality => 'คุณภาพการถอดเสียงลดลง 30%';

  @override
  String get downgradeLimitDelay => 'ความล่าช้า 5-7 วินาที';

  @override
  String get downgradeLimitSpeakers => 'ไม่สามารถระบุผู้พูดได้';

  @override
  String get downgradeAnyway => 'ดาวน์เกรดต่อไป';

  @override
  String get googleCalendarNotConnected => 'ยังไม่ได้เชื่อมต่อปฏิทิน Google';

  @override
  String get googleCalendarConnectPrompt => 'เชื่อมต่อปฏิทิน Google ของคุณเพื่อเชื่อมโยงการสนทนากับกิจกรรมในปฏิทิน';

  @override
  String linkedToEvent(String title) {
    return 'เชื่อมโยงกับ \"$title\" แล้ว';
  }

  @override
  String get failedToLinkCalendarEvent => 'ไม่สามารถเชื่อมโยงกิจกรรมในปฏิทินได้';

  @override
  String get thanksForYourFeedback => 'ขอบคุณสำหรับความคิดเห็นของคุณ!';

  @override
  String get copyMessage => 'คัดลอกข้อความ';

  @override
  String get searchSettings => 'ค้นหาการตั้งค่า';

  @override
  String get errorLoadingAudio => 'เกิดข้อผิดพลาดในการโหลดเสียง';

  @override
  String get rayBanMetaMicPickerTitle => 'เลือกไมโครโฟน Ray-Ban Meta ของคุณ';

  @override
  String get rayBanMetaMicPickerDescription =>
      'เลือกไมโครโฟน Bluetooth ของแว่นตา เพลงจะหยุดชั่วคราวขณะที่ Omi ใช้งานไมโครโฟน';

  @override
  String get rayBanMetaMicPickerEmpty => 'ไม่พบไมโครโฟน Bluetooth เชื่อมต่อแว่นตาในการตั้งค่า iPhone แล้วลองอีกครั้ง';

  @override
  String get rayBanMetaMicPickerLoadError => 'โหลดไมโครโฟน Bluetooth ไม่ได้ ตรวจสอบว่าเปิด Bluetooth แล้วลองอีกครั้ง';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'เชื่อมต่อกับไมโครโฟนนั้นไม่ได้ ตรวจสอบว่าเชื่อมต่ออยู่ในการตั้งค่า iPhone';

  @override
  String get syncStatusTooOld => 'เก่าเกินกว่าจะซิงค์ — Omi รับไม่ได้';

  @override
  String get planSheetChooseYourPlan => 'เลือกแพ็กเกจที่เหมาะกับคุณ';

  @override
  String get availableOnMacMobileWeb => 'ใช้ได้บน Mac มือถือ และเว็บ';

  @override
  String get popularBadge => 'ยอดนิยม';

  @override
  String get worksOnDesktop => 'ใช้งานได้บนเดสก์ท็อป';

  @override
  String get noDesktopAccess => 'ใช้งานบนเดสก์ท็อปไม่ได้';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months เดือน / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ฟรี $count เดือน',
      one: 'ฟรี 1 เดือน',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro => 'Omi ใช้ฟรี แต่เวอร์ชันฟรีมีข้อจำกัดที่ส่งผลต่อประสบการณ์ของคุณ:';

  @override
  String get downgradeLimitDelayNotRealTime => 'ดีเลย์ 5-7 วินาที (ไม่ใช่แบบเรียลไทม์)';

  @override
  String get downgradeToFreemiumAction => 'เปลี่ยนไปใช้เวอร์ชันฟรี';

  @override
  String get getFreeUnlimitedAccess => 'รับ Omi Pro ฟรี';

  @override
  String get shareDataForTraining => 'แบ่งปันข้อมูลเพื่อการฝึกฝน';

  @override
  String get yourRequestUnderReview => 'คำขอของคุณอยู่ระหว่างการตรวจสอบ';

  @override
  String get accountCutoverUpdateRequiredTitle => 'ต้องอัปเดต';

  @override
  String get accountCutoverUpdateRequiredMessage => 'ติดตั้งแอป Omi ล่าสุดเพื่อใช้งานต่อหลังการย้ายบัญชี';

  @override
  String get accountCutoverMigrationInProgressTitle => 'กำลังย้ายข้อมูล';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'บัญชีของคุณกำลังย้าย ฟีเจอร์ผลิตภัณฑ์จะหยุดชั่วคราวจนกว่าการย้ายจะเสร็จ';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'บัญชีของคุณอยู่ในโหมดบำรุงรักษาหลังการย้อนกลับการย้าย ข้อมูลที่ใหม่กว่าบางส่วนอาจถูกแยกไว้';

  @override
  String get accountCutoverOpenStore => 'เปิดสโตร์';

  @override
  String chatScopeAbout(String title) {
    return 'เกี่ยวกับ: $title';
  }

  @override
  String get askAboutThisConversation => 'ถามเกี่ยวกับสิ่งนี้';

  @override
  String get sendRawAudioToOmi => 'ส่งเสียงดิบไปยัง Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'เมื่อปิดตัวเลือกนี้ ระบบจะหยุดส่งสำเนาเสียงแบบเรียลไทม์ไปพร้อมกับข้อความถอดเสียงจากผู้ให้บริการของคุณ คำถามด้วยเสียงและฟีเจอร์อื่นๆ ยังส่งเสียงไปยัง Omi ได้';

  @override
  String get findDevice => 'ค้นหา';

  @override
  String get diagnosticsShareFailed => 'ไม่สามารถแชร์ข้อมูลวินิจฉัยได้ โปรดลองใหม่';

  @override
  String get appDisabledTitle => 'แอปนี้ถูกปิดใช้งานและไม่สามารถติดตั้งได้';

  @override
  String get appDisabledWebhookFailures => 'ปลายทางล้มเหลวติดต่อกัน 72 ชั่วโมง จึงหยุดการส่งข้อมูล';

  @override
  String get appDisabledGeneric => 'ถูกปิดใช้งานโดย Omi';

  @override
  String get appDisabledOwnerHint => 'แก้ไขปลายทางก่อน — การเปิดใช้งานอีกครั้งจะตรวจสอบทุก URL ที่ตั้งค่าไว้ใหม่';

  @override
  String get appReEnable => 'เปิดใช้งานอีกครั้ง';

  @override
  String get appReEnableFailedTitle => 'เปิดใช้งานอีกครั้งไม่สำเร็จ';

  @override
  String get appReEnableFailedBody => 'ไม่สามารถเปิดใช้งานแอปนี้อีกครั้งได้ โปรดลองใหม่';

  @override
  String appDisabledOn(String date) {
    return 'ปิดใช้งานเมื่อ $date';
  }

  @override
  String appDisabledLastError(String error) {
    return 'ข้อผิดพลาดล่าสุด: $error';
  }

  @override
  String get prerecordedTranscript => 'บันทึกไว้ล่วงหน้า';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant ยังบันทึกอยู่ จึงไม่สามารถถ่ายโอนเสียงที่จัดเก็บไว้ได้ กดปุ่มของ Pendant เพื่อหยุดบันทึก แล้วซิงค์อีกครั้ง';

  @override
  String get pendantFullSyncBlocked =>
      'พื้นที่จัดเก็บของ Pendant เต็มและยังอยู่ในโหมดบันทึกเสียง จึงไม่สามารถถ่ายโอนเสียงที่บันทึกไว้ได้ กดปุ่มของ Pendant เพื่อหยุดการบันทึก แล้วซิงค์อีกครั้ง';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'โปรไฟล์เสียงของ $name';
  }

  @override
  String get play => 'เล่น';

  @override
  String get redo => 'บันทึกใหม่';

  @override
  String get answerWithYourVoice => 'ตอบด้วยเสียงของคุณ:';

  @override
  String get speechProfileTopicLocation => 'คุณอาศัยอยู่ที่ไหน?';

  @override
  String get speechProfileTopicWork => 'คุณทำงานอะไร?';

  @override
  String get speechProfileTopicGoal => 'เป้าหมายระยะยาวของคุณคืออะไร?';

  @override
  String get transcriptionNoAudio => 'การถอดเสียงไม่ได้รับเสียง';

  @override
  String get tapPlusToStartRecording => 'แตะปุ่มบันทึกเพื่อเริ่มบันทึก';

  @override
  String get chatBlockTask => 'งาน';

  @override
  String get chatBlockGoal => 'เป้าหมาย';

  @override
  String get chatBlockConversation => 'บทสนทนา';

  @override
  String get chatBlockMemory => 'ความทรงจำ';

  @override
  String get chatBlockPerson => 'บุคคล';

  @override
  String get chatBlockUndone => 'เลิกทำแล้ว';

  @override
  String get chatBlockUndoFailed => 'ไม่สามารถเลิกทำการเปลี่ยนแปลงนี้ได้';

  @override
  String get chatBlockQuestion => 'คำถาม';

  @override
  String get chatBlockOpenInGoals => 'เปิดในเป้าหมาย';

  @override
  String get chatBlockOpenConversation => 'เปิดบทสนทนา';

  @override
  String get chatBlockOpenInMemories => 'เปิดในความทรงจำ';

  @override
  String get chatBlockUnavailable => 'ไม่พร้อมใช้งานอีกต่อไป';

  @override
  String get chatBlockRecommendedNextSteps => 'ขั้นตอนถัดไปที่แนะนำ';

  @override
  String get couldNotLoadMemories => 'ไม่สามารถโหลดความทรงจำได้';

  @override
  String get couldNotLoadKnowledgeGraph => 'ไม่สามารถโหลดกราฟความรู้ได้';

  @override
  String get speechToTextUnavailableDesc =>
      'ขณะนี้ไม่สามารถแปลงเสียงเป็นข้อความได้ โปรดตรวจสอบการเชื่อมต่ออินเทอร์เน็ตและการตั้งค่าการรู้จำเสียงของอุปกรณ์ แล้วลองอีกครั้ง';

  @override
  String get speechProfileEnrollmentPrompt =>
      'เพื่อให้ Omi รู้ว่าเสียงไหนเป็นของคุณ — พูดเรื่องอะไรก็ได้ประมาณ 5 วินาที';

  @override
  String get home => 'หน้าหลัก';

  @override
  String get failedToUpdateBaselineStatus => 'ไม่สามารถอัปเดตความทรงจำนี้ได้ ลองอีกครั้ง';

  @override
  String get unstarConversation => 'เอาดาวออกจากบทสนทนา';

  @override
  String get moreOptions => 'ตัวเลือกเพิ่มเติม';

  @override
  String get filterByDate => 'กรองตามวันที่';

  @override
  String get memoryGraph => 'กราฟความทรงจำ';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'เสียงพร้อมสำหรับการจดจำ',
        'saved_sample_awaiting_embedding': 'บันทึกตัวอย่างแล้ว ยังต้องประมวลผลเสียง',
        'not_learned': 'ยังไม่ได้เรียนรู้เสียง',
        'other': 'ไม่ทราบสถานะเสียง',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'แท็กคำพูดถัดไปของผู้พูดคนนี้ด้วย';

  @override
  String get updateSummaryWithNewNames => 'อัปเดตสรุปด้วยชื่อใหม่';

  @override
  String get syncStatusUnsupportedAudio => 'อ่านเสียงไม่ได้ — ซิงค์ไม่ได้';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'คุณช่วยอะไรฉันได้บ้าง?',
        'goal': 'ช่วยฉันตั้งเป้าหมายหน่อย',
        'activity': 'สรุปกิจกรรมล่าสุดของฉัน',
        'improve': 'ฉันจะพัฒนาตัวเองได้อย่างไร?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'สัปดาห์หน้า';

  @override
  String get clearSearch => 'ล้างการค้นหา';

  @override
  String get filterBySpeaker => 'กรองตามผู้พูด';

  @override
  String get notNow => 'ไว้ทีหลัง';

  @override
  String get discard => 'ละทิ้ง';

  @override
  String get keepEditing => 'แก้ไขต่อ';

  @override
  String get discardChangesTitle => 'ละทิ้งการเปลี่ยนแปลง?';

  @override
  String get discardChangesMessage => 'การเปลี่ยนแปลงที่ยังไม่ได้บันทึกจะหายไป';

  @override
  String get pause => 'หยุดชั่วคราว';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ลบการสนทนา $count รายการใช่ไหม',
      one: 'ลบการสนทนา 1 รายการใช่ไหม',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'งาน เสียง และความทรงจำที่เกี่ยวข้องจะถูกลบด้วย ความทรงจำที่คุณเขียนหรือแก้ไขจะยังอยู่';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ลบการสนทนา $count รายการแล้ว',
      one: 'ลบการสนทนา 1 รายการแล้ว',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ย้ายการสนทนา $count รายการแล้ว',
      one: 'ย้ายการสนทนา 1 รายการแล้ว',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'ย้ายการสนทนาไม่สำเร็จ';

  @override
  String discardedConversationTitle(String duration) {
    return 'ทิ้งแล้ว · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'การสนทนาที่คุณบันทึกจะแสดงที่นี่ แตะปุ่มบันทึกที่หน้าหลักเพื่อบันทึกรายการแรก';

  @override
  String get conversationMap => 'แผนที่การสนทนา';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'การสนทนา $count รายการ',
      one: 'การสนทนา 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'งาน $count รายการ',
      one: 'งาน 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'ย้อนกลับ 10 วินาที';

  @override
  String get skipForward10Seconds => 'ข้ามไป 10 วินาที';

  @override
  String get failedToShareRecap => 'แชร์สรุปไม่สำเร็จ';

  @override
  String get captureOfflineBuffering => 'ออฟไลน์ กำลังบัฟเฟอร์';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'ออฟไลน์ กำลังบัฟเฟอร์ · $minutes นาที';
  }

  @override
  String get memoryDetailsTitle => 'ความทรงจำ';

  @override
  String get editMemoryTitle => 'แก้ไขความทรงจำ';

  @override
  String get newMemoryTitle => 'ความทรงจำใหม่';

  @override
  String get memoryReadOnlyHint => 'ความทรงจำนี้ถูกเก็บไว้เป็นประวัติและแก้ไขไม่ได้';

  @override
  String get openConversation => 'เปิดบทสนทนา';

  @override
  String get memoryGraphTitle => 'กราฟความทรงจำ';

  @override
  String get memoryReviewTitle => 'สิ่งที่ฉันได้รู้วันนี้';

  @override
  String get memoryReviewRight => 'ถูกต้อง';

  @override
  String get memoryReviewWrong => 'ไม่ถูกต้อง';

  @override
  String get memoryReviewFix => 'แก้ไข';

  @override
  String get memoryReviewConfirmed => 'ยืนยันแล้ว';

  @override
  String get memoryReviewDropped => 'ลบออกจากความทรงจำของคุณแล้ว';

  @override
  String get memoryReviewUpdated => 'อัปเดตแล้ว';

  @override
  String get memoryReviewSaveFailed => 'บันทึกไม่ได้ ลองอีกครั้ง';

  @override
  String get indentTask => 'เยื้องเข้า';

  @override
  String get outdentTask => 'เยื้องออก';

  @override
  String get goalDeleted => 'ลบเป้าหมายแล้ว';

  @override
  String get sharedTasksAcceptFailed => 'รับงานเหล่านี้ไม่ได้ คุณอาจรับการแชร์นี้ไปแล้ว';

  @override
  String get pausePlayback => 'หยุดชั่วคราว';

  @override
  String get deleteSample => 'ลบตัวอย่าง';

  @override
  String get deletePersonTitle => 'ลบบุคคลนี้?';

  @override
  String get deletePersonLabel => 'ลบบุคคล';

  @override
  String get noPeopleYet => 'ยังไม่มีบุคคล';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ลบงาน $count รายการ?',
      one: 'ลบงาน 1 รายการ?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'งาน $count รายการ',
      one: 'งาน 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'คุณมีงานที่ยังไม่เสร็จ $count งาน',
      one: 'คุณมีงานที่ยังไม่เสร็จ 1 งาน',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'เพิ่มงาน $count รายการในรายการของคุณแล้ว',
      one: 'เพิ่มงาน 1 รายการในรายการของคุณแล้ว',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'เพิ่มงาน $count รายการ',
      one: 'เพิ่มงาน 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'งาน $count รายการ',
      one: 'งาน 1 รายการ',
    );
    return '$name แชร์$_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'ส่งออกไปยัง $platform แล้ว';
  }

  @override
  String taskDueDate(String date) {
    return 'ครบกำหนด $date';
  }

  @override
  String get linkEvent => 'เชื่อมโยงกิจกรรม';

  @override
  String get noCalendarEventsNearby => 'ไม่พบกิจกรรมในปฏิทินในช่วงเวลานี้';

  @override
  String get suggestedEvent => 'แนะนำ';

  @override
  String get openInGoogleCalendar => 'เปิดใน Google ปฏิทิน';

  @override
  String get shareWithAttendees => 'แชร์กับผู้เข้าร่วม';

  @override
  String get unlinkCalendarEvent => 'ยกเลิกการเชื่อมโยงกิจกรรม';

  @override
  String meetingNotesSubject(String title) {
    return 'บันทึก: $title';
  }

  @override
  String get previousResult => 'ผลลัพธ์ก่อนหน้า';

  @override
  String get nextResult => 'ผลลัพธ์ถัดไป';

  @override
  String get playFromHere => 'เล่นจากตรงนี้';

  @override
  String get shareConversationQuestion => 'แชร์บทสนทนาไหม';

  @override
  String get conversationTasksEmptyMessage => 'งานจากบทสนทนานี้จะแสดงที่นี่';

  @override
  String get noPendingTasks => 'ไม่มีงานที่รอดำเนินการ';

  @override
  String nCompleted(int count) {
    return 'เสร็จแล้ว $count รายการ';
  }

  @override
  String get identifySpeaker => 'ระบุผู้พูด';

  @override
  String get couldNotLoadCheckout => 'โหลดหน้าชำระเงินไม่ได้ ตรวจสอบการเชื่อมต่อแล้วลองอีกครั้ง';

  @override
  String get phoneFreeCallLimitReached => 'ถึงขีดจำกัดการโทรฟรีรายเดือนแล้ว จะรีเซ็ตในเดือนหน้า';

  @override
  String get couldNotLoadImportHistory => 'ไม่สามารถโหลดประวัติการนำเข้าได้';

  @override
  String get phoneCallButton => 'โทร';

  @override
  String get searchContacts => 'ค้นหารายชื่อติดต่อ';

  @override
  String get phoneContactsAccessTitle => 'อนุญาตให้เข้าถึงรายชื่อติดต่อ';

  @override
  String get phoneSelectCountryTitle => 'เลือกประเทศ';

  @override
  String get phoneNoVerifiedNumbersTitle => 'ไม่มีหมายเลขที่ยืนยันแล้ว';

  @override
  String get phoneNoVerifiedNumbersMessage => 'ยืนยันหมายเลขของคุณเพื่อโทรผ่าน Omi';

  @override
  String get phoneDeleteNumberFailed => 'ไม่สามารถลบหมายเลขนี้ได้';

  @override
  String get forgetDeviceConfirmTitle => 'ลืมอุปกรณ์ใช่ไหม';

  @override
  String get forgetDeviceConfirmMessage => 'Omi จะหยุดเชื่อมต่อกับอุปกรณ์นี้';

  @override
  String get deviceForgottenMessage => 'ลืมอุปกรณ์แล้ว';

  @override
  String get unpairDeviceConfirmTitle => 'ยกเลิกการจับคู่อุปกรณ์ใช่ไหม';

  @override
  String get rollBack => 'ย้อนกลับ';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'การวินิจฉัยอุปกรณ์ Omi';

  @override
  String get diagnosticsFailBadge => 'ล้มเหลว';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'เชื่อมต่อใหม่ใน $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '$countวัน';
  }

  @override
  String durationAgo(String duration) {
    return '$durationที่แล้ว';
  }

  @override
  String get sttLanguageFollowsPrimary => 'ใช้ตามภาษาหลักของคุณ';

  @override
  String get creatorPayouts => 'การจ่ายเงินให้ผู้สร้าง';

  @override
  String get sttLanguageOverride => 'กำหนดเอง';

  @override
  String get sttUsePrimaryLanguage => 'ใช้ภาษาหลัก';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'ผู้ให้บริการนี้ไม่รองรับ$language จึงใช้$fallbackแทน';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'ตรวจพบ RAM: $ram GB ขั้นต่ำที่แนะนำ: 4 GB';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'ตรวจพบรุ่น: $model (เก่ากว่า iPhone XS) การจดจำบนอุปกรณ์อาจช้าลง';
  }

  @override
  String get copyLogs => 'คัดลอกบันทึก';

  @override
  String get openProviderDocs => 'เปิดเอกสาร';

  @override
  String get getApiKey => 'รับคีย์ API';

  @override
  String get showApiKey => 'แสดงคีย์ API';

  @override
  String get hideApiKey => 'ซ่อนคีย์ API';

  @override
  String removeVocabularyWord(String word) {
    return 'ลบ $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count คำ',
      one: '1 คำ',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'เหลือการโทรฟรี $remaining จาก $limit ครั้งในเดือนนี้';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'เหลือการโทรฟรี $remaining จาก $limit ครั้งในเดือนนี้ · สูงสุดครั้งละ $minutes นาที';
  }

  @override
  String get appCreators => 'ผู้สร้างแอป';

  @override
  String get homeScreen => 'หน้าจอหลัก';

  @override
  String get phoneCalls => 'การโทร';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'ข้ามเสียงเงียบก่อนการถอดเสียงเพื่อลดค่าใช้จ่าย';

  @override
  String get flashCustomFirmware => 'แฟลชเฟิร์มแวร์กำหนดเอง';

  @override
  String get flashCustomFirmwareDescription => 'แฟลชเฟิร์มแวร์ที่คอมไพล์เอง';

  @override
  String get selectFirmwareZip => 'เลือกไฟล์ ZIP ของเฟิร์มแวร์';

  @override
  String get customFirmwareWarning =>
      'การแฟลชเฟิร์มแวร์กำหนดเองอาจทำให้อุปกรณ์เสียหาย ตรวจสอบให้แน่ใจว่าเป็นเฟิร์มแวร์ Omi ที่ถูกต้อง และอย่าตัดการเชื่อมต่อระหว่างอัปเดต';

  @override
  String get firmwareFlashed => 'แฟลชเฟิร์มแวร์แล้ว';

  @override
  String get deviceWillRestart => 'อุปกรณ์จะรีสตาร์ต';

  @override
  String get exportFailedTryAgain => 'ส่งออกไม่สำเร็จ โปรดลองอีกครั้ง';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'อุปกรณ์: $deviceName';
  }

  @override
  String get keepSubscription => 'คงการสมัครสมาชิกไว้';

  @override
  String get couldNotLoadPage => 'โหลดหน้านี้ไม่ได้ ตรวจสอบการเชื่อมต่อแล้วลองอีกครั้ง';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'ขั้นตอนที่ $current จาก $total';
  }

  @override
  String get sharedTasksLinkExpired => 'ไม่พบงานที่แชร์เหล่านี้ หรือลิงก์หมดอายุแล้ว';

  @override
  String get sharedTasksUnknownSender => 'บางคน';

  @override
  String get allow => 'อนุญาต';

  @override
  String get permissionAllowed => 'อนุญาตแล้ว';

  @override
  String get permissionBlockedHint => 'ปิดอยู่ในการตั้งค่า อนุญาตในการตั้งค่าเพื่อใช้งาน';

  @override
  String get useDifferentAccount => 'ใช้บัญชีอื่น';

  @override
  String onboardingStepOf(int current, int total) {
    return 'ขั้นตอนที่ $current จาก $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'เปิด Omi ไว้สักสองสามวัน บทสนทนา ความทรงจำ และสิ่งที่ต้องทำจะเริ่มมีข้อมูลเพิ่มขึ้น';

  @override
  String get cantFindDeviceHint =>
      'หาอุปกรณ์ไม่เจอใช่ไหม ตรวจสอบว่าเปิดเครื่องอยู่และอยู่ใกล้โทรศัพท์ แล้วสแกนอีกครั้ง';

  @override
  String get scanAgain => 'สแกนอีกครั้ง';

  @override
  String get howToPair => 'วิธีจับคู่';

  @override
  String get contactSupportAction => 'ติดต่อฝ่ายสนับสนุน';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName ออฟไลน์อยู่ กดปุ่มเพื่อปลุก แล้วลองอีกครั้ง';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'แบตเตอรี่ $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'อัปเดตเฟิร์มแวร์ OmiGlass';

  @override
  String get deviceConnecting => 'กำลังเชื่อมต่อ…';

  @override
  String get recordOptionsTip => 'เคล็ดลับ: แตะลูกศรบนปุ่มบันทึกเพื่อบันทึกการโทร';

  @override
  String get firmwareUpdateFailedTitle => 'อัปเดตไม่สำเร็จ';

  @override
  String get firmwareUpdateFailedMessage =>
      'การอัปเดตไม่เสร็จสมบูรณ์ อุปกรณ์ของคุณยังใช้เฟิร์มแวร์เดิมและใช้งานได้อย่างปลอดภัย ชาร์จไว้และวางใกล้โทรศัพท์ แล้วลองอีกครั้ง';

  @override
  String get firmwareDownloadFailedMessage =>
      'ดาวน์โหลดอัปเดตไม่ได้ และอุปกรณ์ของคุณไม่มีการเปลี่ยนแปลง ตรวจสอบการเชื่อมต่ออินเทอร์เน็ต แล้วลองอีกครั้ง';

  @override
  String get firmwareBatteryUnavailable =>
      'ยังไม่สามารถดูระดับแบตเตอรี่ได้ กรุณารอสักครู่ แล้วเชื่อมต่อใหม่หากยังเป็นเช่นเดิม';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'แบตเตอรี่อยู่ที่ $level% ชาร์จอุปกรณ์ให้ได้อย่างน้อย 30% ก่อนอัปเดต';
  }

  @override
  String get startUpdate => 'เริ่มอัปเดต';

  @override
  String get otaNotSupported => 'เฟิร์มแวร์นี้อัปเดตผ่าน Wi-Fi ไม่ได้';

  @override
  String otaConnectFailed(String deviceName) {
    return 'เชื่อมต่อกับ $deviceName ไม่ได้ เปิดเครื่องไว้และวางไว้ใกล้ๆ แล้วลองอีกครั้ง';
  }

  @override
  String get otaUpdateUnavailable => 'การอัปเดตนี้ยังไม่พร้อมใช้งานตอนนี้ โปรดลองใหม่ภายหลัง';

  @override
  String get otaStarting => 'กำลังเริ่มอัปเดต…';

  @override
  String get otaStartFailed => 'เริ่มการอัปเดตไม่ได้ ตรวจสอบชื่อและรหัสผ่าน Wi-Fi แล้วลองอีกครั้ง';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName กำลังรีสตาร์ตพร้อมเฟิร์มแวร์ใหม่';
  }

  @override
  String get otaUpdateCancelled => 'ยกเลิกการอัปเดตแล้ว';

  @override
  String get cancelUpdate => 'ยกเลิกการอัปเดต';

  @override
  String get otaKeepNearby => 'ระหว่างอัปเดต ให้เปิดอุปกรณ์ไว้และวางใกล้ๆ และอย่าปิดแอป';

  @override
  String get otaWifiConnecting => 'กำลังเชื่อมต่อ Wi-Fi…';

  @override
  String get otaWifiConnected => 'เชื่อมต่อ Wi-Fi แล้ว';

  @override
  String get otaWifiFailed => 'เชื่อมต่อ Wi-Fi ไม่ได้ ตรวจสอบชื่อเครือข่ายและรหัสผ่าน';

  @override
  String get otaDownloadFailed => 'ดาวน์โหลดเฟิร์มแวร์ไม่สำเร็จ ตรวจสอบการเชื่อมต่อ Wi-Fi แล้วลองอีกครั้ง';

  @override
  String get otaInstallFailed => 'ติดตั้งไม่สำเร็จ อุปกรณ์ของคุณยังใช้เฟิร์มแวร์เดิม';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName อัปเดตแล้วและจะรีสตาร์ตเอง';
  }

  @override
  String get showPassword => 'แสดงรหัสผ่าน';

  @override
  String get hidePassword => 'ซ่อนรหัสผ่าน';

  @override
  String get appNotFoundOrRemoved => 'แอปนี้ไม่พร้อมใช้งานอีกต่อไป';

  @override
  String get startupFailedTitle => 'Omi ไม่สามารถเริ่มทำงานได้';

  @override
  String get startupFailedMessage =>
      'เกิดข้อผิดพลาดขณะที่ Omi กำลังเริ่มทำงาน โปรดตรวจสอบการเชื่อมต่อของคุณ แล้วลองอีกครั้ง';

  @override
  String get startupFailedConfigMessage =>
      'Omi รุ่นนี้มีปัญหาด้านการกำหนดค่า ไม่ใช่ปัญหาที่อุปกรณ์ของคุณ โปรดติดต่อฝ่ายสนับสนุนและแนบรายละเอียดด้านล่างนี้';

  @override
  String get discardRecordingTitle => 'ละทิ้งการบันทึก?';

  @override
  String get discardRecordingMessage => 'ตัวอย่างเสียงของคุณยังไม่ได้บันทึก หากคุณออกตอนนี้ ตัวอย่างจะถูกละทิ้ง';

  @override
  String get keepRecording => 'บันทึกต่อ';

  @override
  String get view => 'ดู';

  @override
  String appDataAccessTitle(String appName) {
    return 'อนุญาตให้ $appName เข้าถึงหรือไม่';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName จะได้รับบทสนทนา ความทรงจำ และการบันทึกของคุณบนเซิร์ฟเวอร์ของผู้พัฒนา Omi ไม่รับผิดชอบต่อวิธีที่ข้อมูลนั้นถูกใช้ที่นั่น';
  }

  @override
  String appDisabledNamed(String appName) {
    return 'ปิดใช้ $appName แล้ว';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count คะแนน',
      one: '1 คะแนน',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'ภาพหน้าจอ $index จาก $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'แชตกับ $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'การตั้งค่า $appName';
  }

  @override
  String get appOptions => 'ตัวเลือกแอป';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'คุณจะยังใช้งานได้จนถึงสิ้นรอบการเรียกเก็บเงินปัจจุบัน';

  @override
  String get chatSendMessage => 'ส่งข้อความ';

  @override
  String get chatAddAttachment => 'เพิ่มไฟล์แนบ';

  @override
  String get removeAttachment => 'นำไฟล์แนบออก';

  @override
  String get chatRemoveSelectedText => 'นำข้อความที่อ้างอิงออก';

  @override
  String get chatOfflineHint => 'คุณออฟไลน์อยู่ เชื่อมต่อใหม่เพื่อส่งข้อความ';

  @override
  String get chatReplyFailed => 'Omi ตอบกลับไม่ได้ ตรวจสอบการเชื่อมต่อแล้วลองอีกครั้ง';

  @override
  String disableAppNamed(String appName) {
    return 'ปิดใช้ $appName';
  }

  @override
  String get whatWentWrong => 'เกิดอะไรผิดพลาด';

  @override
  String get selectAReason => 'เลือกเหตุผล';

  @override
  String get submit => 'ส่ง';

  @override
  String get feedbackReasonTooVerbose => 'ยืดยาวเกินไป';

  @override
  String get feedbackReasonIncorrect => 'ไม่ถูกต้องหรือแต่งขึ้น';

  @override
  String get feedbackReasonNotHelpful => 'ไม่มีประโยชน์หรือไม่เกี่ยวข้อง';

  @override
  String get feedbackReasonIgnoredInstructions => 'ไม่ทำตามคำสั่ง';

  @override
  String get additionalFeedbackOptional => 'ความคิดเห็นเพิ่มเติม (ไม่บังคับ)';

  @override
  String get helpful => 'มีประโยชน์';

  @override
  String daySummaryForDate(String date) {
    return 'สรุปประจำวัน · $date';
  }

  @override
  String get chatStarterYesterday => 'เมื่อวานฉันทำอะไรบ้าง';

  @override
  String get chatStarterDoDifferently => 'วันนี้ฉันทำอะไรต่างออกไปได้บ้าง';

  @override
  String get chatStarterTeachMe => 'สอนอะไรใหม่ๆ ให้ฉันหน่อยได้ไหม';

  @override
  String get thinking => 'กำลังคิด';

  @override
  String get couldNotLoadWhatsNew => 'โหลดสิ่งใหม่ไม่ได้';

  @override
  String get githubRepositoryUrl => 'URL ที่เก็บ GitHub';

  @override
  String get githubRepositoryUrlHint => 'ลิงก์ไปยังที่เก็บซอร์สโค้ดของแอป';

  @override
  String get triggerEvents => 'เหตุการณ์ทริกเกอร์';

  @override
  String get noAppsInCategoryYet => 'ยังไม่มีแอปในหมวดหมู่นี้';

  @override
  String get scopes => 'ขอบเขต';

  @override
  String get aiAppGeneratorBannerTitle => 'สร้างแอปด้วย AI ในแตะเดียว';

  @override
  String get refreshManifest => 'รีเฟรชไฟล์ manifest';

  @override
  String versionLabel(String version) {
    return 'เวอร์ชัน $version';
  }

  @override
  String appUsersCount(int count) {
    return 'ผู้ใช้ $count+ คน';
  }

  @override
  String get discovery => 'การค้นพบ';

  @override
  String get chatBlockShowMore => 'แสดงเพิ่มเติม';

  @override
  String get chatBlockShowLess => 'แสดงน้อยลง';

  @override
  String get triggerEvent => 'เหตุการณ์ทริกเกอร์';

  @override
  String get webhookUrl => 'URL ของ Webhook';

  @override
  String get appHomeUrl => 'URL หน้าแรกของแอป';

  @override
  String get authUrl => 'URL สำหรับยืนยันตัวตน';

  @override
  String get setupCompletedUrl => 'URL เมื่อตั้งค่าเสร็จ';

  @override
  String get chatToolsManifestUrl => 'URL แมนิเฟสต์เครื่องมือแชท';

  @override
  String get invalidWebhookUrlError => 'โปรดป้อน URL ของ Webhook ที่ถูกต้อง';

  @override
  String get githubRepositoryUrlRequired => 'ต้องระบุ URL ของที่เก็บ GitHub';

  @override
  String get removeScreenshot => 'ลบภาพหน้าจอ';

  @override
  String get addScreenshot => 'เพิ่มภาพหน้าจอ';

  @override
  String get aiGenRegenerateIcon => 'สร้างไอคอนใหม่';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count แอป',
      one: '1 แอป',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'สร้างคำอธิบาย';

  @override
  String get selectImageFileTitle => 'เลือกไฟล์รูปภาพ';

  @override
  String get selectThumbnailImageTitle => 'เลือกภาพขนาดย่อ';

  @override
  String get appIdNotFoundError => 'ไม่พบ ID แอป';

  @override
  String get manifestRefreshedSuccess => 'รีเฟรชไฟล์ manifest สำเร็จ';

  @override
  String get manifestRefreshFailed => 'รีเฟรชไฟล์ manifest ไม่สำเร็จ';

  @override
  String get captureRecordingsSheetTitle => 'การบันทึกของบทสนทนานี้';

  @override
  String get captureRecordingSeparate => 'แยก…';

  @override
  String get captureRecordingSeparateTitle => 'แยกการบันทึกนี้ไหม?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording จะแสดงเป็นบทสนทนาแยก และจะไม่ถูกจัดกลุ่มกับเหตุการณ์นี้อีก';
  }

  @override
  String get captureRecordingSeparateConfirm => 'แยก';

  @override
  String get captureRecordingSeparateFailed => 'แยกไม่สำเร็จ ลองอีกครั้ง';

  @override
  String get captureRecordingOpenFailed => 'เปิดการบันทึกนี้ไม่ได้';

  @override
  String get captureRecordingViewing => 'คุณกำลังดูการบันทึกนี้';

  @override
  String captureRecordedBy(String devices) {
    return 'บันทึกโดย $devices';
  }

  @override
  String get captureSourceDesktop => 'เดสก์ท็อป';

  @override
  String get renameConversation => 'เปลี่ยนชื่อ';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count การบันทึก',
      one: '1 การบันทึก',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'จี้';

  @override
  String get conversationDeveloperTools => 'เครื่องมือนักพัฒนาในบทสนทนา';

  @override
  String get conversationDeveloperToolsDescription => 'แสดง คัดลอก ID บทสนทนา และ ทดสอบพรอมต์ ในเมนูของบทสนทนา';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$countคน',
      many: '$countคน',
      few: '$countคน',
      one: '1คน',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'การบันทึกและการถอดเสียง';

  @override
  String get notificationsAndDisplay => 'การแจ้งเตือนและการแสดงผล';

  @override
  String get helpAndAbout => 'ความช่วยเหลือและเกี่ยวกับ';

  @override
  String get speakerTagPromptTitle => 'ช่วย Omi จดจำเสียง';

  @override
  String get speakerTagPromptIsThisYou => 'นี่เป็นคุณหรือเปล่า?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'นี่คือ $name ใช่ไหม?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'นี่คือใคร?';

  @override
  String get speakerTagPromptThatsMe => 'นี่คือฉัน';

  @override
  String get speakerTagPromptNotMe => 'ไม่ใช่ฉัน';

  @override
  String get speakerTagPromptSomeoneNew => 'คนใหม่';

  @override
  String get speakerTagPromptDontKnow => 'คนที่ฉันไม่รู้จัก';

  @override
  String get speakerTagPromptNotSure => 'ไม่แน่ใจ';

  @override
  String get speakerTagPromptPlayClip => 'เล่นคลิป';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'จดจำเสียงของคนที่คุณตั้งชื่อ';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi จะเก็บตัวอย่างเสียงสั้นๆ ไว้เพื่อจดจำพวกเขาได้ในครั้งถัดไป คุณเปลี่ยนการตั้งค่านี้ได้ทุกเมื่อในการตั้งค่า';

  @override
  String get speakerTagPromptThanks => 'ขอบคุณ! Omi จะจดจำเสียงได้ดีขึ้น';

  @override
  String get speakerTagPromptNameHint => 'ชื่อของเขา';

  @override
  String get speakerTagPromptClipUnavailable => 'ไม่สามารถเล่นคลิปนี้ได้';

  @override
  String get speakerTagPromptAnswerFailed => 'บันทึกไม่สำเร็จ โปรดลองอีกครั้ง';

  @override
  String get voiceSettingsAskToTag => 'ขอให้ฉันระบุเสียง';

  @override
  String get voiceSettingsAskToTagSubtitle => 'บางครั้ง Omi จะถามว่าใครพูดอยู่ในบทสนทนาล่าสุดของคุณ';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'เมื่อคุณตั้งชื่อให้ใครสักคน Omi จะเก็บตัวอย่างเสียงสั้นๆ ไว้เพื่อจดจำเขาได้ในครั้งถัดไป';

  @override
  String get leaveBlank => 'เว้นว่างไว้';

  @override
  String get mcpOAuthSetup =>
      'บน claude.ai ให้เพิ่มคอนเนคเตอร์แบบกำหนดเองและวาง URL ของเซิร์ฟเวอร์ หาก Claude ขอ OAuth Client ID ขั้นสูง ให้ใช้ค่าด้านล่างและเว้นความลับไว้ — อย่าใช้คีย์ MCP API ของคุณเป็นความลับ OAuth เด็ดขาด';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'เพิ่มไปยัง ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'บน Claude Desktop → Settings → Connectors ให้เพิ่มคอนเนคเตอร์แบบกำหนดเองและวาง URL ของเซิร์ฟเวอร์ หาก Claude ขอ OAuth Client ID ขั้นสูง ให้ใช้ค่าด้านล่างและเว้นความลับไว้ — อย่าใช้คีย์ MCP API ของคุณเป็นความลับ OAuth เด็ดขาด';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'การถอดเสียงไม่พร้อมใช้งาน การบันทึกยังดำเนินต่อในอุปกรณ์และจะประมวลผลในภายหลัง';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'การถอดเสียงที่รออยู่ $pending/$total';
  }

  @override
  String get captureSourceCall => 'การโทร';

  @override
  String get captureSourcePhoneMic => 'ไมค์โทรศัพท์';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'บันทึกต่อ';

  @override
  String get finish => 'เสร็จสิ้น';

  @override
  String get pendantPausedResumesWhenYouFinish => 'จี้หยุดชั่วคราว · จะทำงานต่อเมื่อคุณเสร็จ';

  @override
  String get pendantIsListeningTitle => 'จี้ของคุณกำลังฟังอยู่';

  @override
  String get oneSourceAtATime => 'Omi บันทึกได้ครั้งละหนึ่งแหล่งเท่านั้น';

  @override
  String get recordWithPhoneInstead => 'บันทึกด้วยโทรศัพท์แทน';

  @override
  String get pendantPausesUntilYouFinish => 'จี้จะหยุดชั่วคราวจนกว่าคุณจะเสร็จ';

  @override
  String get pendantPausesDuringCall => 'จี้จะหยุดชั่วคราวระหว่างการโทร';

  @override
  String get keepUsingPendant => 'ใช้จี้ต่อ';

  @override
  String get recordWith => 'บันทึกด้วย';

  @override
  String get moreWaysToRecord => 'วิธีบันทึกเพิ่มเติม';

  @override
  String get openCall => 'เปิดการโทร';

  @override
  String get captureRecoveryBannerTitle => 'Omi ไม่ส่งเสียง';

  @override
  String get phoneRecordingBlockedByPendantBatch => 'หยุด Transcribe Later บนจี้ของคุณก่อนบันทึกด้วยโทรศัพท์';

  @override
  String get captureNotTranscribing => 'ไม่ได้ถอดความ';

  @override
  String get captureAudioSavedTranscribesLater => 'บันทึกเสียงแล้ว จะถอดความภายหลัง';

  @override
  String get captureBannerTryReconnect => 'ลองเชื่อมต่อใหม่';

  @override
  String get captureBannerRetrySync => 'ลองซิงค์อีกครั้ง';

  @override
  String get captureWedgeBleExplanation =>
      'การเชื่อมต่อบลูทูธกับ Omi ของคุณหยุดชะงัก จึงทำให้เสียงไม่ถึงแอป Omi ยังคงบันทึกบนอุปกรณ์ต่อไปและจะซิงก์เมื่อการเชื่อมต่อกลับมา การลองใหม่จะเชื่อมต่อให้อีกครั้ง หากยังล้มเหลวอยู่ให้ตรวจสอบอุปกรณ์ของคุณใน การตั้งค่า > อุปกรณ์';

  @override
  String get captureConnecting => 'กำลังเชื่อมต่อ…';

  @override
  String get captureNoAudioDetail => 'พลอยห้อยเชื่อมต่ออยู่ แต่ไม่มีเสียงใดถึงโทรศัพท์ของคุณ';

  @override
  String get captureIngressNeedsReconnect => 'เสียงไม่ถึงแอป — เชื่อมต่อ Omi ของคุณใหม่';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'แอปไม่สามารถรับเสียงจากอุปกรณ์ Omi ได้อีกต่อไปและไม่สามารถกู้คืนการเชื่อมต่อโดยอัตโนมัติ ให้ยกเลิกการเชื่อมต่อและเชื่อมต่ออุปกรณ์ใหม่ — จากการตั้งค่าอุปกรณ์หรือปิดแล้วเปิดใหม่ เสียงที่บันทึกไว้ในอุปกรณ์จะซิงก์ในภายหลัง';

  @override
  String get captureStillRecording => 'ยังบันทึกอยู่';

  @override
  String get captureMicInUseElsewhere => 'แอปอื่นกำลังใช้ไมค์';

  @override
  String get captureMicInterruptedDetail =>
      'มีสายโทรเข้าหรือแอปอื่นใช้ไมโครโฟนอยู่ Omi จึงยังไม่ได้ยินในตอนนี้ Omi จะกลับมาทำงานเองเมื่อไมโครโฟนว่าง ทุกอย่างที่บันทึกไว้ก่อนหน้านี้ปลอดภัย';

  @override
  String get captureCustomSttUnreachableDetail =>
      'ไม่สามารถเชื่อมต่อบริการแปลงเสียงเป็นข้อความที่คุณกำหนดเองได้ Omi จะเก็บเสียงไว้ในโทรศัพท์เครื่องนี้และส่งเมื่อบริการกลับมา ไม่มีอะไรสูญหาย';

  @override
  String get captureStarting => 'กำลังเริ่ม…';

  @override
  String get capturePhoneStorageFull => 'พื้นที่โทรศัพท์เต็ม';

  @override
  String get captureStorageAlmostFull => 'พื้นที่ใกล้เต็ม';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name และคนอื่นๆ';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'ฟังคำตอบของ Omi';

  @override
  String get deviceOnboardingVoiceReplySample => 'รับทราบ การประชุมครั้งถัดไปของคุณจะเริ่มในอีกยี่สิบนาที';

  @override
  String get deviceOnboardingAllSetTitle => 'พร้อมใช้งานแล้ว';

  @override
  String get deviceOnboardingAllSetSubtitle => 'แตะแถวเพื่อตรวจสอบหรือเปลี่ยนแปลง';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'เมื่อคุณถามด้วยปุ่ม Omi จะสามารถอ่านออกเสียงคำตอบได้';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'ฟังคำตอบสุดท้ายของคุณ';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'กำลังเล่นคำตอบสุดท้ายของคุณ...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'ผ่าน $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'ผ่านลำโพงโทรศัพท์';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'ผ่านเอาต์พุตเสียงปัจจุบัน';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'คำตอบยังคงอยู่บนหน้าจอ ไม่มีอะไรจะพูด';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'ส่วนตัว. พูดผ่าน AirPods, Bluetooth หรือหูฟังแบบมีสายเท่านั้น';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription => 'ใช้ลำโพงโทรศัพท์เมื่อไม่ได้เชื่อมต่อหูฟัง';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omiจะนิ่งเงียบ คำตอบยังคงปรากฏในแอป';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device เชื่อมต่อแล้ว Omi จะพูดที่นี่';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'ไม่มีหูฟังเชื่อมต่ออยู่ Omi จะเงียบจนกว่าคุณจะเชื่อมต่อบางส่วน';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'เล่นผ่าน $device';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'เล่นเสียงดังผ่านลำโพงโทรศัพท์';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'คุณสามารถเปลี่ยนได้ตลอดเวลาใน $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'เล่นทัวร์นี้ซ้ำได้ทุกเมื่อใน $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'หูฟัง';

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
  String get usageMinutes => 'นาที';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'งาน';

  @override
  String get usageMonth => 'เดือนนี้';

  @override
  String get usageYear => 'ปีนี้';

  @override
  String get usageAll => 'ตลอดเวลา';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'รูปลักษณ์';

  @override
  String get appearanceSystem => 'ระบบ';

  @override
  String get appearanceLight => 'สว่าง';

  @override
  String get appearanceDark => 'มืด';

  @override
  String get chatDiscardRecording => 'ละทิ้ง';

  @override
  String get voiceQuestionNoSpeech => 'ฟังไม่ชัด — ลองอีกครั้ง';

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
  String get searchPeople => 'ค้นหาบุคคล';

  @override
  String addQueryAsNewPerson(String query) {
    return 'เพิ่ม \"$query\" เป็นบุคคลใหม่';
  }

  @override
  String showAllPeople(int count) {
    return 'แสดงทั้งหมด $count คน';
  }

  @override
  String chatGreeting(String name) {
    return 'สวัสดี $name ถามอะไรก็ได้';
  }

  @override
  String get activity => 'กิจกรรม';

  @override
  String get places => 'สถานที่';

  @override
  String get recaps => 'สรุป';

  @override
  String get recent => 'ล่าสุด';

  @override
  String get searchPartialFailure => 'โหลดผลลัพธ์บางส่วนไม่ได้';

  @override
  String get peopleSearchPlaceholder => 'ค้นหาบุคคล';

  @override
  String get peopleNotHeardYet => 'ยังไม่เคยได้ยิน';

  @override
  String get peopleRecent => 'ล่าสุด';

  @override
  String get deletePeopleMessage =>
      'การดำเนินการนี้จะลบตัวอย่างเสียงของบุคคลนั้นและย้อนกลับไม่ได้ คำพูดในบทสนทนาที่ผ่านมาจะกลายเป็นผู้พูดที่ไม่มีชื่อ';

  @override
  String get personTalkTime => 'เวลาที่พูด';

  @override
  String get personLastHeard => 'ได้ยินล่าสุด';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ลบ $count คนหรือไม่?',
      one: 'ลบ 1 คนหรือไม่?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'ต้องการเสียง';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count คน',
      one: '1 คน',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'ไม่พบบุคคลที่ตรงกัน';

  @override
  String get deselectAll => 'ยกเลิกการเลือกทั้งหมด';

  @override
  String get voiceRecognitionSettings => 'การจดจำเสียง';

  @override
  String get greetingMorning => 'สวัสดีตอนเช้า';

  @override
  String get greetingAfternoon => 'สวัสดีตอนบ่าย';

  @override
  String get greetingEvening => 'สวัสดีตอนเย็น';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting คุณ$name';
  }

  @override
  String get whatDoYouWantToKnow => 'อยากรู้อะไร';

  @override
  String get askSuggestDecide => 'วันนี้ฉันตัดสินใจอะไรบ้าง';

  @override
  String get askSuggestOwe => 'ฉันยังค้างอะไรใครอยู่บ้าง';

  @override
  String get askSuggestNotice => 'Omi สังเกตเห็นอะไร';

  @override
  String get pastChats => 'แชตที่ผ่านมา';

  @override
  String get newChat => 'แชตใหม่';

  @override
  String get startFresh => 'เริ่มใหม่';

  @override
  String get noPastChats => 'แชตของคุณกับ Omi จะแสดงที่นี่';

  @override
  String get deleteChatQuestion => 'ลบแชตนี้ไหม';

  @override
  String get deleteChatMessage => 'แชตนี้จะหายไปจากแชตที่ผ่านมาถาวร';

  @override
  String get deleteChat => 'ลบแชต';

  @override
  String get appsAskWith => 'ถาม Omi ด้วย';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'วันนี้มี $count บทสนทนา',
      one: 'วันนี้มี 1 บทสนทนา',
      zero: 'วันนี้ยังไม่มีบทสนทนา',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'สิ่งที่อยู่บนหน้าจอ';

  @override
  String get meetingScreenshotFallbackCaption => 'ภาพหน้าจอจากการประชุมนี้';

  @override
  String get deleteMeetingScreenshotTitle => 'ลบภาพหน้าจอหรือไม่';

  @override
  String get deleteMeetingScreenshotMessage =>
      'การดำเนินการนี้จะลบภาพหน้าจอออกจากบันทึกของการประชุมนี้ และไม่สามารถเลิกทำได้';

  @override
  String get conversationSummaryFailed => 'สร้างสรุปไม่สำเร็จ';

  @override
  String get reconnectionsRecent => 'การเชื่อมต่อใหม่ (7 วันที่ผ่านมา)';

  @override
  String get failedConnections => 'การเชื่อมต่อที่ล้มเหลว';

  @override
  String get failedConnectionsRecent => 'การเชื่อมต่อที่ล้มเหลว (7 วันที่ผ่านมา)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count ตั้งแต่จับคู่';
  }

  @override
  String get peopleFilterLowConfidence => 'ความมั่นใจต่ำ';

  @override
  String get peopleFilterPinned => 'ปักหมุดแล้ว';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ปักหมุด $count คน',
      one: 'ปักหมุด 1 คน',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'ยืนยันแล้ว';

  @override
  String get confidenceLikely => 'น่าจะใช่';

  @override
  String get confidenceUnverified => 'ยังไม่ยืนยัน';

  @override
  String confidenceMeterLabel(String level) {
    return 'ความมั่นใจ: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'คุณระบุชื่อ $count ครั้ง',
      one: 'คุณระบุชื่อ 1 ครั้ง',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'เลือกในคำแนะนำ $count รายการ',
      one: 'เลือกในคำแนะนำ 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'คุณยืนยันป้ายกำกับอัตโนมัติ $count รายการ',
      one: 'คุณยืนยันป้ายกำกับอัตโนมัติ 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'ระบุอัตโนมัติ ยังไม่ได้ยืนยัน';

  @override
  String get confidenceReasonNeverConfirmed => 'ยังไม่เคยยืนยัน';

  @override
  String get confidenceReasonCorrected => 'คุณแก้ไขการจับคู่แล้ว';

  @override
  String get confidenceReasonVoiceReady => 'บันทึกเสียงแล้ว';

  @override
  String get confidenceReasonNeedsVoice => 'ยังไม่มีตัวอย่างเสียง';

  @override
  String get confidenceReasonNotHeard => 'ยังไม่เคยได้ยิน';

  @override
  String get confidenceSheetTitle => 'ความมั่นใจ';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi จำเสียงของ $name ได้ และคุณยืนยันแล้ว';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'โดยทั่วไป Omi จำเสียงของ $name ได้ แต่คุณยืนยันเพียงไม่กี่ครั้ง';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'คุณยังไม่ได้ติดป้ายกำกับหรือยืนยัน $name Omi จึงยังไม่แน่ใจว่าจำเสียงของคนนั้นได้';
  }

  @override
  String get confidenceEvidenceHeader => 'หลักฐาน';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'คุณระบุชื่อใน $count บทสนทนา',
      one: 'คุณระบุชื่อใน 1 บทสนทนา',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ตอบใช่ใน $count คำแนะนำ',
      one: 'ตอบใช่ใน 1 คำแนะนำ',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'เลือกในคำแนะนำ $count รายการ',
      one: 'เลือกในคำแนะนำ 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ยืนยันป้ายกำกับอัตโนมัติ $count รายการ',
      one: 'ยืนยันป้ายกำกับอัตโนมัติ 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'คุณเปลี่ยนป้ายกำกับอัตโนมัติ $count รายการเป็นคนอื่น',
      one: 'คุณเปลี่ยนป้ายกำกับอัตโนมัติ 1 รายการเป็นคนอื่น',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ป้ายกำกับอัตโนมัติ $count รายการที่ยังไม่ได้ยืนยัน',
      one: 'ป้ายกำกับอัตโนมัติ 1 รายการที่ยังไม่ได้ยืนยัน',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'ตัวอย่างเสียงพร้อมแล้ว';

  @override
  String get evidenceNoVoice => 'ยังไม่มีตัวอย่างเสียง';

  @override
  String get evidenceNotHeard => 'ยังไม่เคยได้ยินในบทสนทนาใด';

  @override
  String get evidenceNothing => 'คุณยังไม่ได้ระบุชื่อหรือยืนยัน';

  @override
  String get effectCountsALot => 'ช่วยได้มาก';

  @override
  String get effectCounts => 'ช่วยได้';

  @override
  String get effectCountsALittle => 'ช่วยได้เล็กน้อย';

  @override
  String get effectBarelyCounts => 'แทบไม่ช่วย';

  @override
  String get effectCountsAgainst => 'ส่งผลเสีย';

  @override
  String get effectNeeded => 'จำเป็นสำหรับระดับยืนยันแล้ว';

  @override
  String get confidenceToReachConfirmed => 'เพื่อให้ถึงระดับยืนยันแล้ว';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi ต้องมีตัวอย่างเสียงของ $name ด้วย ระบุชื่อขณะเปิด “จดจำเสียง” ไว้';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name ยืนยันแล้ว คุณไม่ต้องทำอะไรเพิ่มเติม';
  }

  @override
  String get confidenceFootnote =>
      'ป้ายกำกับและการยืนยันจากคุณมีน้ำหนักมากที่สุด ป้ายกำกับอัตโนมัติจะมีน้ำหนักน้อยจนกว่าคุณจะยืนยัน';

  @override
  String get personWhyConfidence => 'ทำไม?';

  @override
  String pinPersonTitle(String name) {
    return 'ปักหมุด $name';
  }

  @override
  String get pinAction => 'ปักหมุด';

  @override
  String get unpinAction => 'เลิกปักหมุด';

  @override
  String personPinnedToast(String name) {
    return 'ปักหมุด $name แล้ว';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'เลิกปักหมุด $name แล้ว';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'ทำไมถึงเป็น $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'ลบ $name ไหม';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name ถูกปักหมุดอยู่ ตัวอย่างเสียงจะถูกลบ Omi จะไม่จำเสียงนี้อีก และทรานสคริปต์เก่าจะแสดงเป็นผู้พูดไม่ระบุชื่อ การกระทำนี้ย้อนกลับไม่ได้';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'ลบ $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count คนที่ Omi ไม่แน่ใจ',
      one: '1 คนที่ Omi ไม่แน่ใจ',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'ส่วนใหญ่เป็นชื่อที่ฟังผิด ตรวจดูแล้วลบชื่อที่ไม่ใช่ของจริงออก';

  @override
  String get reviewAction => 'ตรวจดู';

  @override
  String get cleanUpTitle => 'ล้างรายการ';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi ไม่แน่ใจเกี่ยวกับ $count คนนี้ ส่วนใหญ่เป็นชื่อที่ฟังผิดจากทรานสคริปต์ เอาเครื่องหมายถูกออกจากคนที่ต้องการเก็บไว้',
      one: 'Omi ไม่แน่ใจเกี่ยวกับคนนี้ เอาเครื่องหมายถูกออกหากต้องการเก็บไว้',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'คนที่ปักหมุดจะไม่ถูกรวมในการล้างรายการ';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ลบ $count คน',
      one: 'ลบ 1 คน',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ลบ $count คนแล้ว',
      one: 'ลบ 1 คนแล้ว',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'ไม่มีอะไรให้ล้าง';

  @override
  String get cleanUpNothingMessage => 'ตอนนี้ Omi ไม่มีคนที่ไม่แน่ใจ';

  @override
  String get selectAllSkipsPinned => 'เลือกทั้งหมดจะข้ามคนที่ปักหมุด ลบทีละคนได้จากหน้าของคนนั้น';

  @override
  String get pinnedNotSelectable => 'ปักหมุดอยู่ เลือกไม่ได้';

  @override
  String get ignoredVoicesTitle => 'เสียงที่ละเว้น';

  @override
  String get ignoredVoicesSubtitle => 'ทีวี พอดแคสต์ และเสียงอื่นที่คุณระบุว่าไม่ใช่คน';

  @override
  String get ignoredVoicesEmpty => 'ไม่มีเสียงที่ละเว้น';

  @override
  String get restoreAction => 'กู้คืน';

  @override
  String get voiceRestoredToast => 'Omi อาจถามเกี่ยวกับเสียงนี้อีก';

  @override
  String get speakerTagPromptSomeoneElse => 'คนอื่น…';

  @override
  String get speakerTagPromptNotAPerson => 'ไม่ใช่คน';

  @override
  String get speakerTagPromptNotSureAction => 'ไม่แน่ใจ';

  @override
  String get speakerTagPromptThatsMeAction => 'นี่คือฉัน';

  @override
  String get speakerTagPromptClosestVoices => 'เสียงที่ใกล้เคียงที่สุด';

  @override
  String get speakerTagPromptRecentPeople => 'คนที่คุณคุยด้วยล่าสุด';

  @override
  String get voiceMatchClose => 'ใกล้เคียงมาก';

  @override
  String get voiceMatchPossible => 'อาจตรงกัน';

  @override
  String get voiceMatchWeak => 'ตรงกันน้อย';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'การจับคู่เสียง: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'คำตอบของคุณช่วยให้ Omi จำเสียงนี้ได้ในครั้งหน้า';

  @override
  String get speakerTagPromptHintOwner => 'คำตอบของคุณจะระบุเฉพาะส่วนที่เล่นเท่านั้น';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'บันทึกเป็น $name แล้ว';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'บันทึกเป็นคุณแล้ว';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi จะไม่ถามเกี่ยวกับเสียงนี้อีก';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'ระบุเป็น $name แล้ว';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'ระบุเป็นคุณแล้ว';

  @override
  String get speakerTagPromptNotAPersonToast => 'ทำเครื่องหมายว่าไม่ใช่คนแล้ว';

  @override
  String get speakerTagPromptRejectedToast => 'เอาป้ายชื่อออกแล้ว';

  @override
  String get whoIsItTitle => 'ใครกันนะ?';

  @override
  String get newPersonEllipsis => 'บุคคลใหม่…';

  @override
  String addNamedPersonAction(String name) {
    return 'เพิ่ม “$name”';
  }

  @override
  String get everyoneHeader => 'ทุกคน';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'ใช้กับทุกบรรทัดจากผู้พูดคนนี้';

  @override
  String get collapseAction => 'ย่อ';

  @override
  String get speakerTagPromptNotMeAction => 'ไม่ใช่ฉัน';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ติดป้ายชื่อคนนี้ในการสนทนาอีก $count รายการ',
      one: 'ติดป้ายชื่อคนนี้ในการสนทนาอีก 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'เปิด Omi ใน คำสั่งลัด → Siri พูดว่า “$askPhrase” หรือ “$questionPhrase” แล้วพูดคำถามของคุณ';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' คุณยังสามารถพูดว่า “$searchPhrase for what I did today” ได้อีกด้วย';
  }

  @override
  String get updateOmi => 'อัปเดต Omi';

  @override
  String updateVersionReady(String version) {
    return 'เวอร์ชัน $version พร้อมแล้ว';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version พร้อมแล้ว';
  }

  @override
  String get updateAvailableTitle => 'มีอัปเดตใหม่';

  @override
  String get updateAvailableMessage => 'Omi เวอร์ชันใหม่พร้อมแล้ว พร้อมการแก้ไขและการปรับปรุง';

  @override
  String get updateRequiredTitle => 'ต้องอัปเดต';

  @override
  String get updateRequiredMessage => 'Omi เวอร์ชันนี้ไม่รองรับแล้ว อัปเดตเพื่อบันทึกและซิงค์ต่อ';

  @override
  String get exportingAllData => 'กำลังส่งออกข้อมูลของคุณ… โปรดเปิด Omi ค้างไว้ บัญชีขนาดใหญ่อาจใช้เวลาหลายนาที';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ผู้พูด $count คน',
      one: 'ผู้พูด 1 คน',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'ลบสำเนาที่ซิงค์แล้วอัตโนมัติ';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'สำเนาที่ซิงค์แล้วจะถูกลบหลังจาก $days วัน';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'ลบสำเนาในเครื่องหลังซิงค์ $days วัน สำเนาบนคลาวด์จะถูกเก็บไว้';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ติดป้ายชื่อแล้ว $count บรรทัด',
      one: 'ติดป้ายชื่อแล้ว 1 บรรทัด',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'เรียนรู้เสียงแล้ว',
        'pending': 'กำลังเรียนรู้เสียง…',
        'disabled': 'การบันทึกเสียงปิดอยู่',
        'other': 'ยังไม่ได้เรียนรู้เสียง',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi จะจำเสียงของ $name ได้ในครั้งหน้า',
        'pending': 'ใช้เวลาไม่กี่วินาที',
        'disabled': 'เปิดการบันทึกเสียงในการตั้งค่าเพื่อให้ Omi จำเสียงของ $name ได้',
        'other': 'Omi ต้องการเสียงพูดที่ชัดเจนจาก $name มากขึ้น และจะพยายามต่อไป',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'พบในการสนทนาก่อนหน้า $count รายการ',
      one: 'พบในการสนทนาก่อนหน้า 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'น่าจะเป็น',
        'soundsLike': 'เสียงคล้าย $name',
        'notPerson': 'ไม่ใช่ $name',
        'alsoTitle': 'นี่คือ $name ด้วยหรือไม่',
        'alsoBody': 'Omi พบเสียงเดียวกันในการสนทนาก่อนหน้า',
        'confirmed': 'คุณยืนยันป้ายชื่อนี้แล้ว',
        'other': 'ตรวจสอบ',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration ของเสียงนี้';
  }

  @override
  String get findDeviceNoneTitle => 'ไม่พบ Omi ของคุณ';

  @override
  String get findDeviceNoneMessage => 'เปิดเครื่องแล้วถือไว้ใกล้โทรศัพท์ของคุณ';

  @override
  String get startupFailedDetails => 'รายละเอียด';

  @override
  String get couldNotLoadApiKeys => 'โหลดคีย์ API ไม่ได้';

  @override
  String get speakerTagPromptNoAction => 'ไม่…';

  @override
  String get diagnosticsRightNow => 'ขณะนี้';

  @override
  String get diagnosticsLast7Days => '7 วันที่ผ่านมา';

  @override
  String get diagnosticsConnectedFor => 'เชื่อมต่อมาแล้ว';

  @override
  String get diagnosticsVerdictReconnects => 'เชื่อมต่อใหม่ได้เอง';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'หลุดสั้น ๆ กลับมาภายในประมาณ $duration ทุกครั้ง';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'ไม่มีการหลุดในสัปดาห์นี้';

  @override
  String get diagnosticsVerdictTrouble => 'มีปัญหาในการเชื่อมต่อ';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'การเชื่อมต่อที่ล้มเหลวใน 24 ชั่วโมงที่ผ่านมา: $count';
  }

  @override
  String get diagnosticsDrops => 'การหลุด';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'ประมาณ $count ครั้งต่อชั่วโมง';
  }

  @override
  String get diagnosticsLongestGap => 'ช่วงหลุดนานที่สุด';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'ตั้งแต่จับคู่: เชื่อมต่อใหม่ $drops ครั้ง เชื่อมต่อล้มเหลว $failed ครั้ง';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return '$duration ล่าสุด';
  }

  @override
  String get chatReplyOffline => 'ไม่สามารถเชื่อมต่อได้ โปรดตรวจสอบการเชื่อมต่อแล้วลองอีกครั้ง';

  @override
  String get chatReplyServerError => 'เกิดข้อผิดพลาดจากฝั่งเรา โปรดลองอีกครั้ง';

  @override
  String get chatReplyTimeout => 'คำตอบใช้เวลานานเกินไป โปรดลองอีกครั้ง';

  @override
  String get chatReplyNotSignedIn => 'คุณยังไม่ได้เข้าสู่ระบบ เข้าสู่ระบบแล้วลองอีกครั้ง';

  @override
  String get chatAppsLoadFailed => 'ไม่สามารถโหลดแอปแชทได้ โปรดลองอีกครั้ง';

  @override
  String get assistantVoiceSettingsTitle => 'เสียง';

  @override
  String get assistantVoice => 'เสียงผู้ช่วย';

  @override
  String get voiceSharedAcrossDevices => 'เสียงที่คุณเลือกจะใช้ร่วมกันทั้งบนมือถือและเดสก์ท็อป';

  @override
  String get readChatRepliesAloud => 'อ่านคำตอบแชทออกเสียง';

  @override
  String get readChatRepliesAloudDescription => 'พูดเฉพาะเมื่อการตอบกลับด้วยเสียงอนุญาตเท่านั้น';

  @override
  String get voicePreviewSample => 'สวัสดี ฉันคือ Omi นี่คือเสียงของฉัน';

  @override
  String get peopleStatsIncomplete => 'จำนวนอาจไม่ครบถ้วน';

  @override
  String get previousDay => 'วันก่อนหน้า';

  @override
  String get nextDay => 'วันถัดไป';

  @override
  String noTasksOnDate(Object date) {
    return 'ไม่มีงานในวันที่ $date';
  }

  @override
  String get reprocessingConversationProgress => 'กำลังประมวลผลการสนทนาอีกครั้ง…';

  @override
  String get conversationReprocessed => 'อัปเดตการสนทนาแล้ว';

  @override
  String get loadingTranscript => 'กำลังโหลดถอดความ…';

  @override
  String get transcriptLoadFailed => 'ไม่สามารถโหลดถอดความได้';

  @override
  String get processingConversationProgress => 'กำลังประมวลผลการสนทนา…';

  @override
  String get conversationProcessingFailedMessage => 'ไม่สามารถประมวลผลการสนทนานี้ได้';

  @override
  String get waitForReprocessing => 'รอให้การประมวลผลอีกครั้งเสร็จสิ้น';

  @override
  String get unnamedSpeakerLabel => 'ผู้พูด';

  @override
  String get unresolvedSpeakersNotice => 'ป้ายกำกับผู้พูดอาจไม่ตรงกันระหว่างการบันทึกในการสนทนานี้';

  @override
  String get unresolvedSpeakersTitle => 'เกี่ยวกับป้ายกำกับผู้พูด';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi ไม่สามารถแยกเสียงอื่น ๆ ออกจากกันระหว่างการบันทึก แตะป้ายกำกับผู้พูดเพื่อตั้งชื่อผู้ที่กำลังพูด';

  @override
  String get nameSpeakerTitle => 'ตั้งชื่อผู้พูด';

  @override
  String get playbackPreparingAudio => 'กำลังเตรียมเสียง…';

  @override
  String get playbackBackToCurrent => 'กลับไปที่ปัจจุบัน';

  @override
  String get playbackAudioUnavailable => 'เสียงไม่พร้อมใช้งาน';

  @override
  String get playbackAudioLoadFailed => 'ไม่สามารถโหลดเสียงได้';

  @override
  String get playbackAudioNetworkFailed => 'ตรวจสอบการเชื่อมต่อ';

  @override
  String get dismiss => 'ปิด';

  @override
  String get showOnLockScreen => 'แสดงบนหน้าจอล็อก';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'บัญชีนี้กำลังถูกลบ ลงชื่อเข้าใช้ด้วยบัญชีอื่น หรือรอสักครู่แล้วลองอีกครั้ง';

  @override
  String get onboardingSetupTitle => 'กำลังตั้งค่า Omi ของคุณ';

  @override
  String get onboardingSetupSubtitle => 'ขอเวลา Omi สักครู่เพื่อปรับให้เหมาะกับคุณ';

  @override
  String get onboardingSetupStepWorkspace => 'กำลังเตรียมพื้นที่ทำงานของคุณ';

  @override
  String get onboardingSetupStepLanguage => 'กำลังปรับการถอดเสียงให้เข้ากับภาษาของคุณ';

  @override
  String get onboardingSetupStepMemory => 'กำลังตั้งค่าความจำของคุณ';

  @override
  String get onboardingSetupStepDevices => 'กำลังเชื่อมต่ออุปกรณ์ของคุณ';

  @override
  String get onboardingSetupStepPersonalize => 'กำลังปรับแต่งประสบการณ์ของคุณ';

  @override
  String get onboardingRatingPromptTitle => 'คุณชอบ Omi ไหม?';

  @override
  String get onboardingRatingPromptYes => 'ใช่';

  @override
  String get onboardingRatingPromptNo => 'ไม่';

  @override
  String get partialRecording => 'การบันทึกบางส่วน';

  @override
  String get importTranscriptFiles => 'ไฟล์ถอดเสียง';

  @override
  String get importTranscriptFilesDescription => 'เลือกไฟล์ถอดเสียง SRT, VTT หรือ TXT หรือไฟล์ ZIP ที่รวมไว้';

  @override
  String get importTooManyAttempts => 'มีการนำเข้ามากเกินไปในขณะนี้ โปรดลองอีกครั้งในภายหลัง';

  @override
  String get importFileTooLarge => 'ไฟล์นี้ใหญ่เกินไปที่จะนำเข้า';

  @override
  String get importUnsupportedFileType => 'ไม่สามารถนำเข้าไฟล์ประเภทนี้ได้';

  @override
  String get reviewTitle => 'ตรวจสอบ';

  @override
  String get reviewEntryTitle => 'คำถามสำหรับคุณ';

  @override
  String reviewRemaining(int count) {
    return 'เหลือ $count';
  }

  @override
  String get reviewQuestionSpeaker => 'ใครพูดสิ่งนี้?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'คนเดียวกับ “$name” ใช่ไหม';
  }

  @override
  String get reviewSpellingContext => 'บริบทการสนทนา';

  @override
  String get reviewQuestionSpelling => 'สะกดอย่างไร';

  @override
  String get reviewPlayClip => 'เล่นคลิป';

  @override
  String get reviewStopClip => 'หยุดคลิป';

  @override
  String get reviewOpenDetailsHint => 'เปิดรายละเอียด';

  @override
  String get reviewAnswerMe => 'ฉัน';

  @override
  String get reviewAnswerOther => 'อื่น ๆ';

  @override
  String get reviewAddTask => 'เพิ่มงาน';

  @override
  String get reviewAnswerFailed => 'บันทึกคำตอบของคุณไม่ได้ ลองอีกครั้ง';

  @override
  String reviewAnswersConversations(int count) {
    return 'คำตอบนี้ติดป้ายการสนทนา $count รายการ';
  }

  @override
  String get reviewUnknownSpeaker => 'ผู้พูดที่ไม่รู้จัก';

  @override
  String get reviewNewPersonName => 'ชื่อของเขา';

  @override
  String get reviewSomeoneElse => 'คนอื่น…';

  @override
  String get reviewConfirm => 'ยืนยัน';

  @override
  String reviewConfirmPerson(String name) {
    return 'ยืนยัน $name';
  }

  @override
  String get reviewNotSure => 'ไม่แน่ใจ';

  @override
  String get reviewOpenConversation => 'การสนทนา';

  @override
  String get reviewTaskField => 'งาน';

  @override
  String get reviewDue => 'กำหนดส่ง';

  @override
  String get reviewNoDate => 'ไม่มี';

  @override
  String get reviewProject => 'โปรเจกต์';

  @override
  String get reviewReasonAlreadyDone => 'ทำเสร็จแล้ว';

  @override
  String get reviewReasonNotMine => 'ไม่ใช่ของฉัน';

  @override
  String get reviewReasonNotUseful => 'ไม่มีประโยชน์';

  @override
  String get reviewYesMerge => 'ใช่ รวมเลย';

  @override
  String reviewConversationCount(int count) {
    return 'การสนทนา: $count';
  }

  @override
  String get reviewSpellingCustom => 'พิมพ์เอง';

  @override
  String get reviewLoadFailed => 'โหลดคำถามของคุณไม่ได้';

  @override
  String get reviewCaughtUpTitle => 'ไม่มีอะไรให้ตอบ';

  @override
  String get reviewCaughtUpBody => 'Omi จะถามที่นี่เมื่อต้องการคุณเท่านั้น';

  @override
  String get reviewRecentChanges => 'การเปลี่ยนแปลงล่าสุด';

  @override
  String get reviewChangeAfter => 'หลัง';

  @override
  String get reviewChangeBefore => 'ก่อน';

  @override
  String get reviewChangeRemoved => 'นำออกจากรายการที่ใช้งานอยู่';

  @override
  String get reviewChangesIntro => 'สิ่งที่ Omi เปลี่ยนเองในช่วง 30 วันที่ผ่านมา ย้อนกลับสิ่งที่ดูไม่ถูกต้องได้';

  @override
  String get reviewChangeUndone => 'ย้อนกลับแล้ว Omi จะไม่ทำซ้ำเอง';

  @override
  String get reviewChangeFailed => 'อัปเดตการเปลี่ยนแปลงนี้ไม่ได้ ลองอีกครั้ง';

  @override
  String get reviewChangesLoadFailed => 'โหลดการเปลี่ยนแปลงล่าสุดไม่ได้';

  @override
  String get reviewNoChangesTitle => 'ยังไม่มีการเปลี่ยนแปลง';

  @override
  String get reviewNoChangesBody => 'เมื่อ Omi จัดระเบียบบันทึกของคุณ การเปลี่ยนแปลงจะแสดงที่นี่';

  @override
  String get reviewChangesSectionTerms => 'ชื่อและคำศัพท์';

  @override
  String get reviewChangesSectionTitles => 'ชื่อเรื่องและสรุป';

  @override
  String get reviewChangesSectionOther => 'การเปลี่ยนแปลงอื่นๆ';

  @override
  String get reviewChangeUndoAll => 'เลิกทำทั้งหมด';

  @override
  String get reviewChangeViewConversation => 'ดูบทสนทนา';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'เลิกทำไม่ได้ $failed จาก $total รายการ ลองอีกครั้ง';
  }

  @override
  String get reviewShowMore => 'แสดงเพิ่มเติม';

  @override
  String get entityKeptCurrent => 'Omi ดูแลให้เป็นปัจจุบัน';

  @override
  String get entityNotRight => 'ไม่ถูกต้อง?';

  @override
  String get entityCorrectionTitle => 'อะไรไม่ถูกต้อง?';

  @override
  String get entityCorrectionHint => 'บอก Omi ว่าต้องแก้อะไร';

  @override
  String get entityCorrectionSaved => 'ขอบคุณ Omi จะแก้ไขให้';

  @override
  String get entityCorrectionFailed => 'ส่งการแก้ไขของคุณไม่ได้ ลองอีกครั้ง';

  @override
  String get entityLoadFailed => 'โหลดหน้านี้ไม่ได้';

  @override
  String get entityProject => 'โปรเจกต์';

  @override
  String get entityProjects => 'โปรเจกต์';

  @override
  String get entityDecisions => 'การตัดสินใจ';

  @override
  String get entityOpenTasks => 'งานที่ยังเปิดอยู่';

  @override
  String get entityOpenThreads => 'เรื่องที่ยังค้างอยู่';

  @override
  String entityWaitingOn(String name) {
    return 'รอ $name';
  }

  @override
  String entityDue(String date) {
    return 'กำหนดส่ง $date';
  }

  @override
  String get entityWhatOmiKnows => 'สิ่งที่ Omi รู้';

  @override
  String get entityRecentConversations => 'การสนทนาล่าสุด';

  @override
  String get tasksNoProject => 'ไม่มีโปรเจกต์';

  @override
  String get tasksGroupByProject => 'จัดกลุ่มตามโปรเจกต์';

  @override
  String get tasksGroupByDate => 'จัดกลุ่มตามวันที่';

  @override
  String get dreamReportTitle => 'รายงาน Dream';

  @override
  String get dreamReportLiveBanner =>
      'Dream ใช้การเปลี่ยนแปลงเหล่านี้โดยอัตโนมัติ เลิกทำรายการใดก็ได้ใน การเปลี่ยนแปลงล่าสุด';

  @override
  String get dreamReportRunNow => 'เรียกใช้ตอนนี้';

  @override
  String get dreamReportRunLimit => 'วันนี้ไม่เหลือสิทธิ์เรียกใช้เองแล้ว';

  @override
  String get dreamReportRunInProgress => 'มีรอบที่กำลังทำงานอยู่ ลองอีกครั้งในอีกสักครู่';

  @override
  String get dreamReportRunFailed => 'เรียกใช้ Dream ไม่ได้ ลองอีกครั้ง';

  @override
  String get dreamReportIdle => 'ยังไม่มีอะไรใหม่ให้ตรวจดู';

  @override
  String get dreamReportLoadFailed => 'โหลดรายงาน Dream ไม่ได้';

  @override
  String get dreamReportEmptyTitle => 'ยังไม่มีรอบการทำงาน';

  @override
  String get dreamReportEmptyBody =>
      'Dream จะทำรอบตรวจในเบื้องหลังเมื่อกิจกรรมใหม่สะสมมากพอ หรือทุกครั้งที่คุณแตะ “เรียกใช้เดี๋ยวนี้”';

  @override
  String get dreamReportScheduled => 'ตามกำหนดเวลา';

  @override
  String get dreamReportManual => 'เรียกใช้เอง';

  @override
  String dreamReportFailed(String error) {
    return 'ล้มเหลว ($error)';
  }

  @override
  String get dreamReportTimedOut => 'หยุดเมื่อถึงขีดจำกัดเวลา';

  @override
  String get dreamReportNothingFound => 'ไม่มีอะไรต้องแก้ไข';

  @override
  String get dreamReportWouldFix => 'จะแก้ไข';

  @override
  String get dreamReportFixed => 'แก้ไขแล้ว';

  @override
  String get dreamReportWouldAsk => 'จะถามคุณ';

  @override
  String get dreamReportWouldSuggestTasks => 'จะแนะนำงาน';

  @override
  String get dreamReportLearnedWords => 'คำที่เรียนรู้';

  @override
  String get dreamReportDeletedItem => 'รายการที่ลบแล้ว';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'วันนี้เรียกใช้เองได้อีก $count ครั้ง',
      one: 'วันนี้เรียกใช้เองได้อีก 1 ครั้ง',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: 'แก้ไข $fixes รายการ',
      one: 'แก้ไข 1 รายการ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: 'แนะนำ $asks รายการ',
      one: 'แนะนำ 1 รายการ',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'บันทึกคำตอบสำหรับส่วนนี้แล้ว';

  @override
  String get pinPersonDescription => 'บุคคลที่ปักหมุดจะอยู่บนสุดของรายการบุคคลของคุณ และจะไม่ถูกลบโดยล้างรายการ';

  @override
  String get chatAppsProblemFailed => 'เกิดข้อผิดพลาดบางอย่าง ลองอีกครั้ง';

  @override
  String chatAppsIsConnected(String app) {
    return 'เชื่อมต่อ $app แล้ว';
  }

  @override
  String get chatAppsRefreshFailed => 'รีเฟรชไม่ได้ กำลังแสดงข้อมูลล่าสุดที่มี';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'อ่านอย่างเดียว ตอบ Omi ใน $app';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'ขอบคุณ เมื่อ WhatsApp พร้อมแล้วจะแสดงที่นี่';

  @override
  String get chatAppsUseTelegramForNow => 'ใช้ Telegram ไปก่อน';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'เปิด $app ไม่ได้ ตรวจสอบว่าติดตั้งแล้วและลองอีกครั้ง';
  }

  @override
  String get chatAppsTryPromise => 'เมื่อวานฉันสัญญาอะไรกับแซมไว้';

  @override
  String get chatAppsDoesSave => 'บันทึกความทรงจำและจัดการงานของคุณ';

  @override
  String get chatAppsOnTheList => 'อยู่ในรายชื่อแล้ว';

  @override
  String get chatAppsNoChatsTitle => 'ยังไม่มีแชต';

  @override
  String chatAppsInChannel(String app) {
    return 'ใน $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi จะเปิด Telegram ด้วยลิงก์ส่วนตัวที่ใช้ได้เฉพาะคุณ';

  @override
  String get chatAppsOpenMessages => 'เปิดข้อความ';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'ยกเลิกการเชื่อมต่อ $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'เรื่องสุขภาพ การเงิน และทุกอย่างที่คุณทำเครื่องหมายเป็นส่วนตัวจะไม่ไปอยู่ในแอปแชต';

  @override
  String get chatAppsConnectIMessageMessage =>
      'ส่งข้อความหา Omi หนึ่งข้อความจากเบอร์ที่คุณต้องการใช้ รหัสในข้อความจะเชื่อมเบอร์นั้นกับบัญชีของคุณ';

  @override
  String get chatAppsWhatsAppMessage => 'เรากำลังพัฒนาเพื่อนำ Omi ไปอยู่บน WhatsApp เมื่อพร้อมแล้วจะแสดงที่นี่';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'แชตที่คุณคุยกับ Omi ใน $app จะแสดงที่นี่';
  }

  @override
  String get chatAppsViewChats => 'ดูแชต';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi จะหยุดตอบใน $app และลบประวัติแชตที่เก็บไว้ ส่วนข้อความที่อยู่ใน $app แล้วจะยังคงอยู่ที่นั่น';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'แชตเหล่านี้อ่านได้อย่างเดียวที่นี่ ตอบกลับใน $app';
  }

  @override
  String get chatAppsAddToContacts => 'เพิ่ม Omi ในรายชื่อ';

  @override
  String get chatAppsProPerkContext => 'Omi จำบริบทได้ในทุกแอป';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram และ iMessage ใช้งานได้แล้ววันนี้ พร้อมความทรงจำและงานชุดเดิม';

  @override
  String get chatAppsComingLater => 'เร็วๆ นี้';

  @override
  String get chatAppsProblemRateLimited => 'ลองหลายครั้งเกินไป รอสักครู่แล้วลองอีกครั้ง';

  @override
  String get chatAppsMessage => 'ข้อความ';

  @override
  String chatAppsOpenApp(String app) {
    return 'เปิด $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'ตั้งค่าได้ในสองแตะ';

  @override
  String get chatAppsLoadFailedTitle => 'โหลดแอปแชตไม่ได้';

  @override
  String get chatAppsInsights => 'ข้อมูลเชิงลึกจาก Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'ปิด: คุณจะเห็นแชตเหล่านี้ใน $app เท่านั้น';
  }

  @override
  String get chatAppsProPerkText => 'ส่งข้อความหา Omi จาก Telegram และ iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'ส่งข้อความเสียงแล้ว Omi จะตอบกลับ';

  @override
  String get chatAppsPartOfPro => 'แอปแชตเป็นส่วนหนึ่งของ Omi Pro';

  @override
  String get chatAppsMessagesApp => 'ข้อความ';

  @override
  String get chatAppsTelegramOtherDevice => 'ใช้ Telegram บนอุปกรณ์อื่น?';

  @override
  String get chatAppsHeroMessage =>
      'ถามเรื่องของวันนี้ บันทึกความทรงจำ และจัดการงานได้จาก Telegram หรือ iMessage แชตของคุณยังอยู่ในแอปที่คุณใช้ และ Omi จะจำสิ่งที่คุณคุยกันได้ในทุกที่';

  @override
  String get chatAppsTryRemind => 'เตือนฉันให้โทรหาแม่วันอาทิตย์';

  @override
  String get chatAppsChannelsTitle => 'แอปแชต';

  @override
  String get chatAppsDoesAnswer => 'ตอบคำถามเกี่ยวกับบทสนทนาและความทรงจำของคุณ';

  @override
  String chatAppsChannelChats(String app) {
    return 'แชต $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'รวมอยู่ใน OMI PRO';

  @override
  String get chatAppsLink => 'ลิงก์';

  @override
  String get chatAppsNeverMessagesOthers => 'ไม่ส่งข้อความหาคนอื่นแทนคุณเด็ดขาด';

  @override
  String get chatAppsNotConnectedTitle => 'ไม่ได้เชื่อมต่อ';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Telegram จะเก็บแชตของคุณกับ Omi ไว้ด้วย Omi ตอบเฉพาะคุณ ไม่ตอบคนอื่น และคุณยกเลิกการเชื่อมต่อได้ทุกเมื่อ';

  @override
  String get chatAppsProblemOffline => 'คุณออฟไลน์อยู่ ตรวจสอบการเชื่อมต่อแล้วลองอีกครั้ง';

  @override
  String get chatAppsIMessageSubtitle => 'ส่งข้อความหา Omi จากเบอร์โทรศัพท์ของคุณ';

  @override
  String get chatAppsPrivateMemories => 'เก็บความทรงจำส่วนตัวไว้ในแอป';

  @override
  String get chatAppsConnectTelegramTitle => 'เชื่อมต่อ Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'ให้ Omi ส่งสรุปหรือข้อมูลเชิงลึกมาให้คุณที่นี่';

  @override
  String get chatAppsTelegramWaiting => 'กำลังรอให้คุณแตะ เริ่ม ใน Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'คุยกับ Omi ในแอปที่คุณใช้อยู่ทุกวัน';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'เชื่อมต่อเป็น $handle';
  }

  @override
  String get chatAppsProPerkSave => 'บันทึกความทรงจำและจัดการงานได้ในแชตเลย';

  @override
  String get chatAppsConnectIMessageTitle => 'ส่งข้อความหา Omi เพื่อเชื่อมต่อ';

  @override
  String get chatAppsWaitingMessage => 'ส่งข้อความในแอปข้อความ หน้าจอนี้จะอัปเดตทันทีที่ Omi ได้รับ';

  @override
  String get chatAppsShowInApp => 'แสดงแชตเหล่านี้ในแอป Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'ขอรหัสใหม่แล้วส่งจากแอปข้อความ';

  @override
  String get chatAppsNoMessages => 'ไม่มีข้อความ';

  @override
  String get chatAppsHeroTitle => 'แชตกับ Omi ในที่ที่คุณแชตอยู่แล้ว';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage และอื่นๆ';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'รหัสจะหมดอายุใน $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'แอปแชตนี้ถูกยกเลิกการเชื่อมต่อแล้ว';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi ตอบเฉพาะคุณ และจะไม่ส่งข้อความหาก่อน';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'การยกเลิกการเชื่อมต่อจะลบประวัติที่ Omi เก็บไว้สำหรับ $app';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'ส่งข้อความหา Omi ใน $app ได้ทุกเมื่อ';
  }

  @override
  String get chatAppsTryAsking => 'ลองถามดู';

  @override
  String get chatAppsTelegramStepReturn => 'กลับมาที่นี่ เราจะยืนยันว่าสำเร็จแล้ว';

  @override
  String get chatAppsDoesFiles => 'ส่งและรับไฟล์ รูปภาพ และข้อความเสียง';

  @override
  String get chatAppsTryWeek => 'สรุปสัปดาห์ของฉันเป็นสามบรรทัด';

  @override
  String chatAppsChannelFooter(String app) {
    return 'แชต $app ของคุณยังอยู่ใน $app และ Omi ยังรู้ว่าคุณคุยอะไรกันในแอปและแอปแชตอื่นๆ ของคุณ';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp กำลังจะมา';

  @override
  String get chatAppsCodeExpiredTitle => 'รหัสนี้หมดอายุแล้ว';

  @override
  String get chatAppsProblemUnavailable => 'แอปแชตยังไม่พร้อมใช้งานกับบัญชีของคุณ';

  @override
  String get chatAppsWhatOmiDoes => 'สิ่งที่ Omi ทำได้ในแอปแชต';

  @override
  String get chatAppsVoiceNotes => 'ข้อความเสียง';

  @override
  String get chatAppsNotAvailableYet => 'ยังไม่พร้อมใช้งาน';

  @override
  String get chatAppsOpenMessagesAgain => 'เปิดข้อความอีกครั้ง';

  @override
  String chatAppsConnectedOn(String date) {
    return 'เชื่อมต่อเมื่อ $date';
  }

  @override
  String get chatAppsWaitingTitle => 'กำลังรอข้อความของคุณ';

  @override
  String get chatAppsEntryTitle => 'แชตกับ Omi';

  @override
  String get chatAppsTelegramStepOpen => 'แตะ เปิด Telegram ด้านล่าง';

  @override
  String get chatAppsShowInAppOn => 'เปิด: แชตจะแสดงในแอป Omi แบบอ่านอย่างเดียว';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'ยกเลิกการเชื่อมต่อ $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'แตะ เริ่ม ในแชตกับ Omi';

  @override
  String get chatAppsLocked => 'ต้องใช้ Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'สวัสดี Omi รหัสเชื่อมต่อ $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'แชตใน $app';
  }

  @override
  String get chatAppsContactsApp => 'รายชื่อ';

  @override
  String get chatAppsCodeNote => 'รหัสใช้ได้ครั้งเดียวและจะหมดอายุใน 10 นาที';

  @override
  String get chatAppsMoreComing => 'แอปอื่นๆ กำลังจะมา';

  @override
  String get chatAppsInTheMeantime => 'ระหว่างนี้';

  @override
  String get chatAppsGetNewCode => 'ขอรหัสใหม่';

  @override
  String get chatAppsNotifyMe => 'แจ้งฉัน';

  @override
  String get chatAppsPrefilled => 'กรอกไว้ให้แล้ว';

  @override
  String chatAppsTextThisTo(String address) {
    return 'ไม่เปิดขึ้นมา? ส่งข้อความนี้ไปที่ $address';
  }

  @override
  String get chatAppsLinkExpired => 'ลิงก์นั้นหมดอายุแล้ว แตะ เปิด Telegram เพื่อรับลิงก์ใหม่';

  @override
  String chatAppsIMessageTo(String address) {
    return 'ถึง: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'ทำเครื่องหมาย “$task” ว่าเสร็จแล้วไหม';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'ลบงาน “$task” ไหม';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return '“$name” กับ “$other” เป็นคนเดียวกันไหม';
  }

  @override
  String get reviewProposalMergeMemories => 'รวมความทรงจำที่ซ้ำกันสองรายการไหม';

  @override
  String get reviewProposalMemory => 'อัปเดตความทรงจำนี้ไหม';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'อัปเดตสรุปของ “$name” ไหม';
  }

  @override
  String get reviewProposalGeneric => 'ใช้การแก้ไขที่แนะนำนี้ไหม';

  @override
  String get reviewProposalApply => 'ใช้';

  @override
  String get reviewProposalSuggested => 'ที่แนะนำ';

  @override
  String get reviewQuestionOutOfDate => 'คำถามนี้ไม่เป็นปัจจุบันแล้ว จึงไม่มีการเปลี่ยนแปลงใดๆ';

  @override
  String get reviewProposalConflict => 'รายการนี้เปลี่ยนไปหลังจาก Dream แนะนำ จึงไม่มีการใช้การแก้ไขใด ๆ';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count รายการ',
      one: '1 รายการ',
      zero: 'ไม่มีรายการ',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'แนะนำ';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'ดูแผนทั้งหมด';

  @override
  String get paywallComparePlans => 'ดูแผน';

  @override
  String get paywallYourPlan => 'แผนของคุณ';

  @override
  String get paywallNotNow => 'ไว้ทีหลัง';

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
  String get firstCaptureOmi => 'ฉันมี Omi แล้ว';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'เชื่อมต่อ Omi ของคุณ';

  @override
  String get firstCaptureConnectDescription => 'จับคู่ Omi เพื่อบันทึกบทสนทนาแบบแฮนด์ฟรีตลอดวัน';

  @override
  String get firstCaptureConnect => 'เชื่อมต่อ Omi ของฉัน';

  @override
  String get firstCaptureNoDevice => 'ฉันยังไม่มี Omi';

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
      'ตรวจสอบว่า Omi ของคุณชาร์จอยู่และไฟสีแดงติดอยู่ ถือไว้ใกล้ๆ โทรศัพท์แล้วลองใหม่';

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
  String get paywallOutlineHeadline => 'ไม่พลาดแม้แต่คำเดียวอีกต่อไป';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/ปี',
        'other': '/เดือน',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/ปี',
        'other': '/เดือน',
      },
    );
    return 'ฟรี $days วัน จากนั้น $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'บันทึกการโทรของคุณด้วย Omi';

  @override
  String get paywallTrialHeadline => 'นี่คือวิธีการทำงานของการทดลองใช้ฟรีของคุณ';

  @override
  String get paywallTrialSlideSummariesTitle => 'สรุปไม่จำกัด เปิดดูได้เสมอบน Pro';

  @override
  String get paywallTrialSlideSummariesBody => 'ทุกการสนทนาจะถูกสรุปอย่างชัดเจนพร้อมขั้นตอนต่อไป เพื่อไม่ให้พลาดสิ่งใด';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'การถอดเสียงที่ดีที่สุด';

  @override
  String get paywallTrialChipDetails => 'เก็บรายละเอียดได้มากขึ้น';

  @override
  String get paywallTrialChipSpeakers => 'แยกแยะผู้พูดได้';

  @override
  String get paywallTrialChipNoise => 'ใช้ได้ในห้องที่มีเสียงดัง';

  @override
  String get paywallTrialChipAccents => 'รองรับสำเนียงต่างๆ';

  @override
  String get paywallTrialChipJargon => 'เข้าใจศัพท์เฉพาะและชื่อของคุณ';

  @override
  String get paywallTrialSlideSpeakersTitle => 'ชื่อผู้พูด ตรวจจับอัตโนมัติ';

  @override
  String get paywallTrialSlideAskTitle => 'ถามได้ 1,000 คำถามต่อเดือน ในทุกการสนทนา';

  @override
  String get paywallTrialBubbleFollowUp => 'ร่างอีเมลติดตามผลจากการประชุมนี้';

  @override
  String get paywallTrialBubbleConflicts => 'มีข้อขัดแย้งกับสิ่งที่ John พูดเมื่อวันอังคารหรือไม่?';

  @override
  String get paywallTrialBubbleBlockers => 'ค้นหาสิ่งที่อาจทำให้เราช้าลง';

  @override
  String get paywallTrialSlideAppsTitle => 'ใช้งานได้กับแอปโปรดของคุณ';

  @override
  String get paywallTrialTodayTitle => 'วันนี้';

  @override
  String get paywallTrialTodayBody => 'ทุกอย่างใน Pro ปลดล็อกแล้ว';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return 'ฟรี $days วัน';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days วันของ Omi Pro, เราจัดให้';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'ในอีก $days วัน';
  }

  @override
  String get paywallTrialEndsBody => 'การทดลองใช้สิ้นสุดลง คุณจะถูกเรียกเก็บเงินเว้นแต่คุณจะยกเลิก';

  @override
  String get paywallTrialFeatureModels => 'โมเดล AI ล่าสุด';

  @override
  String get paywallTrialProofLabel => 'เสียงจากผู้ใช้';

  @override
  String get paywallTrialFeatureAsk => 'ถาม Omi ได้ 1,000 คำถามต่อเดือน';

  @override
  String get paywallTrialBilledMonthly => 'เรียกเก็บเงินรายเดือน';

  @override
  String get paywallTrialBilledYearly => 'เรียกเก็บเงินรายปี';

  @override
  String paywallTrialCta(String price) {
    return 'เริ่มต้นในราคา $price';
  }

  @override
  String get paywallTrialCodeHint => 'มีโค้ด Omi Pro ไหม ใส่โค้ดได้ในหน้าจอถัดไป';

  @override
  String get paywallTrialCancelNote => 'ยกเลิกได้ทุกเมื่อ ไม่มีค่าธรรมเนียม ไม่มีค่าปรับ';

  @override
  String get paywallMonthlyFallbackTitle => 'ยังไม่พร้อมสำหรับทั้งปีใช่ไหม';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'เริ่มแบบรายเดือนแทน ฟรี $days วันเท่าเดิม จากนั้น $price ต่อเดือน ยกเลิกได้ทุกเมื่อ';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'ทดลองรายเดือนฟรี';

  @override
  String paywallTrialStarted(int days) {
    return 'การทดลองใช้ Omi Pro ฟรี $days วันของคุณได้เริ่มต้นขึ้นแล้ว';
  }

  @override
  String get paywallCancelAnytime => 'ยกเลิกได้ทุกเมื่อ';

  @override
  String get connectAnAgent => 'เชื่อมต่อเอเจนต์';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'กำลังซิงค์เสียง $amount';
  }

  @override
  String get syncCardSyncingTitle => 'กำลังซิงค์การบันทึกของคุณ';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'กำลังดาวน์โหลดจาก Omi · $done จาก $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'กำลังอัปโหลด · $done จาก $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount พร้อมซิงค์';
  }

  @override
  String get syncDetailsTitle => 'รายละเอียดการซิงค์';

  @override
  String get syncDetailsRightNow => 'ตอนนี้';

  @override
  String get syncDetailsYourOmi => 'Omi ของคุณ';

  @override
  String get syncDetailsTransferSpeed => 'ความเร็วการถ่ายโอน';

  @override
  String get syncDetailsWaitingOnOmi => 'รอจาก Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'รอจากโทรศัพท์เครื่องนี้';

  @override
  String get syncDetailsTranscribing => 'กำลังถอดเสียง';

  @override
  String get syncDetailsAudioFiles => 'ไฟล์เสียง';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'ไฟล์ที่อัปโหลดแล้วและกำลังรอผล';

  @override
  String get syncDetailsCopy => 'คัดลอกรายละเอียดสำหรับฝ่ายสนับสนุน';

  @override
  String get chatAppsChannelPlanRequired => 'ใช้ได้ในแพ็กเกจ Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app เต็มแล้ว';
  }

  @override
  String get chatAppsJoinWaitlist => 'เข้าร่วมรายชื่อรอ';

  @override
  String get chatAppsOnWaitlist => 'คุณอยู่ในรายชื่อรอแล้ว';

  @override
  String get chatAppsWaitlistJoined => 'คุณอยู่ในรายชื่อรอแล้ว เราจะแจ้งให้ทราบเมื่อมีที่ว่าง';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'พร้อมแล้ว $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'ทานข้าวกลางวันกับแซมที่จะย้ายไปลิสบอนเดือนมิถุนายน คุณต้องส่งสไลด์ให้ทีมภายในวันศุกร์ และซื้อนมระหว่างทางกลับบ้าน';

  @override
  String get onboardingActDemoTask1 => 'ส่งสไลด์ให้ทีมภายในวันศุกร์';

  @override
  String get onboardingActDemoTask2 => 'ซื้อนมตอนกลับบ้าน';

  @override
  String get onboardingActDemoTitle => 'มื้อกลางวันกับแซม';

  @override
  String get onboardingActDictateBody => 'พูดแบบที่คุณถนัด ที่เหลือ Omi จัดการเอง';

  @override
  String get onboardingActDictateBodyOmi => 'พูดได้เลย Omi กำลังฟังอยู่';

  @override
  String get onboardingActDictateExample =>
      'เพิ่งกินข้าวกลางวันกับแซม เธอจะย้ายไปลิสบอนเดือนมิถุนายน! เตือนฉันส่งสไลด์ให้ทีมภายในวันศุกร์ แล้วก็ซื้อนมตอนกลับบ้านด้วย';

  @override
  String get onboardingActDictateHint => 'แตะเครื่องหมายถูกเมื่อพูดเสร็จ';

  @override
  String get onboardingActDictateTitle => 'เล่าวันของคุณให้ Omi ฟัง';

  @override
  String get onboardingActIntro => 'มาลองใช้ Omi กัน';

  @override
  String get onboardingActJustNow => 'เมื่อสักครู่';

  @override
  String get onboardingActMicAllow => 'อนุญาตไมโครโฟน';

  @override
  String get onboardingActMicBody => 'เพื่อให้ Omi ได้ยินเมื่อคุณพูดด้วย';

  @override
  String get onboardingActMicFallbackBody => 'Omi ยังไม่ส่งเสียงมา ใช้โทรศัพท์ไปก่อนนะ';

  @override
  String get onboardingActMicTitle => 'Omi ต้องใช้ไมโครโฟน';

  @override
  String get onboardingActNoAudioOmi => 'ไม่ได้ยินเสียงจาก Omi ตรวจดูว่าเปิดอยู่และอยู่ใกล้ๆ';

  @override
  String get onboardingActNoAudioPhone => 'ยังไม่ได้ยินเสียงคุณ ลองพูดดังขึ้นอีกนิด';

  @override
  String get onboardingActNotesLabel => 'สรุปวันของคุณ';

  @override
  String get onboardingActPhoneMic => 'ไมโครโฟนโทรศัพท์';

  @override
  String get onboardingActRateTitle => 'ชอบ Omi ไหม';

  @override
  String get onboardingActRemembers => 'Omi จำให้ คุณไม่ต้องจำเอง';

  @override
  String get onboardingActSavedToTasks => 'บันทึกไว้ในงานของคุณแล้ว';

  @override
  String get onboardingActTasksLabel => 'Omi จับสิ่งที่ต้องทำให้แล้ว';

  @override
  String get onboardingActWriting => 'กำลังสรุป…';

  @override
  String get onboardingActYourWords => 'สิ่งที่คุณพูด';

  @override
  String get onboardingConnectOmi => 'เชื่อมต่อ Omi';

  @override
  String get onboardingConnectTapToConnect => 'แตะ Omi ของคุณเพื่อเชื่อมต่อ';

  @override
  String get waitingRoomTitle => 'คุณต้องมี Omi เพื่อเริ่มใช้งาน';

  @override
  String get waitingRoomBody => 'เป็นจี้ขนาดเล็กที่คุณสวมใส่ ช่วยเปลี่ยนบทสนทนาของคุณเป็นสรุปและงาน';

  @override
  String get waitingRoomOrderedTitle => 'Omi ของคุณกำลังเดินทาง';

  @override
  String get waitingRoomOrderedBody => 'เมื่อของมาถึง กลับมาที่นี่แล้วเชื่อมต่อ ใช้เวลาประมาณหนึ่งนาที';

  @override
  String get waitingRoomArrived => 'Omi ของฉันมาถึงแล้ว';

  @override
  String get waitingRoomStepOrdered => 'สั่งซื้อแล้ว';

  @override
  String get waitingRoomTrackOrder => 'ติดตามคำสั่งซื้อ';

  @override
  String get waitingRoomTrackOrderDetail => 'ลงชื่อเข้าใช้ด้วยอีเมลที่ใช้สั่งซื้อ';

  @override
  String get onboardingNoOmiYet => 'ยังไม่มี Omi ใช่ไหม';

  @override
  String get onboardingOmiNotOrdered => 'ยังไม่ได้สั่งซื้อ';

  @override
  String get onboardingOmiOrdered => 'สั่งซื้อแล้ว';

  @override
  String get onboardingPermissionTapToFix => 'แตะเพื่อแก้ไข';

  @override
  String get onTheWayTitle => 'กำลังมา';

  @override
  String get onTheWayAlmostReady => 'ใกล้เสร็จแล้ว';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count การบันทึก',
      one: '1 การบันทึก',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'ยังไม่มีกิจกรรม';

  @override
  String get activityNewSemantics => 'กิจกรรม, รายการใหม่';

  @override
  String get activityLoadFailed => 'โหลดกิจกรรมทั้งหมดของคุณไม่ได้';

  @override
  String get activityNewItem => 'ใหม่';

  @override
  String get activityNeedsAttention => 'ต้องดำเนินการ';

  @override
  String get activityRetryAll => 'ลองใหม่ทั้งหมด';

  @override
  String get activityAttentionStorageUnknownTitle => 'ตรวจสอบพื้นที่เก็บข้อมูลไม่ได้';

  @override
  String get activityAttentionStorageSubtitle => 'การบันทึกหยุดชั่วคราว';

  @override
  String get activityAttentionUploadStalledTitle => 'การอัปโหลดหยุดชะงัก';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count รายการกำลังรอ',
      one: '1 รายการกำลังรอ',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'สร้างบันทึกอีกครั้ง';

  @override
  String get attentionSummaryFailed => 'ไม่สามารถสรุปบทสนทนานี้ได้';

  @override
  String get activityAttentionSemantics => 'กิจกรรม ต้องดำเนินการ';

  @override
  String connectAgentLastUsed(String time) {
    return 'ใช้ล่าสุด $time';
  }

  @override
  String get connectAgentDevelopers => 'คีย์ MCP และ API สำหรับนักพัฒนา';

  @override
  String get connectAgentLoadFailed => 'โหลดการเชื่อมต่อของคุณไม่ได้';

  @override
  String get connectAgentActionFailed => 'เกิดข้อผิดพลาด ลองอีกครั้ง';

  @override
  String get connectChatGptTitle => 'เชื่อมต่อ ChatGPT';

  @override
  String get connectChatGptStepApprove => 'แตะ \"เชื่อมต่อ\" แล้วลงชื่อเข้าใช้ Omi';

  @override
  String get connectChatGptStepSend => 'ส่งข้อความที่เราพิมพ์ไว้ให้คุณ';

  @override
  String get openChatGpt => 'เปิด ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'เชื่อมต่อแล้วบนโทรศัพท์และคอมพิวเตอร์';

  @override
  String get tryAskingChatGpt => 'ลองถาม ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'แตะคำถามเพื่อเปิด ChatGPT พร้อมกรอกคำถามไว้ให้';

  @override
  String get chatGptExampleMeetings => 'ในการประชุมเมื่อวาน ฉันตกลงอะไรไปบ้าง';

  @override
  String get chatGptExampleTasks => 'ช่วยเปลี่ยนงานที่ค้างอยู่ใน Omi ให้เป็นแผนสำหรับสัปดาห์นี้';

  @override
  String get chatGptExampleGoals => 'Omi รู้อะไรเกี่ยวกับเป้าหมายของฉันบ้าง';

  @override
  String get disconnectChatGpt => 'ตัดการเชื่อมต่อ ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'ตัดการเชื่อมต่อ ChatGPT ไหม';

  @override
  String get disconnectChatGptMessage => 'ChatGPT จะอ่านความทรงจำ การสนทนา หรืองานใน Omi ของคุณไม่ได้อีกต่อไป';

  @override
  String connectAgentNamed(String name) {
    return 'เชื่อมต่อ $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'สร้างคีย์ “$name” แล้ว';
  }

  @override
  String get connectAgentPrepareFailed => 'สร้างคีย์ไม่ได้ ตรวจสอบการเชื่อมต่อแล้วลองอีกครั้ง';

  @override
  String get copyPrompt => 'คัดลอกพรอมต์';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'เพิกถอนคีย์ของ $name ไหม';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name จะเข้าถึงความจำ Omi ของคุณไม่ได้ทันที';
  }

  @override
  String get reconnect => 'เชื่อมต่อใหม่';

  @override
  String get chatGptNeedsReconnect => 'ต้องการสิทธิ์เข้าถึงเพิ่มเติม เชื่อมต่อใหม่เพื่อแก้ไข';

  @override
  String get summaryNotSummarizedYet => 'ยังไม่ได้สรุป';

  @override
  String get summaryEmptyStateBody => 'Omi สามารถเปลี่ยนบทสนทนานี้ให้เป็นภาพรวม ประเด็นสำคัญ และสิ่งที่ต้องทำได้';

  @override
  String get summaryWithOmi => 'สรุปด้วย Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'สรุปด้วย $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'ใช้เทมเพลตอื่น';

  @override
  String get summaryFromTheTranscript => 'จากบทถอดเสียง';

  @override
  String get summaryReadFullTranscript => 'อ่านบทถอดเสียงทั้งหมด';

  @override
  String get summarySheetTitle => 'สรุปด้วย';

  @override
  String get summaryOmiTemplateSubtitle => 'ภาพรวม ประเด็นสำคัญ และสิ่งที่ต้องทำ';

  @override
  String get summaryYourTemplates => 'เทมเพลตของคุณ';

  @override
  String get summarySuggestedTemplates => 'แนะนำสำหรับบทสนทนานี้';

  @override
  String get summaryBrowseTemplates => 'เรียกดูเทมเพลต';

  @override
  String get summaryCreateYourOwn => 'สร้างของคุณเอง';

  @override
  String get summaryUseForNewConversations => 'ตั้งเป็นค่าเริ่มต้นของฉัน';

  @override
  String get summaryTemplatesLoadFailed => 'โหลดเทมเพลตของคุณไม่ได้ Omi ยังใช้งานได้ตามปกติ';

  @override
  String get summaryNoTemplatesYet => 'คุณยังไม่ได้เพิ่มเทมเพลตใดเลย ลองเรียกดูหรือสร้างของคุณเอง';

  @override
  String summarySummarizingWith(String name) {
    return 'กำลังสรุปด้วย $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name ทำงานไม่สำเร็จ';
  }

  @override
  String get summaryTemplateFailedBody => 'เทมเพลตไม่ได้ส่งคืนสรุปสำหรับบทสนทนานี้';

  @override
  String get summaryWithOmiInstead => 'สรุปด้วย Omi แทน';

  @override
  String get summaryBusyTitle => 'ยังคงประมวลผลอยู่';

  @override
  String get summaryBusyBody => 'Omi กำลังประมวลผลบทสนทนานี้อยู่แล้ว สรุปจะปรากฏที่นี่เมื่อเสร็จสิ้น';

  @override
  String get summaryTranscriptionPendingTitle => 'ยังไม่ได้ถอดเสียง';

  @override
  String get summaryTranscriptionPendingBody => 'สรุปจะปรากฏเมื่อการถอดเสียงพร้อม';

  @override
  String get summaryCheckAgain => 'ตรวจสอบอีกครั้ง';

  @override
  String get summaryLimitTitle => 'ถึงขีดจำกัดการสรุปแล้ว';

  @override
  String get summaryLimitBody => 'คุณสร้างสรุปใหม่หลายครั้งในชั่วโมงที่ผ่านมา โปรดลองอีกครั้งในภายหลัง';

  @override
  String get summaryFailedTitle => 'สรุปไม่ได้';

  @override
  String get summaryProviderQuota => 'เติมเงินในบัญชีผู้ให้บริการ AI ของคุณหรือตรวจสอบโควตา';

  @override
  String get summaryProviderRateLimit => 'ผู้ให้บริการ AI ของคุณกำลังจำกัดความถี่ของคำขอ โปรดลองอีกครั้งในภายหลัง';

  @override
  String get summaryProviderInvalidKey => 'อัปเดตคีย์ API ของผู้ให้บริการ AI ในการตั้งค่า';

  @override
  String get summaryFailedBody => 'เกิดข้อผิดพลาดขณะสรุปบทสนทนานี้';

  @override
  String get noContentToDisplay => 'ไม่มีเนื้อหาที่จะแสดง';

  @override
  String get processingTakingLonger => 'ยังทำงานอยู่ — ใช้เวลานานกว่าปกติ';

  @override
  String get onDeviceAtCapTitle => 'คุณใช้ถึงขีดจำกัดของเดือนนี้แล้ว';

  @override
  String get onDeviceAtCapBody => 'Omi ยังคงบันทึกอยู่ เลือกวิธีถอดเสียงสำหรับช่วงที่เหลือของเดือนนี้';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'การใช้งานของคุณจะรีเซ็ตในวันที่ $date';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'ถอดเสียงบนโทรศัพท์เครื่องนี้';

  @override
  String get onDeviceIncluded => 'รวมอยู่แล้ว';

  @override
  String get onDeviceOptionChargingBody => 'ทำงานขณะที่โทรศัพท์กำลังชาร์จ';

  @override
  String get onDeviceUpgradeBody => 'อัปเกรดเป็น Omi Pro เพื่อแยกผู้พูดและเพิ่มความแม่นยำ';

  @override
  String get onDeviceAtCapFooter => 'ไม่ว่าเลือกแบบไหนก็ไม่มีอะไรสูญหาย คุณเปลี่ยนได้ที่ การตั้งค่า › การถอดเสียง';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'ขั้นตอนที่ $step จาก $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi ดาวน์โหลดโมเดลเสียงครั้งเดียว หลังจากนั้นไฟล์บันทึกของคุณจะถูกแปลงเป็นข้อความที่นี่ โดยไม่นับรวมในการใช้งาน';

  @override
  String get onDeviceSpeechModel => 'โมเดลเสียงพูด';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'กำลังดาวน์โหลดผ่าน Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'กำลังดาวน์โหลด · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'เหลืออีกประมาณ $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'กำลังรอ Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'ดาวน์โหลดไม่สำเร็จ';

  @override
  String get onDeviceModelNotDownloaded => 'ยังไม่ได้ดาวน์โหลด';

  @override
  String onDeviceModelInstalled(String size) {
    return 'ติดตั้งแล้ว · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'ยังไม่พร้อมใช้งานบนโทรศัพท์เครื่องนี้';

  @override
  String get onDeviceSetupKeepRecording => 'บันทึกต่อได้ระหว่างดาวน์โหลด ไม่มีอะไรต้องรอ';

  @override
  String get onDeviceSetupAudioStays => 'เสียงจะอยู่บนโทรศัพท์ของคุณจนกว่าจะถอดเสียงเสร็จ';

  @override
  String get onDeviceWifiOnly => 'ดาวน์โหลดผ่าน Wi-Fi เท่านั้น';

  @override
  String get onDeviceDownloadModel => 'ดาวน์โหลดโมเดลเสียงพูด';

  @override
  String get onDeviceScheduleTitle => 'เวลาถอดเสียง';

  @override
  String get onDeviceScheduleHeadline => 'ให้ Omi ถอดเสียงเมื่อไร';

  @override
  String get onDeviceScheduleBody => 'คุณเปลี่ยนได้ทุกเมื่อ';

  @override
  String get onDeviceScheduleCharging => 'ขณะชาร์จ';

  @override
  String get onDeviceScheduleChargingBody => 'บันทึกคำพูดจะแสดงหลังจากเสียบชาร์จ โดยปกติคือช่วงกลางคืน';

  @override
  String get onDeviceBatteryAlmostNone => 'แบตเตอรี่: แทบไม่ใช้';

  @override
  String get onDeviceScheduleHours => 'ทุกๆ สองสามชั่วโมง';

  @override
  String get onDeviceScheduleHoursBody =>
      'ทยอยถอดเสียงเป็นช่วงสั้นๆ ขณะใช้แบตเตอรี่ บันทึกคำพูดจึงแทบไม่ล่าช้าเกินสองสามชั่วโมง';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'แบตเตอรี่: ประมาณ $percent% ต่อวัน';
  }

  @override
  String get onDeviceScheduleLive => 'ขณะที่คุณพูด';

  @override
  String get onDeviceScheduleLiveBody => 'ถอดเสียงเป็นระยะขณะที่เปิด Omi';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'แบตเตอรี่: ประมาณ $percent% ต่อการสนทนาหนึ่งชั่วโมง';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration รอการถอดเสียง';
  }

  @override
  String get onDeviceQueueChargingBody => 'จะพร้อมหลังจากคุณเสียบชาร์จโทรศัพท์ การบันทึกดำเนินต่อตามปกติ';

  @override
  String get onDeviceQueueHoursBody => 'Omi จะทยอยถอดเสียงทุกๆ สองสามชั่วโมง การบันทึกดำเนินต่อตามปกติ';

  @override
  String get onDeviceQueueLowBatteryBody => 'กำลังรอที่ชาร์จเนื่องจากแบตเตอรี่เหลือน้อย การบันทึกดำเนินต่อตามปกติ';

  @override
  String get onDeviceTranscribeNow => 'ถอดเสียงตอนนี้';

  @override
  String get onDeviceUsesBattery => 'ใช้แบตเตอรี่';

  @override
  String get onDeviceTranscribing => 'กำลังถอดเสียง…';

  @override
  String get onDeviceWaitingForCharger => 'กำลังรอที่ชาร์จ';

  @override
  String get onDeviceWaitingToTranscribe => 'รอการถอดเสียง';

  @override
  String get onDeviceWaitingForSetup => 'บันทึกแล้ว รอการตั้งค่า';

  @override
  String get onDeviceTranscribedOnIphone => 'ถอดเสียงบน iPhone เครื่องนี้';

  @override
  String get onDeviceTranscribedOnPhone => 'ถอดเสียงบนโทรศัพท์เครื่องนี้';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'ถอดเสียงและสรุปบน iPhone เครื่องนี้';

  @override
  String get onDeviceSummarizedByCloud => 'สรุปโดย Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'ทำไมจึงทำบนโทรศัพท์ของคุณ';

  @override
  String get onDeviceWhyLiveHoursUsed => 'คุณถึงขีดจำกัดของเดือนนี้แล้ว ดังนั้น Omi จึงถอดความนี้บนโทรศัพท์ของคุณ';

  @override
  String get onDeviceWhySavingLiveHours => 'คุณเลือกถอดความบนโทรศัพท์เครื่องนี้เพื่อประหยัดการใช้งาน';

  @override
  String get onDeviceWhySummaryOnPhone => 'สรุปนี้เขียนบน iPhone เครื่องนี้ด้วย';

  @override
  String get onDeviceWhyNoSummary => 'ไม่มีสรุปเพราะปิดการสรุปข้อความที่ถอดเสียงบนอุปกรณ์ไว้';

  @override
  String get onDeviceWhyCloudTitle => 'ทำไม Omi Cloud จึงเขียนสรุปนี้';

  @override
  String get onDeviceWhyCloudIphone =>
      'iPhone เครื่องนี้สรุปเองไม่ได้ (ต้องใช้ iPhone 15 Pro ขึ้นไป) บันทึกคำพูดสร้างบนโทรศัพท์ของคุณ และส่งเฉพาะข้อความไปให้ Omi สรุป ไม่นับรวมในการใช้งานของคุณ';

  @override
  String get onDeviceWhyCloudPhone =>
      'โทรศัพท์เครื่องนี้สรุปเองไม่ได้ บันทึกคำพูดสร้างบนโทรศัพท์ของคุณ และส่งเฉพาะข้อความไปให้ Omi สรุป ไม่นับรวมในการใช้งานของคุณ';

  @override
  String get onDeviceRedoWithCloud => 'ทำใหม่ด้วย Omi Cloud';

  @override
  String get onDeviceRedoHint => 'อัปเกรดเป็น Omi Pro เพื่อแยกผู้พูดและเพิ่มความแม่นยำ';

  @override
  String get onDeviceKeepEverything => 'ข้ามการสรุปข้อความที่ถอดเสียงบนอุปกรณ์';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'ข้อความที่ถอดเสียงบนอุปกรณ์จะไม่มีสรุปอัตโนมัติ Omi ยังอาจได้รับเสียงจากการถอดเสียงสดและการซิงค์บนคลาวด์ รวมถึงข้อความเมื่อคุณแชท แก้ไข หรือปิดการตั้งค่านี้';

  @override
  String get onDeviceAfterLiveHours => 'เมื่อคุณถึงขีดจำกัด';

  @override
  String get onDeviceWhen => 'เมื่อไร';

  @override
  String get onDeviceSummaries => 'สรุป';

  @override
  String get onDeviceSummariesOnIphone => 'บน iPhone เครื่องนี้';

  @override
  String get onDeviceSummariesCloud => 'โดย Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'ถอดความบนโทรศัพท์เครื่องนี้เสมอ';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'ประหยัดการใช้งาน ไม่มีป้ายชื่อผู้พูด';

  @override
  String get onDeviceOnThisPhone => 'บนโทรศัพท์เครื่องนี้';

  @override
  String get onDeviceAudioWaiting => 'เสียงที่รออยู่บนโทรศัพท์';

  @override
  String get onDeviceRemoveModel => 'ลบโมเดลเสียงพูด';

  @override
  String get onDeviceRemoveModelTitle => 'ลบโมเดลเสียงพูดไหม';

  @override
  String get onDeviceRemoveModelMessage =>
      'ไฟล์บันทึกจะรออยู่บนโทรศัพท์เครื่องนี้จนกว่าคุณจะดาวน์โหลดอีกครั้งหรือการใช้งานรีเซ็ต';

  @override
  String get onDeviceRemove => 'ลบ';

  @override
  String get onDeviceFinishSetupTitle => 'ตั้งค่าให้เสร็จเพื่อดูบันทึกคำพูด';

  @override
  String get onDeviceFinishSetupBody =>
      'คุณถึงขีดจำกัดของเดือนนี้แล้ว Omi ยังบันทึกและเก็บบันทึกเสียงไว้บนโทรศัพท์ของคุณ ดาวน์โหลดโมเดลเสียง แล้วมันจะตามงานที่ค้างให้ทัน';

  @override
  String onDeviceDownloadSize(String size) {
    return 'ดาวน์โหลด $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'โทรศัพท์เครื่องนี้ยังรันโมเดลเสียงไม่ได้ เสียงจะถูกเก็บไว้จนกว่าการใช้งานจะรีเซ็ตหรือคุณอัปเกรด';

  @override
  String get onDeviceEntrySubtitle => 'เมื่อถึงขีดจำกัด ให้ถอดความบนโทรศัพท์เครื่องนี้';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return 'ใช้ไป $percent% · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return 'ใช้ไป $percent% · เหลือการบันทึกอีกประมาณ $hours ชั่วโมง · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'รับการใช้งานเพิ่ม';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'กำลังเตรียมเสียงพูด · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'การบันทึก, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · รอถอดความเป็นข้อความ';
  }

  @override
  String get heldAudioLiveTitle => 'การถอดความบนคลาวด์หยุดชั่วคราว';

  @override
  String get heldAudioLiveBody => 'คุณใช้ถึงขีดจำกัดของเดือนนี้แล้ว Omi ยังบันทึกต่อไป';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return 'บันทึกไป $minutes นาทีตั้งแต่ถึงขีดจำกัด';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration กำลังรอ';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration รอการถอดเสียง';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'และอีก $count รายการ',
      one: 'และอีก 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'กำลังถอดเสียงการบันทึกที่รออยู่ของคุณ';

  @override
  String get processingPaused => 'หยุดประมวลผลชั่วคราว คุณใช้ถึงขีดจำกัดของเดือนนี้แล้ว';

  @override
  String get processingStored => 'การบันทึกของคุณถูกเก็บไว้ใช้ภายหลัง';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration คิดเป็น $percent% ของเวลาในเดือนนี้';
  }

  @override
  String get processingNewestFirst => 'เราจะประมวลผลบันทึกใหม่ล่าสุดก่อนตามโควตาที่เหลือ ส่วนที่เหลือจะยังรออยู่';

  @override
  String get processingProgress => 'กำลังประมวลผลบันทึกที่รออยู่…';

  @override
  String get waitingForTranscriptionAllowance => 'กำลังรอโควตาการถอดเสียงที่ใช้ได้';

  @override
  String get processingDeferred => 'รอประมวลผล';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count การสนทนารออยู่',
      one: '1 การสนทนารออยู่',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'บันทึกเสียงแล้ว $saved จาก $total';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi ยังคงบันทึกอยู่';

  @override
  String get episodeNow => 'ตอนนี้';

  @override
  String episodeLiveFor(String duration) {
    return 'สด · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ช่วง',
      one: '1 ช่วง',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'ช่วงเวลา';

  @override
  String get episodeFollowUps => 'สิ่งที่ต้องทำต่อ';

  @override
  String get episodeOpenTranscript => 'เปิดถอดความ';

  @override
  String get episodeSoFar => 'จนถึงตอนนี้';

  @override
  String get episodeUpdatedJustNow => 'อัปเดตเมื่อครู่ · บันทึกฉบับเต็มเมื่อจบ';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'อัปเดตเมื่อ $minutes นาทีที่แล้ว · บันทึกฉบับเต็มเมื่อจบ';
  }

  @override
  String get episodeNotesUnavailable => 'บันทึกสดไม่ได้อัปเดต โปรดดูข้อความถอดเสียงไปก่อน';

  @override
  String episodeCaptureFor(String duration) {
    return 'กำลังบันทึก · $duration';
  }

  @override
  String get episodePrevious => 'ตอนก่อนหน้า';

  @override
  String captureChunksPending(int pending) {
    return 'ช่วงเสียงที่รอดำเนินการ: $pending';
  }

  @override
  String get episodeNotesSoon => 'บันทึกจะแสดงหลังจากพูดคุยไปสองสามนาทีแรก';

  @override
  String get episodeWrapUpNow => 'สรุปตอนนี้';

  @override
  String get episodeWrapsUpHint => 'Omi จะสรุปให้เมื่อคุณไปทำอย่างอื่น';

  @override
  String episodeTaskCaptured(String text) {
    return 'พบงาน: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'พบการเตือน: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'บันทึกงานแล้ว: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'กำลังเพิ่ม $duration จาก Omi ของคุณ';
  }

  @override
  String get episodeListeningNow => 'กำลังฟัง';

  @override
  String get deviceHeardToday => 'ได้ยินวันนี้';

  @override
  String get deviceToSync => 'รอซิงค์';

  @override
  String get deviceRightNow => 'ขณะนี้';

  @override
  String deviceLiveEpisode(String duration) {
    return 'ตอนสด · $duration';
  }

  @override
  String get deviceCatchingUp => 'กำลังตามให้ทัน';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done จาก $total นาที';
  }

  @override
  String get deviceControls => 'การควบคุม';

  @override
  String homeBackgroundLine(String items) {
    return 'นอกจากนี้: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'กดปุ่มบน Omi ของคุณ';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'กดสั้นๆ หนึ่งครั้ง แล้วถามอะไรก็ได้';

  @override
  String get deviceOnboardingAskNowTitle => 'ถามคำถามของคุณ';

  @override
  String get deviceOnboardingAskNowSubtitle => 'พูดออกมาเลย Omi กำลังฟังอยู่';

  @override
  String get deviceOnboardingPressAgainHint => 'เสร็จแล้ว? กดปุ่มอีกครั้งเพื่อส่ง';

  @override
  String trialUpsellTitle(int days) {
    return 'ทดลองใช้ Omi Pro ฟรี $days วัน';
  }

  @override
  String get trialUpsellCardNote => 'เพิ่มบัตรเพื่อเริ่มต้น วันนี้คุณยังไม่ต้องจ่ายอะไร';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'หลังจาก $days วัน แผนแบบชำระเงินจะเริ่มในราคาด้านล่าง เว้นแต่คุณยกเลิกก่อน ยกเลิกได้ที่ การตั้งค่า > แผนและการใช้งาน';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'รับทดลองใช้ $days วัน';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'เริ่มทดลองใช้ฟรี $days วัน';
  }

  @override
  String get pairingPowerOnTitle => 'เปิด Omi ของคุณ';

  @override
  String get pairingPowerOnSubtitle => 'กดปุ่มหนึ่งครั้งและวางไว้ใกล้โทรศัพท์';

  @override
  String get walkthroughBackgroundRecordingNote => 'เรียบร้อย Omi จะบันทึกบทสนทนาของคุณต่อไปในพื้นหลัง';

  @override
  String get noThanks => 'ไม่เป็นไร ขอบคุณ';

  @override
  String get recapInTheBackground => 'ในเบื้องหลัง';

  @override
  String retentionOfferAccept(int percent) {
    return 'อยู่ต่อพร้อมส่วนลด $percent%';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'อยู่ต่อและจ่ายเดือนละ $price ใน $months เดือนถัดไป';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'เรียบร้อย ส่วนลด $percent% ใน $months เดือนถัดไป';
  }

  @override
  String get othersSpeakerLabel => 'คนอื่น ๆ';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'เสร็จแล้ว';

  @override
  String get openLoopAnswerRemind => 'เตือนฉันทีหลัง';

  @override
  String get openLoopAnswerDrop => 'ทิ้งไป';

  @override
  String get syncRejectionInvalidDate => 'วันที่บันทึกเสียงไม่ถูกต้อง';

  @override
  String get syncDeleteKeptUploading => 'บางส่วนยังคงอัปโหลดอยู่และถูกเก็บไว้';

  @override
  String get syncRejectionServer => 'เซิร์ฟเวอร์ปฏิเสธ';

  @override
  String get syncRejectionTooLarge => 'ใหญ่เกินไป';

  @override
  String get syncCardUploadsPaused => 'การอัปโหลดหยุดชั่วคราว จะดำเนินต่อโดยอัตโนมัติ';

  @override
  String episodeContinues(Object title) {
    return 'ต่อจาก “$title”';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· ตั้งแต่ $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'โน้ตจะเริ่มเมื่อถอดความฉบับสุดท้ายมาถึง';

  @override
  String livePreviewBehind(Object duration) {
    return 'ถอดความฉบับสุดท้ายตามหลังอยู่ประมาณ $duration';
  }

  @override
  String get livePreviewCatchingUp => 'ถอดความฉบับสุดท้ายกำลังตามมา';

  @override
  String get livePreviewNoEngineBody => 'คำของคุณจะปรากฏที่นี่ในหนึ่งถึงสองนาทีหลังจากพูด';

  @override
  String get livePreviewOnPhoneDivider => 'เมื่อสักครู่ บนโทรศัพท์เครื่องนี้';

  @override
  String get livePreviewTurnOnLiveText => 'เปิดข้อความสด';

  @override
  String get onTheWayUploadsByItself => 'อัปโหลดเองอัตโนมัติ เมื่อถึงแล้ว การสนทนาจะเติมเต็มให้เอง';

  @override
  String get onTheWayUploadsWhenOnline =>
      'จะอัปโหลดเองอัตโนมัติเมื่อคุณกลับมาออนไลน์ เมื่อถึงแล้ว การสนทนาจะเติมเต็มให้เอง';

  @override
  String get onTheWayDayUploading => 'กำลังอัปโหลด';

  @override
  String get onTheWayDayNext => 'ถัดไป';

  @override
  String get onTheWayDayQueued => 'อยู่ในคิว';

  @override
  String get onTheWayNoDate => 'ไม่มีวันที่';

  @override
  String get onTheWayFootnote =>
      'การบันทึกที่ล้มเหลวจะลองใหม่ต่อในเบื้องหลัง ส่วนสิ่งที่เราถอดเสียงไม่ได้จะถูกรายงานถึงเราโดยอัตโนมัติ';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'ยังไม่ได้อัปโหลด $count รายการบันทึก หากลบตอนนี้ รายการเหล่านี้จะหายไป — เปิดแอปค้างไว้เพื่ออัปโหลดให้เสร็จ',
      one: 'ยังไม่ได้อัปโหลด 1 รายการบันทึก หากลบตอนนี้ รายการนี้จะหายไป — เปิดแอปค้างไว้เพื่ออัปโหลดให้เสร็จ',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'ตรวจสอบว่าจะเกิดอะไรขึ้นกับข้อมูลของคุณก่อนออกจากระบบ';

  @override
  String get deletePauseConfirmation => 'พัก Omi แล้ว กลับมาบันทึกต่อเมื่อไรก็ได้';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'การบันทึก $count รายการยังประมวลผลอยู่ โดยจะเก็บไว้ในบัญชีของคุณอีก ',
      one: 'การบันทึก 1 รายการยังประมวลผลอยู่ โดยจะเก็บไว้ในบัญชีของคุณอีก ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days วัน.',
      one: '1 วัน.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'ความทรงจำและบทสนทนาของคุณจะถูกลบหลังจาก $days วัน',
      one: 'ความทรงจำและบทสนทนาของคุณจะถูกลบหลังจาก 1 วัน',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'แอปและการเชื่อมต่อของคุณจะถูกยกเลิกทันที';

  @override
  String get deleteSubscriptionImmediately => 'การสมัครสมาชิกของคุณจะถูกยกเลิกทันที';

  @override
  String get deleteRestoreTitle => 'บัญชีของคุณอยู่ระหว่างรอลบ';

  @override
  String get deleteRestoreSubtitle => 'เปลี่ยนใจแล้วหรือไม่? กู้คืนบัญชีก่อนที่ข้อมูลจะถูกลบ';

  @override
  String get deleteRestoreKeepData => 'กู้คืนความทรงจำและบทสนทนาของคุณ';

  @override
  String get deleteRestoreBillingNotice =>
      'การสมัครสมาชิกของคุณยังคงถูกยกเลิก หลังจากกู้คืนแล้ว ให้เชื่อมต่อแอปและการเชื่อมต่ออีกครั้ง';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'คุณเหลือเวลาอีก $days วันในการกู้คืนบัญชีของคุณ',
      one: 'คุณเหลือเวลาอีก 1 วันในการกู้คืนบัญชีของคุณ',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'กู้คืนบัญชีของฉัน';

  @override
  String get deleteFinishButton => 'ลบให้เสร็จ';

  @override
  String get deleteFinishNowButton => 'ลบบัญชีของฉันทันที';

  @override
  String get deleteFinishNowWarning =>
      'การดำเนินการนี้จะสิ้นสุดช่วงเวลากู้คืน บัญชีและรายการบันทึกทั้งหมดจะถูกลบอย่างถาวร';

  @override
  String get deleteRestoreLessThanDayRemaining => 'คุณเหลือเวลาไม่ถึง 1 วันในการกู้คืนบัญชีของคุณ';

  @override
  String get deleteFinishNowTitle => 'ลบบัญชีของคุณ?';

  @override
  String get syncHealthAlerts => 'การแจ้งเตือนสถานะการซิงค์';

  @override
  String get syncHealthAlertsDescription => 'แจ้งเตือนหาก Omi ไม่ได้ซิงค์การบันทึกเป็นเวลาเกินหนึ่งวัน';

  @override
  String get syncStallAlertTitle => 'Omi ไม่ได้ซิงค์';

  @override
  String syncStallAlertBody(int hours) {
    return 'ไม่มีการบันทึกจาก Omi ของคุณถูกซิงค์เป็นเวลาเกิน $hours ชั่วโมง เปิด Omi เพื่อตรวจสอบการเชื่อมต่อของอุปกรณ์';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi ไม่ได้ซิงค์';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'ไม่มีการบันทึกที่ซิงค์เป็นเวลาเกิน $hours ชั่วโมง';
  }

  @override
  String get yearlySwitchTitle => 'เปลี่ยนเป็นรายปี';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'ประหยัด $amount ต่อปี';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'ประหยัด $amount ต่อปีเมื่อจ่ายรายปี';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'รายปี: ปีแรกเดือนละ $monthly';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'เรียกเก็บรายปี: ปีแรก $price จากนั้นปีละ $yearly';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'แพ็กเกจเดิม จ่ายปีละครั้ง';

  @override
  String get yearlySwitchPlanLabel => 'แพ็กเกจ';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan $price ต่อปี';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'ปีแรก';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return 'เดือนละ $monthly ปีละ $price';
  }

  @override
  String get yearlySwitchDueToday => 'ชำระวันนี้';

  @override
  String get yearlySwitchRenews => 'ต่ออายุ';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date ที่ $price';
  }

  @override
  String get yearlySwitchCreditNote => 'รวมเครดิตสำหรับช่วงที่เหลือของเดือนนี้แล้ว';

  @override
  String get yearlySwitchDeclined => 'การชำระเงินถูกปฏิเสธ คุณยังจ่ายแบบรายเดือนอยู่';

  @override
  String get yearlySwitchFailed => 'เปลี่ยนไม่สำเร็จ คุณยังจ่ายแบบรายเดือนอยู่';

  @override
  String get yearlySwitchPreviewFailed => 'โหลดราคาไม่ได้';

  @override
  String get yearlySwitchUnavailable => 'ตอนนี้แพ็กเกจของคุณยังจ่ายรายปีไม่ได้';

  @override
  String get yearlySwitchDoneTitle => 'ตอนนี้คุณจ่ายแบบรายปีแล้ว';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'เรียกเก็บ $amount วันนี้ ต่ออายุ $date';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'ส่งข้อความในแอป $app หน้าจอนี้จะอัปเดตทันทีที่ Omi ได้รับ';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'ขอรหัสใหม่แล้วส่งจากแอป$app';
  }

  @override
  String get episodeWritingNotes => 'กำลังเขียนบันทึก…';

  @override
  String get homeStepTranscribing => 'กำลังถอดเสียง…';

  @override
  String get episodeWritingNotesDetail => 'กำลังทำบทถอดความให้เสร็จก่อน คุณออกจากหน้านี้ได้';

  @override
  String episodeCoversUpTo(Object time) {
    return 'ครอบคลุมถึง $time · บันทึกฉบับเต็มเมื่อจบ';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'ถอดความถึง $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return 'บันทึกแล้ว $duration';
  }

  @override
  String get liveAudioSavedDetail => 'ผู้พูดและบทถอดความฉบับสุดท้ายจะปรากฏที่นี่ระหว่างอัปโหลด';

  @override
  String get searchNoiseFilter => 'คลิปสั้น';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count บทสนทนา',
      one: '1 บทสนทนา',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ตำแหน่ง',
      one: '1 ตำแหน่ง',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'แสดงทั้งหมด $count';
  }

  @override
  String get reviewChangeSeeEvidence => 'ดูหลักฐาน';

  @override
  String get reviewChangeViewTask => 'ดูงาน';

  @override
  String get dreamReportShadowBanner =>
      'โหมดตัวอย่าง: Dream แสดงสิ่งที่จะเปลี่ยน แต่ยังไม่มีอะไรในบัญชีของคุณเปลี่ยนแปลง';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'อ่านแล้ว $records รายการ · $tokens โทเค็น';
  }

  @override
  String get dreamReportFeedback => 'รายงานให้ทีม Omi แล้ว';

  @override
  String dreamReportPasses(int count, int limit) {
    return 'วันนี้ทำงานแล้ว $count จาก $limit รอบ';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'มี $count การเปลี่ยนแปลงรออยู่',
      one: 'มี 1 การเปลี่ยนแปลงรออยู่',
      zero: 'ไม่มีการเปลี่ยนแปลงที่รออยู่',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ข้ามการเปลี่ยนแปลงเก่า $count รายการ',
      one: 'ข้ามการเปลี่ยนแปลงเก่า 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'เก็บรายงาน $count รายการไว้เพื่อความเป็นส่วนตัว',
      one: 'เก็บรายงาน 1 รายการไว้เพื่อความเป็นส่วนตัว',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → โทรศัพท์';

  @override
  String get syncStepLabelUpload => 'อัปโหลด';

  @override
  String get syncStepLabelTranscribe => 'ถอดเสียง';

  @override
  String get syncDetailsForSupport => 'สำหรับฝ่ายสนับสนุน';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'ถอดและร่างไว้บนมือถือของคุณขณะพูด โน้ตฉบับเต็มจะมาพร้อมกับถอดความฉบับสุดท้าย';

  @override
  String get episodeOnThisPhone => 'บนเครื่องนี้';

  @override
  String get livePreviewNoEngineTitle => 'กำลังบันทึกอย่างปลอดภัย';

  @override
  String get onTheWayDetailsForSupport => 'รายละเอียดสำหรับฝ่ายสนับสนุน';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ซ่อนคลิปสั้นไว้ $count รายการ',
      one: 'ซ่อนคลิปสั้นไว้ 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'แสดง';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ซ่อนคลิปสั้น $count รายการ',
      one: 'ซ่อนคลิปสั้น 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'ใช้กับทั้งการบันทึก';

  @override
  String get speakerSelectionChanged => 'ผู้พูดเปลี่ยนไปแล้ว โปรดเลือกบรรทัดอีกครั้ง';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'การบันทึกใหญ่เกินไป เลือกบรรทัดให้น้อยลงในหนึ่งบทสนทนา',
        'partial': 'บันทึกบางบรรทัดแล้ว เลือกบรรทัดที่เหลือแล้วลองอีกครั้ง',
        'other': 'บันทึกบางบรรทัดแล้ว เลือกบรรทัดที่เหลือแล้วลองอีกครั้ง',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'เปลี่ยนชื่อ $count บรรทัดในบทสนทนาที่มีอยู่เท่านั้น',
      one: 'เปลี่ยนชื่อ 1 บรรทัดในบทสนทนาที่มีอยู่เท่านั้น',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'บรรทัดอื่นของเสียงนี้ (ยังไม่ยืนยันขอบเขตการบันทึก)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'กำลังดำเนินการให้เสร็จ…';

  @override
  String get buildAndShareApp => 'สร้างและแชร์แอปที่คุณกำหนดเอง';

  @override
  String get membersAndCounting => '8000+ สมาชิกและนับเพิ่มขึ้นเรื่อยๆ';

  @override
  String get privacyIntro =>
      'ที่ Omi เรามุ่งมั่นในการปกป้องความเป็นส่วนตัวของคุณ หน้านี้ช่วยให้คุณสามารถควบคุมวิธีการจัดเก็บและใช้ข้อมูลของคุณได้';

  @override
  String get dataProtectionDesc =>
      'ข้อมูลของคุณได้รับการรักษาความปลอดภัยโดยค่าเริ่มต้นด้วยการเข้ารหัสที่แข็งแกร่ง ตรวจสอบการตั้งค่าและตัวเลือกความเป็นส่วนตัวในอนาคตด้านล่าง';

  @override
  String get transcriptionConfig => 'กำหนดค่าผู้ให้บริการ STT';

  @override
  String get importDataConfig => 'นำเข้าข้อมูลจากแหล่งอื่น';

  @override
  String get understandingSubtitle => 'คำที่เข้าใจจากบทสนทนาของคุณ';

  @override
  String get rememberingSubtitle => 'ข้อเท็จจริงและรายละเอียดที่จำไว้ให้คุณ';

  @override
  String get debugLogsDesc => 'ช่วยวินิจฉัยปัญหา';

  @override
  String get deleteKnowledgeGraphMessage =>
      'นี่จะลบข้อมูลกราฟความรู้ที่สร้างขึ้นทั้งหมด (โหนดและการเชื่อมต่อ) ความทรงจำเดิมของคุณจะยังคงปลอดภัย กราฟจะถูกสร้างขึ้นใหม่เมื่อเวลาผ่านไปหรือเมื่อมีคำขอครั้งถัดไป';

  @override
  String get deleteKnowledgeGraphDesc => 'ล้างโหนดและการเชื่อมต่อทั้งหมด';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'เมื่อโมเดลของเราดีขึ้น เราสามารถให้ผลการถอดเสียงที่ดีขึ้นสำหรับการบันทึกของคุณ';

  @override
  String get bestInClassTranscription => 'การถอดเสียงชั้นนำโดยไม่ต้องตั้งค่า';

  @override
  String get optimizedForConversation => 'เหมาะสำหรับบทสนทนา';

  @override
  String get highAccuracy => 'ความแม่นยำสูง';

  @override
  String get privacyFirst => 'ความเป็นส่วนตัวเป็นอันดับแรก';

  @override
  String get keepGoing => 'ทำต่อไป คุณทำได้ดีมาก';

  @override
  String get personalGrowthJourney => 'การเดินทางพัฒนาตนเองของคุณกับ AI ที่ฟังทุกคำพูดของคุณ';

  @override
  String get memoryAllowUse => 'อนุญาตให้ใช้';

  @override
  String get memoryDontUse => 'ไม่ต้องใช้';

  @override
  String get alwaysInContext => 'อยู่ในบริบทเสมอ';

  @override
  String get firmwareBatteryAbove15 => 'แบตเตอรี่เหนือ 15%';

  @override
  String get configureSttProvider => 'กำหนดค่าผู้ให้บริการ STT';

  @override
  String get clearAllNodesAndConnections => 'ล้างโหนดและการเชื่อมต่อทั้งหมด';

  @override
  String get welcomeToOmiDescription =>
      'ยินดีต้อนรับสู่ Omi! คู่หูAIของคุณพร้อมที่จะช่วยเหลือคุณในการสนทนา งาน และอื่นๆ';

  @override
  String get conversationsProcessedAutomatically => 'การสนทนาได้รับการประมวลผลโดยอัตโนมัติ';

  @override
  String get getInsightsInstantly => 'รับข้อมูลเชิงลึกและสรุปได้ทันที';

  @override
  String get dailyScoreDescription => 'คะแนนที่ช่วยให้คุณ\nโฟกัสกับการปฏิบัติงานได้ดีขึ้น';

  @override
  String get startConversation => 'เริ่มการสนทนาและปล่อยให้มนต์ขลังเริ่มต้น';

  @override
  String get wearableAiCompanion => 'เพื่อน AI สวมใส่ได้';

  @override
  String get organizeAndControlMemories => 'จัดระเบียบและควบคุมความทรงจำของคุณ';

  @override
  String get setAllMemoriesToPrivate => 'ตั้งค่าความทรงจำทั้งหมดเป็นส่วนตัว';

  @override
  String get setAllMemoriesToPublic => 'ตั้งค่าความทรงจำทั้งหมดเป็นสาธารณะ';

  @override
  String get selectPreferredLanguageForBestExperience => 'เลือกภาษาที่คุณต้องการสำหรับประสบการณ์ Omi ที่ดีที่สุด';

  @override
  String get enableFeaturesForBestExperience => 'เปิดใช้งานฟีเจอร์เพื่อประสบการณ์ Omi ที่ดีที่สุดบนอุปกรณ์ของคุณ';

  @override
  String get deliveryTimeDescription => 'เวลาที่จะรับสรุปรายวัน';

  @override
  String get configureSTTProvider => 'กำหนดค่าผู้ให้บริการ STT';

  @override
  String get setConversationEndDescription => 'กำหนดเวลาที่การสนทนาสิ้นสุดโดยอัตโนมัติ';

  @override
  String get clearNodesDescription => 'ล้างโหนดและการเชื่อมต่อทั้งหมด';

  @override
  String get deleteKnowledgeGraphWarning =>
      'การดำเนินการนี้จะลบข้อมูลกราฟความรู้ที่ได้รับทั้งหมด ความทรงจำต้นฉบับของคุณจะยังคงปลอดภัย';

  @override
  String get createAndShareYourApp => 'สร้างและแชร์แอปของคุณ';

  @override
  String get e2eeDescription =>
      'การเข้ารหัสแบบ end-to-end เป็นมาตรฐานทองคำสำหรับความเป็นส่วนตัว เมื่อเปิดใช้งาน ข้อมูลของคุณจะถูกเข้ารหัสบนอุปกรณ์ของคุณก่อนที่จะส่งไปยังเซิร์ฟเวอร์ของเรา ซึ่งหมายความว่าไม่มีใคร แม้แต่ Omi สามารถเข้าถึงเนื้อหาของคุณได้';

  @override
  String get secureEncryptionDescription =>
      'ข้อมูลของคุณถูกเข้ารหัสด้วยคีย์ที่ไม่ซ้ำกันสำหรับคุณบนเซิร์ฟเวอร์ของเรา ซึ่งโฮสต์บน Google Cloud ซึ่งหมายความว่าเนื้อหาดิบของคุณไม่สามารถเข้าถึงได้โดยใครก็ตาม รวมถึงพนักงาน Omi หรือ Google โดยตรงจากฐานข้อมูล';

  @override
  String get e2eeCardDescription =>
      'เปิดใช้งานเพื่อความปลอดภัยสูงสุดที่มีเพียงคุณเท่านั้นที่สามารถเข้าถึงข้อมูลของคุณ แตะเพื่อเรียนรู้เพิ่มเติม';

  @override
  String get yourOmiUnleashed => 'Omi ของคุณ ปลดปล่อย ไปสู่ Unlimited เพื่อความเป็นไปได้ไม่สิ้นสุด';

  @override
  String get privacyIntroText =>
      'ที่ Omi เราให้ความสำคัญกับความเป็นส่วนตัวของคุณอย่างจริงจัง เราต้องการมีความโปร่งใสเกี่ยวกับข้อมูลที่เรารวบรวมและวิธีการใช้งาน นี่คือสิ่งที่คุณต้องรู้:';

  @override
  String get commitmentText =>
      'เรามุ่งมั่นที่จะใช้ข้อมูลที่เรารวบรวมเพียงเพื่อทำให้ Omi เป็นผลิตภัณฑ์ที่ดีขึ้นสำหรับคุณ ความเป็นส่วนตัวและความไว้วางใจของคุณเป็นสิ่งสำคัญที่สุดสำหรับเรา';

  @override
  String get thankYouText =>
      'ขอบคุณที่เป็นผู้ใช้ที่มีคุณค่าของ Omi หากคุณมีคำถามหรือข้อกังวลใดๆ โปรดติดต่อเราที่ team@basedhardware.com';

  @override
  String get knowledgeGraphDeleteDescription =>
      'การดำเนินการนี้จะลบข้อมูลกราฟความรู้ที่ได้มาทั้งหมด (โหนดและการเชื่อมต่อ) ความทรงจำดั้งเดิมของคุณจะยังคงปลอดภัย กราฟจะถูกสร้างขึ้นใหม่เมื่อเวลาผ่านไปหรือเมื่อมีการร้องขอครั้งต่อไป';

  @override
  String get howPeopleWorks =>
      'เมื่อสร้างบุคคลแล้ว คุณสามารถไปที่การถอดเสียงบทสนทนาและกำหนดส่วนที่เกี่ยวข้องให้พวกเขา ด้วยวิธีนี้ Omi จะสามารถจดจำเสียงพูดของพวกเขาได้เช่นกัน!';

  @override
  String get buildAndShareYourCustomApp => 'สร้างและแชร์แอปที่กำหนดเอง';

  @override
  String get onboardingChooseYourPreference => 'เลือกการตั้งค่าของคุณ';

  @override
  String get onboardingGrantRequiredAccess => 'ให้สิทธิ์การเข้าถึงที่จำเป็น';

  @override
  String get apiEnvironmentDescription => 'เลือกเซิร์ฟเวอร์ที่จะเชื่อมต่อ';

  @override
  String get phoneCallsUpsellFeature4 => 'สายของคุณยังคงเป็นส่วนตัวและปลอดภัย';

  @override
  String get omisStorageDesc =>
      'เมื่อ Omi ของคุณไม่ได้เชื่อมต่อกับโทรศัพท์ มันจะเก็บเสียงไว้ในหน่วยความจำภายใน คุณจะไม่สูญเสียการบันทึกใดๆ';

  @override
  String get permissionsSetupDescription => 'เปิดใช้งานสิทธิ์บางอย่างเพื่อให้ Omi ทำงานได้อย่างเต็มที่';

  @override
  String get architectSubtitle => 'AI ขั้นสูง — แชทนับพัน + ระบบอัตโนมัติ';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current จาก $total';
  }

  @override
  String get newestFirst => 'ใหม่สุดก่อน';

  @override
  String get backgroundModeNote => 'ขณะนี้ใช้ได้กับอุปกรณ์ Omi เท่านั้น และกำลังพัฒนาอย่างต่อเนื่อง';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'ไม่ได้บันทึก ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'ตรวจสอบเสียงจากสองวันที่ผ่านมาแบบรวดเร็ว';

  @override
  String transcriptionsPendingCount(int count) {
    return 'การถอดเสียงที่รออยู่ $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi ไม่ส่งเสียง — แตะเพื่อเชื่อมต่อใหม่';

  @override
  String get capturePendantDisconnectedDetail =>
      'จี้ของคุณขาดการเชื่อมต่อกับโทรศัพท์เครื่องนี้ Omi จะเชื่อมต่อใหม่เองเมื่อจี้เปิดอยู่และอยู่ใกล้ ทุกอย่างที่บันทึกไว้ก่อนหน้านี้ปลอดภัย';

  @override
  String get capturePendantDisconnectedShort => 'Omi จะเชื่อมต่อใหม่เอง';

  @override
  String pinPersonSubtitle(String name) {
    return 'เก็บ $name ไว้ และคาดว่าจะเจอในบทสนทนาของคุณ';
  }

  @override
  String get pinPersonHonestLine => 'Omi จะถามก่อนจับคู่เสียงที่ใกล้เคียงกัน';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'ตอบใช่จะเพิ่มความมั่นใจของ $name';
  }

  @override
  String get localCopiesSection => 'สำเนาในเครื่อง';

  @override
  String get forYou => 'สำหรับคุณ';

  @override
  String get stopThese => 'หยุดรายการแบบนี้';

  @override
  String get addToTasks => 'เพิ่มไปยังงาน';

  @override
  String get showInTranscript => 'แสดงบทถอดเสียง';

  @override
  String tentativeTaskDueDate(String date) {
    return 'กำหนดส่งประมาณ $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'กำหนดส่งโดยประมาณ $date';
  }

  @override
  String get openTask => 'เปิดงาน';

  @override
  String get completeTask => 'ทำงานให้เสร็จ';

  @override
  String get reopenTask => 'เปิดงานอีกครั้ง';

  @override
  String get addingToTasks => 'กำลังเพิ่มไปยังงาน';

  @override
  String get taskAddedToTasks => 'สร้างงานแล้ว';

  @override
  String get completedStatus => 'เสร็จสิ้น';

  @override
  String get notCompletedStatus => 'รอดำเนินการ';

  @override
  String get referralAffiliate => 'โปรแกรมพันธมิตร';

  @override
  String get referralCampaignTerms =>
      'เพื่อนรับส่วนลดอุปกรณ์ Omi 10% การซื้อของเพื่อนต่างคน 2 คนแรกปลดล็อก Pro 2 เดือน การซื้อของเพื่อนต่างคนอีก 3 คนปลดล็อกเพิ่ม 3 เดือน สูงสุด 5 คน รวม 5 เดือน';

  @override
  String referralMilestone(int months, int count, int target) {
    return 'Pro $months เดือน · ซื้อ $count/$target ครั้ง';
  }

  @override
  String get referralClaim => 'รับรางวัล';

  @override
  String referralClaimed(int months) {
    return 'รับ Pro แล้ว $months เดือน';
  }

  @override
  String get referralRewardPending => 'รางวัลจะเก็บไว้จนกว่าการสมัครแบบชำระเงินจะสิ้นสุด';

  @override
  String get referralCampaignTitle => 'แนะนำ Omi รับ Pro ฟรี';

  @override
  String get referralCampaignSubtitle => 'เพื่อนได้ส่วนลด Omi 10% คุณได้ Pro สูงสุด 5 เดือน';

  @override
  String get referralShareInvite => 'แชร์คำเชิญ';

  @override
  String get referralYourRewards => 'รางวัลของคุณ';

  @override
  String get referralRewardFirstTitle => 'Pro 2 เดือน';

  @override
  String get referralRewardFirstDetail => 'เมื่อเพื่อน 2 คนซื้อ Omi';

  @override
  String get referralRewardSecondTitle => 'อีก 3 เดือน';

  @override
  String get referralRewardSecondDetail => 'เมื่อเพื่อนอีก 3 คนซื้อ';

  @override
  String get referralClaimShort => 'รับ';

  @override
  String get paymentDeclinedTitle => 'บัตรของคุณถูกปฏิเสธ';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'อัปเดตบัตร หรือกลับมาใช้ $plan ในราคา $price ต่อเดือน';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'การชำระเงินรายปีจำนวน $yearly ของคุณไม่สำเร็จ ตั้งแต่วันที่ $date เป็นต้นไป เราจะย้ายคุณไปยังแพ็กเกจรายเดือนในราคา $monthly ต่อเดือน อัปเดตบัตรของคุณเพื่อใช้แพ็กเกจรายปีต่อ หรือยกเลิกได้ที่ $settings';
  }

  @override
  String get monthlyMoveTitle => 'ตอนนี้คุณใช้แพ็กเกจรายเดือนแล้ว';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'เมื่อวันที่ $date เรียกเก็บเงิน $price และจะต่ออายุทุกเดือน ยกเลิกได้ที่ $settings หากต้องการขอเงินคืน โปรดเขียนถึง $email';
  }

  @override
  String get trialChargeDeclinedMessage => 'แพ็กเกจ Omi ของคุณยังไม่เริ่ม อัปเดตบัตรเพื่อเปิดใช้งาน';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'อัปเดตบัตรเพื่อใช้ $plan ต่อไป';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'อัปเดตบัตรเพื่อกลับมาใช้ $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'มีงานที่เชื่อมโยง';

  @override
  String get hasTasksFilter => 'มีงาน';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'ติดตั้งอัปเดตไม่สำเร็จ จี้ของคุณยังใช้งานได้ด้วยเฟิร์มแวร์ปัจจุบัน ($version) โปรดติดต่อฝ่ายสนับสนุนแทนการลองอัปเดตซ้ำ';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'เปลี่ยนเป็นรายเดือน';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan $price ต่อเดือน';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'แทนที่ค่าบริการรายปี $yearly ที่ยังไม่ได้ชำระ ต่ออายุทุกเดือน ยกเลิกได้ทุกเมื่อ';
  }

  @override
  String get monthlySwitchDeclined => 'การชำระเงินถูกปฏิเสธ แพ็กเกจของคุณไม่เปลี่ยนแปลง';

  @override
  String get monthlySwitchUnavailable => 'ตอนนี้ยังเปลี่ยนไม่ได้ อัปเดตบัตรแทน';

  @override
  String get monthlySwitchDoneTitle => 'ตอนนี้คุณจ่ายแบบรายเดือนแล้ว';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'ชำระ $price แล้ววันนี้ ต่ออายุทุกเดือน';
  }

  @override
  String get processingDeleteScopeChanged => 'รายการที่กำลังประมวลผลเปลี่ยนไป โปรดตรวจสอบรายการแล้วลองอีกครั้ง';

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
      other: '$limitString นาทีฟรี',
      one: '$limitString นาทีฟรี',
    );
    return 'ใช้ไปแล้ว $usedString จาก $_temp0';
  }

  @override
  String freeMinutesResets(String date) {
    return 'รีเซ็ต $date';
  }

  @override
  String get freeCapBody => 'การถอดเสียงฟรีบนคลาวด์ของคุณหยุดชั่วคราว';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'ถอดเสียงบนคลาวด์ไม่จำกัด';

  @override
  String get freeCapProAccuracy => 'แม่นยำที่สุด';

  @override
  String get freeCapProWaiting => 'ถอดเสียงไฟล์บันทึกที่รออยู่';

  @override
  String get planChoiceRowTitle => 'เลือกวิธีถอดเสียงต่อ';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro หรือบนโทรศัพท์นี้';

  @override
  String get freeCapPhoneSubtitle => 'ฟรี เปิดใช้ไว้จนกว่าคุณจะเปลี่ยนกลับ';

  @override
  String get transcribingOnThisPhone => 'กำลังถอดเสียงบนโทรศัพท์เครื่องนี้';

  @override
  String get getPro => 'รับ Pro';

  @override
  String get unlock => 'ปลดล็อก';

  @override
  String get transcribeWith => 'ถอดเสียงด้วย';

  @override
  String get omiCloud => 'คลาวด์ Omi';

  @override
  String get thisPhone => 'โทรศัพท์เครื่องนี้';

  @override
  String get onDeviceReady => 'พร้อม';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'เหลือ $left จาก $limit นาที · รีเซ็ต $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return 'มีนาทีคลาวด์ $minutes นาที';
  }

  @override
  String get switchBack => 'เปลี่ยนกลับ';

  @override
  String get setUpThisPhone => 'ตั้งค่าโทรศัพท์เครื่องนี้';

  @override
  String get speechRecognition => 'การรู้จำเสียงพูด';

  @override
  String get audioStaysOnPhone => 'เสียงอยู่ในโทรศัพท์ของคุณ';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'ดาวน์โหลด $size MB';
  }

  @override
  String get downloadNow => 'ดาวน์โหลดเลย';

  @override
  String get onWifiLater => 'ภายหลังผ่าน Wi-Fi';

  @override
  String get conversationWritingSummary => 'กำลังเขียนสรุปของคุณ…';

  @override
  String get onTheWayServerWork => 'งานที่เซิร์ฟเวอร์รายงาน';

  @override
  String get finishNothingToProcess => 'ยังไม่มีอะไรให้ประมวลผล';

  @override
  String get finishStillProcessing => 'ยังประมวลผลอยู่ จะแสดงที่หน้าหลัก';

  @override
  String get finishBackToHome => 'กลับไปหน้าหลัก';

  @override
  String get conversationSummaryWhenItEnds => 'สรุปเมื่อการสนทนานี้จบลง';

  @override
  String get deviceUploadsWaitingOnServer => 'อัปโหลดที่กำลังรออยู่บนเซิร์ฟเวอร์';

  @override
  String get syncSectionUploaded => 'อัปโหลดแล้ว';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'เสียงของคุณปลอดภัยบนอุปกรณ์หรือโทรศัพท์ของคุณ';

  @override
  String conversationSummaryThrough(String time) {
    return 'สรุปถึง $time';
  }

  @override
  String get conversationRecentTranscript => 'บทถอดความล่าสุด';

  @override
  String get finishAlreadySaved => 'บันทึกเสร็จแล้ว อยู่ที่หน้าหลัก';

  @override
  String get finishAudioNotReceived => 'เสียงยังอยู่ระหว่างทาง';

  @override
  String get finishFailedOffline => 'ไม่สำเร็จ แต่เสียงของคุณปลอดภัย';

  @override
  String get finishFailed => 'ไม่สำเร็จ แต่เสียงของคุณปลอดภัย';

  @override
  String get micBlockedCannotRecord => 'อนุญาตไมโครโฟนเพื่อบันทึกเสียง';

  @override
  String get couldNotStartRecording => 'เริ่มการบันทึกเสียงไม่สำเร็จ';

  @override
  String get restorePurchasesFailed => 'ตรวจสอบแพ็กเกจของคุณไม่สำเร็จ';

  @override
  String get firmwareCheckFailed => 'ตรวจสอบอัปเดตไม่สำเร็จ';

  @override
  String get conversationStillPublic => 'ยังแชร์ผ่านลิงก์อยู่';

  @override
  String get goalSaveFailed => 'บันทึกเป้าหมายของคุณไม่สำเร็จ';

  @override
  String get goalDeleteFailed => 'ลบไม่สำเร็จ เป้าหมายถูกคืนกลับมาแล้ว';

  @override
  String get goalsLoadFailed => 'โหลดเป้าหมายของคุณไม่สำเร็จ';

  @override
  String get missingTargetEndedRecording => 'การบันทึกนั้นจบแล้ว';

  @override
  String get missingTargetMemory => 'ความทรงจำนั้นไม่มีแล้ว';

  @override
  String get missingTargetTask => 'งานนั้นไม่มีแล้ว';

  @override
  String get missingTargetConversation => 'เปิดบทสนทนานี้ไม่สำเร็จ';

  @override
  String get couldNotRefreshConversations => 'รีเฟรชไม่สำเร็จ';

  @override
  String get connectDeviceForOfflineSync => 'เชื่อมต่อ Omi ของคุณเพื่อซิงก์';

  @override
  String get useDifferentAccountMessage => 'คุณจะออกจากระบบ และการตั้งค่า Omi ของโทรศัพท์เครื่องนี้จะถูกรีเซ็ต';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'ไม่พบแว่น เปิดอยู่ไหม';

  @override
  String get couldNotMoveTask => 'ย้ายงานไม่สำเร็จ';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ลบแล้ว มีงานที่ล็อกไว้ $count รายการที่ยังเก็บไว้',
      one: 'ลบแล้ว มีงานที่ล็อกไว้ 1 รายการที่ยังเก็บไว้',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'บันทึกการเปลี่ยนแปลงนี้ไม่สำเร็จ';

  @override
  String get couldNotLoadNotificationSettings => 'โหลดการตั้งค่าของคุณไม่สำเร็จ';

  @override
  String get waitForOmiToFinish => 'รอให้ Omi เสร็จก่อน';

  @override
  String get voiceNoteTooShort => 'สั้นเกินไป กดค้างเพื่อบันทึกเสียง';

  @override
  String get submitAppMissingFields => 'เพิ่มชื่อ คำอธิบาย รูปภาพ หมวดหมู่ และความสามารถก่อนส่ง';

  @override
  String get appSetupNotFinished => 'การตั้งค่ายังไม่เสร็จสมบูรณ์';

  @override
  String get finishNothingKeptTitle => 'ไม่มีอะไรต้องเก็บ';

  @override
  String get submitAppFinishDetails => 'กรอกรายละเอียดความสามารถและราคาด้านบนให้ครบก่อนส่ง';

  @override
  String get finishNothingNew => 'ยังไม่มีอะไรใหม่';

  @override
  String get takingLongerThanUsual => 'ใช้เวลานานกว่าปกติ จะอยู่ในหน้าหลักเร็ว ๆ นี้';

  @override
  String get couldNotCheckOnIt => 'ตรวจสอบไม่สำเร็จ ลองอีกครั้ง';

  @override
  String get upgradeToOpenThisOne => 'อัปเกรดเพื่อเปิดบทสนทนานี้';

  @override
  String get missingTargetConversationGone => 'บทสนทนานั้นถูกลบไปแล้ว';

  @override
  String get cantConnectRightNow => 'เชื่อมต่อไม่ได้ในตอนนี้';

  @override
  String get loadOlderFailed => 'โหลดรายการเก่ากว่าไม่สำเร็จ แตะเพื่อลองอีกครั้ง';

  @override
  String listeningWithDuration(String duration) {
    return 'กำลังฟัง · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'รอให้จบก่อนจึงจะเปลี่ยนได้';

  @override
  String get finishedSummaryReady => 'สรุปพร้อมแล้ว';

  @override
  String get writingSummaryStatus => 'กำลังเขียนสรุป…';

  @override
  String get stillWorkingOnIt => 'ยังดำเนินการอยู่';

  @override
  String get deviceReadyToUse => 'พร้อมใช้งาน';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'เฟิร์มแวร์ของอุปกรณ์คุณเก่าเกินไปสำหรับการอัปเดตนี้ ติดต่อฝ่ายสนับสนุนเพื่อขอความช่วยเหลือในการอัปเดตอุปกรณ์';

  @override
  String get firmwareUpdateAppRequired =>
      'การอัปเดตเฟิร์มแวร์นี้ต้องใช้แอป Omi เวอร์ชันใหม่กว่า อัปเดตแอปจากร้านค้าแอปของคุณ แล้วตรวจสอบอีกครั้ง';

  @override
  String get quietPayerTitle => 'ไม่มีการบันทึกมา 5 วัน';

  @override
  String get quietPayerMessage => 'ตรวจสอบ Omi ของคุณ';

  @override
  String get quietPayerCheck => 'ตรวจสอบ';

  @override
  String get playManageSubscription => 'จัดการการสมัครสมาชิก';

  @override
  String get playBilledByGoogle => 'เรียกเก็บเงินผ่าน Google Play';

  @override
  String get playPurchasePending => 'การชำระเงินรอดำเนินการ Omi Pro จะเริ่มเมื่อ Google Play ยืนยัน';

  @override
  String get playRestoreOtherSignIn =>
      'Omi Pro ของคุณอยู่ในอีกบัญชีหนึ่ง ลงชื่อเข้าใช้ด้วยบัญชีที่ใช้ซื้อหรือติดต่อฝ่ายสนับสนุน';

  @override
  String get playRestoreUnavailable => 'ยืนยันการซื้อไม่ได้ ลองอีกครั้งหรือติดต่อฝ่ายสนับสนุน';

  @override
  String get playRestoreSwitch => 'เปลี่ยนบัญชี';

  @override
  String get playRestoreSupport => 'ติดต่อฝ่ายสนับสนุน';

  @override
  String get playPurchaseOtherAccount => 'การซื้อใน Google Play นี้เป็นของบัญชี Omi อื่น';

  @override
  String get playPurchaseNotConfirmed => 'ยังยืนยันการซื้อไม่ได้ เราจะลองอีกครั้งโดยอัตโนมัติ';

  @override
  String get playRenewalTerms =>
      'ต่ออายุอัตโนมัติในราคาที่แสดงจนกว่าคุณจะยกเลิก จัดการหรือยกเลิกได้ทุกเมื่อใน Google Play';

  @override
  String get playPaidAppUnavailable => 'ไม่พร้อมใช้งานบน Android';

  @override
  String get pageNotAvailableInApp => 'หน้านี้ไม่พร้อมใช้งานในแอป';

  @override
  String get shopOrderPlacedCheckEmail => 'สั่งซื้อแล้ว ตรวจสอบอีเมลเพื่อดูการยืนยัน';

  @override
  String get prepaidCodeOnlyEntry => 'แลกรหัสแบบชำระล่วงหน้า';

  @override
  String get prepaidCodeOnlyDiscountError => 'ที่นี่สามารถแลกได้เฉพาะรหัสที่ชำระเงินล่วงหน้าเต็มจำนวนแล้วเท่านั้น';

  @override
  String get prepaidCodeEntry => 'มีโค้ดไหม?';

  @override
  String get prepaidCodeTitle => 'แลกโค้ด';

  @override
  String get prepaidCodeFieldHint => 'ป้อนโค้ดของคุณ';

  @override
  String get prepaidCodeRedeem => 'แลก';

  @override
  String get prepaidCodeRedeemed => 'แลกโค้ดแล้ว';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'โค้ดนี้ไม่ถูกต้อง โปรดตรวจสอบแล้วลองอีกครั้ง',
        'used': 'โค้ดนี้ถูกใช้ไปแล้ว',
        'expired': 'โค้ดนี้หมดอายุแล้ว',
        'hasPlan': 'คุณมีแพ็กเกจอยู่แล้ว โค้ดของคุณยังไม่ถูกใช้ แลกโค้ดนี้ได้หลังแพ็กเกจของคุณสิ้นสุด',
        'notPrepaid': 'ไม่สามารถแลกโค้ดนี้ที่นี่ได้ ใช้โค้ดนี้เมื่อคุณเลือกแพ็กเกจ',
        'notEligible': 'ไม่สามารถใช้โค้ดนี้กับบัญชีนี้ได้',
        'rateLimited': 'ลองหลายครั้งเกินไป โปรดลองใหม่ภายหลัง',
        'other': 'เกิดข้อผิดพลาด โปรดลองอีกครั้ง',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'เรียกเก็บเงินผ่าน omi.me ยกเลิกได้ที่นี่ทุกเมื่อ';

  @override
  String get playStripeBilledOnWebShort => 'เรียกเก็บเงินผ่าน omi.me';

  @override
  String playStripePlanPaused(String plan) {
    return 'แพ็กเกจ $plan ของคุณหยุดชั่วคราวอยู่';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'อุปกรณ์ของคุณใช้เฟิร์มแวร์เวอร์ชันล่าสุดที่รองรับอยู่แล้ว';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'ซิงค์ไฟล์บันทึกเสียงของคุณก่อน';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'ไฟล์บันทึกเสียงบางส่วนยังอยู่ในอุปกรณ์ของคุณ รอให้ซิงค์ไปยังโทรศัพท์เสร็จก่อน แล้วจึงเริ่มการอัปเดต';

  @override
  String get deleteFromServerTitle => 'ลบทุกที่ใช่ไหม';

  @override
  String get deleteFromServerMessage =>
      'การบันทึกนี้อัปโหลดแล้วแต่ยังไม่ได้ถอดเสียง การลบจะลบสำเนาบนเซิร์ฟเวอร์ของ Omi อย่างถาวรด้วย จึงจะไม่ถูกถอดเสียงอีกเลย การดำเนินการนี้ไม่สามารถย้อนกลับได้';

  @override
  String get deletedRecordingAlreadyTranscribed => 'ถอดเสียงแล้ว ลบบทสนทนาของรายการนี้เพื่อนำออก';

  @override
  String get deletedRecordingWillBeProcessed => 'ระบบจะประมวลผลการบันทึกนี้ต่อไป คุณสามารถลบการสนทนาได้เมื่อปรากฏขึ้น';

  @override
  String get deleteRecordingKeepsConversation =>
      'การลบจากที่นี่จะนำสำเนาออกจากโทรศัพท์ การสนทนาจากการบันทึกที่ถอดเสียงแล้วจะยังคงอยู่';

  @override
  String get batteryRestartToRefresh => 'รีสตาร์ท Omi เพื่อรีเฟรช';

  @override
  String get transcriptHoldLineHint => 'แตะบรรทัดค้างไว้เพื่อตั้งชื่อผู้พูด';

  @override
  String get experimentalDesign => 'ดีไซน์ทดลอง';

  @override
  String get experimentalDesignDescription => 'ลองใช้ดีไซน์ใหม่ก่อนเปิดตัว';

  @override
  String get endConversationShort => 'จบ';

  @override
  String get storageUploadedTitle => 'อัปโหลดแล้ว';

  @override
  String get storageUploadedSubtitle => 'ถอดความแล้ว ลบสำเนาในโทรศัพท์ได้โดยไม่สูญเสียอะไรเลย';

  @override
  String get storageFreeUpSpace => 'เพิ่มพื้นที่ว่าง';

  @override
  String get storageNotUploadedTitle => 'ยังไม่ได้อัปโหลด';

  @override
  String get storageNotUploadedWarning => 'การลบจะทำให้เสียงนี้หายถาวร';

  @override
  String get storageDeleteEverything => 'ลบทั้งหมด';

  @override
  String storageFreeUpTitle(String duration) {
    return 'เพิ่มพื้นที่ว่าง $duration?';
  }

  @override
  String get storageFreeUpMessage => 'จะลบสำเนาเสียงที่ถอดความแล้วในโทรศัพท์เครื่องนี้ บทสนทนาของคุณจะยังอยู่';

  @override
  String get storageDeletePendingMessage =>
      'เสียงนี้ยังไม่ได้อัปโหลด จึงกู้คืนไม่ได้ ระบบจะหยุดซิงค์ชั่วคราวระหว่างการลบ';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'ลบเสียงทั้งหมด $duration?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'รวมเสียง $duration ที่ยังไม่ได้อัปโหลดและกู้คืนไม่ได้ ระบบจะหยุดซิงค์ชั่วคราวระหว่างการลบ';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'จะลบไฟล์บันทึกเสียงทั้งหมดที่เก็บไว้ในโทรศัพท์เครื่องนี้ บทสนทนาของคุณจะยังอยู่';

  @override
  String get storageClearStopping => 'กำลังหยุดซิงค์…';

  @override
  String storageClearDeleting(String progress) {
    return 'กำลังลบ… $progress';
  }

  @override
  String get storageClearVerifying => 'กำลังตรวจสอบส่วนที่เหลืออยู่…';

  @override
  String storageClearDone(String duration) {
    return 'ลบแล้ว $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'ลบแล้ว $deleted แต่ $remaining ลบไม่สำเร็จ';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration ยังอยู่ใน Omi ของคุณ เชื่อมต่อแล้วลองอีกครั้ง';
  }

  @override
  String get storageClearFailed => 'ลบไม่สำเร็จ กรุณาลองใหม่';

  @override
  String get syncDetailsBeingChecked => 'สำเนาสำรองของบทสนทนาที่บันทึกแล้ว';

  @override
  String get consentPromisesTitle => 'บทสนทนาของคุณยังคงเป็นของคุณ';

  @override
  String get consentPromiseEncrypted => 'เข้ารหัสทั้งระหว่างส่งและขณะจัดเก็บ';

  @override
  String get consentPromiseOpenSource => 'Omi เป็นโอเพนซอร์ส ทุกคนจึงตรวจสอบได้ว่าทำอะไรบ้าง';

  @override
  String get consentPromiseDeleteAnytime => 'ลบบทสนทนาใดก็ได้ หรือข้อมูลทั้งหมดของคุณ ได้ทุกเมื่อ';

  @override
  String get consentPromiseNoTraining => 'พาร์ตเนอร์ AI ของเราไม่นำบทสนทนาของคุณไปฝึกโมเดล';

  @override
  String get permissionPrimingBlocked => 'ปิดสิ่งนี้ไว้ในการตั้งค่า เปิดที่นั่นเพื่อใช้งาน';

  @override
  String get permissionPrimingNotificationsTitle => 'รับการติดตามผลทันทีที่พร้อม';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi ส่งสรุปบทสนทนา การเตือนงาน และคำตอบจากแอปของคุณ คุณเปลี่ยนได้ทุกเมื่อในการตั้งค่า';

  @override
  String get permissionPrimingNotificationsCta => 'อนุญาตการแจ้งเตือน';

  @override
  String get permissionPrimingNotificationsSample => 'แชตของคุณกับ Sam: มีการติดตามผล 3 รายการที่ต้องส่ง';

  @override
  String get permissionPrimingLocationTitle => 'จำได้ว่าเรื่องต่าง ๆ เกิดขึ้นที่ไหน';

  @override
  String get permissionPrimingLocationBody =>
      'Omi ใช้ตำแหน่งของคุณเพื่อบันทึกว่าการสนทนาเกิดขึ้นที่ใด และใช้ AI และการค้นหาเว็บเพื่อตอบคำถามเกี่ยวกับพื้นที่ของคุณในแชท (เช่น สภาพอากาศและสถานที่ใกล้เคียง) คุณสามารถเปลี่ยนแปลงได้ตลอดเวลาในการตั้งค่า';

  @override
  String get permissionPrimingLocationCta => 'อนุญาตตำแหน่ง';

  @override
  String get permissionPrimingLocationSample => 'กาแฟกับ Sam · ใจกลางเมือง';

  @override
  String get permissionPrimingBackgroundTitle => 'ให้ Omi ทำงานในเบื้องหลังต่อไป';

  @override
  String get pairingHavingTrouble => 'มีปัญหาใช่ไหม?';

  @override
  String get pairingHoldCloseTitle => 'ถือ Omi ไว้ใกล้โทรศัพท์';

  @override
  String get pairingLookingForOmi => 'กำลังค้นหา Omi ของคุณ…';

  @override
  String get pairingConnecting => 'กำลังเชื่อมต่อ…';

  @override
  String get pairingConnected => 'เชื่อมต่อแล้ว';

  @override
  String get pairingClosedCheckLight => 'ไม่มีไฟใช่ไหม กดปุ่มหนึ่งครั้งเพื่อเปิดเครื่อง';

  @override
  String get pairingClosedCheckCharge => 'ยังไม่มีไฟใช่ไหม ชาร์จไว้สักสองสามนาที';

  @override
  String get pairingClosedCheckNear => 'วางอุปกรณ์ไว้ข้างโทรศัพท์ แล้วลองอีกครั้ง';

  @override
  String get pairingPickerClosed => 'ไม่ได้เลือกอุปกรณ์';

  @override
  String get pairingReadyTitle => 'Omi ของคุณพร้อมแล้ว';

  @override
  String get firstMemoryListeningDevice => 'กำลังฟังผ่าน Omi ของคุณ';

  @override
  String get firstMemoryListeningPhone => 'กำลังฟังผ่านโทรศัพท์ของคุณ';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi ต้องใช้ไมโครโฟนเพื่อฟังเสียงคุณ';

  @override
  String get firstMemoryAllowMicrophone => 'อนุญาตไมโครโฟน';

  @override
  String get firstMemoryCouldNotStart => 'Omi เริ่มฟังไม่ได้ คุณข้ามขั้นตอนนี้ไปก่อนได้';

  @override
  String get firstMemoryFreeTalkTitle => 'เล่าเรื่องสัปดาห์นี้ให้ Omi ฟัง';

  @override
  String get firstMemoryFreeTalkDevice => 'พูดได้เลย Omi ของคุณกำลังฟังอยู่แล้ว ไม่ต้องกดปุ่มใด ๆ';

  @override
  String get firstMemoryFreeTalkPhone => 'พูดได้เลย ตอนนี้ Omi กำลังฟังผ่านโทรศัพท์ของคุณ';

  @override
  String get firstMemoryFreeTalkHints => 'ตัวอย่างเช่น คุณกำลังทำอะไรอยู่ ทำอะไรสนุก ๆ หรือสัปดาห์นี้จะเจอใคร';

  @override
  String get firstMemoryTranscriptPlaceholder => 'คำพูดของคุณจะแสดงที่นี่ขณะที่คุณพูด';

  @override
  String get pairingAddDevice => 'เพิ่มอุปกรณ์';

  @override
  String get pairingAddDeviceHint => 'เปิดอุปกรณ์แล้วถือไว้ใกล้โทรศัพท์ จากนั้นแตะเพิ่มอุปกรณ์';

  @override
  String get pairingLookingForDevice => 'กำลังค้นหาอุปกรณ์ของคุณ…';

  @override
  String get pairingConnectFailed =>
      'เชื่อมต่อไม่ได้ ตรวจดูว่าไฟเป็นสีแดงและวางอุปกรณ์ไว้ข้างโทรศัพท์ หรือลองเลือกอุปกรณ์อื่น';

  @override
  String get pairingPickerUnavailable => 'เริ่มการเชื่อมต่อไม่สำเร็จ กรุณาลองใหม่ในอีกสักครู่';

  @override
  String get pairingSetupFailed => 'ตั้งค่าไม่เสร็จ วางอุปกรณ์ไว้ใกล้โทรศัพท์แล้วลองอีกครั้ง';

  @override
  String get deviceOnboardingSkipStep => 'ข้ามขั้นตอนนี้';

  @override
  String get voiceProfileNotesOnTheWay => 'โน้ตของคุณกำลังไปที่หน้าหลัก';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi กำลังบันทึกบทสนทนาอยู่ในขณะนี้ เปิดบทสนทนานั้นที่ด้านบนของหน้าหลักแล้วแตะ “จบบทสนทนา” จากนั้นค่อยกลับมาสอน Omi ให้รู้จักเสียงของคุณ';

  @override
  String playbackSkipBack(String seconds) {
    return 'ย้อนกลับ $seconds วินาที';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'ไปข้างหน้า $seconds วินาที';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'เวลาพูด $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'เล่นคลิปที่ $time';
  }

  @override
  String get speakerClipStop => 'หยุดคลิป';

  @override
  String playbackSpeedChange(String speed) {
    return 'เปลี่ยนความเร็วเป็น $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'จาก Omi ของคุณ';

  @override
  String get deviceNotUploading => 'ไม่ได้อัปโหลด';

  @override
  String get deviceSafeOnPhone => 'ปลอดภัยบนโทรศัพท์เครื่องนี้';

  @override
  String deviceUploadingQueue(String duration) {
    return 'กำลังอัปโหลด $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'กำลังย้ายเสียงจาก Omi ของคุณมายังโทรศัพท์เครื่องนี้ บทสนทนาจะทยอยปรากฏเมื่อเสียงมาถึง';

  @override
  String get uploadsNotGoingThrough => 'อัปโหลดไม่สำเร็จ';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'การบันทึก $count รายการปลอดภัยบนโทรศัพท์เครื่องนี้ Omi จะลองใหม่เอง',
      one: 'การบันทึก 1 รายการปลอดภัยบนโทรศัพท์เครื่องนี้ Omi จะลองใหม่เอง',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'อัปโหลดไม่ได้';

  @override
  String get localAudioKeepRecent => '7 วันล่าสุด';

  @override
  String get localAudioKeepAlways => 'ตลอดไป';

  @override
  String get localAudioKeepRecentSubtitle => 'เล่นบทสนทนาล่าสุดได้ทันที สูงสุด 2 GB';

  @override
  String get localAudioKeepAlwaysSubtitle => 'การบันทึกทุกรายการจะอยู่ในโทรศัพท์เครื่องนี้';

  @override
  String get syncCardNoNewRecordings => 'ไม่มีการบันทึกใหม่ให้ซิงค์';

  @override
  String get deviceAlsoCatchingUp => 'กำลังรับข้อมูลจาก Omi ของคุณด้วย';

  @override
  String localAudioKeepDays(int days) {
    return '$days วัน';
  }

  @override
  String get localAudioKeepUntilDeleted => 'จนกว่าคุณจะลบ';

  @override
  String get localAudioKeepCurrentSubtitle => 'การตั้งค่าปัจจุบันของคุณ เลือกตัวเลือกด้านล่างเพื่อเปลี่ยน';

  @override
  String get localAudioKeepRecentConfirmTitle => 'เก็บไว้เฉพาะ 7 วันล่าสุดหรือไม่?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'เสียงที่เก่ากว่า 7 วันจะถูกนำออกจากโทรศัพท์เครื่องนี้ บทสนทนาของคุณจะยังอยู่ และเสียงที่ Omi เก็บไว้ในคลาวด์ก็ยังอยู่';

  @override
  String get localAudioKeepRecentConfirmAction => 'นำเสียงเก่าออก';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'มีการบันทึก $count รายการรออยู่',
      one: 'มีการบันทึก 1 รายการรออยู่',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'เก็บไว้อย่างปลอดภัย · ปลดล็อกเพื่ออ่าน';

  @override
  String get homeLockedSubtitleNoPlans => 'เก็บไว้อย่างปลอดภัย · หยุดประมวลผลชั่วคราว';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'โน้ตเก่า $count รายการ',
      one: 'โน้ตเก่า 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'เกิน 30 วัน · ไม่ได้ถูกลบ';

  @override
  String get olderNotesTitle => 'เก่ากว่า 30 วัน';

  @override
  String get olderNotesPlan => 'แพ็กเกจฟรีแสดงโน้ตจาก 30 วันที่ผ่านมา Pro จะแสดงโน้ตที่เก่ากว่าอีกครั้ง';

  @override
  String get freeHistoryNoticeTitle => 'โน้ตเก่าจะต้องใช้ Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'ตั้งแต่ $date แพ็กเกจฟรีจะแสดงโน้ตจาก $days วันที่ผ่านมา โน้ตที่เก่ากว่าจะถูกซ่อน ไม่ได้ถูกลบ Pro จะแสดงทั้งหมดอีกครั้ง คุณส่งออกทั้งหมดได้ทุกเมื่อในการตั้งค่า ในหัวข้อ $page';
  }

  @override
  String olderNotesSafe(String page) {
    return 'ไม่มีสิ่งใดถูกลบ คุณส่งออกทั้งหมดได้ในการตั้งค่า ในหัวข้อ $page';
  }

  @override
  String get homeTakingLonger => 'ใช้เวลานานกว่าปกติ';

  @override
  String get homeFinishingOpensWhenReady => 'จะเปิดทันทีที่พร้อม';

  @override
  String get activityOnThisPhone => 'ในเครื่องนี้';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ระบุไม่ได้ว่าบัญชีใดบันทึกเสียง $count รายการในโทรศัพท์เครื่องนี้ ไฟล์ยังอยู่ในโทรศัพท์เครื่องนี้',
      many: 'ระบุไม่ได้ว่าบัญชีใดบันทึกเสียง $count รายการในโทรศัพท์เครื่องนี้ ไฟล์ยังอยู่ในโทรศัพท์เครื่องนี้',
      few: 'ระบุไม่ได้ว่าบัญชีใดบันทึกเสียง $count รายการในโทรศัพท์เครื่องนี้ ไฟล์ยังอยู่ในโทรศัพท์เครื่องนี้',
      one: 'ระบุไม่ได้ว่าบัญชีใดบันทึกเสียง $count รายการในโทรศัพท์เครื่องนี้ ไฟล์ยังอยู่ในโทรศัพท์เครื่องนี้',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count การบันทึก, เก็บไว้ในเครื่องนี้เท่านั้น',
      one: '1 การบันทึก, เก็บไว้ในเครื่องนี้เท่านั้น',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'ถอดเสียงทั้งหมด';

  @override
  String homeRowCouldNotFinish(String title) {
    return '“$title” ประมวลผลไม่สำเร็จ';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'บทสนทนาประมวลผลไม่สำเร็จ';

  @override
  String get homeRecordingCouldNotSend => 'ส่งการบันทึกไม่สำเร็จ';

  @override
  String get cancelCheckMyOmi => 'ตรวจสอบ Omi ของฉัน';

  @override
  String get firstMemoryKeepTalking => 'พูดต่อไป…';

  @override
  String get firstMemoryGotYourVoice => 'จดจำเสียงของคุณแล้ว';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/เดือน';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'ประหยัด $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'บันทึกแล้ว เริ่มบทสนทนาใหม่แล้ว';

  @override
  String get deviceOnboardingDoubleTapMute => 'ปิดเสียง / เปิดเสียง';

  @override
  String get pairingWakeStepPress => 'กดปุ่มค้างไว้จน Omi สั่น';

  @override
  String get pairingWakeStepLight =>
      'มองหาไฟสีแดงที่ติดค้างหรือกะพริบ สีแดงหมายถึงเปิดอยู่และพร้อมจับคู่ เห็นเป็นสีแดงอยู่แล้วใช่ไหม? พร้อมแล้ว';

  @override
  String get pairingWakeStepClose => 'วางไว้ข้างโทรศัพท์ แล้วแตะดำเนินการต่อ';

  @override
  String get pairingChooseDifferentDevice => 'เลือกอุปกรณ์อื่น';

  @override
  String get pairingStillConnecting => 'ยังเชื่อมต่ออยู่… ตรวจดูว่าไฟเป็นสีแดงและวางอุปกรณ์ไว้ข้างโทรศัพท์';

  @override
  String get pairingSwitchingDevice => 'กำลังยุติการเชื่อมต่อนี้…';

  @override
  String get pairingHelpTitle => 'วิธีแก้ปัญหาการจับคู่';

  @override
  String get pairingHelpLightTitle => 'ความหมายของไฟ';

  @override
  String get pairingHelpLightRed => 'สีแดง: เปิดอยู่และพร้อมจับคู่';

  @override
  String get pairingHelpLightBlinking => 'กะพริบสีแดง: เปิดอยู่และกำลังรอให้โทรศัพท์ตั้งนาฬิกา';

  @override
  String get pairingHelpLightBlue => 'สีน้ำเงิน: เชื่อมต่อกับโทรศัพท์แล้ว';

  @override
  String get pairingHelpLightOff => 'ไม่มีไฟ: ปิดอยู่หรือแบตเตอรี่หมด ชาร์จสักครู่';

  @override
  String get pairingHelpPowerTitle => 'การเปิดและปิด';

  @override
  String get pairingHelpTurnOn => 'เปิด: กดปุ่มค้างไว้จน Omi สั่น';

  @override
  String get pairingHelpTurnOff => 'ปิด: กดปุ่มค้างไว้ 3 วินาที';

  @override
  String get pairingHelpWaitAfterOff => 'เพิ่งปิดใช่ไหม? รอสักครู่ก่อนเปิดอีกครั้ง';

  @override
  String get pairingHelpStillTitle => 'ยังเชื่อมต่อไม่ได้ใช่ไหม?';

  @override
  String get pairingHelpKeepClose => 'วาง Omi ไว้ข้างโทรศัพท์และเปิดบลูทูธไว้';

  @override
  String get pairingHelpRestart => 'ปิดแล้วเปิด Omi อีกครั้ง จากนั้นลองใหม่';

  @override
  String get pairingHelpOtherDevices => 'ใช้อุปกรณ์อื่นอยู่ใช่ไหม? ดูอุปกรณ์ที่รองรับทั้งหมด';

  @override
  String get connectClaudeTitle => 'เชื่อมต่อ Claude';

  @override
  String get connectClaudeStepCopy => 'เราจะคัดลอกลิงก์เซิร์ฟเวอร์ของ Omi';

  @override
  String get connectClaudeStepAdd => 'วางลิงก์ในตัวเชื่อมต่อแบบกำหนดเอง';

  @override
  String get connectClaudeStepApprove => 'แตะ Add แล้วแตะ Connect จากนั้นลงชื่อเข้าใช้ Omi';

  @override
  String get connectClaudeStepRoutine => 'ตั้งชื่อว่า Omi แล้ววางสิ่งที่เราคัดลอกไว้';

  @override
  String get connectClaudeStepApi => 'แตะ API แล้วแตะ Create';

  @override
  String get connectClaudeStepToken => 'คัดลอกโทเค็น กลับมาที่นี่ แล้ววาง';

  @override
  String get connectClaudePasteEmpty => 'ไม่มีอะไรให้วาง คัดลอกใน Claude ก่อน';

  @override
  String get connectClaudeTokenMissing => 'นี่ไม่ใช่โทเค็น คัดลอกโทเค็นใน Claude แล้ววางที่นี่';

  @override
  String get connectClaudeRejected => 'Claude ไม่ยอมรับโทเค็นนี้ สร้างใหม่ใน Claude แล้ววาง';

  @override
  String get connectClaudeStepLink => 'แตะ Done คัดลอกลิงก์ API กลับมาที่นี่ แล้ววาง';

  @override
  String get connectClaudeLinkMissing => 'นี่ไม่ใช่ลิงก์ API คัดลอกลิงก์ใน Claude แล้ววางที่นี่';

  @override
  String get connectClaudeOpen => 'คัดลอกลิงก์และเปิด Claude';

  @override
  String get disconnectClaude => 'ยกเลิกการเชื่อมต่อ Claude';

  @override
  String get disconnectClaudeQuestion => 'ยกเลิกการเชื่อมต่อ Claude ไหม';

  @override
  String get disconnectClaudeMessage => 'Claude จะอ่านความทรงจำ บทสนทนา หรือรายการงานใน Omi ของคุณไม่ได้อีกต่อไป';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'หาก Claude ขอ OAuth Client ID ให้กรอก $clientId แล้วเว้นช่อง client secret ว่างไว้';
  }

  @override
  String get connectAiPromptGearHint => 'เชื่อมต่อ ChatGPT, Claude หรือเอเจนต์ของคุณได้ทุกเมื่อในการตั้งค่า';

  @override
  String get recapNotifyTitle => 'สรุปประจำวันของคุณพร้อมแล้ว';

  @override
  String get recapNotifyBody =>
      'Omi สรุปเรื่องราวในแต่ละวันของคุณ ทั้งไฮไลต์ การตัดสินใจ และงานต่าง ๆ เปิดการแจ้งเตือนเพื่อรับสรุปแต่ละครั้งทันทีที่พร้อม';

  @override
  String get recapNotifyAllow => 'เปิดการแจ้งเตือน';

  @override
  String get livePreviewLiveTextReason => 'เห็นคำพูดของคุณปรากฏขึ้นขณะที่คุณพูด';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'หากเริ่มวันนี้ เรียกเก็บเงินครั้งแรกราว $date';
  }

  @override
  String get storageDeleteFromPhone => 'ลบจากโทรศัพท์เครื่องนี้';

  @override
  String get storageDeleteFromOmi => 'ลบจาก Omi ของคุณ';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'ลบ $duration จากโทรศัพท์เครื่องนี้?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'ลบ $duration จาก Omi ของคุณ?';
  }

  @override
  String get pairingYourDevices => 'อุปกรณ์ของคุณ';

  @override
  String get pairingYourDevicesHint => 'แตะอุปกรณ์ที่ต้องการเชื่อมต่อ';

  @override
  String get pairingDeviceNearby => 'อยู่ใกล้';

  @override
  String get pairingDeviceNotNearby => 'ไม่ได้อยู่ใกล้';

  @override
  String get pairingDeviceChecking => 'กำลังตรวจสอบ…';

  @override
  String get pairingDeviceCurrent => 'อุปกรณ์ปัจจุบัน';

  @override
  String get pairingDeviceCouldNotConnect => 'เชื่อมต่อไม่สำเร็จ';

  @override
  String get pairingDeviceOptions => 'ตัวเลือกอุปกรณ์';

  @override
  String get pairingRemoveDevice => 'นำออกจาก Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'นำอุปกรณ์นี้ออกไม่สำเร็จ ลองอีกครั้ง หรือนำออกในการตั้งค่า > Omi > อุปกรณ์เสริม';

  @override
  String get pairingPairNewDevice => 'จับคู่อุปกรณ์ใหม่';

  @override
  String get pairingNewDeviceHint =>
      'เคยเชื่อมต่อไว้แล้วใช่ไหม เลือกอุปกรณ์นั้นด้านบน สำหรับอุปกรณ์ใหม่ ให้เปิดเครื่องแล้วถือไว้ใกล้ๆ โทรศัพท์ของคุณ';

  @override
  String get voiceSetupTitle => 'สอนให้ Omi จดจำเสียงพูด';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total เสร็จแล้ว';
  }

  @override
  String get voiceSetupReadyTitle => 'เปิดการจดจำเสียงแล้ว';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'เสียงที่ Omi จำได้: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'เสียงของคุณ';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi จดจำเสียงของคุณได้แล้ว';

  @override
  String get voiceSetupOwnVoiceTodo => 'เพื่อให้ Omi ไม่เข้าใจผิดว่าคุณเป็นคนอื่น';

  @override
  String get voiceSetupCloudAudio => 'เสียงบนคลาวด์';

  @override
  String get voiceSetupCloudAudioDone => 'บันทึกเสียงจะถูกบันทึกไว้เพื่อให้ Omi เรียนรู้';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi เรียนรู้เสียงแต่ละเสียงจากบันทึกที่บันทึกไว้';

  @override
  String get voiceSetupRemember => 'จดจำเสียงของคนที่คุณเอ่ยชื่อ';

  @override
  String get voiceSetupRememberDone => 'Omi เก็บตัวอย่างเสียงสั้นๆ ของแต่ละคนที่คุณเอ่ยชื่อ';

  @override
  String get voiceSetupRememberTodo => 'เมื่อคุณเอ่ยชื่อใคร Omi จะเก็บตัวอย่างเสียงสั้นๆ ไว้';

  @override
  String get voiceSetupTurnOn => 'เปิด';

  @override
  String get voiceSetupTeach => 'สอน Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'เปิดการตั้งค่านี้เพื่อให้ Omi จดจำ $name ได้ในครั้งถัดไป';
  }

  @override
  String get voiceBlockerCloudTitle => 'ปิดเสียงบนคลาวด์อยู่';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi เรียนรู้เสียงจากบันทึกที่บันทึกไว้ เปิดเสียงบนคลาวด์เพื่อให้ Omi จดจำ $name ได้';
  }

  @override
  String get voiceNotSaved => 'ไม่ได้บันทึกเสียง';

  @override
  String get personVoiceSection => 'เสียง';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi จดจำเสียงของ $name ได้แล้ว';
  }

  @override
  String personVoiceLearning(String name) {
    return 'กำลังเรียนรู้เสียงของ $name…';
  }

  @override
  String get personVoiceNoSample => 'ยังไม่มีตัวอย่างเสียง';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'ติดป้ายกำกับ $name ในบทสนทนา แล้ว Omi จะเก็บตัวอย่างเสียงสั้นๆ ไว้';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'ต้องมีเสียงพูดชัดเจนอีกประมาณ $seconds s จาก $name';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi ต้องมีตัวอย่างเสียงของ $name ด้วย โปรดตั้งค่าเสียงให้เสร็จใน บุคคล ก่อน';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi ต้องมีตัวอย่างเสียงของ $name ด้วย โปรดติดป้ายกำกับในบทสนทนา';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'ลบทุกคนไม่สำเร็จ: ลบแล้ว $deleted/$total คน ลองอีกครั้งเพื่อลบคนที่เหลือ';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi กำลังบันทึกบทสนทนาอยู่ จบบทสนทนา แล้ว Omi จะบันทึกตามปกติก่อนฟังเสียงของคุณ';

  @override
  String get voiceProfileEndAndTeach => 'จบบทสนทนาและสอน';

  @override
  String get voiceProfileOmiPaused => 'Omi ของคุณหยุดชั่วคราวอยู่ กดบันทึกต่อเพื่อสอนเสียงของคุณให้ Omi';

  @override
  String get voiceProfileCouldNotResume => 'บันทึกต่อไม่ได้ โปรดลองอีกครั้ง';

  @override
  String get voiceProfileCouldNotEnd => 'จบบทสนทนาไม่ได้ โปรดลองอีกครั้ง';

  @override
  String get voiceSetupReadyEmpty => 'พูดชื่อใครสักคนในบทสนทนา แล้ว Omi จะเรียนรู้เสียงของคนนั้น';

  @override
  String get storageOnThisPhone => 'ในโทรศัพท์เครื่องนี้';

  @override
  String get storageOnYourOmi => 'ใน Omi ของคุณ';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'ในโทรศัพท์เครื่องนี้ $phone · ใน Omi ของคุณ $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'ลบเสียง $duration?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration ในโทรศัพท์ของคุณ';
  }

  @override
  String get phoneKeptAudioSubtitle => 'Omi เก็บเสียงนี้ไว้บนโทรศัพท์ของคุณ โทรศัพท์ของคุณจะถอดความให้ฟรีขณะชาร์จ';

  @override
  String get phoneKeptAudioTranscribing => 'กำลังถอดเสียงบนโทรศัพท์เครื่องนี้…';

  @override
  String get phoneKeptAudioSettingUp => 'กำลังเตรียมการถอดเสียงบนโทรศัพท์';

  @override
  String get phoneKeptAudioWaitingForWifi => 'เชื่อมต่อ Wi-Fi เพื่อตั้งค่าการถอดเสียงบนโทรศัพท์';

  @override
  String get phoneKeptAudioUnsupported =>
      'โทรศัพท์เครื่องนี้ถอดความบนอุปกรณ์ไม่ได้ อัปเกรดเป็น Omi Pro เพื่อถอดความผ่านคลาวด์';

  @override
  String get processOnPhoneNow => 'ถอดความบนโทรศัพท์เครื่องนี้';

  @override
  String get useThisMonthsMinutes => 'ใช้นาทีของเดือนนี้';

  @override
  String get phoneKeptUploadStarted => 'กำลังอัปโหลดโดยใช้นาทีของเดือนนี้';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration รอประมวลผล';
  }

  @override
  String get heldAudioWaitingTitle => 'รอการประมวลผล';

  @override
  String get heldAudioWaitingStatus => 'รอการประมวลผล';

  @override
  String get heldAudioKeptNotice => 'เก็บไว้ในโทรศัพท์ของคุณแล้ว เซิร์ฟเวอร์ของเราจะเก็บไว้ 60 วัน';

  @override
  String get heldAudioUpgradeToProcess => 'อัปเกรดเพื่อประมวลผลทันที';

  @override
  String get cloudHeldAudioBody => 'ประมวลผลตอนนี้จะใช้นาทีของเดือนนี้ โดยเริ่มจากรายการใหม่ที่สุด';

  @override
  String get cloudHeldAudioProcessing => 'กำลังประมวลผล';

  @override
  String heldProcessStarted(String duration) {
    return 'กำลังประมวลผล $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'กำลังประมวลผล $processed ส่วน $left ไม่พอดีกับนาทีที่เหลือของเดือนนี้';
  }

  @override
  String get heldProcessNoMinutes => 'นาทีของเดือนนี้หมดแล้ว';

  @override
  String get heldProcessNothingWaiting => 'ไม่มีรายการรอประมวลผล';

  @override
  String get onDeviceChargingOnly => 'ดาวน์โหลดเฉพาะขณะชาร์จ';

  @override
  String get onDeviceModelChoice => 'โมเดล';

  @override
  String get onDeviceModelChoiceBody => 'แต่ละโมเดลรองรับภาษาแตกต่างกัน ระบบจะดาวน์โหลดเฉพาะโมเดลที่คุณใช้';

  @override
  String get onDeviceModelAuto => 'อัตโนมัติ';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'อัตโนมัติ ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'เลือกรุ่นที่เหมาะกับภาษาถอดเสียงของคุณ รุ่นที่คุณใช้คือ $model';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 ภาษายุโรป รวมถึงภาษาอังกฤษ สเปน ฝรั่งเศส เยอรมัน อิตาลี โปรตุเกส โปแลนด์ ดัตช์ รัสเซีย และยูเครน';

  @override
  String get onDeviceModelSenseVoiceBody => 'ภาษาจีน กวางตุ้ง ญี่ปุ่น เกาหลี และอังกฤษ';

  @override
  String get onDeviceModelWhisperSmallBody => 'เกือบ 100 ภาษา ใช้รุ่นนี้เมื่อรุ่นอื่นไม่รองรับภาษาของคุณ';

  @override
  String get onDeviceModelWhisperBaseBody => 'เกือบ 100 ภาษา ขนาดเล็กกว่าและเร็วกว่า แต่แม่นยำน้อยกว่า';

  @override
  String get onDeviceModelLowMemory =>
      'โทรศัพท์เครื่องนี้มีหน่วยความจำน้อยกว่า 6 GB จึงใช้ Whisper base แทนโมเดลขนาดใหญ่';

  @override
  String get onDeviceModelSwitchTitle => 'เปลี่ยนโมเดลเสียงพูดไหม';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'โมเดลปัจจุบันจะถูกลบออกจากโทรศัพท์เครื่องนี้ แล้วดาวน์โหลด $model ($size)';
  }

  @override
  String get onDeviceModelSwitch => 'เปลี่ยน';

  @override
  String get firmwareBatteryNeedsCharger => 'วาง Omi บนที่ชาร์จเพื่ออัปเดต ค่าแบตเตอรี่อาจไม่เป็นปัจจุบัน';

  @override
  String get pairingDeviceStillConnecting => 'ยังเชื่อมต่ออยู่ · วางไว้ข้างโทรศัพท์ของคุณ';

  @override
  String get pairingDeviceTapToRetry => 'แตะเพื่อลองอีกครั้ง';

  @override
  String get pairingStopConnecting => 'หยุดการเชื่อมต่อ';

  @override
  String pairingNotNearbyCount(int count) {
    return 'ไม่อยู่ใกล้ ($count)';
  }

  @override
  String get recapRecordedTitle => 'บันทึกแล้ว';

  @override
  String get recapRecordedExplainer => 'เสียงพูดที่บันทึกไว้ในการสนทนาของสรุปนี้';

  @override
  String get recapScreenTimeTitle => 'เวลาหน้าจอ';

  @override
  String get recapScreenTimeExplainer => 'จาก Omi สำหรับ Mac ช่วงพักที่ยาวเกิน 5 นาทีจะไม่นับ';

  @override
  String get recapNoMemories => 'ไม่มีความทรงจำใหม่ในสรุปนี้';

  @override
  String get recapNoTasks => 'ไม่มีงานใหม่ในสรุปนี้';

  @override
  String get newOwnerOfferTitle => 'ก่อนจะไป';

  @override
  String get newOwnerOfferSubtitle => 'รับ Omi Pro ปีแรกในราคาพิเศษสำหรับเจ้าของใหม่ ครั้งเดียวเท่านั้น';

  @override
  String get newOwnerOfferPeriod => 'สำหรับปีแรก';

  @override
  String newOwnerOfferThen(String regular) {
    return 'จากนั้น $regular/ปี ยกเลิกได้ทุกเมื่อ';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'ข้อเสนอสิ้นสุด $date';
  }

  @override
  String get newOwnerOfferCta => 'รับข้อเสนอ';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'เรียกเก็บ $price วันนี้ ต่ออายุที่ $regular/ปี เว้นแต่คุณยกเลิกที่ การตั้งค่า > แผนและการใช้งาน';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Pro ปีแรกในราคา $price ถึง $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'วันสุดท้ายของราคาเจ้าของใหม่';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'ราคา $price สำหรับ Pro ปีแรกสิ้นสุด $date';
  }

  @override
  String get connectAgentAdd => 'เพิ่มเอเจนต์';

  @override
  String get connectAgentAddTitle => 'เพิ่มเอเจนต์';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, ผู้ช่วยของฉัน…';

  @override
  String get connectAgentAddNameEmpty => 'กรอกชื่อของเอเจนต์';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'ใช้ไม่เกิน $max อักขระ';
  }

  @override
  String get connectAgentAddNameReserved => 'ใช้ชื่อที่ไม่มี “(Omi app)”';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'คุณเชื่อมต่อเอเจนต์ชื่อ $name ไว้แล้ว ให้เปิดจากรายการแทน';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'คัดลอกคีย์แล้ว วางลงในตู้เซฟความลับของเอเจนต์ของคุณเท่านั้น จากนั้นล้างคลิปบอร์ด';

  @override
  String get connectAgentCopyKeyQuestion => 'จะคัดลอกตัวคีย์เลยใช่ไหม';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'ใครก็ตามที่มีคีย์นี้จะอ่านความทรงจำและบทสนทนา Omi ของคุณได้จนกว่าคุณจะเพิกถอนคีย์ วางลงในตู้เซฟความลับของ $name เท่านั้น ห้ามวางลงในแชทเด็ดขาด';
  }

  @override
  String get connectAgentCopyKey => 'คัดลอกคีย์';

  @override
  String get connectAgentKeyWhat => 'คีย์';

  @override
  String disconnectAgentQuestion(String name) {
    return 'ยกเลิกการเชื่อมต่อ $name?';
  }

  @override
  String get connectMuseStepPrompt => 'วางคำสั่งลงใน Muse';

  @override
  String get connectMuseStepClientId => 'กรอก client ID ของ Omi';

  @override
  String get connectMuseStepApprove => 'เปิดลิงก์แล้วลงชื่อเข้าใช้ Omi';

  @override
  String get connectMuseCopyClientId => 'คัดลอก Client ID';

  @override
  String get connectMuseClientIdWhat => 'Client ID';

  @override
  String get homeAgentCardTitle => 'เชื่อมต่อเครื่องมือ AI ที่คุณใช้อยู่แล้วกับ Omi';

  @override
  String get onboardingAiToolsTitle => 'คุณใช้ AI ตัวไหน?';

  @override
  String get onboardingAiToolsOther => 'อื่นๆ';

  @override
  String get moreAgents => 'เอเจนต์เพิ่มเติม';

  @override
  String get moreApps => 'แอปเพิ่มเติม';

  @override
  String get connectAgentAgents => 'เอเจนต์';

  @override
  String get connectAgentWaitingToConnect => 'กำลังรอการเชื่อมต่อ';

  @override
  String get connectAgentLinkOnce => 'ลิงก์นี้ใช้ได้ครั้งเดียวและหมดอายุใน 1 ชั่วโมง';

  @override
  String get connectAgentNewLinkShort => 'ลิงก์ใหม่';

  @override
  String get onboardingAiToolsNone => 'ฉันไม่ได้ใช้เครื่องมือ AI';

  @override
  String get onboardingAiToolsPick => 'เลือกหนึ่งรายการเพื่อเชื่อมต่อกับ Omi';

  @override
  String get deviceLinkNotConnected => 'ไม่ได้เชื่อมต่อ';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'ไม่ได้เชื่อมต่อตั้งแต่ $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device ไม่อยู่ในบริเวณใกล้เคียง';
  }

  @override
  String get deviceLinkNotNearbyHint => 'นำอุปกรณ์มาใกล้ตัว หรือตรวจสอบว่าชาร์จแบตเตอรี่ไว้แล้ว';

  @override
  String get yourDaysTitle => 'วันของคุณ';

  @override
  String get yourDaysPreviousWeek => 'สัปดาห์ก่อนหน้า';

  @override
  String get yourDaysNextWeek => 'สัปดาห์ถัดไป';

  @override
  String get yourDaysPreviousMonth => 'เดือนก่อนหน้า';

  @override
  String get yourDaysNextMonth => 'เดือนถัดไป';

  @override
  String get yourDaysLoadFailed => 'โหลดวันของคุณไม่สำเร็จ';

  @override
  String get yourDaysCountsPartial => 'บทสนทนาบางรายการอาจไม่ได้อยู่ในจำนวนนี้';

  @override
  String get yourDaysAskAboutWeek => 'ถามเกี่ยวกับสัปดาห์นี้';

  @override
  String get yourDaysTodaySoFar => 'วันนี้จนถึงตอนนี้';

  @override
  String yourDaysRecapTonight(String time) {
    return 'สรุปคืนนี้เวลา $time';
  }

  @override
  String get yourDaysNoRecapYet => 'ยังไม่มีสรุป';

  @override
  String get yourDaysWriteRecap => 'เขียนสรุป';

  @override
  String get yourDaysWriting => 'กำลังเขียน…';

  @override
  String get yourDaysNothingRecorded => 'ไม่มีการบันทึก';

  @override
  String get yourDaysLight => 'น้อย';

  @override
  String get yourDaysBusy => 'มาก';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count วัน',
      one: '1 วัน',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'สรุปวันเหล่านี้';

  @override
  String get yourDaysAsk => 'ถามเกี่ยวกับวันเหล่านี้';

  @override
  String get yourDaysSeeConversations => 'ดูบทสนทนา';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'สรุปวันของฉัน ($range): เกิดอะไรขึ้น ฉันตัดสินใจอะไรบ้าง และอะไรที่ยังค้างอยู่';
  }

  @override
  String get activityLogTitle => 'บันทึกกิจกรรม';

  @override
  String get activityLogChangesTitle => 'สิ่งที่ Omi เปลี่ยนแปลง';

  @override
  String get activityLogHistoryTitle => 'ประวัติการประมวลผล';

  @override
  String get activityLogHistoryEmpty => 'ไม่มีอะไรให้แสดง';

  @override
  String get activityLogAllChanges => 'การเปลี่ยนแปลงทั้งหมด';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'จัดระเบียบบุคคล $count คน',
      one: 'จัดระเบียบบุคคล 1 คน',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'อัปเดตความทรงจำ $count รายการ',
      one: 'อัปเดตความทรงจำ 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'อัปเดตงาน $count รายการ',
      one: 'อัปเดตงาน 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'แก้คำสะกด $count คำ',
      one: 'แก้คำสะกด 1 คำ',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'อัปเดตบทสนทนา $count รายการ',
      one: 'อัปเดตบทสนทนา 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ทำการเปลี่ยนแปลง $count รายการ',
      one: 'ทำการเปลี่ยนแปลง 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'การบันทึก · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream จัดระเบียบบุคคล $count คน',
      one: 'Dream จัดระเบียบบุคคล 1 คน',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream ทำการเปลี่ยนแปลง $count รายการ',
      one: 'Dream ทำการเปลี่ยนแปลง 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'การบันทึก $count รายการอยู่ในโทรศัพท์เครื่องนี้เท่านั้น',
      one: 'การบันทึก 1 รายการอยู่ในโทรศัพท์เครื่องนี้เท่านั้น',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'ส่งก่อน $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'แตะเพื่อลองอีกครั้ง';

  @override
  String get phoneOnlyRecordingPaused => 'หยุดบันทึกชั่วคราว';

  @override
  String get phoneOnlySheetTitle => 'มีเฉพาะในโทรศัพท์เครื่องนี้';

  @override
  String get phoneOnlySheetBody => 'Omi สามารถถอดความเสียงที่มีอายุไม่เกิน 60 วันได้';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'เหลืออีก $count วัน',
      one: 'เหลืออีก 1 วัน',
      zero: 'วันสุดท้าย',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'ถอดความทั้งหมด';

  @override
  String get phoneOnlyTranscribeBoth => 'ถอดความทั้งสองรายการ';

  @override
  String get phoneOnlyRemindLater => 'เตือนฉันในอีก 3 วัน';

  @override
  String get phoneOnlySaveAudio => 'บันทึกเสียง';

  @override
  String get phoneOnlySaveAll => 'บันทึกทั้งหมด';

  @override
  String get phoneOnlySaveFailed => 'บันทึกเสียงไม่สำเร็จ';

  @override
  String get phoneOnlyTooOld => 'เก่าเกินกว่าจะถอดเสียงได้';

  @override
  String get yourDaysAskWeekDraft => 'สรุปสัปดาห์นี้';

  @override
  String get yourDaysAskDaysDraft => 'สรุปวันเหล่านี้';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+อีก $count',
      one: '+อีก 1',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'เชื่อมต่อ Omi กับเอเจนต์ AI ของคุณ';

  @override
  String get onboardingAiToolsMemoryTitle => 'เติมความทรงจำให้ AI ของคุณ';

  @override
  String get onboardingAgentExample1 => 'ปรียาขอใบแจ้งหนี้ของฮัลวอร์เซนภายในวันพฤหัสฯ ให้ร่างให้ไหม?';

  @override
  String get onboardingAgentExample2 => 'มาร์คัสอยากคุยเรื่องราคาวันอังคาร 10 โมง ให้ส่งคำเชิญไหม?';

  @override
  String get onboardingAgentExample3 => 'ดานาบอกว่าต้องแก้ขั้นตอนเริ่มใช้งานก่อนถึงจะต่อสัญญา ให้ร่างคำตอบไหม?';

  @override
  String get onboardingAgentExample4 => 'ลีนาบอกว่างานนอกสถานที่ย้ายไปแอชวิลล์ ให้จองโรงแรมใหม่ไหม?';

  @override
  String get onboardingAgentExample5 => 'จุนต้องใช้แบบสอบถามความปลอดภัยก่อนคุยกับแอคมี ให้เริ่มกรอกไหม?';

  @override
  String get onboardingAgentExample6 => 'อิเนสบอกว่าบอร์ดอยากได้ยอดลูกค้าที่เลิกใช้ ไม่ใช่รายได้ ให้ปรับรายงานไหม?';

  @override
  String get onboardingAgentExample7 => 'ทอมเลื่อนนัดคุยตัวต่อตัวเป็นวันพุธและขอร่างแผนงานก่อน';

  @override
  String get onboardingAgentExample8 => 'เคนจิขอให้เหลือผู้เข้าสัมภาษณ์ 5 คนภายในวันที่ 14 ให้คัดให้ไหม?';

  @override
  String get onboardingAgentExample9 => 'คุณรับปากเบนว่าจะตอบเรื่องราคาโครงการนำร่องหลังวางสาย ให้ร่างคำตอบไหม?';

  @override
  String get onboardingAgentExample10 => 'ทีมโรซ่าขอแผนย้ายระบบเป็นลายลักษณ์อักษรก่อนทบทวนวันจันทร์';

  @override
  String get onboardingAgentExample11 => 'วันเสาร์เป็นวันเกิดมีอา เธอพูดถึงเสื้อแจ็กเก็ตสีฟ้า ให้หาให้ไหม?';

  @override
  String get onboardingAgentExample12 => 'คุณยายจะอายุครบ 90 ปีในเดือนมิ.ย. ให้เตือนโทรหาท่านสัปดาห์นั้นไหม?';

  @override
  String get onboardingAgentExample13 => 'โจนาห์อยากได้ชุดประกอบหุ่นยนต์สีแดงเป็นของขวัญวันเกิด ให้หาให้ไหม?';

  @override
  String get onboardingAgentExample14 => 'เคโกะแสดงวันพฤหัสฯ หกโมงเย็น ให้เลื่อนนัดโทรของคุณไหม?';

  @override
  String get onboardingAgentExample15 => 'พี่สาวของราวีจะมาเยี่ยมวันศุกร์ อยากได้ไอเดียมื้อเย็นสำหรับสี่คนไหม?';

  @override
  String get onboardingAgentExample16 => 'วันครบรอบของคุณคือวันที่ 14 คุณบอกว่าแมเรนอยากได้เครื่องเล่นแผ่นเสียง';

  @override
  String get onboardingAgentExample17 => 'ฮานะขอสูตรหัวเชื้อซาวร์โดของคุณ ให้ส่งให้ไหม?';

  @override
  String get onboardingAgentExample18 => 'คุณแม่จะอายุครบ 60 ปีในเดือนเม.ย. ให้เริ่มวางแผนเที่ยวเกียวโตไหม?';

  @override
  String get onboardingAgentExample19 => 'คุณรับปากว่าจะส่งรูปวันอีดให้นูร์ ให้แชร์เลยไหม?';

  @override
  String get onboardingAgentExample20 => 'เดฟลงเครื่องวันศุกร์ 9:40 น. คุณบอกว่าจะไปรับ ให้ลงปฏิทินไหม?';

  @override
  String get onboardingAgentExample21 => 'ช่างประปาจะมาวันอังคาร 8 โมงถึงเที่ยง ให้กันช่วงเช้าไว้ไหม?';

  @override
  String get onboardingAgentExample22 => 'ช่างบอกว่าต้องซ่อมเบรกภายในเดือนมี.ค. ราคา \$640 ให้ตั้งเตือนไหม?';

  @override
  String get onboardingAgentExample23 => 'คุณโอคาฟอร์บอกว่าต้องส่งแบบฟอร์มทัศนศึกษาวันจันทร์ ให้ตั้งเตือนไหม?';

  @override
  String get onboardingAgentExample24 => 'เจ้าของห้องจะขึ้นค่าเช่าเป็น \$1,850 ตั้งแต่ 1 ก.พ. ให้เช็กวันที่แจ้งไหม?';

  @override
  String get onboardingAgentExample25 => 'คุณบอกว่าไข่กับนมโอ๊ตหมดแล้ว ให้ใส่ทั้งสองอย่างในรายการไหม?';

  @override
  String get onboardingAgentExample26 => 'เจ้าหน้าที่บอกว่าพาสปอร์ตหมดอายุเดือนพ.ค. ให้เริ่มต่ออายุไหม?';

  @override
  String get onboardingAgentExample27 => 'เรียนเปียโนย้ายเป็นทุกวันพฤหัสฯ 16:15 น. ให้เปลี่ยนเวลารับมายาไหม?';

  @override
  String get onboardingAgentExample28 => 'หมอบอกว่าบิสกิตถึงกำหนดฉีดวัคซีน 3 มี.ค. ให้จองคิวไหม?';

  @override
  String get onboardingAgentExample29 => 'สำนักงานออกใบอนุญาตปิด 4 โมงเย็นวันศุกร์ ไปวันพฤหัสฯ แทนไหม?';

  @override
  String get onboardingAgentExample30 => 'นักบัญชีขอใบเสร็จภายใน 31 ม.ค. ให้สร้างโฟลเดอร์ไว้ไหม?';

  @override
  String get onboardingAgentExample31 => 'คุณบอกว่าอยากเรียนภาษาโปรตุเกส ให้จัดเวลาไว้วันละ 10 นาทีไหม?';

  @override
  String get onboardingAgentExample32 => 'คุณบอกว่าร้านราเมงบนถนนสาย 5 อร่อยที่สุดในเมือง บันทึกร้านไว้แล้ว';

  @override
  String get onboardingAgentExample33 => 'สัปดาห์นี้คุณพูดถึงมาราธอนสามครั้ง อยากได้แผนซ้อมไหม?';

  @override
  String get onboardingAgentExample34 => 'สามคนแนะนำหนังสือเรื่องเกียวโตเล่มเดียวกัน เพิ่มไว้ในรายการอ่านแล้ว';

  @override
  String get onboardingAgentExample35 => 'คุณบอกว่าจะโทรกลับหาพ่อ ให้กันเวลา 20 นาทีวันอาทิตย์ไหม?';

  @override
  String get onboardingAgentExample36 => 'บันทึกไอเดียตอนเดินกลับบ้านแล้ว ให้มีห้องสมุดเล็ก ๆ ที่ล็อบบี้';

  @override
  String get onboardingAgentExample37 => 'วันพฤหัสฯ คุณอยากถามมายาเรื่องงาน ให้เตรียมโน้ตไว้ไหม?';

  @override
  String get onboardingAgentExample38 => 'สรุปบทบรรยายมี 3 ประเด็นหลักกับคำถามที่คุณถาม อยากได้ไหม?';

  @override
  String get onboardingAgentExample39 => 'ตอนกินข้าวเย็นคุณบอกว่าไปลิสบอนปี 2019 ไม่ใช่ 2018 ให้เช็กไหม?';

  @override
  String get onboardingAgentExample40 => 'ตอนเดินเล่นคุณบอกเจนว่าจะส่งสูตรให้ ให้ส่งตอนนี้เลยไหม?';

  @override
  String get onboardingAgentExample41 => 'ลูกสาวคุณถามเรื่องดวงจันทร์สามครั้ง อยากได้คำตอบแบบที่เด็กเข้าใจไหม?';

  @override
  String get onboardingAgentExample42 => 'คุณเรียกผู้รับเหมาว่า “คนที่ขับรถตู้” อยากได้เบอร์เขาไหม?';

  @override
  String get onboardingAgentExample43 => 'ตรงทางเดินคุณบอกว่า “คุยเรื่องงบอีกทีวันพฤหัสฯ” ให้ลงปฏิทินไหม?';

  @override
  String get onboardingAgentExample44 => 'ยังจะวิ่ง 5 กม. วันเสาร์ตามที่บอกไว้ไหม? ให้เตือนตอน 6:30 น. ไหม?';

  @override
  String get onboardingAgentExample45 => 'คุณบอกอานาว่ายกเลิกทริปเบอร์ลินแล้ว ให้ยกเลิกที่พักที่กันไว้ไหม?';

  @override
  String get onboardingAgentExample46 => 'คุณบอกว่าร้านอาหารไทยปิดสี่ทุ่ม ตอนนี้ 21:40 น. ให้โทรไปก่อนไหม?';

  @override
  String get onboardingAgentExample47 => 'คุณบอกว่าต้นโหระพาเริ่มเหี่ยว ให้ตั้งเตือนรดน้ำไหม?';

  @override
  String get homeListeningHintMessage => 'พูดคุยตามปกติ สรุปจะแสดงขึ้นไม่กี่นาทีหลังจากคุณพูดจบ';

  @override
  String get homeSampleConversationTitle => 'วันแรกของคุณกับ Omi';

  @override
  String get homeSampleConversationLabel => 'ตัวอย่าง';

  @override
  String get homeSampleConversationSummary =>
      'คลินิกทันตกรรมต้องเลื่อนนัดขูดหินปูนวันพฤหัสของคุณ เขาเสนอวันศุกร์ 10 โมง และจะกันไว้ให้ถ้าคุณโทรกลับภายในวันพุธ';

  @override
  String get homeSampleConversationTask => 'โทรหาคลินิกทันตกรรมภายในวันพุธเพื่อยืนยันวันศุกร์ 10 โมง';

  @override
  String get homeSampleConversationLine1 =>
      'สวัสดีค่ะ โทรจากคลินิกทันตกรรมนะคะ เราต้องขอเลื่อนนัดขูดหินปูนวันพฤหัสของคุณค่ะ';

  @override
  String get homeSampleConversationLine2 => 'วันศุกร์น่าจะได้ ขอเช็กก่อนแล้วจะโทรกลับครับ';

  @override
  String get homeSampleConversationLine3 => 'ได้ค่ะ วันศุกร์ 10 โมงว่างอยู่ โทรกลับภายในวันพุธ แล้วเราจะกันไว้ให้ค่ะ';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'กำลังเตรียม $doneString จาก $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'บันทึกแล้ว $savedString จาก $totalString ไฟล์ อ่านไม่ได้ $failedString ไฟล์';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'พื้นที่ว่างไม่พอ การบันทึกเสียงนี้ต้องใช้พื้นที่ว่างประมาณ $gigabytesString GB';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'มีการบันทึก $count รายการที่จับคู่กับบัญชีของคุณไม่ได้',
      one: 'มีการบันทึก 1 รายการที่จับคู่กับบัญชีของคุณไม่ได้',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'อาจมาจากบัญชีอื่นที่เคยใช้ในโทรศัพท์เครื่องนี้',
      one: 'อาจมาจากบัญชีอื่นที่เคยใช้ในโทรศัพท์เครื่องนี้',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'ดาวน์โหลดทั้งหมด';

  @override
  String get captureCheckSttKey => 'ตรวจสอบ API key';

  @override
  String get captureSttAudioRefused => 'เสียงบางส่วนยังไม่ได้ถอดความ';

  @override
  String get capturePhoneWarm => 'โทรศัพท์ร้อน พักชั่วคราว';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'รับฟรีเพิ่มอีก $days วัน ช่วงทดลองใช้ของคุณจะมีถึง $date';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'รับฟรีเพิ่มอีก $days วัน';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'เรียบร้อย ช่วงทดลองใช้ฟรีของคุณมีถึง $date';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/เดือน ในปีแรก';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/เดือน ในปีถัดไป';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'เรียกเก็บปีละครั้ง: $amount ในวันที่ $date จากนั้นปีละ $renewal วันนี้ไม่มีการเรียกเก็บเงิน';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'แผนของคุณจะเปลี่ยนเป็นรายปี เรียกเก็บปีละครั้ง: $amount ในวันที่ $date จากนั้นปีละ $renewal วันนี้ไม่มีการเรียกเก็บเงิน';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'อยู่ต่อในราคา $price/เดือน';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'เรียบร้อย คุณจะถูกเรียกเก็บ $amount ในวันที่ $date';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount เรียกเก็บในวันที่ $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'เท่ากับ $price/เดือน ตลอดหนึ่งปี จากนั้นปีละ $renewal วันนี้ไม่มีการเรียกเก็บเงิน';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'แผนของคุณจะเปลี่ยนเป็นรายปี เท่ากับ $price/เดือน ตลอดหนึ่งปี จากนั้นปีละ $renewal วันนี้ไม่มีการเรียกเก็บเงิน';
  }

  @override
  String get cancelOfferConfirmKeep => 'คงแผนของฉันไว้';

  @override
  String get cancelTrialTitle30 => 'รับ 30 วัน ฟรี';

  @override
  String get cancelTrialTitle45 => 'รับเพิ่มอีก 15 วัน ฟรี';

  @override
  String get cancelTrialSub30 => 'หนึ่งสัปดาห์ผ่านไปเร็ว เราให้คุณทั้งเดือน';

  @override
  String get cancelTrialSub45 => 'ยังไม่แน่ใจใช่ไหม ค่อยๆ ลองได้ เราให้ฟรี';

  @override
  String get cancelTrialBadge => 'ข้อเสนอครั้งเดียว';

  @override
  String get cancelTrialWas7 => '7 วัน';

  @override
  String get cancelTrialWas30 => '30 วัน';

  @override
  String get cancelTrialFree30 => '30 วัน\nฟรี';

  @override
  String get cancelTrialFree45 => '45 วัน\nฟรี';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => 'วันนี้ \$0';

  @override
  String get cancelTrialTodayBody => 'ทุกอย่างใน Pro ยังใช้ได้เหมือนเดิม';

  @override
  String get cancelTrialReminder => 'ไม่มีเซอร์ไพรส์';

  @override
  String get cancelTrialReminderBody => 'เราจะเตือนคุณ 3 วันก่อนสิ้นสุด';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'ฟรีถึง $date จากนั้น $price ต่อปี ยกเลิกได้ทุกเมื่อก่อนถึงวันนั้น';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'ฟรีถึง $date จากนั้น $price ต่อเดือน ยกเลิกได้ทุกเมื่อก่อนถึงวันนั้น';
  }

  @override
  String get cancelTrialAccept30 => 'รับ 30 วันฟรี';

  @override
  String get cancelTrialAccept45 => 'รับเพิ่มอีก 15 วันฟรี';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'เดือนหน้าเพียง $price';
  }

  @override
  String get cancelPaidTitleYear => 'เราช่วยจ่ายครึ่งหนึ่งสำหรับปีหน้า';

  @override
  String get cancelPaidSubtitle => 'ใช้ Omi Pro ต่อและเก็บสิทธิประโยชน์ทั้งหมดไว้';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'รับสิทธิ์ 1 เดือนในราคา $price';
  }

  @override
  String get cancelPaidAcceptYear => 'รับสิทธิ์ใช้ฟรี 6 เดือน';

  @override
  String get cancelPaidFreeYear => '6 เดือน\nฟรี';

  @override
  String get cancelPaidUnitYear => 'สำหรับการต่ออายุปีถัดไป';

  @override
  String get cancelPaidUnitMonth => 'สำหรับ Omi Pro เต็มเดือน';

  @override
  String cancelPaidTodayYear(String date) {
    return 'คุณชำระเงินไว้ถึงวันที่ $date แล้ว';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'เดือนราคา $price ของคุณเริ่มวันที่ $date';
  }

  @override
  String get cancelPaidFact => 'ทุกฟีเจอร์ยังใช้ได้เหมือนเดิม';

  @override
  String get cancelPaidFactBody => 'ใช้ทุกฟีเจอร์ของ Omi Pro ต่อได้';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price ในวันที่ $date จากนั้นเดือนละ $renewal ตั้งแต่วันที่ $renewalDate ยกเลิกได้ทุกเมื่อ';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price สำหรับหนึ่งปีในวันที่ $date จากนั้นปีละ $renewal ตั้งแต่วันที่ $renewalDate ยกเลิกได้ทุกเมื่อ';
  }

  @override
  String get deviceCalendarTitle => 'ปฏิทินอุปกรณ์';

  @override
  String get deviceCalendarConnectBody => 'ซิงค์ปฏิทินจากอุปกรณ์นี้เพื่อใช้สำหรับโน้ตการประชุมและแชท';

  @override
  String get deviceCalendarAccessOff => 'การเข้าถึงปฏิทินปิดอยู่ เปิดได้ในการตั้งค่า';

  @override
  String get deviceCalendarNoCalendars => 'ไม่มีปฏิทินในอุปกรณ์นี้';

  @override
  String get deviceCalendarOnThisDevice => 'ในอุปกรณ์นี้';

  @override
  String get deviceCalendarSynced => 'ซิงค์ปฏิทินแล้ว';

  @override
  String get paywallTrialMonthlyNoTrial => 'ไม่มีช่วงทดลองใช้ฟรี';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price เรียกเก็บวันนี้';
  }

  @override
  String get paywallPlanHeadline => 'นี่คือสิ่งที่คุณได้รับกับ Omi Pro';

  @override
  String get syncWaitingAutoRetry =>
      'เสียงของคุณถูกบันทึกไว้ในโทรศัพท์เครื่องนี้แล้ว Omi จะพยายามอัปโหลดโดยอัตโนมัติต่อไป';

  @override
  String get syncBackupChecking => 'Omi กำลังตรวจสอบว่าเซิร์ฟเวอร์ได้รับเสียงที่บันทึกแบบสดทั้งหมดหรือไม่';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'การดำเนินการนี้จะลบไฟล์เสียงทั้งหมด $count ไฟล์ในการบันทึกนี้';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration ในโทรศัพท์นี้ที่ยังไม่ได้ยืนยันการถอดเสียง';
  }

  @override
  String get syncReviewRecordings => 'ตรวจสอบการบันทึก';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'ส่งการบันทึก $duration จากโทรศัพท์นี้ไปให้ Omi ถอดเสียงหรือไม่ ซึ่งจะใช้นาทีคลาวด์';
  }

  @override
  String get syncSendToCloud => 'ส่งไปยังคลาวด์';

  @override
  String get syncKeepOnPhone => 'เก็บไว้ในโทรศัพท์';

  @override
  String get syncPhoneReviewFailed =>
      'ขณะนี้ยังใช้การบันทึกเหล่านี้สำหรับการถอดเสียงบนคลาวด์ไม่ได้ กรุณาลองใหม่ภายหลัง';

  @override
  String get checkingRecording => 'กำลังตรวจสอบการบันทึก…';

  @override
  String get noFailedRecordings => 'ไม่มีการบันทึกที่ล้มเหลว';

  @override
  String get reprocessShort => 'ประมวลผลใหม่';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count แหล่งข้อมูล',
      one: '1 แหล่งข้อมูล',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'โปรเจกต์';

  @override
  String get taskProjectUnknown => 'โปรเจกต์ไม่พร้อมใช้งาน';

  @override
  String get taskProjectNew => 'โปรเจกต์ใหม่';

  @override
  String get taskProjectRename => 'เปลี่ยนชื่อโปรเจกต์';

  @override
  String get taskProjectArchive => 'จัดเก็บโปรเจกต์';

  @override
  String get taskProjectRestore => 'กู้คืนโปรเจกต์';

  @override
  String get taskProjectAnchor => 'เลือกงานที่ยังไม่ได้มอบหมายเพื่อเริ่มโปรเจกต์นี้';

  @override
  String get taskProjectName => 'ชื่อโปรเจกต์';

  @override
  String get taskProjectMove => 'ย้ายไปยังโปรเจกต์';

  @override
  String get taskProjectError => 'ไม่สามารถอัปเดตโปรเจกต์ได้ กรุณาลองใหม่อีกครั้ง';

  @override
  String get taskProjectLoadError => 'ไม่สามารถโหลดโปรเจกต์ได้';

  @override
  String get taskProjectPartial => 'ย้ายบางงานไม่สำเร็จ กรุณาตรวจสอบว่าโปรเจกต์และงานมีเป้าหมายเดียวกัน';

  @override
  String get taskProjectArchived => 'จัดเก็บแล้ว';

  @override
  String get taskProjectMismatch => 'เลือกโปรเจกต์ที่เปิดอยู่ซึ่งมีเป้าหมายเดียวกัน';

  @override
  String taskProjectAuto(String name) {
    return 'เพิ่มไปยัง $name แล้ว';
  }

  @override
  String get taskProjectCreateFailed => 'ไม่สามารถสร้างโปรเจกต์ใหม่ได้ งานนี้อาจมีโปรเจกต์อยู่แล้ว';

  @override
  String get projectCreateAction => 'สร้างโปรเจกต์';

  @override
  String get projectFirstTask => 'งานแรก';

  @override
  String get projectChooseTask => 'เลือกงานที่มีอยู่';

  @override
  String get projectNoProjects => 'ยังไม่มีโปรเจกต์';

  @override
  String get projectEmptyHint => 'จัดกลุ่มงานที่เกี่ยวข้องไว้ในโปรเจกต์เพื่อให้อยู่ด้วยกัน';

  @override
  String get projectAlreadyExists => 'มีโปรเจกต์ที่ชื่อนี้อยู่แล้ว';

  @override
  String get projectArchivedHint => 'กู้คืนโปรเจกต์นี้ก่อนเพิ่มงาน';

  @override
  String get projectSavedTaskRetry => 'บันทึกงานแล้ว ลองอีกครั้งเพื่อสร้างโปรเจกต์ให้เสร็จ';

  @override
  String get projectUseTask => 'ใช้งานนี้';

  @override
  String get projectChooseTitle => 'เลือกงาน';

  @override
  String get projectCreatedFeedback => 'สร้างโปรเจกต์แล้ว';

  @override
  String get taskProjectPickerTitle => 'โปรเจกต์';

  @override
  String get syncDetailsWaitingToUpload => 'กำลังรออัปโหลด';

  @override
  String get syncDetailsOnDeviceOnly => 'อยู่ในอุปกรณ์เท่านั้น';

  @override
  String get dreamReportExplainer =>
      'Dream จัดระเบียบบัญชีของคุณให้เรียบร้อยในเบื้องหลัง โดยจะแก้ไขคำพิมพ์ผิดและชื่อที่ได้ยินผิดในบทสนทนาของคุณ รวมรายการที่ซ้ำกันเข้าด้วยกัน และเปลี่ยนสิ่งที่คุณพูดถึงให้กลายเป็นความทรงจำและงานที่แนะนำ';

  @override
  String get dreamReportPassExplainer =>
      'แต่ละรอบการทำงานคือหนึ่งรอบตรวจ: การตรวจดูสิ่งที่เปลี่ยนแปลงในบัญชีของคุณตั้งแต่รอบก่อนหน้า ในหน้า “การเปลี่ยนแปลงล่าสุด” คุณสามารถเลิกทำการเปลี่ยนแปลงใด ๆ ที่ Dream ทำได้';

  @override
  String get googleTasksDueDateOnly =>
      'งานของคุณจะซิงค์ไปยังบัญชี Google Tasks ของคุณ โดย Google Tasks จะเก็บวันครบกำหนดไว้แต่ไม่เก็บเวลา ดังนั้นการแจ้งเตือนของ Omi เองจึงยังคงแจ้งคุณตามเวลาที่คุณตั้งไว้';

  @override
  String get phoneRecordingsPickerTitle => 'การบันทึกเสียงในเครื่อง';

  @override
  String get phoneRecordingsPickerHint =>
      'เลือกการบันทึกเสียงที่ต้องการให้ถอดข้อความในคลาวด์ จะไม่มีอะไรถูกส่งจนกว่าคุณจะยืนยัน';

  @override
  String get phoneRecordingsSearch => 'ค้นหาตามวันหรือเวลา';

  @override
  String get phoneRecordingFromOmi => 'จาก Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'เลือกการบันทึกเสียงไว้ $count รายการ',
      one: 'เลือกการบันทึกเสียงไว้ 1 รายการ',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'ส่ง $duration ไปยังคลาวด์';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ส่งการบันทึกเสียง $count รายการไปยังคลาวด์ใช่ไหม',
      one: 'ส่งการบันทึกเสียง 1 รายการไปยังคลาวด์ใช่ไหม',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'ข้อมูลสำรองบทสนทนาที่บันทึกไว้';

  @override
  String get storageSavedBackupsSubtitle =>
      'บทสนทนาของคุณถูกบันทึกไว้แล้ว การลบสำเนาในโทรศัพท์เหล่านี้จะช่วยเพิ่มพื้นที่ว่าง แต่ช่วงเสียงสั้น ๆ ที่การถอดข้อความในเครื่องพลาดไปจะไม่สามารถกู้คืนได้';

  @override
  String get storageDeleteBackups => 'ลบข้อมูลสำรองจากโทรศัพท์เครื่องนี้';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'ลบข้อมูลสำรองบทสนทนา $duration หรือไม่';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'บทสนทนาที่บันทึกไว้ของคุณจะยังอยู่ครบถ้วน แต่ช่วงเสียงสั้น ๆ ที่การถอดข้อความในเครื่องพลาดไปจะไม่สามารถกู้คืนจากสำเนาเหล่านี้ได้อีก การซิงค์จะหยุดชั่วคราวระหว่างการลบ';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'จะลบข้อมูลสำรองบทสนทนาที่บันทึกไว้ $duration ด้วย ช่วงเสียงสั้น ๆ ที่การถอดข้อความในเครื่องพลาดไปจะไม่สามารถกู้คืนได้อีกต่อไป';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'ประวัติการเชื่อมต่อไม่พร้อมใช้งาน';

  @override
  String get beeAudioKeyTitle => 'คีย์เสียง Bee';

  @override
  String get beeAudioKeyIntro =>
      'เฟิร์มแวร์ Bee 0.6.1 ขึ้นไปจะเข้ารหัสเสียง Omi ถอดรหัสเสียงบนโทรศัพท์เครื่องนี้ด้วยคีย์ของสายรัดข้อมือของคุณ สายรัดข้อมือที่มีคีย์อยู่แล้วจะไม่รับคีย์ใหม่ Omi จึงต้องใช้คีย์ที่สายรัดข้อมือใช้อยู่ ดึงคีย์ด้วยการเข้าสู่ระบบ Bee หรือวางคีย์หากคุณมีอยู่แล้ว ต้องดึงคีย์เพียงครั้งเดียว หลังจากนั้นจะใช้ซ้ำได้';

  @override
  String get beeAudioKeyStoredNone => 'ไม่มีคีย์ที่บันทึกไว้สำหรับสายรัดข้อมือนี้';

  @override
  String get beeAudioKeyStoredToken => 'บันทึกแล้ว: โทเค็นคีย์ Bee แบบเต็ม';

  @override
  String get beeAudioKeyStoredBareKey => 'บันทึกแล้ว: คีย์เสียงขนาด 16 ไบต์';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'การเชื่อมต่อล่าสุด: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'ดึงคีย์ด้วยการเข้าสู่ระบบ Bee';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi ส่งคำขอแบบเดียวกับแอป Bee วางโทเค็นเซสชันของคุณ (ส่วนหัว x-bee-token จากคำขอของแอป Bee) และวลีกู้คืน หรือค่า x-bee-proof และ x-bee-secret จากคำขอเดียวกัน ข้อมูลเหล่านี้ส่งไปยังเซิร์ฟเวอร์ของ Bee เท่านั้นและจะไม่ถูกบันทึก ระบบเก็บเฉพาะคีย์ที่ดึงมาได้ไว้ในพื้นที่จัดเก็บที่ปลอดภัยของโทรศัพท์เครื่องนี้';

  @override
  String get beeAudioKeyConnectFirst => 'เชื่อมต่อสายรัดข้อมือก่อน เพื่อให้ Omi อ่านรหัสอุปกรณ์ได้';

  @override
  String get beeAudioKeySessionTokenLabel => 'โทเค็นเซสชัน (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'วลีกู้คืน';

  @override
  String get beeAudioKeyOrProofSecret => 'หรือใช้ค่าต่อไปนี้แทนวลีกู้คืน:';

  @override
  String get beeAudioKeyProofLabel => 'หลักฐาน (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'ข้อมูลลับ (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'ดึงคีย์';

  @override
  String get beeAudioKeyFetching => 'กำลังดึง...';

  @override
  String get beeAudioKeyPasteTitle => 'วางคีย์ที่คุณมีอยู่แล้ว';

  @override
  String get beeAudioKeyPasteBody =>
      'วางคีย์เสียงขนาด 16 ไบต์ หรือโทเค็นคีย์ Bee แบบเต็มขนาด 108 ไบต์ ในรูปแบบ hex หรือ base64 วางเฟรมติดตั้งคีย์ทั้งเฟรมก็ได้ ระบบจะลบ 18 C0 ที่อยู่ด้านหน้าให้อัตโนมัติ';

  @override
  String get beeAudioKeyPasteLabel => 'คีย์หรือโทเค็นคีย์';

  @override
  String get beeAudioKeyInvalid => 'ต้องเป็นคีย์ขนาด 16 ไบต์ หรือโทเค็นคีย์ Bee ขนาด 108 ไบต์ ในรูปแบบ hex หรือ base64';

  @override
  String get beeAudioKeyWrongBracelet => 'โทเค็นคีย์นี้ออกให้กับสายรัดข้อมืออื่น';

  @override
  String get beeAudioKeySave => 'บันทึกคีย์';

  @override
  String get beeAudioKeyReplace => 'แทนที่คีย์';

  @override
  String get beeAudioKeyCopy => 'คัดลอกคีย์';

  @override
  String get beeAudioKeyRemove => 'ลบคีย์';

  @override
  String get beeAudioKeyRemoveTitle => 'ลบคีย์เสียง Bee ใช่ไหม';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi จะถอดรหัสเสียงจากสายรัดข้อมือนี้ไม่ได้จนกว่าคุณจะเพิ่มคีย์อีกครั้ง คีย์บนสายรัดข้อมือจะไม่เปลี่ยน หากต้องการเก็บคีย์ไว้ ให้คัดลอกคีย์ก่อน';

  @override
  String get beeAudioKeySaved => 'บันทึกคีย์แล้ว ยกเลิกการเชื่อมต่อแล้วเชื่อมต่อสายรัดข้อมืออีกครั้งเพื่อใช้คีย์';

  @override
  String get beeAudioKeyCopied => 'คัดลอกคีย์แล้ว โปรดเก็บไว้ในที่ส่วนตัว';

  @override
  String get beeAudioKeySaveFailed => 'บันทึกคีย์ไม่ได้';

  @override
  String get beeAudioKeyFetchFailed => 'ดึงคีย์ไม่ได้ โปรดลองอีกครั้ง';

  @override
  String get beeFetchSessionRejected => 'Bee ไม่ยอมรับโทเค็นเซสชัน คัดลอกโทเค็นใหม่แล้วลองอีกครั้ง';

  @override
  String get beeFetchRecoveryNotFound => 'Bee ไม่ได้ส่งคีย์กู้คืนสำหรับบัญชีนี้กลับมา';

  @override
  String get beeFetchWrongPassphrase => 'วลีกู้คืนไม่ตรงกัน ตรวจสอบคำแล้วลองอีกครั้ง';

  @override
  String get beeFetchCredentialsRejected => 'Bee ไม่ยอมรับหลักฐานและข้อมูลลับ';

  @override
  String get beeFetchUnreadableResponse => 'การตอบกลับจาก Bee ไม่มีโทเค็นคีย์สำหรับสายรัดข้อมือนี้';

  @override
  String get beeFetchNetwork => 'ติดต่อเซิร์ฟเวอร์ของ Bee ไม่ได้ ตรวจสอบการเชื่อมต่อแล้วลองอีกครั้ง';

  @override
  String get beeFetchServerError => 'เซิร์ฟเวอร์ของ Bee แจ้งข้อผิดพลาด โปรดลองอีกครั้งในภายหลัง';

  @override
  String get beeEncryptionReady => 'เสียงที่เข้ารหัสทำงานได้แล้ว';

  @override
  String get beeEncryptionAwaitingAudio => 'ตั้งค่าคีย์แล้ว กำลังรอเสียงจากสายรัดข้อมือเพื่อยืนยัน';

  @override
  String get beeEncryptionOpus => 'สายรัดข้อมือส่งเสียงแบบ Opus ซึ่ง Omi ยังถอดรหัสจาก Bee ไม่ได้';

  @override
  String get beeEncryptionNoSecureIds => 'สายรัดข้อมือไม่ตอบสนองต่อคำขอรหัสที่ปลอดภัย';

  @override
  String get beeEncryptionSealedNoKey => 'สายรัดข้อมือมีคีย์อยู่แล้ว ดึงหรือวางคีย์ที่นี่ แล้วเชื่อมต่ออีกครั้ง';

  @override
  String get beeEncryptionNeedsFullToken =>
      'สายรัดข้อมือยังไม่มีคีย์ และต้องใช้โทเค็นคีย์ Bee แบบเต็มขนาด 108 ไบต์ ดึงโทเค็นด้วยการเข้าสู่ระบบ Bee';

  @override
  String get beeEncryptionInstallNoReply => 'สายรัดข้อมือไม่ตอบสนองต่อการติดตั้งคีย์';

  @override
  String get beeEncryptionInstallRejected => 'สายรัดข้อมือปฏิเสธโทเค็นคีย์';

  @override
  String get beeEncryptionNoSessionNonce => 'สายรัดข้อมือไม่ได้ส่ง nonce ของเซสชัน';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'ได้รับเสียงแต่ถอดรหัสไม่ได้ คีย์ที่บันทึกไว้อาจไม่ใช่คีย์ของสายรัดข้อมือนี้';

  @override
  String get beeEncryptionSetupFailed => 'ตั้งค่าเสียงที่เข้ารหัสไม่สำเร็จ เชื่อมต่ออีกครั้งเพื่อลองใหม่';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return '$name ของคุณใช้เฟิร์มแวร์ v$version ซึ่งเข้ารหัสเสียง\n\nOmi ถอดรหัสเสียงได้เมื่อมีคีย์เสียงของสายรัดข้อมือ: เปิดการตั้งค่าอุปกรณ์ แตะคีย์เสียง Bee ดึงคีย์ด้วยการเข้าสู่ระบบ Bee หรือวางคีย์ที่คุณมีอยู่แล้ว จากนั้นเชื่อมต่ออีกครั้ง\n\nการบันทึกเสียงจะใช้กับเฟิร์มแวร์นี้ไม่ได้จนกว่าจะเพิ่มคีย์';
  }

  @override
  String get beeAudioKeyCopyTitle => 'คัดลอกคีย์ใช่ไหม';

  @override
  String get beeAudioKeyCopyBody =>
      'ใครก็ตามที่มีคีย์นี้สามารถถอดรหัสเสียงจากสายรัดข้อมือของคุณได้ และแอปอื่นสามารถอ่านคลิปบอร์ดได้ ให้วางคีย์ไว้ในที่ส่วนตัวทันที Omi จะล้างคลิปบอร์ดหลังจาก 1 นาที';

  @override
  String get restoreNoPlanHint =>
      'ไม่พบแผนที่ใช้งานอยู่ การซื้อของคุณมี Pro รวมอยู่หรือไม่ กรุณาตรวจสอบลิงก์หรือโค้ดในอีเมลคำสั่งซื้อของคุณ';

  @override
  String get restoreEnterCode => 'ป้อนโค้ด';

  @override
  String get shopifyClaimUsed => 'ข้อเสนอนี้ถูกใช้สิทธิ์ไปแล้ว';

  @override
  String get shopifyClaimHasPlan => 'คุณมีแผนที่ใช้งานอยู่แล้ว';

  @override
  String get shopifyClaimRevoked => 'ข้อเสนอนี้ไม่พร้อมใช้งานอีกต่อไปแล้ว';

  @override
  String get shopifyClaimInvalid => 'ลิงก์นี้ไม่ถูกต้อง กรุณาตรวจสอบลิงก์ต้นฉบับในอีเมลคำสั่งซื้อของคุณ';

  @override
  String get shopifyClaimFailed => 'ไม่สามารถใช้สิทธิ์ Omi Pro ได้ กรุณาลองใหม่อีกครั้ง';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro ใช้งานได้ถึง $date';
  }

  @override
  String get playRestoreOtherSignInTitle => 'เราพบ Omi Pro ของคุณแล้ว';

  @override
  String get playRestoreUnavailableTitle => 'คืนค่าไม่สำเร็จ';

  @override
  String get summaryReadingTranscript => 'กำลังอ่านบทถอดความ…';

  @override
  String get summaryGeneratingTitle => 'กำลังสร้างชื่อ…';

  @override
  String get summarySafeToLeave => 'ทำงานในเบื้องหลัง · ปิดหน้าได้อย่างปลอดภัย';

  @override
  String get summaryStageTranscriptReady => 'บทถอดความพร้อมแล้ว';

  @override
  String get summaryStageTitleAndActionItems => 'ชื่อ & สิ่งที่ต้องทำ';

  @override
  String get freePlanPhoneOnlyDesc => 'แผนฟรีของคุณจะถอดความบนโทรศัพท์ของคุณ อัปเกรดเพื่อถอดความผ่านคลาวด์';

  @override
  String get cloudHeldAudioBodyFree =>
      'กดแต่ละครั้งจะใช้นาทีของเดือนนี้เปลี่ยนการบันทึกเสียงหนึ่งรายการเป็นบทถอดความโดยไม่มีสรุป';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'เสียงนี้เป็นของบทสนทนาที่บันทึกไว้แล้ว โทรศัพท์ของคุณจึงถอดความไม่ได้ อัปเกรดเป็น Omi Pro เพื่อถอดความผ่านคลาวด์';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'โทรศัพท์ของคุณจะถอดความ $freeAmount ให้ฟรีขณะชาร์จ ส่วนอีก $linkedAmount เป็นของบทสนทนาที่บันทึกไว้และต้องใช้ Omi Pro';
  }

  @override
  String get continueOnThisPhone => 'ดำเนินการต่อบนโทรศัพท์เครื่องนี้';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'การถอดความผ่านคลาวด์จะสิ้นสุดในวันที่ $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'การถอดความผ่านคลาวด์ ถึง $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'เก็บบทถอดความบนคลาวด์แบบทันทีต่อไปด้วย Omi Pro มิฉะนั้น Omi จะเปลี่ยนไปใช้การถอดความบนอุปกรณ์ฟรีแบบไม่จำกัด—โดยอัตโนมัติตอนกลางคืนขณะโทรศัพท์ชาร์จอยู่ หรือตามต้องการได้ทุกเมื่อ (ใช้แบตเตอรี่)';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'โทรศัพท์เครื่องนี้ถอดความบนอุปกรณ์ไม่ได้ อัปเกรดเป็น Omi Pro เพื่อถอดความต่อได้หลังจาก $date';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'ทำไมโทรศัพท์เครื่องนี้ถึงถอดความไม่ได้';

  @override
  String get phoneHelpAndroid17Body =>
      'การถอดความออฟไลน์ถูกหยุดชั่วคราวบน Android 17 เพื่อป้องกันไม่ให้แอปหยุดทำงาน ไฟล์บันทึกเสียงของคุณยังคงเก็บไว้อย่างปลอดภัยบนโทรศัพท์ของคุณ—หรืออัปเกรดเป็น Omi Pro เพื่อถอดความผ่านคลาวด์แบบทันที';

  @override
  String get phoneHelpProcessorBody =>
      'การถอดความบนอุปกรณ์ต้องใช้โปรเซสเซอร์โทรศัพท์แบบ 64-บิต ที่รองรับ ไฟล์บันทึกเสียงของคุณยังคงเก็บไว้อย่างปลอดภัยบนโทรศัพท์ของคุณ—หรืออัปเกรดเป็น Omi Pro เพื่อถอดความผ่านคลาวด์แบบทันที';

  @override
  String get phoneHelpUnavailableBody =>
      'การถอดความบนอุปกรณ์ยังไม่รองรับโทรศัพท์เครื่องนี้หรือภาษานี้ ไฟล์บันทึกเสียงของคุณยังคงเก็บไว้อย่างปลอดภัยบนโทรศัพท์ของคุณ—หรืออัปเกรดเป็น Omi Pro เพื่อถอดความผ่านคลาวด์แบบทันที';

  @override
  String get phoneHelpLinkedTitle => 'ทำไมโทรศัพท์ของคุณถึงถอดความส่วนนี้ไม่ได้';

  @override
  String get phoneHelpLinkedBody =>
      'เสียงนี้เป็นเสียงพูดเพิ่มเติมของบทสนทนาที่บันทึกไว้ในคลาวด์แล้ว การถอดความบนโทรศัพท์ของคุณจะทำให้เกิดบทสนทนาซ้ำ อัปเกรดเป็น Omi Pro เพื่อรวมส่วนนี้เข้ากับบทสนทนาที่บันทึกไว้ของคุณโดยอัตโนมัติ';

  @override
  String get phoneHelpHowTitle => 'การถอดความบนโทรศัพท์ทำงานอย่างไร';

  @override
  String get phoneHelpChargingTitle => 'ฟรีตลอดคืนขณะชาร์จ';

  @override
  String get phoneHelpChargingBody =>
      'Omi จะถอดความไฟล์บันทึกเสียงที่เก็บไว้โดยอัตโนมัติขณะเสียบชาร์จอยู่ (ต้องใช้ Wi-Fi ครั้งเดียวเพื่อดาวน์โหลดโมเดลเสียงพูด)';

  @override
  String get phoneHelpOnDemandTitle => 'ตามต้องการได้ทุกเมื่อ';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'แตะ $button เพื่อดำเนินการทันที (ใช้แบตเตอรี่)';
  }

  @override
  String get phoneHelpProTitle => 'ทันทีด้วย Omi Pro';

  @override
  String get phoneHelpProBody => 'อัปเกรดเพื่อรับบทถอดความบนคลาวด์แบบเรียลไทม์และป้ายชื่อผู้พูดโดยไม่ต้องรอชาร์จ';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name ยังไม่ได้ตั้งค่าเสียง คัดลอกพรอมป์ต์นี้แล้ววางให้ $name เพื่อให้ตอบปุ่มบนเพนดันต์ของคุณได้';
  }

  @override
  String get leadAgentCopySetupPrompt => 'คัดลอกคำสั่งตั้งค่าเสียง';

  @override
  String leadAgentSentTo(String name) {
    return 'ส่งถึง $name แล้ว';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'ส่งถึง $name แล้ว · ส่งสำเร็จ';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'ส่งถึง $name แล้ว · อยู่ในคิว';
  }

  @override
  String get personaSourcesTitle => 'ให้เพอร์โซนาของคุณใช้ข้อมูลส่วนตัวไหม';

  @override
  String get personaSourcesPublishTitle => 'ทำให้เพอร์โซนาของคุณเป็นแบบสาธารณะไหม';

  @override
  String personaSourcesPublicBody(String name) {
    return '“$name” เป็นแบบสาธารณะ ผู้ที่แชทกับมันสามารถเรียนรู้จากทุกอย่างที่มันใช้';
  }

  @override
  String get personaSourcesNow => 'ขณะนี้ข้อมูลดังกล่าวอาจรวมถึงความทรงจำส่วนตัวและบทสนทนาล่าสุดของคุณ';

  @override
  String personaSourcesPublishBody(String name) {
    return 'เมื่อ “$name” เป็นแบบสาธารณะแล้ว ผู้ที่แชทกับมันจะเรียนรู้จากทุกอย่างที่มันใช้ได้ เลือกว่าจะให้เป็นอะไร';
  }

  @override
  String get personaSourcesPublicOnly => 'ใช้เฉพาะข้อมูลสาธารณะ';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'เฉพาะความทรงจำที่ตั้งเป็นสาธารณะและโพสต์ X ที่เชื่อมต่อไว้ของคุณ Omi จะเขียนเพอร์โซนาและคำอธิบายของเพอร์โซนาใหม่ให้ตรงกัน';

  @override
  String get personaSourcesAllow => 'อนุญาตข้อมูลส่วนตัว';

  @override
  String get personaSourcesAllowDetail =>
      'รวมถึงความทรงจำส่วนตัวและบทสนทนาล่าสุดของคุณด้วย ผู้อื่นอาจรู้ว่าในนั้นมีอะไร';

  @override
  String get personaSourcesLater =>
      'จะไม่มีอะไรเปลี่ยนแปลงจนกว่าคุณจะเลือก คุณสามารถตอบหรือเปลี่ยนแปลงได้ในการตั้งค่า ภายใต้ข้อมูลและความเป็นส่วนตัว';

  @override
  String get personaSourcesChangeLater => 'คุณสามารถเปลี่ยนแปลงได้ภายหลังในการตั้งค่า ภายใต้ข้อมูลและความเป็นส่วนตัว';

  @override
  String get personaSourcesSavedPublicOnly => 'บันทึกแล้ว Omi กำลังเขียนเพอร์โซนาของคุณใหม่';

  @override
  String get personaSourcesSavedAllowed => 'บันทึกแล้ว เพอร์โซนาของคุณใช้ข้อมูลส่วนตัวได้';

  @override
  String get personaSourcesSetting => 'เพอร์โซนาสาธารณะ';

  @override
  String get personaSourcesSettingDetail => 'สิ่งที่ผู้อื่นเรียนรู้ได้จากเพอร์โซนาของคุณ';

  @override
  String get personaSourcesStatePublicOnly => 'ใช้เฉพาะความทรงจำสาธารณะและโพสต์ X';

  @override
  String get personaSourcesStateAllowed => 'ใช้ความทรงจำส่วนตัวและบทสนทนาได้';

  @override
  String get personaSourcesStateUnanswered => 'ยังไม่ได้เลือก ใช้บทสนทนาล่าสุดได้';

  @override
  String get freshNoOmiGetOne => 'ยังไม่มี Omi ใช่ไหม สั่งซื้อเลย';

  @override
  String get freshKickerPrivacy => 'ความเป็นส่วนตัว';

  @override
  String get freshDataEncrypted => 'เข้ารหัส';

  @override
  String get freshDataEncryptedDetail => 'ทั้งขณะส่งและขณะจัดเก็บ';

  @override
  String get freshDataOpenSource => 'โอเพนซอร์ส';

  @override
  String get freshDataOpenSourceDetail => 'ใครก็ตรวจสอบการทำงานได้';

  @override
  String get freshDataDelete => 'ลบได้ทุกเมื่อ';

  @override
  String get freshDataDeleteDetail => 'การสนทนาใดก็ได้ หรือข้อมูลทั้งหมด';

  @override
  String get freshKickerImportant => 'สำคัญ';

  @override
  String get freshPermissionsTitle => 'เปิดการแจ้งเตือนและตำแหน่ง';

  @override
  String get freshPermissionsNoteIphone => 'iPhone จะขออนุญาตทีละรายการ';

  @override
  String get freshPermissionsNotePhone => 'โทรศัพท์จะขออนุญาตทีละรายการ';

  @override
  String get freshSampleNotification => 'คุยกับ Sam: 3 งานที่ต้องทำต่อ';

  @override
  String get freshSamplePlace => 'ดื่มกาแฟกับ Sam';

  @override
  String get freshSamplePlaceDetail => 'ใจกลางเมือง · 10:30 น.';

  @override
  String get freshNotificationsOffTitle => 'การแจ้งเตือนปิดอยู่';

  @override
  String get freshNotificationsOffBody => 'เมื่อสรุปหรืองานพร้อมแล้ว คุณจะไม่ได้รับการแจ้งเตือน';

  @override
  String get freshLocationOffTitle => 'ตำแหน่งปิดอยู่';

  @override
  String get freshLocationOffBody => 'การสนทนาจะไม่แสดงว่าเกิดขึ้นที่ไหน';

  @override
  String get freshTurnOnInSettings => 'เปิดในการตั้งค่า';

  @override
  String get freshContinueWithout => 'ยังคงดำเนินการต่อไป';

  @override
  String get freshMoreLanguages => 'ภาษาเพิ่มเติม';

  @override
  String get freshRedLightReady => 'ไฟสีแดงหมายความว่าพร้อมเชื่อมต่อ';

  @override
  String get freshKickerTour => 'แนะนำการใช้งาน';

  @override
  String get freshTourBody => 'ลองใช้งานจริงแบบสั้นๆ ประมาณ 2 นาที';

  @override
  String get freshKickerAsk => 'ถาม';

  @override
  String get freshAskTitle => 'Omi ตอบคำถามของคุณได้';

  @override
  String get freshOneShortPress => 'กดสั้นๆ หนึ่งครั้ง';

  @override
  String get freshAskOutLoud => 'พูดถามอะไรก็ได้';

  @override
  String get freshPressAgain => 'กดปุ่มอีกครั้งเมื่อพูดจบ';

  @override
  String get freshVoiceOffDetail => 'คำตอบแสดงบนหน้าจอเท่านั้น';

  @override
  String get freshVoiceHeadphonesDetail => 'เป็นส่วนตัว ได้ยินแค่คุณ';

  @override
  String get freshVoiceAlwaysDetail => 'ใช้ลำโพงโทรศัพท์เมื่อไม่มีหูฟัง';

  @override
  String get freshKickerPower => 'เปิดและปิดเครื่อง';

  @override
  String get freshTurnOffTitle => 'ปิด Omi ของคุณ';

  @override
  String get freshTurnOffDetail => 'ไฟดับแล้ว Omi จะปิดเครื่อง';

  @override
  String get freshTurnOnTitle => 'เปิด Omi ของคุณอีกครั้ง';

  @override
  String get freshTurnOnPress => 'กดปุ่มหนึ่งครั้ง';

  @override
  String get freshTurnOnDetail => 'Omi จะสั่นและเริ่มบันทึกอีกครั้ง';

  @override
  String get freshLightBlue => 'สีน้ำเงิน';

  @override
  String get freshLightRed => 'สีแดง';

  @override
  String get freshLightNone => 'ไม่มีไฟ';

  @override
  String get freshLightReady => 'พร้อมเชื่อมต่อ';

  @override
  String get freshDoubleTapTitle => 'เลือกว่าการแตะสองครั้งจะทำอะไร';

  @override
  String get freshMuteDetail => 'หยุดบันทึกชั่วคราวเมื่อต้องการความเป็นส่วนตัว';

  @override
  String get freshEndDetail => 'บันทึกแล้วเริ่มการสนทนาใหม่';

  @override
  String get freshStarDetail => 'ทำเครื่องหมายว่าสำคัญ';

  @override
  String get freshAskSummary => 'กด พูด แล้วกดอีกครั้ง';

  @override
  String get freshVoiceAnswers => 'คำตอบด้วยเสียง';

  @override
  String get freshHoldButton => 'กดปุ่มค้างไว้';

  @override
  String get freshReplay => 'ดูคำแนะนำนี้อีกครั้งได้ทุกเมื่อในการตั้งค่า';

  @override
  String get freshKickerFirstRecording => 'การบันทึกครั้งแรก';

  @override
  String get freshWorkTitle => 'คุณทำงานอะไร';

  @override
  String get freshWorkFounder => 'ผู้ก่อตั้ง';

  @override
  String get freshWorkManager => 'ผู้จัดการ';

  @override
  String get freshWorkEngineer => 'วิศวกร';

  @override
  String get freshWhyTitle => 'ทำไมถึงเลือก Omi';

  @override
  String get freshChooseAny => 'เลือกได้หลายข้อ';

  @override
  String get freshWhyMeetings => 'การประชุม';

  @override
  String get freshWhyStudying => 'การเรียน';

  @override
  String get freshKickerOneQuestion => 'หนึ่งคำถาม';

  @override
  String get freshKickerAiTools => 'เครื่องมือ AI';

  @override
  String get freshAiToolsTitle => 'ให้ AI ของคุณมีหู';

  @override
  String freshAiToolsConnect(String app) {
    return 'เชื่อมต่อ $app';
  }

  @override
  String get freshKickerAlmostThere => 'ใกล้เสร็จแล้ว';

  @override
  String get freshUseOnMac => 'ใช้ Omi บน Mac ของคุณ';

  @override
  String get freshWhileYouWait => 'ระหว่างรอ';

  @override
  String get freshTrialReminder => 'เราจะเตือนคุณก่อนช่วงทดลองใช้จะสิ้นสุด';

  @override
  String get doubleTapAskOmi => 'ถาม Omi (ปิดการแตะครั้งเดียว)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'สรุปมีการเปลี่ยนแปลง การแก้ไขของคุณจึงไม่ได้บันทึก แตะสองครั้งที่สรุปเพื่อดูข้อความของคุณ';

  @override
  String taskAppNotDefault(String appName) {
    return 'บันทึกตัวเลือกของคุณแล้ว แต่ $appName ยังไม่ได้รับงานของคุณ';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName ยังไม่ยืนยันว่าอัปเดตเสร็จแล้ว รอสักครู่ แล้วลองอีกครั้งเพื่อตรวจสอบเวอร์ชัน';
  }

  @override
  String get omiStillPaused => 'Omi ยังหยุดชั่วคราวอยู่';

  @override
  String get phoneCallNumberInvalid => 'หมายเลขโทรศัพท์นี้ดูไม่ถูกต้อง โปรดตรวจสอบ หรือเพิ่มรหัสประเทศ';

  @override
  String get planChangedNowMessage => 'แพ็กเกจใหม่ของคุณมีผลใช้งานแล้ว';

  @override
  String get planChangedAfterTrialMessage =>
      'ช่วงทดลองใช้ฟรีของคุณยังคงดำเนินต่อไป แพ็กเกจใหม่ของคุณจะเริ่มเมื่อช่วงทดลองใช้สิ้นสุด';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'ตั้งเวลาเปลี่ยนแปลงแล้ว! แพ็กเกจรายปีของคุณจะใช้ต่อไปจนถึงสิ้นสุดรอบการเรียกเก็บเงิน จากนั้นจะเปลี่ยนเป็นรายเดือนโดยอัตโนมัติ';

  @override
  String get transcriptLineChanged => 'บรรทัดนี้เปลี่ยนไประหว่างที่คุณแก้ไขอยู่ เปิดอีกครั้งเพื่อแก้ให้ถูกต้อง';

  @override
  String get aiGenIconFailedSendAgain =>
      'แอปของคุณพร้อมแล้ว แต่สร้างไอคอนไม่สำเร็จ ส่งพรอมต์ของคุณอีกครั้งเพื่อลองสร้างเฉพาะไอคอนใหม่';

  @override
  String get summaryTranscriptionFailedTitle => 'ถอดเสียงไม่สำเร็จ';

  @override
  String get tasksLoadFailed => 'โหลดงานของคุณไม่สำเร็จ';

  @override
  String get couldNotLoadTask => 'โหลดงานนี้ไม่สำเร็จ';

  @override
  String get homeLockedProcess => 'แตะเพื่อประมวลผล';

  @override
  String get processingLimitReached => 'ถึงขีดจำกัดประจำเดือนแล้ว';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ประมวลผลการบันทึก $count รายการไหม',
      one: 'ประมวลผลการบันทึก $count รายการไหม',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ประมาณ $count นาที',
      one: 'ประมาณ $count นาที',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ประมาณ $hours ชั่วโมง',
      one: 'ประมาณ $hours ชั่วโมง',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'กำลังรอเสียง';

  @override
  String get agentHandoffNotDelivered => 'ส่งไม่ถึง';

  @override
  String get agentHandoffUnconfirmedTitle => 'ยังไม่ยืนยัน';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name อาจได้รับคำขอนี้แล้ว ตรวจดู $name ก่อนขออีกครั้ง';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name ถึงขีดจำกัดแล้ว';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name ไม่ได้เชื่อมต่อ';
  }

  @override
  String get agentHandoffDeclined => 'ไม่ได้ส่ง Omi ทำสิ่งนี้เองไม่ได้';

  @override
  String get agentHandoffEarlierMessages => 'ข้อความแชทล่าสุดจะถูกส่งไปด้วย';

  @override
  String get agentHandoffIncluded => 'รวมอยู่ในคำขอภายหลังแล้ว';

  @override
  String get agentHandoffAsksOnce => 'ครั้งต่อไป Omi จะส่งทันที พร้อมข้อความล่าสุดหากจำเป็น';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name จะตอบเมื่อคุณกดปุ่มบนเพนดันต์แทน Omi ด้วย คุณเปลี่ยนได้ในการเชื่อมต่อ';
  }

  @override
  String get pendantButtonTitle => 'ปุ่มเพนดันต์';

  @override
  String get pendantButtonOmiDetail => 'ตอบเมื่อคุณกดปุ่มบนเพนดันต์';

  @override
  String pendantButtonPressOnce(String name) {
    return 'กดหนึ่งครั้งเพื่อคุยกับ $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'ต้องตั้งค่าเสียง';

  @override
  String get pendantButtonSendTest => 'ส่งการทดสอบ';

  @override
  String get pendantButtonTestDelivered => 'ส่งถึงแล้ว';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'ส่งถึงแล้วใน $latencyMs มิลลิวินาที';
  }

  @override
  String get pendantButtonTestNotConfigured => 'ยังไม่ได้ตั้งค่ากล่องข้อความเสียง';

  @override
  String get pendantButtonTestNotListening => 'เอเจนต์ไม่ได้ฟังอยู่ในขณะนี้';

  @override
  String get pendantButtonTestWakeUnavailable => 'บริการปลุกไม่พร้อมใช้งาน — ลองอีกครั้ง';

  @override
  String get pendantButtonTestTimeout => 'หมดเวลารอ Webhook';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL ถูกปฏิเสธ';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook คืนค่า $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'ทดสอบบ่อยเกินไป รอหนึ่งนาทีแล้วลองอีกครั้ง';

  @override
  String get pendantButtonTestFailed => 'ส่งการทดสอบไม่สำเร็จ กรุณาลองอีกครั้ง';

  @override
  String get updatePaymentMethod => 'อัปเดตวิธีการชำระเงิน';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'เสียงที่ไม่มีการสำรองข้อมูลที่ยืนยันแล้ว ($duration) อาจสูญหายอย่างถาวร';
  }

  @override
  String get exportIncomplete => 'Omi ไม่สามารถรวมข้อมูลทั้งหมดของคุณได้ ไม่มีไฟล์ใดถูกแชร์';

  @override
  String get exportSaveFailed =>
      'ไม่สามารถบันทึกไฟล์ที่ส่งออกลงในอุปกรณ์นี้ได้ ตรวจสอบพื้นที่จัดเก็บที่ว่างแล้วลองใหม่อีกครั้ง';

  @override
  String get syncInvalidFile => 'Omi ไม่สามารถอัปโหลดไฟล์ในรูปแบบนี้ได้ กรุณาติดต่อฝ่ายสนับสนุนเพื่อขอความช่วยเหลือ';

  @override
  String get transcriptReadUnavailable => 'เราไม่สามารถโหลดบทถอดความนี้ได้ในขณะนี้';

  @override
  String get connectDotStepPaste => 'วางข้อความที่คัดลอกแล้วลงใน Dot ของคุณ';

  @override
  String get connectDotSetUp => 'ตั้งค่าใน Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'ออฟไลน์ · อัปเดตเมื่อ $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'รีเฟรชไม่สำเร็จ · อัปเดตเมื่อ $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'อัปเดตล่าสุดเมื่อ $time';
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
  String get batteryAfterFirstCharge => 'แบตเตอรี่จะแสดงหลังชาร์จครั้งแรก (~20–30 นาที)';

  @override
  String get batteryChargingFirstReading => 'กำลังชาร์จแบตเตอรี่ · อ่านค่าได้ใน ~20–30 นาที';

  @override
  String get batteryFirstChargeFullLabel => 'ชาร์จเต็ม';

  @override
  String get batteryFirstChargeFullValue => 'ประมาณ 45–60 นาที';

  @override
  String get batteryFirstChargeReliableLabel => 'การอ่านค่าที่น่าเชื่อถือ';

  @override
  String get batteryFirstChargeReliableValue => 'ชาร์จประมาณ 20–30 นาที';

  @override
  String get batteryFirstChargeSheetBody =>
      'เปอร์เซ็นต์แบตเตอรี่ของ Omi จะน่าเชื่อถือหลังชาร์จครั้งแรก ก่อนหน้านั้นเราจะซ่อนไว้เพื่อไม่ให้คุณเห็นตัวเลขที่ไม่แม่นยำ';

  @override
  String get batteryFirstChargeSheetTitle => 'การอ่านค่าแบตเตอรี่';

  @override
  String get batteryFirstChargeUnplugTip =>
      'ระหว่างชาร์จ การอ่านค่าอาจยังซ่อนอยู่จนกว่าคุณจะหยิบ Omi ออกจากที่ชาร์จชั่วครู่';

  @override
  String get pairingEmptyBlue => 'ไฟสีน้ำเงิน? ตัดการเชื่อมต่อ Omi ออกจากโทรศัพท์อีกเครื่องของคุณ';

  @override
  String get pairingEmptyRed => 'ไฟสีแดงค้างหรือกะพริบ? ถือ Omi ให้อยู่ใกล้ iPhone ของคุณ';

  @override
  String get pairingEmptyWake => 'ไม่มีไฟ? กดปุ่มของ Omi หนึ่งครั้ง ยังไม่ติดอีก? ให้ชาร์จไฟ';

  @override
  String get useLocationInChat => 'ใช้ตำแหน่งในแชท';

  @override
  String get useLocationInChatDesc =>
      'แชร์ตำแหน่งของคุณกับแชทของ Omi และการค้นหาเว็บ เพื่อรับคำตอบเกี่ยวกับพื้นที่ของคุณ เช่น สภาพอากาศและสถานที่ใกล้เคียง';

  @override
  String get pairingTurnBluetoothOn => 'เปิด Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth ปิดอยู่ เปิดขึ้นมาเพื่อค้นหา Omi ของคุณ';

  @override
  String get pairingBluetoothWaiting => 'Omi จะเริ่มค้นหาทันทีที่ Bluetooth พร้อม';

  @override
  String get pairingBluetoothUnavailable => 'ตรวจสอบการตั้งค่า Bluetooth ของโทรศัพท์แล้วลองใหม่อีกครั้ง';

  @override
  String get pairingNearbyDevices => 'อนุญาตอุปกรณ์ใกล้เคียง';

  @override
  String get pairingNearbyReason => 'Omi ต้องใช้สิทธิ์นี้เพื่อค้นหาและเชื่อมต่อกับอุปกรณ์สวมใส่ของคุณ';

  @override
  String get pairingLocationReason => 'Android เวอร์ชันนี้ต้องการสิทธิ์เข้าถึงตำแหน่งเพื่อค้นหา Omi ของคุณ';

  @override
  String get pairingNearbySettings => 'ในการตั้งค่า แตะสิทธิ์ แล้วอนุญาตอุปกรณ์ใกล้เคียงสำหรับ Omi';

  @override
  String get pairingLocationSettings => 'ในการตั้งค่า แตะสิทธิ์ แล้วอนุญาตให้ Omi เข้าถึงตำแหน่งขณะใช้แอป';

  @override
  String get pairingBluetoothOffTitle => 'เปิด Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'กำลังรอ Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth ใช้งานไม่ได้';

  @override
  String get setupGetOmiDevice => 'ซื้อ Omi';

  @override
  String get pairingErrorTryAgain => 'เชื่อมต่อไม่สำเร็จ ลองใหม่อีกครั้งนะ';
}
