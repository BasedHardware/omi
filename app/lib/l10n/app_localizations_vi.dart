// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Vietnamese (`vi`).
class AppLocalizationsVi extends AppLocalizations {
  AppLocalizationsVi([String locale = 'vi']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Chia sẻ báo cáo độ tin cậy của bản ghi âm';

  @override
  String get chunkTimelineSharingDescription =>
      'Gửi thời gian ghi âm, trạng thái tải lên và tình trạng thiết bị cho bộ phận hỗ trợ Omi để tìm hiểu nguyên nhân mất bản ghi. Báo cáo không chứa âm thanh hay bản chép lời.';

  @override
  String get sessionExpiredSignInAgain => 'Phiên đã hết hạn — hãy đăng nhập lại.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Cuộc trò chuyện';

  @override
  String get transcriptTab => 'Bản ghi';

  @override
  String get actionItemsTab => 'Nhiệm vụ';

  @override
  String get deleteConversationTitle => 'Xóa cuộc trò chuyện?';

  @override
  String get conversationDeleteCloudWarning =>
      'Các bản sao trên đám mây sẽ bị xóa khỏi tài khoản và tất cả thiết bị đã đồng bộ của bạn. Sau khi hết thời gian hoàn tác, thao tác xóa sẽ có hiệu lực vĩnh viễn.';

  @override
  String get deleteConversationMessage =>
      'Các nhiệm vụ, bản ghi âm và kỷ niệm liên quan cũng sẽ bị xóa. Những kỷ niệm bạn đã viết hoặc chỉnh sửa sẽ được giữ lại.';

  @override
  String get confirm => 'Xác nhận';

  @override
  String get cancel => 'Hủy';

  @override
  String get ok => 'Ok';

  @override
  String get delete => 'Xóa';

  @override
  String get add => 'Thêm';

  @override
  String get update => 'Cập nhật';

  @override
  String get save => 'Lưu';

  @override
  String get edit => 'Chỉnh sửa';

  @override
  String get close => 'Đóng';

  @override
  String get clear => 'Xóa sạch';

  @override
  String get copyTranscript => 'Sao chép bản ghi';

  @override
  String get copySummary => 'Sao chép tóm tắt';

  @override
  String get copyConversationId => 'Sao chép ID cuộc trò chuyện';

  @override
  String get conversationIdCopied => 'Đã sao chép ID cuộc trò chuyện vào clipboard';

  @override
  String get testPrompt => 'Thử nghiệm';

  @override
  String get reprocessConversation => 'Xử lý lại cuộc trò chuyện';

  @override
  String get deleteConversation => 'Xóa cuộc trò chuyện';

  @override
  String get contentCopied => 'Đã sao chép nội dung vào clipboard';

  @override
  String get failedToUpdateStarred => 'Không thể cập nhật trạng thái gắn sao.';

  @override
  String get conversationUrlNotShared => 'Không thể chia sẻ URL cuộc trò chuyện.';

  @override
  String get errorProcessingConversation => 'Lỗi khi xử lý cuộc trò chuyện. Vui lòng thử lại sau.';

  @override
  String get noInternetConnection => 'Không có kết nối internet';

  @override
  String get unableToDeleteConversation => 'Không thể xóa cuộc trò chuyện';

  @override
  String get somethingWentWrong => 'Đã có lỗi xảy ra! Vui lòng thử lại sau.';

  @override
  String get copyErrorMessage => 'Sao chép thông báo lỗi';

  @override
  String get errorCopied => 'Đã sao chép thông báo lỗi vào clipboard';

  @override
  String get remaining => 'Còn lại';

  @override
  String get loading => 'Đang tải…';

  @override
  String get loadingDuration => 'Đang tải thời lượng…';

  @override
  String secondsCount(int count) {
    return '$count giây';
  }

  @override
  String get people => 'Mọi người';

  @override
  String get addNewPerson => 'Thêm người mới';

  @override
  String get editPerson => 'Chỉnh sửa người';

  @override
  String get createPersonHint => 'Tạo một người mới và huấn luyện Omi để nhận biết giọng nói của họ!';

  @override
  String get speechProfile => 'Hồ sơ giọng nói';

  @override
  String sampleNumber(int number) {
    return 'Mẫu $number';
  }

  @override
  String get settings => 'Cài đặt';

  @override
  String get language => 'Ngôn ngữ';

  @override
  String get selectLanguage => 'Chọn ngôn ngữ';

  @override
  String get deleting => 'Đang xóa…';

  @override
  String get pleaseCompleteAuthentication =>
      'Vui lòng hoàn tất xác thực trong trình duyệt của bạn. Sau khi hoàn tất, hãy quay lại ứng dụng.';

  @override
  String get failedToStartAuthentication => 'Không thể bắt đầu xác thực';

  @override
  String get importStarted => 'Đã bắt đầu nhập dữ liệu! Bạn sẽ được thông báo khi hoàn tất.';

  @override
  String get failedToStartImport => 'Không thể bắt đầu nhập dữ liệu. Vui lòng thử lại.';

  @override
  String get couldNotAccessFile => 'Không thể truy cập tệp đã chọn';

  @override
  String get askOmi => 'Hỏi Omi';

  @override
  String get done => 'Hoàn tất';

  @override
  String get disconnected => 'Đã ngắt kết nối';

  @override
  String get searching => 'Đang tìm kiếm';

  @override
  String get connectDevice => 'Kết nối thiết bị';

  @override
  String get monthlyLimitReached => 'Bạn đã đạt đến giới hạn hàng tháng.';

  @override
  String get checkUsage => 'Kiểm tra mức sử dụng';

  @override
  String get syncingRecordings => 'Đang đồng bộ bản ghi âm';

  @override
  String get recordingsToSync => 'Bản ghi âm cần đồng bộ';

  @override
  String get allCaughtUp => 'Đã đồng bộ tất cả';

  @override
  String get sync => 'Đồng bộ';

  @override
  String get pendantUpToDate => 'Pendant đã được cập nhật';

  @override
  String get allRecordingsSynced => 'Tất cả bản ghi âm đã được đồng bộ';

  @override
  String get syncingInProgress => 'Đang đồng bộ';

  @override
  String get readyToSync => 'Sẵn sàng đồng bộ';

  @override
  String get tapSyncToStart => 'Nhấn Đồng bộ để bắt đầu';

  @override
  String get pendantStopQuestionTitle => 'Tại sao bạn ngừng đeo Pendant?';

  @override
  String get pendantStopReasonUncomfortable => 'Không thoải mái khi đeo';

  @override
  String get pendantStopReasonHabit => 'Quên đeo hoặc chưa tạo được thói quen';

  @override
  String get pendantStopReasonCharging => 'Việc sạc phiền phức';

  @override
  String get pendantStopReasonValue => 'Không hữu ích lắm';

  @override
  String get pendantStopReasonDevice => 'Vấn đề về thiết bị';

  @override
  String get pendantStopReasonOther => 'Khác';

  @override
  String get pendantStopOptionalNote => 'Thêm ghi chú (không bắt buộc)';

  @override
  String get pendantStopSendNote => 'Gửi ghi chú';

  @override
  String get pendantStopQuestionThanks => 'Cảm ơn bạn đã chia sẻ phản hồi';

  @override
  String get pendantNotConnected => 'Pendant chưa kết nối. Kết nối để đồng bộ.';

  @override
  String get everythingSynced => 'Mọi thứ đã được đồng bộ.';

  @override
  String get recordingsNotSynced => 'Bạn có những bản ghi âm chưa được đồng bộ.';

  @override
  String get syncingBackground => 'Chúng tôi sẽ tiếp tục đồng bộ bản ghi âm của bạn trong nền.';

  @override
  String get noConversationsYet => 'Chưa có cuộc trò chuyện nào';

  @override
  String get noStarredConversations => 'Không có cuộc trò chuyện đã gắn sao';

  @override
  String get starConversationHint =>
      'Để gắn sao cuộc trò chuyện, hãy mở nó và nhấn vào biểu tượng ngôi sao ở phần đầu.';

  @override
  String get searchConversations => 'Tìm kiếm cuộc trò chuyện';

  @override
  String selectedCount(int count) {
    return 'Đã chọn $count';
  }

  @override
  String get merge => 'Gộp';

  @override
  String get mergeConversations => 'Gộp cuộc trò chuyện';

  @override
  String mergeConversationsMessage(int count) {
    return 'Thao tác này sẽ kết hợp $count cuộc trò chuyện thành một. Các cuộc trò chuyện gốc sẽ bị xóa và không thể khôi phục.';
  }

  @override
  String get mergingInBackground => 'Đang gộp trong nền. Có thể mất một chút thời gian.';

  @override
  String get failedToStartMerge => 'Không thể bắt đầu gộp';

  @override
  String get askAnything => 'Hỏi bất cứ điều gì';

  @override
  String get noMessagesYet => 'Chưa có tin nhắn nào!\nHãy bắt đầu cuộc trò chuyện nhé?';

  @override
  String get deletingMessages => 'Đang xóa tin nhắn của bạn khỏi bộ nhớ của Omi…';

  @override
  String get messageCopied => '✨ Tin nhắn đã được sao chép vào clipboard';

  @override
  String get cannotReportOwnMessage => 'Bạn không thể báo cáo tin nhắn của chính mình.';

  @override
  String get reportMessage => 'Báo cáo tin nhắn';

  @override
  String get reportMessageConfirm => 'Báo cáo tin nhắn này?';

  @override
  String get messageReported => 'Đã báo cáo tin nhắn thành công.';

  @override
  String get thankYouFeedback => 'Cảm ơn phản hồi của bạn!';

  @override
  String get clearChat => 'Xóa cuộc trò chuyện';

  @override
  String get clearChatConfirm =>
      'Tất cả tin nhắn trong cuộc trò chuyện này sẽ bị xóa. Hành động này không thể hoàn tác.';

  @override
  String get maxFilesLimit => 'Bạn chỉ có thể tải lên tối đa 4 tệp cùng lúc';

  @override
  String get chatWithOmi => 'Trò chuyện với Omi';

  @override
  String get apps => 'Ứng dụng';

  @override
  String get noAppsFound => 'Không tìm thấy ứng dụng';

  @override
  String get tryAdjustingSearch => 'Thử điều chỉnh tìm kiếm hoặc bộ lọc của bạn';

  @override
  String get createYourOwnApp => 'Tạo ứng dụng của riêng bạn';

  @override
  String get searchApps => 'Tìm kiếm ứng dụng';

  @override
  String get myApps => 'Do tôi tạo';

  @override
  String get installedApps => 'Ứng dụng đã cài đặt';

  @override
  String get unableToFetchApps => 'Không thể tải ứng dụng :(\n\nVui lòng kiểm tra kết nối internet và thử lại.';

  @override
  String get aboutOmi => 'Giới thiệu về Omi';

  @override
  String get privacyPolicy => 'Chính sách bảo mật';

  @override
  String get visitWebsite => 'Truy cập trang web';

  @override
  String get helpOrInquiries => 'Trợ giúp hoặc thắc mắc?';

  @override
  String get joinCommunity => 'Tham gia cộng đồng!';

  @override
  String get deleteAccountTitle => 'Xóa tài khoản';

  @override
  String get deleteAccountConfirm => 'Bạn có chắc chắn muốn xóa tài khoản của mình?';

  @override
  String get cannotBeUndone => 'Hành động này không thể hoàn tác.';

  @override
  String get allDataErased => 'Kỷ niệm và cuộc trò chuyện của bạn sẽ bị xóa.';

  @override
  String get appsDisconnected => 'Ứng dụng và tích hợp của bạn sẽ bị ngắt kết nối.';

  @override
  String get exportBeforeDelete =>
      'Bạn có thể xuất dữ liệu trước khi xóa tài khoản, nhưng một khi đã xóa, dữ liệu không thể khôi phục.';

  @override
  String get deleteAccountCheckbox =>
      'Tôi hiểu rằng việc xóa tài khoản là vĩnh viễn và tất cả dữ liệu, bao gồm ký ức và cuộc trò chuyện, sẽ bị mất và không thể khôi phục.';

  @override
  String get areYouSure => 'Bạn có chắc chắn?';

  @override
  String get deleteAccountFinal =>
      'Hành động này không thể hoàn tác và sẽ xóa vĩnh viễn tài khoản cùng tất cả dữ liệu liên quan. Bạn có chắc chắn muốn tiếp tục?';

  @override
  String get deleteNow => 'Xóa ngay';

  @override
  String get goBack => 'Quay lại';

  @override
  String get checkBoxToConfirm =>
      'Đánh dấu vào ô để xác nhận bạn hiểu rằng việc xóa tài khoản là vĩnh viễn và không thể hoàn tác.';

  @override
  String get profile => 'Hồ sơ';

  @override
  String get name => 'Tên';

  @override
  String get email => 'Email';

  @override
  String get customVocabulary => 'Từ vựng Tùy chỉnh';

  @override
  String get identifyingOthers => 'Nhận dạng Người khác';

  @override
  String get paymentMethods => 'Phương thức Thanh toán';

  @override
  String get conversationDisplay => 'Hiển thị Cuộc trò chuyện';

  @override
  String get dataPrivacy => 'Quyền riêng tư Dữ liệu';

  @override
  String get userId => 'ID Người dùng';

  @override
  String get notSet => 'Chưa đặt';

  @override
  String get userIdCopied => 'Đã sao chép ID người dùng vào clipboard';

  @override
  String get systemDefault => 'Mặc định hệ thống';

  @override
  String get planAndUsage => 'Gói & Mức sử dụng';

  @override
  String get offlineSync => 'Đồng bộ Ngoại tuyến';

  @override
  String get autoSync => 'Tự động đồng bộ';

  @override
  String get autoSyncDescription => 'Tự động đồng bộ các bản ghi ngoại tuyến khi thiết bị của bạn kết nối';

  @override
  String get omiButtonActions => 'Tác vụ nút Omi';

  @override
  String get deviceSettings => 'Cài đặt thiết bị';

  @override
  String get integrations => 'Tích hợp';

  @override
  String get suggestFeature => 'Đề xuất tính năng';

  @override
  String get helpCenter => 'Trung tâm trợ giúp';

  @override
  String get developerSettings => 'Cài đặt nhà phát triển';

  @override
  String get getOmiForMac => 'Tải Omi cho Mac';

  @override
  String get referralProgram => 'Chương trình giới thiệu';

  @override
  String get signOut => 'Đăng xuất';

  @override
  String get appAndDeviceCopied => 'Đã sao chép thông tin ứng dụng và thiết bị';

  @override
  String get wrapped2025 => 'Tổng kết 2025';

  @override
  String get yourPrivacyYourControl => 'Quyền riêng tư của bạn, Quyền kiểm soát của bạn';

  @override
  String get learnMore => 'Tìm hiểu thêm…';

  @override
  String get dataProtectionLevel => 'Mức độ bảo vệ dữ liệu';

  @override
  String get appAccess => 'Quyền truy cập ứng dụng';

  @override
  String get appAccessDesc =>
      'Các ứng dụng sau có thể truy cập dữ liệu của bạn. Nhấn vào ứng dụng để quản lý quyền của nó.';

  @override
  String get noAppsExternalAccess =>
      'Không có ứng dụng đã cài đặt nào có quyền truy cập bên ngoài vào dữ liệu của bạn.';

  @override
  String get deviceName => 'Tên thiết bị';

  @override
  String get deviceId => 'ID Thiết Bị';

  @override
  String get firmware => 'Phần Mềm';

  @override
  String get sdCardSync => 'Đồng bộ thẻ SD';

  @override
  String get hardwareRevision => 'Phiên bản phần cứng';

  @override
  String get modelNumber => 'Số Mô Hình';

  @override
  String get manufacturer => 'Nhà Sản Xuất';

  @override
  String get doubleTap => 'Nhấn đúp';

  @override
  String get ledBrightness => 'Độ sáng đèn LED';

  @override
  String get micGain => 'Độ tăng micro';

  @override
  String get disconnect => 'Ngắt kết nối';

  @override
  String get forgetDevice => 'Xóa thiết bị';

  @override
  String get chargingIssues => 'Sự cố sạc';

  @override
  String get disconnectDevice => 'Ngắt kết nối thiết bị';

  @override
  String get unpairDevice => 'Hủy ghép nối thiết bị';

  @override
  String get unpairAndForget => 'Hủy ghép nối và xóa thiết bị';

  @override
  String get deviceDisconnectedMessage => 'Omi của bạn đã bị ngắt kết nối 😔';

  @override
  String get deviceUnpairedMessage =>
      'Đã hủy ghép nối thiết bị. Đi tới Cài đặt > Bluetooth và quên thiết bị để hoàn tất việc hủy ghép nối.';

  @override
  String get unpairDialogTitle => 'Hủy ghép nối thiết bị';

  @override
  String get unpairDialogMessage =>
      'Thao tác này sẽ hủy ghép nối thiết bị để có thể kết nối với điện thoại khác. Bạn cần vào Cài đặt > Bluetooth và xóa thiết bị để hoàn tất quá trình.';

  @override
  String get deviceLastKnownLocation => 'Vị trí đã biết cuối cùng';

  @override
  String get deviceApproximateLocation => 'Vị trí cuối cùng gần đúng';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Xuất hiện lần cuối $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Xuất hiện lần cuối vừa xong';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Đã lưu vị trí $when, trước khi thiết bị ngắt kết nối';
  }

  @override
  String get openInMaps => 'Mở trong Maps';

  @override
  String get deviceSaveLastLocation => 'Lưu vị trí cuối cùng';

  @override
  String get deviceSaveLastLocationDesc =>
      'Cho phép truy cập vị trí để xem thiết bị của bạn sẽ ngắt kết nối ở đâu vào lần sau.';

  @override
  String get deviceNotConnected => 'Thiết bị chưa kết nối';

  @override
  String get connectDeviceMessage => 'Kết nối thiết bị Omi của bạn để truy cập\ncài đặt thiết bị và tùy chỉnh';

  @override
  String get deviceInfoSection => 'Thông tin thiết bị';

  @override
  String get customizationSection => 'Tùy chỉnh';

  @override
  String get hardwareSection => 'Phần cứng';

  @override
  String get v2Undetected => 'Đồng bộ ngoại tuyến không khả dụng';

  @override
  String get v2UndetectedMessage =>
      'Đồng bộ ngoại tuyến cần thiết bị Omi đã kết nối có bộ nhớ thẻ SD. Thiết bị hiện tại của bạn không hỗ trợ tính năng này.';

  @override
  String get endConversation => 'Kết thúc cuộc trò chuyện';

  @override
  String get pauseResume => 'Tạm dừng/Tiếp tục';

  @override
  String get starConversation => 'Gắn sao cuộc trò chuyện';

  @override
  String get doubleTapAction => 'Hành động nhấn đúp';

  @override
  String get endAndProcess => 'Kết thúc & Xử lý cuộc trò chuyện';

  @override
  String get pauseResumeRecording => 'Tạm dừng/Tiếp tục ghi âm';

  @override
  String get starOngoing => 'Gắn sao cuộc trò chuyện đang diễn ra';

  @override
  String get off => 'Tắt';

  @override
  String get max => 'Tối đa';

  @override
  String get mute => 'Tắt tiếng';

  @override
  String get quiet => 'Yên tĩnh';

  @override
  String get normal => 'Bình thường';

  @override
  String get high => 'Cao';

  @override
  String get micGainDescMuted => 'Microphone đã tắt tiếng';

  @override
  String get micGainDescLow => 'Rất yên tĩnh - cho môi trường ồn ào';

  @override
  String get micGainDescModerate => 'Yên tĩnh - cho tiếng ồn vừa phải';

  @override
  String get micGainDescNeutral => 'Trung tính - ghi âm cân bằng';

  @override
  String get micGainDescSlightlyBoosted => 'Tăng nhẹ - sử dụng thông thường';

  @override
  String get micGainDescBoosted => 'Tăng cao - cho môi trường yên tĩnh';

  @override
  String get micGainDescHigh => 'Cao - cho giọng nói xa hoặc nhỏ';

  @override
  String get micGainDescVeryHigh => 'Rất cao - cho nguồn rất yên tĩnh';

  @override
  String get micGainDescMax => 'Tối đa - sử dụng cẩn thận';

  @override
  String get developerSettingsTitle => 'Cài đặt nhà phát triển';

  @override
  String get saving => 'Đang lưu…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'Phiên âm';

  @override
  String get conversationTimeout => 'Thời gian chờ cuộc trò chuyện';

  @override
  String get conversationTimeoutConfig => 'Omi đợi im lặng bao lâu trước khi kết thúc cuộc trò chuyện';

  @override
  String get importData => 'Nhập dữ liệu';

  @override
  String get debugDiagnostics => 'Gỡ lỗi & Chẩn đoán';

  @override
  String get endpointUrl => 'URL điểm cuối';

  @override
  String get noApiKeys => 'Chưa có API key';

  @override
  String get createKeyToStart => 'Tạo key để bắt đầu';

  @override
  String get createKey => 'Tạo Khóa';

  @override
  String get docs => 'Tài liệu';

  @override
  String get yourOmiInsights => 'Thông tin chi tiết Omi của bạn';

  @override
  String get today => 'Hôm nay';

  @override
  String get thisMonth => 'Tháng này';

  @override
  String get thisYear => 'Năm nay';

  @override
  String get allTime => 'Tất cả thời gian';

  @override
  String get noActivityYet => 'Chưa có hoạt động';

  @override
  String get startConversationToSeeInsights =>
      'Bắt đầu cuộc trò chuyện với Omi\nđể xem thông tin chi tiết về mức sử dụng của bạn tại đây.';

  @override
  String get listening => 'Lắng nghe';

  @override
  String get listeningSubtitle => 'Tổng thời gian Omi đã lắng nghe tích cực.';

  @override
  String get understanding => 'Hiểu biết';

  @override
  String get providing => 'Cung cấp';

  @override
  String get providingSubtitle => 'Nhiệm vụ và ghi chú, được ghi lại tự động.';

  @override
  String get remembering => 'Ghi nhớ';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Quản lý gói';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Gói của bạn sẽ bị hủy vào $date.';
  }

  @override
  String get basicPlan => 'Gói miễn phí';

  @override
  String usageLimitMessage(String used, int limit) {
    return 'Đã sử dụng $used trong số $limit phút';
  }

  @override
  String get upgrade => 'Nâng cấp';

  @override
  String get upgradeToUnlimited => 'Nâng cấp lên Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Gói của bạn bao gồm $limit phút miễn phí mỗi tháng. Nâng cấp để sử dụng không giới hạn.';
  }

  @override
  String get shareStatsMessage => 'Chia sẻ thống kê Omi của tôi! (omi.me - trợ lý AI luôn bên bạn)';

  @override
  String get sharePeriodToday => 'Hôm nay, Omi đã:';

  @override
  String get sharePeriodMonth => 'Tháng này, Omi đã:';

  @override
  String get sharePeriodYear => 'Năm nay, Omi đã:';

  @override
  String get sharePeriodAllTime => 'Cho đến nay, Omi đã:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Đã lắng nghe trong $minutes phút';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Đã hiểu $words từ';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Đã cung cấp $count thông tin chi tiết';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Đã ghi nhớ $count ký ức';
  }

  @override
  String get debugLogs => 'Nhật ký gỡ lỗi';

  @override
  String get debugLogsAutoDelete => 'Tự động xóa sau 3 ngày.';

  @override
  String get noLogFilesFound => 'Không tìm thấy tệp nhật ký.';

  @override
  String get omiDebugLog => 'Nhật ký gỡ lỗi Omi';

  @override
  String get logShared => 'Đã chia sẻ nhật ký';

  @override
  String get selectLogFile => 'Chọn tệp nhật ký';

  @override
  String get shareLogs => 'Chia sẻ nhật ký';

  @override
  String get debugLogCleared => 'Đã xóa nhật ký gỡ lỗi';

  @override
  String get exportStarted => 'Đã bắt đầu xuất dữ liệu. Có thể mất vài giây…';

  @override
  String get exportAllData => 'Xuất tất cả dữ liệu';

  @override
  String get exportDataDesc => 'Xuất cuộc trò chuyện sang tệp JSON';

  @override
  String get exportedConversations => 'Cuộc trò chuyện đã xuất từ Omi';

  @override
  String get exportShared => 'Đã chia sẻ bản xuất';

  @override
  String get deleteKnowledgeGraphTitle => 'Xóa biểu đồ tri thức?';

  @override
  String get knowledgeGraphDeleted => 'Đã xóa đồ thị kiến thức';

  @override
  String deleteGraphFailed(String error) {
    return 'Không thể xóa biểu đồ: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Xóa biểu đồ tri thức';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'Máy chủ MCP';

  @override
  String get mcpServerDesc => 'Kết nối trợ lý AI với dữ liệu của bạn';

  @override
  String get serverUrl => 'URL máy chủ';

  @override
  String get urlCopied => 'Đã sao chép URL';

  @override
  String get apiKeyAuth => 'Xác thực API Key';

  @override
  String get header => 'Tiêu đề';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'Mã Khách hàng';

  @override
  String get clientSecret => 'Mã Bí mật';

  @override
  String get useMcpApiKey => 'Sử dụng API key MCP của bạn';

  @override
  String get webhooks => 'Webhook';

  @override
  String get conversationEvents => 'Sự kiện cuộc trò chuyện';

  @override
  String get newConversationCreated => 'Đã tạo cuộc trò chuyện mới';

  @override
  String get realtimeTranscript => 'Bản ghi thời gian thực';

  @override
  String get transcriptReceived => 'Đã nhận bản ghi';

  @override
  String get audioBytes => 'Dữ liệu âm thanh';

  @override
  String get audioDataReceived => 'Đã nhận dữ liệu âm thanh';

  @override
  String get intervalSeconds => 'Khoảng thời gian (giây)';

  @override
  String get daySummary => 'Tóm tắt ngày';

  @override
  String get summaryGenerated => 'Đã tạo tóm tắt';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Sao chép cấu hình';

  @override
  String get configCopied => 'Đã sao chép cấu hình vào clipboard';

  @override
  String get listeningMins => 'Lắng nghe (phút)';

  @override
  String get understandingWords => 'Hiểu biết (từ)';

  @override
  String get insights => 'Thông tin chi tiết';

  @override
  String get memories => 'Kỷ niệm';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return 'Đã sử dụng $used trong số $limit phút trong tháng này';
  }

  @override
  String get visibility => 'Hiển thị';

  @override
  String get visibilitySubtitle => 'Kiểm soát cuộc trò chuyện nào xuất hiện trong danh sách của bạn';

  @override
  String get showShortConversations => 'Hiển thị cuộc trò chuyện ngắn';

  @override
  String get showShortConversationsDesc => 'Hiển thị cuộc trò chuyện ngắn hơn ngưỡng';

  @override
  String get showDiscardedConversations => 'Hiển thị các cuộc trò chuyện đã lọc';

  @override
  String get showDiscardedConversationsDesc =>
      'Bao gồm các cuộc trò chuyện đã lọc và các cuộc trò chuyện có tiếng ồn nền trên Trang chủ';

  @override
  String get shortConversationThreshold => 'Ngưỡng cuộc trò chuyện ngắn';

  @override
  String get shortConversationThresholdSubtitle => 'Cuộc trò chuyện ngắn hơn sẽ bị ẩn trừ khi được bật ở trên';

  @override
  String get durationThreshold => 'Ngưỡng thời lượng';

  @override
  String get durationThresholdDesc => 'Ẩn cuộc trò chuyện ngắn hơn';

  @override
  String minLabel(int count) {
    return '$count phút';
  }

  @override
  String get customVocabularyTitle => 'Từ vựng tùy chỉnh';

  @override
  String get addWords => 'Thêm từ';

  @override
  String get addWordsDesc => 'Tên, thuật ngữ hoặc từ không phổ biến';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Kết nối';

  @override
  String get comingSoon => 'Sắp ra mắt';

  @override
  String get integrationsFooter => 'Kết nối ứng dụng của bạn để xem dữ liệu và số liệu trong trò chuyện.';

  @override
  String get completeAuthInBrowser =>
      'Vui lòng hoàn tất xác thực trong trình duyệt của bạn. Sau khi hoàn tất, hãy quay lại ứng dụng.';

  @override
  String failedToStartAuth(String appName) {
    return 'Không thể bắt đầu xác thực $appName';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Ngắt kết nối $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Bạn có thể kết nối lại $appName bất cứ lúc nào.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Đã ngắt kết nối khỏi $appName';
  }

  @override
  String get failedToDisconnect => 'Không thể ngắt kết nối';

  @override
  String connectTo(String appName) {
    return 'Kết nối với $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Bạn cần cho phép Omi truy cập dữ liệu $appName của bạn. Thao tác này sẽ mở trình duyệt để xác thực.';
  }

  @override
  String get continueAction => 'Tiếp tục';

  @override
  String get languageTitle => 'Ngôn ngữ';

  @override
  String get primaryLanguage => 'Ngôn ngữ chính';

  @override
  String get automaticTranslation => 'Dịch tự động';

  @override
  String get detectLanguages => 'Phát hiện hơn 10 ngôn ngữ';

  @override
  String get authorizeSavingRecordings => 'Cho phép lưu bản ghi âm';

  @override
  String get thanksForAuthorizing => 'Cảm ơn bạn đã cho phép!';

  @override
  String get needYourPermission => 'Chúng tôi cần sự cho phép của bạn';

  @override
  String get alreadyGavePermission =>
      'Bạn đã cho phép chúng tôi lưu bản ghi âm của bạn. Đây là lời nhắc nhở về lý do chúng tôi cần:';

  @override
  String get wouldLikePermission => 'Chúng tôi muốn được phép lưu bản ghi âm giọng nói của bạn. Đây là lý do:';

  @override
  String get improveSpeechProfile => 'Cải thiện hồ sơ giọng nói của bạn';

  @override
  String get improveSpeechProfileDesc =>
      'Chúng tôi sử dụng bản ghi âm để huấn luyện và nâng cao hồ sơ giọng nói cá nhân của bạn.';

  @override
  String get trainFamilyProfiles => 'Huấn luyện hồ sơ cho bạn bè và gia đình';

  @override
  String get trainFamilyProfilesDesc =>
      'Bản ghi âm của bạn giúp chúng tôi nhận dạng và tạo hồ sơ cho bạn bè và gia đình của bạn.';

  @override
  String get enhanceTranscriptAccuracy => 'Tăng độ chính xác bản ghi';

  @override
  String get legalNotice =>
      'Thông báo pháp lý: Tính hợp pháp của việc ghi âm và lưu trữ dữ liệu giọng nói có thể khác nhau tùy thuộc vào vị trí của bạn và cách bạn sử dụng tính năng này. Bạn có trách nhiệm đảm bảo tuân thủ luật pháp và quy định địa phương.';

  @override
  String get alreadyAuthorized => 'Đã cho phép';

  @override
  String get authorize => 'Cho phép';

  @override
  String get revokeAuthorization => 'Thu hồi quyền';

  @override
  String get authorizationSuccessful => 'Cho phép thành công!';

  @override
  String get failedToAuthorize => 'Không thể cho phép. Vui lòng thử lại.';

  @override
  String get authorizationRevoked => 'Đã thu hồi quyền.';

  @override
  String get recordingsDeleted => 'Đã xóa bản ghi âm.';

  @override
  String get failedToRevoke => 'Không thể thu hồi quyền. Vui lòng thử lại.';

  @override
  String get permissionRevokedTitle => 'Đã thu hồi quyền';

  @override
  String get permissionRevokedMessage => 'Bạn có muốn chúng tôi xóa tất cả bản ghi âm hiện có của bạn không?';

  @override
  String get yes => 'Có';

  @override
  String get editName => 'Sửa Tên';

  @override
  String get howShouldOmiCallYou => 'Omi nên gọi bạn như thế nào?';

  @override
  String get enterYourName => 'Nhập tên của bạn';

  @override
  String get nameCannotBeEmpty => 'Tên không được để trống';

  @override
  String get nameUpdatedSuccessfully => 'Đã cập nhật tên thành công!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Đọc các lịch đã chọn. Sự kiện mới sử dụng $calendar.';
  }

  @override
  String get calendarSettings => 'Cài đặt lịch';

  @override
  String get calendarProviders => 'Nhà cung cấp lịch';

  @override
  String get macOsCalendar => 'Lịch macOS';

  @override
  String get connectMacOsCalendar => 'Kết nối lịch macOS cục bộ của bạn';

  @override
  String get googleCalendar => 'Lịch Google';

  @override
  String get syncGoogleAccount => 'Đồng bộ với tài khoản Google của bạn';

  @override
  String get showMeetingsMenuBar => 'Hiển thị cuộc họp sắp tới trên thanh menu';

  @override
  String get showMeetingsMenuBarDesc =>
      'Hiển thị cuộc họp tiếp theo và thời gian cho đến khi nó bắt đầu trên thanh menu macOS';

  @override
  String get showEventsNoParticipants => 'Hiển thị sự kiện không có người tham gia';

  @override
  String get showEventsNoParticipantsDesc =>
      'Khi được bật, Coming Up hiển thị các sự kiện không có người tham gia hoặc liên kết video.';

  @override
  String get yourMeetings => 'Cuộc họp của bạn';

  @override
  String get refresh => 'Làm mới';

  @override
  String get noUpcomingMeetings => 'Không có cuộc họp sắp tới';

  @override
  String get checkingNextDays => 'Kiểm tra 30 ngày tiếp theo';

  @override
  String get tomorrow => 'Ngày mai';

  @override
  String get googleCalendarComingSoon => 'Tích hợp Google Calendar sắp ra mắt!';

  @override
  String connectedAsUser(String userId) {
    return 'Đã kết nối với tư cách người dùng: $userId';
  }

  @override
  String get defaultWorkspace => 'Workspace mặc định';

  @override
  String get tasksCreatedInWorkspace => 'Nhiệm vụ sẽ được tạo trong workspace này';

  @override
  String get defaultProjectOptional => 'Dự án mặc định (Tùy chọn)';

  @override
  String get leaveUnselectedTasks => 'Bỏ trống để tạo nhiệm vụ không có dự án';

  @override
  String get noProjectsInWorkspace => 'Không tìm thấy dự án trong workspace này';

  @override
  String get conversationTimeoutDesc => 'Chọn thời gian chờ im lặng trước khi tự động kết thúc cuộc trò chuyện:';

  @override
  String get timeout2Minutes => '2 phút';

  @override
  String get timeout2MinutesDesc => 'Kết thúc cuộc trò chuyện sau 2 phút im lặng';

  @override
  String get timeout5Minutes => '5 phút';

  @override
  String get timeout5MinutesDesc => 'Kết thúc cuộc trò chuyện sau 5 phút im lặng';

  @override
  String get timeout10Minutes => '10 phút';

  @override
  String get timeout10MinutesDesc => 'Kết thúc cuộc trò chuyện sau 10 phút im lặng';

  @override
  String get timeout30Minutes => '30 phút';

  @override
  String get timeout30MinutesDesc => 'Kết thúc cuộc trò chuyện sau 30 phút im lặng';

  @override
  String get timeout4Hours => '4 giờ';

  @override
  String get timeout4HoursDesc => 'Kết thúc cuộc trò chuyện sau 4 giờ im lặng';

  @override
  String get conversationEndAfterHours => 'Cuộc trò chuyện bây giờ sẽ kết thúc sau 4 giờ im lặng';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Cuộc trò chuyện bây giờ sẽ kết thúc sau $minutes phút im lặng';
  }

  @override
  String get tellUsPrimaryLanguage => 'Cho chúng tôi biết ngôn ngữ chính của bạn';

  @override
  String get languageForTranscription =>
      'Omi dùng ngôn ngữ này cho chuyển giọng nói thành văn bản, tóm tắt và kỷ niệm.';

  @override
  String get singleLanguageModeInfo =>
      'Chế độ đơn ngôn ngữ đã được bật. Dịch bị vô hiệu hóa để có độ chính xác cao hơn.';

  @override
  String get searchLanguageHint => 'Tìm kiếm ngôn ngữ theo tên hoặc mã';

  @override
  String get noLanguagesFound => 'Không tìm thấy ngôn ngữ';

  @override
  String get skip => 'Bỏ qua';

  @override
  String languageSetTo(String language) {
    return 'Đã đặt ngôn ngữ thành $language';
  }

  @override
  String get failedToSetLanguage => 'Không thể đặt ngôn ngữ';

  @override
  String appSettings(String appName) {
    return 'Cài đặt $appName';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Ngắt kết nối khỏi $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Thao tác này sẽ xóa xác thực $appName của bạn. Bạn sẽ cần kết nối lại để sử dụng.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Đã kết nối với $appName';
  }

  @override
  String get account => 'Tài khoản';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Nhiệm vụ của bạn sẽ được đồng bộ với tài khoản $appName của bạn';
  }

  @override
  String get defaultSpace => 'Space mặc định';

  @override
  String get selectSpaceInWorkspace => 'Chọn một space trong workspace của bạn';

  @override
  String get noSpacesInWorkspace => 'Không tìm thấy space trong workspace này';

  @override
  String get defaultList => 'Danh sách mặc định';

  @override
  String get tasksAddedToList => 'Nhiệm vụ sẽ được thêm vào danh sách này';

  @override
  String get noListsInSpace => 'Không tìm thấy danh sách trong space này';

  @override
  String failedToLoadRepos(String error) {
    return 'Không thể tải kho lưu trữ: $error';
  }

  @override
  String get defaultRepoSaved => 'Đã lưu kho lưu trữ mặc định';

  @override
  String get failedToSaveDefaultRepo => 'Không thể lưu kho lưu trữ mặc định';

  @override
  String get defaultRepository => 'Kho lưu trữ mặc định';

  @override
  String get selectDefaultRepoDesc =>
      'Chọn một kho lưu trữ mặc định để tạo issue. Bạn vẫn có thể chỉ định kho lưu trữ khác khi tạo issue.';

  @override
  String get noReposFound => 'Không tìm thấy kho lưu trữ';

  @override
  String get private => 'Riêng tư';

  @override
  String updatedDate(String date) {
    return 'Đã cập nhật $date';
  }

  @override
  String get yesterday => 'Hôm qua';

  @override
  String daysAgo(int count) {
    return '$count ngày trước';
  }

  @override
  String get oneWeekAgo => '1 tuần trước';

  @override
  String weeksAgo(int count) {
    return '$count tuần trước';
  }

  @override
  String get oneMonthAgo => '1 tháng trước';

  @override
  String monthsAgo(int count) {
    return '$count tháng trước';
  }

  @override
  String get issuesCreatedInRepo => 'Issue sẽ được tạo trong kho lưu trữ mặc định của bạn';

  @override
  String get taskIntegrations => 'Tích hợp nhiệm vụ';

  @override
  String get configureSettings => 'Cấu hình cài đặt';

  @override
  String get completeAuthBrowser =>
      'Vui lòng hoàn tất xác thực trong trình duyệt của bạn. Sau khi hoàn tất, hãy quay lại ứng dụng.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Không thể bắt đầu xác thực $appName';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Kết nối với $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Bạn cần cho phép Omi tạo nhiệm vụ trong tài khoản $appName của bạn. Thao tác này sẽ mở trình duyệt để xác thực.';
  }

  @override
  String get continueButton => 'Tiếp tục';

  @override
  String appIntegration(String appName) {
    return 'Tích hợp $appName';
  }

  @override
  String integrationComingSoon(String appName) {
    return 'Chưa hỗ trợ $appName.';
  }

  @override
  String get gotIt => 'Đã hiểu';

  @override
  String get tasksExportedOneApp => 'Nhiệm vụ có thể được xuất sang một ứng dụng tại một thời điểm.';

  @override
  String get completeYourUpgrade => 'Hoàn tất nâng cấp của bạn';

  @override
  String get importConfiguration => 'Nhập cấu hình';

  @override
  String get exportConfiguration => 'Xuất cấu hình';

  @override
  String get bringYourOwn => 'Mang của riêng bạn';

  @override
  String get payYourSttProvider =>
      'Miễn phí trong Omi. Bạn trả tiền trực tiếp cho nhà cung cấp chuyển giọng nói thành văn bản.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Bắt buộc có host';

  @override
  String get validPortRequired => 'Bắt buộc có port hợp lệ';

  @override
  String get validWebsocketUrlRequired => 'Bắt buộc có URL WebSocket hợp lệ (wss://)';

  @override
  String get apiUrlRequired => 'Bắt buộc có URL API';

  @override
  String get apiKeyRequired => 'Bắt buộc có API key';

  @override
  String get invalidJsonConfig => 'Cấu hình JSON không hợp lệ';

  @override
  String errorSaving(String error) {
    return 'Lỗi khi lưu: $error';
  }

  @override
  String get configCopiedToClipboard => 'Đã sao chép cấu hình vào clipboard';

  @override
  String get pasteJsonConfig => 'Dán cấu hình JSON của bạn bên dưới:';

  @override
  String get addApiKeyAfterImport => 'Bạn cần thêm API key của riêng mình sau khi nhập';

  @override
  String get paste => 'Dán';

  @override
  String get import => 'Nhập';

  @override
  String get invalidProviderInConfig => 'Nhà cung cấp không hợp lệ trong cấu hình';

  @override
  String importedConfig(String providerName) {
    return 'Đã nhập cấu hình $providerName';
  }

  @override
  String invalidJson(String error) {
    return 'JSON không hợp lệ: $error';
  }

  @override
  String get provider => 'Nhà cung cấp';

  @override
  String get live => 'Trực tiếp';

  @override
  String get onDevice => 'Trên thiết bị';

  @override
  String get apiUrl => 'URL API';

  @override
  String get enterSttHttpEndpoint => 'Nhập điểm cuối HTTP STT của bạn';

  @override
  String get websocketUrl => 'URL WebSocket';

  @override
  String get enterLiveSttWebsocket => 'Nhập điểm cuối WebSocket STT trực tiếp của bạn';

  @override
  String get apiKey => 'Khóa API';

  @override
  String get enterApiKey => 'Nhập API key của bạn';

  @override
  String get storedLocallyNeverShared =>
      'Khóa API được lưu trên điện thoại này và gửi đến nhà cung cấp dịch vụ chép lời của bạn.';

  @override
  String get host => 'Máy chủ';

  @override
  String get port => 'Cổng';

  @override
  String get advanced => 'Nâng cao';

  @override
  String get configuration => 'Cấu hình';

  @override
  String get requestConfiguration => 'Cấu hình yêu cầu';

  @override
  String get responseSchema => 'Schema phản hồi';

  @override
  String get modified => 'Đã sửa đổi';

  @override
  String get resetRequestConfig => 'Đặt lại cấu hình yêu cầu về mặc định';

  @override
  String get logs => 'Nhật ký';

  @override
  String get logsCopied => 'Đã sao chép nhật ký';

  @override
  String get noLogsYet =>
      'Chưa có nhật ký. Hãy ghi âm để xem các yêu cầu gửi đến nhà cung cấp chuyển giọng nói thành văn bản.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device ghi âm theo định dạng mà nhà cung cấp này không đọc được ($reason), nên sẽ dùng chuyển đổi của Omi thay thế.';
  }

  @override
  String get omiTranscription => 'Phiên âm Omi';

  @override
  String get instantSpeakerLabels => 'Nhãn người nói tức thì';

  @override
  String get languageTranslation => 'Dịch hơn 100 ngôn ngữ';

  @override
  String get autoLanguageDetection => 'Tự động phát hiện ngôn ngữ';

  @override
  String get saveChanges => 'Lưu thay đổi';

  @override
  String get resetToDefault => 'Đặt lại về mặc định';

  @override
  String get viewTemplate => 'Xem mẫu';

  @override
  String get trySomethingLike => 'Thử một cái gì đó như…';

  @override
  String get tryIt => 'Thử ngay';

  @override
  String get creatingPlan => 'Đang tạo kế hoạch';

  @override
  String get developingLogic => 'Đang phát triển logic';

  @override
  String get designingApp => 'Đang thiết kế ứng dụng';

  @override
  String get generatingIconStep => 'Đang tạo biểu tượng';

  @override
  String get finalTouches => 'Hoàn thiện cuối cùng';

  @override
  String get processing => 'Đang xử lý';

  @override
  String get features => 'Tính năng';

  @override
  String get creatingYourApp => 'Đang tạo ứng dụng của bạn…';

  @override
  String get generatingIcon => 'Đang tạo biểu tượng…';

  @override
  String get whatShouldWeMake => 'Chúng ta nên tạo gì?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Mô tả';

  @override
  String get publicLabel => 'Công khai';

  @override
  String get privateLabel => 'Riêng tư';

  @override
  String get free => 'Miễn phí';

  @override
  String get perMonth => '/ Tháng';

  @override
  String get tailoredConversationSummaries => 'Tóm tắt cuộc trò chuyện được tùy chỉnh';

  @override
  String get customChatbotPersonality => 'Tính cách chatbot tùy chỉnh';

  @override
  String get makePublic => 'Công khai';

  @override
  String get anyoneCanDiscover => 'Bất kỳ ai cũng có thể khám phá ứng dụng của bạn';

  @override
  String get onlyYouCanUse => 'Chỉ bạn mới có thể sử dụng ứng dụng này';

  @override
  String get paidApp => 'Ứng dụng trả phí';

  @override
  String get usersPayToUse => 'Người dùng trả tiền để sử dụng ứng dụng của bạn';

  @override
  String get freeForEveryone => 'Miễn phí cho tất cả mọi người';

  @override
  String get perMonthLabel => '/ tháng';

  @override
  String get creating => 'Đang tạo…';

  @override
  String get createApp => 'Tạo Ứng Dụng';

  @override
  String get searchingForDevices => 'Đang tìm kiếm thiết bị';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'thiết bị',
      one: 'thiết bị',
    );
    return 'Có $count $_temp0 ở gần';
  }

  @override
  String get pairingSuccessful => 'Bạn đã kết nối!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Lỗi khi kết nối với Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Không hiển thị lại';

  @override
  String get iUnderstand => 'Tôi hiểu';

  @override
  String get enableBluetooth => 'Bật Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi cần Bluetooth để kết nối với thiết bị đeo của bạn. Vui lòng bật Bluetooth và thử lại.';

  @override
  String get contactSupport => 'Liên hệ hỗ trợ?';

  @override
  String get connectLater => 'Kết nối sau';

  @override
  String get grantPermissions => 'Cấp quyền';

  @override
  String get backgroundActivity => 'Hoạt động Nền';

  @override
  String get backgroundActivityDesc =>
      'Omi có thể tiếp tục ghi âm ngay cả khi màn hình tắt hoặc bạn đang dùng ứng dụng khác.';

  @override
  String get locationAccess => 'Truy cập Vị trí';

  @override
  String get locationAccessDesc => 'Để Omi ghi lại nơi diễn ra các cuộc trò chuyện của bạn.';

  @override
  String get notifications => 'Thông báo';

  @override
  String get notificationsDesc =>
      'Để Omi gửi cho bạn tóm tắt cuộc trò chuyện, lời nhắc công việc và phản hồi từ các ứng dụng.';

  @override
  String get locationServiceDisabled => 'Dịch vụ vị trí đã bị tắt';

  @override
  String get locationServiceDisabledDesc => 'Dịch vụ định vị đang tắt trên thiết bị này. Hãy bật trong Cài đặt.';

  @override
  String get backgroundLocationDenied => 'Quyền truy cập vị trí nền bị từ chối';

  @override
  String get backgroundLocationDeniedDesc =>
      'Vui lòng vào cài đặt thiết bị và đặt quyền vị trí thành \"Luôn cho phép\"';

  @override
  String get lovingOmi => 'Bạn thích Omi?';

  @override
  String get maybeLater => 'Có thể sau';

  @override
  String get speechProfileIntro => 'Omi cần học mục tiêu và giọng nói của bạn. Bạn có thể sửa đổi sau.';

  @override
  String get getStarted => 'Bắt đầu';

  @override
  String get allDone => 'Hoàn tất!';

  @override
  String get skipThisQuestion => 'Bỏ qua câu hỏi này';

  @override
  String get skipForNow => 'Bỏ qua lúc này';

  @override
  String get connectionError => 'Lỗi Kết nối';

  @override
  String get connectionErrorDesc => 'Không thể kết nối với máy chủ. Vui lòng kiểm tra kết nối internet và thử lại.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Phát hiện bản ghi âm không hợp lệ';

  @override
  String get multipleSpeakersDesc =>
      'Có vẻ như có nhiều người nói trong bản ghi âm. Vui lòng đảm bảo bạn ở nơi yên tĩnh và thử lại.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Không phát hiện đủ giọng nói. Vui lòng nói nhiều hơn và thử lại.';

  @override
  String get invalidRecordingDesc => 'Vui lòng đảm bảo bạn nói ít nhất 5 giây và không quá 90 giây.';

  @override
  String get areYouThere => 'Bạn có ở đó không?';

  @override
  String get noSpeechDesc =>
      'Chúng tôi không thể phát hiện giọng nói nào. Vui lòng đảm bảo nói ít nhất 10 giây và không quá 3 phút.';

  @override
  String get connectionLost => 'Mất kết nối';

  @override
  String get connectionLostDesc => 'Kết nối đã bị gián đoạn. Vui lòng kiểm tra kết nối internet và thử lại.';

  @override
  String get tryAgain => 'Thử lại';

  @override
  String get connectOmiOmiGlass => 'Kết nối Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Tiếp tục không có thiết bị';

  @override
  String get permissionsRequired => 'Yêu cầu quyền';

  @override
  String get permissionsRequiredDesc =>
      'Ứng dụng này cần quyền Bluetooth và Vị trí để hoạt động đúng cách. Vui lòng bật chúng trong cài đặt.';

  @override
  String get openSettings => 'Mở cài đặt';

  @override
  String get whatsYourName => 'Tên bạn là gì?';

  @override
  String get speakTranscribeSummarize => 'Bạn nói. Omi ghi chú.';

  @override
  String get signInWithApple => 'Đăng nhập bằng Apple';

  @override
  String get signInWithGoogle => 'Đăng nhập bằng Google';

  @override
  String get byContinuingAgree => 'Bằng cách tiếp tục, bạn đồng ý với ';

  @override
  String get termsOfUse => 'Điều khoản sử dụng';

  @override
  String get omiYourAiCompanion => 'Omi – Trợ lý AI của bạn';

  @override
  String get captureEveryMoment =>
      'Omi ghi lại các cuộc trò chuyện của bạn và tự viết\nbản tóm tắt và việc cần làm cho bạn.';

  @override
  String get appleWatchSetup => 'Thiết lập Apple Watch';

  @override
  String get permissionRequestedExclaim => 'Quay lại Apple Watch của bạn';

  @override
  String get microphonePermission => 'Để Omi nghe bạn';

  @override
  String get permissionGrantedNow => 'Mở Omi trên Apple Watch của bạn, sau đó nhấn Tiếp tục tại đây.';

  @override
  String get needMicrophonePermission =>
      'Omi cần quyền truy cập micrô để ghi âm các cuộc trò chuyện. Nhấn Tiếp tục, sau đó chọn có cho phép truy cập trên iPhone của bạn hay không. Nếu Omi đóng trên đồng hồ của bạn, hãy mở lại.';

  @override
  String get grantPermissionButton => 'Tiếp tục';

  @override
  String get needHelp => 'Cần trợ giúp?';

  @override
  String get troubleshootingSteps =>
      'Cài đặt và mở Omi trên đồng hồ của bạn. Cho phép quyền truy cập micrô nếu bạn muốn ghi âm. Nếu ứng dụng đóng, hãy mở lại. Sau đó nhấn Tiếp tục trên iPhone của bạn.';

  @override
  String get recordingStartedSuccessfully => 'Đã bắt đầu ghi âm thành công!';

  @override
  String get permissionNotGrantedYet =>
      'Omi vẫn cần quyền truy cập micrô. Hãy kiểm tra Cài đặt, sau đó mở lại Omi trên đồng hồ của bạn.';

  @override
  String get errorRequestingPermission => 'Chúng tôi không thể yêu cầu quyền truy cập micrô. Vui lòng thử lại.';

  @override
  String get errorStartingRecording => 'Chúng tôi không thể kiểm tra kết nối Apple Watch của bạn. Vui lòng thử lại.';

  @override
  String get selectPrimaryLanguage => 'Chọn ngôn ngữ chính của bạn';

  @override
  String get languageBenefits => 'Omi sẽ ghi lại những gì bạn nói và tạo bản tóm tắt cùng kỷ niệm bằng ngôn ngữ này.';

  @override
  String get whatsYourPrimaryLanguage => 'Ngôn ngữ chính của bạn là gì?';

  @override
  String get selectYourLanguage => 'Chọn ngôn ngữ của bạn';

  @override
  String get actionItemsTitle => 'Nhiệm vụ';

  @override
  String get actionItemsDescription => 'Các mục hành động từ cuộc trò chuyện của bạn';

  @override
  String get tabToDo => 'Cần làm';

  @override
  String get tabDone => 'Đã xong';

  @override
  String get tabOld => 'Cũ';

  @override
  String get emptyTodoMessage => '🎉 Đã hoàn tất tất cả!\nKhông còn nhiệm vụ nào đang chờ';

  @override
  String get emptyDoneMessage => 'Chưa có mục nào hoàn thành';

  @override
  String get emptyOldMessage => '✅ Không có nhiệm vụ cũ';

  @override
  String get noItems => 'Không có mục nào';

  @override
  String get actionItemMarkedIncomplete => 'Đã đánh dấu nhiệm vụ là chưa hoàn thành';

  @override
  String get actionItemCompleted => 'Đã hoàn thành nhiệm vụ';

  @override
  String get deleteActionItemTitle => 'Xóa nhiệm vụ';

  @override
  String get deleteActionItemMessage => 'Xóa nhiệm vụ này?';

  @override
  String get deleteSelectedItemsTitle => 'Xóa các mục đã chọn';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Xóa $count nhiệm vụ$s đã chọn?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Đã xóa nhiệm vụ \"$description\"';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return 'Đã xóa $count nhiệm vụ$s';
  }

  @override
  String get failedToDeleteItem => 'Không thể xóa nhiệm vụ';

  @override
  String get failedToDeleteItems => 'Không thể xóa các mục';

  @override
  String get failedToDeleteSomeItems => 'Không thể xóa một số mục';

  @override
  String get welcomeActionItemsTitle => 'Sẵn sàng cho nhiệm vụ';

  @override
  String get welcomeActionItemsDescription =>
      'AI của bạn sẽ tự động trích xuất nhiệm vụ từ cuộc trò chuyện của bạn. Chúng sẽ xuất hiện ở đây khi được tạo.';

  @override
  String get autoExtractionFeature => 'Tự động trích xuất từ cuộc trò chuyện';

  @override
  String get editSwipeFeature => 'Nhấn để sửa, vuốt để hoàn thành hoặc xóa';

  @override
  String itemsSelected(int count) {
    return 'Đã chọn $count';
  }

  @override
  String get selectAll => 'Chọn tất cả';

  @override
  String get deleteSelected => 'Xóa đã chọn';

  @override
  String get searchMemories => 'Tìm kiếm ký ức';

  @override
  String get memoryDeleted => 'Đã xóa ký ức';

  @override
  String get memoryHistoryPartial =>
      'Một phần lịch sử ký ức không khả dụng. Đang hiển thị lịch sử đã nhận được cho đến nay.';

  @override
  String get memoryHistory => 'Lịch sử';

  @override
  String get recordingWithYourPhone => 'Đang ghi âm bằng điện thoại';

  @override
  String get wrapUp => 'Kết thúc';

  @override
  String get recordingDiscarded => 'Đã hủy bản ghi';

  @override
  String get undo => 'Hoàn tác';

  @override
  String get noMemoriesYet => 'Chưa có ký ức';

  @override
  String get noAutoMemories => 'Chưa có ký ức tự động trích xuất';

  @override
  String get noManualMemories => 'Chưa có ký ức thủ công';

  @override
  String get noMemoriesInCategories => 'Không có ký ức trong các danh mục này';

  @override
  String get noMemoriesFound => 'Không tìm thấy ký ức';

  @override
  String get addFirstMemory => 'Thêm ký ức đầu tiên của bạn';

  @override
  String get clearMemoryTitle => 'Xóa bộ nhớ của Omi';

  @override
  String get clearMemoryMessage => 'Tất cả kỷ niệm của bạn sẽ bị xóa. Hành động này không thể hoàn tác.';

  @override
  String get clearMemoryButton => 'Xóa bộ nhớ';

  @override
  String get memoryClearedSuccess => 'Đã xóa bộ nhớ của Omi về bạn';

  @override
  String get noMemoriesToDelete => 'Không có ký ức nào để xóa';

  @override
  String get createMemoryTooltip => 'Tạo ký ức mới';

  @override
  String get createActionItemTooltip => 'Tạo nhiệm vụ mới';

  @override
  String get memoryManagement => 'Quản lý bộ nhớ';

  @override
  String get filterMemories => 'Lọc ký ức';

  @override
  String totalMemoriesCount(int count) {
    return 'Bạn có tổng cộng $count ký ức';
  }

  @override
  String get publicMemories => 'Ký ức công khai';

  @override
  String get privateMemories => 'Ký ức riêng tư';

  @override
  String get makeAllPrivate => 'Đặt tất cả ký ức thành riêng tư';

  @override
  String get makeAllPublic => 'Đặt tất cả ký ức thành công khai';

  @override
  String get deleteAllMemories => 'Xóa tất cả ký ức';

  @override
  String get allMemoriesPrivateResult => 'Tất cả ký ức hiện là riêng tư';

  @override
  String get allMemoriesPublicResult => 'Tất cả ký ức hiện là công khai';

  @override
  String get newMemory => '✨ Bộ nhớ mới';

  @override
  String get editMemory => '✏️ Chỉnh sửa bộ nhớ';

  @override
  String get pinAsBaseline => 'Ghim làm chuẩn';

  @override
  String get unpinAsBaseline => 'Bỏ ghim khỏi chuẩn';

  @override
  String get baselineMemory => 'Bộ nhớ chuẩn';

  @override
  String get memoryContentHint => 'Tôi thích họp vào buổi sáng.';

  @override
  String get failedToSaveMemory => 'Không thể lưu. Vui lòng kiểm tra kết nối của bạn.';

  @override
  String get saveMemory => 'Lưu ký ức';

  @override
  String get retry => 'Thử lại';

  @override
  String get createActionItem => 'Tạo nhiệm vụ';

  @override
  String get editActionItem => 'Chỉnh sửa nhiệm vụ';

  @override
  String get actionItemDescriptionHint => 'Cần làm gì?';

  @override
  String get actionItemDescriptionEmpty => 'Mô tả nhiệm vụ không được để trống.';

  @override
  String get actionItemUpdated => 'Đã cập nhật nhiệm vụ';

  @override
  String get failedToUpdateActionItem => 'Không thể cập nhật nhiệm vụ';

  @override
  String get actionItemCreated => 'Đã tạo nhiệm vụ';

  @override
  String get failedToCreateActionItem => 'Không thể tạo nhiệm vụ';

  @override
  String get dueDate => 'Ngày đến hạn';

  @override
  String get time => 'Thời gian';

  @override
  String get addDueDate => 'Thêm ngày đến hạn';

  @override
  String get pressDoneToSave => 'Nhấn xong để lưu';

  @override
  String get pressDoneToCreate => 'Nhấn xong để tạo';

  @override
  String get filterAll => 'Tất cả';

  @override
  String get filterSystem => 'Về bạn';

  @override
  String get filterInteresting => 'Thông tin chi tiết';

  @override
  String get filterManual => 'Thủ công';

  @override
  String get completed => 'Đã hoàn thành';

  @override
  String get markComplete => 'Đánh dấu hoàn thành';

  @override
  String get actionItemDeleted => 'Đã xóa nhiệm vụ';

  @override
  String get failedToDeleteActionItem => 'Không thể xóa nhiệm vụ';

  @override
  String get deleteActionItemConfirmTitle => 'Xóa nhiệm vụ';

  @override
  String get deleteActionItemConfirmMessage => 'Xóa nhiệm vụ này?';

  @override
  String get appLanguage => 'Ngôn ngữ ứng dụng';

  @override
  String get appInterfaceSectionTitle => 'Giao diện ứng dụng';

  @override
  String get speechTranscriptionSectionTitle => 'Giọng nói & phiên âm';

  @override
  String get languageSettingsHelperText =>
      'Ngôn ngữ ứng dụng thay đổi menu và nút. Ngôn ngữ chính ảnh hưởng đến cách bản ghi âm của bạn được phiên âm.';

  @override
  String get translationNotice => 'Thông báo dịch';

  @override
  String get translationNoticeMessage =>
      'Omi dịch các cuộc trò chuyện sang ngôn ngữ chính của bạn. Cập nhật bất cứ lúc nào trong Cài đặt → Hồ sơ.';

  @override
  String get pleaseCheckInternetConnection => 'Vui lòng kiểm tra kết nối internet và thử lại';

  @override
  String get pleaseSelectReason => 'Vui lòng chọn lý do';

  @override
  String get tellUsMoreWhatWentWrong => 'Cho chúng tôi biết thêm về điều gì đã xảy ra sai…';

  @override
  String get selectText => 'Chọn văn bản';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Tối đa $count mục tiêu được phép';
  }

  @override
  String get conversationCannotBeMerged => 'Cuộc trò chuyện này không thể hợp nhất (đã khóa hoặc đang hợp nhất)';

  @override
  String get pleaseEnterFolderName => 'Vui lòng nhập tên thư mục';

  @override
  String get failedToCreateFolder => 'Tạo thư mục thất bại';

  @override
  String get failedToUpdateFolder => 'Cập nhật thư mục thất bại';

  @override
  String get folderName => 'Tên thư mục';

  @override
  String get descriptionOptional => 'Mô tả (tùy chọn)';

  @override
  String get failedToDeleteFolder => 'Xóa thư mục thất bại';

  @override
  String get editFolder => 'Chỉnh sửa thư mục';

  @override
  String get deleteFolder => 'Xóa thư mục';

  @override
  String get transcriptCopiedToClipboard => 'Đã sao chép bản ghi vào clipboard';

  @override
  String get summaryCopiedToClipboard => 'Đã sao chép bản tóm tắt vào clipboard';

  @override
  String get conversationUrlCouldNotBeShared => 'Không thể chia sẻ URL cuộc trò chuyện.';

  @override
  String get urlCopiedToClipboard => 'Đã sao chép URL vào clipboard';

  @override
  String get exportTranscript => 'Xuất bản ghi';

  @override
  String get exportSummary => 'Xuất tóm tắt';

  @override
  String get exportButton => 'Xuất';

  @override
  String get actionItemsCopiedToClipboard => 'Đã sao chép các nhiệm vụ vào clipboard';

  @override
  String get summarize => 'Tóm tắt';

  @override
  String get generateSummary => 'Tạo tóm tắt';

  @override
  String get conversationNotFoundOrDeleted => 'Không tìm thấy cuộc trò chuyện hoặc đã bị xóa';

  @override
  String get deleteMemory => 'Xóa bộ nhớ';

  @override
  String get thisActionCannotBeUndone => 'Hành động này không thể hoàn tác.';

  @override
  String memoriesCount(int count) {
    return '$count kỷ niệm';
  }

  @override
  String get noMemoriesInCategory => 'Chưa có kỷ niệm nào trong danh mục này';

  @override
  String get addYourFirstMemory => 'Thêm ký ức đầu tiên của bạn';

  @override
  String get firmwareDisconnectUsb => 'Ngắt kết nối USB';

  @override
  String get firmwareUsbWarning => 'Kết nối USB trong khi cập nhật có thể làm hỏng thiết bị của bạn.';

  @override
  String get firmwareBatteryRequirement => 'Pin trên 30%';

  @override
  String get firmwareEnsureBattery => 'Đảm bảo thiết bị của bạn có 30% pin.';

  @override
  String get firmwareStableConnection => 'Kết nối ổn định';

  @override
  String get firmwareConnectWifi => 'Kết nối với WiFi hoặc dữ liệu di động.';

  @override
  String failedToStartUpdate(String error) {
    return 'Không thể bắt đầu cập nhật: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Trước khi cập nhật, đảm bảo:';

  @override
  String get confirmed => 'Đã xác nhận!';

  @override
  String get release => 'Thả ra';

  @override
  String get slideToUpdate => 'Vuốt để cập nhật';

  @override
  String copiedToClipboard(String title) {
    return 'Đã sao chép $title vào khay nhớ tạm';
  }

  @override
  String get batteryLevel => 'Mức Pin';

  @override
  String get charging => 'Đang sạc';

  @override
  String get productUpdate => 'Cập Nhật Sản Phẩm';

  @override
  String get offline => 'Ngoại tuyến';

  @override
  String get available => 'Có sẵn';

  @override
  String get unpairDeviceDialogTitle => 'Hủy ghép nối thiết bị';

  @override
  String get unpairDeviceDialogMessage =>
      'Điều này sẽ hủy ghép nối thiết bị để có thể kết nối với điện thoại khác. Bạn sẽ cần đi tới Cài đặt > Bluetooth và quên thiết bị để hoàn tất quy trình.';

  @override
  String get unpair => 'Hủy ghép nối';

  @override
  String get unpairAndForgetDevice => 'Hủy ghép nối và quên thiết bị';

  @override
  String get unknownDevice => 'Không xác định';

  @override
  String get unknown => 'Không xác định';

  @override
  String get productName => 'Tên Sản Phẩm';

  @override
  String get serialNumber => 'Số Seri';

  @override
  String get connected => 'Đã kết nối';

  @override
  String get privacyPolicyTitle => 'Chính sách bảo mật';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return 'Đã sao chép $label';
  }

  @override
  String get noApiKeysYet => 'Chưa có khóa API. Tạo một khóa để tích hợp với ứng dụng của bạn.';

  @override
  String get createKeyToGetStarted => 'Tạo khóa để bắt đầu';

  @override
  String get setWhenConversationsAutoEnd => 'Omi đợi im lặng bao lâu trước khi kết thúc cuộc trò chuyện';

  @override
  String get importDataFromOtherSources => 'Nhập dữ liệu từ các nguồn khác';

  @override
  String get debugAndDiagnostics => 'Gỡ lỗi và Chẩn đoán';

  @override
  String get autoDeletesAfter3Days => 'Tự động xóa sau 3 ngày';

  @override
  String get helpsDiagnoseIssues => 'Giúp chẩn đoán vấn đề';

  @override
  String get exportStartedMessage => 'Đã bắt đầu xuất. Quá trình này có thể mất vài giây…';

  @override
  String get exportConversationsToJson => 'Xuất cuộc trò chuyện sang tệp JSON';

  @override
  String get knowledgeGraphDeletedSuccess => 'Đã xóa đồ thị tri thức thành công';

  @override
  String failedToDeleteGraph(String error) {
    return 'Không thể xóa đồ thị: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Kết nối trợ lý AI với dữ liệu của bạn';

  @override
  String get realTimeTranscript => 'Bản ghi âm Thời gian thực';

  @override
  String get experimental => 'Thử nghiệm';

  @override
  String get transcriptionDiagnostics => 'Chẩn đoán Ghi âm';

  @override
  String get detailedDiagnosticMessages => 'Thông báo chẩn đoán chi tiết';

  @override
  String get followUpQuestions => 'Câu hỏi Theo dõi';

  @override
  String get suggestQuestionsAfterConversations => 'Đề xuất câu hỏi sau cuộc trò chuyện';

  @override
  String get goalTracker => 'Theo dõi Mục tiêu';

  @override
  String get trackPersonalGoalsOnHomepage => 'Theo dõi mục tiêu cá nhân trên trang chủ';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Mô tả nhiệm vụ không được để trống';

  @override
  String get saved => 'Đã lưu';

  @override
  String get overdue => 'Quá hạn';

  @override
  String get failedToUpdateDueDate => 'Không thể cập nhật ngày đến hạn';

  @override
  String get markIncomplete => 'Đánh dấu chưa hoàn thành';

  @override
  String get editDueDate => 'Chỉnh sửa ngày đến hạn';

  @override
  String get setDueDate => 'Đặt ngày đến hạn';

  @override
  String get clearDueDate => 'Xóa ngày đến hạn';

  @override
  String get failedToClearDueDate => 'Không thể xóa ngày đến hạn';

  @override
  String get mondayAbbr => 'T2';

  @override
  String get tuesdayAbbr => 'T3';

  @override
  String get wednesdayAbbr => 'T4';

  @override
  String get thursdayAbbr => 'T5';

  @override
  String get fridayAbbr => 'T6';

  @override
  String get saturdayAbbr => 'T7';

  @override
  String get sundayAbbr => 'CN';

  @override
  String get howDoesItWork => 'Nó hoạt động như thế nào?';

  @override
  String get sdCardSyncDescription => 'Đồng bộ hóa thẻ SD sẽ nhập ký ức của bạn từ thẻ SD vào ứng dụng';

  @override
  String get checksForAudioFiles => 'Kiểm tra các tệp âm thanh trên thẻ SD';

  @override
  String get omiSyncsAudioFiles => 'Omi sau đó đồng bộ hóa các tệp âm thanh với máy chủ';

  @override
  String get serverProcessesAudio => 'Máy chủ xử lý các tệp âm thanh và tạo ký ức';

  @override
  String get youreAllSet => 'Bạn đã sẵn sàng!';

  @override
  String get startUsingOmi => 'Bắt đầu sử dụng Omi';

  @override
  String get back => 'Quay lại';

  @override
  String get keyboardShortcuts => 'Phím tắt';

  @override
  String get toggleControlBar => 'Chuyển đổi thanh điều khiển';

  @override
  String get pressKeys => 'Nhấn phím…';

  @override
  String get cmdRequired => '⌘ bắt buộc';

  @override
  String get invalidKey => 'Phím không hợp lệ';

  @override
  String get space => 'Dấu cách';

  @override
  String get search => 'Tìm kiếm';

  @override
  String get searchPlaceholder => 'Tìm kiếm';

  @override
  String get untitledConversation => 'Cuộc trò chuyện không có tiêu đề';

  @override
  String countRemaining(String count) {
    return '$count còn lại';
  }

  @override
  String get addGoal => 'Thêm mục tiêu';

  @override
  String get editGoal => 'Sửa mục tiêu';

  @override
  String get icon => 'Biểu tượng';

  @override
  String get goalTitle => 'Tiêu đề mục tiêu';

  @override
  String get current => 'Hiện tại';

  @override
  String get target => 'Mục tiêu';

  @override
  String get saveGoal => 'Lưu';

  @override
  String get goals => 'Mục tiêu';

  @override
  String get tapToAddGoal => 'Nhấn để thêm mục tiêu';

  @override
  String welcomeBack(String name) {
    return 'Chào mừng trở lại, $name';
  }

  @override
  String get yourConversations => 'Cuộc trò chuyện của bạn';

  @override
  String get reviewAndManageConversations => 'Xem xét và quản lý các cuộc trò chuyện đã ghi âm';

  @override
  String get useMobileAppToCapture => 'Sử dụng ứng dụng di động của bạn để ghi âm';

  @override
  String get showAll => 'Hiển thị tất cả →';

  @override
  String get noTasksForToday => 'Không có nhiệm vụ cho hôm nay.\nHỏi Omi để có thêm nhiệm vụ hoặc tạo thủ công.';

  @override
  String get dailyScore => 'ĐIỂM HÀNG NGÀY';

  @override
  String get searchResults => 'Kết quả tìm kiếm';

  @override
  String get actionItems => 'Nhiệm vụ';

  @override
  String get tasksToday => 'Hôm nay';

  @override
  String get tasksTomorrow => 'Ngày mai';

  @override
  String get tasksNoDeadline => 'Không có thời hạn';

  @override
  String get tasksLater => 'Sau này';

  @override
  String get loadingTasks => 'Đang tải nhiệm vụ…';

  @override
  String get tasks => 'Nhiệm vụ';

  @override
  String get swipeTasksToIndent => 'Vuốt nhiệm vụ để thụt lề, kéo giữa các danh mục';

  @override
  String get create => 'Tạo';

  @override
  String get noTasksYet => 'Chưa có nhiệm vụ nào';

  @override
  String get tasksFromConversationsWillAppear =>
      'Nhiệm vụ từ các cuộc trò chuyện của bạn sẽ xuất hiện ở đây.\nNhấp vào Tạo để thêm một cách thủ công.';

  @override
  String get monthJan => 'Thg 1';

  @override
  String get monthFeb => 'Thg 2';

  @override
  String get monthMar => 'Thg 3';

  @override
  String get monthApr => 'Thg 4';

  @override
  String get monthMay => 'Thg 5';

  @override
  String get monthJun => 'Thg 6';

  @override
  String get monthJul => 'Thg 7';

  @override
  String get monthAug => 'Thg 8';

  @override
  String get monthSep => 'Thg 9';

  @override
  String get monthOct => 'Thg 10';

  @override
  String get monthNov => 'Thg 11';

  @override
  String get monthDec => 'Thg 12';

  @override
  String get timePM => 'CH';

  @override
  String get timeAM => 'SA';

  @override
  String get actionItemUpdatedSuccessfully => 'Nhiệm vụ đã được cập nhật thành công';

  @override
  String get actionItemCreatedSuccessfully => 'Nhiệm vụ đã được tạo thành công';

  @override
  String get actionItemDeletedSuccessfully => 'Nhiệm vụ đã được xóa thành công';

  @override
  String get deleteActionItem => 'Xóa nhiệm vụ';

  @override
  String get deleteActionItemConfirmation => 'Xóa nhiệm vụ này? Hành động này không thể hoàn tác.';

  @override
  String get enterActionItemDescription => 'Nhập mô tả nhiệm vụ';

  @override
  String get markAsCompleted => 'Đánh dấu là đã hoàn thành';

  @override
  String get setDueDateAndTime => 'Đặt ngày và giờ đến hạn';

  @override
  String get reloadingApps => 'Đang tải lại ứng dụng…';

  @override
  String get loadingApps => 'Đang tải ứng dụng…';

  @override
  String get browseInstallCreateApps => 'Duyệt, cài đặt và tạo ứng dụng';

  @override
  String get all => 'Tất cả';

  @override
  String get open => 'Mở';

  @override
  String get install => 'Cài đặt';

  @override
  String get noAppsAvailable => 'Không có ứng dụng nào';

  @override
  String get unableToLoadApps => 'Không thể tải ứng dụng';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Thử điều chỉnh từ khóa tìm kiếm hoặc bộ lọc của bạn';

  @override
  String get checkBackLaterForNewApps => 'Quay lại sau để xem ứng dụng mới';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Vui lòng kiểm tra kết nối internet của bạn và thử lại';

  @override
  String get createNewApp => 'Tạo Ứng dụng Mới';

  @override
  String get buildSubmitCustomOmiApp => 'Xây dựng và gửi ứng dụng Omi tùy chỉnh của bạn';

  @override
  String get submittingYourApp => 'Đang gửi ứng dụng của bạn…';

  @override
  String get preparingFormForYou => 'Đang chuẩn bị biểu mẫu cho bạn…';

  @override
  String get appDetails => 'Chi tiết Ứng dụng';

  @override
  String get paymentDetails => 'Chi tiết Thanh toán';

  @override
  String get previewAndScreenshots => 'Xem trước và Ảnh chụp màn hình';

  @override
  String get appCapabilities => 'Khả năng Ứng dụng';

  @override
  String get aiPrompts => 'Lời nhắc AI';

  @override
  String get chatPrompt => 'Lời nhắc Trò chuyện';

  @override
  String get chatPromptPlaceholder =>
      'Bạn là một ứng dụng tuyệt vời, công việc của bạn là trả lời các truy vấn của người dùng và làm cho họ cảm thấy tốt…';

  @override
  String get conversationPrompt => 'Lời nhắc hội thoại';

  @override
  String get conversationPromptPlaceholder =>
      'Bạn là một ứng dụng tuyệt vời, bạn sẽ được cung cấp bản ghi và tóm tắt cuộc trò chuyện…';

  @override
  String get notificationScopes => 'Phạm vi Thông báo';

  @override
  String get appPrivacyAndTerms => 'Quyền riêng tư và Điều khoản Ứng dụng';

  @override
  String get makeMyAppPublic => 'Công khai ứng dụng của tôi';

  @override
  String get submitAppTermsAgreement =>
      'Bằng việc gửi ứng dụng này, tôi đồng ý với Điều khoản Dịch vụ và Chính sách Bảo mật của Omi AI';

  @override
  String get submitApp => 'Gửi Ứng dụng';

  @override
  String get needHelpGettingStarted => 'Cần trợ giúp để bắt đầu?';

  @override
  String get clickHereForAppBuildingGuides => 'Nhấp vào đây để xem hướng dẫn xây dựng ứng dụng và tài liệu';

  @override
  String get submitAppQuestion => 'Gửi Ứng dụng?';

  @override
  String get submitAppPublicDescription =>
      'Ứng dụng của bạn sẽ được xem xét và công khai. Bạn có thể bắt đầu sử dụng ngay lập tức, ngay cả trong quá trình xem xét!';

  @override
  String get submitAppPrivateDescription =>
      'Ứng dụng của bạn sẽ được xem xét và có sẵn cho bạn một cách riêng tư. Bạn có thể bắt đầu sử dụng ngay lập tức, ngay cả trong quá trình xem xét!';

  @override
  String get startEarning => 'Bắt đầu Kiếm tiền! 💰';

  @override
  String get connectStripeOrPayPal => 'Kết nối Stripe hoặc PayPal để nhận thanh toán cho ứng dụng của bạn.';

  @override
  String get connectNow => 'Kết nối Ngay';

  @override
  String get installsCount => 'Lượt cài đặt';

  @override
  String get uninstallApp => 'Gỡ cài đặt ứng dụng';

  @override
  String get subscribe => 'Đăng ký';

  @override
  String get dataAccessNotice => 'Thông báo truy cập dữ liệu';

  @override
  String get dataAccessWarning =>
      'Ứng dụng này sẽ truy cập dữ liệu của bạn. Omi AI không chịu trách nhiệm về cách dữ liệu của bạn được sử dụng, sửa đổi hoặc xóa bởi ứng dụng này';

  @override
  String get installApp => 'Cài đặt ứng dụng';

  @override
  String get betaTesterNotice =>
      'Bạn là người kiểm tra beta cho ứng dụng này. Nó chưa được công khai. Nó sẽ được công khai sau khi được phê duyệt.';

  @override
  String get appUnderReviewOwner =>
      'Ứng dụng của bạn đang được xem xét và chỉ hiển thị cho bạn. Nó sẽ được công khai sau khi được phê duyệt.';

  @override
  String get appRejectedNotice =>
      'Ứng dụng của bạn đã bị từ chối. Vui lòng cập nhật chi tiết ứng dụng và gửi lại để xem xét.';

  @override
  String get setupSteps => 'Các bước thiết lập';

  @override
  String get setupInstructions => 'Hướng dẫn cài đặt';

  @override
  String get integrationInstructions => 'Hướng dẫn tích hợp';

  @override
  String get preview => 'Xem trước';

  @override
  String get aboutTheApp => 'Về ứng dụng';

  @override
  String get chatPersonality => 'Tính cách chat';

  @override
  String get ratingsAndReviews => 'Đánh giá và nhận xét';

  @override
  String get noRatings => 'không có đánh giá';

  @override
  String ratingsCount(String count) {
    return '$count+ đánh giá';
  }

  @override
  String get errorActivatingApp => 'Lỗi kích hoạt ứng dụng';

  @override
  String get integrationSetupRequired => 'Nếu đây là ứng dụng tích hợp, hãy đảm bảo thiết lập đã hoàn tất.';

  @override
  String get installed => 'Đã cài đặt';

  @override
  String get appIdLabel => 'ID ứng dụng';

  @override
  String get appNameLabel => 'Tên ứng dụng';

  @override
  String get appNamePlaceholder => 'Ứng dụng tuyệt vời của tôi';

  @override
  String get pleaseEnterAppName => 'Vui lòng nhập tên ứng dụng';

  @override
  String get categoryLabel => 'Danh mục';

  @override
  String get selectCategory => 'Chọn danh mục';

  @override
  String get descriptionLabel => 'Mô tả';

  @override
  String get appDescriptionPlaceholder =>
      'Ứng dụng tuyệt vời của tôi là một ứng dụng tuyệt vời làm những điều tuyệt vời. Đây là ứng dụng tốt nhất!';

  @override
  String get pleaseProvideValidDescription => 'Vui lòng cung cấp mô tả hợp lệ';

  @override
  String get appPricingLabel => 'Giá ứng dụng';

  @override
  String get noneSelected => 'Không có lựa chọn';

  @override
  String get appIdCopiedToClipboard => 'Đã sao chép ID ứng dụng vào clipboard';

  @override
  String get appCategoryModalTitle => 'Danh mục ứng dụng';

  @override
  String get pricingFree => 'Miễn phí';

  @override
  String get pricingPaid => 'Trả phí';

  @override
  String get loadingCapabilities => 'Đang tải khả năng…';

  @override
  String get filterInstalled => 'Đã cài đặt';

  @override
  String get filterMyApps => 'Ứng dụng của tôi';

  @override
  String get clearSelection => 'Xóa lựa chọn';

  @override
  String get filterCategory => 'Danh mục';

  @override
  String get rating4PlusStars => '4+ sao';

  @override
  String get rating3PlusStars => '3+ sao';

  @override
  String get rating2PlusStars => '2+ sao';

  @override
  String get rating1PlusStars => '1+ sao';

  @override
  String get filterRating => 'Đánh giá';

  @override
  String get filterCapabilities => 'Khả năng';

  @override
  String get noNotificationScopesAvailable => 'Không có phạm vi thông báo nào';

  @override
  String get popularApps => 'Ứng dụng phổ biến';

  @override
  String get pleaseProvidePrompt => 'Vui lòng cung cấp lời nhắc';

  @override
  String chatWithAppName(String appName) {
    return 'Trò chuyện với $appName';
  }

  @override
  String get defaultAiAssistant => 'Trợ lý AI mặc định';

  @override
  String get readyToChat => '✨ Sẵn sàng trò chuyện!';

  @override
  String get connectionNeeded => '🌐 Cần kết nối';

  @override
  String get checkInternetConnection => 'Vui lòng kiểm tra kết nối internet của bạn';

  @override
  String get wasThisHelpful => 'Điều này có hữu ích không?';

  @override
  String get thankYouForFeedback => 'Cảm ơn phản hồi của bạn!';

  @override
  String get maxFilesUploadError => 'Bạn chỉ có thể tải lên 4 tệp cùng một lúc';

  @override
  String get attachedFiles => '📎 Tệp đính kèm';

  @override
  String get takePhoto => 'Chụp ảnh';

  @override
  String get captureWithCamera => 'Chụp bằng máy ảnh';

  @override
  String get selectImages => 'Chọn hình ảnh';

  @override
  String get chooseFromGallery => 'Chọn từ thư viện';

  @override
  String get selectFile => 'Chọn tệp';

  @override
  String get chooseAnyFileType => 'Chọn bất kỳ loại tệp nào';

  @override
  String get cannotReportOwnMessages => 'Bạn không thể báo cáo tin nhắn của chính mình';

  @override
  String get messageReportedSuccessfully => '✅ Tin nhắn đã được báo cáo thành công';

  @override
  String get confirmReportMessage => 'Báo cáo tin nhắn này?';

  @override
  String get selectChatAssistant => 'Chọn trợ lý trò chuyện';

  @override
  String get enableMoreApps => 'Kích hoạt thêm ứng dụng';

  @override
  String get chatCleared => 'Đã xóa cuộc trò chuyện';

  @override
  String get clearChatTitle => 'Xóa cuộc trò chuyện?';

  @override
  String get confirmClearChat => 'Xóa cuộc trò chuyện này? Hành động này không thể hoàn tác.';

  @override
  String get copy => 'Sao chép';

  @override
  String get share => 'Chia sẻ';

  @override
  String get report => 'Báo cáo';

  @override
  String get microphonePermissionRequired => 'Cần quyền microphone để ghi âm giọng nói.';

  @override
  String get microphonePermissionDenied =>
      'Quyền microphone bị từ chối. Vui lòng cấp quyền trong Tùy chọn Hệ thống > Quyền riêng tư & Bảo mật > Microphone.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Không thể kiểm tra quyền microphone: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Không thể phiên âm audio';

  @override
  String get transcribing => 'Đang phiên âm…';

  @override
  String get discardedConversation => 'Cuộc trò chuyện đã loại bỏ';

  @override
  String get at => 'lúc';

  @override
  String get from => 'từ';

  @override
  String get copied => 'Đã sao chép';

  @override
  String get copyLink => 'Sao chép liên kết';

  @override
  String get hideTranscript => 'Ẩn Bản ghi';

  @override
  String get viewTranscript => 'Xem Bản ghi';

  @override
  String get conversationDetails => 'Chi tiết Cuộc trò chuyện';

  @override
  String get transcript => 'Bản ghi';

  @override
  String segmentsCount(int count) {
    return '$count đoạn';
  }

  @override
  String get noTranscriptAvailable => 'Không có Bản ghi';

  @override
  String get noTranscriptMessage => 'Cuộc trò chuyện này không có bản ghi.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'Không thể tạo URL cuộc trò chuyện.';

  @override
  String get failedToGenerateConversationLink => 'Không tạo được liên kết cuộc trò chuyện';

  @override
  String get failedToGenerateShareLink => 'Không tạo được liên kết chia sẻ';

  @override
  String get reloadingConversations => 'Đang tải lại cuộc trò chuyện…';

  @override
  String get user => 'Người dùng';

  @override
  String get starred => 'Được gắn sao';

  @override
  String get date => 'Ngày';

  @override
  String get noResultsFound => 'Không tìm thấy kết quả';

  @override
  String get tryAdjustingSearchTerms => 'Thử điều chỉnh các từ khóa tìm kiếm của bạn';

  @override
  String get starConversationsToFindQuickly => 'Gắn sao cuộc trò chuyện để tìm chúng nhanh chóng ở đây';

  @override
  String noConversationsOnDate(String date) {
    return 'Không có cuộc trò chuyện vào ngày $date';
  }

  @override
  String get trySelectingDifferentDate => 'Thử chọn ngày khác';

  @override
  String get conversations => 'Cuộc trò chuyện';

  @override
  String get chat => 'Trò chuyện';

  @override
  String get actions => 'Hành động';

  @override
  String get syncAvailable => 'Đồng bộ có sẵn';

  @override
  String get referAFriend => 'Giới thiệu bạn bè';

  @override
  String get help => 'Trợ giúp';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Nâng cấp lên Omi Pro';

  @override
  String get getOmiDevice => 'Nhận Thiết bị Omi';

  @override
  String get loadingMemories => 'Đang tải ký ức…';

  @override
  String get allMemories => 'Tất cả ký ức';

  @override
  String get aboutYou => 'Về bạn';

  @override
  String get manual => 'Thủ công';

  @override
  String get loadingYourMemories => 'Đang tải ký ức của bạn…';

  @override
  String get createYourFirstMemory => 'Tạo ký ức đầu tiên để bắt đầu';

  @override
  String get tryAdjustingFilter => 'Thử điều chỉnh tìm kiếm hoặc bộ lọc của bạn';

  @override
  String get whatWouldYouLikeToRemember => 'Bạn muốn nhớ điều gì?';

  @override
  String get category => 'Danh mục';

  @override
  String get public => 'Công khai';

  @override
  String get transcriptEditLimitReached => 'Bản ghi này đã đạt giới hạn chỉnh sửa. Thay đổi của bạn chưa được lưu.';

  @override
  String get failedToSaveCheckConnection => 'Lưu thất bại. Vui lòng kiểm tra kết nối của bạn.';

  @override
  String get createMemory => 'Tạo bộ nhớ';

  @override
  String get deleteMemoryConfirmation => 'Xóa kỷ niệm này? Hành động này không thể hoàn tác.';

  @override
  String get makePrivate => 'Riêng tư';

  @override
  String get total => 'Tổng cộng';

  @override
  String get makeAllMemoriesPrivate => 'Đặt tất cả ký ức thành riêng tư';

  @override
  String get makeAllMemoriesPublic => 'Đặt tất cả ký ức thành công khai';

  @override
  String get permanentlyRemoveAllMemories => 'Xóa vĩnh viễn tất cả ký ức khỏi Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Tất cả ký ức hiện đã ở chế độ riêng tư';

  @override
  String get allMemoriesAreNowPublic => 'Tất cả ký ức hiện đã ở chế độ công khai';

  @override
  String get clearOmisMemory => 'Xóa bộ nhớ của Omi';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Tất cả $count kỷ niệm sẽ bị xóa. Hành động này không thể hoàn tác.';
  }

  @override
  String get omisMemoryCleared => 'Bộ nhớ của Omi về bạn đã được xóa';

  @override
  String get welcomeToOmi => 'Chào mừng đến với Omi';

  @override
  String get continueWithApple => 'Tiếp tục với Apple';

  @override
  String get continueWithGoogle => 'Tiếp tục với Google';

  @override
  String get byContinuingYouAgree => 'Bằng cách tiếp tục, bạn đồng ý với ';

  @override
  String get termsOfService => 'Điều khoản dịch vụ';

  @override
  String get and => ' và ';

  @override
  String get dataAndPrivacy => 'Dữ liệu & Quyền riêng tư';

  @override
  String get secureAuthViaAppleId => 'Xác thực an toàn qua Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Xác thực an toàn qua tài khoản Google';

  @override
  String get whatWeCollect => 'Những gì chúng tôi thu thập';

  @override
  String get dataCollectionMessage =>
      'Bằng cách tiếp tục, các cuộc trò chuyện, bản ghi và thông tin cá nhân của bạn sẽ được lưu trữ an toàn trên máy chủ của chúng tôi để cung cấp thông tin chi tiết được hỗ trợ bởi AI và kích hoạt tất cả các tính năng ứng dụng.';

  @override
  String get dataProtection => 'Bảo vệ dữ liệu';

  @override
  String get yourDataIsProtected => 'Dữ liệu của bạn được bảo vệ và quản lý bởi ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Vui lòng chọn ngôn ngữ chính của bạn';

  @override
  String get chooseYourLanguage => 'Chọn ngôn ngữ của bạn';

  @override
  String get searchLanguages => 'Tìm kiếm ngôn ngữ';

  @override
  String get selectALanguage => 'Chọn một ngôn ngữ';

  @override
  String get tryDifferentSearchTerm => 'Thử một từ khóa tìm kiếm khác';

  @override
  String get pleaseEnterYourName => 'Vui lòng nhập tên của bạn';

  @override
  String get nameMustBeAtLeast2Characters => 'Tên phải có ít nhất 2 ký tự';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Cho chúng tôi biết bạn muốn được gọi như thế nào. Điều này giúp cá nhân hóa trải nghiệm Omi của bạn.';

  @override
  String charactersCount(int count) {
    return '$count ký tự';
  }

  @override
  String get microphoneAccess => 'Quyền truy cập micrô';

  @override
  String get recordAudioConversations => 'Ghi âm cuộc trò chuyện';

  @override
  String get screenRecording => 'Ghi màn hình';

  @override
  String get captureSystemAudioFromMeetings => 'Ghi âm hệ thống từ các cuộc họp';

  @override
  String get screenRecordingDescription =>
      'Omi cần quyền ghi màn hình để ghi âm hệ thống từ các cuộc họp dựa trên trình duyệt của bạn.';

  @override
  String get accessibility => 'Khả năng truy cập';

  @override
  String get detectBrowserBasedMeetings => 'Phát hiện các cuộc họp dựa trên trình duyệt';

  @override
  String get accessibilityDescription =>
      'Omi cần quyền truy cập để phát hiện khi bạn tham gia các cuộc họp Zoom, Meet hoặc Teams trong trình duyệt của bạn.';

  @override
  String get pleaseWait => 'Vui lòng đợi…';

  @override
  String get joinTheCommunity => 'Tham gia cộng đồng!';

  @override
  String get loadingProfile => 'Đang tải hồ sơ…';

  @override
  String get profileSettings => 'Cài đặt hồ sơ';

  @override
  String get noEmailSet => 'Chưa đặt email';

  @override
  String get userIdCopiedToClipboard => 'Đã sao chép ID người dùng';

  @override
  String get yourInformation => 'Thông tin của Bạn';

  @override
  String get setYourName => 'Đặt tên của bạn';

  @override
  String get changeYourName => 'Thay đổi tên của bạn';

  @override
  String get voiceAndPeople => 'Giọng nói & Con người';

  @override
  String get teachOmiYourVoice => 'Dạy Omi giọng nói của bạn';

  @override
  String get tellOmiWhoSaidIt => 'Cho Omi biết ai đã nói điều đó 🗣️';

  @override
  String get payment => 'Thanh toán';

  @override
  String get addOrChangeYourPaymentMethod => 'Thêm hoặc thay đổi phương thức thanh toán';

  @override
  String get preferences => 'Tùy chọn';

  @override
  String get helpImproveOmiBySharing => 'Giúp cải thiện Omi bằng cách chia sẻ dữ liệu phân tích ẩn danh';

  @override
  String get deleteAccount => 'Xóa Tài khoản';

  @override
  String get deleteYourAccountAndAllData => 'Xóa tài khoản và tất cả dữ liệu của bạn';

  @override
  String get clearLogs => 'Xóa nhật ký';

  @override
  String get debugLogsCleared => 'Đã xóa nhật ký gỡ lỗi';

  @override
  String get exportConversations => 'Xuất cuộc trò chuyện';

  @override
  String get exportAllConversationsToJson => 'Xuất tất cả cuộc trò chuyện của bạn vào tệp JSON.';

  @override
  String get conversationsExportStarted =>
      'Đã bắt đầu xuất cuộc trò chuyện. Điều này có thể mất vài giây, vui lòng đợi.';

  @override
  String get mcpDescription =>
      'Để kết nối Omi với các ứng dụng khác để đọc, tìm kiếm và quản lý ký ức và cuộc trò chuyện của bạn. Tạo khóa để bắt đầu.';

  @override
  String get apiKeys => 'Khóa API';

  @override
  String errorLabel(String error) {
    return 'Lỗi: $error';
  }

  @override
  String get noApiKeysFound => 'Không tìm thấy khóa API. Tạo một khóa để bắt đầu.';

  @override
  String get advancedSettings => 'Cài đặt nâng cao';

  @override
  String get triggersWhenNewConversationCreated => 'Kích hoạt khi tạo cuộc trò chuyện mới.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Kích hoạt khi nhận được bản ghi mới.';

  @override
  String get realtimeAudioBytes => 'Byte âm thanh thời gian thực';

  @override
  String get triggersWhenAudioBytesReceived => 'Kích hoạt khi nhận được byte âm thanh.';

  @override
  String get everyXSeconds => 'Mỗi x giây';

  @override
  String get triggersWhenDaySummaryGenerated => 'Kích hoạt khi tạo tóm tắt ngày.';

  @override
  String get tryLatestExperimentalFeatures => 'Dùng thử các tính năng thử nghiệm mới nhất từ ​​Nhóm Omi.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Trạng thái chẩn đoán dịch vụ phiên âm';

  @override
  String get enableDetailedDiagnosticMessages => 'Bật thông báo chẩn đoán chi tiết từ dịch vụ phiên âm';

  @override
  String get autoCreateAndTagNewSpeakers => 'Tự động tạo và gắn thẻ người nói mới';

  @override
  String get automaticallyCreateNewPerson => 'Tự động tạo người mới khi phát hiện tên trong bản ghi.';

  @override
  String get pilotFeatures => 'Tính năng thử nghiệm';

  @override
  String get pilotFeaturesDescription => 'Các tính năng này là thử nghiệm và không đảm bảo hỗ trợ.';

  @override
  String get suggestFollowUpQuestion => 'Đề xuất câu hỏi tiếp theo';

  @override
  String get saveSettings => 'Lưu Cài đặt';

  @override
  String get syncingDeveloperSettings => 'Đang đồng bộ cài đặt nhà phát triển…';

  @override
  String get summary => 'Tóm tắt';

  @override
  String get auto => 'Tự động';

  @override
  String get noSummaryForApp => 'Không có tóm tắt cho ứng dụng này. Hãy thử ứng dụng khác để có kết quả tốt hơn.';

  @override
  String get tryAnotherApp => 'Thử ứng dụng khác';

  @override
  String generatedBy(String appName) {
    return 'Được tạo bởi $appName';
  }

  @override
  String get overview => 'Tổng quan';

  @override
  String get otherAppResults => 'Kết quả từ các ứng dụng khác';

  @override
  String get unknownApp => 'Ứng dụng không xác định';

  @override
  String get noSummaryAvailable => 'Không có bản tóm tắt';

  @override
  String get conversationNoSummaryYet => 'Cuộc trò chuyện này chưa có bản tóm tắt.';

  @override
  String get chooseSummarizationApp => 'Chọn ứng dụng tóm tắt';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return 'Đã đặt $appName làm ứng dụng tóm tắt mặc định';
  }

  @override
  String get letOmiChooseAutomatically => 'Để Omi tự động chọn ứng dụng tốt nhất';

  @override
  String get deleteConversationConfirmation => 'Xóa cuộc trò chuyện này? Hành động này không thể hoàn tác.';

  @override
  String get conversationDeleted => 'Đã xóa cuộc trò chuyện';

  @override
  String get generatingLink => 'Đang tạo liên kết…';

  @override
  String get editConversation => 'Chỉnh sửa cuộc trò chuyện';

  @override
  String get conversationLinkCopiedToClipboard => 'Đã sao chép liên kết cuộc trò chuyện vào clipboard';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Đã sao chép bản ghi cuộc trò chuyện vào clipboard';

  @override
  String get editConversationDialogTitle => 'Chỉnh sửa cuộc trò chuyện';

  @override
  String get changeTheConversationTitle => 'Thay đổi tiêu đề cuộc trò chuyện';

  @override
  String get conversationTitle => 'Tiêu đề cuộc trò chuyện';

  @override
  String get enterConversationTitle => 'Nhập tiêu đề cuộc trò chuyện…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Đã cập nhật tiêu đề cuộc trò chuyện thành công';

  @override
  String get failedToUpdateConversationTitle => 'Không cập nhật được tiêu đề cuộc trò chuyện';

  @override
  String get errorUpdatingConversationTitle => 'Lỗi khi cập nhật tiêu đề cuộc trò chuyện';

  @override
  String get settingUp => 'Đang thiết lập…';

  @override
  String get startYourFirstRecording => 'Bắt đầu bản ghi đầu tiên của bạn';

  @override
  String get preparingSystemAudioCapture => 'Đang chuẩn bị ghi âm hệ thống';

  @override
  String get reconnecting => 'Đang kết nối lại…';

  @override
  String get recordingActive => 'Ghi âm đang hoạt động';

  @override
  String get startRecording => 'Bắt đầu ghi âm';

  @override
  String resumingInCountdown(String countdown) {
    return 'Tiếp tục trong ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Nhấn phát để tiếp tục';

  @override
  String get listeningForAudio => 'Đang lắng nghe âm thanh…';

  @override
  String get preparingAudioCapture => 'Đang chuẩn bị ghi âm';

  @override
  String get clickToBeginRecording => 'Nhấp để bắt đầu ghi âm';

  @override
  String get translated => 'đã dịch';

  @override
  String get liveTranscript => 'Bản ghi trực tiếp';

  @override
  String segmentsSingular(String count) {
    return '$count đoạn';
  }

  @override
  String segmentsPlural(String count) {
    return '$count đoạn';
  }

  @override
  String get paused => 'Đã tạm dừng';

  @override
  String get initializing => 'Đang khởi tạo…';

  @override
  String get recording => 'Đang ghi âm';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Micro đã thay đổi. Tiếp tục trong ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Nhấp phát để tiếp tục hoặc dừng để kết thúc';

  @override
  String get settingUpSystemAudioCapture => 'Đang thiết lập ghi âm hệ thống';

  @override
  String get clickToBeginRecordingSystemAudio => 'Nhấp để bắt đầu ghi âm hệ thống';

  @override
  String get you => 'Bạn';

  @override
  String speakerWithId(String speakerId) {
    return 'Người nói $speakerId';
  }

  @override
  String get translatedByOmi => 'dịch bởi Omi';

  @override
  String get backToConversations => 'Quay lại cuộc trò chuyện';

  @override
  String get systemAudio => 'Hệ thống';

  @override
  String get mic => 'Micro';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Đầu vào âm thanh đã đặt thành $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Lỗi chuyển đổi thiết bị âm thanh: $error';
  }

  @override
  String get selectAudioInput => 'Chọn đầu vào âm thanh';

  @override
  String get loadingDevices => 'Đang tải thiết bị…';

  @override
  String get settingsHeader => 'CÀI ĐẶT';

  @override
  String get plansAndBilling => 'Gói và Thanh toán';

  @override
  String get calendarIntegration => 'Tích hợp Lịch';

  @override
  String get dailySummary => 'Tóm tắt hàng ngày';

  @override
  String get developer => 'Nhà phát triển';

  @override
  String get about => 'Giới thiệu';

  @override
  String get selectTime => 'Chọn thời gian';

  @override
  String get accountGroup => 'Tài khoản';

  @override
  String get signOutQuestion => 'Đăng xuất?';

  @override
  String get signOutConfirmation =>
      'Bạn sẽ cần đăng nhập lại để xem các cuộc trò chuyện. Thiết bị đã ghép nối và tùy chọn ứng dụng vẫn được giữ trên điện thoại này.';

  @override
  String get customVocabularyHeader => 'TỪ VỰNG TÙY CHỈNH';

  @override
  String get addWordsDescription => 'Thêm từ mà Omi nên nhận biết trong quá trình phiên âm.';

  @override
  String get enterWordsHint => 'Nhập từ (phân tách bằng dấu phẩy)';

  @override
  String get dailySummaryHeader => 'TÓM TẮT HÀNG NGÀY';

  @override
  String get dailySummaryTitle => 'Tóm tắt Hàng ngày';

  @override
  String get dailySummaryDescription =>
      'Nhận tóm tắt cá nhân hóa về các cuộc trò chuyện trong ngày dưới dạng thông báo.';

  @override
  String get deliveryTime => 'Thời gian gửi';

  @override
  String get subscription => 'Đăng ký';

  @override
  String get viewPlansAndUsage => 'Xem Gói & Sử dụng';

  @override
  String get viewPlansDescription => 'Quản lý đăng ký và xem thống kê sử dụng';

  @override
  String get addOrChangePaymentMethod => 'Thêm hoặc thay đổi phương thức thanh toán của bạn';

  @override
  String get displayOptions => 'Tùy chọn Hiển thị';

  @override
  String get showMeetingsInMenuBar => 'Hiển thị Cuộc họp trong Thanh Menu';

  @override
  String get displayUpcomingMeetingsDescription => 'Hiển thị các cuộc họp sắp tới trong thanh menu';

  @override
  String get showEventsWithoutParticipants => 'Hiển thị Sự kiện Không có Người tham gia';

  @override
  String get includePersonalEventsDescription => 'Bao gồm các sự kiện cá nhân không có người tham dự';

  @override
  String get upcomingMeetings => 'Cuộc họp sắp tới';

  @override
  String get checkingNext7Days => 'Kiểm tra 7 ngày tiếp theo';

  @override
  String get shortcuts => 'Phím tắt';

  @override
  String get shortcutChangeInstruction => 'Nhấp vào phím tắt để thay đổi. Nhấn Escape để hủy.';

  @override
  String get importDataDescription => 'Nhập dữ liệu từ các nguồn khác';

  @override
  String get exportConversationsDescription => 'Xuất cuộc trò chuyện sang JSON';

  @override
  String get exportingConversations => 'Đang xuất cuộc trò chuyện…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Xóa Đồ thị Tri thức?';

  @override
  String get connectOmiWithAI => 'Kết nối Omi với trợ lý AI';

  @override
  String get noAPIKeys => 'Không có khóa API. Tạo một khóa để bắt đầu.';

  @override
  String get autoCreateWhenDetected => 'Tự động tạo khi phát hiện tên';

  @override
  String get trackPersonalGoals => 'Theo dõi mục tiêu cá nhân trên trang chủ';

  @override
  String get endpointURL => 'URL Điểm cuối';

  @override
  String get links => 'Liên kết';

  @override
  String get discordMemberCount => 'Hơn 8000 thành viên trên Discord';

  @override
  String get userInformation => 'Thông tin Người dùng';

  @override
  String get capabilities => 'Khả năng';

  @override
  String get previewScreenshots => 'Xem trước ảnh chụp màn hình';

  @override
  String get holdOnPreparingForm => 'Vui lòng đợi, chúng tôi đang chuẩn bị biểu mẫu cho bạn';

  @override
  String get bySubmittingYouAgreeToOmi => 'Bằng việc gửi, bạn đồng ý với ';

  @override
  String get termsAndPrivacyPolicy => 'Điều khoản và Chính sách Bảo mật';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'Giúp chẩn đoán sự cố. Tự động xóa sau 3 ngày.';

  @override
  String get manageYourApp => 'Quản lý ứng dụng của bạn';

  @override
  String get updatingYourApp => 'Đang cập nhật ứng dụng của bạn';

  @override
  String get fetchingYourAppDetails => 'Đang tải thông tin ứng dụng';

  @override
  String get updateAppQuestion => 'Cập nhật ứng dụng?';

  @override
  String get updateAppConfirmation => 'Các thay đổi sẽ được áp dụng sau khi đội ngũ của chúng tôi xem xét.';

  @override
  String get updateApp => 'Cập nhật ứng dụng';

  @override
  String get createAndSubmitNewApp => 'Tạo và gửi ứng dụng mới';

  @override
  String appsCount(String count) {
    return 'Ứng dụng ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Ứng dụng riêng tư ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Ứng dụng công khai ($count)';
  }

  @override
  String get no => 'Không';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Đã hủy đăng ký thành công. Nó sẽ vẫn hoạt động cho đến cuối kỳ thanh toán hiện tại.';

  @override
  String get failedToCancelSubscription => 'Không thể hủy đăng ký. Vui lòng thử lại.';

  @override
  String get invalidPaymentUrl => 'URL thanh toán không hợp lệ';

  @override
  String get permissionsAndTriggers => 'Quyền và trình kích hoạt';

  @override
  String get chatFeatures => 'Tính năng trò chuyện';

  @override
  String get uninstall => 'Gỡ cài đặt';

  @override
  String get installs => 'LƯỢT CÀI ĐẶT';

  @override
  String get priceLabel => 'GIÁ';

  @override
  String get updatedLabel => 'CẬP NHẬT';

  @override
  String get createdLabel => 'TẠO LÚC';

  @override
  String get featuredLabel => 'NỔI BẬT';

  @override
  String get cancelSubscriptionQuestion => 'Hủy đăng ký?';

  @override
  String get cancelSubscriptionConfirmation => 'Bạn sẽ tiếp tục có quyền truy cập cho đến cuối kỳ thanh toán hiện tại.';

  @override
  String get cancelSubscriptionButton => 'Hủy đăng ký';

  @override
  String get cancelling => 'Đang hủy…';

  @override
  String get betaTesterMessage =>
      'Bạn là người thử nghiệm beta cho ứng dụng này. Nó chưa được công khai. Sẽ được công khai sau khi được phê duyệt.';

  @override
  String get appUnderReviewMessage =>
      'Ứng dụng của bạn đang được xem xét và chỉ hiển thị với bạn. Sẽ được công khai sau khi được phê duyệt.';

  @override
  String get appRejectedMessage => 'Ứng dụng của bạn đã bị từ chối. Vui lòng cập nhật thông tin và gửi lại để xem xét.';

  @override
  String get invalidIntegrationUrl => 'URL tích hợp không hợp lệ';

  @override
  String get tapToComplete => 'Nhấn để hoàn thành';

  @override
  String get invalidSetupInstructionsUrl => 'URL hướng dẫn cài đặt không hợp lệ';

  @override
  String get pushToTalk => 'Nhấn để nói';

  @override
  String get summaryPrompt => 'Prompt tóm tắt';

  @override
  String get pleaseSelectARating => 'Vui lòng chọn đánh giá';

  @override
  String get reviewAddedSuccessfully => 'Đã thêm đánh giá thành công 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Đã cập nhật đánh giá thành công 🚀';

  @override
  String get failedToSubmitReview => 'Gửi đánh giá thất bại. Vui lòng thử lại.';

  @override
  String get addYourReview => 'Thêm đánh giá của bạn';

  @override
  String get editYourReview => 'Chỉnh sửa đánh giá của bạn';

  @override
  String get writeAReviewOptional => 'Viết đánh giá (tùy chọn)';

  @override
  String get submitReview => 'Gửi đánh giá';

  @override
  String get updateReview => 'Cập nhật đánh giá';

  @override
  String get yourReview => 'Đánh giá của bạn';

  @override
  String get anonymousUser => 'Người dùng ẩn danh';

  @override
  String get issueActivatingApp => 'Đã xảy ra sự cố khi kích hoạt ứng dụng này. Vui lòng thử lại.';

  @override
  String get dataAccessNoticeDescription =>
      'Ứng dụng này sẽ truy cập dữ liệu của bạn. Omi AI không chịu trách nhiệm về cách dữ liệu của bạn được sử dụng bởi các ứng dụng bên thứ ba.';

  @override
  String get copyUrl => 'Sao chép URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'T2';

  @override
  String get weekdayTue => 'T3';

  @override
  String get weekdayWed => 'T4';

  @override
  String get weekdayThu => 'T5';

  @override
  String get weekdayFri => 'T6';

  @override
  String get weekdaySat => 'T7';

  @override
  String get weekdaySun => 'CN';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'Tích hợp $serviceName sắp ra mắt';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Đã xuất sang $platform';
  }

  @override
  String get anotherPlatform => 'nền tảng khác';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Vui lòng xác thực với $serviceName trong Cài đặt > Tích hợp tác vụ';
  }

  @override
  String addingToService(String serviceName) {
    return 'Đang thêm vào $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Đã thêm vào $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Không thể thêm vào $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Quyền truy cập Apple Reminders bị từ chối';

  @override
  String failedToCreateApiKey(String error) {
    return 'Không thể tạo khóa API nhà cung cấp: $error';
  }

  @override
  String get createAKey => 'Tạo khóa';

  @override
  String get apiKeyRevokedSuccessfully => 'Khóa API đã được thu hồi thành công';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Không thể thu hồi khóa API: $error';
  }

  @override
  String get omiApiKeys => 'Khóa API Omi';

  @override
  String get apiKeysDescription =>
      'Khóa API được sử dụng để xác thực khi ứng dụng của bạn giao tiếp với máy chủ Omi. Chúng cho phép ứng dụng của bạn tạo kỷ niệm và truy cập an toàn vào các dịch vụ Omi khác.';

  @override
  String get aboutOmiApiKeys => 'Về khóa API Omi';

  @override
  String get yourNewKey => 'Khóa mới của bạn:';

  @override
  String get copyToClipboard => 'Sao chép vào bộ nhớ tạm';

  @override
  String get pleaseCopyKeyNow => 'Vui lòng sao chép ngay và ghi lại ở nơi an toàn. ';

  @override
  String get willNotSeeAgain => 'Bạn sẽ không thể xem lại được.';

  @override
  String get revokeKey => 'Thu hồi khóa';

  @override
  String get revokeApiKeyQuestion => 'Thu hồi khóa API?';

  @override
  String get revokeApiKeyWarning =>
      'Các ứng dụng dùng khóa này sẽ mất quyền truy cập API. Hành động này không thể hoàn tác.';

  @override
  String get revoke => 'Thu hồi';

  @override
  String get whatWouldYouLikeToCreate => 'Bạn muốn tạo gì?';

  @override
  String get createAnApp => 'Tạo ứng dụng';

  @override
  String get itemApp => 'Ứng dụng';

  @override
  String keepItemPublic(String item) {
    return 'Giữ $item công khai';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Đặt $item thành công khai?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Đặt $item thành riêng tư?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Nếu bạn đặt $item thành công khai, mọi người đều có thể sử dụng';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Nếu bạn đặt $item thành riêng tư ngay bây giờ, nó sẽ ngừng hoạt động cho mọi người và chỉ hiển thị với bạn';
  }

  @override
  String get manageApp => 'Quản lý ứng dụng';

  @override
  String deleteItemTitle(String item) {
    return 'Xóa $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Xóa $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return 'Không thể hoàn tác việc xóa $item này.';
  }

  @override
  String get revokeKeyQuestion => 'Thu hồi khóa?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Mọi thứ đang dùng \"$keyName\" sẽ mất quyền truy cập. Hành động này không thể hoàn tác.';
  }

  @override
  String get createNewKey => 'Tạo khóa mới';

  @override
  String get keyNameHint => 'vd: Claude Desktop';

  @override
  String get pleaseEnterAName => 'Vui lòng nhập tên.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Không thể tạo khóa: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Không thể tạo khóa. Vui lòng thử lại.';

  @override
  String get keyCreated => 'Đã tạo khóa';

  @override
  String get keyCreatedMessage =>
      'Khóa mới của bạn đã được tạo. Vui lòng sao chép ngay bây giờ. Bạn sẽ không thể xem lại.';

  @override
  String get keyWord => 'Khóa';

  @override
  String get externalAppAccess => 'Truy cập ứng dụng bên ngoài';

  @override
  String get externalAppAccessDescription =>
      'Các ứng dụng đã cài đặt sau có tích hợp bên ngoài và có thể truy cập dữ liệu của bạn, chẳng hạn như cuộc trò chuyện và kỷ niệm.';

  @override
  String get noExternalAppsHaveAccess => 'Không có ứng dụng bên ngoài nào có quyền truy cập vào dữ liệu của bạn.';

  @override
  String get maximumSecurityE2ee => 'Bảo mật tối đa (E2EE)';

  @override
  String get importantTradeoffs => 'Đánh đổi quan trọng:';

  @override
  String get e2eeTradeoff1 => '• Một số tính năng như tích hợp ứng dụng bên ngoài có thể bị tắt.';

  @override
  String get e2eeTradeoff2 => '• Nếu bạn mất mật khẩu, dữ liệu của bạn không thể được khôi phục.';

  @override
  String get featureComingSoon => 'Tính năng này sắp ra mắt!';

  @override
  String get migrationInProgressMessage => 'Đang di chuyển. Bạn không thể thay đổi mức bảo vệ cho đến khi hoàn tất.';

  @override
  String get migrationFailed => 'Di chuyển thất bại';

  @override
  String migratingFromTo(String source, String target) {
    return 'Đang di chuyển từ $source sang $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total đối tượng';
  }

  @override
  String get secureEncryption => 'Mã hóa an toàn';

  @override
  String get endToEndEncryption => 'Mã hóa đầu cuối';

  @override
  String get dataAlwaysEncrypted => 'Bất kể mức nào, dữ liệu của bạn luôn được mã hóa khi lưu trữ và khi truyền tải.';

  @override
  String get readOnlyScope => 'Chỉ đọc';

  @override
  String get fullAccessScope => 'Truy cập đầy đủ';

  @override
  String get readScope => 'Đọc';

  @override
  String get writeScope => 'Ghi';

  @override
  String get apiKeyCreated => 'Đã tạo khóa API!';

  @override
  String get saveKeyWarning => 'Lưu khóa này ngay bây giờ! Bạn sẽ không thể xem lại nó.';

  @override
  String get yourApiKey => 'KHÓA API CỦA BẠN';

  @override
  String get tapToCopy => 'Nhấn để sao chép';

  @override
  String get copyKey => 'Sao chép khóa';

  @override
  String get createApiKey => 'Tạo khóa API';

  @override
  String get accessDataProgrammatically => 'Truy cập dữ liệu của bạn theo chương trình';

  @override
  String get keyNameLabel => 'TÊN KHÓA';

  @override
  String get keyNamePlaceholder => 'vd: Tích hợp ứng dụng của tôi';

  @override
  String get permissionsLabel => 'QUYỀN';

  @override
  String get permissionsInfoNote => 'R = Đọc, W = Ghi. Mặc định chỉ đọc nếu không chọn gì.';

  @override
  String get developerApi => 'API nhà phát triển';

  @override
  String get createAKeyToGetStarted => 'Tạo khóa để bắt đầu';

  @override
  String errorWithMessage(String error) {
    return 'Lỗi: $error';
  }

  @override
  String get omiTraining => 'Huấn luyện Omi';

  @override
  String get trainingDataProgram => 'Chương trình dữ liệu huấn luyện';

  @override
  String get getOmiUnlimitedFree =>
      'Nhận Omi Pro miễn phí bằng cách đóng góp dữ liệu của bạn để huấn luyện các mô hình AI.';

  @override
  String get trainingDataBullets =>
      '• Dữ liệu của bạn giúp cải thiện các mô hình AI\n• Chỉ chia sẻ dữ liệu không nhạy cảm';

  @override
  String get learnMoreAtOmiTraining => 'Tìm hiểu thêm tại omi.me/training';

  @override
  String get agreeToContributeData => 'Tôi hiểu và đồng ý đóng góp dữ liệu của mình để huấn luyện AI';

  @override
  String get submitRequest => 'Gửi yêu cầu';

  @override
  String get thankYouRequestUnderReview =>
      'Cảm ơn bạn! Yêu cầu của bạn đang được xem xét. Chúng tôi sẽ thông báo cho bạn sau khi được phê duyệt.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Gói của bạn sẽ vẫn hoạt động cho đến $date. Sau đó, bạn sẽ mất quyền truy cập vào các tính năng không giới hạn.';
  }

  @override
  String get confirmCancellation => 'Xác nhận hủy';

  @override
  String get keepMyPlan => 'Giữ gói của tôi';

  @override
  String get subscriptionSetToCancel => 'Đăng ký của bạn được đặt để hủy vào cuối kỳ.';

  @override
  String get switchedToOnDevice => 'Đã chuyển sang phiên âm trên thiết bị';

  @override
  String get couldNotSwitchToFreePlan => 'Không thể chuyển sang gói miễn phí. Vui lòng thử lại.';

  @override
  String get couldNotLoadPlans => 'Không thể tải các gói có sẵn. Vui lòng thử lại.';

  @override
  String get selectedPlanNotAvailable => 'Gói đã chọn không khả dụng. Vui lòng thử lại.';

  @override
  String get upgradeToAnnualPlan => 'Nâng cấp lên gói năm';

  @override
  String get importantBillingInfo => 'Thông tin thanh toán quan trọng:';

  @override
  String get monthlyPlanContinues => 'Gói hàng tháng hiện tại của bạn sẽ tiếp tục cho đến cuối kỳ thanh toán';

  @override
  String get paymentMethodCharged =>
      'Phương thức thanh toán hiện tại của bạn sẽ được tính phí tự động khi gói hàng tháng kết thúc';

  @override
  String get annualSubscriptionStarts => 'Đăng ký năm 12 tháng của bạn sẽ tự động bắt đầu sau khi thanh toán';

  @override
  String get thirteenMonthsCoverage =>
      'Bạn sẽ nhận được tổng cộng 13 tháng bảo hiểm (tháng hiện tại + 12 tháng hàng năm)';

  @override
  String get confirmUpgrade => 'Xác nhận nâng cấp';

  @override
  String get confirmPlanChange => 'Xác nhận thay đổi gói';

  @override
  String get confirmAndProceed => 'Xác nhận và tiếp tục';

  @override
  String get upgradeScheduled => 'Đã lên lịch nâng cấp';

  @override
  String get changePlan => 'Thay đổi gói';

  @override
  String get upgradeAlreadyScheduled => 'Việc nâng cấp của bạn lên gói năm đã được lên lịch';

  @override
  String get youAreOnUnlimitedPlan => 'Bạn đang sử dụng gói Unlimited.';

  @override
  String planEndedOn(String date) {
    return 'Gói của bạn đã kết thúc vào $date.\nĐăng ký lại ngay - bạn sẽ bị tính phí ngay lập tức cho kỳ thanh toán mới.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Gói $plan của bạn kết thúc vào $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Đăng ký lại ngay để giữ quyền lợi - không tính phí cho đến $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Gói của bạn được đặt để hủy vào $date.\nĐăng ký lại ngay để giữ quyền lợi - không tính phí cho đến $date.';
  }

  @override
  String get annualPlanStartsAutomatically => 'Gói năm của bạn sẽ tự động bắt đầu khi gói tháng kết thúc.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Gói $plan của bạn sẽ gia hạn vào $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Gói của bạn được gia hạn vào $date.';
  }

  @override
  String get unlimitedConversations => 'Cuộc trò chuyện không giới hạn';

  @override
  String get askOmiAnything => 'Hỏi Omi bất cứ điều gì về cuộc sống của bạn';

  @override
  String get unlockOmiInfiniteMemory => 'Kỷ niệm không giới hạn';

  @override
  String get youreOnAnnualPlan => 'Bạn đang sử dụng gói năm';

  @override
  String get alreadyBestValuePlan => 'Bạn đã có gói giá trị tốt nhất rồi. Không cần thay đổi.';

  @override
  String get unableToLoadPlans => 'Không thể tải các gói';

  @override
  String get checkConnectionTryAgain => 'Kiểm tra kết nối rồi thử lại.';

  @override
  String get useFreePlan => 'Sử dụng gói miễn phí';

  @override
  String get continueText => 'Tiếp tục';

  @override
  String get checkoutExistingSubscription => 'Bạn đã có gói đăng ký. Hãy quản lý gói hiện tại thay vì bắt đầu gói mới.';

  @override
  String get resubscribeFirstToChangePlans => 'Hãy đăng ký lại trước để đổi gói.';

  @override
  String get resubscribe => 'Đăng ký lại';

  @override
  String get couldNotOpenPaymentSettings => 'Không thể mở cài đặt thanh toán. Vui lòng thử lại.';

  @override
  String get managePaymentMethod => 'Quản lý phương thức thanh toán';

  @override
  String get cancelSubscription => 'Hủy Đăng ký';

  @override
  String endsOnDate(String date) {
    return 'Kết thúc vào $date';
  }

  @override
  String get active => 'Đang hoạt động';

  @override
  String get freePlan => 'Gói miễn phí';

  @override
  String get configure => 'Cấu hình';

  @override
  String get privacyInformation => 'Thông tin quyền riêng tư';

  @override
  String get yourPrivacyMattersToUs => 'Quyền riêng tư của bạn quan trọng với chúng tôi';

  @override
  String get whatWeTrack => 'Chúng tôi theo dõi gì';

  @override
  String get anonymityAndPrivacy => 'Ẩn danh và quyền riêng tư';

  @override
  String get optInAndOptOutOptions => 'Tùy chọn đồng ý và từ chối';

  @override
  String get ourCommitment => 'Cam kết của chúng tôi';

  @override
  String get password => 'Mật khẩu';

  @override
  String get saveCredentials => 'Lưu thông tin đăng nhập';

  @override
  String get clearCredentials => 'Xóa thông tin đăng nhập';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Đã tạo tóm tắt cho $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Không thể tạo tóm tắt. Hãy đảm bảo bạn có cuộc trò chuyện cho ngày đó.';

  @override
  String get summaryNotFound => 'Không tìm thấy tóm tắt';

  @override
  String get yourDaysJourney => 'Hành trình trong ngày';

  @override
  String get highlights => 'Điểm nổi bật';

  @override
  String get unresolvedQuestions => 'Câu hỏi chưa giải quyết';

  @override
  String get decisions => 'Quyết định';

  @override
  String get learnings => 'Bài học';

  @override
  String get autoDeletesAfterThreeDays => 'Tự động xóa sau 3 ngày.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Đã xóa Biểu đồ tri thức thành công';

  @override
  String get exportStartedMayTakeFewSeconds => 'Đã bắt đầu xuất. Quá trình này có thể mất vài giây…';

  @override
  String get configureDailySummaryDigest => 'Cấu hình bản tóm tắt nhiệm vụ hàng ngày của bạn';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Truy cập $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'được kích hoạt bởi $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription và $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return '$triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Không có quyền truy cập dữ liệu cụ thể nào được cấu hình.';

  @override
  String get minutes => 'phút';

  @override
  String get omiHas => 'Omi có:';

  @override
  String get premiumMinutesUsed => 'Đã sử dụng phút cao cấp.';

  @override
  String get setupOnDevice => 'Thiết lập trên thiết bị';

  @override
  String get forUnlimitedFreeTranscription => 'để phiên âm miễn phí không giới hạn.';

  @override
  String premiumMinsLeft(int count) {
    return 'Còn $count phút cao cấp.';
  }

  @override
  String get alwaysAvailable => 'luôn có sẵn.';

  @override
  String get importHistory => 'Lịch sử nhập';

  @override
  String get noImportsYet => 'Chưa có lần nhập nào';

  @override
  String get selectZipFileToImport => 'Chọn tệp .zip để nhập!';

  @override
  String get otherDevicesComingSoon => 'Các thiết bị khác sắp ra mắt';

  @override
  String get deleteAllLimitlessConversations => 'Xóa tất cả cuộc hội thoại Limitless?';

  @override
  String get deleteAllLimitlessWarning =>
      'Tất cả cuộc trò chuyện đã nhập từ Limitless sẽ bị xóa. Hành động này không thể hoàn tác.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Đã xóa $count cuộc hội thoại Limitless';
  }

  @override
  String get failedToDeleteConversations => 'Không thể xóa cuộc hội thoại';

  @override
  String get deleteImportedData => 'Xóa dữ liệu đã nhập';

  @override
  String get statusPending => 'Đang chờ';

  @override
  String get statusProcessing => 'Đang xử lý';

  @override
  String get statusCompleted => 'Hoàn thành';

  @override
  String get statusFailed => 'Thất bại';

  @override
  String nConversations(int count) {
    return '$count cuộc hội thoại';
  }

  @override
  String get pleaseEnterName => 'Vui lòng nhập tên';

  @override
  String get nameMustBeBetweenCharacters => 'Tên phải từ 2 đến 40 ký tự';

  @override
  String get deleteSampleQuestion => 'Xóa mẫu?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Mẫu giọng nói của $name sẽ bị xóa. Hành động này không thể hoàn tác.';
  }

  @override
  String get confirmDeletion => 'Xác nhận xóa';

  @override
  String deletePersonConfirmation(String name) {
    return 'Thao tác này sẽ xóa các mẫu giọng nói của $name và không thể hoàn tác. Lời họ nói trong các cuộc trò chuyện trước sẽ thành người nói không tên.';
  }

  @override
  String get howItWorksTitle => 'Nó hoạt động như thế nào?';

  @override
  String get tapToDelete => 'Nhấn để xóa';

  @override
  String get newTag => 'MỚI';

  @override
  String get needHelpChatWithUs => 'Cần trợ giúp? Trò chuyện với chúng tôi';

  @override
  String get localStorageEnabled => 'Đã bật bộ nhớ cục bộ';

  @override
  String get localStorageDisabled => 'Đã tắt bộ nhớ cục bộ';

  @override
  String failedToUpdateSettings(String error) {
    return 'Không thể cập nhật cài đặt: $error';
  }

  @override
  String get privacyNotice => 'Thông báo quyền riêng tư';

  @override
  String get recordingsMayCaptureOthers =>
      'Bản ghi có thể ghi lại giọng nói của người khác. Đảm bảo bạn có sự đồng ý của tất cả người tham gia trước khi bật.';

  @override
  String get enable => 'Bật';

  @override
  String get storeAudioOnPhone => 'Giữ âm thanh trên điện thoại';

  @override
  String get on => 'Bật';

  @override
  String get storeAudioDescription =>
      'Các cuộc trò chuyện gần đây phát ngay từ điện thoại. Omi giữ âm thanh trong 7 ngày gần nhất, tối đa 2 GB, và luôn giữ âm thanh chưa tải lên. Chọn Luôn luôn để giữ mọi thứ.';

  @override
  String get cloudStorageEnabled => 'Đã bật bộ nhớ đám mây';

  @override
  String get cloudStorageDisabled => 'Đã tắt bộ nhớ đám mây';

  @override
  String get enableCloudStorage => 'Bật bộ nhớ đám mây';

  @override
  String get storeAudioOnCloud => 'Lưu Âm thanh trên Đám mây';

  @override
  String get cloudStorageDialogMessage =>
      'Bản ghi thời gian thực của bạn sẽ được lưu trữ trong bộ nhớ đám mây riêng khi bạn nói.';

  @override
  String get storeAudioCloudDescription => 'Tải bản ghi của bạn lên khi bạn nói để có thể phát lại sau.';

  @override
  String get downloadingFirmware => 'Đang tải Firmware';

  @override
  String get installingFirmware => 'Đang cài đặt Firmware';

  @override
  String get firmwareUpdateWarning =>
      'Không đóng ứng dụng hoặc tắt thiết bị. Điều này có thể làm hỏng thiết bị của bạn.';

  @override
  String get firmwareUpdated => 'Đã cập nhật Firmware';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Vui lòng khởi động lại $deviceName của bạn để hoàn tất cập nhật.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Thiết bị của bạn đã được cập nhật';

  @override
  String get currentVersion => 'Phiên bản hiện tại';

  @override
  String get latestVersion => 'Phiên bản mới nhất';

  @override
  String get whatsNew => 'Có gì mới';

  @override
  String get installUpdate => 'Cài đặt bản cập nhật';

  @override
  String get updateNow => 'Cập nhật ngay';

  @override
  String get updateGuide => 'Hướng dẫn cập nhật';

  @override
  String get checkingForUpdates => 'Đang kiểm tra cập nhật';

  @override
  String get checkingFirmwareVersion => 'Đang kiểm tra phiên bản firmware…';

  @override
  String get firmwareUpdate => 'Cập nhật Firmware';

  @override
  String get payments => 'Thanh toán';

  @override
  String get connectPaymentMethodInfo =>
      'Kết nối phương thức thanh toán bên dưới để bắt đầu nhận thanh toán cho ứng dụng của bạn.';

  @override
  String get selectedPaymentMethod => 'Phương thức thanh toán đã chọn';

  @override
  String get availablePaymentMethods => 'Phương thức thanh toán có sẵn';

  @override
  String get activeStatus => 'Đang hoạt động';

  @override
  String get connectedStatus => 'Đã kết nối';

  @override
  String get notConnectedStatus => 'Chưa kết nối';

  @override
  String get setActive => 'Đặt làm hoạt động';

  @override
  String get getPaidThroughStripe => 'Nhận thanh toán cho việc bán ứng dụng của bạn qua Stripe';

  @override
  String get monthlyPayouts => 'Thanh toán hàng tháng';

  @override
  String get monthlyPayoutsDescription => 'Nhận thanh toán hàng tháng trực tiếp vào tài khoản khi đạt \$10 thu nhập';

  @override
  String get secureAndReliable => 'An toàn và đáng tin cậy';

  @override
  String get stripeSecureDescription => 'Stripe đảm bảo chuyển khoản an toàn và kịp thời doanh thu ứng dụng của bạn';

  @override
  String get selectYourCountry => 'Chọn quốc gia của bạn';

  @override
  String get countrySelectionPermanent => 'Lựa chọn quốc gia của bạn là vĩnh viễn và không thể thay đổi sau này.';

  @override
  String get byClickingConnectNow => 'Bằng cách nhấp vào \"Kết nối ngay\" bạn đồng ý với';

  @override
  String get stripeConnectedAccountAgreement => 'Thỏa thuận Tài khoản Kết nối Stripe';

  @override
  String get errorConnectingToStripe => 'Lỗi kết nối với Stripe! Vui lòng thử lại sau.';

  @override
  String get connectingYourStripeAccount => 'Đang kết nối tài khoản Stripe của bạn';

  @override
  String get stripeOnboardingInstructions =>
      'Vui lòng hoàn tất quy trình đăng ký Stripe trong trình duyệt của bạn. Trang này sẽ tự động cập nhật sau khi hoàn tất.';

  @override
  String get failedTryAgain => 'Thất bại? Thử lại';

  @override
  String get illDoItLater => 'Tôi sẽ làm sau';

  @override
  String get successfullyConnected => 'Kết nối thành công!';

  @override
  String get stripeReadyForPayments =>
      'Tài khoản Stripe của bạn đã sẵn sàng nhận thanh toán. Bạn có thể bắt đầu kiếm tiền từ việc bán ứng dụng ngay bây giờ.';

  @override
  String get updateStripeDetails => 'Cập nhật chi tiết Stripe';

  @override
  String get errorUpdatingStripeDetails => 'Lỗi cập nhật chi tiết Stripe! Vui lòng thử lại sau.';

  @override
  String get updatePayPal => 'Cập nhật PayPal';

  @override
  String get setUpPayPal => 'Thiết lập PayPal';

  @override
  String get updatePayPalAccountDetails => 'Cập nhật chi tiết tài khoản PayPal của bạn';

  @override
  String get connectPayPalToReceivePayments =>
      'Kết nối tài khoản PayPal của bạn để bắt đầu nhận thanh toán cho ứng dụng của bạn';

  @override
  String get paypalEmail => 'Email PayPal';

  @override
  String get paypalMeLink => 'Liên kết PayPal.me';

  @override
  String get stripeRecommendation =>
      'Nếu Stripe có sẵn tại quốc gia của bạn, chúng tôi khuyên bạn nên sử dụng để thanh toán nhanh hơn và dễ dàng hơn.';

  @override
  String get updatePayPalDetails => 'Cập nhật chi tiết PayPal';

  @override
  String get savePayPalDetails => 'Lưu chi tiết PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'Vui lòng nhập email PayPal của bạn';

  @override
  String get pleaseEnterPayPalMeLink => 'Vui lòng nhập liên kết PayPal.me của bạn';

  @override
  String get doNotIncludeHttpInLink => 'Không bao gồm http hoặc https hoặc www trong liên kết';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Vui lòng nhập liên kết PayPal.me hợp lệ';

  @override
  String get pleaseEnterValidEmail => 'Vui lòng nhập địa chỉ email hợp lệ';

  @override
  String get syncingYourRecordings => 'Đang đồng bộ bản ghi của bạn';

  @override
  String get syncYourRecordings => 'Đồng bộ bản ghi của bạn';

  @override
  String get syncNow => 'Đồng bộ ngay';

  @override
  String get error => 'Lỗi';

  @override
  String get speechSamples => 'Mẫu giọng nói';

  @override
  String additionalSampleIndex(String index) {
    return 'Mẫu bổ sung $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Thời lượng: $seconds giây';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Đã xóa mẫu giọng nói bổ sung';

  @override
  String get consentDataMessage =>
      'Bằng cách tiếp tục, các cuộc trò chuyện, bản ghi âm và thông tin cá nhân của bạn sẽ được lưu trữ an toàn trên máy chủ của chúng tôi. Bản ghi âm và bản phiên âm của bạn được xử lý bởi các dịch vụ AI bên thứ ba (bao gồm Deepgram cho phiên âm và OpenAI cho phân tích) để cung cấp cho bạn thông tin chi tiết được hỗ trợ bởi AI và kích hoạt tất cả các tính năng ứng dụng.';

  @override
  String get tasksEmptyStateMessage => 'Bắt đầu cuộc trò chuyện để tạo nhiệm vụ.';

  @override
  String get clearChatAction => 'Xóa cuộc trò chuyện';

  @override
  String get enableApps => 'Kích hoạt ứng dụng';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'xem thêm ↓';

  @override
  String get showLess => 'thu gọn ↑';

  @override
  String get loadingYourRecording => 'Đang tải bản ghi của bạn…';

  @override
  String get photoDiscardedMessage => 'Ảnh này đã bị loại bỏ vì không quan trọng.';

  @override
  String get analyzing => 'Đang phân tích…';

  @override
  String get searchCountries => 'Tìm kiếm quốc gia...';

  @override
  String get checkingAppleWatch => 'Đang kiểm tra Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Cài đặt Omi trên\nApple Watch của bạn';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Để sử dụng Apple Watch với Omi, bạn cần cài đặt ứng dụng Omi trên đồng hồ trước.';

  @override
  String get openOmiOnAppleWatch => 'Mở Omi trên\nApple Watch của bạn';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Ứng dụng Omi đã được cài đặt trên Apple Watch của bạn. Mở ứng dụng và nhấn Bắt đầu.';

  @override
  String get openWatchApp => 'Mở ứng dụng Watch';

  @override
  String get iveInstalledAndOpenedTheApp => 'Tôi đã cài đặt và mở ứng dụng';

  @override
  String get unableToOpenWatchApp =>
      'Mở ứng dụng Watch trên iPhone của bạn. Tìm Omi trong phần Ứng dụng khả dụng rồi nhấn Cài đặt.';

  @override
  String get appleWatchConnectedSuccessfully => 'Kết nối Apple Watch thành công!';

  @override
  String get appleWatchNotReachable =>
      'Chúng tôi không thể kết nối với Apple Watch của bạn. Hãy mở Omi trên đồng hồ và thử lại.';

  @override
  String errorCheckingConnection(String error) {
    return 'Lỗi kiểm tra kết nối: $error';
  }

  @override
  String get muted => 'Đã tắt tiếng';

  @override
  String get processNow => 'Xử lý ngay';

  @override
  String get finishedConversation => 'Kết thúc cuộc trò chuyện?';

  @override
  String get stopRecordingConfirmation => 'Dừng ghi âm và tóm tắt cuộc trò chuyện ngay bây giờ?';

  @override
  String get conversationEndsManually => 'Cuộc trò chuyện sẽ chỉ kết thúc thủ công.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Cuộc trò chuyện được tóm tắt sau $minutes phút$suffix im lặng.';
  }

  @override
  String get dontAskAgain => 'Không hỏi lại';

  @override
  String get waitingForTranscriptOrPhotos => 'Đang chờ bản ghi hoặc ảnh…';

  @override
  String get noSummaryYet => 'Chưa có tóm tắt';

  @override
  String hints(String text) {
    return 'Gợi ý: $text';
  }

  @override
  String get testConversationPrompt => 'Kiểm tra lời nhắc cuộc trò chuyện';

  @override
  String get prompt => 'Lời nhắc';

  @override
  String get result => 'Kết quả:';

  @override
  String get compareTranscripts => 'So sánh bản ghi';

  @override
  String get notHelpful => 'Không hữu ích';

  @override
  String get exportTasksWithOneTap => 'Xuất tác vụ chỉ với một chạm!';

  @override
  String get inProgress => 'Đang xử lý';

  @override
  String get photos => 'Ảnh';

  @override
  String get rawData => 'Dữ liệu thô';

  @override
  String get content => 'Nội dung';

  @override
  String get noSummary => 'Không có tóm tắt';

  @override
  String get updateOmiFirmware => 'Cập nhật phần mềm Omi';

  @override
  String get anErrorOccurredTryAgain => 'Đã xảy ra lỗi. Vui lòng thử lại.';

  @override
  String get welcomeBackSimple => 'Chào mừng trở lại';

  @override
  String get addVocabularyDescription => 'Thêm các từ mà Omi nên nhận dạng trong khi phiên âm.';

  @override
  String get enterWordsCommaSeparated => 'Nhập các từ (phân cách bằng dấu phẩy)';

  @override
  String get whenToReceiveDailySummary => 'Khi nào nhận bản tóm tắt hàng ngày';

  @override
  String get checkingNextSevenDays => 'Kiểm tra 7 ngày tới';

  @override
  String failedToDeleteError(String error) {
    return 'Xóa thất bại: $error';
  }

  @override
  String get developerApiKeys => 'Khóa API nhà phát triển';

  @override
  String get noApiKeysCreateOne => 'Không có khóa API. Tạo một khóa để bắt đầu.';

  @override
  String get commandRequired => 'Cần ⌘';

  @override
  String get spaceKey => 'Space';

  @override
  String loadMoreRemaining(String count) {
    return 'Tải thêm (còn $count)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Top $percentile% người dùng';
  }

  @override
  String get wrappedMinutes => 'phút';

  @override
  String get wrappedConversations => 'cuộc trò chuyện';

  @override
  String get wrappedDaysActive => 'ngày hoạt động';

  @override
  String get wrappedYouTalkedAbout => 'Bạn đã nói về';

  @override
  String get wrappedActionItems => 'Nhiệm vụ';

  @override
  String get wrappedTasksCreated => 'nhiệm vụ đã tạo';

  @override
  String get wrappedCompleted => 'hoàn thành';

  @override
  String wrappedCompletionRate(String rate) {
    return 'Tỉ lệ hoàn thành $rate%';
  }

  @override
  String get wrappedYourTopDays => 'Những ngày tuyệt nhất';

  @override
  String get wrappedBestMoments => 'Khoảnh khắc đẹp nhất';

  @override
  String get wrappedMyBuddies => 'Bạn bè của tôi';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Không thể ngừng nói về';

  @override
  String get wrappedShow => 'CHƯƠNG TRÌNH';

  @override
  String get wrappedMovie => 'PHIM';

  @override
  String get wrappedBook => 'SÁCH';

  @override
  String get wrappedCelebrity => 'NGƯỜI NỔI TIẾNG';

  @override
  String get wrappedFood => 'ĐỒ ĂN';

  @override
  String get wrappedMovieRecs => 'Gợi ý phim cho bạn bè';

  @override
  String get wrappedBiggest => 'Lớn nhất';

  @override
  String get wrappedStruggle => 'Thử thách';

  @override
  String get wrappedButYouPushedThrough => 'Nhưng bạn đã vượt qua 💪';

  @override
  String get wrappedWin => 'Chiến thắng';

  @override
  String get wrappedYouDidIt => 'Bạn đã làm được! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 cụm từ';

  @override
  String get wrappedMins => 'phút';

  @override
  String get wrappedConvos => 'trò chuyện';

  @override
  String get wrappedDays => 'ngày';

  @override
  String get wrappedMyBuddiesLabel => 'BẠN BÈ CỦA TÔI';

  @override
  String get wrappedObsessionsLabel => 'ÁM ẢNH';

  @override
  String get wrappedStruggleLabel => 'THỬ THÁCH';

  @override
  String get wrappedWinLabel => 'CHIẾN THẮNG';

  @override
  String get wrappedTopPhrasesLabel => 'TOP CỤM TỪ';

  @override
  String get wrappedLetsHitRewind => 'Hãy tua lại năm';

  @override
  String get wrappedGenerateMyWrapped => 'Tạo Wrapped của tôi';

  @override
  String get wrappedProcessingDefault => 'Đang xử lý…';

  @override
  String get wrappedCreatingYourStory => 'Đang tạo\ncâu chuyện 2025 của bạn…';

  @override
  String get wrappedSomethingWentWrong => 'Đã xảy ra\nlỗi';

  @override
  String get wrappedAnErrorOccurred => 'Đã xảy ra lỗi';

  @override
  String get wrappedTryAgain => 'Thử lại';

  @override
  String get wrappedNoDataAvailable => 'Không có dữ liệu';

  @override
  String get wrappedOmiLifeRecap => 'Tóm tắt cuộc sống Omi';

  @override
  String get wrappedSwipeUpToBegin => 'Vuốt lên để bắt đầu';

  @override
  String get wrappedShareText => 'Năm 2025 của tôi, được Omi ghi nhớ ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Chia sẻ thất bại. Vui lòng thử lại.';

  @override
  String get wrappedFailedToStartGeneration => 'Không thể bắt đầu tạo. Vui lòng thử lại.';

  @override
  String get wrappedStarting => 'Đang bắt đầu…';

  @override
  String get wrappedShare => 'Chia sẻ';

  @override
  String get wrappedShareYourWrapped => 'Chia sẻ Wrapped của bạn';

  @override
  String get wrappedMy2025 => 'Năm 2025 của tôi';

  @override
  String get wrappedRememberedByOmi => 'được Omi ghi nhớ';

  @override
  String get wrappedMostFunDay => 'Vui nhất';

  @override
  String get wrappedMostProductiveDay => 'Năng suất nhất';

  @override
  String get wrappedMostIntenseDay => 'Căng thẳng nhất';

  @override
  String get wrappedFunniestMoment => 'Hài hước nhất';

  @override
  String get wrappedMostCringeMoment => 'Xấu hổ nhất';

  @override
  String get wrappedMinutesLabel => 'phút';

  @override
  String get wrappedConversationsLabel => 'cuộc trò chuyện';

  @override
  String get wrappedDaysActiveLabel => 'ngày hoạt động';

  @override
  String get wrappedTasksGenerated => 'nhiệm vụ được tạo';

  @override
  String get wrappedTasksCompleted => 'nhiệm vụ hoàn thành';

  @override
  String get wrappedTopFivePhrases => 'Top 5 cụm từ';

  @override
  String get wrappedAGreatDay => 'Một ngày tuyệt vời';

  @override
  String get wrappedGettingItDone => 'Hoàn thành công việc';

  @override
  String get wrappedAChallenge => 'Một thách thức';

  @override
  String get wrappedAHilariousMoment => 'Một khoảnh khắc vui';

  @override
  String get wrappedThatAwkwardMoment => 'Khoảnh khắc ngượng ngùng';

  @override
  String get wrappedYouHadFunnyMoments => 'Bạn đã có những khoảnh khắc vui năm nay!';

  @override
  String get wrappedWeveAllBeenThere => 'Ai cũng đã trải qua!';

  @override
  String get wrappedFriend => 'Bạn bè';

  @override
  String get wrappedYourBuddy => 'Bạn của bạn!';

  @override
  String get wrappedNotMentioned => 'Không được nhắc đến';

  @override
  String get wrappedTheHardPart => 'Phần khó khăn';

  @override
  String get wrappedPersonalGrowth => 'Phát triển cá nhân';

  @override
  String get wrappedFunDay => 'Vui';

  @override
  String get wrappedProductiveDay => 'Năng suất';

  @override
  String get wrappedIntenseDay => 'Căng thẳng';

  @override
  String get wrappedFunnyMomentTitle => 'Khoảnh khắc vui';

  @override
  String get wrappedCringeMomentTitle => 'Khoảnh khắc ngượng';

  @override
  String get wrappedYouTalkedAboutBadge => 'Bạn đã nói về';

  @override
  String get wrappedCompletedLabel => 'Hoàn thành';

  @override
  String get wrappedMyBuddiesCard => 'Bạn bè của tôi';

  @override
  String get wrappedBuddiesLabel => 'BẠN BÈ';

  @override
  String get wrappedObsessionsLabelUpper => 'ĐAM MÊ';

  @override
  String get wrappedStruggleLabelUpper => 'KHÓ KHĂN';

  @override
  String get wrappedWinLabelUpper => 'CHIẾN THẮNG';

  @override
  String get wrappedTopPhrasesLabelUpper => 'CỤM TỪ HAY';

  @override
  String get wrappedYourHeader => 'Những ngày';

  @override
  String get wrappedTopDaysHeader => 'tuyệt nhất';

  @override
  String get wrappedYourTopDaysBadge => 'Những ngày tuyệt nhất';

  @override
  String get wrappedBestHeader => 'Tốt nhất';

  @override
  String get wrappedMomentsHeader => 'Khoảnh khắc';

  @override
  String get wrappedBestMomentsBadge => 'Khoảnh khắc tuyệt nhất';

  @override
  String get wrappedBiggestHeader => 'Lớn nhất';

  @override
  String get wrappedStruggleHeader => 'Khó khăn';

  @override
  String get wrappedWinHeader => 'Chiến thắng';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Nhưng bạn đã vượt qua 💪';

  @override
  String get wrappedYouDidItEmoji => 'Bạn đã làm được! 🎉';

  @override
  String get wrappedHours => 'giờ';

  @override
  String get wrappedActions => 'hành động';

  @override
  String get multipleSpeakersDetected => 'Phát hiện nhiều người nói';

  @override
  String get multipleSpeakersDescription =>
      'Có vẻ như có nhiều người nói trong bản ghi. Hãy đảm bảo bạn đang ở nơi yên tĩnh và thử lại.';

  @override
  String get invalidRecordingDetected => 'Phát hiện bản ghi không hợp lệ';

  @override
  String get notEnoughSpeechDescription => 'Không phát hiện đủ giọng nói. Vui lòng nói nhiều hơn và thử lại.';

  @override
  String get speechDurationDescription => 'Hãy đảm bảo bạn nói ít nhất 5 giây và không quá 90 giây.';

  @override
  String get connectionLostDescription =>
      'Kết nối bị gián đoạn. Vui lòng kiểm tra kết nối internet của bạn và thử lại.';

  @override
  String get howToTakeGoodSample => 'Làm thế nào để lấy mẫu tốt?';

  @override
  String get goodSampleInstructions =>
      '1. Đảm bảo bạn đang ở nơi yên tĩnh.\n2. Nói rõ ràng và tự nhiên.\n3. Đảm bảo thiết bị của bạn ở vị trí tự nhiên trên cổ.\n\nSau khi tạo, bạn luôn có thể cải thiện hoặc làm lại.';

  @override
  String get noDeviceConnectedUseMic => 'Không có thiết bị kết nối. Sẽ sử dụng micro điện thoại.';

  @override
  String get doItAgain => 'Làm lại';

  @override
  String get listenToSpeechProfile => 'Nghe hồ sơ giọng nói của tôi ➡️';

  @override
  String get recognizingOthers => 'Nhận dạng người khác 👀';

  @override
  String get keepGoingGreat => 'Tiếp tục đi, bạn đang làm rất tốt';

  @override
  String get somethingWentWrongTryAgain => 'Đã xảy ra lỗi! Vui lòng thử lại sau.';

  @override
  String get uploadingVoiceProfile => 'Đang tải lên hồ sơ giọng nói của bạn….';

  @override
  String get memorizingYourVoice => 'Đang ghi nhớ giọng nói của bạn…';

  @override
  String get personalizingExperience => 'Đang cá nhân hóa trải nghiệm của bạn…';

  @override
  String get keepSpeakingUntil100 => 'Tiếp tục nói cho đến khi đạt 100%.';

  @override
  String get greatJobAlmostThere => 'Tuyệt vời, bạn sắp hoàn thành rồi';

  @override
  String get soCloseJustLittleMore => 'Gần lắm rồi, thêm một chút nữa';

  @override
  String get notificationFrequency => 'Tần suất thông báo';

  @override
  String get controlNotificationFrequency => 'Kiểm soát tần suất Omi gửi thông báo chủ động cho bạn.';

  @override
  String get yourScore => 'Điểm của bạn';

  @override
  String get dailyScoreBreakdown => 'Chi tiết điểm hàng ngày';

  @override
  String get todaysScore => 'Điểm hôm nay';

  @override
  String get tasksCompleted => 'Nhiệm vụ hoàn thành';

  @override
  String get completionRate => 'Tỷ lệ hoàn thành';

  @override
  String get howItWorks => 'Cách hoạt động';

  @override
  String get dailyScoreExplanation =>
      'Điểm hàng ngày dựa trên việc hoàn thành nhiệm vụ. Hoàn thành nhiệm vụ để cải thiện điểm!';

  @override
  String get notificationFrequencyDescription => 'Kiểm soát tần suất Omi gửi thông báo và nhắc nhở chủ động cho bạn.';

  @override
  String get sliderOff => 'Tắt';

  @override
  String get sliderMax => 'Tối đa';

  @override
  String summaryGeneratedFor(String date) {
    return 'Đã tạo tóm tắt cho $date';
  }

  @override
  String get failedToGenerateSummary => 'Không thể tạo tóm tắt. Hãy đảm bảo bạn có cuộc trò chuyện cho ngày đó.';

  @override
  String get recap => 'Tổng kết';

  @override
  String deleteQuoted(String name) {
    return 'Xóa \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Di chuyển $count cuộc trò chuyện đến:';
  }

  @override
  String get noFolder => 'Không có thư mục';

  @override
  String get removeFromAllFolders => 'Xóa khỏi tất cả thư mục';

  @override
  String get searchAppsPlaceholder => 'Tìm kiếm 1500+ ứng dụng';

  @override
  String get filters => 'Bộ lọc';

  @override
  String get frequencyOff => 'Tắt';

  @override
  String get frequencyMinimal => 'Tối thiểu';

  @override
  String get frequencyLow => 'Thấp';

  @override
  String get frequencyBalanced => 'Cân bằng';

  @override
  String get frequencyHigh => 'Cao';

  @override
  String get frequencyMaximum => 'Tối đa';

  @override
  String get frequencyDescOff => 'Không có thông báo chủ động';

  @override
  String get frequencyDescMinimal => 'Chỉ những việc khẩn cấp, khoảng 1–3 mỗi ngày';

  @override
  String get frequencyDescLow => 'Chỉ những việc quan trọng, khoảng 3–5 mỗi ngày';

  @override
  String get frequencyDescBalanced => 'Gợi ý hữu ích, khoảng 5–8 mỗi ngày';

  @override
  String get frequencyDescHigh => 'Nhiều gợi ý hơn, khoảng 6–9 mỗi ngày';

  @override
  String get frequencyDescMaximum => 'Mọi kết nối hữu ích, tối đa 9 mỗi ngày';

  @override
  String get clearChatQuestion => 'Xóa cuộc trò chuyện?';

  @override
  String get syncingMessages => 'Đang đồng bộ tin nhắn với máy chủ…';

  @override
  String get chatAppsTitle => 'Ứng dụng chat';

  @override
  String get selectApp => 'Chọn ứng dụng';

  @override
  String get noChatAppsEnabled => 'Không có ứng dụng chat nào được bật.\nNhấn \"Bật ứng dụng\" để thêm.';

  @override
  String get disable => 'Vô hiệu hóa';

  @override
  String get photoLibrary => 'Thư viện ảnh';

  @override
  String get chooseFile => 'Chọn tệp';

  @override
  String get connectAiAssistantsToYourData => 'Kết nối trợ lý AI với dữ liệu của bạn';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Theo dõi mục tiêu cá nhân trên trang chủ';

  @override
  String get deleteRecording => 'Xóa Bản ghi';

  @override
  String get thisCannotBeUndone => 'Hành động này không thể hoàn tác.';

  @override
  String get sdCard => 'Thẻ SD';

  @override
  String get fromSd => 'Từ SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Đang đồng bộ';

  @override
  String get failedStatus => 'Thất bại';

  @override
  String etaLabel(String time) {
    return 'Thời gian còn lại: $time';
  }

  @override
  String get phone => 'Điện thoại';

  @override
  String get cancelSync => 'Hủy Đồng bộ';

  @override
  String get cancelSyncMessage => 'Dữ liệu đã tải xuống sẽ được lưu. Bạn có thể tiếp tục sau.';

  @override
  String get syncCancelled => 'Đã hủy đồng bộ';

  @override
  String get deleteProcessedFiles => 'Xóa Tệp Đã Xử lý';

  @override
  String get processedFilesDeleted => 'Đã xóa tệp đã xử lý';

  @override
  String get deviceNotResponding => 'Thiết bị không phản hồi. Vui lòng thử lại.';

  @override
  String get sdCardProcessing => 'Đang Xử lý Thẻ SD';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Đang xử lý $count bản ghi. Các tệp sẽ được xóa khỏi thẻ SD sau đó.';
  }

  @override
  String get process => 'Xử lý';

  @override
  String get processingFailed => 'Xử lý Thất bại';

  @override
  String get downloadingFromSdCard => 'Đang tải xuống từ Thẻ SD';

  @override
  String conversationsCreated(int count) {
    return 'Đã tạo $count cuộc trò chuyện';
  }

  @override
  String get internetRequired => 'Cần có kết nối internet';

  @override
  String get processAudio => 'Xử lý Âm thanh';

  @override
  String get start => 'Bắt đầu';

  @override
  String get noRecordings => 'Không có Bản ghi';

  @override
  String get audioFromOmiWillAppearHere => 'Âm thanh từ thiết bị Omi của bạn sẽ xuất hiện ở đây';

  @override
  String get deleteProcessed => 'Xóa Đã Xử lý';

  @override
  String get tryDifferentFilter => 'Thử bộ lọc khác';

  @override
  String get recordings => 'Bản ghi';

  @override
  String get enableRemindersAccess => 'Vui lòng bật quyền truy cập Nhắc nhở trong Cài đặt để sử dụng Nhắc nhở Apple';

  @override
  String todayAtTime(String time) {
    return 'Hôm nay lúc $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Hôm qua lúc $time';
  }

  @override
  String get lessThanAMinute => 'Ít hơn một phút';

  @override
  String estimatedMinutes(int count) {
    return '~$count phút';
  }

  @override
  String estimatedHours(int count) {
    return '~$count giờ';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Ước tính: còn $time';
  }

  @override
  String get summarizingConversation => 'Đang tóm tắt cuộc trò chuyện…\nĐiều này có thể mất vài giây';

  @override
  String get resummarizingConversation => 'Đang tóm tắt lại cuộc trò chuyện…\nĐiều này có thể mất vài giây';

  @override
  String get nothingInterestingRetry => 'Không tìm thấy gì thú vị,\nbạn có muốn thử lại không?';

  @override
  String get noSummaryForConversation => 'Không có tóm tắt\ncho cuộc trò chuyện này.';

  @override
  String get unknownLocation => 'Vị trí không xác định';

  @override
  String get couldNotLoadMap => 'Không thể tải bản đồ';

  @override
  String get triggerConversationIntegration => 'Kích hoạt tích hợp tạo cuộc trò chuyện';

  @override
  String get webhookUrlNotSet => 'URL Webhook chưa được đặt';

  @override
  String get setWebhookUrlInSettings =>
      'Vui lòng đặt URL webhook trong cài đặt nhà phát triển để sử dụng tính năng này.';

  @override
  String get sendWebUrl => 'Gửi URL web';

  @override
  String get sendTranscript => 'Gửi bản ghi';

  @override
  String get sendSummary => 'Gửi tóm tắt';

  @override
  String get debugModeDetected => 'Đã phát hiện chế độ gỡ lỗi';

  @override
  String get performanceReduced => 'Hiệu suất có thể bị giảm';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Tự động đóng sau $seconds giây';
  }

  @override
  String get modelRequired => 'Yêu cầu mô hình';

  @override
  String get downloadWhisperModel => 'Tải xuống mô hình whisper để sử dụng phiên âm trên thiết bị';

  @override
  String get deviceNotCompatible => 'Thiết bị của bạn không tương thích với phiên âm trên thiết bị';

  @override
  String get deviceRequirements => 'Yêu cầu Thiết bị';

  @override
  String get willLikelyCrash => 'Kích hoạt điều này có thể khiến ứng dụng bị treo hoặc đóng băng.';

  @override
  String get transcriptionSlowerLessAccurate => 'Phiên âm sẽ chậm hơn đáng kể và kém chính xác hơn.';

  @override
  String get proceedAnyway => 'Vẫn tiếp tục';

  @override
  String get olderDeviceDetected => 'Phát hiện thiết bị cũ';

  @override
  String get onDeviceSlower => 'Xử lý trên thiết bị (chậm hơn)';

  @override
  String get batteryUsageHigher => 'Mức sử dụng pin sẽ cao hơn phiên âm đám mây.';

  @override
  String get considerOmiCloud => 'Cân nhắc sử dụng Omi Cloud để có hiệu suất tốt hơn.';

  @override
  String get highResourceUsage => 'Sử dụng tài nguyên cao';

  @override
  String get onDeviceIntensive => 'Xử lý chuyên sâu trên thiết bị';

  @override
  String get batteryDrainIncrease => 'Tăng tiêu hao pin';

  @override
  String get deviceMayWarmUp => 'Thiết bị có thể nóng lên khi sử dụng lâu.';

  @override
  String get speedAccuracyLower => 'Tốc độ và độ chính xác có thể thấp hơn so với các mô hình đám mây.';

  @override
  String get cloudProvider => 'Nhà cung cấp đám mây';

  @override
  String get viewUsage => 'Xem mức sử dụng';

  @override
  String get localProcessingInfo => 'Thông tin xử lý cục bộ';

  @override
  String get model => 'Mô hình';

  @override
  String get performanceWarning => 'Cảnh báo hiệu suất';

  @override
  String get largeModelWarning => 'Cảnh báo mô hình lớn';

  @override
  String get usingNativeIosSpeech => 'Sử dụng Nhận dạng giọng nói iOS gốc';

  @override
  String get noModelDownloadRequired => 'Không cần tải mô hình';

  @override
  String get modelReady => 'Mô hình sẵn sàng';

  @override
  String get redownload => 'Tải lại';

  @override
  String get doNotCloseApp => 'Vui lòng không đóng ứng dụng.';

  @override
  String get downloading => 'Đang tải xuống…';

  @override
  String get downloadModel => 'Tải xuống mô hình';

  @override
  String estimatedSize(String size) {
    return 'Kích thước ước tính: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Dung lượng khả dụng: $space';
  }

  @override
  String get notEnoughSpace => 'Cảnh báo: Không đủ dung lượng!';

  @override
  String get download => 'Tải xuống';

  @override
  String downloadError(String error) {
    return 'Lỗi tải xuống: $error';
  }

  @override
  String get cancelled => 'Đã hủy';

  @override
  String get deviceNotCompatibleTitle => 'Thiết bị không tương thích';

  @override
  String get deviceNotMeetRequirements => 'Thiết bị của bạn không đáp ứng yêu cầu cho phiên âm trên thiết bị.';

  @override
  String get transcriptionSlowerOnDevice => 'Phiên âm trên thiết bị có thể chậm hơn trên thiết bị này.';

  @override
  String get computationallyIntensive => 'Phiên âm trên thiết bị đòi hỏi nhiều tính toán.';

  @override
  String get batteryDrainSignificantly => 'Tiêu hao pin sẽ tăng đáng kể.';

  @override
  String get audioProcessedLocally =>
      'Âm thanh được xử lý cục bộ. Hoạt động ngoại tuyến, riêng tư hơn, nhưng sử dụng nhiều pin hơn.';

  @override
  String get languageLabel => 'Ngôn ngữ';

  @override
  String get modelLabel => 'Mô hình';

  @override
  String get modelTooLargeWarning =>
      'Mô hình này lớn và có thể khiến ứng dụng bị treo hoặc chạy rất chậm trên thiết bị di động.\n\nKhuyến nghị sử dụng small hoặc base.';

  @override
  String get nativeEngineNoDownload =>
      'Công cụ giọng nói gốc của thiết bị sẽ được sử dụng. Không cần tải xuống mô hình.';

  @override
  String modelReadyWithName(String model) {
    return 'Mô hình sẵn sàng ($model)';
  }

  @override
  String get reDownload => 'Tải xuống lại';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Đang tải xuống $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Đang chuẩn bị $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Lỗi tải xuống: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Kích thước ước tính: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Dung lượng có sẵn: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Phiên âm trực tiếp của Omi được tạo cho các cuộc trò chuyện thời gian thực và ghi rõ ai nói gì.';

  @override
  String get reset => 'Đặt lại';

  @override
  String get useTemplateFrom => 'Sử dụng mẫu từ';

  @override
  String get selectProviderTemplate => 'Chọn mẫu nhà cung cấp…';

  @override
  String get quicklyPopulateResponse => 'Điền nhanh với định dạng phản hồi nhà cung cấp đã biết';

  @override
  String get quicklyPopulateRequest => 'Điền nhanh với định dạng yêu cầu nhà cung cấp đã biết';

  @override
  String get invalidJsonError => 'JSON không hợp lệ';

  @override
  String downloadModelWithName(String model) {
    return 'Tải xuống mô hình ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Mô hình: $model';
  }

  @override
  String get device => 'Thiết bị';

  @override
  String get chatAssistantsTitle => 'Trợ lý trò chuyện';

  @override
  String get permissionReadConversations => 'Đọc cuộc hội thoại';

  @override
  String get permissionReadMemories => 'Đọc ký ức';

  @override
  String get permissionReadTasks => 'Đọc nhiệm vụ';

  @override
  String get permissionCreateConversations => 'Tạo cuộc hội thoại';

  @override
  String get permissionCreateMemories => 'Tạo ký ức';

  @override
  String get permissionTypeAccess => 'Truy cập';

  @override
  String get permissionTypeCreate => 'Tạo';

  @override
  String get permissionTypeTrigger => 'Kích hoạt';

  @override
  String get permissionDescReadConversations => 'Ứng dụng này có thể truy cập các cuộc hội thoại của bạn.';

  @override
  String get permissionDescReadMemories => 'Ứng dụng này có thể truy cập ký ức của bạn.';

  @override
  String get permissionDescReadTasks => 'Ứng dụng này có thể truy cập nhiệm vụ của bạn.';

  @override
  String get permissionDescCreateConversations => 'Ứng dụng này có thể tạo cuộc hội thoại mới.';

  @override
  String get permissionDescCreateMemories => 'Ứng dụng này có thể tạo ký ức mới.';

  @override
  String get realtimeListening => 'Nghe theo thời gian thực';

  @override
  String get setupCompleted => 'Hoàn thành';

  @override
  String get pleaseSelectRating => 'Vui lòng chọn đánh giá';

  @override
  String get writeReviewOptional => 'Viết đánh giá (tùy chọn)';

  @override
  String get setupQuestionsIntro => 'Giúp chúng tôi cải thiện Omi bằng cách trả lời vài câu hỏi.  🫶 💜';

  @override
  String get setupQuestionProfession => '1. Bạn làm nghề gì?';

  @override
  String get setupQuestionUsage => '2. Bạn dự định sử dụng Omi ở đâu?';

  @override
  String get setupQuestionAge => '3. Độ tuổi của bạn?';

  @override
  String get setupAnswerAllQuestions => 'Bạn chưa trả lời hết các câu hỏi! 🥺';

  @override
  String get setupSkipHelp => 'Bỏ qua, tôi không muốn giúp :C';

  @override
  String get professionEntrepreneur => 'Doanh nhân';

  @override
  String get professionSoftwareEngineer => 'Kỹ sư Phần mềm';

  @override
  String get professionProductManager => 'Quản lý Sản phẩm';

  @override
  String get professionExecutive => 'Giám đốc';

  @override
  String get professionSales => 'Bán hàng';

  @override
  String get professionStudent => 'Sinh viên';

  @override
  String get usageAtWork => 'Tại nơi làm việc';

  @override
  String get usageIrlEvents => 'Sự kiện Thực tế';

  @override
  String get usageOnline => 'Trực tuyến';

  @override
  String get usageSocialSettings => 'Trong Môi trường Xã hội';

  @override
  String get usageEverywhere => 'Mọi nơi';

  @override
  String get customBackendUrlTitle => 'URL máy chủ tùy chỉnh';

  @override
  String get backendUrlLabel => 'URL máy chủ';

  @override
  String get saveUrlButton => 'Lưu URL';

  @override
  String get enterBackendUrlError => 'Vui lòng nhập URL máy chủ';

  @override
  String get urlMustEndWithSlashError => 'URL phải kết thúc bằng \"/\"';

  @override
  String get invalidUrlError => 'Vui lòng nhập URL hợp lệ';

  @override
  String get backendUrlSavedSuccess => 'URL máy chủ đã được lưu!';

  @override
  String get signInTitle => 'Đăng nhập';

  @override
  String get signInButton => 'Đăng nhập';

  @override
  String get enterEmailError => 'Vui lòng nhập email của bạn';

  @override
  String get invalidEmailError => 'Vui lòng nhập email hợp lệ';

  @override
  String get enterPasswordError => 'Vui lòng nhập mật khẩu của bạn';

  @override
  String get passwordMinLengthError => 'Mật khẩu phải có ít nhất 8 ký tự';

  @override
  String get signInSuccess => 'Đăng nhập thành công!';

  @override
  String get alreadyHaveAccountLogin => 'Đã có tài khoản? Đăng nhập';

  @override
  String get emailLabel => 'Email';

  @override
  String get passwordLabel => 'Mật khẩu';

  @override
  String get createAccountTitle => 'Tạo tài khoản';

  @override
  String get nameLabel => 'Tên';

  @override
  String get repeatPasswordLabel => 'Nhập lại mật khẩu';

  @override
  String get signUpButton => 'Đăng ký';

  @override
  String get enterNameError => 'Vui lòng nhập tên của bạn';

  @override
  String get passwordsDoNotMatch => 'Mật khẩu không khớp';

  @override
  String get signUpSuccess => 'Đăng ký thành công!';

  @override
  String get loadingKnowledgeGraph => 'Đang tải Biểu đồ Tri thức…';

  @override
  String get noKnowledgeGraphYet => 'Chưa có biểu đồ tri thức';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Đang xây dựng biểu đồ tri thức từ ký ức…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Biểu đồ tri thức của bạn sẽ được xây dựng tự động khi bạn tạo ký ức mới.';

  @override
  String get buildGraphButton => 'Xây dựng biểu đồ';

  @override
  String get checkOutMyMemoryGraph => 'Xem biểu đồ ký ức của tôi!';

  @override
  String get getButton => 'Tải';

  @override
  String openingApp(String appName) {
    return 'Đang mở $appName…';
  }

  @override
  String get writeSomething => 'Viết gì đó';

  @override
  String get submitReply => 'Gửi phản hồi';

  @override
  String get editYourReply => 'Sửa phản hồi';

  @override
  String get replyToReview => 'Trả lời đánh giá';

  @override
  String get rateAndReviewThisApp => 'Đánh giá và viết nhận xét ứng dụng này';

  @override
  String get noChangesInReview => 'Không có thay đổi trong đánh giá để cập nhật.';

  @override
  String get cantRateWithoutInternet => 'Không thể đánh giá ứng dụng khi không có kết nối internet.';

  @override
  String get appAnalytics => 'Phân tích ứng dụng';

  @override
  String get learnMoreLink => 'tìm hiểu thêm';

  @override
  String get moneyEarned => 'Tiền kiếm được';

  @override
  String get writeYourReply => 'Viết phản hồi của bạn';

  @override
  String get replySentSuccessfully => 'Đã gửi phản hồi thành công';

  @override
  String failedToSendReply(String error) {
    return 'Không thể gửi phản hồi: $error';
  }

  @override
  String get send => 'Gửi';

  @override
  String starFilter(int count) {
    return '$count sao';
  }

  @override
  String get noReviewsFound => 'Không tìm thấy đánh giá';

  @override
  String get editReply => 'Sửa phản hồi';

  @override
  String get reply => 'Phản hồi';

  @override
  String starFilterLabel(int count) {
    return '$count sao';
  }

  @override
  String get sharePublicLink => 'Chia sẻ Liên kết Công khai';

  @override
  String get connectedKnowledgeData => 'Dữ liệu Kiến thức Đã Kết nối';

  @override
  String get enterName => 'Nhập tên';

  @override
  String get goal => 'MỤC TIÊU';

  @override
  String get tapToTrackThisGoal => 'Nhấn để theo dõi mục tiêu này';

  @override
  String get tapToSetAGoal => 'Nhấn để đặt mục tiêu';

  @override
  String get processedConversations => 'Cuộc trò chuyện đã xử lý';

  @override
  String get updatedConversations => 'Cuộc trò chuyện đã cập nhật';

  @override
  String get newConversations => 'Cuộc trò chuyện mới';

  @override
  String get summaryTemplate => 'Mẫu tóm tắt';

  @override
  String get suggestedTemplates => 'Mẫu được đề xuất';

  @override
  String get otherTemplates => 'Các mẫu khác';

  @override
  String get availableTemplates => 'Mẫu có sẵn';

  @override
  String get getCreative => 'Sáng tạo';

  @override
  String get defaultLabel => 'Mặc định';

  @override
  String get lastUsedLabel => 'Sử dụng gần đây';

  @override
  String get setDefaultApp => 'Đặt ứng dụng mặc định';

  @override
  String setDefaultAppContent(String appName) {
    return 'Đặt $appName làm ứng dụng tóm tắt mặc định của bạn?\n\nỨng dụng này sẽ được tự động sử dụng cho tất cả các bản tóm tắt cuộc trò chuyện trong tương lai.';
  }

  @override
  String get setDefaultButton => 'Đặt mặc định';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName đã được đặt làm ứng dụng tóm tắt mặc định';
  }

  @override
  String get createCustomTemplate => 'Tạo mẫu tùy chỉnh';

  @override
  String get allTemplates => 'Tất cả mẫu';

  @override
  String failedToInstallApp(String appName) {
    return 'Không thể cài đặt $appName. Vui lòng thử lại.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Lỗi khi cài đặt $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Gắn thẻ Người nói $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Đã tồn tại một người có tên này.';

  @override
  String get selectYouFromList => 'Để gắn thẻ chính mình, vui lòng chọn \"Bạn\" từ danh sách.';

  @override
  String get enterPersonsName => 'Nhập Tên Người';

  @override
  String get addPerson => 'Thêm Người';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Gắn thẻ các đoạn khác từ người nói này ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Gắn thẻ các đoạn khác';

  @override
  String get managePeople => 'Quản lý Người';

  @override
  String get shareViaSms => 'Chia sẻ qua SMS';

  @override
  String get selectContactsToShareSummary => 'Chọn liên hệ để chia sẻ tóm tắt cuộc trò chuyện';

  @override
  String get searchContactsHint => 'Tìm kiếm liên hệ';

  @override
  String contactsSelectedCount(int count) {
    return 'Đã chọn $count';
  }

  @override
  String get clearAllSelection => 'Xóa tất cả';

  @override
  String get selectContactsToShare => 'Chọn liên hệ để chia sẻ';

  @override
  String shareWithContactCount(int count) {
    return 'Chia sẻ với $count liên hệ';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Chia sẻ với $count liên hệ';
  }

  @override
  String get contactsPermissionRequired => 'Cần quyền truy cập danh bạ';

  @override
  String get contactsPermissionRequiredForSms => 'Cần quyền truy cập danh bạ để chia sẻ qua SMS';

  @override
  String get grantContactsPermissionForSms => 'Vui lòng cấp quyền truy cập danh bạ để chia sẻ qua SMS';

  @override
  String get noContactsWithPhoneNumbers => 'Không tìm thấy liên hệ có số điện thoại';

  @override
  String get noContactsMatchSearch => 'Không có liên hệ nào phù hợp với tìm kiếm của bạn';

  @override
  String get failedToLoadContacts => 'Không thể tải danh bạ';

  @override
  String get failedToPrepareConversationForSharing =>
      'Không thể chuẩn bị cuộc trò chuyện để chia sẻ. Vui lòng thử lại.';

  @override
  String get couldNotOpenSmsApp => 'Không thể mở ứng dụng SMS. Vui lòng thử lại.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Đây là những gì chúng ta vừa thảo luận: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return 'Đã sao chép $item vào bộ nhớ tạm';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Đang kết nối tới $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Kết nối tới $deviceName';
  }

  @override
  String get recordingDetails => 'Chi tiết Bản ghi';

  @override
  String get storageLocationSdCard => 'Thẻ SD';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Điện thoại';

  @override
  String get storageLocationPhoneMemory => 'Điện thoại (Bộ nhớ)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Lưu trên $deviceName';
  }

  @override
  String get transferring => 'Đang chuyển…';

  @override
  String get transferRequired => 'Cần Chuyển';

  @override
  String get downloadingAudioFromSdCard => 'Đang tải âm thanh từ thẻ SD của thiết bị';

  @override
  String get transferRequiredDescription =>
      'Bản ghi này được lưu trên thẻ SD của thiết bị. Chuyển nó sang điện thoại để phát.';

  @override
  String get cancelTransfer => 'Hủy Chuyển';

  @override
  String get transferToPhone => 'Chuyển sang Điện thoại';

  @override
  String get privateAndSecureOnDevice => 'Đã lưu trên điện thoại này';

  @override
  String get recordingInfo => 'Thông tin Bản ghi';

  @override
  String get transferInProgress => 'Đang chuyển…';

  @override
  String get shareRecording => 'Chia sẻ Bản ghi';

  @override
  String get deleteRecordingConfirmation => 'Hành động này không thể hoàn tác.';

  @override
  String get recordingIdLabel => 'ID Bản ghi';

  @override
  String get dateTimeLabel => 'Ngày & Giờ';

  @override
  String get durationLabel => 'Thời lượng';

  @override
  String get audioFormatLabel => 'Định dạng Âm thanh';

  @override
  String get storageLocationLabel => 'Vị trí Lưu trữ';

  @override
  String get estimatedSizeLabel => 'Kích thước Ước tính';

  @override
  String get deviceModelLabel => 'Mẫu Thiết bị';

  @override
  String get deviceIdLabel => 'ID Thiết bị';

  @override
  String get statusLabel => 'Trạng thái';

  @override
  String get statusProcessed => 'Đã Xử lý';

  @override
  String get statusUnprocessed => 'Chưa Xử lý';

  @override
  String get transferCompleteMessage => 'Chuyển hoàn tất! Bạn có thể phát bản ghi này ngay.';

  @override
  String transferFailedMessage(String error) {
    return 'Chuyển thất bại: $error';
  }

  @override
  String get transferCancelled => 'Đã hủy chuyển';

  @override
  String get bluetoothSyncEnabled => 'Đã bật đồng bộ Bluetooth';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s qua BLE';

  @override
  String get bluetoothMethodDescription =>
      'Sử dụng kết nối Bluetooth Low Energy tiêu chuẩn. Chậm hơn nhưng không ảnh hưởng đến kết nối WiFi của bạn.';

  @override
  String get selected => 'Đã chọn';

  @override
  String get selectOption => 'Chọn';

  @override
  String get lowBatteryAlertTitle => 'Cảnh báo pin yếu';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Pin của bạn còn $level%. Đã đến lúc sạc! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi đã sạc đầy';

  @override
  String get batteryFullyChargedBody => 'Thiết bị Omi của bạn đã sạc đầy. Bạn có thể rút cáp ra!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Thiết bị Omi của bạn đã ngắt kết nối';

  @override
  String get deviceDisconnectedNotificationBody => 'Vui lòng kết nối lại để tiếp tục sử dụng Omi.';

  @override
  String get firmwareUpdateAvailable => 'Có bản cập nhật firmware';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Có bản cập nhật firmware mới ($version) cho thiết bị Omi của bạn. Bạn có muốn cập nhật ngay không?';
  }

  @override
  String get later => 'Để sau';

  @override
  String get appDeletedSuccessfully => 'Đã xóa ứng dụng thành công';

  @override
  String get appDeleteFailed => 'Không thể xóa ứng dụng. Vui lòng thử lại sau.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Đã thay đổi chế độ hiển thị ứng dụng thành công. Có thể mất vài phút để cập nhật.';

  @override
  String get errorActivatingAppIntegration =>
      'Lỗi khi kích hoạt ứng dụng. Nếu đây là ứng dụng tích hợp, hãy đảm bảo rằng việc thiết lập đã hoàn tất.';

  @override
  String get errorUpdatingAppStatus => 'Đã xảy ra lỗi khi cập nhật trạng thái ứng dụng.';

  @override
  String get calculatingETA => 'Đang tính…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Còn khoảng $minutes phút';
  }

  @override
  String get aboutAMinuteRemaining => 'Còn khoảng một phút';

  @override
  String get almostDone => 'Gần xong…';

  @override
  String get omiSays => 'Omi nói';

  @override
  String get analyzingYourData => 'Đang phân tích dữ liệu của bạn…';

  @override
  String migratingToProtection(String level) {
    return 'Đang di chuyển sang bảo vệ $level…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Không có dữ liệu để di chuyển. Đang hoàn tất…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Đang di chuyển $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Tất cả đối tượng đã được di chuyển. Đang hoàn tất…';

  @override
  String get migrationErrorOccurred => 'Đã xảy ra lỗi trong quá trình di chuyển. Vui lòng thử lại.';

  @override
  String get migrationComplete => 'Di chuyển hoàn tất!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Dữ liệu của bạn hiện được bảo vệ với cài đặt $level mới.';
  }

  @override
  String get chatsLowercase => 'cuộc trò chuyện';

  @override
  String get dataLowercase => 'dữ liệu';

  @override
  String get fallNotificationTitle => 'Ối...';

  @override
  String get fallNotificationBody => 'Bạn bị ngã à?';

  @override
  String get importantConversationTitle => 'Cuộc trò chuyện quan trọng';

  @override
  String get importantConversationBody => 'Bạn vừa có một cuộc trò chuyện quan trọng. Nhấn để chia sẻ bản tóm tắt.';

  @override
  String get templateName => 'Tên mẫu';

  @override
  String get templateNameHint => 'vd: Trích xuất nhiệm vụ cuộc họp';

  @override
  String get nameMustBeAtLeast3Characters => 'Tên phải có ít nhất 3 ký tự';

  @override
  String get conversationPromptHint =>
      'VD: Trích xuất các nhiệm vụ, quyết định đã đưa ra và điểm chính từ cuộc hội thoại được cung cấp.';

  @override
  String get pleaseEnterAppPrompt => 'Vui lòng nhập lời nhắc cho ứng dụng của bạn';

  @override
  String get promptMustBeAtLeast10Characters => 'Lời nhắc phải có ít nhất 10 ký tự';

  @override
  String get anyoneCanDiscoverTemplate => 'Bất kỳ ai cũng có thể khám phá mẫu của bạn';

  @override
  String get onlyYouCanUseTemplate => 'Chỉ bạn mới có thể sử dụng mẫu này';

  @override
  String get generatingDescription => 'Đang tạo mô tả…';

  @override
  String get creatingAppIcon => 'Đang tạo biểu tượng ứng dụng…';

  @override
  String get installingApp => 'Đang cài đặt ứng dụng…';

  @override
  String get appCreatedAndInstalled => 'Ứng dụng đã được tạo và cài đặt!';

  @override
  String get appCreatedSuccessfully => 'Ứng dụng đã được tạo thành công!';

  @override
  String get failedToCreateApp => 'Không thể tạo ứng dụng. Vui lòng thử lại.';

  @override
  String get addAppSelectCoreCapability => 'Vui lòng chọn thêm một khả năng cốt lõi cho ứng dụng của bạn';

  @override
  String get addAppSelectPaymentPlan => 'Vui lòng chọn gói thanh toán và nhập giá cho ứng dụng của bạn';

  @override
  String get addAppSelectCapability => 'Vui lòng chọn ít nhất một khả năng cho ứng dụng của bạn';

  @override
  String get addAppSelectLogo => 'Vui lòng chọn logo cho ứng dụng của bạn';

  @override
  String get addAppEnterChatPrompt => 'Vui lòng nhập lời nhắc trò chuyện cho ứng dụng của bạn';

  @override
  String get addAppEnterConversationPrompt => 'Vui lòng nhập lời nhắc hội thoại cho ứng dụng của bạn';

  @override
  String get addAppSelectTriggerEvent => 'Vui lòng chọn sự kiện kích hoạt cho ứng dụng của bạn';

  @override
  String get addAppEnterWebhookUrl => 'Vui lòng nhập URL webhook cho ứng dụng của bạn';

  @override
  String get addAppSelectCategory => 'Vui lòng chọn danh mục cho ứng dụng của bạn';

  @override
  String get addAppFillRequiredFields => 'Vui lòng điền đúng tất cả các trường bắt buộc';

  @override
  String get addAppUpdatedSuccess => 'Cập nhật ứng dụng thành công 🚀';

  @override
  String get addAppUpdateFailed => 'Cập nhật thất bại. Vui lòng thử lại sau';

  @override
  String get addAppSubmittedSuccess => 'Gửi ứng dụng thành công 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Lỗi mở trình chọn tệp: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Lỗi chọn hình ảnh: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Quyền truy cập ảnh bị từ chối. Vui lòng cho phép truy cập ảnh';

  @override
  String get addAppErrorSelectingImageRetry => 'Lỗi chọn hình ảnh. Vui lòng thử lại.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Lỗi chọn hình thu nhỏ: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Lỗi chọn hình thu nhỏ. Vui lòng thử lại.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Không thể chọn các khả năng khác cùng với Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Không thể chọn Persona cùng với các khả năng khác';

  @override
  String get paymentFailedToFetchCountries => 'Không thể lấy danh sách quốc gia hỗ trợ. Vui lòng thử lại sau.';

  @override
  String get paymentFailedToSetDefault => 'Không thể đặt phương thức thanh toán mặc định. Vui lòng thử lại sau.';

  @override
  String get paymentFailedToSavePaypal => 'Không thể lưu thông tin PayPal. Vui lòng thử lại sau.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Đang hoạt động';

  @override
  String get paymentStatusConnected => 'Đã kết nối';

  @override
  String get paymentStatusNotConnected => 'Chưa kết nối';

  @override
  String get paymentAppCost => 'Chi phí ứng dụng';

  @override
  String get paymentEnterValidAmount => 'Vui lòng nhập số tiền hợp lệ';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Vui lòng nhập số tiền lớn hơn 0';

  @override
  String get paymentPlan => 'Gói thanh toán';

  @override
  String get paymentNoneSelected => 'Chưa chọn';

  @override
  String get aiGenPleaseEnterDescription => 'Vui lòng nhập mô tả cho ứng dụng của bạn';

  @override
  String get aiGenCreatingAppIcon => 'Đang tạo biểu tượng ứng dụng…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Đã xảy ra lỗi: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Ứng dụng đã được tạo thành công!';

  @override
  String get aiGenFailedToCreateApp => 'Không thể tạo ứng dụng';

  @override
  String get aiGenErrorWhileCreatingApp => 'Đã xảy ra lỗi khi tạo ứng dụng';

  @override
  String get aiGenFailedToGenerateApp => 'Không thể tạo ứng dụng. Vui lòng thử lại.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Không thể tạo lại biểu tượng';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Vui lòng tạo ứng dụng trước';

  @override
  String get nextButton => 'Tiếp';

  @override
  String get connectOmiDevice => 'Kết nối Thiết bị Omi';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Bạn đang chuyển Gói Unlimited sang $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Đã lên lịch nâng cấp! Gói hàng tháng của bạn tiếp tục cho đến cuối kỳ thanh toán.';

  @override
  String get couldNotSchedulePlanChange => 'Không thể lên lịch thay đổi gói. Vui lòng thử lại.';

  @override
  String get subscriptionReactivatedDefault =>
      'Đăng ký của bạn đã được kích hoạt lại! Không tính phí ngay - bạn sẽ được thanh toán vào đầu kỳ thanh toán tiếp theo.';

  @override
  String get subscriptionSuccessfulCharged => 'Đăng ký thành công! Bạn đã được tính phí cho kỳ thanh toán mới.';

  @override
  String get couldNotProcessSubscription => 'Không thể xử lý đăng ký. Vui lòng thử lại.';

  @override
  String get couldNotLaunchUpgradePage => 'Không thể mở trang nâng cấp. Vui lòng thử lại.';

  @override
  String get transcriptionJsonPlaceholder => 'Dán cấu hình JSON của bạn vào đây…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Lỗi khi mở trình chọn tệp: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Lỗi: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Hội thoại đã được hợp nhất thành công';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count hội thoại đã được hợp nhất thành công';
  }

  @override
  String get actionItemReminderTitle => 'Nhắc nhở Omi';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName đã ngắt kết nối';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Vui lòng kết nối lại để tiếp tục sử dụng $deviceName của bạn.';
  }

  @override
  String get onboardingSignIn => 'Đăng nhập';

  @override
  String get onboardingYourName => 'Tên của Bạn';

  @override
  String get onboardingLanguage => 'Ngôn ngữ';

  @override
  String get onboardingPermissions => 'Quyền truy cập';

  @override
  String get onboardingComplete => 'Hoàn tất';

  @override
  String get onboardingWelcomeToOmi => 'Chào mừng đến với Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Hãy cho chúng tôi biết về bạn';

  @override
  String get onboardingYoureAllSet => 'Bạn đã sẵn sàng!';

  @override
  String get searchTranscriptOrSummary => 'Tìm kiếm trong bản ghi hoặc tóm tắt';

  @override
  String get appNotAvailable => 'Ứng dụng không khả dụng';

  @override
  String get failedToConnectTodoist => 'Không thể kết nối Todoist';

  @override
  String get failedToConnectAsana => 'Không thể kết nối Asana';

  @override
  String get failedToConnectGoogleTasks => 'Không thể kết nối Google Tasks';

  @override
  String get failedToConnectClickUp => 'Không thể kết nối ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Không thể kết nối $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Đã kết nối Todoist thành công';

  @override
  String get failedToConnectTodoistRetry => 'Không thể kết nối Todoist. Vui lòng thử lại.';

  @override
  String get successfullyConnectedAsana => 'Đã kết nối Asana thành công';

  @override
  String get failedToConnectAsanaRetry => 'Không thể kết nối Asana. Vui lòng thử lại.';

  @override
  String get successfullyConnectedGoogleTasks => 'Đã kết nối Google Tasks thành công';

  @override
  String get failedToConnectGoogleTasksRetry => 'Không thể kết nối Google Tasks. Vui lòng thử lại.';

  @override
  String get successfullyConnectedClickUp => 'Đã kết nối ClickUp thành công';

  @override
  String get failedToConnectClickUpRetry => 'Không thể kết nối ClickUp. Vui lòng thử lại.';

  @override
  String get successfullyConnectedNotion => 'Đã kết nối Notion thành công';

  @override
  String get failedToRefreshNotionStatus => 'Không thể làm mới trạng thái Notion';

  @override
  String get successfullyConnectedGoogle => 'Đã kết nối Google thành công';

  @override
  String get failedToRefreshGoogleStatus => 'Không thể làm mới trạng thái Google';

  @override
  String get successfullyConnectedWhoop => 'Đã kết nối Whoop thành công';

  @override
  String get failedToRefreshWhoopStatus => 'Không thể làm mới trạng thái Whoop';

  @override
  String get successfullyConnectedGitHub => 'Đã kết nối GitHub thành công';

  @override
  String get failedToRefreshGitHubStatus => 'Không thể làm mới trạng thái GitHub';

  @override
  String get authFailedToSignInWithGoogle => 'Không thể đăng nhập bằng Google';

  @override
  String get authenticationFailed => 'Xác thực thất bại';

  @override
  String get authFailedToSignInWithApple => 'Không thể đăng nhập bằng Apple';

  @override
  String get authAppleSignInFailedUseGoogle => 'Không thể đăng nhập bằng Apple. Hãy thử lại hoặc tiếp tục với Google.';

  @override
  String get authFailedToRetrieveToken => 'Không thể lấy mã thông báo';

  @override
  String get authUnexpectedErrorFirebase => 'Đã xảy ra lỗi không mong muốn. Vui lòng thử lại.';

  @override
  String get authUnexpectedError => 'Lỗi không mong muốn';

  @override
  String get accountSignInMethods => 'Phương thức đăng nhập';

  @override
  String get accountAddSignInMethod => 'Thêm phương thức đăng nhập';

  @override
  String get accountAddSignInMethodDetails =>
      'Thêm cách đăng nhập vào tài khoản Omi này. Gói dịch vụ, bản ghi và các tích hợp của bạn vẫn thuộc tài khoản này.';

  @override
  String get accountSignInConflictTitle => 'Phương thức đăng nhập này thuộc tài khoản khác';

  @override
  String get accountSignInConflictDetails =>
      'Bạn vẫn đang đăng nhập vào tài khoản hiện tại. Mỗi tài khoản Omi giữ gói dịch vụ, bản ghi và các tích hợp riêng.';

  @override
  String get accountSignInMethodAdded => 'Đã thêm phương thức đăng nhập';

  @override
  String get authFailedToLinkGoogle => 'Không thể liên kết tài khoản Google';

  @override
  String get authFailedToLinkApple => 'Không thể liên kết tài khoản Apple';

  @override
  String get onboardingBluetoothRequired => 'Cần có Bluetooth để kết nối thiết bị Omi của bạn';

  @override
  String get onboardingBluetoothDeniedSystemPrefs => 'Quyền Bluetooth bị từ chối. Vui lòng bật trong cài đặt hệ thống.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Trạng thái Bluetooth: $status. Vui lòng kiểm tra trong cài đặt hệ thống.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Không thể kiểm tra Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Quyền thông báo bị từ chối. Vui lòng bật trong cài đặt hệ thống.';

  @override
  String get onboardingNotificationDeniedNotifications => 'Quyền thông báo bị từ chối. Vui lòng bật thông báo.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Trạng thái thông báo: $status. Vui lòng kiểm tra trong cài đặt hệ thống.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Không thể kiểm tra thông báo: $error';
  }

  @override
  String get onboardingLocationGrantInSettings => 'Quyền vị trí cần được cấp trong cài đặt.';

  @override
  String get onboardingMicrophoneRequired => 'Cần có micrô để ghi âm';

  @override
  String get onboardingMicrophoneDenied => 'Quyền micrô bị từ chối. Vui lòng bật trong cài đặt hệ thống.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Trạng thái micrô: $status. Vui lòng kiểm tra trong cài đặt hệ thống.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Không thể kiểm tra micrô: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Cần có quyền chụp màn hình để quay';

  @override
  String get onboardingScreenCaptureDenied => 'Quyền chụp màn hình bị từ chối. Vui lòng bật trong cài đặt hệ thống.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Trạng thái chụp màn hình: $status. Vui lòng kiểm tra trong cài đặt hệ thống.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Không thể kiểm tra quyền chụp màn hình: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'Cần có quyền trợ năng';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Trạng thái trợ năng: $status. Vui lòng kiểm tra trong cài đặt hệ thống.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Không thể kiểm tra quyền trợ năng: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Camera không khả dụng';

  @override
  String get msgCameraPermissionDenied => 'Quyền camera bị từ chối';

  @override
  String msgCameraAccessError(String error) {
    return 'Lỗi truy cập camera: $error';
  }

  @override
  String get msgPhotoError => 'Lỗi ảnh';

  @override
  String get msgMaxImagesLimit => 'Đã đạt giới hạn tối đa số ảnh';

  @override
  String msgFilePickerError(String error) {
    return 'Lỗi chọn tệp: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Lỗi chọn ảnh: $error';
  }

  @override
  String get msgPhotosPermissionDenied => 'Quyền truy cập ảnh bị từ chối';

  @override
  String get msgSelectImagesGenericError => 'Lỗi chọn ảnh';

  @override
  String get msgMaxFilesLimit => 'Đã đạt giới hạn tối đa số tệp';

  @override
  String msgSelectFilesError(String error) {
    return 'Lỗi chọn tệp: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Lỗi chọn tệp';

  @override
  String get msgUploadFileFailed => 'Không thể tải lên tệp';

  @override
  String get msgReadingMemories => 'Đang đọc ký ức…';

  @override
  String get msgLearningMemories => 'Đang học ký ức…';

  @override
  String get msgUploadAttachedFileFailed => 'Không thể tải lên tệp đính kèm';

  @override
  String captureRecordingError(String error) {
    return 'Lỗi ghi âm: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Đã dừng ghi vì vấn đề hiển thị: $reason';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Cần có quyền micrô để ghi âm';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Vui lòng cấp quyền micrô trong Tùy chọn Hệ thống';

  @override
  String get captureScreenRecordingPermissionRequired => 'Cần có quyền quay màn hình';

  @override
  String get captureDisplayDetectionFailed => 'Phát hiện màn hình thất bại';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'URL webhook Audio Bytes không hợp lệ';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'URL webhook Realtime Transcript không hợp lệ';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'URL webhook Conversation Created không hợp lệ';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'URL webhook Day Summary không hợp lệ';

  @override
  String get devModeSettingsSaved => 'Đã lưu cài đặt';

  @override
  String get voiceFailedToTranscribe => 'Không thể phiên âm giọng nói';

  @override
  String get pdfTranscriptExport => 'Xuất Bản ghi';

  @override
  String get pdfConversationExport => 'Xuất Cuộc trò chuyện';

  @override
  String pdfTitleLabel(String title) {
    return 'Tiêu đề: $title';
  }

  @override
  String get conversationNewIndicator => 'Mới';

  @override
  String conversationPhotosCount(int count) {
    return '$count ảnh';
  }

  @override
  String get mergingStatus => 'Đang gộp…';

  @override
  String timeSecsSingular(int count) {
    return '$count giây';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count giây';
  }

  @override
  String timeMinSingular(int count) {
    return '$count phút';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count phút';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins phút $secs giây';
  }

  @override
  String timeHourSingular(int count) {
    return '$count giờ';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count giờ';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours giờ $mins phút';
  }

  @override
  String timeDaySingular(int count) {
    return '$count ngày';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count ngày';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days ngày $hours giờ';
  }

  @override
  String timeCompactSecs(int count) {
    return '${count}g';
  }

  @override
  String timeCompactMins(int count) {
    return '${count}p';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '${mins}p ${secs}g';
  }

  @override
  String timeCompactHours(int count) {
    return '${count}h';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '${hours}h ${mins}p';
  }

  @override
  String get moveToFolder => 'Di chuyển đến thư mục';

  @override
  String get noFoldersAvailable => 'Không có thư mục nào';

  @override
  String get newFolder => 'Thư mục mới';

  @override
  String get color => 'Màu sắc';

  @override
  String get waitingForDevice => 'Đang chờ thiết bị…';

  @override
  String get saySomething => 'Hãy nói gì đó…';

  @override
  String get initialisingSystemAudio => 'Đang khởi tạo âm thanh hệ thống';

  @override
  String get stopRecording => 'Dừng ghi âm';

  @override
  String get continueRecording => 'Tiếp tục ghi âm';

  @override
  String get initialisingRecorder => 'Đang khởi tạo máy ghi âm';

  @override
  String get pauseRecording => 'Tạm dừng ghi âm';

  @override
  String get resumeRecording => 'Tiếp tục ghi âm';

  @override
  String get noDailyRecapsYet => 'Chưa có bản tóm tắt hàng ngày';

  @override
  String get dailyRecapsDescription => 'Bản tóm tắt hàng ngày của bạn sẽ xuất hiện ở đây khi được tạo';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Phát hiện khoảng cách thời gian lớn ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Phát hiện các khoảng cách thời gian lớn ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health không khả dụng trên thiết bị này';

  @override
  String get downloadAudio => 'Tải xuống âm thanh';

  @override
  String get audioDownloadSuccess => 'Tải xuống âm thanh thành công';

  @override
  String get audioDownloadFailed => 'Tải xuống âm thanh thất bại';

  @override
  String get downloadingAudio => 'Đang tải xuống âm thanh…';

  @override
  String get shareAudio => 'Chia sẻ âm thanh';

  @override
  String get preparingAudio => 'Đang chuẩn bị âm thanh';

  @override
  String get gettingAudioFiles => 'Đang lấy tệp âm thanh…';

  @override
  String get downloadingAudioProgress => 'Đang tải xuống âm thanh';

  @override
  String get processingAudio => 'Đang xử lý âm thanh';

  @override
  String get combiningAudioFiles => 'Đang kết hợp tệp âm thanh…';

  @override
  String get audioReady => 'Âm thanh đã sẵn sàng';

  @override
  String get openingShareSheet => 'Đang mở trang chia sẻ…';

  @override
  String get audioShareFailed => 'Chia sẻ thất bại';

  @override
  String get dailyRecaps => 'Tóm tắt hàng ngày';

  @override
  String get removeFilter => 'Xóa bộ lọc';

  @override
  String get categoryConversationAnalysis => 'Phân tích cuộc trò chuyện';

  @override
  String get categoryHealth => 'Sức khỏe';

  @override
  String get categoryEducation => 'Giáo dục';

  @override
  String get categoryCommunication => 'Giao tiếp';

  @override
  String get categoryEmotionalSupport => 'Hỗ trợ cảm xúc';

  @override
  String get categoryProductivity => 'Năng suất';

  @override
  String get categoryEntertainment => 'Giải trí';

  @override
  String get categoryFinancial => 'Tài chính';

  @override
  String get categoryTravel => 'Du lịch';

  @override
  String get categorySafety => 'An toàn';

  @override
  String get categoryShopping => 'Mua sắm';

  @override
  String get categorySocial => 'Xã hội';

  @override
  String get categoryNews => 'Tin tức';

  @override
  String get categoryUtilities => 'Tiện ích';

  @override
  String get categoryOther => 'Khác';

  @override
  String get capabilityChat => 'Trò chuyện';

  @override
  String get capabilityConversations => 'Cuộc trò chuyện';

  @override
  String get capabilityExternalIntegration => 'Tích hợp bên ngoài';

  @override
  String get capabilityNotification => 'Thông báo';

  @override
  String get triggerAudioBytes => 'Byte âm thanh';

  @override
  String get triggerConversationCreation => 'Tạo cuộc trò chuyện';

  @override
  String get triggerTranscriptProcessed => 'Bản ghi đã xử lý';

  @override
  String get actionCreateConversations => 'Tạo cuộc trò chuyện';

  @override
  String get actionCreateMemories => 'Tạo ký ức';

  @override
  String get actionReadConversations => 'Đọc cuộc trò chuyện';

  @override
  String get actionReadMemories => 'Đọc ký ức';

  @override
  String get actionReadTasks => 'Đọc nhiệm vụ';

  @override
  String get scopeUserName => 'Tên người dùng';

  @override
  String get scopeUserFacts => 'Thông tin người dùng';

  @override
  String get scopeUserConversations => 'Cuộc trò chuyện của người dùng';

  @override
  String get scopeUserChat => 'Trò chuyện của người dùng';

  @override
  String get capabilitySummary => 'Tóm tắt';

  @override
  String get capabilityFeatured => 'Nổi bật';

  @override
  String get capabilityTasks => 'Nhiệm vụ';

  @override
  String get capabilityIntegrations => 'Tích hợp';

  @override
  String get categoryProductivityLifestyle => 'Năng suất & Phong cách sống';

  @override
  String get categorySocialEntertainment => 'Xã hội & Giải trí';

  @override
  String get categoryProductivityTools => 'Công cụ năng suất';

  @override
  String get categoryPersonalWellness => 'Sức khỏe cá nhân';

  @override
  String get rating => 'Đánh giá';

  @override
  String get categories => 'Danh mục';

  @override
  String get sortBy => 'Sắp xếp';

  @override
  String get highestRating => 'Đánh giá cao nhất';

  @override
  String get lowestRating => 'Đánh giá thấp nhất';

  @override
  String get resetFilters => 'Đặt lại bộ lọc';

  @override
  String get applyFilters => 'Áp dụng bộ lọc';

  @override
  String get mostInstalls => 'Nhiều lượt cài đặt nhất';

  @override
  String get couldNotOpenUrl => 'Không thể mở URL. Vui lòng thử lại.';

  @override
  String get newTask => 'Nhiệm vụ mới';

  @override
  String get viewAll => 'Xem tất cả';

  @override
  String get expand => 'Mở rộng';

  @override
  String get addTask => 'Thêm nhiệm vụ';

  @override
  String get addMcpServer => 'Thêm máy chủ MCP';

  @override
  String get connectExternalAiTools => 'Kết nối công cụ AI bên ngoài';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return 'Đã kết nối thành công $count công cụ';
  }

  @override
  String get mcpSignInNeeded => 'Kết nối này cần đăng nhập lại.';

  @override
  String get mcpConnectionFailed => 'Không thể kết nối đến máy chủ MCP';

  @override
  String get authorizingMcpServer => 'Đang xác thực…';

  @override
  String get whereDidYouHearAboutOmi => 'Bạn biết đến chúng tôi qua đâu?';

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
  String get friendWordOfMouth => 'Bạn bè';

  @override
  String get otherSource => 'Khác';

  @override
  String get pleaseSpecify => 'Vui lòng cho biết';

  @override
  String get event => 'Sự kiện';

  @override
  String get coworker => 'Đồng nghiệp';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Tệp âm thanh không khả dụng để phát';

  @override
  String get audioPlaybackFailed => 'Không thể phát âm thanh. Tệp có thể bị hỏng hoặc bị thiếu.';

  @override
  String get connectionGuide => 'Hướng dẫn kết nối';

  @override
  String get iveDoneThis => 'Tôi đã làm xong';

  @override
  String get pairNewDevice => 'Ghép nối thiết bị mới';

  @override
  String get dontSeeYourDevice => 'Không thấy thiết bị của bạn?';

  @override
  String get reportAnIssue => 'Báo cáo sự cố';

  @override
  String get pairingTitleOmi => 'Bật Omi';

  @override
  String get pairingDescOmi => 'Nhấn nút cho đến khi Omi rung. Đèn đỏ nghĩa là thiết bị đang bật và sẵn sàng ghép nối.';

  @override
  String get pairingTitleOmiDevkit => 'Đặt Omi DevKit vào chế độ ghép nối';

  @override
  String get pairingDescOmiDevkit =>
      'Nhấn nút một lần để bật nguồn. Đèn LED sẽ nhấp nháy màu tím khi ở chế độ ghép nối.';

  @override
  String get pairingTitleOmiGlass => 'Bật Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Nhấn và giữ nút bên cạnh trong 3 giây để bật nguồn.';

  @override
  String get pairingTitlePlaudNote => 'Đặt Plaud Note vào chế độ ghép nối';

  @override
  String get pairingDescPlaudNote =>
      'Nhấn và giữ nút bên cạnh trong 2 giây. Đèn LED đỏ sẽ nhấp nháy khi sẵn sàng ghép nối.';

  @override
  String get pairingTitleBee => 'Đặt Bee vào chế độ ghép nối';

  @override
  String get pairingDescBee => 'Nhấn nút 5 lần liên tiếp. Đèn sẽ bắt đầu nhấp nháy xanh dương và xanh lá.';

  @override
  String get pairingTitleLimitless => 'Đặt Limitless vào chế độ ghép nối';

  @override
  String get pairingDescLimitless =>
      'Khi có đèn sáng, nhấn một lần rồi nhấn và giữ cho đến khi thiết bị hiện đèn hồng, sau đó thả ra.';

  @override
  String get pairingTitleFriendPendant => 'Đặt Friend Pendant vào chế độ ghép nối';

  @override
  String get pairingDescFriendPendant =>
      'Nhấn nút trên mặt dây chuyền để bật nguồn. Thiết bị sẽ tự động vào chế độ ghép nối.';

  @override
  String get pairingTitleFieldy => 'Đặt Fieldy vào chế độ ghép nối';

  @override
  String get pairingDescFieldy => 'Nhấn và giữ thiết bị cho đến khi đèn sáng để bật nguồn.';

  @override
  String get pairingTitleAppleWatch => 'Kết nối Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Cài đặt và mở ứng dụng Omi trên Apple Watch của bạn, sau đó nhấn Kết nối trong ứng dụng.';

  @override
  String get pairingTitleNeoOne => 'Đặt Neo One vào chế độ ghép nối';

  @override
  String get pairingDescNeoOne =>
      'Nhấn và giữ nút nguồn cho đến khi đèn LED nhấp nháy. Thiết bị sẽ có thể được phát hiện.';

  @override
  String get downloadingFromDevice => 'Đang tải xuống từ thiết bị';

  @override
  String get reconnectingToInternet => 'Đang kết nối lại internet…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Đang tải lên $current/$total';
  }

  @override
  String get processingOnServer => 'Đang xử lý trên máy chủ…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Đang xử lý… $current/$total phân đoạn';
  }

  @override
  String get processedStatus => 'Đã xử lý';

  @override
  String get corruptedStatus => 'Bị hỏng';

  @override
  String nPending(int count) {
    return '$count đang chờ';
  }

  @override
  String nProcessed(int count) {
    return '$count đã xử lý';
  }

  @override
  String get synced => 'Đã đồng bộ';

  @override
  String get noPendingRecordings => 'Không có bản ghi đang chờ';

  @override
  String get noProcessedRecordings => 'Chưa có bản ghi nào được xử lý';

  @override
  String get pending => 'Đang chờ';

  @override
  String whatsNewInVersion(String version) {
    return 'Có gì mới trong $version';
  }

  @override
  String get addToYourTaskList => 'Thêm vào danh sách công việc?';

  @override
  String get failedToCreateShareLink => 'Không thể tạo liên kết chia sẻ';

  @override
  String get deleteGoal => 'Xóa mục tiêu';

  @override
  String get deviceUpToDate => 'Thiết bị của bạn đã được cập nhật';

  @override
  String get wifiConfiguration => 'Cấu hình WiFi';

  @override
  String get wifiConfigurationSubtitle => 'Nhập thông tin WiFi để thiết bị có thể tải xuống firmware.';

  @override
  String get networkNameSsid => 'Tên mạng (SSID)';

  @override
  String get enterWifiNetworkName => 'Nhập tên mạng WiFi';

  @override
  String get enterWifiPassword => 'Nhập mật khẩu WiFi';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Đây là những gì tôi biết về bạn';

  @override
  String get onboardingWhatIKnowAboutYouDescription =>
      'Bản đồ này được cập nhật khi Omi học hỏi từ các cuộc trò chuyện của bạn.';

  @override
  String get apiEnvironment => 'Môi trường API';

  @override
  String get production => 'Sản xuất';

  @override
  String get staging => 'Thử nghiệm';

  @override
  String get switchRequiresRestart => 'Chuyển đổi yêu cầu khởi động lại ứng dụng';

  @override
  String get switchApiConfirmTitle => 'Chuyển đổi môi trường API';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Chuyển sang $environment? Bạn sẽ cần đóng và mở lại ứng dụng để các thay đổi có hiệu lực.';
  }

  @override
  String get switchAndRestart => 'Chuyển';

  @override
  String get stagingDisclaimer =>
      'Môi trường thử nghiệm có thể không ổn định, hiệu suất không nhất quán và dữ liệu có thể bị mất. Chỉ dùng để thử nghiệm.';

  @override
  String get apiEnvSavedRestartRequired => 'Đã lưu. Đóng và mở lại ứng dụng để áp dụng thay đổi.';

  @override
  String get shared => 'Đã chia sẻ';

  @override
  String get onlyYouCanSeeConversation => 'Chỉ bạn mới có thể xem cuộc trò chuyện này';

  @override
  String get anyoneWithLinkCanView => 'Bất kỳ ai có liên kết đều có thể xem';

  @override
  String get tasksCleanTodayTitle => 'Dọn các nhiệm vụ hôm nay?';

  @override
  String get tasksCleanTodayMessage => 'Thao tác này chỉ xóa thời hạn';

  @override
  String get tasksOverdue => 'Quá hạn';

  @override
  String get phoneCallsWithOmi => 'Cuộc gọi với Omi';

  @override
  String get phoneCallsSubtitle => 'Gọi điện với phiên âm thời gian thực';

  @override
  String get phoneSetupStep1Title => 'Xác minh số điện thoại của bạn';

  @override
  String get phoneSetupStep1Subtitle => 'Chúng tôi sẽ gọi cho bạn để xác nhận';

  @override
  String get phoneSetupStep2Title => 'Nhập mã xác minh';

  @override
  String get phoneSetupStep2Subtitle => 'Một mã ngắn bạn sẽ nhập trong cuộc gọi';

  @override
  String get phoneSetupStep3Title => 'Bắt đầu gọi danh bạ của bạn';

  @override
  String get phoneSetupStep3Subtitle => 'Với phiên âm trực tiếp tích hợp';

  @override
  String get phoneGetStarted => 'Bắt đầu';

  @override
  String get callRecordingConsentDisclaimer => 'Ghi âm cuộc gọi có thể yêu cầu sự đồng ý trong khu vực pháp lý của bạn';

  @override
  String get enterYourNumber => 'Nhập số của bạn';

  @override
  String get phoneNumberCallerIdHint => 'Sau khi xác minh, đây sẽ là ID người gọi của bạn';

  @override
  String get phoneNumberHint => 'Số điện thoại';

  @override
  String get failedToStartVerification => 'Không thể bắt đầu xác minh';

  @override
  String get phoneContinue => 'Tiếp tục';

  @override
  String get verifyYourNumber => 'Xác minh số của bạn';

  @override
  String get answerTheCallFrom => 'Trả lời cuộc gọi từ';

  @override
  String get onTheCallEnterThisCode => 'Trong cuộc gọi, nhập mã này';

  @override
  String get followTheVoiceInstructions => 'Làm theo hướng dẫn bằng giọng nói';

  @override
  String get statusCalling => 'Đang gọi…';

  @override
  String get statusCallInProgress => 'Cuộc gọi đang diễn ra';

  @override
  String get statusVerifiedLabel => 'Đã xác minh';

  @override
  String get statusCallMissed => 'Cuộc gọi nhỡ';

  @override
  String get statusTimedOut => 'Hết thời gian';

  @override
  String get phoneTryAgain => 'Thử lại';

  @override
  String get phonePageTitle => 'Điện thoại';

  @override
  String get phoneContactsTab => 'Danh bạ';

  @override
  String get phoneKeypadTab => 'Bàn phím';

  @override
  String get grantContactsAccess => 'Cấp quyền truy cập danh bạ';

  @override
  String get phoneAllow => 'Cho phép';

  @override
  String get phoneSearchHint => 'Tìm kiếm';

  @override
  String get phoneNoContactsFound => 'Không tìm thấy danh bạ';

  @override
  String get phoneEnterNumber => 'Nhập số';

  @override
  String get failedToStartCall => 'Không thể bắt đầu cuộc gọi';

  @override
  String get callStateConnecting => 'Đang kết nối…';

  @override
  String get callStateRinging => 'Đang đổ chuông…';

  @override
  String get callStateEnded => 'Cuộc gọi kết thúc';

  @override
  String get callStateFailed => 'Cuộc gọi thất bại';

  @override
  String get transcriptPlaceholder => 'Phiên âm sẽ xuất hiện ở đây…';

  @override
  String get phoneUnmute => 'Bật tiếng';

  @override
  String get phoneMute => 'Tắt tiếng';

  @override
  String get phoneSpeaker => 'Loa';

  @override
  String get phoneEndCall => 'Kết thúc';

  @override
  String get phoneCallSettingsTitle => 'Cài đặt cuộc gọi';

  @override
  String get showPhoneCallButtonTitle => 'Hiển thị nút gọi điện';

  @override
  String get showPhoneCallButtonDesc => 'Hiển thị nút gọi điện trên màn hình chính';

  @override
  String get yourVerifiedNumbers => 'Số đã xác minh của bạn';

  @override
  String get verifiedNumbersDescription => 'Khi bạn gọi cho ai đó, họ sẽ thấy số này';

  @override
  String get noVerifiedNumbers => 'Không có số đã xác minh';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Xóa $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Bạn cần xác minh lại để gọi điện';

  @override
  String get phoneDeleteButton => 'Xóa';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Đã xác minh ${minutes}phút trước';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Đã xác minh ${hours}giờ trước';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Đã xác minh ${days}ngày trước';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Đã xác minh vào $date';
  }

  @override
  String get verifiedFallback => 'Đã xác minh';

  @override
  String get callAlreadyInProgress => 'Một cuộc gọi đang diễn ra';

  @override
  String get failedToGetCallToken => 'Không thể lấy token. Xác minh số của bạn trước.';

  @override
  String get failedToInitializeCallService => 'Không thể khởi tạo dịch vụ cuộc gọi';

  @override
  String get speakerLabelYou => 'Bạn';

  @override
  String get speakerLabelUnknown => 'Không xác định';

  @override
  String get showDailyScoreOnHomepage => 'Hiển thị Điểm hàng ngày trên trang chủ';

  @override
  String get showTasksOnHomepage => 'Hiển thị Nhiệm vụ trên trang chủ';

  @override
  String get phoneCallsUnlimitedOnly => 'Cuộc gọi điện thoại qua Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Gọi điện qua Omi và nhận phiên âm thời gian thực, tóm tắt tự động và nhiều hơn nữa.';

  @override
  String get phoneCallsUpsellFeature1 => 'Phiên âm thời gian thực mọi cuộc gọi';

  @override
  String get phoneCallsUpsellFeature2 => 'Tóm tắt cuộc gọi tự động và nhiệm vụ';

  @override
  String get phoneCallsUpsellFeature3 => 'Người nhận thấy số thật của bạn, không phải số ngẫu nhiên';

  @override
  String get phoneCallsUpgradeButton => 'Nâng cấp lên Không giới hạn';

  @override
  String get phoneCallsMaybeLater => 'Để sau';

  @override
  String get deleteSynced => 'Xóa đã đồng bộ';

  @override
  String get deletePending => 'Xóa đang chờ';

  @override
  String get deleteAll => 'Xóa tất cả';

  @override
  String nFiles(int count) {
    return '$count bản ghi';
  }

  @override
  String get manageStorage => 'Quản lý lưu trữ';

  @override
  String get phoneKeypad => 'Bàn phím';

  @override
  String get phoneHideKeypad => 'Ẩn bàn phím';

  @override
  String get fairUsePolicy => 'Sử dụng hợp lý';

  @override
  String get fairUseLoadError => 'Không thể tải trạng thái sử dụng hợp lý. Vui lòng thử lại.';

  @override
  String get fairUseStatusNormal => 'Mức sử dụng của bạn trong giới hạn bình thường.';

  @override
  String get fairUseStageNormal => 'Bình thường';

  @override
  String get fairUseStageWarning => 'Cảnh báo';

  @override
  String get fairUseStageThrottle => 'Bị hạn chế';

  @override
  String get fairUseStageRestrict => 'Bị chặn';

  @override
  String get fairUseSpeechUsage => 'Sử dụng giọng nói';

  @override
  String get fairUseToday => 'Hôm nay';

  @override
  String get fairUse3Day => '3 ngày liên tục';

  @override
  String get fairUseWeekly => 'Hàng tuần liên tục';

  @override
  String get fairUseAboutTitle => 'Về sử dụng hợp lý';

  @override
  String get fairUseAboutBody =>
      'Omi được thiết kế cho các cuộc trò chuyện cá nhân, cuộc họp và tương tác trực tiếp. Mức sử dụng được tính theo thời gian bạn nói, không phải thời gian kết nối. Nếu mức sử dụng của bạn cao hơn nhiều so với sử dụng cá nhân thông thường, bạn sẽ nhận được cảnh báo trước. Nếu tiếp tục sử dụng nhiều, việc chuyển đổi có thể chậm lại hoặc bị giới hạn.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return 'Đã sao chép $caseRef';
  }

  @override
  String get fairUseDailyTranscription => 'Chuyển giọng hàng ngày';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '${used}p / ${limit}p';
  }

  @override
  String get fairUseBudgetExhausted => 'Đã đạt giới hạn chuyển giọng hàng ngày';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'Đặt lại $time';
  }

  @override
  String get transcriptionPaused => 'Đang ghi, đang kết nối lại';

  @override
  String get transcriptionPausedReconnecting => 'Vẫn đang ghi — đang kết nối lại với phiên âm…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Sử dụng hợp lý: $status';
  }

  @override
  String get improveConnectionTitle => 'Cải thiện kết nối';

  @override
  String get improveConnectionContent =>
      'Chúng tôi đã cải thiện cách Omi duy trì kết nối với thiết bị của bạn. Để kích hoạt, hãy vào trang Thông tin thiết bị, nhấn \"Ngắt kết nối thiết bị\", rồi ghép nối lại thiết bị.';

  @override
  String get improveConnectionAction => 'Đã hiểu';

  @override
  String clockSkewWarning(int minutes) {
    return 'Đồng hồ thiết bị của bạn lệch ~$minutes phút. Kiểm tra cài đặt ngày và giờ.';
  }

  @override
  String get omisStorage => 'Bộ nhớ Omi';

  @override
  String get phoneStorage => 'Bộ nhớ điện thoại';

  @override
  String get cloudStorage => 'Bộ nhớ đám mây';

  @override
  String get howSyncingWorks => 'Cách đồng bộ hoạt động';

  @override
  String get noSyncedRecordings => 'Chưa có bản ghi đã đồng bộ';

  @override
  String get recordingsSyncAutomatically => 'Bản ghi tự động đồng bộ — không cần thao tác.';

  @override
  String get filesDownloadedUploadedNextTime => 'Các tệp đã tải xuống sẽ được tải lên lần sau.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã tạo $count cuộc trò chuyện',
      one: 'Đã tạo 1 cuộc trò chuyện',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Nhấn để xem';

  @override
  String get syncFailed => 'Đồng bộ thất bại';

  @override
  String get keepSyncing => 'Tiếp tục đồng bộ';

  @override
  String get cancelSyncQuestion => 'Hủy đồng bộ?';

  @override
  String get phoneStorageDesc => 'Khi Omi kết nối lại, bản ghi tự động chuyển sang điện thoại trước khi tải lên.';

  @override
  String get cloudStorageDesc =>
      'Sau khi tải lên, bản ghi của bạn được xử lý và chuyển thành văn bản. Cuộc trò chuyện sẽ có trong vòng một phút.';

  @override
  String get tipKeepPhoneNearby => 'Giữ điện thoại gần để đồng bộ nhanh hơn';

  @override
  String get tipStableInternet => 'Internet ổn định giúp tải lên đám mây nhanh hơn';

  @override
  String get tipAutoSync => 'Bản ghi tự động đồng bộ';

  @override
  String get storageSection => 'Bộ nhớ';

  @override
  String get permissions => 'Quyền';

  @override
  String get permissionEnabled => 'Đã bật';

  @override
  String get permissionEnable => 'Bật';

  @override
  String get permissionsPageDescription =>
      'Omi dùng các quyền này để kết nối với thiết bị của bạn, ghi âm, tiếp tục hoạt động ở chế độ nền, gửi nhắc nhở và ghi lại nơi các cuộc trò chuyện diễn ra.';

  @override
  String get permissionsRequiredDescription =>
      'Omi cần một số quyền để hoạt động bình thường. Vui lòng cấp quyền để tiếp tục.';

  @override
  String get permissionsSetupTitle => 'Trải nghiệm tốt nhất';

  @override
  String get permissionsChangeAnytime => 'Bạn có thể thay đổi bất cứ lúc nào trong Cài đặt > Quyền';

  @override
  String get location => 'Vị trí';

  @override
  String get microphone => 'Micrô';

  @override
  String get whyAreYouCanceling => 'Tại sao bạn hủy?';

  @override
  String get cancelReasonSubtitle => 'Bạn có thể cho chúng tôi biết tại sao bạn rời đi?';

  @override
  String get cancelReasonTooExpensive => 'Quá đắt';

  @override
  String get cancelReasonNotUsing => 'Không sử dụng đủ';

  @override
  String get cancelReasonMissingFeatures => 'Thiếu tính năng';

  @override
  String get cancelReasonAudioQuality => 'Chất lượng âm thanh/phiên âm';

  @override
  String get cancelReasonBatteryDrain => 'Lo ngại về tiêu hao pin';

  @override
  String get cancelReasonFoundAlternative => 'Đã tìm thấy giải pháp thay thế';

  @override
  String get cancelReasonOther => 'Khác';

  @override
  String get tellUsMore => 'Cho chúng tôi biết thêm (tùy chọn)';

  @override
  String get cancelReasonDetailHint => 'Chúng tôi đánh giá cao mọi phản hồi…';

  @override
  String get justAMoment => 'Một chút thôi';

  @override
  String get cancelConsequencesSubtitle => 'Chúng tôi khuyên bạn nên khám phá các lựa chọn khác thay vì hủy.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Gói của bạn sẽ vẫn hoạt động đến $date. Sau đó, bạn sẽ được chuyển sang phiên bản miễn phí với tính năng hạn chế.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Bản dùng thử miễn phí của bạn kéo dài đến $date. Bạn không phải trả gì trước ngày đó.';
  }

  @override
  String get keepMyTrial => 'Giữ bản dùng thử';

  @override
  String get ifYouCancel => 'Nếu bạn hủy:';

  @override
  String get cancelConsequenceNoAccess => 'Chép lời trên đám mây bị giới hạn trong số giờ hằng tháng của gói miễn phí.';

  @override
  String get cancelConsequenceBattery =>
      'Sau khi hết giờ đám mây miễn phí, bạn có thể chép lời trên điện thoại được hỗ trợ.';

  @override
  String get cancelConsequenceSpeakers => 'Không thể nhận ra người khác qua giọng nói.';

  @override
  String get confirmAndCancel => 'Xác nhận và hủy';

  @override
  String get cancelConsequencePhoneCalls => 'Không có phiên âm cuộc gọi thời gian thực';

  @override
  String get feedbackTitleTooExpensive => 'Mức giá nào phù hợp với bạn?';

  @override
  String get feedbackTitleMissingFeatures => 'Bạn thiếu tính năng gì?';

  @override
  String get feedbackTitleAudioQuality => 'Bạn gặp vấn đề gì?';

  @override
  String get feedbackTitleBatteryDrain => 'Hãy cho chúng tôi biết về vấn đề pin';

  @override
  String get feedbackTitleFoundAlternative => 'Bạn chuyển sang gì?';

  @override
  String get feedbackTitleNotUsing => 'Điều gì sẽ khiến bạn sử dụng Omi nhiều hơn?';

  @override
  String get feedbackSubtitleTooExpensive => 'Phản hồi của bạn giúp chúng tôi tìm sự cân bằng.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Chúng tôi luôn xây dựng — điều này giúp ưu tiên.';

  @override
  String get feedbackSubtitleAudioQuality => 'Chúng tôi muốn hiểu điều gì đã sai.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Điều này giúp đội ngũ phần cứng cải thiện.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Chúng tôi muốn biết điều gì thu hút bạn.';

  @override
  String get feedbackSubtitleNotUsing => 'Chúng tôi muốn làm Omi hữu ích hơn cho bạn.';

  @override
  String get deviceDiagnostics => 'Chẩn đoán thiết bị';

  @override
  String get signalStrength => 'Cường độ tín hiệu';

  @override
  String get connectionUptime => 'Thời gian hoạt động';

  @override
  String get reconnections => 'Kết nối lại';

  @override
  String get disconnectHistory => 'Lịch sử ngắt kết nối';

  @override
  String get noDisconnectsRecorded => 'Không có ngắt kết nối nào được ghi nhận';

  @override
  String get diagnostics => 'Chẩn đoán';

  @override
  String get waitingForData => 'Đang chờ dữ liệu…';

  @override
  String get liveRssiOverTime => 'RSSI trực tiếp theo thời gian';

  @override
  String get noRssiDataYet => 'Chưa có dữ liệu RSSI';

  @override
  String get collectingData => 'Đang thu thập dữ liệu…';

  @override
  String get cleanDisconnect => 'Ngắt kết nối sạch';

  @override
  String get connectionTimeout => 'Hết thời gian kết nối';

  @override
  String get remoteDeviceTerminated => 'Thiết bị từ xa đã ngắt kết nối';

  @override
  String get pairedToAnotherPhone => 'Đã ghép nối với điện thoại khác';

  @override
  String get linkKeyMismatch => 'Khóa liên kết không khớp';

  @override
  String get connectionFailed => 'Kết nối thất bại';

  @override
  String get appClosed => 'Ứng dụng đã đóng';

  @override
  String get manualDisconnect => 'Ngắt kết nối thủ công';

  @override
  String lastNEvents(int count) {
    return '$count sự kiện gần nhất';
  }

  @override
  String get signal => 'Tín hiệu';

  @override
  String get battery => 'Pin';

  @override
  String get excellent => 'Xuất sắc';

  @override
  String get good => 'Tốt';

  @override
  String get fair => 'Khá';

  @override
  String get weak => 'Yếu';

  @override
  String gattError(String code) {
    return 'Lỗi GATT ($code)';
  }

  @override
  String get batteryHistory => 'Pin';

  @override
  String get noBatteryDataYet => 'Chưa có dữ liệu pin';

  @override
  String get day => 'Ngày';

  @override
  String get week => 'Tuần';

  @override
  String get rollbackToStableFirmware => 'Quay lại firmware ổn định';

  @override
  String get rollbackConfirmTitle => 'Quay lại firmware?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Thao tác này sẽ thay thế firmware hiện tại bằng phiên bản ổn định mới nhất ($version). Thiết bị của bạn sẽ khởi động lại sau khi cập nhật.';
  }

  @override
  String get stableFirmware => 'Firmware ổn định';

  @override
  String get fetchingStableFirmware => 'Đang tải firmware ổn định mới nhất…';

  @override
  String get noStableFirmwareFound => 'Không tìm thấy phiên bản firmware ổn định cho thiết bị của bạn.';

  @override
  String get installStableFirmware => 'Cài đặt firmware ổn định';

  @override
  String get alreadyOnStableFirmware => 'Bạn đã sử dụng phiên bản ổn định mới nhất.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration âm thanh đã lưu cục bộ';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Đang tải lên $duration âm thanh để chép lời…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Đang thử tải lên lại… $duration âm thanh vẫn được lưu trên điện thoại của bạn';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Tải lên thất bại — $duration âm thanh vẫn được lưu trên điện thoại của bạn. Nhấn để thử lại.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Tải lên thất bại — $duration âm thanh vẫn được lưu trên điện thoại của bạn.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Đang nghe… bản ghi lời sẽ hiển thị ở đây.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Đang ghi ngoại tuyến — bản ghi lời sẽ được cập nhật khi bạn trực tuyến trở lại.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Không thể chép lời — việc ghi vẫn tiếp tục và âm thanh của bạn được lưu.';

  @override
  String get captureNoAudioFromPendant => 'Không có âm thanh từ mặt dây';

  @override
  String get capturing => 'Đang ghi';

  @override
  String get capturingPhotos => 'Đang chụp ảnh';

  @override
  String get willSyncAutomatically => 'sẽ tự động đồng bộ';

  @override
  String get enableLocationTitle => 'Bật vị trí';

  @override
  String get enableLocationDescription => 'Cần quyền truy cập vị trí để tìm các thiết bị Bluetooth gần đây.';

  @override
  String get voiceRecordingFound => 'Đã tìm thấy bản ghi';

  @override
  String get transcriptionConnecting => 'Đang kết nối phiên âm…';

  @override
  String get transcriptionReconnecting => 'Đang kết nối lại phiên âm…';

  @override
  String get transcriptionUnavailable => 'Phiên âm không khả dụng';

  @override
  String get audioOutput => 'Đầu ra âm thanh';

  @override
  String get firmwareWarningTitle => 'Quan trọng: Đọc trước khi cập nhật';

  @override
  String get firmwareFormatWarning =>
      'Firmware này sẽ định dạng thẻ SD. Vui lòng đảm bảo tất cả dữ liệu ngoại tuyến đã được đồng bộ trước khi nâng cấp.\n\nNếu bạn thấy đèn đỏ nhấp nháy sau khi cài đặt phiên bản này, đừng lo lắng. Chỉ cần kết nối thiết bị với ứng dụng và nó sẽ chuyển sang màu xanh. Đèn đỏ có nghĩa là đồng hồ của thiết bị chưa được đồng bộ.';

  @override
  String get continueAnyway => 'Tiếp tục';

  @override
  String get tasksClearCompleted => 'Xóa hoàn thành';

  @override
  String get tasksSelectAll => 'Chọn tất cả';

  @override
  String tasksDeleteSelected(int count) {
    return 'Xóa $count nhiệm vụ';
  }

  @override
  String get tasksMarkComplete => 'Đã đánh dấu hoàn thành';

  @override
  String get appleHealthManageNote =>
      'Omi truy cập Apple Health thông qua framework HealthKit của Apple. Bạn có thể thu hồi quyền truy cập bất cứ lúc nào trong Cài đặt iOS.';

  @override
  String get appleHealthConnectCta => 'Kết nối với Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Ngắt kết nối Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Đã kết nối';

  @override
  String get appleHealthFeatureChatTitle => 'Trò chuyện về sức khỏe của bạn';

  @override
  String get appleHealthFeatureChatDesc => 'Hỏi Omi về số bước, giấc ngủ, nhịp tim và bài tập của bạn.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Quyền chỉ đọc';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi không bao giờ ghi vào Apple Health hoặc thay đổi dữ liệu của bạn.';

  @override
  String get appleHealthFeatureSecureTitle => 'Đồng bộ an toàn';

  @override
  String get appleHealthFeatureSecureDesc => 'Dữ liệu Apple Health của bạn được đồng bộ riêng tư vào tài khoản Omi.';

  @override
  String get appleHealthDeniedTitle => 'Truy cập Apple Health bị từ chối';

  @override
  String get appleHealthDeniedBody =>
      'Omi không có quyền đọc dữ liệu Apple Health của bạn. Bật tính năng này trong Cài đặt iOS → Quyền riêng tư & Bảo mật → Sức khỏe → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Vì sao bạn rời đi?';

  @override
  String get deleteFlowReasonSubtitle => 'Phản hồi của bạn giúp chúng tôi cải thiện Omi cho mọi người.';

  @override
  String get deleteReasonPrivacy => 'Lo ngại về quyền riêng tư';

  @override
  String get deleteReasonNotUsing => 'Không sử dụng đủ nhiều';

  @override
  String get deleteReasonMissingFeatures => 'Thiếu các tính năng tôi cần';

  @override
  String get deleteReasonTechnicalIssues => 'Quá nhiều vấn đề kỹ thuật';

  @override
  String get deleteReasonFoundAlternative => 'Đang dùng thứ khác';

  @override
  String get deleteReasonTakingBreak => 'Chỉ nghỉ một thời gian';

  @override
  String get deleteReasonOther => 'Khác';

  @override
  String get deletePauseInsteadTitle => 'Tạm dừng Omi thay vì xóa?';

  @override
  String get deletePauseInsteadSubtitle => 'Dừng ghi âm và giữ nguyên mọi thứ. Bạn có thể quay lại bất cứ lúc nào.';

  @override
  String get deletePauseRecordingLine =>
      'Việc ghi âm sẽ dừng. Sẽ không có nội dung mới nào được ghi lại khi bạn vắng mặt.';

  @override
  String get deletePauseKeepLine => 'Kỷ niệm, cuộc trò chuyện và ứng dụng của bạn vẫn được giữ nguyên.';

  @override
  String get deletePauseReturnLine =>
      'Bạn vẫn đăng nhập. Tiếp tục ghi âm bất cứ lúc nào. Gói đăng ký của bạn không thay đổi.';

  @override
  String get pauseOmiButton => 'Tạm dừng Omi';

  @override
  String get continueDeletingButton => 'Tiếp tục xóa';

  @override
  String get deleteFlowFeedbackTitle => 'Hãy chia sẻ thêm';

  @override
  String get deleteFlowFeedbackSubtitle => 'Điều gì sẽ khiến Omi phù hợp với bạn?';

  @override
  String get deleteFlowFeedbackHint => 'Tùy chọn — suy nghĩ của bạn giúp chúng tôi xây dựng sản phẩm tốt hơn.';

  @override
  String get deleteFlowConfirmTitle => 'Xóa tài khoản của bạn?';

  @override
  String get deleteFlowConfirmSubtitle => 'Không thể hoàn tác thao tác này, kể cả bộ phận hỗ trợ.';

  @override
  String get deleteConsequenceSubscription => 'Mọi gói đăng ký đang hoạt động sẽ bị hủy.';

  @override
  String get deleteConsequenceNoRecovery => 'Tài khoản của bạn không thể khôi phục — ngay cả bộ phận hỗ trợ.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Bạn có $count bản ghi vẫn đang xử lý. Xóa bây giờ sẽ làm mất những bản ghi đó.',
      one: 'Bạn có 1 bản ghi vẫn đang xử lý. Xóa bây giờ sẽ làm mất bản ghi đó.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Đăng nhập lại trong vòng $days ngày để khôi phục tài khoản.',
      one: 'Đăng nhập lại trong vòng 1 ngày để khôi phục tài khoản.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Nhập DELETE để xác nhận';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Xóa tài khoản vĩnh viễn';

  @override
  String get keepMyAccount => 'Giữ tài khoản của tôi';

  @override
  String get deleteAccountFailed => 'Không thể xóa tài khoản của bạn. Vui lòng thử lại.';

  @override
  String get planUpdate => 'Cập nhật gói';

  @override
  String get upgradeYourPlan => 'Nâng cấp gói của bạn';

  @override
  String get youAreOnAPaidPlan => 'Bạn đang sử dụng gói trả phí.';

  @override
  String get chatTitle => 'Trò chuyện';

  @override
  String get chatMessages => 'tin nhắn';

  @override
  String get unlimitedChatThisMonth => 'Tin nhắn trò chuyện không giới hạn tháng này';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used trong $limit ngân sách tính toán đã dùng';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used trong $limit tin nhắn đã dùng tháng này';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit đã dùng';
  }

  @override
  String get chatLimitReachedUpgrade => 'Đã đạt giới hạn trò chuyện. Nâng cấp để có thêm tin nhắn.';

  @override
  String get chatLimitReachedTitle => 'Đã đạt giới hạn trò chuyện';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Bạn đã sử dụng $used trong $limitDisplay của gói $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Đặt lại sau $count ngày';
  }

  @override
  String resetsInHours(int count) {
    return 'Đặt lại sau $count giờ';
  }

  @override
  String get resetsSoon => 'Sắp đặt lại';

  @override
  String get upgradePlan => 'Nâng cấp gói';

  @override
  String get billingMonthly => 'Hàng tháng';

  @override
  String get billingYearly => 'Hàng năm';

  @override
  String savePercent(int percent) {
    return 'Tiết kiệm ~$percent%';
  }

  @override
  String get popular => 'Phổ biến';

  @override
  String get currentPlan => 'Hiện tại';

  @override
  String neoSubtitle(int count) {
    return '$count câu hỏi mỗi tháng';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count câu hỏi mỗi tháng';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Trò chuyện: $used / $limit đã dùng tháng này';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Trò chuyện: $used đã dùng tháng này';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Trò chuyện: $used / $limit tin nhắn tháng này';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Trò chuyện: $used tin nhắn tháng này';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Bạn đã đạt giới hạn hàng tháng. Nâng cấp để tiếp tục trò chuyện với Omi không giới hạn.';

  @override
  String get voiceResponseAudio => 'Đọc to phản hồi của Omi';

  @override
  String get voiceResponseMode => 'Phản hồi bằng giọng nói';

  @override
  String get voiceResponseModeTitle => 'Khi nào đọc phản hồi';

  @override
  String get voiceResponseOff => 'Tắt';

  @override
  String get voiceResponseHeadphonesOnly => 'Chỉ tai nghe';

  @override
  String get voiceResponseAlways => 'Luôn luôn';

  @override
  String get agreeAndContinue => 'Đồng ý và tiếp tục';

  @override
  String get startVoiceRecording => 'Bắt đầu ghi âm giọng nói';

  @override
  String get startCallRecording => 'Bắt đầu ghi âm cuộc gọi';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Chế độ giọng nói';

  @override
  String get quickActionAskOmi => 'Hỏi Omi bất cứ điều gì';

  @override
  String get record => 'Ghi âm';

  @override
  String get stop => 'Dừng';

  @override
  String get recordWithPhoneMic => 'Ghi âm bằng micro điện thoại';

  @override
  String get recordWithPhoneMicSubtitle => 'Ghi âm và chuyển thành văn bản bằng micrô của điện thoại này';

  @override
  String get phoneCall => 'Cuộc gọi điện thoại';

  @override
  String get phoneCallSubtitle => 'Ghi âm cuộc gọi với phiên âm trực tiếp';

  @override
  String get searchActionItems => 'Tìm kiếm nhiệm vụ';

  @override
  String get selectActionItems => 'Chọn nhiều';

  @override
  String chooseExportDestination(int count) {
    return 'Xuất $count mục sang…';
  }

  @override
  String get bulkExportInProgress => 'Đang xuất…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Đã xuất $count sang $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Đã xuất $success trong $total sang $platform';
  }

  @override
  String get showCompletedTasks => 'Hiện đã hoàn thành';

  @override
  String get hideCompletedTasks => 'Ẩn đã hoàn thành';

  @override
  String get selectAllTasksMenu => 'Chọn tất cả';

  @override
  String get connectTaskAppToExport => 'Kết nối ứng dụng tác vụ trong Cài đặt để xuất';

  @override
  String get connectAction => 'Kết nối';

  @override
  String get deselectAllTasksMenu => 'Bỏ chọn tất cả';

  @override
  String get bulkExportAlreadyExported => 'Tất cả các tác vụ đã chọn đều đã được xuất';

  @override
  String get bulkDeleteFailed => 'Không thể xóa các tác vụ. Vui lòng thử lại.';

  @override
  String get deleteRecap => 'Xóa tóm tắt';

  @override
  String get deleteRecapConfirmTitle => 'Xóa tóm tắt này?';

  @override
  String get deleteRecapConfirmBody =>
      'Tóm tắt này sẽ bị xóa vĩnh viễn. Các cuộc trò chuyện gốc của ngày đó không bị ảnh hưởng.';

  @override
  String get deleteRecapAction => 'Xóa';

  @override
  String get recapDeletedSnackbar => 'Đã xóa tóm tắt';

  @override
  String get recapDeleteFailed => 'Không thể xóa tóm tắt. Vui lòng thử lại sau.';

  @override
  String get syncStatusBackedUp => 'Đã sao lưu';

  @override
  String get syncStatusBackingUp => 'Đang đồng bộ…';

  @override
  String get syncStatusWaiting => 'Đang chờ đồng bộ';

  @override
  String get syncStatusAutoUploadOff => 'Tự động tải lên đang tắt';

  @override
  String get autoUploadOffCustomStt =>
      'Tự động tải lên đang tắt vì bạn đang dùng nhà cung cấp phiên âm riêng. “Đồng bộ” gửi các bản ghi này đến Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Tự động tải lên đang tắt vì “Tự động đồng bộ” đang tắt. “Đồng bộ” gửi các bản ghi này đến Omi.';

  @override
  String get syncStatusRetrying => 'Không xử lý được — đang thử lại';

  @override
  String get syncStatusFailed => 'Tải lên thất bại';

  @override
  String get syncStatusFileUnavailable => 'Tệp không khả dụng';

  @override
  String get noRecordingsYet => 'Chưa có bản ghi nào';

  @override
  String get syncInProgress => 'Đang đồng bộ';

  @override
  String get syncStatusUploaded => 'Đã tải lên · đang xử lý trên Omi';

  @override
  String get deleteWhileProcessingTitle => 'Vẫn đang xử lý';

  @override
  String get deleteWhileProcessingMessage =>
      'Bản ghi này đã được tải lên và Omi đang xử lý. Xóa ở đây sẽ xóa bản sao trên điện thoại. Nếu xử lý thất bại, Omi không thể thử lại từ điện thoại này.';

  @override
  String get syncCardAllBackedUp => 'Tất cả bản ghi đã đồng bộ';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bản ghi sẵn sàng để đồng bộ',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Đang xử lý trên Omi…';

  @override
  String get syncCardWaitingInternet => 'Đang chờ kết nối Internet';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bản ghi cần chú ý',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Bản ghi được chuyển từ thiết bị của bạn sang điện thoại này và lưu trữ cục bộ, sau đó tải lên máy chủ của Omi, nơi chúng được phiên âm và chuyển thành cuộc trò chuyện.';

  @override
  String get syncStepUpload => 'Đồng bộ';

  @override
  String get syncStepUploadDesc => 'Bản ghi của bạn được gửi đến máy chủ của Omi';

  @override
  String get syncStepProcess => 'Chuyển lời';

  @override
  String get syncStepProcessDesc => 'Omi biến âm thanh thành một cuộc trò chuyện';

  @override
  String get syncStepBackedUp => 'Cuộc trò chuyện đã sẵn sàng';

  @override
  String get syncStepBackedUpDesc => 'Tìm trong mục Cuộc trò chuyện';

  @override
  String get syncFailureFootnote => 'Nếu xử lý thất bại, bản ghi sẽ tự động được thử lại trong lần đồng bộ tiếp theo.';

  @override
  String get syncStatusConversationCreated => 'Đã tạo cuộc trò chuyện';

  @override
  String get syncCardUploadingTitle => 'Đang tải lên Omi';

  @override
  String get syncCardDownloadingTitle => 'Đang tải xuống từ thiết bị của bạn';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'Trên thiết bị của bạn';

  @override
  String get syncStatusDownloadingFromDevice => 'Đang tải xuống từ thiết bị của bạn';

  @override
  String get noSyncedRecordingsYet => 'Chưa có bản ghi nào được đồng bộ';

  @override
  String get morePaymentMethodsComingSoon => 'Sắp có thêm phương thức thanh toán';

  @override
  String get syncProcessingBackgroundHint => 'Quá trình này tiếp tục chạy nền — bạn có thể rời khỏi màn hình này.';

  @override
  String get syncCardRateLimited => 'Đã đạt giới hạn sử dụng hợp lý — quá trình đồng bộ sẽ tự động tiếp tục';

  @override
  String get syncCardThrottlePaused => 'Đồng bộ hóa tạm dừng trong giây lát — sẽ tự động tiếp tục';

  @override
  String get syncCardBackendBusy => 'Tải lên đang tạm dừng';

  @override
  String get syncCardPausedOnPhone => 'Âm thanh của bạn được lưu trên điện thoại này.';

  @override
  String get unableToDetermineFirmwareVersion => 'Không thể xác định phiên bản firmware hiện tại';

  @override
  String get applyCodeToCurrentPlan => 'Áp dụng cho gói hiện tại';

  @override
  String get monthlyProCodeOnly => 'Mã này dành cho gói Omi Pro theo tháng.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Đã áp dụng mã cho gói hiện tại của bạn.',
        'refused': 'Không thể áp dụng mã này. Kiểm tra mã và gói được yêu cầu.',
        'conflict': 'Mã đã được dùng hoặc gói của bạn đã có ưu đãi giảm giá.',
        'rateLimited': 'Thử quá nhiều lần. Vui lòng chờ rồi thử lại sau.',
        'other': 'Không thể áp dụng mã. Vui lòng thử lại.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Mã khuyến mãi';

  @override
  String get enterPromoCode => 'Nhập mã khuyến mãi';

  @override
  String get invalidPromotionCode => 'Mã khuyến mãi không hợp lệ.';

  @override
  String get backgroundModeTitle => 'Chế độ nền';

  @override
  String get backgroundModeDescription => 'Giữ cho Omi của bạn tiếp tục ghi âm ngay cả khi ứng dụng đã đóng hoàn toàn.';

  @override
  String get backgroundModeUnavailable =>
      'Chế độ nền không khả dụng vì chưa có thiết bị tương thích nào được kết nối. Kết nối thiết bị Omi, OpenGlass hoặc Friend Pendant để sử dụng tính năng này.';

  @override
  String get regenerateRecap => 'Tạo lại tóm tắt';

  @override
  String get recapRegeneratedSnackbar => 'Đã tạo lại tóm tắt';

  @override
  String get recapRegenerateFailed => 'Không thể tạo lại tóm tắt. Vui lòng thử lại sau.';

  @override
  String get recapRegenerateCooldown => 'Vui lòng đợi vài giây trước khi tạo lại.';

  @override
  String get recapRegenerateNoConversations => 'Không có cuộc trò chuyện nào để tóm tắt cho ngày này.';

  @override
  String get syncCustomSttWarningTitle => 'Đồng bộ sử dụng phiên âm của Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'Bạn đang dùng nhà cung cấp phiên âm riêng. Đồng bộ các bản ghi này sẽ phiên âm chúng trên máy chủ của Omi và được tính vào giới hạn phiên âm của gói của bạn.';

  @override
  String get transcribeLaterTitle => 'Phiên âm sau';

  @override
  String get transcribeLaterDescription =>
      'Ghi âm ngay, phiên âm khi bạn muốn. Đến lúc đó, âm thanh vẫn ở trên điện thoại của bạn.';

  @override
  String get transcribeLaterNote =>
      'Hoạt động với micrô của điện thoại cùng các thiết bị Omi và Limitless. Âm thanh được giữ trên điện thoại của bạn cho đến khi bạn chọn tải lên.';

  @override
  String get transcribeLaterStorageFull =>
      'Điện thoại của bạn sắp hết dung lượng nên việc ghi âm đã tạm dừng. Hãy giải phóng dung lượng hoặc tải bản ghi lên, sau đó quá trình ghi âm sẽ tự động tiếp tục.';

  @override
  String get recordingMode => 'Chế độ ghi';

  @override
  String get captureModeLater => 'Sau';

  @override
  String get captureModeLiveDescription => 'Phiên âm theo thời gian thực khi bạn nói.';

  @override
  String get captureModeLaterDescription => 'Lưu âm thanh ngay bây giờ và phiên âm bất cứ khi nào bạn muốn.';

  @override
  String get unmute => 'Bật tiếng';

  @override
  String get newRecording => 'Ghi âm mới';

  @override
  String get transcribeLaterPaused => 'Đã tạm dừng — không ghi lại âm thanh';

  @override
  String get memoryThisDevice => 'Thiết bị này';

  @override
  String get memoryThisIphone => 'iPhone này';

  @override
  String get memoryThisPhone => 'Điện thoại này';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Cách sử dụng Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Hỏi Omi một câu';

  @override
  String get deviceOnboardingAskQuestionSubtitle => 'Nhấn nút một lần, nói câu hỏi của bạn, rồi nhấn lại khi xong';

  @override
  String get deviceOnboardingProcessingQuestion => 'Đang suy nghĩ…';

  @override
  String get deviceOnboardingListening => 'Đang lắng nghe…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Tắt thiết bị';

  @override
  String get deviceOnboardingTurnOnTitle => 'Bật thiết bị';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Giữ nút trong 3 giây';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Nhấn nút để bật lại';

  @override
  String get deviceOnboardingHoldButtonHint => 'Giữ chặt nút cho đến khi đèn tắt';

  @override
  String get deviceOnboardingStatusConnected => 'Đã kết nối';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Đã kết nối!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Đã ngắt kết nối';

  @override
  String get deviceOnboardingStatusTurningOff => 'Đang tắt…';

  @override
  String get deviceRecordingAfterSetup => 'Sau khi thiết lập, nhấn nút Omi hai lần để bắt đầu ghi âm.';

  @override
  String get deviceRecordingAutomatic => 'Luôn bật';

  @override
  String get deviceRecordingAutomaticHint => 'Omi tự động ghi âm.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Chúng tôi không thể xác nhận Omi có đang ghi âm hay không. Hãy kiểm tra kết nối và thử lại.';

  @override
  String get deviceRecordingChoiceTitle => 'Khi nào Omi nên ghi âm?';

  @override
  String get deviceRecordingOnDemand => 'Khi cần';

  @override
  String get deviceRecordingOnDemandHint =>
      'Khi điện thoại đã kết nối, nhấn nút trên Omi hai lần để bắt đầu hoặc tạm dừng ghi âm.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Tùy chỉnh nhấn đúp';

  @override
  String get deviceOnboardingEndConversation => 'Kết thúc cuộc trò chuyện';

  @override
  String get deviceOnboardingEndConversationDesc => 'Lưu cuộc trò chuyện này và bắt đầu cuộc trò chuyện mới';

  @override
  String get deviceOnboardingMuteUnmute => 'Tắt / Bật tiếng';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Bật hoặc tắt micrô';

  @override
  String get deviceOnboardingStarConversation => 'Gắn sao cuộc trò chuyện đang diễn ra';

  @override
  String get deviceOnboardingStarConversationDesc => 'Đánh dấu cuộc trò chuyện là quan trọng';

  @override
  String get deviceOnboardingSingleTapHint => 'Đó là nhấn một lần — hãy thử nhấn hai lần thật nhanh!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Thử ngay! Nhấn đúp lên Omi của bạn';

  @override
  String get deviceOnboardingContinue => 'Tiếp tục';

  @override
  String get deviceOnboardingFinish => 'Hoàn tất';

  @override
  String get deviceOnboardingIntroTitle => 'Tìm hiểu về Omi của bạn';

  @override
  String get deviceOnboardingIntroSubtitle => 'Hướng dẫn thực hành nhanh.';

  @override
  String get deviceOnboardingIntroDuration => 'Khoảng 2 phút';

  @override
  String quoteJumpToTime(String duration) {
    return 'Chuyển đến $duration';
  }

  @override
  String get quoteShowSources => 'Hiện nguồn';

  @override
  String get jumpToLatestMessage => 'Đi đến tin nhắn mới nhất';

  @override
  String get latest => 'Mới nhất';

  @override
  String get flashFirmware => 'Nạp firmware';

  @override
  String get pendantRecordingTitle => 'Đang ghi âm trên mặt dây chuyền';

  @override
  String get pendantRecordingNote =>
      'Mặt dây chuyền của bạn đang tự ghi âm. Các bản ghi được đồng bộ về điện thoại khi ứng dụng đang mở.';

  @override
  String get pendantSyncingRecordings => 'Đang đồng bộ các bản ghi từ mặt dây chuyền của bạn…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes phút đã lưu';
  }

  @override
  String get pendantStorageAlmostFull => 'Bộ nhớ của mặt dây chuyền sắp đầy — hãy giữ ứng dụng mở để đồng bộ.';

  @override
  String get connectRayBanMeta => 'Kết nối Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Sử dụng kính Ray-Ban Meta của bạn làm thiết bị ghi của Omi cho các cuộc trò chuyện và ngữ cảnh hình ảnh. Omi sẽ mở ứng dụng Meta AI để liên kết kính của bạn.';

  @override
  String get raybanMetaOpenMetaAI => 'Kết nối qua Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Hoàn tất kết nối trong ứng dụng Meta AI, sau đó quay lại đây.';

  @override
  String get raybanMetaCheckAgain => 'Kiểm tra lại';

  @override
  String get raybanMetaAllowCamera => 'Cho phép camera trên kính';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi sử dụng camera của kính để thêm ảnh vào các cuộc trò chuyện của bạn. Bạn có thể bỏ qua bước này và chỉ sử dụng âm thanh.';

  @override
  String get raybanMetaSkipForNow => 'Bỏ qua ngay bây giờ';

  @override
  String get raybanMetaAudioOnlyTitle => 'Chế độ chỉ âm thanh của Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Phiên bản Omi này có thể sử dụng micrô của kính qua Bluetooth. Chụp ảnh cần bản dựng dành cho nhà phát triển Meta của Omi.';

  @override
  String get raybanMetaMusicPauseNote =>
      'Nhạc trên điện thoại của bạn sẽ tạm dừng khi micrô của kính đang được sử dụng.';

  @override
  String get raybanMetaContinue => 'Tiếp tục';

  @override
  String get raybanMetaCapturePhoto => 'Chụp ảnh';

  @override
  String get raybanMetaPhotoRequested => 'Đã yêu cầu ảnh — ảnh sẽ xuất hiện trong cuộc trò chuyện của bạn.';

  @override
  String get raybanMetaMicrophoneReady => 'Micrô đã sẵn sàng';

  @override
  String get raybanMetaImageCaptureReady => 'Đã sẵn sàng chụp ảnh';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Không khả dụng ở chế độ chỉ âm thanh';

  @override
  String get raybanMetaCamera => 'Camera';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Lỗi khi kết nối với Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Bộ nhớ thiết bị';

  @override
  String deviceStoragePercentFull(int percent) {
    return 'Đã đầy $percent%';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return 'Đã dùng $used trong $total';
  }

  @override
  String deviceStorageFree(String free) {
    return 'Còn trống $free';
  }

  @override
  String get deviceStorageNearlyFull => 'Thiết bị gần đầy — đồng bộ để giải phóng dung lượng.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Không có kết nối — đang ghi cục bộ. Bản ghi sẽ được chép lại khi bạn trực tuyến trở lại.';

  @override
  String get dataEncryptedBanner =>
      'Dữ liệu của bạn được bảo mật mặc định bằng mã hóa mạnh, và bạn kiểm soát cách nó được lưu trữ và sử dụng.';

  @override
  String get sttModelAccuracy => 'Độ chính xác';

  @override
  String get whisperModelSizeBase => 'Cơ bản';

  @override
  String get cloudTranscription => 'Phiên âm đám mây';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Xóa mô hình';

  @override
  String get deleteOnDeviceModelConfirm => 'Xóa mô hình này?';

  @override
  String get onDeviceModelDownloaded => 'Đã tải xuống';

  @override
  String get sttModelFaster => 'Nhanh hơn';

  @override
  String get sttFilterAuto => 'Tự động';

  @override
  String get sttModelHigher => 'Cao hơn';

  @override
  String get whisperModelSizeLarge => 'Lớn';

  @override
  String get sttModelLower => 'Thấp hơn';

  @override
  String get whisperModelSizeMedium => 'Trung bình';

  @override
  String get onDeviceModelDeleted => 'Đã xóa mô hình';

  @override
  String get onDeviceModelDownloadFailed => 'Tải mô hình thất bại';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Không thể tải mô hình Whisper. Vui lòng thử lại.';

  @override
  String get onDeviceModelDownloadSuccess => 'Đã tải mô hình';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Đã tải mô hình Whisper thành công';

  @override
  String get onDeviceModelSize => 'Kích thước mô hình';

  @override
  String get sttNone => 'Không có';

  @override
  String get onDeviceTranscription => 'Phiên âm trên thiết bị';

  @override
  String get onDeviceTranscriptionDesc => 'Phiên âm được xử lý cục bộ trên thiết bị của bạn';

  @override
  String get sttModelSlower => 'Chậm hơn';

  @override
  String get whisperModelSizeSmall => 'Nhỏ';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Nhà cung cấp chuyển giọng nói thành văn bản';

  @override
  String get speechToTextProviderDesc => 'Chọn dịch vụ được sử dụng để phiên âm';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Tốc độ';

  @override
  String get whisperModelSizeTiny => 'Rất nhỏ';

  @override
  String get transcriptionLanguage => 'Ngôn ngữ phiên âm';

  @override
  String get transcriptionLanguageDesc => 'Chọn ngôn ngữ cho phiên âm giọng nói';

  @override
  String get whisperModel => 'Mô hình Whisper';

  @override
  String get whisperModelDesc => 'Chọn mô hình cho phiên âm trên thiết bị';

  @override
  String get downgradeToFreemiumTitle => 'Hạ cấp xuống gói miễn phí?';

  @override
  String get downgradeLimitationsHeading => 'Bạn sẽ gặp các hạn chế sau:';

  @override
  String get downgradeLimitBattery => 'Tiêu hao pin gấp 7 lần';

  @override
  String get downgradeLimitQuality => 'Chất lượng bản ghi giảm 30%';

  @override
  String get downgradeLimitDelay => 'Độ trễ 5-7 giây';

  @override
  String get downgradeLimitSpeakers => 'Không thể nhận diện người nói';

  @override
  String get downgradeAnyway => 'Vẫn hạ cấp';

  @override
  String get googleCalendarNotConnected => 'Chưa kết nối Lịch Google';

  @override
  String get googleCalendarConnectPrompt => 'Kết nối Lịch Google của bạn để liên kết cuộc trò chuyện với sự kiện lịch.';

  @override
  String linkedToEvent(String title) {
    return 'Đã liên kết với \"$title\"';
  }

  @override
  String get failedToLinkCalendarEvent => 'Không thể liên kết sự kiện lịch';

  @override
  String get thanksForYourFeedback => 'Cảm ơn phản hồi của bạn!';

  @override
  String get copyMessage => 'Sao chép tin nhắn';

  @override
  String get searchSettings => 'Tìm kiếm cài đặt';

  @override
  String get errorLoadingAudio => 'Lỗi khi tải âm thanh';

  @override
  String get rayBanMetaMicPickerTitle => 'Chọn micrô Ray-Ban Meta của bạn';

  @override
  String get rayBanMetaMicPickerDescription => 'Chọn micrô Bluetooth của kính. Nhạc sẽ tạm dừng khi Omi sử dụng micrô.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Không tìm thấy micrô Bluetooth. Hãy kết nối kính trong Cài đặt iPhone rồi thử lại.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Không thể tải micrô Bluetooth. Hãy kiểm tra Bluetooth đã bật rồi thử lại.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Không thể kết nối với micrô đó. Hãy đảm bảo micrô đã được kết nối trong Cài đặt iPhone.';

  @override
  String get syncStatusTooOld => 'Quá cũ để đồng bộ — Omi không thể chấp nhận';

  @override
  String get planSheetChooseYourPlan => 'Chọn gói phù hợp với bạn.';

  @override
  String get availableOnMacMobileWeb => 'Có sẵn trên Mac, di động và web';

  @override
  String get popularBadge => 'PHỔ BIẾN';

  @override
  String get worksOnDesktop => 'Hoạt động trên máy tính';

  @override
  String get noDesktopAccess => 'Không hoạt động trên máy tính';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months tháng / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Miễn phí $count tháng',
      one: 'Miễn phí 1 tháng',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi miễn phí, nhưng bản miễn phí có những giới hạn ảnh hưởng đến trải nghiệm của bạn:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Độ trễ 5-7 giây (không theo thời gian thực)';

  @override
  String get downgradeToFreemiumAction => 'Chuyển xuống bản miễn phí';

  @override
  String get getFreeUnlimitedAccess => 'Nhận Omi Pro miễn phí';

  @override
  String get shareDataForTraining => 'Chia sẻ dữ liệu để huấn luyện';

  @override
  String get yourRequestUnderReview => 'Yêu cầu của bạn đang được xem xét';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Cần cập nhật';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Cài đặt ứng dụng Omi mới nhất để tiếp tục sau khi di chuyển tài khoản.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Đang di chuyển';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Tài khoản của bạn đang được di chuyển. Các tính năng sản phẩm tạm dừng cho đến khi hoàn tất.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Tài khoản của bạn đang bảo trì sau khi hoàn tác di chuyển. Một số dữ liệu mới hơn có thể bị cô lập.';

  @override
  String get accountCutoverOpenStore => 'Mở cửa hàng';

  @override
  String chatScopeAbout(String title) {
    return 'Về: $title';
  }

  @override
  String get askAboutThisConversation => 'Hỏi về điều này';

  @override
  String get sendRawAudioToOmi => 'Gửi âm thanh thô đến Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Khi tắt tùy chọn này, bản sao âm thanh trực tiếp sẽ không còn được gửi cùng bản chép lời của nhà cung cấp. Câu hỏi bằng giọng nói và các tính năng khác vẫn có thể gửi âm thanh đến Omi.';

  @override
  String get findDevice => 'Tìm';

  @override
  String get diagnosticsShareFailed => 'Không thể chia sẻ chẩn đoán. Vui lòng thử lại.';

  @override
  String get appDisabledTitle => 'Ứng dụng này đã bị vô hiệu hoá và không thể cài đặt.';

  @override
  String get appDisabledWebhookFailures => 'Endpoint của nó lỗi liên tục trong 72 giờ nên việc gửi dữ liệu đã bị dừng.';

  @override
  String get appDisabledGeneric => 'Ứng dụng đã bị Omi vô hiệu hoá.';

  @override
  String get appDisabledOwnerHint => 'Hãy sửa endpoint trước — khi bật lại, mọi URL đã cấu hình sẽ được kiểm tra lại.';

  @override
  String get appReEnable => 'Bật lại';

  @override
  String get appReEnableFailedTitle => 'Không thể bật lại';

  @override
  String get appReEnableFailedBody => 'Không thể bật lại ứng dụng này. Vui lòng thử lại.';

  @override
  String appDisabledOn(String date) {
    return 'Đã vô hiệu hoá vào $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Lỗi gần nhất: $error.';
  }

  @override
  String get prerecordedTranscript => 'Đã ghi sẵn';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant vẫn đang ghi âm nên không thể chuyển âm thanh đã lưu. Nhấn nút trên Pendant để dừng ghi âm, sau đó đồng bộ lại.';

  @override
  String get pendantFullSyncBlocked =>
      'Bộ nhớ của Pendant đã đầy và nó vẫn đang ở chế độ ghi âm, nên không thể chuyển âm thanh đã lưu. Nhấn nút của Pendant để dừng ghi âm, sau đó đồng bộ lại.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Hồ sơ giọng nói của $name';
  }

  @override
  String get play => 'Phát';

  @override
  String get redo => 'Ghi âm lại';

  @override
  String get answerWithYourVoice => 'Trả lời bằng giọng nói của bạn:';

  @override
  String get speechProfileTopicLocation => 'Bạn sống ở đâu?';

  @override
  String get speechProfileTopicWork => 'Bạn làm công việc gì?';

  @override
  String get speechProfileTopicGoal => 'Mục tiêu dài hạn của bạn là gì?';

  @override
  String get transcriptionNoAudio => 'Bản ghi âm không nhận được âm thanh';

  @override
  String get tapPlusToStartRecording => 'Nhấn nút ghi âm để bắt đầu ghi âm';

  @override
  String get chatBlockTask => 'Nhiệm vụ';

  @override
  String get chatBlockGoal => 'Mục tiêu';

  @override
  String get chatBlockConversation => 'Cuộc trò chuyện';

  @override
  String get chatBlockMemory => 'Ký ức';

  @override
  String get chatBlockPerson => 'Người';

  @override
  String get chatBlockUndone => 'Đã hoàn tác';

  @override
  String get chatBlockUndoFailed => 'Không thể hoàn tác thay đổi này';

  @override
  String get chatBlockQuestion => 'Câu hỏi';

  @override
  String get chatBlockOpenInGoals => 'Mở trong Mục tiêu';

  @override
  String get chatBlockOpenConversation => 'Mở cuộc trò chuyện';

  @override
  String get chatBlockOpenInMemories => 'Mở trong Ký ức';

  @override
  String get chatBlockUnavailable => 'Không còn khả dụng';

  @override
  String get chatBlockRecommendedNextSteps => 'Các bước tiếp theo được đề xuất';

  @override
  String get couldNotLoadMemories => 'Không thể tải ký ức';

  @override
  String get couldNotLoadKnowledgeGraph => 'Không thể tải đồ thị tri thức';

  @override
  String get speechToTextUnavailableDesc =>
      'Hiện không thể chuyển giọng nói thành văn bản. Hãy kiểm tra kết nối internet và cài đặt nhận dạng giọng nói trên thiết bị rồi thử lại.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Để Omi biết đâu là giọng của bạn — hãy nói về bất cứ điều gì trong khoảng 5 giây.';

  @override
  String get home => 'Trang chủ';

  @override
  String get failedToUpdateBaselineStatus => 'Không thể cập nhật kỷ niệm này. Vui lòng thử lại.';

  @override
  String get unstarConversation => 'Bỏ gắn sao cuộc trò chuyện';

  @override
  String get moreOptions => 'Tùy chọn khác';

  @override
  String get filterByDate => 'Lọc theo ngày';

  @override
  String get memoryGraph => 'Đồ thị ký ức';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Giọng nói đã sẵn sàng để nhận diện',
        'saved_sample_awaiting_embedding': 'Đã lưu mẫu; vẫn cần xử lý giọng nói',
        'not_learned': 'Chưa học giọng nói',
        'other': 'Chưa rõ trạng thái giọng nói',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Gắn thẻ cả lời nói sau này của người nói này';

  @override
  String get updateSummaryWithNewNames => 'Cập nhật tóm tắt với tên mới';

  @override
  String get syncStatusUnsupportedAudio => 'Không đọc được âm thanh — không thể đồng bộ';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Bạn có thể giúp gì cho tôi?',
        'goal': 'Giúp tôi đặt mục tiêu',
        'activity': 'Tóm tắt hoạt động gần đây của tôi',
        'improve': 'Tôi có thể cải thiện như thế nào?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Tuần tới';

  @override
  String get clearSearch => 'Xóa tìm kiếm';

  @override
  String get filterBySpeaker => 'Lọc theo người nói';

  @override
  String get notNow => 'Để sau';

  @override
  String get discard => 'Hủy bỏ';

  @override
  String get keepEditing => 'Tiếp tục chỉnh sửa';

  @override
  String get discardChangesTitle => 'Hủy bỏ thay đổi?';

  @override
  String get discardChangesMessage => 'Các thay đổi chưa lưu của bạn sẽ bị mất.';

  @override
  String get pause => 'Tạm dừng';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Xóa $count cuộc trò chuyện?',
      one: 'Xóa 1 cuộc trò chuyện?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Các nhiệm vụ, bản ghi âm và kỷ niệm liên quan cũng sẽ bị xóa. Những kỷ niệm bạn đã viết hoặc chỉnh sửa sẽ được giữ lại.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã xóa $count cuộc trò chuyện',
      one: 'Đã xóa 1 cuộc trò chuyện',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã chuyển $count cuộc trò chuyện',
      one: 'Đã chuyển 1 cuộc trò chuyện',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Không thể chuyển các cuộc trò chuyện';

  @override
  String discardedConversationTitle(String duration) {
    return 'Đã loại bỏ · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Các cuộc trò chuyện bạn ghi âm sẽ hiển thị ở đây. Nhấn nút ghi âm trên Trang chủ để ghi cuộc đầu tiên.';

  @override
  String get conversationMap => 'Bản đồ cuộc trò chuyện';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count cuộc trò chuyện',
      one: '1 cuộc trò chuyện',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nhiệm vụ',
      one: '1 nhiệm vụ',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Lùi 10 giây';

  @override
  String get skipForward10Seconds => 'Tiến 10 giây';

  @override
  String get failedToShareRecap => 'Không thể chia sẻ bản tóm tắt';

  @override
  String get captureOfflineBuffering => 'Ngoại tuyến, đang lưu tạm';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Ngoại tuyến, đang lưu tạm · $minutes phút';
  }

  @override
  String get memoryDetailsTitle => 'Ký ức';

  @override
  String get editMemoryTitle => 'Sửa ký ức';

  @override
  String get newMemoryTitle => 'Ký ức mới';

  @override
  String get memoryReadOnlyHint => 'Ký ức này được lưu làm lịch sử và không thể chỉnh sửa.';

  @override
  String get openConversation => 'Mở cuộc trò chuyện';

  @override
  String get memoryGraphTitle => 'Biểu đồ ký ức';

  @override
  String get memoryReviewTitle => 'Những điều tôi biết hôm nay';

  @override
  String get memoryReviewRight => 'Đúng';

  @override
  String get memoryReviewWrong => 'Sai';

  @override
  String get memoryReviewFix => 'Sửa';

  @override
  String get memoryReviewConfirmed => 'Đã xác nhận.';

  @override
  String get memoryReviewDropped => 'Đã xóa khỏi kỷ niệm của bạn.';

  @override
  String get memoryReviewUpdated => 'Đã cập nhật.';

  @override
  String get memoryReviewSaveFailed => 'Không thể lưu, hãy thử lại';

  @override
  String get indentTask => 'Thụt lề';

  @override
  String get outdentTask => 'Giảm thụt lề';

  @override
  String get goalDeleted => 'Đã xóa mục tiêu';

  @override
  String get sharedTasksAcceptFailed => 'Không thể nhận các việc này. Có thể bạn đã nhận lượt chia sẻ này rồi.';

  @override
  String get pausePlayback => 'Tạm dừng';

  @override
  String get deleteSample => 'Xóa mẫu';

  @override
  String get deletePersonTitle => 'Xóa người này?';

  @override
  String get deletePersonLabel => 'Xóa người';

  @override
  String get noPeopleYet => 'Chưa có ai';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Xóa $count việc?',
      one: 'Xóa 1 việc?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count việc',
      one: '1 việc',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Bạn có $count việc chưa hoàn thành',
      one: 'Bạn có 1 việc chưa hoàn thành',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã thêm $count việc vào danh sách',
      one: 'Đã thêm 1 việc vào danh sách',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Thêm $count việc',
      one: 'Thêm 1 việc',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count việc',
      one: '1 việc',
    );
    return '$name đã chia sẻ $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Đã xuất sang $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Hạn $date';
  }

  @override
  String get linkEvent => 'Liên kết sự kiện';

  @override
  String get noCalendarEventsNearby => 'Không tìm thấy sự kiện lịch nào vào khoảng thời gian này.';

  @override
  String get suggestedEvent => 'Đề xuất';

  @override
  String get openInGoogleCalendar => 'Mở trong Google Lịch';

  @override
  String get shareWithAttendees => 'Chia sẻ với người tham dự';

  @override
  String get unlinkCalendarEvent => 'Hủy liên kết sự kiện lịch';

  @override
  String meetingNotesSubject(String title) {
    return 'Ghi chú: $title';
  }

  @override
  String get previousResult => 'Kết quả trước';

  @override
  String get nextResult => 'Kết quả tiếp theo';

  @override
  String get playFromHere => 'Phát từ đây';

  @override
  String get shareConversationQuestion => 'Chia sẻ cuộc trò chuyện?';

  @override
  String get conversationTasksEmptyMessage => 'Các công việc từ cuộc trò chuyện này sẽ hiển thị ở đây.';

  @override
  String get noPendingTasks => 'Không có công việc đang chờ';

  @override
  String nCompleted(int count) {
    return '$count đã hoàn thành';
  }

  @override
  String get identifySpeaker => 'Xác định người nói';

  @override
  String get couldNotLoadCheckout => 'Không thể tải trang thanh toán. Hãy kiểm tra kết nối và thử lại.';

  @override
  String get phoneFreeCallLimitReached =>
      'Đã đạt giới hạn cuộc gọi miễn phí hằng tháng. Giới hạn sẽ đặt lại vào tháng sau.';

  @override
  String get couldNotLoadImportHistory => 'Không thể tải lịch sử nhập';

  @override
  String get phoneCallButton => 'Gọi';

  @override
  String get searchContacts => 'Tìm danh bạ';

  @override
  String get phoneContactsAccessTitle => 'Cho phép truy cập danh bạ';

  @override
  String get phoneSelectCountryTitle => 'Chọn quốc gia';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Chưa có số đã xác minh';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Xác minh số của bạn để gọi qua Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Không thể xóa số này';

  @override
  String get forgetDeviceConfirmTitle => 'Quên thiết bị?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi sẽ ngừng kết nối với thiết bị này.';

  @override
  String get deviceForgottenMessage => 'Đã quên thiết bị';

  @override
  String get unpairDeviceConfirmTitle => 'Hủy ghép nối thiết bị?';

  @override
  String get rollBack => 'Khôi phục';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Chẩn đoán thiết bị Omi';

  @override
  String get diagnosticsFailBadge => 'Thất bại';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'kết nối lại sau $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}ng';
  }

  @override
  String durationAgo(String duration) {
    return '$duration trước';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Theo ngôn ngữ chính của bạn';

  @override
  String get creatorPayouts => 'Thanh toán cho nhà sáng tạo';

  @override
  String get sttLanguageOverride => 'Ghi đè';

  @override
  String get sttUsePrimaryLanguage => 'Dùng ngôn ngữ chính';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Nhà cung cấp này không hỗ trợ $language, nên dùng $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'RAM phát hiện: $ram GB. Tối thiểu khuyến nghị: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Mẫu máy phát hiện: $model (cũ hơn iPhone XS). Nhận dạng trên thiết bị có thể chậm hơn.';
  }

  @override
  String get copyLogs => 'Sao chép nhật ký';

  @override
  String get openProviderDocs => 'Mở tài liệu';

  @override
  String get getApiKey => 'Lấy khóa API';

  @override
  String get showApiKey => 'Hiện khóa API';

  @override
  String get hideApiKey => 'Ẩn khóa API';

  @override
  String removeVocabularyWord(String word) {
    return 'Xóa $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count từ',
      one: '1 từ',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Còn $remaining/$limit cuộc gọi miễn phí trong tháng này';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Còn $remaining/$limit cuộc gọi miễn phí trong tháng này · tối đa $minutes phút mỗi cuộc';
  }

  @override
  String get appCreators => 'Nhà sáng tạo ứng dụng';

  @override
  String get homeScreen => 'Màn hình chính';

  @override
  String get phoneCalls => 'Cuộc gọi điện thoại';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Bỏ qua âm thanh im lặng trước khi chuyển giọng nói thành văn bản để giảm chi phí.';

  @override
  String get flashCustomFirmware => 'Cài firmware tùy chỉnh';

  @override
  String get flashCustomFirmwareDescription => 'Cài các bản firmware tùy chỉnh';

  @override
  String get selectFirmwareZip => 'Chọn tệp ZIP firmware';

  @override
  String get customFirmwareWarning =>
      'Firmware tùy chỉnh có thể làm hỏng thiết bị. Hãy chắc chắn đây là bản firmware Omi hợp lệ và không ngắt kết nối trong khi cập nhật.';

  @override
  String get firmwareFlashed => 'Đã cài firmware';

  @override
  String get deviceWillRestart => 'Thiết bị sẽ khởi động lại.';

  @override
  String get exportFailedTryAgain => 'Xuất dữ liệu thất bại. Vui lòng thử lại.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Thiết bị: $deviceName';
  }

  @override
  String get keepSubscription => 'Giữ gói đăng ký';

  @override
  String get couldNotLoadPage => 'Không thể tải trang này. Hãy kiểm tra kết nối và thử lại.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Bước $current/$total';
  }

  @override
  String get sharedTasksLinkExpired => 'Không tìm thấy các nhiệm vụ được chia sẻ này hoặc liên kết đã hết hạn.';

  @override
  String get sharedTasksUnknownSender => 'Ai đó';

  @override
  String get allow => 'Cho phép';

  @override
  String get permissionAllowed => 'Đã cho phép';

  @override
  String get permissionBlockedHint => 'Đã tắt trong Cài đặt. Hãy cho phép ở đó để sử dụng.';

  @override
  String get useDifferentAccount => 'Dùng tài khoản khác';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Bước $current/$total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Hãy để Omi chạy vài ngày. Các cuộc trò chuyện, kỷ niệm và việc cần làm của bạn sẽ bắt đầu được điền vào.';

  @override
  String get cantFindDeviceHint =>
      'Không tìm thấy thiết bị? Hãy đảm bảo thiết bị đang bật và ở gần điện thoại, rồi quét lại.';

  @override
  String get scanAgain => 'Quét lại';

  @override
  String get howToPair => 'Cách ghép nối';

  @override
  String get contactSupportAction => 'Liên hệ hỗ trợ';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName đang ngoại tuyến. Nhấn nút trên thiết bị để đánh thức rồi thử lại.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Pin $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'Cập nhật firmware OmiGlass';

  @override
  String get deviceConnecting => 'Đang kết nối…';

  @override
  String get recordOptionsTip => 'Mẹo: nhấn vào mũi tên trên nút ghi âm để ghi âm cuộc gọi điện thoại.';

  @override
  String get firmwareUpdateFailedTitle => 'Cập nhật thất bại';

  @override
  String get firmwareUpdateFailedMessage =>
      'Bản cập nhật chưa hoàn tất. Thiết bị vẫn dùng firmware hiện tại và an toàn để sử dụng. Hãy sạc và để gần điện thoại, rồi thử lại.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Không tải được bản cập nhật và thiết bị không bị thay đổi. Hãy kiểm tra kết nối internet rồi thử lại.';

  @override
  String get firmwareBatteryUnavailable =>
      'Chưa có thông tin mức pin. Hãy đợi một lát và kết nối lại nếu tình trạng này vẫn tiếp diễn.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Pin đang ở mức $level%. Hãy sạc thiết bị lên ít nhất 30% trước khi cập nhật.';
  }

  @override
  String get startUpdate => 'Bắt đầu cập nhật';

  @override
  String get otaNotSupported => 'Không thể cập nhật firmware này qua Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Không thể kết nối với $deviceName. Hãy bật thiết bị và để gần, rồi thử lại.';
  }

  @override
  String get otaUpdateUnavailable => 'Bản cập nhật này hiện chưa có. Hãy thử lại sau.';

  @override
  String get otaStarting => 'Đang bắt đầu cập nhật…';

  @override
  String get otaStartFailed => 'Không thể bắt đầu cập nhật. Hãy kiểm tra tên và mật khẩu Wi-Fi rồi thử lại.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName đang khởi động lại với firmware mới.';
  }

  @override
  String get otaUpdateCancelled => 'Đã hủy cập nhật';

  @override
  String get cancelUpdate => 'Hủy cập nhật';

  @override
  String get otaKeepNearby => 'Trong khi cập nhật, hãy bật thiết bị, để gần và không đóng ứng dụng.';

  @override
  String get otaWifiConnecting => 'Đang kết nối Wi-Fi…';

  @override
  String get otaWifiConnected => 'Đã kết nối Wi-Fi';

  @override
  String get otaWifiFailed => 'Không thể kết nối Wi-Fi. Hãy kiểm tra tên mạng và mật khẩu.';

  @override
  String get otaDownloadFailed => 'Tải firmware thất bại. Hãy kiểm tra kết nối Wi-Fi rồi thử lại.';

  @override
  String get otaInstallFailed => 'Cài đặt thất bại. Thiết bị vẫn dùng firmware hiện tại.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName đã được cập nhật và sẽ tự khởi động lại.';
  }

  @override
  String get showPassword => 'Hiện mật khẩu';

  @override
  String get hidePassword => 'Ẩn mật khẩu';

  @override
  String get appNotFoundOrRemoved => 'Ứng dụng này không còn khả dụng';

  @override
  String get startupFailedTitle => 'Omi không thể khởi động';

  @override
  String get startupFailedMessage =>
      'Đã xảy ra sự cố khi Omi đang khởi động. Hãy kiểm tra kết nối của bạn, sau đó thử lại.';

  @override
  String get startupFailedConfigMessage =>
      'Bản dựng Omi này gặp sự cố cấu hình. Đây không phải là sự cố với thiết bị của bạn. Hãy liên hệ hỗ trợ và đính kèm thông tin chi tiết bên dưới.';

  @override
  String get discardRecordingTitle => 'Hủy bỏ bản ghi âm?';

  @override
  String get discardRecordingMessage => 'Mẫu giọng nói của bạn chưa được lưu. Nếu bạn rời đi bây giờ, nó sẽ bị hủy.';

  @override
  String get keepRecording => 'Tiếp tục ghi âm';

  @override
  String get view => 'Xem';

  @override
  String appDataAccessTitle(String appName) {
    return 'Cho phép $appName truy cập?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName sẽ nhận các cuộc trò chuyện, ký ức và bản ghi âm của bạn trên máy chủ của nhà phát triển. Omi không chịu trách nhiệm về cách dữ liệu đó được sử dụng ở đó.';
  }

  @override
  String appDisabledNamed(String appName) {
    return 'Đã tắt $appName';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count đánh giá',
      one: '1 đánh giá',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Ảnh chụp màn hình $index/$total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Trò chuyện với $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Cài đặt $appName';
  }

  @override
  String get appOptions => 'Tùy chọn ứng dụng';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Bạn vẫn có quyền truy cập đến hết kỳ thanh toán hiện tại.';

  @override
  String get chatSendMessage => 'Gửi tin nhắn';

  @override
  String get chatAddAttachment => 'Thêm tệp đính kèm';

  @override
  String get removeAttachment => 'Xóa tệp đính kèm';

  @override
  String get chatRemoveSelectedText => 'Xóa đoạn trích dẫn';

  @override
  String get chatOfflineHint => 'Bạn đang ngoại tuyến. Hãy kết nối lại để gửi tin nhắn.';

  @override
  String get chatReplyFailed => 'Omi không thể trả lời. Hãy kiểm tra kết nối và thử lại.';

  @override
  String disableAppNamed(String appName) {
    return 'Tắt $appName';
  }

  @override
  String get whatWentWrong => 'Có vấn đề gì?';

  @override
  String get selectAReason => 'Chọn lý do';

  @override
  String get submit => 'Gửi';

  @override
  String get feedbackReasonTooVerbose => 'Quá dài dòng';

  @override
  String get feedbackReasonIncorrect => 'Sai hoặc bịa đặt';

  @override
  String get feedbackReasonNotHelpful => 'Không hữu ích hoặc không liên quan';

  @override
  String get feedbackReasonIgnoredInstructions => 'Không làm theo hướng dẫn';

  @override
  String get additionalFeedbackOptional => 'Phản hồi thêm (không bắt buộc)';

  @override
  String get helpful => 'Hữu ích';

  @override
  String daySummaryForDate(String date) {
    return 'Tóm tắt ngày · $date';
  }

  @override
  String get chatStarterYesterday => 'Hôm qua tôi đã làm gì?';

  @override
  String get chatStarterDoDifferently => 'Hôm nay tôi có thể làm gì khác đi?';

  @override
  String get chatStarterTeachMe => 'Bạn có thể dạy tôi điều gì mới không?';

  @override
  String get thinking => 'Đang suy nghĩ';

  @override
  String get couldNotLoadWhatsNew => 'Không tải được nội dung mới';

  @override
  String get githubRepositoryUrl => 'URL kho GitHub';

  @override
  String get githubRepositoryUrlHint => 'Liên kết đến kho mã nguồn của ứng dụng';

  @override
  String get triggerEvents => 'Sự kiện kích hoạt';

  @override
  String get noAppsInCategoryYet => 'Chưa có ứng dụng nào trong danh mục này';

  @override
  String get scopes => 'Phạm vi';

  @override
  String get aiAppGeneratorBannerTitle => 'Tạo ứng dụng bằng AI chỉ với một chạm';

  @override
  String get refreshManifest => 'Làm mới manifest';

  @override
  String versionLabel(String version) {
    return 'Phiên bản $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ người dùng';
  }

  @override
  String get discovery => 'Khám phá';

  @override
  String get chatBlockShowMore => 'Xem thêm';

  @override
  String get chatBlockShowLess => 'Thu gọn';

  @override
  String get triggerEvent => 'Sự kiện kích hoạt';

  @override
  String get webhookUrl => 'URL webhook';

  @override
  String get appHomeUrl => 'URL trang chủ ứng dụng';

  @override
  String get authUrl => 'URL xác thực';

  @override
  String get setupCompletedUrl => 'URL hoàn tất thiết lập';

  @override
  String get chatToolsManifestUrl => 'URL manifest công cụ trò chuyện';

  @override
  String get invalidWebhookUrlError => 'Vui lòng nhập URL webhook hợp lệ';

  @override
  String get githubRepositoryUrlRequired => 'Bắt buộc nhập URL kho GitHub';

  @override
  String get removeScreenshot => 'Xóa ảnh chụp màn hình';

  @override
  String get addScreenshot => 'Thêm ảnh chụp màn hình';

  @override
  String get aiGenRegenerateIcon => 'Tạo lại biểu tượng';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ứng dụng',
      one: '1 ứng dụng',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Tạo mô tả';

  @override
  String get selectImageFileTitle => 'Chọn tệp hình ảnh';

  @override
  String get selectThumbnailImageTitle => 'Chọn hình thu nhỏ';

  @override
  String get appIdNotFoundError => 'Không tìm thấy ID ứng dụng';

  @override
  String get manifestRefreshedSuccess => 'Đã làm mới manifest thành công';

  @override
  String get manifestRefreshFailed => 'Không thể làm mới manifest';

  @override
  String get captureRecordingsSheetTitle => 'Các bản ghi của cuộc trò chuyện này';

  @override
  String get captureRecordingSeparate => 'Tách…';

  @override
  String get captureRecordingSeparateTitle => 'Tách bản ghi này?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording sẽ hiển thị như một cuộc trò chuyện riêng và sẽ không được nhóm với sự kiện này nữa.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Tách';

  @override
  String get captureRecordingSeparateFailed => 'Không thể tách. Hãy thử lại.';

  @override
  String get captureRecordingOpenFailed => 'Không thể mở bản ghi này.';

  @override
  String get captureRecordingViewing => 'Bạn đang xem bản ghi này';

  @override
  String captureRecordedBy(String devices) {
    return 'Được ghi bởi $devices';
  }

  @override
  String get captureSourceDesktop => 'Máy tính';

  @override
  String get renameConversation => 'Đổi tên';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bản ghi',
      one: '1 bản ghi',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Mặt dây chuyền';

  @override
  String get conversationDeveloperTools => 'Công cụ nhà phát triển trong cuộc trò chuyện';

  @override
  String get conversationDeveloperToolsDescription =>
      'Hiển thị Sao chép ID cuộc trò chuyện và Thử prompt trong menu cuộc trò chuyện';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count người khác',
      many: '$count người khác',
      few: '$count người khác',
      one: '1 người khác',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Ghi âm & Phiên âm';

  @override
  String get notificationsAndDisplay => 'Thông báo & Hiển thị';

  @override
  String get helpAndAbout => 'Trợ giúp & Giới thiệu';

  @override
  String get speakerTagPromptTitle => 'Giúp Omi nhận ra giọng nói';

  @override
  String get speakerTagPromptIsThisYou => 'Đây có phải là bạn không?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Đây có phải là $name không?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Đây là ai?';

  @override
  String get speakerTagPromptThatsMe => 'Đó là tôi';

  @override
  String get speakerTagPromptNotMe => 'Không phải tôi';

  @override
  String get speakerTagPromptSomeoneNew => 'Người mới';

  @override
  String get speakerTagPromptDontKnow => 'Người tôi không quen';

  @override
  String get speakerTagPromptNotSure => 'Không chắc';

  @override
  String get speakerTagPromptPlayClip => 'Phát đoạn âm thanh';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Ghi nhớ giọng của những người bạn đặt tên';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi lưu một mẫu giọng ngắn để nhận ra họ vào lần sau. Bạn có thể thay đổi điều này bất cứ lúc nào trong Cài đặt.';

  @override
  String get speakerTagPromptThanks => 'Cảm ơn bạn! Omi sẽ nhận ra giọng nói tốt hơn.';

  @override
  String get speakerTagPromptNameHint => 'Tên của họ';

  @override
  String get speakerTagPromptClipUnavailable => 'Không thể phát đoạn âm thanh này';

  @override
  String get speakerTagPromptAnswerFailed => 'Không thể lưu. Vui lòng thử lại.';

  @override
  String get voiceSettingsAskToTag => 'Nhắc tôi gắn thẻ giọng nói';

  @override
  String get voiceSettingsAskToTagSubtitle =>
      'Thỉnh thoảng, Omi sẽ hỏi ai đã nói trong các cuộc trò chuyện gần đây của bạn';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Khi bạn đặt tên cho ai đó, Omi lưu một mẫu giọng ngắn để nhận ra họ vào lần sau';

  @override
  String get leaveBlank => 'Để trống';

  @override
  String get mcpOAuthSetup =>
      'Trên claude.ai, thêm trình kết nối tùy chỉnh và dán URL máy chủ. Nếu Claude yêu cầu OAuth Client ID nâng cao, hãy dùng giá trị bên dưới và để trống phần bí mật — không bao giờ dùng khóa API MCP của bạn làm bí mật OAuth.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Thêm vào ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'Trên Claude Desktop → Settings → Connectors, thêm trình kết nối tùy chỉnh và dán URL máy chủ. Nếu Claude yêu cầu OAuth Client ID nâng cao, hãy dùng giá trị bên dưới và để trống phần bí mật — không bao giờ dùng khóa API MCP của bạn làm bí mật OAuth.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Bản chép âm không khả dụng, quá trình ghi âm tiếp tục trên thiết bị và sẽ được xử lý sau';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Bản chép âm đang chờ $pending/$total';
  }

  @override
  String get captureSourceCall => 'Cuộc gọi';

  @override
  String get captureSourcePhoneMic => 'Micro điện thoại';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Tiếp tục';

  @override
  String get finish => 'Kết thúc';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Mặt dây chuyền tạm dừng · tiếp tục khi bạn xong';

  @override
  String get pendantIsListeningTitle => 'Mặt dây chuyền của bạn đang lắng nghe';

  @override
  String get oneSourceAtATime => 'Omi chỉ ghi âm từ một nguồn mỗi lúc.';

  @override
  String get recordWithPhoneInstead => 'Chuyển sang ghi âm bằng điện thoại';

  @override
  String get pendantPausesUntilYouFinish => 'Mặt dây chuyền tạm dừng đến khi bạn xong';

  @override
  String get pendantPausesDuringCall => 'Mặt dây chuyền tạm dừng trong cuộc gọi';

  @override
  String get keepUsingPendant => 'Tiếp tục dùng mặt dây chuyền';

  @override
  String get recordWith => 'Ghi âm bằng';

  @override
  String get moreWaysToRecord => 'Thêm cách ghi âm';

  @override
  String get openCall => 'Mở cuộc gọi';

  @override
  String get captureRecoveryBannerTitle => 'Omi không gửi âm thanh';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Dừng Transcribe Later trên mặt dây trước khi ghi âm bằng điện thoại.';

  @override
  String get captureNotTranscribing => 'Không phiên âm';

  @override
  String get captureAudioSavedTranscribesLater => 'Đã lưu âm thanh, phiên âm sau';

  @override
  String get captureBannerTryReconnect => 'Thử kết nối lại';

  @override
  String get captureBannerRetrySync => 'Thử đồng bộ lại';

  @override
  String get captureWedgeBleExplanation =>
      'Kết nối Bluetooth với Omi của bạn đã bị gián đoạn nên âm thanh không tới ứng dụng. Omi vẫn tiếp tục ghi âm trên thiết bị và sẽ đồng bộ khi kết nối được khôi phục. Thử lại sẽ kết nối lại đường truyền; nếu vẫn tiếp tục thất bại, hãy kiểm tra thiết bị của bạn trong Cài đặt > Thiết bị.';

  @override
  String get captureConnecting => 'Đang kết nối…';

  @override
  String get captureNoAudioDetail => 'Mặt dây đang được kết nối, nhưng không có âm thanh nào tới điện thoại của bạn';

  @override
  String get captureIngressNeedsReconnect => 'Âm thanh không đến ứng dụng — kết nối lại Omi của bạn';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Ứng dụng không còn nhận được âm thanh từ thiết bị Omi và không thể khôi phục kết nối tự động. Hãy ngắt kết nối rồi kết nối lại thiết bị — trong cài đặt thiết bị hoặc bằng cách tắt rồi bật nó. Âm thanh đã lưu trên thiết bị sẽ được đồng bộ sau.';

  @override
  String get captureStillRecording => 'Vẫn đang ghi âm';

  @override
  String get captureMicInUseElsewhere => 'Ứng dụng khác đang dùng micrô';

  @override
  String get captureMicInterruptedDetail =>
      'Một cuộc gọi hoặc ứng dụng khác đang dùng micrô nên Omi hiện không nghe được. Omi sẽ tự tiếp tục khi micrô rảnh. Mọi thứ đã ghi trước đó vẫn an toàn.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Không thể kết nối dịch vụ chuyển giọng nói thành văn bản tùy chỉnh của bạn. Omi giữ âm thanh trên điện thoại này và sẽ gửi khi dịch vụ hoạt động trở lại. Không có gì bị mất.';

  @override
  String get captureStarting => 'Đang bắt đầu…';

  @override
  String get capturePhoneStorageFull => 'Bộ nhớ điện thoại đầy';

  @override
  String get captureStorageAlmostFull => 'Bộ nhớ gần đầy';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name và những người khác';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Nghe câu trả lời của Omi';

  @override
  String get deviceOnboardingVoiceReplySample =>
      'Tôi hiểu rồi. Cuộc họp tiếp theo của bạn bắt đầu sau hai mươi phút nữa.';

  @override
  String get deviceOnboardingAllSetTitle => 'Bạn đã sẵn sàng';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Nhấn vào một hàng để xem lại hoặc thay đổi.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'Khi bạn hỏi bằng nút, Omi có thể đọc to câu trả lời của nó.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Nghe câu trả lời cuối cùng của bạn';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Đang phát câu trả lời cuối cùng của bạn...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Qua $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Qua loa điện thoại';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Thông qua đầu ra âm thanh hiện tại';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Câu trả lời vẫn ở trên màn hình. Không có gì được nói.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Riêng tư. Chỉ nói qua AirPods, Bluetooth hoặc tai nghe có dây.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription => 'Sử dụng loa điện thoại khi không kết nối tai nghe.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi sẽ giữ im lặng. Câu trả lời vẫn xuất hiện trong ứng dụng.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device đã kết nối. Omi sẽ phát biểu tại đây.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Không có tai nghe được kết nối. Omi giữ im lặng cho đến khi bạn kết nối.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Phát qua $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Phát to qua loa điện thoại.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Bạn có thể thay đổi điều này bất cứ lúc nào trong $settings > $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Phát lại chuyến tham quan này bất cứ lúc nào trong $settings > $deviceSettings > $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Tai nghe';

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
  String get usageMinutes => 'phút';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Nhiệm vụ';

  @override
  String get usageMonth => 'Tháng này';

  @override
  String get usageYear => 'Năm nay';

  @override
  String get usageAll => 'Tất cả thời gian';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Giao diện';

  @override
  String get appearanceSystem => 'Hệ thống';

  @override
  String get appearanceLight => 'Sáng';

  @override
  String get appearanceDark => 'Tối';

  @override
  String get chatDiscardRecording => 'Hủy bỏ';

  @override
  String get voiceQuestionNoSpeech => 'Không nghe rõ — hãy thử lại';

  @override
  String get siriIndexSetting => 'Use Omi with Siri & Apple Intelligence';

  @override
  String get siriIndexSettingDescription =>
      'Allow Siri to find your conversations, memories, and tasks on this device. Turning this off removes them from Apple search.';

  @override
  String get sendToSupport => 'Gửi cho bộ phận hỗ trợ';

  @override
  String get deviceDiagnosticsUploadDescription =>
      'Xem lại dữ liệu chẩn đoán JSON bên dưới. Dữ liệu gồm mã thiết bị, lịch sử kết nối, pin, firmware và sự kiện Bluetooth. Không có âm thanh hay bản chép lời.';

  @override
  String get deviceDiagnosticsTicket => 'Mã hỗ trợ';

  @override
  String get deviceDiagnosticsUploadFailed => 'Không thể gửi dữ liệu chẩn đoán. Vui lòng thử lại.';

  @override
  String get feedbackGiveFeedback => 'Gửi phản hồi';

  @override
  String get feedbackAllGood => 'Mọi thứ đều ổn';

  @override
  String get feedbackChatWithUs => 'Thêm chi tiết? Nhắn tin với chúng tôi';

  @override
  String get feedbackReasonSummaryInaccurate => 'Không chính xác';

  @override
  String get feedbackReasonSummaryIncomplete => 'Chưa đầy đủ';

  @override
  String get feedbackReasonSummaryIrrelevant => 'Không liên quan';

  @override
  String get feedbackReasonSummaryWrongContext => 'Sai ngữ cảnh';

  @override
  String get feedbackReasonSummaryOther => 'Vấn đề khác';

  @override
  String get feedbackReasonRecordingMissingAudio => 'Thiếu âm thanh';

  @override
  String get feedbackReasonRecordingPoorTranscription => 'Chuyển ngữ kém';

  @override
  String get feedbackReasonRecordingWrongSpeaker => 'Sai người nói';

  @override
  String get feedbackReasonRecordingDelayedOrStuck => 'Bị chậm hoặc treo';

  @override
  String get feedbackReasonRecordingFragmentedOrDuplicated => 'Đứt đoạn hoặc trùng lặp';

  @override
  String get feedbackReasonRecordingOther => 'Vấn đề khác';

  @override
  String get searchPeople => 'Tìm kiếm người';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Thêm \"$query\" như một người mới';
  }

  @override
  String showAllPeople(int count) {
    return 'Hiển thị tất cả $count người';
  }

  @override
  String chatGreeting(String name) {
    return 'Chào $name, hỏi bất cứ điều gì';
  }

  @override
  String get activity => 'Hoạt động';

  @override
  String get places => 'Địa điểm';

  @override
  String get recaps => 'Tóm tắt';

  @override
  String get recent => 'Gần đây';

  @override
  String get searchPartialFailure => 'Không thể tải một số kết quả';

  @override
  String get peopleSearchPlaceholder => 'Tìm người';

  @override
  String get peopleNotHeardYet => 'Chưa nghe';

  @override
  String get peopleRecent => 'Gần đây';

  @override
  String get deletePeopleMessage =>
      'Thao tác này sẽ xóa các mẫu giọng nói của họ và không thể hoàn tác. Lời họ nói trong các cuộc trò chuyện trước sẽ thành người nói không tên.';

  @override
  String get personTalkTime => 'Thời gian nói';

  @override
  String get personLastHeard => 'Nghe gần nhất';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Xóa $count người?',
      one: 'Xóa 1 người?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Cần giọng nói';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count người',
      one: '1 người',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Không có người phù hợp';

  @override
  String get deselectAll => 'Bỏ chọn tất cả';

  @override
  String get voiceRecognitionSettings => 'Nhận dạng giọng nói';

  @override
  String get greetingMorning => 'Chào buổi sáng';

  @override
  String get greetingAfternoon => 'Chào buổi chiều';

  @override
  String get greetingEvening => 'Chào buổi tối';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Bạn muốn biết điều gì?';

  @override
  String get askSuggestDecide => 'Hôm nay tôi đã quyết định gì?';

  @override
  String get askSuggestOwe => 'Tôi còn nợ ai điều gì?';

  @override
  String get askSuggestNotice => 'Omi nhận thấy điều gì?';

  @override
  String get pastChats => 'Các cuộc trò chuyện trước';

  @override
  String get newChat => 'Cuộc trò chuyện mới';

  @override
  String get startFresh => 'Bắt đầu lại';

  @override
  String get noPastChats => 'Các cuộc trò chuyện của bạn với Omi xuất hiện ở đây.';

  @override
  String get deleteChatQuestion => 'Xóa cuộc trò chuyện này?';

  @override
  String get deleteChatMessage => 'Nó sẽ biến mất khỏi các cuộc trò chuyện trước vĩnh viễn.';

  @override
  String get deleteChat => 'Xóa cuộc trò chuyện';

  @override
  String get appsAskWith => 'Hỏi Omi bằng';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Hôm nay có $count cuộc trò chuyện.',
      one: 'Hôm nay có 1 cuộc trò chuyện.',
      zero: 'Hôm nay chưa có cuộc trò chuyện.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Nội dung trên màn hình';

  @override
  String get meetingScreenshotFallbackCaption => 'Ảnh chụp màn hình từ cuộc họp này';

  @override
  String get deleteMeetingScreenshotTitle => 'Xóa ảnh chụp màn hình?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Thao tác này sẽ xóa ảnh chụp màn hình khỏi ghi chú của cuộc họp này. Không thể hoàn tác.';

  @override
  String get conversationSummaryFailed => 'Tạo tóm tắt thất bại';

  @override
  String get reconnectionsRecent => 'Kết nối lại (7 ngày qua)';

  @override
  String get failedConnections => 'Kết nối thất bại';

  @override
  String get failedConnectionsRecent => 'Kết nối thất bại (7 ngày qua)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count kể từ khi ghép đôi';
  }

  @override
  String get peopleFilterLowConfidence => 'Độ tin cậy thấp';

  @override
  String get peopleFilterPinned => 'Đã ghim';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count đã ghim',
      one: '1 đã ghim',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Đã xác nhận';

  @override
  String get confidenceLikely => 'Có thể đúng';

  @override
  String get confidenceUnverified => 'Chưa xác minh';

  @override
  String confidenceMeterLabel(String level) {
    return 'Độ tin cậy: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Bạn đã gắn nhãn $count lần',
      one: 'Bạn đã gắn nhãn 1 lần',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Được chọn trong $count gợi ý',
      one: 'Được chọn trong 1 gợi ý',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Bạn đã xác nhận $count nhãn tự động',
      one: 'Bạn đã xác nhận 1 nhãn tự động',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Gắn nhãn tự động, chưa được xác nhận';

  @override
  String get confidenceReasonNeverConfirmed => 'Chưa từng xác nhận';

  @override
  String get confidenceReasonCorrected => 'Bạn đã sửa kết quả khớp';

  @override
  String get confidenceReasonVoiceReady => 'đã lưu giọng nói';

  @override
  String get confidenceReasonNeedsVoice => 'chưa có mẫu giọng nói';

  @override
  String get confidenceReasonNotHeard => 'chưa nghe thấy';

  @override
  String get confidenceSheetTitle => 'Độ tin cậy';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi nhận ra giọng của $name và bạn đã xác nhận điều đó.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi thường nhận ra giọng của $name, nhưng bạn mới xác nhận vài lần.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Bạn chưa gắn nhãn hoặc xác nhận $name, nên Omi chưa chắc biết giọng nói của người này.';
  }

  @override
  String get confidenceEvidenceHeader => 'Bằng chứng';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Bạn đã gắn nhãn trong $count cuộc trò chuyện',
      one: 'Bạn đã gắn nhãn trong 1 cuộc trò chuyện',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Trả lời Có ở $count gợi ý',
      one: 'Trả lời Có ở 1 gợi ý',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Được chọn trong $count gợi ý',
      one: 'Được chọn trong 1 gợi ý',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã xác nhận $count nhãn tự động',
      one: 'Đã xác nhận 1 nhãn tự động',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Bạn đã chuyển $count nhãn tự động sang người khác',
      one: 'Bạn đã chuyển 1 nhãn tự động sang người khác',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nhãn tự động chưa được xác nhận',
      one: '1 nhãn tự động chưa được xác nhận',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Đã có mẫu giọng nói';

  @override
  String get evidenceNoVoice => 'Chưa có mẫu giọng nói';

  @override
  String get evidenceNotHeard => 'Chưa xuất hiện trong cuộc trò chuyện nào';

  @override
  String get evidenceNothing => 'Bạn chưa gắn nhãn hoặc xác nhận người này';

  @override
  String get effectCountsALot => 'Giúp rất nhiều';

  @override
  String get effectCounts => 'Có giúp';

  @override
  String get effectCountsALittle => 'Giúp một chút';

  @override
  String get effectBarelyCounts => 'Gần như không giúp';

  @override
  String get effectCountsAgainst => 'Gây bất lợi';

  @override
  String get effectNeeded => 'Cần để đạt Đã xác nhận';

  @override
  String get confidenceToReachConfirmed => 'Để đạt Đã xác nhận';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi cũng cần mẫu giọng nói của $name. Hãy gắn nhãn khi bật Ghi nhớ giọng nói.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name đã ở mức Đã xác nhận. Bạn không cần làm gì thêm.';
  }

  @override
  String get confidenceFootnote =>
      'Nhãn và xác nhận từ bạn có ảnh hưởng nhiều nhất. Nhãn tự động ít có giá trị cho đến khi bạn xác nhận chúng.';

  @override
  String get personWhyConfidence => 'Tại sao?';

  @override
  String pinPersonTitle(String name) {
    return 'Ghim $name';
  }

  @override
  String get pinAction => 'Ghim';

  @override
  String get unpinAction => 'Bỏ ghim';

  @override
  String personPinnedToast(String name) {
    return 'Đã ghim $name';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'Đã bỏ ghim $name';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Tại sao $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Xóa $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name đang được ghim. Các mẫu giọng nói của họ sẽ bị xóa, Omi sẽ không còn nhận ra họ, và các bản ghi cũ sẽ hiển thị họ là người nói không tên. Không thể hoàn tác.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Xóa $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count người Omi chưa chắc chắn',
      one: '1 người Omi chưa chắc chắn',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'Phần lớn là tên nghe nhầm. Hãy xem lại và xóa những tên không có thật.';

  @override
  String get reviewAction => 'Xem lại';

  @override
  String get cleanUpTitle => 'Dọn dẹp';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Omi chưa chắc về $count người này. Phần lớn là tên nghe nhầm từ bản ghi. Bỏ chọn bất kỳ ai bạn muốn giữ.',
      one: 'Omi chưa chắc về người này. Bỏ chọn để giữ lại.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Người đã ghim không bao giờ nằm trong Dọn dẹp.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Xóa $count người',
      one: 'Xóa 1 người',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã xóa $count người',
      one: 'Đã xóa 1 người',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Không có gì để dọn dẹp';

  @override
  String get cleanUpNothingMessage => 'Hiện Omi không có ai chưa chắc chắn.';

  @override
  String get selectAllSkipsPinned => 'Chọn tất cả sẽ bỏ qua người đã ghim. Hãy xóa từng người từ trang của họ.';

  @override
  String get pinnedNotSelectable => 'Đã ghim, không thể chọn';

  @override
  String get ignoredVoicesTitle => 'Giọng nói bị bỏ qua';

  @override
  String get ignoredVoicesSubtitle => 'TV, podcast và các giọng khác bạn đã đánh dấu là Không phải người';

  @override
  String get ignoredVoicesEmpty => 'Không có giọng nói bị bỏ qua';

  @override
  String get restoreAction => 'Khôi phục';

  @override
  String get voiceRestoredToast => 'Omi có thể hỏi lại về giọng nói này';

  @override
  String get speakerTagPromptSomeoneElse => 'Người khác…';

  @override
  String get speakerTagPromptNotAPerson => 'Không phải người';

  @override
  String get speakerTagPromptNotSureAction => 'Không chắc';

  @override
  String get speakerTagPromptThatsMeAction => 'Là tôi';

  @override
  String get speakerTagPromptClosestVoices => 'Giọng nói gần nhất';

  @override
  String get speakerTagPromptRecentPeople => 'Những người bạn trò chuyện gần đây';

  @override
  String get voiceMatchClose => 'Khớp gần';

  @override
  String get voiceMatchPossible => 'Có thể khớp';

  @override
  String get voiceMatchWeak => 'Khớp yếu';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Khớp giọng nói: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Câu trả lời của bạn giúp Omi nhận ra giọng nói này lần sau.';

  @override
  String get speakerTagPromptHintOwner => 'Câu trả lời của bạn chỉ gắn nhãn đoạn trích đã phát.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Đã lưu là $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Đã lưu là bạn';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi sẽ không hỏi lại về giọng nói này';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Đã gắn nhãn là $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Đã gắn nhãn là bạn';

  @override
  String get speakerTagPromptNotAPersonToast => 'Đã đánh dấu là không phải người';

  @override
  String get speakerTagPromptRejectedToast => 'Đã xóa nhãn';

  @override
  String get whoIsItTitle => 'Đây là ai?';

  @override
  String get newPersonEllipsis => 'Người mới…';

  @override
  String addNamedPersonAction(String name) {
    return 'Thêm “$name”';
  }

  @override
  String get everyoneHeader => 'Tất cả';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Áp dụng cho mọi dòng của người nói này';

  @override
  String get collapseAction => 'Thu gọn';

  @override
  String get speakerTagPromptNotMeAction => 'Không phải tôi';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Hãy gắn nhãn họ trong $count cuộc trò chuyện nữa.',
      one: 'Hãy gắn nhãn họ trong 1 cuộc trò chuyện nữa.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Bật Omi trong Lối tắt → Siri. Nói “$askPhrase” hoặc “$questionPhrase”, sau đó đặt câu hỏi của bạn.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Bạn cũng có thể nói “$searchPhrase for what I did today”.';
  }

  @override
  String get updateOmi => 'Cập nhật Omi';

  @override
  String updateVersionReady(String version) {
    return 'Phiên bản $version đã sẵn sàng';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version đã sẵn sàng';
  }

  @override
  String get updateAvailableTitle => 'Có bản cập nhật';

  @override
  String get updateAvailableMessage => 'Phiên bản mới của Omi đã sẵn sàng, với các bản sửa lỗi và cải tiến.';

  @override
  String get updateRequiredTitle => 'Cần cập nhật';

  @override
  String get updateRequiredMessage =>
      'Phiên bản Omi này không còn được hỗ trợ. Hãy cập nhật để tiếp tục ghi âm và đồng bộ.';

  @override
  String get exportingAllData => 'Đang xuất dữ liệu của bạn… Hãy giữ Omi mở; tài khoản lớn có thể mất vài phút.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count người nói',
      one: '1 người nói',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Tự động xóa bản sao đã đồng bộ';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Bản sao đã đồng bộ bị xóa sau $days ngày';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Xóa bản sao cục bộ $days ngày sau khi đồng bộ. Bản sao trên đám mây được giữ lại.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã gắn nhãn $count dòng',
      one: 'Đã gắn nhãn 1 dòng',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Đã học giọng nói',
        'pending': 'Đang học giọng nói…',
        'disabled': 'Tính năng lưu giọng nói đang tắt',
        'other': 'Chưa học giọng nói',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi sẽ nhận ra $name vào lần sau.',
        'pending': 'Việc này mất vài giây.',
        'disabled': 'Hãy bật lưu giọng nói trong Cài đặt để Omi có thể nhận ra $name.',
        'other': 'Omi cần thêm giọng nói rõ ràng của $name và sẽ tiếp tục thử.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Tìm thấy trong $count cuộc trò chuyện trước',
      one: 'Tìm thấy trong 1 cuộc trò chuyện trước',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Có thể',
        'soundsLike': 'Nghe giống $name',
        'notPerson': 'Không phải $name',
        'alsoTitle': 'Đây cũng là $name?',
        'alsoBody': 'Omi đã tìm thấy cùng giọng nói này trong các cuộc trò chuyện trước.',
        'confirmed': 'Bạn đã xác nhận nhãn này',
        'other': 'Xem lại',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration từ giọng nói này';
  }

  @override
  String get findDeviceNoneTitle => 'Chúng tôi không tìm thấy Omi của bạn';

  @override
  String get findDeviceNoneMessage => 'Hãy bật thiết bị và giữ gần điện thoại của bạn.';

  @override
  String get startupFailedDetails => 'Chi tiết';

  @override
  String get couldNotLoadApiKeys => 'Không thể tải khóa API.';

  @override
  String get speakerTagPromptNoAction => 'Không…';

  @override
  String get diagnosticsRightNow => 'Hiện tại';

  @override
  String get diagnosticsLast7Days => '7 ngày qua';

  @override
  String get diagnosticsConnectedFor => 'Đã kết nối';

  @override
  String get diagnosticsVerdictReconnects => 'Tự kết nối lại';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Ngắt quãng ngắn, mỗi lần kết nối lại sau khoảng $duration';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Không bị ngắt tuần này';

  @override
  String get diagnosticsVerdictTrouble => 'Gặp sự cố khi kết nối';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Kết nối thất bại trong 24 giờ qua: $count';
  }

  @override
  String get diagnosticsDrops => 'Lần ngắt';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'khoảng $count lần mỗi giờ';
  }

  @override
  String get diagnosticsLongestGap => 'Lần gián đoạn lâu nhất';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Kể từ khi ghép đôi: $drops lần kết nối lại, $failed lần kết nối thất bại.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return '$duration gần nhất';
  }

  @override
  String get chatReplyOffline => 'Không thể kết nối. Hãy kiểm tra kết nối của bạn và thử lại.';

  @override
  String get chatReplyServerError => 'Đã xảy ra lỗi từ phía chúng tôi. Vui lòng thử lại.';

  @override
  String get chatReplyTimeout => 'Phản hồi mất quá nhiều thời gian. Vui lòng thử lại.';

  @override
  String get chatReplyNotSignedIn => 'Bạn chưa đăng nhập. Đăng nhập và thử lại.';

  @override
  String get chatAppsLoadFailed => 'Không thể tải ứng dụng trò chuyện. Vui lòng thử lại.';

  @override
  String get assistantVoiceSettingsTitle => 'Giọng nói';

  @override
  String get assistantVoice => 'Giọng trợ lý';

  @override
  String get voiceSharedAcrossDevices => 'Giọng nói bạn chọn được dùng chung trên di động và máy tính.';

  @override
  String get readChatRepliesAloud => 'Đọc to câu trả lời trong chat';

  @override
  String get readChatRepliesAloudDescription => 'Chỉ đọc to khi Phản hồi bằng giọng nói cho phép.';

  @override
  String get voicePreviewSample => 'Chào bạn, mình là Omi. Đây là giọng của mình.';

  @override
  String get peopleStatsIncomplete => 'Số đếm có thể chưa đầy đủ.';

  @override
  String get previousDay => 'Ngày trước';

  @override
  String get nextDay => 'Ngày sau';

  @override
  String noTasksOnDate(Object date) {
    return 'Không có tác vụ vào $date';
  }

  @override
  String get reprocessingConversationProgress => 'Đang xử lý lại cuộc trò chuyện…';

  @override
  String get conversationReprocessed => 'Đã cập nhật cuộc trò chuyện';

  @override
  String get loadingTranscript => 'Đang tải bản ghi…';

  @override
  String get transcriptLoadFailed => 'Không thể tải bản ghi.';

  @override
  String get processingConversationProgress => 'Đang xử lý cuộc trò chuyện…';

  @override
  String get conversationProcessingFailedMessage => 'Không thể xử lý cuộc trò chuyện này.';

  @override
  String get waitForReprocessing => 'Hãy đợi quá trình xử lý lại hoàn tất.';

  @override
  String get unnamedSpeakerLabel => 'Người nói';

  @override
  String get unresolvedSpeakersNotice => 'Nhãn người nói có thể không khớp giữa các bản ghi trong cuộc trò chuyện này.';

  @override
  String get unresolvedSpeakersTitle => 'Giới thiệu về nhãn người nói';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi không thể phân biệt các giọng nói khác giữa các bản ghi. Chạm vào nhãn người nói để đặt tên cho người đang nói.';

  @override
  String get nameSpeakerTitle => 'Đặt tên người nói';

  @override
  String get playbackPreparingAudio => 'Đang chuẩn bị âm thanh…';

  @override
  String get playbackBackToCurrent => 'Quay lại hiện tại';

  @override
  String get playbackAudioUnavailable => 'Âm thanh không khả dụng';

  @override
  String get playbackAudioLoadFailed => 'Không thể tải âm thanh';

  @override
  String get playbackAudioNetworkFailed => 'Kiểm tra kết nối';

  @override
  String get dismiss => 'Ẩn';

  @override
  String get showOnLockScreen => 'Hiển thị trên màn hình khóa';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Tài khoản này đang được xóa. Hãy đăng nhập bằng tài khoản khác, hoặc chờ vài phút rồi thử lại.';

  @override
  String get onboardingSetupTitle => 'Đang thiết lập Omi của bạn';

  @override
  String get onboardingSetupSubtitle => 'Hãy cho Omi một chút thời gian để cá nhân hóa';

  @override
  String get onboardingSetupStepWorkspace => 'Đang chuẩn bị không gian làm việc của bạn';

  @override
  String get onboardingSetupStepLanguage => 'Đang tinh chỉnh phiên âm theo ngôn ngữ của bạn';

  @override
  String get onboardingSetupStepMemory => 'Đang thiết lập bộ nhớ của bạn';

  @override
  String get onboardingSetupStepDevices => 'Đang kết nối các thiết bị của bạn';

  @override
  String get onboardingSetupStepPersonalize => 'Đang cá nhân hóa trải nghiệm của bạn';

  @override
  String get onboardingRatingPromptTitle => 'Bạn có thích Omi không?';

  @override
  String get onboardingRatingPromptYes => 'Có';

  @override
  String get onboardingRatingPromptNo => 'Không';

  @override
  String get partialRecording => 'Bản ghi một phần';

  @override
  String get importTranscriptFiles => 'Tệp bản chép lời';

  @override
  String get importTranscriptFilesDescription => 'Chọn bản chép lời SRT, VTT hoặc TXT, hoặc tệp ZIP chứa chúng';

  @override
  String get importTooManyAttempts => 'Hiện có quá nhiều lượt nhập dữ liệu. Vui lòng thử lại sau.';

  @override
  String get importFileTooLarge => 'Tệp này quá lớn để nhập dữ liệu.';

  @override
  String get importUnsupportedFileType => 'Không thể nhập loại tệp này.';

  @override
  String get reviewTitle => 'Xem lại';

  @override
  String get reviewEntryTitle => 'Câu hỏi dành cho bạn';

  @override
  String reviewRemaining(int count) {
    return 'Còn $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Ai đã nói điều này?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Có phải cùng người với “$name” không?';
  }

  @override
  String get reviewSpellingContext => 'Ngữ cảnh cuộc trò chuyện';

  @override
  String get reviewQuestionSpelling => 'Từ này viết thế nào?';

  @override
  String get reviewPlayClip => 'Phát đoạn ghi';

  @override
  String get reviewStopClip => 'Dừng đoạn ghi';

  @override
  String get reviewOpenDetailsHint => 'Mở chi tiết';

  @override
  String get reviewAnswerMe => 'Tôi';

  @override
  String get reviewAnswerOther => 'Khác';

  @override
  String get reviewAddTask => 'Thêm tác vụ';

  @override
  String get reviewAnswerFailed => 'Không thể lưu câu trả lời của bạn. Hãy thử lại.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Câu trả lời này gắn nhãn cho $count cuộc trò chuyện';
  }

  @override
  String get reviewUnknownSpeaker => 'Người nói không xác định';

  @override
  String get reviewNewPersonName => 'Tên của họ';

  @override
  String get reviewSomeoneElse => 'Người khác…';

  @override
  String get reviewConfirm => 'Xác nhận';

  @override
  String reviewConfirmPerson(String name) {
    return 'Xác nhận $name';
  }

  @override
  String get reviewNotSure => 'Không chắc';

  @override
  String get reviewOpenConversation => 'Cuộc trò chuyện';

  @override
  String get reviewTaskField => 'Tác vụ';

  @override
  String get reviewDue => 'Hạn';

  @override
  String get reviewNoDate => 'Không có';

  @override
  String get reviewProject => 'Dự án';

  @override
  String get reviewReasonAlreadyDone => 'Đã xong';

  @override
  String get reviewReasonNotMine => 'Không phải của tôi';

  @override
  String get reviewReasonNotUseful => 'Không hữu ích';

  @override
  String get reviewYesMerge => 'Có, gộp lại';

  @override
  String reviewConversationCount(int count) {
    return 'Cuộc trò chuyện: $count';
  }

  @override
  String get reviewSpellingCustom => 'Nhập tên';

  @override
  String get reviewLoadFailed => 'Không thể tải câu hỏi của bạn.';

  @override
  String get reviewCaughtUpTitle => 'Không có gì để trả lời';

  @override
  String get reviewCaughtUpBody => 'Omi chỉ hỏi ở đây khi cần bạn.';

  @override
  String get reviewRecentChanges => 'Thay đổi gần đây';

  @override
  String get reviewChangeAfter => 'Sau';

  @override
  String get reviewChangeBefore => 'Trước';

  @override
  String get reviewChangeRemoved => 'Đã xóa khỏi danh sách đang hoạt động';

  @override
  String get reviewChangesIntro => 'Những gì Omi tự thay đổi trong 30 ngày qua. Hoàn tác bất cứ điều gì có vẻ sai.';

  @override
  String get reviewChangeUndone => 'Đã hoàn tác. Omi sẽ không tự làm lại điều này.';

  @override
  String get reviewChangeFailed => 'Không thể cập nhật thay đổi này. Hãy thử lại.';

  @override
  String get reviewChangesLoadFailed => 'Không thể tải các thay đổi gần đây.';

  @override
  String get reviewNoChangesTitle => 'Chưa có thay đổi nào';

  @override
  String get reviewNoChangesBody => 'Khi Omi sắp xếp ghi chú của bạn, các thay đổi sẽ hiện ở đây.';

  @override
  String get reviewChangesSectionTerms => 'Tên và thuật ngữ';

  @override
  String get reviewChangesSectionTitles => 'Tiêu đề và tóm tắt';

  @override
  String get reviewChangesSectionOther => 'Thay đổi khác';

  @override
  String get reviewChangeUndoAll => 'Hoàn tác tất cả';

  @override
  String get reviewChangeViewConversation => 'Xem cuộc trò chuyện';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Không thể hoàn tác $failed/$total. Hãy thử lại.';
  }

  @override
  String get reviewShowMore => 'Xem thêm';

  @override
  String get entityKeptCurrent => 'Omi luôn cập nhật';

  @override
  String get entityNotRight => 'Chưa đúng?';

  @override
  String get entityCorrectionTitle => 'Điều gì chưa đúng?';

  @override
  String get entityCorrectionHint => 'Cho Omi biết cần sửa gì';

  @override
  String get entityCorrectionSaved => 'Cảm ơn. Omi sẽ sửa lại.';

  @override
  String get entityCorrectionFailed => 'Không thể gửi chỉnh sửa của bạn. Hãy thử lại.';

  @override
  String get entityLoadFailed => 'Không thể tải trang này.';

  @override
  String get entityProject => 'Dự án';

  @override
  String get entityProjects => 'Dự án';

  @override
  String get entityDecisions => 'Quyết định';

  @override
  String get entityOpenTasks => 'Tác vụ đang mở';

  @override
  String get entityOpenThreads => 'Vấn đề đang mở';

  @override
  String entityWaitingOn(String name) {
    return 'Đang chờ $name';
  }

  @override
  String entityDue(String date) {
    return 'Hạn $date';
  }

  @override
  String get entityWhatOmiKnows => 'Những gì Omi biết';

  @override
  String get entityRecentConversations => 'Cuộc trò chuyện gần đây';

  @override
  String get tasksNoProject => 'Không có dự án';

  @override
  String get tasksGroupByProject => 'Nhóm theo dự án';

  @override
  String get tasksGroupByDate => 'Nhóm theo ngày';

  @override
  String get dreamReportTitle => 'Báo cáo Dream';

  @override
  String get dreamReportLiveBanner =>
      'Dream tự áp dụng các thay đổi này. Bạn có thể hoàn tác bất kỳ thay đổi nào trong Thay đổi gần đây.';

  @override
  String get dreamReportRunNow => 'Chạy ngay';

  @override
  String get dreamReportRunLimit => 'Hôm nay đã hết lượt chạy thủ công';

  @override
  String get dreamReportRunInProgress => 'Một lượt đang chạy. Hãy thử lại sau một phút.';

  @override
  String get dreamReportRunFailed => 'Không thể chạy Dream. Hãy thử lại.';

  @override
  String get dreamReportIdle => 'Chưa có gì mới để xem.';

  @override
  String get dreamReportLoadFailed => 'Không thể tải báo cáo Dream.';

  @override
  String get dreamReportEmptyTitle => 'Chưa có lượt nào';

  @override
  String get dreamReportEmptyBody =>
      'Dream chạy một lượt trong nền khi có đủ hoạt động mới tích lũy, hoặc bất cứ khi nào bạn nhấn Chạy ngay.';

  @override
  String get dreamReportScheduled => 'Theo lịch';

  @override
  String get dreamReportManual => 'Thủ công';

  @override
  String dreamReportFailed(String error) {
    return 'Thất bại ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Dừng do hết giới hạn thời gian';

  @override
  String get dreamReportNothingFound => 'Không có gì cần sửa';

  @override
  String get dreamReportWouldFix => 'Sẽ sửa';

  @override
  String get dreamReportFixed => 'Đã sửa';

  @override
  String get dreamReportWouldAsk => 'Sẽ hỏi bạn';

  @override
  String get dreamReportWouldSuggestTasks => 'Sẽ gợi ý công việc';

  @override
  String get dreamReportLearnedWords => 'Từ đã học';

  @override
  String get dreamReportDeletedItem => 'Mục đã xóa';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Hôm nay còn $count lượt chạy thủ công',
      one: 'Hôm nay còn 1 lượt chạy thủ công',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes bản sửa',
      one: '1 bản sửa',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks gợi ý',
      one: '1 gợi ý',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Đã lưu câu trả lời cho đoạn trích này.';

  @override
  String get pinPersonDescription => 'Người được ghim sẽ ở đầu danh sách Mọi người của bạn và không bị Dọn dẹp xóa.';

  @override
  String get chatAppsProblemFailed => 'Đã xảy ra lỗi. Hãy thử lại.';

  @override
  String chatAppsIsConnected(String app) {
    return 'Đã kết nối $app';
  }

  @override
  String get chatAppsRefreshFailed => 'Không thể làm mới. Đang hiển thị dữ liệu gần nhất.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Chỉ đọc. Hãy trả lời Omi trong $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Cảm ơn bạn. WhatsApp sẽ xuất hiện ở đây khi sẵn sàng.';

  @override
  String get chatAppsUseTelegramForNow => 'Dùng Telegram trước';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Không thể mở $app. Hãy đảm bảo ứng dụng đã được cài đặt rồi thử lại.';
  }

  @override
  String get chatAppsTryPromise => 'Hôm qua tôi đã hứa gì với Sam?';

  @override
  String get chatAppsDoesSave => 'Lưu ký ức và quản lý công việc của bạn';

  @override
  String get chatAppsOnTheList => 'Đã vào danh sách';

  @override
  String get chatAppsNoChatsTitle => 'Chưa có cuộc trò chuyện nào';

  @override
  String chatAppsInChannel(String app) {
    return 'Trong $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi sẽ mở Telegram bằng một liên kết riêng chỉ dành cho bạn.';

  @override
  String get chatAppsOpenMessages => 'Mở Tin nhắn';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Ngắt kết nối $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Sức khỏe, tiền bạc và mọi thứ bạn đánh dấu là riêng tư sẽ không xuất hiện trong ứng dụng trò chuyện.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Hãy gửi cho Omi một tin nhắn từ số bạn muốn dùng. Mã trong tin nhắn sẽ liên kết số đó với tài khoản của bạn.';

  @override
  String get chatAppsWhatsAppMessage =>
      'Chúng tôi đang làm việc để đưa Omi đến WhatsApp. Khi sẵn sàng, nó sẽ xuất hiện ở đây.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Các cuộc trò chuyện của bạn với Omi trong $app sẽ hiển thị ở đây.';
  }

  @override
  String get chatAppsViewChats => 'Xem cuộc trò chuyện';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi sẽ ngừng trả lời trong $app và xóa lịch sử trò chuyện đã lưu cho ứng dụng này. Các tin nhắn đã có trong $app vẫn ở nguyên đó.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Các cuộc trò chuyện này ở đây chỉ để đọc. Hãy trả lời trong $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Thêm Omi vào Danh bạ';

  @override
  String get chatAppsProPerkContext => 'Omi nhớ ngữ cảnh trên mọi ứng dụng';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram và iMessage đã dùng được ngay, với cùng ký ức và công việc.';

  @override
  String get chatAppsComingLater => 'Sắp có';

  @override
  String get chatAppsProblemRateLimited => 'Thử quá nhiều lần. Hãy đợi một phút rồi thử lại.';

  @override
  String get chatAppsMessage => 'Tin nhắn';

  @override
  String chatAppsOpenApp(String app) {
    return 'Mở $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Thiết lập chỉ với hai lần chạm';

  @override
  String get chatAppsLoadFailedTitle => 'Không thể tải ứng dụng trò chuyện';

  @override
  String get chatAppsInsights => 'Thông tin chi tiết từ Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Tắt: bạn chỉ thấy chúng trong $app.';
  }

  @override
  String get chatAppsProPerkText => 'Nhắn tin cho Omi từ Telegram và iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Gửi ghi chú thoại và Omi sẽ trả lời.';

  @override
  String get chatAppsPartOfPro => 'Ứng dụng trò chuyện nằm trong gói Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Tin nhắn';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram ở thiết bị khác?';

  @override
  String get chatAppsHeroMessage =>
      'Hỏi về ngày của bạn, lưu kỷ niệm và quản lý công việc ngay từ Telegram hoặc iMessage. Các cuộc trò chuyện vẫn nằm trong ứng dụng bạn dùng, và Omi nhớ những gì hai bên đã nói ở mọi nơi.';

  @override
  String get chatAppsTryRemind => 'Nhắc tôi gọi cho mẹ vào Chủ Nhật';

  @override
  String get chatAppsChannelsTitle => 'Ứng dụng trò chuyện';

  @override
  String get chatAppsDoesAnswer => 'Trả lời câu hỏi về các cuộc trò chuyện và ký ức của bạn';

  @override
  String chatAppsChannelChats(String app) {
    return 'Cuộc trò chuyện $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'ĐÃ BAO GỒM TRONG OMI PRO';

  @override
  String get chatAppsLink => 'Liên kết';

  @override
  String get chatAppsNeverMessagesOthers => 'Không bao giờ nhắn tin cho người khác thay bạn';

  @override
  String get chatAppsNotConnectedTitle => 'Chưa kết nối';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Telegram cũng lưu các cuộc trò chuyện của bạn với Omi. Omi chỉ trả lời bạn, không bao giờ trả lời người khác, và bạn có thể ngắt kết nối bất cứ lúc nào.';

  @override
  String get chatAppsProblemOffline => 'Bạn đang ngoại tuyến. Hãy kiểm tra kết nối và thử lại.';

  @override
  String get chatAppsIMessageSubtitle => 'Nhắn tin cho Omi từ số điện thoại của bạn';

  @override
  String get chatAppsPrivateMemories => 'Giữ ký ức riêng tư trong ứng dụng';

  @override
  String get chatAppsConnectTelegramTitle => 'Kết nối Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Cho phép Omi gửi bản tóm tắt hoặc thông tin chi tiết cho bạn tại đây.';

  @override
  String get chatAppsTelegramWaiting => 'Đang chờ bạn chạm vào Bắt đầu trong Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'Trò chuyện với Omi ngay trong những ứng dụng bạn dùng hằng ngày.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Đã kết nối với tên $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Lưu ký ức và quản lý công việc ngay trong cuộc trò chuyện';

  @override
  String get chatAppsConnectIMessageTitle => 'Nhắn tin cho Omi để kết nối';

  @override
  String get chatAppsWaitingMessage => 'Gửi tin nhắn trong Tin nhắn. Màn hình này sẽ cập nhật ngay khi Omi nhận được.';

  @override
  String get chatAppsShowInApp => 'Hiển thị các cuộc trò chuyện này trong ứng dụng Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Lấy mã mới và gửi từ Tin nhắn.';

  @override
  String get chatAppsNoMessages => 'Không có tin nhắn';

  @override
  String get chatAppsHeroTitle => 'Trò chuyện với Omi ngay nơi bạn vẫn trò chuyện';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage và nhiều hơn nữa';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Mã hết hạn sau $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Ứng dụng trò chuyện này đã bị ngắt kết nối.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi chỉ trả lời bạn. Omi không bao giờ nhắn trước.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Ngắt kết nối sẽ xóa lịch sử mà Omi lưu cho $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Nhắn tin cho Omi trong $app bất cứ lúc nào.';
  }

  @override
  String get chatAppsTryAsking => 'Thử hỏi';

  @override
  String get chatAppsTelegramStepReturn => 'Quay lại đây. Chúng tôi sẽ xác nhận mọi thứ đã xong.';

  @override
  String get chatAppsDoesFiles => 'Gửi và nhận tệp, ảnh và ghi chú thoại';

  @override
  String get chatAppsTryWeek => 'Tóm tắt tuần của tôi trong ba dòng';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Các cuộc trò chuyện $app của bạn vẫn nằm trong $app. Omi vẫn biết những gì bạn đã nói trong ứng dụng và các ứng dụng trò chuyện khác của bạn.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp sắp ra mắt';

  @override
  String get chatAppsCodeExpiredTitle => 'Mã này đã hết hạn';

  @override
  String get chatAppsProblemUnavailable => 'Ứng dụng trò chuyện chưa khả dụng cho tài khoản của bạn.';

  @override
  String get chatAppsWhatOmiDoes => 'Omi làm gì trong ứng dụng trò chuyện';

  @override
  String get chatAppsVoiceNotes => 'Ghi chú thoại';

  @override
  String get chatAppsNotAvailableYet => 'Chưa khả dụng';

  @override
  String get chatAppsOpenMessagesAgain => 'Mở lại Tin nhắn';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Đã kết nối $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Đang chờ tin nhắn của bạn';

  @override
  String get chatAppsEntryTitle => 'Trò chuyện với Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Chạm vào Mở Telegram bên dưới';

  @override
  String get chatAppsShowInAppOn => 'Bật: chúng xuất hiện trong ứng dụng Omi dưới dạng cuộc trò chuyện chỉ đọc.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Ngắt kết nối $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'Chạm vào Bắt đầu trong cuộc trò chuyện với Omi';

  @override
  String get chatAppsLocked => 'Cần Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Chào Omi, mã liên kết $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Trò chuyện trong $app';
  }

  @override
  String get chatAppsContactsApp => 'Danh bạ';

  @override
  String get chatAppsCodeNote => 'Mã chỉ dùng được một lần và hết hạn sau 10 phút.';

  @override
  String get chatAppsMoreComing => 'Sắp có thêm ứng dụng.';

  @override
  String get chatAppsInTheMeantime => 'Trong lúc chờ';

  @override
  String get chatAppsGetNewCode => 'Lấy mã mới';

  @override
  String get chatAppsNotifyMe => 'Báo cho tôi';

  @override
  String get chatAppsPrefilled => 'Điền sẵn';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Không mở được? Hãy nhắn nội dung này đến $address';
  }

  @override
  String get chatAppsLinkExpired => 'Liên kết đó đã hết hạn. Chạm vào Mở Telegram để lấy liên kết mới.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Đến: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Đánh dấu “$task” là đã xong?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Xóa việc “$task”?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return '“$name” có phải là cùng người với “$other” không?';
  }

  @override
  String get reviewProposalMergeMemories => 'Gộp hai ký ức trùng lặp?';

  @override
  String get reviewProposalMemory => 'Cập nhật ký ức này?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Cập nhật bản tóm tắt cho “$name”?';
  }

  @override
  String get reviewProposalGeneric => 'Áp dụng bản sửa được đề xuất này?';

  @override
  String get reviewProposalApply => 'Áp dụng';

  @override
  String get reviewProposalSuggested => 'Đề xuất';

  @override
  String get reviewQuestionOutOfDate => 'Câu hỏi này đã lỗi thời nên không có gì thay đổi.';

  @override
  String get reviewProposalConflict => 'Mục này đã thay đổi sau khi Dream đề xuất nên không có gì được áp dụng.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count mục',
      one: '1 mục',
      zero: 'Không có mục nào',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Đề xuất';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Xem tất cả các gói';

  @override
  String get paywallComparePlans => 'Xem các gói';

  @override
  String get paywallYourPlan => 'Gói của bạn';

  @override
  String get paywallNotNow => 'Để sau';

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
  String get firstCaptureOmi => 'Tôi có Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Kết nối Omi của bạn';

  @override
  String get firstCaptureConnectDescription =>
      'Ghép nối Omi của bạn và thiết bị sẽ ghi lại cuộc trò chuyện của bạn rảnh tay, cả ngày.';

  @override
  String get firstCaptureConnect => 'Kết nối Omi của tôi';

  @override
  String get firstCaptureNoDevice => 'Tôi chưa có Omi';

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
      'Hãy kiểm tra xem Omi của bạn đã sạc pin và đèn có sáng màu đỏ hay không. Giữ nó gần điện thoại của bạn và thử lại.';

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
  String get paywallOutlineHeadline => 'Không bao giờ bỏ lỡ một lời nào nữa.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/năm',
        'other': '/tháng',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/năm',
        'other': '/tháng',
      },
    );
    return 'Miễn phí $days ngày, sau đó $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Ghi âm cuộc gọi điện thoại của bạn với Omi';

  @override
  String get paywallTrialHeadline => 'Đây là cách dùng thử miễn phí của bạn hoạt động.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Tóm tắt Unlimited, luôn mở với Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Mọi cuộc trò chuyện đều được tóm tắt rõ ràng với các bước tiếp theo, không bỏ sót điều gì.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Phiên âm hàng đầu';

  @override
  String get paywallTrialChipDetails => 'Nắm bắt nhiều chi tiết hơn';

  @override
  String get paywallTrialChipSpeakers => 'Phân biệt người nói';

  @override
  String get paywallTrialChipNoise => 'Hoạt động tốt trong phòng ồn ào';

  @override
  String get paywallTrialChipAccents => 'Xử lý các giọng điệu khác nhau';

  @override
  String get paywallTrialChipJargon => 'Hiểu thuật ngữ và tên riêng của bạn';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Tên người nói, tự động nhận diện';

  @override
  String get paywallTrialSlideAskTitle => '1.000 câu hỏi mỗi tháng, trong mọi cuộc trò chuyện';

  @override
  String get paywallTrialBubbleFollowUp => 'Soạn email theo dõi từ cuộc họp này.';

  @override
  String get paywallTrialBubbleConflicts => 'Có mâu thuẫn nào với những gì John nói vào thứ Ba không?';

  @override
  String get paywallTrialBubbleBlockers => 'Tìm bất cứ điều gì có thể làm chúng ta chậm lại.';

  @override
  String get paywallTrialSlideAppsTitle => 'Hoạt động với các ứng dụng yêu thích của bạn';

  @override
  String get paywallTrialTodayTitle => 'Hôm nay';

  @override
  String get paywallTrialTodayBody => 'Mọi thứ trong Pro đều được mở khóa.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days ngày miễn phí';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days ngày dùng Omi Pro, miễn phí.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'Trong $days ngày';
  }

  @override
  String get paywallTrialEndsBody => 'Dùng thử kết thúc. Bạn sẽ bị tính phí trừ khi hủy.';

  @override
  String get paywallTrialFeatureModels => 'Các mô hình AI mới nhất';

  @override
  String get paywallTrialProofLabel => 'Mọi người nói gì';

  @override
  String get paywallTrialFeatureAsk => '1.000 câu hỏi cho Omi mỗi tháng';

  @override
  String get paywallTrialBilledMonthly => 'Thanh toán hàng tháng';

  @override
  String get paywallTrialBilledYearly => 'Thanh toán hàng năm';

  @override
  String paywallTrialCta(String price) {
    return 'Bắt đầu với $price';
  }

  @override
  String get paywallTrialCodeHint => 'Bạn có mã Omi Pro? Hãy nhập ở màn hình tiếp theo.';

  @override
  String get paywallTrialCancelNote => 'Hủy bất cứ lúc nào. Không phí, không phạt.';

  @override
  String get paywallMonthlyFallbackTitle => 'Chưa sẵn sàng cho cả năm?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Hãy bắt đầu với gói tháng. Vẫn miễn phí $days ngày, sau đó $price mỗi tháng. Hủy bất cứ lúc nào.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Dùng thử gói tháng miễn phí';

  @override
  String paywallTrialStarted(int days) {
    return 'Bản dùng thử miễn phí $days ngày của Omi Pro của bạn đã bắt đầu.';
  }

  @override
  String get paywallCancelAnytime => 'Hủy bất cứ lúc nào.';

  @override
  String get connectAnAgent => 'Kết nối tác nhân';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Đang đồng bộ $amount âm thanh';
  }

  @override
  String get syncCardSyncingTitle => 'Đang đồng bộ bản ghi của bạn';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Đang tải từ Omi của bạn · $done / $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Đang tải lên · $done / $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount sẵn sàng đồng bộ';
  }

  @override
  String get syncDetailsTitle => 'Chi tiết đồng bộ';

  @override
  String get syncDetailsRightNow => 'Ngay lúc này';

  @override
  String get syncDetailsYourOmi => 'Omi của bạn';

  @override
  String get syncDetailsTransferSpeed => 'Tốc độ truyền';

  @override
  String get syncDetailsWaitingOnOmi => 'Đang chờ trên Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Đang chờ trên điện thoại này';

  @override
  String get syncDetailsTranscribing => 'Đang phiên âm';

  @override
  String get syncDetailsAudioFiles => 'Tệp âm thanh';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Tệp đã tải lên đang chờ kết quả';

  @override
  String get syncDetailsCopy => 'Sao chép chi tiết cho bộ phận hỗ trợ';

  @override
  String get chatAppsChannelPlanRequired => 'Có trên gói Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app đã hết chỗ';
  }

  @override
  String get chatAppsJoinWaitlist => 'Tham gia danh sách chờ';

  @override
  String get chatAppsOnWaitlist => 'Bạn đã có trong danh sách chờ';

  @override
  String get chatAppsWaitlistJoined => 'Bạn đã có trong danh sách chờ. Chúng tôi sẽ báo khi có chỗ.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Mọi thứ đã sẵn sàng, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Ăn trưa với Sam, người sẽ chuyển đến Lisbon vào tháng Sáu. Bạn muốn gửi bản trình bày cho nhóm trước thứ Sáu và mua sữa trên đường về.';

  @override
  String get onboardingActDemoTask1 => 'Gửi slide cho nhóm trước thứ Sáu';

  @override
  String get onboardingActDemoTask2 => 'Mua sữa trên đường về nhà';

  @override
  String get onboardingActDemoTitle => 'Ăn trưa với Sam';

  @override
  String get onboardingActDictateBody => 'Cứ nói theo cách của bạn. Omi lo phần còn lại.';

  @override
  String get onboardingActDictateBodyOmi => 'Cứ nói thôi. Omi đang lắng nghe.';

  @override
  String get onboardingActDictateExample =>
      'Vừa ăn trưa với Sam, tháng Sáu cô ấy chuyển đến Lisbon! Nhắc mình gửi slide cho nhóm trước thứ Sáu, và mua sữa trên đường về nhà.';

  @override
  String get onboardingActDictateHint => 'Nhấn dấu tích khi bạn nói xong';

  @override
  String get onboardingActDictateTitle => 'Kể cho Omi nghe về ngày của bạn';

  @override
  String get onboardingActIntro => 'Cùng thử Omi nhé.';

  @override
  String get onboardingActJustNow => 'Vừa xong';

  @override
  String get onboardingActMicAllow => 'Cho phép micrô';

  @override
  String get onboardingActMicBody => 'Để Omi nghe được khi bạn nói.';

  @override
  String get onboardingActMicFallbackBody => 'Omi chưa gửi âm thanh. Tạm thời hãy dùng điện thoại.';

  @override
  String get onboardingActMicTitle => 'Omi cần micrô của bạn';

  @override
  String get onboardingActNoAudioOmi => 'Không nghe thấy Omi. Hãy kiểm tra xem nó đã bật và ở gần chưa.';

  @override
  String get onboardingActNoAudioPhone => 'Chưa nghe thấy bạn. Hãy thử nói to hơn một chút.';

  @override
  String get onboardingActNotesLabel => 'Ngày của bạn, tóm tắt';

  @override
  String get onboardingActPhoneMic => 'Micrô điện thoại';

  @override
  String get onboardingActRateTitle => 'Bạn thích Omi chứ?';

  @override
  String get onboardingActRemembers => 'Omi ghi nhớ để bạn không phải nhớ';

  @override
  String get onboardingActSavedToTasks => 'Đã lưu vào việc cần làm';

  @override
  String get onboardingActTasksLabel => 'Omi đã nắm được việc cần làm';

  @override
  String get onboardingActWriting => 'Đang tóm tắt…';

  @override
  String get onboardingActYourWords => 'Đây là những gì bạn nói';

  @override
  String get onboardingConnectOmi => 'Kết nối Omi';

  @override
  String get onboardingConnectTapToConnect => 'Chạm vào Omi của bạn để kết nối.';

  @override
  String get waitingRoomTitle => 'Bạn cần có Omi để bắt đầu';

  @override
  String get waitingRoomBody =>
      'Đây là mặt dây chuyền nhỏ bạn đeo trên người. Nó biến các cuộc trò chuyện của bạn thành bản tóm tắt và nhiệm vụ.';

  @override
  String get waitingRoomOrderedTitle => 'Omi của bạn đang trên đường đến';

  @override
  String get waitingRoomOrderedBody => 'Khi nhận được, hãy quay lại đây và kết nối. Chỉ mất khoảng một phút.';

  @override
  String get waitingRoomArrived => 'Omi của tôi đã đến';

  @override
  String get waitingRoomStepOrdered => 'Đã đặt hàng';

  @override
  String get waitingRoomTrackOrder => 'Theo dõi đơn hàng';

  @override
  String get waitingRoomTrackOrderDetail => 'Đăng nhập bằng email bạn đã dùng để đặt hàng';

  @override
  String get onboardingNoOmiYet => 'Bạn chưa có Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Chưa đặt hàng';

  @override
  String get onboardingOmiOrdered => 'Tôi đã đặt hàng';

  @override
  String get onboardingPermissionTapToFix => 'Nhấn để khắc phục';

  @override
  String get onTheWayTitle => 'Đang đến';

  @override
  String get onTheWayAlmostReady => 'Sắp xong';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bản ghi',
      one: '1 bản ghi',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Chưa có hoạt động';

  @override
  String get activityNewSemantics => 'Hoạt động, mục mới';

  @override
  String get activityLoadFailed => 'Không thể tải toàn bộ hoạt động của bạn';

  @override
  String get activityNewItem => 'Mới';

  @override
  String get activityNeedsAttention => 'Cần chú ý';

  @override
  String get activityRetryAll => 'Thử lại tất cả';

  @override
  String get activityAttentionStorageUnknownTitle => 'Không thể kiểm tra bộ nhớ';

  @override
  String get activityAttentionStorageSubtitle => 'Bản ghi đã tạm dừng';

  @override
  String get activityAttentionUploadStalledTitle => 'Tải lên bị đình trệ';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bản ghi đang chờ',
      one: '1 bản ghi đang chờ',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Tạo lại ghi chú';

  @override
  String get attentionSummaryFailed => 'Không thể tóm tắt cuộc trò chuyện này';

  @override
  String get activityAttentionSemantics => 'Hoạt động, cần chú ý';

  @override
  String connectAgentLastUsed(String time) {
    return 'Dùng lần cuối $time';
  }

  @override
  String get connectAgentDevelopers => 'Khóa MCP và API cho nhà phát triển';

  @override
  String get connectAgentLoadFailed => 'Không thể tải các kết nối của bạn.';

  @override
  String get connectAgentActionFailed => 'Đã xảy ra lỗi. Hãy thử lại.';

  @override
  String get connectChatGptTitle => 'Kết nối ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Nhấn \"Kết nối\", sau đó đăng nhập vào Omi';

  @override
  String get connectChatGptStepSend => 'Gửi tin nhắn chúng tôi đã soạn sẵn cho bạn';

  @override
  String get openChatGpt => 'Mở ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Đã kết nối trên điện thoại và máy tính';

  @override
  String get tryAskingChatGpt => 'Thử hỏi ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Nhấn vào một câu để mở ChatGPT với câu hỏi đã điền sẵn.';

  @override
  String get chatGptExampleMeetings => 'Tôi đã đồng ý những gì trong các cuộc họp hôm qua?';

  @override
  String get chatGptExampleTasks => 'Biến các nhiệm vụ Omi còn mở của tôi thành kế hoạch cho tuần này.';

  @override
  String get chatGptExampleGoals => 'Omi biết gì về các mục tiêu của tôi?';

  @override
  String get disconnectChatGpt => 'Ngắt kết nối ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Ngắt kết nối ChatGPT?';

  @override
  String get disconnectChatGptMessage =>
      'ChatGPT sẽ không thể đọc kỷ niệm, cuộc trò chuyện hay nhiệm vụ Omi của bạn nữa.';

  @override
  String connectAgentNamed(String name) {
    return 'Kết nối $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Đã tạo khóa “$name”';
  }

  @override
  String get connectAgentPrepareFailed => 'Không thể tạo khóa. Hãy kiểm tra kết nối và thử lại.';

  @override
  String get copyPrompt => 'Sao chép câu lệnh';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Thu hồi khóa của $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name sẽ mất quyền truy cập bộ nhớ Omi của bạn ngay lập tức.';
  }

  @override
  String get reconnect => 'Kết nối lại';

  @override
  String get chatGptNeedsReconnect => 'Cần thêm quyền truy cập. Kết nối lại để khắc phục.';

  @override
  String get summaryNotSummarizedYet => 'Chưa được tóm tắt';

  @override
  String get summaryEmptyStateBody =>
      'Omi có thể biến cuộc trò chuyện này thành phần tổng quan, các ý chính và việc cần làm.';

  @override
  String get summaryWithOmi => 'Tóm tắt bằng Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Tóm tắt bằng $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Dùng mẫu khác';

  @override
  String get summaryFromTheTranscript => 'Trích từ bản ghi lời';

  @override
  String get summaryReadFullTranscript => 'Đọc toàn bộ bản ghi lời';

  @override
  String get summarySheetTitle => 'Tóm tắt bằng';

  @override
  String get summaryOmiTemplateSubtitle => 'Tổng quan, ý chính và việc cần làm';

  @override
  String get summaryYourTemplates => 'Mẫu của bạn';

  @override
  String get summarySuggestedTemplates => 'Gợi ý cho cuộc trò chuyện này';

  @override
  String get summaryBrowseTemplates => 'Duyệt mẫu';

  @override
  String get summaryCreateYourOwn => 'Tự tạo mẫu';

  @override
  String get summaryUseForNewConversations => 'Đặt làm mặc định của tôi';

  @override
  String get summaryTemplatesLoadFailed => 'Không thể tải mẫu của bạn. Omi vẫn hoạt động.';

  @override
  String get summaryNoTemplatesYet => 'Bạn chưa thêm mẫu nào. Hãy duyệt vài mẫu hoặc tự tạo mẫu riêng.';

  @override
  String summarySummarizingWith(String name) {
    return 'Đang tóm tắt bằng $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name không thể hoàn tất';
  }

  @override
  String get summaryTemplateFailedBody => 'Mẫu không trả về bản tóm tắt cho cuộc trò chuyện này.';

  @override
  String get summaryWithOmiInstead => 'Chuyển sang tóm tắt bằng Omi';

  @override
  String get summaryBusyTitle => 'Vẫn đang xử lý';

  @override
  String get summaryBusyBody => 'Omi đang xử lý cuộc trò chuyện này. Bản tóm tắt sẽ xuất hiện ở đây khi hoàn tất.';

  @override
  String get summaryTranscriptionPendingTitle => 'Chưa được chép lời';

  @override
  String get summaryTranscriptionPendingBody => 'Bản tóm tắt sẽ xuất hiện khi bản chép lời sẵn sàng.';

  @override
  String get summaryCheckAgain => 'Kiểm tra lại';

  @override
  String get summaryLimitTitle => 'Đã đạt giới hạn tóm tắt';

  @override
  String get summaryLimitBody => 'Bạn đã tạo lại nhiều bản tóm tắt trong giờ qua. Hãy thử lại sau.';

  @override
  String get summaryFailedTitle => 'Không thể tóm tắt';

  @override
  String get summaryProviderQuota => 'Nạp thêm tiền vào tài khoản của nhà cung cấp AI hoặc kiểm tra hạn mức.';

  @override
  String get summaryProviderRateLimit => 'Nhà cung cấp AI của bạn đang giới hạn tần suất yêu cầu. Hãy thử lại sau.';

  @override
  String get summaryProviderInvalidKey => 'Cập nhật khóa API của nhà cung cấp AI trong phần Cài đặt.';

  @override
  String get summaryFailedBody => 'Đã xảy ra lỗi khi tóm tắt cuộc trò chuyện này.';

  @override
  String get noContentToDisplay => 'Không có nội dung để hiển thị';

  @override
  String get processingTakingLonger => 'Vẫn đang xử lý — mất nhiều thời gian hơn bình thường.';

  @override
  String get onDeviceAtCapTitle => 'Bạn đã đạt giới hạn của tháng này';

  @override
  String get onDeviceAtCapBody => 'Omi vẫn đang ghi âm. Hãy chọn cách phiên âm cho thời gian còn lại của tháng.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Mức sử dụng của bạn được đặt lại vào $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Phiên âm trên điện thoại này';

  @override
  String get onDeviceIncluded => 'Đã bao gồm';

  @override
  String get onDeviceOptionChargingBody => 'Chạy khi điện thoại đang sạc.';

  @override
  String get onDeviceUpgradeBody => 'Nâng cấp lên Omi Pro để phân biệt người nói và tăng độ chính xác';

  @override
  String get onDeviceAtCapFooter => 'Chọn cách nào cũng không mất gì. Bạn có thể thay đổi trong Cài đặt › Phiên âm.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Bước $step/$total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi tải mô hình giọng nói một lần. Sau đó, bản ghi của bạn được chuyển thành chữ ngay tại đây, không tính vào mức sử dụng.';

  @override
  String get onDeviceSpeechModel => 'Mô hình giọng nói';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Đang tải qua Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Đang tải · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Còn khoảng $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Đang chờ Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Chưa tải xong';

  @override
  String get onDeviceModelNotDownloaded => 'Chưa tải xuống';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Đã cài đặt · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Chưa hỗ trợ trên điện thoại này';

  @override
  String get onDeviceSetupKeepRecording => 'Cứ tiếp tục ghi âm trong lúc tải. Không có gì phải chờ.';

  @override
  String get onDeviceSetupAudioStays => 'Âm thanh được giữ trên điện thoại cho đến khi phiên âm xong.';

  @override
  String get onDeviceWifiOnly => 'Chỉ tải qua Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Tải mô hình giọng nói';

  @override
  String get onDeviceScheduleTitle => 'Thời điểm phiên âm';

  @override
  String get onDeviceScheduleHeadline => 'Omi nên phiên âm khi nào?';

  @override
  String get onDeviceScheduleBody => 'Bạn có thể thay đổi bất cứ lúc nào.';

  @override
  String get onDeviceScheduleCharging => 'Khi đang sạc';

  @override
  String get onDeviceScheduleChargingBody => 'Bản ghi xuất hiện sau khi bạn cắm sạc, thường là qua đêm.';

  @override
  String get onDeviceBatteryAlmostNone => 'Pin: gần như không tốn';

  @override
  String get onDeviceScheduleHours => 'Vài giờ một lần';

  @override
  String get onDeviceScheduleHoursBody =>
      'Xử lý bù theo từng đợt ngắn khi dùng pin, nên bản ghi hiếm khi chậm quá vài giờ.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Pin: khoảng $percent% mỗi ngày';
  }

  @override
  String get onDeviceScheduleLive => 'Ngay khi bạn nói';

  @override
  String get onDeviceScheduleLiveBody => 'Chép lời định kỳ khi Omi đang mở.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Pin: khoảng $percent% mỗi giờ hội thoại';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration đang chờ phiên âm';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Sẽ sẵn sàng sau khi bạn cắm sạc điện thoại. Việc ghi âm vẫn diễn ra bình thường.';

  @override
  String get onDeviceQueueHoursBody => 'Omi xử lý bù vài giờ một lần. Việc ghi âm vẫn diễn ra bình thường.';

  @override
  String get onDeviceQueueLowBatteryBody => 'Đang chờ sạc vì pin yếu. Việc ghi âm vẫn diễn ra bình thường.';

  @override
  String get onDeviceTranscribeNow => 'Phiên âm ngay';

  @override
  String get onDeviceUsesBattery => 'Tốn pin';

  @override
  String get onDeviceTranscribing => 'Đang phiên âm…';

  @override
  String get onDeviceWaitingForCharger => 'Đang chờ sạc';

  @override
  String get onDeviceWaitingToTranscribe => 'Đang chờ phiên âm';

  @override
  String get onDeviceWaitingForSetup => 'Đã lưu, đang chờ thiết lập';

  @override
  String get onDeviceTranscribedOnIphone => 'Đã phiên âm trên iPhone này';

  @override
  String get onDeviceTranscribedOnPhone => 'Đã phiên âm trên điện thoại này';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Đã phiên âm và tóm tắt trên iPhone này';

  @override
  String get onDeviceSummarizedByCloud => 'Được tóm tắt bởi Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Vì sao việc này được làm trên điện thoại của bạn';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'Bạn đã đạt giới hạn tháng này, nên Omi đã chuyển lời trên điện thoại của bạn.';

  @override
  String get onDeviceWhySavingLiveHours => 'Bạn đã chọn chuyển lời trên điện thoại này để tiết kiệm mức sử dụng.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Bản tóm tắt cũng được viết trên iPhone này.';

  @override
  String get onDeviceWhyNoSummary =>
      'Không có bản tóm tắt vì tính năng tóm tắt cho bản chép lời tạo trên thiết bị đã tắt.';

  @override
  String get onDeviceWhyCloudTitle => 'Vì sao Omi Cloud viết bản tóm tắt này';

  @override
  String get onDeviceWhyCloudIphone =>
      'iPhone này không thể tự tóm tắt (cần iPhone 15 Pro trở lên). Bản ghi được tạo trên điện thoại của bạn và chỉ phần văn bản được gửi đến Omi để tóm tắt. Việc này không tính vào mức sử dụng của bạn.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Điện thoại này không thể tự tóm tắt. Bản ghi được tạo trên điện thoại của bạn và chỉ phần văn bản được gửi đến Omi để tóm tắt. Việc này không tính vào mức sử dụng của bạn.';

  @override
  String get onDeviceRedoWithCloud => 'Làm lại với Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Nâng cấp lên Omi Pro để phân biệt người nói và tăng độ chính xác';

  @override
  String get onDeviceKeepEverything => 'Bỏ qua phần tóm tắt cho bản chép lời tạo trên thiết bị';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Bản chép lời tạo trên thiết bị không được tóm tắt tự động. Omi vẫn có thể nhận âm thanh khi chép lời trực tiếp và đồng bộ đám mây, cùng văn bản khi bạn trò chuyện, chỉnh sửa hoặc tắt cài đặt này.';

  @override
  String get onDeviceAfterLiveHours => 'Khi bạn đạt giới hạn';

  @override
  String get onDeviceWhen => 'Khi nào';

  @override
  String get onDeviceSummaries => 'Tóm tắt';

  @override
  String get onDeviceSummariesOnIphone => 'Trên iPhone này';

  @override
  String get onDeviceSummariesCloud => 'Bởi Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Luôn chuyển lời trên điện thoại này';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Tiết kiệm mức sử dụng. Không có nhãn người nói.';

  @override
  String get onDeviceOnThisPhone => 'Trên điện thoại này';

  @override
  String get onDeviceAudioWaiting => 'Âm thanh đang chờ trên điện thoại';

  @override
  String get onDeviceRemoveModel => 'Xóa mô hình giọng nói';

  @override
  String get onDeviceRemoveModelTitle => 'Xóa mô hình giọng nói?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Bản ghi sẽ chờ trên điện thoại này cho đến khi bạn tải lại hoặc mức sử dụng được đặt lại.';

  @override
  String get onDeviceRemove => 'Xóa';

  @override
  String get onDeviceFinishSetupTitle => 'Hoàn tất thiết lập để xem bản ghi';

  @override
  String get onDeviceFinishSetupBody =>
      'Bạn đã đạt giới hạn tháng này. Omi vẫn đang ghi và lưu âm thanh trên điện thoại của bạn. Tải mô hình giọng nói và nó sẽ bắt kịp.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Tải xuống $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Điện thoại này chưa chạy được mô hình giọng nói. Âm thanh được giữ cho đến khi mức sử dụng được đặt lại hoặc bạn nâng cấp.';

  @override
  String get onDeviceEntrySubtitle => 'Khi đạt giới hạn, chuyển lời trên điện thoại này';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return 'Đã dùng $percent% · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return 'Đã dùng $percent% · còn khoảng $hours giờ ghi âm · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Nhận thêm mức sử dụng';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Đang chuẩn bị giọng nói · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Bản ghi, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Đang chờ chuyển thành chữ';
  }

  @override
  String get heldAudioLiveTitle => 'Tạm dừng chuyển giọng nói trên đám mây';

  @override
  String get heldAudioLiveBody => 'Bạn đã đạt giới hạn tháng này. Omi vẫn tiếp tục ghi.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes phút đã ghi kể từ khi đạt giới hạn';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration đang chờ';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration đang chờ phiên âm';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'và $count bản nữa',
      one: 'và 1 bản nữa',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Đang chuyển các bản ghi đang chờ của bạn thành văn bản';

  @override
  String get processingPaused => 'Đã tạm dừng xử lý. Bạn đã đạt giới hạn tháng này.';

  @override
  String get processingStored => 'Bản ghi âm của bạn đã được lưu để xử lý sau.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% thời gian của tháng này.';
  }

  @override
  String get processingNewestFirst =>
      'Chúng tôi sẽ xử lý các bản ghi mới nhất trước, trong hạn mức còn lại. Phần còn lại sẽ tiếp tục chờ.';

  @override
  String get processingProgress => 'Đang xử lý các bản ghi đang chờ của bạn…';

  @override
  String get waitingForTranscriptionAllowance => 'Đang chờ hạn mức chép lời khả dụng';

  @override
  String get processingDeferred => 'Đang chờ xử lý';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count cuộc trò chuyện đang chờ',
      one: '1 cuộc trò chuyện đang chờ',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'Đã lưu $saved trên $total âm thanh';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi vẫn đang ghi âm';

  @override
  String get episodeNow => 'Bây giờ';

  @override
  String episodeLiveFor(String duration) {
    return 'Trực tiếp · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count khoảnh khắc',
      one: '1 khoảnh khắc',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Khoảnh khắc';

  @override
  String get episodeFollowUps => 'Việc cần làm tiếp';

  @override
  String get episodeOpenTranscript => 'Mở bản ghi chép';

  @override
  String get episodeSoFar => 'Cho đến giờ';

  @override
  String get episodeUpdatedJustNow => 'Vừa cập nhật · ghi chú đầy đủ khi kết thúc';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Cập nhật $minutes phút trước · ghi chú đầy đủ khi kết thúc';
  }

  @override
  String get episodeNotesUnavailable => 'Ghi chú trực tiếp chưa cập nhật. Tạm thời hãy xem bản chép lời.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Đang ghi âm · $duration';
  }

  @override
  String get episodePrevious => 'Phiên trước';

  @override
  String captureChunksPending(int pending) {
    return 'Đoạn đang chờ: $pending';
  }

  @override
  String get episodeNotesSoon => 'Ghi chú xuất hiện sau vài phút đầu trò chuyện.';

  @override
  String get episodeWrapUpNow => 'Kết thúc ngay';

  @override
  String get episodeWrapsUpHint => 'Omi sẽ kết thúc khi bạn chuyển sang việc khác';

  @override
  String episodeTaskCaptured(String text) {
    return 'Đã ghi nhận việc: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Đã ghi nhận lời nhắc: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Đã lưu việc: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'đang thêm $duration từ Omi của bạn';
  }

  @override
  String get episodeListeningNow => 'Đang lắng nghe';

  @override
  String get deviceHeardToday => 'Đã nghe hôm nay';

  @override
  String get deviceToSync => 'cần đồng bộ';

  @override
  String get deviceRightNow => 'Ngay lúc này';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Tập trực tiếp · $duration';
  }

  @override
  String get deviceCatchingUp => 'Đang bắt kịp';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done/$total phút';
  }

  @override
  String get deviceControls => 'Điều khiển';

  @override
  String homeBackgroundLine(String items) {
    return 'Ngoài ra: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Nhấn nút trên Omi của bạn';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Một lần nhấn ngắn. Sau đó hỏi bất cứ điều gì.';

  @override
  String get deviceOnboardingAskNowTitle => 'Đặt câu hỏi của bạn';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Nói to lên. Omi đang lắng nghe.';

  @override
  String get deviceOnboardingPressAgainHint => 'Xong chưa? Nhấn nút lần nữa để gửi.';

  @override
  String trialUpsellTitle(int days) {
    return 'Dùng thử Omi Pro miễn phí $days ngày';
  }

  @override
  String get trialUpsellCardNote => 'Thêm thẻ để bắt đầu. Hôm nay bạn không phải trả gì.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Sau $days ngày, gói trả phí sẽ bắt đầu với giá bên dưới, trừ khi bạn hủy trước. Hủy trong Cài đặt > Gói & Mức sử dụng.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Nhận dùng thử $days ngày';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Bắt đầu dùng thử miễn phí $days ngày';
  }

  @override
  String get pairingPowerOnTitle => 'Bật Omi của bạn';

  @override
  String get pairingPowerOnSubtitle => 'Nhấn nút một lần và giữ gần điện thoại.';

  @override
  String get walkthroughBackgroundRecordingNote =>
      'Xong rồi. Omi sẽ tiếp tục ghi lại các cuộc trò chuyện của bạn ở chế độ nền.';

  @override
  String get noThanks => 'Không, cảm ơn';

  @override
  String get recapInTheBackground => 'Trong nền';

  @override
  String retentionOfferAccept(int percent) {
    return 'Ở lại với ưu đãi giảm $percent%';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Ở lại và chỉ trả $price mỗi tháng trong $months tháng tới.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Xong. Giảm $percent% trong $months tháng tới.';
  }

  @override
  String get othersSpeakerLabel => 'Những người khác';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Xong';

  @override
  String get openLoopAnswerRemind => 'Nhắc tôi sau';

  @override
  String get openLoopAnswerDrop => 'Bỏ qua';

  @override
  String get syncRejectionInvalidDate => 'Ngày ghi âm không hợp lệ';

  @override
  String get syncDeleteKeptUploading => 'Một số phần vẫn đang được tải lên và đã được giữ lại';

  @override
  String get syncRejectionServer => 'Bị máy chủ từ chối';

  @override
  String get syncRejectionTooLarge => 'Quá lớn';

  @override
  String get syncCardUploadsPaused => 'Tải lên tạm dừng trong chốc lát. Sẽ tự động tiếp tục.';

  @override
  String episodeContinues(Object title) {
    return 'Tiếp tục “$title”';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· từ $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Ghi chú bắt đầu khi bản ghi chép cuối cùng đến.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Bản ghi chép cuối cùng chậm khoảng $duration';
  }

  @override
  String get livePreviewCatchingUp => 'Bản ghi chép cuối cùng đang cập nhật';

  @override
  String get livePreviewNoEngineBody => 'Lời nói của bạn sẽ xuất hiện ở đây sau một đến hai phút.';

  @override
  String get livePreviewOnPhoneDivider => 'Vừa xong, trên điện thoại này';

  @override
  String get livePreviewTurnOnLiveText => 'Bật văn bản trực tiếp';

  @override
  String get onTheWayUploadsByItself => 'Tự động tải lên. Cuộc trò chuyện sẽ hiện dần khi dữ liệu đến nơi.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Tự động tải lên khi bạn có lại kết nối mạng. Cuộc trò chuyện sẽ hiện dần khi dữ liệu đến nơi.';

  @override
  String get onTheWayDayUploading => 'Đang tải lên';

  @override
  String get onTheWayDayNext => 'Tiếp theo';

  @override
  String get onTheWayDayQueued => 'Trong hàng đợi';

  @override
  String get onTheWayNoDate => 'Không có ngày';

  @override
  String get onTheWayFootnote =>
      'Các bản ghi âm bị lỗi sẽ tiếp tục được thử lại trong nền. Những gì chúng tôi không thể phiên âm sẽ tự động được báo cáo cho chúng tôi.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count bản ghi chưa được tải lên. Xóa bây giờ sẽ làm mất những bản ghi đó — hãy mở ứng dụng để quá trình tải lên hoàn tất.',
      one:
          '1 bản ghi chưa được tải lên. Xóa bây giờ sẽ làm mất bản ghi đó — hãy mở ứng dụng để quá trình tải lên hoàn tất.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Xem lại những gì sẽ xảy ra với dữ liệu của bạn trước khi rời đi.';

  @override
  String get deletePauseConfirmation => 'Omi đã tạm dừng. Tiếp tục ghi âm bất cứ lúc nào.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bản ghi âm vẫn đang được xử lý. Các bản ghi sẽ được giữ trong tài khoản của bạn thêm ',
      one: '1 bản ghi âm vẫn đang được xử lý. Bản ghi sẽ được giữ trong tài khoản của bạn thêm ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days ngày.',
      one: '1 ngày.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Kỷ niệm và cuộc trò chuyện của bạn sẽ bị xóa sau $days ngày.',
      one: 'Kỷ niệm và cuộc trò chuyện của bạn sẽ bị xóa sau 1 ngày.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Các ứng dụng và tích hợp của bạn sẽ bị ngắt kết nối ngay lập tức.';

  @override
  String get deleteSubscriptionImmediately => 'Gói đăng ký của bạn sẽ bị hủy ngay lập tức.';

  @override
  String get deleteRestoreTitle => 'Tài khoản của bạn đang chờ xóa';

  @override
  String get deleteRestoreSubtitle => 'Bạn đổi ý? Khôi phục tài khoản trước khi tài khoản bị xóa.';

  @override
  String get deleteRestoreKeepData => 'Khôi phục kỷ niệm và cuộc trò chuyện của bạn.';

  @override
  String get deleteRestoreBillingNotice =>
      'Gói đăng ký vẫn bị hủy. Kết nối lại ứng dụng và tích hợp sau khi khôi phục.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Bạn còn $days ngày để khôi phục tài khoản của mình.',
      one: 'Bạn còn 1 ngày để khôi phục tài khoản của mình.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Khôi phục tài khoản của tôi';

  @override
  String get deleteFinishButton => 'Hoàn tất xóa';

  @override
  String get deleteFinishNowButton => 'Xóa tài khoản của tôi ngay';

  @override
  String get deleteFinishNowWarning =>
      'Thao tác này sẽ kết thúc thời hạn khôi phục. Tài khoản và các bản ghi của bạn sẽ bị xóa vĩnh viễn.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Bạn còn chưa đến 1 ngày để khôi phục tài khoản của mình.';

  @override
  String get deleteFinishNowTitle => 'Xóa tài khoản của bạn?';

  @override
  String get syncHealthAlerts => 'Cảnh báo tình trạng đồng bộ';

  @override
  String get syncHealthAlertsDescription => 'Cảnh báo nếu Omi không đồng bộ bản ghi hơn một ngày';

  @override
  String get syncStallAlertTitle => 'Omi không đồng bộ';

  @override
  String syncStallAlertBody(int hours) {
    return 'Không có bản ghi nào từ Omi của bạn được đồng bộ trong hơn $hours giờ. Mở Omi để kiểm tra kết nối thiết bị.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi không đồng bộ';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Không có bản ghi nào được đồng bộ hơn $hours giờ';
  }

  @override
  String get yearlySwitchTitle => 'Chuyển sang gói năm';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Tiết kiệm $amount mỗi năm';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Tiết kiệm $amount mỗi năm khi trả theo năm';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Theo năm: $monthly/tháng năm đầu';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Thanh toán theo năm: năm đầu $price, sau đó $yearly mỗi năm';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Cùng gói, thanh toán mỗi năm một lần';

  @override
  String get yearlySwitchPlanLabel => 'Gói';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price mỗi năm';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Năm đầu';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/tháng, $price mỗi năm';
  }

  @override
  String get yearlySwitchDueToday => 'Thanh toán hôm nay';

  @override
  String get yearlySwitchRenews => 'Gia hạn';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date với giá $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Đã gồm khoản tín dụng cho phần còn lại của tháng này.';

  @override
  String get yearlySwitchDeclined => 'Thanh toán bị từ chối. Bạn vẫn trả theo tháng.';

  @override
  String get yearlySwitchFailed => 'Không thể chuyển. Bạn vẫn trả theo tháng.';

  @override
  String get yearlySwitchPreviewFailed => 'Không tải được giá của bạn.';

  @override
  String get yearlySwitchUnavailable => 'Hiện chưa thể trả theo năm cho gói của bạn.';

  @override
  String get yearlySwitchDoneTitle => 'Bạn đã chuyển sang trả theo năm';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Đã thu $amount hôm nay. Gia hạn vào $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Gửi tin nhắn trong $app. Màn hình này sẽ cập nhật ngay khi Omi nhận được.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Lấy mã mới và gửi từ $app.';
  }

  @override
  String get episodeWritingNotes => 'Đang viết ghi chú…';

  @override
  String get homeStepTranscribing => 'Đang chép lời…';

  @override
  String get episodeWritingNotesDetail => 'Đang hoàn tất bản chép trước. Bạn có thể rời trang này.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Đến $time · ghi chú đầy đủ khi kết thúc';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Đã chép đến $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return 'Đã lưu $duration';
  }

  @override
  String get liveAudioSavedDetail => 'Người nói và bản chép cuối cùng sẽ xuất hiện ở đây khi tải lên.';

  @override
  String get searchNoiseFilter => 'Đoạn ngắn';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count cuộc trò chuyện',
      one: '1 cuộc trò chuyện',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count chỗ',
      one: '1 chỗ',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Hiện tất cả $count';
  }

  @override
  String get reviewChangeSeeEvidence => 'Xem bằng chứng';

  @override
  String get reviewChangeViewTask => 'Xem công việc';

  @override
  String get dreamReportShadowBanner =>
      'Chế độ xem trước: Dream cho thấy những gì sẽ thay đổi, nhưng chưa có gì trong tài khoản của bạn bị thay đổi.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Đã đọc $records mục · $tokens token';
  }

  @override
  String get dreamReportFeedback => 'Đã báo cáo cho nhóm Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count/$limit lượt hôm nay';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count thay đổi đang chờ',
      one: '1 thay đổi đang chờ',
      zero: 'Không có thay đổi nào đang chờ',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count thay đổi cũ hơn đã bị bỏ qua',
      one: '1 thay đổi cũ hơn đã bị bỏ qua',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count báo cáo bị giữ lại vì quyền riêng tư',
      one: '1 báo cáo bị giữ lại vì quyền riêng tư',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → điện thoại';

  @override
  String get syncStepLabelUpload => 'Tải lên';

  @override
  String get syncStepLabelTranscribe => 'Phiên âm';

  @override
  String get syncDetailsForSupport => 'Dành cho hỗ trợ';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Được soạn trên điện thoại của bạn khi bạn nói. Ghi chú đầy đủ sẽ đến cùng bản ghi chép cuối cùng.';

  @override
  String get episodeOnThisPhone => 'Trên điện thoại này';

  @override
  String get livePreviewNoEngineTitle => 'Đang ghi âm an toàn';

  @override
  String get onTheWayDetailsForSupport => 'Chi tiết cho bộ phận hỗ trợ';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã ẩn $count clip ngắn',
      one: 'Đã ẩn 1 clip ngắn',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Hiển thị';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ẩn $count clip ngắn',
      one: 'Ẩn 1 clip ngắn',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Áp dụng cho toàn bộ bản ghi';

  @override
  String get speakerSelectionChanged => 'Người nói đã thay đổi. Hãy chọn lại các dòng.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Bản ghi quá lớn. Hãy chọn ít dòng hơn trong một cuộc trò chuyện.',
        'partial': 'Một số dòng đã được lưu. Hãy chọn các dòng còn lại và thử lại.',
        'other': 'Một số dòng đã được lưu. Hãy chọn các dòng còn lại và thử lại.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã đổi tên $count dòng chỉ trong các cuộc trò chuyện có sẵn.',
      one: 'Đã đổi tên 1 dòng chỉ trong các cuộc trò chuyện có sẵn.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Các dòng khác của giọng này (chưa xác nhận phạm vi bản ghi)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Đang hoàn tất…';

  @override
  String get buildAndShareApp => 'Xây dựng và chia sẻ ứng dụng tùy chỉnh của bạn';

  @override
  String get membersAndCounting => '8000+ thành viên và tiếp tục tăng.';

  @override
  String get privacyIntro =>
      'Tại Omi, chúng tôi cam kết bảo vệ quyền riêng tư của bạn. Trang này cho phép bạn kiểm soát cách dữ liệu của bạn được lưu trữ và sử dụng.';

  @override
  String get dataProtectionDesc =>
      'Dữ liệu của bạn được bảo mật mặc định với mã hóa mạnh. Xem lại cài đặt và các tùy chọn bảo mật trong tương lai bên dưới.';

  @override
  String get transcriptionConfig => 'Cấu hình nhà cung cấp STT';

  @override
  String get importDataConfig => 'Nhập dữ liệu từ các nguồn khác';

  @override
  String get understandingSubtitle => 'Số từ đã hiểu từ cuộc trò chuyện của bạn.';

  @override
  String get rememberingSubtitle => 'Sự kiện và chi tiết được ghi nhớ cho bạn.';

  @override
  String get debugLogsDesc => 'Giúp chẩn đoán các vấn đề';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Thao tác này sẽ xóa tất cả dữ liệu biểu đồ tri thức được tạo ra (nút và kết nối). Ký ức gốc của bạn sẽ vẫn an toàn. Biểu đồ sẽ được xây dựng lại theo thời gian hoặc khi có yêu cầu tiếp theo.';

  @override
  String get deleteKnowledgeGraphDesc => 'Xóa tất cả nút và kết nối';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Khi mô hình của chúng tôi được cải thiện, chúng tôi có thể cung cấp kết quả phiên âm tốt hơn cho bản ghi âm của bạn.';

  @override
  String get bestInClassTranscription => 'Phiên âm tốt nhất với cài đặt bằng không';

  @override
  String get optimizedForConversation => 'Được tối ưu hóa cho cuộc trò chuyện';

  @override
  String get highAccuracy => 'Độ chính xác cao';

  @override
  String get privacyFirst => 'Ưu tiên bảo mật';

  @override
  String get keepGoing => 'Tiếp tục, bạn đang làm rất tốt';

  @override
  String get personalGrowthJourney => 'Hành trình phát triển cá nhân của bạn với AI lắng nghe từng lời nói.';

  @override
  String get memoryAllowUse => 'Cho phép dùng';

  @override
  String get memoryDontUse => 'Không dùng';

  @override
  String get alwaysInContext => 'Luôn trong ngữ cảnh';

  @override
  String get firmwareBatteryAbove15 => 'Pin trên 15%';

  @override
  String get configureSttProvider => 'Cấu hình nhà cung cấp STT';

  @override
  String get clearAllNodesAndConnections => 'Xóa tất cả các nút và kết nối';

  @override
  String get welcomeToOmiDescription =>
      'Chào mừng đến với Omi! Người bạn đồng hành AI của bạn đã sẵn sàng hỗ trợ bạn với các cuộc trò chuyện, nhiệm vụ và hơn thế nữa.';

  @override
  String get conversationsProcessedAutomatically => 'Các cuộc trò chuyện được xử lý tự động';

  @override
  String get getInsightsInstantly => 'Nhận thông tin chi tiết và tóm tắt ngay lập tức';

  @override
  String get dailyScoreDescription => 'Điểm số giúp bạn tập trung\ntốt hơn vào việc thực hiện.';

  @override
  String get startConversation => 'Bắt đầu cuộc trò chuyện và để phép màu bắt đầu';

  @override
  String get wearableAiCompanion => 'Trợ lý AI đeo được';

  @override
  String get organizeAndControlMemories => 'Tổ chức và kiểm soát ký ức của bạn';

  @override
  String get setAllMemoriesToPrivate => 'Đặt tất cả ký ức thành riêng tư';

  @override
  String get setAllMemoriesToPublic => 'Đặt tất cả ký ức thành công khai';

  @override
  String get selectPreferredLanguageForBestExperience => 'Chọn ngôn ngữ ưu tiên của bạn để có trải nghiệm Omi tốt nhất';

  @override
  String get enableFeaturesForBestExperience =>
      'Bật các tính năng để có trải nghiệm Omi tốt nhất trên thiết bị của bạn.';

  @override
  String get deliveryTimeDescription => 'Khi nào nhận tóm tắt hàng ngày của bạn';

  @override
  String get configureSTTProvider => 'Cấu hình nhà cung cấp STT';

  @override
  String get setConversationEndDescription => 'Đặt khi nào cuộc trò chuyện tự động kết thúc';

  @override
  String get clearNodesDescription => 'Xóa tất cả các nút và kết nối';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Điều này sẽ xóa tất cả dữ liệu đồ thị tri thức dẫn xuất. Ký ức gốc của bạn vẫn an toàn.';

  @override
  String get createAndShareYourApp => 'Tạo và chia sẻ ứng dụng của bạn';

  @override
  String get e2eeDescription =>
      'Mã hóa đầu cuối là tiêu chuẩn vàng cho quyền riêng tư. Khi được bật, dữ liệu của bạn được mã hóa trên thiết bị của bạn trước khi gửi đến máy chủ của chúng tôi. Điều này có nghĩa là không ai, kể cả Omi, có thể truy cập nội dung của bạn.';

  @override
  String get secureEncryptionDescription =>
      'Dữ liệu của bạn được mã hóa bằng một khóa duy nhất cho bạn trên các máy chủ của chúng tôi, được lưu trữ trên Google Cloud. Điều này có nghĩa là nội dung thô của bạn không thể truy cập được bởi bất kỳ ai, bao gồm nhân viên Omi hoặc Google, trực tiếp từ cơ sở dữ liệu.';

  @override
  String get e2eeCardDescription =>
      'Bật để bảo mật tối đa, nơi chỉ bạn mới có thể truy cập dữ liệu của mình. Nhấn để tìm hiểu thêm.';

  @override
  String get yourOmiUnleashed => 'Omi của bạn, được giải phóng. Trở nên unlimited cho khả năng vô tận.';

  @override
  String get privacyIntroText =>
      'Tại Omi, chúng tôi rất coi trọng quyền riêng tư của bạn. Chúng tôi muốn minh bạch về dữ liệu thu thập và cách sử dụng. Đây là những gì bạn cần biết:';

  @override
  String get commitmentText =>
      'Chúng tôi cam kết sử dụng dữ liệu thu thập chỉ để làm cho Omi trở thành sản phẩm tốt hơn cho bạn. Quyền riêng tư và sự tin tưởng của bạn là điều quan trọng nhất đối với chúng tôi.';

  @override
  String get thankYouText =>
      'Cảm ơn bạn đã là người dùng quý giá của Omi. Nếu bạn có bất kỳ câu hỏi hoặc lo ngại nào, hãy liên hệ với chúng tôi tại team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Thao tác này sẽ xóa tất cả dữ liệu biểu đồ tri thức phái sinh (các nút và kết nối). Ký ức gốc của bạn sẽ vẫn an toàn. Biểu đồ sẽ được xây dựng lại theo thời gian hoặc khi có yêu cầu tiếp theo.';

  @override
  String get howPeopleWorks =>
      'Sau khi tạo một người, bạn có thể đi đến bản ghi cuộc trò chuyện và gán các phân đoạn tương ứng cho họ, bằng cách đó Omi cũng sẽ có thể nhận dạng giọng nói của họ!';

  @override
  String get buildAndShareYourCustomApp => 'Xây dựng và chia sẻ ứng dụng tùy chỉnh của bạn';

  @override
  String get onboardingChooseYourPreference => 'Chọn sở thích của bạn';

  @override
  String get onboardingGrantRequiredAccess => 'Cấp quyền truy cập cần thiết';

  @override
  String get apiEnvironmentDescription => 'Chọn máy chủ để kết nối';

  @override
  String get phoneCallsUpsellFeature4 => 'Cuộc gọi của bạn luôn riêng tư và an toàn';

  @override
  String get omisStorageDesc =>
      'Khi Omi không kết nối với điện thoại, nó lưu trữ âm thanh cục bộ trong bộ nhớ tích hợp. Bạn sẽ không bao giờ mất bản ghi.';

  @override
  String get permissionsSetupDescription => 'Bật một vài quyền để Omi có thể phát huy hết khả năng.';

  @override
  String get architectSubtitle => 'AI nâng cao — hàng nghìn cuộc trò chuyện + tự động hóa tác nhân';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current trên $total';
  }

  @override
  String get newestFirst => 'Mới nhất trước';

  @override
  String get backgroundModeNote => 'Hiện chỉ hoạt động với thiết bị Omi và đang được cải thiện liên tục.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Không được ghi âm ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Kiểm tra nhanh các giọng nói trong hai ngày qua';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Bản chép âm đang chờ $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi không gửi âm thanh — chạm để kết nối lại';

  @override
  String get capturePendantDisconnectedDetail =>
      'Mặt dây chuyền đã mất kết nối với điện thoại này. Omi sẽ tự kết nối lại khi mặt dây chuyền bật và ở gần. Mọi thứ đã ghi trước đó vẫn an toàn.';

  @override
  String get capturePendantDisconnectedShort => 'Omi sẽ tự kết nối lại';

  @override
  String pinPersonSubtitle(String name) {
    return 'Giữ $name và mong họ xuất hiện trong các cuộc trò chuyện của bạn';
  }

  @override
  String get pinPersonHonestLine => 'Omi sẽ hỏi trước khi khớp các giọng nói gần giống nhau.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Chọn Có sẽ tăng độ tin cậy của $name.';
  }

  @override
  String get localCopiesSection => 'Bản sao cục bộ';

  @override
  String get forYou => 'Dành Cho Bạn';

  @override
  String get stopThese => 'Dừng Loại Này';

  @override
  String get addToTasks => 'Thêm vào Công việc';

  @override
  String get showInTranscript => 'Hiển thị bản chép lời';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Hạn vào khoảng $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Hạn dự kiến $date';
  }

  @override
  String get openTask => 'Mở công việc';

  @override
  String get completeTask => 'Hoàn thành công việc';

  @override
  String get reopenTask => 'Mở lại công việc';

  @override
  String get addingToTasks => 'Đang thêm vào Công việc';

  @override
  String get taskAddedToTasks => 'Đã tạo nhiệm vụ';

  @override
  String get completedStatus => 'Đã hoàn thành';

  @override
  String get notCompletedStatus => 'Đang chờ';

  @override
  String get referralAffiliate => 'Chương trình tiếp thị liên kết';

  @override
  String get referralCampaignTerms =>
      'Bạn bè được giảm 10% thiết bị Omi. Lượt mua của 2 người bạn khác nhau đầu tiên mở khóa 2 tháng Pro, lượt mua của 3 người bạn khác nhau tiếp theo thêm 3 tháng. Tối đa 5 bạn và tổng cộng 5 tháng.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months tháng Pro · $count/$target lượt mua';
  }

  @override
  String get referralClaim => 'Nhận thưởng';

  @override
  String referralClaimed(int months) {
    return 'Đã nhận $months tháng Pro';
  }

  @override
  String get referralRewardPending => 'Phần thưởng được giữ đến khi gói trả phí kết thúc.';

  @override
  String get referralCampaignTitle => 'Giới thiệu Omi. Nhận Pro miễn phí.';

  @override
  String get referralCampaignSubtitle => 'Họ được giảm 10% khi mua Omi. Bạn nhận tối đa 5 tháng Pro.';

  @override
  String get referralShareInvite => 'Chia sẻ lời mời';

  @override
  String get referralYourRewards => 'Phần thưởng của bạn';

  @override
  String get referralRewardFirstTitle => '2 tháng Pro';

  @override
  String get referralRewardFirstDetail => 'Khi 2 bạn bè mua Omi';

  @override
  String get referralRewardSecondTitle => 'Thêm 3 tháng';

  @override
  String get referralRewardSecondDetail => 'Khi thêm 3 bạn bè mua';

  @override
  String get referralClaimShort => 'Nhận';

  @override
  String get paymentDeclinedTitle => 'Thẻ của bạn đã bị từ chối';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Cập nhật thẻ, hoặc dùng lại $plan với $price mỗi tháng';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Khoản thanh toán hằng năm $yearly của bạn không thành công. Từ ngày $date trở đi, chúng tôi sẽ chuyển bạn sang gói hằng tháng với giá $monthly mỗi tháng. Hãy cập nhật thẻ để tiếp tục gói hằng năm, hoặc hủy trong $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Bạn hiện đang dùng gói hằng tháng';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'Vào ngày $date, $price đã được trừ và gói sẽ gia hạn hằng tháng. Hủy trong $settings. Để được hoàn tiền, hãy viết thư tới $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Gói Omi của bạn chưa bắt đầu. Hãy cập nhật thẻ để bật gói.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Cập nhật thẻ để tiếp tục dùng $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Cập nhật thẻ để dùng lại $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Có nhiệm vụ được liên kết';

  @override
  String get hasTasksFilter => 'Có nhiệm vụ';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Bản cập nhật chưa được cài đặt. Mặt dây của bạn vẫn hoạt động với firmware hiện tại ($version). Vui lòng liên hệ hỗ trợ thay vì thử cập nhật lại.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Chuyển sang gói tháng';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price mỗi tháng';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Thay cho khoản phí năm $yearly chưa thanh toán. Gia hạn hằng tháng. Hủy bất cứ lúc nào.';
  }

  @override
  String get monthlySwitchDeclined => 'Thanh toán bị từ chối. Gói của bạn không thay đổi.';

  @override
  String get monthlySwitchUnavailable => 'Hiện chưa thể chuyển. Hãy cập nhật thẻ thay vào đó.';

  @override
  String get monthlySwitchDoneTitle => 'Bạn đã chuyển sang trả theo tháng';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'Đã thanh toán $price hôm nay. Gia hạn hằng tháng.';
  }

  @override
  String get processingDeleteScopeChanged => 'Danh sách đang xử lý đã thay đổi. Hãy kiểm tra danh sách rồi thử lại.';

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
      other: '$limitString phút miễn phí',
      one: '$limitString phút miễn phí',
    );
    return 'Đã dùng $usedString/$_temp0';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Đặt lại vào $date';
  }

  @override
  String get freeCapBody => 'Tính năng chép lời miễn phí trên đám mây đã tạm dừng.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Chép lời trên đám mây không giới hạn';

  @override
  String get freeCapProAccuracy => 'Độ chính xác cao nhất';

  @override
  String get freeCapProWaiting => 'Chép lời các bản ghi đang chờ';

  @override
  String get planChoiceRowTitle => 'Chọn cách tiếp tục chép lời';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro hoặc trên điện thoại này';

  @override
  String get freeCapPhoneSubtitle => 'Miễn phí. Giữ nguyên cho đến khi bạn chuyển lại.';

  @override
  String get transcribingOnThisPhone => 'Đang chép lời trên điện thoại này';

  @override
  String get getPro => 'Nâng cấp Pro';

  @override
  String get unlock => 'Mở khóa';

  @override
  String get transcribeWith => 'Chép lời bằng';

  @override
  String get omiCloud => 'Đám mây Omi';

  @override
  String get thisPhone => 'Điện thoại này';

  @override
  String get onDeviceReady => 'Sẵn sàng';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Còn $left/$limit phút · đặt lại vào $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return 'Có $minutes phút đám mây';
  }

  @override
  String get switchBack => 'Chuyển lại';

  @override
  String get setUpThisPhone => 'Thiết lập điện thoại này';

  @override
  String get speechRecognition => 'Nhận dạng giọng nói';

  @override
  String get audioStaysOnPhone => 'Âm thanh ở lại trên điện thoại';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Tải xuống $size MB';
  }

  @override
  String get downloadNow => 'Tải ngay';

  @override
  String get onWifiLater => 'Sau, qua Wi-Fi';

  @override
  String get conversationWritingSummary => 'Đang viết bản tóm tắt của bạn…';

  @override
  String get onTheWayServerWork => 'Công việc do máy chủ báo cáo';

  @override
  String get finishNothingToProcess => 'Chưa có gì để xử lý.';

  @override
  String get finishStillProcessing => 'Vẫn đang xử lý. Nó sẽ xuất hiện ở Trang chủ.';

  @override
  String get finishBackToHome => 'Về Trang chủ';

  @override
  String get conversationSummaryWhenItEnds => 'Bản tóm tắt khi cuộc trò chuyện này kết thúc';

  @override
  String get deviceUploadsWaitingOnServer => 'Các bản tải lên đang chờ trên máy chủ';

  @override
  String get syncSectionUploaded => 'Đã tải lên';

  @override
  String get deviceUploadsWaitingOnServerSubtitle =>
      'Âm thanh của bạn vẫn an toàn trên thiết bị hoặc điện thoại của bạn';

  @override
  String conversationSummaryThrough(String time) {
    return 'Tóm tắt đến $time';
  }

  @override
  String get conversationRecentTranscript => 'Bản chép lời gần đây';

  @override
  String get finishAlreadySaved => 'Đã lưu rồi. Đã có ở Trang chủ.';

  @override
  String get finishAudioNotReceived => 'Âm thanh vẫn đang được gửi tới.';

  @override
  String get finishFailedOffline => 'Không thực hiện được. Bản ghi âm của bạn vẫn an toàn.';

  @override
  String get finishFailed => 'Không thực hiện được. Bản ghi âm của bạn vẫn an toàn.';

  @override
  String get micBlockedCannotRecord => 'Hãy cấp quyền micrô để ghi âm.';

  @override
  String get couldNotStartRecording => 'Không thể bắt đầu ghi âm.';

  @override
  String get restorePurchasesFailed => 'Không thể kiểm tra gói của bạn.';

  @override
  String get firmwareCheckFailed => 'Không thể kiểm tra bản cập nhật.';

  @override
  String get conversationStillPublic => 'Mục này vẫn đang được chia sẻ bằng liên kết.';

  @override
  String get goalSaveFailed => 'Không thể lưu mục tiêu của bạn.';

  @override
  String get goalDeleteFailed => 'Không thể xóa. Mục tiêu đã được khôi phục.';

  @override
  String get goalsLoadFailed => 'Không thể tải mục tiêu của bạn.';

  @override
  String get missingTargetEndedRecording => 'Bản ghi âm đó đã kết thúc.';

  @override
  String get missingTargetMemory => 'Kỷ niệm đó không còn nữa.';

  @override
  String get missingTargetTask => 'Nhiệm vụ đó không còn nữa.';

  @override
  String get missingTargetConversation => 'Không thể mở cuộc trò chuyện này.';

  @override
  String get couldNotRefreshConversations => 'Không thể làm mới.';

  @override
  String get connectDeviceForOfflineSync => 'Kết nối Omi của bạn để đồng bộ.';

  @override
  String get useDifferentAccountMessage => 'Bạn sẽ bị đăng xuất và cài đặt Omi trên điện thoại này sẽ được đặt lại.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Không tìm thấy kính. Kính đã bật chưa?';

  @override
  String get couldNotMoveTask => 'Không thể di chuyển nhiệm vụ.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã xóa. $count nhiệm vụ bị khóa đã được giữ lại.',
      one: 'Đã xóa. 1 nhiệm vụ bị khóa đã được giữ lại.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Không thể lưu thay đổi này.';

  @override
  String get couldNotLoadNotificationSettings => 'Không thể tải cài đặt của bạn.';

  @override
  String get waitForOmiToFinish => 'Hãy đợi Omi hoàn tất.';

  @override
  String get voiceNoteTooShort => 'Quá ngắn. Hãy giữ để ghi âm.';

  @override
  String get submitAppMissingFields => 'Thêm tên, mô tả, hình ảnh, danh mục và tính năng để gửi.';

  @override
  String get appSetupNotFinished => 'Thiết lập chưa hoàn tất.';

  @override
  String get finishNothingKeptTitle => 'Không có gì để lưu lại';

  @override
  String get submitAppFinishDetails => 'Hoàn tất phần tính năng và giá ở trên để gửi.';

  @override
  String get finishNothingNew => 'Chưa có gì mới.';

  @override
  String get takingLongerThanUsual => 'Hơi lâu hơn bình thường. Kết quả sẽ có ở Trang chủ.';

  @override
  String get couldNotCheckOnIt => 'Không thể kiểm tra. Hãy thử lại.';

  @override
  String get upgradeToOpenThisOne => 'Hãy nâng cấp để mở cuộc trò chuyện này.';

  @override
  String get missingTargetConversationGone => 'Cuộc trò chuyện đó đã bị xóa.';

  @override
  String get cantConnectRightNow => 'Không thể kết nối ngay lúc này.';

  @override
  String get loadOlderFailed => 'Không thể tải các mục cũ hơn. Chạm để thử lại.';

  @override
  String listeningWithDuration(String duration) {
    return 'Đang nghe · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Hãy đợi đến khi kết thúc rồi hãy thay đổi.';

  @override
  String get finishedSummaryReady => 'Đã có tóm tắt';

  @override
  String get writingSummaryStatus => 'Đang viết tóm tắt…';

  @override
  String get stillWorkingOnIt => 'Vẫn đang xử lý.';

  @override
  String get deviceReadyToUse => 'Sẵn sàng để sử dụng';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Firmware trên thiết bị của bạn quá cũ để cài đặt bản cập nhật này. Hãy liên hệ bộ phận hỗ trợ để được giúp cập nhật thiết bị.';

  @override
  String get firmwareUpdateAppRequired =>
      'Bản cập nhật firmware này yêu cầu phiên bản ứng dụng Omi mới hơn. Hãy cập nhật ứng dụng từ cửa hàng ứng dụng của bạn, rồi kiểm tra lại.';

  @override
  String get quietPayerTitle => 'Không có bản ghi nào trong 5 ngày';

  @override
  String get quietPayerMessage => 'Hãy kiểm tra Omi của bạn.';

  @override
  String get quietPayerCheck => 'Kiểm tra';

  @override
  String get playManageSubscription => 'Quản lý gói đăng ký';

  @override
  String get playBilledByGoogle => 'Thanh toán qua Google Play';

  @override
  String get playPurchasePending => 'Thanh toán đang chờ xử lý. Omi Pro bắt đầu ngay khi Google Play xác nhận.';

  @override
  String get playRestoreOtherSignIn =>
      'Omi Pro của bạn nằm trên tài khoản khác. Hãy đăng nhập bằng tài khoản đã dùng để mua hoặc liên hệ hỗ trợ.';

  @override
  String get playRestoreUnavailable => 'Không thể xác minh giao dịch mua. Hãy thử lại hoặc liên hệ hỗ trợ.';

  @override
  String get playRestoreSwitch => 'Đổi tài khoản';

  @override
  String get playRestoreSupport => 'Liên hệ hỗ trợ';

  @override
  String get playPurchaseOtherAccount => 'Giao dịch Google Play này thuộc về một tài khoản Omi khác.';

  @override
  String get playPurchaseNotConfirmed => 'Chưa thể xác nhận giao dịch. Chúng tôi sẽ tự động thử lại.';

  @override
  String get playRenewalTerms =>
      'Tự động gia hạn theo giá hiển thị cho đến khi bạn hủy. Quản lý hoặc hủy bất cứ lúc nào trong Google Play.';

  @override
  String get playPaidAppUnavailable => 'Không có trên Android';

  @override
  String get pageNotAvailableInApp => 'Trang này không khả dụng trong ứng dụng.';

  @override
  String get shopOrderPlacedCheckEmail => 'Đã đặt hàng. Kiểm tra email để xem xác nhận.';

  @override
  String get prepaidCodeOnlyEntry => 'Đổi mã trả trước';

  @override
  String get prepaidCodeOnlyDiscountError => 'Chỉ có thể đổi mã đã được thanh toán đầy đủ trước tại đây.';

  @override
  String get prepaidCodeEntry => 'Bạn có mã?';

  @override
  String get prepaidCodeTitle => 'Đổi mã';

  @override
  String get prepaidCodeFieldHint => 'Nhập mã của bạn';

  @override
  String get prepaidCodeRedeem => 'Đổi';

  @override
  String get prepaidCodeRedeemed => 'Đã đổi mã';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Mã này không hợp lệ. Hãy kiểm tra và thử lại.',
        'used': 'Mã này đã được sử dụng.',
        'expired': 'Mã này đã hết hạn.',
        'hasPlan': 'Bạn đã có gói. Mã của bạn chưa được sử dụng. Hãy đổi mã sau khi gói của bạn kết thúc.',
        'notPrepaid': 'Không thể đổi mã này tại đây. Hãy dùng khi bạn chọn gói.',
        'notEligible': 'Không thể dùng mã này cho tài khoản này.',
        'rateLimited': 'Quá nhiều lần thử. Hãy thử lại sau.',
        'other': 'Đã xảy ra lỗi. Vui lòng thử lại.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Thanh toán qua omi.me. Hủy tại đây bất cứ lúc nào.';

  @override
  String get playStripeBilledOnWebShort => 'Thanh toán qua omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Gói $plan của bạn đang tạm dừng.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Thiết bị của bạn đã dùng phiên bản firmware mới nhất được hỗ trợ';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Hãy đồng bộ bản ghi âm của bạn trước';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Một số bản ghi âm vẫn còn trên thiết bị của bạn. Hãy đợi chúng đồng bộ xong lên điện thoại, sau đó bắt đầu cập nhật.';

  @override
  String get deleteFromServerTitle => 'Xóa ở mọi nơi?';

  @override
  String get deleteFromServerMessage =>
      'Bản ghi này đã được tải lên nhưng chưa được chép lời. Xóa bản ghi cũng sẽ xóa vĩnh viễn bản sao trên máy chủ của Omi, nên nó sẽ không bao giờ được chép lời. Không thể hoàn tác thao tác này.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Đã được chép lời. Hãy xóa cuộc trò chuyện của nó để gỡ bỏ.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Bản ghi này vẫn sẽ được xử lý. Bạn có thể xóa cuộc trò chuyện khi nó xuất hiện.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Xóa tại đây sẽ xóa bản sao trên điện thoại. Cuộc trò chuyện của những bản ghi đã được chép lời vẫn được giữ lại.';

  @override
  String get batteryRestartToRefresh => 'Khởi động lại Omi để làm mới';

  @override
  String get transcriptHoldLineHint => 'Nhấn và giữ một dòng để đặt tên cho người đang nói.';

  @override
  String get experimentalDesign => 'Thiết kế thử nghiệm';

  @override
  String get experimentalDesignDescription => 'Dùng thử thiết kế mới trước khi phát hành.';

  @override
  String get endConversationShort => 'Kết thúc';

  @override
  String get storageUploadedTitle => 'Đã tải lên';

  @override
  String get storageUploadedSubtitle => 'Đã chuyển thành văn bản. Xóa bản sao trên điện thoại sẽ không mất gì.';

  @override
  String get storageFreeUpSpace => 'Giải phóng dung lượng';

  @override
  String get storageNotUploadedTitle => 'Chưa tải lên';

  @override
  String get storageNotUploadedWarning => 'Xóa sẽ làm mất vĩnh viễn âm thanh này.';

  @override
  String get storageDeleteEverything => 'Xóa tất cả';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Giải phóng $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Xóa bản sao âm thanh đã chuyển thành văn bản trên điện thoại này. Các cuộc trò chuyện của bạn vẫn được giữ nguyên.';

  @override
  String get storageDeletePendingMessage =>
      'Âm thanh này chưa được tải lên nên không thể khôi phục. Việc đồng bộ hóa sẽ tạm dừng trong khi xóa.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Xóa toàn bộ $duration âm thanh?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Bao gồm $duration chưa được tải lên và không thể khôi phục. Việc đồng bộ hóa sẽ tạm dừng trong khi xóa.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Xóa mọi bản ghi âm được lưu trên điện thoại này. Các cuộc trò chuyện của bạn vẫn được giữ nguyên.';

  @override
  String get storageClearStopping => 'Đang dừng đồng bộ hóa…';

  @override
  String storageClearDeleting(String progress) {
    return 'Đang xóa… $progress';
  }

  @override
  String get storageClearVerifying => 'Đang kiểm tra phần còn lại…';

  @override
  String storageClearDone(String duration) {
    return 'Đã xóa $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Đã xóa $deleted. Không thể xóa $remaining.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration vẫn còn trên Omi của bạn. Hãy kết nối và thử lại.';
  }

  @override
  String get storageClearFailed => 'Không thể xóa. Vui lòng thử lại.';

  @override
  String get syncDetailsBeingChecked => 'Bản sao lưu của các cuộc trò chuyện đã lưu';

  @override
  String get consentPromisesTitle => 'Cuộc trò chuyện vẫn thuộc về bạn';

  @override
  String get consentPromiseEncrypted => 'Được mã hóa khi truyền và khi lưu trữ.';

  @override
  String get consentPromiseOpenSource => 'Omi là mã nguồn mở, nên bất kỳ ai cũng có thể kiểm tra ứng dụng làm gì.';

  @override
  String get consentPromiseDeleteAnytime =>
      'Xóa bất kỳ cuộc trò chuyện nào hoặc toàn bộ dữ liệu của bạn bất cứ lúc nào.';

  @override
  String get consentPromiseNoTraining =>
      'Các đối tác AI của chúng tôi không dùng cuộc trò chuyện của bạn để huấn luyện mô hình.';

  @override
  String get permissionPrimingBlocked => 'Tính năng này đang tắt trong Cài đặt. Hãy bật ở đó để sử dụng.';

  @override
  String get permissionPrimingNotificationsTitle => 'Nhận các việc cần làm tiếp theo ngay khi sẵn sàng';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi gửi bản tóm tắt cuộc trò chuyện, lời nhắc công việc và câu trả lời từ các ứng dụng của bạn. Bạn có thể thay đổi bất cứ lúc nào trong Cài đặt.';

  @override
  String get permissionPrimingNotificationsCta => 'Cho phép thông báo';

  @override
  String get permissionPrimingNotificationsSample => 'Đoạn chat với Sam: 3 tin nhắn cần gửi tiếp';

  @override
  String get permissionPrimingLocationTitle => 'Ghi nhớ nơi mọi việc diễn ra';

  @override
  String get permissionPrimingLocationBody =>
      'Omi sử dụng vị trí của bạn để ghi lại các cuộc trò chuyện diễn ra ở đâu và cung cấp câu trả lời dựa trên vị trí trong trò chuyện (như thời tiết và các địa điểm lân cận) bằng AI và tìm kiếm web. Bạn có thể thay đổi bất kỳ lúc nào trong Cài đặt.';

  @override
  String get permissionPrimingLocationCta => 'Cho phép vị trí';

  @override
  String get permissionPrimingLocationSample => 'Cà phê với Sam · Trung tâm thành phố';

  @override
  String get permissionPrimingBackgroundTitle => 'Để Omi tiếp tục chạy trong nền';

  @override
  String get pairingHavingTrouble => 'Bạn gặp sự cố?';

  @override
  String get pairingHoldCloseTitle => 'Giữ Omi gần điện thoại';

  @override
  String get pairingLookingForOmi => 'Đang tìm Omi của bạn…';

  @override
  String get pairingConnecting => 'Đang kết nối…';

  @override
  String get pairingConnected => 'Đã kết nối';

  @override
  String get pairingClosedCheckLight => 'Không có đèn? Nhấn nút một lần để bật.';

  @override
  String get pairingClosedCheckCharge => 'Vẫn không có đèn? Sạc trong vài phút.';

  @override
  String get pairingClosedCheckNear => 'Đặt thiết bị cạnh điện thoại, rồi thử lại.';

  @override
  String get pairingPickerClosed => 'Không có thiết bị nào được chọn.';

  @override
  String get pairingReadyTitle => 'Omi của bạn đã sẵn sàng';

  @override
  String get firstMemoryListeningDevice => 'Đang nghe qua Omi';

  @override
  String get firstMemoryListeningPhone => 'Đang nghe qua điện thoại';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi cần micro để nghe bạn.';

  @override
  String get firstMemoryAllowMicrophone => 'Cho phép dùng micro';

  @override
  String get firstMemoryCouldNotStart => 'Omi không thể bắt đầu nghe. Bạn có thể bỏ qua bước này lúc này.';

  @override
  String get firstMemoryFreeTalkTitle => 'Kể cho Omi nghe về tuần của bạn';

  @override
  String get firstMemoryFreeTalkDevice => 'Cứ nói tự nhiên. Omi đã nghe rồi, không cần bấm nút nào.';

  @override
  String get firstMemoryFreeTalkPhone => 'Cứ nói tự nhiên. Hiện Omi đang nghe qua điện thoại của bạn.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Ví dụ: bạn đang làm gì, bạn thích làm gì lúc rảnh hoặc tuần này bạn sẽ gặp ai.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Lời bạn nói sẽ hiện ở đây khi bạn trò chuyện.';

  @override
  String get pairingAddDevice => 'Thêm thiết bị';

  @override
  String get pairingAddDeviceHint => 'Bật thiết bị và giữ thiết bị gần điện thoại, sau đó chạm vào Thêm thiết bị.';

  @override
  String get pairingLookingForDevice => 'Đang tìm thiết bị…';

  @override
  String get pairingConnectFailed =>
      'Không thể kết nối. Kiểm tra xem đèn có màu đỏ và thiết bị có ở cạnh điện thoại không, hoặc chọn thiết bị khác.';

  @override
  String get pairingPickerUnavailable => 'Chúng tôi không thể bắt đầu kết nối. Vui lòng thử lại sau ít phút.';

  @override
  String get pairingSetupFailed => 'Chưa hoàn tất thiết lập. Hãy giữ thiết bị gần điện thoại rồi thử lại.';

  @override
  String get deviceOnboardingSkipStep => 'Bỏ qua bước này';

  @override
  String get voiceProfileNotesOnTheWay => 'Ghi chú của bạn đang được chuyển đến Trang chủ';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi đang ghi âm một cuộc trò chuyện. Hãy mở cuộc trò chuyện đó ở đầu Trang chủ và nhấn “Kết thúc cuộc trò chuyện”, rồi quay lại để dạy Omi giọng nói của bạn.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Lùi lại $seconds giây';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Tiến lên $seconds giây';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Thời gian nói $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Phát đoạn ghi âm tại $time';
  }

  @override
  String get speakerClipStop => 'Dừng đoạn ghi âm';

  @override
  String playbackSpeedChange(String speed) {
    return 'Đổi tốc độ thành $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'từ Omi của bạn';

  @override
  String get deviceNotUploading => 'Không tải lên';

  @override
  String get deviceSafeOnPhone => 'an toàn trên điện thoại này';

  @override
  String deviceUploadingQueue(String duration) {
    return 'Đang tải lên $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Đang chuyển âm thanh từ Omi sang điện thoại này. Các cuộc trò chuyện sẽ xuất hiện khi âm thanh được chuyển đến.';

  @override
  String get uploadsNotGoingThrough => 'Tải lên không thành công';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bản ghi âm vẫn an toàn trên điện thoại này. Omi sẽ tự thử lại.',
      one: '1 bản ghi âm vẫn an toàn trên điện thoại này. Omi sẽ tự thử lại.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Không thể tải lên';

  @override
  String get localAudioKeepRecent => '7 ngày gần nhất';

  @override
  String get localAudioKeepAlways => 'Luôn luôn';

  @override
  String get localAudioKeepRecentSubtitle => 'Các cuộc trò chuyện gần đây phát ngay. Tối đa 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Mọi bản ghi âm đều được giữ trên điện thoại này.';

  @override
  String get syncCardNoNewRecordings => 'Không có bản ghi âm mới cần đồng bộ';

  @override
  String get deviceAlsoCatchingUp => 'cũng đang chuyển từ Omi của bạn';

  @override
  String localAudioKeepDays(int days) {
    return '$days ngày';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Cho đến khi bạn xóa';

  @override
  String get localAudioKeepCurrentSubtitle => 'Cài đặt hiện tại của bạn. Chọn một tùy chọn bên dưới để thay đổi.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Chỉ giữ 7 ngày gần nhất?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Âm thanh cũ hơn 7 ngày sẽ bị xóa khỏi điện thoại này. Các cuộc trò chuyện vẫn còn, cùng với âm thanh Omi lưu trên đám mây.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Xóa âm thanh cũ';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bản ghi âm đang chờ',
      one: '1 bản ghi âm đang chờ',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Được lưu an toàn · Mở khóa để đọc';

  @override
  String get homeLockedSubtitleNoPlans => 'Được lưu an toàn · tạm dừng xử lý';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ghi chú cũ hơn',
      one: '1 ghi chú cũ hơn',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Hơn 30 ngày · không bị xóa';

  @override
  String get olderNotesTitle => 'Cũ hơn 30 ngày';

  @override
  String get olderNotesPlan => 'Gói miễn phí hiển thị ghi chú trong 30 ngày qua. Pro hiển thị lại các ghi chú cũ hơn.';

  @override
  String get freeHistoryNoticeTitle => 'Ghi chú cũ hơn sẽ cần Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Từ $date, gói miễn phí hiển thị ghi chú trong $days ngày qua. Ghi chú cũ hơn sẽ bị ẩn, không bị xóa. Pro hiển thị lại tất cả. Bạn có thể xuất mọi thứ bất cứ lúc nào trong Cài đặt, ở mục $page.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Không có gì bị xóa. Bạn có thể xuất mọi thứ trong Cài đặt, ở mục $page.';
  }

  @override
  String get homeTakingLonger => 'Mất lâu hơn bình thường';

  @override
  String get homeFinishingOpensWhenReady => 'Sẽ mở ngay khi sẵn sàng';

  @override
  String get activityOnThisPhone => 'Trên điện thoại này';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Không xác định được tài khoản đã tạo $count bản ghi âm trên điện thoại này. Các bản ghi âm vẫn còn trên điện thoại.',
      many:
          'Không xác định được tài khoản đã tạo $count bản ghi âm trên điện thoại này. Các bản ghi âm vẫn còn trên điện thoại.',
      few:
          'Không xác định được tài khoản đã tạo $count bản ghi âm trên điện thoại này. Các bản ghi âm vẫn còn trên điện thoại.',
      one:
          'Không xác định được tài khoản đã tạo $count bản ghi âm trên điện thoại này. Bản ghi âm vẫn còn trên điện thoại.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bản ghi âm, chỉ được lưu trên điện thoại này',
      one: '1 bản ghi âm, chỉ được lưu trên điện thoại này',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Chép lời tất cả';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Không thể hoàn tất “$title”';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Không thể hoàn tất một cuộc trò chuyện';

  @override
  String get homeRecordingCouldNotSend => 'Không thể gửi một bản ghi âm';

  @override
  String get cancelCheckMyOmi => 'Kiểm tra Omi của tôi';

  @override
  String get firstMemoryKeepTalking => 'Tiếp tục nói…';

  @override
  String get firstMemoryGotYourVoice => 'Đã nhận diện giọng nói của bạn';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/tháng';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Tiết kiệm $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Đã lưu. Đã bắt đầu cuộc trò chuyện mới.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Tắt / Bật tiếng';

  @override
  String get pairingWakeStepPress => 'Nhấn nút cho đến khi Omi rung.';

  @override
  String get pairingWakeStepLight =>
      'Tìm đèn đỏ, sáng liên tục hoặc nhấp nháy. Đèn đỏ nghĩa là thiết bị đang bật và sẵn sàng ghép nối. Đèn đã đỏ rồi? Vậy là xong.';

  @override
  String get pairingWakeStepClose => 'Đặt thiết bị ngay cạnh điện thoại, rồi nhấn Tiếp tục.';

  @override
  String get pairingChooseDifferentDevice => 'Chọn thiết bị khác';

  @override
  String get pairingStillConnecting =>
      'Vẫn đang kết nối… Kiểm tra xem đèn có màu đỏ và thiết bị có ở ngay cạnh điện thoại không.';

  @override
  String get pairingSwitchingDevice => 'Đang kết thúc kết nối này…';

  @override
  String get pairingHelpTitle => 'Trợ giúp ghép nối';

  @override
  String get pairingHelpLightTitle => 'Ý nghĩa của đèn';

  @override
  String get pairingHelpLightRed => 'Đỏ: đang bật và sẵn sàng ghép nối';

  @override
  String get pairingHelpLightBlinking => 'Đỏ nhấp nháy: đang bật và chờ điện thoại cài đặt đồng hồ';

  @override
  String get pairingHelpLightBlue => 'Xanh dương: đã kết nối với điện thoại';

  @override
  String get pairingHelpLightOff => 'Không có đèn: thiết bị đang tắt hoặc hết pin. Hãy sạc trong vài phút.';

  @override
  String get pairingHelpPowerTitle => 'Bật và tắt thiết bị';

  @override
  String get pairingHelpTurnOn => 'Để bật: nhấn nút cho đến khi Omi rung.';

  @override
  String get pairingHelpTurnOff => 'Để tắt: nhấn giữ nút trong 3 giây.';

  @override
  String get pairingHelpWaitAfterOff => 'Vừa tắt thiết bị? Hãy đợi vài giây rồi bật lại.';

  @override
  String get pairingHelpStillTitle => 'Vẫn không kết nối được?';

  @override
  String get pairingHelpKeepClose => 'Đặt Omi ngay cạnh điện thoại và bật Bluetooth.';

  @override
  String get pairingHelpRestart => 'Tắt rồi bật lại Omi, sau đó thử lại.';

  @override
  String get pairingHelpOtherDevices => 'Bạn đang dùng thiết bị khác? Xem tất cả thiết bị được hỗ trợ';

  @override
  String get connectClaudeTitle => 'Kết nối Claude';

  @override
  String get connectClaudeStepCopy => 'Chúng tôi sẽ sao chép liên kết máy chủ của Omi';

  @override
  String get connectClaudeStepAdd => 'Dán liên kết vào trình kết nối tùy chỉnh';

  @override
  String get connectClaudeStepApprove => 'Nhấn Add, rồi Connect và đăng nhập vào Omi';

  @override
  String get connectClaudeStepRoutine => 'Đặt tên là Omi và dán nội dung chúng tôi đã sao chép';

  @override
  String get connectClaudeStepApi => 'Nhấn API, rồi nhấn Create';

  @override
  String get connectClaudeStepToken => 'Sao chép token, quay lại và dán';

  @override
  String get connectClaudePasteEmpty => 'Không có gì để dán. Hãy sao chép trong Claude trước.';

  @override
  String get connectClaudeTokenMissing => 'Đó không phải là token. Hãy sao chép token trong Claude rồi dán vào đây.';

  @override
  String get connectClaudeRejected =>
      'Claude không chấp nhận token này. Hãy tạo token mới trong Claude rồi dán vào đây.';

  @override
  String get connectClaudeStepLink => 'Nhấn Done, sao chép liên kết API, quay lại và dán';

  @override
  String get connectClaudeLinkMissing =>
      'Đó không phải là liên kết API. Hãy sao chép liên kết trong Claude rồi dán vào đây.';

  @override
  String get connectClaudeOpen => 'Sao chép liên kết và mở Claude';

  @override
  String get disconnectClaude => 'Ngắt kết nối Claude';

  @override
  String get disconnectClaudeQuestion => 'Ngắt kết nối Claude?';

  @override
  String get disconnectClaudeMessage =>
      'Claude sẽ không còn đọc được ký ức, cuộc trò chuyện hoặc nhiệm vụ Omi của bạn.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Nếu Claude yêu cầu OAuth Client ID, hãy nhập $clientId và để trống client secret.';
  }

  @override
  String get connectAiPromptGearHint => 'Kết nối ChatGPT, Claude hoặc các agent của bạn bất cứ lúc nào trong Cài đặt.';

  @override
  String get recapNotifyTitle => 'Bản tóm tắt hằng ngày đã sẵn sàng';

  @override
  String get recapNotifyBody =>
      'Omi tóm tắt ngày của bạn: những điểm nổi bật, quyết định và nhiệm vụ. Bật thông báo để nhận từng bản tóm tắt ngay khi sẵn sàng.';

  @override
  String get recapNotifyAllow => 'Bật thông báo';

  @override
  String get livePreviewLiveTextReason => 'Xem các từ của bạn xuất hiện khi bạn nói.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Nếu bắt đầu hôm nay, thu phí lần đầu khoảng $date';
  }

  @override
  String get storageDeleteFromPhone => 'Xóa khỏi điện thoại này';

  @override
  String get storageDeleteFromOmi => 'Xóa khỏi Omi của bạn';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Xóa $duration khỏi điện thoại này?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Xóa $duration khỏi Omi của bạn?';
  }

  @override
  String get pairingYourDevices => 'Thiết bị của bạn';

  @override
  String get pairingYourDevicesHint => 'Chạm vào thiết bị bạn muốn kết nối.';

  @override
  String get pairingDeviceNearby => 'Ở gần';

  @override
  String get pairingDeviceNotNearby => 'Không ở gần';

  @override
  String get pairingDeviceChecking => 'Đang kiểm tra…';

  @override
  String get pairingDeviceCurrent => 'Thiết bị hiện tại';

  @override
  String get pairingDeviceCouldNotConnect => 'Không thể kết nối';

  @override
  String get pairingDeviceOptions => 'Tùy chọn thiết bị';

  @override
  String get pairingRemoveDevice => 'Gỡ khỏi Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Không thể gỡ thiết bị này. Hãy thử lại hoặc gỡ thiết bị trong Cài đặt > Omi > Phụ kiện.';

  @override
  String get pairingPairNewDevice => 'Ghép nối thiết bị mới';

  @override
  String get pairingNewDeviceHint =>
      'Đã kết nối trước đây? Chọn thiết bị đó ở trên. Với thiết bị mới, hãy bật nó và giữ gần điện thoại của bạn.';

  @override
  String get voiceSetupTitle => 'Dạy Omi nhận biết giọng nói';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total hoàn tất';
  }

  @override
  String get voiceSetupReadyTitle => 'Đã bật nhận diện giọng nói';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Số giọng nói Omi nhận ra: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Giọng nói của bạn';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi nhận diện được giọng nói của bạn';

  @override
  String get voiceSetupOwnVoiceTodo => 'Để Omi không nhầm bạn với người khác';

  @override
  String get voiceSetupCloudAudio => 'Âm thanh đám mây';

  @override
  String get voiceSetupCloudAudioDone => 'Bản ghi được lưu để Omi có thể học từ đó';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi học từng giọng nói từ các bản ghi đã lưu';

  @override
  String get voiceSetupRemember => 'Ghi nhớ giọng nói của người bạn nhắc tên';

  @override
  String get voiceSetupRememberDone => 'Omi lưu một mẫu giọng nói ngắn của mỗi người bạn nhắc tên';

  @override
  String get voiceSetupRememberTodo => 'Khi bạn nhắc đến ai đó, Omi lưu một mẫu giọng nói ngắn';

  @override
  String get voiceSetupTurnOn => 'Bật';

  @override
  String get voiceSetupTeach => 'Dạy Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Bật tùy chọn này để lần sau Omi nhận diện được $name.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Âm thanh đám mây đang tắt';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi học giọng nói từ các bản ghi đã lưu. Bật âm thanh đám mây để Omi nhận diện được $name.';
  }

  @override
  String get voiceNotSaved => 'Chưa lưu giọng nói';

  @override
  String get personVoiceSection => 'Giọng nói';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi nhận diện được giọng nói của $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi đang học giọng nói của $name…';
  }

  @override
  String get personVoiceNoSample => 'Chưa có mẫu giọng nói';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Gắn nhãn $name trong một cuộc trò chuyện để Omi lưu một mẫu giọng nói ngắn.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Thêm khoảng $seconds s lời nói rõ ràng từ $name là đủ.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi cũng cần mẫu giọng nói của $name. Trước tiên, hãy hoàn tất thiết lập giọng nói trong mục Mọi người.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi cũng cần mẫu giọng nói của $name. Hãy gắn nhãn người đó trong một cuộc trò chuyện.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Không thể xóa tất cả: đã xóa $deleted/$total. Hãy thử lại với những người còn lại.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi đang ghi âm một cuộc trò chuyện. Hãy kết thúc cuộc trò chuyện; Omi sẽ lưu như thường lệ rồi lắng nghe giọng nói của bạn.';

  @override
  String get voiceProfileEndAndTeach => 'Kết thúc cuộc trò chuyện và dạy';

  @override
  String get voiceProfileOmiPaused => 'Omi của bạn đang tạm dừng. Hãy tiếp tục ghi âm để dạy Omi giọng nói của bạn.';

  @override
  String get voiceProfileCouldNotResume => 'Không thể tiếp tục ghi âm. Hãy thử lại.';

  @override
  String get voiceProfileCouldNotEnd => 'Không thể kết thúc cuộc trò chuyện. Hãy thử lại.';

  @override
  String get voiceSetupReadyEmpty => 'Hãy nêu tên ai đó trong cuộc trò chuyện để Omi học giọng nói của họ';

  @override
  String get storageOnThisPhone => 'Trên điện thoại này';

  @override
  String get storageOnYourOmi => 'Trên Omi của bạn';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'Trên điện thoại này $phone · Trên Omi của bạn $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Xóa $duration âm thanh?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration trên điện thoại của bạn';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi đã giữ bản ghi âm này trên điện thoại của bạn. Điện thoại sẽ chép lời miễn phí khi đang sạc.';

  @override
  String get phoneKeptAudioTranscribing => 'Đang phiên âm trên điện thoại này…';

  @override
  String get phoneKeptAudioSettingUp => 'Đang chuẩn bị phiên âm trên điện thoại';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Kết nối Wi-Fi để thiết lập phiên âm trên điện thoại';

  @override
  String get phoneKeptAudioUnsupported =>
      'Điện thoại này không thể chép lời trực tiếp trên thiết bị. Nâng cấp lên Omi Pro để chép lời trên đám mây.';

  @override
  String get processOnPhoneNow => 'Chép lời trên điện thoại này';

  @override
  String get useThisMonthsMinutes => 'Dùng số phút của tháng này';

  @override
  String get phoneKeptUploadStarted => 'Đang tải lên bằng số phút của tháng này';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration đang chờ';
  }

  @override
  String get heldAudioWaitingTitle => 'Đang chờ xử lý';

  @override
  String get heldAudioWaitingStatus => 'Đang chờ xử lý';

  @override
  String get heldAudioKeptNotice => 'Đã lưu trên điện thoại của bạn. Máy chủ của chúng tôi giữ nó trong 60 ngày.';

  @override
  String get heldAudioUpgradeToProcess => 'Nâng cấp để xử lý ngay';

  @override
  String get cloudHeldAudioBody => 'Xử lý ngay sẽ dùng số phút của tháng này, bắt đầu từ bản ghi mới nhất.';

  @override
  String get cloudHeldAudioProcessing => 'Đang xử lý';

  @override
  String heldProcessStarted(String duration) {
    return 'Đang xử lý $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Đang xử lý $processed. $left không đủ số phút còn lại trong tháng này.';
  }

  @override
  String get heldProcessNoMinutes => 'Hết số phút trong tháng này';

  @override
  String get heldProcessNothingWaiting => 'Không có gì đang chờ xử lý';

  @override
  String get onDeviceChargingOnly => 'Chỉ tải xuống khi đang sạc';

  @override
  String get onDeviceModelChoice => 'Mô hình';

  @override
  String get onDeviceModelChoiceBody =>
      'Mỗi mô hình hỗ trợ những ngôn ngữ khác nhau. Chỉ mô hình bạn dùng mới được tải xuống.';

  @override
  String get onDeviceModelAuto => 'Tự động';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Tự động ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Chọn mô hình phù hợp với ngôn ngữ phiên âm của bạn. Bạn đang dùng $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 ngôn ngữ châu Âu, gồm tiếng Anh, Tây Ban Nha, Pháp, Đức, Ý, Bồ Đào Nha, Ba Lan, Hà Lan, Nga và Ukraina.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Tiếng Trung, tiếng Quảng Đông, tiếng Nhật, tiếng Hàn và tiếng Anh.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Gần 100 ngôn ngữ. Dùng mô hình này khi các mô hình khác không hỗ trợ ngôn ngữ của bạn.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Gần 100 ngôn ngữ. Nhỏ hơn và nhanh hơn nhưng kém chính xác hơn.';

  @override
  String get onDeviceModelLowMemory =>
      'Điện thoại này có dưới 6 GB bộ nhớ nên dùng Whisper base thay cho các mô hình lớn hơn.';

  @override
  String get onDeviceModelSwitchTitle => 'Chuyển mô hình nhận dạng giọng nói?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Mô hình hiện tại sẽ bị xóa khỏi điện thoại này và $model ($size) sẽ được tải xuống.';
  }

  @override
  String get onDeviceModelSwitch => 'Chuyển';

  @override
  String get firmwareBatteryNeedsCharger => 'Đặt Omi lên bộ sạc để cập nhật. Mức pin hiển thị có thể đã cũ.';

  @override
  String get pairingDeviceStillConnecting => 'Vẫn đang kết nối · hãy giữ thiết bị cạnh điện thoại của bạn';

  @override
  String get pairingDeviceTapToRetry => 'Nhấn để thử lại';

  @override
  String get pairingStopConnecting => 'Dừng kết nối';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Không ở gần ($count)';
  }

  @override
  String get recapRecordedTitle => 'Đã ghi âm';

  @override
  String get recapRecordedExplainer => 'Giọng nói được ghi âm trong các cuộc trò chuyện của bản tóm tắt này.';

  @override
  String get recapScreenTimeTitle => 'Thời gian sử dụng màn hình';

  @override
  String get recapScreenTimeExplainer => 'Từ Omi cho Mac. Các khoảng nghỉ trên 5 phút không được tính.';

  @override
  String get recapNoMemories => 'Không có kỷ niệm mới trong bản tóm tắt này.';

  @override
  String get recapNoTasks => 'Không có nhiệm vụ mới trong bản tóm tắt này.';

  @override
  String get newOwnerOfferTitle => 'Trước khi bạn đi';

  @override
  String get newOwnerOfferSubtitle =>
      'Nhận năm đầu tiên của Omi Pro với giá dành riêng cho chủ sở hữu mới, chỉ một lần.';

  @override
  String get newOwnerOfferPeriod => 'cho năm đầu tiên';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Sau đó $regular/năm. Hủy bất cứ lúc nào.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Ưu đãi kết thúc vào $date';
  }

  @override
  String get newOwnerOfferCta => 'Nhận ưu đãi';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Hôm nay thanh toán $price. Gia hạn với giá $regular/năm trừ khi bạn hủy trong Cài đặt > Gói & Mức sử dụng.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Năm đầu tiên của Pro giá $price đến $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Ngày cuối cùng của giá dành cho chủ sở hữu mới';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Giá $price cho năm đầu tiên của Pro kết thúc vào $date';
  }

  @override
  String get connectAgentAdd => 'Thêm agent';

  @override
  String get connectAgentAddTitle => 'Thêm agent';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, trợ lý của tôi…';

  @override
  String get connectAgentAddNameEmpty => 'Hãy nhập tên cho agent.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Hãy dùng tối đa $max ký tự.';
  }

  @override
  String get connectAgentAddNameReserved => 'Hãy dùng tên không chứa “(Omi app)”.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Bạn đã kết nối một agent tên $name rồi. Thay vào đó, hãy mở nó từ danh sách.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Đã sao chép khóa. Chỉ dán khóa vào kho bí mật của agent bạn, rồi xóa nội dung clipboard.';

  @override
  String get connectAgentCopyKeyQuestion => 'Sao chép luôn khóa?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Bất kỳ ai có khóa này đều có thể đọc kỷ niệm và các cuộc trò chuyện Omi của bạn cho đến khi bạn thu hồi khóa. Chỉ dán khóa vào kho bí mật của $name, tuyệt đối không dán vào khung chat.';
  }

  @override
  String get connectAgentCopyKey => 'Sao chép khóa';

  @override
  String get connectAgentKeyWhat => 'Khóa';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Ngắt kết nối $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Dán prompt vào Muse';

  @override
  String get connectMuseStepClientId => 'Nhập client ID của Omi';

  @override
  String get connectMuseStepApprove => 'Mở liên kết và đăng nhập vào Omi';

  @override
  String get connectMuseCopyClientId => 'Sao chép Client ID';

  @override
  String get connectMuseClientIdWhat => 'Client ID';

  @override
  String get homeAgentCardTitle => 'Kết nối các công cụ AI bạn đang dùng với Omi';

  @override
  String get onboardingAiToolsTitle => 'Bạn sử dụng AI nào?';

  @override
  String get onboardingAiToolsOther => 'Khác';

  @override
  String get moreAgents => 'Agent khác';

  @override
  String get moreApps => 'Ứng dụng khác';

  @override
  String get connectAgentAgents => 'Các agent';

  @override
  String get connectAgentWaitingToConnect => 'Đang chờ kết nối';

  @override
  String get connectAgentLinkOnce => 'Liên kết chỉ dùng một lần và hết hạn sau 1 giờ.';

  @override
  String get connectAgentNewLinkShort => 'Liên kết mới';

  @override
  String get onboardingAiToolsNone => 'Tôi không sử dụng công cụ AI';

  @override
  String get onboardingAiToolsPick => 'Chọn một mục để kết nối với Omi.';

  @override
  String get deviceLinkNotConnected => 'Chưa kết nối';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Mất kết nối từ $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device không ở gần đây';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Đưa thiết bị lại gần hoặc kiểm tra xem đã sạc chưa';

  @override
  String get yourDaysTitle => 'Các ngày của bạn';

  @override
  String get yourDaysPreviousWeek => 'Tuần trước';

  @override
  String get yourDaysNextWeek => 'Tuần sau';

  @override
  String get yourDaysPreviousMonth => 'Tháng trước';

  @override
  String get yourDaysNextMonth => 'Tháng sau';

  @override
  String get yourDaysLoadFailed => 'Không thể tải các ngày của bạn';

  @override
  String get yourDaysCountsPartial => 'Một số cuộc trò chuyện có thể bị thiếu trong các số liệu này';

  @override
  String get yourDaysAskAboutWeek => 'Hỏi về tuần này';

  @override
  String get yourDaysTodaySoFar => 'Hôm nay từ đầu đến giờ';

  @override
  String yourDaysRecapTonight(String time) {
    return 'tóm tắt tối nay lúc $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Chưa có tóm tắt';

  @override
  String get yourDaysWriteRecap => 'Viết tóm tắt';

  @override
  String get yourDaysWriting => 'Đang viết…';

  @override
  String get yourDaysNothingRecorded => 'Không có bản ghi âm nào';

  @override
  String get yourDaysLight => 'Ít';

  @override
  String get yourDaysBusy => 'Nhiều';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ngày',
      one: '1 ngày',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Tóm tắt những ngày này';

  @override
  String get yourDaysAsk => 'Hỏi về chúng';

  @override
  String get yourDaysSeeConversations => 'Xem các cuộc trò chuyện';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Tóm tắt các ngày của tôi ($range): điều gì đã xảy ra, tôi đã quyết định gì và điều gì còn bỏ ngỏ.';
  }

  @override
  String get activityLogTitle => 'Nhật ký hoạt động';

  @override
  String get activityLogChangesTitle => 'Các thay đổi Omi đã thực hiện';

  @override
  String get activityLogHistoryTitle => 'Lịch sử xử lý';

  @override
  String get activityLogHistoryEmpty => 'Không có gì để hiển thị';

  @override
  String get activityLogAllChanges => 'Tất cả thay đổi';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã dọn dẹp $count người',
      one: 'Đã dọn dẹp 1 người',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã cập nhật $count kỷ niệm',
      one: 'Đã cập nhật 1 kỷ niệm',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã cập nhật $count nhiệm vụ',
      one: 'Đã cập nhật 1 nhiệm vụ',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã sửa $count lỗi chính tả',
      one: 'Đã sửa 1 lỗi chính tả',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã cập nhật $count cuộc trò chuyện',
      one: 'Đã cập nhật 1 cuộc trò chuyện',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã thực hiện $count thay đổi',
      one: 'Đã thực hiện 1 thay đổi',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Bản ghi âm · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream đã dọn dẹp $count người',
      one: 'Dream đã dọn dẹp 1 người',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream đã thực hiện $count thay đổi',
      one: 'Dream đã thực hiện 1 thay đổi',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bản ghi âm chỉ còn trên điện thoại này',
      one: '1 bản ghi âm chỉ còn trên điện thoại này',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Gửi trước $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Chạm để thử lại';

  @override
  String get phoneOnlyRecordingPaused => 'Đã tạm dừng ghi âm';

  @override
  String get phoneOnlySheetTitle => 'Chỉ có trên điện thoại này';

  @override
  String get phoneOnlySheetBody => 'Omi có thể phiên âm âm thanh cũ đến 60 ngày.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Còn $count ngày',
      one: 'Còn 1 ngày',
      zero: 'Ngày cuối',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Phiên âm tất cả';

  @override
  String get phoneOnlyTranscribeBoth => 'Phiên âm cả hai';

  @override
  String get phoneOnlyRemindLater => 'Nhắc tôi sau 3 ngày';

  @override
  String get phoneOnlySaveAudio => 'Lưu âm thanh';

  @override
  String get phoneOnlySaveAll => 'Lưu tất cả';

  @override
  String get phoneOnlySaveFailed => 'Không thể lưu âm thanh.';

  @override
  String get phoneOnlyTooOld => 'Quá cũ để phiên âm';

  @override
  String get yourDaysAskWeekDraft => 'Tóm tắt tuần này';

  @override
  String get yourDaysAskDaysDraft => 'Tóm tắt những ngày này';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count nữa',
      one: '+1 nữa',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Kết nối Omi với các agent AI của bạn';

  @override
  String get onboardingAiToolsMemoryTitle => 'Thêm bộ nhớ cho AI của bạn';

  @override
  String get onboardingAgentExample1 => 'Priya cần hóa đơn Halvorsen trước hạn thứ Năm. Soạn nháp nhé?';

  @override
  String get onboardingAgentExample2 => 'Marcus muốn gọi bàn giá lúc 10 giờ thứ Ba. Gửi lời mời nhé?';

  @override
  String get onboardingAgentExample3 => 'Dana nói phải sửa khâu làm quen thì mới gia hạn. Soạn hồi đáp nhé?';

  @override
  String get onboardingAgentExample4 => 'Lena nói buổi họp nhóm dời sang Asheville. Đặt lại khách sạn nhé?';

  @override
  String get onboardingAgentExample5 => 'Joon cần bảng hỏi bảo mật trước cuộc gọi với Acme. Bắt đầu điền nhé?';

  @override
  String get onboardingAgentExample6 => 'Ines nói ban quản trị cần số khách rời bỏ, không phải doanh thu. Làm lại nhé?';

  @override
  String get onboardingAgentExample7 => 'Tom dời buổi 1:1 sang thứ Tư và muốn xem bản nháp lộ trình trước.';

  @override
  String get onboardingAgentExample8 => 'Kenji muốn còn 5 ứng viên phỏng vấn chậm nhất ngày 14. Lọc danh sách nhé?';

  @override
  String get onboardingAgentExample9 => 'Bạn hứa báo giá gói thí điểm cho Ben sau cuộc gọi. Soạn nháp nhé?';

  @override
  String get onboardingAgentExample10 => 'Nhóm Rosa cần bản kế hoạch chuyển đổi trước buổi rà soát thứ Hai.';

  @override
  String get onboardingAgentExample11 => 'Sinh nhật Mia vào thứ Bảy. Mia có nhắc đến áo khoác xanh dương. Tìm nhé?';

  @override
  String get onboardingAgentExample12 => 'Bà tròn 90 tuổi vào tháng 6. Nhắc bạn gọi cho bà vào tuần đó nhé?';

  @override
  String get onboardingAgentExample13 => 'Jonah muốn bộ lắp robot đỏ làm quà sinh nhật. Tìm giúp bạn nhé?';

  @override
  String get onboardingAgentExample14 => 'Keiko diễn lúc 18 giờ thứ Năm. Dời cuộc gọi 18 giờ của bạn nhé?';

  @override
  String get onboardingAgentExample15 => 'Chị em gái của Ravi đến chơi thứ Sáu. Gợi ý bữa tối cho bốn người nhé?';

  @override
  String get onboardingAgentExample16 => 'Ngày kỷ niệm của bạn là ngày 14. Bạn nói Maren thích một chiếc máy hát đĩa.';

  @override
  String get onboardingAgentExample17 => 'Hana hỏi công thức làm men chua của bạn. Gửi cho Hana nhé?';

  @override
  String get onboardingAgentExample18 => 'Mẹ bạn tròn 60 tuổi vào tháng 4. Lên kế hoạch đi Kyoto nhé?';

  @override
  String get onboardingAgentExample19 => 'Bạn hứa gửi Noor ảnh lễ Eid. Chia sẻ ngay nhé?';

  @override
  String get onboardingAgentExample20 => 'Dev hạ cánh lúc 9:40 thứ Sáu. Bạn nói sẽ đón Dev. Thêm vào lịch nhé?';

  @override
  String get onboardingAgentExample21 => 'Thợ ống nước đến thứ Ba, từ 8 đến 12 giờ. Giữ trống buổi sáng nhé?';

  @override
  String get onboardingAgentExample22 => 'Thợ nói cần sửa phanh chậm nhất tháng 3, hết 640 USD. Đặt lời nhắc nhé?';

  @override
  String get onboardingAgentExample23 => 'Cô Okafor nói thứ Hai là hạn nộp đơn đi dã ngoại. Đặt lời nhắc nhé?';

  @override
  String get onboardingAgentExample24 => 'Chủ nhà nói tiền thuê lên 1.850 USD từ 1/2. Kiểm tra ngày thông báo nhé?';

  @override
  String get onboardingAgentExample25 => 'Bạn nói đã hết trứng và sữa yến mạch. Thêm cả hai vào danh sách nhé?';

  @override
  String get onboardingAgentExample26 => 'Nhân viên nói hộ chiếu hết hạn vào tháng 5. Bắt đầu làm thủ tục cấp lại nhé?';

  @override
  String get onboardingAgentExample27 => 'Lớp piano chuyển sang 4:15 chiều thứ Năm hằng tuần. Đổi giờ đón Maya nhé?';

  @override
  String get onboardingAgentExample28 => 'Bác sĩ thú y nói Biscuit đến hạn tiêm ngày 3/3. Đặt lịch nhé?';

  @override
  String get onboardingAgentExample29 => 'Nơi cấp phép đóng cửa lúc 4 giờ chiều thứ Sáu. Đi thứ Năm nhé?';

  @override
  String get onboardingAgentExample30 => 'Kế toán cần hóa đơn chậm nhất ngày 31/1. Tạo thư mục nhé?';

  @override
  String get onboardingAgentExample31 => 'Bạn nói muốn học tiếng Bồ Đào Nha. Dành 10 phút mỗi ngày nhé?';

  @override
  String get onboardingAgentExample32 => 'Bạn bảo quán ramen trên phố số 5 ngon nhất thành phố. Đã lưu lại.';

  @override
  String get onboardingAgentExample33 => 'Tuần này bạn nhắc đến marathon ba lần. Lên lịch tập nhé?';

  @override
  String get onboardingAgentExample34 => 'Ba người cùng giới thiệu một cuốn sách về Kyoto. Đã thêm vào danh sách đọc.';

  @override
  String get onboardingAgentExample35 => 'Bạn nói sẽ gọi lại cho bố. Dành 20 phút vào Chủ nhật nhé?';

  @override
  String get onboardingAgentExample36 => 'Đã lưu ý tưởng bạn nghĩ ra trên đường đi bộ về: thư viện nhỏ ở sảnh.';

  @override
  String get onboardingAgentExample37 => 'Bạn muốn hỏi Maya về công việc vào thứ Năm. Soạn ghi chú chuẩn bị nhé?';

  @override
  String get onboardingAgentExample38 => 'Tóm tắt bài giảng có 3 ý chính và câu hỏi của bạn. Xem nhé?';

  @override
  String get onboardingAgentExample39 => 'Lúc ăn tối, bạn nói đi Lisbon năm 2019 chứ không phải 2018. Kiểm tra nhé?';

  @override
  String get onboardingAgentExample40 => 'Lúc đi bộ, bạn bảo Jen sẽ gửi công thức. Gửi ngay nhé?';

  @override
  String get onboardingAgentExample41 => 'Con gái bạn hỏi ba lần về Mặt Trăng. Soạn câu trả lời dễ hiểu cho bé nhé?';

  @override
  String get onboardingAgentExample42 => 'Bạn gọi nhà thầu là “anh đi xe van”. Xem số điện thoại của anh ấy nhé?';

  @override
  String get onboardingAgentExample43 => 'Ngoài hành lang, bạn nói “Thứ Năm bàn lại ngân sách nhé”. Thêm vào lịch?';

  @override
  String get onboardingAgentExample44 => 'Bạn nói thứ Bảy sẽ chạy 5 km. Vẫn chạy chứ? Đặt nhắc lúc 6:30 nhé?';

  @override
  String get onboardingAgentExample45 => 'Bạn nói với Ana là hủy chuyến Berlin. Bỏ giữ chỗ khách sạn nhé?';

  @override
  String get onboardingAgentExample46 => 'Bạn nói quán Thái đóng lúc 10 giờ tối. Giờ là 9:40. Gọi trước nhé?';

  @override
  String get onboardingAgentExample47 => 'Bạn nói cây húng quế đang héo. Đặt lời nhắc tưới cây nhé?';

  @override
  String get homeListeningHintMessage =>
      'Cứ nói chuyện như bình thường. Bản tóm tắt sẽ hiện vài phút sau khi bạn nói xong.';

  @override
  String get homeSampleConversationTitle => 'Ngày đầu tiên của bạn với Omi';

  @override
  String get homeSampleConversationLabel => 'Mẫu';

  @override
  String get homeSampleConversationSummary =>
      'Phòng khám nha khoa cần dời lịch cạo vôi răng thứ Năm của bạn. Họ đề xuất thứ Sáu lúc 10 giờ và sẽ giữ chỗ nếu bạn gọi lại trước thứ Tư.';

  @override
  String get homeSampleConversationTask => 'Gọi phòng khám nha khoa trước thứ Tư để xác nhận thứ Sáu lúc 10 giờ';

  @override
  String get homeSampleConversationLine1 =>
      'Xin chào, đây là phòng khám nha khoa. Chúng tôi cần dời lịch cạo vôi răng thứ Năm của bạn.';

  @override
  String get homeSampleConversationLine2 => 'Thứ Sáu có thể được. Để tôi xem rồi gọi lại.';

  @override
  String get homeSampleConversationLine3 =>
      'Được ạ. Thứ Sáu lúc 10 giờ còn trống. Bạn gọi lại trước thứ Tư thì chúng tôi giữ chỗ.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Đang chuẩn bị $doneString/$totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Đã lưu $savedString/$totalString tệp. Không đọc được $failedString tệp.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Không đủ dung lượng trống. Cần khoảng $gigabytesString GB trống để lưu âm thanh này.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bản ghi âm không thể khớp với tài khoản của bạn',
      one: '1 bản ghi âm không thể khớp với tài khoản của bạn',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Các bản ghi âm này có thể đến từ một tài khoản khác đã dùng trên điện thoại này.',
      one: 'Bản ghi âm này có thể đến từ một tài khoản khác đã dùng trên điện thoại này.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Tải xuống tất cả';

  @override
  String get captureCheckSttKey => 'Kiểm tra khóa API';

  @override
  String get captureSttAudioRefused => 'Một phần âm thanh chưa được phiên âm';

  @override
  String get capturePhoneWarm => 'Điện thoại nóng, tạm dừng';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Nhận thêm $days ngày miễn phí. Bản dùng thử của bạn giờ kéo dài đến $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Nhận thêm $days ngày miễn phí';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Xong. Bản dùng thử miễn phí của bạn giờ kéo dài đến $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/tháng cho năm đầu tiên';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/tháng cho năm tiếp theo';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Thanh toán mỗi năm một lần: $amount vào $date, sau đó $renewal mỗi năm. Hôm nay bạn không bị trừ tiền.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Gói của bạn chuyển sang thanh toán theo năm. Thanh toán mỗi năm một lần: $amount vào $date, sau đó $renewal mỗi năm. Hôm nay bạn không bị trừ tiền.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Ở lại với $price/tháng';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Xong. Bạn sẽ bị tính $amount vào $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount, thanh toán vào $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Tương đương $price/tháng trong một năm, sau đó $renewal mỗi năm. Hôm nay bạn không bị trừ tiền.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Gói của bạn chuyển sang thanh toán theo năm. Tương đương $price/tháng trong một năm, sau đó $renewal mỗi năm. Hôm nay bạn không bị trừ tiền.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Giữ gói của tôi';

  @override
  String get cancelTrialTitle30 => 'Nhận 30 ngày, miễn phí';

  @override
  String get cancelTrialTitle45 => 'Nhận thêm 15 ngày, miễn phí';

  @override
  String get cancelTrialSub30 => 'Một tuần trôi qua rất nhanh. Chúng tôi tặng bạn cả tháng.';

  @override
  String get cancelTrialSub45 => 'Vẫn chưa chắc? Cứ thong thả, chúng tôi tặng bạn.';

  @override
  String get cancelTrialBadge => 'Ưu đãi một lần';

  @override
  String get cancelTrialWas7 => '7 ngày';

  @override
  String get cancelTrialWas30 => '30 ngày';

  @override
  String get cancelTrialFree30 => '30 ngày\nmiễn phí';

  @override
  String get cancelTrialFree45 => '45 ngày\nmiễn phí';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => 'Hôm nay \$0';

  @override
  String get cancelTrialTodayBody => 'Mọi tính năng Pro vẫn được mở.';

  @override
  String get cancelTrialReminder => 'Không bất ngờ';

  @override
  String get cancelTrialReminderBody => 'Chúng tôi sẽ nhắc bạn 3 ngày trước khi kết thúc.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Miễn phí đến $date, sau đó $price mỗi năm. Hủy bất cứ lúc nào trước đó.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Miễn phí đến $date, sau đó $price mỗi tháng. Hủy bất cứ lúc nào trước đó.';
  }

  @override
  String get cancelTrialAccept30 => 'Nhận 30 ngày miễn phí';

  @override
  String get cancelTrialAccept45 => 'Nhận thêm 15 ngày miễn phí';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Tháng tới chỉ $price';
  }

  @override
  String get cancelPaidTitleYear => 'Chúng tôi trả một nửa chi phí năm tới';

  @override
  String get cancelPaidSubtitle => 'Tiếp tục dùng Omi Pro để giữ mọi quyền lợi hiện có.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Nhận một tháng với giá $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Nhận 6 tháng miễn phí';

  @override
  String get cancelPaidFreeYear => '6 tháng\nmiễn phí';

  @override
  String get cancelPaidUnitYear => 'trong năm đăng ký tiếp theo';

  @override
  String get cancelPaidUnitMonth => 'cho trọn một tháng dùng Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Bạn đã thanh toán đến ngày $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Tháng ưu đãi giá $price của bạn bắt đầu vào $date.';
  }

  @override
  String get cancelPaidFact => 'Mọi tính năng vẫn khả dụng';

  @override
  String get cancelPaidFactBody => 'Giữ tất cả tính năng của Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price vào $date, sau đó $renewal/tháng từ $renewalDate. Hủy bất cứ lúc nào.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price cho cả năm vào $date, sau đó $renewal/năm từ $renewalDate. Hủy bất cứ lúc nào.';
  }

  @override
  String get deviceCalendarTitle => 'Lịch trên thiết bị';

  @override
  String get deviceCalendarConnectBody => 'Đồng bộ lịch từ thiết bị này cho ghi chú cuộc họp và trò chuyện.';

  @override
  String get deviceCalendarAccessOff => 'Quyền truy cập lịch đang tắt. Bật trong Cài đặt.';

  @override
  String get deviceCalendarNoCalendars => 'Không có lịch trên thiết bị này.';

  @override
  String get deviceCalendarOnThisDevice => 'Trên thiết bị này';

  @override
  String get deviceCalendarSynced => 'Đã đồng bộ lịch';

  @override
  String get paywallTrialMonthlyNoTrial => 'Không có dùng thử miễn phí';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, thu phí hôm nay';
  }

  @override
  String get paywallPlanHeadline => 'Đây là những gì bạn nhận được với Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Âm thanh của bạn đã được lưu trên điện thoại này. Omi sẽ tiếp tục cố gắng tải lên tự động.';

  @override
  String get syncBackupChecking => 'Omi đang kiểm tra xem máy chủ đã nhận tất cả âm thanh được ghi trực tiếp hay chưa.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Thao tác này sẽ xóa tất cả $count tệp âm thanh trong bản ghi này.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration trên điện thoại này chưa được xác nhận chép lời';
  }

  @override
  String get syncReviewRecordings => 'Xem lại bản ghi âm';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Gửi $duration bản ghi âm từ điện thoại này đến Omi để chép lời? Thao tác này sẽ dùng số phút đám mây.';
  }

  @override
  String get syncSendToCloud => 'Gửi lên đám mây';

  @override
  String get syncKeepOnPhone => 'Lưu trên điện thoại';

  @override
  String get syncPhoneReviewFailed =>
      'Hiện chưa thể chép lời trên đám mây cho các bản ghi âm này. Vui lòng thử lại sau.';

  @override
  String get checkingRecording => 'Đang kiểm tra bản ghi…';

  @override
  String get noFailedRecordings => 'Không có bản ghi thất bại';

  @override
  String get reprocessShort => 'Xử lý lại';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nguồn',
      one: '1 nguồn',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Dự án';

  @override
  String get taskProjectUnknown => 'Dự án không khả dụng';

  @override
  String get taskProjectNew => 'Dự án mới';

  @override
  String get taskProjectRename => 'Đổi tên dự án';

  @override
  String get taskProjectArchive => 'Lưu trữ dự án';

  @override
  String get taskProjectRestore => 'Khôi phục dự án';

  @override
  String get taskProjectAnchor => 'Chọn một nhiệm vụ chưa được chỉ định để bắt đầu dự án này.';

  @override
  String get taskProjectName => 'Tên dự án';

  @override
  String get taskProjectMove => 'Chuyển đến dự án';

  @override
  String get taskProjectError => 'Không thể cập nhật dự án. Vui lòng thử lại.';

  @override
  String get taskProjectLoadError => 'Không thể tải dự án.';

  @override
  String get taskProjectPartial =>
      'Không thể di chuyển một số nhiệm vụ. Hãy kiểm tra dự án và các nhiệm vụ có cùng mục tiêu.';

  @override
  String get taskProjectArchived => 'Đã lưu trữ';

  @override
  String get taskProjectMismatch => 'Chọn một dự án đang mở có cùng mục tiêu.';

  @override
  String taskProjectAuto(String name) {
    return 'Đã thêm vào $name';
  }

  @override
  String get taskProjectCreateFailed => 'Không thể tạo dự án mới. Nhiệm vụ này có thể đã có dự án.';

  @override
  String get projectCreateAction => 'Tạo dự án';

  @override
  String get projectFirstTask => 'Nhiệm vụ đầu tiên';

  @override
  String get projectChooseTask => 'Chọn nhiệm vụ hiện có';

  @override
  String get projectNoProjects => 'Chưa có dự án nào';

  @override
  String get projectEmptyHint => 'Nhóm các nhiệm vụ liên quan vào một dự án để giữ chúng cùng nhau.';

  @override
  String get projectAlreadyExists => 'Đã có dự án với tên này.';

  @override
  String get projectArchivedHint => 'Khôi phục dự án này trước khi thêm nhiệm vụ.';

  @override
  String get projectSavedTaskRetry => 'Đã lưu nhiệm vụ. Hãy thử lại để hoàn tất việc tạo dự án.';

  @override
  String get projectUseTask => 'Dùng nhiệm vụ này';

  @override
  String get projectChooseTitle => 'Chọn nhiệm vụ';

  @override
  String get projectCreatedFeedback => 'Đã tạo dự án';

  @override
  String get taskProjectPickerTitle => 'Dự án';

  @override
  String get syncDetailsWaitingToUpload => 'Đang chờ tải lên';

  @override
  String get syncDetailsOnDeviceOnly => 'Chỉ trên thiết bị';

  @override
  String get dreamReportExplainer =>
      'Dream dọn dẹp tài khoản của bạn trong nền. Nó sửa các lỗi đánh máy và tên bị nghe nhầm trong cuộc trò chuyện của bạn, gộp các mục trùng lặp, và biến những gì bạn trao đổi thành kỷ niệm và các nhiệm vụ được đề xuất.';

  @override
  String get dreamReportPassExplainer =>
      'Mỗi lần chạy là một lượt: một lần kiểm tra những gì đã thay đổi trong tài khoản của bạn kể từ lần trước. Bạn có thể hoàn tác bất kỳ thay đổi nào mà Dream thực hiện trong phần Thay đổi gần đây.';

  @override
  String get googleTasksDueDateOnly =>
      'Nhiệm vụ của bạn được đồng bộ với tài khoản Google Tasks của bạn. Google Tasks chỉ giữ ngày hết hạn chứ không giữ giờ, vì vậy lời nhắc riêng của Omi vẫn thông báo cho bạn vào giờ bạn đã đặt.';

  @override
  String get phoneRecordingsPickerTitle => 'Bản ghi âm trên thiết bị';

  @override
  String get phoneRecordingsPickerHint =>
      'Chọn bản ghi âm cần chuyển thành văn bản trên đám mây. Không có gì được gửi cho đến khi bạn xác nhận.';

  @override
  String get phoneRecordingsSearch => 'Tìm kiếm theo ngày hoặc thời gian';

  @override
  String get phoneRecordingFromOmi => 'Từ Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Đã chọn $count bản ghi âm',
      one: 'Đã chọn 1 bản ghi âm',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Gửi $duration lên đám mây';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Gửi $count bản ghi âm lên đám mây?',
      one: 'Gửi 1 bản ghi âm lên đám mây?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Bản sao lưu cuộc trò chuyện đã lưu';

  @override
  String get storageSavedBackupsSubtitle =>
      'Các cuộc trò chuyện của bạn đã được lưu. Xóa các bản sao trên điện thoại này sẽ giải phóng dung lượng, nhưng những khoảng ghi âm ngắn mà quá trình chuyển đổi trên thiết bị bỏ lỡ sẽ không thể khôi phục.';

  @override
  String get storageDeleteBackups => 'Xóa bản sao lưu khỏi điện thoại này';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Xóa $duration bản sao lưu cuộc trò chuyện?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Các cuộc trò chuyện đã lưu của bạn vẫn được giữ nguyên. Những khoảng ghi âm ngắn mà quá trình chuyển đổi trên thiết bị bỏ lỡ sẽ không thể khôi phục từ các bản sao này về sau. Việc đồng bộ tạm dừng trong khi xóa.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Đồng thời xóa $duration bản sao lưu cuộc trò chuyện đã lưu. Những khoảng ghi âm ngắn mà quá trình chuyển đổi trên thiết bị bỏ lỡ sẽ không thể khôi phục về sau.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Lịch sử kết nối không khả dụng';

  @override
  String get beeAudioKeyTitle => 'Khóa âm thanh Bee';

  @override
  String get beeAudioKeyIntro =>
      'Firmware Bee 0.6.1 trở lên mã hóa âm thanh. Omi giải mã âm thanh trên điện thoại này bằng khóa của vòng đeo tay của bạn. Vòng đeo tay đã có khóa sẽ không nhận khóa mới, vì vậy Omi cần khóa mà vòng đang dùng. Hãy lấy khóa bằng thông tin đăng nhập Bee hoặc dán khóa nếu bạn đã có. Khóa chỉ cần lấy một lần và sau đó được dùng lại.';

  @override
  String get beeAudioKeyStoredNone => 'Chưa lưu khóa nào cho vòng đeo tay này';

  @override
  String get beeAudioKeyStoredToken => 'Đã lưu: token khóa Bee đầy đủ';

  @override
  String get beeAudioKeyStoredBareKey => 'Đã lưu: khóa âm thanh 16 byte';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Kết nối gần nhất: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Lấy khóa bằng tài khoản Bee của bạn';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi gửi các yêu cầu giống như ứng dụng Bee. Dán token phiên của bạn (tiêu đề x-bee-token từ một yêu cầu của ứng dụng Bee) và cụm mật khẩu khôi phục, hoặc các giá trị x-bee-proof và x-bee-secret từ cùng yêu cầu đó. Chúng chỉ được gửi đến máy chủ của Bee và không được lưu. Chỉ khóa lấy được mới được giữ lại, trong bộ nhớ an toàn của điện thoại này.';

  @override
  String get beeAudioKeyConnectFirst => 'Hãy kết nối vòng đeo tay trước để Omi có thể đọc ID thiết bị của nó.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Token phiên (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Cụm mật khẩu khôi phục';

  @override
  String get beeAudioKeyOrProofSecret => 'Hoặc, thay cho cụm mật khẩu:';

  @override
  String get beeAudioKeyProofLabel => 'Bằng chứng (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Bí mật (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Lấy khóa';

  @override
  String get beeAudioKeyFetching => 'Đang lấy...';

  @override
  String get beeAudioKeyPasteTitle => 'Dán khóa bạn đã có';

  @override
  String get beeAudioKeyPasteBody =>
      'Dán khóa âm thanh 16 byte hoặc token khóa Bee đầy đủ 108 byte, ở dạng hex hoặc base64. Cũng có thể dán cả khung cài đặt khóa, phần 18 C0 ở đầu sẽ tự động được xóa.';

  @override
  String get beeAudioKeyPasteLabel => 'Khóa hoặc token khóa';

  @override
  String get beeAudioKeyInvalid => 'Cần khóa 16 byte hoặc token khóa Bee 108 byte, ở dạng hex hoặc base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Token khóa này được cấp cho một vòng đeo tay khác.';

  @override
  String get beeAudioKeySave => 'Lưu khóa';

  @override
  String get beeAudioKeyReplace => 'Thay khóa';

  @override
  String get beeAudioKeyCopy => 'Sao chép khóa';

  @override
  String get beeAudioKeyRemove => 'Xóa khóa';

  @override
  String get beeAudioKeyRemoveTitle => 'Xóa khóa âm thanh Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi sẽ không thể giải mã âm thanh từ vòng đeo tay này cho đến khi bạn thêm lại khóa. Khóa trên vòng đeo tay không thay đổi. Hãy sao chép khóa trước nếu bạn muốn giữ lại.';

  @override
  String get beeAudioKeySaved => 'Đã lưu khóa. Ngắt kết nối rồi kết nối lại vòng đeo tay để sử dụng khóa.';

  @override
  String get beeAudioKeyCopied => 'Đã sao chép khóa. Hãy cất giữ ở nơi riêng tư.';

  @override
  String get beeAudioKeySaveFailed => 'Không thể lưu khóa.';

  @override
  String get beeAudioKeyFetchFailed => 'Không thể lấy khóa. Hãy thử lại.';

  @override
  String get beeFetchSessionRejected => 'Bee không chấp nhận token phiên. Hãy sao chép token mới và thử lại.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee không trả về khóa khôi phục cho tài khoản này.';

  @override
  String get beeFetchWrongPassphrase => 'Cụm mật khẩu khôi phục không khớp. Hãy kiểm tra các từ và thử lại.';

  @override
  String get beeFetchCredentialsRejected => 'Bee không chấp nhận bằng chứng và bí mật.';

  @override
  String get beeFetchUnreadableResponse => 'Phản hồi của Bee không chứa token khóa cho vòng đeo tay này.';

  @override
  String get beeFetchNetwork => 'Không thể kết nối tới máy chủ của Bee. Hãy kiểm tra kết nối và thử lại.';

  @override
  String get beeFetchServerError => 'Máy chủ của Bee trả về lỗi. Hãy thử lại sau.';

  @override
  String get beeEncryptionReady => 'Âm thanh được mã hóa đang hoạt động.';

  @override
  String get beeEncryptionAwaitingAudio => 'Đã đặt khóa. Đang chờ âm thanh từ vòng tay để xác nhận.';

  @override
  String get beeEncryptionOpus => 'Vòng đeo tay gửi âm thanh Opus, loại mà Omi chưa giải mã được từ Bee.';

  @override
  String get beeEncryptionNoSecureIds => 'Vòng đeo tay không phản hồi yêu cầu ID bảo mật.';

  @override
  String get beeEncryptionSealedNoKey => 'Vòng đeo tay đã có khóa. Hãy lấy hoặc dán khóa tại đây, rồi kết nối lại.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Vòng đeo tay chưa có khóa và cần token khóa Bee đầy đủ 108 byte. Hãy lấy token bằng tài khoản Bee của bạn.';

  @override
  String get beeEncryptionInstallNoReply => 'Vòng đeo tay không phản hồi việc cài đặt khóa.';

  @override
  String get beeEncryptionInstallRejected => 'Vòng đeo tay đã từ chối token khóa.';

  @override
  String get beeEncryptionNoSessionNonce => 'Vòng đeo tay không gửi nonce phiên.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Âm thanh đã đến nhưng không giải mã được. Có lẽ khóa đã lưu không phải của vòng đeo tay này.';

  @override
  String get beeEncryptionSetupFailed => 'Thiết lập âm thanh mã hóa thất bại. Hãy kết nối lại để thử lại.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return '$name của bạn đang chạy firmware v$version, phiên bản mã hóa âm thanh.\n\nOmi có thể giải mã khi có khóa âm thanh của vòng đeo tay: mở Cài đặt thiết bị, nhấn Khóa âm thanh Bee, lấy khóa bằng tài khoản Bee hoặc dán khóa bạn đã có, rồi kết nối lại.\n\nCho đến khi thêm khóa, tính năng thu âm sẽ không hoạt động với firmware này.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Sao chép khóa?';

  @override
  String get beeAudioKeyCopyBody =>
      'Bất kỳ ai có khóa này đều có thể giải mã âm thanh từ vòng đeo tay của bạn, và các ứng dụng khác có thể đọc bảng nhớ tạm. Hãy dán khóa vào một nơi riêng tư ngay. Omi sẽ xóa bảng nhớ tạm sau 1 phút.';

  @override
  String get restoreNoPlanHint =>
      'Không tìm thấy gói đang hoạt động. Lần mua của bạn có bao gồm Pro không? Hãy kiểm tra email đơn hàng để xem liên kết hoặc mã.';

  @override
  String get restoreEnterCode => 'Nhập mã';

  @override
  String get shopifyClaimUsed => 'Ưu đãi này đã được nhận rồi.';

  @override
  String get shopifyClaimHasPlan => 'Bạn đã có gói đang hoạt động.';

  @override
  String get shopifyClaimRevoked => 'Ưu đãi này không còn khả dụng.';

  @override
  String get shopifyClaimInvalid => 'Liên kết này không hợp lệ. Hãy kiểm tra email đơn hàng để xem liên kết gốc.';

  @override
  String get shopifyClaimFailed => 'Không thể nhận Omi Pro. Vui lòng thử lại.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro có hiệu lực đến $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Chúng tôi đã tìm thấy Omi Pro của bạn';

  @override
  String get playRestoreUnavailableTitle => 'Khôi phục chưa hoàn tất';

  @override
  String get summaryReadingTranscript => 'Đang đọc bản chép lời…';

  @override
  String get summaryGeneratingTitle => 'Đang tạo tiêu đề…';

  @override
  String get summarySafeToLeave => 'Chạy trong nền · có thể rời trang an toàn';

  @override
  String get summaryStageTranscriptReady => 'Bản chép lời đã sẵn sàng';

  @override
  String get summaryStageTitleAndActionItems => 'Tiêu đề & việc cần làm';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Gói miễn phí của bạn chép lời trên điện thoại. Nâng cấp để chép lời trên đám mây.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Mỗi lần nhấn sẽ chuyển một bản ghi âm thành bản chép lời, không kèm tóm tắt và dùng số phút của tháng này.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Bản ghi âm này thuộc về các cuộc trò chuyện đã lưu, nên điện thoại không thể chép lời. Nâng cấp lên Omi Pro để chép lời trên đám mây.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Điện thoại sẽ chép lời miễn phí phần âm thanh dài $freeAmount khi đang sạc. Phần còn lại ($linkedAmount) thuộc về các cuộc trò chuyện đã lưu và cần Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Tiếp tục trên điện thoại này';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Tính năng chép lời trên đám mây kết thúc vào $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Tính năng chép lời trên đám mây hoạt động đến hết $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Tiếp tục nhận bản chép lời tức thì trên đám mây với Omi Pro. Nếu không, Omi sẽ chuyển sang chế độ chép lời miễn phí không giới hạn trên thiết bị — tự động qua đêm khi điện thoại đang sạc hoặc theo yêu cầu bất cứ lúc nào (tốn pin).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Điện thoại này không thể chép lời trực tiếp trên thiết bị. Nâng cấp lên Omi Pro để tiếp tục chép lời sau $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Vì sao điện thoại này không thể chép lời';

  @override
  String get phoneHelpAndroid17Body =>
      'Tính năng chép lời ngoại tuyến tạm thời bị tạm dừng trên Android 17 để tránh sự cố ứng dụng. Bản ghi âm của bạn vẫn được lưu an toàn trên điện thoại — hoặc nâng cấp lên Omi Pro để chép lời tức thì trên đám mây.';

  @override
  String get phoneHelpProcessorBody =>
      'Tính năng chép lời trên thiết bị cần bộ xử lý điện thoại 64-bit được hỗ trợ. Bản ghi âm của bạn vẫn được lưu an toàn trên điện thoại — hoặc nâng cấp lên Omi Pro để chép lời tức thì trên đám mây.';

  @override
  String get phoneHelpUnavailableBody =>
      'Tính năng chép lời trên thiết bị chưa khả dụng cho điện thoại hoặc ngôn ngữ này. Bản ghi âm của bạn vẫn được lưu an toàn trên điện thoại — hoặc nâng cấp lên Omi Pro để chép lời tức thì trên đám mây.';

  @override
  String get phoneHelpLinkedTitle => 'Vì sao điện thoại của bạn không thể chép lời bản ghi này';

  @override
  String get phoneHelpLinkedBody =>
      'Bản ghi âm này chứa phần lời nói bổ sung cho các cuộc trò chuyện đã lưu trên đám mây. Chép lời trên điện thoại sẽ tạo ra các cuộc trò chuyện trùng lặp. Nâng cấp lên Omi Pro để tự động gộp phần này vào các cuộc trò chuyện đã lưu.';

  @override
  String get phoneHelpHowTitle => 'Cách tính năng chép lời trên điện thoại hoạt động';

  @override
  String get phoneHelpChargingTitle => 'Miễn phí qua đêm khi sạc';

  @override
  String get phoneHelpChargingBody =>
      'Omi tự động chép lời các bản ghi âm đã giữ lại khi điện thoại được cắm sạc (cần Wi-Fi một lần để tải mô hình nhận dạng giọng nói).';

  @override
  String get phoneHelpOnDemandTitle => 'Theo yêu cầu bất cứ lúc nào';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Nhấn $button để xử lý ngay (tốn pin).';
  }

  @override
  String get phoneHelpProTitle => 'Tức thì với Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Nâng cấp để có bản chép lời trên đám mây theo thời gian thực và nhãn người nói, không cần chờ sạc.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name chưa thiết lập giọng nói. Hãy sao chép lời nhắc này và dán cho $name để nó có thể trả lời nút trên mặt dây của bạn.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Sao chép prompt thiết lập giọng nói';

  @override
  String leadAgentSentTo(String name) {
    return 'Đã gửi tới $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Đã gửi tới $name · Đã nhận';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Đã gửi tới $name · Đang chờ';
  }

  @override
  String get personaSourcesTitle => 'Để persona của bạn dùng dữ liệu riêng tư?';

  @override
  String get personaSourcesPublishTitle => 'Đặt persona của bạn ở chế độ công khai?';

  @override
  String personaSourcesPublicBody(String name) {
    return '“$name” đang ở chế độ công khai. Những người trò chuyện với nó có thể học từ mọi thứ nó sử dụng.';
  }

  @override
  String get personaSourcesNow =>
      'Hiện tại điều đó có thể bao gồm kỷ niệm riêng tư và các cuộc trò chuyện gần đây của bạn.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Khi “$name” ở chế độ công khai, những người trò chuyện với nó có thể học từ mọi thứ nó sử dụng. Hãy chọn xem đó là những gì.';
  }

  @override
  String get personaSourcesPublicOnly => 'Chỉ dùng dữ liệu công khai';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Chỉ gồm những kỷ niệm được đặt thành công khai và các bài đăng X đã kết nối của bạn. Omi sẽ viết lại persona và mô tả của nó cho khớp.';

  @override
  String get personaSourcesAllow => 'Cho phép dữ liệu riêng tư';

  @override
  String get personaSourcesAllowDetail =>
      'Cả kỷ niệm riêng tư và các cuộc trò chuyện gần đây của bạn. Người khác có thể biết bên trong có những gì.';

  @override
  String get personaSourcesLater =>
      'Mọi thứ sẽ không đổi cho đến khi bạn chọn. Bạn có thể trả lời hoặc thay đổi trong Cài đặt, dưới mục Dữ liệu & Quyền riêng tư.';

  @override
  String get personaSourcesChangeLater => 'Bạn có thể thay đổi sau trong Cài đặt, dưới mục Dữ liệu & Quyền riêng tư.';

  @override
  String get personaSourcesSavedPublicOnly => 'Đã lưu. Omi đang viết lại persona của bạn.';

  @override
  String get personaSourcesSavedAllowed => 'Đã lưu. Persona của bạn có thể dùng dữ liệu riêng tư.';

  @override
  String get personaSourcesSetting => 'Persona công khai';

  @override
  String get personaSourcesSettingDetail => 'Những gì mọi người có thể học từ persona của bạn';

  @override
  String get personaSourcesStatePublicOnly => 'Chỉ dùng kỷ niệm công khai và bài đăng X';

  @override
  String get personaSourcesStateAllowed => 'Có thể dùng kỷ niệm riêng tư và các cuộc trò chuyện';

  @override
  String get personaSourcesStateUnanswered => 'Chưa chọn. Có thể dùng các cuộc trò chuyện gần đây';

  @override
  String get freshNoOmiGetOne => 'Chưa có Omi? Mua ngay';

  @override
  String get freshKickerPrivacy => 'Quyền riêng tư';

  @override
  String get freshDataEncrypted => 'Được mã hóa';

  @override
  String get freshDataEncryptedDetail => 'Khi truyền và khi lưu trữ';

  @override
  String get freshDataOpenSource => 'Mã nguồn mở';

  @override
  String get freshDataOpenSourceDetail => 'Ai cũng có thể kiểm tra cách hoạt động';

  @override
  String get freshDataDelete => 'Xóa bất cứ lúc nào';

  @override
  String get freshDataDeleteDetail => 'Từng cuộc trò chuyện hoặc toàn bộ dữ liệu';

  @override
  String get freshKickerImportant => 'Quan trọng';

  @override
  String get freshPermissionsTitle => 'Bật thông báo và vị trí';

  @override
  String get freshPermissionsNoteIphone => 'iPhone sẽ hỏi bạn về từng quyền.';

  @override
  String get freshPermissionsNotePhone => 'Điện thoại sẽ hỏi bạn về từng quyền.';

  @override
  String get freshSampleNotification => 'Trò chuyện với Sam: 3 việc cần làm tiếp';

  @override
  String get freshSamplePlace => 'Cà phê với Sam';

  @override
  String get freshSamplePlaceDetail => 'Trung tâm · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Thông báo đang tắt';

  @override
  String get freshNotificationsOffBody => 'Bạn sẽ không nhận thông báo khi bản tóm tắt hoặc nhiệm vụ sẵn sàng.';

  @override
  String get freshLocationOffTitle => 'Vị trí đang tắt';

  @override
  String get freshLocationOffBody => 'Cuộc trò chuyện sẽ không hiển thị nơi diễn ra.';

  @override
  String get freshTurnOnInSettings => 'Bật trong Cài đặt';

  @override
  String get freshContinueWithout => 'Vẫn tiếp tục';

  @override
  String get freshMoreLanguages => 'Ngôn ngữ khác';

  @override
  String get freshRedLightReady => 'Đèn đỏ nghĩa là đã sẵn sàng kết nối.';

  @override
  String get freshKickerTour => 'Hướng dẫn';

  @override
  String get freshTourBody => 'Làm quen nhanh qua thực hành. Khoảng 2 phút.';

  @override
  String get freshKickerAsk => 'Hỏi';

  @override
  String get freshAskTitle => 'Omi có thể trả lời câu hỏi của bạn';

  @override
  String get freshOneShortPress => 'Nhấn nhanh một lần';

  @override
  String get freshAskOutLoud => 'Hỏi thành tiếng bất cứ điều gì';

  @override
  String get freshPressAgain => 'Nhấn nút lần nữa khi bạn nói xong';

  @override
  String get freshVoiceOffDetail => 'Câu trả lời chỉ hiện trên màn hình';

  @override
  String get freshVoiceHeadphonesDetail => 'Riêng tư, chỉ mình bạn nghe';

  @override
  String get freshVoiceAlwaysDetail => 'Loa điện thoại khi không có tai nghe';

  @override
  String get freshKickerPower => 'Bật và tắt';

  @override
  String get freshTurnOffTitle => 'Tắt Omi của bạn';

  @override
  String get freshTurnOffDetail => 'Đèn tắt và Omi tắt theo';

  @override
  String get freshTurnOnTitle => 'Bật lại Omi của bạn';

  @override
  String get freshTurnOnPress => 'Nhấn nút một lần';

  @override
  String get freshTurnOnDetail => 'Omi rung và bắt đầu ghi âm lại';

  @override
  String get freshLightBlue => 'Xanh dương';

  @override
  String get freshLightRed => 'Đỏ';

  @override
  String get freshLightNone => 'Không có đèn';

  @override
  String get freshLightReady => 'Sẵn sàng kết nối';

  @override
  String get freshDoubleTapTitle => 'Chọn chức năng khi nhấn đúp';

  @override
  String get freshMuteDetail => 'Tạm dừng ghi âm khi bạn cần riêng tư';

  @override
  String get freshEndDetail => 'Lưu lại và bắt đầu cuộc trò chuyện mới';

  @override
  String get freshStarDetail => 'Đánh dấu là quan trọng';

  @override
  String get freshAskSummary => 'Nhấn, nói, rồi nhấn lại';

  @override
  String get freshVoiceAnswers => 'Trả lời bằng giọng nói';

  @override
  String get freshHoldButton => 'Giữ nút';

  @override
  String get freshReplay => 'Xem lại hướng dẫn này bất cứ lúc nào trong Cài đặt.';

  @override
  String get freshKickerFirstRecording => 'Bản ghi âm đầu tiên';

  @override
  String get freshWorkTitle => 'Bạn làm nghề gì?';

  @override
  String get freshWorkFounder => 'Nhà sáng lập';

  @override
  String get freshWorkManager => 'Quản lý';

  @override
  String get freshWorkEngineer => 'Kỹ sư';

  @override
  String get freshWhyTitle => 'Vì sao bạn chọn Omi?';

  @override
  String get freshChooseAny => 'Có thể chọn nhiều mục';

  @override
  String get freshWhyMeetings => 'Cuộc họp';

  @override
  String get freshWhyStudying => 'Học tập';

  @override
  String get freshKickerOneQuestion => 'Một câu hỏi';

  @override
  String get freshKickerAiTools => 'Công cụ AI';

  @override
  String get freshAiToolsTitle => 'Cho AI của bạn đôi tai';

  @override
  String freshAiToolsConnect(String app) {
    return 'Kết nối $app';
  }

  @override
  String get freshKickerAlmostThere => 'Sắp xong rồi';

  @override
  String get freshUseOnMac => 'Dùng Omi trên máy Mac';

  @override
  String get freshWhileYouWait => 'Trong lúc chờ đợi';

  @override
  String get freshTrialReminder => 'Chúng tôi sẽ nhắc bạn trước khi thời gian dùng thử kết thúc.';

  @override
  String get doubleTapAskOmi => 'Hỏi Omi (đã tắt thao tác chạm một lần)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Bản tóm tắt đã thay đổi nên chỉnh sửa của bạn chưa được lưu. Nhấn đúp vào bản tóm tắt để xem văn bản của bạn.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Lựa chọn của bạn đã được lưu, nhưng $appName chưa nhận được công việc của bạn.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName chưa xác nhận rằng bản cập nhật đã hoàn tất. Hãy đợi một lát, rồi thử lại để kiểm tra phiên bản.';
  }

  @override
  String get omiStillPaused => 'Omi vẫn đang tạm dừng';

  @override
  String get phoneCallNumberInvalid => 'Số điện thoại này có vẻ không đúng. Hãy kiểm tra lại hoặc thêm mã quốc gia.';

  @override
  String get planChangedNowMessage => 'Gói mới của bạn hiện đã hoạt động.';

  @override
  String get planChangedAfterTrialMessage =>
      'Bản dùng thử miễn phí của bạn vẫn tiếp tục. Gói mới sẽ bắt đầu khi bản dùng thử kết thúc.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Đã lên lịch thay đổi! Gói theo năm của bạn sẽ tiếp tục cho đến hết kỳ thanh toán, sau đó tự động chuyển sang gói theo tháng.';

  @override
  String get transcriptLineChanged =>
      'Dòng này đã thay đổi trong khi bạn đang chỉnh sửa. Hãy mở lại để sửa lại nội dung.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Ứng dụng của bạn đã sẵn sàng, nhưng biểu tượng bị lỗi. Hãy gửi lại lời nhắc của bạn để chỉ thử lại biểu tượng.';

  @override
  String get summaryTranscriptionFailedTitle => 'Không thể chuyển thành văn bản';

  @override
  String get tasksLoadFailed => 'Không thể tải nhiệm vụ của bạn.';

  @override
  String get couldNotLoadTask => 'Không thể tải nhiệm vụ này';

  @override
  String get homeLockedProcess => 'Chạm để xử lý';

  @override
  String get processingLimitReached => 'Đã đạt giới hạn hàng tháng';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Xử lý $count bản ghi âm?',
      one: 'Xử lý $count bản ghi âm?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Khoảng $count phút',
      one: 'Khoảng $count phút',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Khoảng $hours giờ',
      one: 'Khoảng $hours giờ',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Đang chờ âm thanh';

  @override
  String get agentHandoffNotDelivered => 'Chưa gửi được';

  @override
  String get agentHandoffUnconfirmedTitle => 'Chưa xác nhận';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name có thể đã nhận được yêu cầu này. Hãy kiểm tra $name trước khi yêu cầu lại.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name đã đạt giới hạn';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name chưa được kết nối';
  }

  @override
  String get agentHandoffDeclined => 'Chưa gửi. Omi không thể tự làm việc này.';

  @override
  String get agentHandoffEarlierMessages => 'Các tin nhắn trò chuyện gần đây cũng được gửi kèm.';

  @override
  String get agentHandoffIncluded => 'Đã gộp vào một yêu cầu sau đó.';

  @override
  String get agentHandoffAsksOnce => 'Lần sau Omi sẽ gửi ngay, kèm tin nhắn gần đây nếu cần.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name cũng sẽ trả lời thay Omi khi bạn nhấn nút trên mặt dây. Bạn có thể thay đổi điều này trong Tích hợp.';
  }

  @override
  String get pendantButtonTitle => 'Nút trên mặt dây';

  @override
  String get pendantButtonOmiDetail => 'Trả lời khi bạn nhấn nút trên mặt dây';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Nhấn một lần để nói chuyện với $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Cần thiết lập giọng nói';

  @override
  String get pendantButtonSendTest => 'Gửi thử';

  @override
  String get pendantButtonTestDelivered => 'Đã gửi đến';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Đã gửi đến sau $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Hộp thư thoại chưa được thiết lập';

  @override
  String get pendantButtonTestNotListening => 'Agent hiện không lắng nghe';

  @override
  String get pendantButtonTestWakeUnavailable => 'Dịch vụ đánh thức không khả dụng — hãy thử lại';

  @override
  String get pendantButtonTestTimeout => 'Đã hết thời gian chờ webhook';

  @override
  String get pendantButtonTestUrlRejected => 'URL Webhook bị từ chối';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook trả về $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Quá nhiều lần thử. Hãy đợi một phút rồi thử lại.';

  @override
  String get pendantButtonTestFailed => 'Không gửi được tin nhắn thử. Hãy thử lại.';

  @override
  String get updatePaymentMethod => 'Cập nhật phương thức thanh toán';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Bản ghi âm chưa có bản sao lưu đã xác nhận ($duration) có thể bị mất vĩnh viễn.';
  }

  @override
  String get exportIncomplete => 'Omi không thể bao gồm tất cả dữ liệu của bạn. Không có tệp nào được chia sẻ.';

  @override
  String get exportSaveFailed =>
      'Không thể lưu tệp đã xuất trên thiết bị này. Kiểm tra dung lượng khả dụng và thử lại.';

  @override
  String get syncInvalidFile =>
      'Omi không thể tải lên tệp ở định dạng này. Hãy liên hệ bộ phận hỗ trợ để được trợ giúp.';

  @override
  String get transcriptReadUnavailable => 'Hiện tại chúng tôi không thể tải bản chép lời này.';

  @override
  String get connectDotStepPaste => 'Dán tin nhắn đã sao chép vào Dot của bạn';

  @override
  String get connectDotSetUp => 'Thiết lập trên Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Ngoại tuyến · Đã cập nhật $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Không thể làm mới · Đã cập nhật $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Cập nhật lần cuối $time';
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
  String get batteryAfterFirstCharge => 'Pin sẽ hiển thị sau lần sạc đầu tiên (~20–30 phút)';

  @override
  String get batteryChargingFirstReading => 'Đang sạc pin · có chỉ số trong ~20–30 phút';

  @override
  String get batteryFirstChargeFullLabel => 'Sạc đầy';

  @override
  String get batteryFirstChargeFullValue => 'Khoảng 45–60 phút';

  @override
  String get batteryFirstChargeReliableLabel => 'Chỉ số đáng tin cậy';

  @override
  String get batteryFirstChargeReliableValue => 'Khoảng 20–30 phút trên bộ sạc';

  @override
  String get batteryFirstChargeSheetBody =>
      'Phần trăm pin trên Omi của bạn sẽ đáng tin cậy sau lần sạc đầu tiên. Trước đó, chúng tôi tạm ẩn để bạn không thấy con số không chính xác.';

  @override
  String get batteryFirstChargeSheetTitle => 'Chỉ số pin';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Trong khi sạc, chỉ số có thể vẫn bị ẩn cho đến khi bạn tạm thời tháo Omi khỏi bộ sạc.';

  @override
  String get pairingEmptyBlue => 'Đèn xanh dương? Hãy ngắt kết nối Omi khỏi điện thoại khác của bạn.';

  @override
  String get pairingEmptyRed => 'Đèn đỏ sáng đều hoặc nhấp nháy? Giữ Omi gần iPhone của bạn.';

  @override
  String get pairingEmptyWake => 'Không thấy đèn? Nhấn nút trên Omi một lần. Vẫn không sáng? Hãy sạc pin.';

  @override
  String get useLocationInChat => 'Sử dụng vị trí trong trò chuyện';

  @override
  String get useLocationInChatDesc =>
      'Chia sẻ vị trí của bạn với trò chuyện Omi và tìm kiếm web để nhận câu trả lời dựa trên vị trí như thời tiết và các địa điểm lân cận.';

  @override
  String get pairingTurnBluetoothOn => 'Bật Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth đang tắt. Hãy bật để tìm Omi của bạn.';

  @override
  String get pairingBluetoothWaiting => 'Omi sẽ tìm kiếm ngay khi Bluetooth sẵn sàng.';

  @override
  String get pairingBluetoothUnavailable => 'Kiểm tra cài đặt Bluetooth trên điện thoại và thử lại.';

  @override
  String get pairingNearbyDevices => 'Cho phép thiết bị lân cận';

  @override
  String get pairingNearbyReason => 'Omi cần quyền này để tìm và kết nối với thiết bị đeo của bạn.';

  @override
  String get pairingLocationReason => 'Phiên bản Android này cần quyền truy cập vị trí để tìm Omi của bạn.';

  @override
  String get pairingNearbySettings => 'Trong Cài đặt, nhấn Quyền và cho phép thiết bị lân cận cho Omi.';

  @override
  String get pairingLocationSettings =>
      'Trong Cài đặt, nhấn Quyền và cho phép Omi truy cập vị trí khi sử dụng ứng dụng.';

  @override
  String get pairingBluetoothOffTitle => 'Bật Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Đang chờ Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth không khả dụng';

  @override
  String get setupGetOmiDevice => 'Mua Omi';

  @override
  String get pairingErrorTryAgain => 'Không thể kết nối. Cùng thử lại nhé.';
}
