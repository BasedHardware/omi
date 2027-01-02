// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Malay (`ms`).
class AppLocalizationsMs extends AppLocalizations {
  AppLocalizationsMs([String locale = 'ms']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Kongsi laporan kebolehpercayaan rakaman';

  @override
  String get chunkTimelineSharingDescription =>
      'Hantar waktu rakaman, status muat naik dan keadaan peranti kepada sokongan Omi untuk membantu menyiasat rakaman yang hilang. Laporan tidak mengandungi audio atau transkrip.';

  @override
  String get sessionExpiredSignInAgain => 'Sesi tamat tempoh — log masuk semula.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Perbualan';

  @override
  String get transcriptTab => 'Transkrip';

  @override
  String get actionItemsTab => 'Tugas';

  @override
  String get deleteConversationTitle => 'Padam Perbualan?';

  @override
  String get conversationDeleteCloudWarning =>
      'Salinan dalam awan dipadamkan daripada akaun anda dan semua peranti yang disegerakkan. Pemadaman menjadi kekal apabila masa untuk membuat asal tamat.';

  @override
  String get deleteConversationMessage =>
      'Tugas, audio dan kenangan berkaitan turut dipadam. Kenangan yang anda tulis atau sunting kekal disimpan.';

  @override
  String get confirm => 'Sahkan';

  @override
  String get cancel => 'Batal';

  @override
  String get ok => 'Ok';

  @override
  String get delete => 'Padam';

  @override
  String get add => 'Tambah';

  @override
  String get update => 'Kemas kini';

  @override
  String get save => 'Simpan';

  @override
  String get edit => 'Sunting';

  @override
  String get close => 'Tutup';

  @override
  String get clear => 'Kosongkan';

  @override
  String get copyTranscript => 'Salin transkrip';

  @override
  String get copySummary => 'Salin ringkasan';

  @override
  String get copyConversationId => 'Salin ID perbualan';

  @override
  String get conversationIdCopied => 'ID perbualan disalin ke papan klip';

  @override
  String get testPrompt => 'Uji Gesaan';

  @override
  String get reprocessConversation => 'Proses Semula Perbualan';

  @override
  String get deleteConversation => 'Padam Perbualan';

  @override
  String get contentCopied => 'Kandungan disalin ke papan keratan';

  @override
  String get failedToUpdateStarred => 'Gagal mengemas kini status bintang.';

  @override
  String get conversationUrlNotShared => 'URL perbualan tidak dapat dikongsi.';

  @override
  String get errorProcessingConversation => 'Ralat semasa memproses perbualan. Sila cuba lagi kemudian.';

  @override
  String get noInternetConnection => 'Tiada sambungan internet';

  @override
  String get unableToDeleteConversation => 'Tidak Dapat Memadam Perbualan';

  @override
  String get somethingWentWrong => 'Ada yang tidak kena! Sila cuba lagi kemudian.';

  @override
  String get copyErrorMessage => 'Salin mesej ralat';

  @override
  String get errorCopied => 'Mesej ralat disalin ke papan keratan';

  @override
  String get remaining => 'Berbaki';

  @override
  String get loading => 'Memuatkan…';

  @override
  String get loadingDuration => 'Memuatkan tempoh…';

  @override
  String secondsCount(int count) {
    return '$count saat';
  }

  @override
  String get people => 'Orang';

  @override
  String get addNewPerson => 'Tambah Orang Baharu';

  @override
  String get editPerson => 'Edit Orang';

  @override
  String get createPersonHint => 'Cipta orang baharu dan latih Omi untuk mengenali pertuturan mereka juga!';

  @override
  String get speechProfile => 'Profil Suara';

  @override
  String sampleNumber(int number) {
    return 'Sampel $number';
  }

  @override
  String get settings => 'Tetapan';

  @override
  String get language => 'Bahasa';

  @override
  String get selectLanguage => 'Pilih Bahasa';

  @override
  String get deleting => 'Memadam…';

  @override
  String get pleaseCompleteAuthentication =>
      'Sila lengkapkan pengesahan dalam pelayar anda. Selepas selesai, kembali ke aplikasi.';

  @override
  String get failedToStartAuthentication => 'Gagal memulakan pengesahan';

  @override
  String get importStarted => 'Import bermula! Anda akan dimaklumkan apabila selesai.';

  @override
  String get failedToStartImport => 'Gagal memulakan import. Sila cuba lagi.';

  @override
  String get couldNotAccessFile => 'Tidak dapat mengakses fail yang dipilih';

  @override
  String get askOmi => 'Tanya Omi';

  @override
  String get done => 'Selesai';

  @override
  String get disconnected => 'Terputus sambungan';

  @override
  String get searching => 'Mencari';

  @override
  String get connectDevice => 'Sambung Peranti';

  @override
  String get monthlyLimitReached => 'Anda telah mencapai had bulanan anda.';

  @override
  String get checkUsage => 'Semak Penggunaan';

  @override
  String get syncingRecordings => 'Menyegerakkan rakaman';

  @override
  String get recordingsToSync => 'Rakaman untuk disegerakkan';

  @override
  String get allCaughtUp => 'Semua telah dikemas kini';

  @override
  String get sync => 'Segerak';

  @override
  String get pendantUpToDate => 'Pendant adalah terkini';

  @override
  String get allRecordingsSynced => 'Semua rakaman telah disegerakkan';

  @override
  String get syncingInProgress => 'Penyegerakan sedang berlangsung';

  @override
  String get readyToSync => 'Sedia untuk disegerakkan';

  @override
  String get tapSyncToStart => 'Ketik Segerak untuk mula';

  @override
  String get pendantStopQuestionTitle => 'Mengapa anda berhenti memakai pendant anda?';

  @override
  String get pendantStopReasonUncomfortable => 'Tidak selesa dipakai';

  @override
  String get pendantStopReasonHabit => 'Saya lupa atau tidak pernah menjadi tabiat';

  @override
  String get pendantStopReasonCharging => 'Mengecas menyusahkan';

  @override
  String get pendantStopReasonValue => 'Tidak cukup berguna';

  @override
  String get pendantStopReasonDevice => 'Masalah peranti';

  @override
  String get pendantStopReasonOther => 'Lain-lain';

  @override
  String get pendantStopOptionalNote => 'Tambah nota (pilihan)';

  @override
  String get pendantStopSendNote => 'Hantar nota';

  @override
  String get pendantStopQuestionThanks => 'Terima kasih kerana berkongsi maklum balas anda';

  @override
  String get pendantNotConnected => 'Pendant tidak disambungkan. Sambung untuk menyegerakkan.';

  @override
  String get everythingSynced => 'Semua telah disegerakkan.';

  @override
  String get recordingsNotSynced => 'Anda mempunyai rakaman yang belum disegerakkan lagi.';

  @override
  String get syncingBackground => 'Kami akan terus menyegerakkan rakaman anda di latar belakang.';

  @override
  String get noConversationsYet => 'Belum ada perbualan lagi';

  @override
  String get noStarredConversations => 'Tiada perbualan berbintang';

  @override
  String get starConversationHint => 'Untuk membintangkan perbualan, buka dan ketik ikon bintang di pengepala.';

  @override
  String get searchConversations => 'Cari perbualan';

  @override
  String selectedCount(int count) {
    return '$count dipilih';
  }

  @override
  String get merge => 'Gabung';

  @override
  String get mergeConversations => 'Gabungkan Perbualan';

  @override
  String mergeConversationsMessage(int count) {
    return 'Ini akan menggabungkan $count perbualan menjadi satu. Perbualan asal akan dipadam dan tidak boleh dipulihkan.';
  }

  @override
  String get mergingInBackground => 'Menggabungkan di latar belakang. Ini mungkin mengambil sedikit masa.';

  @override
  String get failedToStartMerge => 'Gagal memulakan penggabungan';

  @override
  String get askAnything => 'Tanya apa sahaja';

  @override
  String get noMessagesYet => 'Tiada mesej lagi!\nMengapa tidak mulakan perbualan?';

  @override
  String get deletingMessages => 'Memadam mesej anda dari ingatan Omi…';

  @override
  String get messageCopied => '✨ Mesej disalin ke papan keratan';

  @override
  String get cannotReportOwnMessage => 'Anda tidak boleh melaporkan mesej anda sendiri.';

  @override
  String get reportMessage => 'Laporkan Mesej';

  @override
  String get reportMessageConfirm => 'Laporkan mesej ini?';

  @override
  String get messageReported => 'Mesej berjaya dilaporkan.';

  @override
  String get thankYouFeedback => 'Terima kasih atas maklum balas anda!';

  @override
  String get clearChat => 'Padam Sembang';

  @override
  String get clearChatConfirm => 'Semua mesej dalam sembang ini akan dipadam. Tindakan ini tidak boleh dibatalkan.';

  @override
  String get maxFilesLimit => 'Anda hanya boleh memuat naik 4 fail pada satu masa';

  @override
  String get chatWithOmi => 'Sembang dengan Omi';

  @override
  String get apps => 'Aplikasi';

  @override
  String get noAppsFound => 'Tiada apl ditemui';

  @override
  String get tryAdjustingSearch => 'Cuba laraskan carian atau penapis anda';

  @override
  String get createYourOwnApp => 'Cipta Aplikasi Anda Sendiri';

  @override
  String get searchApps => 'Cari apl';

  @override
  String get myApps => 'Dicipta oleh saya';

  @override
  String get installedApps => 'Aplikasi Dipasang';

  @override
  String get unableToFetchApps =>
      'Tidak dapat mendapatkan aplikasi :(\n\nSila semak sambungan internet anda dan cuba lagi.';

  @override
  String get aboutOmi => 'Tentang Omi';

  @override
  String get privacyPolicy => 'Dasar Privasi';

  @override
  String get visitWebsite => 'Lawati Laman Web';

  @override
  String get helpOrInquiries => 'Bantuan atau Pertanyaan?';

  @override
  String get joinCommunity => 'Sertai komuniti!';

  @override
  String get deleteAccountTitle => 'Padam Akaun';

  @override
  String get deleteAccountConfirm => 'Adakah anda pasti mahu memadam akaun anda?';

  @override
  String get cannotBeUndone => 'Ini tidak boleh dibatalkan.';

  @override
  String get allDataErased => 'Kenangan dan perbualan anda akan dipadam.';

  @override
  String get appsDisconnected => 'Aplikasi dan integrasi anda akan diputuskan.';

  @override
  String get exportBeforeDelete =>
      'Anda boleh mengeksport data anda sebelum memadam akaun anda, tetapi setelah dipadam, ia tidak boleh dipulihkan.';

  @override
  String get deleteAccountCheckbox =>
      'Saya faham bahawa memadam akaun saya adalah kekal dan semua data, termasuk ingatan dan perbualan, akan hilang dan tidak boleh dipulihkan.';

  @override
  String get areYouSure => 'Adakah anda pasti?';

  @override
  String get deleteAccountFinal =>
      'Tindakan ini tidak boleh diterbalikkan dan akan memadam akaun anda dan semua data berkaitan secara kekal. Adakah anda pasti mahu meneruskan?';

  @override
  String get deleteNow => 'Padam Sekarang';

  @override
  String get goBack => 'Kembali';

  @override
  String get checkBoxToConfirm =>
      'Tandakan kotak untuk mengesahkan anda faham bahawa memadam akaun anda adalah kekal dan tidak boleh diterbalikkan.';

  @override
  String get profile => 'Profil';

  @override
  String get name => 'Nama';

  @override
  String get email => 'E-mel';

  @override
  String get customVocabulary => 'Perbendaharaan Kata Tersuai';

  @override
  String get identifyingOthers => 'Mengenalpasti Orang Lain';

  @override
  String get paymentMethods => 'Kaedah Pembayaran';

  @override
  String get conversationDisplay => 'Paparan Perbualan';

  @override
  String get dataPrivacy => 'Privasi Data';

  @override
  String get userId => 'ID Pengguna';

  @override
  String get notSet => 'Tidak ditetapkan';

  @override
  String get userIdCopied => 'ID Pengguna disalin ke papan keratan';

  @override
  String get systemDefault => 'Lalai Sistem';

  @override
  String get planAndUsage => 'Pelan & Penggunaan';

  @override
  String get offlineSync => 'Segerak Luar Talian';

  @override
  String get autoSync => 'Penyegerakan automatik';

  @override
  String get autoSyncDescription => 'Segerakkan rakaman luar talian secara automatik apabila peranti anda disambungkan';

  @override
  String get omiButtonActions => 'Tindakan Butang Omi';

  @override
  String get deviceSettings => 'Tetapan Peranti';

  @override
  String get integrations => 'Integrasi';

  @override
  String get suggestFeature => 'Cadangkan ciri';

  @override
  String get helpCenter => 'Pusat Bantuan';

  @override
  String get developerSettings => 'Tetapan Pembangun';

  @override
  String get getOmiForMac => 'Dapatkan Omi untuk Mac';

  @override
  String get referralProgram => 'Program Rujukan';

  @override
  String get signOut => 'Log Keluar';

  @override
  String get appAndDeviceCopied => 'Butiran aplikasi dan peranti disalin';

  @override
  String get wrapped2025 => 'Rumusan 2025';

  @override
  String get yourPrivacyYourControl => 'Privasi Anda, Kawalan Anda';

  @override
  String get learnMore => 'Ketahui lebih lanjut…';

  @override
  String get dataProtectionLevel => 'Tahap Perlindungan Data';

  @override
  String get appAccess => 'Akses Aplikasi';

  @override
  String get appAccessDesc =>
      'Aplikasi berikut boleh mengakses data anda. Ketik pada aplikasi untuk mengurus keizinannya.';

  @override
  String get noAppsExternalAccess => 'Tiada aplikasi yang dipasang mempunyai akses luaran ke data anda.';

  @override
  String get deviceName => 'Nama Peranti';

  @override
  String get deviceId => 'ID Peranti';

  @override
  String get firmware => 'Perisian Tegar';

  @override
  String get sdCardSync => 'Sinkronisasi Kad SD';

  @override
  String get hardwareRevision => 'Semakan Perkakasan';

  @override
  String get modelNumber => 'Nombor Model';

  @override
  String get manufacturer => 'Pengeluar';

  @override
  String get doubleTap => 'Ketik Dua Kali';

  @override
  String get ledBrightness => 'Kecerahan LED';

  @override
  String get micGain => 'Gandaan Mikrofon';

  @override
  String get disconnect => 'Putuskan Sambungan';

  @override
  String get forgetDevice => 'Lupakan Peranti';

  @override
  String get chargingIssues => 'Masalah Pengecasan';

  @override
  String get disconnectDevice => 'Putuskan Sambungan Peranti';

  @override
  String get unpairDevice => 'Nyahpasangkan Peranti';

  @override
  String get unpairAndForget => 'Nyahpasang dan Lupakan Peranti';

  @override
  String get deviceDisconnectedMessage => 'Omi anda telah diputuskan sambungan 😔';

  @override
  String get deviceUnpairedMessage =>
      'Peranti dinyahpasangkan. Pergi ke Tetapan > Bluetooth dan lupakan peranti untuk melengkapkan penyahpasangan.';

  @override
  String get unpairDialogTitle => 'Nyahpasang Peranti';

  @override
  String get unpairDialogMessage =>
      'Ini akan menyahpasangkan peranti supaya ia boleh disambungkan ke telefon lain. Anda perlu pergi ke Tetapan > Bluetooth dan lupakan peranti untuk melengkapkan proses.';

  @override
  String get deviceLastKnownLocation => 'Lokasi terakhir yang diketahui';

  @override
  String get deviceApproximateLocation => 'Anggaran lokasi terakhir';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Terakhir dilihat $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Terakhir dilihat baru sahaja';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Lokasi disimpan $when, sebelum sambungan terputus';
  }

  @override
  String get openInMaps => 'Buka dalam Peta';

  @override
  String get deviceSaveLastLocation => 'Simpan Lokasi Terakhir';

  @override
  String get deviceSaveLastLocationDesc =>
      'Benarkan akses lokasi untuk melihat di mana peranti anda terputus sambungan seterusnya.';

  @override
  String get deviceNotConnected => 'Peranti Tidak Disambungkan';

  @override
  String get connectDeviceMessage => 'Sambungkan peranti Omi anda untuk mengakses\ntetapan peranti dan penyesuaian';

  @override
  String get deviceInfoSection => 'Maklumat Peranti';

  @override
  String get customizationSection => 'Penyesuaian';

  @override
  String get hardwareSection => 'Perkakasan';

  @override
  String get v2Undetected => 'Penyegerakan Luar Talian Tidak Tersedia';

  @override
  String get v2UndetectedMessage =>
      'Penyegerakan Luar Talian memerlukan peranti Omi yang disambungkan dengan storan kad SD. Peranti semasa anda tidak menyokongnya.';

  @override
  String get endConversation => 'Tamatkan Perbualan';

  @override
  String get pauseResume => 'Jeda/Sambung Semula';

  @override
  String get starConversation => 'Bintangkan Perbualan';

  @override
  String get doubleTapAction => 'Tindakan Ketik Dua Kali';

  @override
  String get endAndProcess => 'Tamatkan & Proses Perbualan';

  @override
  String get pauseResumeRecording => 'Jeda/Sambung Semula Rakaman';

  @override
  String get starOngoing => 'Bintangkan Perbualan Berterusan';

  @override
  String get off => 'Mati';

  @override
  String get max => 'Maksimum';

  @override
  String get mute => 'Bisukan';

  @override
  String get quiet => 'Senyap';

  @override
  String get normal => 'Biasa';

  @override
  String get high => 'Tinggi';

  @override
  String get micGainDescMuted => 'Mikrofon dibisukan';

  @override
  String get micGainDescLow => 'Sangat senyap - untuk persekitaran bising';

  @override
  String get micGainDescModerate => 'Senyap - untuk bunyi sederhana';

  @override
  String get micGainDescNeutral => 'Neutral - rakaman seimbang';

  @override
  String get micGainDescSlightlyBoosted => 'Dipertingkat sedikit - penggunaan biasa';

  @override
  String get micGainDescBoosted => 'Dipertingkat - untuk persekitaran senyap';

  @override
  String get micGainDescHigh => 'Tinggi - untuk suara jauh atau lembut';

  @override
  String get micGainDescVeryHigh => 'Sangat tinggi - untuk sumber sangat senyap';

  @override
  String get micGainDescMax => 'Maksimum - gunakan dengan berhati-hati';

  @override
  String get developerSettingsTitle => 'Tetapan Pembangun';

  @override
  String get saving => 'Menyimpan…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'Transkripsi';

  @override
  String get conversationTimeout => 'Tamat Masa Perbualan';

  @override
  String get conversationTimeoutConfig => 'Tempoh Omi menunggu dalam senyap sebelum menamatkan perbualan';

  @override
  String get importData => 'Import Data';

  @override
  String get debugDiagnostics => 'Nyahpepijat & Diagnostik';

  @override
  String get endpointUrl => 'URL Titik Akhir';

  @override
  String get noApiKeys => 'Tiada kunci API lagi';

  @override
  String get createKeyToStart => 'Cipta kunci untuk bermula';

  @override
  String get createKey => 'Cipta Kunci';

  @override
  String get docs => 'Dokumentasi';

  @override
  String get yourOmiInsights => 'Wawasan Omi Anda';

  @override
  String get today => 'Hari ini';

  @override
  String get thisMonth => 'Bulan Ini';

  @override
  String get thisYear => 'Tahun Ini';

  @override
  String get allTime => 'Sepanjang Masa';

  @override
  String get noActivityYet => 'Tiada Aktiviti Lagi';

  @override
  String get startConversationToSeeInsights =>
      'Mulakan perbualan dengan Omi\nuntuk melihat wawasan penggunaan anda di sini.';

  @override
  String get listening => 'Mendengar';

  @override
  String get listeningSubtitle => 'Jumlah masa Omi telah mendengar secara aktif.';

  @override
  String get understanding => 'Memahami';

  @override
  String get providing => 'Menyediakan';

  @override
  String get providingSubtitle => 'Tugas dan nota, ditangkap secara automatik.';

  @override
  String get remembering => 'Mengingati';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Urus Pelan';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Pelan anda akan dibatalkan pada $date.';
  }

  @override
  String get basicPlan => 'Pelan Percuma';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used daripada $limit minit digunakan';
  }

  @override
  String get upgrade => 'Naik Taraf';

  @override
  String get upgradeToUnlimited => 'Naik taraf ke Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Pelan anda termasuk $limit minit percuma sebulan. Naik taraf untuk tanpa had.';
  }

  @override
  String get shareStatsMessage => 'Berkongsi statistik Omi saya! (omi.me - pembantu AI anda yang sentiasa aktif)';

  @override
  String get sharePeriodToday => 'Hari ini, Omi telah:';

  @override
  String get sharePeriodMonth => 'Bulan ini, Omi telah:';

  @override
  String get sharePeriodYear => 'Tahun ini, Omi telah:';

  @override
  String get sharePeriodAllTime => 'Setakat ini, Omi telah:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Mendengar selama $minutes minit';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Memahami $words perkataan';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Menyediakan $count wawasan';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Mengingati $count ingatan';
  }

  @override
  String get debugLogs => 'Log Nyahpepijat';

  @override
  String get debugLogsAutoDelete => 'Auto-padam selepas 3 hari.';

  @override
  String get noLogFilesFound => 'Tiada fail log ditemui.';

  @override
  String get omiDebugLog => 'Log nyahpepijat Omi';

  @override
  String get logShared => 'Log dikongsi';

  @override
  String get selectLogFile => 'Pilih Fail Log';

  @override
  String get shareLogs => 'Kongsi Log';

  @override
  String get debugLogCleared => 'Log nyahpepijat dikosongkan';

  @override
  String get exportStarted => 'Eksport bermula. Ini mungkin mengambil beberapa saat…';

  @override
  String get exportAllData => 'Eksport Semua Data';

  @override
  String get exportDataDesc => 'Eksport perbualan ke fail JSON';

  @override
  String get exportedConversations => 'Perbualan Dieksport daripada Omi';

  @override
  String get exportShared => 'Eksport dikongsi';

  @override
  String get deleteKnowledgeGraphTitle => 'Padam Graf Pengetahuan?';

  @override
  String get knowledgeGraphDeleted => 'Graf pengetahuan dipadamkan';

  @override
  String deleteGraphFailed(String error) {
    return 'Gagal memadam graf: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Padam Graf Pengetahuan';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'Pelayan MCP';

  @override
  String get mcpServerDesc => 'Sambungkan pembantu AI ke data anda';

  @override
  String get serverUrl => 'URL Pelayan';

  @override
  String get urlCopied => 'URL disalin';

  @override
  String get apiKeyAuth => 'Pengesahan Kunci API';

  @override
  String get header => 'Pengepala';

  @override
  String get authorizationBearer => 'Kebenaran: Bearer <kunci>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'ID Klien';

  @override
  String get clientSecret => 'Rahsia Klien';

  @override
  String get useMcpApiKey => 'Gunakan kunci API MCP anda';

  @override
  String get webhooks => 'Webhook';

  @override
  String get conversationEvents => 'Acara Perbualan';

  @override
  String get newConversationCreated => 'Perbualan baharu dicipta';

  @override
  String get realtimeTranscript => 'Transkrip Masa Nyata';

  @override
  String get transcriptReceived => 'Transkrip diterima';

  @override
  String get audioBytes => 'Bait Audio';

  @override
  String get audioDataReceived => 'Data audio diterima';

  @override
  String get intervalSeconds => 'Selang (saat)';

  @override
  String get daySummary => 'Ringkasan Hari';

  @override
  String get summaryGenerated => 'Ringkasan dijana';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Salin Konfigurasi';

  @override
  String get configCopied => 'Konfigurasi disalin ke papan keratan';

  @override
  String get listeningMins => 'Mendengar (minit)';

  @override
  String get understandingWords => 'Memahami (perkataan)';

  @override
  String get insights => 'Wawasan';

  @override
  String get memories => 'Kenangan';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used daripada $limit minit digunakan bulan ini';
  }

  @override
  String get visibility => 'Keterlihatan';

  @override
  String get visibilitySubtitle => 'Kawal perbualan mana yang muncul dalam senarai anda';

  @override
  String get showShortConversations => 'Tunjukkan Perbualan Pendek';

  @override
  String get showShortConversationsDesc => 'Paparkan perbualan yang lebih pendek daripada ambang';

  @override
  String get showDiscardedConversations => 'Tunjukkan Perbualan Ditapis';

  @override
  String get showDiscardedConversationsDesc =>
      'Sertakan perbualan yang ditapis dan perbualan yang mempunyai bunyi latar belakang pada skrin utama';

  @override
  String get shortConversationThreshold => 'Ambang Perbualan Pendek';

  @override
  String get shortConversationThresholdSubtitle =>
      'Perbualan yang lebih pendek daripada ini akan disembunyikan melainkan didayakan di atas';

  @override
  String get durationThreshold => 'Ambang Tempoh';

  @override
  String get durationThresholdDesc => 'Sembunyikan perbualan yang lebih pendek daripada ini';

  @override
  String minLabel(int count) {
    return '$count min';
  }

  @override
  String get customVocabularyTitle => 'Perbendaharaan Kata Tersuai';

  @override
  String get addWords => 'Tambah Perkataan';

  @override
  String get addWordsDesc => 'Nama, istilah, atau perkataan luar biasa';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Sambung';

  @override
  String get comingSoon => 'Akan Datang';

  @override
  String get integrationsFooter => 'Sambungkan aplikasi anda untuk melihat data dan metrik dalam sembang.';

  @override
  String get completeAuthInBrowser =>
      'Sila lengkapkan pengesahan dalam pelayar anda. Selepas selesai, kembali ke aplikasi.';

  @override
  String failedToStartAuth(String appName) {
    return 'Gagal memulakan pengesahan $appName';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Putuskan sambungan $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Anda boleh menyambung semula $appName pada bila-bila masa.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Terputus sambungan dari $appName';
  }

  @override
  String get failedToDisconnect => 'Gagal memutuskan sambungan';

  @override
  String connectTo(String appName) {
    return 'Sambung ke $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Anda perlu memberi kebenaran kepada Omi untuk mengakses data $appName anda. Ini akan membuka pelayar anda untuk pengesahan.';
  }

  @override
  String get continueAction => 'Teruskan';

  @override
  String get languageTitle => 'Bahasa';

  @override
  String get primaryLanguage => 'Bahasa Utama';

  @override
  String get automaticTranslation => 'Terjemahan Automatik';

  @override
  String get detectLanguages => 'Kesan 10+ bahasa';

  @override
  String get authorizeSavingRecordings => 'Benarkan Menyimpan Rakaman';

  @override
  String get thanksForAuthorizing => 'Terima kasih kerana memberi kebenaran!';

  @override
  String get needYourPermission => 'Kami memerlukan kebenaran anda';

  @override
  String get alreadyGavePermission =>
      'Anda telah memberi kami kebenaran untuk menyimpan rakaman anda. Berikut adalah peringatan mengapa kami memerlukannya:';

  @override
  String get wouldLikePermission => 'Kami ingin kebenaran anda untuk menyimpan rakaman suara anda. Sebabnya:';

  @override
  String get improveSpeechProfile => 'Tingkatkan Profil Pertuturan Anda';

  @override
  String get improveSpeechProfileDesc =>
      'Kami menggunakan rakaman untuk melatih dan meningkatkan profil pertuturan peribadi anda.';

  @override
  String get trainFamilyProfiles => 'Latih Profil untuk Rakan dan Keluarga';

  @override
  String get trainFamilyProfilesDesc =>
      'Rakaman anda membantu kami mengenali dan mencipta profil untuk rakan dan keluarga anda.';

  @override
  String get enhanceTranscriptAccuracy => 'Tingkatkan Ketepatan Transkrip';

  @override
  String get legalNotice =>
      'Notis Undang-undang: Kesahihan merakam dan menyimpan data suara mungkin berbeza bergantung pada lokasi anda dan cara anda menggunakan ciri ini. Adalah tanggungjawab anda untuk memastikan pematuhan undang-undang dan peraturan tempatan.';

  @override
  String get alreadyAuthorized => 'Sudah Dibenarkan';

  @override
  String get authorize => 'Benarkan';

  @override
  String get revokeAuthorization => 'Batalkan Kebenaran';

  @override
  String get authorizationSuccessful => 'Kebenaran berjaya!';

  @override
  String get failedToAuthorize => 'Gagal memberi kebenaran. Sila cuba lagi.';

  @override
  String get authorizationRevoked => 'Kebenaran dibatalkan.';

  @override
  String get recordingsDeleted => 'Rakaman dipadam.';

  @override
  String get failedToRevoke => 'Gagal membatalkan kebenaran. Sila cuba lagi.';

  @override
  String get permissionRevokedTitle => 'Kebenaran Dibatalkan';

  @override
  String get permissionRevokedMessage => 'Adakah anda mahu kami membuang semua rakaman sedia ada anda juga?';

  @override
  String get yes => 'Ya';

  @override
  String get editName => 'Sunting Nama';

  @override
  String get howShouldOmiCallYou => 'Apa yang Omi patut panggil anda?';

  @override
  String get enterYourName => 'Masukkan nama anda';

  @override
  String get nameCannotBeEmpty => 'Nama tidak boleh kosong';

  @override
  String get nameUpdatedSuccessfully => 'Nama berjaya dikemas kini!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Baca kalendar yang dipilih. Acara baharu menggunakan $calendar.';
  }

  @override
  String get calendarSettings => 'Tetapan kalendar';

  @override
  String get calendarProviders => 'Penyedia Kalendar';

  @override
  String get macOsCalendar => 'Kalendar macOS';

  @override
  String get connectMacOsCalendar => 'Sambungkan kalendar macOS tempatan anda';

  @override
  String get googleCalendar => 'Kalendar Google';

  @override
  String get syncGoogleAccount => 'Segerakkan dengan akaun Google anda';

  @override
  String get showMeetingsMenuBar => 'Tunjukkan mesyuarat akan datang di bar menu';

  @override
  String get showMeetingsMenuBarDesc =>
      'Paparkan mesyuarat seterusnya anda dan masa sehingga ia bermula di bar menu macOS';

  @override
  String get showEventsNoParticipants => 'Tunjukkan acara tanpa peserta';

  @override
  String get showEventsNoParticipantsDesc =>
      'Apabila didayakan, Coming Up menunjukkan acara tanpa peserta atau pautan video.';

  @override
  String get yourMeetings => 'Mesyuarat Anda';

  @override
  String get refresh => 'Muat Semula';

  @override
  String get noUpcomingMeetings => 'Tiada mesyuarat akan datang';

  @override
  String get checkingNextDays => 'Menyemak 30 hari akan datang';

  @override
  String get tomorrow => 'Esok';

  @override
  String get googleCalendarComingSoon => 'Integrasi Google Calendar akan datang!';

  @override
  String connectedAsUser(String userId) {
    return 'Disambungkan sebagai pengguna: $userId';
  }

  @override
  String get defaultWorkspace => 'Ruang Kerja Lalai';

  @override
  String get tasksCreatedInWorkspace => 'Tugasan akan dicipta dalam ruang kerja ini';

  @override
  String get defaultProjectOptional => 'Projek Lalai (Pilihan)';

  @override
  String get leaveUnselectedTasks => 'Biarkan tidak dipilih untuk mencipta tugasan tanpa projek';

  @override
  String get noProjectsInWorkspace => 'Tiada projek dijumpai dalam ruang kerja ini';

  @override
  String get conversationTimeoutDesc =>
      'Pilih berapa lama untuk menunggu dalam senyap sebelum menamatkan perbualan secara automatik:';

  @override
  String get timeout2Minutes => '2 minit';

  @override
  String get timeout2MinutesDesc => 'Tamatkan perbualan selepas 2 minit senyap';

  @override
  String get timeout5Minutes => '5 minit';

  @override
  String get timeout5MinutesDesc => 'Tamatkan perbualan selepas 5 minit senyap';

  @override
  String get timeout10Minutes => '10 minit';

  @override
  String get timeout10MinutesDesc => 'Tamatkan perbualan selepas 10 minit senyap';

  @override
  String get timeout30Minutes => '30 minit';

  @override
  String get timeout30MinutesDesc => 'Tamatkan perbualan selepas 30 minit senyap';

  @override
  String get timeout4Hours => '4 jam';

  @override
  String get timeout4HoursDesc => 'Tamatkan perbualan selepas 4 jam senyap';

  @override
  String get conversationEndAfterHours => 'Perbualan akan tamat selepas 4 jam senyap';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Perbualan akan tamat selepas $minutes minit senyap';
  }

  @override
  String get tellUsPrimaryLanguage => 'Beritahu kami bahasa utama anda';

  @override
  String get languageForTranscription => 'Omi menggunakan bahasa ini untuk transkripsi, ringkasan dan kenangan.';

  @override
  String get singleLanguageModeInfo =>
      'Mod Bahasa Tunggal didayakan. Terjemahan dilumpuhkan untuk ketepatan yang lebih tinggi.';

  @override
  String get searchLanguageHint => 'Cari bahasa mengikut nama atau kod';

  @override
  String get noLanguagesFound => 'Tiada bahasa ditemui';

  @override
  String get skip => 'Langkau';

  @override
  String languageSetTo(String language) {
    return 'Bahasa ditetapkan kepada $language';
  }

  @override
  String get failedToSetLanguage => 'Gagal menetapkan bahasa';

  @override
  String appSettings(String appName) {
    return 'Tetapan $appName';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Putuskan sambungan dari $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Ini akan membuang pengesahan $appName anda. Anda perlu menyambung semula untuk menggunakannya lagi.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Disambungkan ke $appName';
  }

  @override
  String get account => 'Akaun';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Tugas anda akan disegerakkan ke akaun $appName anda';
  }

  @override
  String get defaultSpace => 'Ruang Lalai';

  @override
  String get selectSpaceInWorkspace => 'Pilih ruang dalam ruang kerja anda';

  @override
  String get noSpacesInWorkspace => 'Tiada ruang dijumpai dalam ruang kerja ini';

  @override
  String get defaultList => 'Senarai Lalai';

  @override
  String get tasksAddedToList => 'Tugasan akan ditambah ke senarai ini';

  @override
  String get noListsInSpace => 'Tiada senarai dijumpai dalam ruang ini';

  @override
  String failedToLoadRepos(String error) {
    return 'Gagal memuatkan repositori: $error';
  }

  @override
  String get defaultRepoSaved => 'Repositori lalai disimpan';

  @override
  String get failedToSaveDefaultRepo => 'Gagal menyimpan repositori lalai';

  @override
  String get defaultRepository => 'Repositori Lalai';

  @override
  String get selectDefaultRepoDesc =>
      'Pilih repositori lalai untuk mencipta isu. Anda masih boleh menyatakan repositori yang berbeza semasa mencipta isu.';

  @override
  String get noReposFound => 'Tiada repositori dijumpai';

  @override
  String get private => 'Peribadi';

  @override
  String updatedDate(String date) {
    return 'Dikemas kini $date';
  }

  @override
  String get yesterday => 'Semalam';

  @override
  String daysAgo(int count) {
    return '$count hari yang lalu';
  }

  @override
  String get oneWeekAgo => '1 minggu yang lalu';

  @override
  String weeksAgo(int count) {
    return '$count minggu yang lalu';
  }

  @override
  String get oneMonthAgo => '1 bulan yang lalu';

  @override
  String monthsAgo(int count) {
    return '$count bulan yang lalu';
  }

  @override
  String get issuesCreatedInRepo => 'Isu akan dicipta dalam repositori lalai anda';

  @override
  String get taskIntegrations => 'Integrasi Tugasan';

  @override
  String get configureSettings => 'Konfigurasikan Tetapan';

  @override
  String get completeAuthBrowser =>
      'Sila lengkapkan pengesahan dalam pelayar anda. Selepas selesai, kembali ke aplikasi.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Gagal memulakan pengesahan $appName';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Sambung ke $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Anda perlu memberi kebenaran kepada Omi untuk mencipta tugasan dalam akaun $appName anda. Ini akan membuka pelayar anda untuk pengesahan.';
  }

  @override
  String get continueButton => 'Teruskan';

  @override
  String appIntegration(String appName) {
    return 'Integrasi $appName';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName belum disokong lagi.';
  }

  @override
  String get gotIt => 'Faham';

  @override
  String get tasksExportedOneApp => 'Tugasan boleh dieksport ke satu aplikasi pada satu masa.';

  @override
  String get completeYourUpgrade => 'Lengkapkan Naik Taraf Anda';

  @override
  String get importConfiguration => 'Import Konfigurasi';

  @override
  String get exportConfiguration => 'Eksport konfigurasi';

  @override
  String get bringYourOwn => 'Bawa milik anda sendiri';

  @override
  String get payYourSttProvider => 'Percuma dalam Omi. Anda membayar penyedia transkripsi anda secara terus.';

  @override
  String get omiUnlimited => 'Omi Tanpa Had';

  @override
  String get hostRequired => 'Hos diperlukan';

  @override
  String get validPortRequired => 'Port yang sah diperlukan';

  @override
  String get validWebsocketUrlRequired => 'URL WebSocket yang sah diperlukan (wss://)';

  @override
  String get apiUrlRequired => 'URL API diperlukan';

  @override
  String get apiKeyRequired => 'Kunci API diperlukan';

  @override
  String get invalidJsonConfig => 'Konfigurasi JSON tidak sah';

  @override
  String errorSaving(String error) {
    return 'Ralat menyimpan: $error';
  }

  @override
  String get configCopiedToClipboard => 'Konfigurasi disalin ke papan keratan';

  @override
  String get pasteJsonConfig => 'Tampal konfigurasi JSON anda di bawah:';

  @override
  String get addApiKeyAfterImport => 'Anda perlu menambah kunci API anda sendiri selepas mengimport';

  @override
  String get paste => 'Tampal';

  @override
  String get import => 'Import';

  @override
  String get invalidProviderInConfig => 'Penyedia tidak sah dalam konfigurasi';

  @override
  String importedConfig(String providerName) {
    return 'Konfigurasi $providerName diimport';
  }

  @override
  String invalidJson(String error) {
    return 'JSON tidak sah: $error';
  }

  @override
  String get provider => 'Penyedia';

  @override
  String get live => 'Langsung';

  @override
  String get onDevice => 'Pada Peranti';

  @override
  String get apiUrl => 'URL API';

  @override
  String get enterSttHttpEndpoint => 'Masukkan titik akhir HTTP STT anda';

  @override
  String get websocketUrl => 'URL WebSocket';

  @override
  String get enterLiveSttWebsocket => 'Masukkan titik akhir WebSocket STT langsung anda';

  @override
  String get apiKey => 'Kunci API';

  @override
  String get enterApiKey => 'Masukkan kunci API anda';

  @override
  String get storedLocallyNeverShared =>
      'Kunci API disimpan pada telefon ini dan dihantar kepada penyedia perkhidmatan transkripsi anda.';

  @override
  String get host => 'Hos';

  @override
  String get port => 'Port';

  @override
  String get advanced => 'Lanjutan';

  @override
  String get configuration => 'Konfigurasi';

  @override
  String get requestConfiguration => 'Konfigurasi Permintaan';

  @override
  String get responseSchema => 'Skema Respons';

  @override
  String get modified => 'Diubah Suai';

  @override
  String get resetRequestConfig => 'Tetapkan semula konfigurasi permintaan ke lalai';

  @override
  String get logs => 'Log';

  @override
  String get logsCopied => 'Log disalin';

  @override
  String get noLogsYet => 'Belum ada log. Rakam sesuatu untuk melihat permintaan kepada penyedia transkripsi anda.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device merakam dalam format yang tidak dapat dibaca oleh penyedia ini ($reason), jadi transkripsi Omi akan digunakan.';
  }

  @override
  String get omiTranscription => 'Transkripsi Omi';

  @override
  String get instantSpeakerLabels => 'Label penutur segera';

  @override
  String get languageTranslation => 'Terjemahan 100+ bahasa';

  @override
  String get autoLanguageDetection => 'Pengesanan bahasa automatik';

  @override
  String get saveChanges => 'Simpan Perubahan';

  @override
  String get resetToDefault => 'Tetapkan semula ke lalai';

  @override
  String get viewTemplate => 'Lihat Templat';

  @override
  String get trySomethingLike => 'Cuba sesuatu seperti…';

  @override
  String get tryIt => 'Cuba';

  @override
  String get creatingPlan => 'Mencipta pelan';

  @override
  String get developingLogic => 'Membangunkan logik';

  @override
  String get designingApp => 'Mereka aplikasi';

  @override
  String get generatingIconStep => 'Menjana ikon';

  @override
  String get finalTouches => 'Sentuhan akhir';

  @override
  String get processing => 'Memproses';

  @override
  String get features => 'Ciri-ciri';

  @override
  String get creatingYourApp => 'Mencipta aplikasi anda…';

  @override
  String get generatingIcon => 'Menjana ikon…';

  @override
  String get whatShouldWeMake => 'Apa yang patut kita buat?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Penerangan';

  @override
  String get publicLabel => 'Awam';

  @override
  String get privateLabel => 'Peribadi';

  @override
  String get free => 'Percuma';

  @override
  String get perMonth => '/ Bulan';

  @override
  String get tailoredConversationSummaries => 'Ringkasan Perbualan Tersuai';

  @override
  String get customChatbotPersonality => 'Personaliti Chatbot Tersuai';

  @override
  String get makePublic => 'Jadikan Awam';

  @override
  String get anyoneCanDiscover => 'Sesiapa sahaja boleh menemui aplikasi anda';

  @override
  String get onlyYouCanUse => 'Hanya anda boleh menggunakan aplikasi ini';

  @override
  String get paidApp => 'Aplikasi berbayar';

  @override
  String get usersPayToUse => 'Pengguna membayar untuk menggunakan aplikasi anda';

  @override
  String get freeForEveryone => 'Percuma untuk semua';

  @override
  String get perMonthLabel => '/ bulan';

  @override
  String get creating => 'Mencipta…';

  @override
  String get createApp => 'Cipta Apl';

  @override
  String get searchingForDevices => 'Mencari peranti';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'peranti',
      one: 'peranti',
    );
    return '$count $_temp0 berdekatan';
  }

  @override
  String get pairingSuccessful => 'Anda telah disambungkan!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Ralat menyambung ke Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Jangan tunjukkan lagi';

  @override
  String get iUnderstand => 'Saya Faham';

  @override
  String get enableBluetooth => 'Dayakan Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi memerlukan Bluetooth untuk menyambung ke peranti boleh pakai anda. Sila dayakan Bluetooth dan cuba lagi.';

  @override
  String get contactSupport => 'Hubungi Sokongan?';

  @override
  String get connectLater => 'Sambung Kemudian';

  @override
  String get grantPermissions => 'Berikan kebenaran';

  @override
  String get backgroundActivity => 'Aktiviti latar belakang';

  @override
  String get backgroundActivityDesc =>
      'Omi boleh terus merakam apabila skrin anda dimatikan atau anda menggunakan aplikasi lain.';

  @override
  String get locationAccess => 'Akses lokasi';

  @override
  String get locationAccessDesc => 'Supaya Omi boleh mencatat tempat perbualan anda berlaku.';

  @override
  String get notifications => 'Pemberitahuan';

  @override
  String get notificationsDesc =>
      'Supaya Omi boleh menghantar ringkasan perbualan, peringatan tugas dan balasan daripada apl anda.';

  @override
  String get locationServiceDisabled => 'Perkhidmatan Lokasi Dilumpuhkan';

  @override
  String get locationServiceDisabledDesc =>
      'Perkhidmatan Lokasi dimatikan pada peranti ini. Hidupkannya dalam Tetapan.';

  @override
  String get backgroundLocationDenied => 'Akses Lokasi Latar Belakang Ditolak';

  @override
  String get backgroundLocationDeniedDesc =>
      'Sila pergi ke tetapan peranti dan tetapkan kebenaran lokasi kepada \"Sentiasa Benarkan\"';

  @override
  String get lovingOmi => 'Suka Omi?';

  @override
  String get maybeLater => 'Mungkin nanti';

  @override
  String get speechProfileIntro => 'Omi perlu mempelajari matlamat dan suara anda. Anda boleh mengubahnya kemudian.';

  @override
  String get getStarted => 'Mulakan';

  @override
  String get allDone => 'Semua selesai!';

  @override
  String get skipThisQuestion => 'Langkau soalan ini';

  @override
  String get skipForNow => 'Langkau buat masa ini';

  @override
  String get connectionError => 'Ralat Sambungan';

  @override
  String get connectionErrorDesc => 'Gagal menyambung ke pelayan. Sila semak sambungan internet anda dan cuba lagi.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Rakaman tidak sah dikesan';

  @override
  String get multipleSpeakersDesc =>
      'Nampaknya terdapat beberapa penutur dalam rakaman. Sila pastikan anda berada di lokasi yang senyap dan cuba lagi.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Tidak cukup pertuturan dikesan. Sila bercakap lebih banyak dan cuba lagi.';

  @override
  String get invalidRecordingDesc =>
      'Sila pastikan anda bercakap sekurang-kurangnya 5 saat dan tidak lebih daripada 90.';

  @override
  String get areYouThere => 'Adakah anda di sana?';

  @override
  String get noSpeechDesc =>
      'Kami tidak dapat mengesan sebarang pertuturan. Sila pastikan untuk bercakap sekurang-kurangnya 10 saat dan tidak lebih daripada 3 minit.';

  @override
  String get connectionLost => 'Sambungan Terputus';

  @override
  String get connectionLostDesc => 'Sambungan terganggu. Sila semak sambungan internet anda dan cuba lagi.';

  @override
  String get tryAgain => 'Cuba Lagi';

  @override
  String get connectOmiOmiGlass => 'Sambung Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Teruskan Tanpa Peranti';

  @override
  String get permissionsRequired => 'Kebenaran diperlukan';

  @override
  String get permissionsRequiredDesc =>
      'Aplikasi ini memerlukan kebenaran Bluetooth dan Lokasi untuk berfungsi dengan betul. Sila dayakannya dalam tetapan.';

  @override
  String get openSettings => 'Buka Tetapan';

  @override
  String get whatsYourName => 'Siapa nama anda?';

  @override
  String get speakTranscribeSummarize => 'Anda bercakap. Omi mencatat.';

  @override
  String get signInWithApple => 'Log masuk dengan Apple';

  @override
  String get signInWithGoogle => 'Log masuk dengan Google';

  @override
  String get byContinuingAgree => 'Dengan meneruskan, anda bersetuju dengan ';

  @override
  String get termsOfUse => 'Terma Penggunaan';

  @override
  String get omiYourAiCompanion => 'Omi – Sahabat AI Anda';

  @override
  String get captureEveryMoment => 'Omi merakam perbualan anda dan menulis\nringkasan dan tugasan untuk anda.';

  @override
  String get appleWatchSetup => 'Persediaan Apple Watch';

  @override
  String get permissionRequestedExclaim => 'Kembali ke Apple Watch anda';

  @override
  String get microphonePermission => 'Benarkan Omi mendengar anda';

  @override
  String get permissionGrantedNow => 'Buka Omi pada Apple Watch anda, kemudian ketuk Teruskan di sini.';

  @override
  String get needMicrophonePermission =>
      'Omi memerlukan akses mikrofon untuk merakam perbualan. Ketuk Teruskan, kemudian pilih sama ada untuk membenarkan akses pada iPhone anda. Jika Omi tertutup pada jam anda, buka semula.';

  @override
  String get grantPermissionButton => 'Teruskan';

  @override
  String get needHelp => 'Perlukan Bantuan?';

  @override
  String get troubleshootingSteps =>
      'Pasang dan buka Omi pada jam anda. Benarkan akses mikrofon jika anda mahu merakam. Jika apl tertutup, buka semula. Kemudian ketuk Teruskan pada iPhone anda.';

  @override
  String get recordingStartedSuccessfully => 'Rakaman bermula dengan jayanya!';

  @override
  String get permissionNotGrantedYet =>
      'Omi masih memerlukan akses mikrofon. Semak tetapan anda, kemudian buka semula Omi pada jam anda.';

  @override
  String get errorRequestingPermission => 'Kami tidak dapat meminta akses mikrofon. Cuba lagi.';

  @override
  String get errorStartingRecording => 'Kami tidak dapat menyemak sambungan Apple Watch anda. Cuba lagi.';

  @override
  String get selectPrimaryLanguage => 'Pilih bahasa utama anda';

  @override
  String get languageBenefits =>
      'Omi akan mencatat apa yang anda katakan dan mencipta ringkasan serta memori dalam bahasa ini.';

  @override
  String get whatsYourPrimaryLanguage => 'Apakah bahasa utama anda?';

  @override
  String get selectYourLanguage => 'Pilih bahasa anda';

  @override
  String get actionItemsTitle => 'Tugas';

  @override
  String get actionItemsDescription => 'Ketik untuk edit • Tekan lama untuk pilih • Leret untuk tindakan';

  @override
  String get tabToDo => 'Tugasan';

  @override
  String get tabDone => 'Selesai';

  @override
  String get tabOld => 'Lama';

  @override
  String get emptyTodoMessage => '🎉 Semua telah selesai!\nTiada tugas tertunda';

  @override
  String get emptyDoneMessage => 'Tiada item selesai lagi';

  @override
  String get emptyOldMessage => '✅ Tiada tugasan lama';

  @override
  String get noItems => 'Tiada item';

  @override
  String get actionItemMarkedIncomplete => 'Tugas ditandakan sebagai tidak lengkap';

  @override
  String get actionItemCompleted => 'Tugas selesai';

  @override
  String get deleteActionItemTitle => 'Padam tugas';

  @override
  String get deleteActionItemMessage => 'Padam tugas ini?';

  @override
  String get deleteSelectedItemsTitle => 'Padam Item Terpilih';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Padam $count tugas$s terpilih?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Tugas \"$description\" dipadam';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count tugas$s dipadam';
  }

  @override
  String get failedToDeleteItem => 'Gagal memadam tugas';

  @override
  String get failedToDeleteItems => 'Gagal memadam item';

  @override
  String get failedToDeleteSomeItems => 'Gagal memadam beberapa item';

  @override
  String get welcomeActionItemsTitle => 'Sedia untuk Tugas';

  @override
  String get welcomeActionItemsDescription =>
      'AI anda akan secara automatik mengekstrak tugas daripada perbualan anda. Ia akan muncul di sini apabila dicipta.';

  @override
  String get autoExtractionFeature => 'Diekstrak secara automatik daripada perbualan';

  @override
  String get editSwipeFeature => 'Ketik untuk edit, leret untuk lengkapkan atau padam';

  @override
  String itemsSelected(int count) {
    return '$count dipilih';
  }

  @override
  String get selectAll => 'Pilih semua';

  @override
  String get deleteSelected => 'Padam terpilih';

  @override
  String get searchMemories => 'Cari kenangan';

  @override
  String get memoryDeleted => 'Ingatan Dipadam';

  @override
  String get memoryHistoryPartial =>
      'Sebahagian sejarah ingatan tidak tersedia. Memaparkan sejarah yang telah diterima setakat ini.';

  @override
  String get memoryHistory => 'Sejarah';

  @override
  String get recordingWithYourPhone => 'Merakam dengan telefon anda';

  @override
  String get wrapUp => 'Selesaikan';

  @override
  String get recordingDiscarded => 'Rakaman dibuang';

  @override
  String get undo => 'Buat Asal';

  @override
  String get noMemoriesYet => 'Belum ada kenangan';

  @override
  String get noAutoMemories => 'Tiada ingatan auto-ekstrak lagi';

  @override
  String get noManualMemories => 'Tiada ingatan manual lagi';

  @override
  String get noMemoriesInCategories => 'Tiada ingatan dalam kategori ini';

  @override
  String get noMemoriesFound => 'Tiada kenangan ditemui';

  @override
  String get addFirstMemory => 'Tambah ingatan pertama anda';

  @override
  String get clearMemoryTitle => 'Kosongkan Ingatan Omi';

  @override
  String get clearMemoryMessage => 'Semua kenangan anda akan dipadam. Tindakan ini tidak boleh dibatalkan.';

  @override
  String get clearMemoryButton => 'Kosongkan Memori';

  @override
  String get memoryClearedSuccess => 'Ingatan Omi tentang anda telah dikosongkan';

  @override
  String get noMemoriesToDelete => 'Tiada memori untuk dipadam';

  @override
  String get createMemoryTooltip => 'Cipta ingatan baharu';

  @override
  String get createActionItemTooltip => 'Cipta tugas baharu';

  @override
  String get memoryManagement => 'Pengurusan Memori';

  @override
  String get filterMemories => 'Tapis Ingatan';

  @override
  String totalMemoriesCount(int count) {
    return 'Anda mempunyai $count jumlah ingatan';
  }

  @override
  String get publicMemories => 'Ingatan awam';

  @override
  String get privateMemories => 'Ingatan peribadi';

  @override
  String get makeAllPrivate => 'Jadikan Semua Ingatan Peribadi';

  @override
  String get makeAllPublic => 'Jadikan Semua Ingatan Awam';

  @override
  String get deleteAllMemories => 'Padam Semua Memori';

  @override
  String get allMemoriesPrivateResult => 'Semua ingatan kini peribadi';

  @override
  String get allMemoriesPublicResult => 'Semua ingatan kini awam';

  @override
  String get newMemory => '✨ Memori Baru';

  @override
  String get editMemory => '✏️ Edit Memori';

  @override
  String get pinAsBaseline => 'Sematkan sebagai asas';

  @override
  String get unpinAsBaseline => 'Nyahsemat daripada asas';

  @override
  String get baselineMemory => 'Memori asas';

  @override
  String get memoryContentHint => 'Saya lebih suka mesyuarat pada waktu pagi.';

  @override
  String get failedToSaveMemory => 'Gagal menyimpan. Sila semak sambungan anda.';

  @override
  String get saveMemory => 'Simpan Ingatan';

  @override
  String get retry => 'Cuba Lagi';

  @override
  String get createActionItem => 'Buat tugas';

  @override
  String get editActionItem => 'Edit tugas';

  @override
  String get actionItemDescriptionHint => 'Apa yang perlu dilakukan?';

  @override
  String get actionItemDescriptionEmpty => 'Penerangan tugas tidak boleh kosong.';

  @override
  String get actionItemUpdated => 'Tugas dikemas kini';

  @override
  String get failedToUpdateActionItem => 'Gagal mengemas kini tugas';

  @override
  String get actionItemCreated => 'Tugas dicipta';

  @override
  String get failedToCreateActionItem => 'Gagal membuat tugas';

  @override
  String get dueDate => 'Tarikh akhir';

  @override
  String get time => 'Masa';

  @override
  String get addDueDate => 'Tambah tarikh akhir';

  @override
  String get pressDoneToSave => 'Tekan selesai untuk simpan';

  @override
  String get pressDoneToCreate => 'Tekan selesai untuk cipta';

  @override
  String get filterAll => 'Semua';

  @override
  String get filterSystem => 'Tentang Anda';

  @override
  String get filterInteresting => 'Wawasan';

  @override
  String get filterManual => 'Manual';

  @override
  String get completed => 'Selesai';

  @override
  String get markComplete => 'Tandai selesai';

  @override
  String get actionItemDeleted => 'Tugas dipadam';

  @override
  String get failedToDeleteActionItem => 'Gagal memadam tugas';

  @override
  String get deleteActionItemConfirmTitle => 'Padam Tugas';

  @override
  String get deleteActionItemConfirmMessage => 'Padam tugas ini?';

  @override
  String get appLanguage => 'Bahasa Aplikasi';

  @override
  String get appInterfaceSectionTitle => 'Antara muka aplikasi';

  @override
  String get speechTranscriptionSectionTitle => 'Pertuturan & transkripsi';

  @override
  String get languageSettingsHelperText =>
      'Bahasa Aplikasi menukar menu dan butang. Bahasa Utama mempengaruhi cara rakaman anda ditranskripsi.';

  @override
  String get translationNotice => 'Notis Terjemahan';

  @override
  String get translationNoticeMessage =>
      'Omi menterjemah perbualan ke bahasa utama anda. Kemas kini pada bila-bila masa di Tetapan → Profil.';

  @override
  String get pleaseCheckInternetConnection => 'Sila semak sambungan internet anda dan cuba lagi';

  @override
  String get pleaseSelectReason => 'Sila pilih sebab';

  @override
  String get tellUsMoreWhatWentWrong => 'Beritahu kami lebih lanjut tentang apa yang salah…';

  @override
  String get selectText => 'Pilih Teks';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Maksimum $count matlamat dibenarkan';
  }

  @override
  String get conversationCannotBeMerged => 'Perbualan ini tidak boleh digabungkan (dikunci atau sudah digabungkan)';

  @override
  String get pleaseEnterFolderName => 'Sila masukkan nama folder';

  @override
  String get failedToCreateFolder => 'Gagal mencipta folder';

  @override
  String get failedToUpdateFolder => 'Gagal mengemas kini folder';

  @override
  String get folderName => 'Nama folder';

  @override
  String get descriptionOptional => 'Penerangan (pilihan)';

  @override
  String get failedToDeleteFolder => 'Gagal memadam folder';

  @override
  String get editFolder => 'Edit folder';

  @override
  String get deleteFolder => 'Padam folder';

  @override
  String get transcriptCopiedToClipboard => 'Transkrip disalin ke papan keratan';

  @override
  String get summaryCopiedToClipboard => 'Ringkasan disalin ke papan keratan';

  @override
  String get conversationUrlCouldNotBeShared => 'URL perbualan tidak dapat dikongsi.';

  @override
  String get urlCopiedToClipboard => 'URL disalin ke papan keratan';

  @override
  String get exportTranscript => 'Eksport transkrip';

  @override
  String get exportSummary => 'Eksport ringkasan';

  @override
  String get exportButton => 'Eksport';

  @override
  String get actionItemsCopiedToClipboard => 'Tugas disalin ke papan keratan';

  @override
  String get summarize => 'Ringkaskan';

  @override
  String get generateSummary => 'Jana Ringkasan';

  @override
  String get conversationNotFoundOrDeleted => 'Perbualan tidak ditemui atau telah dipadam';

  @override
  String get deleteMemory => 'Padam Memori';

  @override
  String get thisActionCannotBeUndone => 'Tindakan ini tidak boleh dibatalkan.';

  @override
  String memoriesCount(int count) {
    return '$count kenangan';
  }

  @override
  String get noMemoriesInCategory => 'Tiada kenangan dalam kategori ini lagi';

  @override
  String get addYourFirstMemory => 'Tambah kenangan pertama anda';

  @override
  String get firmwareDisconnectUsb => 'Putuskan USB';

  @override
  String get firmwareUsbWarning => 'Sambungan USB semasa kemas kini boleh merosakkan peranti anda.';

  @override
  String get firmwareBatteryRequirement => 'Bateri melebihi 30%';

  @override
  String get firmwareEnsureBattery => 'Pastikan peranti anda mempunyai 30% bateri.';

  @override
  String get firmwareStableConnection => 'Sambungan stabil';

  @override
  String get firmwareConnectWifi => 'Sambung ke WiFi atau data selular.';

  @override
  String failedToStartUpdate(String error) {
    return 'Gagal memulakan kemas kini: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Sebelum kemas kini, pastikan:';

  @override
  String get confirmed => 'Disahkan!';

  @override
  String get release => 'Lepaskan';

  @override
  String get slideToUpdate => 'Luncurkan untuk kemas kini';

  @override
  String copiedToClipboard(String title) {
    return '$title disalin ke papan keratan';
  }

  @override
  String get batteryLevel => 'Tahap Bateri';

  @override
  String get charging => 'Mengecas';

  @override
  String get productUpdate => 'Kemas Kini Produk';

  @override
  String get offline => 'Luar Talian';

  @override
  String get available => 'Tersedia';

  @override
  String get unpairDeviceDialogTitle => 'Nyahpasangkan Peranti';

  @override
  String get unpairDeviceDialogMessage =>
      'Ini akan menyahpasangkan peranti supaya ia boleh disambungkan ke telefon lain. Anda perlu pergi ke Tetapan > Bluetooth dan melupakan peranti untuk melengkapkan prosesnya.';

  @override
  String get unpair => 'Nyahpasangkan';

  @override
  String get unpairAndForgetDevice => 'Nyahpasangkan dan Lupakan Peranti';

  @override
  String get unknownDevice => 'Tidak Diketahui';

  @override
  String get unknown => 'Tidak Dikenali';

  @override
  String get productName => 'Nama Produk';

  @override
  String get serialNumber => 'Nombor Siri';

  @override
  String get connected => 'Disambungkan';

  @override
  String get privacyPolicyTitle => 'Dasar Privasi';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label disalin';
  }

  @override
  String get noApiKeysYet => 'Belum ada kunci API. Cipta satu untuk mengintegrasikan dengan aplikasi anda.';

  @override
  String get createKeyToGetStarted => 'Cipta kunci untuk bermula';

  @override
  String get setWhenConversationsAutoEnd => 'Tempoh Omi menunggu dalam senyap sebelum menamatkan perbualan';

  @override
  String get importDataFromOtherSources => 'Import data daripada sumber lain';

  @override
  String get debugAndDiagnostics => 'Nyahpepijat & Diagnostik';

  @override
  String get autoDeletesAfter3Days => 'Padam automatik selepas 3 hari';

  @override
  String get helpsDiagnoseIssues => 'Membantu mendiagnosis isu';

  @override
  String get exportStartedMessage => 'Eksport dimulakan. Ini mungkin mengambil masa beberapa saat…';

  @override
  String get exportConversationsToJson => 'Eksport perbualan ke fail JSON';

  @override
  String get knowledgeGraphDeletedSuccess => 'Graf pengetahuan berjaya dipadam';

  @override
  String failedToDeleteGraph(String error) {
    return 'Gagal memadam graf: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Sambungkan pembantu AI ke data anda';

  @override
  String get realTimeTranscript => 'Transkrip Masa Nyata';

  @override
  String get experimental => 'Eksperimental';

  @override
  String get transcriptionDiagnostics => 'Diagnostik Transkripsi';

  @override
  String get detailedDiagnosticMessages => 'Mesej diagnostik terperinci';

  @override
  String get followUpQuestions => 'Soalan Susulan';

  @override
  String get suggestQuestionsAfterConversations => 'Cadangkan soalan selepas perbualan';

  @override
  String get goalTracker => 'Penjejak Matlamat';

  @override
  String get trackPersonalGoalsOnHomepage => 'Jejaki matlamat peribadi anda di laman utama';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Penerangan tugas tidak boleh kosong';

  @override
  String get saved => 'Disimpan';

  @override
  String get overdue => 'Lewat';

  @override
  String get failedToUpdateDueDate => 'Gagal mengemas kini tarikh akhir';

  @override
  String get markIncomplete => 'Tandai belum selesai';

  @override
  String get editDueDate => 'Edit tarikh akhir';

  @override
  String get setDueDate => 'Tetapkan tarikh akhir';

  @override
  String get clearDueDate => 'Kosongkan tarikh akhir';

  @override
  String get failedToClearDueDate => 'Gagal mengosongkan tarikh akhir';

  @override
  String get mondayAbbr => 'Isn';

  @override
  String get tuesdayAbbr => 'Sel';

  @override
  String get wednesdayAbbr => 'Rab';

  @override
  String get thursdayAbbr => 'Kha';

  @override
  String get fridayAbbr => 'Jum';

  @override
  String get saturdayAbbr => 'Sab';

  @override
  String get sundayAbbr => 'Ahd';

  @override
  String get howDoesItWork => 'Bagaimana ia berfungsi?';

  @override
  String get sdCardSyncDescription => 'Penyegerakan Kad SD akan mengimport kenangan anda dari Kad SD ke aplikasi';

  @override
  String get checksForAudioFiles => 'Memeriksa fail audio pada Kad SD';

  @override
  String get omiSyncsAudioFiles => 'Omi kemudian menyegerakkan fail audio dengan pelayan';

  @override
  String get serverProcessesAudio => 'Pelayan memproses fail audio dan mencipta kenangan';

  @override
  String get youreAllSet => 'Anda sudah bersedia!';

  @override
  String get startUsingOmi => 'Mula Menggunakan Omi';

  @override
  String get back => 'Kembali';

  @override
  String get keyboardShortcuts => 'Pintasan Papan Kekunci';

  @override
  String get toggleControlBar => 'Togol Bar Kawalan';

  @override
  String get pressKeys => 'Tekan kekunci…';

  @override
  String get cmdRequired => '⌘ diperlukan';

  @override
  String get invalidKey => 'Kekunci tidak sah';

  @override
  String get space => 'Ruang';

  @override
  String get search => 'Cari';

  @override
  String get searchPlaceholder => 'Cari';

  @override
  String get untitledConversation => 'Perbualan Tanpa Tajuk';

  @override
  String countRemaining(String count) {
    return '$count baki';
  }

  @override
  String get addGoal => 'Tambah Matlamat';

  @override
  String get editGoal => 'Edit Matlamat';

  @override
  String get icon => 'Ikon';

  @override
  String get goalTitle => 'Tajuk matlamat';

  @override
  String get current => 'Semasa';

  @override
  String get target => 'Sasaran';

  @override
  String get saveGoal => 'Simpan';

  @override
  String get goals => 'Matlamat';

  @override
  String get tapToAddGoal => 'Ketik untuk menambah matlamat';

  @override
  String welcomeBack(String name) {
    return 'Selamat kembali, $name';
  }

  @override
  String get yourConversations => 'Perbualan Anda';

  @override
  String get reviewAndManageConversations => 'Semak dan urus perbualan yang dirakam';

  @override
  String get useMobileAppToCapture => 'Gunakan aplikasi mudah alih anda untuk merakam audio';

  @override
  String get showAll => 'Tunjukkan semua →';

  @override
  String get noTasksForToday =>
      'Tiada tugasan untuk hari ini.\nTanya Omi untuk lebih banyak tugasan atau cipta secara manual.';

  @override
  String get dailyScore => 'SKOR HARIAN';

  @override
  String get searchResults => 'Hasil carian';

  @override
  String get actionItems => 'Tugas';

  @override
  String get tasksToday => 'Hari ini';

  @override
  String get tasksTomorrow => 'Esok';

  @override
  String get tasksNoDeadline => 'Tiada tarikh akhir';

  @override
  String get tasksLater => 'Kemudian';

  @override
  String get loadingTasks => 'Memuatkan tugas…';

  @override
  String get tasks => 'Tugas';

  @override
  String get swipeTasksToIndent => 'Leret tugas untuk indent, seret antara kategori';

  @override
  String get create => 'Cipta';

  @override
  String get noTasksYet => 'Belum ada tugas';

  @override
  String get tasksFromConversationsWillAppear =>
      'Tugas daripada perbualan anda akan muncul di sini.\nKlik Cipta untuk menambah satu secara manual.';

  @override
  String get monthJan => 'Jan';

  @override
  String get monthFeb => 'Feb';

  @override
  String get monthMar => 'Mac';

  @override
  String get monthApr => 'Apr';

  @override
  String get monthMay => 'Mei';

  @override
  String get monthJun => 'Jun';

  @override
  String get monthJul => 'Jul';

  @override
  String get monthAug => 'Ogos';

  @override
  String get monthSep => 'Sept';

  @override
  String get monthOct => 'Okt';

  @override
  String get monthNov => 'Nov';

  @override
  String get monthDec => 'Dis';

  @override
  String get timePM => 'PTG';

  @override
  String get timeAM => 'PG';

  @override
  String get actionItemUpdatedSuccessfully => 'Tugas berjaya dikemas kini';

  @override
  String get actionItemCreatedSuccessfully => 'Tugas berjaya dibuat';

  @override
  String get actionItemDeletedSuccessfully => 'Tugas berjaya dipadamkan';

  @override
  String get deleteActionItem => 'Padam tugas';

  @override
  String get deleteActionItemConfirmation => 'Padam tugas ini? Tindakan ini tidak boleh dibatalkan.';

  @override
  String get enterActionItemDescription => 'Masukkan penerangan tugas';

  @override
  String get markAsCompleted => 'Tandakan sebagai selesai';

  @override
  String get setDueDateAndTime => 'Tetapkan tarikh dan masa akhir';

  @override
  String get reloadingApps => 'Memuatkan semula apl…';

  @override
  String get loadingApps => 'Memuatkan apl…';

  @override
  String get browseInstallCreateApps => 'Layari, pasang dan cipta apl';

  @override
  String get all => 'Semua';

  @override
  String get open => 'Buka';

  @override
  String get install => 'Pasang';

  @override
  String get noAppsAvailable => 'Tiada apl tersedia';

  @override
  String get unableToLoadApps => 'Tidak dapat memuatkan apl';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Cuba laraskan istilah carian atau penapis anda';

  @override
  String get checkBackLaterForNewApps => 'Semak kemudian untuk apl baharu';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Sila semak sambungan internet anda dan cuba lagi';

  @override
  String get createNewApp => 'Cipta Aplikasi Baharu';

  @override
  String get buildSubmitCustomOmiApp => 'Bina dan hantar aplikasi Omi tersuai anda';

  @override
  String get submittingYourApp => 'Menghantar aplikasi anda…';

  @override
  String get preparingFormForYou => 'Menyediakan borang untuk anda…';

  @override
  String get appDetails => 'Butiran Aplikasi';

  @override
  String get paymentDetails => 'Butiran Pembayaran';

  @override
  String get previewAndScreenshots => 'Pratonton dan Tangkapan Skrin';

  @override
  String get appCapabilities => 'Keupayaan Aplikasi';

  @override
  String get aiPrompts => 'Gesaan AI';

  @override
  String get chatPrompt => 'Gesaan Sembang';

  @override
  String get chatPromptPlaceholder =>
      'Anda adalah aplikasi yang hebat, tugas anda adalah untuk menjawab pertanyaan pengguna dan membuat mereka berasa baik…';

  @override
  String get conversationPrompt => 'Gesaan Perbualan';

  @override
  String get conversationPromptPlaceholder =>
      'Anda adalah aplikasi yang hebat, anda akan diberikan transkrip dan ringkasan perbualan…';

  @override
  String get notificationScopes => 'Skop Pemberitahuan';

  @override
  String get appPrivacyAndTerms => 'Privasi & Terma Aplikasi';

  @override
  String get makeMyAppPublic => 'Jadikan aplikasi saya awam';

  @override
  String get submitAppTermsAgreement =>
      'Dengan menghantar aplikasi ini, saya bersetuju dengan Terma Perkhidmatan dan Dasar Privasi Omi AI';

  @override
  String get submitApp => 'Hantar Aplikasi';

  @override
  String get needHelpGettingStarted => 'Perlukan bantuan untuk bermula?';

  @override
  String get clickHereForAppBuildingGuides => 'Klik di sini untuk panduan pembinaan aplikasi dan dokumentasi';

  @override
  String get submitAppQuestion => 'Hantar Aplikasi?';

  @override
  String get submitAppPublicDescription =>
      'Aplikasi anda akan disemak dan dijadikan awam. Anda boleh mula menggunakannya dengan serta-merta, walaupun semasa semakan!';

  @override
  String get submitAppPrivateDescription =>
      'Aplikasi anda akan disemak dan disediakan untuk anda secara peribadi. Anda boleh mula menggunakannya dengan serta-merta, walaupun semasa semakan!';

  @override
  String get startEarning => 'Mula Memperoleh! 💰';

  @override
  String get connectStripeOrPayPal => 'Sambungkan Stripe atau PayPal untuk menerima pembayaran untuk aplikasi anda.';

  @override
  String get connectNow => 'Sambung Sekarang';

  @override
  String get installsCount => 'Pemasangan';

  @override
  String get uninstallApp => 'Nyahpasang Apl';

  @override
  String get subscribe => 'Langgan';

  @override
  String get dataAccessNotice => 'Notis Akses Data';

  @override
  String get dataAccessWarning =>
      'Apl ini akan mengakses data anda. Omi AI tidak bertanggungjawab terhadap bagaimana data anda digunakan, diubah suai, atau dipadamkan oleh apl ini';

  @override
  String get installApp => 'Pasang Apl';

  @override
  String get betaTesterNotice =>
      'Anda adalah penguji beta untuk apl ini. Ia belum lagi awam. Ia akan menjadi awam setelah diluluskan.';

  @override
  String get appUnderReviewOwner =>
      'Apl anda sedang dalam semakan dan hanya kelihatan kepada anda. Ia akan menjadi awam setelah diluluskan.';

  @override
  String get appRejectedNotice =>
      'Apl anda telah ditolak. Sila kemas kini butiran apl dan hantar semula untuk semakan.';

  @override
  String get setupSteps => 'Langkah Persediaan';

  @override
  String get setupInstructions => 'Arahan Persediaan';

  @override
  String get integrationInstructions => 'Arahan Integrasi';

  @override
  String get preview => 'Pratonton';

  @override
  String get aboutTheApp => 'Tentang Aplikasi';

  @override
  String get chatPersonality => 'Personaliti Sembang';

  @override
  String get ratingsAndReviews => 'Penilaian & Ulasan';

  @override
  String get noRatings => 'tiada penilaian';

  @override
  String ratingsCount(String count) {
    return '$count+ penilaian';
  }

  @override
  String get errorActivatingApp => 'Ralat mengaktifkan apl';

  @override
  String get integrationSetupRequired => 'Jika ini adalah apl integrasi, pastikan persediaan telah selesai.';

  @override
  String get installed => 'Dipasang';

  @override
  String get appIdLabel => 'ID Aplikasi';

  @override
  String get appNameLabel => 'Nama Aplikasi';

  @override
  String get appNamePlaceholder => 'Aplikasi Hebat Saya';

  @override
  String get pleaseEnterAppName => 'Sila masukkan nama aplikasi';

  @override
  String get categoryLabel => 'Kategori';

  @override
  String get selectCategory => 'Pilih Kategori';

  @override
  String get descriptionLabel => 'Keterangan';

  @override
  String get appDescriptionPlaceholder =>
      'Aplikasi Hebat Saya adalah aplikasi yang hebat yang melakukan perkara yang menakjubkan. Ia adalah aplikasi terbaik!';

  @override
  String get pleaseProvideValidDescription => 'Sila berikan keterangan yang sah';

  @override
  String get appPricingLabel => 'Harga Aplikasi';

  @override
  String get noneSelected => 'Tiada Yang Dipilih';

  @override
  String get appIdCopiedToClipboard => 'ID Aplikasi disalin ke papan klip';

  @override
  String get appCategoryModalTitle => 'Kategori Aplikasi';

  @override
  String get pricingFree => 'Percuma';

  @override
  String get pricingPaid => 'Berbayar';

  @override
  String get loadingCapabilities => 'Memuatkan keupayaan…';

  @override
  String get filterInstalled => 'Dipasang';

  @override
  String get filterMyApps => 'Aplikasi Saya';

  @override
  String get clearSelection => 'Kosongkan pilihan';

  @override
  String get filterCategory => 'Kategori';

  @override
  String get rating4PlusStars => '4+ Bintang';

  @override
  String get rating3PlusStars => '3+ Bintang';

  @override
  String get rating2PlusStars => '2+ Bintang';

  @override
  String get rating1PlusStars => '1+ Bintang';

  @override
  String get filterRating => 'Penilaian';

  @override
  String get filterCapabilities => 'Keupayaan';

  @override
  String get noNotificationScopesAvailable => 'Tiada skop pemberitahuan tersedia';

  @override
  String get popularApps => 'Aplikasi Popular';

  @override
  String get pleaseProvidePrompt => 'Sila berikan prompt';

  @override
  String chatWithAppName(String appName) {
    return 'Sembang dengan $appName';
  }

  @override
  String get defaultAiAssistant => 'Pembantu AI Lalai';

  @override
  String get readyToChat => '✨ Bersedia untuk sembang!';

  @override
  String get connectionNeeded => '🌐 Sambungan diperlukan';

  @override
  String get checkInternetConnection => 'Sila periksa sambungan internet anda';

  @override
  String get wasThisHelpful => 'Adakah ini membantu?';

  @override
  String get thankYouForFeedback => 'Terima kasih atas maklum balas anda!';

  @override
  String get maxFilesUploadError => 'Anda hanya boleh memuat naik 4 fail pada satu masa';

  @override
  String get attachedFiles => '📎 Fail Dilampirkan';

  @override
  String get takePhoto => 'Ambil Gambar';

  @override
  String get captureWithCamera => 'Tangkap dengan kamera';

  @override
  String get selectImages => 'Pilih Imej';

  @override
  String get chooseFromGallery => 'Pilih dari galeri';

  @override
  String get selectFile => 'Pilih Fail';

  @override
  String get chooseAnyFileType => 'Pilih sebarang jenis fail';

  @override
  String get cannotReportOwnMessages => 'Anda tidak boleh melaporkan mesej anda sendiri';

  @override
  String get messageReportedSuccessfully => '✅ Mesej berjaya dilaporkan';

  @override
  String get confirmReportMessage => 'Laporkan mesej ini?';

  @override
  String get selectChatAssistant => 'Pilih Pembantu Sembang';

  @override
  String get enableMoreApps => 'Dayakan Lebih Banyak Aplikasi';

  @override
  String get chatCleared => 'Sembang dibersihkan';

  @override
  String get clearChatTitle => 'Kosongkan Sembang?';

  @override
  String get confirmClearChat => 'Kosongkan sembang ini? Tindakan ini tidak boleh dibatalkan.';

  @override
  String get copy => 'Salin';

  @override
  String get share => 'Kongsi';

  @override
  String get report => 'Laporkan';

  @override
  String get microphonePermissionRequired => 'Kebenaran mikrofon diperlukan untuk rakaman suara.';

  @override
  String get microphonePermissionDenied =>
      'Kebenaran mikrofon ditolak. Sila berikan kebenaran dalam Keutamaan Sistem > Privasi & Keselamatan > Mikrofon.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Gagal menyemak kebenaran mikrofon: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Gagal menyalin audio';

  @override
  String get transcribing => 'Menyalin…';

  @override
  String get discardedConversation => 'Perbualan dibuang';

  @override
  String get at => 'pada';

  @override
  String get from => 'dari';

  @override
  String get copied => 'Disalin';

  @override
  String get copyLink => 'Salin pautan';

  @override
  String get hideTranscript => 'Sembunyikan Transkrip';

  @override
  String get viewTranscript => 'Lihat Transkrip';

  @override
  String get conversationDetails => 'Butiran Perbualan';

  @override
  String get transcript => 'Transkrip';

  @override
  String segmentsCount(int count) {
    return '$count segmen';
  }

  @override
  String get noTranscriptAvailable => 'Tiada Transkrip Tersedia';

  @override
  String get noTranscriptMessage => 'Perbualan ini tidak mempunyai transkrip.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'URL perbualan tidak dapat dijana.';

  @override
  String get failedToGenerateConversationLink => 'Gagal menjana pautan perbualan';

  @override
  String get failedToGenerateShareLink => 'Gagal menjana pautan perkongsian';

  @override
  String get reloadingConversations => 'Memuatkan semula perbualan…';

  @override
  String get user => 'Pengguna';

  @override
  String get starred => 'Berbintang';

  @override
  String get date => 'Tarikh';

  @override
  String get noResultsFound => 'Tiada hasil ditemui';

  @override
  String get tryAdjustingSearchTerms => 'Cuba laraskan istilah carian anda';

  @override
  String get starConversationsToFindQuickly => 'Beri bintang pada perbualan untuk mencarinya dengan cepat di sini';

  @override
  String noConversationsOnDate(String date) {
    return 'Tiada perbualan pada $date';
  }

  @override
  String get trySelectingDifferentDate => 'Cuba pilih tarikh yang berbeza';

  @override
  String get conversations => 'Perbualan';

  @override
  String get chat => 'Sembang';

  @override
  String get actions => 'Tindakan';

  @override
  String get syncAvailable => 'Penyegerakan Tersedia';

  @override
  String get referAFriend => 'Rujuk Rakan';

  @override
  String get help => 'Bantuan';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Naik taraf ke Omi Pro';

  @override
  String get getOmiDevice => 'Dapatkan Peranti Omi';

  @override
  String get loadingMemories => 'Memuatkan kenangan…';

  @override
  String get allMemories => 'Semua kenangan';

  @override
  String get aboutYou => 'Tentang anda';

  @override
  String get manual => 'Manual';

  @override
  String get loadingYourMemories => 'Memuatkan kenangan anda…';

  @override
  String get createYourFirstMemory => 'Cipta kenangan pertama anda untuk bermula';

  @override
  String get tryAdjustingFilter => 'Cuba laraskan carian atau penapis anda';

  @override
  String get whatWouldYouLikeToRemember => 'Apa yang anda ingin ingat?';

  @override
  String get category => 'Kategori';

  @override
  String get public => 'Awam';

  @override
  String get transcriptEditLimitReached => 'Transkrip ini telah mencapai had suntingan. Perubahan anda tidak disimpan.';

  @override
  String get failedToSaveCheckConnection => 'Gagal menyimpan. Sila periksa sambungan anda.';

  @override
  String get createMemory => 'Cipta Memori';

  @override
  String get deleteMemoryConfirmation => 'Padam kenangan ini? Tindakan ini tidak boleh dibatalkan.';

  @override
  String get makePrivate => 'Jadikan Peribadi';

  @override
  String get total => 'Jumlah';

  @override
  String get makeAllMemoriesPrivate => 'Jadikan Semua Memori Peribadi';

  @override
  String get makeAllMemoriesPublic => 'Jadikan Semua Memori Awam';

  @override
  String get permanentlyRemoveAllMemories => 'Buang semua memori dari Omi secara kekal';

  @override
  String get allMemoriesAreNowPrivate => 'Semua memori kini peribadi';

  @override
  String get allMemoriesAreNowPublic => 'Semua memori kini awam';

  @override
  String get clearOmisMemory => 'Kosongkan Memori Omi';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Kesemua $count kenangan akan dipadam. Tindakan ini tidak boleh dibatalkan.';
  }

  @override
  String get omisMemoryCleared => 'Memori Omi tentang anda telah dikosongkan';

  @override
  String get welcomeToOmi => 'Selamat datang ke Omi';

  @override
  String get continueWithApple => 'Teruskan dengan Apple';

  @override
  String get continueWithGoogle => 'Teruskan dengan Google';

  @override
  String get byContinuingYouAgree => 'Dengan meneruskan, anda bersetuju dengan ';

  @override
  String get termsOfService => 'Terma Perkhidmatan';

  @override
  String get and => ' dan ';

  @override
  String get dataAndPrivacy => 'Data & Privasi';

  @override
  String get secureAuthViaAppleId => 'Pengesahan selamat melalui Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Pengesahan selamat melalui Akaun Google';

  @override
  String get whatWeCollect => 'Apa yang kami kumpulkan';

  @override
  String get dataCollectionMessage =>
      'Dengan meneruskan, perbualan, rakaman dan maklumat peribadi anda akan disimpan dengan selamat di pelayan kami untuk memberikan wawasan dikuasakan AI dan membolehkan semua ciri aplikasi.';

  @override
  String get dataProtection => 'Perlindungan Data';

  @override
  String get yourDataIsProtected => 'Data anda dilindungi dan dikawal oleh ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Sila pilih bahasa utama anda';

  @override
  String get chooseYourLanguage => 'Pilih bahasa anda';

  @override
  String get searchLanguages => 'Cari bahasa';

  @override
  String get selectALanguage => 'Pilih bahasa';

  @override
  String get tryDifferentSearchTerm => 'Cuba istilah carian yang berbeza';

  @override
  String get pleaseEnterYourName => 'Sila masukkan nama anda';

  @override
  String get nameMustBeAtLeast2Characters => 'Nama mesti sekurang-kurangnya 2 aksara';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Beritahu kami bagaimana anda ingin dipanggil. Ini membantu memperibadikan pengalaman Omi anda.';

  @override
  String charactersCount(int count) {
    return '$count aksara';
  }

  @override
  String get microphoneAccess => 'Akses Mikrofon';

  @override
  String get recordAudioConversations => 'Rakam perbualan audio';

  @override
  String get screenRecording => 'Rakaman Skrin';

  @override
  String get captureSystemAudioFromMeetings => 'Tangkap audio sistem dari mesyuarat';

  @override
  String get screenRecordingDescription =>
      'Omi memerlukan kebenaran rakaman skrin untuk menangkap audio sistem dari mesyuarat berasaskan pelayar anda.';

  @override
  String get accessibility => 'Kebolehcapaian';

  @override
  String get detectBrowserBasedMeetings => 'Kesan mesyuarat berasaskan pelayar';

  @override
  String get accessibilityDescription =>
      'Omi memerlukan kebenaran kebolehcapaian untuk mengesan apabila anda menyertai mesyuarat Zoom, Meet, atau Teams dalam pelayar anda.';

  @override
  String get pleaseWait => 'Sila tunggu…';

  @override
  String get joinTheCommunity => 'Sertai komuniti!';

  @override
  String get loadingProfile => 'Memuatkan profil…';

  @override
  String get profileSettings => 'Tetapan Profil';

  @override
  String get noEmailSet => 'Tiada e-mel ditetapkan';

  @override
  String get userIdCopiedToClipboard => 'ID pengguna disalin';

  @override
  String get yourInformation => 'Maklumat Anda';

  @override
  String get setYourName => 'Tetapkan Nama Anda';

  @override
  String get changeYourName => 'Tukar Nama Anda';

  @override
  String get voiceAndPeople => 'Suara & Orang';

  @override
  String get teachOmiYourVoice => 'Ajar Omi suara anda';

  @override
  String get tellOmiWhoSaidIt => 'Beritahu Omi siapa yang mengatakannya 🗣️';

  @override
  String get payment => 'Pembayaran';

  @override
  String get addOrChangeYourPaymentMethod => 'Tambah atau tukar kaedah pembayaran';

  @override
  String get preferences => 'Keutamaan';

  @override
  String get helpImproveOmiBySharing => 'Bantu tingkatkan Omi dengan berkongsi data analitik tanpa nama';

  @override
  String get deleteAccount => 'Padam Akaun';

  @override
  String get deleteYourAccountAndAllData => 'Padam akaun dan semua data anda';

  @override
  String get clearLogs => 'Kosongkan log';

  @override
  String get debugLogsCleared => 'Log nyahpepijat dikosongkan';

  @override
  String get exportConversations => 'Eksport Perbualan';

  @override
  String get exportAllConversationsToJson => 'Eksport semua perbualan anda ke fail JSON.';

  @override
  String get conversationsExportStarted =>
      'Eksport Perbualan Dimulakan. Ini mungkin mengambil masa beberapa saat, sila tunggu.';

  @override
  String get mcpDescription =>
      'Untuk menyambungkan Omi dengan aplikasi lain untuk membaca, mencari, dan mengurus kenangan dan perbualan anda. Cipta kunci untuk bermula.';

  @override
  String get apiKeys => 'Kunci API';

  @override
  String errorLabel(String error) {
    return 'Ralat: $error';
  }

  @override
  String get noApiKeysFound => 'Tiada kunci API dijumpai. Cipta satu untuk bermula.';

  @override
  String get advancedSettings => 'Tetapan Lanjutan';

  @override
  String get triggersWhenNewConversationCreated => 'Dicetuskan apabila perbualan baharu dicipta.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Dicetuskan apabila transkrip baharu diterima.';

  @override
  String get realtimeAudioBytes => 'Bait Audio Masa Nyata';

  @override
  String get triggersWhenAudioBytesReceived => 'Dicetuskan apabila bait audio diterima.';

  @override
  String get everyXSeconds => 'Setiap x saat';

  @override
  String get triggersWhenDaySummaryGenerated => 'Dicetuskan apabila ringkasan hari dijana.';

  @override
  String get tryLatestExperimentalFeatures => 'Cuba ciri eksperimental terkini daripada Pasukan Omi.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Status diagnostik perkhidmatan transkripsi';

  @override
  String get enableDetailedDiagnosticMessages =>
      'Dayakan mesej diagnostik terperinci daripada perkhidmatan transkripsi';

  @override
  String get autoCreateAndTagNewSpeakers => 'Cipta dan tag penceramah baharu secara automatik';

  @override
  String get automaticallyCreateNewPerson =>
      'Cipta orang baharu secara automatik apabila nama dikesan dalam transkrip.';

  @override
  String get pilotFeatures => 'Ciri Perintis';

  @override
  String get pilotFeaturesDescription => 'Ciri ini adalah ujian dan tiada jaminan sokongan.';

  @override
  String get suggestFollowUpQuestion => 'Cadangkan soalan susulan';

  @override
  String get saveSettings => 'Simpan Tetapan';

  @override
  String get syncingDeveloperSettings => 'Menyegerakkan Tetapan Pembangun…';

  @override
  String get summary => 'Ringkasan';

  @override
  String get auto => 'Auto';

  @override
  String get noSummaryForApp => 'Tiada ringkasan untuk aplikasi ini. Cuba aplikasi lain untuk hasil yang lebih baik.';

  @override
  String get tryAnotherApp => 'Cuba Aplikasi Lain';

  @override
  String generatedBy(String appName) {
    return 'Dijana oleh $appName';
  }

  @override
  String get overview => 'Gambaran Keseluruhan';

  @override
  String get otherAppResults => 'Hasil Aplikasi Lain';

  @override
  String get unknownApp => 'Aplikasi tidak diketahui';

  @override
  String get noSummaryAvailable => 'Tiada Ringkasan Tersedia';

  @override
  String get conversationNoSummaryYet => 'Perbualan ini belum mempunyai ringkasan.';

  @override
  String get chooseSummarizationApp => 'Pilih Aplikasi Ringkasan';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName ditetapkan sebagai aplikasi ringkasan lalai';
  }

  @override
  String get letOmiChooseAutomatically => 'Biarkan Omi memilih aplikasi terbaik secara automatik';

  @override
  String get deleteConversationConfirmation => 'Padam perbualan ini? Tindakan ini tidak boleh dibatalkan.';

  @override
  String get conversationDeleted => 'Perbualan dipadam';

  @override
  String get generatingLink => 'Menjana pautan…';

  @override
  String get editConversation => 'Edit perbualan';

  @override
  String get conversationLinkCopiedToClipboard => 'Pautan perbualan disalin ke papan keratan';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Transkrip perbualan disalin ke papan keratan';

  @override
  String get editConversationDialogTitle => 'Edit Perbualan';

  @override
  String get changeTheConversationTitle => 'Tukar tajuk perbualan';

  @override
  String get conversationTitle => 'Tajuk Perbualan';

  @override
  String get enterConversationTitle => 'Masukkan tajuk perbualan…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Tajuk perbualan berjaya dikemas kini';

  @override
  String get failedToUpdateConversationTitle => 'Gagal mengemas kini tajuk perbualan';

  @override
  String get errorUpdatingConversationTitle => 'Ralat mengemas kini tajuk perbualan';

  @override
  String get settingUp => 'Menyediakan…';

  @override
  String get startYourFirstRecording => 'Mulakan rakaman pertama anda';

  @override
  String get preparingSystemAudioCapture => 'Menyediakan tangkapan audio sistem';

  @override
  String get reconnecting => 'Menyambung semula…';

  @override
  String get recordingActive => 'Rakaman aktif';

  @override
  String get startRecording => 'Mula merakam';

  @override
  String resumingInCountdown(String countdown) {
    return 'Menyambung dalam ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Ketik main untuk meneruskan';

  @override
  String get listeningForAudio => 'Mendengar audio…';

  @override
  String get preparingAudioCapture => 'Menyediakan tangkapan audio';

  @override
  String get clickToBeginRecording => 'Klik untuk memulakan rakaman';

  @override
  String get translated => 'diterjemahkan';

  @override
  String get liveTranscript => 'Transkripsi Langsung';

  @override
  String segmentsSingular(String count) {
    return '$count segmen';
  }

  @override
  String segmentsPlural(String count) {
    return '$count segmen';
  }

  @override
  String get paused => 'Dijeda';

  @override
  String get initializing => 'Memulakan…';

  @override
  String get recording => 'Merakam';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Mikrofon ditukar. Menyambung dalam ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Klik main untuk meneruskan atau berhenti untuk tamat';

  @override
  String get settingUpSystemAudioCapture => 'Menyediakan tangkapan audio sistem';

  @override
  String get clickToBeginRecordingSystemAudio => 'Klik untuk memulakan rakaman audio sistem';

  @override
  String get you => 'Anda';

  @override
  String speakerWithId(String speakerId) {
    return 'Penceramah $speakerId';
  }

  @override
  String get translatedByOmi => 'diterjemahkan oleh Omi';

  @override
  String get backToConversations => 'Kembali ke Perbualan';

  @override
  String get systemAudio => 'Sistem';

  @override
  String get mic => 'Mikrofon';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Input audio ditetapkan kepada $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Ralat menukar peranti audio: $error';
  }

  @override
  String get selectAudioInput => 'Pilih Input Audio';

  @override
  String get loadingDevices => 'Memuatkan peranti…';

  @override
  String get settingsHeader => 'TETAPAN';

  @override
  String get plansAndBilling => 'Pelan & Pengebilan';

  @override
  String get calendarIntegration => 'Integrasi Kalendar';

  @override
  String get dailySummary => 'Ringkasan Harian';

  @override
  String get developer => 'Pembangun';

  @override
  String get about => 'Perihal';

  @override
  String get selectTime => 'Pilih Masa';

  @override
  String get accountGroup => 'Akaun';

  @override
  String get signOutQuestion => 'Log keluar?';

  @override
  String get signOutConfirmation =>
      'Anda perlu log masuk semula untuk melihat perbualan. Peranti yang dipasangkan dan pilihan apl kekal pada telefon ini.';

  @override
  String get customVocabularyHeader => 'PERBENDAHARAAN KATA TERSUAI';

  @override
  String get addWordsDescription => 'Tambah perkataan yang Omi harus kenali semasa transkripsi.';

  @override
  String get enterWordsHint => 'Masukkan perkataan (dipisahkan koma)';

  @override
  String get dailySummaryHeader => 'RINGKASAN HARIAN';

  @override
  String get dailySummaryTitle => 'Ringkasan Harian';

  @override
  String get dailySummaryDescription => 'Terima ringkasan diperibadikan perbualan hari anda sebagai pemberitahuan.';

  @override
  String get deliveryTime => 'Masa Penghantaran';

  @override
  String get subscription => 'Langganan';

  @override
  String get viewPlansAndUsage => 'Lihat Pelan & Penggunaan';

  @override
  String get viewPlansDescription => 'Urus langganan anda dan lihat statistik penggunaan';

  @override
  String get addOrChangePaymentMethod => 'Tambah atau tukar kaedah pembayaran anda';

  @override
  String get displayOptions => 'Pilihan Paparan';

  @override
  String get showMeetingsInMenuBar => 'Tunjukkan Mesyuarat dalam Bar Menu';

  @override
  String get displayUpcomingMeetingsDescription => 'Paparkan mesyuarat akan datang dalam bar menu';

  @override
  String get showEventsWithoutParticipants => 'Tunjukkan Acara Tanpa Peserta';

  @override
  String get includePersonalEventsDescription => 'Sertakan acara peribadi tanpa kehadiran';

  @override
  String get upcomingMeetings => 'Mesyuarat Akan Datang';

  @override
  String get checkingNext7Days => 'Memeriksa 7 hari akan datang';

  @override
  String get shortcuts => 'Pintasan';

  @override
  String get shortcutChangeInstruction => 'Klik pada pintasan untuk mengubahnya. Tekan Escape untuk membatalkan.';

  @override
  String get importDataDescription => 'Import data dari sumber lain';

  @override
  String get exportConversationsDescription => 'Eksport perbualan ke JSON';

  @override
  String get exportingConversations => 'Mengeksport perbualan…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Padam Graf Pengetahuan?';

  @override
  String get connectOmiWithAI => 'Sambungkan Omi dengan pembantu AI';

  @override
  String get noAPIKeys => 'Tiada kunci API. Cipta satu untuk bermula.';

  @override
  String get autoCreateWhenDetected => 'Cipta automatik apabila nama dikesan';

  @override
  String get trackPersonalGoals => 'Jejaki matlamat peribadi pada laman utama';

  @override
  String get endpointURL => 'URL Titik Akhir';

  @override
  String get links => 'Pautan';

  @override
  String get discordMemberCount => '8000+ ahli di Discord';

  @override
  String get userInformation => 'Maklumat Pengguna';

  @override
  String get capabilities => 'Keupayaan';

  @override
  String get previewScreenshots => 'Pratonton tangkapan skrin';

  @override
  String get holdOnPreparingForm => 'Sila tunggu, kami sedang menyediakan borang untuk anda';

  @override
  String get bySubmittingYouAgreeToOmi => 'Dengan menghantar, anda bersetuju dengan ';

  @override
  String get termsAndPrivacyPolicy => 'Terma & Dasar Privasi';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'Membantu mendiagnosis isu. Dipadam secara automatik selepas 3 hari.';

  @override
  String get manageYourApp => 'Urus Aplikasi Anda';

  @override
  String get updatingYourApp => 'Mengemas kini aplikasi anda';

  @override
  String get fetchingYourAppDetails => 'Mendapatkan butiran aplikasi anda';

  @override
  String get updateAppQuestion => 'Kemas kini Aplikasi?';

  @override
  String get updateAppConfirmation => 'Perubahan akan disiarkan selepas disemak oleh pasukan kami.';

  @override
  String get updateApp => 'Kemas kini Aplikasi';

  @override
  String get createAndSubmitNewApp => 'Cipta dan hantar aplikasi baharu';

  @override
  String appsCount(String count) {
    return 'Aplikasi ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Aplikasi Peribadi ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Aplikasi Awam ($count)';
  }

  @override
  String get no => 'Tidak';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Langganan berjaya dibatalkan. Ia akan kekal aktif sehingga akhir tempoh pengebilan semasa.';

  @override
  String get failedToCancelSubscription => 'Gagal membatalkan langganan. Sila cuba lagi.';

  @override
  String get invalidPaymentUrl => 'URL pembayaran tidak sah';

  @override
  String get permissionsAndTriggers => 'Kebenaran & Pencetus';

  @override
  String get chatFeatures => 'Ciri Sembang';

  @override
  String get uninstall => 'Nyahpasang';

  @override
  String get installs => 'PEMASANGAN';

  @override
  String get priceLabel => 'HARGA';

  @override
  String get updatedLabel => 'DIKEMAS KINI';

  @override
  String get createdLabel => 'DICIPTA';

  @override
  String get featuredLabel => 'PILIHAN';

  @override
  String get cancelSubscriptionQuestion => 'Batalkan Langganan?';

  @override
  String get cancelSubscriptionConfirmation =>
      'Anda akan terus mempunyai akses sehingga akhir tempoh pengebilan semasa.';

  @override
  String get cancelSubscriptionButton => 'Batalkan Langganan';

  @override
  String get cancelling => 'Membatalkan…';

  @override
  String get betaTesterMessage =>
      'Anda adalah penguji beta untuk aplikasi ini. Ia belum dipublikasikan. Ia akan dipublikasikan setelah diluluskan.';

  @override
  String get appUnderReviewMessage =>
      'Aplikasi anda sedang disemak dan hanya kelihatan kepada anda. Ia akan dipublikasikan setelah diluluskan.';

  @override
  String get appRejectedMessage =>
      'Aplikasi anda telah ditolak. Sila kemas kini butiran dan hantar semula untuk semakan.';

  @override
  String get invalidIntegrationUrl => 'URL integrasi tidak sah';

  @override
  String get tapToComplete => 'Ketik untuk selesaikan';

  @override
  String get invalidSetupInstructionsUrl => 'URL arahan persediaan tidak sah';

  @override
  String get pushToTalk => 'Tekan untuk Bercakap';

  @override
  String get summaryPrompt => 'Prompt Ringkasan';

  @override
  String get pleaseSelectARating => 'Sila pilih penilaian';

  @override
  String get reviewAddedSuccessfully => 'Ulasan berjaya ditambah 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Ulasan berjaya dikemas kini 🚀';

  @override
  String get failedToSubmitReview => 'Gagal menghantar ulasan. Sila cuba lagi.';

  @override
  String get addYourReview => 'Tambah Ulasan Anda';

  @override
  String get editYourReview => 'Edit Ulasan Anda';

  @override
  String get writeAReviewOptional => 'Tulis ulasan (pilihan)';

  @override
  String get submitReview => 'Hantar Ulasan';

  @override
  String get updateReview => 'Kemas kini Ulasan';

  @override
  String get yourReview => 'Ulasan Anda';

  @override
  String get anonymousUser => 'Pengguna Tanpa Nama';

  @override
  String get issueActivatingApp => 'Terdapat masalah mengaktifkan aplikasi ini. Sila cuba lagi.';

  @override
  String get dataAccessNoticeDescription =>
      'Aplikasi ini akan mengakses data anda. Omi AI tidak bertanggungjawab atas cara data anda digunakan oleh aplikasi ini.';

  @override
  String get copyUrl => 'Salin URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Isn';

  @override
  String get weekdayTue => 'Sel';

  @override
  String get weekdayWed => 'Rab';

  @override
  String get weekdayThu => 'Kha';

  @override
  String get weekdayFri => 'Jum';

  @override
  String get weekdaySat => 'Sab';

  @override
  String get weekdaySun => 'Ahd';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'Integrasi $serviceName akan datang';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Sudah dieksport ke $platform';
  }

  @override
  String get anotherPlatform => 'platform lain';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Sila sahkan dengan $serviceName dalam Tetapan > Integrasi Tugas';
  }

  @override
  String addingToService(String serviceName) {
    return 'Menambah ke $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Ditambah ke $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Gagal menambah ke $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Kebenaran ditolak untuk Apple Reminders';

  @override
  String failedToCreateApiKey(String error) {
    return 'Gagal mencipta kunci API pembekal: $error';
  }

  @override
  String get createAKey => 'Cipta Kunci';

  @override
  String get apiKeyRevokedSuccessfully => 'Kunci API berjaya dibatalkan';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Gagal membatalkan kunci API: $error';
  }

  @override
  String get omiApiKeys => 'Kunci API Omi';

  @override
  String get apiKeysDescription =>
      'Kunci API digunakan untuk pengesahan apabila aplikasi anda berkomunikasi dengan pelayan Omi. Ia membenarkan aplikasi anda mencipta memori dan mengakses perkhidmatan Omi lain dengan selamat.';

  @override
  String get aboutOmiApiKeys => 'Tentang Kunci API Omi';

  @override
  String get yourNewKey => 'Kunci baharu anda:';

  @override
  String get copyToClipboard => 'Salin ke papan keratan';

  @override
  String get pleaseCopyKeyNow => 'Sila salin sekarang dan simpan di tempat yang selamat. ';

  @override
  String get willNotSeeAgain => 'Anda tidak akan dapat melihatnya lagi.';

  @override
  String get revokeKey => 'Batalkan kunci';

  @override
  String get revokeApiKeyQuestion => 'Batalkan Kunci API?';

  @override
  String get revokeApiKeyWarning =>
      'Aplikasi yang menggunakan kunci ini akan kehilangan akses API. Tindakan ini tidak boleh dibatalkan.';

  @override
  String get revoke => 'Batalkan';

  @override
  String get whatWouldYouLikeToCreate => 'Apa yang anda ingin cipta?';

  @override
  String get createAnApp => 'Cipta Aplikasi';

  @override
  String get itemApp => 'Aplikasi';

  @override
  String keepItemPublic(String item) {
    return 'Kekalkan $item Awam';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Jadikan $item Awam?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Jadikan $item Peribadi?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Jika anda menjadikan $item awam, ia boleh digunakan oleh semua orang';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Jika anda menjadikan $item peribadi sekarang, ia akan berhenti berfungsi untuk semua orang dan hanya akan kelihatan kepada anda';
  }

  @override
  String get manageApp => 'Urus Aplikasi';

  @override
  String deleteItemTitle(String item) {
    return 'Padam $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Padam $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item akan dipadam. Tindakan ini tidak boleh dibatalkan.';
  }

  @override
  String get revokeKeyQuestion => 'Batalkan Kunci?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Semua yang menggunakan \"$keyName\" akan kehilangan akses. Tindakan ini tidak boleh dibatalkan.';
  }

  @override
  String get createNewKey => 'Cipta Kunci Baharu';

  @override
  String get keyNameHint => 'cth., Claude Desktop';

  @override
  String get pleaseEnterAName => 'Sila masukkan nama.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Gagal mencipta kunci: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Gagal mencipta kunci. Sila cuba lagi.';

  @override
  String get keyCreated => 'Kunci Dicipta';

  @override
  String get keyCreatedMessage =>
      'Kunci baharu anda telah dicipta. Sila salin sekarang. Anda tidak akan dapat melihatnya lagi.';

  @override
  String get keyWord => 'Kunci';

  @override
  String get externalAppAccess => 'Akses Aplikasi Luaran';

  @override
  String get externalAppAccessDescription =>
      'Aplikasi yang dipasang berikut mempunyai integrasi luaran dan boleh mengakses data anda, seperti perbualan dan kenangan.';

  @override
  String get noExternalAppsHaveAccess => 'Tiada aplikasi luaran yang mempunyai akses kepada data anda.';

  @override
  String get maximumSecurityE2ee => 'Keselamatan Maksimum (E2EE)';

  @override
  String get importantTradeoffs => 'Pertimbangan Penting:';

  @override
  String get e2eeTradeoff1 => '• Beberapa ciri seperti integrasi aplikasi luaran mungkin dilumpuhkan.';

  @override
  String get e2eeTradeoff2 => '• Jika anda kehilangan kata laluan, data anda tidak boleh dipulihkan.';

  @override
  String get featureComingSoon => 'Ciri ini akan datang tidak lama lagi!';

  @override
  String get migrationInProgressMessage =>
      'Migrasi sedang berjalan. Anda tidak boleh menukar tahap perlindungan sehingga selesai.';

  @override
  String get migrationFailed => 'Migrasi Gagal';

  @override
  String migratingFromTo(String source, String target) {
    return 'Memindahkan dari $source ke $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total objek';
  }

  @override
  String get secureEncryption => 'Penyulitan Selamat';

  @override
  String get endToEndEncryption => 'Penyulitan Hujung ke Hujung';

  @override
  String get dataAlwaysEncrypted =>
      'Tanpa mengira tahap, data anda sentiasa disulitkan semasa berehat dan dalam transit.';

  @override
  String get readOnlyScope => 'Baca Sahaja';

  @override
  String get fullAccessScope => 'Akses Penuh';

  @override
  String get readScope => 'Baca';

  @override
  String get writeScope => 'Tulis';

  @override
  String get apiKeyCreated => 'Kunci API Dicipta!';

  @override
  String get saveKeyWarning => 'Simpan kunci ini sekarang! Anda tidak akan dapat melihatnya lagi.';

  @override
  String get yourApiKey => 'KUNCI API ANDA';

  @override
  String get tapToCopy => 'Ketik untuk menyalin';

  @override
  String get copyKey => 'Salin Kunci';

  @override
  String get createApiKey => 'Cipta Kunci API';

  @override
  String get accessDataProgrammatically => 'Akses data anda secara programatik';

  @override
  String get keyNameLabel => 'NAMA KUNCI';

  @override
  String get keyNamePlaceholder => 'cth., Integrasi Apl Saya';

  @override
  String get permissionsLabel => 'KEBENARAN';

  @override
  String get permissionsInfoNote => 'R = Baca, W = Tulis. Lalai baca sahaja jika tiada yang dipilih.';

  @override
  String get developerApi => 'API Pembangun';

  @override
  String get createAKeyToGetStarted => 'Cipta kunci untuk bermula';

  @override
  String errorWithMessage(String error) {
    return 'Ralat: $error';
  }

  @override
  String get omiTraining => 'Latihan Omi';

  @override
  String get trainingDataProgram => 'Program Data Latihan';

  @override
  String get getOmiUnlimitedFree => 'Dapatkan Omi Pro percuma dengan menyumbang data anda untuk melatih model AI.';

  @override
  String get trainingDataBullets => '• Data anda membantu menambah baik model AI\n• Hanya data tidak sensitif dikongsi';

  @override
  String get learnMoreAtOmiTraining => 'Ketahui lebih lanjut di omi.me/training';

  @override
  String get agreeToContributeData => 'Saya memahami dan bersetuju untuk menyumbang data saya untuk latihan AI';

  @override
  String get submitRequest => 'Hantar Permintaan';

  @override
  String get thankYouRequestUnderReview =>
      'Terima kasih! Permintaan anda sedang disemak. Kami akan memberitahu anda setelah diluluskan.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Pelan anda akan kekal aktif sehingga $date. Selepas itu, anda akan kehilangan akses kepada ciri tanpa had.';
  }

  @override
  String get confirmCancellation => 'Sahkan Pembatalan';

  @override
  String get keepMyPlan => 'Kekalkan Pelan Saya';

  @override
  String get subscriptionSetToCancel => 'Langganan anda ditetapkan untuk dibatalkan pada akhir tempoh.';

  @override
  String get switchedToOnDevice => 'Bertukar kepada transkripsi pada peranti';

  @override
  String get couldNotSwitchToFreePlan => 'Tidak dapat beralih ke pelan percuma. Sila cuba lagi.';

  @override
  String get couldNotLoadPlans => 'Tidak dapat memuatkan pelan yang tersedia. Sila cuba lagi.';

  @override
  String get selectedPlanNotAvailable => 'Pelan yang dipilih tidak tersedia. Sila cuba lagi.';

  @override
  String get upgradeToAnnualPlan => 'Naik taraf ke Pelan Tahunan';

  @override
  String get importantBillingInfo => 'Maklumat Pengebilan Penting:';

  @override
  String get monthlyPlanContinues => 'Pelan bulanan semasa anda akan diteruskan sehingga akhir tempoh pengebilan';

  @override
  String get paymentMethodCharged =>
      'Kaedah pembayaran sedia ada anda akan dicaj secara automatik apabila pelan bulanan anda tamat';

  @override
  String get annualSubscriptionStarts => 'Langganan tahunan 12 bulan anda akan bermula secara automatik selepas caj';

  @override
  String get thirteenMonthsCoverage =>
      'Anda akan mendapat liputan 13 bulan secara keseluruhan (bulan semasa + 12 bulan tahunan)';

  @override
  String get confirmUpgrade => 'Sahkan Naik Taraf';

  @override
  String get confirmPlanChange => 'Sahkan Perubahan Pelan';

  @override
  String get confirmAndProceed => 'Sahkan & Teruskan';

  @override
  String get upgradeScheduled => 'Naik Taraf Dijadualkan';

  @override
  String get changePlan => 'Tukar Pelan';

  @override
  String get upgradeAlreadyScheduled => 'Naik taraf anda ke pelan tahunan sudah dijadualkan';

  @override
  String get youAreOnUnlimitedPlan => 'Anda berada di Pelan Tanpa Had.';

  @override
  String planEndedOn(String date) {
    return 'Pelan anda tamat pada $date.\nLanggan semula sekarang - anda akan dicaj serta-merta untuk tempoh pengebilan baharu.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Pelan $plan anda tamat pada $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Langgan semula sekarang untuk mengekalkan manfaat anda - tiada caj sehingga $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Pelan anda ditetapkan untuk dibatalkan pada $date.\nLanggan semula sekarang untuk mengekalkan manfaat anda - tiada caj sehingga $date.';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'Pelan tahunan anda akan bermula secara automatik apabila pelan bulanan anda tamat.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Pelan $plan anda akan diperbaharui pada $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Pelan anda diperbaharui pada $date.';
  }

  @override
  String get unlimitedConversations => 'Perbualan tanpa had';

  @override
  String get askOmiAnything => 'Tanya Omi apa sahaja tentang hidup anda';

  @override
  String get unlockOmiInfiniteMemory => 'Kenangan tanpa had';

  @override
  String get youreOnAnnualPlan => 'Anda berada di Pelan Tahunan';

  @override
  String get alreadyBestValuePlan => 'Anda sudah mempunyai pelan nilai terbaik. Tiada perubahan diperlukan.';

  @override
  String get unableToLoadPlans => 'Gagal memuatkan pelan';

  @override
  String get checkConnectionTryAgain => 'Semak sambungan anda dan cuba lagi.';

  @override
  String get useFreePlan => 'Gunakan Pelan Percuma';

  @override
  String get continueText => 'Teruskan';

  @override
  String get checkoutExistingSubscription =>
      'Anda sudah mempunyai langganan. Urus langganan semasa dan bukannya memulakan yang baharu.';

  @override
  String get resubscribeFirstToChangePlans => 'Langgan semula dahulu untuk menukar pelan.';

  @override
  String get resubscribe => 'Langgan semula';

  @override
  String get couldNotOpenPaymentSettings => 'Tidak dapat membuka tetapan pembayaran. Sila cuba lagi.';

  @override
  String get managePaymentMethod => 'Urus Kaedah Pembayaran';

  @override
  String get cancelSubscription => 'Batalkan Langganan';

  @override
  String endsOnDate(String date) {
    return 'Tamat pada $date';
  }

  @override
  String get active => 'Aktif';

  @override
  String get freePlan => 'Pelan Percuma';

  @override
  String get configure => 'Konfigurasi';

  @override
  String get privacyInformation => 'Maklumat Privasi';

  @override
  String get yourPrivacyMattersToUs => 'Privasi Anda Penting bagi Kami';

  @override
  String get whatWeTrack => 'Apa yang Kami Jejaki';

  @override
  String get anonymityAndPrivacy => 'Anonimiti dan Privasi';

  @override
  String get optInAndOptOutOptions => 'Pilihan Ikut Serta dan Tidak Ikut Serta';

  @override
  String get ourCommitment => 'Komitmen Kami';

  @override
  String get password => 'Kata Laluan';

  @override
  String get saveCredentials => 'Simpan Kelayakan';

  @override
  String get clearCredentials => 'Kosongkan Kelayakan';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Ringkasan dijana untuk $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Gagal menjana ringkasan. Pastikan anda mempunyai perbualan untuk hari itu.';

  @override
  String get summaryNotFound => 'Ringkasan tidak ditemui';

  @override
  String get yourDaysJourney => 'Perjalanan Hari Anda';

  @override
  String get highlights => 'Sorotan';

  @override
  String get unresolvedQuestions => 'Soalan Tidak Selesai';

  @override
  String get decisions => 'Keputusan';

  @override
  String get learnings => 'Pembelajaran';

  @override
  String get autoDeletesAfterThreeDays => 'Padam automatik selepas 3 hari.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Graf Pengetahuan berjaya dipadamkan';

  @override
  String get exportStartedMayTakeFewSeconds => 'Eksport dimulakan. Ini mungkin mengambil beberapa saat…';

  @override
  String get configureDailySummaryDigest => 'Konfigurasikan ringkasan tugas harian anda';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Mengakses $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'dicetuskan oleh $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription dan $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return '$triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Tiada akses data khusus dikonfigurasi.';

  @override
  String get minutes => 'minit';

  @override
  String get omiHas => 'Omi mempunyai:';

  @override
  String get premiumMinutesUsed => 'Minit premium digunakan.';

  @override
  String get setupOnDevice => 'Sediakan pada peranti';

  @override
  String get forUnlimitedFreeTranscription => 'untuk transkripsi percuma tanpa had.';

  @override
  String premiumMinsLeft(int count) {
    return '$count minit premium berbaki.';
  }

  @override
  String get alwaysAvailable => 'sentiasa tersedia.';

  @override
  String get importHistory => 'Sejarah Import';

  @override
  String get noImportsYet => 'Tiada import lagi';

  @override
  String get selectZipFileToImport => 'Pilih fail .zip untuk diimport!';

  @override
  String get otherDevicesComingSoon => 'Peranti lain akan datang';

  @override
  String get deleteAllLimitlessConversations => 'Padam Semua Perbualan Limitless?';

  @override
  String get deleteAllLimitlessWarning =>
      'Semua perbualan yang diimport dari Limitless akan dipadam. Tindakan ini tidak boleh dibatalkan.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Dipadam $count perbualan Limitless';
  }

  @override
  String get failedToDeleteConversations => 'Gagal memadam perbualan';

  @override
  String get deleteImportedData => 'Padam Data yang Diimport';

  @override
  String get statusPending => 'Menunggu';

  @override
  String get statusProcessing => 'Memproses';

  @override
  String get statusCompleted => 'Selesai';

  @override
  String get statusFailed => 'Gagal';

  @override
  String nConversations(int count) {
    return '$count perbualan';
  }

  @override
  String get pleaseEnterName => 'Sila masukkan nama';

  @override
  String get nameMustBeBetweenCharacters => 'Nama mestilah antara 2 dan 40 aksara';

  @override
  String get deleteSampleQuestion => 'Padam Sampel?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Sampel suara $name akan dialih keluar. Tindakan ini tidak boleh dibatalkan.';
  }

  @override
  String get confirmDeletion => 'Sahkan Pemadaman';

  @override
  String deletePersonConfirmation(String name) {
    return 'Ini akan mengalih keluar sampel suara $name dan tidak boleh dibuat asal. Ucapannya dalam perbualan lalu menjadi penutur tanpa nama.';
  }

  @override
  String get howItWorksTitle => 'Bagaimana ia berfungsi?';

  @override
  String get tapToDelete => 'Ketik untuk memadam';

  @override
  String get newTag => 'BAHARU';

  @override
  String get needHelpChatWithUs => 'Perlukan bantuan? Berbual dengan kami';

  @override
  String get localStorageEnabled => 'Storan tempatan diaktifkan';

  @override
  String get localStorageDisabled => 'Storan tempatan dinyahaktifkan';

  @override
  String failedToUpdateSettings(String error) {
    return 'Gagal mengemas kini tetapan: $error';
  }

  @override
  String get privacyNotice => 'Notis Privasi';

  @override
  String get recordingsMayCaptureOthers =>
      'Rakaman mungkin menangkap suara orang lain. Pastikan anda mendapat persetujuan daripada semua peserta sebelum mengaktifkan.';

  @override
  String get enable => 'Aktifkan';

  @override
  String get storeAudioOnPhone => 'Simpan audio pada telefon';

  @override
  String get on => 'On';

  @override
  String get storeAudioDescription =>
      'Perbualan terkini boleh dimainkan serta-merta daripada telefon anda. Omi menyimpan rakaman 7 hari terakhir, sehingga 2 GB, dan sentiasa menyimpan audio yang belum dimuat naik. Pilih “Sentiasa” untuk menyimpan semuanya.';

  @override
  String get cloudStorageEnabled => 'Storan awan diaktifkan';

  @override
  String get cloudStorageDisabled => 'Storan awan dinyahaktifkan';

  @override
  String get enableCloudStorage => 'Aktifkan Storan Awan';

  @override
  String get storeAudioOnCloud => 'Simpan Audio di Awan';

  @override
  String get cloudStorageDialogMessage =>
      'Rakaman masa nyata anda akan disimpan dalam storan awan peribadi semasa anda bercakap.';

  @override
  String get storeAudioCloudDescription =>
      'Memuat naik rakaman anda semasa anda bercakap supaya anda boleh memainkannya semula kemudian.';

  @override
  String get downloadingFirmware => 'Memuat turun Perisian Tegar';

  @override
  String get installingFirmware => 'Memasang Perisian Tegar';

  @override
  String get firmwareUpdateWarning => 'Jangan tutup aplikasi atau matikan peranti. Ini boleh merosakkan peranti anda.';

  @override
  String get firmwareUpdated => 'Perisian Tegar Dikemas Kini';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Sila mulakan semula $deviceName anda untuk melengkapkan kemas kini.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Peranti anda adalah terkini';

  @override
  String get currentVersion => 'Versi Semasa';

  @override
  String get latestVersion => 'Versi Terkini';

  @override
  String get whatsNew => 'Apa yang Baharu';

  @override
  String get installUpdate => 'Pasang Kemas Kini';

  @override
  String get updateNow => 'Kemas Kini Sekarang';

  @override
  String get updateGuide => 'Panduan Kemas Kini';

  @override
  String get checkingForUpdates => 'Menyemak Kemas Kini';

  @override
  String get checkingFirmwareVersion => 'Menyemak versi perisian tegar…';

  @override
  String get firmwareUpdate => 'Kemas Kini Perisian Tegar';

  @override
  String get payments => 'Pembayaran';

  @override
  String get connectPaymentMethodInfo =>
      'Sambungkan kaedah pembayaran di bawah untuk mula menerima pembayaran untuk aplikasi anda.';

  @override
  String get selectedPaymentMethod => 'Kaedah Pembayaran Dipilih';

  @override
  String get availablePaymentMethods => 'Kaedah Pembayaran Tersedia';

  @override
  String get activeStatus => 'Aktif';

  @override
  String get connectedStatus => 'Disambungkan';

  @override
  String get notConnectedStatus => 'Tidak Disambungkan';

  @override
  String get setActive => 'Tetapkan Aktif';

  @override
  String get getPaidThroughStripe => 'Dapatkan bayaran untuk jualan aplikasi anda melalui Stripe';

  @override
  String get monthlyPayouts => 'Pembayaran bulanan';

  @override
  String get monthlyPayoutsDescription =>
      'Terima bayaran bulanan terus ke akaun anda apabila mencapai \$10 dalam pendapatan';

  @override
  String get secureAndReliable => 'Selamat dan boleh dipercayai';

  @override
  String get stripeSecureDescription =>
      'Stripe memastikan pemindahan hasil aplikasi anda yang selamat dan tepat pada masanya';

  @override
  String get selectYourCountry => 'Pilih negara anda';

  @override
  String get countrySelectionPermanent => 'Pilihan negara anda adalah kekal dan tidak boleh ditukar kemudian.';

  @override
  String get byClickingConnectNow => 'Dengan mengklik \"Sambung Sekarang\" anda bersetuju dengan';

  @override
  String get stripeConnectedAccountAgreement => 'Perjanjian Akaun Bersambung Stripe';

  @override
  String get errorConnectingToStripe => 'Ralat menyambung ke Stripe! Sila cuba lagi kemudian.';

  @override
  String get connectingYourStripeAccount => 'Menyambungkan akaun Stripe anda';

  @override
  String get stripeOnboardingInstructions =>
      'Sila lengkapkan proses penerimaan Stripe dalam pelayar anda. Halaman ini akan dikemas kini secara automatik setelah selesai.';

  @override
  String get failedTryAgain => 'Gagal? Cuba Lagi';

  @override
  String get illDoItLater => 'Saya akan lakukannya nanti';

  @override
  String get successfullyConnected => 'Berjaya Disambungkan!';

  @override
  String get stripeReadyForPayments =>
      'Akaun Stripe anda kini sedia menerima pembayaran. Anda boleh mula menjana pendapatan daripada jualan aplikasi anda dengan segera.';

  @override
  String get updateStripeDetails => 'Kemas Kini Butiran Stripe';

  @override
  String get errorUpdatingStripeDetails => 'Ralat mengemas kini butiran Stripe! Sila cuba lagi kemudian.';

  @override
  String get updatePayPal => 'Kemas Kini PayPal';

  @override
  String get setUpPayPal => 'Sediakan PayPal';

  @override
  String get updatePayPalAccountDetails => 'Kemas kini butiran akaun PayPal anda';

  @override
  String get connectPayPalToReceivePayments =>
      'Sambungkan akaun PayPal anda untuk mula menerima pembayaran untuk aplikasi anda';

  @override
  String get paypalEmail => 'E-mel PayPal';

  @override
  String get paypalMeLink => 'Pautan PayPal.me';

  @override
  String get stripeRecommendation =>
      'Jika Stripe tersedia di negara anda, kami sangat mengesyorkan menggunakannya untuk pembayaran yang lebih cepat dan mudah.';

  @override
  String get updatePayPalDetails => 'Kemas Kini Butiran PayPal';

  @override
  String get savePayPalDetails => 'Simpan Butiran PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'Sila masukkan e-mel PayPal anda';

  @override
  String get pleaseEnterPayPalMeLink => 'Sila masukkan pautan PayPal.me anda';

  @override
  String get doNotIncludeHttpInLink => 'Jangan sertakan http atau https atau www dalam pautan';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Sila masukkan pautan PayPal.me yang sah';

  @override
  String get pleaseEnterValidEmail => 'Sila masukkan alamat e-mel yang sah';

  @override
  String get syncingYourRecordings => 'Menyegerakkan rakaman anda';

  @override
  String get syncYourRecordings => 'Segerakkan rakaman anda';

  @override
  String get syncNow => 'Segerak sekarang';

  @override
  String get error => 'Ralat';

  @override
  String get speechSamples => 'Sampel suara';

  @override
  String additionalSampleIndex(String index) {
    return 'Sampel tambahan $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Tempoh: $seconds saat';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Sampel suara tambahan dibuang';

  @override
  String get consentDataMessage =>
      'Dengan meneruskan, perbualan, rakaman dan maklumat peribadi anda akan disimpan dengan selamat di pelayan kami. Rakaman audio dan transkrip anda diproses oleh perkhidmatan AI pihak ketiga (termasuk Deepgram untuk transkripsi dan OpenAI untuk analisis) untuk memberikan anda pandangan dikuasakan AI dan membolehkan semua ciri aplikasi.';

  @override
  String get tasksEmptyStateMessage => 'Mulakan perbualan untuk mencipta tugasan.';

  @override
  String get clearChatAction => 'Kosongkan sembang';

  @override
  String get enableApps => 'Dayakan aplikasi';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'tunjukkan lagi ↓';

  @override
  String get showLess => 'tunjukkan kurang ↑';

  @override
  String get loadingYourRecording => 'Memuatkan rakaman anda…';

  @override
  String get photoDiscardedMessage => 'Foto ini telah dibuang kerana tidak penting.';

  @override
  String get analyzing => 'Menganalisis…';

  @override
  String get searchCountries => 'Cari negara...';

  @override
  String get checkingAppleWatch => 'Menyemak Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Pasang Omi pada\nApple Watch anda';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Untuk menggunakan Apple Watch dengan Omi, anda perlu memasang aplikasi Omi pada jam tangan anda terlebih dahulu.';

  @override
  String get openOmiOnAppleWatch => 'Buka Omi pada\nApple Watch anda';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Aplikasi Omi dipasang pada Apple Watch anda. Buka dan ketik Mula untuk bermula.';

  @override
  String get openWatchApp => 'Buka Aplikasi Watch';

  @override
  String get iveInstalledAndOpenedTheApp => 'Saya Telah Memasang & Membuka Aplikasi';

  @override
  String get unableToOpenWatchApp =>
      'Buka apl Watch pada iPhone anda. Cari Omi di bawah App Tersedia dan ketuk Pasang.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch berjaya disambungkan!';

  @override
  String get appleWatchNotReachable =>
      'Kami tidak dapat menyambung ke Apple Watch anda. Buka Omi pada jam anda dan cuba lagi.';

  @override
  String errorCheckingConnection(String error) {
    return 'Ralat menyemak sambungan: $error';
  }

  @override
  String get muted => 'Dibisukan';

  @override
  String get processNow => 'Proses sekarang';

  @override
  String get finishedConversation => 'Perbualan selesai?';

  @override
  String get stopRecordingConfirmation => 'Hentikan rakaman dan ringkaskan perbualan sekarang?';

  @override
  String get conversationEndsManually => 'Perbualan hanya akan tamat secara manual.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Perbualan diringkaskan selepas $minutes minit$suffix tanpa pertuturan.';
  }

  @override
  String get dontAskAgain => 'Jangan tanya lagi';

  @override
  String get waitingForTranscriptOrPhotos => 'Menunggu transkrip atau foto…';

  @override
  String get noSummaryYet => 'Belum ada ringkasan';

  @override
  String hints(String text) {
    return 'Petunjuk: $text';
  }

  @override
  String get testConversationPrompt => 'Uji prompt perbualan';

  @override
  String get prompt => 'Gesaan';

  @override
  String get result => 'Hasil:';

  @override
  String get compareTranscripts => 'Bandingkan transkrip';

  @override
  String get notHelpful => 'Tidak membantu';

  @override
  String get exportTasksWithOneTap => 'Eksport tugas dengan satu ketukan!';

  @override
  String get inProgress => 'Sedang diproses';

  @override
  String get photos => 'Foto';

  @override
  String get rawData => 'Data Mentah';

  @override
  String get content => 'Kandungan';

  @override
  String get noSummary => 'Tiada ringkasan';

  @override
  String get updateOmiFirmware => 'Kemas kini perisian tegar Omi';

  @override
  String get anErrorOccurredTryAgain => 'Ralat berlaku. Sila cuba lagi.';

  @override
  String get welcomeBackSimple => 'Selamat kembali';

  @override
  String get addVocabularyDescription => 'Tambah perkataan yang Omi perlu kenali semasa transkripsi.';

  @override
  String get enterWordsCommaSeparated => 'Masukkan perkataan (dipisahkan koma)';

  @override
  String get whenToReceiveDailySummary => 'Bila untuk menerima ringkasan harian anda';

  @override
  String get checkingNextSevenDays => 'Menyemak 7 hari akan datang';

  @override
  String failedToDeleteError(String error) {
    return 'Gagal memadam: $error';
  }

  @override
  String get developerApiKeys => 'Kunci API Pembangun';

  @override
  String get noApiKeysCreateOne => 'Tiada kunci API. Cipta satu untuk bermula.';

  @override
  String get commandRequired => '⌘ diperlukan';

  @override
  String get spaceKey => 'Ruang';

  @override
  String loadMoreRemaining(String count) {
    return 'Muat lagi ($count lagi)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Top $percentile% Pengguna';
  }

  @override
  String get wrappedMinutes => 'minit';

  @override
  String get wrappedConversations => 'perbualan';

  @override
  String get wrappedDaysActive => 'hari aktif';

  @override
  String get wrappedYouTalkedAbout => 'Anda berbual tentang';

  @override
  String get wrappedActionItems => 'Tugas';

  @override
  String get wrappedTasksCreated => 'tugasan dicipta';

  @override
  String get wrappedCompleted => 'selesai';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% kadar penyelesaian';
  }

  @override
  String get wrappedYourTopDays => 'Hari terbaik anda';

  @override
  String get wrappedBestMoments => 'Detik terbaik';

  @override
  String get wrappedMyBuddies => 'Rakan-rakan saya';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Tidak dapat berhenti bercakap tentang';

  @override
  String get wrappedShow => 'RANCANGAN';

  @override
  String get wrappedMovie => 'FILEM';

  @override
  String get wrappedBook => 'BUKU';

  @override
  String get wrappedCelebrity => 'SELEBRITI';

  @override
  String get wrappedFood => 'MAKANAN';

  @override
  String get wrappedMovieRecs => 'Cadangan filem untuk rakan';

  @override
  String get wrappedBiggest => 'Terbesar';

  @override
  String get wrappedStruggle => 'Cabaran';

  @override
  String get wrappedButYouPushedThrough => 'Tetapi anda berjaya 💪';

  @override
  String get wrappedWin => 'Kemenangan';

  @override
  String get wrappedYouDidIt => 'Anda berjaya! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 frasa';

  @override
  String get wrappedMins => 'min';

  @override
  String get wrappedConvos => 'perbualan';

  @override
  String get wrappedDays => 'hari';

  @override
  String get wrappedMyBuddiesLabel => 'RAKAN-RAKAN SAYA';

  @override
  String get wrappedObsessionsLabel => 'OBSESI';

  @override
  String get wrappedStruggleLabel => 'CABARAN';

  @override
  String get wrappedWinLabel => 'KEMENANGAN';

  @override
  String get wrappedTopPhrasesLabel => 'TOP FRASA';

  @override
  String get wrappedLetsHitRewind => 'Mari kita putar semula';

  @override
  String get wrappedGenerateMyWrapped => 'Jana Wrapped Saya';

  @override
  String get wrappedProcessingDefault => 'Memproses…';

  @override
  String get wrappedCreatingYourStory => 'Mencipta\ncerita 2025 anda…';

  @override
  String get wrappedSomethingWentWrong => 'Sesuatu telah\nberlaku';

  @override
  String get wrappedAnErrorOccurred => 'Ralat berlaku';

  @override
  String get wrappedTryAgain => 'Cuba Lagi';

  @override
  String get wrappedNoDataAvailable => 'Tiada data tersedia';

  @override
  String get wrappedOmiLifeRecap => 'Rumusan Hidup Omi';

  @override
  String get wrappedSwipeUpToBegin => 'Leret ke atas untuk mula';

  @override
  String get wrappedShareText => '2025 saya, diingati oleh Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Gagal berkongsi. Sila cuba lagi.';

  @override
  String get wrappedFailedToStartGeneration => 'Gagal memulakan penjanaan. Sila cuba lagi.';

  @override
  String get wrappedStarting => 'Memulakan…';

  @override
  String get wrappedShare => 'Kongsi';

  @override
  String get wrappedShareYourWrapped => 'Kongsi Wrapped Anda';

  @override
  String get wrappedMy2025 => '2025 Saya';

  @override
  String get wrappedRememberedByOmi => 'diingati oleh Omi';

  @override
  String get wrappedMostFunDay => 'Paling Seronok';

  @override
  String get wrappedMostProductiveDay => 'Paling Produktif';

  @override
  String get wrappedMostIntenseDay => 'Paling Sengit';

  @override
  String get wrappedFunniestMoment => 'Paling Lucu';

  @override
  String get wrappedMostCringeMoment => 'Paling Memalukan';

  @override
  String get wrappedMinutesLabel => 'minit';

  @override
  String get wrappedConversationsLabel => 'perbualan';

  @override
  String get wrappedDaysActiveLabel => 'hari aktif';

  @override
  String get wrappedTasksGenerated => 'tugasan dijana';

  @override
  String get wrappedTasksCompleted => 'tugasan selesai';

  @override
  String get wrappedTopFivePhrases => 'Top 5 Frasa';

  @override
  String get wrappedAGreatDay => 'Hari Yang Hebat';

  @override
  String get wrappedGettingItDone => 'Menyiapkannya';

  @override
  String get wrappedAChallenge => 'Satu Cabaran';

  @override
  String get wrappedAHilariousMoment => 'Detik Lucu';

  @override
  String get wrappedThatAwkwardMoment => 'Detik Janggal Itu';

  @override
  String get wrappedYouHadFunnyMoments => 'Anda ada detik lucu tahun ini!';

  @override
  String get wrappedWeveAllBeenThere => 'Kita semua pernah alaminya!';

  @override
  String get wrappedFriend => 'Rakan';

  @override
  String get wrappedYourBuddy => 'Kawan anda!';

  @override
  String get wrappedNotMentioned => 'Tidak disebut';

  @override
  String get wrappedTheHardPart => 'Bahagian Sukar';

  @override
  String get wrappedPersonalGrowth => 'Pertumbuhan Peribadi';

  @override
  String get wrappedFunDay => 'Seronok';

  @override
  String get wrappedProductiveDay => 'Produktif';

  @override
  String get wrappedIntenseDay => 'Sengit';

  @override
  String get wrappedFunnyMomentTitle => 'Detik Lucu';

  @override
  String get wrappedCringeMomentTitle => 'Detik Memalukan';

  @override
  String get wrappedYouTalkedAboutBadge => 'Anda Bercakap Tentang';

  @override
  String get wrappedCompletedLabel => 'Selesai';

  @override
  String get wrappedMyBuddiesCard => 'Kawan-kawan Saya';

  @override
  String get wrappedBuddiesLabel => 'KAWAN';

  @override
  String get wrappedObsessionsLabelUpper => 'OBSESI';

  @override
  String get wrappedStruggleLabelUpper => 'CABARAN';

  @override
  String get wrappedWinLabelUpper => 'KEMENANGAN';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP FRASA';

  @override
  String get wrappedYourHeader => 'Hari';

  @override
  String get wrappedTopDaysHeader => 'Terbaik Anda';

  @override
  String get wrappedYourTopDaysBadge => 'Hari Terbaik Anda';

  @override
  String get wrappedBestHeader => 'Terbaik';

  @override
  String get wrappedMomentsHeader => 'Detik';

  @override
  String get wrappedBestMomentsBadge => 'Detik Terbaik';

  @override
  String get wrappedBiggestHeader => 'Terbesar';

  @override
  String get wrappedStruggleHeader => 'Cabaran';

  @override
  String get wrappedWinHeader => 'Kemenangan';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Tetapi anda berjaya 💪';

  @override
  String get wrappedYouDidItEmoji => 'Anda berjaya! 🎉';

  @override
  String get wrappedHours => 'jam';

  @override
  String get wrappedActions => 'tindakan';

  @override
  String get multipleSpeakersDetected => 'Berbilang penutur dikesan';

  @override
  String get multipleSpeakersDescription =>
      'Nampaknya terdapat berbilang penutur dalam rakaman. Sila pastikan anda berada di tempat yang tenang dan cuba lagi.';

  @override
  String get invalidRecordingDetected => 'Rakaman tidak sah dikesan';

  @override
  String get notEnoughSpeechDescription => 'Tidak cukup pertuturan dikesan. Sila bercakap lebih banyak dan cuba lagi.';

  @override
  String get speechDurationDescription =>
      'Sila pastikan anda bercakap sekurang-kurangnya 5 saat dan tidak lebih dari 90.';

  @override
  String get connectionLostDescription => 'Sambungan terputus. Sila semak sambungan internet anda dan cuba lagi.';

  @override
  String get howToTakeGoodSample => 'Bagaimana untuk membuat sampel yang baik?';

  @override
  String get goodSampleInstructions =>
      '1. Pastikan anda berada di tempat yang tenang.\n2. Bercakap dengan jelas dan semula jadi.\n3. Pastikan peranti anda berada dalam kedudukan semula jadi di leher anda.\n\nSetelah dicipta, anda sentiasa boleh memperbaikinya atau membuatnya semula.';

  @override
  String get noDeviceConnectedUseMic => 'Tiada peranti disambungkan. Mikrofon telefon akan digunakan.';

  @override
  String get doItAgain => 'Buat lagi';

  @override
  String get listenToSpeechProfile => 'Dengar profil suara saya ➡️';

  @override
  String get recognizingOthers => 'Mengenali orang lain 👀';

  @override
  String get keepGoingGreat => 'Teruskan, anda melakukannya dengan baik';

  @override
  String get somethingWentWrongTryAgain => 'Sesuatu telah berlaku! Sila cuba lagi kemudian.';

  @override
  String get uploadingVoiceProfile => 'Memuat naik profil suara anda….';

  @override
  String get memorizingYourVoice => 'Mengingati suara anda…';

  @override
  String get personalizingExperience => 'Memperibadikan pengalaman anda…';

  @override
  String get keepSpeakingUntil100 => 'Teruskan bercakap sehingga mencapai 100%.';

  @override
  String get greatJobAlmostThere => 'Kerja yang baik, hampir siap';

  @override
  String get soCloseJustLittleMore => 'Sangat hampir, sedikit lagi';

  @override
  String get notificationFrequency => 'Kekerapan Pemberitahuan';

  @override
  String get controlNotificationFrequency => 'Kawal kekerapan Omi menghantar pemberitahuan proaktif kepada anda.';

  @override
  String get yourScore => 'Skor anda';

  @override
  String get dailyScoreBreakdown => 'Pecahan Skor Harian';

  @override
  String get todaysScore => 'Skor Hari Ini';

  @override
  String get tasksCompleted => 'Tugasan Selesai';

  @override
  String get completionRate => 'Kadar Penyelesaian';

  @override
  String get howItWorks => 'Bagaimana ia berfungsi';

  @override
  String get dailyScoreExplanation =>
      'Skor harian anda berdasarkan penyelesaian tugasan. Selesaikan tugasan anda untuk meningkatkan skor!';

  @override
  String get notificationFrequencyDescription =>
      'Kawal kekerapan Omi menghantar pemberitahuan dan peringatan proaktif kepada anda.';

  @override
  String get sliderOff => 'Mati';

  @override
  String get sliderMax => 'Maks.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Ringkasan dijana untuk $date';
  }

  @override
  String get failedToGenerateSummary =>
      'Gagal menjana ringkasan. Pastikan anda mempunyai perbualan untuk hari tersebut.';

  @override
  String get recap => 'Ringkasan';

  @override
  String deleteQuoted(String name) {
    return 'Padam \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Pindahkan $count perbualan ke:';
  }

  @override
  String get noFolder => 'Tiada folder';

  @override
  String get removeFromAllFolders => 'Alih keluar dari semua folder';

  @override
  String get searchAppsPlaceholder => 'Cari 1500+ Aplikasi';

  @override
  String get filters => 'Penapis';

  @override
  String get frequencyOff => 'Mati';

  @override
  String get frequencyMinimal => 'Minimum';

  @override
  String get frequencyLow => 'Rendah';

  @override
  String get frequencyBalanced => 'Seimbang';

  @override
  String get frequencyHigh => 'Tinggi';

  @override
  String get frequencyMaximum => 'Maksimum';

  @override
  String get frequencyDescOff => 'Tiada pemberitahuan proaktif';

  @override
  String get frequencyDescMinimal => 'Hanya perkara penting, lebih kurang 1–3 sehari';

  @override
  String get frequencyDescLow => 'Perkara penting sahaja, lebih kurang 3–5 sehari';

  @override
  String get frequencyDescBalanced => 'Cadangan berguna, lebih kurang 5–8 sehari';

  @override
  String get frequencyDescHigh => 'Lebih banyak cadangan, lebih kurang 6–9 sehari';

  @override
  String get frequencyDescMaximum => 'Setiap sambungan berguna, sehingga 9 sehari';

  @override
  String get clearChatQuestion => 'Padam sembang?';

  @override
  String get syncingMessages => 'Menyegerakkan mesej dengan pelayan…';

  @override
  String get chatAppsTitle => 'Aplikasi Sembang';

  @override
  String get selectApp => 'Pilih Aplikasi';

  @override
  String get noChatAppsEnabled => 'Tiada aplikasi sembang diaktifkan.\nKetik \"Aktifkan Aplikasi\" untuk menambah.';

  @override
  String get disable => 'Nyahaktif';

  @override
  String get photoLibrary => 'Pustaka Foto';

  @override
  String get chooseFile => 'Pilih Fail';

  @override
  String get connectAiAssistantsToYourData => 'Sambungkan pembantu AI ke data anda';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Jejaki matlamat peribadi anda di halaman utama';

  @override
  String get deleteRecording => 'Padam Rakaman';

  @override
  String get thisCannotBeUndone => 'Tindakan ini tidak boleh dibatalkan.';

  @override
  String get sdCard => 'Kad SD';

  @override
  String get fromSd => 'Dari SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Menyegerakkan';

  @override
  String get failedStatus => 'Gagal';

  @override
  String etaLabel(String time) {
    return 'Anggaran: $time';
  }

  @override
  String get phone => 'Telefon';

  @override
  String get cancelSync => 'Batal Segerak';

  @override
  String get cancelSyncMessage => 'Data yang sudah dimuat turun akan disimpan. Anda boleh sambung semula kemudian.';

  @override
  String get syncCancelled => 'Penyegerakan dibatalkan';

  @override
  String get deleteProcessedFiles => 'Padam Fail yang Diproses';

  @override
  String get processedFilesDeleted => 'Fail yang diproses telah dipadam';

  @override
  String get deviceNotResponding => 'Peranti tidak bertindak balas. Sila cuba lagi.';

  @override
  String get sdCardProcessing => 'Memproses Kad SD';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Memproses $count rakaman. Fail akan dipadam dari kad SD selepas itu.';
  }

  @override
  String get process => 'Proses';

  @override
  String get processingFailed => 'Pemprosesan Gagal';

  @override
  String get downloadingFromSdCard => 'Memuat turun dari Kad SD';

  @override
  String conversationsCreated(int count) {
    return '$count perbualan dicipta';
  }

  @override
  String get internetRequired => 'Internet diperlukan';

  @override
  String get processAudio => 'Proses Audio';

  @override
  String get start => 'Mula';

  @override
  String get noRecordings => 'Tiada Rakaman';

  @override
  String get audioFromOmiWillAppearHere => 'Audio dari peranti Omi anda akan muncul di sini';

  @override
  String get deleteProcessed => 'Padam yang Diproses';

  @override
  String get tryDifferentFilter => 'Cuba penapis yang berbeza';

  @override
  String get recordings => 'Rakaman';

  @override
  String get enableRemindersAccess => 'Sila aktifkan akses Peringatan dalam Tetapan untuk menggunakan Peringatan Apple';

  @override
  String todayAtTime(String time) {
    return 'Hari ini pada $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Semalam pada $time';
  }

  @override
  String get lessThanAMinute => 'Kurang dari seminit';

  @override
  String estimatedMinutes(int count) {
    return '~$count minit';
  }

  @override
  String estimatedHours(int count) {
    return '~$count jam';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Anggaran: $time berbaki';
  }

  @override
  String get summarizingConversation => 'Meringkaskan perbualan…\nIni mungkin mengambil beberapa saat';

  @override
  String get resummarizingConversation => 'Meringkaskan semula perbualan…\nIni mungkin mengambil beberapa saat';

  @override
  String get nothingInterestingRetry => 'Tiada yang menarik ditemui,\nmahu cuba lagi?';

  @override
  String get noSummaryForConversation => 'Tiada ringkasan\nuntuk perbualan ini.';

  @override
  String get unknownLocation => 'Lokasi tidak diketahui';

  @override
  String get couldNotLoadMap => 'Tidak dapat memuatkan peta';

  @override
  String get triggerConversationIntegration => 'Cetuskan integrasi penciptaan perbualan';

  @override
  String get webhookUrlNotSet => 'URL Webhook tidak ditetapkan';

  @override
  String get setWebhookUrlInSettings => 'Sila tetapkan URL webhook dalam tetapan pembangun untuk menggunakan ciri ini.';

  @override
  String get sendWebUrl => 'Hantar URL web';

  @override
  String get sendTranscript => 'Hantar transkrip';

  @override
  String get sendSummary => 'Hantar ringkasan';

  @override
  String get debugModeDetected => 'Mod nyahpepijat dikesan';

  @override
  String get performanceReduced => 'Prestasi mungkin berkurang';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Menutup secara automatik dalam $seconds saat';
  }

  @override
  String get modelRequired => 'Model diperlukan';

  @override
  String get downloadWhisperModel => 'Muat turun model whisper untuk menggunakan transkripsi pada peranti';

  @override
  String get deviceNotCompatible => 'Peranti anda tidak serasi dengan transkripsi pada peranti';

  @override
  String get deviceRequirements => 'Peranti anda tidak memenuhi keperluan untuk transkripsi Pada-Peranti.';

  @override
  String get willLikelyCrash => 'Mengaktifkan ini kemungkinan akan menyebabkan aplikasi ranap atau beku.';

  @override
  String get transcriptionSlowerLessAccurate => 'Transkripsi akan menjadi lebih perlahan dan kurang tepat.';

  @override
  String get proceedAnyway => 'Teruskan juga';

  @override
  String get olderDeviceDetected => 'Peranti Lama Dikesan';

  @override
  String get onDeviceSlower => 'Transkripsi pada-peranti mungkin lebih perlahan pada peranti ini.';

  @override
  String get batteryUsageHigher => 'Penggunaan bateri akan lebih tinggi daripada transkripsi awan.';

  @override
  String get considerOmiCloud => 'Pertimbangkan menggunakan Omi Cloud untuk prestasi yang lebih baik.';

  @override
  String get highResourceUsage => 'Penggunaan Sumber Tinggi';

  @override
  String get onDeviceIntensive => 'Transkripsi Pada-Peranti memerlukan pengiraan intensif.';

  @override
  String get batteryDrainIncrease => 'Penggunaan bateri akan meningkat dengan ketara.';

  @override
  String get deviceMayWarmUp => 'Peranti mungkin menjadi panas semasa penggunaan berpanjangan.';

  @override
  String get speedAccuracyLower => 'Kelajuan dan ketepatan mungkin lebih rendah daripada model Awan.';

  @override
  String get cloudProvider => 'Pembekal Awan';

  @override
  String get viewUsage => 'Lihat penggunaan';

  @override
  String get localProcessingInfo =>
      'Audio diproses secara tempatan. Berfungsi luar talian, lebih peribadi, tetapi menggunakan lebih banyak bateri.';

  @override
  String get model => 'Model';

  @override
  String get performanceWarning => 'Amaran Prestasi';

  @override
  String get largeModelWarning =>
      'Model ini besar dan mungkin menyebabkan aplikasi ranap atau berjalan sangat perlahan pada peranti mudah alih.\n\n\"small\" atau \"base\" disyorkan.';

  @override
  String get usingNativeIosSpeech => 'Menggunakan Pengecaman Pertuturan iOS Asli';

  @override
  String get noModelDownloadRequired =>
      'Enjin pertuturan asli peranti anda akan digunakan. Tiada muat turun model diperlukan.';

  @override
  String get modelReady => 'Model Sedia';

  @override
  String get redownload => 'Muat Turun Semula';

  @override
  String get doNotCloseApp => 'Sila jangan tutup aplikasi.';

  @override
  String get downloading => 'Memuat turun…';

  @override
  String get downloadModel => 'Muat turun model';

  @override
  String estimatedSize(String size) {
    return 'Anggaran Saiz: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Ruang Tersedia: $space';
  }

  @override
  String get notEnoughSpace => 'Amaran: Ruang tidak mencukupi!';

  @override
  String get download => 'Muat turun';

  @override
  String downloadError(String error) {
    return 'Ralat muat turun: $error';
  }

  @override
  String get cancelled => 'Dibatalkan';

  @override
  String get deviceNotCompatibleTitle => 'Peranti Tidak Serasi';

  @override
  String get deviceNotMeetRequirements => 'Peranti anda tidak memenuhi keperluan untuk transkripsi pada peranti.';

  @override
  String get transcriptionSlowerOnDevice => 'Transkripsi pada peranti mungkin lebih perlahan pada peranti ini.';

  @override
  String get computationallyIntensive => 'Transkripsi pada peranti adalah intensif dari segi pengiraan.';

  @override
  String get batteryDrainSignificantly => 'Pengurasan bateri akan meningkat dengan ketara.';

  @override
  String get audioProcessedLocally =>
      'Audio diproses secara tempatan. Berfungsi luar talian, lebih peribadi, tetapi menggunakan lebih banyak bateri.';

  @override
  String get languageLabel => 'Bahasa';

  @override
  String get modelLabel => 'Model';

  @override
  String get modelTooLargeWarning =>
      'Model ini besar dan mungkin menyebabkan aplikasi ranap atau berjalan sangat perlahan pada peranti mudah alih.\n\nsmall atau base disyorkan.';

  @override
  String get nativeEngineNoDownload =>
      'Enjin pertuturan asli peranti anda akan digunakan. Tiada muat turun model diperlukan.';

  @override
  String modelReadyWithName(String model) {
    return 'Model Sedia ($model)';
  }

  @override
  String get reDownload => 'Muat turun semula';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Memuat turun $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Menyediakan $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Ralat muat turun: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Anggaran Saiz: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Ruang Tersedia: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Transkripsi langsung Omi dibina untuk perbualan masa nyata dan menandakan siapa berkata apa.';

  @override
  String get reset => 'Set semula';

  @override
  String get useTemplateFrom => 'Gunakan templat dari';

  @override
  String get selectProviderTemplate => 'Pilih templat pembekal…';

  @override
  String get quicklyPopulateResponse => 'Isi dengan cepat dengan format respons pembekal yang diketahui';

  @override
  String get quicklyPopulateRequest => 'Isi dengan cepat dengan format permintaan pembekal yang diketahui';

  @override
  String get invalidJsonError => 'JSON Tidak Sah';

  @override
  String downloadModelWithName(String model) {
    return 'Muat turun Model ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Model: $model';
  }

  @override
  String get device => 'Peranti';

  @override
  String get chatAssistantsTitle => 'Pembantu Sembang';

  @override
  String get permissionReadConversations => 'Baca Perbualan';

  @override
  String get permissionReadMemories => 'Baca Kenangan';

  @override
  String get permissionReadTasks => 'Baca Tugas';

  @override
  String get permissionCreateConversations => 'Cipta Perbualan';

  @override
  String get permissionCreateMemories => 'Cipta Kenangan';

  @override
  String get permissionTypeAccess => 'Akses';

  @override
  String get permissionTypeCreate => 'Cipta';

  @override
  String get permissionTypeTrigger => 'Pencetus';

  @override
  String get permissionDescReadConversations => 'Aplikasi ini boleh mengakses perbualan anda.';

  @override
  String get permissionDescReadMemories => 'Aplikasi ini boleh mengakses kenangan anda.';

  @override
  String get permissionDescReadTasks => 'Aplikasi ini boleh mengakses tugas anda.';

  @override
  String get permissionDescCreateConversations => 'Aplikasi ini boleh mencipta perbualan baharu.';

  @override
  String get permissionDescCreateMemories => 'Aplikasi ini boleh mencipta kenangan baharu.';

  @override
  String get realtimeListening => 'Pendengaran Masa Nyata';

  @override
  String get setupCompleted => 'Selesai';

  @override
  String get pleaseSelectRating => 'Sila pilih penilaian';

  @override
  String get writeReviewOptional => 'Tulis ulasan (pilihan)';

  @override
  String get setupQuestionsIntro => 'Bantu kami memperbaiki Omi dengan menjawab beberapa soalan.  🫶 💜';

  @override
  String get setupQuestionProfession => '1. Apakah pekerjaan anda?';

  @override
  String get setupQuestionUsage => '2. Di mana anda bercadang menggunakan Omi anda?';

  @override
  String get setupQuestionAge => '3. Berapakah julat umur anda?';

  @override
  String get setupAnswerAllQuestions => 'Anda belum menjawab semua soalan lagi! 🥺';

  @override
  String get setupSkipHelp => 'Langkau, saya tidak mahu membantu :C';

  @override
  String get professionEntrepreneur => 'Usahawan';

  @override
  String get professionSoftwareEngineer => 'Jurutera Perisian';

  @override
  String get professionProductManager => 'Pengurus Produk';

  @override
  String get professionExecutive => 'Eksekutif';

  @override
  String get professionSales => 'Jualan';

  @override
  String get professionStudent => 'Pelajar';

  @override
  String get usageAtWork => 'Di tempat kerja';

  @override
  String get usageIrlEvents => 'Acara IRL';

  @override
  String get usageOnline => 'Dalam Talian';

  @override
  String get usageSocialSettings => 'Dalam Suasana Sosial';

  @override
  String get usageEverywhere => 'Di Mana-mana';

  @override
  String get customBackendUrlTitle => 'URL Backend Tersuai';

  @override
  String get backendUrlLabel => 'URL Backend';

  @override
  String get saveUrlButton => 'Simpan URL';

  @override
  String get enterBackendUrlError => 'Sila masukkan URL backend';

  @override
  String get urlMustEndWithSlashError => 'URL mesti berakhir dengan \"/\"';

  @override
  String get invalidUrlError => 'Sila masukkan URL yang sah';

  @override
  String get backendUrlSavedSuccess => 'URL backend berjaya disimpan!';

  @override
  String get signInTitle => 'Log Masuk';

  @override
  String get signInButton => 'Log Masuk';

  @override
  String get enterEmailError => 'Sila masukkan e-mel anda';

  @override
  String get invalidEmailError => 'Sila masukkan e-mel yang sah';

  @override
  String get enterPasswordError => 'Sila masukkan kata laluan anda';

  @override
  String get passwordMinLengthError => 'Kata laluan mestilah sekurang-kurangnya 8 aksara';

  @override
  String get signInSuccess => 'Log masuk berjaya!';

  @override
  String get alreadyHaveAccountLogin => 'Sudah mempunyai akaun? Log masuk';

  @override
  String get emailLabel => 'E-mel';

  @override
  String get passwordLabel => 'Kata laluan';

  @override
  String get createAccountTitle => 'Buat Akaun';

  @override
  String get nameLabel => 'Nama';

  @override
  String get repeatPasswordLabel => 'Ulang Kata Laluan';

  @override
  String get signUpButton => 'Daftar';

  @override
  String get enterNameError => 'Sila masukkan nama anda';

  @override
  String get passwordsDoNotMatch => 'Kata laluan tidak sepadan';

  @override
  String get signUpSuccess => 'Pendaftaran berjaya!';

  @override
  String get loadingKnowledgeGraph => 'Memuatkan Graf Pengetahuan…';

  @override
  String get noKnowledgeGraphYet => 'Tiada graf pengetahuan lagi';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Membina graf pengetahuan daripada kenangan…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Graf pengetahuan anda akan dibina secara automatik apabila anda mencipta kenangan baharu.';

  @override
  String get buildGraphButton => 'Bina Graf';

  @override
  String get checkOutMyMemoryGraph => 'Lihat graf memori saya!';

  @override
  String get getButton => 'Dapatkan';

  @override
  String openingApp(String appName) {
    return 'Membuka $appName…';
  }

  @override
  String get writeSomething => 'Tulis sesuatu';

  @override
  String get submitReply => 'Hantar Balasan';

  @override
  String get editYourReply => 'Edit Balasan Anda';

  @override
  String get replyToReview => 'Balas Ulasan';

  @override
  String get rateAndReviewThisApp => 'Nilai dan ulas aplikasi ini';

  @override
  String get noChangesInReview => 'Tiada perubahan dalam ulasan untuk dikemas kini.';

  @override
  String get cantRateWithoutInternet => 'Tidak boleh menilai aplikasi tanpa sambungan internet.';

  @override
  String get appAnalytics => 'Analitik Aplikasi';

  @override
  String get learnMoreLink => 'ketahui lebih lanjut';

  @override
  String get moneyEarned => 'Wang yang diperoleh';

  @override
  String get writeYourReply => 'Tulis balasan anda…';

  @override
  String get replySentSuccessfully => 'Balasan berjaya dihantar';

  @override
  String failedToSendReply(String error) {
    return 'Gagal menghantar balasan: $error';
  }

  @override
  String get send => 'Hantar';

  @override
  String starFilter(int count) {
    return '$count Bintang';
  }

  @override
  String get noReviewsFound => 'Tiada Ulasan Ditemui';

  @override
  String get editReply => 'Edit Balasan';

  @override
  String get reply => 'Balas';

  @override
  String starFilterLabel(int count) {
    return '$count bintang';
  }

  @override
  String get sharePublicLink => 'Kongsi Pautan Awam';

  @override
  String get connectedKnowledgeData => 'Data Pengetahuan Tersambung';

  @override
  String get enterName => 'Masukkan nama';

  @override
  String get goal => 'MATLAMAT';

  @override
  String get tapToTrackThisGoal => 'Ketik untuk menjejaki matlamat ini';

  @override
  String get tapToSetAGoal => 'Ketik untuk menetapkan matlamat';

  @override
  String get processedConversations => 'Perbualan yang Diproses';

  @override
  String get updatedConversations => 'Perbualan yang Dikemas Kini';

  @override
  String get newConversations => 'Perbualan Baharu';

  @override
  String get summaryTemplate => 'Templat Ringkasan';

  @override
  String get suggestedTemplates => 'Templat Dicadangkan';

  @override
  String get otherTemplates => 'Templat Lain';

  @override
  String get availableTemplates => 'Templat Tersedia';

  @override
  String get getCreative => 'Jadilah Kreatif';

  @override
  String get defaultLabel => 'Lalai';

  @override
  String get lastUsedLabel => 'Terakhir Digunakan';

  @override
  String get setDefaultApp => 'Tetapkan Aplikasi Lalai';

  @override
  String setDefaultAppContent(String appName) {
    return 'Tetapkan $appName sebagai aplikasi ringkasan lalai anda?\n\nAplikasi ini akan digunakan secara automatik untuk semua ringkasan perbualan pada masa hadapan.';
  }

  @override
  String get setDefaultButton => 'Tetapkan Lalai';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName ditetapkan sebagai aplikasi ringkasan lalai';
  }

  @override
  String get createCustomTemplate => 'Cipta Templat Tersuai';

  @override
  String get allTemplates => 'Semua Templat';

  @override
  String failedToInstallApp(String appName) {
    return 'Gagal memasang $appName. Sila cuba lagi.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Ralat memasang $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Tag Pembicara $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Orang dengan nama ini sudah wujud.';

  @override
  String get selectYouFromList => 'Untuk menandai diri sendiri, sila pilih \"Anda\" dari senarai.';

  @override
  String get enterPersonsName => 'Masukkan Nama Orang';

  @override
  String get addPerson => 'Tambah Orang';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Tag segmen lain dari pembicara ini ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Tag segmen lain';

  @override
  String get managePeople => 'Urus Orang';

  @override
  String get shareViaSms => 'Kongsi melalui SMS';

  @override
  String get selectContactsToShareSummary => 'Pilih kenalan untuk berkongsi ringkasan perbualan anda';

  @override
  String get searchContactsHint => 'Cari kenalan';

  @override
  String contactsSelectedCount(int count) {
    return '$count dipilih';
  }

  @override
  String get clearAllSelection => 'Kosongkan semua';

  @override
  String get selectContactsToShare => 'Pilih kenalan untuk dikongsi';

  @override
  String shareWithContactCount(int count) {
    return 'Kongsi dengan $count kenalan';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Kongsi dengan $count kenalan';
  }

  @override
  String get contactsPermissionRequired => 'Kebenaran kenalan diperlukan';

  @override
  String get contactsPermissionRequiredForSms => 'Kebenaran kenalan diperlukan untuk berkongsi melalui SMS';

  @override
  String get grantContactsPermissionForSms => 'Sila berikan kebenaran kenalan untuk berkongsi melalui SMS';

  @override
  String get noContactsWithPhoneNumbers => 'Tiada kenalan dengan nombor telefon ditemui';

  @override
  String get noContactsMatchSearch => 'Tiada kenalan yang sepadan dengan carian anda';

  @override
  String get failedToLoadContacts => 'Gagal memuatkan kenalan';

  @override
  String get failedToPrepareConversationForSharing => 'Gagal menyediakan perbualan untuk dikongsi. Sila cuba lagi.';

  @override
  String get couldNotOpenSmsApp => 'Tidak dapat membuka aplikasi SMS. Sila cuba lagi.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Inilah yang baru kita bincangkan: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item disalin ke papan keratan';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Menyambung ke $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Sambung ke $deviceName';
  }

  @override
  String get recordingDetails => 'Butiran Rakaman';

  @override
  String get storageLocationSdCard => 'Kad SD';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Telefon';

  @override
  String get storageLocationPhoneMemory => 'Telefon (Memori)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Disimpan di $deviceName';
  }

  @override
  String get transferring => 'Memindahkan…';

  @override
  String get transferRequired => 'Pemindahan Diperlukan';

  @override
  String get downloadingAudioFromSdCard => 'Memuat turun audio dari kad SD peranti anda';

  @override
  String get transferRequiredDescription =>
      'Rakaman ini disimpan di kad SD peranti anda. Pindahkan ke telefon anda untuk memainkan semula.';

  @override
  String get cancelTransfer => 'Batal Pemindahan';

  @override
  String get transferToPhone => 'Pindah ke Telefon';

  @override
  String get privateAndSecureOnDevice => 'Disimpan pada telefon ini';

  @override
  String get recordingInfo => 'Maklumat Rakaman';

  @override
  String get transferInProgress => 'Pemindahan sedang berjalan…';

  @override
  String get shareRecording => 'Kongsi Rakaman';

  @override
  String get deleteRecordingConfirmation => 'Tindakan ini tidak boleh dibatalkan.';

  @override
  String get recordingIdLabel => 'ID Rakaman';

  @override
  String get dateTimeLabel => 'Tarikh & Masa';

  @override
  String get durationLabel => 'Tempoh';

  @override
  String get audioFormatLabel => 'Format Audio';

  @override
  String get storageLocationLabel => 'Lokasi Penyimpanan';

  @override
  String get estimatedSizeLabel => 'Anggaran Saiz';

  @override
  String get deviceModelLabel => 'Model Peranti';

  @override
  String get deviceIdLabel => 'ID Peranti';

  @override
  String get statusLabel => 'Status';

  @override
  String get statusProcessed => 'Diproses';

  @override
  String get statusUnprocessed => 'Belum Diproses';

  @override
  String get transferCompleteMessage => 'Pemindahan selesai! Anda kini boleh memainkan rakaman ini.';

  @override
  String transferFailedMessage(String error) {
    return 'Pemindahan gagal: $error';
  }

  @override
  String get transferCancelled => 'Pemindahan dibatalkan';

  @override
  String get bluetoothSyncEnabled => 'Penyegerakan Bluetooth diaktifkan';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s melalui BLE';

  @override
  String get bluetoothMethodDescription =>
      'Menggunakan sambungan Bluetooth Low Energy standard. Lebih perlahan tetapi tidak menjejaskan sambungan WiFi anda.';

  @override
  String get selected => 'Dipilih';

  @override
  String get selectOption => 'Pilih';

  @override
  String get lowBatteryAlertTitle => 'Amaran Bateri Lemah';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Bateri anda berada di $level%. Masa untuk mengecas semula! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi telah dicas penuh';

  @override
  String get batteryFullyChargedBody => 'Peranti Omi anda telah dicas sepenuhnya. Anda boleh mencabutnya!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Peranti Omi Anda Terputus';

  @override
  String get deviceDisconnectedNotificationBody => 'Sila sambung semula untuk terus menggunakan Omi.';

  @override
  String get firmwareUpdateAvailable => 'Kemas Kini Firmware Tersedia';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Kemas kini firmware baharu ($version) tersedia untuk peranti Omi anda. Adakah anda mahu mengemas kini sekarang?';
  }

  @override
  String get later => 'Nanti';

  @override
  String get appDeletedSuccessfully => 'Apl berjaya dipadam';

  @override
  String get appDeleteFailed => 'Gagal memadam apl. Sila cuba lagi kemudian.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Keterlihatan apl berjaya ditukar. Ia mungkin mengambil masa beberapa minit untuk dikemas kini.';

  @override
  String get errorActivatingAppIntegration =>
      'Ralat mengaktifkan apl. Jika ini adalah apl integrasi, pastikan persediaan telah selesai.';

  @override
  String get errorUpdatingAppStatus => 'Ralat berlaku semasa mengemas kini status apl.';

  @override
  String get calculatingETA => 'Mengira…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Kira-kira $minutes minit lagi';
  }

  @override
  String get aboutAMinuteRemaining => 'Kira-kira satu minit lagi';

  @override
  String get almostDone => 'Hampir selesai…';

  @override
  String get omiSays => 'Omi berkata';

  @override
  String get analyzingYourData => 'Menganalisis data anda…';

  @override
  String migratingToProtection(String level) {
    return 'Berpindah ke perlindungan $level…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Tiada data untuk dipindahkan. Memmuktamadkan…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Memindahkan $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Semua objek telah dipindahkan. Memmuktamadkan…';

  @override
  String get migrationErrorOccurred => 'Ralat berlaku semasa pemindahan. Sila cuba lagi.';

  @override
  String get migrationComplete => 'Pemindahan selesai!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Data anda kini dilindungi dengan tetapan $level yang baharu.';
  }

  @override
  String get chatsLowercase => 'sembang';

  @override
  String get dataLowercase => 'data';

  @override
  String get fallNotificationTitle => 'Aduh';

  @override
  String get fallNotificationBody => 'Adakah anda jatuh?';

  @override
  String get importantConversationTitle => 'Perbualan Penting';

  @override
  String get importantConversationBody =>
      'Anda baru sahaja melakukan perbualan penting. Ketik untuk berkongsi ringkasan.';

  @override
  String get templateName => 'Nama Templat';

  @override
  String get templateNameHint => 'cth. Pengekstrak Tugas Mesyuarat';

  @override
  String get nameMustBeAtLeast3Characters => 'Nama mesti sekurang-kurangnya 3 aksara';

  @override
  String get conversationPromptHint =>
      'cth., Ekstrak tugas, keputusan yang dibuat, dan perkara utama dari perbualan yang diberikan.';

  @override
  String get pleaseEnterAppPrompt => 'Sila masukkan prompt untuk aplikasi anda';

  @override
  String get promptMustBeAtLeast10Characters => 'Prompt mesti sekurang-kurangnya 10 aksara';

  @override
  String get anyoneCanDiscoverTemplate => 'Sesiapa sahaja boleh menemui templat anda';

  @override
  String get onlyYouCanUseTemplate => 'Hanya anda boleh menggunakan templat ini';

  @override
  String get generatingDescription => 'Menjana penerangan…';

  @override
  String get creatingAppIcon => 'Mencipta ikon aplikasi…';

  @override
  String get installingApp => 'Memasang aplikasi…';

  @override
  String get appCreatedAndInstalled => 'Aplikasi dicipta dan dipasang!';

  @override
  String get appCreatedSuccessfully => 'Aplikasi berjaya dicipta!';

  @override
  String get failedToCreateApp => 'Gagal mencipta aplikasi. Sila cuba lagi.';

  @override
  String get addAppSelectCoreCapability => 'Sila pilih satu lagi keupayaan teras untuk aplikasi anda';

  @override
  String get addAppSelectPaymentPlan => 'Sila pilih pelan pembayaran dan masukkan harga untuk aplikasi anda';

  @override
  String get addAppSelectCapability => 'Sila pilih sekurang-kurangnya satu keupayaan untuk aplikasi anda';

  @override
  String get addAppSelectLogo => 'Sila pilih logo untuk aplikasi anda';

  @override
  String get addAppEnterChatPrompt => 'Sila masukkan prompt sembang untuk aplikasi anda';

  @override
  String get addAppEnterConversationPrompt => 'Sila masukkan prompt perbualan untuk aplikasi anda';

  @override
  String get addAppSelectTriggerEvent => 'Sila pilih peristiwa pencetus untuk aplikasi anda';

  @override
  String get addAppEnterWebhookUrl => 'Sila masukkan URL webhook untuk aplikasi anda';

  @override
  String get addAppSelectCategory => 'Sila pilih kategori untuk aplikasi anda';

  @override
  String get addAppFillRequiredFields => 'Sila isi semua medan yang diperlukan dengan betul';

  @override
  String get addAppUpdatedSuccess => 'Aplikasi berjaya dikemas kini 🚀';

  @override
  String get addAppUpdateFailed => 'Kemas kini gagal. Sila cuba lagi nanti';

  @override
  String get addAppSubmittedSuccess => 'Aplikasi berjaya dihantar 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Ralat membuka pemilih fail: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Ralat memilih imej: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Kebenaran foto ditolak. Sila benarkan akses kepada foto';

  @override
  String get addAppErrorSelectingImageRetry => 'Ralat memilih imej. Sila cuba lagi.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Ralat memilih lakaran kecil: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Ralat memilih lakaran kecil. Sila cuba lagi.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Keupayaan lain tidak boleh dipilih dengan Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona tidak boleh dipilih dengan keupayaan lain';

  @override
  String get paymentFailedToFetchCountries => 'Gagal mendapatkan negara yang disokong. Sila cuba lagi nanti.';

  @override
  String get paymentFailedToSetDefault => 'Gagal menetapkan kaedah pembayaran lalai. Sila cuba lagi nanti.';

  @override
  String get paymentFailedToSavePaypal => 'Gagal menyimpan butiran PayPal. Sila cuba lagi nanti.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Aktif';

  @override
  String get paymentStatusConnected => 'Disambungkan';

  @override
  String get paymentStatusNotConnected => 'Tidak Disambungkan';

  @override
  String get paymentAppCost => 'Kos Aplikasi';

  @override
  String get paymentEnterValidAmount => 'Sila masukkan jumlah yang sah';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Sila masukkan jumlah lebih daripada 0';

  @override
  String get paymentPlan => 'Pelan Pembayaran';

  @override
  String get paymentNoneSelected => 'Tiada Dipilih';

  @override
  String get aiGenPleaseEnterDescription => 'Sila masukkan penerangan untuk aplikasi anda';

  @override
  String get aiGenCreatingAppIcon => 'Mencipta ikon aplikasi…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Ralat berlaku: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Aplikasi berjaya dicipta!';

  @override
  String get aiGenFailedToCreateApp => 'Gagal mencipta aplikasi';

  @override
  String get aiGenErrorWhileCreatingApp => 'Ralat berlaku semasa mencipta aplikasi';

  @override
  String get aiGenFailedToGenerateApp => 'Gagal menjana aplikasi. Sila cuba lagi.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Gagal menjana semula ikon';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Sila jana aplikasi terlebih dahulu';

  @override
  String get nextButton => 'Seterusnya';

  @override
  String get connectOmiDevice => 'Sambung Peranti Omi';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Anda sedang menukar Pelan Tanpa Had anda ke $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Naik taraf dijadualkan! Pelan bulanan anda diteruskan sehingga akhir tempoh bil anda.';

  @override
  String get couldNotSchedulePlanChange => 'Tidak dapat menjadualkan perubahan pelan. Sila cuba lagi.';

  @override
  String get subscriptionReactivatedDefault =>
      'Langganan anda telah diaktifkan semula! Tiada caj sekarang - anda akan dibilkan pada kadar baharu pada tempoh pengebilan seterusnya.';

  @override
  String get subscriptionSuccessfulCharged => 'Langganan berjaya! Anda telah dicaj untuk tempoh pengebilan baharu.';

  @override
  String get couldNotProcessSubscription => 'Tidak dapat memproses langganan. Sila cuba lagi.';

  @override
  String get couldNotLaunchUpgradePage => 'Tidak dapat membuka halaman naik taraf. Sila cuba lagi.';

  @override
  String get transcriptionJsonPlaceholder => 'Tampal konfigurasi JSON anda di sini…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Ralat membuka pemilih fail: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Ralat: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Perbualan berjaya digabungkan';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count perbualan berjaya digabungkan';
  }

  @override
  String get actionItemReminderTitle => 'Peringatan Omi';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName terputus';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Sila sambung semula untuk terus menggunakan $deviceName anda.';
  }

  @override
  String get onboardingSignIn => 'Log masuk';

  @override
  String get onboardingYourName => 'Nama anda';

  @override
  String get onboardingLanguage => 'Bahasa';

  @override
  String get onboardingPermissions => 'Kebenaran';

  @override
  String get onboardingComplete => 'Selesai';

  @override
  String get onboardingWelcomeToOmi => 'Selamat datang ke Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Ceritakan tentang diri anda';

  @override
  String get onboardingYoureAllSet => 'Anda sudah sedia';

  @override
  String get searchTranscriptOrSummary => 'Cari dalam transkrip atau ringkasan';

  @override
  String get appNotAvailable => 'Oops! Nampaknya aplikasi yang anda cari tidak tersedia.';

  @override
  String get failedToConnectTodoist => 'Gagal menyambung ke Todoist';

  @override
  String get failedToConnectAsana => 'Gagal menyambung ke Asana';

  @override
  String get failedToConnectGoogleTasks => 'Gagal menyambung ke Google Tasks';

  @override
  String get failedToConnectClickUp => 'Gagal menyambung ke ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Gagal menyambung ke $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Berjaya disambungkan ke Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Gagal menyambung ke Todoist. Sila cuba lagi.';

  @override
  String get successfullyConnectedAsana => 'Berjaya disambungkan ke Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Gagal menyambung ke Asana. Sila cuba lagi.';

  @override
  String get successfullyConnectedGoogleTasks => 'Berjaya disambungkan ke Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Gagal menyambung ke Google Tasks. Sila cuba lagi.';

  @override
  String get successfullyConnectedClickUp => 'Berjaya disambungkan ke ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Gagal menyambung ke ClickUp. Sila cuba lagi.';

  @override
  String get successfullyConnectedNotion => 'Berjaya disambungkan ke Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Gagal memuat semula status sambungan Notion.';

  @override
  String get successfullyConnectedGoogle => 'Berjaya disambungkan ke Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Gagal memuat semula status sambungan Google.';

  @override
  String get successfullyConnectedWhoop => 'Berjaya disambungkan ke Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Gagal memuat semula status sambungan Whoop.';

  @override
  String get successfullyConnectedGitHub => 'Berjaya disambungkan ke GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Gagal memuat semula status sambungan GitHub.';

  @override
  String get authFailedToSignInWithGoogle => 'Gagal log masuk dengan Google, sila cuba lagi.';

  @override
  String get authenticationFailed => 'Pengesahan gagal. Sila cuba lagi.';

  @override
  String get authFailedToSignInWithApple => 'Gagal log masuk dengan Apple, sila cuba lagi.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Log masuk dengan Apple tidak berjaya. Cuba lagi atau teruskan dengan Google.';

  @override
  String get authFailedToRetrieveToken => 'Gagal mendapatkan token Firebase, sila cuba lagi.';

  @override
  String get authUnexpectedErrorFirebase => 'Ralat tidak dijangka semasa log masuk, ralat Firebase, sila cuba lagi.';

  @override
  String get authUnexpectedError => 'Ralat tidak dijangka semasa log masuk, sila cuba lagi';

  @override
  String get accountSignInMethods => 'Kaedah log masuk';

  @override
  String get accountAddSignInMethod => 'Tambah kaedah log masuk';

  @override
  String get accountAddSignInMethodDetails =>
      'Tambah cara untuk log masuk ke akaun Omi ini. Pelan, rakaman dan penyepaduan anda kekal dalam akaun ini.';

  @override
  String get accountSignInConflictTitle => 'Kaedah log masuk ini milik akaun lain';

  @override
  String get accountSignInConflictDetails =>
      'Anda masih dilog masuk ke akaun ini. Setiap akaun Omi mengekalkan pelan, rakaman dan penyepaduannya sendiri.';

  @override
  String get accountSignInMethodAdded => 'Kaedah log masuk ditambah';

  @override
  String get authFailedToLinkGoogle => 'Gagal memautkan dengan Google, sila cuba lagi.';

  @override
  String get authFailedToLinkApple => 'Gagal memautkan dengan Apple, sila cuba lagi.';

  @override
  String get onboardingBluetoothRequired => 'Kebenaran Bluetooth diperlukan untuk menyambung ke peranti anda.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Kebenaran Bluetooth ditolak. Sila berikan kebenaran dalam Keutamaan Sistem.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Status kebenaran Bluetooth: $status. Sila semak Keutamaan Sistem.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Gagal menyemak kebenaran Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Kebenaran pemberitahuan ditolak. Sila berikan kebenaran dalam Keutamaan Sistem.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Kebenaran pemberitahuan ditolak. Sila berikan kebenaran dalam Keutamaan Sistem > Pemberitahuan.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Status kebenaran pemberitahuan: $status. Sila semak Keutamaan Sistem.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Gagal menyemak kebenaran pemberitahuan: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Sila berikan kebenaran lokasi dalam Tetapan > Privasi & Keselamatan > Perkhidmatan Lokasi';

  @override
  String get onboardingMicrophoneRequired => 'Kebenaran mikrofon diperlukan untuk merakam.';

  @override
  String get onboardingMicrophoneDenied =>
      'Kebenaran mikrofon ditolak. Sila berikan kebenaran dalam Keutamaan Sistem > Privasi & Keselamatan > Mikrofon.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Status kebenaran mikrofon: $status. Sila semak Keutamaan Sistem.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Gagal menyemak kebenaran mikrofon: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Kebenaran tangkapan skrin diperlukan untuk merakam audio sistem.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Kebenaran tangkapan skrin ditolak. Sila berikan kebenaran dalam Keutamaan Sistem > Privasi & Keselamatan > Rakaman Skrin.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Status kebenaran tangkapan skrin: $status. Sila semak Keutamaan Sistem.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Gagal menyemak kebenaran tangkapan skrin: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'Kebenaran kebolehcapaian diperlukan untuk mengesan mesyuarat pelayar.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Status kebenaran kebolehcapaian: $status. Sila semak Keutamaan Sistem.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Gagal menyemak kebenaran kebolehcapaian: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Tangkapan kamera tidak tersedia di platform ini';

  @override
  String get msgCameraPermissionDenied => 'Kebenaran kamera ditolak. Sila benarkan akses kepada kamera';

  @override
  String msgCameraAccessError(String error) {
    return 'Ralat mengakses kamera: $error';
  }

  @override
  String get msgPhotoError => 'Ralat mengambil gambar. Sila cuba lagi.';

  @override
  String get msgMaxImagesLimit => 'Anda hanya boleh memilih sehingga 4 imej';

  @override
  String msgFilePickerError(String error) {
    return 'Ralat membuka pemilih fail: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Ralat memilih imej: $error';
  }

  @override
  String get msgPhotosPermissionDenied => 'Kebenaran foto ditolak. Sila benarkan akses kepada foto untuk memilih imej';

  @override
  String get msgSelectImagesGenericError => 'Ralat memilih imej. Sila cuba lagi.';

  @override
  String get msgMaxFilesLimit => 'Anda hanya boleh memilih sehingga 4 fail';

  @override
  String msgSelectFilesError(String error) {
    return 'Ralat memilih fail: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Ralat memilih fail. Sila cuba lagi.';

  @override
  String get msgUploadFileFailed => 'Gagal memuat naik fail, sila cuba lagi kemudian';

  @override
  String get msgReadingMemories => 'Membaca kenangan anda…';

  @override
  String get msgLearningMemories => 'Belajar dari kenangan anda…';

  @override
  String get msgUploadAttachedFileFailed => 'Gagal memuat naik fail yang dilampirkan.';

  @override
  String captureRecordingError(String error) {
    return 'Ralat berlaku semasa rakaman: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Rakaman dihentikan: $reason. Anda mungkin perlu menyambung semula paparan luaran atau mulakan semula rakaman.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Kebenaran mikrofon diperlukan';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Berikan kebenaran mikrofon dalam Keutamaan Sistem';

  @override
  String get captureScreenRecordingPermissionRequired => 'Kebenaran rakaman skrin diperlukan';

  @override
  String get captureDisplayDetectionFailed => 'Pengesanan paparan gagal. Rakaman dihentikan.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'URL webhook bait audio tidak sah';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'URL webhook transkripsi masa nyata tidak sah';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'URL webhook perbualan dicipta tidak sah';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'URL webhook ringkasan harian tidak sah';

  @override
  String get devModeSettingsSaved => 'Tetapan disimpan!';

  @override
  String get voiceFailedToTranscribe => 'Gagal mentranskrip audio';

  @override
  String get pdfTranscriptExport => 'Eksport Transkrip';

  @override
  String get pdfConversationExport => 'Eksport Perbualan';

  @override
  String pdfTitleLabel(String title) {
    return 'Tajuk: $title';
  }

  @override
  String get conversationNewIndicator => 'Baharu';

  @override
  String conversationPhotosCount(int count) {
    return '$count foto';
  }

  @override
  String get mergingStatus => 'Menggabungkan…';

  @override
  String timeSecsSingular(int count) {
    return '$count saat';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count saat';
  }

  @override
  String timeMinSingular(int count) {
    return '$count minit';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count minit';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins minit $secs saat';
  }

  @override
  String timeHourSingular(int count) {
    return '$count jam';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count jam';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours jam $mins minit';
  }

  @override
  String timeDaySingular(int count) {
    return '$count hari';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count hari';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days hari $hours jam';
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
    return '${count}j';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '${hours}j ${mins}m';
  }

  @override
  String get moveToFolder => 'Pindah ke Folder';

  @override
  String get noFoldersAvailable => 'Tiada folder tersedia';

  @override
  String get newFolder => 'Folder Baharu';

  @override
  String get color => 'Warna';

  @override
  String get waitingForDevice => 'Menunggu peranti…';

  @override
  String get saySomething => 'Katakan sesuatu…';

  @override
  String get initialisingSystemAudio => 'Memulakan Audio Sistem';

  @override
  String get stopRecording => 'Hentikan Rakaman';

  @override
  String get continueRecording => 'Teruskan Rakaman';

  @override
  String get initialisingRecorder => 'Memulakan Perakam';

  @override
  String get pauseRecording => 'Jeda Rakaman';

  @override
  String get resumeRecording => 'Sambung Rakaman';

  @override
  String get noDailyRecapsYet => 'Belum ada ringkasan harian';

  @override
  String get dailyRecapsDescription => 'Ringkasan harian anda akan muncul di sini setelah dijana';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Jurang masa besar dikesan ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Jurang masa besar dikesan ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health tidak tersedia pada peranti ini';

  @override
  String get downloadAudio => 'Muat turun Audio';

  @override
  String get audioDownloadSuccess => 'Audio berjaya dimuat turun';

  @override
  String get audioDownloadFailed => 'Gagal memuat turun audio';

  @override
  String get downloadingAudio => 'Memuat turun audio…';

  @override
  String get shareAudio => 'Kongsi Audio';

  @override
  String get preparingAudio => 'Menyediakan Audio';

  @override
  String get gettingAudioFiles => 'Mendapatkan fail audio…';

  @override
  String get downloadingAudioProgress => 'Memuat turun Audio';

  @override
  String get processingAudio => 'Memproses Audio';

  @override
  String get combiningAudioFiles => 'Menggabungkan fail audio…';

  @override
  String get audioReady => 'Audio Sedia';

  @override
  String get openingShareSheet => 'Membuka helaian perkongsian…';

  @override
  String get audioShareFailed => 'Perkongsian Gagal';

  @override
  String get dailyRecaps => 'Ringkasan Harian';

  @override
  String get removeFilter => 'Alih Keluar Penapis';

  @override
  String get categoryConversationAnalysis => 'Analisis Perbualan';

  @override
  String get categoryHealth => 'Kesihatan';

  @override
  String get categoryEducation => 'Pendidikan';

  @override
  String get categoryCommunication => 'Komunikasi';

  @override
  String get categoryEmotionalSupport => 'Sokongan Emosi';

  @override
  String get categoryProductivity => 'Produktiviti';

  @override
  String get categoryEntertainment => 'Hiburan';

  @override
  String get categoryFinancial => 'Kewangan';

  @override
  String get categoryTravel => 'Perjalanan';

  @override
  String get categorySafety => 'Keselamatan';

  @override
  String get categoryShopping => 'Membeli-belah';

  @override
  String get categorySocial => 'Sosial';

  @override
  String get categoryNews => 'Berita';

  @override
  String get categoryUtilities => 'Utiliti';

  @override
  String get categoryOther => 'Lain-lain';

  @override
  String get capabilityChat => 'Sembang';

  @override
  String get capabilityConversations => 'Perbualan';

  @override
  String get capabilityExternalIntegration => 'Integrasi Luaran';

  @override
  String get capabilityNotification => 'Pemberitahuan';

  @override
  String get triggerAudioBytes => 'Bait Audio';

  @override
  String get triggerConversationCreation => 'Penciptaan Perbualan';

  @override
  String get triggerTranscriptProcessed => 'Transkrip Diproses';

  @override
  String get actionCreateConversations => 'Cipta perbualan';

  @override
  String get actionCreateMemories => 'Cipta kenangan';

  @override
  String get actionReadConversations => 'Baca perbualan';

  @override
  String get actionReadMemories => 'Baca kenangan';

  @override
  String get actionReadTasks => 'Baca tugas';

  @override
  String get scopeUserName => 'Nama Pengguna';

  @override
  String get scopeUserFacts => 'Fakta Pengguna';

  @override
  String get scopeUserConversations => 'Perbualan Pengguna';

  @override
  String get scopeUserChat => 'Sembang Pengguna';

  @override
  String get capabilitySummary => 'Ringkasan';

  @override
  String get capabilityFeatured => 'Pilihan';

  @override
  String get capabilityTasks => 'Tugas';

  @override
  String get capabilityIntegrations => 'Integrasi';

  @override
  String get categoryProductivityLifestyle => 'Produktiviti & Gaya Hidup';

  @override
  String get categorySocialEntertainment => 'Sosial & Hiburan';

  @override
  String get categoryProductivityTools => 'Alat Produktiviti';

  @override
  String get categoryPersonalWellness => 'Kesejahteraan Peribadi';

  @override
  String get rating => 'Penilaian';

  @override
  String get categories => 'Kategori';

  @override
  String get sortBy => 'Isih';

  @override
  String get highestRating => 'Penilaian tertinggi';

  @override
  String get lowestRating => 'Penilaian terendah';

  @override
  String get resetFilters => 'Set semula penapis';

  @override
  String get applyFilters => 'Guna penapis';

  @override
  String get mostInstalls => 'Paling banyak dipasang';

  @override
  String get couldNotOpenUrl => 'Tidak dapat membuka URL. Sila cuba lagi.';

  @override
  String get newTask => 'Tugas baru';

  @override
  String get viewAll => 'Lihat semua';

  @override
  String get expand => 'Kembangkan';

  @override
  String get addTask => 'Tambah tugas';

  @override
  String get addMcpServer => 'Tambah pelayan MCP';

  @override
  String get connectExternalAiTools => 'Sambungkan alat AI luaran';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return '$count alat berjaya disambungkan';
  }

  @override
  String get mcpSignInNeeded => 'Sambungan ini memerlukan log masuk baharu.';

  @override
  String get mcpConnectionFailed => 'Gagal menyambung ke pelayan MCP';

  @override
  String get authorizingMcpServer => 'Memberi kebenaran…';

  @override
  String get whereDidYouHearAboutOmi => 'Bagaimana anda tahu tentang kami?';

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
  String get friendWordOfMouth => 'Rakan';

  @override
  String get otherSource => 'Lain-lain';

  @override
  String get pleaseSpecify => 'Sila nyatakan';

  @override
  String get event => 'Acara';

  @override
  String get coworker => 'Rakan sekerja';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Fail audio tidak tersedia untuk dimainkan';

  @override
  String get audioPlaybackFailed => 'Tidak dapat memainkan audio. Fail mungkin rosak atau hilang.';

  @override
  String get connectionGuide => 'Panduan Sambungan';

  @override
  String get iveDoneThis => 'Saya sudah buat ini';

  @override
  String get pairNewDevice => 'Pasangkan peranti baru';

  @override
  String get dontSeeYourDevice => 'Tidak nampak peranti anda?';

  @override
  String get reportAnIssue => 'Laporkan masalah';

  @override
  String get pairingTitleOmi => 'Hidupkan Omi';

  @override
  String get pairingDescOmi =>
      'Tekan butang sehingga Omi bergetar. Lampu merah bermakna peranti dihidupkan dan sedia untuk dipasangkan.';

  @override
  String get pairingTitleOmiDevkit => 'Letakkan Omi DevKit dalam Mod Berpasangan';

  @override
  String get pairingDescOmiDevkit =>
      'Tekan butang sekali untuk menghidupkan. LED akan berkelip ungu dalam mod berpasangan.';

  @override
  String get pairingTitleOmiGlass => 'Hidupkan Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Tekan dan tahan butang sisi selama 3 saat untuk menghidupkan.';

  @override
  String get pairingTitlePlaudNote => 'Letakkan Plaud Note dalam Mod Berpasangan';

  @override
  String get pairingDescPlaudNote =>
      'Tekan dan tahan butang sisi selama 2 saat. LED merah akan berkelip apabila sedia untuk berpasangan.';

  @override
  String get pairingTitleBee => 'Letakkan Bee dalam Mod Berpasangan';

  @override
  String get pairingDescBee => 'Tekan butang 5 kali berturut-turut. Lampu akan mula berkelip biru dan hijau.';

  @override
  String get pairingTitleLimitless => 'Letakkan Limitless dalam Mod Berpasangan';

  @override
  String get pairingDescLimitless =>
      'Apabila sebarang lampu kelihatan, tekan sekali kemudian tekan dan tahan sehingga peranti menunjukkan lampu merah jambu, kemudian lepaskan.';

  @override
  String get pairingTitleFriendPendant => 'Letakkan Friend Pendant dalam Mod Berpasangan';

  @override
  String get pairingDescFriendPendant =>
      'Tekan butang pada loket untuk menghidupkannya. Ia akan memasuki mod berpasangan secara automatik.';

  @override
  String get pairingTitleFieldy => 'Letakkan Fieldy dalam Mod Berpasangan';

  @override
  String get pairingDescFieldy => 'Tekan dan tahan peranti sehingga lampu muncul untuk menghidupkannya.';

  @override
  String get pairingTitleAppleWatch => 'Sambungkan Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Pasang dan buka aplikasi Omi pada Apple Watch anda, kemudian ketik Sambung dalam aplikasi.';

  @override
  String get pairingTitleNeoOne => 'Letakkan Neo One dalam Mod Berpasangan';

  @override
  String get pairingDescNeoOne => 'Tekan dan tahan butang kuasa sehingga LED berkelip. Peranti akan boleh ditemui.';

  @override
  String get downloadingFromDevice => 'Memuat turun dari peranti';

  @override
  String get reconnectingToInternet => 'Menyambung semula ke internet…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Memuat naik $current daripada $total';
  }

  @override
  String get processingOnServer => 'Memproses di pelayan…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Memproses… $current/$total segmen';
  }

  @override
  String get processedStatus => 'Diproses';

  @override
  String get corruptedStatus => 'Rosak';

  @override
  String nPending(int count) {
    return '$count belum selesai';
  }

  @override
  String nProcessed(int count) {
    return '$count diproses';
  }

  @override
  String get synced => 'Disegerakkan';

  @override
  String get noPendingRecordings => 'Tiada rakaman yang belum selesai';

  @override
  String get noProcessedRecordings => 'Belum ada rakaman yang diproses';

  @override
  String get pending => 'Belum selesai';

  @override
  String whatsNewInVersion(String version) {
    return 'Apa yang Baharu dalam $version';
  }

  @override
  String get addToYourTaskList => 'Tambah ke senarai tugas anda?';

  @override
  String get failedToCreateShareLink => 'Gagal membuat pautan kongsi';

  @override
  String get deleteGoal => 'Padam Matlamat';

  @override
  String get deviceUpToDate => 'Peranti anda sudah dikemas kini';

  @override
  String get wifiConfiguration => 'Konfigurasi WiFi';

  @override
  String get wifiConfigurationSubtitle =>
      'Masukkan kelayakan WiFi anda untuk membenarkan peranti memuat turun perisian tegar.';

  @override
  String get networkNameSsid => 'Nama Rangkaian (SSID)';

  @override
  String get enterWifiNetworkName => 'Masukkan nama rangkaian WiFi';

  @override
  String get enterWifiPassword => 'Masukkan kata laluan WiFi';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Inilah yang saya tahu tentang anda';

  @override
  String get onboardingWhatIKnowAboutYouDescription =>
      'Peta ini dikemas kini apabila Omi belajar daripada perbualan anda.';

  @override
  String get apiEnvironment => 'Persekitaran API';

  @override
  String get production => 'Pengeluaran';

  @override
  String get staging => 'Ujian';

  @override
  String get switchRequiresRestart => 'Penukaran memerlukan permulaan semula aplikasi';

  @override
  String get switchApiConfirmTitle => 'Tukar Persekitaran API';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Tukar ke $environment? Anda perlu menutup dan membuka semula aplikasi untuk perubahan berkuat kuasa.';
  }

  @override
  String get switchAndRestart => 'Tukar';

  @override
  String get stagingDisclaimer =>
      'Persekitaran ujian mungkin tidak stabil, mempunyai prestasi tidak konsisten dan data mungkin hilang. Untuk ujian sahaja.';

  @override
  String get apiEnvSavedRestartRequired => 'Disimpan. Tutup dan buka semula aplikasi untuk menggunakan perubahan.';

  @override
  String get shared => 'Dikongsi';

  @override
  String get onlyYouCanSeeConversation => 'Hanya anda boleh melihat perbualan ini';

  @override
  String get anyoneWithLinkCanView => 'Sesiapa yang mempunyai pautan boleh melihat';

  @override
  String get tasksCleanTodayTitle => 'Bersihkan tugasan hari ini?';

  @override
  String get tasksCleanTodayMessage => 'Ini hanya akan mengalih keluar tarikh akhir';

  @override
  String get tasksOverdue => 'Tertunggak';

  @override
  String get phoneCallsWithOmi => 'Panggilan dengan Omi';

  @override
  String get phoneCallsSubtitle => 'Buat panggilan dengan transkripsi masa nyata';

  @override
  String get phoneSetupStep1Title => 'Sahkan nombor telefon anda';

  @override
  String get phoneSetupStep1Subtitle => 'Kami akan menghubungi anda untuk mengesahkan';

  @override
  String get phoneSetupStep2Title => 'Masukkan kod pengesahan';

  @override
  String get phoneSetupStep2Subtitle => 'Kod pendek yang anda taipkan semasa panggilan';

  @override
  String get phoneSetupStep3Title => 'Mula menghubungi kenalan anda';

  @override
  String get phoneSetupStep3Subtitle => 'Dengan transkripsi langsung terbina dalam';

  @override
  String get phoneGetStarted => 'Mulakan';

  @override
  String get callRecordingConsentDisclaimer => 'Rakaman panggilan mungkin memerlukan persetujuan di bidang kuasa anda';

  @override
  String get enterYourNumber => 'Masukkan nombor anda';

  @override
  String get phoneNumberCallerIdHint => 'Selepas disahkan, ini menjadi ID pemanggil anda';

  @override
  String get phoneNumberHint => 'Nombor telefon';

  @override
  String get failedToStartVerification => 'Gagal memulakan pengesahan';

  @override
  String get phoneContinue => 'Teruskan';

  @override
  String get verifyYourNumber => 'Sahkan nombor anda';

  @override
  String get answerTheCallFrom => 'Jawab panggilan dari';

  @override
  String get onTheCallEnterThisCode => 'Semasa panggilan, masukkan kod ini';

  @override
  String get followTheVoiceInstructions => 'Ikut arahan suara';

  @override
  String get statusCalling => 'Memanggil…';

  @override
  String get statusCallInProgress => 'Panggilan berlangsung';

  @override
  String get statusVerifiedLabel => 'Disahkan';

  @override
  String get statusCallMissed => 'Panggilan terlepas';

  @override
  String get statusTimedOut => 'Masa tamat';

  @override
  String get phoneTryAgain => 'Cuba lagi';

  @override
  String get phonePageTitle => 'Telefon';

  @override
  String get phoneContactsTab => 'Kenalan';

  @override
  String get phoneKeypadTab => 'Pad kekunci';

  @override
  String get grantContactsAccess => 'Beri akses kepada kenalan anda';

  @override
  String get phoneAllow => 'Benarkan';

  @override
  String get phoneSearchHint => 'Cari';

  @override
  String get phoneNoContactsFound => 'Tiada kenalan ditemui';

  @override
  String get phoneEnterNumber => 'Masukkan nombor';

  @override
  String get failedToStartCall => 'Gagal memulakan panggilan';

  @override
  String get callStateConnecting => 'Menyambung…';

  @override
  String get callStateRinging => 'Berdering…';

  @override
  String get callStateEnded => 'Panggilan tamat';

  @override
  String get callStateFailed => 'Panggilan gagal';

  @override
  String get transcriptPlaceholder => 'Transkripsi akan muncul di sini…';

  @override
  String get phoneUnmute => 'Nyahsenyap';

  @override
  String get phoneMute => 'Senyap';

  @override
  String get phoneSpeaker => 'Pembesar suara';

  @override
  String get phoneEndCall => 'Tamat';

  @override
  String get phoneCallSettingsTitle => 'Tetapan panggilan';

  @override
  String get showPhoneCallButtonTitle => 'Tunjuk Butang Panggilan';

  @override
  String get showPhoneCallButtonDesc => 'Paparkan butang panggilan telefon pada skrin utama';

  @override
  String get yourVerifiedNumbers => 'Nombor anda yang disahkan';

  @override
  String get verifiedNumbersDescription => 'Apabila anda menghubungi seseorang, mereka akan melihat nombor ini';

  @override
  String get noVerifiedNumbers => 'Tiada nombor yang disahkan';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Padam $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Anda perlu mengesahkan semula untuk membuat panggilan';

  @override
  String get phoneDeleteButton => 'Padam';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Disahkan ${minutes}m lalu';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Disahkan ${hours}j lalu';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Disahkan ${days}h lalu';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Disahkan pada $date';
  }

  @override
  String get verifiedFallback => 'Disahkan';

  @override
  String get callAlreadyInProgress => 'Panggilan sudah berlangsung';

  @override
  String get failedToGetCallToken => 'Gagal mendapatkan token. Sahkan nombor anda dahulu.';

  @override
  String get failedToInitializeCallService => 'Gagal memulakan perkhidmatan panggilan';

  @override
  String get speakerLabelYou => 'Anda';

  @override
  String get speakerLabelUnknown => 'Tidak diketahui';

  @override
  String get showDailyScoreOnHomepage => 'Tunjukkan Skor Harian di laman utama';

  @override
  String get showTasksOnHomepage => 'Tunjukkan Tugasan di laman utama';

  @override
  String get phoneCallsUnlimitedOnly => 'Panggilan Telefon melalui Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Buat panggilan melalui Omi dan dapatkan transkripsi masa nyata, ringkasan automatik dan banyak lagi.';

  @override
  String get phoneCallsUpsellFeature1 => 'Transkripsi masa nyata setiap panggilan';

  @override
  String get phoneCallsUpsellFeature2 => 'Ringkasan panggilan automatik dan tugas';

  @override
  String get phoneCallsUpsellFeature3 => 'Penerima melihat nombor sebenar anda, bukan rawak';

  @override
  String get phoneCallsUpgradeButton => 'Naik taraf ke Unlimited';

  @override
  String get phoneCallsMaybeLater => 'Mungkin nanti';

  @override
  String get deleteSynced => 'Padam yang disegerakkan';

  @override
  String get deletePending => 'Padam yang belum selesai';

  @override
  String get deleteAll => 'Padam semua';

  @override
  String nFiles(int count) {
    return '$count rakaman';
  }

  @override
  String get manageStorage => 'Urus storan';

  @override
  String get phoneKeypad => 'Pad kekunci';

  @override
  String get phoneHideKeypad => 'Sembunyikan pad kekunci';

  @override
  String get fairUsePolicy => 'Penggunaan Saksama';

  @override
  String get fairUseLoadError => 'Tidak dapat memuatkan status penggunaan saksama. Sila cuba lagi.';

  @override
  String get fairUseStatusNormal => 'Penggunaan anda dalam had biasa.';

  @override
  String get fairUseStageNormal => 'Normal';

  @override
  String get fairUseStageWarning => 'Amaran';

  @override
  String get fairUseStageThrottle => 'Dihadkan';

  @override
  String get fairUseStageRestrict => 'Disekat';

  @override
  String get fairUseSpeechUsage => 'Penggunaan Pertuturan';

  @override
  String get fairUseToday => 'Hari ini';

  @override
  String get fairUse3Day => '3 hari bergulir';

  @override
  String get fairUseWeekly => 'Mingguan bergulir';

  @override
  String get fairUseAboutTitle => 'Tentang Penggunaan Saksama';

  @override
  String get fairUseAboutBody =>
      'Omi direka untuk perbualan peribadi, mesyuarat dan interaksi secara langsung. Penggunaan diukur mengikut masa bercakap, bukan masa bersambung. Jika penggunaan anda jauh melebihi penggunaan peribadi biasa, anda akan menerima amaran dahulu. Penggunaan berat yang berterusan boleh memperlahankan atau mengehadkan transkripsi.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef disalin';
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
  String get transcriptionPaused => 'Merakam, menyambung semula';

  @override
  String get transcriptionPausedReconnecting => 'Masih merakam — menyambung semula ke transkripsi…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Penggunaan Saksama: $status';
  }

  @override
  String get improveConnectionTitle => 'Tingkatkan Sambungan';

  @override
  String get improveConnectionContent =>
      'Kami telah meningkatkan cara Omi kekal bersambung dengan peranti anda. Untuk mengaktifkan ini, pergi ke halaman Maklumat Peranti, ketik \"Putuskan Peranti\", dan gandingkan semula peranti anda.';

  @override
  String get improveConnectionAction => 'Faham';

  @override
  String clockSkewWarning(int minutes) {
    return 'Jam peranti anda berbeza ~$minutes min. Semak tetapan tarikh & masa anda.';
  }

  @override
  String get omisStorage => 'Storan Omi';

  @override
  String get phoneStorage => 'Storan Telefon';

  @override
  String get cloudStorage => 'Storan Awan';

  @override
  String get howSyncingWorks => 'Cara penyegerakan berfungsi';

  @override
  String get noSyncedRecordings => 'Belum ada rakaman yang disegerakkan';

  @override
  String get recordingsSyncAutomatically => 'Rakaman disegerakkan secara automatik — tiada tindakan diperlukan.';

  @override
  String get filesDownloadedUploadedNextTime => 'Fail yang telah dimuat turun akan dimuat naik lain kali.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count perbualan dicipta',
      one: '1 perbualan dicipta',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Ketik untuk melihat';

  @override
  String get syncFailed => 'Penyegerakan gagal';

  @override
  String get keepSyncing => 'Teruskan penyegerakan';

  @override
  String get cancelSyncQuestion => 'Batalkan penyegerakan?';

  @override
  String get phoneStorageDesc =>
      'Apabila Omi menyambung semula, rakaman dipindahkan secara automatik ke telefon anda sebelum dimuat naik.';

  @override
  String get cloudStorageDesc =>
      'Selepas dimuat naik, rakaman anda diproses dan ditranskrip. Perbualan akan tersedia dalam satu minit.';

  @override
  String get tipKeepPhoneNearby => 'Pastikan telefon berdekatan untuk penyegerakan lebih pantas';

  @override
  String get tipStableInternet => 'Internet stabil mempercepatkan muat naik awan';

  @override
  String get tipAutoSync => 'Rakaman disegerakkan secara automatik';

  @override
  String get storageSection => 'Storan';

  @override
  String get permissions => 'Kebenaran';

  @override
  String get permissionEnabled => 'Didayakan';

  @override
  String get permissionEnable => 'Dayakan';

  @override
  String get permissionsPageDescription =>
      'Omi menggunakan kebenaran ini untuk bersambung dengan peranti anda, merakam audio, terus berfungsi di latar belakang, menghantar peringatan dan mencatat tempat perbualan berlaku.';

  @override
  String get permissionsRequiredDescription =>
      'Omi memerlukan beberapa kebenaran untuk berfungsi dengan betul. Sila berikan kebenaran untuk meneruskan.';

  @override
  String get permissionsSetupTitle => 'Dapatkan pengalaman terbaik';

  @override
  String get permissionsChangeAnytime => 'Anda boleh menukarnya pada bila-bila masa di Tetapan > Kebenaran';

  @override
  String get location => 'Lokasi';

  @override
  String get microphone => 'Mikrofon';

  @override
  String get whyAreYouCanceling => 'Mengapa anda membatalkan?';

  @override
  String get cancelReasonSubtitle => 'Bolehkah anda memberitahu kami mengapa anda pergi?';

  @override
  String get cancelReasonTooExpensive => 'Terlalu mahal';

  @override
  String get cancelReasonNotUsing => 'Tidak cukup menggunakannya';

  @override
  String get cancelReasonMissingFeatures => 'Ciri yang hilang';

  @override
  String get cancelReasonAudioQuality => 'Kualiti audio/transkripsi';

  @override
  String get cancelReasonBatteryDrain => 'Kebimbangan penggunaan bateri';

  @override
  String get cancelReasonFoundAlternative => 'Menemui alternatif';

  @override
  String get cancelReasonOther => 'Lain-lain';

  @override
  String get tellUsMore => 'Beritahu kami lebih lanjut (pilihan)';

  @override
  String get cancelReasonDetailHint => 'Kami menghargai sebarang maklum balas…';

  @override
  String get justAMoment => 'Sebentar, sila';

  @override
  String get cancelConsequencesSubtitle =>
      'Kami amat mengesyorkan anda meneroka pilihan lain anda daripada membatalkan.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Pelan anda akan kekal aktif sehingga $date. Selepas itu, anda akan dipindahkan ke versi percuma dengan ciri terhad.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Percubaan percuma anda berlangsung hingga $date. Anda tidak membayar apa-apa sebelum itu.';
  }

  @override
  String get keepMyTrial => 'Kekalkan Percubaan';

  @override
  String get ifYouCancel => 'Jika anda membatalkan:';

  @override
  String get cancelConsequenceNoAccess => 'Transkripsi awan terhad kepada jam bulanan pelan percuma.';

  @override
  String get cancelConsequenceBattery =>
      'Selepas jam awan percuma anda habis, anda boleh mentranskripsi pada telefon yang disokong.';

  @override
  String get cancelConsequenceSpeakers => 'Tidak dapat mengecam orang lain melalui suara.';

  @override
  String get confirmAndCancel => 'Sahkan dan batalkan';

  @override
  String get cancelConsequencePhoneCalls => 'Tiada transkripsi panggilan telefon masa nyata';

  @override
  String get feedbackTitleTooExpensive => 'Harga berapa yang sesuai untuk anda?';

  @override
  String get feedbackTitleMissingFeatures => 'Apakah ciri yang anda perlukan?';

  @override
  String get feedbackTitleAudioQuality => 'Apakah masalah yang anda alami?';

  @override
  String get feedbackTitleBatteryDrain => 'Beritahu kami tentang masalah bateri';

  @override
  String get feedbackTitleFoundAlternative => 'Anda beralih ke apa?';

  @override
  String get feedbackTitleNotUsing => 'Apa yang akan membuat anda menggunakan Omi lebih banyak?';

  @override
  String get feedbackSubtitleTooExpensive => 'Maklum balas anda membantu kami mencari keseimbangan yang betul.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Kami sentiasa membina — ini membantu kami mengutamakan.';

  @override
  String get feedbackSubtitleAudioQuality => 'Kami ingin memahami apa yang salah.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Ini membantu pasukan perkakasan kami meningkatkan.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Kami ingin tahu apa yang menarik perhatian anda.';

  @override
  String get feedbackSubtitleNotUsing => 'Kami mahu menjadikan Omi lebih berguna untuk anda.';

  @override
  String get deviceDiagnostics => 'Diagnostik Peranti';

  @override
  String get signalStrength => 'Kekuatan Isyarat';

  @override
  String get connectionUptime => 'Masa Aktif';

  @override
  String get reconnections => 'Sambungan Semula';

  @override
  String get disconnectHistory => 'Sejarah Pemutusan';

  @override
  String get noDisconnectsRecorded => 'Tiada pemutusan direkodkan';

  @override
  String get diagnostics => 'Diagnostik';

  @override
  String get waitingForData => 'Menunggu data…';

  @override
  String get liveRssiOverTime => 'RSSI langsung dari semasa ke semasa';

  @override
  String get noRssiDataYet => 'Belum ada data RSSI';

  @override
  String get collectingData => 'Mengumpul data…';

  @override
  String get cleanDisconnect => 'Pemutusan bersih';

  @override
  String get connectionTimeout => 'Masa sambungan tamat';

  @override
  String get remoteDeviceTerminated => 'Peranti jauh menamatkan sambungan';

  @override
  String get pairedToAnotherPhone => 'Dipasangkan dengan telefon lain';

  @override
  String get linkKeyMismatch => 'Kunci pautan tidak sepadan';

  @override
  String get connectionFailed => 'Sambungan gagal';

  @override
  String get appClosed => 'Aplikasi ditutup';

  @override
  String get manualDisconnect => 'Pemutusan manual';

  @override
  String lastNEvents(int count) {
    return '$count peristiwa terakhir';
  }

  @override
  String get signal => 'Isyarat';

  @override
  String get battery => 'Bateri';

  @override
  String get excellent => 'Cemerlang';

  @override
  String get good => 'Baik';

  @override
  String get fair => 'Sederhana';

  @override
  String get weak => 'Lemah';

  @override
  String gattError(String code) {
    return 'Ralat GATT ($code)';
  }

  @override
  String get batteryHistory => 'Bateri';

  @override
  String get noBatteryDataYet => 'Tiada data bateri lagi';

  @override
  String get day => 'Hari';

  @override
  String get week => 'Minggu';

  @override
  String get rollbackToStableFirmware => 'Kembali ke firmware stabil';

  @override
  String get rollbackConfirmTitle => 'Kembalikan firmware?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Ini akan menggantikan firmware semasa anda dengan versi stabil terkini ($version). Peranti anda akan dimulakan semula selepas kemas kini.';
  }

  @override
  String get stableFirmware => 'Firmware Stabil';

  @override
  String get fetchingStableFirmware => 'Mendapatkan firmware stabil terkini…';

  @override
  String get noStableFirmwareFound => 'Tidak dapat mencari versi firmware stabil untuk peranti anda.';

  @override
  String get installStableFirmware => 'Pasang firmware stabil';

  @override
  String get alreadyOnStableFirmware => 'Anda sudah menggunakan versi stabil terkini.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration audio disimpan secara tempatan';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Memuat naik $duration audio untuk transkripsi…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Mencuba muat naik semula… $duration audio disimpan dalam telefon anda';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Muat naik gagal — $duration audio disimpan dalam telefon anda. Ketik untuk cuba lagi.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Muat naik gagal — $duration audio disimpan dalam telefon anda.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Mendengar… transkrip akan dipaparkan di sini.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Merakam di luar talian — transkrip akan dikemas kini apabila anda kembali dalam talian.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Transkripsi tidak tersedia — rakaman diteruskan dan audio anda disimpan.';

  @override
  String get captureNoAudioFromPendant => 'Tiada audio daripada loket';

  @override
  String get capturing => 'Merakam';

  @override
  String get capturingPhotos => 'Mengambil foto';

  @override
  String get willSyncAutomatically => 'akan disegerakkan secara automatik';

  @override
  String get enableLocationTitle => 'Aktifkan Lokasi';

  @override
  String get enableLocationDescription => 'Kebenaran lokasi diperlukan untuk mencari peranti Bluetooth berdekatan.';

  @override
  String get voiceRecordingFound => 'Rakaman ditemui';

  @override
  String get transcriptionConnecting => 'Menyambung transkripsi…';

  @override
  String get transcriptionReconnecting => 'Menyambung semula transkripsi…';

  @override
  String get transcriptionUnavailable => 'Transkripsi tidak tersedia';

  @override
  String get audioOutput => 'Output audio';

  @override
  String get firmwareWarningTitle => 'Penting: Baca Sebelum Mengemas Kini';

  @override
  String get firmwareFormatWarning =>
      'Firmware ini akan memformat kad SD. Sila pastikan semua data luar talian telah disegerakkan sebelum menaik taraf.\n\nJika anda melihat lampu merah berkelip selepas memasang versi ini, jangan risau. Sambungkan sahaja peranti ke aplikasi dan ia sepatutnya bertukar biru. Lampu merah bermakna jam peranti belum disegerakkan lagi.';

  @override
  String get continueAnyway => 'Teruskan';

  @override
  String get tasksClearCompleted => 'Kosongkan yang selesai';

  @override
  String get tasksSelectAll => 'Pilih semua';

  @override
  String tasksDeleteSelected(int count) {
    return 'Padam $count tugas';
  }

  @override
  String get tasksMarkComplete => 'Ditandai selesai';

  @override
  String get appleHealthManageNote =>
      'Omi mengakses Apple Health melalui rangka kerja HealthKit Apple. Anda boleh membatalkan akses pada bila-bila masa dalam Tetapan iOS.';

  @override
  String get appleHealthConnectCta => 'Sambung ke Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Putuskan Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Disambungkan';

  @override
  String get appleHealthFeatureChatTitle => 'Berbual tentang kesihatan anda';

  @override
  String get appleHealthFeatureChatDesc => 'Tanyakan Omi tentang langkah, tidur, kadar jantung dan latihan anda.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Akses baca sahaja';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi tidak pernah menulis ke Apple Health atau mengubah data anda.';

  @override
  String get appleHealthFeatureSecureTitle => 'Penyegerakan selamat';

  @override
  String get appleHealthFeatureSecureDesc => 'Data Apple Health anda disegerakkan secara peribadi ke akaun Omi.';

  @override
  String get appleHealthDeniedTitle => 'Akses Apple Health ditolak';

  @override
  String get appleHealthDeniedBody =>
      'Omi tidak mempunyai kebenaran membaca data Apple Health anda. Dayakan di Tetapan iOS → Privasi & Keselamatan → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Mengapa anda pergi?';

  @override
  String get deleteFlowReasonSubtitle => 'Maklum balas anda membantu kami menambah baik Omi untuk semua orang.';

  @override
  String get deleteReasonPrivacy => 'Kebimbangan privasi';

  @override
  String get deleteReasonNotUsing => 'Tidak cukup kerap menggunakannya';

  @override
  String get deleteReasonMissingFeatures => 'Ciri yang saya perlukan tiada';

  @override
  String get deleteReasonTechnicalIssues => 'Terlalu banyak masalah teknikal';

  @override
  String get deleteReasonFoundAlternative => 'Menggunakan sesuatu yang lain';

  @override
  String get deleteReasonTakingBreak => 'Hanya berehat sebentar';

  @override
  String get deleteReasonOther => 'Lain-lain';

  @override
  String get deletePauseInsteadTitle => 'Jeda Omi Sebagai Gantinya?';

  @override
  String get deletePauseInsteadSubtitle => 'Hentikan rakaman dan simpan semuanya. Kembali bila-bila masa.';

  @override
  String get deletePauseRecordingLine => 'Rakaman akan dihentikan. Tiada perkara baharu dirakam semasa anda tiada.';

  @override
  String get deletePauseKeepLine => 'Kenangan, perbualan dan aplikasi anda kekal seperti sedia ada.';

  @override
  String get deletePauseReturnLine =>
      'Anda kekal log masuk. Sambung semula rakaman bila-bila masa. Langganan anda kekal seperti biasa.';

  @override
  String get pauseOmiButton => 'Jeda Omi';

  @override
  String get continueDeletingButton => 'Teruskan Pemadaman';

  @override
  String get deleteFlowFeedbackTitle => 'Beritahu kami lebih lanjut';

  @override
  String get deleteFlowFeedbackSubtitle => 'Apakah yang akan menjadikan Omi sesuai untuk anda?';

  @override
  String get deleteFlowFeedbackHint => 'Pilihan — pandangan anda membantu kami membina produk yang lebih baik.';

  @override
  String get deleteFlowConfirmTitle => 'Padam akaun anda?';

  @override
  String get deleteFlowConfirmSubtitle => 'Tindakan ini tidak boleh dibatalkan, walaupun oleh sokongan.';

  @override
  String get deleteConsequenceSubscription => 'Sebarang langganan aktif akan dibatalkan.';

  @override
  String get deleteConsequenceNoRecovery => 'Akaun anda tidak boleh dipulihkan — walaupun oleh sokongan.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman masih diproses. Jika dipadam sekarang, semuanya akan hilang.',
      one: '1 rakaman masih diproses. Jika dipadam sekarang, rakaman itu akan hilang.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Log masuk semula dalam masa $days hari untuk memulihkan akaun anda.',
      one: 'Log masuk semula dalam masa 1 hari untuk memulihkan akaun anda.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Taip DELETE untuk sahkan';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Padam akaun secara kekal';

  @override
  String get keepMyAccount => 'Kekalkan akaun saya';

  @override
  String get deleteAccountFailed => 'Tidak dapat memadam akaun anda. Sila cuba lagi.';

  @override
  String get planUpdate => 'Kemas Kini Pelan';

  @override
  String get upgradeYourPlan => 'Naik Taraf Pelan Anda';

  @override
  String get youAreOnAPaidPlan => 'Anda menggunakan pelan berbayar.';

  @override
  String get chatTitle => 'Sembang';

  @override
  String get chatMessages => 'mesej';

  @override
  String get unlimitedChatThisMonth => 'Mesej sembang tanpa had bulan ini';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used daripada $limit bajet pengiraan digunakan';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used daripada $limit mesej digunakan bulan ini';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit digunakan';
  }

  @override
  String get chatLimitReachedUpgrade => 'Had sembang dicapai. Naik taraf untuk lebih banyak mesej.';

  @override
  String get chatLimitReachedTitle => 'Had sembang dicapai';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Anda telah menggunakan $used daripada $limitDisplay pada pelan $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Set semula dalam $count hari';
  }

  @override
  String resetsInHours(int count) {
    return 'Set semula dalam $count jam';
  }

  @override
  String get resetsSoon => 'Set semula tidak lama lagi';

  @override
  String get upgradePlan => 'Naik taraf pelan';

  @override
  String get billingMonthly => 'Bulanan';

  @override
  String get billingYearly => 'Tahunan';

  @override
  String savePercent(int percent) {
    return 'Jimat ~$percent%';
  }

  @override
  String get popular => 'Popular';

  @override
  String get currentPlan => 'Semasa';

  @override
  String neoSubtitle(int count) {
    return '$count soalan sebulan';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count soalan sebulan';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Sembang: $used / $limit digunakan bulan ini';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Sembang: $used digunakan bulan ini';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Sembang: $used / $limit mesej bulan ini';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Sembang: $used mesej bulan ini';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Anda telah mencapai had bulanan. Naik taraf untuk terus bersembang dengan Omi tanpa sekatan.';

  @override
  String get voiceResponseAudio => 'Baca respons Omi dengan kuat';

  @override
  String get voiceResponseMode => 'Respons suara';

  @override
  String get voiceResponseModeTitle => 'Bila respons dituturkan';

  @override
  String get voiceResponseOff => 'Mati';

  @override
  String get voiceResponseHeadphonesOnly => 'Fon kepala sahaja';

  @override
  String get voiceResponseAlways => 'Sentiasa';

  @override
  String get agreeAndContinue => 'Setuju & Teruskan';

  @override
  String get startVoiceRecording => 'Mula rakaman suara';

  @override
  String get startCallRecording => 'Mula rakaman panggilan';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Mod Suara';

  @override
  String get quickActionAskOmi => 'Tanya Omi apa sahaja';

  @override
  String get record => 'Rakam';

  @override
  String get stop => 'Hentikan';

  @override
  String get recordWithPhoneMic => 'Rakam dengan mikrofon telefon';

  @override
  String get recordWithPhoneMicSubtitle => 'Rakam dan transkripsikan dengan mikrofon telefon ini';

  @override
  String get phoneCall => 'Panggilan telefon';

  @override
  String get phoneCallSubtitle => 'Rakam panggilan dengan transkripsi langsung';

  @override
  String get searchActionItems => 'Cari tugas';

  @override
  String get selectActionItems => 'Pilih beberapa';

  @override
  String chooseExportDestination(int count) {
    return 'Eksport $count item ke…';
  }

  @override
  String get bulkExportInProgress => 'Mengeksport…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Dieksport $count ke $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Dieksport $success daripada $total ke $platform';
  }

  @override
  String get showCompletedTasks => 'Tunjukkan selesai';

  @override
  String get hideCompletedTasks => 'Sembunyikan selesai';

  @override
  String get selectAllTasksMenu => 'Pilih semua';

  @override
  String get connectTaskAppToExport => 'Sambungkan aplikasi tugas dalam Tetapan untuk mengeksport';

  @override
  String get connectAction => 'Sambung';

  @override
  String get deselectAllTasksMenu => 'Nyahpilih semua';

  @override
  String get bulkExportAlreadyExported => 'Semua tugasan yang dipilih telah dieksport';

  @override
  String get bulkDeleteFailed => 'Tidak dapat memadam tugasan. Sila cuba lagi.';

  @override
  String get deleteRecap => 'Padam ringkasan';

  @override
  String get deleteRecapConfirmTitle => 'Padam ringkasan ini?';

  @override
  String get deleteRecapConfirmBody =>
      'Ringkasan ini akan dibuang secara kekal. Perbualan asal pada hari itu tidak terjejas.';

  @override
  String get deleteRecapAction => 'Padam';

  @override
  String get recapDeletedSnackbar => 'Ringkasan dipadam';

  @override
  String get recapDeleteFailed => 'Tidak dapat memadam ringkasan. Cuba lagi kemudian.';

  @override
  String get syncStatusBackedUp => 'Telah disandarkan';

  @override
  String get syncStatusBackingUp => 'Menyegerakkan…';

  @override
  String get syncStatusWaiting => 'Menunggu untuk segerak';

  @override
  String get syncStatusAutoUploadOff => 'Muat naik automatik dimatikan';

  @override
  String get autoUploadOffCustomStt =>
      'Muat naik automatik dimatikan kerana anda menggunakan penyedia transkripsi sendiri. “Segerak” menghantar rakaman ini ke Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Muat naik automatik dimatikan kerana “Penyegerakan automatik” dimatikan. “Segerak” menghantar rakaman ini ke Omi.';

  @override
  String get syncStatusRetrying => 'Gagal diproses — mencuba semula';

  @override
  String get syncStatusFailed => 'Muat naik gagal';

  @override
  String get syncStatusFileUnavailable => 'Fail tidak tersedia';

  @override
  String get noRecordingsYet => 'Belum ada rakaman';

  @override
  String get syncInProgress => 'Penyegerakan sedang berjalan';

  @override
  String get syncStatusUploaded => 'Dimuat naik · diproses di Omi';

  @override
  String get deleteWhileProcessingTitle => 'Masih diproses';

  @override
  String get deleteWhileProcessingMessage =>
      'Rakaman ini sudah dimuat naik dan sedang diproses oleh Omi. Memadamnya di sini membuang salinan pada telefon. Jika pemprosesan gagal, Omi tidak boleh mencuba semula dari telefon ini.';

  @override
  String get syncCardAllBackedUp => 'Semua rakaman tersegerak';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman sedia untuk disegerakkan',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Memproses di Omi…';

  @override
  String get syncCardWaitingInternet => 'Menunggu internet';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman memerlukan perhatian',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Rakaman dipindahkan daripada peranti anda ke telefon ini dan disimpan secara setempat, kemudian dimuat naik ke pelayan Omi tempat ia ditranskripsikan dan ditukar menjadi perbualan.';

  @override
  String get syncStepUpload => 'Segerak';

  @override
  String get syncStepUploadDesc => 'Rakaman anda dihantar ke pelayan Omi';

  @override
  String get syncStepProcess => 'Transkripsi';

  @override
  String get syncStepProcessDesc => 'Omi mengubah audio menjadi perbualan';

  @override
  String get syncStepBackedUp => 'Perbualan siap';

  @override
  String get syncStepBackedUpDesc => 'Cari di bawah Perbualan';

  @override
  String get syncFailureFootnote =>
      'Jika pemprosesan gagal, rakaman akan dicuba semula secara automatik pada penyegerakan seterusnya.';

  @override
  String get syncStatusConversationCreated => 'Perbualan dicipta';

  @override
  String get syncCardUploadingTitle => 'Memuat naik ke Omi';

  @override
  String get syncCardDownloadingTitle => 'Memuat turun daripada peranti anda';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'Pada peranti anda';

  @override
  String get syncStatusDownloadingFromDevice => 'Memuat turun daripada peranti anda';

  @override
  String get noSyncedRecordingsYet => 'Belum ada rakaman yang disegerakkan';

  @override
  String get morePaymentMethodsComingSoon => 'Lebih banyak kaedah pembayaran akan datang';

  @override
  String get syncProcessingBackgroundHint => 'Ini berterusan di latar belakang — anda boleh meninggalkan skrin ini.';

  @override
  String get syncCardRateLimited =>
      'Had penggunaan saksama telah dicapai — penyegerakan akan disambung semula secara automatik';

  @override
  String get syncCardThrottlePaused => 'Penyegerakan dijeda sebentar — ia akan disambung semula secara automatik';

  @override
  String get syncCardBackendBusy => 'Muat naik dijeda buat masa ini';

  @override
  String get syncCardPausedOnPhone => 'Audio anda disimpan pada telefon ini.';

  @override
  String get unableToDetermineFirmwareVersion => 'Tidak dapat menentukan versi perisian tegar semasa';

  @override
  String get applyCodeToCurrentPlan => 'Gunakan pada Pelan Semasa';

  @override
  String get monthlyProCodeOnly => 'Kod ini untuk pelan bulanan Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Kod digunakan pada pelan semasa anda.',
        'refused': 'Kod ini tidak boleh digunakan. Semak kod dan pelan yang diperlukan.',
        'conflict': 'Kod sudah digunakan atau pelan anda sudah mempunyai diskaun.',
        'rateLimited': 'Terlalu banyak percubaan. Tunggu dan cuba lagi kemudian.',
        'other': 'Kod tidak dapat digunakan. Sila cuba lagi.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Kod promo';

  @override
  String get enterPromoCode => 'Masukkan kod promo';

  @override
  String get invalidPromotionCode => 'Kod promo tidak sah.';

  @override
  String get backgroundModeTitle => 'Mod Latar Belakang';

  @override
  String get backgroundModeDescription => 'Pastikan Omi anda terus merakam walaupun apl ditutup sepenuhnya.';

  @override
  String get backgroundModeUnavailable =>
      'Mod Latar Belakang tidak tersedia kerana tiada peranti serasi yang disambungkan. Sambungkan peranti Omi, OpenGlass atau Friend Pendant untuk menggunakan ciri ini.';

  @override
  String get regenerateRecap => 'Jana semula ringkasan';

  @override
  String get recapRegeneratedSnackbar => 'Ringkasan dijana semula';

  @override
  String get recapRegenerateFailed => 'Tidak dapat menjana semula ringkasan. Cuba sebentar lagi.';

  @override
  String get recapRegenerateCooldown => 'Sila tunggu beberapa saat sebelum menjana semula.';

  @override
  String get recapRegenerateNoConversations => 'Tiada perbualan untuk diringkaskan untuk hari ini.';

  @override
  String get syncCustomSttWarningTitle => 'Penyegerakan menggunakan transkripsi Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'Anda menggunakan penyedia transkripsi sendiri. Menyegerakkan rakaman ini akan mentranskripsikannya di pelayan Omi dan dikira dalam had transkripsi pelan anda.';

  @override
  String get transcribeLaterTitle => 'Transkrip Kemudian';

  @override
  String get transcribeLaterDescription =>
      'Rakam sekarang, transkripsi bila-bila anda mahu. Sehingga itu, audio kekal pada telefon anda.';

  @override
  String get transcribeLaterNote =>
      'Berfungsi dengan mikrofon telefon serta peranti Omi dan Limitless. Audio kekal dalam telefon anda sehingga anda memilih untuk memuat naiknya.';

  @override
  String get transcribeLaterStorageFull =>
      'Storan telefon anda hampir penuh, jadi rakaman dijeda. Kosongkan ruang atau muat naik rakaman anda, kemudian ia akan disambung semula secara automatik.';

  @override
  String get recordingMode => 'Mod rakaman';

  @override
  String get captureModeLater => 'Kemudian';

  @override
  String get captureModeLiveDescription => 'Transkripsi secara masa nyata semasa anda bercakap.';

  @override
  String get captureModeLaterDescription => 'Simpan audio sekarang dan transkripsi bila-bila masa.';

  @override
  String get unmute => 'Nyahsenyap';

  @override
  String get newRecording => 'Rakaman baharu';

  @override
  String get transcribeLaterPaused => 'Dijeda — audio tidak dirakam';

  @override
  String get memoryThisDevice => 'Peranti ini';

  @override
  String get memoryThisIphone => 'iPhone ini';

  @override
  String get memoryThisPhone => 'Telefon ini';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Cara Menggunakan Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Tanya Omi Satu Soalan';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Tekan butang sekali, sebut soalan anda, kemudian tekan sekali lagi apabila selesai';

  @override
  String get deviceOnboardingProcessingQuestion => 'Sedang berfikir…';

  @override
  String get deviceOnboardingListening => 'Mendengar…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Matikan';

  @override
  String get deviceOnboardingTurnOnTitle => 'Hidupkan';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Tekan dan tahan butang selama 3 saat';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Tekan butang untuk menghidupkannya semula';

  @override
  String get deviceOnboardingHoldButtonHint => 'Tekan dan tahan butang dengan kemas sehingga lampu padam';

  @override
  String get deviceOnboardingStatusConnected => 'Bersambung';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Bersambung!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Terputus';

  @override
  String get deviceOnboardingStatusTurningOff => 'Sedang dimatikan…';

  @override
  String get deviceRecordingAfterSetup => 'Selepas persediaan, tekan butang Omi dua kali untuk mula merakam.';

  @override
  String get deviceRecordingAutomatic => 'Sentiasa aktif';

  @override
  String get deviceRecordingAutomaticHint => 'Omi merakam secara automatik.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Kami tidak dapat mengesahkan sama ada Omi sedang merakam. Semak sambungan anda dan cuba lagi.';

  @override
  String get deviceRecordingChoiceTitle => 'Bila Omi patut merakam?';

  @override
  String get deviceRecordingOnDemand => 'Apabila perlu';

  @override
  String get deviceRecordingOnDemandHint =>
      'Apabila telefon disambungkan, tekan butang Omi dua kali untuk memulakan atau menjeda rakaman.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Sesuaikan Ketuk Dua Kali';

  @override
  String get deviceOnboardingEndConversation => 'Tamatkan Perbualan';

  @override
  String get deviceOnboardingEndConversationDesc => 'Menyimpan perbualan ini dan memulakan perbualan baharu';

  @override
  String get deviceOnboardingMuteUnmute => 'Senyap / Nyahsenyap';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Hidupkan atau matikan mikrofon';

  @override
  String get deviceOnboardingStarConversation => 'Bintangkan Perbualan Semasa';

  @override
  String get deviceOnboardingStarConversationDesc => 'Tandakan perbualan sebagai penting';

  @override
  String get deviceOnboardingSingleTapHint => 'Itu satu ketukan sahaja — cuba ketuk dua kali dengan pantas!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Cuba sekarang! Ketuk Omi anda dua kali';

  @override
  String get deviceOnboardingContinue => 'Teruskan';

  @override
  String get deviceOnboardingFinish => 'Selesai';

  @override
  String get deviceOnboardingIntroTitle => 'Kenali Omi Anda';

  @override
  String get deviceOnboardingIntroSubtitle => 'Lawatan ringkas secara praktikal.';

  @override
  String get deviceOnboardingIntroDuration => 'Kira-kira 2 minit';

  @override
  String quoteJumpToTime(String duration) {
    return 'Lompat ke $duration';
  }

  @override
  String get quoteShowSources => 'Tunjukkan sumber';

  @override
  String get jumpToLatestMessage => 'Lompat ke mesej terkini';

  @override
  String get latest => 'Terkini';

  @override
  String get flashFirmware => 'Flash Perisian Tegar';

  @override
  String get pendantRecordingTitle => 'Merakam pada loket';

  @override
  String get pendantRecordingNote =>
      'Loket anda merakam dengan sendirinya. Rakaman disegerakkan ke telefon anda semasa aplikasi dibuka.';

  @override
  String get pendantSyncingRecordings => 'Menyegerakkan rakaman daripada loket anda…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes min disimpan';
  }

  @override
  String get pendantStorageAlmostFull => 'Storan loket hampir penuh — biarkan aplikasi terbuka untuk penyegerakan.';

  @override
  String get connectRayBanMeta => 'Sambungkan Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Gunakan cermin mata Ray-Ban Meta anda sebagai peranti tangkapan Omi untuk perbualan dan konteks visual. Omi akan membuka aplikasi Meta AI untuk memautkan cermin mata anda.';

  @override
  String get raybanMetaOpenMetaAI => 'Sambung melalui Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Selesaikan penyambungan dalam aplikasi Meta AI, kemudian kembali ke sini.';

  @override
  String get raybanMetaCheckAgain => 'Semak Semula';

  @override
  String get raybanMetaAllowCamera => 'Benarkan Kamera pada Cermin Mata';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi menggunakan kamera cermin mata anda untuk menambah foto pada perbualan anda. Anda boleh melangkau ini dan menggunakan audio sahaja.';

  @override
  String get raybanMetaSkipForNow => 'Langkau Buat Masa Ini';

  @override
  String get raybanMetaAudioOnlyTitle => 'Mod audio sahaja Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Versi Omi ini boleh menggunakan mikrofon cermin mata anda melalui Bluetooth. Tangkapan foto memerlukan binaan pembangun Meta bagi Omi.';

  @override
  String get raybanMetaMusicPauseNote => 'Muzik pada telefon anda dijeda semasa mikrofon cermin mata sedang digunakan.';

  @override
  String get raybanMetaContinue => 'Teruskan';

  @override
  String get raybanMetaCapturePhoto => 'Tangkap Foto';

  @override
  String get raybanMetaPhotoRequested => 'Foto diminta — ia akan muncul dalam perbualan anda.';

  @override
  String get raybanMetaMicrophoneReady => 'Mikrofon sedia';

  @override
  String get raybanMetaImageCaptureReady => 'Tangkapan imej sedia';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Tidak tersedia dalam mod audio sahaja';

  @override
  String get raybanMetaCamera => 'Kamera';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Ralat semasa menyambung ke Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Storan peranti';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% penuh';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used daripada $total digunakan';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free bebas';
  }

  @override
  String get deviceStorageNearlyFull => 'Peranti hampir penuh — segerakkan untuk mengosongkan ruang.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Tiada sambungan — merakam secara setempat. Ia akan ditranskripsikan apabila anda dalam talian semula.';

  @override
  String get dataEncryptedBanner =>
      'Data anda dilindungi secara lalai dengan penyulitan yang kuat, dan anda mengawal cara ia disimpan dan digunakan.';

  @override
  String get sttModelAccuracy => 'Ketepatan';

  @override
  String get whisperModelSizeBase => 'Asas';

  @override
  String get cloudTranscription => 'Transkripsi awan';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Padam Model';

  @override
  String get deleteOnDeviceModelConfirm => 'Padam model ini?';

  @override
  String get onDeviceModelDownloaded => 'Dimuat turun';

  @override
  String get sttModelFaster => 'Lebih pantas';

  @override
  String get sttFilterAuto => 'Auto';

  @override
  String get sttModelHigher => 'Lebih tinggi';

  @override
  String get whisperModelSizeLarge => 'Besar';

  @override
  String get sttModelLower => 'Lebih rendah';

  @override
  String get whisperModelSizeMedium => 'Sederhana';

  @override
  String get onDeviceModelDeleted => 'Model dipadam';

  @override
  String get onDeviceModelDownloadFailed => 'Muat turun model gagal';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Gagal memuat turun model Whisper. Sila cuba lagi.';

  @override
  String get onDeviceModelDownloadSuccess => 'Model dimuat turun';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Model Whisper berjaya dimuat turun';

  @override
  String get onDeviceModelSize => 'Saiz Model';

  @override
  String get sttNone => 'Tiada';

  @override
  String get onDeviceTranscription => 'Transkripsi pada peranti';

  @override
  String get onDeviceTranscriptionDesc => 'Transkripsi diproses secara tempatan pada peranti anda';

  @override
  String get sttModelSlower => 'Lebih perlahan';

  @override
  String get whisperModelSizeSmall => 'Kecil';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Penyedia pertuturan-ke-teks';

  @override
  String get speechToTextProviderDesc => 'Pilih perkhidmatan yang digunakan untuk transkripsi';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Kelajuan';

  @override
  String get whisperModelSizeTiny => 'Sangat kecil';

  @override
  String get transcriptionLanguage => 'Bahasa transkripsi';

  @override
  String get transcriptionLanguageDesc => 'Pilih bahasa untuk transkripsi pertuturan';

  @override
  String get whisperModel => 'Model Whisper';

  @override
  String get whisperModelDesc => 'Pilih model untuk transkripsi pada peranti';

  @override
  String get downgradeToFreemiumTitle => 'Turun taraf ke pelan percuma?';

  @override
  String get downgradeLimitationsHeading => 'Anda akan mengalami had berikut:';

  @override
  String get downgradeLimitBattery => 'Penggunaan bateri 7x ganda';

  @override
  String get downgradeLimitQuality => 'Kualiti transkripsi 30% lebih rendah';

  @override
  String get downgradeLimitDelay => 'Kelewatan 5-7 saat';

  @override
  String get downgradeLimitSpeakers => 'Tidak dapat mengenal pasti penutur';

  @override
  String get downgradeAnyway => 'Turun Taraf Juga';

  @override
  String get googleCalendarNotConnected => 'Kalendar Google Tidak Disambungkan';

  @override
  String get googleCalendarConnectPrompt =>
      'Sambungkan Kalendar Google anda untuk memautkan perbualan kepada acara kalendar.';

  @override
  String linkedToEvent(String title) {
    return 'Dipautkan kepada “$title”';
  }

  @override
  String get failedToLinkCalendarEvent => 'Gagal memautkan acara kalendar';

  @override
  String get thanksForYourFeedback => 'Terima kasih atas maklum balas anda!';

  @override
  String get copyMessage => 'Salin mesej';

  @override
  String get searchSettings => 'Cari tetapan';

  @override
  String get errorLoadingAudio => 'Ralat memuatkan audio';

  @override
  String get rayBanMetaMicPickerTitle => 'Pilih mikrofon Ray-Ban Meta anda';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Pilih mikrofon Bluetooth untuk cermin mata anda. Muzik dijeda semasa Omi menggunakannya.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Tiada mikrofon Bluetooth ditemui. Sambungkan cermin mata dalam Tetapan iPhone, kemudian cuba lagi.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Mikrofon Bluetooth tidak dapat dimuatkan. Pastikan Bluetooth dihidupkan, kemudian cuba lagi.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Tidak dapat menyambung ke mikrofon itu. Pastikan ia disambungkan dalam Tetapan iPhone.';

  @override
  String get syncStatusTooOld => 'Terlalu lama untuk disegerakkan — Omi tidak boleh menerimanya';

  @override
  String get planSheetChooseYourPlan => 'Pilih pelan yang sesuai untuk anda.';

  @override
  String get availableOnMacMobileWeb => 'Tersedia di Mac, mudah alih dan web';

  @override
  String get popularBadge => 'POPULAR';

  @override
  String get worksOnDesktop => 'Berfungsi pada desktop';

  @override
  String get noDesktopAccess => 'Tidak berfungsi pada desktop';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months bulan / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bulan percuma',
      one: '1 bulan percuma',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi adalah percuma, tetapi versi percuma mempunyai had yang menjejaskan pengalaman anda:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Lengah 5-7 saat (bukan masa nyata)';

  @override
  String get downgradeToFreemiumAction => 'Turun ke versi percuma';

  @override
  String get getFreeUnlimitedAccess => 'Dapatkan Omi Pro secara percuma';

  @override
  String get shareDataForTraining => 'Kongsi data untuk latihan';

  @override
  String get yourRequestUnderReview => 'Permintaan anda sedang disemak';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Pembaruan diperlukan';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Instal aplikasi Omi terbaru untuk melanjutkan setelah migrasi akun.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Migrasi sedang berlangsung';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Akun Anda sedang dimigrasi. Fitur produk dijeda hingga migrasi selesai.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Akun Anda dalam pemeliharaan setelah rollback migrasi. Beberapa data yang lebih baru mungkin terisolasi.';

  @override
  String get accountCutoverOpenStore => 'Buka toko';

  @override
  String chatScopeAbout(String title) {
    return 'Perihal: $title';
  }

  @override
  String get askAboutThisConversation => 'Tanya tentang ini';

  @override
  String get sendRawAudioToOmi => 'Hantar audio mentah ke Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Jika anda mematikan pilihan ini, salinan audio langsung tidak lagi dihantar bersama transkrip daripada penyedia anda. Soalan suara dan ciri lain masih boleh menghantar audio kepada Omi.';

  @override
  String get findDevice => 'Cari';

  @override
  String get diagnosticsShareFailed => 'Tidak dapat berkongsi diagnostik. Sila cuba lagi.';

  @override
  String get appDisabledTitle => 'Apl ini dilumpuhkan dan tidak boleh dipasang.';

  @override
  String get appDisabledWebhookFailures =>
      'Endpoint-nya gagal selama 72 jam berturut-turut, jadi penghantaran dihentikan.';

  @override
  String get appDisabledGeneric => 'Ia dilumpuhkan oleh Omi.';

  @override
  String get appDisabledOwnerHint =>
      'Betulkan endpoint dahulu — pengaktifan semula akan menyemak semula setiap URL yang dikonfigurasikan.';

  @override
  String get appReEnable => 'Aktifkan semula';

  @override
  String get appReEnableFailedTitle => 'Gagal mengaktifkan semula';

  @override
  String get appReEnableFailedBody => 'Apl ini tidak dapat diaktifkan semula. Sila cuba lagi.';

  @override
  String appDisabledOn(String date) {
    return 'Dilumpuhkan pada $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Ralat terakhir: $error.';
  }

  @override
  String get prerecordedTranscript => 'Pra-rakam';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant masih merakam, jadi audio yang tersimpan tidak dapat dipindahkan. Tekan butang Pendant untuk menghentikan rakaman, kemudian segerakkan semula.';

  @override
  String get pendantFullSyncBlocked =>
      'Storan Pendant penuh dan ia masih dalam mod rakaman, jadi audio yang tersimpan tidak dapat dipindahkan. Tekan butang Pendant untuk menghentikan rakaman, kemudian segerakkan semula.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Profil Suara $name';
  }

  @override
  String get play => 'Mainkan';

  @override
  String get redo => 'Rakam semula';

  @override
  String get answerWithYourVoice => 'Jawab dengan suara anda:';

  @override
  String get speechProfileTopicLocation => 'Di manakah anda tinggal?';

  @override
  String get speechProfileTopicWork => 'Apakah pekerjaan anda?';

  @override
  String get speechProfileTopicGoal => 'Apakah matlamat jangka panjang anda?';

  @override
  String get transcriptionNoAudio => 'Transkripsi tidak menerima audio';

  @override
  String get tapPlusToStartRecording => 'Ketik butang rakam untuk mula merakam';

  @override
  String get chatBlockTask => 'Tugas';

  @override
  String get chatBlockGoal => 'Matlamat';

  @override
  String get chatBlockConversation => 'Perbualan';

  @override
  String get chatBlockMemory => 'Memori';

  @override
  String get chatBlockPerson => 'Orang';

  @override
  String get chatBlockUndone => 'Dibatalkan';

  @override
  String get chatBlockUndoFailed => 'Tidak dapat membatalkan perubahan itu';

  @override
  String get chatBlockQuestion => 'Soalan';

  @override
  String get chatBlockOpenInGoals => 'Buka dalam Matlamat';

  @override
  String get chatBlockOpenConversation => 'Buka perbualan';

  @override
  String get chatBlockOpenInMemories => 'Buka dalam Memori';

  @override
  String get chatBlockUnavailable => 'Tidak lagi tersedia';

  @override
  String get chatBlockRecommendedNextSteps => 'Langkah seterusnya yang disyorkan';

  @override
  String get couldNotLoadMemories => 'Tidak dapat memuatkan kenangan';

  @override
  String get couldNotLoadKnowledgeGraph => 'Tidak dapat memuatkan graf pengetahuan';

  @override
  String get speechToTextUnavailableDesc =>
      'Penukaran pertuturan kepada teks tidak tersedia sekarang. Semak sambungan internet dan tetapan pengecaman pertuturan peranti anda, kemudian cuba lagi.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Supaya Omi tahu suara yang mana milik anda — bercakap tentang apa sahaja selama kira-kira 5 saat.';

  @override
  String get home => 'Utama';

  @override
  String get failedToUpdateBaselineStatus => 'Tidak dapat mengemas kini kenangan ini. Cuba lagi.';

  @override
  String get unstarConversation => 'Nyahbintang perbualan';

  @override
  String get moreOptions => 'Lagi pilihan';

  @override
  String get filterByDate => 'Tapiskan mengikut tarikh';

  @override
  String get memoryGraph => 'Graf memori';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Suara sedia untuk pengecaman',
        'saved_sample_awaiting_embedding': 'Sampel disimpan; pemprosesan suara masih diperlukan',
        'not_learned': 'Suara belum dipelajari',
        'other': 'Status suara tidak diketahui',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Tandai juga ucapan kemudian daripada penceramah ini';

  @override
  String get updateSummaryWithNewNames => 'Kemas kini ringkasan dengan nama baharu';

  @override
  String get syncStatusUnsupportedAudio => 'Audio tidak dapat dibaca — tidak boleh disegerakkan';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Apa yang boleh kamu lakukan untuk saya?',
        'goal': 'Bantu saya menetapkan matlamat',
        'activity': 'Ringkaskan aktiviti terkini saya',
        'improve': 'Bagaimana saya boleh menjadi lebih baik?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Minggu depan';

  @override
  String get clearSearch => 'Kosongkan carian';

  @override
  String get filterBySpeaker => 'Tapis mengikut penutur';

  @override
  String get notNow => 'Bukan Sekarang';

  @override
  String get discard => 'Buang';

  @override
  String get keepEditing => 'Teruskan Mengedit';

  @override
  String get discardChangesTitle => 'Buang Perubahan?';

  @override
  String get discardChangesMessage => 'Perubahan anda yang belum disimpan akan hilang.';

  @override
  String get pause => 'Jeda';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Padam $count Perbualan?',
      one: 'Padam 1 Perbualan?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Tugas, audio dan kenangan berkaitan turut dipadam. Kenangan yang anda tulis atau sunting kekal disimpan.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count perbualan dipadam',
      one: '1 perbualan dipadam',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count perbualan dialihkan',
      one: '1 perbualan dialihkan',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Tidak dapat mengalihkan perbualan';

  @override
  String discardedConversationTitle(String duration) {
    return 'Dibuang · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Perbualan yang anda rakam dipaparkan di sini. Ketik butang rakam di Utama untuk merakam yang pertama.';

  @override
  String get conversationMap => 'Peta Perbualan';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count perbualan',
      one: '1 perbualan',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count tugasan',
      one: '1 tugasan',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Undur 10 saat';

  @override
  String get skipForward10Seconds => 'Maju 10 saat';

  @override
  String get failedToShareRecap => 'Tidak dapat berkongsi rumusan';

  @override
  String get captureOfflineBuffering => 'Luar talian, menimbal';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Luar talian, menimbal · $minutes min';
  }

  @override
  String get memoryDetailsTitle => 'Memori';

  @override
  String get editMemoryTitle => 'Edit Memori';

  @override
  String get newMemoryTitle => 'Memori Baharu';

  @override
  String get memoryReadOnlyHint => 'Memori ini disimpan sebagai sejarah dan tidak boleh diedit.';

  @override
  String get openConversation => 'Buka perbualan';

  @override
  String get memoryGraphTitle => 'Graf Memori';

  @override
  String get memoryReviewTitle => 'Perkara yang saya pelajari hari ini';

  @override
  String get memoryReviewRight => 'Betul';

  @override
  String get memoryReviewWrong => 'Salah';

  @override
  String get memoryReviewFix => 'Betulkan';

  @override
  String get memoryReviewConfirmed => 'Disahkan.';

  @override
  String get memoryReviewDropped => 'Dialih keluar daripada kenangan anda.';

  @override
  String get memoryReviewUpdated => 'Dikemas kini.';

  @override
  String get memoryReviewSaveFailed => 'Tidak dapat menyimpan, cuba lagi';

  @override
  String get indentTask => 'Inden';

  @override
  String get outdentTask => 'Kurangkan inden';

  @override
  String get goalDeleted => 'Matlamat dipadam';

  @override
  String get sharedTasksAcceptFailed =>
      'Tidak dapat menerima tugasan ini. Anda mungkin sudah menerima perkongsian ini.';

  @override
  String get pausePlayback => 'Jeda';

  @override
  String get deleteSample => 'Padam sampel';

  @override
  String get deletePersonTitle => 'Padam Orang?';

  @override
  String get deletePersonLabel => 'Padam orang';

  @override
  String get noPeopleYet => 'Belum Ada Orang';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Padam $count Tugasan?',
      one: 'Padam 1 Tugasan?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count tugasan',
      one: '1 tugasan',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Anda ada $count tugasan yang belum selesai',
      one: 'Anda ada 1 tugasan yang belum selesai',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count tugasan ditambah ke senarai anda',
      one: '1 tugasan ditambah ke senarai anda',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Tambah $count Tugasan',
      one: 'Tambah 1 Tugasan',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count tugasan',
      one: '1 tugasan',
    );
    return '$name berkongsi $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Dieksport ke $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Tarikh akhir $date';
  }

  @override
  String get linkEvent => 'Pautkan Acara';

  @override
  String get noCalendarEventsNearby => 'Tiada acara kalendar ditemui sekitar waktu ini.';

  @override
  String get suggestedEvent => 'Dicadangkan';

  @override
  String get openInGoogleCalendar => 'Buka dalam Kalendar Google';

  @override
  String get shareWithAttendees => 'Kongsi dengan Peserta';

  @override
  String get unlinkCalendarEvent => 'Nyahpaut Acara Kalendar';

  @override
  String meetingNotesSubject(String title) {
    return 'Nota: $title';
  }

  @override
  String get previousResult => 'Hasil sebelumnya';

  @override
  String get nextResult => 'Hasil seterusnya';

  @override
  String get playFromHere => 'Main dari sini';

  @override
  String get shareConversationQuestion => 'Kongsi Perbualan?';

  @override
  String get conversationTasksEmptyMessage => 'Tugasan daripada perbualan ini akan dipaparkan di sini.';

  @override
  String get noPendingTasks => 'Tiada tugasan belum selesai';

  @override
  String nCompleted(int count) {
    return '$count selesai';
  }

  @override
  String get identifySpeaker => 'Kenal pasti penutur';

  @override
  String get couldNotLoadCheckout => 'Tidak dapat memuatkan halaman pembayaran. Semak sambungan anda dan cuba lagi.';

  @override
  String get phoneFreeCallLimitReached => 'Had panggilan percuma bulanan dicapai. Ia ditetapkan semula bulan depan.';

  @override
  String get couldNotLoadImportHistory => 'Tidak dapat memuatkan sejarah import';

  @override
  String get phoneCallButton => 'Panggil';

  @override
  String get searchContacts => 'Cari kenalan';

  @override
  String get phoneContactsAccessTitle => 'Benarkan Akses Kenalan';

  @override
  String get phoneSelectCountryTitle => 'Pilih Negara';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Tiada Nombor Disahkan';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Sahkan nombor anda untuk membuat panggilan melalui Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Tidak dapat memadam nombor ini';

  @override
  String get forgetDeviceConfirmTitle => 'Lupakan Peranti?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi akan berhenti menyambung ke peranti ini.';

  @override
  String get deviceForgottenMessage => 'Peranti dilupakan';

  @override
  String get unpairDeviceConfirmTitle => 'Nyahpadan Peranti?';

  @override
  String get rollBack => 'Kembalikan';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Diagnostik Peranti Omi';

  @override
  String get diagnosticsFailBadge => 'Gagal';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'disambung semula dalam $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}h';
  }

  @override
  String durationAgo(String duration) {
    return '$duration lalu';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Mengikut bahasa utama anda';

  @override
  String get creatorPayouts => 'Pembayaran Pencipta';

  @override
  String get sttLanguageOverride => 'Ganti';

  @override
  String get sttUsePrimaryLanguage => 'Guna Bahasa Utama';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Penyedia ini tidak menyokong $language, jadi ia menggunakan $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'RAM dikesan: $ram GB. Minimum disyorkan: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Model dikesan: $model (lebih lama daripada iPhone XS). Pengecaman pada peranti mungkin lebih perlahan.';
  }

  @override
  String get copyLogs => 'Salin Log';

  @override
  String get openProviderDocs => 'Buka Dokumentasi';

  @override
  String get getApiKey => 'Dapatkan Kunci API';

  @override
  String get showApiKey => 'Tunjukkan Kunci API';

  @override
  String get hideApiKey => 'Sembunyikan Kunci API';

  @override
  String removeVocabularyWord(String word) {
    return 'Alih keluar $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count perkataan',
      one: '1 perkataan',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Baki $remaining daripada $limit panggilan percuma bulan ini';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Baki $remaining daripada $limit panggilan percuma bulan ini · sehingga $minutes min setiap satu';
  }

  @override
  String get appCreators => 'Pencipta Apl';

  @override
  String get homeScreen => 'Skrin Utama';

  @override
  String get phoneCalls => 'Panggilan Telefon';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Melangkau audio senyap sebelum transkripsi untuk mengurangkan kos.';

  @override
  String get flashCustomFirmware => 'Pasang Perisian Tegar Tersuai';

  @override
  String get flashCustomFirmwareDescription => 'Pasang binaan perisian tegar tersuai';

  @override
  String get selectFirmwareZip => 'Pilih fail ZIP perisian tegar';

  @override
  String get customFirmwareWarning =>
      'Perisian tegar tersuai boleh merosakkan peranti anda. Pastikan ini binaan perisian tegar Omi yang sah, dan jangan putuskan sambungan semasa kemas kini.';

  @override
  String get firmwareFlashed => 'Perisian tegar dipasang';

  @override
  String get deviceWillRestart => 'Peranti anda akan dimulakan semula.';

  @override
  String get exportFailedTryAgain => 'Eksport gagal. Sila cuba lagi.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Peranti: $deviceName';
  }

  @override
  String get keepSubscription => 'Kekalkan Langganan';

  @override
  String get couldNotLoadPage => 'Tidak dapat memuatkan halaman ini. Semak sambungan anda dan cuba lagi.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Langkah $current daripada $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Tugas kongsi ini tidak ditemui atau pautan telah tamat tempoh.';

  @override
  String get sharedTasksUnknownSender => 'Seseorang';

  @override
  String get allow => 'Benarkan';

  @override
  String get permissionAllowed => 'Dibenarkan';

  @override
  String get permissionBlockedHint => 'Dimatikan dalam Tetapan. Benarkan di sana untuk menggunakannya.';

  @override
  String get useDifferentAccount => 'Gunakan Akaun Lain';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Langkah $current daripada $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Biarkan Omi berjalan selama beberapa hari. Perbualan, kenangan dan tugasan anda akan mula terisi.';

  @override
  String get cantFindDeviceHint =>
      'Tidak menjumpai peranti anda? Pastikan ia dihidupkan dan dekat dengan telefon, kemudian imbas semula.';

  @override
  String get scanAgain => 'Imbas Semula';

  @override
  String get howToPair => 'Cara Berpasangan';

  @override
  String get contactSupportAction => 'Hubungi Sokongan';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName di luar talian. Tekan butangnya untuk membangunkannya, kemudian cuba lagi.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Bateri $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'Kemas Kini Perisian Tegar OmiGlass';

  @override
  String get deviceConnecting => 'Menyambung…';

  @override
  String get recordOptionsTip => 'Petua: ketik anak panah pada butang rakam untuk merakam panggilan telefon.';

  @override
  String get firmwareUpdateFailedTitle => 'Kemas Kini Gagal';

  @override
  String get firmwareUpdateFailedMessage =>
      'Kemas kini tidak selesai. Peranti anda masih menggunakan perisian tegar semasa dan selamat digunakan. Pastikan ia dicas dan dekat dengan telefon, kemudian cuba lagi.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Kemas kini tidak dapat dimuat turun dan peranti anda tidak berubah. Semak sambungan internet, kemudian cuba lagi.';

  @override
  String get firmwareBatteryUnavailable =>
      'Tahap bateri belum tersedia. Tunggu sebentar dan sambung semula jika keadaan ini berterusan.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Bateri pada $level%. Cas peranti sekurang-kurangnya 30% sebelum mengemas kini.';
  }

  @override
  String get startUpdate => 'Mulakan Kemas Kini';

  @override
  String get otaNotSupported => 'Perisian tegar ini tidak boleh dikemas kini melalui Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Tidak dapat menyambung ke $deviceName. Pastikan ia hidup dan dekat, kemudian cuba lagi.';
  }

  @override
  String get otaUpdateUnavailable => 'Kemas kini ini tidak tersedia sekarang. Cuba lagi nanti.';

  @override
  String get otaStarting => 'Memulakan kemas kini…';

  @override
  String get otaStartFailed =>
      'Tidak dapat memulakan kemas kini. Semak nama dan kata laluan Wi-Fi, kemudian cuba lagi.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName sedang dimulakan semula dengan perisian tegar baharu.';
  }

  @override
  String get otaUpdateCancelled => 'Kemas kini dibatalkan';

  @override
  String get cancelUpdate => 'Batalkan Kemas Kini';

  @override
  String get otaKeepNearby => 'Semasa kemas kini, pastikan peranti hidup dan dekat, dan jangan tutup apl.';

  @override
  String get otaWifiConnecting => 'Menyambung ke Wi-Fi…';

  @override
  String get otaWifiConnected => 'Disambungkan ke Wi-Fi';

  @override
  String get otaWifiFailed => 'Tidak dapat menyertai Wi-Fi. Semak nama rangkaian dan kata laluan.';

  @override
  String get otaDownloadFailed => 'Muat turun perisian tegar gagal. Semak sambungan Wi-Fi dan cuba lagi.';

  @override
  String get otaInstallFailed => 'Pemasangan gagal. Peranti anda masih menggunakan perisian tegar semasa.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName telah dikemas kini dan akan dimulakan semula sendiri.';
  }

  @override
  String get showPassword => 'Tunjukkan kata laluan';

  @override
  String get hidePassword => 'Sembunyikan kata laluan';

  @override
  String get appNotFoundOrRemoved => 'Aplikasi ini tidak lagi tersedia';

  @override
  String get startupFailedTitle => 'Omi tidak dapat dimulakan';

  @override
  String get startupFailedMessage => 'Sesuatu tidak kena semasa Omi bermula. Semak sambungan anda, kemudian cuba lagi.';

  @override
  String get startupFailedConfigMessage =>
      'Binaan Omi ini mempunyai masalah konfigurasi. Ini bukan masalah dengan peranti anda. Hubungi sokongan dan sertakan butiran di bawah.';

  @override
  String get discardRecordingTitle => 'Buang Rakaman?';

  @override
  String get discardRecordingMessage => 'Sampel suara anda belum disimpan. Jika anda keluar sekarang, ia akan dibuang.';

  @override
  String get keepRecording => 'Teruskan Merakam';

  @override
  String get view => 'Lihat';

  @override
  String appDataAccessTitle(String appName) {
    return 'Benarkan akses $appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName akan menerima perbualan, memori dan rakaman anda di pelayan pembangunnya. Omi tidak bertanggungjawab atas cara data itu digunakan di sana.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName dinyahdayakan';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count penilaian',
      one: '1 penilaian',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Tangkapan skrin $index daripada $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Sembang dengan $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Tetapan $appName';
  }

  @override
  String get appOptions => 'Pilihan apl';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Anda kekal mempunyai akses sehingga akhir tempoh bil semasa.';

  @override
  String get chatSendMessage => 'Hantar mesej';

  @override
  String get chatAddAttachment => 'Tambah lampiran';

  @override
  String get removeAttachment => 'Alih keluar lampiran';

  @override
  String get chatRemoveSelectedText => 'Alih keluar teks petikan';

  @override
  String get chatOfflineHint => 'Anda di luar talian. Sambung semula untuk menghantar mesej.';

  @override
  String get chatReplyFailed => 'Omi tidak dapat membalas. Semak sambungan anda dan cuba lagi.';

  @override
  String disableAppNamed(String appName) {
    return 'Nyahdayakan $appName';
  }

  @override
  String get whatWentWrong => 'Apa yang tidak kena?';

  @override
  String get selectAReason => 'Pilih sebab';

  @override
  String get submit => 'Hantar';

  @override
  String get feedbackReasonTooVerbose => 'Terlalu panjang lebar';

  @override
  String get feedbackReasonIncorrect => 'Salah atau direka';

  @override
  String get feedbackReasonNotHelpful => 'Tidak membantu atau tidak berkaitan';

  @override
  String get feedbackReasonIgnoredInstructions => 'Tidak mengikut arahan';

  @override
  String get additionalFeedbackOptional => 'Maklum balas tambahan (pilihan)';

  @override
  String get helpful => 'Membantu';

  @override
  String daySummaryForDate(String date) {
    return 'Ringkasan Hari · $date';
  }

  @override
  String get chatStarterYesterday => 'Apa yang saya buat semalam?';

  @override
  String get chatStarterDoDifferently => 'Apa yang boleh saya lakukan secara berbeza hari ini?';

  @override
  String get chatStarterTeachMe => 'Boleh ajar saya sesuatu yang baharu?';

  @override
  String get thinking => 'Sedang berfikir';

  @override
  String get couldNotLoadWhatsNew => 'Tidak dapat memuatkan yang baharu';

  @override
  String get githubRepositoryUrl => 'URL Repositori GitHub';

  @override
  String get githubRepositoryUrlHint => 'Pautan ke repositori kod sumber apl anda';

  @override
  String get triggerEvents => 'Peristiwa Pencetus';

  @override
  String get noAppsInCategoryYet => 'Belum Ada Apl dalam Kategori Ini';

  @override
  String get scopes => 'Skop';

  @override
  String get aiAppGeneratorBannerTitle => 'Bina apl dengan AI dalam satu ketikan';

  @override
  String get refreshManifest => 'Muat semula manifest';

  @override
  String versionLabel(String version) {
    return 'Versi $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ pengguna';
  }

  @override
  String get discovery => 'Penemuan';

  @override
  String get chatBlockShowMore => 'Tunjukkan Lagi';

  @override
  String get chatBlockShowLess => 'Tunjukkan Kurang';

  @override
  String get triggerEvent => 'Peristiwa Pencetus';

  @override
  String get webhookUrl => 'URL Webhook';

  @override
  String get appHomeUrl => 'URL Laman Utama Aplikasi';

  @override
  String get authUrl => 'URL Pengesahan';

  @override
  String get setupCompletedUrl => 'URL Persediaan Selesai';

  @override
  String get chatToolsManifestUrl => 'URL Manifes Alat Sembang';

  @override
  String get invalidWebhookUrlError => 'Sila masukkan URL webhook yang sah';

  @override
  String get githubRepositoryUrlRequired => 'URL repositori GitHub diperlukan';

  @override
  String get removeScreenshot => 'Alih keluar tangkapan skrin';

  @override
  String get addScreenshot => 'Tambah tangkapan skrin';

  @override
  String get aiGenRegenerateIcon => 'Jana semula ikon';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count aplikasi',
      one: '1 aplikasi',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Jana keterangan';

  @override
  String get selectImageFileTitle => 'Pilih fail imej';

  @override
  String get selectThumbnailImageTitle => 'Pilih imej lakaran kecil';

  @override
  String get appIdNotFoundError => 'ID Aplikasi tidak ditemui';

  @override
  String get manifestRefreshedSuccess => 'Manifest berjaya dimuat semula';

  @override
  String get manifestRefreshFailed => 'Gagal memuat semula manifest';

  @override
  String get captureRecordingsSheetTitle => 'Rakaman perbualan ini';

  @override
  String get captureRecordingSeparate => 'Asingkan…';

  @override
  String get captureRecordingSeparateTitle => 'Asingkan rakaman ini?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording akan dipaparkan sebagai perbualan tersendiri dan tidak akan dikumpulkan dengan acara ini lagi.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Asingkan';

  @override
  String get captureRecordingSeparateFailed => 'Tidak dapat mengasingkan. Cuba lagi.';

  @override
  String get captureRecordingOpenFailed => 'Tidak dapat membuka rakaman ini.';

  @override
  String get captureRecordingViewing => 'Anda sedang melihat rakaman ini';

  @override
  String captureRecordedBy(String devices) {
    return 'Dirakam oleh $devices';
  }

  @override
  String get captureSourceDesktop => 'Desktop';

  @override
  String get renameConversation => 'Namakan semula';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman',
      one: '1 rakaman',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Loket';

  @override
  String get conversationDeveloperTools => 'Alat pembangun dalam perbualan';

  @override
  String get conversationDeveloperToolsDescription =>
      'Tunjukkan Salin ID Perbualan dan Uji Gesaan dalam menu perbualan';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count lagi',
      many: '$count lagi',
      few: '$count lagi',
      one: '1 lagi',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Rakaman & Transkripsi';

  @override
  String get notificationsAndDisplay => 'Pemberitahuan & Paparan';

  @override
  String get helpAndAbout => 'Bantuan & Perihal';

  @override
  String get speakerTagPromptTitle => 'Bantu Omi mengenal pasti suara';

  @override
  String get speakerTagPromptIsThisYou => 'Adakah ini anda?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Adakah ini $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Siapakah ini?';

  @override
  String get speakerTagPromptThatsMe => 'Itu saya';

  @override
  String get speakerTagPromptNotMe => 'Bukan saya';

  @override
  String get speakerTagPromptSomeoneNew => 'Orang baharu';

  @override
  String get speakerTagPromptDontKnow => 'Orang yang saya tidak kenal';

  @override
  String get speakerTagPromptNotSure => 'Tidak pasti';

  @override
  String get speakerTagPromptPlayClip => 'Main klip';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Ingat suara orang yang anda namakan';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi menyimpan sampel suara pendek supaya dapat mengenali mereka lain kali. Anda boleh mengubahnya bila-bila masa dalam Tetapan.';

  @override
  String get speakerTagPromptThanks => 'Terima kasih! Omi akan lebih baik mengenal pasti suara.';

  @override
  String get speakerTagPromptNameHint => 'Nama mereka';

  @override
  String get speakerTagPromptClipUnavailable => 'Tidak dapat memainkan klip ini';

  @override
  String get speakerTagPromptAnswerFailed => 'Tidak dapat menyimpan. Sila cuba lagi.';

  @override
  String get voiceSettingsAskToTag => 'Minta saya tandakan suara';

  @override
  String get voiceSettingsAskToTagSubtitle =>
      'Sekali-sekala, Omi akan bertanya siapa yang bercakap dalam perbualan terkini anda';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Apabila anda menamakan seseorang, Omi menyimpan sampel suara pendek supaya dapat mengenalinya lain kali';

  @override
  String get leaveBlank => 'Biarkan kosong';

  @override
  String get mcpOAuthSetup =>
      'Di claude.ai, tambahkan penyambung tersuai dan tampal URL pelayan. Jika Claude meminta OAuth Client ID lanjutan, gunakan nilai di bawah dan biarkan rahsia kosong — jangan sesekali gunakan kunci API MCP anda sebagai rahsia OAuth.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Tambah ke ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'Di Claude Desktop → Settings → Connectors, tambahkan penyambung tersuai dan tampal URL pelayan. Jika Claude meminta OAuth Client ID lanjutan, gunakan nilai di bawah dan biarkan rahsia kosong — jangan sesekali gunakan kunci API MCP anda sebagai rahsia OAuth.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Transkripsi tidak tersedia, rakaman diteruskan pada peranti dan akan diproses kemudian';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Transkripsi tertunggak $pending/$total';
  }

  @override
  String get captureSourceCall => 'Panggilan';

  @override
  String get captureSourcePhoneMic => 'Mikrofon telefon';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Sambung';

  @override
  String get finish => 'Selesai';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Loket dijeda · disambung apabila anda selesai';

  @override
  String get pendantIsListeningTitle => 'Loket anda sedang mendengar';

  @override
  String get oneSourceAtATime => 'Omi merakam daripada satu sumber pada satu masa.';

  @override
  String get recordWithPhoneInstead => 'Rakam dengan telefon sebaliknya';

  @override
  String get pendantPausesUntilYouFinish => 'Loket dijeda sehingga anda selesai';

  @override
  String get pendantPausesDuringCall => 'Loket dijeda semasa panggilan';

  @override
  String get keepUsingPendant => 'Terus guna loket';

  @override
  String get recordWith => 'Rakam dengan';

  @override
  String get moreWaysToRecord => 'Lebih banyak cara merakam';

  @override
  String get openCall => 'Buka panggilan';

  @override
  String get captureRecoveryBannerTitle => 'Omi tidak menghantar audio';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Hentikan Transcribe Later pada loket anda sebelum merakam dengan telefon.';

  @override
  String get captureNotTranscribing => 'Tiada transkripsi';

  @override
  String get captureAudioSavedTranscribesLater => 'Audio disimpan, ditranskripsi kemudian';

  @override
  String get captureBannerTryReconnect => 'Cuba sambung semula';

  @override
  String get captureBannerRetrySync => 'Cuba segerak semula';

  @override
  String get captureWedgeBleExplanation =>
      'Pautan Bluetooth ke Omi anda tersekat, jadi audio tidak sampai ke aplikasi. Omi terus merakam pada peranti dan akan disegerakkan apabila pautan pulih. Mencuba semula menyambung semula pautan; jika ia terus gagal, semak peranti anda di Tetapan > Peranti.';

  @override
  String get captureConnecting => 'Menyambung…';

  @override
  String get captureNoAudioDetail => 'Pendant disambungkan, tetapi tiada audio mencapai telefon anda';

  @override
  String get captureIngressNeedsReconnect => 'Audio tidak mencapai aplikasi — sambungkan semula Omi anda';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Aplikasi tidak lagi dapat menerima audio daripada peranti Omi dan tidak dapat memulihkan sambungan secara automatik. Putuskan sambungan dan sambungkan semula peranti — daripada tetapan peranti, atau dengan mematikan dan menyalakannya. Audio yang disimpan pada peranti akan disegerakkan kemudian.';

  @override
  String get captureStillRecording => 'Masih merakam';

  @override
  String get captureMicInUseElsewhere => 'Mikrofon digunakan oleh apl lain';

  @override
  String get captureMicInterruptedDetail =>
      'Panggilan atau apl lain sedang menggunakan mikrofon, jadi Omi tidak dapat mendengar sekarang. Omi akan bersambung sendiri apabila mikrofon bebas. Semua yang dirakam sebelum ini selamat.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Perkhidmatan pertuturan-ke-teks tersuai anda tidak dapat dicapai. Omi menyimpan audio pada telefon ini dan menghantarnya apabila perkhidmatan kembali. Tiada apa yang hilang.';

  @override
  String get captureStarting => 'Memulakan…';

  @override
  String get capturePhoneStorageFull => 'Storan telefon penuh';

  @override
  String get captureStorageAlmostFull => 'Storan hampir penuh';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name dan lain-lain';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Dengar jawapan Omi';

  @override
  String get deviceOnboardingVoiceReplySample =>
      'Baik. Mesyuarat anda yang seterusnya bermula dalam masa dua puluh minit.';

  @override
  String get deviceOnboardingAllSetTitle => 'Semuanya Sudah Sedia';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Ketik baris untuk menyemak atau mengubahnya.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'Apabila anda bertanya dengan butang, Omi boleh membaca jawapannya dengan kuat.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Dengar jawapan terakhir anda';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Memainkan jawapan terakhir anda...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Melalui $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Melalui pembesar suara telefon';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Melalui output audio semasa';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Jawapan kekal di skrin. Tiada apa yang terucap.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Persendirian. Bercakap hanya melalui AirPods, Bluetooth atau fon kepala berwayar.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Menggunakan pembesar suara telefon apabila tiada fon kepala disambungkan.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi akan terus senyap. Jawapan masih muncul dalam apl.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device disambungkan. Omi akan bercakap di sini.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Tiada fon kepala disambungkan. Omi kekal senyap sehingga anda menyambung beberapa.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Dimainkan melalui $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Dimainkan dengan kuat melalui pembesar suara telefon.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Anda boleh menukar ini pada bila-bila masa di $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Main semula lawatan ini pada bila-bila masa dalam $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Fon kepala';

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
  String get usageMinutes => 'minit';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Tugas';

  @override
  String get usageMonth => 'Bulan Ini';

  @override
  String get usageYear => 'Tahun Ini';

  @override
  String get usageAll => 'Sepanjang Masa';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Penampilan';

  @override
  String get appearanceSystem => 'Sistem';

  @override
  String get appearanceLight => 'Cerah';

  @override
  String get appearanceDark => 'Gelap';

  @override
  String get chatDiscardRecording => 'Buang';

  @override
  String get voiceQuestionNoSpeech => 'Tidak dapat mendengarnya — cuba lagi';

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
  String get searchPeople => 'Cari orang';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Tambah \"$query\" sebagai orang baru';
  }

  @override
  String showAllPeople(int count) {
    return 'Tunjukkan semua $count orang';
  }

  @override
  String chatGreeting(String name) {
    return 'Hai $name, tanya apa sahaja';
  }

  @override
  String get activity => 'Aktiviti';

  @override
  String get places => 'Tempat';

  @override
  String get recaps => 'Ringkasan';

  @override
  String get recent => 'Terkini';

  @override
  String get searchPartialFailure => 'Sesetengah hasil tidak dapat dimuatkan';

  @override
  String get peopleSearchPlaceholder => 'Cari orang';

  @override
  String get peopleNotHeardYet => 'Belum didengar';

  @override
  String get peopleRecent => 'Terkini';

  @override
  String get deletePeopleMessage =>
      'Ini akan mengalih keluar sampel suara mereka dan tidak boleh dibuat asal. Ucapan mereka dalam perbualan lalu menjadi penutur tanpa nama.';

  @override
  String get personTalkTime => 'Masa bercakap';

  @override
  String get personLastHeard => 'Terakhir didengar';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Padam $count orang?',
      one: 'Padam 1 orang?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Perlu Suara';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count orang',
      one: '1 orang',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Tiada Orang yang Sepadan';

  @override
  String get deselectAll => 'Nyahpilih Semua';

  @override
  String get voiceRecognitionSettings => 'Pengecaman Suara';

  @override
  String get greetingMorning => 'Selamat pagi';

  @override
  String get greetingAfternoon => 'Selamat petang';

  @override
  String get greetingEvening => 'Selamat malam';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Apa yang anda ingin tahu?';

  @override
  String get askSuggestDecide => 'Apa yang saya putuskan hari ini?';

  @override
  String get askSuggestOwe => 'Apa yang masih saya berhutang kepada orang?';

  @override
  String get askSuggestNotice => 'Apa yang Omi perasan?';

  @override
  String get pastChats => 'Sembang lepas';

  @override
  String get newChat => 'Sembang baharu';

  @override
  String get startFresh => 'Mula semula';

  @override
  String get noPastChats => 'Sembang anda dengan Omi dipaparkan di sini.';

  @override
  String get deleteChatQuestion => 'Padam sembang ini?';

  @override
  String get deleteChatMessage => 'Ia hilang daripada sembang lepas buat selamanya.';

  @override
  String get deleteChat => 'Padam sembang';

  @override
  String get appsAskWith => 'Tanya Omi dengan';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count perbualan hari ini.',
      one: '1 perbualan hari ini.',
      zero: 'Tiada perbualan hari ini.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Apa yang ada di skrin';

  @override
  String get meetingScreenshotFallbackCaption => 'Tangkapan skrin daripada mesyuarat ini';

  @override
  String get deleteMeetingScreenshotTitle => 'Padam tangkapan skrin?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Ini akan mengalih keluar tangkapan skrin daripada nota mesyuarat ini. Tindakan ini tidak boleh dibuat asal.';

  @override
  String get conversationSummaryFailed => 'Ringkasan gagal';

  @override
  String get reconnectionsRecent => 'Sambungan semula (7 hari lepas)';

  @override
  String get failedConnections => 'Sambungan gagal';

  @override
  String get failedConnectionsRecent => 'Sambungan gagal (7 hari lepas)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count sejak pemasangan';
  }

  @override
  String get peopleFilterLowConfidence => 'Keyakinan rendah';

  @override
  String get peopleFilterPinned => 'Disemat';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count disemat',
      one: '1 disemat',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Disahkan';

  @override
  String get confidenceLikely => 'Mungkin';

  @override
  String get confidenceUnverified => 'Belum disahkan';

  @override
  String confidenceMeterLabel(String level) {
    return 'Keyakinan: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Anda melabel $count kali',
      one: 'Anda melabel sekali',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dipilih dalam $count cadangan',
      one: 'Dipilih dalam 1 cadangan',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Anda mengesahkan $count label automatik',
      one: 'Anda mengesahkan 1 label automatik',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Dilabel secara automatik, belum disahkan';

  @override
  String get confidenceReasonNeverConfirmed => 'Tidak pernah disahkan';

  @override
  String get confidenceReasonCorrected => 'Anda membetulkan padanannya';

  @override
  String get confidenceReasonVoiceReady => 'suara disimpan';

  @override
  String get confidenceReasonNeedsVoice => 'belum ada sampel suara';

  @override
  String get confidenceReasonNotHeard => 'belum didengar';

  @override
  String get confidenceSheetTitle => 'Keyakinan';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi mengenali suara $name, dan anda telah mengesahkannya.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi biasanya mengenali suara $name, tetapi anda baru mengesahkannya beberapa kali.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Anda belum melabel atau mengesahkan $name lagi, jadi Omi tidak pasti sama ada ia mengenali suara mereka.';
  }

  @override
  String get confidenceEvidenceHeader => 'Bukti';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dilabel oleh anda dalam $count perbualan',
      one: 'Dilabel oleh anda dalam 1 perbualan',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ya pada $count cadangan',
      one: 'Ya pada 1 cadangan',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dipilih dalam $count cadangan',
      one: 'Dipilih dalam 1 cadangan',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Anda mengesahkan $count label automatik',
      one: 'Anda mengesahkan 1 label automatik',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Anda menukar $count label automatik kepada orang lain',
      one: 'Anda menukar 1 label automatik kepada orang lain',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count label automatik belum disahkan',
      one: '1 label automatik belum disahkan',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Sampel suara sedia';

  @override
  String get evidenceNoVoice => 'Belum ada sampel suara';

  @override
  String get evidenceNotHeard => 'Belum didengar dalam perbualan';

  @override
  String get evidenceNothing => 'Anda belum melabel atau mengesahkan mereka';

  @override
  String get effectCountsALot => 'Sangat membantu';

  @override
  String get effectCounts => 'Membantu';

  @override
  String get effectCountsALittle => 'Sedikit membantu';

  @override
  String get effectBarelyCounts => 'Hampir tidak membantu';

  @override
  String get effectCountsAgainst => 'Merugikan';

  @override
  String get effectNeeded => 'Diperlukan untuk Disahkan';

  @override
  String get confidenceToReachConfirmed => 'Untuk mencapai Disahkan';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi juga memerlukan sampel suara $name. Labelkan mereka dengan “Ingat suara” dihidupkan.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name telah Disahkan. Tiada apa-apa lagi yang perlu anda buat.';
  }

  @override
  String get confidenceFootnote =>
      'Label dan pengesahan daripada anda paling penting. Label automatik kurang bermakna sehingga anda mengesahkannya.';

  @override
  String get personWhyConfidence => 'Kenapa?';

  @override
  String pinPersonTitle(String name) {
    return 'Semat $name';
  }

  @override
  String get pinAction => 'Semat';

  @override
  String get unpinAction => 'Nyahsemat';

  @override
  String personPinnedToast(String name) {
    return '$name disemat';
  }

  @override
  String personUnpinnedToast(String name) {
    return '$name dinyahsemat';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Kenapa $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Padam $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name disemat. Sampel suara mereka dibuang, Omi berhenti mengenali mereka, dan transkrip lama memaparkan mereka sebagai penutur tanpa nama. Tindakan ini tidak boleh dibatalkan.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Padam $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count orang yang Omi tidak pasti',
      one: '1 orang yang Omi tidak pasti',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'Kebanyakannya nama yang tersalah dengar. Semak dan buang yang bukan sebenar.';

  @override
  String get reviewAction => 'Semak';

  @override
  String get cleanUpTitle => 'Pembersihan';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi tidak pasti tentang $count orang ini. Kebanyakannya nama yang tersalah dengar daripada transkrip. Nyahtanda sesiapa yang anda mahu kekalkan.',
      one: 'Omi tidak pasti tentang orang ini. Nyahtanda untuk mengekalkannya.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Orang yang disemat tidak pernah disertakan dalam Pembersihan.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Padam $count orang',
      one: 'Padam 1 orang',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count orang dipadam',
      one: '1 orang dipadam',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Tiada apa untuk dibersihkan';

  @override
  String get cleanUpNothingMessage => 'Omi tidak ragu tentang sesiapa sekarang.';

  @override
  String get selectAllSkipsPinned =>
      'Pilih Semua melangkau orang yang disemat. Padamkan mereka satu demi satu dari halaman mereka.';

  @override
  String get pinnedNotSelectable => 'Disemat, tidak boleh dipilih';

  @override
  String get ignoredVoicesTitle => 'Suara diabaikan';

  @override
  String get ignoredVoicesSubtitle => 'TV, podcast dan suara lain yang anda tandakan sebagai “Bukan orang”';

  @override
  String get ignoredVoicesEmpty => 'Tiada suara diabaikan';

  @override
  String get restoreAction => 'Pulihkan';

  @override
  String get voiceRestoredToast => 'Omi mungkin bertanya tentang suara ini lagi';

  @override
  String get speakerTagPromptSomeoneElse => 'Orang lain…';

  @override
  String get speakerTagPromptNotAPerson => 'Bukan orang';

  @override
  String get speakerTagPromptNotSureAction => 'Tidak pasti';

  @override
  String get speakerTagPromptThatsMeAction => 'Itu saya';

  @override
  String get speakerTagPromptClosestVoices => 'Suara terdekat';

  @override
  String get speakerTagPromptRecentPeople => 'Orang yang anda bualkan baru-baru ini';

  @override
  String get voiceMatchClose => 'Padanan rapat';

  @override
  String get voiceMatchPossible => 'Padanan mungkin';

  @override
  String get voiceMatchWeak => 'Padanan lemah';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Padanan suara: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Jawapan anda membantu Omi mengenali suara ini pada masa akan datang.';

  @override
  String get speakerTagPromptHintOwner => 'Jawapan anda hanya melabel petikan yang dimainkan.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Disimpan sebagai $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Disimpan sebagai anda';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi tidak akan bertanya tentang suara ini lagi';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Dilabel sebagai $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Dilabel sebagai anda';

  @override
  String get speakerTagPromptNotAPersonToast => 'Ditandakan sebagai bukan orang';

  @override
  String get speakerTagPromptRejectedToast => 'Label dibuang';

  @override
  String get whoIsItTitle => 'Siapa ini?';

  @override
  String get newPersonEllipsis => 'Orang baharu…';

  @override
  String addNamedPersonAction(String name) {
    return 'Tambah “$name”';
  }

  @override
  String get everyoneHeader => 'Semua orang';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Terpakai pada setiap baris daripada penutur ini';

  @override
  String get collapseAction => 'Runtuhkan';

  @override
  String get speakerTagPromptNotMeAction => 'Bukan saya';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Labelkan mereka dalam $count lagi perbualan.',
      one: 'Labelkan mereka dalam 1 lagi perbualan.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Hidupkan Omi dalam Pintasan → Siri. Katakan “$askPhrase” atau “$questionPhrase”, kemudian ajukan soalan anda.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Anda juga boleh katakan “$searchPhrase for what I did today”.';
  }

  @override
  String get updateOmi => 'Kemas kini Omi';

  @override
  String updateVersionReady(String version) {
    return 'Versi $version sudah sedia';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version sudah sedia';
  }

  @override
  String get updateAvailableTitle => 'Kemas kini tersedia';

  @override
  String get updateAvailableMessage => 'Versi baharu Omi sudah sedia, dengan pembetulan dan penambahbaikan.';

  @override
  String get updateRequiredTitle => 'Kemas kini diperlukan';

  @override
  String get updateRequiredMessage =>
      'Versi Omi ini tidak lagi disokong. Kemas kini untuk terus merakam dan menyegerakkan.';

  @override
  String get exportingAllData =>
      'Mengeksport data anda… Biarkan Omi terbuka; akaun besar mungkin mengambil masa beberapa minit.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count penutur',
      one: '1 penutur',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Buang Salinan Tersegerak Secara Automatik';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Salinan tersegerak dipadam selepas $days hari';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Memadam salinan setempat $days hari selepas segerak. Salinan awan dikekalkan.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count baris dilabel',
      one: '1 baris dilabel',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Suara dipelajari',
        'pending': 'Mempelajari suara…',
        'disabled': 'Penyimpanan suara dimatikan',
        'other': 'Suara belum dipelajari',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi akan mengecam $name pada masa akan datang.',
        'pending': 'Ini mengambil masa beberapa saat.',
        'disabled': 'Hidupkan penyimpanan suara dalam Tetapan supaya Omi dapat mengecam $name.',
        'other': 'Omi memerlukan lebih banyak pertuturan yang jelas daripada $name dan akan terus mencuba.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ditemui dalam $count perbualan terdahulu',
      one: 'Ditemui dalam 1 perbualan terdahulu',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Mungkin',
        'soundsLike': 'Kedengaran seperti $name',
        'notPerson': 'Bukan $name',
        'alsoTitle': 'Adakah ini juga $name?',
        'alsoBody': 'Omi menemui suara yang sama dalam perbualan terdahulu.',
        'confirmed': 'Anda telah mengesahkan label ini',
        'other': 'Semak',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration daripada suara ini';
  }

  @override
  String get findDeviceNoneTitle => 'Kami tidak menemui Omi anda';

  @override
  String get findDeviceNoneMessage => 'Hidupkannya dan pegang berhampiran telefon anda.';

  @override
  String get startupFailedDetails => 'Butiran';

  @override
  String get couldNotLoadApiKeys => 'Tidak dapat memuatkan kunci API.';

  @override
  String get speakerTagPromptNoAction => 'Tidak…';

  @override
  String get diagnosticsRightNow => 'Sekarang';

  @override
  String get diagnosticsLast7Days => '7 Hari Lepas';

  @override
  String get diagnosticsConnectedFor => 'Disambungkan selama';

  @override
  String get diagnosticsVerdictReconnects => 'Bersambung semula sendiri';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Terputus seketika, kembali dalam kira-kira $duration setiap kali';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Tiada pemutusan minggu ini';

  @override
  String get diagnosticsVerdictTrouble => 'Menghadapi masalah sambungan';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Sambungan gagal dalam 24 jam lepas: $count';
  }

  @override
  String get diagnosticsDrops => 'Pemutusan';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'kira-kira $count sejam';
  }

  @override
  String get diagnosticsLongestGap => 'Jurang terpanjang';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Sejak dipasangkan: $drops sambungan semula, $failed sambungan gagal.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return '$duration lepas';
  }

  @override
  String get chatReplyOffline => 'Tidak dapat menyambung. Semak sambungan anda dan cuba lagi.';

  @override
  String get chatReplyServerError => 'Sesuatu telah berlaku di pihak kami. Sila cuba lagi.';

  @override
  String get chatReplyTimeout => 'Respons mengambil masa terlalu lama. Sila cuba lagi.';

  @override
  String get chatReplyNotSignedIn => 'Anda belum log masuk. Log masuk dan cuba lagi.';

  @override
  String get chatAppsLoadFailed => 'Tidak dapat memuatkan aplikasi sembang. Sila cuba lagi.';

  @override
  String get assistantVoiceSettingsTitle => 'Suara';

  @override
  String get assistantVoice => 'Suara Pembantu';

  @override
  String get voiceSharedAcrossDevices => 'Pilihan suara anda dikongsi merentas mudah alih dan desktop.';

  @override
  String get readChatRepliesAloud => 'Baca balasan sembang dengan kuat';

  @override
  String get readChatRepliesAloudDescription => 'Hanya bercakap apabila Respons Suara membenarkannya.';

  @override
  String get voicePreviewSample => 'Hai, saya Omi. Ini suara saya.';

  @override
  String get peopleStatsIncomplete => 'Kiraan mungkin tidak lengkap.';

  @override
  String get previousDay => 'Hari sebelumnya';

  @override
  String get nextDay => 'Hari berikutnya';

  @override
  String noTasksOnDate(Object date) {
    return 'Tiada tugas pada $date';
  }

  @override
  String get reprocessingConversationProgress => 'Memproses semula perbualan…';

  @override
  String get conversationReprocessed => 'Perbualan dikemas kini';

  @override
  String get loadingTranscript => 'Memuatkan transkrip…';

  @override
  String get transcriptLoadFailed => 'Tidak dapat memuatkan transkrip.';

  @override
  String get processingConversationProgress => 'Memproses perbualan…';

  @override
  String get conversationProcessingFailedMessage => 'Perbualan ini tidak dapat diproses.';

  @override
  String get waitForReprocessing => 'Tunggu sehingga pemprosesan semula selesai.';

  @override
  String get unnamedSpeakerLabel => 'Penceramah';

  @override
  String get unresolvedSpeakersNotice =>
      'Label pembesar suara mungkin tidak sepadan merentasi rakaman dalam perbualan ini.';

  @override
  String get unresolvedSpeakersTitle => 'Perihal Label Pembicara';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi tidak dapat membezakan suara lain merentasi rakaman. Ketik label pembicara untuk menamakan siapa yang bercakap.';

  @override
  String get nameSpeakerTitle => 'Namakan Pembicara';

  @override
  String get playbackPreparingAudio => 'Menyediakan Audio…';

  @override
  String get playbackBackToCurrent => 'Kembali ke Semasa';

  @override
  String get playbackAudioUnavailable => 'Audio Tidak Tersedia';

  @override
  String get playbackAudioLoadFailed => 'Audio Tidak Dapat Dimuatkan';

  @override
  String get playbackAudioNetworkFailed => 'Semak Sambungan';

  @override
  String get dismiss => 'Tutup';

  @override
  String get showOnLockScreen => 'Tunjukkan pada skrin kunci';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Akaun ini sedang dipadamkan. Log masuk dengan akaun lain, atau tunggu beberapa minit dan cuba lagi.';

  @override
  String get onboardingSetupTitle => 'Menyediakan Omi anda';

  @override
  String get onboardingSetupSubtitle => 'Beri Omi sedikit masa untuk memperibadikan';

  @override
  String get onboardingSetupStepWorkspace => 'Menyediakan ruang kerja anda';

  @override
  String get onboardingSetupStepLanguage => 'Menala transkripsi mengikut bahasa anda';

  @override
  String get onboardingSetupStepMemory => 'Menyediakan memori anda';

  @override
  String get onboardingSetupStepDevices => 'Menyambungkan peranti anda';

  @override
  String get onboardingSetupStepPersonalize => 'Memperibadikan pengalaman anda';

  @override
  String get onboardingRatingPromptTitle => 'Adakah anda menikmati Omi?';

  @override
  String get onboardingRatingPromptYes => 'Ya';

  @override
  String get onboardingRatingPromptNo => 'Tidak';

  @override
  String get partialRecording => 'Rakaman separa';

  @override
  String get importTranscriptFiles => 'Fail transkrip';

  @override
  String get importTranscriptFilesDescription => 'Pilih transkrip SRT, VTT atau TXT, atau ZIP yang mengandunginya';

  @override
  String get importTooManyAttempts => 'Terlalu banyak import sekarang. Cuba lagi kemudian.';

  @override
  String get importFileTooLarge => 'Fail ini terlalu besar untuk diimport.';

  @override
  String get importUnsupportedFileType => 'Jenis fail ini tidak boleh diimport.';

  @override
  String get reviewTitle => 'Semakan';

  @override
  String get reviewEntryTitle => 'Soalan untuk anda';

  @override
  String reviewRemaining(int count) {
    return '$count lagi';
  }

  @override
  String get reviewQuestionSpeaker => 'Siapa yang berkata ini?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Orang yang sama dengan “$name”?';
  }

  @override
  String get reviewSpellingContext => 'Konteks perbualan';

  @override
  String get reviewQuestionSpelling => 'Bagaimana ejaannya?';

  @override
  String get reviewPlayClip => 'Main klip';

  @override
  String get reviewStopClip => 'Henti klip';

  @override
  String get reviewOpenDetailsHint => 'Membuka butiran';

  @override
  String get reviewAnswerMe => 'Saya';

  @override
  String get reviewAnswerOther => 'Lain-lain';

  @override
  String get reviewAddTask => 'Tambah Tugasan';

  @override
  String get reviewAnswerFailed => 'Jawapan anda tidak dapat disimpan. Cuba lagi.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Jawapan ini melabel $count perbualan';
  }

  @override
  String get reviewUnknownSpeaker => 'Penutur tidak dikenali';

  @override
  String get reviewNewPersonName => 'Nama mereka';

  @override
  String get reviewSomeoneElse => 'Orang lain…';

  @override
  String get reviewConfirm => 'Sahkan';

  @override
  String reviewConfirmPerson(String name) {
    return 'Sahkan $name';
  }

  @override
  String get reviewNotSure => 'Tidak pasti';

  @override
  String get reviewOpenConversation => 'Perbualan';

  @override
  String get reviewTaskField => 'Tugasan';

  @override
  String get reviewDue => 'Tarikh akhir';

  @override
  String get reviewNoDate => 'Tiada';

  @override
  String get reviewProject => 'Projek';

  @override
  String get reviewReasonAlreadyDone => 'Sudah selesai';

  @override
  String get reviewReasonNotMine => 'Bukan milik saya';

  @override
  String get reviewReasonNotUseful => 'Tidak berguna';

  @override
  String get reviewYesMerge => 'Ya, gabungkan';

  @override
  String reviewConversationCount(int count) {
    return 'Perbualan: $count';
  }

  @override
  String get reviewSpellingCustom => 'Taip sendiri';

  @override
  String get reviewLoadFailed => 'Soalan anda tidak dapat dimuatkan.';

  @override
  String get reviewCaughtUpTitle => 'Tiada apa untuk dijawab';

  @override
  String get reviewCaughtUpBody => 'Omi hanya akan bertanya di sini apabila memerlukan anda.';

  @override
  String get reviewRecentChanges => 'Perubahan Terkini';

  @override
  String get reviewChangeAfter => 'Selepas';

  @override
  String get reviewChangeBefore => 'Sebelum';

  @override
  String get reviewChangeRemoved => 'Dikeluarkan daripada senarai aktif';

  @override
  String get reviewChangesIntro =>
      'Apa yang Omi ubah sendiri dalam 30 hari lepas. Buat asal apa-apa yang nampak salah.';

  @override
  String get reviewChangeUndone => 'Dibuat asal. Omi tidak akan mengulanginya sendiri.';

  @override
  String get reviewChangeFailed => 'Perubahan ini tidak dapat dikemas kini. Cuba lagi.';

  @override
  String get reviewChangesLoadFailed => 'Perubahan terkini tidak dapat dimuatkan.';

  @override
  String get reviewNoChangesTitle => 'Belum ada perubahan';

  @override
  String get reviewNoChangesBody => 'Apabila Omi mengemas nota anda, perubahan akan muncul di sini.';

  @override
  String get reviewChangesSectionTerms => 'Nama dan istilah';

  @override
  String get reviewChangesSectionTitles => 'Tajuk dan ringkasan';

  @override
  String get reviewChangesSectionOther => 'Perubahan lain';

  @override
  String get reviewChangeUndoAll => 'Buat asal semua';

  @override
  String get reviewChangeViewConversation => 'Lihat perbualan';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Tidak dapat membuat asal $failed daripada $total. Cuba lagi.';
  }

  @override
  String get reviewShowMore => 'Tunjuk Lagi';

  @override
  String get entityKeptCurrent => 'Dikemas kini oleh Omi';

  @override
  String get entityNotRight => 'Tidak betul?';

  @override
  String get entityCorrectionTitle => 'Apa yang tidak betul?';

  @override
  String get entityCorrectionHint => 'Beritahu Omi apa yang perlu dibetulkan';

  @override
  String get entityCorrectionSaved => 'Terima kasih. Omi akan membetulkannya.';

  @override
  String get entityCorrectionFailed => 'Pembetulan anda tidak dapat dihantar. Cuba lagi.';

  @override
  String get entityLoadFailed => 'Halaman ini tidak dapat dimuatkan.';

  @override
  String get entityProject => 'Projek';

  @override
  String get entityProjects => 'Projek';

  @override
  String get entityDecisions => 'Keputusan';

  @override
  String get entityOpenTasks => 'Tugasan terbuka';

  @override
  String get entityOpenThreads => 'Topik terbuka';

  @override
  String entityWaitingOn(String name) {
    return 'Menunggu $name';
  }

  @override
  String entityDue(String date) {
    return 'Tarikh akhir $date';
  }

  @override
  String get entityWhatOmiKnows => 'Apa yang Omi tahu';

  @override
  String get entityRecentConversations => 'Perbualan terkini';

  @override
  String get tasksNoProject => 'Tiada projek';

  @override
  String get tasksGroupByProject => 'Kumpulkan mengikut Projek';

  @override
  String get tasksGroupByDate => 'Kumpulkan mengikut Tarikh';

  @override
  String get dreamReportTitle => 'Laporan Dream';

  @override
  String get dreamReportLiveBanner =>
      'Dream menggunakan perubahan ini sendiri. Buat asal mana-mana dalam Perubahan Terkini.';

  @override
  String get dreamReportRunNow => 'Jalankan Sekarang';

  @override
  String get dreamReportRunLimit => 'Tiada larian manual lagi hari ini';

  @override
  String get dreamReportRunInProgress => 'Satu pusingan sedang berjalan. Cuba lagi dalam seminit.';

  @override
  String get dreamReportRunFailed => 'Tidak dapat menjalankan Dream. Cuba lagi.';

  @override
  String get dreamReportIdle => 'Belum ada yang baharu untuk disemak.';

  @override
  String get dreamReportLoadFailed => 'Tidak dapat memuatkan laporan Dream.';

  @override
  String get dreamReportEmptyTitle => 'Belum ada pusingan';

  @override
  String get dreamReportEmptyBody =>
      'Dream menjalankan satu pusingan di latar belakang apabila aktiviti baharu terkumpul, atau setiap kali anda ketik Jalankan Sekarang.';

  @override
  String get dreamReportScheduled => 'Berjadual';

  @override
  String get dreamReportManual => 'Manual';

  @override
  String dreamReportFailed(String error) {
    return 'Gagal ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Berhenti pada had masa';

  @override
  String get dreamReportNothingFound => 'Tiada yang perlu dibetulkan';

  @override
  String get dreamReportWouldFix => 'Akan membetulkan';

  @override
  String get dreamReportFixed => 'Dibetulkan';

  @override
  String get dreamReportWouldAsk => 'Akan bertanya kepada anda';

  @override
  String get dreamReportWouldSuggestTasks => 'Akan mencadangkan tugasan';

  @override
  String get dreamReportLearnedWords => 'Perkataan yang dipelajari';

  @override
  String get dreamReportDeletedItem => 'Item dipadam';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count larian manual lagi hari ini',
      one: '1 larian manual lagi hari ini',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes pembetulan',
      one: '1 pembetulan',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks cadangan',
      one: '1 cadangan',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Jawapan disimpan untuk petikan ini.';

  @override
  String get pinPersonDescription =>
      'Orang yang dipin kekal di bahagian atas senarai Orang anda dan tidak dialih keluar oleh Pembersihan.';

  @override
  String get chatAppsProblemFailed => 'Sesuatu telah berlaku. Cuba lagi.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app telah disambungkan';
  }

  @override
  String get chatAppsRefreshFailed => 'Tidak dapat muat semula. Menunjukkan apa yang kami lihat kali terakhir.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Baca sahaja. Balas Omi dalam $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Terima kasih. WhatsApp akan muncul di sini apabila sedia.';

  @override
  String get chatAppsUseTelegramForNow => 'Guna Telegram buat masa ini';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Tidak dapat membuka $app. Pastikan ia telah dipasang dan cuba lagi.';
  }

  @override
  String get chatAppsTryPromise => 'Apa yang saya janjikan kepada Sam semalam?';

  @override
  String get chatAppsDoesSave => 'Menyimpan memori dan mengurus tugasan anda';

  @override
  String get chatAppsOnTheList => 'Dalam senarai';

  @override
  String get chatAppsNoChatsTitle => 'Belum ada sembang';

  @override
  String chatAppsInChannel(String app) {
    return 'Dalam $app';
  }

  @override
  String get chatAppsConnectTelegramMessage =>
      'Omi akan membuka Telegram dengan pautan peribadi yang hanya untuk anda.';

  @override
  String get chatAppsOpenMessages => 'Buka Mesej';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Putuskan sambungan $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Kesihatan, wang dan apa-apa yang anda tandakan sebagai peribadi kekal di luar apl sembang.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Hantar satu mesej kepada Omi daripada nombor yang anda mahu gunakan. Kod di dalamnya memautkan nombor itu ke akaun anda.';

  @override
  String get chatAppsWhatsAppMessage =>
      'Kami sedang berusaha membawa Omi ke WhatsApp. Ia akan muncul di sini apabila sedia.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Sembang anda dengan Omi dalam $app muncul di sini.';
  }

  @override
  String get chatAppsViewChats => 'Lihat sembang';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi akan berhenti membalas dalam $app dan memadamkan sejarah sembang yang disimpannya untuk apl itu. Mesej yang sudah ada dalam $app kekal di sana.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Sembang ini baca sahaja di sini. Balas dalam $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Tambah Omi ke Kenalan';

  @override
  String get chatAppsProPerkContext => 'Omi mengingati konteks merentas setiap apl';

  @override
  String get chatAppsWhatsAppMeantime =>
      'Telegram dan iMessage berfungsi hari ini, dengan memori dan tugasan yang sama.';

  @override
  String get chatAppsComingLater => 'Akan datang';

  @override
  String get chatAppsProblemRateLimited => 'Terlalu banyak percubaan. Tunggu seminit dan cuba lagi.';

  @override
  String get chatAppsMessage => 'Mesej';

  @override
  String chatAppsOpenApp(String app) {
    return 'Buka $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Sediakan dengan dua ketikan';

  @override
  String get chatAppsLoadFailedTitle => 'Tidak dapat memuatkan apl sembang';

  @override
  String get chatAppsInsights => 'Pandangan daripada Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Mati: anda hanya melihatnya dalam $app.';
  }

  @override
  String get chatAppsProPerkText => 'Mesej Omi daripada Telegram dan iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Hantar nota suara dan Omi akan menjawabnya.';

  @override
  String get chatAppsPartOfPro => 'Apl sembang adalah sebahagian daripada Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Mesej';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram pada peranti lain?';

  @override
  String get chatAppsHeroMessage =>
      'Tanya tentang hari anda, simpan memori dan urus tugasan daripada Telegram atau iMessage. Sembang anda kekal dalam apl yang anda gunakan, dan Omi mengingati apa yang anda bualkan di mana-mana.';

  @override
  String get chatAppsTryRemind => 'Ingatkan saya untuk menelefon Ibu pada hari Ahad';

  @override
  String get chatAppsChannelsTitle => 'Apl sembang';

  @override
  String get chatAppsDoesAnswer => 'Menjawab soalan tentang perbualan dan memori anda';

  @override
  String chatAppsChannelChats(String app) {
    return 'Sembang $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'TERMASUK DALAM OMI PRO';

  @override
  String get chatAppsLink => 'Pautan';

  @override
  String get chatAppsNeverMessagesOthers => 'Tidak sekali-kali mesej orang lain bagi pihak anda';

  @override
  String get chatAppsNotConnectedTitle => 'Tidak disambungkan';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Sembang anda dengan Omi turut disimpan oleh Telegram. Omi hanya menjawab anda, bukan orang lain, dan anda boleh memutuskan sambungan pada bila-bila masa.';

  @override
  String get chatAppsProblemOffline => 'Anda di luar talian. Semak sambungan anda dan cuba lagi.';

  @override
  String get chatAppsIMessageSubtitle => 'Mesej Omi daripada nombor telefon anda';

  @override
  String get chatAppsPrivateMemories => 'Simpan memori peribadi dalam apl';

  @override
  String get chatAppsConnectTelegramTitle => 'Sambung Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Benarkan Omi menghantar rumusan atau pandangan kepada anda di sini.';

  @override
  String get chatAppsTelegramWaiting => 'Menunggu anda mengetik Mula dalam Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'Bercakap dengan Omi daripada apl yang anda gunakan setiap hari.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Disambungkan sebagai $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Simpan memori dan urus tugasan terus daripada sembang';

  @override
  String get chatAppsConnectIMessageTitle => 'Mesej Omi untuk menyambung';

  @override
  String get chatAppsWaitingMessage =>
      'Hantar mesej dalam Mesej. Skrin ini dikemas kini sebaik sahaja Omi menerimanya.';

  @override
  String get chatAppsShowInApp => 'Tunjukkan sembang ini dalam apl Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Dapatkan kod baharu dan hantar daripada Mesej.';

  @override
  String get chatAppsNoMessages => 'Tiada mesej';

  @override
  String get chatAppsHeroTitle => 'Sembang dengan Omi di tempat anda sudah bersembang';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage dan banyak lagi';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Kod tamat tempoh dalam $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Apl sembang ini telah diputuskan sambungannya.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi hanya membalas anda. Ia tidak pernah mesej dahulu.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Memutuskan sambungan akan memadamkan sejarah yang disimpan Omi untuk $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Mesej Omi dalam $app pada bila-bila masa.';
  }

  @override
  String get chatAppsTryAsking => 'Cuba tanya';

  @override
  String get chatAppsTelegramStepReturn => 'Kembali ke sini. Kami akan mengesahkan ia berjaya.';

  @override
  String get chatAppsDoesFiles => 'Menghantar dan menerima fail, foto dan nota suara';

  @override
  String get chatAppsTryWeek => 'Ringkaskan minggu saya dalam tiga baris';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Sembang $app anda kekal dalam $app. Omi masih tahu apa yang anda bualkan dalam apl dan apl sembang anda yang lain.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp akan tiba';

  @override
  String get chatAppsCodeExpiredTitle => 'Kod ini telah tamat tempoh';

  @override
  String get chatAppsProblemUnavailable => 'Apl sembang belum tersedia untuk akaun anda.';

  @override
  String get chatAppsWhatOmiDoes => 'Apa yang Omi lakukan dalam apl sembang';

  @override
  String get chatAppsVoiceNotes => 'Nota suara';

  @override
  String get chatAppsNotAvailableYet => 'Belum tersedia';

  @override
  String get chatAppsOpenMessagesAgain => 'Buka Mesej Semula';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Disambungkan pada $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Menunggu mesej anda';

  @override
  String get chatAppsEntryTitle => 'Sembang dengan Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Ketik Buka Telegram di bawah';

  @override
  String get chatAppsShowInAppOn => 'Hidup: ia muncul dalam apl Omi sebagai sembang baca sahaja.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Putuskan sambungan $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'Ketik Mula dalam sembang anda dengan Omi';

  @override
  String get chatAppsLocked => 'Memerlukan Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Hai Omi, kod pautan $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Sembang dalam $app';
  }

  @override
  String get chatAppsContactsApp => 'Kenalan';

  @override
  String get chatAppsCodeNote => 'Kod ini hanya sah sekali dan tamat tempoh dalam 10 minit.';

  @override
  String get chatAppsMoreComing => 'Lebih banyak apl akan tiba.';

  @override
  String get chatAppsInTheMeantime => 'Buat masa ini';

  @override
  String get chatAppsGetNewCode => 'Dapatkan kod baharu';

  @override
  String get chatAppsNotifyMe => 'Maklumkan saya';

  @override
  String get chatAppsPrefilled => 'Telah diisi';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Tidak terbuka? Hantar ini ke $address';
  }

  @override
  String get chatAppsLinkExpired => 'Pautan itu telah tamat tempoh. Ketik Buka Telegram untuk yang baharu.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Kepada: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Tandakan “$task” sebagai selesai?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Alih keluar tugas “$task”?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Adakah “$name” orang yang sama dengan “$other”?';
  }

  @override
  String get reviewProposalMergeMemories => 'Gabungkan dua memori pendua?';

  @override
  String get reviewProposalMemory => 'Kemas kini memori ini?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Kemas kini ringkasan untuk “$name”?';
  }

  @override
  String get reviewProposalGeneric => 'Gunakan pembetulan yang dicadangkan ini?';

  @override
  String get reviewProposalApply => 'Gunakan';

  @override
  String get reviewProposalSuggested => 'Dicadangkan';

  @override
  String get reviewQuestionOutOfDate => 'Soalan ini sudah lapuk, jadi tiada apa-apa yang berubah.';

  @override
  String get reviewProposalConflict => 'Ini telah berubah sejak Dream mencadangkannya, jadi tiada apa yang digunakan.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count Item',
      one: '1 Item',
      zero: 'Tiada Item',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Disyorkan';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Lihat semua pelan';

  @override
  String get paywallComparePlans => 'Lihat pelan';

  @override
  String get paywallYourPlan => 'Pelan anda';

  @override
  String get paywallNotNow => 'Bukan sekarang';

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
  String get firstCaptureOmi => 'Saya Ada Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Sambungkan Omi anda';

  @override
  String get firstCaptureConnectDescription =>
      'Pasangkan Omi anda dan ia akan merakam perbualan anda secara bebas tangan, sepanjang hari.';

  @override
  String get firstCaptureConnect => 'Sambungkan Omi saya';

  @override
  String get firstCaptureNoDevice => 'Saya belum ada Omi';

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
      'Pastikan Omi anda dicas dan lampunya berwarna merah. Pegangnya berdekatan dengan telefon anda dan cuba lagi.';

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
  String get paywallOutlineHeadline => 'Jangan terlepas satu perkataan pun lagi.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/tahun',
        'other': '/bulan',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/tahun',
        'other': '/bulan',
      },
    );
    return '$days hari percuma, kemudian $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Rakam panggilan telefon anda dengan Omi';

  @override
  String get paywallTrialHeadline => 'Begini cara percubaan percuma anda berfungsi.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Ringkasan Unlimited, sentiasa terbuka di Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Setiap perbualan menjadi ringkasan yang jelas dengan langkah seterusnya, agar tiada apa yang terlepas.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Transkripsi terbaik dalam kelasnya';

  @override
  String get paywallTrialChipDetails => 'Mengesan lebih banyak butiran';

  @override
  String get paywallTrialChipSpeakers => 'Membezakan penutur';

  @override
  String get paywallTrialChipNoise => 'Berfungsi dalam bilik bising';

  @override
  String get paywallTrialChipAccents => 'Mengendalikan loghat';

  @override
  String get paywallTrialChipJargon => 'Mengetahui jargon dan nama anda';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Nama penutur, dikesan secara automatik';

  @override
  String get paywallTrialSlideAskTitle => '1,000 soalan sebulan, merentasi setiap perbualan';

  @override
  String get paywallTrialBubbleFollowUp => 'Draf e-mel susulan daripada mesyuarat ini.';

  @override
  String get paywallTrialBubbleConflicts => 'Ada percanggahan dengan apa yang John katakan pada hari Selasa?';

  @override
  String get paywallTrialBubbleBlockers => 'Cari apa sahaja yang boleh melambatkan kita.';

  @override
  String get paywallTrialSlideAppsTitle => 'Berfungsi dengan aplikasi kegemaran anda';

  @override
  String get paywallTrialTodayTitle => 'Hari ini';

  @override
  String get paywallTrialTodayBody => 'Semua dalam Pro dibuka.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days hari percuma';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days hari Omi Pro, percuma daripada kami.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'Dalam $days hari';
  }

  @override
  String get paywallTrialEndsBody => 'Percubaan tamat. Anda akan dicaj melainkan anda membatalkan.';

  @override
  String get paywallTrialFeatureModels => 'Model AI terkini';

  @override
  String get paywallTrialProofLabel => 'Apa kata orang';

  @override
  String get paywallTrialFeatureAsk => '1,000 soalan kepada Omi sebulan';

  @override
  String get paywallTrialBilledMonthly => 'Dibilkan bulanan';

  @override
  String get paywallTrialBilledYearly => 'Dibilkan tahunan';

  @override
  String paywallTrialCta(String price) {
    return 'Mula dengan $price';
  }

  @override
  String get paywallTrialCodeHint => 'Ada kod Omi Pro? Masukkannya pada skrin seterusnya.';

  @override
  String get paywallTrialCancelNote => 'Batal bila-bila masa. Tiada yuran, tiada penalti.';

  @override
  String get paywallMonthlyFallbackTitle => 'Belum bersedia untuk setahun penuh?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Mulakan dengan pelan bulanan. $days hari percuma yang sama, kemudian $price sebulan. Batal bila-bila masa.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Cuba bulanan secara percuma';

  @override
  String paywallTrialStarted(int days) {
    return 'Percubaan percuma $days hari anda untuk Omi Pro telah bermula.';
  }

  @override
  String get paywallCancelAnytime => 'Batalkan pada bila-bila masa.';

  @override
  String get connectAnAgent => 'Sambungkan Ejen';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Menyegerakkan $amount audio';
  }

  @override
  String get syncCardSyncingTitle => 'Menyegerakkan rakaman anda';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Memuat turun daripada Omi anda · $done daripada $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Memuat naik · $done daripada $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount sedia untuk disegerakkan';
  }

  @override
  String get syncDetailsTitle => 'Butiran penyegerakan';

  @override
  String get syncDetailsRightNow => 'Sekarang';

  @override
  String get syncDetailsYourOmi => 'Omi anda';

  @override
  String get syncDetailsTransferSpeed => 'Kelajuan pemindahan';

  @override
  String get syncDetailsWaitingOnOmi => 'Menunggu Omi anda';

  @override
  String get syncDetailsWaitingOnPhone => 'Menunggu telefon ini';

  @override
  String get syncDetailsTranscribing => 'Sedang ditranskripsikan';

  @override
  String get syncDetailsAudioFiles => 'Fail audio';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Fail yang dimuat naik dan menunggu hasil';

  @override
  String get syncDetailsCopy => 'Salin butiran untuk sokongan';

  @override
  String get chatAppsChannelPlanRequired => 'Tersedia pada Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app sudah penuh';
  }

  @override
  String get chatAppsJoinWaitlist => 'Sertai senarai menunggu';

  @override
  String get chatAppsOnWaitlist => 'Anda dalam senarai menunggu';

  @override
  String get chatAppsWaitlistJoined => 'Anda dalam senarai menunggu. Kami akan maklumkan apabila ada tempat.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Semua sudah sedia, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Makan tengah hari dengan Sam, yang berpindah ke Lisbon pada Jun. Anda mahu hantar dek kepada pasukan sebelum Jumaat dan beli susu dalam perjalanan pulang.';

  @override
  String get onboardingActDemoTask1 => 'Hantar deck kepada pasukan sebelum Jumaat';

  @override
  String get onboardingActDemoTask2 => 'Beli susu dalam perjalanan pulang';

  @override
  String get onboardingActDemoTitle => 'Makan tengah hari dengan Sam';

  @override
  String get onboardingActDictateBody => 'Cakap dengan cara anda. Omi uruskan selebihnya.';

  @override
  String get onboardingActDictateBodyOmi => 'Cakap sahaja. Omi anda sedang mendengar.';

  @override
  String get onboardingActDictateExample =>
      'Baru makan tengah hari dengan Sam, dia akan pindah ke Lisbon bulan Jun! Ingatkan saya hantar deck kepada pasukan sebelum Jumaat, dan beli susu dalam perjalanan pulang.';

  @override
  String get onboardingActDictateHint => 'Ketik tanda semak apabila selesai';

  @override
  String get onboardingActDictateTitle => 'Ceritakan hari anda kepada Omi';

  @override
  String get onboardingActIntro => 'Jom cuba Omi.';

  @override
  String get onboardingActJustNow => 'Baru sahaja';

  @override
  String get onboardingActMicAllow => 'Benarkan Mikrofon';

  @override
  String get onboardingActMicBody => 'Supaya Omi dapat mendengar anda bercakap.';

  @override
  String get onboardingActMicFallbackBody => 'Omi anda belum menghantar audio. Gunakan telefon anda buat masa ini.';

  @override
  String get onboardingActMicTitle => 'Omi perlukan mikrofon anda';

  @override
  String get onboardingActNoAudioOmi => 'Omi anda tidak kedengaran. Pastikan ia dihidupkan dan dekat.';

  @override
  String get onboardingActNoAudioPhone => 'Suara anda belum kedengaran. Cuba bercakap lebih kuat sedikit.';

  @override
  String get onboardingActNotesLabel => 'Hari anda, diringkaskan';

  @override
  String get onboardingActPhoneMic => 'Mikrofon telefon';

  @override
  String get onboardingActRateTitle => 'Suka Omi setakat ini?';

  @override
  String get onboardingActRemembers => 'Omi ingat supaya anda tidak perlu';

  @override
  String get onboardingActSavedToTasks => 'Disimpan ke tugasan anda';

  @override
  String get onboardingActTasksLabel => 'Omi menangkap tugasan anda';

  @override
  String get onboardingActWriting => 'Meringkaskan…';

  @override
  String get onboardingActYourWords => 'Ini yang anda katakan';

  @override
  String get onboardingConnectOmi => 'Sambungkan Omi';

  @override
  String get onboardingConnectTapToConnect => 'Ketik Omi anda untuk menyambung.';

  @override
  String get waitingRoomTitle => 'Anda perlukan Omi untuk bermula';

  @override
  String get waitingRoomBody =>
      'Ia loket kecil yang anda pakai. Ia menukar perbualan anda menjadi ringkasan dan tugas.';

  @override
  String get waitingRoomOrderedTitle => 'Omi anda dalam perjalanan';

  @override
  String get waitingRoomOrderedBody =>
      'Apabila ia tiba, kembali ke sini dan sambungkannya. Ia mengambil masa kira-kira seminit.';

  @override
  String get waitingRoomArrived => 'Omi Saya Sudah Tiba';

  @override
  String get waitingRoomStepOrdered => 'Sudah dipesan';

  @override
  String get waitingRoomTrackOrder => 'Jejak Pesanan';

  @override
  String get waitingRoomTrackOrderDetail => 'Log masuk dengan e-mel yang anda guna untuk memesan';

  @override
  String get onboardingNoOmiYet => 'Belum ada Omi lagi?';

  @override
  String get onboardingOmiNotOrdered => 'Belum memesan';

  @override
  String get onboardingOmiOrdered => 'Saya sudah memesannya';

  @override
  String get onboardingPermissionTapToFix => 'Ketik untuk membetulkan';

  @override
  String get onTheWayTitle => 'Dalam perjalanan';

  @override
  String get onTheWayAlmostReady => 'Hampir siap';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman',
      one: '1 rakaman',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Belum ada aktiviti';

  @override
  String get activityNewSemantics => 'Aktiviti, item baharu';

  @override
  String get activityLoadFailed => 'Tidak dapat memuatkan semua aktiviti anda';

  @override
  String get activityNewItem => 'Baharu';

  @override
  String get activityNeedsAttention => 'Perlu perhatian';

  @override
  String get activityRetryAll => 'Cuba semua semula';

  @override
  String get activityAttentionStorageUnknownTitle => 'Storan tidak dapat disemak';

  @override
  String get activityAttentionStorageSubtitle => 'Rakaman dijedakan';

  @override
  String get activityAttentionUploadStalledTitle => 'Muat naik terhenti';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman menunggu',
      one: '1 rakaman menunggu',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Jana semula nota';

  @override
  String get attentionSummaryFailed => 'Perbualan ini tidak dapat diringkaskan';

  @override
  String get activityAttentionSemantics => 'Aktiviti, memerlukan perhatian';

  @override
  String connectAgentLastUsed(String time) {
    return 'Kali terakhir digunakan $time';
  }

  @override
  String get connectAgentDevelopers => 'Kunci MCP dan API untuk pembangun';

  @override
  String get connectAgentLoadFailed => 'Tidak dapat memuatkan sambungan anda.';

  @override
  String get connectAgentActionFailed => 'Ada yang tidak kena. Cuba lagi.';

  @override
  String get connectChatGptTitle => 'Sambungkan ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Ketik \"Sambung\", kemudian log masuk ke Omi';

  @override
  String get connectChatGptStepSend => 'Hantar mesej yang telah kami taip untuk anda';

  @override
  String get openChatGpt => 'Buka ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Disambungkan pada telefon dan komputer';

  @override
  String get tryAskingChatGpt => 'Cuba Tanya ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Ketik satu untuk membuka ChatGPT dengan soalan itu sudah diisi.';

  @override
  String get chatGptExampleMeetings => 'Apakah yang saya persetujui dalam mesyuarat semalam?';

  @override
  String get chatGptExampleTasks => 'Jadikan tugas Omi saya yang belum selesai sebagai pelan untuk minggu ini.';

  @override
  String get chatGptExampleGoals => 'Apa yang Omi tahu tentang matlamat saya?';

  @override
  String get disconnectChatGpt => 'Putuskan Sambungan ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Putuskan sambungan ChatGPT?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT tidak lagi dapat membaca kenangan, perbualan atau tugas Omi anda.';

  @override
  String connectAgentNamed(String name) {
    return 'Sambungkan $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Kunci “$name” dicipta';
  }

  @override
  String get connectAgentPrepareFailed => 'Tidak dapat membuat kunci. Semak sambungan anda dan cuba lagi.';

  @override
  String get copyPrompt => 'Salin Gesaan';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Batalkan Kunci $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name serta-merta hilang akses kepada memori Omi anda.';
  }

  @override
  String get reconnect => 'Sambung semula';

  @override
  String get chatGptNeedsReconnect => 'Perlukan akses tambahan. Sambung semula untuk membetulkan.';

  @override
  String get summaryNotSummarizedYet => 'Belum diringkaskan';

  @override
  String get summaryEmptyStateBody =>
      'Omi boleh menukar perbualan ini kepada gambaran keseluruhan, perkara utama dan item tindakan.';

  @override
  String get summaryWithOmi => 'Ringkaskan dengan Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Ringkaskan dengan $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Guna templat lain';

  @override
  String get summaryFromTheTranscript => 'Daripada transkrip';

  @override
  String get summaryReadFullTranscript => 'Baca transkrip penuh';

  @override
  String get summarySheetTitle => 'Ringkaskan dengan';

  @override
  String get summaryOmiTemplateSubtitle => 'Gambaran keseluruhan, perkara utama dan item tindakan';

  @override
  String get summaryYourTemplates => 'Templat anda';

  @override
  String get summarySuggestedTemplates => 'Dicadangkan untuk perbualan ini';

  @override
  String get summaryBrowseTemplates => 'Layari templat';

  @override
  String get summaryCreateYourOwn => 'Cipta sendiri';

  @override
  String get summaryUseForNewConversations => 'Jadikan ini lalai saya';

  @override
  String get summaryTemplatesLoadFailed => 'Tidak dapat memuatkan templat anda. Omi masih berfungsi.';

  @override
  String get summaryNoTemplatesYet => 'Anda belum menambah sebarang templat. Layari beberapa atau cipta sendiri.';

  @override
  String summarySummarizingWith(String name) {
    return 'Meringkaskan dengan $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name tidak dapat diselesaikan';
  }

  @override
  String get summaryTemplateFailedBody => 'Templat tidak memulangkan ringkasan untuk perbualan ini.';

  @override
  String get summaryWithOmiInstead => 'Ringkaskan dengan Omi sahaja';

  @override
  String get summaryBusyTitle => 'Masih diproses';

  @override
  String get summaryBusyBody =>
      'Omi sedang memproses perbualan ini. Ringkasan akan dipaparkan di sini apabila selesai.';

  @override
  String get summaryTranscriptionPendingTitle => 'Belum ditranskripsikan';

  @override
  String get summaryTranscriptionPendingBody => 'Ringkasan akan dipaparkan apabila transkrip sedia.';

  @override
  String get summaryCheckAgain => 'Semak semula';

  @override
  String get summaryLimitTitle => 'Had ringkasan dicapai';

  @override
  String get summaryLimitBody => 'Anda telah menjana semula beberapa ringkasan dalam sejam yang lalu. Cuba lagi nanti.';

  @override
  String get summaryFailedTitle => 'Tidak dapat meringkaskan';

  @override
  String get summaryProviderQuota => 'Tambah nilai akaun penyedia AI anda atau semak kuotanya.';

  @override
  String get summaryProviderRateLimit => 'Penyedia AI anda mengehadkan kekerapan permintaan. Cuba lagi kemudian.';

  @override
  String get summaryProviderInvalidKey => 'Kemas kini kunci API penyedia AI anda dalam Tetapan.';

  @override
  String get summaryFailedBody => 'Sesuatu tidak kena semasa meringkaskan perbualan ini.';

  @override
  String get noContentToDisplay => 'Tiada kandungan untuk dipaparkan';

  @override
  String get processingTakingLonger => 'Masih diproses — ini mengambil masa lebih lama daripada biasa.';

  @override
  String get onDeviceAtCapTitle => 'Anda telah mencapai had bulan ini';

  @override
  String get onDeviceAtCapBody => 'Omi masih merakam. Pilih cara baki bulan ini ditranskripsikan.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Penggunaan anda ditetapkan semula pada $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Transkripsi pada telefon ini';

  @override
  String get onDeviceIncluded => 'Termasuk';

  @override
  String get onDeviceOptionChargingBody => 'Berjalan semasa telefon anda dicas.';

  @override
  String get onDeviceUpgradeBody => 'Naik taraf ke Omi Pro untuk pemisahan penutur dan ketepatan lebih tinggi';

  @override
  String get onDeviceAtCapFooter => 'Tiada apa yang hilang. Anda boleh menukar ini dalam Tetapan › Transkripsi.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Langkah $step daripada $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi memuat turun model pertuturan sekali. Selepas itu, rakaman anda ditukar menjadi teks di sini, tanpa dikira dalam penggunaan anda.';

  @override
  String get onDeviceSpeechModel => 'Model pertuturan';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Memuat turun melalui Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Memuat turun · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Lebih kurang $time lagi';
  }

  @override
  String get onDeviceWaitingForWifi => 'Menunggu Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Muat turun tidak selesai';

  @override
  String get onDeviceModelNotDownloaded => 'Belum dimuat turun';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Dipasang · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Belum tersedia pada telefon ini';

  @override
  String get onDeviceSetupKeepRecording => 'Teruskan merakam semasa ia dimuat turun. Tiada apa yang perlu menunggu.';

  @override
  String get onDeviceSetupAudioStays => 'Audio kekal pada telefon anda sehingga ditranskripsikan.';

  @override
  String get onDeviceWifiOnly => 'Muat turun melalui Wi-Fi sahaja';

  @override
  String get onDeviceDownloadModel => 'Muat turun model pertuturan';

  @override
  String get onDeviceScheduleTitle => 'Masa transkripsi';

  @override
  String get onDeviceScheduleHeadline => 'Bilakah Omi patut membuat transkripsi?';

  @override
  String get onDeviceScheduleBody => 'Anda boleh mengubahnya pada bila-bila masa.';

  @override
  String get onDeviceScheduleCharging => 'Semasa mengecas';

  @override
  String get onDeviceScheduleChargingBody =>
      'Transkrip muncul selepas anda memasang pengecas, biasanya pada waktu malam.';

  @override
  String get onDeviceBatteryAlmostNone => 'Bateri: hampir tiada';

  @override
  String get onDeviceScheduleHours => 'Setiap beberapa jam';

  @override
  String get onDeviceScheduleHoursBody =>
      'Mengejar ketinggalan dalam sesi pendek menggunakan bateri, jadi transkrip jarang tertinggal lebih daripada beberapa jam.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Bateri: kira-kira $percent% sehari';
  }

  @override
  String get onDeviceScheduleLive => 'Semasa anda bercakap';

  @override
  String get onDeviceScheduleLiveBody => 'Mentranskripsikan secara berkala semasa Omi dibuka.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Bateri: kira-kira $percent% sejam perbualan';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration menunggu transkripsi';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Ia akan sedia selepas anda mengecas telefon. Rakaman diteruskan seperti biasa.';

  @override
  String get onDeviceQueueHoursBody =>
      'Omi mengejar ketinggalan setiap beberapa jam. Rakaman diteruskan seperti biasa.';

  @override
  String get onDeviceQueueLowBatteryBody => 'Menunggu pengecas kerana bateri lemah. Rakaman diteruskan seperti biasa.';

  @override
  String get onDeviceTranscribeNow => 'Transkripsi sekarang';

  @override
  String get onDeviceUsesBattery => 'Menggunakan bateri';

  @override
  String get onDeviceTranscribing => 'Mentranskripsi…';

  @override
  String get onDeviceWaitingForCharger => 'Menunggu pengecas';

  @override
  String get onDeviceWaitingToTranscribe => 'Menunggu transkripsi';

  @override
  String get onDeviceWaitingForSetup => 'Disimpan, menunggu persediaan';

  @override
  String get onDeviceTranscribedOnIphone => 'Ditranskripsi pada iPhone ini';

  @override
  String get onDeviceTranscribedOnPhone => 'Ditranskripsi pada telefon ini';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Ditranskripsi dan diringkaskan pada iPhone ini';

  @override
  String get onDeviceSummarizedByCloud => 'Diringkaskan oleh Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Mengapa ini dilakukan pada telefon anda';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'Anda telah mencapai had bulan ini, jadi Omi mentranskripsinya pada telefon anda.';

  @override
  String get onDeviceWhySavingLiveHours =>
      'Anda memilih untuk transkripsi pada telefon ini bagi menjimatkan penggunaan.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Ringkasan juga ditulis pada iPhone ini.';

  @override
  String get onDeviceWhyNoSummary =>
      'Tiada ringkasan kerana ringkasan untuk transkrip yang dibuat pada peranti dimatikan.';

  @override
  String get onDeviceWhyCloudTitle => 'Mengapa Omi Cloud menulis ringkasan ini';

  @override
  String get onDeviceWhyCloudIphone =>
      'iPhone ini tidak dapat meringkaskan sendiri (ia memerlukan iPhone 15 Pro atau lebih baharu). Transkrip dibuat pada telefon anda, dan hanya teksnya dihantar kepada Omi untuk diringkaskan. Ia tidak dikira dalam penggunaan anda.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Telefon ini tidak dapat meringkaskan sendiri. Transkrip dibuat pada telefon anda, dan hanya teksnya dihantar kepada Omi untuk diringkaskan. Ia tidak dikira dalam penggunaan anda.';

  @override
  String get onDeviceRedoWithCloud => 'Buat semula dengan Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Naik taraf ke Omi Pro untuk pemisahan penutur dan ketepatan lebih tinggi';

  @override
  String get onDeviceKeepEverything => 'Langkau ringkasan untuk transkrip yang dibuat pada peranti';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Transkrip yang dibuat pada peranti tidak diringkaskan secara automatik. Omi masih boleh menerima audio daripada transkripsi langsung dan penyegerakan awan, serta teks apabila anda berbual, mengedit atau mematikan tetapan ini.';

  @override
  String get onDeviceAfterLiveHours => 'Apabila anda mencapai had';

  @override
  String get onDeviceWhen => 'Bila';

  @override
  String get onDeviceSummaries => 'Ringkasan';

  @override
  String get onDeviceSummariesOnIphone => 'Pada iPhone ini';

  @override
  String get onDeviceSummariesCloud => 'Oleh Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Sentiasa transkripsi pada telefon ini';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Menjimatkan penggunaan anda. Tiada label penutur.';

  @override
  String get onDeviceOnThisPhone => 'Pada telefon ini';

  @override
  String get onDeviceAudioWaiting => 'Audio menunggu pada telefon';

  @override
  String get onDeviceRemoveModel => 'Alih keluar model pertuturan';

  @override
  String get onDeviceRemoveModelTitle => 'Alih keluar model pertuturan?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Rakaman akan menunggu pada telefon ini sehingga anda memuat turunnya semula atau penggunaan anda ditetapkan semula.';

  @override
  String get onDeviceRemove => 'Alih keluar';

  @override
  String get onDeviceFinishSetupTitle => 'Selesaikan persediaan untuk melihat transkrip anda';

  @override
  String get onDeviceFinishSetupBody =>
      'Anda telah mencapai had bulan ini. Omi masih merakam dan menyimpan audio pada telefon anda. Muat turun model pertuturan dan ia akan mengejar.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Muat turun $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Telefon ini belum dapat menjalankan model pertuturan. Audio kekal disimpan sehingga penggunaan anda ditetapkan semula atau anda menaik taraf.';

  @override
  String get onDeviceEntrySubtitle => 'Apabila anda mencapai had, transkripsi pada telefon ini';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% digunakan · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% digunakan · kira-kira $hours jam rakaman lagi · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Dapatkan lebih banyak penggunaan';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Menyediakan pertuturan · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Rakaman, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Menunggu transkripsi';
  }

  @override
  String get heldAudioLiveTitle => 'Transkripsi awan dijeda';

  @override
  String get heldAudioLiveBody => 'Anda telah mencapai had bulan ini. Omi terus merakam.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes min dirakam sejak had';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration menunggu';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration menunggu transkripsi';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'dan $count lagi',
      one: 'dan 1 lagi',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Mentranskripsikan rakaman anda yang menunggu';

  @override
  String get processingPaused => 'Pemprosesan dijeda. Anda telah mencapai had bulan ini.';

  @override
  String get processingStored => 'Rakaman anda disimpan untuk digunakan kemudian.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% daripada masa bulan ini.';
  }

  @override
  String get processingNewestFirst =>
      'Kami akan memproses rakaman terkini dahulu mengikut kuota yang tersedia. Selebihnya akan terus menunggu.';

  @override
  String get processingProgress => 'Memproses rakaman anda yang menunggu…';

  @override
  String get waitingForTranscriptionAllowance => 'Menunggu kuota transkripsi tersedia';

  @override
  String get processingDeferred => 'Menunggu pemprosesan';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count perbualan menunggu',
      one: '1 perbualan menunggu',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return '$saved daripada $total audio disimpan';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi masih merakam';

  @override
  String get episodeNow => 'Sekarang';

  @override
  String episodeLiveFor(String duration) {
    return 'Langsung · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count detik',
      one: '1 detik',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Detik';

  @override
  String get episodeFollowUps => 'Tindakan susulan';

  @override
  String get episodeOpenTranscript => 'Buka transkrip';

  @override
  String get episodeSoFar => 'Setakat ini';

  @override
  String get episodeUpdatedJustNow => 'Baru dikemas kini · nota penuh apabila tamat';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Dikemas kini $minutes min lalu · nota penuh apabila tamat';
  }

  @override
  String get episodeNotesUnavailable => 'Nota langsung tidak dikemas kini. Lihat transkrip buat masa ini.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Merakam · $duration';
  }

  @override
  String get episodePrevious => 'Episod sebelumnya';

  @override
  String captureChunksPending(int pending) {
    return 'Cebisan tertunda: $pending';
  }

  @override
  String get episodeNotesSoon => 'Nota muncul selepas beberapa minit pertama perbualan.';

  @override
  String get episodeWrapUpNow => 'Selesaikan Sekarang';

  @override
  String get episodeWrapsUpHint => 'Omi menyelesaikannya apabila anda beralih';

  @override
  String episodeTaskCaptured(String text) {
    return 'Tugasan dikesan: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Peringatan dikesan: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Tugasan disimpan: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'menambah $duration daripada Omi anda';
  }

  @override
  String get episodeListeningNow => 'Sedang mendengar';

  @override
  String get deviceHeardToday => 'Didengar hari ini';

  @override
  String get deviceToSync => 'untuk disegerakkan';

  @override
  String get deviceRightNow => 'Sekarang';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Episod langsung · $duration';
  }

  @override
  String get deviceCatchingUp => 'Mengejar';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done daripada $total min';
  }

  @override
  String get deviceControls => 'Kawalan';

  @override
  String homeBackgroundLine(String items) {
    return 'Juga: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Tekan butang pada Omi anda';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Satu tekanan pendek. Kemudian tanya apa sahaja.';

  @override
  String get deviceOnboardingAskNowTitle => 'Tanya soalan anda';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Sebut dengan kuat. Omi sedang mendengar.';

  @override
  String get deviceOnboardingPressAgainHint => 'Selesai? Tekan butang sekali lagi untuk menghantar.';

  @override
  String trialUpsellTitle(int days) {
    return 'Cuba Omi Pro percuma selama $days hari';
  }

  @override
  String get trialUpsellCardNote => 'Tambah kad untuk bermula. Anda tidak membayar apa-apa hari ini.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Selepas $days hari, pelan berbayar anda bermula pada harga di bawah melainkan anda batal lebih awal. Batal di Tetapan > Pelan & Penggunaan.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Dapatkan percubaan $days hari';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Mulakan percubaan percuma $days hari';
  }

  @override
  String get pairingPowerOnTitle => 'Hidupkan Omi anda';

  @override
  String get pairingPowerOnSubtitle => 'Tekan butang sekali dan letak dekat telefon.';

  @override
  String get walkthroughBackgroundRecordingNote =>
      'Itu sahaja. Omi akan terus merakam perbualan anda di latar belakang.';

  @override
  String get noThanks => 'Tidak, terima kasih';

  @override
  String get recapInTheBackground => 'Di latar belakang';

  @override
  String retentionOfferAccept(int percent) {
    return 'Kekal dengan diskaun $percent%';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Kekal dan bayar $price sebulan untuk $months bulan akan datang.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Selesai. Diskaun $percent% untuk $months bulan akan datang.';
  }

  @override
  String get othersSpeakerLabel => 'Lain-lain';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Selesai';

  @override
  String get openLoopAnswerRemind => 'Ingatkan saya nanti';

  @override
  String get openLoopAnswerDrop => 'Buang';

  @override
  String get syncRejectionInvalidDate => 'Tarikh rakaman tidak sah';

  @override
  String get syncDeleteKeptUploading => 'Beberapa bahagian masih dimuat naik dan disimpan';

  @override
  String get syncRejectionServer => 'Ditolak oleh pelayan';

  @override
  String get syncRejectionTooLarge => 'Terlalu besar';

  @override
  String get syncCardUploadsPaused => 'Muat naik dijeda seketika. Ia akan disambung semula secara automatik.';

  @override
  String episodeContinues(Object title) {
    return 'Meneruskan “$title”';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· sejak $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Not bermula apabila transkrip akhir tiba.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Transkrip akhir ketinggalan kira-kira $duration';
  }

  @override
  String get livePreviewCatchingUp => 'Transkrip akhir sedang mengemas kini';

  @override
  String get livePreviewNoEngineBody =>
      'Perkataan anda muncul di sini satu hingga dua minit selepas anda menuturkannya.';

  @override
  String get livePreviewOnPhoneDivider => 'Baru sahaja, pada telefon ini';

  @override
  String get livePreviewTurnOnLiveText => 'Hidupkan teks langsung';

  @override
  String get onTheWayUploadsByItself => 'Dimuat naik secara automatik. Perbualan akan terisi apabila rakaman tiba.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Dimuat naik secara automatik sebaik anda kembali dalam talian. Perbualan akan terisi apabila rakaman tiba.';

  @override
  String get onTheWayDayUploading => 'Sedang dimuat naik';

  @override
  String get onTheWayDayNext => 'Seterusnya';

  @override
  String get onTheWayDayQueued => 'Menunggu giliran';

  @override
  String get onTheWayNoDate => 'Tiada tarikh';

  @override
  String get onTheWayFootnote =>
      'Rakaman yang gagal akan terus dicuba semula di latar belakang. Apa-apa yang tidak dapat kami transkripsi akan dilaporkan kepada kami secara automatik.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count rakaman belum dimuat naik. Jika dipadam sekarang, semuanya akan hilang — biarkan aplikasi terbuka sehingga muat naik selesai.',
      one:
          '1 rakaman belum dimuat naik. Jika dipadam sekarang, rakaman itu akan hilang — biarkan aplikasi terbuka sehingga muat naik selesai.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Semak perkara yang akan berlaku kepada data anda sebelum anda pergi.';

  @override
  String get deletePauseConfirmation => 'Omi dijeda. Sambung semula rakaman bila-bila masa.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman masih diproses. Rakaman ini akan disimpan dalam akaun anda selama ',
      one: '1 rakaman masih diproses. Rakaman ini akan disimpan dalam akaun anda selama ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days hari.',
      one: '1 hari.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Kenangan dan perbualan anda akan dipadam selepas $days hari.',
      one: 'Kenangan dan perbualan anda akan dipadam selepas 1 hari.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Aplikasi dan integrasi anda akan diputuskan serta-merta.';

  @override
  String get deleteSubscriptionImmediately => 'Langganan anda akan dibatalkan serta-merta.';

  @override
  String get deleteRestoreTitle => 'Akaun anda menunggu untuk dipadam';

  @override
  String get deleteRestoreSubtitle => 'Berubah fikiran? Pulihkan akaun anda sebelum dipadamkan.';

  @override
  String get deleteRestoreKeepData => 'Pulihkan kenangan dan perbualan anda.';

  @override
  String get deleteRestoreBillingNotice =>
      'Langganan anda kekal dibatalkan. Sambungkan semula aplikasi dan integrasi selepas memulihkan akaun.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Anda ada $days hari lagi untuk memulihkan akaun anda.',
      one: 'Anda ada 1 hari lagi untuk memulihkan akaun anda.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Pulihkan akaun saya';

  @override
  String get deleteFinishButton => 'Selesaikan pemadaman';

  @override
  String get deleteFinishNowButton => 'Padam akaun saya sekarang';

  @override
  String get deleteFinishNowWarning =>
      'Ini menamatkan tempoh pemulihan. Akaun dan rakaman anda akan dipadamkan secara kekal.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Anda ada kurang daripada sehari untuk memulihkan akaun anda.';

  @override
  String get deleteFinishNowTitle => 'Padam akaun anda?';

  @override
  String get syncHealthAlerts => 'Amaran kesihatan segerak';

  @override
  String get syncHealthAlertsDescription => 'Maklumkan saya jika Omi tidak menyegerakkan rakaman selama lebih sehari';

  @override
  String get syncStallAlertTitle => 'Omi tidak disegerakkan';

  @override
  String syncStallAlertBody(int hours) {
    return 'Tiada rakaman daripada Omi anda disegerakkan selama lebih $hours jam. Buka Omi untuk menyemak sambungan peranti anda.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi tidak disegerakkan';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Tiada rakaman disegerakkan selama lebih $hours jam';
  }

  @override
  String get yearlySwitchTitle => 'Tukar ke Tahunan';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Jimat $amount setahun';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Jimat $amount setahun dengan bayaran tahunan';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Tahunan: $monthly/bln untuk tahun pertama';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Dibilkan setahun sekali: $price untuk tahun pertama, kemudian $yearly setahun';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Pelan yang sama, dibayar setahun sekali';

  @override
  String get yearlySwitchPlanLabel => 'Pelan';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price setahun';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Tahun pertama';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/bln, $price setahun';
  }

  @override
  String get yearlySwitchDueToday => 'Perlu dibayar hari ini';

  @override
  String get yearlySwitchRenews => 'Diperbaharui';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date pada $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Termasuk kredit untuk baki bulan ini.';

  @override
  String get yearlySwitchDeclined => 'Pembayaran ditolak. Anda masih membayar bulanan.';

  @override
  String get yearlySwitchFailed => 'Tidak dapat menukar. Anda masih membayar bulanan.';

  @override
  String get yearlySwitchPreviewFailed => 'Tidak dapat memuatkan harga anda.';

  @override
  String get yearlySwitchUnavailable => 'Pengebilan tahunan tidak tersedia untuk pelan anda sekarang.';

  @override
  String get yearlySwitchDoneTitle => 'Anda kini membayar tahunan';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return '$amount dicaj hari ini. Diperbaharui pada $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Hantar mesej dalam $app. Skrin ini dikemas kini sebaik sahaja Omi menerimanya.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Dapatkan kod baharu dan hantar daripada $app.';
  }

  @override
  String get episodeWritingNotes => 'Menulis nota…';

  @override
  String get homeStepTranscribing => 'Sedang mentranskrip…';

  @override
  String get episodeWritingNotesDetail => 'Menyiapkan transkrip dahulu. Anda boleh meninggalkan halaman ini.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Meliputi sehingga $time · nota penuh apabila selesai';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Ditranskripsi sehingga $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration disimpan';
  }

  @override
  String get liveAudioSavedDetail => 'Penutur dan transkrip akhir akan muncul di sini semasa dimuat naik.';

  @override
  String get searchNoiseFilter => 'Klip pendek';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count perbualan',
      one: '1 perbualan',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count tempat',
      one: '1 tempat',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Tunjukkan semua $count';
  }

  @override
  String get reviewChangeSeeEvidence => 'Lihat bukti';

  @override
  String get reviewChangeViewTask => 'Lihat tugasan';

  @override
  String get dreamReportShadowBanner =>
      'Mod pratonton: Dream menunjukkan apa yang akan diubah, tetapi belum ada yang berubah dalam akaun anda.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Membaca $records item · $tokens token';
  }

  @override
  String get dreamReportFeedback => 'Dilaporkan kepada pasukan Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count daripada $limit pusingan hari ini';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count perubahan menunggu',
      one: '1 perubahan menunggu',
      zero: 'Tiada perubahan menunggu',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count perubahan lama dilangkau',
      one: '1 perubahan lama dilangkau',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count laporan ditahan atas sebab privasi',
      one: '1 laporan ditahan atas sebab privasi',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → telefon';

  @override
  String get syncStepLabelUpload => 'Muat naik';

  @override
  String get syncStepLabelTranscribe => 'Transkripsi';

  @override
  String get syncDetailsForSupport => 'Untuk sokongan';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Disediakan di telefon anda semasa anda bercakap. Nota penuh tiba bersama transkrip akhir.';

  @override
  String get episodeOnThisPhone => 'Di telefon ini';

  @override
  String get livePreviewNoEngineTitle => 'Merakam dengan selamat';

  @override
  String get onTheWayDetailsForSupport => 'Butiran untuk sokongan';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count klip pendek disembunyikan',
      one: '1 klip pendek disembunyikan',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Tunjukkan';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Sembunyikan $count klip pendek',
      one: 'Sembunyikan 1 klip pendek',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Gunakan pada seluruh rakaman';

  @override
  String get speakerSelectionChanged => 'Penutur telah berubah. Pilih baris sekali lagi.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Rakaman terlalu besar. Pilih lebih sedikit baris dalam satu perbualan.',
        'partial': 'Beberapa baris telah disimpan. Pilih baris yang tinggal dan cuba lagi.',
        'other': 'Beberapa baris telah disimpan. Pilih baris yang tinggal dan cuba lagi.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Menamakan semula $count baris dalam perbualan yang tersedia sahaja.',
      one: 'Menamakan semula 1 baris dalam perbualan yang tersedia sahaja.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Baris lain suara ini (liputan rakaman belum disahkan)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Sedang menyiapkan…';

  @override
  String get buildAndShareApp => 'Bina dan kongsi aplikasi tersuai anda';

  @override
  String get membersAndCounting => '8000+ ahli dan terus bertambah.';

  @override
  String get privacyIntro =>
      'Di Omi, kami komited untuk melindungi privasi anda. Halaman ini membolehkan anda mengawal cara data anda disimpan dan digunakan.';

  @override
  String get dataProtectionDesc =>
      'Data anda dijamin secara lalai dengan penyulitan yang kukuh. Semak tetapan dan pilihan privasi masa depan anda di bawah.';

  @override
  String get transcriptionConfig => 'Konfigurasikan penyedia STT';

  @override
  String get importDataConfig => 'Import data dari sumber lain';

  @override
  String get understandingSubtitle => 'Perkataan yang difahami daripada perbualan anda.';

  @override
  String get rememberingSubtitle => 'Fakta dan butiran diingati untuk anda.';

  @override
  String get debugLogsDesc => 'Membantu mendiagnosis masalah';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Ini akan memadam semua data graf pengetahuan terbitan (nod dan sambungan). Ingatan asal anda akan kekal selamat. Graf akan dibina semula dari semasa ke semasa atau atas permintaan seterusnya.';

  @override
  String get deleteKnowledgeGraphDesc => 'Kosongkan semua nod dan sambungan';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Apabila model kami bertambah baik, kami boleh memberikan hasil transkripsi yang lebih baik untuk rakaman anda.';

  @override
  String get bestInClassTranscription => 'Transkripsi terbaik dalam kelasnya tanpa persediaan';

  @override
  String get optimizedForConversation => 'Dioptimumkan untuk perbualan';

  @override
  String get highAccuracy => 'Ketepatan tinggi';

  @override
  String get privacyFirst => 'Privasi utama';

  @override
  String get keepGoing => 'Teruskan, anda buat dengan baik';

  @override
  String get personalGrowthJourney =>
      'Perjalanan pertumbuhan peribadi anda dengan AI yang mendengar setiap perkataan anda.';

  @override
  String get memoryAllowUse => 'Benarkan penggunaan';

  @override
  String get memoryDontUse => 'Jangan guna';

  @override
  String get alwaysInContext => 'Sentiasa dalam konteks';

  @override
  String get firmwareBatteryAbove15 => 'Bateri melebihi 15%';

  @override
  String get configureSttProvider => 'Konfigurasikan pembekal STT';

  @override
  String get clearAllNodesAndConnections => 'Kosongkan semua nod dan sambungan';

  @override
  String get welcomeToOmiDescription =>
      'Selamat datang ke Omi! Pendamping AI anda bersedia membantu anda dengan perbualan, tugasan, dan banyak lagi.';

  @override
  String get conversationsProcessedAutomatically => 'Perbualan diproses secara automatik';

  @override
  String get getInsightsInstantly => 'Dapatkan pandangan dan ringkasan dengan segera';

  @override
  String get dailyScoreDescription => 'Skor untuk membantu anda\nfokus pada pelaksanaan.';

  @override
  String get startConversation => 'Mulakan perbualan dan biarkan keajaiban bermula';

  @override
  String get wearableAiCompanion => 'Teman AI boleh pakai';

  @override
  String get organizeAndControlMemories => 'Atur dan kawal memori anda';

  @override
  String get setAllMemoriesToPrivate => 'Tetapkan semua memori kepada keterlihatan peribadi';

  @override
  String get setAllMemoriesToPublic => 'Tetapkan semua memori kepada keterlihatan awam';

  @override
  String get selectPreferredLanguageForBestExperience => 'Pilih bahasa pilihan anda untuk pengalaman Omi terbaik';

  @override
  String get enableFeaturesForBestExperience => 'Dayakan ciri untuk pengalaman Omi terbaik pada peranti anda.';

  @override
  String get deliveryTimeDescription => 'Bila menerima ringkasan harian anda';

  @override
  String get configureSTTProvider => 'Konfigurasikan pembekal STT';

  @override
  String get setConversationEndDescription => 'Tetapkan bila perbualan tamat secara automatik';

  @override
  String get clearNodesDescription => 'Kosongkan semua nod dan sambungan';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Ini akan memadam semua data graf pengetahuan yang diperoleh. Ingatan asal anda kekal selamat.';

  @override
  String get createAndShareYourApp => 'Cipta dan kongsi aplikasi anda';

  @override
  String get e2eeDescription =>
      'Penyulitan hujung ke hujung adalah standard emas untuk privasi. Apabila diaktifkan, data anda disulitkan pada peranti anda sebelum dihantar ke pelayan kami. Ini bermakna tiada sesiapa, malah Omi, boleh mengakses kandungan anda.';

  @override
  String get secureEncryptionDescription =>
      'Data anda disulitkan dengan kunci yang unik untuk anda di pelayan kami, yang dihoskan di Google Cloud. Ini bermakna kandungan mentah anda tidak boleh diakses oleh sesiapa, termasuk kakitangan Omi atau Google, terus dari pangkalan data.';

  @override
  String get e2eeCardDescription =>
      'Aktifkan untuk keselamatan maksimum di mana hanya anda boleh mengakses data anda. Ketik untuk mengetahui lebih lanjut.';

  @override
  String get yourOmiUnleashed => 'Omi anda, dibebaskan. Pilih tanpa had untuk kemungkinan tanpa batas.';

  @override
  String get privacyIntroText =>
      'Di Omi, kami mengambil privasi anda dengan sangat serius. Kami ingin telus tentang data yang kami kumpul dan cara kami menggunakannya. Inilah yang perlu anda ketahui:';

  @override
  String get commitmentText =>
      'Kami komited untuk menggunakan data yang kami kumpul hanya untuk menjadikan Omi produk yang lebih baik untuk anda. Privasi dan kepercayaan anda adalah yang paling penting bagi kami.';

  @override
  String get thankYouText =>
      'Terima kasih kerana menjadi pengguna Omi yang dihargai. Jika anda mempunyai sebarang soalan atau kebimbangan, sila hubungi kami di team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Ini akan memadamkan semua data graf pengetahuan terbitan (nod dan sambungan). Memori asal anda akan kekal selamat. Graf akan dibina semula dari semasa ke semasa atau atas permintaan seterusnya.';

  @override
  String get howPeopleWorks =>
      'Sebaik sahaja seseorang dicipta, anda boleh pergi ke transkrip perbualan dan menetapkan segmen yang sepadan kepada mereka, dengan cara itu Omi akan dapat mengenali pertuturan mereka juga!';

  @override
  String get buildAndShareYourCustomApp => 'Bina dan kongsi aplikasi tersuai anda';

  @override
  String get onboardingChooseYourPreference => 'Pilih keutamaan anda';

  @override
  String get onboardingGrantRequiredAccess => 'Berikan akses yang diperlukan';

  @override
  String get apiEnvironmentDescription => 'Pilih pelayan yang hendak disambungkan';

  @override
  String get phoneCallsUpsellFeature4 => 'Panggilan anda kekal peribadi dan selamat';

  @override
  String get omisStorageDesc =>
      'Apabila Omi anda tidak disambungkan ke telefon, ia menyimpan audio secara tempatan dalam memori terbina dalam. Anda tidak akan kehilangan rakaman.';

  @override
  String get permissionsSetupDescription => 'Dayakan beberapa kebenaran supaya Omi boleh melakukan keajaibannya.';

  @override
  String get architectSubtitle => 'AI kuasa — ribuan sembang + automasi ejen';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current daripada $total';
  }

  @override
  String get newestFirst => 'Terbaharu dahulu';

  @override
  String get backgroundModeNote => 'Buat masa ini hanya berfungsi dengan peranti Omi dan sentiasa diperbaiki.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Tidak dirakam ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Semakan pantas suara dari dua hari lepas';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Transkripsi tertunggak $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi tidak menghantar audio — ketik untuk menyambung semula';

  @override
  String get capturePendantDisconnectedDetail =>
      'Loket anda terputus sambungan dengan telefon ini. Omi akan bersambung semula sendiri apabila loket dihidupkan dan berdekatan. Semua yang dirakam sebelum ini selamat.';

  @override
  String get capturePendantDisconnectedShort => 'Omi akan bersambung semula sendiri';

  @override
  String pinPersonSubtitle(String name) {
    return 'Simpan $name dan jangka mereka dalam perbualan anda';
  }

  @override
  String get pinPersonHonestLine => 'Omi bertanya sebelum memadankan suara yang hampir sama.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Ya meningkatkan keyakinan terhadap $name.';
  }

  @override
  String get localCopiesSection => 'Salinan Setempat';

  @override
  String get forYou => 'Untuk Anda';

  @override
  String get stopThese => 'Hentikan Ini';

  @override
  String get addToTasks => 'Tambah ke Tugasan';

  @override
  String get showInTranscript => 'Tunjukkan Transkrip';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Tarikh akhir sekitar $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Tarikh akhir sementara $date';
  }

  @override
  String get openTask => 'Buka Tugasan';

  @override
  String get completeTask => 'Selesaikan tugasan';

  @override
  String get reopenTask => 'Buka semula tugasan';

  @override
  String get addingToTasks => 'Menambah ke Tugasan';

  @override
  String get taskAddedToTasks => 'Tugas dicipta';

  @override
  String get completedStatus => 'Selesai';

  @override
  String get notCompletedStatus => 'Belum selesai';

  @override
  String get referralAffiliate => 'Program ahli gabungan';

  @override
  String get referralCampaignTerms =>
      'Rakan mendapat diskaun 10% peranti Omi. Pembelian oleh 2 rakan berbeza pertama membuka 2 bulan Pro, pembelian oleh 3 rakan berbeza seterusnya 3 bulan lagi. Maksimum 5 rakan dan jumlah 5 bulan.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months bulan Pro · $count/$target pembelian';
  }

  @override
  String get referralClaim => 'Tuntut ganjaran';

  @override
  String referralClaimed(int months) {
    return '$months bulan Pro dituntut';
  }

  @override
  String get referralRewardPending => 'Ganjaran disimpan sehingga langganan berbayar anda tamat.';

  @override
  String get referralCampaignTitle => 'Syorkan Omi. Dapatkan Pro percuma.';

  @override
  String get referralCampaignSubtitle => 'Diskaun 10% Omi untuk mereka. Sehingga 5 bulan Pro untuk anda.';

  @override
  String get referralShareInvite => 'Kongsi jemputan';

  @override
  String get referralYourRewards => 'Ganjaran anda';

  @override
  String get referralRewardFirstTitle => '2 bulan Pro';

  @override
  String get referralRewardFirstDetail => 'Apabila 2 rakan membeli Omi';

  @override
  String get referralRewardSecondTitle => '3 bulan lagi';

  @override
  String get referralRewardSecondDetail => 'Apabila 3 lagi rakan membeli';

  @override
  String get referralClaimShort => 'Tuntut';

  @override
  String get paymentDeclinedTitle => 'Kad anda ditolak';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Kemas kini kad, atau dapatkan semula $plan pada $price sebulan';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Bayaran tahunan anda sebanyak $yearly tidak berjaya. Pada atau selepas $date kami akan memindahkan anda ke pelan bulanan pada harga $monthly sebulan. Kemas kini kad anda untuk kekal dengan pelan tahunan, atau batalkan di $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Anda kini menggunakan pelan bulanan';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'Pada $date, $price telah dicaj dan pelan diperbaharui setiap bulan. Batalkan di $settings. Untuk bayaran balik, tulis kepada $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Pelan Omi anda tidak bermula. Kemas kini kad anda untuk menghidupkannya.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Kemas kini kad untuk mengekalkan $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Kemas kini kad untuk mendapatkan semula $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Mempunyai tugas dipautkan';

  @override
  String get hasTasksFilter => 'Dengan tugas';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Kemas kini tidak dipasang. Loket anda masih berfungsi dengan perisian tegar semasa ($version). Sila hubungi sokongan dan bukannya mencuba kemas kini sekali lagi.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Tukar ke Bulanan';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price sebulan';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Menggantikan caj tahunan $yearly yang belum dibayar. Diperbaharui setiap bulan. Batalkan bila-bila masa.';
  }

  @override
  String get monthlySwitchDeclined => 'Pembayaran ditolak. Pelan anda tidak berubah.';

  @override
  String get monthlySwitchUnavailable => 'Pertukaran tidak tersedia sekarang. Kemas kini kad anda sebaliknya.';

  @override
  String get monthlySwitchDoneTitle => 'Anda kini membayar bulanan';

  @override
  String monthlySwitchDoneBody(String price) {
    return '$price dibayar hari ini. Diperbaharui setiap bulan.';
  }

  @override
  String get processingDeleteScopeChanged => 'Senarai pemprosesan telah berubah. Semak senarai dan cuba lagi.';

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
      other: '$limitString minit percuma',
      one: '$limitString minit percuma',
    );
    return '$usedString daripada $_temp0 digunakan';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Ditetapkan semula pada $date';
  }

  @override
  String get freeCapBody => 'Transkripsi awan percuma anda dijeda.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Transkripsi awan tanpa had';

  @override
  String get freeCapProAccuracy => 'Ketepatan terbaik';

  @override
  String get freeCapProWaiting => 'Mentranskripsi rakaman anda yang menunggu';

  @override
  String get planChoiceRowTitle => 'Pilih cara untuk terus mentranskripsi';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro atau pada telefon ini';

  @override
  String get freeCapPhoneSubtitle => 'Percuma. Kekal aktif sehingga anda bertukar semula.';

  @override
  String get transcribingOnThisPhone => 'Mentranskripsi pada telefon ini';

  @override
  String get getPro => 'Dapatkan Pro';

  @override
  String get unlock => 'Buka kunci';

  @override
  String get transcribeWith => 'Transkripsi dengan';

  @override
  String get omiCloud => 'Awan Omi';

  @override
  String get thisPhone => 'Telefon ini';

  @override
  String get onDeviceReady => 'Sedia';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Baki $left daripada $limit min · ditetapkan semula $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes minit awan tersedia';
  }

  @override
  String get switchBack => 'Tukar Semula';

  @override
  String get setUpThisPhone => 'Sediakan telefon ini';

  @override
  String get speechRecognition => 'Pengecaman pertuturan';

  @override
  String get audioStaysOnPhone => 'Audio kekal pada telefon anda';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Muat turun $size MB';
  }

  @override
  String get downloadNow => 'Muat Turun Sekarang';

  @override
  String get onWifiLater => 'Kemudian melalui Wi-Fi';

  @override
  String get conversationWritingSummary => 'Menulis ringkasan anda…';

  @override
  String get onTheWayServerWork => 'Kerja yang dilaporkan pelayan';

  @override
  String get finishNothingToProcess => 'Belum ada apa-apa untuk diproses.';

  @override
  String get finishStillProcessing => 'Masih diproses. Ia akan muncul di Laman Utama.';

  @override
  String get finishBackToHome => 'Kembali ke Laman Utama';

  @override
  String get conversationSummaryWhenItEnds => 'Ringkasan apabila perbualan ini tamat';

  @override
  String get deviceUploadsWaitingOnServer => 'Fail yang dimuat naik sedang menunggu pada pelayan';

  @override
  String get syncSectionUploaded => 'Dimuat naik';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Audio anda selamat pada peranti atau telefon anda';

  @override
  String conversationSummaryThrough(String time) {
    return 'Ringkasan sehingga $time';
  }

  @override
  String get conversationRecentTranscript => 'Transkrip terkini';

  @override
  String get finishAlreadySaved => 'Sudah disimpan. Ia ada di Skrin Utama.';

  @override
  String get finishAudioNotReceived => 'Audio masih dalam perjalanan.';

  @override
  String get finishFailedOffline => 'Tidak berjaya. Audio anda selamat.';

  @override
  String get finishFailed => 'Tidak berjaya. Audio anda selamat.';

  @override
  String get micBlockedCannotRecord => 'Benarkan mikrofon untuk merakam.';

  @override
  String get couldNotStartRecording => 'Tidak dapat memulakan rakaman.';

  @override
  String get restorePurchasesFailed => 'Tidak dapat menyemak pelan anda.';

  @override
  String get firmwareCheckFailed => 'Tidak dapat menyemak kemas kini.';

  @override
  String get conversationStillPublic => 'Ia masih dikongsi melalui pautan.';

  @override
  String get goalSaveFailed => 'Tidak dapat menyimpan matlamat anda.';

  @override
  String get goalDeleteFailed => 'Tidak dapat memadam. Matlamat dipulihkan.';

  @override
  String get goalsLoadFailed => 'Tidak dapat memuatkan matlamat anda.';

  @override
  String get missingTargetEndedRecording => 'Rakaman itu telah tamat.';

  @override
  String get missingTargetMemory => 'Kenangan itu tiada lagi.';

  @override
  String get missingTargetTask => 'Tugas itu tiada lagi.';

  @override
  String get missingTargetConversation => 'Tidak dapat membuka perbualan ini.';

  @override
  String get couldNotRefreshConversations => 'Tidak dapat memuat semula.';

  @override
  String get connectDeviceForOfflineSync => 'Sambungkan Omi anda untuk segerak.';

  @override
  String get useDifferentAccountMessage => 'Anda akan dilog keluar dan tetapan Omi telefon ini akan ditetapkan semula.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Cermin mata tidak ditemui. Adakah ia dihidupkan?';

  @override
  String get couldNotMoveTask => 'Tidak dapat memindahkan tugas itu.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dipadam. $count tugas berkunci dikekalkan.',
      one: 'Dipadam. 1 tugas berkunci dikekalkan.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Tidak dapat menyimpan perubahan itu.';

  @override
  String get couldNotLoadNotificationSettings => 'Tidak dapat memuatkan tetapan anda.';

  @override
  String get waitForOmiToFinish => 'Tunggu Omi selesai.';

  @override
  String get voiceNoteTooShort => 'Terlalu pendek. Tahan untuk merakam.';

  @override
  String get submitAppMissingFields => 'Tambah nama, penerangan, imej, kategori dan keupayaan untuk menghantar.';

  @override
  String get appSetupNotFinished => 'Persediaan belum selesai.';

  @override
  String get finishNothingKeptTitle => 'Tiada Yang Perlu Dikekalkan';

  @override
  String get submitAppFinishDetails => 'Lengkapkan butiran keupayaan dan harga di atas untuk menghantar.';

  @override
  String get finishNothingNew => 'Belum ada yang baharu.';

  @override
  String get takingLongerThanUsual => 'Mengambil masa lebih lama daripada biasa. Ia akan tersedia di Skrin Utama.';

  @override
  String get couldNotCheckOnIt => 'Tidak dapat menyemak. Cuba lagi.';

  @override
  String get upgradeToOpenThisOne => 'Naik taraf untuk membuka yang ini.';

  @override
  String get missingTargetConversationGone => 'Perbualan itu telah dipadam.';

  @override
  String get cantConnectRightNow => 'Tidak dapat berhubung buat masa ini.';

  @override
  String get loadOlderFailed => 'Tidak dapat memuatkan yang lebih lama. Ketik untuk cuba lagi.';

  @override
  String listeningWithDuration(String duration) {
    return 'Mendengar · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Tunggu sehingga tamat untuk mengubahnya.';

  @override
  String get finishedSummaryReady => 'Ringkasan sedia';

  @override
  String get writingSummaryStatus => 'Menulis ringkasan…';

  @override
  String get stillWorkingOnIt => 'Masih memprosesnya.';

  @override
  String get deviceReadyToUse => 'Sedia untuk digunakan';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Perisian tegar peranti anda terlalu lama untuk kemas kini ini. Hubungi sokongan untuk mendapatkan bantuan mengemas kini peranti anda.';

  @override
  String get firmwareUpdateAppRequired =>
      'Kemas kini perisian tegar ini memerlukan versi apl Omi yang lebih baharu. Kemas kini apl daripada gedung aplikasi anda, kemudian semak semula.';

  @override
  String get quietPayerTitle => 'Tiada rakaman dalam 5 hari';

  @override
  String get quietPayerMessage => 'Semak Omi anda.';

  @override
  String get quietPayerCheck => 'Semak';

  @override
  String get playManageSubscription => 'Urus langganan';

  @override
  String get playBilledByGoogle => 'Dibilkan oleh Google Play';

  @override
  String get playPurchasePending => 'Pembayaran anda belum selesai. Omi Pro bermula sebaik Google Play mengesahkannya.';

  @override
  String get playRestoreOtherSignIn =>
      'Omi Pro anda berada pada akaun lain. Log masuk dengan akaun yang digunakan untuk membeli atau hubungi sokongan.';

  @override
  String get playRestoreUnavailable => 'Pembelian anda tidak dapat disahkan. Cuba lagi atau hubungi sokongan.';

  @override
  String get playRestoreSwitch => 'Tukar akaun';

  @override
  String get playRestoreSupport => 'Hubungi Sokongan';

  @override
  String get playPurchaseOtherAccount => 'Pembelian Google Play ini milik akaun Omi lain.';

  @override
  String get playPurchaseNotConfirmed =>
      'Kami belum dapat mengesahkan pembelian. Kami akan cuba lagi secara automatik.';

  @override
  String get playRenewalTerms =>
      'Diperbaharui secara automatik pada harga yang ditunjukkan sehingga anda membatalkannya. Urus atau batalkan bila-bila masa di Google Play.';

  @override
  String get playPaidAppUnavailable => 'Tidak tersedia di Android';

  @override
  String get pageNotAvailableInApp => 'Halaman ini tidak tersedia dalam apl.';

  @override
  String get shopOrderPlacedCheckEmail => 'Pesanan dibuat. Semak e-mel anda untuk pengesahan.';

  @override
  String get prepaidCodeOnlyEntry => 'Tebus kod prabayar';

  @override
  String get prepaidCodeOnlyDiscountError =>
      'Hanya kod yang telah dibayar penuh terlebih dahulu boleh ditebus di sini.';

  @override
  String get prepaidCodeEntry => 'Ada kod?';

  @override
  String get prepaidCodeTitle => 'Tebus kod';

  @override
  String get prepaidCodeFieldHint => 'Masukkan kod anda';

  @override
  String get prepaidCodeRedeem => 'Tebus';

  @override
  String get prepaidCodeRedeemed => 'Kod berjaya ditebus';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Kod ini tidak sah. Semak dan cuba lagi.',
        'used': 'Kod ini telah digunakan.',
        'expired': 'Kod ini telah tamat tempoh.',
        'hasPlan': 'Anda sudah mempunyai pelan. Kod anda tidak digunakan. Tebusnya selepas pelan anda tamat.',
        'notPrepaid': 'Kod ini tidak boleh ditebus di sini. Gunakannya semasa memilih pelan.',
        'notEligible': 'Kod ini tidak boleh digunakan pada akaun ini.',
        'rateLimited': 'Terlalu banyak percubaan. Cuba lagi nanti.',
        'other': 'Ada sesuatu yang tidak kena. Sila cuba lagi.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Dibilkan melalui omi.me. Batalkan di sini pada bila-bila masa.';

  @override
  String get playStripeBilledOnWebShort => 'Dibilkan melalui omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Pelan $plan anda dijeda.';
  }

  @override
  String get firmwareNewestSupportedForDevice =>
      'Peranti anda sudah menggunakan versi firmware terbaharu yang disokong';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Segerakkan rakaman anda terlebih dahulu';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Sebahagian rakaman masih berada pada peranti anda. Biarkan ia selesai disegerakkan ke telefon anda, kemudian mulakan kemas kini.';

  @override
  String get deleteFromServerTitle => 'Padam di semua tempat?';

  @override
  String get deleteFromServerMessage =>
      'Rakaman ini telah dimuat naik tetapi belum ditranskripsi. Memadamnya turut memadam salinan pada pelayan Omi secara kekal, jadi ia tidak akan ditranskripsi. Tindakan ini tidak boleh dibuat asal.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Sudah ditranskripsi. Padam perbualannya untuk mengalih keluarnya.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Rakaman ini akan terus diproses. Anda boleh memadamkan perbualan selepas ia muncul.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Pemadaman di sini membuang salinan pada telefon. Perbualan daripada rakaman yang sudah ditranskripsikan akan kekal.';

  @override
  String get batteryRestartToRefresh => 'Mulakan semula Omi untuk memuat semula';

  @override
  String get transcriptHoldLineHint => 'Tekan dan tahan satu baris untuk menamakan siapa yang bercakap.';

  @override
  String get experimentalDesign => 'Reka bentuk percubaan';

  @override
  String get experimentalDesignDescription => 'Cuba reka bentuk baharu sebelum ia dikeluarkan.';

  @override
  String get endConversationShort => 'Tamat';

  @override
  String get storageUploadedTitle => 'Sudah dimuat naik';

  @override
  String get storageUploadedSubtitle => 'Telah ditranskrip. Membuang salinan telefon tidak menjejaskan apa-apa.';

  @override
  String get storageFreeUpSpace => 'Kosongkan ruang';

  @override
  String get storageNotUploadedTitle => 'Belum dimuat naik';

  @override
  String get storageNotUploadedWarning => 'Jika dipadam, audio ini hilang buat selamanya.';

  @override
  String get storageDeleteEverything => 'Padam semua';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Kosongkan $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Membuang salinan telefon bagi audio yang telah ditranskrip. Perbualan anda kekal.';

  @override
  String get storageDeletePendingMessage =>
      'Audio ini belum dimuat naik, jadi ia tidak boleh dipulihkan. Penyegerakan dijeda semasa pemadaman.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Padam semua audio $duration?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Termasuk $duration yang belum dimuat naik dan tidak boleh dipulihkan. Penyegerakan dijeda semasa pemadaman.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Membuang semua rakaman yang disimpan pada telefon ini. Perbualan anda kekal.';

  @override
  String get storageClearStopping => 'Menghentikan penyegerakan…';

  @override
  String storageClearDeleting(String progress) {
    return 'Memadam… $progress';
  }

  @override
  String get storageClearVerifying => 'Menyemak apa yang tinggal…';

  @override
  String storageClearDone(String duration) {
    return 'Dipadam $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Dipadam $deleted. $remaining tidak dapat dipadam.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration masih pada Omi anda. Sambungkan ia dan cuba lagi.';
  }

  @override
  String get storageClearFailed => 'Tidak dapat memadam. Cuba lagi.';

  @override
  String get syncDetailsBeingChecked => 'Salinan sandaran perbualan yang disimpan';

  @override
  String get consentPromisesTitle => 'Perbualan anda kekal milik anda';

  @override
  String get consentPromiseEncrypted => 'Disulitkan semasa dihantar dan disimpan.';

  @override
  String get consentPromiseOpenSource => 'Omi ialah sumber terbuka, jadi sesiapa sahaja boleh menyemak fungsinya.';

  @override
  String get consentPromiseDeleteAnytime => 'Padam mana-mana perbualan atau semua data anda pada bila-bila masa.';

  @override
  String get consentPromiseNoTraining => 'Rakan kongsi AI kami tidak melatih model mereka menggunakan perbualan anda.';

  @override
  String get permissionPrimingBlocked => 'Ini dimatikan dalam Tetapan. Hidupkannya di sana untuk menggunakannya.';

  @override
  String get permissionPrimingNotificationsTitle => 'Terima tindakan susulan sebaik sahaja siap';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi menghantar ringkasan perbualan, peringatan tugasan dan balasan daripada aplikasi anda. Anda boleh mengubahnya pada bila-bila masa dalam Tetapan.';

  @override
  String get permissionPrimingNotificationsCta => 'Benarkan pemberitahuan';

  @override
  String get permissionPrimingNotificationsSample => 'Perbualan anda dengan Sam: 3 tindakan susulan untuk dihantar';

  @override
  String get permissionPrimingLocationTitle => 'Ingat tempat sesuatu berlaku';

  @override
  String get permissionPrimingLocationBody =>
      'Omi menggunakan lokasi anda untuk mencatat di mana perbualan berlaku dan untuk memberikan jawapan tempatan dalam sembang (seperti cuaca dan tempat berdekatan) melalui AI dan carian web. Anda boleh menukar ini pada bila-bila masa dalam Tetapan.';

  @override
  String get permissionPrimingLocationCta => 'Benarkan lokasi';

  @override
  String get permissionPrimingLocationSample => 'Minum kopi dengan Sam · Pusat bandar';

  @override
  String get permissionPrimingBackgroundTitle => 'Pastikan Omi berjalan di latar belakang';

  @override
  String get pairingHavingTrouble => 'Menghadapi masalah?';

  @override
  String get pairingHoldCloseTitle => 'Dekatkan Omi dengan telefon anda';

  @override
  String get pairingLookingForOmi => 'Mencari Omi anda…';

  @override
  String get pairingConnecting => 'Menyambung…';

  @override
  String get pairingConnected => 'Disambungkan';

  @override
  String get pairingClosedCheckLight => 'Tiada lampu? Tekan butang sekali untuk menghidupkannya.';

  @override
  String get pairingClosedCheckCharge => 'Masih tiada lampu? Cas selama beberapa minit.';

  @override
  String get pairingClosedCheckNear => 'Dekatkan peranti anda dengan telefon, kemudian cuba lagi.';

  @override
  String get pairingPickerClosed => 'Tiada peranti dipilih.';

  @override
  String get pairingReadyTitle => 'Omi anda sedia';

  @override
  String get firstMemoryListeningDevice => 'Mendengar melalui Omi anda';

  @override
  String get firstMemoryListeningPhone => 'Mendengar melalui telefon anda';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi memerlukan mikrofon untuk mendengar anda.';

  @override
  String get firstMemoryAllowMicrophone => 'Benarkan mikrofon';

  @override
  String get firstMemoryCouldNotStart =>
      'Omi tidak dapat mula mendengar. Anda boleh melangkau langkah ini buat sementara waktu.';

  @override
  String get firstMemoryFreeTalkTitle => 'Ceritakan minggu anda kepada Omi';

  @override
  String get firstMemoryFreeTalkDevice => 'Bercakap sahaja. Omi anda sudah mendengar, tak perlu tekan butang.';

  @override
  String get firstMemoryFreeTalkPhone => 'Bercakap sahaja. Buat masa ini Omi mendengar melalui telefon anda.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Contohnya: perkara yang sedang anda usahakan, aktiviti kegemaran anda atau orang yang akan anda temui minggu ini.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Kata-kata anda akan muncul di sini semasa anda bercakap.';

  @override
  String get pairingAddDevice => 'Tambah Peranti';

  @override
  String get pairingAddDeviceHint =>
      'Hidupkan peranti dan dekatkannya dengan telefon anda, kemudian ketik Tambah Peranti.';

  @override
  String get pairingLookingForDevice => 'Mencari peranti anda…';

  @override
  String get pairingConnectFailed =>
      'Tidak dapat menyambung. Pastikan lampunya merah dan peranti berada di sebelah telefon, atau pilih peranti lain.';

  @override
  String get pairingPickerUnavailable => 'Kami tidak dapat mula menyambung. Cuba lagi sebentar lagi.';

  @override
  String get pairingSetupFailed => 'Persediaan tidak selesai. Dekatkan peranti dengan telefon anda dan cuba lagi.';

  @override
  String get deviceOnboardingSkipStep => 'Langkau langkah ini';

  @override
  String get voiceProfileNotesOnTheWay => 'Nota anda sedang dihantar ke Home';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi sedang merakam perbualan sekarang. Buka perbualan itu di bahagian atas Utama dan ketik “Tamatkan Perbualan”, kemudian kembali untuk mengajar Omi suara anda.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Undur $seconds saat';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Maju $seconds saat';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Masa bercakap $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Mainkan klip pada $time';
  }

  @override
  String get speakerClipStop => 'Hentikan klip';

  @override
  String playbackSpeedChange(String speed) {
    return 'Tukar kelajuan kepada $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'daripada Omi anda';

  @override
  String get deviceNotUploading => 'Tidak dimuat naik';

  @override
  String get deviceSafeOnPhone => 'selamat pada telefon ini';

  @override
  String deviceUploadingQueue(String duration) {
    return '$duration sedang dimuat naik';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Audio sedang dipindahkan daripada Omi anda ke telefon ini. Perbualan akan dilengkapkan apabila audio tiba.';

  @override
  String get uploadsNotGoingThrough => 'Muat naik tidak berjaya';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman selamat pada telefon ini. Omi akan mencuba lagi secara automatik.',
      one: '1 rakaman selamat pada telefon ini. Omi akan mencuba lagi secara automatik.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Tidak dapat dimuat naik';

  @override
  String get localAudioKeepRecent => '7 hari terakhir';

  @override
  String get localAudioKeepAlways => 'Sentiasa';

  @override
  String get localAudioKeepRecentSubtitle => 'Perbualan terkini boleh dimainkan serta-merta. Sehingga 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Setiap rakaman kekal pada telefon ini.';

  @override
  String get syncCardNoNewRecordings => 'Tiada rakaman baharu untuk disegerakkan';

  @override
  String get deviceAlsoCatchingUp => 'turut dipindahkan daripada Omi anda';

  @override
  String localAudioKeepDays(int days) {
    return '$days hari';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Sehingga anda memadamkannya';

  @override
  String get localAudioKeepCurrentSubtitle => 'Tetapan semasa anda. Pilih salah satu di bawah untuk mengubahnya.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Simpan 7 hari terakhir sahaja?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Audio yang lebih lama daripada 7 hari akan dialih keluar daripada telefon ini. Perbualan anda akan kekal, begitu juga audio yang disimpan Omi dalam awan.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Alih keluar audio lama';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman menunggu',
      one: '1 rakaman menunggu',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Disimpan dengan selamat · buka kunci untuk baca';

  @override
  String get homeLockedSubtitleNoPlans => 'Disimpan dengan selamat · pemprosesan dijeda';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nota lama',
      one: '1 nota lama',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Lebih 30 hari · tidak dipadamkan';

  @override
  String get olderNotesTitle => 'Lebih lama daripada 30 hari';

  @override
  String get olderNotesPlan =>
      'Pelan percuma menunjukkan nota daripada 30 hari terakhir. Pro menunjukkan semula nota yang lebih lama.';

  @override
  String get freeHistoryNoticeTitle => 'Nota lama akan memerlukan Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Mulai $date, pelan percuma menunjukkan nota daripada $days hari terakhir. Nota yang lebih lama disembunyikan, bukan dipadamkan. Pro menunjukkan semuanya semula. Anda boleh mengeksport semuanya pada bila-bila masa dalam Tetapan, di bawah $page.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Tiada apa-apa dipadamkan. Anda boleh mengeksport semuanya dalam Tetapan, di bawah $page.';
  }

  @override
  String get homeTakingLonger => 'Mengambil masa lebih lama daripada biasa';

  @override
  String get homeFinishingOpensWhenReady => 'Akan dibuka sebaik sahaja siap';

  @override
  String get activityOnThisPhone => 'Pada telefon ini';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Kami tidak dapat menentukan akaun yang membuat $count rakaman pada telefon ini. Rakaman kekal pada telefon ini.',
      many:
          'Kami tidak dapat menentukan akaun yang membuat $count rakaman pada telefon ini. Rakaman kekal pada telefon ini.',
      few:
          'Kami tidak dapat menentukan akaun yang membuat $count rakaman pada telefon ini. Rakaman kekal pada telefon ini.',
      one:
          'Kami tidak dapat menentukan akaun yang membuat $count rakaman pada telefon ini. Rakaman kekal pada telefon ini.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman, disimpan hanya pada telefon ini',
      one: '1 rakaman, disimpan hanya pada telefon ini',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Transkrip semua';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Tidak dapat menyelesaikan “$title”';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Perbualan tidak dapat diselesaikan';

  @override
  String get homeRecordingCouldNotSend => 'Rakaman tidak dapat dihantar';

  @override
  String get cancelCheckMyOmi => 'Semak Omi Saya';

  @override
  String get firstMemoryKeepTalking => 'Terus bercakap…';

  @override
  String get firstMemoryGotYourVoice => 'Suara anda dikenal pasti';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/bln.';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Jimat $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Disimpan. Perbualan baharu dimulakan.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Senyap / Nyahsenyap';

  @override
  String get pairingWakeStepPress => 'Tekan butang sehingga Omi bergetar.';

  @override
  String get pairingWakeStepLight =>
      'Perhatikan lampu merah yang menyala tetap atau berkelip. Merah bermakna peranti dihidupkan dan sedia untuk dipasangkan. Lampu sudah merah? Semuanya sedia.';

  @override
  String get pairingWakeStepClose => 'Letakkannya betul-betul di sebelah telefon, kemudian ketik Teruskan.';

  @override
  String get pairingChooseDifferentDevice => 'Pilih peranti lain';

  @override
  String get pairingStillConnecting =>
      'Masih menyambung… Pastikan lampunya merah dan peranti berada betul-betul di sebelah telefon.';

  @override
  String get pairingSwitchingDevice => 'Menamatkan sambungan ini…';

  @override
  String get pairingHelpTitle => 'Bantuan pemasangan';

  @override
  String get pairingHelpLightTitle => 'Maksud lampu';

  @override
  String get pairingHelpLightRed => 'Merah: dihidupkan dan sedia untuk dipasangkan';

  @override
  String get pairingHelpLightBlinking => 'Merah berkelip: dihidupkan dan menunggu telefon menetapkan jam';

  @override
  String get pairingHelpLightBlue => 'Biru: disambungkan ke telefon';

  @override
  String get pairingHelpLightOff => 'Tiada lampu: peranti dimatikan atau bateri habis. Cas selama beberapa minit.';

  @override
  String get pairingHelpPowerTitle => 'Menghidupkan dan mematikan';

  @override
  String get pairingHelpTurnOn => 'Hidupkan: tekan butang sehingga Omi bergetar.';

  @override
  String get pairingHelpTurnOff => 'Matikan: tekan dan tahan butang selama 3 saat.';

  @override
  String get pairingHelpWaitAfterOff =>
      'Baru sahaja mematikannya? Tunggu beberapa saat sebelum menghidupkannya semula.';

  @override
  String get pairingHelpStillTitle => 'Masih tidak dapat menyambung?';

  @override
  String get pairingHelpKeepClose => 'Hidupkan Bluetooth dan letakkan Omi betul-betul di sebelah telefon.';

  @override
  String get pairingHelpRestart => 'Matikan dan hidupkan semula Omi, kemudian cuba lagi.';

  @override
  String get pairingHelpOtherDevices => 'Menggunakan peranti lain? Lihat semua peranti yang disokong';

  @override
  String get connectClaudeTitle => 'Sambungkan Claude';

  @override
  String get connectClaudeStepCopy => 'Kami menyalin pautan pelayan Omi';

  @override
  String get connectClaudeStepAdd => 'Tampalkannya dalam penyambung tersuai';

  @override
  String get connectClaudeStepApprove => 'Ketik Tambah, kemudian Sambungkan dan log masuk ke Omi';

  @override
  String get connectClaudeStepRoutine => 'Namakannya Omi dan tampal apa yang kami salin';

  @override
  String get connectClaudeStepApi => 'Ketik API, kemudian Cipta';

  @override
  String get connectClaudeStepToken => 'Salin token, kembali ke sini dan tampal';

  @override
  String get connectClaudePasteEmpty => 'Tiada apa-apa untuk ditampal. Salin dahulu dalam Claude.';

  @override
  String get connectClaudeTokenMissing => 'Itu bukan token. Salin dalam Claude dan tampal di sini.';

  @override
  String get connectClaudeRejected => 'Claude tidak menerima token itu. Cipta yang baharu dalam Claude dan tampal.';

  @override
  String get connectClaudeStepLink => 'Ketik Selesai, salin pautan API, kembali ke sini dan tampal';

  @override
  String get connectClaudeLinkMissing => 'Itu bukan pautan API. Salin dalam Claude dan tampal di sini.';

  @override
  String get connectClaudeOpen => 'Salin Pautan dan Buka Claude';

  @override
  String get disconnectClaude => 'Putuskan sambungan Claude';

  @override
  String get disconnectClaudeQuestion => 'Putuskan sambungan Claude?';

  @override
  String get disconnectClaudeMessage => 'Claude tidak lagi dapat membaca memori, perbualan atau tugas Omi anda.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Jika Claude meminta ID Klien OAuth, masukkan $clientId dan biarkan rahsia klien kosong.';
  }

  @override
  String get connectAiPromptGearHint => 'Sambungkan ChatGPT, Claude atau ejen anda pada bila-bila masa di Tetapan.';

  @override
  String get recapNotifyTitle => 'Ringkasan harian anda sedia';

  @override
  String get recapNotifyBody =>
      'Omi merumuskan hari anda: sorotan, keputusan dan tugasan. Hidupkan pemberitahuan untuk menerima setiap ringkasan sebaik sahaja ia sedia.';

  @override
  String get recapNotifyAllow => 'Hidupkan Pemberitahuan';

  @override
  String get livePreviewLiveTextReason => 'Lihat perkataan anda muncul semasa anda bercakap.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Jika mula hari ini, caj pertama sekitar $date';
  }

  @override
  String get storageDeleteFromPhone => 'Padam dari telefon ini';

  @override
  String get storageDeleteFromOmi => 'Padam dari Omi anda';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Padam $duration dari telefon ini?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Padam $duration dari Omi anda?';
  }

  @override
  String get pairingYourDevices => 'Peranti anda';

  @override
  String get pairingYourDevicesHint => 'Ketik peranti yang ingin anda sambungkan.';

  @override
  String get pairingDeviceNearby => 'Berdekatan';

  @override
  String get pairingDeviceNotNearby => 'Tidak berdekatan';

  @override
  String get pairingDeviceChecking => 'Menyemak…';

  @override
  String get pairingDeviceCurrent => 'Peranti semasa';

  @override
  String get pairingDeviceCouldNotConnect => 'Tidak dapat disambungkan';

  @override
  String get pairingDeviceOptions => 'Pilihan peranti';

  @override
  String get pairingRemoveDevice => 'Alih Keluar daripada Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Tidak dapat mengalih keluar peranti ini. Cuba lagi atau alih keluarnya melalui Tetapan > Omi > Aksesori.';

  @override
  String get pairingPairNewDevice => 'Padankan Peranti Baharu';

  @override
  String get pairingNewDeviceHint =>
      'Sudah pernah disambungkan sebelum ini? Pilih di atas. Untuk peranti baharu, hidupkannya dan pegang berdekatan dengan telefon anda.';

  @override
  String get voiceSetupTitle => 'Ajar Omi mengenali suara';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total selesai';
  }

  @override
  String get voiceSetupReadyTitle => 'Pengecaman suara dihidupkan';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Suara yang Omi kenali: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Suara anda';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi mengenali suara anda';

  @override
  String get voiceSetupOwnVoiceTodo => 'Supaya Omi tidak tersalah anggap anda sebagai orang lain';

  @override
  String get voiceSetupCloudAudio => 'Audio awan';

  @override
  String get voiceSetupCloudAudioDone => 'Rakaman disimpan supaya Omi boleh belajar daripadanya';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi mempelajari setiap suara daripada rakaman yang disimpan';

  @override
  String get voiceSetupRemember => 'Ingat suara orang yang anda namakan';

  @override
  String get voiceSetupRememberDone => 'Omi menyimpan sampel suara ringkas bagi setiap orang yang anda namakan';

  @override
  String get voiceSetupRememberTodo => 'Omi menyimpan sampel suara ringkas apabila anda menamakan seseorang';

  @override
  String get voiceSetupTurnOn => 'Hidupkan';

  @override
  String get voiceSetupTeach => 'Ajar Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Hidupkannya supaya Omi dapat mengenali $name pada kali seterusnya.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Audio awan dimatikan';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi mempelajari suara daripada rakaman yang disimpan. Hidupkan audio awan supaya Omi dapat mengenali $name.';
  }

  @override
  String get voiceNotSaved => 'Suara tidak disimpan';

  @override
  String get personVoiceSection => 'Suara';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi mengenali suara $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi sedang mempelajari suara $name…';
  }

  @override
  String get personVoiceNoSample => 'Belum ada sampel suara';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Labelkan $name dalam perbualan dan Omi akan menyimpan sampel suara ringkas.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Kira-kira $seconds s lagi pertuturan yang jelas daripada $name sudah mencukupi.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi juga memerlukan sampel suara $name. Selesaikan persediaan suara di Orang dahulu.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi juga memerlukan sampel suara $name. Labelkan orang itu dalam perbualan.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Tidak dapat memadam semua orang: $deleted/$total dipadam. Cuba lagi untuk yang selebihnya.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi sedang merakam perbualan sekarang. Tamatkannya dan Omi akan menyimpannya seperti biasa, kemudian mendengar suara anda.';

  @override
  String get voiceProfileEndAndTeach => 'Tamatkan Perbualan dan Ajar';

  @override
  String get voiceProfileOmiPaused => 'Omi anda dijeda. Sambung rakaman untuk mengajar Omi suara anda.';

  @override
  String get voiceProfileCouldNotResume => 'Tidak dapat menyambung rakaman. Cuba lagi.';

  @override
  String get voiceProfileCouldNotEnd => 'Tidak dapat menamatkan perbualan. Cuba lagi.';

  @override
  String get voiceSetupReadyEmpty => 'Namakan seseorang dalam perbualan dan Omi akan mempelajari suaranya';

  @override
  String get storageOnThisPhone => 'Pada telefon ini';

  @override
  String get storageOnYourOmi => 'Pada Omi anda';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'Pada telefon ini $phone · Pada Omi anda $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Padam audio $duration?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration di telefon anda';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi menyimpan ini pada telefon anda. Telefon anda mentranskripnya secara percuma semasa mengecas.';

  @override
  String get phoneKeptAudioTranscribing => 'Sedang mentranskripsikan pada telefon ini…';

  @override
  String get phoneKeptAudioSettingUp => 'Menyediakan transkripsi pada telefon';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Sambung ke Wi-Fi untuk menyediakan transkripsi pada telefon';

  @override
  String get phoneKeptAudioUnsupported =>
      'Telefon ini tidak boleh mentranskrip pada peranti. Naik taraf ke Omi Pro untuk transkripsi awan.';

  @override
  String get processOnPhoneNow => 'Transkrip pada Telefon Ini';

  @override
  String get useThisMonthsMinutes => 'Gunakan Minit Bulan Ini';

  @override
  String get phoneKeptUploadStarted => 'Memuat naik menggunakan minit bulan ini';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration menunggu';
  }

  @override
  String get heldAudioWaitingTitle => 'Menunggu untuk diproses';

  @override
  String get heldAudioWaitingStatus => 'Menunggu untuk diproses';

  @override
  String get heldAudioKeptNotice => 'Disimpan dalam telefon anda. Pelayan kami menyimpannya selama 60 hari.';

  @override
  String get heldAudioUpgradeToProcess => 'Naik taraf untuk memproses sekarang';

  @override
  String get cloudHeldAudioBody => 'Proses sekarang menggunakan minit bulan ini, bermula dengan rakaman terkini.';

  @override
  String get cloudHeldAudioProcessing => 'Sedang diproses';

  @override
  String heldProcessStarted(String duration) {
    return 'Memproses $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Memproses $processed. $left tidak muat dalam minit bulan ini.';
  }

  @override
  String get heldProcessNoMinutes => 'Tiada minit berbaki bulan ini';

  @override
  String get heldProcessNothingWaiting => 'Tiada apa-apa yang menunggu untuk diproses';

  @override
  String get onDeviceChargingOnly => 'Muat turun hanya semasa mengecas';

  @override
  String get onDeviceModelChoice => 'Model';

  @override
  String get onDeviceModelChoiceBody =>
      'Setiap model menyokong bahasa yang berbeza. Hanya model yang anda gunakan akan dimuat turun.';

  @override
  String get onDeviceModelAuto => 'Automatik';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Automatik ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Memilih model mengikut bahasa transkripsi anda. Model anda ialah $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 bahasa Eropah, termasuk bahasa Inggeris, Sepanyol, Perancis, Jerman, Itali, Portugis, Poland, Belanda, Rusia dan Ukraine.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Bahasa Cina, Kantonis, Jepun, Korea dan Inggeris.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Hampir 100 bahasa. Gunakannya apabila model lain tidak menyokong bahasa anda.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Hampir 100 bahasa. Lebih kecil dan pantas, tetapi kurang tepat.';

  @override
  String get onDeviceModelLowMemory =>
      'Telefon ini mempunyai memori kurang daripada 6 GB, jadi Whisper base digunakan sebagai ganti model yang lebih besar.';

  @override
  String get onDeviceModelSwitchTitle => 'Tukar model pertuturan?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Model semasa akan dipadamkan daripada telefon ini dan $model ($size) akan dimuat turun.';
  }

  @override
  String get onDeviceModelSwitch => 'Tukar';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Letakkan Omi pada pengecasnya untuk mengemas kini. Bacaan bateri mungkin tidak terkini.';

  @override
  String get pairingDeviceStillConnecting => 'Masih menyambung · letakkan ia di sebelah telefon anda';

  @override
  String get pairingDeviceTapToRetry => 'Ketik untuk cuba lagi';

  @override
  String get pairingStopConnecting => 'Hentikan penyambungan';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Tidak berdekatan ($count)';
  }

  @override
  String get recapRecordedTitle => 'Rakaman';

  @override
  String get recapRecordedExplainer => 'Pertuturan yang dirakam dalam perbualan ringkasan ini.';

  @override
  String get recapScreenTimeTitle => 'Masa skrin';

  @override
  String get recapScreenTimeExplainer => 'Daripada Omi untuk Mac. Rehat lebih 5 minit tidak dikira.';

  @override
  String get recapNoMemories => 'Tiada kenangan baharu dalam ringkasan ini.';

  @override
  String get recapNoTasks => 'Tiada tugas baharu dalam ringkasan ini.';

  @override
  String get newOwnerOfferTitle => 'Sebelum anda pergi';

  @override
  String get newOwnerOfferSubtitle => 'Dapatkan tahun pertama Omi Pro pada harga sekali sahaja untuk pemilik baharu.';

  @override
  String get newOwnerOfferPeriod => 'untuk tahun pertama';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Kemudian $regular/tahun. Batalkan pada bila-bila masa.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Tawaran tamat $date';
  }

  @override
  String get newOwnerOfferCta => 'Rebut tawaran';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return '$price dicaj hari ini. Diperbaharui pada $regular/tahun melainkan anda batalkan di Tetapan > Pelan & Penggunaan.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Tahun pertama Pro pada $price sehingga $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Hari terakhir harga pemilik baharu';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Harga $price untuk tahun pertama Pro tamat $date';
  }

  @override
  String get connectAgentAdd => 'Tambah Ejen';

  @override
  String get connectAgentAddTitle => 'Tambah Ejen';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, pembantu saya…';

  @override
  String get connectAgentAddNameEmpty => 'Masukkan nama untuk ejen.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Guna $max aksara atau kurang.';
  }

  @override
  String get connectAgentAddNameReserved => 'Guna nama tanpa “(Omi app)”.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Anda telah menyambungkan ejen bernama $name. Buka ia dari senarai sebagai gantinya.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Kunci disalin. Tampalkan hanya ke vault rahsia ejen anda, kemudian kosongkan papan klip.';

  @override
  String get connectAgentCopyKeyQuestion => 'Salin kunci itu sendiri?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Sesiapa dengan kunci ini boleh membaca kenangan dan perbualan Omi anda sehingga anda membatalkannya. Tampalkan hanya ke vault rahsia $name, jangan sesekali ke sembang.';
  }

  @override
  String get connectAgentCopyKey => 'Salin Kunci';

  @override
  String get connectAgentKeyWhat => 'Kunci';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Putuskan $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Tampal gesaan ke dalam Muse';

  @override
  String get connectMuseStepClientId => 'Masukkan ID klien Omi';

  @override
  String get connectMuseStepApprove => 'Buka pautan dan log masuk ke Omi';

  @override
  String get connectMuseCopyClientId => 'Salin ID Klien';

  @override
  String get connectMuseClientIdWhat => 'ID Klien';

  @override
  String get homeAgentCardTitle => 'Sambungkan alat AI yang anda sudah gunakan ke Omi';

  @override
  String get onboardingAiToolsTitle => 'AI mana yang anda guna?';

  @override
  String get onboardingAiToolsOther => 'Lain-lain';

  @override
  String get moreAgents => 'Lagi Ejen';

  @override
  String get moreApps => 'Lagi Aplikasi';

  @override
  String get connectAgentAgents => 'Ejen';

  @override
  String get connectAgentWaitingToConnect => 'Menunggu sambungan';

  @override
  String get connectAgentLinkOnce => 'Pautan ini berfungsi sekali sahaja dan tamat tempoh dalam 1 jam.';

  @override
  String get connectAgentNewLinkShort => 'Pautan Baharu';

  @override
  String get onboardingAiToolsNone => 'Saya tidak menggunakan alat AI';

  @override
  String get onboardingAiToolsPick => 'Pilih satu untuk menyambungkannya ke Omi.';

  @override
  String get deviceLinkNotConnected => 'Tidak disambungkan';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Tidak disambungkan sejak $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device tidak berdekatan';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Bawa lebih dekat atau semak sama ada ia dicas';

  @override
  String get yourDaysTitle => 'Hari anda';

  @override
  String get yourDaysPreviousWeek => 'Minggu sebelumnya';

  @override
  String get yourDaysNextWeek => 'Minggu seterusnya';

  @override
  String get yourDaysPreviousMonth => 'Bulan sebelumnya';

  @override
  String get yourDaysNextMonth => 'Bulan seterusnya';

  @override
  String get yourDaysLoadFailed => 'Tidak dapat memuatkan hari anda';

  @override
  String get yourDaysCountsPartial => 'Sebahagian perbualan mungkin tiada dalam kiraan ini';

  @override
  String get yourDaysAskAboutWeek => 'Tanya Tentang Minggu Ini';

  @override
  String get yourDaysTodaySoFar => 'Hari ini setakat ini';

  @override
  String yourDaysRecapTonight(String time) {
    return 'rumusan malam ini pada $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Belum ada rumusan';

  @override
  String get yourDaysWriteRecap => 'Tulis Rumusan';

  @override
  String get yourDaysWriting => 'Menulis…';

  @override
  String get yourDaysNothingRecorded => 'Tiada rakaman';

  @override
  String get yourDaysLight => 'Sikit';

  @override
  String get yourDaysBusy => 'Banyak';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count hari',
      one: '1 hari',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Rumuskan Hari-Hari Ini';

  @override
  String get yourDaysAsk => 'Tanya Tentangnya';

  @override
  String get yourDaysSeeConversations => 'Lihat Perbualan';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Rumuskan hari saya ($range): apa yang berlaku, apa yang saya putuskan, dan apa yang masih belum selesai.';
  }

  @override
  String get activityLogTitle => 'Log aktiviti';

  @override
  String get activityLogChangesTitle => 'Perubahan oleh Omi';

  @override
  String get activityLogHistoryTitle => 'Sejarah pemprosesan';

  @override
  String get activityLogHistoryEmpty => 'Tiada apa-apa untuk ditunjukkan';

  @override
  String get activityLogAllChanges => 'Semua perubahan';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Menyusun $count orang',
      one: 'Menyusun 1 orang',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Mengemas kini $count kenangan',
      one: 'Mengemas kini 1 kenangan',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Mengemas kini $count tugas',
      one: 'Mengemas kini 1 tugas',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Membetulkan $count ejaan',
      one: 'Membetulkan 1 ejaan',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Mengemas kini $count perbualan',
      one: 'Mengemas kini 1 perbualan',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Membuat $count perubahan',
      one: 'Membuat 1 perubahan',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Rakaman · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream menyusun $count orang',
      one: 'Dream menyusun 1 orang',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream membuat $count perubahan',
      one: 'Dream membuat 1 perubahan',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman hanya pada telefon ini',
      one: '1 rakaman hanya pada telefon ini',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Hantar sebelum $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Ketuk untuk cuba lagi';

  @override
  String get phoneOnlyRecordingPaused => 'Rakaman dijeda';

  @override
  String get phoneOnlySheetTitle => 'Hanya pada telefon ini';

  @override
  String get phoneOnlySheetBody => 'Omi boleh mentranskripsi audio yang berumur sehingga 60 hari.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count hari lagi',
      one: '1 hari lagi',
      zero: 'Hari terakhir',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Transkripsi Semua';

  @override
  String get phoneOnlyTranscribeBoth => 'Transkripsi Kedua-duanya';

  @override
  String get phoneOnlyRemindLater => 'Ingatkan Saya dalam 3 Hari';

  @override
  String get phoneOnlySaveAudio => 'Simpan audio';

  @override
  String get phoneOnlySaveAll => 'Simpan Semua';

  @override
  String get phoneOnlySaveFailed => 'Gagal menyimpan audio.';

  @override
  String get phoneOnlyTooOld => 'Terlalu lama untuk transkrip';

  @override
  String get yourDaysAskWeekDraft => 'Ringkaskan minggu ini';

  @override
  String get yourDaysAskDaysDraft => 'Ringkaskan hari-hari ini';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count lagi',
      one: '+1 lagi',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Sambungkan Omi kepada ejen AI anda';

  @override
  String get onboardingAiToolsMemoryTitle => 'Berikan AI anda ingatan';

  @override
  String get onboardingAgentExample1 => 'Priya minta invois Halvorsen sebelum Khamis. Nak saya drafkan?';

  @override
  String get onboardingAgentExample2 => 'Marcus nak bincang harga Selasa pukul 10. Nak saya hantar jemputan?';

  @override
  String get onboardingAgentExample3 =>
      'Dana kata pembaharuan bergantung pada baik pulih proses orientasi. Draf balasan?';

  @override
  String get onboardingAgentExample4 => 'Lena kata acara pasukan dipindah ke Asheville. Nak saya tukar tempahan hotel?';

  @override
  String get onboardingAgentExample5 => 'Joon perlukan soal selidik keselamatan sebelum panggilan Acme. Mula isi?';

  @override
  String get onboardingAgentExample6 => 'Lembaga mahu angka pelanggan yang berhenti, bukan hasil. Ubah laporan?';

  @override
  String get onboardingAgentExample7 => 'Tom alih sesi berdua ke Rabu. Dia nak draf pelan sebelum sesi itu.';

  @override
  String get onboardingAgentExample8 => 'Kenji nak 5 calon temu duga menjelang 14 haribulan. Nak saya senarai pendek?';

  @override
  String get onboardingAgentExample9 => 'Anda janji nak jawab Ben tentang harga rintis selepas panggilan. Drafkan?';

  @override
  String get onboardingAgentExample10 => 'Pasukan Rosa perlukan pelan migrasi bertulis sebelum semakan Isnin.';

  @override
  String get onboardingAgentExample11 => 'Hari jadi Mia Sabtu ini. Dia ada sebut jaket biru. Nak saya carikan?';

  @override
  String get onboardingAgentExample12 => 'Nenek genap 90 tahun pada Jun. Nak saya ingatkan untuk telefon minggu itu?';

  @override
  String get onboardingAgentExample13 => 'Jonah nak kit robot merah untuk hari jadinya. Nak saya carikan?';

  @override
  String get onboardingAgentExample14 => 'Keiko buat persembahan Khamis pukul 6 petang. Alihkan panggilan anda?';

  @override
  String get onboardingAgentExample15 =>
      'Saudara perempuan Ravi datang pada hari Jumaat. Nak idea makan malam untuk empat orang?';

  @override
  String get onboardingAgentExample16 => 'Ulang tahun anda pada 14 haribulan. Anda kata Maren nak pemain piring hitam.';

  @override
  String get onboardingAgentExample17 => 'Hana minta resipi ragi roti masam anda. Nak saya hantar?';

  @override
  String get onboardingAgentExample18 => 'Ibu anda genap 60 tahun pada April. Nak saya mula rancang trip ke Kyoto?';

  @override
  String get onboardingAgentExample19 => 'Anda janji nak beri Noor gambar Raya. Nak saya kongsi sekarang?';

  @override
  String get onboardingAgentExample20 => 'Dev mendarat Jumaat 9.40. Anda kata nak jemput dia. Masukkan dalam kalendar?';

  @override
  String get onboardingAgentExample21 => 'Tukang paip datang Selasa, 8 pagi hingga 12 tengah hari. Kosongkan pagi itu?';

  @override
  String get onboardingAgentExample22 => 'Mekanik kata brek perlu ditukar menjelang Mac, kos \$640. Tambah peringatan?';

  @override
  String get onboardingAgentExample23 => 'Cikgu Okafor kata borang lawatan perlu dihantar selewatnya Isnin. Ingatkan?';

  @override
  String get onboardingAgentExample24 => 'Sewa naik ke \$1,850 mulai 1 Februari. Nak saya semak tarikh notis?';

  @override
  String get onboardingAgentExample25 => 'Anda kata telur dan susu oat dah habis. Masukkan kedua-duanya dalam senarai?';

  @override
  String get onboardingAgentExample26 => 'Pasport anda tamat tempoh pada Mei. Nak saya mulakan proses pembaharuan?';

  @override
  String get onboardingAgentExample27 => 'Kelas piano beralih ke Khamis, 4.15 petang. Ubah waktu ambil Maya?';

  @override
  String get onboardingAgentExample28 => 'Doktor haiwan kata Biscuit perlu divaksin pada 3 Mac. Buat janji temu?';

  @override
  String get onboardingAgentExample29 => 'Pejabat permit tutup pukul 4 petang pada hari Jumaat. Pergi Khamis saja?';

  @override
  String get onboardingAgentExample30 => 'Akauntan anda nak resit selewatnya 31 Januari. Nak saya buat folder?';

  @override
  String get onboardingAgentExample31 => 'Anda ada sebut nak belajar bahasa Portugis. Nak 10 minit sehari?';

  @override
  String get onboardingAgentExample32 => 'Kedai ramen di Jalan Ke-5 itu yang terbaik, kata anda. Saya dah simpan.';

  @override
  String get onboardingAgentExample33 => 'Anda sebut maraton tiga kali minggu ini. Nak pelan latihan?';

  @override
  String get onboardingAgentExample34 =>
      'Tiga orang syorkan buku Kyoto yang sama. Dah masuk dalam senarai bacaan anda.';

  @override
  String get onboardingAgentExample35 => 'Anda kata nak telefon semula ayah. Nak saya luangkan 20 minit Ahad ini?';

  @override
  String get onboardingAgentExample36 => 'Idea masa jalan pulang tadi dah disimpan, perpustakaan kecil di lobi.';

  @override
  String get onboardingAgentExample37 => 'Anda nak tanya Maya tentang kerja itu hari Khamis. Nak nota persediaan?';

  @override
  String get onboardingAgentExample38 => 'Ringkasan kuliah anda ada tiga idea utama dan soalan anda. Nak lihat?';

  @override
  String get onboardingAgentExample39 => 'Masa makan malam anda kata ke Lisbon pada 2019, bukan 2018. Nak saya semak?';

  @override
  String get onboardingAgentExample40 => 'Masa berjalan tadi, anda janji nak hantar resipi pada Jen. Hantar sekarang?';

  @override
  String get onboardingAgentExample41 =>
      'Anak perempuan anda tanya tentang bulan tiga kali. Nak jawapan mudah untuknya?';

  @override
  String get onboardingAgentExample42 => 'Anda panggil kontraktor itu “lelaki yang bawa van”. Nak nombor dia?';

  @override
  String get onboardingAgentExample43 => 'Di koridor anda kata “bincang semula bajet Khamis”. Masukkan dalam kalendar?';

  @override
  String get onboardingAgentExample44 => 'Anda nak lari 5 km Sabtu ini. Masih jadi? Nak peringatan pukul 6.30?';

  @override
  String get onboardingAgentExample45 => 'Anda beritahu Ana trip ke Berlin batal. Nak saya batalkan tempahan hotel?';

  @override
  String get onboardingAgentExample46 => 'Kedai Thai tutup pukul 10. Sekarang 9.40 malam. Nak saya telefon dulu?';

  @override
  String get onboardingAgentExample47 => 'Anda kata selasih dah layu. Nak saya ingatkan untuk siram?';

  @override
  String get homeListeningHintMessage =>
      'Bercakap seperti biasa. Ringkasan dipaparkan beberapa minit selepas anda selesai.';

  @override
  String get homeSampleConversationTitle => 'Hari pertama anda dengan Omi';

  @override
  String get homeSampleConversationLabel => 'Contoh';

  @override
  String get homeSampleConversationSummary =>
      'Klinik pergigian perlu menukar sesi cuci gigi anda pada hari Khamis. Mereka menawarkan Jumaat pukul 10 dan akan menyimpannya jika anda telefon semula sebelum Rabu.';

  @override
  String get homeSampleConversationTask => 'Telefon klinik pergigian sebelum Rabu untuk sahkan Jumaat pukul 10';

  @override
  String get homeSampleConversationLine1 =>
      'Helo, ini klinik pergigian. Kami perlu menukar sesi cuci gigi anda pada hari Khamis.';

  @override
  String get homeSampleConversationLine2 => 'Jumaat mungkin boleh. Saya semak dan telefon semula.';

  @override
  String get homeSampleConversationLine3 =>
      'Baik. Jumaat pukul 10 masih kosong. Telefon kami sebelum Rabu dan kami simpan.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Menyediakan $doneString daripada $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return '$savedString daripada $totalString fail disimpan. $failedString tidak dapat dibaca.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Ruang kosong tidak mencukupi. Menyimpan audio ini memerlukan kira-kira $gigabytesString GB.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman tidak dapat dipadankan dengan akaun anda',
      one: '1 rakaman tidak dapat dipadankan dengan akaun anda',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Rakaman ini mungkin daripada akaun lain yang pernah digunakan pada telefon ini.',
      one: 'Rakaman ini mungkin daripada akaun lain yang pernah digunakan pada telefon ini.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Muat turun semua';

  @override
  String get captureCheckSttKey => 'Semak kunci API';

  @override
  String get captureSttAudioRefused => 'Sebahagian audio tidak ditranskrip';

  @override
  String get capturePhoneWarm => 'Telefon panas, dijeda';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Dapatkan $days hari lagi secara percuma. Percubaan anda kini berlangsung hingga $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Dapatkan $days Hari Lagi Percuma';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Selesai. Percubaan percuma anda kini berlangsung hingga $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/bln untuk tahun pertama anda';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/bln untuk tahun seterusnya';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Dibilkan setahun sekali: $amount pada $date, kemudian $renewal setahun. Tiada caj hari ini.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Pelan anda bertukar kepada tahunan. Dibilkan setahun sekali: $amount pada $date, kemudian $renewal setahun. Tiada caj hari ini.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Kekal dengan $price/bln';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Selesai. Anda akan dicaj $amount pada $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount dibilkan pada $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Bersamaan $price/bln selama setahun, kemudian $renewal setahun. Tiada caj hari ini.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Pelan anda bertukar kepada tahunan. Bersamaan $price/bln selama setahun, kemudian $renewal setahun. Tiada caj hari ini.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Kekalkan pelan saya';

  @override
  String get cancelTrialTitle30 => 'Dapatkan 30 hari, percuma';

  @override
  String get cancelTrialTitle45 => 'Dapatkan 15 hari lagi, percuma';

  @override
  String get cancelTrialSub30 => 'Seminggu cepat berlalu. Sebulan penuh daripada kami.';

  @override
  String get cancelTrialSub45 => 'Belum pasti? Ambil masa anda, ini daripada kami.';

  @override
  String get cancelTrialBadge => 'Tawaran sekali sahaja';

  @override
  String get cancelTrialWas7 => '7 hari';

  @override
  String get cancelTrialWas30 => '30 hari';

  @override
  String get cancelTrialFree30 => '30 hari\npercuma';

  @override
  String get cancelTrialFree45 => '45 hari\npercuma';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => '\$0 hari ini';

  @override
  String get cancelTrialTodayBody => 'Semua dalam Pro kekal dibuka.';

  @override
  String get cancelTrialReminder => 'Tiada kejutan';

  @override
  String get cancelTrialReminderBody => 'Kami akan ingatkan anda 3 hari sebelum tamat.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Percuma hingga $date, kemudian $price setahun. Batalkan bila-bila masa sebelum itu.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Percuma hingga $date, kemudian $price sebulan. Batalkan bila-bila masa sebelum itu.';
  }

  @override
  String get cancelTrialAccept30 => 'Dapatkan 30 Hari Percuma';

  @override
  String get cancelTrialAccept45 => 'Dapatkan 15 Hari Percuma Lagi';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Bulan depan hanya $price';
  }

  @override
  String get cancelPaidTitleYear => 'Kami tanggung separuh kos tahun depan';

  @override
  String get cancelPaidSubtitle => 'Teruskan dengan Omi Pro dan kekalkan semua manfaat anda.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Dapatkan sebulan pada harga $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Dapatkan 6 bulan percuma';

  @override
  String get cancelPaidFreeYear => '6 bulan\npercuma';

  @override
  String get cancelPaidUnitYear => 'untuk tahun langganan seterusnya';

  @override
  String get cancelPaidUnitMonth => 'untuk sebulan penuh Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Langganan anda telah dibayar hingga $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Bulan anda pada harga $price bermula pada $date.';
  }

  @override
  String get cancelPaidFact => 'Semua ciri kekal tersedia';

  @override
  String get cancelPaidFactBody => 'Kekalkan semua ciri Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price pada $date, kemudian $renewal sebulan mulai $renewalDate. Batalkan pada bila-bila masa.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price untuk setahun pada $date, kemudian $renewal setahun mulai $renewalDate. Batalkan pada bila-bila masa.';
  }

  @override
  String get deviceCalendarTitle => 'Kalendar Peranti';

  @override
  String get deviceCalendarConnectBody => 'Segerakkan kalendar dari peranti ini untuk nota mesyuarat dan sembang.';

  @override
  String get deviceCalendarAccessOff => 'Akses kalendar dimatikan. Hidupkannya dalam Tetapan.';

  @override
  String get deviceCalendarNoCalendars => 'Tiada kalendar pada peranti ini.';

  @override
  String get deviceCalendarOnThisDevice => 'Pada peranti ini';

  @override
  String get deviceCalendarSynced => 'Kalendar disegerakkan';

  @override
  String get paywallTrialMonthlyNoTrial => 'Tiada percubaan percuma';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, dicaj hari ini';
  }

  @override
  String get paywallPlanHeadline => 'Inilah yang anda dapat dengan Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Audio anda disimpan pada telefon ini. Omi akan terus cuba memuat naiknya secara automatik.';

  @override
  String get syncBackupChecking =>
      'Omi sedang menyemak sama ada pelayan menerima semua audio yang dirakam secara langsung.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Ini akan memadam semua $count fail audio dalam rakaman ini.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration pada telefon ini tanpa transkripsi yang disahkan';
  }

  @override
  String get syncReviewRecordings => 'Semak rakaman';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Hantar $duration rakaman daripada telefon ini kepada Omi untuk transkripsi? Ini menggunakan minit awan.';
  }

  @override
  String get syncSendToCloud => 'Hantar ke awan';

  @override
  String get syncKeepOnPhone => 'Kekalkan dalam telefon';

  @override
  String get syncPhoneReviewFailed =>
      'Rakaman ini tidak tersedia untuk transkripsi awan buat masa ini. Sila cuba lagi kemudian.';

  @override
  String get checkingRecording => 'Menyemak rakaman…';

  @override
  String get noFailedRecordings => 'Tiada rakaman gagal';

  @override
  String get reprocessShort => 'Proses Semula';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count sumber',
      one: '1 sumber',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Projek';

  @override
  String get taskProjectUnknown => 'Projek tidak tersedia';

  @override
  String get taskProjectNew => 'Projek Baharu';

  @override
  String get taskProjectRename => 'Namakan Semula Projek';

  @override
  String get taskProjectArchive => 'Arkibkan Projek';

  @override
  String get taskProjectRestore => 'Pulihkan Projek';

  @override
  String get taskProjectAnchor => 'Pilih tugas yang belum ditugaskan untuk memulakan projek ini.';

  @override
  String get taskProjectName => 'Nama projek';

  @override
  String get taskProjectMove => 'Alih ke Projek';

  @override
  String get taskProjectError => 'Tidak dapat mengemas kini projek. Cuba lagi.';

  @override
  String get taskProjectLoadError => 'Tidak dapat memuatkan projek.';

  @override
  String get taskProjectPartial =>
      'Sebahagian tugas tidak dapat dialihkan. Semak bahawa projek dan tugas berkongsi matlamat yang sama.';

  @override
  String get taskProjectArchived => 'Diarkibkan';

  @override
  String get taskProjectMismatch => 'Pilih projek terbuka dengan matlamat yang sama.';

  @override
  String taskProjectAuto(String name) {
    return 'Ditambah ke $name';
  }

  @override
  String get taskProjectCreateFailed => 'Tidak dapat mencipta projek baharu. Tugas ini mungkin sudah mempunyai projek.';

  @override
  String get projectCreateAction => 'Cipta Projek';

  @override
  String get projectFirstTask => 'Tugasan pertama';

  @override
  String get projectChooseTask => 'Pilih tugasan sedia ada';

  @override
  String get projectNoProjects => 'Belum ada projek';

  @override
  String get projectEmptyHint => 'Kumpulkan tugasan yang berkaitan dalam projek agar semuanya kekal bersama.';

  @override
  String get projectAlreadyExists => 'Projek dengan nama ini sudah wujud.';

  @override
  String get projectArchivedHint => 'Pulihkan projek ini sebelum menambah tugasan.';

  @override
  String get projectSavedTaskRetry => 'Tugasan disimpan. Cuba lagi untuk selesai mencipta projek.';

  @override
  String get projectUseTask => 'Guna tugasan ini';

  @override
  String get projectChooseTitle => 'Pilih Tugasan';

  @override
  String get projectCreatedFeedback => 'Projek dicipta';

  @override
  String get taskProjectPickerTitle => 'Projek';

  @override
  String get syncDetailsWaitingToUpload => 'Menunggu untuk dimuat naik';

  @override
  String get syncDetailsOnDeviceOnly => 'Pada peranti sahaja';

  @override
  String get dreamReportExplainer =>
      'Dream mengemas akaun anda di latar belakang. Ia membetulkan kesalahan taip dan nama yang salah didengar dalam perbualan anda, menggabungkan pendua, dan menukar apa yang anda bincangkan kepada kenangan dan tugas yang dicadangkan.';

  @override
  String get dreamReportPassExplainer =>
      'Setiap pelaksanaan adalah satu pusingan: satu semakan terhadap apa yang berubah dalam akaun anda sejak yang sebelumnya. Anda boleh buat asal sebarang perubahan yang dibuat oleh Dream dalam Perubahan Terkini.';

  @override
  String get googleTasksDueDateOnly =>
      'Tugas anda disegerakkan ke akaun Google Tasks anda. Google Tasks menyimpan tarikh akhir tetapi bukan masa, jadi peringatan Omi sendiri masih memberi amaran kepada anda pada masa yang anda tetapkan.';

  @override
  String get phoneRecordingsPickerTitle => 'Rakaman dalam peranti';

  @override
  String get phoneRecordingsPickerHint =>
      'Pilih rakaman untuk ditranskrip dalam awan. Tiada apa-apa dihantar sehingga anda sahkan.';

  @override
  String get phoneRecordingsSearch => 'Cari mengikut hari atau masa';

  @override
  String get phoneRecordingFromOmi => 'Daripada Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rakaman dipilih',
      one: '1 rakaman dipilih',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Hantar $duration ke awan';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Hantar $count rakaman ke awan?',
      one: 'Hantar 1 rakaman ke awan?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Sandaran perbualan tersimpan';

  @override
  String get storageSavedBackupsSubtitle =>
      'Perbualan anda sudah disimpan. Memadam salinan telefon ini mengosongkan ruang, tetapi selang pendek yang terlepas semasa transkripsi dalam peranti tidak dapat dikembalikan.';

  @override
  String get storageDeleteBackups => 'Padam sandaran daripada telefon ini';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Padam $duration sandaran perbualan?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Perbualan tersimpan anda kekal. Selang pendek yang terlepas semasa transkripsi dalam peranti tidak dapat dikembalikan daripada salinan ini selepas itu. Penyegerakan dijeda semasa ia dipadam.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Turut memadam $duration sandaran perbualan tersimpan. Selang pendek yang terlepas semasa transkripsi dalam peranti tidak dapat dikembalikan selepas itu.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Sejarah Sambungan Tidak Tersedia';

  @override
  String get beeAudioKeyTitle => 'Kunci audio Bee';

  @override
  String get beeAudioKeyIntro =>
      'Perisian tegar Bee 0.6.1 dan yang lebih baharu menyulitkan audio. Omi menyahsulitnya pada telefon ini dengan kunci gelang anda. Gelang yang sudah mempunyai kunci tidak akan menerima kunci baharu, jadi Omi memerlukan kunci yang sedang digunakannya. Dapatkan kunci dengan log masuk Bee anda, atau tampalkannya jika anda memilikinya. Kunci hanya perlu didapatkan sekali dan digunakan semula selepas itu.';

  @override
  String get beeAudioKeyStoredNone => 'Tiada kunci disimpan untuk gelang ini';

  @override
  String get beeAudioKeyStoredToken => 'Disimpan: token kunci Bee penuh';

  @override
  String get beeAudioKeyStoredBareKey => 'Disimpan: kunci audio 16 bait';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Sambungan terakhir: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Dapatkan kunci dengan log masuk Bee anda';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi membuat permintaan yang sama seperti apl Bee. Tampalkan token sesi anda (pengepala x-bee-token daripada permintaan apl Bee) dan frasa pemulihan anda, atau nilai x-bee-proof dan x-bee-secret daripada permintaan yang sama. Maklumat ini hanya dihantar ke pelayan Bee dan tidak disimpan. Hanya kunci yang didapatkan disimpan, dalam storan selamat telefon ini.';

  @override
  String get beeAudioKeyConnectFirst => 'Sambungkan gelang dahulu supaya Omi boleh membaca ID perantinya.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Token sesi (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Frasa pemulihan';

  @override
  String get beeAudioKeyOrProofSecret => 'Atau, sebagai ganti frasa pemulihan:';

  @override
  String get beeAudioKeyProofLabel => 'Bukti (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Rahsia (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Dapatkan kunci';

  @override
  String get beeAudioKeyFetching => 'Mendapatkan...';

  @override
  String get beeAudioKeyPasteTitle => 'Tampal kunci yang sudah anda miliki';

  @override
  String get beeAudioKeyPasteBody =>
      'Tampal kunci audio 16 bait atau token kunci Bee penuh 108 bait, dalam format hex atau base64. Seluruh bingkai pemasangan kunci juga boleh, awalan 18 C0 akan dibuang secara automatik.';

  @override
  String get beeAudioKeyPasteLabel => 'Kunci atau token kunci';

  @override
  String get beeAudioKeyInvalid =>
      'Kunci 16 bait atau token kunci Bee 108 bait dijangka, dalam format hex atau base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Token kunci ini dikeluarkan untuk gelang lain.';

  @override
  String get beeAudioKeySave => 'Simpan kunci';

  @override
  String get beeAudioKeyReplace => 'Ganti kunci';

  @override
  String get beeAudioKeyCopy => 'Salin kunci';

  @override
  String get beeAudioKeyRemove => 'Alih keluar kunci';

  @override
  String get beeAudioKeyRemoveTitle => 'Alih keluar kunci audio Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi tidak dapat menyahsulit audio daripada gelang ini sehingga anda menambah kunci semula. Kunci pada gelang tidak berubah. Salin kunci dahulu jika anda mahu menyimpannya.';

  @override
  String get beeAudioKeySaved => 'Kunci disimpan. Putuskan dan sambungkan semula gelang untuk menggunakannya.';

  @override
  String get beeAudioKeyCopied => 'Kunci disalin. Simpan di tempat peribadi.';

  @override
  String get beeAudioKeySaveFailed => 'Tidak dapat menyimpan kunci.';

  @override
  String get beeAudioKeyFetchFailed => 'Tidak dapat mendapatkan kunci. Cuba lagi.';

  @override
  String get beeFetchSessionRejected => 'Bee tidak menerima token sesi. Salin token baharu dan cuba lagi.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee tidak memulangkan kunci pemulihan untuk akaun ini.';

  @override
  String get beeFetchWrongPassphrase => 'Frasa pemulihan tidak sepadan. Semak perkataan dan cuba lagi.';

  @override
  String get beeFetchCredentialsRejected => 'Bee tidak menerima bukti dan rahsia.';

  @override
  String get beeFetchUnreadableResponse => 'Balasan Bee tidak mengandungi token kunci untuk gelang ini.';

  @override
  String get beeFetchNetwork => 'Tidak dapat mencapai pelayan Bee. Semak sambungan anda dan cuba lagi.';

  @override
  String get beeFetchServerError => 'Pelayan Bee memulangkan ralat. Cuba lagi kemudian.';

  @override
  String get beeEncryptionReady => 'Audio tersulit berfungsi.';

  @override
  String get beeEncryptionAwaitingAudio => 'Kunci ditetapkan. Menunggu audio daripada gelang untuk mengesahkannya.';

  @override
  String get beeEncryptionOpus => 'Gelang menghantar audio Opus, yang belum dapat dinyahkod oleh Omi daripada Bee.';

  @override
  String get beeEncryptionNoSecureIds => 'Gelang tidak menjawab permintaan ID selamat.';

  @override
  String get beeEncryptionSealedNoKey =>
      'Gelang sudah mempunyai kunci. Dapatkan atau tampalkannya di sini, kemudian sambung semula.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Gelang belum mempunyai kunci dan memerlukan token kunci Bee penuh 108 bait. Dapatkannya dengan log masuk Bee anda.';

  @override
  String get beeEncryptionInstallNoReply => 'Gelang tidak menjawab pemasangan kunci.';

  @override
  String get beeEncryptionInstallRejected => 'Gelang menolak token kunci.';

  @override
  String get beeEncryptionNoSessionNonce => 'Gelang tidak menghantar nonce sesi.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Audio diterima tetapi tidak dapat dinyahsulit. Kunci yang disimpan mungkin bukan milik gelang ini.';

  @override
  String get beeEncryptionSetupFailed => 'Persediaan audio tersulit gagal. Sambung semula untuk mencuba lagi.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return '$name anda menjalankan perisian tegar v$version, yang menyulitkan audionya.\n\nOmi boleh menyahkodnya setelah mempunyai kunci audio gelang: buka Tetapan Peranti, ketik Kunci audio Bee, dapatkan kunci dengan log masuk Bee anda atau tampal kunci yang sudah anda miliki, kemudian sambung semula.\n\nSehingga kunci ditambah, rakaman audio tidak akan berfungsi dengan perisian tegar ini.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Salin kunci?';

  @override
  String get beeAudioKeyCopyBody =>
      'Sesiapa yang mempunyai kunci ini boleh menyahsulit audio gelang anda, dan apl lain boleh membaca papan keratan. Tampal kunci itu di tempat peribadi dengan segera. Omi mengosongkan papan keratan selepas 1 minit.';

  @override
  String get restoreNoPlanHint =>
      'Tiada pelan aktif ditemui. Adakah pembelian anda termasuk Pro? Semak e-mel pesanan anda untuk pautan atau kod.';

  @override
  String get restoreEnterCode => 'Masukkan kod';

  @override
  String get shopifyClaimUsed => 'Tawaran ini telah pun dituntut.';

  @override
  String get shopifyClaimHasPlan => 'Anda sudah mempunyai pelan aktif.';

  @override
  String get shopifyClaimRevoked => 'Tawaran ini tidak lagi tersedia.';

  @override
  String get shopifyClaimInvalid => 'Pautan ini tidak sah. Semak e-mel pesanan anda untuk pautan asal.';

  @override
  String get shopifyClaimFailed => 'Gagal menuntut Omi Pro. Sila cuba lagi.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro aktif sehingga $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Kami jumpa Omi Pro anda';

  @override
  String get playRestoreUnavailableTitle => 'Pemulihan tidak selesai';

  @override
  String get summaryReadingTranscript => 'Membaca transkrip…';

  @override
  String get summaryGeneratingTitle => 'Menjana tajuk…';

  @override
  String get summarySafeToLeave => 'Berjalan di latar belakang · selamat untuk ditinggal';

  @override
  String get summaryStageTranscriptReady => 'Transkrip sedia';

  @override
  String get summaryStageTitleAndActionItems => 'Tajuk dan item tindakan';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Pelan percuma anda membuat transkripsi pada telefon anda. Naik taraf untuk mentranskrip dalam awan.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Setiap tekanan menukar satu rakaman kepada transkrip, tanpa ringkasan, menggunakan minit bulan ini.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Audio ini tergolong dalam perbualan yang disimpan, jadi telefon anda tidak boleh mentranskripnya. Naik taraf ke Omi Pro untuk transkripsi awan.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Telefon anda mentranskrip $freeAmount secara percuma semasa mengecas. $linkedAmount yang lain tergolong dalam perbualan yang disimpan dan memerlukan Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Teruskan pada Telefon Ini';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Transkripsi awan tamat pada $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Transkripsi awan sehingga $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Kekalkan transkrip awan segera dengan Omi Pro. Jika tidak, Omi beralih kepada transkripsi pada peranti yang percuma tanpa had — secara automatik semalaman semasa telefon anda mengecas, atau atas permintaan pada bila-bila masa (menggunakan bateri).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Telefon ini tidak boleh mentranskrip pada peranti. Naik taraf ke Omi Pro untuk terus mentranskrip selepas $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Mengapa telefon ini tidak boleh mentranskrip';

  @override
  String get phoneHelpAndroid17Body =>
      'Transkripsi luar talian digantung sementara pada Android 17 untuk mengelakkan ranap. Rakaman anda kekal selamat pada telefon anda — atau naik taraf ke Omi Pro untuk transkripsi awan segera.';

  @override
  String get phoneHelpProcessorBody =>
      'Transkripsi pada peranti memerlukan pemproses telefon 64-bit yang disokong. Rakaman anda kekal selamat pada telefon anda — atau naik taraf ke Omi Pro untuk transkripsi awan segera.';

  @override
  String get phoneHelpUnavailableBody =>
      'Transkripsi pada peranti belum tersedia untuk telefon atau bahasa ini. Rakaman anda kekal selamat pada telefon anda — atau naik taraf ke Omi Pro untuk transkripsi awan segera.';

  @override
  String get phoneHelpLinkedTitle => 'Mengapa telefon anda tidak boleh mentranskrip audio ini';

  @override
  String get phoneHelpLinkedBody =>
      'Audio ini adalah pertuturan tambahan bagi perbualan yang telah disimpan dalam awan. Mentranskripnya pada telefon anda akan menghasilkan perbualan pendua. Naik taraf ke Omi Pro untuk menggabungkannya secara automatik ke dalam perbualan tersimpan anda.';

  @override
  String get phoneHelpHowTitle => 'Cara transkripsi pada telefon berfungsi';

  @override
  String get phoneHelpChargingTitle => 'Percuma semalaman semasa mengecas';

  @override
  String get phoneHelpChargingBody =>
      'Omi mentranskrip rakaman yang disimpan secara automatik semasa telefon disambungkan (memerlukan Wi-Fi sekali untuk memuat turun model pertuturan).';

  @override
  String get phoneHelpOnDemandTitle => 'Atas permintaan pada bila-bila masa';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Ketuk $button untuk memproses serta-merta (menggunakan bateri).';
  }

  @override
  String get phoneHelpProTitle => 'Segera dengan Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Naik taraf untuk transkrip awan masa nyata dan label pembicara tanpa perlu menunggu pengecasan.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name belum menyediakan suara. Salin gesaan ini dan tampalkan kepada $name supaya ia boleh menjawab butang pendant anda.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Salin gesaan persediaan suara';

  @override
  String leadAgentSentTo(String name) {
    return 'Dihantar kepada $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Dihantar kepada $name · Diterima';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Dihantar kepada $name · Dalam baris gilir';
  }

  @override
  String get personaSourcesTitle => 'Benarkan persona anda menggunakan data peribadi?';

  @override
  String get personaSourcesPublishTitle => 'Jadikan persona anda awam?';

  @override
  String personaSourcesPublicBody(String name) {
    return '“$name” adalah awam. Orang yang berbual dengannya boleh belajar daripada apa sahaja yang digunakannya.';
  }

  @override
  String get personaSourcesNow => 'Buat masa ini, itu mungkin termasuk kenangan peribadi dan perbualan terkini anda.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Setelah “$name” menjadi awam, orang yang berbual dengannya boleh belajar daripada apa sahaja yang digunakannya. Pilih apa yang digunakan.';
  }

  @override
  String get personaSourcesPublicOnly => 'Guna Data Awam Sahaja';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Hanya kenangan yang ditetapkan sebagai awam dan hantaran X anda yang disambungkan. Omi menulis semula persona dan penerangannya supaya sepadan.';

  @override
  String get personaSourcesAllow => 'Benarkan Data Peribadi';

  @override
  String get personaSourcesAllowDetail =>
      'Juga kenangan peribadi dan perbualan terkini anda. Orang lain mungkin tahu apa yang ada di dalamnya.';

  @override
  String get personaSourcesLater =>
      'Tiada apa-apa yang berubah sehingga anda memilih. Anda boleh jawab atau ubah ini dalam Tetapan, di bawah Data & Privasi.';

  @override
  String get personaSourcesChangeLater => 'Anda boleh ubah ini kemudian dalam Tetapan, di bawah Data & Privasi.';

  @override
  String get personaSourcesSavedPublicOnly => 'Disimpan. Omi sedang menulis semula persona anda.';

  @override
  String get personaSourcesSavedAllowed => 'Disimpan. Persona anda boleh guna data peribadi.';

  @override
  String get personaSourcesSetting => 'Persona Awam';

  @override
  String get personaSourcesSettingDetail => 'Apa yang orang boleh belajar daripada persona anda';

  @override
  String get personaSourcesStatePublicOnly => 'Guna kenangan awam dan hantaran X sahaja';

  @override
  String get personaSourcesStateAllowed => 'Boleh guna kenangan peribadi dan perbualan';

  @override
  String get personaSourcesStateUnanswered => 'Belum dipilih. Boleh guna perbualan terkini';

  @override
  String get freshNoOmiGetOne => 'Tiada Omi? Dapatkan satu';

  @override
  String get freshKickerPrivacy => 'Privasi';

  @override
  String get freshDataEncrypted => 'Disulitkan';

  @override
  String get freshDataEncryptedDetail => 'Semasa dihantar dan disimpan';

  @override
  String get freshDataOpenSource => 'Sumber terbuka';

  @override
  String get freshDataOpenSourceDetail => 'Sesiapa boleh menyemak fungsinya';

  @override
  String get freshDataDelete => 'Padam bila-bila masa';

  @override
  String get freshDataDeleteDetail => 'Mana-mana perbualan atau semua data anda';

  @override
  String get freshKickerImportant => 'Penting';

  @override
  String get freshPermissionsTitle => 'Hidupkan pemberitahuan dan lokasi';

  @override
  String get freshPermissionsNoteIphone => 'iPhone anda akan bertanya tentang setiap satu.';

  @override
  String get freshPermissionsNotePhone => 'Telefon anda akan bertanya tentang setiap satu.';

  @override
  String get freshSampleNotification => 'Sembang dengan Sam: 3 tugas susulan';

  @override
  String get freshSamplePlace => 'Kopi dengan Sam';

  @override
  String get freshSamplePlaceDetail => 'Pusat bandar · 10:30 pagi';

  @override
  String get freshNotificationsOffTitle => 'Pemberitahuan dimatikan';

  @override
  String get freshNotificationsOffBody =>
      'Anda tidak akan menerima pemberitahuan apabila ringkasan atau tugasan sudah siap.';

  @override
  String get freshLocationOffTitle => 'Lokasi dimatikan';

  @override
  String get freshLocationOffBody => 'Perbualan anda tidak akan menunjukkan tempat ia berlaku.';

  @override
  String get freshTurnOnInSettings => 'Hidupkan dalam Tetapan';

  @override
  String get freshContinueWithout => 'Teruskan juga';

  @override
  String get freshMoreLanguages => 'Lagi bahasa';

  @override
  String get freshRedLightReady => 'Lampu merah bermakna sedia untuk disambungkan.';

  @override
  String get freshKickerTour => 'Lawatan';

  @override
  String get freshTourBody => 'Lawatan praktikal ringkas. Kira-kira 2 minit.';

  @override
  String get freshKickerAsk => 'Tanya';

  @override
  String get freshAskTitle => 'Omi boleh menjawab soalan anda';

  @override
  String get freshOneShortPress => 'Satu tekanan pendek';

  @override
  String get freshAskOutLoud => 'Tanya apa sahaja dengan kuat';

  @override
  String get freshPressAgain => 'Tekan butang sekali lagi apabila selesai';

  @override
  String get freshVoiceOffDetail => 'Jawapan kekal di skrin';

  @override
  String get freshVoiceHeadphonesDetail => 'Peribadi, hanya di telinga anda';

  @override
  String get freshVoiceAlwaysDetail => 'Pembesar suara telefon apabila tiada fon kepala';

  @override
  String get freshKickerPower => 'Kuasa';

  @override
  String get freshTurnOffTitle => 'Matikan Omi anda';

  @override
  String get freshTurnOffDetail => 'Lampu terpadam dan Omi dimatikan';

  @override
  String get freshTurnOnTitle => 'Hidupkan semula Omi anda';

  @override
  String get freshTurnOnPress => 'Tekan butang sekali';

  @override
  String get freshTurnOnDetail => 'Omi bergetar dan mula merakam semula';

  @override
  String get freshLightBlue => 'Biru';

  @override
  String get freshLightRed => 'Merah';

  @override
  String get freshLightNone => 'Tiada lampu';

  @override
  String get freshLightReady => 'Sedia untuk disambungkan';

  @override
  String get freshDoubleTapTitle => 'Pilih fungsi ketuk dua kali';

  @override
  String get freshMuteDetail => 'Jeda rakaman apabila anda mahukan privasi';

  @override
  String get freshEndDetail => 'Simpan dan mulakan yang baharu';

  @override
  String get freshStarDetail => 'Tandakan sebagai penting';

  @override
  String get freshAskSummary => 'Tekan, cakap, tekan lagi';

  @override
  String get freshVoiceAnswers => 'Jawapan suara';

  @override
  String get freshHoldButton => 'Tahan butang';

  @override
  String get freshReplay => 'Ulang lawatan ini bila-bila masa dalam Tetapan.';

  @override
  String get freshKickerFirstRecording => 'Rakaman pertama';

  @override
  String get freshWorkTitle => 'Apakah pekerjaan anda?';

  @override
  String get freshWorkFounder => 'Pengasas';

  @override
  String get freshWorkManager => 'Pengurus';

  @override
  String get freshWorkEngineer => 'Jurutera';

  @override
  String get freshWhyTitle => 'Kenapa Omi?';

  @override
  String get freshChooseAny => 'Pilih mana-mana';

  @override
  String get freshWhyMeetings => 'Mesyuarat';

  @override
  String get freshWhyStudying => 'Belajar';

  @override
  String get freshKickerOneQuestion => 'Satu soalan';

  @override
  String get freshKickerAiTools => 'Alat AI';

  @override
  String get freshAiToolsTitle => 'Beri AI anda telinga';

  @override
  String freshAiToolsConnect(String app) {
    return 'Sambungkan $app';
  }

  @override
  String get freshKickerAlmostThere => 'Hampir siap';

  @override
  String get freshUseOnMac => 'Gunakan Omi di Mac anda';

  @override
  String get freshWhileYouWait => 'Sementara menunggu';

  @override
  String get freshTrialReminder => 'Kami akan mengingatkan anda sebelum percubaan anda tamat.';

  @override
  String get doubleTapAskOmi => 'Tanya Omi (ketukan tunggal dimatikan)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Ringkasan telah berubah, jadi suntingan anda tidak disimpan. Ketik dua kali ringkasan untuk melihat teks anda.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Pilihan anda disimpan, tetapi $appName belum menerima tugasan anda.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName belum mengesahkan bahawa kemas kini selesai. Tunggu sebentar, kemudian cuba lagi untuk menyemak versinya.';
  }

  @override
  String get omiStillPaused => 'Omi masih dijeda';

  @override
  String get phoneCallNumberInvalid => 'Nombor telefon ini nampaknya tidak betul. Semaknya, atau tambah kod negara.';

  @override
  String get planChangedNowMessage => 'Pelan baharu anda kini aktif.';

  @override
  String get planChangedAfterTrialMessage =>
      'Percubaan percuma anda diteruskan. Pelan baharu anda bermula apabila ia tamat.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Perubahan telah dijadualkan! Pelan tahunan anda diteruskan sehingga akhir tempoh bil anda, kemudian bertukar secara automatik kepada pelan bulanan.';

  @override
  String get transcriptLineChanged => 'Baris ini berubah semasa anda menyunting. Buka semula untuk membetulkannya.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Apl anda sudah siap, tetapi ikonnya gagal. Hantar gesaan anda sekali lagi untuk mencuba semula ikon sahaja.';

  @override
  String get summaryTranscriptionFailedTitle => 'Tidak dapat mentranskrip';

  @override
  String get tasksLoadFailed => 'Tidak dapat memuatkan tugas anda.';

  @override
  String get couldNotLoadTask => 'Tidak dapat memuatkan tugas ini';

  @override
  String get homeLockedProcess => 'Ketik untuk memproses';

  @override
  String get processingLimitReached => 'Had bulanan dicapai';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Proses $count rakaman?',
      one: 'Proses $count rakaman?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kira-kira $count minit',
      one: 'Kira-kira $count minit',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kira-kira $hours jam',
      one: 'Kira-kira $hours jam',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Menunggu bunyi';

  @override
  String get agentHandoffNotDelivered => 'Tidak dihantar';

  @override
  String get agentHandoffUnconfirmedTitle => 'Belum disahkan';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name mungkin sudah menerima ini. Semak $name sebelum meminta lagi.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name telah mencapai had';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name tidak disambungkan';
  }

  @override
  String get agentHandoffDeclined => 'Tidak dihantar. Omi tidak boleh melakukannya sendiri.';

  @override
  String get agentHandoffEarlierMessages => 'Mesej sembang terkini turut dihantar.';

  @override
  String get agentHandoffIncluded => 'Disertakan dalam permintaan kemudian.';

  @override
  String get agentHandoffAsksOnce => 'Lain kali Omi terus menghantar, dengan mesej terkini jika perlu.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name juga akan menjawab butang pendant anda menggantikan Omi. Anda boleh mengubahnya di Integrasi.';
  }

  @override
  String get pendantButtonTitle => 'Butang Pendant';

  @override
  String get pendantButtonOmiDetail => 'Menjawab butang pendant anda';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Tekan sekali untuk bercakap dengan $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Perlu persediaan suara';

  @override
  String get pendantButtonSendTest => 'Hantar Ujian';

  @override
  String get pendantButtonTestDelivered => 'Dihantar';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Dihantar dalam $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Peti masuk suara belum dikonfigurasikan';

  @override
  String get pendantButtonTestNotListening => 'Ejen tidak mendengar buat masa ini';

  @override
  String get pendantButtonTestWakeUnavailable => 'Perkhidmatan bangun tidak tersedia — cuba lagi';

  @override
  String get pendantButtonTestTimeout => 'Tamat masa menunggu webhook';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL ditolak';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook mengembalikan $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Terlalu banyak ujian. Tunggu seminit dan cuba lagi.';

  @override
  String get pendantButtonTestFailed => 'Tidak dapat menghantar ujian. Cuba lagi.';

  @override
  String get updatePaymentMethod => 'Kemas kini kaedah pembayaran';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Audio tanpa sandaran yang disahkan ($duration) mungkin hilang secara kekal.';
  }

  @override
  String get exportIncomplete => 'Omi tidak dapat memasukkan semua data anda. Tiada fail dikongsi.';

  @override
  String get exportSaveFailed =>
      'Eksport tidak dapat disimpan pada peranti ini. Semak ruang storan yang tersedia dan cuba lagi.';

  @override
  String get syncInvalidFile =>
      'Omi tidak dapat memuat naik fail dalam format ini. Sila hubungi sokongan untuk bantuan.';

  @override
  String get transcriptReadUnavailable => 'Kami tidak dapat memuatkan transkrip ini buat masa ini.';

  @override
  String get connectDotStepPaste => 'Tampal mesej yang disalin ke dalam Dot anda';

  @override
  String get connectDotSetUp => 'Sediakan dalam Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Luar talian · Dikemas kini $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Tidak dapat muat semula · Dikemas kini $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Dikemas kini kali terakhir $time';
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
  String get batteryAfterFirstCharge => 'Bateri dipaparkan selepas pengecasan pertama (~20–30 min)';

  @override
  String get batteryChargingFirstReading => 'Bateri dicas · bacaan dalam ~20–30 min';

  @override
  String get batteryFirstChargeFullLabel => 'Pengecasan penuh';

  @override
  String get batteryFirstChargeFullValue => 'Kira-kira 45–60 minit';

  @override
  String get batteryFirstChargeReliableLabel => 'Bacaan boleh dipercayai';

  @override
  String get batteryFirstChargeReliableValue => 'Kira-kira 20–30 minit di pengecas';

  @override
  String get batteryFirstChargeSheetBody =>
      'Peratusan bateri Omi anda menjadi boleh dipercayai selepas pengecasan pertama. Sebelum itu, kami menyembunyikannya supaya anda tidak melihat angka yang tidak tepat.';

  @override
  String get batteryFirstChargeSheetTitle => 'Bacaan bateri';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Semasa mengecas, bacaan mungkin kekal tersembunyi sehingga anda seketika mengeluarkan Omi daripada pengecas.';

  @override
  String get pairingEmptyBlue => 'Lampu biru? Putuskan sambungan Omi dari telefon anda yang lain.';

  @override
  String get pairingEmptyRed => 'Lampu merah berterusan atau berkelip? Pegang Omi dekat dengan iPhone anda.';

  @override
  String get pairingEmptyWake => 'Tiada lampu? Tekan butang Omi sekali. Masih tidak menyala? Cas peranti itu.';

  @override
  String get useLocationInChat => 'Gunakan lokasi dalam sembang';

  @override
  String get useLocationInChatDesc =>
      'Kongsi lokasi anda dengan sembang Omi dan carian web untuk jawapan tempatan seperti cuaca dan tempat berdekatan.';

  @override
  String get pairingTurnBluetoothOn => 'Hidupkan Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth dimatikan. Hidupkannya untuk mencari Omi anda.';

  @override
  String get pairingBluetoothWaiting => 'Omi akan mencari sebaik sahaja Bluetooth sedia.';

  @override
  String get pairingBluetoothUnavailable => 'Semak tetapan Bluetooth telefon anda dan cuba lagi.';

  @override
  String get pairingNearbyDevices => 'Benarkan Peranti Berdekatan';

  @override
  String get pairingNearbyReason =>
      'Omi memerlukan kebenaran ini untuk mencari dan menyambung ke peranti boleh dipakai anda.';

  @override
  String get pairingLocationReason => 'Versi Android ini memerlukan akses Lokasi untuk mencari Omi anda.';

  @override
  String get pairingNearbySettings => 'Dalam Tetapan, ketik Kebenaran dan benarkan Peranti Berdekatan untuk Omi.';

  @override
  String get pairingLocationSettings =>
      'Dalam Tetapan, ketik Kebenaran dan benarkan Lokasi untuk Omi semasa menggunakan aplikasi.';

  @override
  String get pairingBluetoothOffTitle => 'Hidupkan Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Menunggu Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth tidak tersedia';

  @override
  String get setupGetOmiDevice => 'Dapatkan Omi';

  @override
  String get pairingErrorTryAgain => 'Kami tidak dapat menyambung. Mari cuba lagi.';
}
